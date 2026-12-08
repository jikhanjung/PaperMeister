"""PaperMeister Sync's window (server/syncclient/pmsync/window.py), with a fake
server and a fake sync — the real ones are tested against a live server in
server/backend/tests/test_pmsync*.py."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server' / 'syncclient'))

from pmsync import config  # noqa: E402
from pmsync.client import ServerError  # noqa: E402

pytestmark = pytest.mark.ui


class FakeServer:
    known = frozenset({'alice'})

    def __init__(self, url, user):
        self.url, self.user = url, user

    def me(self):
        if self.user not in self.known:
            raise ServerError(401, {'detail': 'unknown user ID'})
        return {'id': self.user, 'server_version': '9.9.9'}

    def sources(self):
        return [{'id': 7, 'last_snapshot_at': '2026-12-08T10:00:00+09:00'}]


def report(name, **kw):
    return SimpleNamespace(source=name, items=2, uploaded=1, upload_bytes=1_000_000, failed=[], skipped=[],
                           not_local=[], summary={'items': {'added': 2, 'updated': 0, 'removed': 0}}, **kw)


@pytest.fixture
def env(tmp_path, monkeypatch, qapp):
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'data'))
    from pmsync.window import SyncWindow
    return SyncWindow, tmp_path


def wait(w, timeout=5):
    from PyQt6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while w.busy() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert not w.busy()


def logged_in(SyncWindow, **kw):
    w = SyncWindow(server_factory=FakeServer, **kw)
    w.server_edit.setText('http://paleolab/PaperMeister/')
    w.user_edit.setText('alice')
    assert w.check_login()
    return w


def test_confirm_checks_the_id_and_remembers_it(env):
    SyncWindow, _ = env
    w = SyncWindow(server_factory=FakeServer)
    w.server_edit.setText('http://paleolab/PaperMeister')
    w.user_edit.setText('mallory')
    assert not w.check_login()
    assert '등록되지 않은 ID' in w.login_label.text()
    assert config.load().user_id == ''

    w.user_edit.setText('alice')
    assert w.check_login()
    assert '9.9.9' in w.login_label.text()
    assert (config.load().server, config.load().user_id) == ('http://paleolab/PaperMeister', 'alice')


def test_sync_needs_a_login_and_a_source(env):
    SyncWindow, tmp_path = env
    w = SyncWindow(server_factory=FakeServer)
    assert not w.sync_btn.isEnabled()
    w = logged_in(SyncWindow)
    assert not w.sync_btn.isEnabled()          # no sources yet
    assert w.add_folder(str(tmp_path))
    assert w.sync_btn.isEnabled()


def test_sources_are_listed_saved_and_removed(env):
    SyncWindow, tmp_path = env
    w = logged_in(SyncWindow, ask=lambda *a: True)
    assert w.add_folder(str(tmp_path), 'Papers')
    assert [s.name for s in config.load().sources] == ['Papers']
    assert w.tree.topLevelItem(0).text(1) == '폴더'

    w.tree.setCurrentItem(w.tree.topLevelItem(0))
    w.remove_selected()
    assert config.load().sources == [] and w.tree.topLevelItemCount() == 0


def test_a_sync_runs_off_the_gui_thread_and_logs(env):
    SyncWindow, tmp_path = env
    calls = []

    def fake_sync(server, src, cache, *, allow_mass_removal, progress):
        progress('scanned', items=2)
        progress('uploaded', done=1, total=1, name='a.pdf')
        src.server_id = 7
        calls.append((src.name, allow_mass_removal))
        return report(src.name)

    w = logged_in(SyncWindow, sync_fn=fake_sync)
    w.add_folder(str(tmp_path), 'Papers')
    w.start_sync()
    assert not w.sync_btn.isEnabled()          # busy
    wait(w)
    assert calls == [('Papers', False)]
    assert '올림 1 (1.0 MB)' in w.log.toPlainText()
    assert w.status_label.text() == '끝'
    assert config.load().source('Papers').server_id == 7
    assert w.tree.topLevelItem(0).text(3) != '—'      # last sync from the server


def test_a_mass_removal_is_asked_about_and_resent_only_if_allowed(env):
    SyncWindow, tmp_path = env
    calls, answers = [], []

    def fake_sync(server, src, cache, *, allow_mass_removal, progress):
        calls.append(allow_mass_removal)
        if not allow_mass_removal:
            raise ServerError(409, {'error': 'mass_removal', 'detail': '...', 'removing': 9, 'live': 10})
        return report(src.name)

    def ask(title, text):
        answers.append(title)
        return True

    w = logged_in(SyncWindow, sync_fn=fake_sync, ask=ask)
    w.add_folder(str(tmp_path), 'Papers')
    w.start_sync()
    wait(w)
    wait(w)                                     # the resend
    assert calls == [False, True] and answers == ['많이 지우는 동기화']

    calls.clear()
    w.ask = lambda *a: False
    w.start_sync()
    wait(w)
    assert calls == [False]                     # declined: not resent
    assert '10개 중 9개' in w.log.toPlainText()
