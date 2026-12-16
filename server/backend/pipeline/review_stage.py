"""The OCR review: ocrserver looks at words that disagree with the rest of their
document and reads them off the page again (devlog 20261215_P03; the contract is
docs/WRAPPER_API.md "OCR 검토 API"; the calls and the checks are
`papermeister.review_client`). No rule of judgement is here.

A document's review is a StageRun of its own ('review'), in one of two kinds:

- **held** (`data['held_since']`): a new OCR result waits here before it becomes the
  document's text. The OCR run is done and its JSON is written, but there are no
  passages and `ocr_state` is not done, so Info, References and Figures wait too and
  read the corrected text. Never for long: after PMSERVER_REVIEW_HOLD_HOURS, at once
  when only a stopped Claude is missing (signed out, usage limit: hours, 2026-12-15),
  or when there will be no answer, the document goes on with the text as it is
  (`release`) and its review carries on as a backfill.
- **backfill**: the document has its text already. Corrections go in through
  `ocr_stage.correct_text` (backup; the figures held to what they were made from),
  its figures' captions get the same corrections, and its references are parsed again.
  Info stays.

Whether a document was reviewed is its run: none — never asked; pending or submitted —
waiting; done with `data['version']` — reviewed, or `data['reverted']` — undone by hand.
(Not a column on Document: SQLite would remake that table and lose the triggers that
keep the title search.)

The wrapper being away is waited for, not counted; a job that ends without a review
counts an attempt, and a reply that does not add up is final (it would come again).
"""
import json
import logging
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from library import blobs
from library.locks import lock_document
from library.models import Document, Figure, OcrReviewItem, Stage
from papermeister import figure_panels, review_client
from papermeister.review_client import ReviewClient, ReviewGone, ReviewMismatch, ReviewRejected

from . import ocr_stage, refs_stage
from .models import StageRun

log = logging.getLogger('pmserver.review')

POLL_HELD = timedelta(seconds=30)
POLL_BACKFILL = timedelta(minutes=5)
DOWN_WAIT = timedelta(minutes=2)
RETRY_WAIT = timedelta(hours=1)


def configured() -> bool:
    return bool(settings.PMSERVER_REVIEW and settings.PMSERVER_OCR_WRAPPER_URL)


def client() -> ReviewClient:
    return ReviewClient(settings.PMSERVER_OCR_WRAPPER_URL, settings.PMSERVER_OCR_CLIENT_ID)


def held(run: StageRun) -> bool:
    return bool(run.data.get('held_since'))


# ── queueing ────────────────────────────────────────────────────────────────

def hold(doc: Document, ocr_run: StageRun, *, source: str, now: datetime) -> None:
    """A new OCR result (its JSON is written) waits for its review."""
    with transaction.atomic():
        StageRun.objects.filter(pk=ocr_run.pk).update(
            state=StageRun.DONE, error='', source=source, external_id='', next_check_at=None, updated_at=now)
        Document.objects.filter(pk=doc.pk).update(ocr_state=Stage.RUNNING)
        StageRun.objects.update_or_create(
            document=doc, stage=StageRun.REVIEW,
            defaults={'state': StageRun.PENDING, 'priority': ocr_run.priority, 'attempts': 0, 'external_id': '',
                      'next_check_at': None, 'error': '', 'source': 'wrapper',
                      'data': {'held_since': now.isoformat(), 'ocr_source': source}})


def enqueue_backfill(doc: Document) -> StageRun:
    run, _ = StageRun.objects.get_or_create(document=doc, stage=StageRun.REVIEW,
                                            defaults={'priority': StageRun.BACKFILL, 'source': 'wrapper'})
    return run


# ── the worker's pass ───────────────────────────────────────────────────────

