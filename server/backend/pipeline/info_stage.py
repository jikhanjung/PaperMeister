"""The Info stage: a document's OCR text → Qwen → InfoExtraction (devlog P01 S6).

The prompt, the call and the parsing are the desktop's
(papermeister.biblio.extract_biblio_from_pages, Qwen backend). The call is
synchronous, so a pass has a time budget and beats the heartbeat between
documents — /healthz must not see a busy worker as a dead one.

- Qwen down or unreachable is waited for (DOWN_WAIT), not counted. A timeout
  while Qwen still answers a ping is this document's fault and counts.
- A wrong answer (not JSON, not an object) counts; three make gave_up.
- No text on the first pages is failed: asking again won't change it.
"""
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from library.display import refresh_display
from library.models import Document, InfoExtraction, ItemFile, Stage
from library.text_view import page_texts
from papermeister import biblio

from .models import StageRun
from .ocr_stage import load_json

log = logging.getLogger('pmserver.info')

DOWN_WAIT = timedelta(minutes=2)
#: Seconds of Qwen calls per pass: no new call starts after it (at least one per pass).
PASS_BUDGET = 40.0
#: Per call. Budget + one call stays well under the heartbeat's 120 s.
READ_TIMEOUT = 60


def enqueue(doc: Document, priority: int = StageRun.SYNC) -> StageRun:
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.INFO,
                                                  defaults={'priority': priority})
    if not created and run.state == StageRun.PENDING and priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


def _text(value, limit: int | None = None) -> str:
    s = '' if value is None else str(value).strip()
    return s[:limit] if limit else s


def _year(value) -> int | None:
    try:
        y = int(str(value).strip()[:4])
    except (TypeError, ValueError):
        return None
    return y if 1000 <= y <= 2100 else None


def save_extraction(doc: Document, pred: dict, *, source: str, model_version: str,
                    origin: str = InfoExtraction.SERVER, extracted_at: datetime | None = None,
                    refresh: bool = True, run_source: str | None = None) -> InfoExtraction:
    """One InfoExtraction from a desktop-shaped prediction dict; marks Info done.
    `run_source` names where the run's result came from, if not the origin's default."""
    authors = pred.get('authors') or []
    if isinstance(authors, str):
        authors = [a.strip() for a in authors.split(';')]
    info = InfoExtraction(
        document=doc, title=_text(pred.get('title')), year=_year(pred.get('year')),
        authors_json=[_text(a) for a in authors if _text(a)],
        journal=_text(pred.get('journal')), volume=_text(pred.get('volume'), 64),
        issue=_text(pred.get('issue'), 64), pages=_text(pred.get('pages'), 64),
        doi=_text(pred.get('doi'), 255), abstract=_text(pred.get('abstract')),
        doc_type=_text(pred.get('doc_type'), 16), language=_text(pred.get('language'), 16),
        confidence=_text(pred.get('confidence'), 8),
        needs_visual_review=bool(pred.get('needs_visual_review')), notes=_text(pred.get('notes')),
        source=source, model_version=model_version, origin=origin,
        extracted_at=extracted_at or timezone.now())
    with transaction.atomic():
        info.save()
        StageRun.objects.update_or_create(
            document=doc, stage=StageRun.INFO,
            defaults={'state': StageRun.DONE, 'error': '', 'next_check_at': None,
                      'source': run_source or (origin if origin == InfoExtraction.IMPORT else 'qwen')})
        Document.objects.filter(pk=doc.pk).update(info_state=Stage.DONE)
    if refresh:
        refresh_display(doc)
    return info


def configured() -> bool:
    return bool(settings.PMSERVER_LLM_URL)


def _filename(doc: Document) -> str:
    f = ItemFile.objects.filter(document=doc).exclude(filename='').order_by('id').first()
    return f.filename.rsplit('/', 1)[-1] if f else ''


def run_pass(now: datetime | None = None, beat: Callable[[], None] | None = None,
             budget: float = PASS_BUDGET) -> dict:
    if not configured():
        return {}
    now = now or timezone.now()
    counts = {'done': 0, 'wrong': 0, 'failed': 0}
    started = time.monotonic()
    due = (StageRun.objects.filter(Q(next_check_at__isnull=True) | Q(next_check_at__lte=now),
                                   stage=StageRun.INFO, state=StageRun.PENDING,
                                   document__ocr_state=Stage.DONE)
           .select_related('document').order_by('priority', 'id'))
    for run in due[:50]:
        if beat:
            beat()
        outcome = process(run, now)
        if outcome == 'down':
            break
        counts[outcome] = counts.get(outcome, 0) + 1
        if time.monotonic() - started > budget:     # checked after: every pass makes progress
            break
    return counts


def process(run: StageRun, now: datetime) -> str:
    doc = run.document
    raw = load_json(doc)
    pages = page_texts(raw) if raw else []
    try:
        pred, source, model_version = biblio.extract_biblio_from_pages(
            pages, backend='qwen', base_url=settings.PMSERVER_LLM_URL, filename=_filename(doc),
            read_timeout=READ_TIMEOUT)
    except ValueError as exc:
        if 'No text' in str(exc) or 'No OCR pages' in str(exc):
            _set(run, StageRun.FAILED, f'no_text: {exc}', Stage.FAILED)
            return 'failed'
        return _wrong(run, f'bad_answer: {exc}')            # json errors are ValueErrors too
    except requests.Timeout as exc:
        if biblio.references_server_alive(settings.PMSERVER_LLM_URL):
            return _wrong(run, f'timeout: {exc}')
        return _down(run, now, f'llm_down: {exc}')
    except (requests.ConnectionError, requests.HTTPError) as exc:
        return _down(run, now, f'llm_down: {exc}')
    if not isinstance(pred, dict):
        return _wrong(run, 'bad_answer: not an object')
    run.refresh_from_db(fields=['state'])
    if run.state != StageRun.PENDING:
        # Finished meanwhile — a desktop's Info came with its sync (library.results).
        # Saving this one too would put the newer row, ours, over theirs in the display.
        return 'stale'
    save_extraction(doc, pred, source=source, model_version=model_version)
    return 'done'


def _set(run: StageRun, state: str, error: str, doc_state: str) -> None:
    run.state, run.error = state, error[:2000]
    run.save(update_fields=['state', 'error', 'attempts', 'updated_at'])
    Document.objects.filter(pk=run.document_id).update(info_state=doc_state)


def _wrong(run: StageRun, error: str) -> str:
    run.attempts += 1
    if run.attempts >= StageRun.MAX_ATTEMPTS:
        _set(run, StageRun.GAVE_UP, error, Stage.FAILED)
    else:
        run.error = error[:2000]
        run.save(update_fields=['attempts', 'error', 'updated_at'])
    log.warning('info doc %s: %s (attempt %d)', run.document_id, error[:200], run.attempts)
    return 'wrong'


def _down(run: StageRun, now: datetime, error: str) -> str:
    run.next_check_at = now + DOWN_WAIT
    run.error = error[:2000]
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])
    log.warning('info: %s — waiting %s', error[:200], DOWN_WAIT)
    return 'down'
