"""The move from SQLite to PostgreSQL (devlog 20261216_P01, stages 4 and 5).

Every row of a SQLite copy goes into a new PostgreSQL database, the indexes and foreign keys
are made after, and then every row is read back and compared with what SQLite gave: a sum of
row hashes a table, so nothing depends on order. Only a database that passes takes the
configured name, and only when the one that has it is empty.

Two things are changed on the way, and counted: NUL characters go (PostgreSQL refuses them,
library/dbtext.py), and the search tables stay behind (PostgreSQL computes its own).
"""
import contextlib
import hashlib
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from django.core.management import call_command
from django.db import connections
from psycopg import sql

from . import dbtext, pgbackup
from .pgbackup import Failed, connect

ESCAPES = str.maketrans({'\\': '\\\\', '\b': '\\b', '\f': '\\f', '\n': '\\n', '\r': '\\r', '\t': '\\t', '\v': '\\v'})
UNESCAPE = {'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v'}
MASK = (1 << 64) - 1


@contextlib.contextmanager
def alias(name: str, **changes):
    """A Django connection to another database, for `migrate`."""
    connections.settings[name] = {**connections.settings['default'], **changes}
    try:
        yield name
    finally:
        connections[name].close()
        del connections[name], connections.settings[name]


# ── one value ───────────────────────────────────────────────────────────────

def _loads(text: str):
    """JSON as jsonb keeps it: 1.0 and 1e0 are the number 1."""
    def number(s):
        f = float(s)
        return int(f) if f.is_integer() else f
    return json.loads(text, parse_float=number)


def encode(value, kind: str) -> str:
    """A value from SQLite as a field of COPY's text format."""
    if value is None:
        return '\\N'
    if kind == 'boolean':
        return 't' if value else 'f'
    if kind == 'jsonb':
        text = json.dumps(dbtext.clean(json.loads(value)), ensure_ascii=False)
    else:
        text = dbtext.clean(str(value))
        if kind.startswith('timestamp') and '+' not in text:
            text += '+00'                       # Django keeps UTC on SQLite, unmarked
    return text.translate(ESCAPES)


def canonical(field: str, kind: str) -> str:
    """One spelling for what the two databases write differently."""
    if field == '\\N':
        return field
    if kind == 'jsonb':
        text = re.sub(r'\\(.)', lambda m: UNESCAPE.get(m[1], m[1]), field)
        return json.dumps(_loads(text), sort_keys=True)
    if kind == 'double precision':
        return repr(float(field))
    if kind.startswith('timestamp'):
        body = field.removesuffix('+00')
        return body.rstrip('0').rstrip('.') if '.' in body else body
    return field


class Sum:
    """Rows and the sum of their hashes."""

    def __init__(self, kinds: list[str]):
        self.special = [(i, k) for i, k in enumerate(kinds)
                        if k in ('jsonb', 'double precision') or k.startswith('timestamp')]
        self.rows = self.sum = 0

    def add(self, fields: list[str]) -> None:
        if self.special:
            fields = list(fields)
            for i, kind in self.special:
                fields[i] = canonical(fields[i], kind)
        digest = hashlib.blake2b('\t'.join(fields).encode(), digest_size=8).digest()
        self.sum = (self.sum + int.from_bytes(digest)) & MASK
        self.rows += 1

    @property
    def value(self) -> tuple[int, int]:
        return self.rows, self.sum


# ── the move ────────────────────────────────────────────────────────────────

def open_source(path: Path) -> sqlite3.Connection:
    """A copy, or the live file once everything that writes it has stopped."""
    path = Path(path).resolve()
    if not path.is_file():
        raise Failed(f'no file {path}')
    wal = path.with_name(path.name + '-wal')
    if wal.exists() and wal.stat().st_size:
        raise Failed(f'{path.name} is in use (it has a -wal): give a backup, or stop the server first')
    con = sqlite3.connect(f'{path.as_uri()}?mode=ro&immutable=1', uri=True)
    if con.execute('PRAGMA quick_check(1)').fetchone()[0] != 'ok':
        raise Failed(f'{path.name} does not pass quick_check')
    return con


