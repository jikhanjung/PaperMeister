"""The OCR review on the desktop: ocrserver reads the OCR's doubtful words off the
page again (`POST /tasks/review`, devlog 20261215_P03 step 5, 150). This side sends,
checks what comes back (`review_client`, shared with the server) and writes it. No
rule of judgement is here — the wrapper owns them all.

Two ways in:

- **A new OCR result** is reviewed before it becomes the paper's text. Until then
  the file is not `processed`, so nothing downstream has read it (the figure stages
  pick only processed files), and the reviewed JSON simply *is* the OCR result
  (`review_new` for a caller that can wait; the process window keeps its own list so
  its OCR queue does not stand still). An answer that does not come within
  `ocr_review_wait_minutes` lets the paper go on with the OCR as it is; the backfill
  takes it later.
- **An older result** (`scripts/ocr_review.py`) is corrected in place
  (`correct_existing`): backup `<cache>.pre-ocr-review-<ts>`, the cache JSON, the
  paper's passages, its figures, the Zotero sibling JSON.

**Figures keep what they have.** The server holds its figure stage to the text
before the correction (devlog 148). Here the cache JSON travels between machines
through Zotero and the backup does not, so the rows are moved instead: their keys
name the corrected text, and their captions and entries get the same corrections.
The boxes, captions and panels were made from a text that differs only in the
corrected words — "figures stay, captions get the corrections" (P03).
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import requests

from . import review_client
from .review_client import ReviewClient, ReviewGone, ReviewMismatch, ReviewRejected

logger = logging.getLogger(__name__)

PREF = 'ocr_review'
WAIT_PREF = 'ocr_review_wait_minutes'
DEFAULT_WAIT_MINUTES = 30
PROFILE = 'paleo'
BACKUP = 'pre-ocr-review'
REVERT_BACKUP = 'pre-ocr-review-revert'
#: Top-level key of a cache JSON whose review was undone by hand: the backfill leaves it.
REVERTED = 'ocr_review_reverted'
#: Top-level key: the caption and entry changes a review made, for an undo.
FIGURES = 'ocr_review_figures'
POLL_SECONDS = 10


# ── settings ────────────────────────────────────────────────────────────────

def available() -> bool:
    """The wrapper backend with a URL: the only place the OCR review runs."""
    from .preferences import get_pref
    return get_pref('ocr_backend', 'serverless') == 'wrapper' and bool(get_pref('ocr_pod_url', ''))


def enabled() -> bool:
    """New OCR results are reviewed (pref `ocr_review`, on by default)."""
    from .preferences import get_pref
    return available() and bool(get_pref(PREF, True))


def wait_seconds() -> float:
    from .preferences import get_pref
    try:
        minutes = float(get_pref(WAIT_PREF, DEFAULT_WAIT_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_WAIT_MINUTES
    return max(0.0, minutes) * 60


def client() -> ReviewClient:
    from .preferences import get_client_id, get_pref
    return ReviewClient(get_pref('ocr_pod_url', ''), get_client_id())


def stamp(now: datetime | None = None) -> str:
    return f'{now or datetime.now():%Y%m%d_%H%M%S}'


def applied_items(review: dict) -> list[dict]:
    return [it for it in review.get('items') or [] if it.get('status') == review_client.APPLIED]


def describe(review: dict) -> str:
    """'12 candidates, 3 corrected' (+ how the rest went)."""
    statuses = Counter(it.get('status') for it in review.get('items') or [])
    rest = ', '.join(f'{n} {s}' for s, n in sorted(statuses.items()) if s not in (review_client.APPLIED, 'kept'))
    return (f'{sum(statuses.values())} candidates, {statuses[review_client.APPLIED]} corrected'
            + (f' ({rest})' if rest else ''))


# ── a new OCR result ────────────────────────────────────────────────────────

def start(pdf_path: str, raw: dict, *, priority: str = 'high', apply: bool = True) -> str:
    """Submit; the job id. Raises ReviewRejected (4xx) or requests' errors."""
    return client().submit(pdf_path, raw, priority=priority, profile=PROFILE, apply=apply)['job_id']


