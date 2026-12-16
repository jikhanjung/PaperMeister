"""PostgreSQL copies and the way back (library/pgbackup.py). Needs PostgreSQL and a pg_dump of
its version: CI has both."""
import importlib.util
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from library import backup, fulltext
from library.models import Document, Figure, FigureEntry, Passage


def _tools():
    if connection.vendor != 'postgresql':
        return False
    return os.environ.get('PMSERVER_TEST_PG_TOOLS') == '1' or shutil.which('pg_dump') is not None


pytestmark = pytest.mark.skipif('not _tools()', reason='needs PostgreSQL and pg_dump')
TRICKY = 'Back\\slash, tab\there, a line\nCOPY public.library_passage (id) FROM stdin;\n\\.\n삼엽충 Šnajdr \\N'


@pytest.fixture
def library(transactional_db, settings, tmp_path, client):
    from django.contrib.auth import get_user_model
    settings.PMSERVER_BACKUP_DIR = tmp_path / 'backup'
    client.force_login(get_user_model().objects.create_user('alice'))       # a session in the DB
    for n in range(3):
        doc = Document.objects.create(sha256=f'{n:064x}', md5=f'{n:032x}', size=1, title=f'Trilobites {n}')
        Passage.objects.bulk_create([Passage(document=doc, page=p, text=f'{TRICKY} number{n}x{p}') for p in range(40)])
    fig = Figure.objects.create(document=doc, page=0, bbox_page_1000='[0, 0, 9, 9]', caption='Olenellus')
    FigureEntry.objects.create(figure=fig, order=0, label='a', description='cranidium')
    yield doc
    from library import pgbackup
    with pgbackup.connect('postgres', autocommit=True) as con:
        for (name,) in con.execute("SELECT datname FROM pg_database WHERE datname LIKE 'pmtest%'").fetchall():
            pgbackup.drop(name)


def status(kind):
    return json.loads((backup.backup_dir() / backup.STATUS).read_text())[kind]


def rows(database, query):
    from library import pgbackup
    with pgbackup.connect(database) as con:
        return con.execute(query).fetchall()


def test_a_copy_comes_back_as_it_was(library):
    from library import pgbackup
    copy = Path(backup.run('hourly')['file'])
    manifest = pgbackup.read_manifest(copy)
    assert copy.suffix == '.dump' and manifest['rows']['library_passage'] == 120 and status('hourly')['ok']
    assert manifest['rows']['django_session'] == 0 and rows(None, 'SELECT count(*) FROM django_session') == [(1,)]
    assert sorted(p.name for p in copy.parent.iterdir()) == [copy.name, copy.name + '.json']

    Passage.objects.all().delete()                  # the accident
    call_command('restore_db', str(copy), into='pmtest_back')
    texts = rows('pmtest_back', 'SELECT text FROM library_passage ORDER BY id')
    assert len(texts) == 120 and texts[0][0] == f'{TRICKY} number0x0'
    found = "SELECT count(*) FROM library_passage WHERE fts @@ (SELECT '''number2x7'''::tsquery)"
    assert rows('pmtest_back', found) == [(1,)]
    assert rows('pmtest_back', 'SELECT count(*) FROM django_session') == [(0,)]
    assert Passage.objects.count() == 0             # the live database was not touched


def test_a_rehearsal_leaves_nothing_behind_and_is_watched(library, settings):
    backup.run('hourly')
    assert backup.health()[0]['rehearsal'] == 'never'
    call_command('restore_db')
    assert status('rehearsal')['ok'] and status('rehearsal')['documents'] == 3
    assert backup.health()[0]['rehearsal']['ok']
    assert rows('postgres', "SELECT count(*) FROM pg_database WHERE datname = 'pmserver_rehearsal'") == [(0,)]


