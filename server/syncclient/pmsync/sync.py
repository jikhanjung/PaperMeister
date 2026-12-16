"""One source, one sync: scan → snapshot → upload what the server lacks.

A failed upload is not retried here: the next sync's snapshot lists the file as
missing again, so it goes then.
"""
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import sent
from .client import Server, ServerError
from .config import SourceConfig
from .hashcache import HashCache
from .sources import Scan, directory

log = logging.getLogger(__name__)

#: A snapshot of more items than this goes first in partial snapshots of this many,
#: then whole: one request each stays inside the server's time limit even when
#: every item changed (a first sync of a library the server imported — devlog 138).
PARTIAL_ITEMS = 500


@dataclass
class Report:
    source: str
    items: int = 0
    summary: dict = field(default_factory=dict)
    uploaded: int = 0
    upload_bytes: int = 0
    failed: list[str] = field(default_factory=list)
    not_local: list[str] = field(default_factory=list)   # missing on the server, not here either
    skipped: list[str] = field(default_factory=list)
    dry_run: bool = False
    would_upload: int = 0
    #: What a caller that also sends processing results got for them (the desktop app's
    #: server_results.ResultsReport); pmsync itself sends none.
    results: Any = None


def external_id(cfg: SourceConfig) -> str:
    if cfg.kind == 'directory':
        return f'{socket.gethostname()}:{Path(cfg.path).resolve()}'
    if cfg.kind == 'zotero':
        return f'zotero:users/{cfg.library_id}'
    raise ValueError(f'unknown source kind {cfg.kind}')


def scan_source(cfg: SourceConfig, cache: HashCache, **kw) -> Scan:
    if cfg.kind == 'directory':
        return directory.scan(Path(cfg.path), cache)
    if cfg.kind == 'zotero':
        from .sources import zotero
        return zotero.scan(cfg, cache, **kw)
    raise ValueError(f'unknown source kind {cfg.kind}')


def ensure_registered(server: Server, cfg: SourceConfig) -> int:
    src = server.register_source(cfg.kind, cfg.name, external_id(cfg))
    cfg.server_id = src['id']
    return src['id']


def sync_source(server: Server, cfg: SourceConfig, cache: HashCache, *, dry_run: bool = False,
                allow_mass_removal: bool = False, workers: int = 3, progress=None, **scan_kw) -> Report:
    """`progress(stage, **info)`, if given, hears, in order:
    'scanning' (kind, where); 'hashing' (n, name, size) for each file read through;
    'scanned' (items, files, hashed, cached, skipped); 'registered' (id) for a new source;
    'sending' (done, total) before each partial snapshot of a big source;
    'snapshot' (summary, missing); 'uploading' (total, bytes, duplicates, not_local);
    'fetching' (name) for a Zotero download; 'uploaded' / 'failed' (done, total, name,
    size, sent, elapsed[, error]); 'finished' (elapsed). The upload ones come from
    worker threads."""
    def tell(stage, **info):
        if progress is not None:
            progress(stage, **info)

    started = time.monotonic()
    report = Report(source=cfg.name, dry_run=dry_run)
    tell('scanning', kind=cfg.kind, where=cfg.path if cfg.kind == 'directory' else f'library {cfg.library_id}')
    hits0, misses0, hashed = cache.hits, cache.misses, [0]

    def on_hash(path, size):
        hashed[0] += 1
        tell('hashing', n=hashed[0], name=path.name, size=size)

    cache.on_hash = on_hash
    try:
        scan = scan_source(cfg, cache, **scan_kw)
    finally:
        cache.on_hash = None
    report.items, report.skipped = len(scan.snapshot['items']), scan.skipped
    tell('scanned', items=report.items, files=sum(len(it['files']) for it in scan.snapshot['items']),
         hashed=cache.misses - misses0, cached=cache.hits - hits0, skipped=len(scan.skipped))

    if dry_run:
        files = [f for it in scan.snapshot['items'] if not it.get('trashed') for f in it['files']]
        have = server.lookup(sha256=[f['sha256'] for f in files if f.get('sha256')],
                             md5=[f['md5'] for f in files if f.get('md5') and not f.get('sha256')])
        known = set(have['sha256']) | set(have['md5'])
        report.would_upload = sum(1 for f in files
                                  if (f.get('sha256') or f.get('md5')) not in known)
        return report

    source_id = cfg.server_id
    if not source_id:
        source_id = ensure_registered(server, cfg)
        tell('registered', id=source_id)
    snap = dict(scan.snapshot, allow_mass_removal=allow_mass_removal)

    def send(body: dict) -> dict:
        nonlocal source_id
        try:
            return server.snapshot(source_id, body)
        except ServerError as exc:
            if exc.status != 404:
                raise
            source_id = ensure_registered(server, cfg)     # registered under another ID, or removed
            return server.snapshot(source_id, body)

    parts = []
    items = snap['items']
    if len(items) > PARTIAL_ITEMS:
        keys = [it['key'] for it in items if not it.get('trashed')]
        for start in range(0, len(items), PARTIAL_ITEMS):
            piece = items[start:start + PARTIAL_ITEMS]
            tell('sending', done=start, total=len(items))
            try:
                parts.append((len(piece), send(dict(snap, items=piece, partial=True, keys=keys))))
            except ServerError as exc:
                if exc.status != 426 or start:
                    raise
                break       # a server before partial snapshots: the whole goes in one request, as before
    result = send(snap)
    report.summary = merge_summaries(parts, result)
    tell('snapshot', summary=report.summary, missing=len(result['missing']))

    failed = upload_missing(server, cache, scan, result['missing'], report, tell, workers)
    sent.remember(server, source_id, snap['items'], without=failed)
    tell('finished', elapsed=time.monotonic() - started)
    return report


