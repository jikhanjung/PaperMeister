"""PaperMeister Sync against a live server — S2's finish line for a folder:
a second sync uploads nothing, moving/renaming a file redoes nothing, a removed
folder's collection disappears."""
import shutil

import pytest
from django.core.management import call_command

from library.models import Collection, Document, ItemFile
from pmsync import config
from pmsync.cli import main

from .conftest import make_pdf


@pytest.fixture
def pmsync(live_server, transactional_db, tmp_path, monkeypatch, settings):
    settings.PMSERVER_DATA_DIR = tmp_path / 'server-data'
    call_command('adduser', 'alice', verbosity=0)
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'cache'))
    assert main(['login', '--server', live_server.url, '--user', 'alice']) == 0
    return main


@pytest.fixture
def papers(tmp_path):
    root = tmp_path / 'papers'
    (root / 'Trilobites' / 'Cambrian').mkdir(parents=True)
    (root / 'Brachiopods').mkdir()
    (root / '.hidden').mkdir()
    (root / 'Trilobites' / 'Cambrian' / 'kim2020.pdf').write_bytes(make_pdf(3, 'kim'))
    (root / 'Trilobites' / 'lee2019.pdf').write_bytes(make_pdf(1, 'lee'))
    (root / 'Brachiopods' / 'park2018.PDF').write_bytes(make_pdf(2, 'park'))
    (root / 'notes.txt').write_text('not a pdf')
    (root / '.hidden' / 'secret.pdf').write_bytes(make_pdf(1, 'hidden'))
    return root


def run(pmsync, *argv) -> str:
    assert pmsync(list(argv)) == 0


def test_a_folder_syncs_and_a_second_run_uploads_nothing(pmsync, papers, capsys):
    run(pmsync, 'add-folder', str(papers), '--name', 'Papers')
    run(pmsync, 'sync')
    out = capsys.readouterr().out
    assert 'uploaded 3' in out
    assert Document.objects.count() == 3 and ItemFile.objects.filter(document=None).count() == 0
    assert sorted(Collection.objects.values_list('key', flat=True)) == \
        ['/', 'Brachiopods', 'Trilobites', 'Trilobites/Cambrian']        # "/": the folder itself
    assert Collection.objects.get(key='Trilobites/Cambrian').parent.key == 'Trilobites'
    assert Collection.objects.get(key='Trilobites').parent.key == '/'
    assert Collection.objects.get(key='/').name == 'Papers'
    assert config.load().source('Papers').server_id is not None

    run(pmsync, 'sync')
    out = capsys.readouterr().out
    assert 'uploaded 0' in out and '(+0 ~0 -0)' in out
    assert 'hash cache: 3 known, 0 hashed' in out


def test_moving_and_renaming_redo_nothing(pmsync, papers, capsys):
    run(pmsync, 'add-folder', str(papers), '--name', 'Papers')
    run(pmsync, 'sync')
    docs = set(Document.objects.values_list('pk', flat=True))
    (papers / 'Brachiopods' / 'park2018.PDF').rename(papers / 'Trilobites' / 'Park 2018 renamed.pdf')
    capsys.readouterr()

    run(pmsync, 'sync')
    out = capsys.readouterr().out
    assert 'uploaded 0' in out and '(+1 ~0 -1)' in out
    assert set(Document.objects.values_list('pk', flat=True)) == docs


def test_a_removed_folder_disappears_as_a_collection(pmsync, papers, live_server, capsys):
    run(pmsync, 'add-folder', str(papers), '--name', 'Papers')
    run(pmsync, 'sync')
    shutil.rmtree(papers / 'Brachiopods')
    run(pmsync, 'sync')
    assert Collection.objects.get(key='Brachiopods').removed_at is not None
    run(pmsync, 'status')
    assert '2 items, 3 collections, 2/2 files on the server' in capsys.readouterr().out


def test_dry_run_changes_nothing(pmsync, papers, capsys):
    run(pmsync, 'add-folder', str(papers), '--name', 'Papers')
    run(pmsync, 'sync', '--dry-run')
    assert 'would upload 3 (dry run)' in capsys.readouterr().out
    assert Document.objects.count() == 0


def test_an_unknown_id_cannot_log_in(live_server, transactional_db, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    assert main(['login', '--server', live_server.url, '--user', 'nobody']) == 1
    assert 'server: 401: unknown user ID' in capsys.readouterr().err
    assert not (tmp_path / 'cfg' / 'preferences.json').exists()


def test_an_unreachable_server_is_one_line_not_a_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    assert main(['login', '--server', 'http://no-such-host.invalid', '--user', 'alice']) == 1
    err = capsys.readouterr().err
    assert err.startswith('cannot reach the server: ConnectionError') and 'Traceback' not in err
