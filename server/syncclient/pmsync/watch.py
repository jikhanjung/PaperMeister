"""Watching the sources: a new PDF goes up by itself.

Adds only. A PDF (a folder's, or a Zotero item's) not in the record of what was sent
(pmsync.sent) is sent with `sync.send_new`, which removes nothing. Files that went away
and files whose content changed wait for a sync someone starts: a folder that is half
there for a moment must not empty a library, and a PDF saved again with a note in it is,
to the server, another document to read from the start.

A folder is listed every minute — sizes and times, no file read. Change notifications are
not used: network drives lose them. A new file goes once its size and time have stood
still for SETTLE seconds and it has a PDF's beginning and end, so a copy or a download
under way is left alone. What waits for a sync is listed file by file (`Look.changes`),
so the person can see what that sync would tell the server. Zotero is asked its library version every ten minutes, and read
only when that moved.

More than `max_new` new PDFs at once are held until someone says so (`allow`): a wrong
folder must not fill the server's queue for days.

No Qt here: the window (pmsync.window) and `pmsync watch` both drive a Watcher.
"""
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import sent
from .client import Server, ServerError
from .config import SourceConfig
from .hashcache import HashCache
from .sources import Scan, directory
from .sync import Report, send_new

log = logging.getLogger(__name__)

FOLDER_EVERY, ZOTERO_EVERY = 60, 600    # seconds between looks
SETTLE = 90                             # a file this long unchanged is whole
SETTLE_MOST = 1800                      # don't wait longer than this for the others to stand still
MAX_NEW = 100
RETRY_MOST = 600                        # the longest wait after the server could not be reached
AGAIN, AGAIN_MOST = 300, 6 * 3600       # a file that would not go up: wait this long, then twice as long, …
TAIL = 65536


@dataclass(frozen=True)
class Change:
    """Something a sync would tell the server and the watcher doesn't. `kind`: gone, moved
    (the same bytes are at `to` now, already sent) or edited."""
    kind: str
    name: str
    to: str = ''


@dataclass
class Look:
    """One look at one source. `kind`:
    quiet — nothing to do; waiting — new files, not whole yet; sent — `report` says what went;
    held — more new PDFs than max_new, `new` of them; unsynced — never synced whole from here;
    away — the server (or Zotero, or the folder) can't be reached, `error`; error — `error`."""
    source: str
    kind: str
    new: int = 0                # new PDFs
    changes: list[Change] = field(default_factory=list)     # what waits for a sync
    unready: list[str] = field(default_factory=list)    # still, but not a whole PDF
    report: Report | None = None
    error: str = ''


@dataclass
class _State:
    due: float = 0.0
    failures: int = 0
    still: dict[str, tuple[tuple, float]] = field(default_factory=dict)     # rel → (size and time, since)
    waiting_since: float | None = None
    zotero_version: int | None = None
    allowed: bool = False       # someone said yes to more than max_new; until all of it has gone
    changes: list[Change] = field(default_factory=list)     # as last worked out
    same: dict[str, tuple[int, int]] = field(default_factory=dict)      # rel → size and time found unchanged
    edited: dict[str, tuple[int, int]] = field(default_factory=dict)    # rel → size and time found changed
    again: dict[str, tuple[int, float]] = field(default_factory=dict)   # item → failures, not before


def looks_whole(path: Path) -> bool:
    """A PDF's header near the start and its %%EOF near the end: not a file still being written."""
    with open(path, 'rb') as f:
        if b'%PDF-' not in f.read(1024):
            return False
        f.seek(0, 2)
        f.seek(max(0, f.tell() - TAIL))
        return b'%%EOF' in f.read()