def run_pass(now: datetime | None = None) -> dict:
    now = now or timezone.now()
    counts = {'released': 0, 'reviewed': 0, 'submitted': 0}
    reviews = StageRun.objects.filter(stage=StageRun.REVIEW)
    active = reviews.filter(state__in=(StageRun.PENDING, StageRun.SUBMITTED))
    limit = now - timedelta(hours=settings.PMSERVER_REVIEW_HOLD_HOURS)
    for run in active.filter(data__has_key='held_since').select_related('document'):
        if not configured() or parse_datetime(run.data['held_since']) <= limit:
            release(run, 'review is off' if not configured() else 'waited too long')
            counts['released'] += 1
    if not configured():
        return counts

    due = Q(next_check_at__isnull=True) | Q(next_check_at__lte=now)
    for run in (active.filter(due, state=StageRun.SUBMITTED).select_related('document')
                .order_by('priority', 'next_check_at', 'id')):
        try:
            outcome = check(run, now)
        except requests.RequestException as exc:
            _later(run, now, DOWN_WAIT, f'poll: {exc}')
            return counts                                   # the wrapper is away: next time
        counts['reviewed'] += outcome == 'reviewed'
        counts['released'] += outcome == 'released'
    for group in (Q(priority__lt=StageRun.BACKFILL), Q(priority=StageRun.BACKFILL)):
        # Each its own share, so a backfill never keeps a new document waiting.
        room = settings.PMSERVER_REVIEW_MAX_JOBS - active.filter(group, state=StageRun.SUBMITTED).count()
        if room <= 0:
            continue
        for run in (active.filter(due, group, state=StageRun.PENDING).select_related('document')
                    .order_by('priority', 'id')[:room]):
            try:
                counts['submitted'] += submit(run, now)
            except requests.RequestException as exc:
                _later(run, now, DOWN_WAIT, f'submit: {exc}')
                log.info('review: the wrapper is away: %s', str(exc)[:200])
                return counts
    return counts


def _later(run: StageRun, now: datetime, wait: timedelta, error: str = '') -> None:
    run.next_check_at, run.error = now + wait, error[:2000]
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])


def _end(run: StageRun, state: str, error: str) -> None:
    """No review will come: the document goes on, and the run says why."""
    if held(run):
        release(run, error)
    run.state, run.error, run.external_id, run.next_check_at = state, error[:2000], '', None
    run.save(update_fields=['state', 'error', 'external_id', 'next_check_at', 'updated_at'])
    log.warning('review doc %s: %s: %s', run.document_id, state, error[:300])


def release(run: StageRun, why: str) -> None:
    """The document goes on with the OCR as it is; its review carries on as a backfill."""
    doc = run.document
    with transaction.atomic():
        source = run.data.get('ocr_source') or 'wrapper'
        run.data = {k: v for k, v in run.data.items() if k not in ('held_since', 'ocr_source')}
        run.priority = StageRun.BACKFILL
        run.save(update_fields=['data', 'priority', 'updated_at'])
        ocr_stage.save_passages(doc, ocr_stage.load_json(doc), source=source)
    log.info('review doc %s: going on without it (%s)', doc.pk, why)


def submit(run: StageRun, now: datetime) -> bool:
    doc = run.document
    raw, path = ocr_stage.load_json(doc), blobs.blob_path(doc.sha256)
    if raw is None or not path.exists():
        _end(run, StageRun.FAILED, 'no OCR JSON or no PDF here')
        return False
    if raw.get('review') and not held(run):          # corrected before it came here
        _finish(run, str(raw['review'].get('review_version') or '?'))
        return False
    priority = ('backfill' if run.priority >= StageRun.BACKFILL
                else 'high' if run.priority == StageRun.UPLOAD else 'normal')
    try:
        reply = client().submit(str(path), raw, priority=priority, profile=settings.PMSERVER_REVIEW_PROFILE)
    except ReviewRejected as exc:
        _end(run, StageRun.FAILED, f'refused: {exc}')
        return False
    run.state, run.external_id, run.error = StageRun.SUBMITTED, reply['job_id'], ''
    run.next_check_at = now if reply.get('status') == 'done' else now + (POLL_HELD if held(run) else POLL_BACKFILL)
    run.data = {**run.data, 'sent': review_client.text_digest(raw)}
    run.save()
    return True


