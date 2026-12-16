"""Calling ocrserver's OCR review (`/tasks/review`, docs/WRAPPER_API.md "OCR 검토 API").

The wrapper owns every rule of judgement; this side sends a PDF with its OCR JSON,
checks what comes back, and can undo it (devlog 20261215_P03). Used by the server and
the desktop: no Django, peewee or Qt here.

**The check does not trust the returned text.** Every correction names its place and
both words, so the corrected pages are made here from what was sent, and the reply is
taken only if it says exactly the same. A contract that drifts, or a reply about some
other text, then costs a review — never the document.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re

import requests

from .ocr import PAGE_READ_FIELDS

#: Finished, and there is a review to read.
DONE = 'done'
#: Finished without one. `expired`: it was done, but its files are gone (7 days).
ENDED = frozenset({'failed', 'cancelled', 'expired'})
STATES = frozenset({'queued', 'processing', 'deferred', DONE}) | ENDED

APPLIED = 'applied'


class ReviewRejected(Exception):
    """The wrapper refused the request (HTTP 4xx): asking again will not help."""


class ReviewMismatch(Exception):
    """The reply does not follow the contract, or is not about the text we sent."""


class ReviewGone(Exception):
    """The wrapper does not know the job."""


def without_review(raw: dict) -> dict:
    return {k: v for k, v in raw.items() if k != 'review'}


def to_send(raw: dict) -> dict:
    """What the wrapper gets to review: the text, not the notes on how it was read."""
    return {**without_review(raw),
            'pages': [{k: v for k, v in p.items() if k not in PAGE_READ_FIELDS}
                      for p in raw.get('pages', [])]}


def text_digest(raw: dict) -> str:
    """What a review is about: the pages, whatever else the JSON says."""
    pages = [[p.get('page'), p.get('markdown') or ''] for p in raw.get('pages', [])]
    return hashlib.sha256(json.dumps(pages, ensure_ascii=False).encode('utf-8')).hexdigest()


class ReviewClient:
    def __init__(self, base_url: str, client_id: str, http=requests):
        self.base, self.client_id, self.http = base_url.rstrip('/'), client_id, http

    def submit(self, pdf_path: str, raw: dict, *, priority: str = 'normal', profile: str = 'paleo',
               apply: bool = True) -> dict:
        """{'job_id', 'status', …}. Raises ReviewRejected on a 4xx, requests' errors
        when the wrapper is not there."""
        body = json.dumps(to_send(raw), ensure_ascii=False).encode('utf-8')
        with open(pdf_path, 'rb') as f:
            resp = self.http.post(
                f'{self.base}/tasks/review',
                files={'file': (os.path.basename(pdf_path), f, 'application/pdf'),
                       'ocr_json': ('ocr.json', body, 'application/json')},
                data={'client_id': self.client_id, 'priority': priority, 'profile': profile,
                      'apply': 'true' if apply else 'false'},
                timeout=300)
        if 400 <= resp.status_code < 500:
            raise ReviewRejected(f'HTTP {resp.status_code} {resp.text[:300]}')
        resp.raise_for_status()
        reply = _json(resp, 'submit')
        if not reply.get('job_id'):
            raise requests.RequestException(f'review submit: no job_id in {str(reply)[:200]}')
        return reply

    def poll(self, job_id: str) -> dict:
        resp = self.http.get(f'{self.base}/tasks/review/{job_id}', timeout=60)
        if resp.status_code == 404:
            raise ReviewGone(job_id)
        resp.raise_for_status()
        job = _json(resp, f'poll of {job_id}')
        if job.get('status') not in STATES:
            raise requests.RequestException(f'review {job_id}: unknown status {job.get("status")!r}')
        return job


def _json(resp, what: str) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise requests.RequestException(f'review {what}: HTTP {resp.status_code}, not a JSON object: '
                                        f'{(resp.text or "")[:80]!r}')
    return data


# ── checking a reply ────────────────────────────────────────────────────────

def items_of(job: dict) -> tuple[str, list[dict]]:
    """(review_version, items) of a finished job; unknown fields are left alone."""
    review = job.get('review')
    if not isinstance(review, dict) or not review.get('review_version') or not isinstance(review.get('items'), list):
        raise ReviewMismatch('no review, or one without review_version and items')
    for it in review['items']:
        if not isinstance(it, dict) or not isinstance(it.get('page'), int) \
                or not isinstance(it.get('old'), str) or not it['old'] or not it.get('status'):
            raise ReviewMismatch(f'an item without page, old and status: {str(it)[:200]}')
    return str(review['review_version']), review['items']


def corrected(sent: dict, job: dict) -> dict:
    """`sent` with the review's corrections made, and the review under 'review'.

    Raises ReviewMismatch unless the wrapper's own corrected pages are the same."""
    _, items = items_of(job)
    pages = [dict(p) for p in sent.get('pages', [])]
    by_page = {p.get('page'): p for p in pages}
    edits: dict[int, list[tuple[int, str, str]]] = {}
    for it in items:
        if it['status'] != APPLIED:
            continue
        offset, new = it.get('offset'), it.get('new')
        if not isinstance(offset, int) or offset < 0 or not isinstance(new, str) or not new.strip() \
                or '<' in new or '&' in new:
            raise ReviewMismatch(f'a correction that cannot be made: {str(it)[:200]}')
        edits.setdefault(it['page'], []).append((offset, it['old'], new))
    for page_no, changes in edits.items():
        page = by_page.get(page_no)
        if page is None:
            raise ReviewMismatch(f'a correction on page {page_no}, which was not sent')
        page['markdown'] = _replace(page.get('markdown') or '', changes, f'page {page_no}')
    reply = job.get('ocr')
    theirs = reply.get('pages') if isinstance(reply, dict) else None
    if not isinstance(theirs, list) or len(theirs) != len(pages):
        raise ReviewMismatch('the corrected OCR does not have the pages that were sent')
    for ours, other in zip(pages, theirs, strict=True):
        if not isinstance(other, dict) or other.get('page') != ours.get('page') \
                or (other.get('markdown') or '') != (ours.get('markdown') or ''):
            raise ReviewMismatch(f'page {ours.get("page")}: the corrected text is not the sent text '
                                 'with the listed corrections')
    return {**without_review(sent), 'pages': pages, 'review': copy.deepcopy(job['review'])}


