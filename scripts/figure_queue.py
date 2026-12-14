"""Keep the figure server busy for days, one Zotero collection at a time.

The three model stages are serial on the server and an item is minutes, so
a library's worth of figures is measured in days. This runs unattended: it
lands whatever finished, tops the queue back up, and walks the collections
in tree order — a collection, then its sub-collections, then the next.

    python scripts/figure_queue.py --days 5 --execute            # the whole Zotero tree, in order
    python scripts/figure_queue.py --collections 1,78 --execute  # these collections only
    python scripts/figure_queue.py --status                      # what it would do, and where it is

Work goes in **batches** — the pilot list, then each collection in tree order —
and a batch's stages are kept together: its captions (link), then its splits
(panels), and only when both are asked for does the next batch's link start.
The server works first in, first out; a batch's splits must not end up
behind the next batch's captions.

Per pass:
  1. collect — finished detect / link / panels replies land in the DB (and the cache JSON)
  2. new files — a PDF that finished OCR, or was filed, after its collection's list was
     taken goes on the list, and a finished batch reopens for it (`refresh_batches`)
  3. for the first unfinished batch: submit the splits its landed captions made due,
     then more of its walk; a batch whose walk, sweep and splits are all asked for is done

The walk goes through a batch's files once: assemble, then detect for a file
with pages the rule doubts (its captions wait for the new boxes), else its
captions. When the walk is through and its replies are in, a **sweep** walks
the files again: detect still due, captions still due — the ones detect
changed, and the ones a reply missed, now asked with a wider reading set
(the attempt count widens it). A sweep that asks for something is followed by
another once its replies land, up to `MAX_SWEEPS`; one that finds nothing to
ask ends the batch. A request the server already answered the same way is
not sent again — it would get the cached answer, and a skipped figure that
gets the same reply again does not count an attempt, so it would be asked
forever (2026-11-29: Reed 1917's plates, explained 25 pages before them,
stayed uncaptioned because nothing asked twice; 119).

The queue is kept near `--max-queue` items, not filled to the brim: a
shorter queue is easier to abandon, and a reply that lands changes what the
next paper needs. A PDF longer than `--max-pages` is left out — an abstract
volume is a day of server time and a handful of real figures.

Two ways to run it:

    python scripts/figure_queue.py --tick --execute   # one pass and exit — Task Scheduler, every 5 min
    python scripts/figure_queue.py --execute          # one process, a pass every 2 min, for days

The tick is the normal way (`scripts/install-figure-tick.ps1` registers it):
a tick that dies costs one interval, and the machine coming back from a
reboot or a power cut picks the work up without anyone. Either way the
plan's cursor lives in `<data>/figure_queue.json`, and a lock
(`<data>/figure_queue.lock`, held by the OS) keeps two passes from running
at once — a tick that finds the last one still busy just exits.

The desktop app may stay open. The DB is in WAL mode with a busy timeout, so
the two take turns writing; a reply both of them land is applied once (the
second finds nothing due); and the app's Process Figures waits for items a
pass already put on the server instead of submitting them again.

To pause: create the file named by `--stop-file` (`<data>/figure_queue.stop`).
Ticks skip while it exists and leave it in place; delete it to resume. A
long-running loop stops at its next pass and removes it when started again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from papermeister import (  # noqa: E402
    figure_detect,
    figure_lane,
    figure_link,
    figure_panels,
    figure_prompts,
    figure_share,
)
from papermeister.database import init_db  # noqa: E402
from papermeister.nettls import install_system_trust  # noqa: E402
from papermeister.paths import DATA_DIR, LOG_DIR, OCR_JSON_DIR  # noqa: E402
from scripts.assemble_figures import collection_files  # noqa: E402

# The institution's network intercepts TLS; its root CA is in the OS store,
# not in certifi. Without this every Zotero call raises
# CERTIFICATE_VERIFY_FAILED — which is what ended the first overnight run.
install_system_trust()

STATE_PATH = os.path.join(DATA_DIR, 'figure_queue.json')
LOCK_PATH = os.path.join(DATA_DIR, 'figure_queue.lock')
#: A pass that finds nothing to do waits this long before looking again.
IDLE_SLEEP = 300
#: Sweeps after a batch's walk — detect, the captions it changed, two wider
#: reading sets. A sweep that asks for nothing ends the batch sooner.
MAX_SWEEPS = 4
#: Request signatures remembered per file (see `request_signature`).
ASKED_KEEP = 8


def log(message: str) -> None:
    print(f'{datetime.now():%m-%d %H:%M:%S}  {message}', flush=True)


# ── the plan ─────────────────────────────────────────────────────────

def zotero_collections() -> list:
    """The Zotero collections in tree order: each root, then its children."""
    from papermeister.models import Folder, Source
    out = []

    def walk(folder):
        out.append(folder)
        for child in Folder.select().where(Folder.parent == folder.id).order_by(Folder.name):
            walk(child)

    for src in Source.select().where(Source.source_type == 'zotero').order_by(Source.id):
        for root in Folder.select().where((Folder.source == src.id) & Folder.parent.is_null()).order_by(Folder.name):
            walk(root)
    return out


def plan_collections(spec: str | None) -> list:
    from papermeister.models import Folder
    if not spec:
        return zotero_collections()
    out = []
    for token in spec.split(','):
        token = token.strip()
        if not token:
            continue
        folder = Folder.get_or_none(Folder.id == int(token)) if token.isdigit() else None
        if folder is None:
            matches = [f for f in Folder.select() if token.lower() in (f.name or '').lower()]
            if len(matches) != 1:
                raise SystemExit(f'{token!r} matches {len(matches)} collections')
            folder = matches[0]
        out.append(folder)
    return out


def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


# ── one paper ────────────────────────────────────────────────────────

def pages_of(pf) -> list[str] | None:
    from papermeister import ocr_layout
    path = figure_share.cache_path(pf)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    pages = [(p.get('markdown') or '') for p in sorted(data.get('pages') or [], key=lambda p: p.get('page', 0))]
    return pages if any(ocr_layout.is_structured(t) for t in pages) else None


def assemble(pf, pages) -> int:
    """Store what the rule finds; returns how many rows the file now has."""
    from papermeister import figure_store, figures
    from papermeister.models import Figure
    assembled = figure_store.with_placeholders(figures.assemble_document(pages))
    figure_store.apply_plan(figure_store.plan_store(pf, assembled))
    figure_lane.fold_logos(pf)
    return Figure.select().where(Figure.paper_file == pf.id).count()


def request_signature(kind: str, body: dict, rows) -> str:
    """What the server's dedup compares — kind, file, text digest, item
    content, prompt, options (spec v2 §2) — plus the rows' attempt counts. The
    same signature gets the cached same answer. A reply that failed is not
    cached, and its rows count an attempt, so a retry of it has a new one."""
    attempts = sorted((r.id, r.detect_attempts if kind == 'detect' else r.link_attempts) for r in rows)
    core = {k: body.get(k) for k in ('file_hash', 'ocr_digest', 'items', 'options')}
    core['prompt'] = (body.get('prompt') or {}).get('version')
    blob = json.dumps([kind, core, attempts], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]


def _already_asked(asked: list | None, signature: str) -> bool:
    if asked is None:
        return False
    if signature in asked:
        return True
    asked.append(signature)
    del asked[:-ASKED_KEEP]
    return False


def submit_link(client, pf, pages, prompt, per_item: int, outstanding: set[str],
                asked: list | None = None) -> int:
    """Ask for this paper's captions. Returns the items submitted. With
    `asked` (the file's signatures so far), a request already answered is
    not sent again."""
    digest = figure_link.ocr_digest(pages)
    targets = figure_link.link_targets(pf, digest, prompt['version'])
    if not targets.due:
        return 0
    request = figure_link.link_payload(pf, pages, targets, digest, client.client_id, prompt, per_item)
    if any(it['key'] in outstanding for it in request['items']):
        return 0                      # this paper's captions are already being asked for
    if _already_asked(asked, request_signature('link', request, targets.due)):
        return 0
    figure_lane.ensure_workspace(client, pf, figure_link.workspace_for(pf, pages, request), lambda m: None)
    reply = client.submit('link', request)
    outstanding.update(it['key'] for it in request['items'])
    reading = request.get('reading_pages')
    log(f'  link   paper {pf.paper_id:>6}  {len(targets.due):>3} figure(s) in {len(request["items"])} item(s)'
        + (f', reading {len(reading)}/{len(pages)} pages' if reading else ', whole text')
        + f'  job {reply["job_id"][:8]}')
    return len(request['items'])


def submit_detect(client, pf, pages, prompt, outstanding: set[str],
                  asked: list | None = None) -> tuple[int, bool]:
    """Ask for the pages of this paper the rule doubts. Returns (items
    submitted, whether detect is pending on it) — pending, the paper's
    captions wait: the boxes they would be asked about may change."""
    digest = figure_link.ocr_digest(pages)
    targets = figure_detect.detect_items(pf, pages, digest, prompt['version'])
    if not targets.items:
        return 0, False
    if any(it['key'] in outstanding for it in targets.items):
        return 0, True
    body = figure_detect.detect_payload(pf, digest, targets, client.client_id, prompt)
    rows = [r for rows in targets.rows_by_item.values() for r in rows]
    if _already_asked(asked, request_signature('detect', body, rows)):
        return 0, False
    figure_lane.ensure_workspace(client, pf, figure_link.workspace_payload(pf, pages), lambda m: None)
    reply = client.submit('detect', body)
    outstanding.update(it['key'] for it in targets.items)
    log(f'  detect paper {pf.paper_id:>6}  {len(targets.items):>3} page(s)  job {reply["job_id"][:8]}')
    return len(targets.items), True


def submit_panels(client, pf, prompt, outstanding: set[str]) -> int:
    """Ask for the splits this paper's captioned figures are now due —
    except those already waiting on the server."""
    targets = figure_panels.split_targets(pf, prompt['version'])
    pending = _pending_rematch(targets.rematch)
    for row in pending:
        figure_panels.rematch(row)
    if pending:
        figure_share.write_to_cache(pf)
    items = [figure_panels.panel_item(row, prompt['version']) for row in targets.due]
    items = [it for it in items if it['key'] not in outstanding]
    if not items:
        return 0
    figure_lane.ensure_pdf(client, pf, lambda m: None)
    outstanding.update(it['key'] for it in items)
    body = {'client_id': client.client_id, 'file_hash': pf.hash, 'items': items, 'prompt': prompt,
            'options': {'model': 'gpt-6-astra', 'effort': 'high', 'dpi': figure_panels.RENDER_DPI}}
    reply = client.submit('panels', body)
    log(f'  panels paper {pf.paper_id:>6}  {len(items):>3} figure(s)  job {reply["job_id"][:8]}')
    return len(items)


# ── the loop ─────────────────────────────────────────────────────────

def queue_depth(client) -> int:
    return sum(j.get('total', 0) - j.get('done', 0)
               for j in client.jobs() if j.get('status') in ('queued', 'processing'))


class TrackedClient:
    """The figure client, plus the jobs this run submitted itself.

    The server lists at most 1000 jobs (100 by default, 2026-10-06) and has
    no paging; a job that leaves the list is invisible to collecting and to
    the "anything outstanding?" check, so its reply never lands and its batch
    closes early. Every job this run submits is remembered by id
    (`state['open_jobs']`) and fetched directly when the list no longer
    shows it, until it is finished and collected."""

    def __init__(self, client, state: dict):
        self._client = client
        self._open = state.setdefault('open_jobs', {})      # job_id -> kind

    def __getattr__(self, name):
        return getattr(self._client, name)

    def submit(self, kind: str, body: dict) -> dict:
        reply = self._client.submit(kind, body)
        if reply.get('job_id'):
            self._open[reply['job_id']] = kind
        return reply

    def jobs(self, kind: str | None = None, status: str | None = None) -> list[dict]:
        listed = self._client.jobs(kind=kind, status=status)
        seen = {j.get('job_id') for j in listed}
        for job_id, job_kind in list(self._open.items()):
            if job_id in seen or (kind and job_kind != kind):
                continue
            try:
                full = self._client.job(job_kind, job_id)
            except Exception as exc:   # gone from the server, or the server away: try next pass
                log(f'  job {job_id[:8]} not readable: {type(exc).__name__}: {exc}')
                continue
            summary = {k: v for k, v in full.items() if k not in ('items', 'worker')}
            summary.setdefault('job_id', job_id)
            summary.setdefault('kind', job_kind)
            if summary.get('status') in ('failed', 'cancelled'):
                self._open.pop(job_id, None)   # nothing will come of it; collect reads done jobs only
            if status is None or summary.get('status') == status:
                listed.append(summary)
        return listed

    def forget(self, job_ids) -> None:
        """Jobs finished and collected: no longer this run's to watch."""
        for job_id in job_ids:
            self._open.pop(job_id, None)


def outstanding_keys(client) -> set[str]:
    """Item keys already waiting on the server. A figure whose split is
    queued is still "due" in the DB until the reply lands — without this
    check every pass submitted it again (2026-09-24/25: one paper's two
    figures, fifty times, and the queue full of them starved everything).

    Every item of an unfinished job counts, finished ones too: a reply lands
    only when its whole job is collected. Counting only the waiting items
    sent each finished figure of a big panels job again while the rest ran
    (2026-10-09: an 82-figure paper asked again in twos and eights) — the
    server answered from its cache, but each copy took room under the cap."""
    keys: set[str] = set()
    for job in client.jobs():
        if job.get('status') not in ('queued', 'processing'):
            continue
        for item in client.job(job['kind'], job['job_id']).get('items', []):
            if 'key' in item:
                keys.add(item['key'])
    return keys


# ── batches ──────────────────────────────────────────────────────────
#
# A batch is the pilot list or one collection. Batches go in order: while a
# batch has captions or splits still to ask for, the next batch's link
# waits. The server is first in, first out, so submitting the next batch's
# link ahead of this batch's splits would put every split behind a day of
# captions (it did: the pilot's splits waited behind collection 1's link for
# four days). A batch that has asked for everything and only waits on its
# captions does not hold the next one back: with the queue capped, its
# splits wait behind at most a queue's worth.

class Batch:
    def __init__(self, key: str, name: str, file_ids: list[int]):
        self.key, self.name, self.file_ids = key, name, file_ids


def plan_batches(args, state) -> list[Batch]:
    from scripts.assemble_figures import target_files
    batches: list[Batch] = []
    cache = state.setdefault('files_cache', {})
    if args.pilot and os.path.isfile(args.pilot):
        if 'pilot' not in cache:
            class _A:
                pilot = args.pilot
                paper_ids = None
                collection = None
                # The pilot was chosen by hand and its long monographs are the
                # point of it (the 231- and 291-page plate volumes) — no cap.
                max_pages = 0
            cache['pilot'] = [pf.id for pf in target_files(_A)]
        batches.append(Batch('pilot', 'pilot', cache['pilot']))
    for folder in plan_collections(args.collections):
        key = str(folder.id)
        if key not in cache:
            cache[key] = [pf.id for pf in collection_files(key) if _admit(pf, state, args.max_pages)]
        batches.append(Batch(key, folder.name, cache[key]))
    return batches


# A collection's list is taken once, the first time the plan reaches it, and
# a batch that has walked its list is done. A PDF still in OCR then was not
# on the list, and nothing looked again: 2026-12-02 the new collection 한지
# was planned at 14:34 while its 12 PDFs were in OCR — an empty list, done
# at once, and no figures after the OCR finished. A PDF added to a finished
# collection was missed the same way. So every pass compares the lists with
# the DB (one query) and puts a file no list holds yet at the end of each
# list it belongs on; a finished batch reopens, and its walk and sweep cover
# only the new files. A file some list already holds is not added to more:
# figures are per file, and a PDF filed in a second collection after its
# first was walked has nothing more to ask (2026-12-03: the 361 trilobite OA
# PDFs, walked as their own collection, are also in the year collections).

def eligible_files() -> dict[int, set[int]]:
    """Each folder's own PDFs that the figure stages read (PaperFile ids)."""
    from papermeister.models import Paper, PaperFile, PaperFolder
    from scripts.assemble_figures import figure_file_filter
    out: dict[int, set[int]] = {}
    query = (PaperFile.select(PaperFile.id, PaperFolder.folder)
             .join(Paper).join(PaperFolder, on=(PaperFolder.paper == Paper.id))
             .where(figure_file_filter()).tuples())
    for file_id, folder_id in query:
        out.setdefault(folder_id, set()).add(file_id)
    return out


def refresh_batches(batches: list[Batch], state, done: set, max_pages: int) -> int:
    """Add to each collection's list the files that turned up after it was
    taken (see above). Returns how many were added, over all lists."""
    from papermeister.models import Folder, PaperFile
    by_folder = eligible_files()
    children: dict[int, list[int]] = {}
    for folder_id, parent_id in Folder.select(Folder.id, Folder.parent).tuples():
        if parent_id is not None:
            children.setdefault(parent_id, []).append(folder_id)

    def files_under(folder_id: int) -> set[int]:
        out, stack = set(), [folder_id]
        while stack:
            f = stack.pop()
            out |= by_folder.get(f, set())
            stack.extend(children.get(f, ()))
        return out

    listed = {f for ids in (state.get('files_cache') or {}).values() for f in ids}
    listed.update(f for batch in batches for f in batch.file_ids)
    fresh: dict[str, set[int]] = {}
    for batch in batches:
        if batch.key.isdigit():                # the pilot list is fixed
            new = files_under(int(batch.key)) - listed
            if new:
                fresh[batch.key] = new
    if not fresh:
        return 0
    # Over the page cap once is over it every pass: those are known by id
    # and not read again.
    long_files = state.get('long_files') or {}
    to_read = sorted({f for new in fresh.values() for f in new if str(f) not in long_files})
    admitted = {int(f) for f, pages in long_files.items() if not max_pages or pages <= max_pages}
    for i in range(0, len(to_read), 500):
        for pf in PaperFile.select().where(PaperFile.id.in_(to_read[i:i + 500])):
            if _admit(pf, state, max_pages):
                admitted.add(pf.id)
    added = 0
    for batch in batches:
        add = sorted(fresh.get(batch.key, set()) & admitted)
        if not add:
            continue
        start = len(batch.file_ids)
        batch.file_ids.extend(add)
        state.setdefault('files_cache', {})[batch.key] = batch.file_ids
        if batch.key in done or sweep_done(state, batch):
            # The sweep starts again, over the new files only: the old ones
            # were swept when the batch was walked.
            state.setdefault('sweep', {})[batch.key] = {'round': 0, 'index': start, 'asked': 0, 'start': start}
        if batch.key in done:
            done.discard(batch.key)
            state.setdefault('cursor', {})[batch.key] = start
            log(f'batch {batch.key} {batch.name[:40]}: {len(add)} new file(s) since it finished — reopened for them')
        else:
            log(f'batch {batch.key} {batch.name[:40]}: {len(add)} new file(s) added to its list')
        added += len(add)
    return added


def outstanding_hashes(outstanding: set[str]) -> set[str]:
    """File-hash prefixes with a link item waiting (key `hash12@digest12@version#i/n`)."""
    return {k.split('@')[0] for k in outstanding if k.count('@') == 2}


def outstanding_detect(outstanding: set[str]) -> set[str]:
    """File-hash prefixes with a detect item waiting (key `hash12|page|digest12|version`)."""
    return {k.split('|')[0] for k in outstanding if k.count('|') == 3}


def sweep_of(state, batch: Batch) -> dict:
    return state.setdefault('sweep', {}).setdefault(batch.key, {'round': 0, 'index': 0, 'asked': 0})


def sweep_done(state, batch: Batch) -> bool:
    sweep = (state.get('sweep') or {}).get(batch.key) or {}
    return bool(sweep.get('done'))


def batch_state(batch: Batch, state, outstanding: set[str], prompt_version: str) -> dict:
    """What a batch still needs: link papers not yet asked for, link replies
    not yet landed, splits not yet asked for."""
    from papermeister.models import PaperFile
    cursor = (state.get('cursor') or {}).get(batch.key, 0)
    waiting = outstanding_hashes(outstanding) | outstanding_detect(outstanding)
    link_out = panels_due = 0
    # Every file of the batch, not only the walked ones: a file has splits due
    # only if its captions are in, which is true of the pilot's files before
    # the walk reaches them (their link ran long ago).
    for fid in batch.file_ids:
        pf = PaperFile.get_or_none(PaperFile.id == fid)
        if pf is None:
            continue
        if pf.hash[:12] in waiting:
            link_out += 1
            continue
        targets = figure_panels.split_targets(pf, prompt_version)
        # A split already waiting on the server is asked for: it is ahead of
        # anything submitted after it, which is all the ordering needs. A
        # re-attach that could not map its labels is a person's to decide
        # (re-cut or fix the labels) — not work the batch waits for; left
        # in, it held the pilot batch open forever (2026-09-30, 29 rows).
        if _pending_rematch(targets.rematch) or any(
                figure_panels.panel_item(r, prompt_version)['key'] not in outstanding for r in targets.due):
            panels_due += 1
    sweep = (state.get('sweep') or {}).get(batch.key) or {}
    return {'link_left': max(0, len(batch.file_ids) - cursor), 'link_out': link_out, 'panels_due': panels_due,
            'sweep_done': bool(sweep.get('done')), 'sweep_round': sweep.get('round', 0),
            'sweep_walking': sweep.get('start', 0) < sweep.get('index', 0) < len(batch.file_ids)}


def status_lines(batches: list[Batch], state, done: set, outstanding: set[str], prompt_version: str,
                 upcoming: int = 3) -> list[str]:
    """Where the plan stands: the batches done in one line, the batches under
    way in full, the next few by size, the rest in one line.

    It used to list the first twelve batches — once the run was a hundred
    batches in, all twelve read `done` and the batch actually under way (a
    689-file collection, half walked) never showed (2026-10-08)."""
    finished = [b for b in batches if b.key in done]
    rest = [b for b in batches if b.key not in done]
    lines = [f'done   {len(finished)} batch(es), {sum(len(b.file_ids) for b in finished)} file(s)']
    if not rest:
        return lines + ['nothing left']
    # The first batch not done is being worked on, and so is any after it
    # whose link has started (fill_queue goes on to the next batch while one
    # only waits on its captions).
    cursor = state.get('cursor') or {}
    started = 1
    while started < len(rest) and cursor.get(rest[started].key, 0):
        started += 1
    under_way, following = rest[:started], rest[started:]
    for now in under_way:
        st = batch_state(now, state, outstanding, prompt_version)
        total = len(now.file_ids)
        lines.append(f'now    {now.key:>6} {now.name[:40]:<40} {total:>5} file(s): '
                     f'link asked {total - st["link_left"]}/{total}, waiting {st["link_out"]}, '
                     f'sweep {"done" if st["sweep_done"] else st["sweep_round"] + 1}, '
                     f'splits due {st["panels_due"]}')
    for batch in following[:upcoming]:
        lines.append(f'next   {batch.key:>6} {batch.name[:40]:<40} {len(batch.file_ids):>5} file(s)')
    later = following[upcoming:]
    if later:
        lines.append(f'then   {len(later)} batch(es), {sum(len(b.file_ids) for b in later)} file(s)')
    return lines


def _pending_rematch(rows: list) -> list:
    """Rows whose panels can still be re-attached by label — not those a
    re-attach already failed on and flagged for a person."""
    flag = figure_panels.ENTRIES_CHANGED_UNMAPPED
    return [r for r in rows if flag not in json.loads(r.uncertain_reasons_json or '[]')]


def run(args) -> int:
    from papermeister.figure_client import from_preferences
    init_db()
    link_prompt = figure_prompts.load('link')
    panels_prompt = figure_prompts.load('panels')

    state = load_state()
    client = TrackedClient(from_preferences(), state)
    batches = plan_batches(args, state)
    done = set(state.get('done_batches', []))
    if not args.tick:                          # every five minutes it would only be noise
        log(f'plan: {len(batches)} batch(es), {len(done)} done; queue cap {args.max_queue} items, '
            f'page cap {args.max_pages or "none"}')
    if args.status:
        refresh_batches(batches, state, done, args.max_pages)
        kinds = Counter((state.get('open_jobs') or {}).values())
        log(f'server queue: {queue_depth(client)} item(s) outstanding; this runner waits on '
            f'{sum(kinds.values())} job(s) ({", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) or "none"})')
        for line in status_lines(batches, state, done, outstanding_keys(client), panels_prompt['version']):
            log(f'  {line}')
        return 0

    if args.tick:
        return tick(args, client, batches, state, done, link_prompt, panels_prompt)

    deadline = datetime.now() + timedelta(days=args.days) if args.days else None
    totals: Counter = Counter()
    while True:
        if args.stop_file and os.path.exists(args.stop_file):
            log('stop file found — stopping')
            break
        if deadline and datetime.now() >= deadline:
            log('time budget spent — stopping')
            break
        busy = one_pass(client, batches, state, done, link_prompt, panels_prompt, args, totals)
        if busy is None:                       # the server away: wait, then try again
            time.sleep(max(args.sleep, IDLE_SLEEP))
            continue
        time.sleep(args.sleep if busy else max(args.sleep, IDLE_SLEEP))
    for k, n in sorted(totals.items()):
        log(f'  {k:<24} {n:>6}')
    return 0


def tick(args, client, batches, state, done: set, link_prompt, panels_prompt) -> int:
    """One pass, then exit — what Task Scheduler runs every few minutes.

    A runner that lives for days stops everything when it dies (2026-09-23:
    four hours in, an unhandled TLS error, nothing in the log) and has to be
    started again by hand after every reboot. A tick that dies costs one
    interval: the next one is a fresh process. Everything a pass needs is in
    the state file and the DB already, so a pass is the same code either way."""
    if args.stop_file and os.path.exists(args.stop_file):
        log(f'paused — {args.stop_file} exists; delete it to resume')
        return 0
    totals: Counter = Counter()
    one_pass(client, batches, state, done, link_prompt, panels_prompt, args, totals)
    return 1 if totals.get('errors') else 0


def one_pass(client, batches, state, done: set, link_prompt, panels_prompt, args,
             totals: Counter) -> bool | None:
    """Land what finished, top the queue up, save the state. True when
    something happened, False when there was nothing to do, None when the
    server could not be asked."""
    # 1. land what finished. A pass that throws (the server away, a
    # Zotero hiccup) must not end a run that has days to go.
    from papermeister.figure_pipeline import CollectReport, collect_finished
    order = list(state.get('settled_jobs', []))
    settled = set(order)
    try:
        report = collect_finished(client, skip_jobs=settled)
        # Oldest out first. `sorted(...)[-5000:]` dropped job ids by their
        # spelling — recent jobs among them, read again every pass after
        # (2026-10-09: 11 of the last two hours').
        order += [job_id for job_id in report.settled if job_id not in settled]
        settled |= report.settled
        state['settled_jobs'] = order[-5000:]
        client.forget(settled)
    except Exception as exc:
        log(f'collect failed: {type(exc).__name__}: {exc}')
        totals['errors'] += 1
        report = CollectReport()
    if report.jobs or report.link_missed or report.link_copied:
        log(f'collected {report.summary()}')

    if over_budget(args):
        # A tick that spent its time landing replies leaves the topping-up to
        # the next one rather than run into it.
        save_state(state)
        log('tick budget spent after collecting — the next tick tops the queue up')
        return True

    # 2. files that turned up since their collection's list was taken
    try:
        refresh_batches(batches, state, done, args.max_pages)
    except Exception as exc:
        log(f'looking for new files failed: {type(exc).__name__}: {exc}')
        totals['errors'] += 1

    # 3. top the queue up, batch by batch
    try:
        depth = queue_depth(client)
        outstanding = outstanding_keys(client)
    except Exception as exc:
        log(f'server unreachable: {type(exc).__name__}: {exc} — trying again later')
        totals['errors'] += 1
        save_state(state)
        return None
    room = max(0, args.max_queue - depth)
    submitted = fill_queue(client, batches, state, done, outstanding, room,
                           link_prompt, panels_prompt, args, totals)
    state['done_batches'] = sorted(done)
    save_state(state)

    if submitted:
        log(f'queue now ~{depth + submitted} item(s) ({submitted} submitted this pass)')
    elif not report.jobs:
        log(f'nothing to do; queue {depth} item(s)')
    return bool(submitted or report.jobs)


def over_budget(args) -> bool:
    """Past this tick's time? (`args.deadline` is a `time.monotonic()` value;
    the long-running loop has none.)"""
    deadline = getattr(args, 'deadline', None)
    return deadline is not None and time.monotonic() >= deadline


class RunLock:
    """One runner at a time, however it was started.

    Two passes at once would each see the other's items as not yet waiting
    and submit them again. The lock is the OS's on an open file, so it goes
    away with the process however the process ends — no stale lock file to
    clean up after a crash or a power cut."""

    def __init__(self, path: str):
        self.path = path
        self._f = None

    def acquire(self) -> bool:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        f = open(self.path, 'a+')
        try:
            if os.name == 'nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._f = f
        return True

    def release(self) -> None:
        if self._f is not None:
            self._f.close()          # closing the handle drops the lock
            self._f = None


def fill_queue(client, batches, state, done: set, outstanding: set, room: int,
               link_prompt, panels_prompt, args, totals) -> int:
    """One pass's submissions, batch by batch. Returns the items submitted."""
    submitted = 0
    for batch in batches:
        if batch.key in done:
            continue
        if over_budget(args) or room <= submitted:
            break
        st = batch_state(batch, state, outstanding, panels_prompt['version'])
        # splits of this batch go in as soon as its captions land
        if st['panels_due'] and room > submitted:
            submitted += submit_batch_panels(client, batch, state, panels_prompt, outstanding,
                                             room - submitted, totals)
        if st['link_left'] and room > submitted:
            submitted += submit_batch_link(client, batch, state, link_prompt, outstanding,
                                           room - submitted, args, totals)
        # The sweep starts when the walk is through and its replies are in:
        # it asks again about what they left due.
        if not st['link_left'] and not st['link_out'] and not st['sweep_done'] and room > submitted:
            submitted += submit_batch_sweep(client, batch, state, link_prompt, outstanding,
                                            room - submitted, args, totals)
        st = batch_state(batch, state, outstanding, panels_prompt['version'])
        if not st['link_left'] and not st['link_out'] and not st['panels_due'] and st['sweep_done']:
            done.add(batch.key)
            _forget_batch(state, batch)
            log(f'batch {batch.key} {batch.name[:40]}: captions and splits all asked for — next batch')
            continue
        # This batch still has work to put in: the next batch's link waits
        # for it. A batch that only waits on its own captions has nothing to
        # put in, and holding the next batch's link then drained the server
        # queue to nothing at every small batch (2026-10-09: 0 items, four
        # workers idle). Its splits, when the captions land, wait behind at
        # most a queue's worth (~1 h) — not the days the rule was made for.
        if st['link_left'] or st['panels_due'] or st['sweep_walking']:
            break
    return submitted


def submit_batch_panels(client, batch, state, prompt, outstanding, room, totals) -> int:
    from papermeister.models import PaperFile
    submitted = 0
    for fid in batch.file_ids:
        if submitted >= room:
            break
        pf = PaperFile.get_or_none(PaperFile.id == fid)
        if pf is None:
            continue
        try:
            submitted += submit_panels(client, pf, prompt, outstanding)
        except Exception as exc:
            log(f'  panels paper {pf.paper_id}: {type(exc).__name__}: {exc}')
            totals['errors'] += 1
    return submitted


def submit_batch_link(client, batch, state, prompt, outstanding, room, args, totals) -> int:
    from papermeister.models import PaperFile
    cursor = state.setdefault('cursor', {})
    submitted = 0
    while submitted < room and not over_budget(args):
        index = cursor.get(batch.key, 0)
        if index >= len(batch.file_ids):
            break
        cursor[batch.key] = index + 1
        pf = PaperFile.get_or_none(PaperFile.id == batch.file_ids[index])
        if pf is None:
            continue
        pages = pages_of(pf)
        if pages is None:
            totals['no structured OCR'] += 1
            continue
        try:
            assemble(pf, pages)
            asked = _asked_of(state, pf)
            n, pending = submit_detect(client, pf, pages, _detect_prompt(), outstanding, asked)
            submitted += n
            if not pending:           # with detect pending, the sweep asks for the captions
                submitted += submit_link(client, pf, pages, prompt, args.per_item, outstanding, asked)
        except Exception as exc:
            log(f'  link   paper {pf.paper_id}: {type(exc).__name__}: {exc}')
            totals['errors'] += 1
    return submitted


def submit_batch_sweep(client, batch, state, prompt, outstanding, room, args, totals) -> int:
    """One more walk over a batch after its first: detect still due, then
    captions still due. A walk that asked for something is followed by
    another once its replies land; one that asked for nothing, or the
    `MAX_SWEEPS`-th, ends the sweeping."""
    from papermeister.models import PaperFile
    sweep = sweep_of(state, batch)
    submitted = 0
    while submitted < room and not over_budget(args):
        index = sweep['index']
        if index >= len(batch.file_ids):
            sweep['round'] += 1
            if not sweep['asked'] or sweep['round'] >= MAX_SWEEPS:
                sweep['done'] = True
                log(f'batch {batch.key} {batch.name[:40]}: sweep {sweep["round"]} '
                    + ('found nothing more to ask' if not sweep['asked'] else 'was the last'))
            else:
                log(f'batch {batch.key} {batch.name[:40]}: sweep {sweep["round"]} asked {sweep["asked"]} item(s); '
                    'the next starts when they land')
            sweep['index'], sweep['asked'] = sweep.get('start', 0), 0
            break                     # the next sweep waits for this one's replies
        sweep['index'] = index + 1
        pf = PaperFile.get_or_none(PaperFile.id == batch.file_ids[index])
        if pf is None:
            continue
        pages = pages_of(pf)
        if pages is None:
            continue
        try:
            asked = _asked_of(state, pf)
            n, pending = submit_detect(client, pf, pages, _detect_prompt(), outstanding, asked)
            if not pending:
                n += submit_link(client, pf, pages, prompt, args.per_item, outstanding, asked)
        except Exception as exc:
            log(f'  sweep  paper {pf.paper_id}: {type(exc).__name__}: {exc}')
            totals['errors'] += 1
            continue
        submitted += n
        sweep['asked'] += n
    return submitted


def _asked_of(state, pf) -> list:
    return state.setdefault('asked', {}).setdefault(str(pf.id), [])


def _forget_batch(state, batch: Batch) -> None:
    """A finished batch's sweep and request memory are not needed again."""
    (state.get('sweep') or {}).pop(batch.key, None)
    asked = state.get('asked') or {}
    for fid in batch.file_ids:
        asked.pop(str(fid), None)


_DETECT_PROMPT: dict | None = None


def _detect_prompt() -> dict:
    global _DETECT_PROMPT
    if _DETECT_PROMPT is None:
        _DETECT_PROMPT = figure_prompts.load('detect')
    return _DETECT_PROMPT


def _page_count(pf) -> int | None:
    """Pages in the file's OCR cache; None without one."""
    path = figure_share.cache_path(pf)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8') as f:
            return len(json.load(f).get('pages') or [])
    except (OSError, ValueError):
        return None


def _admit(pf, state, limit: int) -> bool:
    """Whether a file goes on a batch's list: an OCR cache within the page
    cap. A file over the cap is remembered with its page count, so the look
    for new files does not read a 300-page cache again every pass."""
    if not limit:
        return True
    long_files = state.setdefault('long_files', {})
    pages = long_files.get(str(pf.id))
    if pages is None:
        pages = _page_count(pf)
        if pages is None:
            return False        # no OCR cache: nothing for the figure stages anyway
        if pages > limit:
            long_files[str(pf.id)] = pages
    return pages <= limit


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--collections', help='comma-separated Folder ids or name fragments, in the order to '
                                              'process them (default: the whole Zotero tree, in tree order)')
    parser.add_argument('--pilot', default=os.path.join(DATA_DIR, 'tmp', 'p16_pilot.json'),
                        help='a pilot list to run as the first batch (default: <data>/tmp/p16_pilot.json if present; '
                             "'' to skip)")
    parser.add_argument('--days', type=float, default=0, help='stop after this many days (0 = until the plan ends)')
    parser.add_argument('--max-queue', type=int, default=120,
                        help='keep about this many items outstanding on the server (default 120 ≈ 12 hours)')
    parser.add_argument('--max-pages', type=int, default=200,
                        help='skip a PDF whose OCR cache has more pages (default 200; 0 = no limit)')
    parser.add_argument('--per-item', type=int, default=figure_link.MAX_ITEM_WEIGHT,
                        help='answer weight per link item (a plate counts 8)')
    parser.add_argument('--sleep', type=int, default=120, help='seconds between passes')
    parser.add_argument('--stop-file', default=os.path.join(DATA_DIR, 'figure_queue.stop'),
                        help='create this file to stop after the current pass')
    parser.add_argument('--tick', action='store_true',
                        help='one pass, then exit — for Task Scheduler (scripts/install-figure-tick.ps1). '
                             'The stop file pauses ticks instead of ending a run, and is left in place')
    parser.add_argument('--budget', type=int, default=240,
                        help='with --tick: stop starting new work after this many seconds (default 240)')
    parser.add_argument('--log', help='append the output to this file (with --tick: default '
                                      '<data>/logs/figure_queue.log — pythonw has no console)')
    parser.add_argument('--status', action='store_true', help='say where the plan stands and exit')
    parser.add_argument('--execute', action='store_true', help='actually submit and write')
    parser.add_argument('--cache-dir', default=OCR_JSON_DIR)
    args = parser.parse_args()
    if not args.execute and not args.status:
        parser.error('add --execute to run, or --status to look')
    if args.tick and not args.log:
        args.log = os.path.join(LOG_DIR, 'figure_queue.log')
    if args.log:
        os.makedirs(os.path.dirname(args.log), exist_ok=True)
        sys.stdout = sys.stderr = open(args.log, 'a', encoding='utf-8', buffering=1)
    if args.status:
        return run(args)

    lock = RunLock(LOCK_PATH)
    if not lock.acquire():
        if not args.tick:                      # a tick finding the last one still busy is routine
            log(f'another runner holds {LOCK_PATH} — not starting')
        return 0
    try:
        if args.tick:
            args.deadline = time.monotonic() + args.budget
        elif args.stop_file and os.path.exists(args.stop_file):
            os.remove(args.stop_file)          # a run started by hand means go
        return run(args)
    except Exception:
        import traceback
        log('pass failed:\n' + traceback.format_exc())
        return 1
    finally:
        lock.release()


if __name__ == '__main__':
    sys.exit(main())