def outcome(job_id: str, sent: dict) -> tuple[str, dict | None, str]:
    """('waiting' | 'done' | 'ended', the reviewed JSON when done, a note).

    Raises requests' errors when the wrapper does not answer — the caller waits."""
    try:
        job = client().poll(job_id)
    except ReviewGone:
        return 'ended', None, f'job {job_id[:8]} unknown to the wrapper'
    status = job['status']
    if status == review_client.DONE:
        try:
            fixed = review_client.corrected(sent, job)
        except ReviewMismatch as exc:
            return 'ended', None, f'reply not taken: {exc}'
        return 'done', fixed, describe(fixed['review'])
    if status in review_client.ENDED:
        return 'ended', None, f'{status} {job.get("error") or ""}'.strip()
    return 'waiting', None, status


def review_new(pdf_path: str, raw: dict, *, wait_s: float | None = None, notify: Callable[[str], None] | None = None,
               should_stop: Callable[[], bool] | None = None, sleep=time.sleep, clock=time.monotonic) -> tuple[dict, str]:
    """For a caller that can wait: (the reviewed result, or `raw` itself when there is
    none, a note for the log). Never raises for the review's sake."""
    try:
        job_id = start(pdf_path, raw)
    except (ReviewRejected, requests.RequestException, OSError) as exc:
        return raw, f'OCR review not started: {exc}'
    deadline = clock() + (wait_seconds() if wait_s is None else wait_s)
    while True:
        try:
            state, fixed, note = outcome(job_id, raw)
        except requests.RequestException as exc:
            state, fixed, note = 'waiting', None, f'wrapper not answering: {exc}'
        if state == 'done' and fixed is not None:
            return fixed, f'OCR review: {note}'
        if state == 'ended':
            return raw, f'OCR review ended without corrections: {note}'
        if clock() >= deadline or (should_stop and should_stop()):
            return raw, f'OCR review not back in time ({note}) — going on without it'
        if notify:
            notify(f'OCR review: {note}')
        sleep(POLL_SECONDS)


def keep_new(paper_file, sent: dict, fixed: dict) -> bool:
    """Write a reviewed new result over the unreviewed one in the cache — the
    unreviewed one kept as `.pre-ocr-review-<ts>` when a word changed. False (and
    nothing written) if the cache no longer holds the text that was reviewed."""
    from .text_extract import _save_ocr_json
    path = cache_path(paper_file)
    current = _load(path)
    if current is not None and review_client.text_digest(current) != review_client.text_digest(sent):
        logger.warning('OCR review of %s dropped: its cache changed meanwhile', paper_file.hash[:12])
        return False
    if current is not None and applied_items(fixed['review']):
        shutil.copy2(path, f'{path}.{BACKUP}-{stamp()}')
    _save_ocr_json(paper_file, fixed)
    return True


# ── an older result ─────────────────────────────────────────────────────────

class NotHere(Exception):
    """This file cannot take the review here (and asking again will not change that)."""


class TextChanged(Exception):
    """The cache is not the text that was sent: ask again about this one."""


@dataclass
class Landed:
    candidates: int = 0
    applied: int = 0
    passages: int = 0
    rekeyed: int = 0           # figure rows moved to the corrected text
    captions: int = 0          # figures whose caption or entries took a correction
    sibling: str | None = None


def cache_path(paper_file) -> str:
    from .paths import OCR_JSON_DIR
    from .text_extract import ocr_json_filename
    return os.path.join(OCR_JSON_DIR, ocr_json_filename(paper_file))


def _load(path: str) -> dict | None:
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def other_pdfs(paper_file) -> int:
    """Processed PDFs of the same paper besides this one. Passages are per paper,
    so rebuilding them from one file would drop the other's (as in fix_ocr_textlayer)."""
    from .models import PaperFile
    return (PaperFile.select().where((PaperFile.paper == paper_file.paper_id) & (PaperFile.id != paper_file.id)
                                     & (PaperFile.status == 'processed') & PaperFile.path.endswith('.pdf')).count())


