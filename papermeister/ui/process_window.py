import os
from datetime import datetime

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

#: How often the pipeline re-asks the wrapper for our share of it. Long enough
#: to be free, short enough that a machine joining or leaving is noticed while
#: the batch is still running.
_SHARE_REFRESH_SECONDS = 60


class ProcessWorker(QThread):
    """OCR-processes PaperFiles, parallelised by what the configured backend reports."""
    progress = pyqtSignal(str)
    file_done = pyqtSignal(int, str)  # paper_file.id, status ('processed'/'failed')
    finished = pyqtSignal(int, int)  # processed, failed

    def __init__(self, paper_file_ids, force_ids=None):
        super().__init__()
        import threading
        self.paper_file_ids = list(paper_file_ids)
        # PaperFile ids to re-OCR with force=true (ignore cache + tell server to
        # ignore its existing JSON). Used when retrying failed PDFs.
        self.force_ids = set(force_ids or [])
        self._counter = 0
        self._counter_lock = None
        self._cancelled = False
        self._fail_streak = 0   # consecutive failures (server-down pause guard)
        self._id_lock = threading.Lock()

    def _next_index(self):
        with self._counter_lock:
            self._counter += 1
            return self._counter

    def cancel(self):
        self._cancelled = True

    # Consecutive failures before we probe the server, then recovery poll cadence.
    _FAIL_STOP = 3
    _POLL_SECONDS = 30

    def _note_ok(self):
        self._fail_streak = 0

    def _note_fail(self):
        self._fail_streak += 1

    def _pause_if_server_down(self):
        """After repeated failures, if the OCR server is unreachable, block here
        polling is_ready() until it recovers (or the user cancels) instead of
        burning through the queue marking every file failed. Runs on the worker
        thread, so blocking is fine — the UI stays responsive."""
        if self._fail_streak < self._FAIL_STOP or self._cancelled:
            return
        import time

        from ..ocr import is_ready
        try:
            if is_ready():
                self._fail_streak = 0   # transient blip — server answers
                return
        except Exception:
            pass
        self.progress.emit(
            f'OCR server unreachable ({self._fail_streak} failures in a row) — '
            f'pausing; polling every {self._POLL_SECONDS}s for recovery…')
        while not self._cancelled:
            time.sleep(self._POLL_SECONDS)
            if self._cancelled:
                return
            try:
                if is_ready():
                    self.progress.emit('OCR server back — resuming.')
                    self._fail_streak = 0
                    return
            except Exception:
                pass

    def enqueue(self, new_ids):
        """Append more PaperFile IDs to the active processing queue.
        Dedupes against the full list (already-submitted + still-pending)
        so re-triggers (e.g. Rail Process re-click) don't double-process
        in-flight files. The running loop picks new IDs up on its next
        iteration."""
        if not new_ids:
            return 0
        with self._id_lock:
            existing = set(self.paper_file_ids)
            added = [pf_id for pf_id in new_ids if pf_id not in existing]
            self.paper_file_ids.extend(added)
            return len(added)

    def _process_one(self, pf_id):
        """Process a single PaperFile. Runs in a thread pool thread."""
        if self._cancelled:
            return None  # skipped
        from ..models import PaperFile
        from ..text_extract import process_paper_file

        pf = PaperFile.get_by_id(pf_id)
        name = os.path.basename(pf.path)
        idx = self._next_index()
        total = len(self.paper_file_ids)
        prefix = f'[{idx}/{total}]'

        self.progress.emit(f'{prefix} {name}')
        try:
            process_paper_file(
                pf,
                ocr_progress_callback=lambda c, t, msg: self.progress.emit(f'{prefix}   {msg}'),
                status_callback=lambda msg: self.progress.emit(f'{prefix}   {msg}'),
                force=(pf_id in self.force_ids),
            )
            # process_paper_file may park a non-PDF as 'skipped' instead of
            # OCRing — emit the real status, not a hard-coded 'processed'.
            self.file_done.emit(pf_id, pf.status)
            return pf.status != 'failed'
        except Exception as e:
            pf.status = 'failed'
            # Record a short, diagnosable reason (corrupt/locked PDF, network,
            # …) instead of a bare 'failed'.
            pf.failure_reason = f'{type(e).__name__}: {str(e)[:140]}'
            pf.save()
            self.progress.emit(f'{prefix}   FAILED: {e}')
            self.file_done.emit(pf_id, 'failed')
            return False

    def run(self):
        import threading

        from ..ocr import (
            backend_label,
            ensure_workers_ready,
            get_worker_status,
            is_serverless_mode,
            is_wrapper_mode,
        )

        self._counter = 0
        self._counter_lock = threading.Lock()

        # Ensure at least one worker is up
        try:
            ensure_workers_ready()
        except Exception as e:
            self.progress.emit(f'{backend_label()} not ready: {e}')
            self.finished.emit(0, len(self.paper_file_ids))
            return

        # Determine concurrency from health check
        status = get_worker_status()
        idle = status['idle']
        running = status['running']
        max_concurrent = max(1, min(idle, 10))

        # Only RunPod reports a real worker pool; check_health() fabricates
        # "1 idle" for the self-hosted backends, so reporting those numbers
        # would be inventing a fleet that does not exist.
        if is_serverless_mode():
            self.progress.emit(
                f'RunPod workers: {idle} idle, {running} running '
                f'→ parallel: {max_concurrent}'
            )
        else:
            self.progress.emit(f'{backend_label()} ready → parallel: {max_concurrent}')

        if is_wrapper_mode():
            from ..ocr import wrapper_get_stats
            from ..preferences import get_pref
            # Resolve queue depth target. Explicit pref wins (user override);
            # otherwise follow the server's mode-aware recommendation.
            configured = get_pref('ocr_min_queued_pages', None)
            if configured is not None:
                min_queued = max(1, int(configured))
                self.progress.emit(
                    f'Queue depth target: {min_queued} pages (pref override)'
                )
            else:
                from ..ocr import wrapper_client_concurrency
                stats = wrapper_get_stats()
                # This client's share, not the whole server — the wrapper
                # splits capacity between the machines using it.
                rec = wrapper_client_concurrency()
                if rec > 0:
                    min_queued = rec
                    mode = stats.get('mode', '?')
                    alive = stats.get('ocr_backends_alive', '?')
                    total = stats.get('ocr_backends_total', '?')
                    self.progress.emit(
                        f'Queue depth target: {min_queued} pages '
                        f'(mode={mode}, OCR backends {alive}/{total})'
                    )
                else:
                    min_queued = 6
                    self.progress.emit(
                        f'Queue depth target: {min_queued} pages (stats unavailable, default)'
                    )
            processed, failed = self._run_wrapper_pipeline(
                min_queued_pages=min_queued, follow_share=configured is None)
        else:
            processed, failed = self._run_parallel(max_concurrent)

        self.finished.emit(processed, failed)

    def _run_parallel(self, max_concurrent: int):
        """Parallel mode for serverless/pod backends.

        Polling pattern (rather than `as_completed` over a snapshot) so
        ``enqueue()`` calls during the run get picked up — new IDs
        appended to ``self.paper_file_ids`` are submitted as soon as a
        pool slot frees.
        """
        import time
        from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

        processed = 0
        failed = 0
        submit_idx = 0
        futures: dict = {}

        with ThreadPoolExecutor(max_workers=max_concurrent) as pool:
            while True:
                if self._cancelled:
                    pool.shutdown(wait=False, cancel_futures=True)
                    break

                self._pause_if_server_down()   # wait out an OCR-server outage
                if self._cancelled:
                    pool.shutdown(wait=False, cancel_futures=True)
                    break

                while len(futures) < max_concurrent and submit_idx < len(self.paper_file_ids):
                    pf_id = self.paper_file_ids[submit_idx]
                    submit_idx += 1
                    futures[pool.submit(self._process_one, pf_id)] = pf_id

                if not futures:
                    if submit_idx >= len(self.paper_file_ids):
                        break
                    time.sleep(0.5)
                    continue

                done, _ = wait(futures, timeout=1.0, return_when=FIRST_COMPLETED)
                for fut in done:
                    result = fut.result()
                    del futures[fut]
                    if result is True:
                        processed += 1
                        self._note_ok()
                    elif result is False:
                        failed += 1
                        self._note_fail()
        return processed, failed

    def _run_wrapper_pipeline(self, min_queued_pages: int = 6, follow_share: bool = True):
        """Pipelined wrapper mode: keep ≥ min_queued_pages on the server.

        Submits PDFs ahead of time so the server always has enough pages
        to fill its concurrency slots (default 6).

        `follow_share` re-reads that target as the run goes: the wrapper splits
        its capacity between the machines using it, so ours doubles when
        another finishes and halves when one arrives. Off when the user has
        pinned a depth in preferences — an explicit setting is not ours to
        move.
        """
        import time

        from ..ocr import wrapper_client_concurrency

        last_share_check = time.time()

        from .. import ocr_review
        from ..file_utils import has_non_pdf_extension
        from ..ingestion import hash_file
        from ..models import PaperFile
        from ..ocr import wrapper_collect, wrapper_list_jobs, wrapper_poll, wrapper_submit
        from ..preferences import get_client_id, get_pref
        from ..text_extract import (
            _load_ocr_json,
            _resolve_filepath,
            _save_ocr_json,
            _try_fetch_sibling_json,
            process_paper_file,
        )

        processed = 0
        failed = 0
        # NOTE: total is read dynamically as len(self.paper_file_ids) below —
        # enqueue() can append to the list mid-run.

        # ── Helpers ──────────────────────────────────────────
        def _prepare_file(pf_id):
            """Download PDF if needed, fill hash, check cache.
            Returns (pf, filepath, has_cache) or None on error.
            """
            pf = PaperFile.get_by_id(pf_id)
            is_zotero = bool(pf.zotero_key)
            filepath = None
            force = pf_id in self.force_ids

            if is_zotero and not pf.hash:
                filepath, _ = _resolve_filepath(pf)
                pf.hash = hash_file(filepath)
                pf.save()

            # force: ignore every cache source so the OCR actually re-runs.
            cached = None if force else _load_ocr_json(pf)
            if cached:
                return pf, filepath, True

            # Cache miss — try pulling a sibling `{hash}.json` from Zotero
            # before paying for OCR. Best-effort; falls through on any failure.
            if is_zotero and not force:
                fetched = _try_fetch_sibling_json(
                    pf, status_callback=lambda msg: self.progress.emit(msg),
                )
                if fetched:
                    return pf, filepath, True

            if filepath is None:
                filepath, _ = _resolve_filepath(pf)

            return pf, filepath, False

        def _finalize(pf, raw_result=None):
            """Save OCR result and run the post-OCR pipeline (passages, FTS).

            Without `raw_result` the cache already holds it (an OCR review
            wrote it, or the review went without and the OCR stands)."""
            # Use process_paper_file which handles cache check internally.
            # Since we already saved the OCR JSON, it will load from cache.
            if raw_result is not None:
                _save_ocr_json(pf, raw_result)
            process_paper_file(pf)

        def _complete(job_info, raw_result, msg):
            """Finalise one file and count it."""
            nonlocal processed, failed
            pf = job_info['pf']
            try:
                _finalize(pf, raw_result)
                self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} {msg}')
                self.file_done.emit(job_info['pf_id'], 'processed')
                processed += 1
                self._note_ok()
            except Exception as e:
                self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} FAILED: {e}')
                pf.status = 'failed'
                pf.save()
                self.file_done.emit(job_info['pf_id'], 'failed')
                failed += 1
                self._note_fail()

        # ── OCR review (P03) ─────────────────────────────────
        # A finished OCR goes to the wrapper's OCR review before the file is
        # `processed` — nothing downstream reads it until then. Its raw
        # result is in the cache already, so a closed app loses nothing: the
        # next run takes the cache as it is and the backfill reviews it. The
        # OCR queue does not wait for reviews; they are polled alongside.
        review_on = ocr_review.enabled()
        review_wait = ocr_review.wait_seconds()
        reviewing = []       # {**job_info, review_id, sent, deadline}
        last_review_poll = 0.0

        def _start_review(job_info, raw_result):
            """True if the file now waits for its OCR review."""
            try:
                _save_ocr_json(job_info['pf'], raw_result)
                review_id = ocr_review.start(job_info['filepath'], raw_result)
            except Exception as e:
                self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} OCR review not started: {e}')
                return False
            reviewing.append({**job_info, 'review_id': review_id, 'sent': raw_result,
                              'deadline': time.monotonic() + review_wait})
            self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} OCR done → OCR review…')
            return True

        def _poll_reviews(give_up=False):
            """Land the reviews that are back; let go of the ones out of time."""
            for info in list(reviewing):
                if give_up:
                    state, fixed, note = 'ended', None, 'cancelled here'
                else:
                    try:
                        state, fixed, note = ocr_review.outcome(info['review_id'], info['sent'])
                    except Exception as e:
                        state, fixed, note = 'waiting', None, f'wrapper not answering: {e}'
                    if state == 'waiting' and time.monotonic() < info['deadline']:
                        continue
                reviewing.remove(info)
                if state == 'done':
                    try:
                        if ocr_review.keep_new(info['pf'], info['sent'], fixed):
                            _complete(info, None, f'done, OCR review: {note}')
                            continue
                        note = 'the cache changed meanwhile'
                    except Exception as e:
                        note = f'not written: {e}'
                elif state == 'waiting':
                    note = f'not back in {review_wait / 60:.0f} min ({note})'
                _complete(info, None, f'done without OCR review ({note})')

        # ── State tracking ───────────────────────────────────
        # Each in-flight job: {job_id, pf_id, pf, total_pages, name}
        in_flight = []       # jobs submitted, waiting for completion
        submit_idx = 0       # next index into paper_file_ids to submit
        counter = 0

        def _queued_pages():
            """Pages not yet completed across all in-flight jobs."""
            return sum(j['total_pages'] - j.get('done_pages', 0) for j in in_flight)

        # ── Submit helper ─────────────────────────────────────
        def _submit_next():
            """Try to submit the next file. Returns True if something was submitted/handled."""
            nonlocal submit_idx, counter, processed, failed
            if submit_idx >= len(self.paper_file_ids):
                return False

            pf_id = self.paper_file_ids[submit_idx]
            submit_idx += 1
            counter += 1
            prefix = f'[{counter}/{len(self.paper_file_ids)}]'

            try:
                pf, filepath, has_cache = _prepare_file(pf_id)
            except Exception as e:
                self.progress.emit(f'{prefix} FAILED (prepare): {e}')
                pf = PaperFile.get_by_id(pf_id)
                pf.status = 'failed'
                pf.save()
                self.file_done.emit(pf_id, 'failed')
                failed += 1
                self._note_fail()
                return True

            name = os.path.basename(pf.path)

            # Extension gate — never submit a known non-PDF to the OCR server.
            # (has_non_pdf_extension, not is_pdf, so a bare-key PDF still runs.)
            if has_non_pdf_extension(pf.path):
                pf.status = 'skipped'
                pf.save()
                self.progress.emit(f'{prefix} {name} → skipped (not a PDF)')
                self.file_done.emit(pf_id, 'skipped')
                return True

            if has_cache:
                self.progress.emit(f'{prefix} {name} (cached)')
                try:
                    process_paper_file(pf)
                    self.file_done.emit(pf_id, pf.status)
                    processed += 1
                    self._note_ok()
                except Exception as e:
                    self.progress.emit(f'{prefix}   FAILED: {e}')
                    pf.status = 'failed'
                    pf.save()
                    self.file_done.emit(pf_id, 'failed')
                    failed += 1
                    self._note_fail()
                return True

            # Submit to wrapper
            try:
                self.progress.emit(f'{prefix} {name} → submitting…')
                job_id, tp, in_progress = wrapper_submit(filepath, force=(pf_id in self.force_ids))
                in_flight.append({
                    'job_id': job_id, 'pf_id': pf_id, 'pf': pf,
                    'total_pages': tp or 1, 'done_pages': 0,
                    'name': name, 'prefix': prefix, 'filepath': filepath,
                })
                if in_progress:
                    # Server matched a still-running job for this hash — we'll
                    # poll it instead of starting a duplicate.
                    self.progress.emit(
                        f'{prefix} {name} → resumed in-flight job {job_id[:8]} ({tp} pages)'
                    )
                else:
                    self.progress.emit(f'{prefix} {name} → queued ({tp} pages)')
            except Exception as e:
                self.progress.emit(f'{prefix} {name} FAILED (submit): {e}')
                pf.status = 'failed'
                pf.save()
                self.file_done.emit(pf_id, 'failed')
                failed += 1
                self._note_fail()
            return True

        # ── Pre-flight: wait for the server to clear other clients' jobs ─
        # Filter by client_id so we only wait on OTHER clients (e.g. another
        # papermeister install, or a different tool sharing this server).
        # Our own previous-session jobs that are still active don't count —
        # there's no point in waiting on ourselves.
        if get_pref('ocr_wait_for_others', True):
            ACTIVE = {'queued', 'processing'}
            my_cid = get_client_id()
            wait_seconds = 0
            while not self._cancelled:
                jobs = wrapper_list_jobs()
                others = [
                    j for j in jobs
                    if j.get('status') in ACTIVE and j.get('client_id') != my_cid
                ]
                if not others:
                    if wait_seconds:
                        self.progress.emit(
                            f'Server is now idle (waited {wait_seconds}s). Starting submissions.'
                        )
                    break
                pages_ahead = sum(
                    max(0, (j.get('total_pages') or 0) - (j.get('done_pages') or 0))
                    for j in others
                )
                self.progress.emit(
                    f'Waiting for server: {len(others)} external job(s) active, '
                    f'~{pages_ahead} pages ahead. Re-checking in 15s…'
                )
                time.sleep(15)
                wait_seconds += 15

        # ── Main loop ────────────────────────────────────────
        # Seed: submit enough files to fill the queue. Each refill loop in
        # this run respects _cancelled so a Cancel click stops further
        # submissions immediately — without the check, the next file gets
        # queued *after* the cancel signal because the top-of-loop check
        # fires too late.
        while (
            submit_idx < len(self.paper_file_ids)
            and _queued_pages() < min_queued_pages
            and not self._cancelled
        ):
            _submit_next()

        while True:
            if self._cancelled:
                break

            self._pause_if_server_down()   # wait out an OCR-server outage
            if self._cancelled:
                break

            # Exit condition: nothing in flight AND no more to submit.
            # enqueue() may have appended after the queue drained, so we
            # check len(self.paper_file_ids) here rather than a captured total.
            if not in_flight and not reviewing:
                if submit_idx >= len(self.paper_file_ids):
                    break
                # New IDs arrived; try to seed again before sleeping.
                while (
                    submit_idx < len(self.paper_file_ids)
                    and _queued_pages() < min_queued_pages
                    and not self._cancelled
                ):
                    _submit_next()
                if not in_flight:
                    # All newly added files were cache hits (or all errored).
                    # Loop back to recheck without sleeping.
                    continue

            time.sleep(5)

            if reviewing and time.monotonic() - last_review_poll >= ocr_review.POLL_SECONDS:
                last_review_poll = time.monotonic()
                _poll_reviews()

            # Poll all in-flight jobs. Completions are only *noted* here —
            # collecting and saving them is local work the server does not
            # wait for, and doing it before topping the queue back up leaves
            # the server short for as long as it takes.
            still_flying = []
            finished = []
            for job_info in in_flight:
                if self._cancelled:
                    break
                try:
                    job = wrapper_poll(job_info['job_id'])
                except Exception:
                    still_flying.append(job_info)
                    continue

                status = job['status']
                dp = job.get('done_pages', 0)
                tp = job.get('total_pages', job_info['total_pages'])
                job_info['total_pages'] = tp
                job_info['done_pages'] = dp

                if status in ('done', 'done_with_errors'):
                    finished.append((job_info, job, tp))
                elif status == 'failed':
                    pf = job_info['pf']
                    pf.status = 'failed'
                    pf.save()
                    self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} FAILED (server)')
                    self.file_done.emit(job_info['pf_id'], 'failed')
                    failed += 1
                    self._note_fail()
                else:
                    self.progress.emit(
                        f'{job_info["prefix"]} {job_info["name"]} OCR {dp}/{tp} pages')
                    still_flying.append(job_info)

            in_flight = still_flying

            # Our share moves as other machines start and finish their own
            # work. Read once per batch it would be stale within the hour on a
            # run this long — too high piles pages into the server's waiting
            # list, too low leaves our own share idle.
            if follow_share and time.time() - last_share_check > _SHARE_REFRESH_SECONDS:
                last_share_check = time.time()
                try:
                    share = wrapper_client_concurrency()
                except Exception:
                    share = 0
                if share and share != min_queued_pages:
                    self.progress.emit(
                        f'Queue depth target: {share} pages '
                        f'(was {min_queued_pages}; our share changed)')
                    min_queued_pages = share

            # Refill first, finalise after: submit more to keep queue ≥
            # min_queued_pages, unless the user cancelled — otherwise the next
            # file is submitted *after* the cancel signal and the cancel feels
            # ignored.
            while (
                submit_idx < len(self.paper_file_ids)
                and _queued_pages() < min_queued_pages
                and not self._cancelled
            ):
                _submit_next()

            # Now the local half: collect each finished job and save it.
            for job_info, job, tp in finished:
                pf = job_info['pf']
                try:
                    raw_pages, total_pages = wrapper_collect(job)
                    from datetime import datetime
                    raw_result = {
                        'pdf': job_info['name'],
                        'processed_at': datetime.now().isoformat(),
                        'total_pages': total_pages,
                        'done_pages': len(raw_pages),
                        'pages': sorted(raw_pages.values(), key=lambda p: p['page']),
                    }
                except Exception as e:
                    self.progress.emit(f'{job_info["prefix"]} {job_info["name"]} FAILED: {e}')
                    pf.status = 'failed'
                    pf.save()
                    self.file_done.emit(job_info['pf_id'], 'failed')
                    failed += 1
                    self._note_fail()
                    continue
                if review_on and _start_review({**job_info, 'total_pages': tp}, raw_result):
                    continue
                _complete(job_info, raw_result, f'done ({tp} pages)')

        # Cancelled with reviews still out: their OCR is in the cache, so the
        # files go on with it now rather than stay pending.
        _poll_reviews(give_up=True)

        return processed, failed


