"""The Rust PaperMeister Sync (server/syncclient-rs, devlog 20261221_P01) against a live
server — the same cases as test_pmsync.py, run through its `pmsync` program, and the
two clients taking over from each other: the same preferences, hash cache and records.

Runs when PMSYNC_RS_BIN names the built program (the pmsync-rs workflow sets it); skipped
otherwise, so the server's own test run does not need a Rust toolchain."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from django.core.management import call_command

from library import api
from library.models import Collection, Document, Item, ItemFile
from pmsync import config
from pmsync.cli import main as py_main

from .conftest import make_pdf

BIN = os.environ.get('PMSYNC_RS_BIN', '')
# Set but wrong is a failure, not a skip: the workflow must not pass by running nothing.
pytestmark = pytest.mark.skipif(not BIN, reason='PMSYNC_RS_BIN: no Rust pmsync built')


@pytest.fixture
def env(live_server, transactional_db, tmp_path, monkeypatch, settings):
    settings.PMSERVER_DATA_DIR = tmp_path / 'server-data'
    call_command('adduser', 'alice', verbosity=0)
    # Both clients read these: the Rust one from its environment, the Python one in-process.
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'cache'))
    return live_server


def rs(*argv, ok=True, **extra_env) -> subprocess.CompletedProcess:
    proc = subprocess.run([BIN, *argv], capture_output=True, text=True, timeout=120,
                          env={**os.environ, **extra_env})
    if ok:
        assert proc.returncode == 0, proc.stderr
    return proc


@pytest.fixture
def logged_in(env):
    out = rs('login', '--server', env.url, '--user', 'alice').stdout
    assert out.startswith(f'alice on {env.url} (server ') and out.endswith(')\n')
    return env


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


@pytest.fixture
def snapshots(monkeypatch):
    """Every snapshot the server took, as its payload."""
    seen, real = [], api.apply_snapshot

    def spy(source, payload):
        seen.append(payload)
        return real(source, payload)
    monkeypatch.setattr(api, 'apply_snapshot', spy)
    return seen


def test_a_folder_syncs_and_a_second_run_uploads_nothing(logged_in, papers):
    rs('add-folder', str(papers), '--name', 'Papers')
    out = rs('sync').stdout
    assert 'uploaded 3' in out and '(+3 ~0 -0)' in out
    assert Document.objects.count() == 3 and ItemFile.objects.filter(document=None).count() == 0
    assert sorted(Collection.objects.values_list('key', flat=True)) == \
        ['/', 'Brachiopods', 'Trilobites', 'Trilobites/Cambrian']
    assert Collection.objects.get(key='Trilobites/Cambrian').parent.key == 'Trilobites'
    assert Collection.objects.get(key='/').name == 'Papers'
    assert config.load().source('Papers').server_id is not None

    out = rs('sync').stdout
    assert 'uploaded 0' in out and '(+0 ~0 -0)' in out
    assert 'hash cache: 3 known, 0 hashed' in out


def test_moving_and_renaming_redo_nothing(logged_in, papers):
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    docs = set(Document.objects.values_list('pk', flat=True))
    (papers / 'Brachiopods' / 'park2018.PDF').rename(papers / 'Trilobites' / 'Park 2018 renamed.pdf')
    out = rs('sync').stdout
    assert 'uploaded 0' in out and '(+1 ~0 -1)' in out
    assert set(Document.objects.values_list('pk', flat=True)) == docs


def test_a_removed_folder_disappears_as_a_collection(logged_in, papers):
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    shutil.rmtree(papers / 'Brachiopods')
    rs('sync')
    assert Collection.objects.get(key='Brachiopods').removed_at is not None
    assert '2 items, 3 collections, 2/2 files on the server' in rs('status').stdout


def test_dry_run_changes_nothing(logged_in, papers):
    rs('add-folder', str(papers), '--name', 'Papers')
    assert 'would upload 3 (dry run)' in rs('sync', '--dry-run').stdout
    assert Document.objects.count() == 0


def test_an_unknown_id_cannot_log_in(env, tmp_path):
    proc = rs('login', '--server', env.url, '--user', 'nobody', ok=False)
    assert proc.returncode == 1
    assert 'server: 401: unknown user ID' in proc.stderr
    assert not (tmp_path / 'cfg' / 'preferences.json').exists()


def test_an_unreachable_server_is_one_line(tmp_path, monkeypatch):
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    proc = rs('login', '--server', 'http://no-such-host.invalid', '--user', 'alice', ok=False)
    assert proc.returncode == 1
    assert proc.stderr.startswith('cannot reach the server: ConnectionError') and proc.stderr.count('\n') == 1


def test_a_big_source_goes_in_pieces_then_whole(logged_in, papers, snapshots):
    rs('add-folder', str(papers), '--name', 'Papers')
    out = rs('sync', PMSYNC_PARTIAL_ITEMS='1').stdout
    assert [(bool(s.get('partial')), len(s['items'])) for s in snapshots] == \
        [(True, 1), (True, 1), (True, 1), (False, 3)]
    assert 'uploaded 3' in out and '(+3 ~0 -0)' in out
    assert ItemFile.objects.filter(document=None).count() == 0

    (papers / 'Trilobites' / 'lee2019.pdf').unlink()
    snapshots.clear()
    out = rs('sync', PMSYNC_PARTIAL_ITEMS='1').stdout
    assert [(bool(s.get('partial')), len(s['items'])) for s in snapshots] == [(True, 1), (True, 1), (False, 2)]
    assert '(+0 ~0 -1)' in out
    assert Item.objects.live().count() == 2


def test_an_old_server_takes_the_whole_in_one_request(logged_in, papers, snapshots, monkeypatch):
    monkeypatch.setattr(api, 'SYNC_PROTOCOLS', (1,))
    rs('add-folder', str(papers), '--name', 'Papers')
    out = rs('sync', PMSYNC_PARTIAL_ITEMS='1').stdout
    assert [(bool(s.get('partial')), len(s['items'])) for s in snapshots] == [(False, 3)]   # 426 before apply
    assert '(+3 ~0 -0)' in out
    assert Document.objects.count() == 3


def test_a_removed_source_is_registered_again(logged_in, papers):
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    first = config.load().source('Papers').server_id
    prefs = json.loads((Path(os.environ['PMSYNC_CONFIG_DIR']) / 'preferences.json').read_text())
    prefs['sources'][0]['server_id'] = 99999                    # an id the server does not know
    (Path(os.environ['PMSYNC_CONFIG_DIR']) / 'preferences.json').write_text(json.dumps(prefs))
    assert '(+0 ~0 -0)' in rs('sync').stdout
    assert config.load().source('Papers').server_id == first


# ── taking over from the Python client (an update from 0.5) and back ──────────────────

def test_rust_carries_on_from_python(env, papers, snapshots):
    assert py_main(['login', '--server', env.url, '--user', 'alice']) == 0
    assert py_main(['add-folder', str(papers), '--name', 'Papers']) == 0
    assert py_main(['sync']) == 0
    source_id = config.load().source('Papers').server_id
    sent_dir = Path(os.environ['PMSYNC_DATA_DIR']) / 'sent'
    py_sent = {p.name: json.loads(p.read_text()) for p in sent_dir.iterdir()}

    out = rs('sync').stdout
    assert 'hash cache: 3 known, 0 hashed' in out                 # Python's hash cache, read as it is
    assert '(+0 ~0 -0)' in out and 'uploaded 0' in out
    assert config.load().source('Papers').server_id == source_id  # no new source
    # The same snapshot from both, and the same record of what was sent.
    assert _normal(snapshots[1]) == _normal(snapshots[0])
    assert {p.name: json.loads(p.read_text()) for p in sent_dir.iterdir()} == py_sent


def test_python_carries_on_from_rust(logged_in, papers, snapshots, capsys):
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    assert py_main(['sync']) == 0
    out = capsys.readouterr().out
    assert 'hash cache: 3 known, 0 hashed' in out and '(+0 ~0 -0)' in out
    assert _normal(snapshots[1]) == _normal(snapshots[0])


def _normal(payload: dict) -> dict:
    """What the two clients must agree on (key order aside)."""
    return {k: payload.get(k) for k in ('source_version', 'collections', 'items', 'allow_mass_removal', 'partial')}
