"""Zotero API client wrapper using pyzotero."""

import json
import os
import re

from pyzotero import zotero

from .paths import TMP_DIR
from .paths import ZOTERO_COLLECTIONS_PATH as COLLECTIONS_CACHE  # noqa: F401

# Fallback year extractor for the rare item where meta.parsedDate is missing.
# Zotero's `data.date` is free-form: observed '2017', '2017-08-15', '08/2017',
# '8/2006', '1865', 'September 2018'. Zotero's server-side parser normally
# normalises all of these into meta.parsedDate, but we keep this as a safety
# net and for offline contexts.
# Range 1500–2099 covers everything from Linnaeus (1758) forward, sufficient
# for paleontology literature.
_YEAR_RE = re.compile(r'\b(1[5-9]\d{2}|20\d{2})\b')


def extract_year_from_date(date_str: str) -> int | None:
    """Best-effort extraction of a year from a free-form date string."""
    if not date_str:
        return None
    m = _YEAR_RE.search(date_str)
    return int(m.group(0)) if m else None



def creator_name(c: dict) -> str:
    """One Zotero creator as stored locally. A single-field 'name' (e.g. an
    institution) is used as-is; firstName/lastName become "Last, First" so
    split_author_name() can parse it unambiguously."""
    name = (c.get('name') or '').strip()
    if name:
        return name
    last, first = (c.get('lastName') or '').strip(), (c.get('firstName') or '').strip()
    return f'{last}, {first}' if first and last else (last or first)


def creator_names(creators, creator_type: str) -> list[str]:
    return [n for c in creators or [] if isinstance(c, dict) and c.get('creatorType') == creator_type
            if (n := creator_name(c))]


