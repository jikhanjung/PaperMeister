"""PostgreSQL's side of library/backup.py: a pg_dump archive that is known to be whole, and
the way back from one (devlog 20261216_P01, stage 3).

A copy is two files. `pmserver_<when>.dump` is pg_dump's custom format; beside it,
`….dump.json` has how many rows each table held in the very snapshot that was dumped, and the
archive's sha256. The check reads the archive to its end and counts its rows against that: a
dump cut short, or a table left out, does not pass.

Sessions are never in a copy (the session key is the cookie): after a restore people sign in
again. Nor are the search columns: PostgreSQL computes them as the rows go in, which is most
of a restore's work, so the pages go in over several connections.

A restore never writes into a database that exists. It makes a new one, checks it against the
.json, and `swap` exchanges the names, keeping the old one.
"""
import contextlib
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from queue import Queue

import psycopg
from django.conf import settings
from psycopg import sql

from library.vectors.postgres import INDEX as VECTOR_INDEX

SESSIONS = 'django_session'
PAGES = 'library_passage'
#: Connections the pages are restored over; each takes a core of the database's.
LANES = 6


class Failed(Exception):
    pass


def _db() -> dict:
    return settings.DATABASES['default']


def connect(name: str | None = None, **kw) -> psycopg.Connection:
    db = _db()
    return psycopg.connect(host=db['HOST'], port=db['PORT'], user=db['USER'], password=db['PASSWORD'],
                           dbname=name or db['NAME'], **kw)


def _tool(*args: str, name: str, options: str = '-c maintenance_work_mem=1GB', **popen) -> list:
    db = _db()
    env = {**os.environ, 'PGHOST': db['HOST'], 'PGPORT': str(db['PORT']), 'PGUSER': db['USER'],
           'PGPASSWORD': db['PASSWORD'], 'PGDATABASE': name,
           'PGOPTIONS': options}
    return subprocess.Popen(args, env=env, **popen)


def _run(*args: str, name: str, **options) -> None:
    with tempfile.TemporaryFile() as err:
        code = _tool(*args, name=name, stderr=err, **options).wait()
        if code:
            err.seek(0)
            raise Failed(f'{args[0]} exit {code}: ' + err.read().decode(errors='replace').strip()[-400:])


def manifest_path(path: Path) -> Path:
    return path.with_name(path.name + '.json')


def count_rows(cur) -> dict[str, int]:
    cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
    out = {}
    for (table,) in cur.fetchall():
        cur.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table)))
        out[table] = cur.fetchone()[0]
    return out


# ── a copy ──────────────────────────────────────────────────────────────────

def dump(target: Path) -> dict:
    """Write the archive to `target`; returns its manifest (not yet on disk)."""
    with connect() as con, con.cursor() as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        cur.execute("SELECT pg_export_snapshot(), current_setting('server_version')")
        snapshot, version = cur.fetchone()
        rows = count_rows(cur)
        _run('pg_dump', '--format=custom', '--compress=zstd:3', '--no-owner', '--no-privileges',
             f'--snapshot={snapshot}', f'--exclude-table-data=public.{SESSIONS}', f'--file={target}',
             name=_db()['NAME'])
    rows[SESSIONS] = 0
    return {'rows': rows, 'postgresql': version}


def _copied(path: Path, *only: str):
    """The archive's rows: (table, b'COPY … FROM stdin;' line, its data lines) for each table."""
    with tempfile.TemporaryFile() as err:
        tool = _tool('pg_restore', '--data-only', *only, '--file=-', str(path), name=_db()['NAME'],
                     stdout=subprocess.PIPE, stderr=err, bufsize=1 << 20)
        finished = False
        try:
            lines = iter(tool.stdout)
            for line in lines:
                if line.startswith(b'COPY public.'):
                    table = line[len(b'COPY public.'):].split(b' ', 1)[0].decode().strip('"')
                    data = iter(lambda: next(lines, b'\\.\n'), b'\\.\n')
                    yield table, line, data
                    for _ in data:              # what the caller left
                        pass
            finished = True
        finally:
            tool.stdout.close()
            code = tool.wait()
            if finished and code:
                err.seek(0)
                raise Failed(f'pg_restore exit {code}: ' + err.read().decode(errors='replace').strip()[-400:])


