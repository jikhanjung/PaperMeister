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
    from pmsync import i18n
    monkeypatch.setattr(i18n, 'system_language', lambda: 'ko')   # these tests read the Korean text
    i18n.set_language('ko')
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
        progress('uploaded', done=1, total=1, name='a.pdf', size=1_000_000, sent=1_000_000, elapsed=0.5)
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



class SyncingServer(FakeServer):
    """Enough of the server for sync_source: register, take a snapshot, say both files are missing."""
    def register_source(self, kind, name, external_id):
        return {'id': 3}

    def snapshot(self, source_id, snap):
        missing = [{'item': it['key'], 'key': f['key'], 'filename': f['filename'], 'md5': f['md5'],
                    'sha256': f['sha256'], 'size': f['size']} for it in snap['items'] for f in it['files']]
        zero = {'added': 0, 'updated': 0, 'removed': 0, 'revived': 0}
        return {'collections': dict(zero, added=1), 'items': dict(zero, added=2, unchanged=0),
                'files': dict(zero, added=2, linked=0, missing=2), 'missing': missing}

    def put_blob(self, sha256, path):
        return {}


def test_a_real_sync_logs_each_step(env):
    SyncWindow, tmp_path = env
    papers = tmp_path / 'papers'
    (papers / 'sub').mkdir(parents=True)
    (papers / 'a.pdf').write_bytes(b'%PDF-1.4 a' * 1000)
    (papers / 'sub' / 'b.pdf').write_bytes(b'%PDF-1.4 b' * 2000)
    w = SyncWindow(server_factory=SyncingServer)
    w.server_edit.setText('http://x/PaperMeister')
    w.user_edit.setText('alice')
    assert w.check_login()
    w.add_folder(str(papers), 'Papers')
    w.start_sync()
    wait(w)
    log = w.log.toPlainText()
    for expected in ('읽는 중:', '해시 계산 1개째', '읽음: 항목 2, 파일 2 (새로 해시 2, 캐시 0)',
                     '서버에 새 소스로 등록 (id 3)', '서버에 없는 파일 2', '올리기 시작: 2개',
                     '[1/2]', '[2/2]', '걸린 시간'):
        assert expected in log, log
    assert w.status_label.text() == '끝'


def test_progress_text_status_line_has_rate_and_time_left():
    from pmsync.window import progress_text
    line, status = progress_text('P', 'uploaded', {'done': 1, 'total': 4, 'name': 'a.pdf', 'size': 2e6,
                                                    'sent': 2e6, 'elapsed': 1.0})
    assert line == '  [1/4] a.pdf (2.0 MB)'
    assert '2.0 MB/s' in status and '남은 시간 약 0:03' in status


def test_an_unexpected_error_is_logged_and_the_window_survives(env):
    SyncWindow, tmp_path = env

    def broken_sync(server, src, cache, *, allow_mass_removal, progress):
        progress('uploaded', done=1)           # malformed event: ignored
        raise KeyError('surprise')

    w = logged_in(SyncWindow, sync_fn=broken_sync)
    w.add_folder(str(tmp_path), 'Papers')
    w.start_sync()
    wait(w)
    assert "예상하지 못한 오류: KeyError: 'surprise'" in w.log.toPlainText()
    assert w.status_label.text() == '끝 — 로그를 보세요' and w.sync_btn.isEnabled()


def test_the_server_address_starts_filled_in(env):
    from pmsync import config
    SyncWindow, _ = env
    assert SyncWindow(server_factory=FakeServer).server_edit.text() == config.DEFAULT_SERVER


def test_the_window_switches_to_english_and_remembers_it(env):
    from pmsync import config, i18n
    SyncWindow, _ = env
    w = logged_in(SyncWindow)
    w.say('a line in the log')
    assert w.sync_btn.text() == '지금 동기화'
    w.lang_box.setCurrentIndex(list(i18n.LANGUAGES).index('en'))
    assert w.sync_btn.text() == 'Sync now' and w.confirm_btn.text() == 'Check'
    assert w.server is not None and w.login_label.text().startswith('✓ alice · server')
    assert 'a line in the log' in w.log.toPlainText()
    assert config.load().language == 'en'
    assert SyncWindow(server_factory=FakeServer).sync_btn.text() == 'Sync now'     # next start
    i18n.set_language('ko')


def test_the_language_box_outlives_its_own_signal(env):
    # The switch runs inside the box's currentIndexChanged, and Qt goes on with the box after
    # (currentTextChanged): deleting it there is a use-after-free — a crash on Windows CI (12-14).
    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent

    from pmsync import i18n
    SyncWindow, _ = env
    w = logged_in(SyncWindow)
    old = w.lang_box
    texts = []
    old.currentTextChanged.connect(texts.append)
    old.setCurrentIndex(list(i18n.LANGUAGES).index('en'))
    assert not sip.isdeleted(old) and texts and w.lang_box is not old
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert sip.isdeleted(old)                                   # gone once the event loop has it
    i18n.set_language('ko')


def test_every_korean_text_has_english():
    """Every T('…') in the window has an English line (a missing one would show Korean)."""
    import ast
    import pathlib

    from pmsync import i18n
    src = pathlib.Path(i18n.__file__).with_name('window.py').read_text(encoding='utf-8')
    used = {n.args[0].value for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'T'
            and n.args and isinstance(n.args[0], ast.Constant)}
    assert used and not (used - set(i18n.EN))
