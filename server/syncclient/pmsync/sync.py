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
                allow_mass_removal: bool = False, workers: int = 3, fetch=None) -> Report:
    """`fetch(item_key, file_key) -> Path | None` gets bytes the scan has no local
    copy of (Zotero's Web API); a directory source never needs it."""
    report = Report(source=cfg.name, dry_run=dry_run)
    scan = scan_source(cfg, cache)
    report.items, report.skipped = len(scan.snapshot['items']), scan.skipped

    if dry_run:
        files = [f for it in scan.snapshot['items'] for f in it['files']]
        have = server.lookup(sha256=[f['sha256'] for f in files if f.get('sha256')],
                             md5=[f['md5'] for f in files if f.get('md5') and not f.get('sha256')])
        known = set(have['sha256']) | set(have['md5'])
        report.would_upload = sum(1 for f in files if f.get('sha256') not in known and f.get('md5') not in known)
        return report

    source_id = cfg.server_id or ensure_registered(server, cfg)
    snap = dict(scan.snapshot, allow_mass_removal=allow_mass_removal)
    try:
        result = server.snapshot(source_id, snap)
    except ServerError as exc:
        if exc.status == 404:       # registered under another ID or removed: register again
            source_id = ensure_registered(server, cfg)
            result = server.snapshot(source_id, snap)
        else:
            raise
    report.summary = {k: result[k] for k in ('collections', 'items', 'files')}

    jobs = []
    seen = set()
    for m in result['missing']:
        path = scan.local.get((m['item'], m['key']))
        if path is None and fetch is not None:
            path = fetch(m['item'], m['key'])
        if path is None:
            report.not_local.append(f'{m["item"]}/{m["filename"] or m["key"]}')
            continue
        sha = m['sha256'] or cache.get(path)[0]
        if sha not in seen:       # the same bytes under two items go up once
            seen.add(sha)
            jobs.append((sha, path))

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        futures = {pool.submit(server.put_blob, sha, path): (sha, path) for sha, path in jobs}
        for fut in as_completed(futures):
            sha, path = futures[fut]
            try:
                fut.result()
                report.uploaded += 1
                report.upload_bytes += path.stat().st_size
            except (ServerError, OSError) as exc:     # requests errors are OSErrors
                report.failed.append(f'{path.name}: {exc}')
                log.warning('upload failed: %s: %s', path, exc)
    return report
