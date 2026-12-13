"""Sync to PaperMeister Server — the desktop's Zotero library to the lab's server (devlog 137).

Server address and user ID (checked with the server's /me, then remembered),
the library that goes up, when it last went, [Sync now], and a log. The sync
runs on a worker thread; if the server refuses it as a mass removal, the user is
asked and it is sent again only if they agree.
"""
from __future__ import annotations

from datetime import datetime

import requests
from PyQt6.QtCore import QThread, QTimer
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from desktop.services import server_sync
from desktop.workers.server_sync_worker import ServerSyncWorker


def _when(iso: str | None) -> str:
    if not iso:
        return 'never'
    try:
        return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M')
    except ValueError:
        return iso


class ServerSyncDialog(QDialog):
    def __init__(self, parent=None, *, connect_fn=None, sync_fn=None, source_fn=None):
        super().__init__(parent)
        self.setWindowTitle('Sync to PaperMeister Server')
        self.resize(640, 460)
        self.connect_fn = connect_fn or server_sync.connect
        self.sync_fn = sync_fn or server_sync.sync
        self.source_fn = source_fn or server_sync.zotero_source
        self.server = None
        self._thread: QThread | None = None
        self._worker: ServerSyncWorker | None = None
        self._refused: tuple[int, int] | None = None
        self._done_ok = False

        url, user = server_sync.server_settings()
        self.server_edit = QLineEdit(url)
        self.user_edit = QLineEdit(user)
        self.user_edit.setPlaceholderText('your user ID on the server')
        self.check_btn = QPushButton('Check')
        self.check_btn.clicked.connect(self.check)
        self.user_edit.returnPressed.connect(self.check)
        self.who_label = QLabel('')
        user_row = QHBoxLayout()
        user_row.addWidget(self.user_edit, 1)
        user_row.addWidget(self.check_btn)
        form = QFormLayout()
        form.addRow('Server', self.server_edit)
        form.addRow('User ID', user_row)
        form.addRow('', self.who_label)

        self.source_label = QLabel()
        self.source_label.setWordWrap(True)
        self.last_label = QLabel('')
        self.sync_btn = QPushButton('Sync now')
        self.sync_btn.clicked.connect(self.start_sync)
        close_btn = QPushButton('Close')
        close_btn.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(self.sync_btn)
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        self.status_label = QLabel('')
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.source_label)
        layout.addWidget(self.last_label)
        layout.addLayout(buttons)
        layout.addWidget(self.status_label)
        layout.addWidget(self.log, 1)

        self.cfg = self.source_fn()
        if self.cfg is None:
            self.source_label.setText('Zotero is not set up — add its user ID and API key in Settings first.')
        else:
            self.source_label.setText(f'Sends Zotero library {self.cfg.library_id}: collections, items and PDFs. '
                                      'A PDF the server lacks goes up from this computer\'s PDF cache, '
                                      'or from Zotero.')
        self._update_buttons()
        if user:
            QTimer.singleShot(0, self.check)

    # ── helpers ──
    def say(self, text: str):
        self.log.appendPlainText(text)

    def busy(self) -> bool:
        return self._thread is not None

    def _update_buttons(self):
        busy = self.busy()
        self.sync_btn.setEnabled(not busy and self.server is not None and self.cfg is not None)
        self.check_btn.setEnabled(not busy)
        self.server_edit.setEnabled(not busy)
        self.user_edit.setEnabled(not busy)

    # ── login ──
    def check(self) -> bool:
        url, user = self.server_edit.text().strip().rstrip('/'), self.user_edit.text().strip()
        if not url or not user:
            self.who_label.setText('Enter the server address and your user ID.')
            return False
        server = self.connect_fn(url, user)
        try:
            me = server.me()
        except server_sync.ServerError as exc:
            self.server = None
            self.who_label.setText('This ID is not registered on the server.' if exc.status == 401
                                   else f'Server error: {exc}')
            self._update_buttons()
            return False
        except requests.RequestException as exc:
            self.server = None
            self.who_label.setText(f'Cannot reach the server ({type(exc).__name__}).')
            self._update_buttons()
            return False
        self.server = server
        server_sync.save_server_settings(url, me['id'])
        self.who_label.setText(f'✓ {me["id"]} · server {me.get("server_version", "?")}')
        self.refresh_last_sync()
        self._update_buttons()
        return True

    def refresh_last_sync(self):
        if self.server is None or self.cfg is None:
            return
        try:
            self.last_label.setText(f'Last sync: {_when(server_sync.last_sync(self.server, self.cfg))}')
        except (server_sync.ServerError, requests.RequestException):
            self.last_label.setText('')

    # ── sync ──
    def start_sync(self, *, allow_mass_removal: bool = False):
        if self.busy() or self.server is None or self.cfg is None:
            return
        self.say(f'Sync started {datetime.now():%H:%M:%S}'
                 + (' (removals allowed)' if allow_mass_removal else ''))
        self._thread = QThread(self)
        self._worker = ServerSyncWorker(self.server, self.cfg, self.sync_fn, allow_mass_removal=allow_mass_removal)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.line.connect(self.say)
        self._worker.status.connect(self.status_label.setText)
        self._worker.refused.connect(self._on_refused)
        self._worker.done.connect(self._on_done)
        self._refused, self._done_ok = None, False
        self._thread.start()
        self._update_buttons()

    def _on_refused(self, removing: int, live: int):
        self._refused = (removing, live)

    def _on_done(self, ok: bool):
        # Only note it: this runs inside the worker's own signal. Finish from the event loop.
        self._done_ok = ok
        QTimer.singleShot(0, self._finish)

    def _finish(self):
        ok = self._done_ok
        # The worker is let go only after its thread has ended. Until then run() may still
        # be returning, its frame holding the last reference: dropped there, the worker is
        # freed on the worker thread in the middle of the PyQt call that ran it, and the
        # heap is corrupted (Windows CI, 12-13 — twice, also with the QTimer above alone).
        thread, worker = self._thread, self._worker
        self._thread = self._worker = None
        if thread is not None:
            thread.quit()
            thread.wait()
            thread.deleteLater()
        del worker                      # the last reference, on this thread
        self._update_buttons()
        self.refresh_last_sync()
        if not ok and self._refused:
            removing, live = self._refused
            self._refused = None
            answer = QMessageBox.question(
                self, 'Sync to PaperMeister Server',
                f'This sync would remove {removing} of the {live} items the server has for this library.\n\n'
                'That usually means Zotero is not fully synced yet, or the wrong library is set. '
                'Send it anyway?')
            if answer == QMessageBox.StandardButton.Yes:
                self.start_sync(allow_mass_removal=True)

    def closeEvent(self, event):  # noqa: N802 — Qt's name
        if self.busy():
            QMessageBox.information(self, 'Sync to PaperMeister Server',
                                    'A sync is running. Close this window when it has finished.')
            event.ignore()
            return
        super().closeEvent(event)