def reviewed(raw: dict) -> str:
    """The review this text has had ('' none), or 'reverted'."""
    if raw.get(REVERTED):
        return 'reverted'
    review = raw.get('review')
    return str(review.get('review_version') or '?') if isinstance(review, dict) else ''


def correct_existing(paper_file, job: dict, sent_digest: str, *, now: datetime | None = None,
                     push: bool = True) -> Landed:
    """Put a finished review into a processed file. Raises TextChanged, NotHere or
    ReviewMismatch (nothing written then)."""
    path = cache_path(paper_file)
    current = _load(path)
    if current is None:
        raise NotHere('no OCR cache on this machine')
    if review_client.text_digest(current) != sent_digest:
        raise TextChanged('the cache changed since it was sent')
    if other_pdfs(paper_file):
        raise NotHere('the paper has other processed PDFs (passages are per paper)')
    fixed = review_client.corrected(current, job)
    fixed.pop(REVERTED, None)                    # asked again after an undo (--again): reviewed now
    fixed.pop(FIGURES, None)
    items = applied_items(fixed['review'])
    out = Landed(candidates=len(fixed['review']['items']), applied=len(items))
    if not items:
        from .text_extract import write_ocr_json
        write_ocr_json(path, fixed)              # the same text, with the record of its review
        return out
    _rewrite(paper_file, path, current, fixed, f'{BACKUP}-{stamp(now)}', out, push, items=items)
    return out


def revert_existing(paper_file, *, now: datetime | None = None, push: bool = True) -> Landed:
    """Undo a file's review from its own record — text, passages, figures (keys, and
    the captions and entries it changed, as recorded), sibling. Raises NotHere when
    there is none, ReviewMismatch if the text changed since."""
    path = cache_path(paper_file)
    current = _load(path)
    if current is None or not isinstance(current.get('review'), dict):
        raise NotHere('this text has no OCR review to undo')
    if other_pdfs(paper_file):
        raise NotHere('the paper has other processed PDFs (passages are per paper)')
    before = review_client.reverted(current)
    before.pop(FIGURES, None)
    version = str(current['review'].get('review_version') or '?')
    before[REVERTED] = {'review_version': version, 'at': datetime.now().isoformat(timespec='seconds')}
    out = Landed(candidates=len(current['review'].get('items') or []),
                 applied=len(applied_items(current['review'])))
    if not out.applied:
        from .text_extract import write_ocr_json
        write_ocr_json(path, before)
        return out
    _rewrite(paper_file, path, current, before, f'{REVERT_BACKUP}-{stamp(now)}', out, push,
             restore=current.get(FIGURES) or [])
    return out


def _rewrite(paper_file, path: str, before: dict, after: dict, backup: str, out: Landed, push: bool, *,
             items: list[dict] | None = None, restore: list[dict] | None = None) -> None:
    """Backup; passages, figures and the new JSON in one step; then the Zotero copy.

    The JSON is written last inside the transaction: if it cannot be written, the
    passages and figures roll back with it and nothing has changed but the backup."""
    from . import figure_share
    from .models import Figure, db
    from .text_extract import ocr_json_filename, push_sibling_json, write_ocr_json
    shutil.copy2(path, f'{path}.{backup}')
    with db.atomic():
        out.passages = rebuild_passages(paper_file.paper_id, after)
        out.rekeyed, changes = carry_figures(paper_file, before, after, items=items, restore=restore)
        out.captions = len(changes)
        if items is not None and changes:
            after = {**after, FIGURES: changes}       # what an undo puts back
        write_ocr_json(path, after)
    if after.get('figures') or Figure.select().where(Figure.paper_file == paper_file.id).exists():
        figure_share.write_to_cache(paper_file, push=False)     # the export names the new text
    if push:
        try:
            out.sibling = push_sibling_json(paper_file.paper_id, ocr_json_filename(paper_file), path)
        except Exception as exc:     # the cache is written; the Zotero copy is a courtesy
            logger.warning('OCR review: sibling JSON not pushed for %s: %s', paper_file.hash[:12], exc)
            out.sibling = f'failed: {exc}'