def verify(path: Path, manifest: dict) -> int:
    """Read the whole archive and hold it to its manifest. Returns the document count."""
    found = {table: sum(1 for _ in data) for table, _, data in _copied(path)}
    want = {t: n for t, n in manifest['rows'].items() if t != SESSIONS}
    wrong = sorted(t for t in want.keys() | found.keys() if want.get(t) != found.get(t, 0))
    if SESSIONS in found:
        raise Failed('sessions in the copy')
    if wrong:
        raise Failed('rows differ: ' + ', '.join(f'{t} {found.get(t, 0)} of {want.get(t)}' for t in wrong[:5]))
    if want.get('library_document', 0) <= 0:
        raise Failed('no documents in the copy')
    return want['library_document']


def write_manifest(path: Path, manifest: dict) -> None:
    with open(path, 'rb') as f:
        manifest['sha256'] = hashlib.file_digest(f, 'sha256').hexdigest()
    manifest['bytes'] = path.stat().st_size
    tmp = manifest_path(path).with_suffix('.tmp')
    tmp.write_text(json.dumps(manifest, indent=1, sort_keys=True))
    os.replace(tmp, manifest_path(path))


def read_manifest(path: Path) -> dict:
    try:
        return json.loads(manifest_path(path).read_text())
    except (OSError, ValueError) as exc:
        raise Failed(f'no readable {manifest_path(path).name} beside the copy: {exc}') from exc


# ── the way back ────────────────────────────────────────────────────────────

def exists(name: str) -> bool:
    with connect('postgres', autocommit=True) as con:
        return con.execute('SELECT 1 FROM pg_database WHERE datname = %s', [name]).fetchone() is not None


def create(name: str) -> None:
    """An empty database that sorts and folds text as the live one does."""
    with connect('postgres', autocommit=True) as con:
        con.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(name)))


def drop(name: str) -> None:
    if name == _db()['NAME']:
        raise Failed('not the live database')
    with connect('postgres', autocommit=True) as con:
        con.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


def copy_in(name: str, statement: bytes, lines, lanes: int = LANES) -> None:
    """COPY `lines` into a table over several connections: its search columns are computed as
    the rows arrive, one core a connection."""
    queues = [Queue(maxsize=4) for _ in range(lanes)]
    errors: list[BaseException] = []

    def lane(queue: Queue) -> None:
        block = b''
        try:
            with connect(name) as con, con.cursor() as cur, cur.copy(statement) as copy:
                while (block := queue.get()) is not None:
                    copy.write(block)
        except BaseException as exc:  # noqa: BLE001 — raised again by the caller
            errors.append(exc)
            while block is not None:            # the feeder must not wait for this lane; an error
                block = queue.get()             # at the very end comes after its None

    threads = [threading.Thread(target=lane, args=(q,), daemon=True) for q in queues]
    for t in threads:
        t.start()
    try:
        block, size, turn = [], 0, 0
        for line in lines:
            block.append(line)
            size += len(line)
            if size >= 1 << 20:
                queues[turn].put(b''.join(block))
                block, size, turn = [], 0, (turn + 1) % lanes
                if errors:
                    break
        queues[turn].put(b''.join(block))
    finally:
        for q in queues:
            q.put(None)
        for t in threads:
            t.join()
    if errors:
        raise Failed(str(errors[0])) from errors[0]


def _index_rounds(listed: list[str]) -> list[tuple[list[str], dict]]:
    """The post-data entries in two goes: everything but the vector index, then that index alone.

    Its graph (4 GB for 1.5 million chunks) is built fast only when it fits maintenance_work_mem,
    and a parallel build keeps it in /dev/shm, 1 GB in the db container — so one process with
    6 GB of its own, as it was first built (11 minutes, devlog 188)."""
    vector = [line for line in listed if f' INDEX public {VECTOR_INDEX} ' in line]
    rounds = [([line for line in listed if line not in vector], {})]
    if vector:
        rounds.append((vector, {'options': '-c maintenance_work_mem=6GB -c max_parallel_maintenance_workers=0'}))
    return rounds