def upload_missing(server: Server, cache: HashCache, scan: Scan, missing: list[dict], report: Report,
                   tell, workers: int = 3) -> set[str]:
    """Upload the files the server lacks, as its `missing` lists them. Returns the keys of
    the items with a file that did not go up (failed, or not on this computer)."""
    # One job per distinct file content: the same bytes under two items go up once.
    jobs, seen, lost = [], set(), set()
    for m in missing:
        ident = m['sha256'] or m['md5'] or f'{m["item"]}/{m["key"]}'
        if ident in seen:
            continue
        seen.add(ident)
        local = scan.local.get((m['item'], m['key']))
        if local is None and scan.fetch is None:
            report.not_local.append(f'{m["item"]}/{m["filename"] or m["key"]}')
            lost.add(ident)
            continue
        jobs.append((m, local))

    def upload(m: dict, local: Path | None) -> int:
        path, fetched = local, False
        if path is not None and not m['sha256'] and m.get('md5') and cache.get(path)[1] != m['md5']:
            # A stored copy that is not Zotero's file (a storage_dir file not read up front):
            # send Zotero's own instead.
            path = None if scan.fetch is not None else path
        if path is None:
            tell('fetching', name=m['filename'] or m['key'])
            path, fetched = scan.fetch(m['item'], m['key']), True
        try:
            sha = m['sha256'] or cache.get(path)[0]
            server.put_blob(sha, path)
            return path.stat().st_size
        finally:
            if fetched:
                path.unlink(missing_ok=True)

    tell('uploading', total=len(jobs), bytes=sum(m.get('size') or 0 for m, _ in jobs),
         duplicates=len(missing) - len(jobs) - len(report.not_local), not_local=len(report.not_local))
    up_started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        futures = {pool.submit(upload, m, local): m for m, local in jobs}
        for done, fut in enumerate(as_completed(futures), start=1):
            m = futures[fut]
            name = m['filename'] or m['key']
            try:
                size = fut.result()
                report.upload_bytes += size
                report.uploaded += 1
                tell('uploaded', done=done, total=len(jobs), name=name, size=size,
                     sent=report.upload_bytes, elapsed=time.monotonic() - up_started)
            except Exception as exc:  # noqa: BLE001 — one bad file must not stop the rest; the next sync retries it
                report.failed.append(f'{name}: {exc}')
                lost.add(m['sha256'] or m['md5'] or f'{m["item"]}/{m["key"]}')
                log.warning('upload failed: %s: %s', name, exc)
                tell('failed', done=done, total=len(jobs), name=name, size=m.get('size') or 0,
                     sent=report.upload_bytes, elapsed=time.monotonic() - up_started, error=str(exc))
    return {m['item'] for m in missing if (m['sha256'] or m['md5'] or f'{m["item"]}/{m["key"]}') in lost}


def send_new(server: Server, cfg: SourceConfig, cache: HashCache, scan: Scan, *, workers: int = 3,
             progress=None) -> Report:
    """Add the items of `scan` to the source and upload their files — and take nothing away:
    partial snapshots only, which remove nothing they leave out. What the watcher sends
    (pmsync.watch); the source has been synced whole before (cfg.server_id)."""
    def tell(stage, **info):
        if progress is not None:
            progress(stage, **info)

    started = time.monotonic()
    items = scan.snapshot['items']
    report = Report(source=cfg.name, items=len(items), skipped=scan.skipped)
    for start in range(0, len(items), PARTIAL_ITEMS):
        piece = items[start:start + PARTIAL_ITEMS]
        # The guard judges the live keys it isn't told of as leaving; here none is.
        server.snapshot(cfg.server_id, dict(scan.snapshot, items=piece, partial=True,
                                            keys=[it['key'] for it in piece], allow_mass_removal=True))
    files = [dict(f, item=it['key'], sha256=f.get('sha256') or '', md5=f.get('md5') or '')
             for it in items for f in it['files']]
    missing = []
    if files:
        have = server.lookup(sha256=[f['sha256'] for f in files if f['sha256']],
                             md5=[f['md5'] for f in files if f['md5'] and not f['sha256']])
        known = set(have['sha256']) | set(have['md5'])
        missing = [f for f in files if (f['sha256'] or f['md5']) not in known]
    failed = upload_missing(server, cache, scan, missing, report, tell, workers)
    sent.remember(server, cfg.server_id, items, without=failed, add=True)
    tell('finished', elapsed=time.monotonic() - started)
    return report


def merge_summaries(parts: list[tuple[int, dict]], final: dict) -> dict:
    """One summary for the sync: what the partial snapshots changed plus what the final
    one did. An item a piece changed, the final snapshot finds unchanged — so each
    piece's changed items (its size less its unchanged) come off that count."""
    out = {k: dict(final[k]) for k in ('collections', 'items', 'files')}
    for size, part in parts:
        for k in out:
            for name, n in part[k].items():
                if name not in ('unchanged', 'missing'):
                    out[k][name] += n
        out['items']['unchanged'] -= size - part['items']['unchanged']
    out['items']['unchanged'] = max(0, out['items']['unchanged'])
    return out
