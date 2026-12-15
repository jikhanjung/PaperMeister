"""The OCR review for papers OCR'd before it existed (devlog P03 step 5, 150).

Each processed PDF goes with its OCR cache to ocrserver's `/tasks/review`, one at a
time, shortest first (by cache size). The wrapper reads the doubtful words off the
page again; the answer is checked (`review_client`) and put in by
`papermeister.ocr_review.correct_existing`:

- the old cache kept as `<name>.pre-ocr-review-<ts>`, the corrected one written
  (with the review's record under `review`),
- the paper's passages rebuilt (search follows by trigger),
- the file's figures moved to the corrected text — boxes, captions, panels stay,
  captions and entries get the same corrections,
- the Zotero sibling JSON replaced in place, when `zotero_upload_ocr_json` is on.

A file with no corrections only gets the record. Files of a paper with more than one
processed PDF are skipped (passages are per paper), and so are files with figure jobs
still out on the wrapper (their replies would name the old text) — those come again
in a later run. Writing waits for `<data>/figure_queue.lock`, so a figure-queue tick
never rewrites the cache underneath.

The wrapper paces `backfill` work (about one Claude call a minute, shared with the
server's own backfill) and judges each candidate once for every caller, so a paper
the server has already had reviewed comes back from its cache in seconds.

    python scripts/ocr_review.py                               # dry run: what would be sent
    python scripts/ocr_review.py --execute                     # all not yet reviewed, shortest first
    python scripts/ocr_review.py --hashes 6da83e8d --execute
    python scripts/ocr_review.py --paper-ids 115 --preview     # ask, list the corrections, write nothing
    python scripts/ocr_review.py --revert --hashes 6da83e8d --execute

Stop a long run: create `<data>/ocr_review.stop` (the paper in hand is finished first),
or Ctrl-C (its job finishes on the wrapper; the next run gets it back at once).
Every item goes to `<data>/logs/ocr_review_<ts>.tsv`, the papers whose text changed to
`ocr_review_changed_<ts>.txt` — their references can be parsed again with
`extract_references.py --paper-ids … --reextract --execute`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mirror_library import QueueLock  # noqa: E402

from papermeister import figure_client, figure_lane, ocr_review, review_client  # noqa: E402
from papermeister.database import init_db  # noqa: E402
from papermeister.models import PaperFile  # noqa: E402
from papermeister.nettls import install_system_trust  # noqa: E402
from papermeister.paths import DATA_DIR, LOG_DIR  # noqa: E402

install_system_trust()
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    except (AttributeError, ValueError):
        pass

STOP_PATH = os.path.join(DATA_DIR, 'ocr_review.stop')
LOCK_PATH = os.path.join(DATA_DIR, 'figure_queue.lock')
LOG_PATH = os.path.join(LOG_DIR, 'ocr_review.log')
TSV_HEADER = ('file_id', 'paper_id', 'hash12', 'page', 'offset', 'old', 'cand', 'new', 'signal', 'status',
              'final', 'final_read', 'cached')
POLL_SECONDS = 30
LOCK_WAIT_SECONDS = 15 * 60


def log(msg: str) -> None:
    line = f'{datetime.now():%m-%d %H:%M:%S}  {msg}'
    print(line)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def targets(args) -> list[tuple[PaperFile, str, int]]:
    """(file, cache path, cache size) of the processed PDFs in scope, smallest first."""
    query = PaperFile.select().where((PaperFile.status == 'processed') & (PaperFile.hash != '')
                                     & PaperFile.trashed_at.is_null() & PaperFile.path.endswith('.pdf'))
    if args.paper_ids:
        query = query.where(PaperFile.paper.in_([int(x) for x in args.paper_ids.split(',') if x.strip()]))
    prefixes = [h.strip().lower() for h in (args.hashes or '').split(',') if h.strip()]
    out = []
    for pf in query:
        if prefixes and not any(pf.hash.startswith(p) for p in prefixes):
            continue
        path = ocr_review.cache_path(pf)
        if os.path.isfile(path):
            out.append((pf, path, os.path.getsize(path)))
    out.sort(key=lambda t: (t[2], t[0].id))
    return out


def take_lock() -> QueueLock | None:
    lock = QueueLock(LOCK_PATH)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while not lock.acquire():
        if time.monotonic() >= deadline:
            return None
        time.sleep(10)
    return lock


def wait_for(job_id: str, max_wait: float) -> dict | None:
    """The finished job, or None when it is still out after `max_wait` seconds."""
    client = ocr_review.client()
    deadline = time.monotonic() + max_wait
    last = ''
    while True:
        try:
            job = client.poll(job_id)
        except review_client.ReviewGone:
            return {'status': 'expired', 'error': 'unknown to the wrapper'}
        except Exception as exc:          # the wrapper away: wait, not fail
            job = {'status': f'unreachable ({str(exc)[:80]})'}
        status = job['status']
        if status == review_client.DONE or status in review_client.ENDED:
            return job
        if status != last:
            log(f'    {status}' + (f' {job.get("progress")}' if job.get('progress') else ''))
            last = status
        if time.monotonic() >= deadline:
            return None
        time.sleep(POLL_SECONDS)


def write_items(tsv, pf: PaperFile, items: list[dict]) -> None:
    for it in items:
        row = [pf.id, pf.paper_id, pf.hash[:12]] + [it.get(k, '') for k in TSV_HEADER[3:]]
        tsv.write('\t'.join(str(v if v is not None else '').replace('\t', ' ').replace('\n', ' ') for v in row) + '\n')
    tsv.flush()


def review_one(pf: PaperFile, path: str, args, tsv, changed: list[int], tally: Counter) -> bool:
    """Whether the paper was sent to the wrapper."""
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    state = ocr_review.reviewed(raw)
    if state and not args.again:
        tally[f'already reviewed ({"undone" if state == "reverted" else "done"})'] += 1
        return False
    pages = len(raw.get('pages') or [])
    if args.max_pages and pages > args.max_pages:
        tally[f'over {args.max_pages} pages'] += 1
        return False
    if ocr_review.other_pdfs(pf):
        tally['paper has other processed PDFs'] += 1
        log(f'  file {pf.id} (paper {pf.paper_id}): skipped — the paper has other processed PDFs')
        return False
    if not args.preview:
        try:
            if ocr_review.busy(pf, ocr_review.figure_jobs_waiting(figure_client.from_preferences())):
                tally['figure jobs still out (next run)'] += 1
                log(f'  file {pf.id} (paper {pf.paper_id}): figure jobs still out — left for a later run')
                return False
        except Exception as exc:
            log(f'  figure jobs not listed ({exc}); going on')
    try:
        pdf = figure_lane.fetch_pdf(pf)
    except Exception as exc:
        pdf = None
        log(f'  file {pf.id}: PDF not fetched: {exc}')
    if not pdf or not os.path.isfile(pdf):
        tally['no PDF here'] += 1
        return False

    log(f'file {pf.id} (paper {pf.paper_id}, {pf.hash[:12]}, {pages} pages): {os.path.basename(path)[:70]}')
    sent_digest = review_client.text_digest(raw)
    while True:
        try:
            job_id = ocr_review.start(pdf, raw, priority=args.priority, apply=not args.preview)
            break
        except review_client.ReviewRejected as exc:
            tally['refused by the wrapper'] += 1
            log(f'  refused: {exc}')
            return False
        except requests.RequestException as exc:       # the wrapper away: wait for it, as the server does
            if os.path.exists(STOP_PATH):
                tally['wrapper not reachable'] += 1
                return False
            log(f'  wrapper not reachable ({str(exc)[:120]}); trying again in 2 min')
            time.sleep(120)
    job = wait_for(job_id, args.wait_hours * 3600)
    if job is None:
        tally['not back in time (next run)'] += 1
        log(f'  job {job_id[:8]} not back in {args.wait_hours} h — left; a later run gets it from the cache')
        return True
    if job['status'] != review_client.DONE:
        tally[f'job {job["status"]}'] += 1
        log(f'  job {job_id[:8]} {job["status"]}: {job.get("error") or ""}')
        return True
    try:
        _, items = review_client.items_of(job)
    except review_client.ReviewMismatch as exc:
        tally['reply not taken'] += 1
        log(f'  reply not taken: {exc}')
        return True
    write_items(tsv, pf, items)
    if args.preview:
        tally['previewed'] += 1
        words = [f'{it["old"]}→{it.get("new") or it.get("cand")}' for it in items if it['status'] == 'applied']
        log(f'  {ocr_review.describe(job["review"])}: ' + ', '.join(words[:20]))
        return True
    lock = take_lock()
    if lock is None:
        tally['figure queue busy (next run)'] += 1
        log('  figure_queue.lock not free for 15 min — left; a later run gets the answer from the cache')
        return True
    try:
        landed = ocr_review.correct_existing(pf, job, sent_digest)
    except ocr_review.TextChanged:
        tally['text changed meanwhile (next run)'] += 1
        log('  the cache changed while it was out — left for a later run')
        return True
    except (ocr_review.NotHere, review_client.ReviewMismatch) as exc:
        tally['reply not taken'] += 1
        log(f'  not taken: {exc}')
        return True
    finally:
        lock.release()
    tally['reviewed'] += 1
    tally['words corrected'] += landed.applied
    if landed.applied:
        tally['papers changed'] += 1
        changed.append(pf.paper_id)
        log(f'  {ocr_review.describe(job["review"])}; {landed.passages} passages, figures moved {landed.rekeyed}, '
            f'captions corrected {landed.captions}, Zotero sibling: {landed.sibling or "not pushed"}')
    else:
        log(f'  {ocr_review.describe(job["review"])}; text unchanged (record written)')
    return True


def revert(files, execute: bool) -> None:
    lock = take_lock() if execute else None
    if execute and lock is None:
        raise SystemExit('figure_queue.lock not free for 15 min — try again')
    try:
        for pf, path, _ in files:
            with open(path, encoding='utf-8') as f:
                raw = json.load(f)
            review = raw.get('review') if isinstance(raw.get('review'), dict) else None
            if review is None:
                log(f'file {pf.id} (paper {pf.paper_id}): no OCR review to undo')
                continue
            n = len(ocr_review.applied_items(review))
            log(f'file {pf.id} (paper {pf.paper_id}, {pf.hash[:12]}): {n} correction(s) of '
                f'{review.get("review_version")} to undo')
            if not execute:
                continue
            try:
                landed = ocr_review.revert_existing(pf)
            except (ocr_review.NotHere, review_client.ReviewMismatch) as exc:
                log(f'  not undone: {exc}')
                continue
            log(f'  undone: {landed.applied} word(s), {landed.passages} passages, '
                f'Zotero sibling: {landed.sibling or "not pushed"}')
    finally:
        if lock is not None:
            lock.release()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hashes', default='', help='comma-separated PDF sha256 prefixes')
    ap.add_argument('--paper-ids', default='', help='comma-separated paper ids')
    ap.add_argument('--limit', type=int, default=0, help='stop after this many papers sent')
    ap.add_argument('--max-pages', type=int, default=0, help='skip caches with more pages (0: no limit)')
    ap.add_argument('--priority', choices=('backfill', 'normal'), default='backfill')
    ap.add_argument('--wait-hours', type=float, default=2.0, help='how long one paper may stay out')
    ap.add_argument('--again', action='store_true', help='also papers already reviewed (or undone)')
    ap.add_argument('--preview', action='store_true', help='ask with apply=false and list; write nothing')
    ap.add_argument('--revert', action='store_true', help='undo the review of the given papers')
    ap.add_argument('--execute', action='store_true')
    args = ap.parse_args()

    init_db()
    if not ocr_review.available():
        raise SystemExit('the OCR review needs the Wrapper API backend with a URL (Preferences → OCR)')
    files = targets(args)
    if args.revert:
        if not (args.hashes or args.paper_ids):
            raise SystemExit('--revert needs --hashes or --paper-ids')
        revert(files, args.execute)
        if not args.execute:
            print('dry run (--execute to undo)')
        return
    if not args.execute and not args.preview:
        total = sum(size for _, _, size in files)
        print(f'{len(files)} processed PDF(s) with an OCR cache in scope ({total / 1e6:.0f} MB of JSON), '
              'smallest first; those already reviewed are skipped as they come up')
        for pf, path, size in files[:10]:
            print(f'  file {pf.id:>6} paper {pf.paper_id:>6} {size / 1e3:>8.0f} kB  {os.path.basename(path)[:70]}')
        print('dry run (--execute to send and write, --preview to send and only list)')
        return

    ts = f'{datetime.now():%Y%m%d_%H%M%S}'
    os.makedirs(LOG_DIR, exist_ok=True)
    tsv_path = os.path.join(LOG_DIR, f'ocr_review_{ts}.tsv')
    changed_path = os.path.join(LOG_DIR, f'ocr_review_changed_{ts}.txt')
    changed: list[int] = []
    tally: Counter = Counter()
    log(f'OCR review {"preview" if args.preview else "run"}: {len(files)} file(s) in scope, '
        f'priority {args.priority}; items → {tsv_path}')
    sent = 0
    try:
        with open(tsv_path, 'w', encoding='utf-8') as tsv:
            tsv.write('\t'.join(TSV_HEADER) + '\n')
            for pf, path, _ in files:
                if os.path.exists(STOP_PATH):
                    log(f'stopped: {STOP_PATH} exists (delete it to go on)')
                    break
                if args.limit and sent >= args.limit:
                    break
                sent += review_one(pf, path, args, tsv, changed, tally)
    except KeyboardInterrupt:
        log('interrupted — the job in hand finishes on the wrapper; the next run gets it back from the cache')
    finally:
        if changed:
            with open(changed_path, 'w', encoding='utf-8') as f:
                f.write(','.join(str(i) for i in changed) + '\n')
        log('summary: ' + ', '.join(f'{k} {v}' for k, v in tally.most_common()))
        if changed:
            log(f'papers whose text changed: {changed_path} — their references can be parsed again with '
                'extract_references.py --paper-ids <those> --reextract --execute')


if __name__ == '__main__':
    main()
