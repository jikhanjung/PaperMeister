"""Runs one server sync of the Zotero library off the GUI thread (devlog 137)."""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal


class ServerSyncWorker(QObject):
    line = pyqtSignal(str)          # a log line
    status = pyqtSignal(str)        # the one-line progress text
    refused = pyqtSignal(int, int)  # would remove, live — the server's mass-removal guard
    done = pyqtSignal(bool)         # True when the sync went through

    def __init__(self, server, cfg, sync_fn, *, allow_mass_removal: bool = False):
        super().__init__()
        self.server, self.cfg, self.sync_fn = server, cfg, sync_fn
        self.allow_mass_removal = allow_mass_removal

    def run(self):
        from desktop.services.server_sync import ServerError
        try:
            r = self.sync_fn(self.server, self.cfg, allow_mass_removal=self.allow_mass_removal,
                             progress=self._progress)
        except ServerError as exc:
            if exc.code == 'mass_removal':
                body = exc.body if isinstance(exc.body, dict) else {}
                removing, live = int(body.get('removing') or 0), int(body.get('live') or 0)
                self.line.emit(f'Stopped: this sync would remove {removing} of {live} items on the server.')
                self.refused.emit(removing, live)
            else:
                self.line.emit(f'Server error: {exc}')
            self.done.emit(False)
            return
        except Exception as exc:  # noqa: BLE001 — PyQt aborts the app on an exception escaping a slot
            self.line.emit(f'Failed: {type(exc).__name__}: {exc}')
            self.done.emit(False)
            return
        it = r.summary.get('items', {})
        self.line.emit(f'Items {r.items} (+{it.get("added", 0)} ~{it.get("updated", 0)} -{it.get("removed", 0)}), '
                       f'uploaded {r.uploaded} ({r.upload_bytes / 1e6:.1f} MB)'
                       + (f', failed {len(r.failed)}' if r.failed else '')
                       + (f', not here {len(r.not_local)}' if r.not_local else ''))
        for name in r.failed[:10]:
            self.line.emit(f'  failed: {name}')
        results = getattr(r, 'results', None)
        if results is not None:
            from desktop.services.server_results import describe
            self.line.emit(describe(results))
            for what in (results.rejected + results.failed)[:10]:
                self.line.emit(f'  {what}')
        self.done.emit(True)

    def _progress(self, stage: str, **i):
        # Called from the sync thread and, for uploads, from its worker threads; signals queue to the GUI.
        if stage == 'scanning':
            self.status.emit('Reading the Zotero library…')
        elif stage == 'hashing':
            self.status.emit(f'Reading files… {i.get("n", 0)}')
        elif stage == 'scanned':
            self.line.emit(f'Zotero: {i.get("items", 0)} items, {i.get("files", 0)} PDFs')
        elif stage == 'sending':
            self.status.emit(f'Sending the library… {i.get("done", 0)} / {i.get("total", 0)} items')
        elif stage == 'registered':
            self.line.emit(f'Registered on the server as source {i.get("id")}')
        elif stage == 'snapshot':
            s = i.get('summary', {}).get('items', {})
            self.line.emit(f'Server: +{s.get("added", 0)} ~{s.get("updated", 0)} -{s.get("removed", 0)} items, '
                           f'{i.get("missing", 0)} PDFs missing')
            self.status.emit('Sending the library…')
        elif stage == 'uploading':
            if i.get('total'):
                self.line.emit(f'Uploading {i["total"]} PDFs ({(i.get("bytes") or 0) / 1e6:.0f} MB)')
            self.status.emit(f'Uploading 0 / {i.get("total", 0)}')
        elif stage == 'fetching':
            self.status.emit(f'Downloading from Zotero: {i.get("name", "")}')
        elif stage in ('uploaded', 'failed'):
            self.status.emit(f'Uploading {i.get("done", 0)} / {i.get("total", 0)} '
                             f'({(i.get("sent") or 0) / 1e6:.0f} MB)')
            if stage == 'failed':
                self.line.emit(f'  failed: {i.get("name", "")}: {i.get("error", "")}')
        elif stage == 'finished':
            self.status.emit(f'Done in {i.get("elapsed", 0):.0f} s')
        elif stage == 'results_checking':
            self.status.emit('Asking the server which results it wants…')
        elif stage == 'results':
            self.status.emit(f'Sending results… {i.get("done", 0)} / {i.get("total", 0)} documents')
        elif stage == 'results_done':
            self.status.emit(f'Done (results: {i.get("elapsed", 0):.0f} s)')
