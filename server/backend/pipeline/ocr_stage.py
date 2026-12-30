"""The OCR stage: a document's PDF → the ocrserver wrapper → OCR JSON + Passages.

Submitting and collecting are separate (devlog 20261207_P01, "워커"): a pass first
checks the submitted jobs that are due, then submits pending ones while fewer than
`PMSERVER_OCR_MAX_JOBS` are out. A restarted worker carries on from `external_id`.

- The wrapper down or unreachable is waited for, not counted as an attempt.
- A wrong answer (job failed, too few pages, no text) counts; three make gave_up.
- An answer with some pages missing is not taken at once: the document is asked for again
  (`_short`), twice at most, since a PDF can have pages that never load.
- What can't succeed as it is (larger than the wrapper takes, encrypted) is failed.

Results are the desktop's: the JSON is kept as the wrapper gave it (the shape
`papermeister.ocr.ocr_pdf` saves) at `<data>/ocr_json/ab/cd/<sha256>.json`, and the
passages come from papermeister.ocr_text, as on the desktop.
"""
import json
import logging
import os
import shutil
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from django.conf import settings
from django.db import OperationalError, transaction
from django.db.models import Q
from django.utils import timezone

from library import blobs
from library.locks import lock_document
from library.models import Document, Passage, Stage
from papermeister import ocr, ocr_text

from .models import StageRun

log = logging.getLogger('pmserver.ocr')

POLL_EVERY = timedelta(seconds=30)
DOWN_WAIT = timedelta(minutes=2)
#: A result with pages missing: how long to wait before asking again, and how many times.
SHORT_WAIT = timedelta(minutes=10)
SHORT_TRIES = 2


class OCRRejected(Exception):
    """The result is not acceptable (counts as an attempt)."""


# ── queueing ────────────────────────────────────────────────────────────────

def enqueue(doc: Document, priority: int = StageRun.SYNC) -> StageRun:
    """Make sure the document has an OCR run; a higher priority (lower number) wins."""
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.OCR,
                                                  defaults={'priority': priority})
    if not created and run.state == StageRun.PENDING and priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


# ── results ─────────────────────────────────────────────────────────────────

def write_json(doc: Document, raw: dict) -> Path:
    target = blobs.ocr_json_path(doc.sha256)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix='.part')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(raw, f, ensure_ascii=False)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target


def _passage_rows(doc: Document, raw: dict) -> list[Passage]:
    rows = [Passage(document=doc, page=page, text=text)
            for page, page_text in ocr_text.pages_from_raw(raw)
            for text in ocr_text.split_into_passages(page_text)]
    if not rows:
        raise OCRRejected('ocr_empty (0 pages / no text)')
    return rows


def _replace_passages(doc: Document, rows: list[Passage]) -> None:
    lock_document(doc.pk)
    Passage.objects.filter(document=doc).delete()
    Passage.objects.bulk_create(rows, batch_size=1000)
    from . import embed_stage  # new words: their vectors (kept chunks are not sent again)
    priority = (StageRun.objects.filter(document=doc, stage=StageRun.OCR)
                .values_list('priority', flat=True).first())
    embed_stage.enqueue(doc, StageRun.SYNC if priority is None else priority)


def rebuild_passages(doc: Document, raw: dict) -> int:
    """Replace the passages with those of `raw` and nothing else: no stage is queued
    and no state moves. For corrected text; a new OCR result goes through
    `save_passages`. Waits out a busy database (the worker writes too)."""
    for attempt in range(10):
        rows = _passage_rows(doc, raw)
        try:
            with transaction.atomic():
                _replace_passages(doc, rows)
            return len(rows)
        except OperationalError:
            if attempt == 9:
                raise
            time.sleep(3)
    raise AssertionError('unreachable')


def backup_json(doc: Document, suffix: str) -> None:
    """Keep the OCR JSON as it is now, beside itself. Do not clean these up: the
    figures of a corrected document are held to one (`figs_stage.hold_text`)."""
    path = blobs.ocr_json_path(doc.sha256)
    shutil.copy2(path, path.with_name(f'{path.name}.{suffix}'))


def correct_text(doc: Document, raw: dict, *, backup: str) -> int:
    """Put corrected text in place of the OCR the document has: the old JSON is kept
    beside it as `<sha>.json.<backup>`, the Figures stage is held to the text its
    figures were made from, then the JSON and the passages are replaced."""
    from . import figs_stage
    _passage_rows(doc, raw)          # refuse an empty text before anything is written
    backup_json(doc, backup)
    figs_stage.hold_text(doc, raw)   # before the text changes: until it does, the hold has no effect
    write_json(doc, raw)
    return rebuild_passages(doc, raw)