def _claude_stopped(job: dict) -> bool:
    """Whether the job waits for nothing but a Claude that is stopped. The wrapper calls
    that 'deferred', but a job already screened was seen as 'processing' with a
    `paused_reason`. One still to be screened may need no Claude at all: not yet."""
    if job['status'] == 'deferred':
        return True
    progress = job.get('progress') or {}
    return bool(job.get('paused_reason') and progress.get('done') and not progress.get('processing'))


def check(run: StageRun, now: datetime) -> str:
    """'waiting' | 'released' | 'reviewed' | 'again' | 'ended'. Raises requests' errors when the wrapper is away."""
    doc = run.document
    try:
        job = client().poll(run.external_id)
    except ReviewGone:
        return _again(run)
    status = job['status']
    if status not in review_client.ENDED and status != review_client.DONE:
        stopped = _claude_stopped(job)
        outcome = 'waiting'
        if stopped and held(run):
            release(run, 'Claude is stopped')
            outcome = 'released'
        _later(run, now, POLL_HELD if held(run) else POLL_BACKFILL,
               f'deferred: {job.get("paused_reason") or ""}' if stopped else '')
        return outcome
    if status == 'cancelled':
        _end(run, StageRun.FAILED, f'job {run.external_id} cancelled')
        return 'ended'
    if status in review_client.ENDED:
        run.attempts += 1
        error = f'job {run.external_id} {status}: {job.get("error") or ""}'
        run.save(update_fields=['attempts', 'updated_at'])
        if run.attempts >= StageRun.MAX_ATTEMPTS:
            _end(run, StageRun.GAVE_UP, error)
            return 'ended'
        _end(run, StageRun.PENDING, error)
        _later(run, now, RETRY_WAIT, error)
        return 'ended'
    raw = ocr_stage.load_json(doc)
    if raw is None or review_client.text_digest(raw) != run.data.get('sent'):
        return _again(run)                           # the text changed meanwhile: ask about this one
    try:
        fixed = review_client.corrected(raw, job)
        land(run, fixed, now)
    except (ReviewMismatch, ocr_stage.OCRRejected) as exc:
        _end(run, StageRun.FAILED, f'reply not taken: {exc}')
        return 'ended'
    return 'reviewed'


def _again(run: StageRun) -> str:
    run.state, run.external_id, run.next_check_at = StageRun.PENDING, '', None
    run.save(update_fields=['state', 'external_id', 'next_check_at', 'updated_at'])
    return 'again'


# ── taking a review ─────────────────────────────────────────────────────────

def land(run: StageRun, fixed: dict, now: datetime) -> int:
    """Put a checked review into the document. Returns how many words it changed."""
    doc, items = run.document, fixed['review']['items']
    applied = [it for it in items if it['status'] == review_client.APPLIED]
    if held(run):
        # Nothing has read the text yet, so this is simply the OCR result.
        if applied:
            ocr_stage.backup_json(doc, f'pre-review-{stamp(now)}')
        ocr_stage.write_json(doc, fixed)
        ocr_stage.save_passages(doc, fixed, source=run.data.get('ocr_source') or 'wrapper')
        run.data = {k: v for k, v in run.data.items() if k not in ('held_since', 'ocr_source')}
    elif applied:
        ocr_stage.correct_text(doc, fixed, backup=f'pre-review-{stamp(now)}')
        correct_captions(doc, applied)
        refs_stage.enqueue(doc, StageRun.BACKFILL, reopen=True)
    else:
        ocr_stage.write_json(doc, fixed)             # the same text, with the record of its review
    record(doc, fixed['review'])
    _finish(run, str(fixed['review']['review_version']))
    log.info('review doc %s: %d candidates, %d corrected', doc.pk, len(items), len(applied))
    return len(applied)


