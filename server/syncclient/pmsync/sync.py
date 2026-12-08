"""One source, one sync: scan → snapshot → upload what the server lacks.

A failed upload is not retried here: the next sync's snapshot lists the file as
missing again, so it goes then.
"""
import logging
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from .client import Server, ServerError
from .config import SourceConfig
from .hashcache import HashCache
from .sources import Scan, directory

log = logging.getLogger(__name__)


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
    """`progress(stage, **info)`, if given, hears: 'scanned' (items), 'snapshot'
    (summary, missing), 'uploading' (total), 'uploaded' / 'failed' (done, total,
    name) — from worker threads for the last two; the window uses it."""
    def tell(stage, **info):
        if progress is not None:
            progress(stage, **info)

    report = Report(source=cfg.name, dry_run=dry_run)
    scan = scan_source(cfg, cache, **scan_kw)
    report.items, report.skipped = len(scan.snapshot['items']), scan.skipped
    tell('scanned', items=report.items)

    if dry_run:
        files = [f for it in scan.snapshot['items'] if not it.get('trashed') for f in it['files']]
        have = server.lookup(sha256=[f['sha256'] for f in files if f.get('sha256')],
                             md5=[f['md5'] for f in files if f.get('md5') and not f.get('sha256')])
        known = set(have['sha256']) | set(have['md5'])
        report.would_upload = sum(1 for f in files
                                  if (f.get('sha256') or f.get('md5')) not in known)
        return report

    source_id = cfg.server_id or ensure_registered(server, cfg)
    snap = dict(scan.snapshot, allow_mass_removal=allow_mass_removal)
    try:
        result = server.snapshot(source_id, snap)
    except ServerError as exc:
        if exc.status != 404:
            raise
        source_id = ensure_registered(server, cfg)     # registered under another ID, or removed
        result = server.snapshot(source_id, snap)
    report.summary = {k: result[k] for k in ('collections', 'items', 'files')}
    tell('snapshot', summary=report.summary, missing=len(result['missing']))

    # One job per distinct file content: the same bytes under two items go up once.
    jobs, seen = [], set()
    for m in result['missing']:
        ident = m['sha256'] or m['md5'] or f'{m["item"]}/{m["key"]}'
        if ident in seen:
            continue
        seen.add(ident)
        local = scan.local.get((m['item'], m['key']))
        if local is None and scan.fetch is None:
            report.not_local.append(f'{m["item"]}/{m["filename"] or m["key"]}')
            continue
        jobs.append((m, local))

    def upload(m: dict, local: Path | None) -> int:
        path, fetched = local, False
        if path is None:
            path, fetched = scan.fetch(m['item'], m['key']), True
        try:
            sha = m['sha256'] or cache.get(path)[0]
            server.put_blob(sha, path)
            return path.stat().st_size
        finally:
            if fetched:
                path.unlink(missing_ok=True)

    tell('uploading', total=len(jobs))
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        futures = {pool.submit(upload, m, local): m for m, local in jobs}
        for done, fut in enumerate(as_completed(futures), start=1):
            m = futures[fut]
            name = m['filename'] or m['key']
            try:
                report.upload_bytes += fut.result()
                report.uploaded += 1
                tell('uploaded', done=done, total=len(jobs), name=name)
            except Exception as exc:  # noqa: BLE001 — one bad file must not stop the rest; the next sync retries it
                report.failed.append(f'{name}: {exc}')
                log.warning('upload failed: %s: %s', name, exc)
                tell('failed', done=done, total=len(jobs), name=name, error=str(exc))
    return report