class ProcessWindow(QWidget):
    """Non-modal window showing OCR processing progress with a log."""
    processing_updated = pyqtSignal()      # emitted when a file finishes (for main window refresh)
    file_processed = pyqtSignal(int, str)  # paper_file_id, status — for per-row pill update

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('OCR Processing')
        self.setMinimumSize(700, 450)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Window)
        self._worker = None
        self._log_path = None
        self._setup_ui()

        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._poll_server_status)
        self._status_timer.start(5000)
        self._poll_server_status()

    def _get_log_path(self):
        """Return today's log file path, creating the log directory if needed."""
        from papermeister.paths import LOG_DIR

        os.makedirs(LOG_DIR, exist_ok=True)
        fname = f'ocr_{datetime.now().strftime("%Y%m%d")}.log'
        return os.path.join(LOG_DIR, fname)

    def _write_log_file(self, msg):
        """Append one line to the daily OCR log. Failures are swallowed (UI keeps working)."""
        try:
            path = self._get_log_path()
            if self._log_path != path:
                self._log_path = path
            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            with open(path, 'a', encoding='utf-8') as f:
                f.write(f'[{ts}] {msg}\n')
        except Exception:
            pass

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Current file label
        self.current_label = QLabel('Idle')
        self.current_label.setStyleSheet('font-weight: bold; font-size: 13px;')
        layout.addWidget(self.current_label)

        # Progress bar
        prog_layout = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_count = QLabel('')
        prog_layout.addWidget(self.progress_bar)
        prog_layout.addWidget(self.progress_count)
        layout.addLayout(prog_layout)

        # Log area
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setStyleSheet('font-family: monospace; font-size: 12px;')
        layout.addWidget(self.log)

        # Server status + buttons
        bottom_layout = QHBoxLayout()
        self.server_status_label = QLabel('Server: checking...')
        self.server_status_label.setStyleSheet('font-size: 12px; color: #888;')
        bottom_layout.addWidget(self.server_status_label)
        bottom_layout.addStretch()
        self.cancel_btn = QPushButton('Cancel')
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.cancel_btn.setEnabled(False)
        bottom_layout.addWidget(self.cancel_btn)
        self.close_btn = QPushButton('Close')
        self.close_btn.clicked.connect(self.close)
        bottom_layout.addWidget(self.close_btn)
        layout.addLayout(bottom_layout)

    def start(self, paper_file_ids, force_ids=None):
        """Start processing the given PaperFile IDs.

        If a run is already active, append the new IDs to the live queue
        instead of refusing — the user can stack collections without
        waiting for the current batch to finish.

        force_ids: PaperFile ids to re-OCR with force=true (ignore cache + tell
        the wrapper server to ignore its existing JSON) — used to retry failed
        PDFs.
        """
        force_ids = set(force_ids or [])
        if self._worker and self._worker.isRunning():
            self._worker.force_ids |= force_ids
            added = self._worker.enqueue(paper_file_ids)
            if added:
                self._total += added
                self.progress_bar.setRange(0, self._total)
                self.progress_count.setText(f'{self._done} / {self._total}')
                self._log_message(
                    f'+ Added {added} file(s) to queue (total now {self._total}).',
                    color='#3a8ee6',
                )
            else:
                self._log_message(
                    f'All {len(paper_file_ids)} requested file(s) already queued.',
                    color='gray',
                )
            self.show()
            self.raise_()
            return

        self._total = len(paper_file_ids)
        self._done = 0
        self.progress_bar.setRange(0, self._total)
        self.progress_bar.setValue(0)
        self.progress_count.setText(f'0 / {self._total}')
        self.current_label.setText('Starting...')

        self._log_message(f'=== Starting: {self._total} files ===')
        self._log_message(f'Log file: {self._get_log_path()}', color='gray')

        self.cancel_btn.setEnabled(True)
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        self._worker = ProcessWorker(paper_file_ids, force_ids=force_ids)
        self._worker.progress.connect(self._on_progress)
        self._worker.file_done.connect(self._on_file_done)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()
        self.show()
        self.raise_()

    def _log_message(self, msg, color=None):
        # Full date: these batches routinely run past midnight for days, so a
        # bare clock time makes a pasted log ambiguous about which day it is.
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if color:
            self.log.append(f'<span style="color:{color}">[{ts}] {msg}</span>')
        else:
            self.log.append(f'[{ts}] {msg}')
        self._write_log_file(msg)

    def _on_progress(self, msg):
        self.current_label.setText(msg)
        self._log_message(msg)

    def _on_file_done(self, paper_file_id, status):
        self._done += 1
        self.progress_bar.setValue(self._done)
        self.progress_count.setText(f'{self._done} / {self._total}')

        from ..models import PaperFile
        pf = PaperFile.get_by_id(paper_file_id)
        name = os.path.basename(pf.path)

        if status == 'processed':
            self._log_message(f'  Done: {name}', color='green')
        else:
            self._log_message(f'  Failed: {name}', color='red')

        self.file_processed.emit(paper_file_id, status)
        self.processing_updated.emit()

    def _on_cancel(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.current_label.setText('Cancelling...')
            self._log_message('Cancelling — waiting for in-progress files to finish...', color='orange')

    def _on_finished(self, processed, failed):
        QApplication.restoreOverrideCursor()
        cancelled = self._worker._cancelled if self._worker else False
        self._worker = None
        self.cancel_btn.setEnabled(False)
        if cancelled:
            self.current_label.setText('Cancelled')
            self._log_message(f'=== Cancelled: {processed} processed, {failed} failed ===', color='orange')
        else:
            self.current_label.setText('Finished')
            self._log_message(f'=== Complete: {processed} processed, {failed} failed ===')
        self.processing_updated.emit()

    def _poll_server_status(self):
        """Poll the configured OCR backend's status in a background thread."""
        class _StatusPoller(QThread):
            result = pyqtSignal(str)
            def run(self_inner):  # noqa: N805 — distinct from the outer method's self
                try:
                    from ..ocr import check_health
                    h = check_health()
                    w = h.get('workers', {})
                    idle = w.get('idle', 0)
                    running = w.get('running', 0)
                    throttled = w.get('throttled', 0)
                    jobs = h.get('jobs', {})
                    in_progress = jobs.get('inProgress', 0)
                    in_queue = jobs.get('inQueue', 0)
                    parts = [f'{idle} idle, {running} running']
                    if throttled:
                        parts.append(f'{throttled} throttled')
                    if in_queue:
                        parts.append(f'{in_queue} queued')
                    if in_progress:
                        parts.append(f'{in_progress} in-progress')
                    self_inner.result.emit(f'Server: {", ".join(parts)}')
                except Exception as e:
                    self_inner.result.emit(f'Server: unavailable ({e})')

        poller = _StatusPoller(self)
        poller.result.connect(self.server_status_label.setText)
        poller.finished.connect(poller.deleteLater)
        poller.start()
        self._status_poller = poller  # prevent GC

    def is_running(self):
        return self._worker is not None and self._worker.isRunning()

    def closeEvent(self, event):
        if self.is_running():
            # Don't close while processing, just hide
            event.ignore()
            self.hide()
        else:
            event.accept()
