"""A Zotero library as a source.

Collections are Zotero collections (by key). An item is a regular (parent) item,
or a PDF attachment with no parent — then the attachment is its own item. Its
files are its PDF attachments, each with the md5 Zotero keeps for it; when the
local Zotero data folder has the file (storage/<attachment key>/), the sha256 is
sent too and the bytes go up from there. Otherwise a file the server lacks is
downloaded through the Web API — only those (devlog 20261207_P01, "소스 종류").

The library is cached in the data dir and kept current by library version:
unchanged → no Zotero calls; changed → items(since), deleted(since). /items
leaves out trashed items, so the trash keys are fetched whole every time
(small) and the cached copy of a trashed item goes out flagged `trashed`.
"""
import json
import logging
import os
import re
from pathlib import Path

from ..config import SourceConfig, data_dir
from ..hashcache import HashCache
from . import Scan

log = logging.getLogger(__name__)

SKIP_TYPES = {'attachment', 'note', 'annotation'}
#: Item fields copied into the snapshot (Zotero name → ours); the first non-empty wins.
JOURNAL_FIELDS = ('publicationTitle', 'bookTitle', 'proceedingsTitle', 'websiteTitle',
                  'university', 'publisher', 'institution')
LINK_MODES = {'imported_file', 'imported_url', 'linked_file'}


class ZoteroAPI:
    """What the scan needs from Zotero, over the desktop's ZoteroClient (pyzotero).
    Tests pass a fake with the same methods."""

    def __init__(self, library_id: str, api_key: str):
        from papermeister.zotero_client import ZoteroClient  # pyzotero: only when really used
        self._client = ZoteroClient(library_id, api_key)
        self._zot = self._client._zot

    def version(self) -> int:
        return int(self._zot.last_modified_version())

    def items(self, since: int | None) -> list[dict]:
        kw = {'since': since} if since is not None else {}
        return [it['data'] for it in self._zot.everything(self._zot.items(**kw))]

    def collections(self) -> list[dict]:
        return [c['data'] for c in self._zot.everything(self._zot.collections())]

    def trash_keys(self) -> set[str]:
        return {it['data']['key'] for it in self._zot.everything(self._zot.trash())}

    def deleted(self, since: int) -> dict:
        return self._zot.deleted(since=since)

    def download(self, attachment_key: str) -> bytes:
        return self._client.download_pdf_content(attachment_key)


# ── the cache ────────────────────────────────────────────────────────────────

def cache_path(cfg: SourceConfig) -> Path:
    return data_dir() / 'zotero' / f'{cfg.library_id}.json'


def refresh(cfg: SourceConfig, api) -> dict:
    """The library's items and collections, current as of now."""
    path = cache_path(cfg)
    cache = {'version': None, 'items': {}, 'collections': []}
    if path.exists():
        cache = json.loads(path.read_text(encoding='utf-8'))
    version = api.version()
    if version != cache['version']:
        since = cache['version']
        for data in api.items(since):
            cache['items'][data['key']] = data
        if since is not None:
            gone = api.deleted(since)
            for key in gone.get('items') or []:
                cache['items'].pop(key, None)
        cache['collections'] = api.collections()
        cache['version'] = version
    cache['trash'] = sorted(api.trash_keys())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)
    return cache


# ── the snapshot ─────────────────────────────────────────────────────────────

def _year(date: str) -> str:
    m = re.search(r'\b(1[5-9]\d\d|20\d\d)\b', date or '')
    return m.group(1) if m else ''


def _is_pdf(att: dict) -> bool:
    return (att.get('contentType') == 'application/pdf'
            or (att.get('filename') or att.get('path') or '').lower().endswith('.pdf'))


def _local_file(att: dict, zotero_dir: Path | None) -> Path | None:
    mode = att.get('linkMode')
    if mode == 'linked_file':
        p = Path(att.get('path') or '')
        return p if p.is_absolute() and p.is_file() else None   # "attachments:" base dirs: not resolved
    if zotero_dir and att.get('filename'):
        p = zotero_dir / 'storage' / att['key'] / att['filename']
        return p if p.is_file() else None
    return None


def _stored_file(att: dict, storage_dir: Path | None) -> Path | None:
    """The attachment in a storage/-like folder: under its own name, or the folder's
    only PDF (the desktop's pdf_cache may name it differently)."""
    if storage_dir is None:
        return None
    folder = storage_dir / att['key']
    if att.get('filename') and (folder / att['filename']).is_file():
        return folder / att['filename']
    try:
        pdfs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.pdf']
    except OSError:
        return None
    return pdfs[0] if len(pdfs) == 1 else None