def save_passages(doc: Document, raw: dict, *, source: str) -> int:
    """Replace the document's passages with those of `raw`; mark OCR done.
    Raises OCRRejected if there is no text at all."""
    rows = _passage_rows(doc, raw)
    with transaction.atomic():
        _replace_passages(doc, rows)
        StageRun.objects.update_or_create(
            document=doc, stage=StageRun.OCR,
            defaults={'state': StageRun.DONE, 'error': '', 'source': source, 'external_id': '',
                      'next_check_at': None})
        Document.objects.filter(pk=doc.pk).update(ocr_state=Stage.DONE)
        from . import figs_stage, info_stage, refs_stage  # all read OCR results from here
        priority = (StageRun.objects.filter(document=doc, stage=StageRun.OCR)
                    .values_list('priority', flat=True).first())
        priority = StageRun.SYNC if priority is None else priority
        info_stage.enqueue(doc, priority)       # Info and References read the OCR
        refs_stage.enqueue(doc, priority)
        figs_stage.enqueue(doc, priority, reopen=True)   # new text: assemble again
    return len(rows)


def load_json(doc: Document) -> dict | None:
    path = blobs.ocr_json_path(doc.sha256)
    if not path.exists():
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


# ── the worker's pass ───────────────────────────────────────────────────────

def configured() -> bool:
    return bool(settings.PMSERVER_OCR_WRAPPER_URL)


def run_pass(now: datetime | None = None) -> dict:
    """Collect what's due, then submit. Returns counts, for the log."""
    if not configured():
        return {}
    ocr.configure(wrapper_url=settings.PMSERVER_OCR_WRAPPER_URL, client_id=settings.PMSERVER_OCR_CLIENT_ID)
    now = now or timezone.now()
    counts = {'collected': 0, 'submitted': 0}
    for run in StageRun.objects.filter(stage=StageRun.OCR, state=StageRun.SUBMITTED,
                                       next_check_at__lte=now).select_related('document'):
        if not check(run, now):
            break                       # the wrapper is down: try again next pass
        run.refresh_from_db(fields=['state'])
        counts['collected'] += run.state != StageRun.SUBMITTED
    out = StageRun.objects.filter(stage=StageRun.OCR, state=StageRun.SUBMITTED).count()
    room = settings.PMSERVER_OCR_MAX_JOBS - out
    if room > 0:
        due = StageRun.objects.filter(Q(next_check_at__isnull=True) | Q(next_check_at__lte=now),
                                      stage=StageRun.OCR, state=StageRun.PENDING)
        for run in due.select_related('document').order_by('priority', 'id')[:room]:
            if not submit(run, now):
                break
            counts['submitted'] += run.state == StageRun.SUBMITTED
    return counts


def _later(run: StageRun, now: datetime, wait: timedelta, error: str = '') -> None:
    run.next_check_at = now + wait
    if error:
        run.error = error
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])


def _wrong(run: StageRun, error: str) -> None:
    """A wrong answer: count it; back to pending, or gave_up after MAX_ATTEMPTS."""
    run.attempts += 1
    run.error = error[:2000]
    run.external_id = ''
    run.next_check_at = None
    run.state = StageRun.GAVE_UP if run.attempts >= StageRun.MAX_ATTEMPTS else StageRun.PENDING
    run.save()
    Document.objects.filter(pk=run.document_id).update(
        ocr_state=Stage.FAILED if run.state == StageRun.GAVE_UP else Stage.PENDING)
    log.warning('OCR %s for %s (attempt %d): %s', run.state, run.document.sha256[:12], run.attempts, error)


def _short(run: StageRun, raw: dict, now: datetime) -> bool:
    """Whether to ask again instead of taking `raw`, because pages are missing from it.

    Pages fail when ocrserver restarts under a job (HTTP 502, 2026-12-30), and it may finish
    them itself just after we looked (2026-12-24). A new submit covers both: the wrapper
    reads a job that ended with errors again, and hands back one that is whole by now.
    What is missing after SHORT_TRIES is taken as unreadable and noted in
    `data['missing_pages']` (1-based). An answer worse than one before is a wrong answer."""
    have = {p['page'] for p in raw['pages']}
    missing = [n + 1 for n in range(int(raw.get('total_pages') or 0)) if n not in have]
    data = {k: v for k, v in run.data.items() if k not in ('short', 'missing_pages')}
    seen = run.data.get('short') or {'tries': 0, 'pages': 0}
    if missing and seen['tries'] < SHORT_TRIES:
        run.data = {**data, 'short': {'tries': seen['tries'] + 1, 'pages': max(seen['pages'], len(have))}}
        run.state, run.external_id, run.next_check_at = StageRun.PENDING, '', now + SHORT_WAIT
        run.error = f'{len(missing)} of {raw["total_pages"]} pages missing ({missing[:20]}): asking again'
        run.save()
        Document.objects.filter(pk=run.document_id).update(ocr_state=Stage.PENDING)
        log.warning('OCR for %s: %s', run.document.sha256[:12], run.error)
        return True
    if missing and len(have) < seen['pages']:
        raise OCRRejected(f'{len(have)} pages where an earlier answer had {seen["pages"]}')
    if missing:
        log.warning('OCR for %s: taken without pages %s', run.document.sha256[:12], missing[:20])
        data['missing_pages'] = missing
    if data != run.data:
        run.data = data
        run.save(update_fields=['data', 'updated_at'])
    return False


