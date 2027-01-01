"""Verified backups and what /healthz makes of them (library/backup.py)."""
import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from django.core.management import CommandError, call_command

from library import backup


@pytest.fixture
def live(tmp_path, settings, monkeypatch):
    """A small WAL database standing in for the live one, with a backup dir beside it: the
    SQLite side, whatever the tests run on (PostgreSQL's is test_pgbackup.py)."""
    monkeypatch.setattr(backup, 'on_postgres', lambda: False)
    db = tmp_path / 'db' / 'pmserver.sqlite3'
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE library_document (id INTEGER PRIMARY KEY, title TEXT)')
    con.executemany('INSERT INTO library_document (title) VALUES (?)', [('a',), ('b',)])
    con.commit()
    settings.DATABASE_PATH = db
    settings.PMSERVER_BACKUP_DIR = db.parent / 'backup'
    yield con
    con.close()


def status():
    return json.loads((backup.backup_dir() / backup.STATUS).read_text())


def test_a_backup_is_one_checked_file(live):
    r = backup.run('hourly')
    copy = backup.backup_dir() / 'hourly' / os.path.basename(r['file'])
    assert copy.exists() and r['ok'] and r['documents'] == 2
    assert not list(copy.parent.glob('*.partial')) and not list(copy.parent.glob('*-wal'))
    con = sqlite3.connect(copy)
    assert con.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
    assert status()['hourly']['ok'] is True


def test_rotation_keeps_the_newest_by_time(live):
    folder = backup.backup_dir() / 'hourly'
    folder.mkdir(parents=True)
    for i in range(5):                                  # names sort the other way round
        p = folder / f'pmserver_9999_{i}.sqlite3'
        p.write_text('x')
        os.utime(p, (1000 + i, 1000 + i))
    r = backup.run('hourly', keep=3)
    left = sorted(p.name for p in folder.glob('pmserver_*.sqlite3'))
    assert len(left) == 3 and os.path.basename(r['file']) in left
    assert 'pmserver_9999_4.sqlite3' in left and 'pmserver_9999_3.sqlite3' in left


def test_a_failed_check_prunes_nothing_and_raises_the_flag(live):
    folder = backup.backup_dir() / 'hourly'
    folder.mkdir(parents=True)
    for i in range(3):
        (folder / f'pmserver_old_{i}.sqlite3').write_text('x')
    live.execute('DELETE FROM library_document')        # the invariant fails on the copy
    live.commit()
    with pytest.raises(CommandError, match='nothing pruned'):
        call_command('backup_db', keep=1)
    assert len(list(folder.glob('pmserver_old_*'))) == 3
    assert len(list(folder.glob('*_INTEGRITY_FAIL.corrupt'))) == 1
    assert (backup.backup_dir() / backup.FLAG).exists()
    assert status()['hourly']['ok'] is False


def test_manual_copies_carry_a_note_and_are_not_rotated(live):
    for _ in range(3):
        r = backup.run('manual', note='before import!')
    assert r['file'].endswith('_before-import-.sqlite3') and r['pruned'] == []


def _beat():
    from django.utils import timezone

    from pipeline.models import WorkerHeartbeat
    from pmserver.version import __version__
    WorkerHeartbeat.objects.create(name=WorkerHeartbeat.PIPELINE, state='running', beat_at=timezone.now(),
                                   version=__version__, pid=1, host='t')


@pytest.mark.django_db
def test_healthz_watches_backups_where_they_are_expected(live, client, settings):
    _beat()
    assert 'backup' not in client.get('/healthz').json()          # not expected: not looked at
    settings.PMSERVER_EXPECT_BACKUPS = True
    body = client.get('/healthz').json()
    assert body['status'] == 'degraded' and set(body['backup']['problems']) == {'hourly_never', 'offsite_never'}

    backup.run('hourly')
    backup.write_status(backup.OFFSITE_STATUS, {'offsite': {'ok': True, 'at': datetime.now(UTC).isoformat()}})
    assert client.get('/healthz').json()['status'] == 'ok'

    stale = (datetime.now(UTC) - timedelta(hours=3)).isoformat()
    backup.write_status(backup.STATUS, {'hourly': {**status()['hourly'], 'at': stale}})
    assert client.get('/healthz').json()['backup']['problems'] == ['hourly_stale']

    backup.run('hourly')
    (backup.backup_dir() / backup.FLAG).write_text('x')             # stays until a person removes it
    assert client.get('/healthz').json()['backup']['problems'] == ['integrity_fail_flag']


def test_the_nas_keeps_copies_by_age():
    import importlib.util
    from datetime import date
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'deploy' / 'host' / 'offsite_backup.py'
    if not path.exists():
        pytest.skip('host scripts are not in the image (tested from the repository)')
    spec = importlib.util.spec_from_file_location('offsite_backup', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    today = date(2026, 12, 8)
    names = [f'pmserver_{(today - timedelta(days=i)).strftime("%Y%m%d")}.sqlite3' for i in range(120)]
    names += ['pmserver_20261208.2.sqlite3', 'notes.txt']
    kept = set(names) - set(mod.to_prune(names, today))
    assert {f'pmserver_{(today - timedelta(days=i)).strftime("%Y%m%d")}.sqlite3' for i in range(8)} <= kept
    assert 'pmserver_20261208.2.sqlite3' in kept and 'notes.txt' in kept
    assert len(kept) == 19                     # 8 days + weeks to 30 days + months, + .2 + notes


def test_a_restore_builds_the_vector_index_alone():
    from library import pgbackup
    other = '3310; 1259 17001 INDEX public library_passage_fts pmserver'
    vector = f'3311; 1259 17002 INDEX public {pgbackup.VECTOR_INDEX} pmserver'
    (first, plain), (second, own) = pgbackup._index_rounds([';', other, vector])
    assert first == [';', other] and plain == {}
    assert second == [vector] and 'max_parallel_maintenance_workers=0' in own['options']
    assert len(pgbackup._index_rounds([other])) == 1          # a copy from before the index