def scan(cfg: SourceConfig, cache: HashCache, *, api=None) -> Scan:
    api = api or ZoteroAPI(cfg.library_id, cfg.api_key)
    lib = refresh(cfg, api)
    trash = set(lib['trash'])
    zotero_dir = Path(cfg.zotero_dir) if cfg.zotero_dir else None
    storage_dir = Path(cfg.storage_dir) if cfg.storage_dir else None
    out = Scan(snapshot={})

    attachments: dict[str, list[dict]] = {}
    parents, standalone = [], []
    for data in lib['items'].values():
        kind = data.get('itemType')
        if kind == 'attachment':
            if data.get('linkMode') not in LINK_MODES or not _is_pdf(data):
                continue
            if data.get('parentItem'):
                if data['key'] in trash or data.get('deleted'):
                    # A file in Zotero's trash is no longer the item's. /items stops listing it,
                    # so the cache keeps the copy from before; only the trash keys say so.
                    continue
                attachments.setdefault(data['parentItem'], []).append(data)
            else:
                standalone.append(data)
        elif kind not in SKIP_TYPES:
            parents.append(data)

    coll_keys = chosen_collections(lib['collections'], cfg.collections)
    chosen = bool(cfg.collections)

    def file_entry(item_key: str, att: dict) -> dict:
        entry = {'key': att['key'], 'filename': att.get('filename') or att['key'],
                 'md5': att.get('md5') or '', 'size': None}
        local = _local_file(att, zotero_dir)
        if local is None and (stored := _stored_file(att, storage_dir)) is not None:
            if entry['md5']:
                # Zotero's md5 is enough to match it on the server; read it only if it has to go up.
                out.local[(item_key, att['key'])] = stored
                return entry
            local = stored
        if local is not None:
            try:
                sha, md5, size = cache.get(local)
                entry.update(sha256=sha, md5=md5, size=size)
                out.local[(item_key, att['key'])] = local
            except OSError as exc:
                out.skipped.append(f'{local}: {exc}')
        return entry

    def wanted(data: dict) -> bool:
        return not chosen or any(k in coll_keys for k in data.get('collections', []))

    items = []
    for data in sorted(filter(wanted, parents), key=lambda d: d['key']):
        journal = next((data[f] for f in JOURNAL_FIELDS if data.get(f)), '')
        items.append({
            'key': data['key'], 'item_type': data.get('itemType', ''), 'title': data.get('title', ''),
            'creators': [c for c in data.get('creators', []) if isinstance(c, dict)],
            'year': _year(data.get('date', '')), 'date': data.get('date', ''), 'journal': journal,
            'volume': data.get('volume', ''), 'issue': data.get('issue', ''), 'pages': data.get('pages', ''),
            'doi': data.get('DOI', ''),
            'collections': [k for k in data.get('collections', []) if k in coll_keys],
            'trashed': data['key'] in trash or bool(data.get('deleted')),
            'files': [file_entry(data['key'], a) for a in sorted(attachments.get(data['key'], []),
                                                                  key=lambda a: a['key'])],
        })
    for att in sorted(filter(wanted, standalone), key=lambda d: d['key']):
        name = att.get('filename') or att['key']
        items.append({
            'key': att['key'], 'item_type': 'attachment', 'title': att.get('title') or name,
            'collections': [k for k in att.get('collections', []) if k in coll_keys],
            'trashed': att['key'] in trash or bool(att.get('deleted')),
            'files': [file_entry(att['key'], att)],
        })

    collections = [{'key': c['key'], 'name': c.get('name', ''),
                    'parent': c.get('parentCollection') or ''} for c in lib['collections'] if c['key'] in coll_keys]
    # A parent we don't send (outside the chosen ones, or deleted mid-fetch): hang it at the top.
    for c in collections:
        if c['parent'] and c['parent'] not in coll_keys:
            c['parent'] = ''
    out.snapshot = {'source_version': f'zotero:{lib["version"]}', 'collections': collections, 'items': items}
    out.fetch = lambda item_key, file_key: _download(cfg, api, file_key)
    return out


def chosen_collections(collections: list[dict], wanted: list[str]) -> set[str]:
    """Keys of the collections to send: the chosen ones (by key or name) and all
    below them; every collection when nothing is chosen. An unknown name is an error —
    a typo must not quietly sync nothing (and then remove everything)."""
    keys = {c['key'] for c in collections}
    if not wanted:
        return keys
    by_name: dict[str, list[str]] = {}
    for c in collections:
        by_name.setdefault(c.get('name', ''), []).append(c['key'])
    roots = set()
    for w in wanted:
        if w in keys:
            roots.add(w)
        elif w in by_name:
            roots.update(by_name[w])
        else:
            raise ValueError(f'no Zotero collection {w!r}')
    children: dict[str, list[str]] = {}
    for c in collections:
        if c.get('parentCollection'):
            children.setdefault(c['parentCollection'], []).append(c['key'])
    out, stack = set(), list(roots)
    while stack:
        k = stack.pop()
        if k not in out:
            out.add(k)
            stack.extend(children.get(k, []))
    return out


def _download(cfg: SourceConfig, api, attachment_key: str) -> Path:
    """Fetch one attachment to a temporary file; the caller deletes it after upload."""
    dest = data_dir() / 'downloads' / f'{attachment_key}.pdf'
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = api.download(attachment_key)
    tmp = dest.with_suffix('.part')
    tmp.write_bytes(content)
    os.replace(tmp, dest)
    return dest