def _fail(run: StageRun, error: str) -> None:
    run.state, run.error, run.next_check_at = StageRun.FAILED, error, None
    run.save()
    Document.objects.filter(pk=run.document_id).update(ocr_state=Stage.FAILED)
    log.warning('OCR failed for %s: %s', run.document.sha256[:12], error)


def submit(run: StageRun, now: datetime) -> bool:
    """Submit one; False if the wrapper is unreachable (stop submitting this pass)."""
    doc = run.document
    path = blobs.blob_path(doc.sha256)
    if not path.exists():
        _fail(run, 'no_blob (the PDF is not on the server)')
        return True
    if doc.size > settings.PMSERVER_OCR_MAX_BYTES:
        _fail(run, f'too_large ({doc.size / 1e6:.0f} MB; OCR takes up to {settings.PMSERVER_OCR_MAX_BYTES / 1e6:.0f} MB, '
                   'PMSERVER_OCR_MAX_MB)')
        return True
    if doc.encrypted:
        _fail(run, 'encrypted_pdf (password-protected)')
        return True
    try:
        job_id, _pages, _in_progress = ocr.wrapper_submit(str(path))
    except requests.RequestException as exc:
        if isinstance(exc, requests.HTTPError) and exc.response is not None and 400 <= exc.response.status_code < 500:
            _wrong(run, f'submit refused: HTTP {exc.response.status_code} {exc.response.text[:300]}')
            return True
        _later(run, now, DOWN_WAIT, f'wrapper unreachable: {exc}')
        log.info('OCR wrapper unreachable: %s', exc)
        return False
    except ocr.WrapperReplyNotJSON as exc:
        _later(run, now, DOWN_WAIT, f'submit: {exc}')
        return False
    run.state, run.external_id, run.next_check_at, run.error = StageRun.SUBMITTED, job_id, now + POLL_EVERY, ''
    run.save()
    Document.objects.filter(pk=doc.pk).update(ocr_state=Stage.RUNNING)
    return True


def check(run: StageRun, now: datetime) -> bool:
    """Check one submitted job; False if the wrapper is unreachable."""
    try:
        job = ocr.wrapper_poll(run.external_id)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            # The wrapper forgot the job (restarted, cleaned up): submit again; not the document's fault.
            run.state, run.external_id, run.next_check_at = StageRun.PENDING, '', None
            run.save()
            return True
        _later(run, now, DOWN_WAIT, f'poll: {exc}')
        return False
    except (requests.RequestException, ocr.WrapperReplyNotJSON, ValueError) as exc:
        # Not JSON: while it restarts, the wrapper's proxy answers 200 with a page that says so.
        _later(run, now, DOWN_WAIT, f'poll: {exc}')
        return False

    status = job.get('status')
    if status in ('queued', 'processing'):
        _later(run, now, POLL_EVERY)
        return True
    if status == 'failed':
        _wrong(run, f'wrapper job {run.external_id} failed')
        return True
    if status not in ('done', 'done_with_errors'):
        _wrong(run, f'wrapper job {run.external_id}: unknown status {status!r}')
        return True

    raw_pages, total = ocr.wrapper_collect(job)
    raw = {
        'pdf': f'{run.document.sha256}.pdf',
        'processed_at': datetime.now().isoformat(),
        'total_pages': total,
        'done_pages': len(raw_pages),
        'pages': sorted(raw_pages.values(), key=lambda p: p['page']),
    }
    try:
        existing = load_json(run.document) or {}
        ocr_text.check_coverage(raw, had_pages=len(existing.get('pages') or []))
        _passage_rows(run.document, raw)    # no text at all is a wrong answer, not something to review
        if _short(run, raw, now):
            return True
        write_json(run.document, raw)
        from . import review_stage
        if review_stage.configured():       # the text is the document's once it is reviewed
            review_stage.hold(run.document, run, source='wrapper', now=now)
            log.info('OCR read for %s: %d pages, on to its review', run.document.sha256[:12], len(raw_pages))
            return True
        n = save_passages(run.document, raw, source='wrapper')
    except (ocr_text.IncompleteOCR, OCRRejected) as exc:
        _wrong(run, str(exc))
        return True
    log.info('OCR done for %s: %d pages, %d passages', run.document.sha256[:12], len(raw_pages), n)
    return True