def rebuild_passages(paper_id: int, raw: dict) -> int:
    """The paper's passages from `raw` (search follows by trigger). Inside the caller's transaction."""
    from .models import Passage
    from .ocr_text import pages_from_raw, split_into_passages
    Passage.delete().where(Passage.paper == paper_id).execute()
    n = 0
    for page, text in pages_from_raw(raw):
        for passage in split_into_passages(text):
            Passage.create(paper=paper_id, page=page, text=passage)
            n += 1
    return n


def _identity(row) -> list:
    return [row.page, json.loads(row.bbox_page_1000), row.assembly]


def carry_figures(paper_file, before: dict, after: dict, *, items: list[dict] | None = None,
                  restore: list[dict] | None = None) -> tuple[int, list[dict]]:
    """Move the file's figure rows from the text `before` to `after`: (rows whose keys
    now name the new text, the caption and entry changes made).

    A key that named the old text names the new one — the work it records stands. A
    key naming some other text is left: that row was due before and still is.

    With `items` (a review's corrections) a caption takes a correction only where it
    copies the corrected place — the caption holds the words around it (`_context`).
    The same word elsewhere on the page may have been left as printed (12-15, live:
    `Lichakephalinae` in a caption corrected, in the body not). With `restore` (the changes a
    review recorded) an undo puts back exactly those, where they still stand. A
    caption a person locked or confirmed is theirs either way. The panels' entry digest
    moves with the entries, so changed words do not look like changed entries."""
    from . import figure_link, figure_panels
    from .models import Figure
    old_pages, new_pages = figure_link.pages_from_ocr(before), figure_link.pages_from_ocr(after)
    if old_pages is None or new_pages is None:
        return 0, []                             # a legacy markdown cache has no figures
    old, new = figure_link.ocr_digest(old_pages), figure_link.ocr_digest(new_pages)
    # Figure pages count the cache's pages in order (0-based), not their `page` numbers.
    index_of = {p.get('page'): i for i, p in enumerate(sorted(after.get('pages') or [], key=lambda p: p.get('page', 0)))}
    by_index: dict[int, list[tuple[dict, str]]] = {}
    for it in items or []:
        i = index_of.get(it['page'])
        if i is not None:
            by_index.setdefault(i, []).append((it, _context(old_pages[i], it)))
    recorded = {json.dumps(c['figure']): c for c in restore or []}
    rekeyed, changes = 0, []
    for row in Figure.select().where(Figure.paper_file == paper_file.id):
        fields = []
        for name in ('link_key', 'detect_key'):
            key = _moved(getattr(row, name) or '', old, new)
            if key != getattr(row, name):
                setattr(row, name, key)
                fields.append(name)
        rekeyed += bool(fields)
        if not (row.caption_locked or row.user_confirmed):
            if restore is not None:
                change = _put_back(row, recorded.get(json.dumps(_identity(row))), figure_panels)
            else:
                pages = {row.page, row.caption_page, *json.loads(row.caption_pages_json or '[]')}
                caption = _flat(row.caption or '')
                here = [it for page in pages for it, context in by_index.get(page, ())
                        if context and caption.count(context) == 1 and _once(row.caption or '', it['old'])]
                change = _correct_caption(row, here, figure_panels) if here else None
            if change:
                fields += ['caption', 'panel_entries_digest']
                changes.append(change)
        if fields:
            row.save(only=[getattr(Figure, name) for name in dict.fromkeys(fields)])
    return rekeyed, changes


_TAG = re.compile(r'</?[A-Za-z][^<>]*>')     # a tag; not the `< 50%` of a caption (12-15, live)
CONTEXT_CHARS = 20


def _flat(text: str) -> str:
    """Text for comparing a caption with the page it came from: no tags, entities
    read, no whitespace (line breaks and spacing differ between the two)."""
    return re.sub(r'\s+', '', html.unescape(_TAG.sub('', text)))


