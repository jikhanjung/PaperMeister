"""The References stage: OCR text → references section → Qwen → Reference rows (S7).

Finding the section, splitting it and the LLM parsing are the desktop's
(papermeister.biblio.extract_references_from_pages). One paper can take minutes
(a nomenclator has 2,000 entries), so each parse runs on a thread of its own,
up to PMSERVER_REFS_MAX_JOBS papers at once (the desktop's refs_workers); the worker's main loop keeps beating, OCR and Info keep going,
and the database is written only from the main thread — the thread gets the page
texts and returns entries, as on the desktop (`refs_workers`).

- Qwen down: the parse is thrown away and the paper waits (not counted).
- PARTIAL (batches skipped while Qwen still answers): what parsed is saved and
  shown, the attempt counts, and the paper is parsed again later; after three it
  stays as it is (gave_up) — the desktop's references_attempts.
- No references section: done with none (a letter, an abstract …).
- A paper's references are resolved as they are saved; refs.sweep finds the
  ones that a later document answers.
"""
import logging
import threading
from concurrent.futures import Future
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from library import refs
from library.models import Document, Reference, Stage
from library.text_view import page_texts
from papermeister import biblio

from .models import StageRun
from .ocr_stage import load_json

log = logging.getLogger('pmserver.refs')

DOWN_WAIT = timedelta(minutes=2)
PARTIAL_WAIT = timedelta(hours=1)
READ_TIMEOUT = 480          # the desktop's default per batch
RECOVERY_WAIT = 900         # a 5xx (model restarting) is waited out inside the parse



class DaemonExecutor:
    """One daemon thread per parse. Not a ThreadPoolExecutor: its threads are joined
    at exit, so a stopping worker would wait out a long LLM call (and be killed by
    docker anyway). An unfinished parse leaves the run pending: it starts again."""

    def submit(self, fn, *args) -> Future:
        fut: Future = Future()

        def work():
            if not fut.set_running_or_notify_cancel():
                return
            try:
                fut.set_result(fn(*args))
            except BaseException as exc:  # noqa: BLE001 — handed to collect()
                fut.set_exception(exc)
        threading.Thread(target=work, name='refs', daemon=True).start()
        return fut


EXECUTOR = DaemonExecutor()
_jobs: list[dict] = []          # {'run', 'future'} for each parse in flight


def enqueue(doc: Document, priority: int = StageRun.SYNC, reopen: bool = False) -> StageRun:
    """Queue a document. `reopen`: its text was corrected, so a finished run parses it
    again; the rows there now stay until the new ones replace them."""
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.REFS,
                                                  defaults={'priority': priority})
    if not created and reopen and run.state in (StageRun.DONE, StageRun.FAILED, StageRun.GAVE_UP):
        run.state, run.attempts, run.error, run.next_check_at = StageRun.PENDING, 0, '', None
        run.priority = priority
        run.save(update_fields=['state', 'attempts', 'error', 'next_check_at', 'priority', 'updated_at'])
    elif not created and run.state == StageRun.PENDING and priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


def configured() -> bool:
    return bool(settings.PMSERVER_LLM_URL)


def busy() -> bool:
    return bool(_jobs)


def _parse(pages: list, label: str):
    """On the refs thread: no database here."""
    return biblio.extract_references_from_pages(
        pages, backend='qwen', base_url=settings.PMSERVER_LLM_URL,
        read_timeout=READ_TIMEOUT, recovery_wait=RECOVERY_WAIT, label=label)


def run_pass(now: datetime | None = None) -> dict:
    """Collect finished parses; start more while there is room; sweep."""
    if not configured():
        return {}
    now = now or timezone.now()
    counts = {'done': 0, 'partial': 0, 'failed': 0, 'started': 0, 'swept': 0}
    room = max(1, settings.PMSERVER_REFS_MAX_JOBS)
    for _ in range(2):          # collect, start; an executor that finishes at once collects again
        for job in [j for j in _jobs if j['future'].done()]:
            _jobs.remove(job)
            outcome = collect(job['run'], job['future'], now)
            if outcome in counts:
                counts[outcome] += 1
        while len(_jobs) < room and start(now):
            counts['started'] += 1
        if not any(j['future'].done() for j in _jobs):
            break
    counts['swept'] = refs.sweep()
    return counts