def _finish(run: StageRun, version: str) -> None:
    run.state, run.external_id, run.error, run.attempts, run.next_check_at = StageRun.DONE, '', '', 0, None
    run.data = {'version': version}
    run.save()


def stamp(now: datetime) -> str:
    return f'{timezone.localtime(now):%Y%m%d_%H%M%S}'


ITEM_TEXT = ('old', 'cand', 'new', 'signal', 'label', 'screen', 'screen_read', 'final', 'final_read', 'status')


def record(doc: Document, review: dict) -> None:
    """The rows behind lists and counts; the JSON's own `review` is the original."""
    rows = []
    for it in review['items']:
        row = OcrReviewItem(document=doc, review_version=str(review['review_version'])[:64], page=it['page'],
                            offset=it.get('offset'), new_offset=it.get('new_offset'), n=it.get('n'),
                            bbox=it.get('bbox'), **{k: bool(it.get(k))
                                                    for k in ('italic', 'needs_opus', 'reread', 'cached')})
        for name in ITEM_TEXT:
            value = str(it.get(name) or '')
            size = OcrReviewItem._meta.get_field(name).max_length
            setattr(row, name, value[:size] if size else value)
        rows.append(row)
    with transaction.atomic():
        lock_document(doc.pk)
        OcrReviewItem.objects.filter(document=doc).delete()
        OcrReviewItem.objects.bulk_create(rows, batch_size=1000)


def correct_captions(doc: Document, applied: list[dict]) -> int:
    """The same corrections in the captions copied from the old text: only on figures
    that stand on, or take their caption from, the corrected page; a caption a person
    has touched is theirs. Boxes and panels stay: the panels' key is moved along, so
    changed words do not look like changed entries."""
    n = 0
    for fig in Figure.objects.filter(document=doc, caption_locked=False, user_confirmed=False):
        pages = {fig.page, fig.caption_page, *json.loads(fig.caption_pages_json or '[]')}
        items = [it for it in applied if it['page'] in pages]
        if not items:
            continue
        entries = fig.ordered_entries()
        in_step = fig.panel_entries_digest == figure_panels.entries_digest(entries)
        changed = []
        for entry in entries:
            text = review_client.correct_words(entry.description, items)
            if text != entry.description:
                entry.description = text
                changed.append(entry)
        caption = review_client.correct_words(fig.caption, items)
        if not changed and caption == fig.caption:
            continue
        with transaction.atomic():
            for entry in changed:
                entry.save(update_fields=['description'])
            fig.caption = caption
            if in_step:
                fig.panel_entries_digest = figure_panels.entries_digest(entries)
            fig.save(update_fields=['caption', 'panel_entries_digest'])
        n += 1
    return n


def revert(doc: Document, now: datetime) -> int:
    """Undo a document's review from its own record — the text and the captions.
    Returns how many words went back. Raises ReviewMismatch if the text has changed since."""
    raw = ocr_stage.load_json(doc)
    if not raw or not raw.get('review'):
        raise ReviewMismatch('this text has no review to undo')
    old = review_client.reverted(raw)
    undone = [{**it, 'old': it['new'], 'new': it['old']} for it in raw['review']['items']
              if it['status'] == review_client.APPLIED]
    if undone:
        ocr_stage.correct_text(doc, old, backup=f'pre-revert-{stamp(now)}')
        correct_captions(doc, undone)
        refs_stage.enqueue(doc, StageRun.BACKFILL, reopen=True)
    else:
        ocr_stage.write_json(doc, old)
    OcrReviewItem.objects.filter(document=doc).delete()
    # Done, so a backfill does not bring the corrections back.
    StageRun.objects.update_or_create(
        document=doc, stage=StageRun.REVIEW,
        defaults={'state': StageRun.DONE, 'external_id': '', 'next_check_at': None, 'error': '',
                  'data': {'reverted': raw['review']['review_version']}})
    return len(undone)