def _replace(text: str, changes: list[tuple[int, str, str]], where: str) -> str:
    """Each (offset, old, new), offsets in `text`; from the end, so they stay true."""
    end = len(text)
    for offset, old, new in sorted(changes, reverse=True):
        if offset + len(old) > end or text[offset:offset + len(old)] != old:
            raise ReviewMismatch(f'{where}: {old!r} is not at {offset}')
        text = text[:offset] + new + text[offset + len(old):]
        end = offset
    return text


def reverted(raw: dict) -> dict:
    """The text before its review, from the review's own record. Raises ReviewMismatch
    if the text has changed since (then only the backup can say)."""
    _, items = items_of(raw)
    pages = [dict(p) for p in raw.get('pages', [])]
    by_page = {p.get('page'): p for p in pages}
    edits: dict[int, list[tuple[int, str, str]]] = {}
    for it in items:
        if it['status'] == APPLIED:
            if not isinstance(it.get('new_offset'), int) or not isinstance(it.get('new'), str) \
                    or it['page'] not in by_page:
                raise ReviewMismatch(f'a correction without its place: {str(it)[:200]}')
            edits.setdefault(it['page'], []).append((it['new_offset'], it['new'], it['old']))
    for page_no, changes in edits.items():
        by_page[page_no]['markdown'] = _replace(by_page[page_no].get('markdown') or '', changes, f'page {page_no}')
    return {**without_review(raw), 'pages': pages}


# ── the same corrections in a caption ───────────────────────────────────────

def correct_words(text: str, items: list[dict]) -> str:
    """`text` with each applied correction made where its word stands exactly once, as a
    word. For caption text copied out of the OCR before it was reviewed."""
    for it in items:
        if it.get('status') != APPLIED or not it.get('new') or it['old'] not in text:
            continue
        found = list(re.finditer(rf'(?<!\w){re.escape(it["old"])}(?!\w)', text))
        if len(found) == 1:
            text = text[:found[0].start()] + it['new'] + text[found[0].end():]
    return text