def _columns(cur) -> dict[str, list[tuple[str, str]]]:
    cur.execute("""SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c
                   JOIN pg_tables t ON t.schemaname = 'public' AND t.tablename = c.table_name
                   WHERE c.table_schema = 'public' AND c.is_generated = 'NEVER'
                   ORDER BY c.table_name, c.ordinal_position""")
    out: dict[str, list[tuple[str, str]]] = {}
    for table, column, kind in cur.fetchall():
        out.setdefault(table, []).append((column, kind))
    return out


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _put_aside(cur) -> tuple[list[str], list[str]]:
    """Drop the indexes and foreign keys; returns what makes them again."""
    cur.execute("""SELECT conrelid::regclass::text, quote_ident(conname), pg_get_constraintdef(oid) FROM pg_constraint
                   WHERE contype = 'f' AND connamespace = 'public'::regnamespace ORDER BY 1, 2""")
    keys = cur.fetchall()
    for table, name, _ in keys:
        cur.execute(f'ALTER TABLE {table} DROP CONSTRAINT {name}')
    cur.execute("""SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid) FROM pg_index i
                   JOIN pg_class c ON c.oid = i.indexrelid AND c.relnamespace = 'public'::regnamespace
                   WHERE NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid)
                   ORDER BY pg_relation_size(i.indrelid) DESC, 1""")
    indexes = cur.fetchall()
    for name, _ in indexes:
        cur.execute(f'DROP INDEX {name}')
    return [d for _, d in indexes], [f'ALTER TABLE {t} ADD CONSTRAINT {n} {d}' for t, n, d in keys]


def _load(source, name: str, table: str, columns, wide: bool) -> tuple[tuple[int, int], int]:
    """One table over; returns its sum and how many NULs were left behind."""
    names, kinds = ', '.join(_q(c) for c, _ in columns), [k for _, k in columns]
    total, nuls = Sum(kinds), 0

    def lines():
        nonlocal nuls
        for row in source.execute(f'SELECT {names} FROM {_q(table)}'):
            nuls += sum(v.count('\x00') for v in row if isinstance(v, str) and '\x00' in v)
            fields = [encode(v, k) for v, k in zip(row, kinds, strict=True)]
            total.add(fields)
            yield ('\t'.join(fields) + '\n').encode()

    pgbackup.copy_in(name, f'COPY {_q(table)} ({names}) FROM STDIN'.encode(), lines(),
                     pgbackup.LANES if wide else 1)
    return total.value, nuls


def _read_back(name: str, table: str, columns) -> tuple[int, int]:
    names, kinds = ', '.join(_q(c) for c, _ in columns), [k for _, k in columns]
    total, rest = Sum(kinds), b''
    with connect(name, options='-c timezone=UTC') as con, con.cursor() as cur:
        with cur.copy(f'COPY {_q(table)} ({names}) TO STDOUT'.encode()) as copy:
            for block in copy:
                *lines, rest = (rest + bytes(block)).split(b'\n')
                for line in lines:
                    total.add(line.decode().split('\t'))
    return total.value


def _sequences(cur, source, columns) -> None:
    """Ids go on from where SQLite was — past the deleted ones too: an id that was once given
    (a link, a citation) is not given again."""
    last = dict(source.execute('SELECT name, seq FROM sqlite_sequence').fetchall())
    for table in columns:
        if 'id' not in dict(columns[table]):
            continue
        cur.execute('SELECT pg_get_serial_sequence(%s, %s)', [f'public.{_q(table)}', 'id'])
        if not (seq := cur.fetchone()[0]):
            continue
        cur.execute(f'SELECT coalesce(max(id), 0) FROM {_q(table)}')
        top = max(cur.fetchone()[0], last.get(table) or 0)
        cur.execute('SELECT setval(%s, %s, %s)', [seq, max(top, 1), top > 0])


def _is_empty(name: str) -> bool:
    """Nothing a person or a worker put there: not migrated, or migrated and unused."""
    with connect(name) as con:
        tables = {r[0] for r in con.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        return not any(con.execute(sql.SQL('SELECT 1 FROM {} LIMIT 1').format(sql.Identifier(t))).fetchone()
                       for t in ('library_document', 'auth_user', 'library_source') if t in tables)


def _take_name(new: str, live: str) -> None:
    """`new` in the place of the empty `live`."""
    with connect('postgres', autocommit=True) as con:
        con.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(live)))
        con.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(sql.Identifier(new), sql.Identifier(live)))


