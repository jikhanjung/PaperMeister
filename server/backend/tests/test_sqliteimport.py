"""SQLite to PostgreSQL (library/sqliteimport.py). Needs PostgreSQL; the source is a real
SQLite database made by the same migrations."""
import sqlite3

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from library import sqliteimport

pytestmark = pytest.mark.skipif("__import__('django.db').db.connection.vendor != 'postgresql'",
                                reason='needs PostgreSQL')
TEXT = 'Back\\slash \\N, tab\there,\r\nline \\.\n\v\f\b 삼엽충 Šnajdr 𝛼'


@pytest.fixture(scope='module')
def template(tmp_path_factory, django_db_setup, django_db_blocker):
    path = tmp_path_factory.mktemp('src') / 'empty.sqlite3'
    with django_db_blocker.unblock(), sqliteimport.alias(
            'src', ENGINE='django.db.backends.sqlite3', NAME=str(path), OPTIONS={}) as a:
        call_command('migrate', database=a, verbosity=0)
    return path


@pytest.fixture
def source(template, tmp_path, django_db_blocker):
    """Not the `db` fixture: it lets a test reach no database but the configured one."""
    from library import pgbackup
    path = tmp_path / 'pmserver.sqlite3'
    con = sqlite3.connect(template)
    copy = sqlite3.connect(path)
    con.backup(copy)
    con.close()
    copy.close()
    with django_db_blocker.unblock():
        yield path
        connection.close()
    with pgbackup.connect('postgres', autocommit=True) as pg:
        for (name,) in pg.execute("SELECT datname FROM pg_database WHERE datname LIKE 'pmtest%'").fetchall():
            pgbackup.drop(name)


def insert(path, table, **values):
    """A row with every NOT NULL column filled, as SQLite would hold it."""
    con = sqlite3.connect(path)
    row = {}
    for _, name, kind, notnull, _default, pk in con.execute(f'PRAGMA table_info({table})'):
        kind = kind.lower()
        if notnull and not pk:
            row[name] = ('2026-12-16 05:32:57.120000' if 'date' in kind else 0 if 'int' in kind or 'bool' in kind
                         or 'real' in kind else '[]' if name.endswith('_json') else '')
    row.update(values)
    cur = con.execute(f'INSERT INTO {table} ({",".join(row)}) VALUES ({",".join("?" * len(row))})', list(row.values()))
    con.commit()
    con.close()
    return cur.lastrowid


def rows(database, query):
    from library import pgbackup
    with pgbackup.connect(database) as con:
        return con.execute(query).fetchall()


def fill(path):
    doc = insert(path, 'library_document', id=7, sha256='a' * 64, md5='b' * 32, title='Trilobites', page_count=3)
    for page in range(5):
        insert(path, 'library_passage', document_id=doc, page=page, text=f'{TEXT} page{page}x')
    insert(path, 'library_passage', document_id=doc, page=9, text='a\x00b nul')
    insert(path, 'library_infoextraction', document_id=doc,
           authors_json='["Li\\u0000u", {"n": 1.0, "e": 1e3, "f": 0.1, "\\\\u0000": "\\u00e9\\n"}]')
    insert(path, 'library_reference', citing_id=doc, match_score=1.0)
    insert(path, 'library_reference', citing_id=doc, match_score=1e-05)
    return doc


def test_every_row_comes_over(source):
    fill(source)
    con = sqlite3.connect(source)                       # a document that was deleted
    con.execute("UPDATE sqlite_sequence SET seq = 900 WHERE name = 'library_document'")
    con.commit()
    con.close()
    report = sqliteimport.run(source, 'pmtest_a')
    assert report['rows']['library_passage'] == 6 and report['nuls'] == {'library_passage': 1}
    assert rows('pmtest_a', 'SELECT text FROM library_passage ORDER BY page') == [
        *((f'{TEXT} page{p}x',) for p in range(5)), ('ab nul',)]
    assert rows('pmtest_a', 'SELECT authors_json FROM library_infoextraction') == [
        (['Liu', {'n': 1.0, 'e': 1000, 'f': 0.1, '\\u0000': 'é\n'}],)]
    assert rows('pmtest_a', "SELECT count(*) FROM library_passage WHERE fts @@ '''page3x'''::tsquery") == [(1,)]
    assert rows('pmtest_a', "SELECT nextval(pg_get_serial_sequence('library_document', 'id'))") == [(901,)]
    schema = ("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' "
              "UNION ALL SELECT conname || pg_get_constraintdef(oid) FROM pg_constraint ORDER BY 1")
    assert rows('pmtest_a', schema) == rows(None, schema)       # as migrations alone make it


def test_a_row_that_changed_on_the_way_fails_the_import(source, monkeypatch):
    from library import pgbackup
    fill(source)
    real = pgbackup.copy_in

    def lossy(name, statement, lines, lanes=1):
        real(name, statement, (ln.replace(b'page3x', b'page4x') for ln in lines), lanes)
    monkeypatch.setattr(pgbackup, 'copy_in', lossy)
    with pytest.raises(CommandError, match='not the same as the source: library_passage'):
        call_command('import_sqlite', str(source), into='pmtest_b')
    assert not pgbackup.exists('pmtest_b')


def test_a_row_that_points_nowhere_fails_the_import(source):
    from library import pgbackup
    insert(source, 'library_passage', document_id=12345, page=0, text='orphan')
    with pytest.raises(CommandError, match='foreign key'):
        call_command('import_sqlite', str(source), into='pmtest_c')
    assert not pgbackup.exists('pmtest_c')


def test_it_takes_the_configured_name_only_from_an_empty_database(source, settings):
    from library import pgbackup
    fill(source)
    db = settings.DATABASES['default']
    real = db['NAME']
    pgbackup.create('pmtest_live')
    db['NAME'] = 'pmtest_live'
    try:
        assert sqliteimport.run(source)['database'] == 'pmtest_live'
        with pytest.raises(pgbackup.Failed, match='has data in it'):
            sqliteimport.run(source)
    finally:
        db['NAME'] = real
    assert rows('pmtest_live', 'SELECT id, title FROM library_document') == [(7, 'Trilobites')]
    assert not pgbackup.exists('pmtest_live_importing')


def test_a_file_in_use_or_of_another_version_is_refused(source):
    from library import pgbackup
    con = sqlite3.connect(source)
    con.execute("DELETE FROM django_migrations WHERE app = 'library' AND name LIKE '0017%'")
    con.commit()
    con.close()
    with pytest.raises(pgbackup.Failed, match='same migrations .library.0017'):
        sqliteimport.run(source, 'pmtest_d')
    source.with_name(source.name + '-wal').write_bytes(b'x')
    with pytest.raises(pgbackup.Failed, match='in use'):
        sqliteimport.run(source, 'pmtest_d')
    assert connection.vendor == 'postgresql' and not pgbackup.exists('pmtest_d')