def _context(page: str, item: dict) -> str:
    """The corrected word with up to CONTEXT_CHARS of its own block on each side, flat;
    '' when the word is not where the item says."""
    at, word = item.get('offset'), item['old']
    if not isinstance(at, int) or page[at:at + len(word)] != word:
        return ''
    start = page.rfind('<div', 0, at)
    end = page.find('</div>', at)
    left = _flat(page[start if start >= 0 else 0:at])[-CONTEXT_CHARS:]
    right = _flat(page[at + len(word):end if end >= 0 else len(page)])[:CONTEXT_CHARS]
    return left + _flat(word) + right


def _once(text: str, word: str) -> bool:
    return len(re.findall(rf'(?<!\w){re.escape(word)}(?!\w)', text)) == 1


def _moved(key: str, old: str, new: str) -> str:
    """A stage key with the old text's digest (whole, or its 12-character head) swapped."""
    if not key or (old not in key and old[:12] not in key):
        return key
    parts = key.split('|')
    swapped = [new if p == old else new[:12] if p == old[:12] else p for p in parts]
    return '|'.join(swapped)


def _set_texts(row, caption: str | None, entries: dict, figure_panels) -> None:
    """New caption (None: same) and entry descriptions {order: text}; the panels' entry
    digest follows when it was in step."""
    current = row.ordered_entries()
    in_step = row.panel_entries_digest == figure_panels.entries_digest(current)
    for entry in current:
        if entry.order in entries:
            entry.description = entries[entry.order]
            entry.save(only=[type(entry).description])
    if caption is not None:
        row.caption = caption
    if in_step:
        row.panel_entries_digest = figure_panels.entries_digest(current)


def _correct_caption(row, items: list[dict], figure_panels) -> dict | None:
    """The corrections in this row's caption and entries: the change, or None."""
    change: dict = {'figure': _identity(row)}
    caption = review_client.correct_words(row.caption or '', items)
    if caption != (row.caption or ''):
        change['caption'] = [row.caption or '', caption]
    entries = {}
    for entry in row.ordered_entries():
        text = review_client.correct_words(entry.description or '', items)
        if text != (entry.description or ''):
            entries[entry.order] = text
            change.setdefault('entries', []).append([entry.order, entry.description or '', text])
    if len(change) == 1:
        return None
    _set_texts(row, caption if 'caption' in change else None, entries, figure_panels)
    return change


def _put_back(row, change: dict | None, figure_panels) -> dict | None:
    """Undo one recorded change where its text still stands (a later edit is kept)."""
    if not change:
        return None
    done: dict = {'figure': change['figure']}
    caption = None
    if change.get('caption') and (row.caption or '') == change['caption'][1]:
        caption = change['caption'][0]
        done['caption'] = [change['caption'][1], caption]
    now = {e.order: e.description or '' for e in row.ordered_entries()}
    entries = {}
    for order, was, became in change.get('entries') or []:
        if now.get(order) == became:
            entries[order] = was
            done.setdefault('entries', []).append([order, became, was])
    if len(done) == 1:
        return None
    _set_texts(row, caption, entries, figure_panels)
    return done


# ── who else is using the file ──────────────────────────────────────────────

FIGURE_KINDS = ('detect', 'link', 'panels')


def figure_jobs_waiting(fig_client) -> set[str]:
    """Item keys of figure jobs still out on the wrapper. A reply keyed to the old text
    would land on rows that were moved to the new one, so those files wait."""
    keys: set[str] = set()
    for job in fig_client.jobs():
        if job.get('kind') not in FIGURE_KINDS or job.get('status') not in ('queued', 'processing'):
            continue
        for item in fig_client.job(job['kind'], job['job_id']).get('items', []):
            if 'key' in item:
                keys.add(str(item['key']))
    return keys


def busy(paper_file, waiting: set[str]) -> bool:
    head = paper_file.hash[:12]
    return any(key.startswith(head) for key in waiting)