def test_a_copy_cut_short_or_changed_does_not_pass(library, monkeypatch):
    from library import pgbackup
    copy = Path(backup.run('manual')['file'])
    real = pgbackup.dump

    def cut(target):
        manifest = real(target)
        target.write_bytes(target.read_bytes()[:-400])
        return manifest
    monkeypatch.setattr(pgbackup, 'dump', cut)
    with pytest.raises(CommandError, match='nothing pruned'):
        call_command('backup_db')
    assert (backup.backup_dir() / backup.FLAG).exists() and not status('hourly')['ok']

    monkeypatch.setattr(pgbackup, 'dump', lambda t: (m := real(t), m['rows'].update(library_figure=2))[0])
    with pytest.raises(CommandError, match='library_figure 1 of 2'):
        call_command('backup_db')

    with open(copy, 'ab') as f:
        f.write(b'x')
    with pytest.raises(CommandError, match='not the file'):
        call_command('restore_db', str(copy), into='pmtest_bad')
    assert not pgbackup.exists('pmtest_bad')


def test_a_restore_that_fails_leaves_no_half_database(library, monkeypatch):
    from library import pgbackup
    copy = backup.run('manual')['file']
    monkeypatch.setattr(pgbackup, 'check', lambda *a: (_ for _ in ()).throw(pgbackup.Failed('no')))
    with pytest.raises(CommandError, match='restore FAILED: no'):
        call_command('restore_db', copy, into='pmtest_half')
    assert not pgbackup.exists('pmtest_half')
    with pytest.raises(pgbackup.Failed, match='not the live'):
        pgbackup.drop(connection.settings_dict['NAME'])


def test_the_restored_database_takes_the_live_ones_name(library, settings):
    """With databases of its own: the test runner's is not to be renamed."""
    from library import pgbackup
    copy = Path(backup.run('manual')['file'])
    pgbackup.restore(copy, 'pmtest_live')
    pgbackup.restore(copy, 'pmtest_new')
    real = settings.DATABASES['default']['NAME']
    settings.DATABASES['default']['NAME'] = 'pmtest_live'
    try:
        with pgbackup.connect('pmtest_live'), pytest.raises(pgbackup.Failed, match='connections are open'):
            pgbackup.swap('pmtest_new', 'x')
        with pgbackup.connect('pmtest_new', autocommit=True) as con:
            con.execute("UPDATE library_document SET title = 'the new one'")
        assert pgbackup.swap('pmtest_new', 'now') == 'pmtest_live_before_now'
    finally:
        settings.DATABASES['default']['NAME'] = real
    assert rows('pmtest_live', 'SELECT DISTINCT title FROM library_document') == [('the new one',)]
    assert rows('pmtest_live_before_now', 'SELECT count(DISTINCT title) FROM library_document') == [(3,)]


def test_the_nas_gets_the_archive_and_its_counts(library, tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'deploy' / 'host' / 'offsite_backup.py'
    if not path.exists():
        pytest.skip('host scripts are not in the image (tested from the repository)')
    spec = importlib.util.spec_from_file_location('offsite_backup', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.subprocess, 'run', lambda *a, **k: type('R', (), {'returncode': 0})())
    nas = tmp_path / 'nas'
    args = ['--backup-dir', str(backup.backup_dir()), '--nas', str(nas), '--prune']
    copy = Path(backup.run('hourly')['file'])
    assert mod.main(args) == 0 and mod.main(args) == 0
    day = datetime.now(UTC).astimezone().strftime('%Y%m%d')
    assert sorted(p.name for p in (nas / 'db').iterdir()) == [
        f'pmserver_{day}.2.dump', f'pmserver_{day}.2.dump.json', f'pmserver_{day}.dump', f'pmserver_{day}.dump.json']
    call_command('restore_db', str(nas / 'db' / f'pmserver_{day}.dump'), into='pmtest_nas')
    copy.write_bytes(copy.read_bytes()[:-1])
    assert mod.main(args) == 1
    assert 'differs' in json.loads((backup.backup_dir() / backup.OFFSITE_STATUS).read_text())['offsite']['error']


def test_search_after_changes_made_in_lanes(library):
    """copy_in takes the rows out of order: the index still finds every one."""
    assert len(fulltext.passages(fulltext.read('삼엽충'), 999)) == 120


@pytest.mark.parametrize('lines', [[b'1\tnot a number\n'], [b'1\tnot a number\n' * 100_000] * 40])
def test_a_refused_row_is_an_error_not_a_wait(library, lines):
    """PostgreSQL may say so only once the last row is sent."""
    from library import pgbackup
    with pytest.raises(pgbackup.Failed, match='invalid input'):
        pgbackup.copy_in(None, b'COPY library_passage (document_id, page) FROM STDIN', iter(lines), 2)