def start(now: datetime) -> bool:
    due = (StageRun.objects.filter(Q(next_check_at__isnull=True) | Q(next_check_at__lte=now),
                                   stage=StageRun.REFS, state=StageRun.PENDING,
                                   document__ocr_state=Stage.DONE)
           .exclude(id__in=[j['run'].id for j in _jobs])
           .select_related('document').order_by('priority', 'id'))
    for run in due[:5]:
        raw = load_json(run.document)
        pages = page_texts(raw) if raw else []
        if not any(pages):
            _set(run, StageRun.FAILED, 'no_text: no OCR pages', Stage.FAILED)
            continue
        _jobs.append({'run': run, 'future': EXECUTOR.submit(_parse, pages, f'doc {run.document_id}')})
        return True
    return False


def collect(run: StageRun, fut: Future, now: datetime) -> str:
    run.refresh_from_db()
    if run.state != StageRun.PENDING:          # retried or changed by hand meanwhile
        return 'stale'
    try:
        entries, source, model_version, complete, skipped = fut.result()
    except ValueError as exc:
        _set(run, StageRun.FAILED, f'no_text: {exc}', Stage.FAILED)
        return 'failed'
    except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
        return _down(run, now, f'llm_down: {exc}')
    except Exception as exc:  # noqa: BLE001 — anything else from the parse counts against the paper
        return _attempt(run, now, f'{exc.__class__.__name__}: {exc}', partial=False)
    if not complete and not biblio.references_server_alive(settings.PMSERVER_LLM_URL):
        return _down(run, now, 'llm_down: batches failed and Qwen does not answer')
    if run.priority == StageRun.BACKFILL and not (complete and entries) \
            and Reference.objects.filter(citing_id=run.document_id).exists():
        # A second look at a corrected text must not cost the references it had.
        log.warning('refs doc %s: parsed again with %d references, %s; the earlier ones stay', run.document_id,
                    len(entries), 'complete' if complete else 'partial')
        if not complete:
            return _attempt(run, now, f'partial again, the earlier references stay: {biblio.describe_skips(skipped)}',
                            partial=True)
        n = Reference.objects.filter(citing_id=run.document_id).count()
    else:
        n = refs.save(run.document, entries, source=source, model_version=model_version)
    if complete:
        run.state, run.attempts, run.error, run.source, run.next_check_at = \
            StageRun.DONE, 0, '', 'qwen', None
        run.save(update_fields=['state', 'attempts', 'error', 'source', 'next_check_at', 'updated_at'])
        Document.objects.filter(pk=run.document_id).update(refs_state=Stage.DONE)
        log.info('refs doc %s: %d references', run.document_id, n)
        return 'done'
    return _attempt(run, now, f'partial ({n} saved): {biblio.describe_skips(skipped)}', partial=True)


def _set(run: StageRun, state: str, error: str, doc_state: str) -> None:
    run.state, run.error = state, error[:2000]
    run.save(update_fields=['state', 'error', 'attempts', 'updated_at'])
    Document.objects.filter(pk=run.document_id).update(refs_state=doc_state)


def _attempt(run: StageRun, now: datetime, error: str, *, partial: bool) -> str:
    run.attempts += 1
    run.source = 'qwen'
    log.warning('refs doc %s: %s (attempt %d)', run.document_id, error[:200], run.attempts)
    if run.attempts >= StageRun.MAX_ATTEMPTS:
        has_rows = Reference.objects.filter(citing_id=run.document_id).exists()
        _set(run, StageRun.GAVE_UP, error, Stage.DONE if has_rows else Stage.FAILED)
        return 'partial' if partial else 'failed'
    run.error, run.next_check_at = error[:2000], now + PARTIAL_WAIT
    run.save(update_fields=['attempts', 'error', 'source', 'next_check_at', 'updated_at'])
    return 'partial' if partial else 'failed'


def _down(run: StageRun, now: datetime, error: str) -> str:
    run.next_check_at, run.error = now + DOWN_WAIT, error[:2000]
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])
    log.warning('refs: %s — waiting %s', error[:200], DOWN_WAIT)
    return 'down'