def restore(path: Path, name: str, tell=lambda _msg: None) -> dict:
    """Build the database `name` (which must not exist) from a copy, and check it."""
    manifest, started = read_manifest(path), time.monotonic()
    if exists(name):
        raise Failed(f'the database {name} exists already')
    with open(path, 'rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != manifest.get('sha256'):
            raise Failed(f'{path.name} is not the file its .json describes')
    create(name)
    try:
        _run('pg_restore', '--exit-on-error', '--no-owner', '--no-privileges', '--section=pre-data',
             f'--dbname={name}', str(path), name=name)
        tell('tables made')
        with tempfile.NamedTemporaryFile('w', suffix='.list') as toc:
            listed = _tool('pg_restore', '--list', '--section=data', str(path), name=name,
                           stdout=subprocess.PIPE, text=True).communicate()[0]
            toc.writelines(line + '\n' for line in listed.splitlines() if f' TABLE DATA public {PAGES} ' not in line)
            toc.flush()
            _run('pg_restore', '--exit-on-error', '--no-owner', '--no-privileges', '--jobs=4', '--section=data',
                 f'--use-list={toc.name}', f'--dbname={name}', str(path), name=name)
        tell(f'rows in, but for the pages ({time.monotonic() - started:.0f} s)')
        for _table, statement, data in _copied(path, f'--table={PAGES}'):
            copy_in(name, statement, data)
        tell(f'pages in ({time.monotonic() - started:.0f} s)')
        listed = _tool('pg_restore', '--list', '--section=post-data', str(path), name=name,
                       stdout=subprocess.PIPE, text=True).communicate()[0].splitlines()
        for lines, options in _index_rounds(listed):
            with tempfile.NamedTemporaryFile('w', suffix='.list') as toc:
                toc.writelines(line + '\n' for line in lines)
                toc.flush()
                _run('pg_restore', '--exit-on-error', '--no-owner', '--no-privileges', '--jobs=4',
                     '--section=post-data', f'--use-list={toc.name}', f'--dbname={name}', str(path),
                     name=name, **options)
        with connect(name, autocommit=True) as con:
            con.execute('VACUUM ANALYZE')
        tell(f'indexes made ({time.monotonic() - started:.0f} s)')
        check(name, manifest)
    except BaseException:
        with contextlib.suppress(psycopg.Error):
            drop(name)
        raise
    return {'database': name, 'documents': manifest['rows']['library_document'],
            'seconds': round(time.monotonic() - started, 1)}


def check(name: str, manifest: dict) -> None:
    """The restored database against the copy's own count, and against what it is for."""
    with connect(name) as con, con.cursor() as cur:
        rows = count_rows(cur)
        wrong = sorted(t for t in rows.keys() | manifest['rows'].keys() if rows.get(t) != manifest['rows'].get(t))
        if wrong:
            raise Failed('restored rows differ: ' + ', '.join(
                f'{t} {rows.get(t)} of {manifest["rows"].get(t)}' for t in wrong[:5]))
        cur.execute("SELECT count(*) FROM pg_index WHERE NOT indisvalid")
        if cur.fetchone()[0]:
            raise Failed('an index is not valid')
        # A page is found by its own first word, through the index.
        cur.execute("SELECT id, (regexp_match(public.pm_words(text), '[a-z]{5,}'))[1] FROM library_passage "
                    "WHERE text ~ '[a-z]{5,}' ORDER BY id LIMIT 1")
        page = cur.fetchone()
        if page and page[1]:
            cur.execute('SELECT count(*) FROM library_passage WHERE fts @@ %s::tsquery AND id = %s',
                        [f"'{page[1]}'", page[0]])
            if cur.fetchone()[0] != 1:
                raise Failed('search does not find a page by its own word')
        # The next row gets a new id, not one that is taken.
        cur.execute("SELECT pg_get_serial_sequence('public.library_document', 'id')")
        cur.execute(sql.SQL('SELECT s.last_value >= (SELECT coalesce(max(id), 0) FROM library_document) FROM {} s')
                    .format(sql.SQL(cur.fetchone()[0])))
        if not cur.fetchone()[0]:
            raise Failed('the id sequence is behind its table')


def swap(name: str, stamp: str) -> str:
    """`name` becomes the live database; the live one is kept under another name, returned.
    Refuses while anyone is connected: stop web, worker and assistant first."""
    live = _db()['NAME']
    old = f'{live}_before_{stamp}'
    with connect('postgres', autocommit=True) as con:
        busy = con.execute('SELECT count(*) FROM pg_stat_activity WHERE datname = ANY(%s) AND backend_type = %s',
                           [[live, name], 'client backend']).fetchone()[0]
        if busy:
            raise Failed(f'{busy} connections are open: stop web, worker and assistant first')
        with con.transaction():
            con.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(sql.Identifier(live), sql.Identifier(old)))
            con.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(sql.Identifier(name), sql.Identifier(live)))
    return old
