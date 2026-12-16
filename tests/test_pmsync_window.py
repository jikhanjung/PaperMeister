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
    from PyQt6.QtCore import QCoreApplication, QEvent, QTimer

    from pmsync.window import SyncWindow
    made = []

    class Window(SyncWindow):
        def __init__(self, **kw):
            super().__init__(**kw)
            made.append(self)

    yield Window, tmp_path
    # A window left behind goes on: its timers would look at the sources in the middle of
    # another test, or another test closes it (the desktop's self-test closes every window).
    for w in made:
        w.prefs.watch = False
        for t in w.findChildren(QTimer):
            t.stop()
        wait(w)
        if w._update_thread is not None:
            w._end_update()
        w.tray = None
        w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def wait(w, timeout=5):
    from PyQt6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if not w.busy():
            QApplication.processEvents()        # what its end set going (a look at the sources)
            if not w.busy():
                break
        time.sleep(0.01)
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


# ── watching ──

class FakeWatcher:
    def __init__(self, *looks):
        self.looks, self.allowed, self.ticks, self.soon = list(looks), [], 0, 0

    def tick(self, server, sources, *, progress=None):
        self.ticks += 1
        return self.looks.pop(0) if self.looks else []

    def allow(self, cfg):
        self.allowed.append(cfg.name)

    def look_soon(self):
        self.soon += 1


class FakeTray:
    def __init__(self):
        self.said = []

    def showMessage(self, title, text, icon):  # noqa: N802 — Qt's name
        self.said.append(text)

    def setContextMenu(self, menu):  # noqa: N802
        pass


def watching(SyncWindow, tmp_path, *looks, **kw):
    w = logged_in(SyncWindow, watcher=FakeWatcher(*looks), ask=lambda *a: False, **kw)
    w.add_folder(str(tmp_path), 'Papers')
    w.tray = FakeTray()
    return w


def sent_look(n=3, failed=()):
    from pmsync.watch import Look
    return Look('Papers', 'sent', new=n, report=SimpleNamespace(uploaded=n - len(failed), upload_bytes=2_000_000,
                                                                failed=list(failed), not_local=[]))


def test_watching_is_remembered_and_says_what_went(env):
    SyncWindow, tmp_path = env
    w = watching(SyncWindow, tmp_path, [sent_look()])
    assert not w.watch_timer.isActive()
    w.watch_box.setChecked(True)
    wait(w)
    assert config.load().watch and w.watch_timer.isActive()
    assert '새 PDF 3편을 보냈습니다 (올림 3, 2.0 MB)' in w.log.toPlainText()
    assert w.tray.said == ['새 PDF 3편을 올렸습니다.']
    w.watch_box.setChecked(False)
    assert not config.load().watch and not w.watch_timer.isActive()


def test_the_same_trouble_is_said_once(env):
    from pmsync.watch import Look
    SyncWindow, tmp_path = env
    away = [Look('Papers', 'away', error='no route')]
    w = watching(SyncWindow, tmp_path, away, away, [Look('Papers', 'quiet')], away)
    w.watch_box.setChecked(True)
    wait(w)
    for _ in range(3):
        w.watch_tick()
        wait(w)
    assert w.log.toPlainText().count('닿지 않아') == 2 and w.tray.said == []


def test_many_new_pdfs_wait_for_the_button(env):
    from pmsync.watch import Look
    SyncWindow, tmp_path = env
    held = [Look('Papers', 'held', new=340)]
    w = watching(SyncWindow, tmp_path, held, held, [sent_look(340)])
    w.watch_box.setChecked(True)
    wait(w)
    w.watch_tick()
    wait(w)
    assert len(w.tray.said) == 1                              # told once, not every minute
    assert '340' in w.held_label.text() and not w.held_btn.isHidden()
    w.held_btn.click()
    wait(w)
    assert w.watcher.allowed == ['Papers'] and w.held_btn.isHidden()


