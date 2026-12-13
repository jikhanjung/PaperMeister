"""Sync to PaperMeister Server: the desktop's Zotero library, sent with PaperMeister
Sync's code (devlog 137). The server and the sync itself are fakes here; the real
sync is tested against a live server in server/backend/tests/test_pmsync_zotero.py."""
import threading
import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch, qapp):
    monkeypatch.setattr('papermeister.preferences.PREFS_PATH', str(tmp_path / 'preferences.json'))
    monkeypatch.setattr('papermeister.preferences._cache', None)
    monkeypatch.setattr('papermeister.preferences.migrate_legacy_config', lambda: False)
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'pmsync'))
    from papermeister.preferences import set_pref
    set_pref('zotero_user_id', '6518039')
    set_pref('zotero_api_key', 'k')
    from desktop.services import server_sync
    return server_sync


def fake_server(server_sync):
    class FakeServer:
        def __init__(self, url, user):
            self.url, self.user = url, user

        def me(self):
            if self.user != 'alice':
                raise server_sync.ServerError(401, {'error': 'unknown_user'})
            return {'id': 'alice', 'server_version': '0.22.5'}

        def sources(self):
            return [{'id': 3, 'kind': 'zotero', 'external_id': 'zotero:users/6518039',
                     'last_snapshot_at': '2026-12-08T07:34:27Z'}]
    return FakeServer


def report(**kw):
    base = {'items': 3, 'summary': {'items': {'added': 3, 'updated': 0, 'removed': 0}}, 'uploaded': 1,
            'upload_bytes': 2_000_000, 'failed': [], 'not_local': []}
    return SimpleNamespace(**{**base, **kw})


def dialog(server_sync, sync_fn=None, user='alice'):
    from desktop.views.server_sync_dialog import ServerSyncDialog
    d = ServerSyncDialog(connect_fn=fake_server(server_sync), sync_fn=sync_fn or (lambda *a, **k: report()))
    d.user_edit.setText(user)
    return d


def wait(d, timeout=5):
    from PyQt6.QtWidgets import QApplication
    end = time.monotonic() + timeout
    while d.busy() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    assert not d.busy()


@pytest.mark.ui
def test_the_library_is_the_desktops_zotero_with_its_pdf_cache(env):
    from papermeister.paths import PDF_CACHE_DIR
    from pmsync.sync import external_id
    cfg = env.zotero_source()
    assert (cfg.kind, cfg.library_id, cfg.name, cfg.storage_dir) == ('zotero', '6518039', 'Zotero (6518039)',
                                                                     PDF_CACHE_DIR)
    # The same source the server imported from this desktop's database: updated, not doubled.
    assert external_id(cfg) == 'zotero:users/6518039'


@pytest.mark.ui
def test_without_zotero_there_is_nothing_to_sync(env):
    from papermeister.preferences import set_pref
    set_pref('zotero_api_key', '')
    d = dialog(env)
    assert d.check()
    assert not d.sync_btn.isEnabled() and 'Settings' in d.source_label.text()


@pytest.mark.ui
def test_check_remembers_a_registered_id_only(env):
    from papermeister.preferences import get_pref
    d = dialog(env, user='mallory')
    assert not d.check() and 'not registered' in d.who_label.text()
    assert get_pref('server_user_id', '') == '' and not d.sync_btn.isEnabled()
    d.user_edit.setText('alice')
    assert d.check()
    assert get_pref('server_user_id') == 'alice' and '0.22.5' in d.who_label.text()
    assert d.last_label.text().startswith('Last sync: 2026-12-08') and d.sync_btn.isEnabled()