class Watcher:
    def __init__(self, cache_path: Path, *, max_new: int = MAX_NEW, folder_every: float = FOLDER_EVERY,
                 clock=time.monotonic, zotero_api=None):
        self.cache_path, self.max_new, self.folder_every = cache_path, max_new, folder_every
        self.clock, self.zotero_api = clock, zotero_api
        self._states: dict[str, _State] = {}

    def _state(self, cfg: SourceConfig) -> _State:
        return self._states.setdefault(f'{cfg.kind}|{cfg.path or cfg.library_id}|{cfg.name}', _State())

    def look_soon(self) -> None:
        """Look at every source at the next tick, whatever its turn (after a sync, or an answer)."""
        for st in self._states.values():
            st.due, st.zotero_version = 0.0, None
            st.again.clear()
            st.edited.clear()
            st.same.clear()

    def allow(self, cfg: SourceConfig) -> None:
        """Yes to a source's held PDFs: they go from the next tick on."""
        st = self._state(cfg)
        st.allowed, st.due, st.zotero_version = True, 0.0, None

    def tick(self, server: Server, sources: list[SourceConfig], *, progress=None) -> list[Look]:
        """Look at the sources whose turn it is. Never raises for a source's own trouble.
        `progress(source, stage, **info)` hears what `sync.send_new` tells."""
        looks = []
        for cfg in sources:
            st = self._state(cfg)
            if self.clock() < st.due:
                continue
            every = self.folder_every if cfg.kind == 'directory' else ZOTERO_EVERY
            try:
                look = self._look(server, cfg, st, progress)
                st.failures = 0
            except OSError as exc:      # requests' errors are OSErrors too
                look = Look(cfg.name, 'away', error=f'{type(exc).__name__}: {exc}')
            except ServerError as exc:
                # 5xx: the server is being restarted or deployed; anything else will not pass by itself.
                look = Look(cfg.name, 'away' if exc.status >= 500 else 'error', error=str(exc))
            except Exception as exc:  # noqa: BLE001 — one source must not stop the watching of the others
                log.debug('looking at %s', cfg.name, exc_info=True)
                look = Look(cfg.name, 'error', error=f'{type(exc).__name__}: {exc}')
            if look.kind in ('away', 'error'):
                st.failures += 1
                every = max(every, min(RETRY_MOST, every * 2 ** min(st.failures - 1, 10)))
            st.due = self.clock() + every
            looks.append(look)
        return looks

    def _look(self, server, cfg, st, progress) -> Look:
        record = sent.load(server, cfg.server_id)
        if record is None:
            return Look(cfg.name, 'unsynced')
        tell = None if progress is None else (lambda stage, **i: progress(cfg.name, stage, **i))
        look = self._folder if cfg.kind == 'directory' else self._zotero
        cache = HashCache(self.cache_path)
        try:
            return look(server, cfg, st, record, cache, tell)
        finally:
            cache.close()

    def _send(self, server, cfg, st, cache, scan, tell) -> Report:
        report = send_new(server, cfg, cache, scan, progress=tell)
        record = sent.load(server, cfg.server_id) or {}
        for it in scan.snapshot['items']:
            if all(f['key'] in record.get(it['key'], {}) for f in it['files']):
                st.again.pop(it['key'], None)
            else:
                n = st.again.get(it['key'], (0, 0.0))[0] + 1
                st.again[it['key']] = (n, self.clock() + min(AGAIN_MOST, AGAIN * 2 ** min(n - 1, 10)))
        return report

    def _not_yet(self, st, key: str) -> bool:
        return key in st.again and self.clock() < st.again[key][1]

    def _folder(self, server, cfg, st, record, cache, tell) -> Look:
        now, root = self.clock(), Path(cfg.path)
        here = directory.listing(root)
        new = {rel: sig for rel, sig in here.items() if rel not in record}
        look = Look(cfg.name, 'quiet', new=len(new), changes=st.changes)
        st.still = {rel: st.still[rel] if rel in st.still and st.still[rel][0] == sig else (sig, now)
                    for rel, sig in new.items()}
        if not new:
            st.waiting_since, st.allowed = None, False
            look.changes = st.changes = self._folder_changes(st, root, here, record, cache)
            return look
        st.waiting_since = now if st.waiting_since is None else st.waiting_since
        if len(new) > self.max_new and not st.allowed:
            look.kind = 'held'
            look.changes = st.changes = self._folder_changes(st, root, here, record, cache)
            return look
        settled = [rel for rel, (_sig, since) in st.still.items() if now - since >= SETTLE]
        # Others still arriving: wait, so a big copy is counted whole and goes in one piece.
        if len(settled) < len(new) and now - st.waiting_since < SETTLE_MOST:
            look.kind = 'waiting'
            return look

        scan, items, folders = Scan(snapshot={}), [], set()
        for rel in sorted(settled):
            path = root / rel
            if self._not_yet(st, rel):
                look.unready.append(rel)
                continue
            try:
                if not looks_whole(path):
                    look.unready.append(rel)
                    continue
                sha, md5, size = cache.get(path)
                after = path.stat()
            except OSError as exc:      # gone again, or held by the program writing it: next time
                look.unready.append(f'{rel}: {exc}')
                continue
            if (after.st_size, after.st_mtime_ns) != new[rel]:
                continue                # written to while it was read
            pure = PurePosixPath(rel)
            folders.update(directory.folders_above(pure))
            items.append(directory.pdf_item(pure, sha, md5, size))
            scan.local[(rel, rel)] = path
        if not items:
            look.kind = 'waiting'
            look.changes = st.changes = self._folder_changes(st, root, here, record, cache)
            return look
        scan.snapshot = {'source_version': '', 'collections': directory.folder_collections(folders), 'items': items}
        look.report = self._send(server, cfg, st, cache, scan, tell)
        look.kind, look.new, st.waiting_since = 'sent', len(items), None
        # Now, not before: a moved file reads as gone until its new path has been sent.
        record = sent.load(server, cfg.server_id) or record
        look.changes = st.changes = self._folder_changes(st, root, here, record, cache)
        return look

    def _folder_changes(self, st, root: Path, here: dict, record: dict, cache) -> list[Change]:
        # A file is read again only when its size or time is not what the hash cache knows;
        # what came out is kept, so the next minutes cost nothing.
        for rel, sig in here.items():
            if rel not in record or st.same.get(rel) == sig or st.edited.get(rel) == sig:
                continue
            try:
                same = cache.get(root / rel)[1] == record[rel].get(rel, [''])[0]
            except OSError:
                continue
            (st.same if same else st.edited)[rel] = sig
            (st.edited if same else st.same).pop(rel, None)
        by_md5 = {files[rel][0]: rel for rel, files in record.items()
                  if rel in here and rel in files and rel not in st.edited}
        out = []
        for rel, files in record.items():
            if rel not in here:
                to = by_md5.get(files.get(rel, [''])[0], '')
                out.append(Change('moved' if to else 'gone', rel, to))
            elif rel in st.edited:
                out.append(Change('edited', rel))
        return sorted(out, key=lambda c: c.name)

    # ── a Zotero library ──
    def _zotero(self, server, cfg, st, record, cache, tell) -> Look:
        from .sources import zotero
        api = self.zotero_api(cfg) if self.zotero_api else zotero.ZoteroAPI(cfg.library_id, cfg.api_key)
        version = api.version()
        if version == st.zotero_version:
            return Look(cfg.name, 'quiet', changes=st.changes)
        scan = zotero.scan(cfg, cache, api=api)
        look, items, unready = Look(cfg.name, 'quiet'), [], 0
        live = {it['key'] for it in scan.snapshot['items'] if not it.get('trashed')}
        at = {f['key'] for it in scan.snapshot['items'] if it['key'] in live for f in it['files']}
        for key, files in record.items():       # an item gone from Zotero; its file may be under another now
            if key not in live:
                look.changes += [Change('gone', (row[2:] or [''])[0] or k) for k, row in files.items() if k not in at]
        for it in scan.snapshot['items']:
            if it.get('trashed'):
                continue
            files = {f['key']: f.get('md5') or '' for f in it['files']}
            before = record.get(it['key'])
            if before is not None:
                off = [Change('edited' if k in files else 'gone', (row[2:] or [''])[0] or k)
                       for k, row in before.items() if files.get(k) != row[0] and (row[0] or k not in files)]
                if off:                     # sending the item would take the old file away
                    look.changes += off
                    continue
                if not files.keys() - before.keys():
                    continue
            if self._not_yet(st, it['key']) or not all(f.get('sha256') or f.get('md5') for f in it['files']):
                unready += 1                # (no md5: in Zotero's list before its file has been uploaded there)
                look.unready.append(it['title'] or it['key'])
                continue
            look.new += len(files.keys() - (before or {}).keys())
            items.append(it)
        st.changes = look.changes
        if look.new > self.max_new and not st.allowed:
            look.kind = 'held'
            return look
        if items:
            scan.snapshot['items'] = items
            look.report = self._send(server, cfg, st, cache, scan, tell)
            look.kind = 'sent'
        elif unready:
            look.kind = 'waiting'
        if not unready and not (look.report and (look.report.failed or look.report.not_local)):
            st.zotero_version, st.allowed = version, False     # nothing left over: read it again when it moves
        return look