def test_what_waits_for_a_sync_is_listed(env):
    from pmsync.watch import Change, Look
    SyncWindow, tmp_path = env
    waiting = [Look('Papers', 'quiet', changes=[Change('gone', 'a/old.pdf'), Change('moved', 'b.pdf', 'c/b.pdf'),
                                                Change('edited', 'd.pdf')])]
    w = watching(SyncWindow, tmp_path, waiting, [Look('Papers', 'away', error='x')], waiting, [Look('Papers', 'quiet')])
    assert w.changes_tree.isHidden()
    w.watch_box.setChecked(True)
    wait(w)
    rows = [[w.changes_tree.topLevelItem(i).text(c) for c in range(4)] for i in range(w.changes_tree.topLevelItemCount())]
    assert rows == [['없어짐', 'a/old.pdf', '', 'Papers'], ['옮김', 'b.pdf', 'c/b.pdf', 'Papers'],
                    ['내용 바뀜', 'd.pdf', '', 'Papers']]
    assert not w.changes_tree.isHidden() and '변경 3개' in w.changes_label.text()
    for _ in range(2):                          # the server away: the list stays; told once
        w.watch_tick()
        wait(w)
    assert w.changes_tree.topLevelItemCount() == 3 and len(w.tray.said) == 1
    w.watch_tick()
    wait(w)
    assert w.changes_tree.isHidden()


def test_a_sync_waits_for_the_watcher(env):
    SyncWindow, tmp_path = env
    calls = []

    def fake_sync(server, src, cache, *, allow_mass_removal, progress):
        calls.append(src.name)
        return report(src.name)

    w = watching(SyncWindow, tmp_path, [sent_look()], sync_fn=fake_sync)
    w.prefs.watch = True
    w.watch_tick()
    assert w.busy()
    w.start_sync()
    assert calls == []
    wait(w)
    assert calls == ['Papers'] and w.watcher.soon


def test_closing_leaves_it_watching_in_the_tray(env, monkeypatch):
    SyncWindow, tmp_path = env
    w = watching(SyncWindow, tmp_path)
    w.show()
    w.prefs.watch = True
    w.close()
    assert w.isHidden() and '계속 지켜봅니다' in w.tray.said[0]
    w.show_up()
    assert w.isVisible()
    quits = []
    monkeypatch.setattr(w, 'quit', lambda: quits.append(1))
    w.prefs.watch = False
    w.close()
    assert quits == [1]


def updating(env, monkeypatch, fetch):
    from pmsync import update
    SyncWindow, tmp_path = env
    offer, ran = update.Offer('9.9.9', 10, 'x'), []
    monkeypatch.setattr(update, 'supported', lambda: True)
    monkeypatch.setattr(update, 'look', lambda server: offer)
    monkeypatch.setattr(update, 'fetch', fetch)
    monkeypatch.setattr(update, 'install', lambda path, *, background: ran.append((path, background)))
    w = SyncWindow(server_factory=FakeServer, watcher=FakeWatcher())
    w.tray = FakeTray()
    monkeypatch.setattr(w, 'quit', lambda: ran.append('quit'))
    w.server_edit.setText('http://x')
    w.user_edit.setText('alice')
    assert w.update_btn.isHidden() and w.check_login()
    wait_update(w)
    return w, ran


def wait_update(w):
    from PyQt6.QtWidgets import QApplication
    end = time.monotonic() + 5
    while w._update_thread is not None and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert w._update_thread is None


def test_an_update_is_offered_and_installed_on_a_press(env, monkeypatch):
    def fetch(server, offer, progress):
        progress(50)
        return Path('setup.exe')
    w, ran = updating(env, monkeypatch, fetch)
    assert '9.9.9' in w.update_label.text() and not w.update_btn.isHidden() and len(w.tray.said) == 1
    assert ran == []                                # not by itself
    w.check_update()
    wait_update(w)
    assert len(w.tray.said) == 1                    # told once
    w.show()
    w._watch_thread = object()                      # an upload under way
    w.update_btn.click()
    wait_update(w)
    assert ran == [] and '올리기가 끝나면' in w.update_label.text()
    w._watch_thread = None
    w._idle_timer.timeout.emit()
    w._idle_timer.stop()
    assert ran == [(Path('setup.exe'), False), 'quit']


def test_an_update_that_fails_leaves_the_program_running(env, monkeypatch):
    def fetch(server, offer, progress):
        raise ValueError('the file is not the one the server named')
    w, ran = updating(env, monkeypatch, fetch)
    w.update_btn.click()
    wait_update(w)
    assert ran == [] and 'not the one' in w.log.toPlainText() and w.update_btn.isEnabled()


def test_a_second_start_shows_the_first(env):
    from PyQt6.QtWidgets import QApplication

    from pmsync.window import OneInstance
    shown = []
    first, second = OneInstance(), OneInstance()
    assert not first.taken()
    first.listen(lambda: shown.append(1))
    assert second.taken()
    end = time.monotonic() + 5
    while not shown and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert shown
    first.listener.close()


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