@pytest.mark.ui
def test_a_sync_runs_off_the_gui_thread_and_logs_its_result(env):
    seen = {}

    def sync_fn(server, cfg, *, allow_mass_removal, progress):
        seen['thread'], seen['allow'] = threading.current_thread(), allow_mass_removal
        progress('scanned', items=3, files=2, hashed=0, cached=0, skipped=0)
        return report()

    d = dialog(env, sync_fn)
    assert d.check()
    d.start_sync()
    assert d.busy() and not d.sync_btn.isEnabled()
    wait(d)
    log = d.log.toPlainText()
    assert seen['thread'] is not threading.main_thread() and seen['allow'] is False
    assert 'Zotero: 3 items, 2 PDFs' in log and 'Items 3 (+3 ~0 -0), uploaded 1 (2.0 MB)' in log
    assert d.sync_btn.isEnabled()


@pytest.mark.ui
def test_the_worker_is_freed_on_the_gui_thread_after_its_thread_has_ended(env, monkeypatch):
    # run() still returning when the dialog finishes: if the dialog drops the worker then,
    # run()'s frame holds the last reference and frees it on the worker thread, inside the
    # PyQt call that ran it — heap corruption on Windows CI (12-13). Force that moment.
    import desktop.views.server_sync_dialog as dialog_module
    from desktop.workers.server_sync_worker import ServerSyncWorker
    freed_on = []

    class SlowToReturn(ServerSyncWorker):
        def run(self):
            super().run()
            time.sleep(0.3)             # done has been emitted; the dialog finishes meanwhile

        def __del__(self):
            freed_on.append(threading.current_thread())

    monkeypatch.setattr(dialog_module, 'ServerSyncWorker', SlowToReturn)
    d = dialog(env)
    assert d.check()
    d.start_sync()
    wait(d)
    assert freed_on == [threading.main_thread()]


@pytest.mark.ui
def test_what_the_server_took_of_our_results_is_logged(env):
    from collections import Counter

    from desktop.services.server_results import ResultsReport
    results = ResultsReport(offered=19, sent=19, saved=Counter(ocr=19, info=19, figs=12),
                            rejected=['ab12cd34ef56 OCR: rejected: no text'])

    def sync_fn(server, cfg, *, allow_mass_removal, progress):
        progress('results', done=3, total=19)
        return report(results=results)

    d = dialog(env, sync_fn)
    assert d.check()
    d.start_sync()
    wait(d)
    log = d.log.toPlainText()
    assert ('Results: the server wanted 19 documents, we had results for 19; it took OCR 19, Info 19, '
            'Figures 12; rejected 1') in log
    assert '  ab12cd34ef56 OCR: rejected: no text' in log


@pytest.mark.ui
@pytest.mark.parametrize('answer', ['No', 'Yes'])
def test_a_mass_removal_is_asked_about_and_resent_only_if_allowed(env, monkeypatch, answer):
    from PyQt6.QtWidgets import QMessageBox
    calls = []

    def sync_fn(server, cfg, *, allow_mass_removal, progress):
        calls.append(allow_mass_removal)
        if not allow_mass_removal:
            raise env.ServerError(409, {'error': 'mass_removal', 'removing': 900, 'live': 1000})
        return report()

    asked = []
    monkeypatch.setattr(QMessageBox, 'question',
                        lambda *a, **k: asked.append(a[2]) or getattr(QMessageBox.StandardButton, answer))
    d = dialog(env, sync_fn)
    assert d.check()
    d.start_sync()
    wait(d)
    wait(d)                                     # the resend, if any
    assert '900 of the 1000' in asked[0]
    assert calls == ([False] if answer == 'No' else [False, True])


@pytest.mark.ui
def test_the_source_id_the_server_gave_is_remembered(env, monkeypatch):
    import pmsync.sync
    from papermeister.preferences import get_pref

    def sync_source(server, cfg, cache, **kw):
        cfg.server_id = 3
        return report()

    monkeypatch.setattr(pmsync.sync, 'sync_source', sync_source)
    monkeypatch.setattr(env, 'send_results', lambda server, progress=None: None)
    env.sync(object(), env.zotero_source())
    assert get_pref('server_source_id') == 3 and env.zotero_source().server_id == 3