def run(path: Path, into: str | None = None, tell=lambda _msg: None) -> dict:
    """Copy `path` into PostgreSQL: a new database `into`, or the configured one if it is empty."""
    live = pgbackup._db()['NAME']
    started = time.monotonic()

    def say(msg):
        tell(f'{time.monotonic() - started:6.0f} s  {msg}')

    if into and pgbackup.exists(into):
        raise Failed(f'the database {into} exists already')
    if not into and not _is_empty(live):
        raise Failed(f'the database {live} has data in it: --into another name, then restore_db --swap')
    source = open_source(path)
    say('source checked')
    name = into or f'{live}_importing'
    if not into:
        pgbackup.drop(name)                     # one that was cut short
    pgbackup.create(name)
    try:
        with alias('sqlite_import', NAME=name) as a:
            call_command('migrate', database=a, verbosity=0, interactive=False)
        report = _fill(source, name, say)
    except BaseException:
        with contextlib.suppress(psycopg.Error):
            pgbackup.drop(name)
        raise
    finally:
        source.close()
    if not into:
        _take_name(name, live)
    return {**report, 'database': into or live, 'seconds': round(time.monotonic() - started, 1)}


#: Columns only SQLite has: the vectors' BLOB (on PostgreSQL a halfvec made by embed_schema).
#: Vectors do not come over — the documents are embedded again.
SQLITE_ONLY = {'library_passagechunk': {'embedding'}}


def _fill(source, name: str, say) -> dict:
    with connect(name, autocommit=True) as con, con.cursor() as cur:
        columns = _columns(cur)
        done = set(cur.execute('SELECT app, name FROM django_migrations').fetchall())
        theirs = set(source.execute('SELECT app, name FROM django_migrations').fetchall())
        if done != theirs:
            odd = sorted(f'{a}.{n}' for a, n in done ^ theirs)
            raise Failed('the two are not at the same migrations (' + ', '.join(odd[:4]) + '): '
                         'use the version of this server that wrote the SQLite file')
        tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        left = {t for t in tables - columns.keys() if not re.search(r'_fts(_\w+)?$', t) and t != 'sqlite_sequence'}
        if left or columns.keys() - tables:
            raise Failed(f'tables differ: {sorted(left | (columns.keys() - tables))}')
        for table, cols in columns.items():
            have = {r[1] for r in source.execute(f'PRAGMA table_info({_q(table)})')} - SQLITE_ONLY.get(table, set())
            if have != {c for c, _ in cols}:
                raise Failed(f'{table}: columns differ: {sorted(have ^ {c for c, _ in cols})}')

        # What `migrate` put there (permissions, content types) comes from the source too.
        cur.execute('TRUNCATE ' + ', '.join(_q(t) for t in columns))
        indexes, keys = _put_aside(cur)
        sums, nuls = {}, {}
        for table, cols in columns.items():
            sums[table], n = _load(source, name, table, cols, wide=table in (
                pgbackup.PAGES, 'library_figure', 'library_figureentry'))
            if n:
                nuls[table] = n
            if sums[table][0] > 100_000:
                say(f'{table}: {sums[table][0]:,} rows')
        _sequences(cur, source, columns)
        say('rows in')

        def build(statement):
            with connect(name, autocommit=True, options='-c maintenance_work_mem=1GB') as c:
                c.execute(statement)
        with ThreadPoolExecutor(6) as pool:
            building = [pool.submit(build, s) for s in indexes]
            wrong = []
            for table, cols in columns.items():
                if (back := _read_back(name, table, cols)) != sums[table]:
                    wrong.append(f'{table} ({back[0]:,} rows of {sums[table][0]:,})')
            say('every row read back')
            for job in building:
                job.result()
        if wrong:
            raise Failed('not the same as the source: ' + ', '.join(wrong))
        for statement in keys:
            cur.execute(statement)              # fails on a row that points nowhere
        cur.execute('VACUUM ANALYZE')
        say(f'{len(indexes)} indexes and {len(keys)} foreign keys made')
    pgbackup.check(name, {'rows': {t: n for t, (n, _) in sums.items()}})
    return {'rows': {t: n for t, (n, _) in sums.items()}, 'nuls': nuls}
