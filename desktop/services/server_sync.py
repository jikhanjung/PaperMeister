"""Sync the desktop's Zotero library to a PaperMeister server (devlog 137).

This is PaperMeister Sync's Zotero source (server/syncclient/pmsync) run from the
app, with the desktop's own Zotero credentials:

- the server gets the library's collections, items and PDF list — the same
  source the server imported from this desktop's database (`zotero:users/<id>`),
  so a sync updates it rather than adding a second one;
- a PDF the server lacks goes up from the desktop's pdf_cache, or is fetched
  from Zotero when the cache doesn't have it. Cached PDFs are not read up front:
  Zotero's md5 ties each to its document on the server;
- then this desktop's OCR, Info, References and figures go up for the documents
  whose stage the server hasn't done and isn't doing (server_results, devlog 139).

Nothing comes back: what the server makes itself stays there.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import requests

from papermeister.paths import PDF_CACHE_DIR
from papermeister.preferences import get_pref, set_pref

DEFAULT_SERVER = 'http://172.16.116.98/PaperMeister'   # the lab's server (as in PaperMeister Sync)


def _ensure_pmsync_importable() -> None:
    """pmsync lives in server/syncclient; the built app bundles it (PaperMeister.spec)."""
    try:
        import pmsync  # noqa: F401
    except ImportError:
        root = Path(__file__).resolve().parents[2] / 'server' / 'syncclient'
        if root.is_dir() and str(root) not in sys.path:
            sys.path.insert(0, str(root))


_ensure_pmsync_importable()

from pmsync.client import Server, ServerError  # noqa: E402,F401 — re-exported for the dialog
from pmsync.config import SourceConfig, data_dir  # noqa: E402
from pmsync.hashcache import HashCache  # noqa: E402


def server_settings() -> tuple[str, str]:
    return (get_pref('server_url', '') or DEFAULT_SERVER), (get_pref('server_user_id', '') or '')


def save_server_settings(url: str, user_id: str) -> None:
    set_pref('server_url', url.strip().rstrip('/'))
    set_pref('server_user_id', user_id.strip())


def connect(url: str, user_id: str) -> Server:
    return Server(url.strip().rstrip('/'), user_id.strip())


def zotero_source() -> SourceConfig | None:
    """The desktop's Zotero library as a pmsync source; None until Zotero is set up."""
    library_id = str(get_pref('zotero_user_id', '') or '').strip()
    api_key = (get_pref('zotero_api_key', '') or '').strip()
    if not library_id or not api_key:
        return None
    return SourceConfig(name=f'Zotero ({library_id})', kind='zotero', library_id=library_id,
                        api_key=api_key, storage_dir=PDF_CACHE_DIR,
                        server_id=get_pref('server_source_id') or None)


def remember_source(cfg: SourceConfig) -> None:
    if cfg.server_id and cfg.server_id != get_pref('server_source_id'):
        set_pref('server_source_id', cfg.server_id)


def last_sync(server: Server, cfg: SourceConfig) -> str | None:
    """When the server last took a snapshot of this library (ISO time), if ever."""
    from pmsync.sync import external_id
    ext = external_id(cfg)
    for s in server.sources():
        if s.get('kind') == 'zotero' and s.get('external_id') == ext:
            return s.get('last_snapshot_at')
    return None


def sync(server: Server, cfg: SourceConfig, *, allow_mass_removal: bool = False, progress=None):
    """One sync of the library, then this desktop's results; returns pmsync's Report
    with `results` (a server_results.ResultsReport). Raises ServerError (a mass removal
    comes back as code 'mass_removal'), OSError, requests errors — from the library
    sync only: when the results step fails, the report says so."""
    from pmsync.sync import sync_source
    cache = HashCache(data_dir() / 'hashes.sqlite3')
    try:
        report = sync_source(server, cfg, cache, allow_mass_removal=allow_mass_removal, progress=progress)
    finally:
        cache.close()
    remember_source(cfg)
    report.results = send_results(server, progress=progress)
    return report


def send_results(server: Server, *, progress=None):
    from papermeister.models import db

    from . import server_results
    try:
        return server_results.push(server, db.connection(), progress=progress)
    except (ServerError, requests.RequestException, OSError, sqlite3.Error) as exc:
        return server_results.ResultsReport(error=f'{type(exc).__name__}: {exc}')