def load_cached_collections():
    """Load collections from cache file. Returns list or None."""
    if os.path.exists(COLLECTIONS_CACHE):
        try:
            with open(COLLECTIONS_CACHE, encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return None


def save_collections_cache(collections):
    """Save collections to cache file."""
    os.makedirs(os.path.dirname(COLLECTIONS_CACHE), exist_ok=True)
    with open(COLLECTIONS_CACHE, 'w', encoding='utf-8') as f:
        json.dump(collections, f, ensure_ascii=False, indent=2)


class NotAPdfError(RuntimeError):
    """Zotero's file endpoint answered, but the body is not a PDF."""

    def __init__(self, attachment_key, content: bytes):
        if not content:
            why = 'empty body — file likely missing from Zotero web storage'
        elif content.lstrip()[:1] == b'<':
            why = 'HTML — a web filter block page?'
        else:
            why = f'starts {content[:16]!r}'
        super().__init__(f'{attachment_key}: not a PDF ({len(content)} bytes, {why})')


# Transient-error retry, shared with zotero_writeback. Here rather than there so the
# sync client (server/syncclient) can download without importing the desktop's models.
# Server-side transient HTTP codes worth retrying. 429 (Too Many Requests —
# rate/usage limit) is DELIBERATELY excluded: retrying while Zotero is throttling
# you is counterproductive. Those are logged and left for a later batch.
_RETRY_HTTP_CODES = ('500', '502', '503', '504')


def _transient_network_errors() -> tuple:
    """Connection/timeout exception types to retry, across HTTP backends.

    pyzotero moved from requests to httpx in 1.13, and from httpx to httpx2 in
    1.15, so the same network blip arrives as a different exception class
    depending on the installed version — and with only httpx's types listed,
    1.15's blips would silently stop being retried. `download_file_content`
    still calls requests directly, so that one matters too. HTTP *status*
    errors are excluded on purpose — those are handled by code.
    """
    import importlib

    import requests
    types: list = [requests.exceptions.ConnectionError, requests.exceptions.Timeout]
    for name in ('httpx', 'httpx2'):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        types.append(module.TransportError)   # connect/read/timeout, not status
    return tuple(types)


def _is_retryable_zotero_error(exc: Exception) -> bool:
    """True for transient server-side failures (5xx / connection / timeout), but
    NOT for 429 rate limits or 4xx client errors."""
    if isinstance(exc, _transient_network_errors()):
        return True
    msg = str(exc)
    return any(
        (f'Code: {c}' in msg) or (f'{c} Server Error' in msg)
        for c in _RETRY_HTTP_CODES
    )


def _zotero_retry(fn, *, attempts: int = 3, delays=(2.0, 5.0), retry_on: tuple = ()):
    """Call fn(); retry on transient Zotero errors with short backoff. Bounded
    so the UI (write-back runs on the main thread) isn't frozen for long. Raises
    the last exception once attempts are exhausted or the error isn't retryable.
    `retry_on`: further exception types the caller knows to be transient.
    """
    import time
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:
            retryable = isinstance(exc, retry_on) or _is_retryable_zotero_error(exc)
            if i >= attempts - 1 or not retryable:
                raise
            time.sleep(delays[min(i, len(delays) - 1)])


class ZoteroClient:
    """Thin wrapper around pyzotero for PaperMeister."""

    def __init__(self, user_id, api_key):
        self.user_id = user_id
        self.api_key = api_key
        self._zot = zotero.Zotero(user_id, 'user', api_key)

    def test_connection(self):
        """Return True if credentials are valid."""
        try:
            self._zot.key_info()
            return True
        except Exception:
            return False

    def get_library_version(self):
        """Get the current library version number (int)."""
        return self._zot.last_modified_version()

    def get_collections(self, since=None):
        """Return all collections as list of dicts with key, name, parent_key.

        If since= is given, only returns collections modified after that library version.
        Results are automatically saved to cache.
        """
        if since is not None:
            changed = self._zot.collection_versions(since=since)
            if not changed:
                return None  # nothing changed
            # Fetch only changed collections
            raw = []
            for key in changed:
                try:
                    col = self._zot.collection(key)
                    raw.append(col)
                except Exception:
                    pass
        else:
            raw = self._zot.everything(self._zot.collections())

        results = []
        for col in raw:
            data = col['data']
            results.append({
                'key': data['key'],
                'name': data['name'],
                'parent_key': data.get('parentCollection') or '',
            })
        results.sort(key=lambda c: c['name'].lower())

        if since is None:
            # Full fetch — overwrite cache
            save_collections_cache(results)

        return results

    def _parse_item_metadata(self, data, meta=None):
        """Extract metadata from a Zotero item.

        Accepts either the flat `data` dict (legacy) or `data` + `meta` (preferred).
        When `meta.parsedDate` is available (Zotero server normalises free-form
        `data.date` into YYYY or YYYY-MM-DD), it's used as the source for `year`.
        The raw `data.date` is always returned as `date` for lossless round-trip.
        """
        creators = data.get('creators', [])
        authors = creator_names(creators, 'author')
        if not authors:
            # An edited volume has no authors: its editors, then the writers of
            # its chapters (entered as contributors), stand in so it can still
            # be listed and searched by them. Writeback never turns these into
            # authors (zotero_writeback keeps non-author creators as they are).
            authors = creator_names(creators, 'editor') + creator_names(creators, 'contributor')

        raw_date = data.get('date', '') or ''
        year = None
        if meta and meta.get('parsedDate'):
            year = extract_year_from_date(meta['parsedDate'])
        if year is None:
            year = extract_year_from_date(raw_date)

        return {
            'key': data['key'],
            'title': data.get('title', ''),
            'authors': authors,
            'date': raw_date,
            'year': year,
            'doi': data.get('DOI', ''),
            'journal': data.get('publicationTitle', ''),
            'collections': data.get('collections', []),
        }

    def get_collection_items(self, collection_key):
        """Return all items in a collection with attachment info.

        Single API call — attachments are matched by parentItem field.
        Picks up ALL attachment types (PDF, JSON, etc.) so re-sync can recreate
        every PaperFile relationship, including derived files like OCR JSONs.

        Returns list of dicts:
            {key, title, authors, date, year, doi, journal, collections,
             attachments: [{key, filename, content_type}]}
        Items without attachments have attachments=[].
        """
        raw = self._zot.everything(
            self._zot.collection_items(collection_key)
        )
        parent_items, atts_by_parent, standalone, _ = \
            self._classify_raw_items(raw)
        return self._build_results(parent_items, atts_by_parent, standalone)

    def _classify_raw_items(self, raw_items):
        """Separate raw Zotero API items into parent items, attachments, and standalone PDFs.

        Shared by get_collection_items() and get_all_items().
        Returns (parent_items_dict, attachments_by_parent, standalone_pdfs, orphan_parent_keys).
        orphan_parent_keys: attachment parent keys not present in this batch (incremental).
        """
        parent_items = {}
        attachments_by_parent = {}
        standalone_pdfs = []

        for it in raw_items:
            data = it['data']
            item_type = data.get('itemType', '')

            if item_type == 'attachment':
                content_type = data.get('contentType', '')
                parent_key = data.get('parentItem', '')
                if parent_key:
                    attachments_by_parent.setdefault(parent_key, []).append({
                        'key': data['key'],
                        'filename': data.get('filename', data['key']),
                        'content_type': content_type,
                        'md5': data.get('md5') or '',      # the file's content; changes when it is replaced
                    })
                else:
                    standalone_pdfs.append(data)
            elif item_type not in ('note', 'annotation'):
                parent_items[data['key']] = it

        orphan_parent_keys = set(attachments_by_parent) - set(parent_items)
        return parent_items, attachments_by_parent, standalone_pdfs, orphan_parent_keys

    def _build_results(self, parent_items, attachments_by_parent, standalone_pdfs):
        """Build result dicts from classified items."""
        results = []
        for item_key, full_item in parent_items.items():
            item = self._parse_item_metadata(
                full_item['data'], meta=full_item.get('meta', {}),
            )
            item['attachments'] = attachments_by_parent.get(item_key, [])
            results.append(item)

        for data in standalone_pdfs:
            filename = data.get('filename', f'{data["key"]}.pdf')
            content_type = data.get('contentType', '')
            title = data.get('title', '') or os.path.splitext(filename)[0]
            results.append({
                'key': data['key'],
                'title': title,
                'authors': [],
                'date': '',
                'year': None,
                'doi': '',
                'journal': '',
                'collections': data.get('collections', []),
                'attachments': [{
                    'key': data['key'],
                    'filename': filename,
                    'content_type': content_type,
                }],
            })
        return results

    def get_all_items(self, since=None):
        """Library-wide incremental item fetch.

        Args:
            since: library version (int). Pass None for full fetch.

        Returns:
            (items, orphan_attachments)
            - items: list of dicts, same format as get_collection_items()
            - orphan_attachments: dict {parent_zotero_key: [att_dicts]}
              for attachments whose parent item wasn't in this batch
              (common in incremental syncs)

        After calling this, use get_library_version() to store the new version.
        """
        kwargs = {}
        if since is not None:
            kwargs['since'] = since
        raw = self._zot.everything(self._zot.items(**kwargs))

        parent_items, atts_by_parent, standalone, orphan_keys = \
            self._classify_raw_items(raw)
        results = self._build_results(parent_items, atts_by_parent, standalone)

        orphan_atts = {k: atts_by_parent[k] for k in orphan_keys}
        return results, orphan_atts

    def get_trash_keys(self):
        """Fetch all keys currently in Zotero trash.

        Zotero's trash endpoint does not support `since` (no incremental form),
        so this returns a full snapshot. For typical libraries trash stays
        small, so the cost is acceptable on each sync.

        Returns:
            set[str] — uppercase keys for every item (parent + attachment)
            currently in trash.
        """
        raw = self._zot.everything(self._zot.trash())
        keys = set()
        for it in raw or []:
            data = it.get('data') or {}
            k = data.get('key') or it.get('key')
            if k:
                keys.add(k.upper())
        return keys

    def get_deleted_keys(self, since):
        """Keys permanently deleted (empty-trash) since library version `since`.

        Unlike the trash endpoint, `/deleted?since=N` is incremental and is the
        only way to distinguish a permanent deletion from a restore: a restored
        item simply leaves the trash list, while a purged item shows up here.

        Returns:
            set[str] — uppercase item keys deleted since `since`.
        """
        result = self._zot.deleted(since=int(since))
        return {k.upper() for k in (result.get('items') or [])}

    def download_file_content(self, attachment_key):
        """Download raw file bytes for an attachment, bypassing pyzotero's
        Content-Type sniffing.

        pyzotero's Zotero.file() guesses the return format from the response's
        Content-Type header and falls back to JSON decoding when it can't match
        a known type. Attachments imported via 'imported_url' are served from
        S3 with an *empty* Content-Type, so pyzotero tries to json.loads() the
        PDF bytes and raises JSONDecodeError even though the file is valid. A
        plain GET that follows the redirect and returns raw .content sidesteps
        the guessing entirely.

        Returns: bytes.
        Raises: requests.HTTPError — notably 404 when the attachment record
            exists but its file was never uploaded to Zotero web storage
            (linkMode 'imported_file' with no synced file).
        """
        import requests
        url = (
            f'{self._zot.endpoint}/{self._zot.library_type}/'
            f'{self._zot.library_id}/items/{attachment_key.upper()}/file'
        )
        resp = requests.get(
            url,
            headers={
                'Zotero-API-Key': self.api_key,
                'Zotero-API-Version': '3',
            },
            timeout=180,
        )
        resp.raise_for_status()
        return resp.content

    def download_pdf_content(self, attachment_key, *, attempts=3, delays=(2.0, 5.0)):
        """download_file_content for a PDF, checked: the bytes must be a PDF.

        KOPRI's web filter now and then swaps a Zotero file for its own ~413-byte
        HTML block page, and asking again goes through (devlog 116). Cached
        unchecked, that page would be hashed as the paper's file and reused by
        the PDF tab and the figure lanes. So a body that is not a PDF is retried
        like a dropped connection or a 5xx; a 4xx (404 = never uploaded) is not.

        Returns: bytes.
        Raises: NotAPdfError once the attempts are used up.
        """
        from .file_utils import looks_like_pdf

        def fetch():
            content = self.download_file_content(attachment_key)
            if not looks_like_pdf(content):
                raise NotAPdfError(attachment_key, content)
            return content

        return _zotero_retry(fetch, attempts=attempts, delays=delays, retry_on=(NotAPdfError,))

    def download_attachment(self, attachment_key):
        """Download a PDF attachment to a temp file. Returns file path.

        Caller is responsible for deleting the file.
        """
        dest_dir = TMP_DIR
        os.makedirs(dest_dir, exist_ok=True)

        content = self.download_pdf_content(attachment_key)

        out_path = os.path.join(dest_dir, f'{attachment_key}.pdf')
        with open(out_path, 'wb') as f:
            f.write(content)

        return out_path

    def upload_sibling_attachment(self, pdf_attachment_key, file_path):
        """Upload a file as a sibling attachment to the parent of an existing PDF attachment.

        Returns the new attachment's Zotero key, or None on failure.
        Raises if the PDF attachment is standalone (no parent item).
        """
        pdf_item = self._zot.item(pdf_attachment_key)
        parent_key = pdf_item['data'].get('parentItem', '')
        if not parent_key:
            raise RuntimeError(f'PDF attachment {pdf_attachment_key} is standalone (no parent item)')

        result = self._zot.attachment_simple([file_path], parentid=parent_key)
        if not isinstance(result, dict):
            return None
        successes = result.get('success', [])
        if successes:
            return successes[0].get('key', '')
        # Already uploaded (same md5) — pyzotero returns it in 'unchanged'
        unchanged = result.get('unchanged', [])
        if unchanged:
            return unchanged[0].get('key', '')
        return None

    def replace_attachment_file(self, attachment_key, file_path):
        """Replace an existing attachment's file content in-place. Key is preserved.

        Uses Zotero's "full upload to existing attachment" flow:
        - GET item to fetch current md5
        - upload_attachments with existing key + If-Match md5

        Returns 'updated', 'unchanged', or None on failure.
        """
        import os
        item = self._zot.item(attachment_key)
        current_md5 = item['data'].get('md5', '') or None

        payload = [{
            'key': attachment_key,
            'filename': os.path.basename(file_path),
            'md5': current_md5,
        }]
        result = self._zot.upload_attachments(
            payload, basedir=os.path.dirname(file_path) or '.',
        )
        if not isinstance(result, dict):
            return None
        if result.get('success'):
            return 'updated'
        if result.get('unchanged'):
            return 'unchanged'
        return None
