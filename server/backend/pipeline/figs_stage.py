"""The Figures stage (S8): assemble → detect → link → panels, the desktop's figure
pipeline on the server's Documents.

Every judgement is the desktop's (papermeister.figures / figure_store /
figure_detect / figure_link / figure_panels, through `library.figure_rows.STORE`);
this module only decides what to ask next and carries requests to ocrserver's
figure server and replies back. The keys on the rows (`detect_key`, `link_key`,
`panel_key`) say what is done, so a document resumes wherever it stopped and
one imported from the desktop has nothing left to ask.

One document's run walks:

- **assemble** (rules, no service) whenever its OCR text is new to the run;
- then the first of detect → link → panels that has something due, submitted
  as one job; the run waits (`submitted`, `external_id` = 'kind:job_id') and the
  reply is applied when the job is finished — then the walk goes on. A caption
  reply can raise a re-judgement (`caption_shared`), and a re-judgement can make
  rows due for captions again: the walk follows until nothing is due.
- A request the server has already answered is not sent again (`data['asked']`):
  the same request gets the same cached reply, and a reply read again changes
  nothing, so it would be asked forever (the desktop queue's `asked`).

The figure server is shared with the desktop's queue and does ~10 items an hour,
so the server keeps at most `PMSERVER_FIGS_MAX_JOBS` documents with a job out
(decision 7: automatic, low priority, the server's own cap). Documents over
`MAX_PAGES` are assembled but not sent (an abstract volume takes a day for a few
usable plates; the desktop's `--max-pages`). A service that is down is waited
for, not counted; a job that comes back with no reply at all counts an attempt,
and three make the run gave_up.
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from library import blobs
from library.figure_rows import STORE
from library.models import Document, Figure, Stage
from papermeister import (
    figure_detect,
    figure_link,
    figure_panels,
    figure_prompts,
    figure_store,
    figures,
    logos,
    pdfdoc,
)
from papermeister.figure_client import TERMINAL, FigureClient, FigureServerError

from .models import StageRun
from .ocr_stage import load_json

log = logging.getLogger('pmserver.figs')

MAX_PAGES = 200
POLL = timedelta(minutes=2)
DOWN_WAIT = timedelta(minutes=10)
KINDS = ('detect', 'link', 'panels')
#: Runs examined for submission in one pass — assembly is the slow part (~1 s for 200 pages).
STEP_BUDGET = 5
MODEL = 'gpt-6-astra'

_prompts: dict = {}
_client: dict = {}


def prompts() -> dict:
    if not _prompts:
        _prompts.update({kind: figure_prompts.load(kind) for kind in KINDS})
    return _prompts


def client() -> FigureClient:
    if 'c' not in _client:
        _client['c'] = FigureClient(settings.PMSERVER_FIGURE_URL, settings.PMSERVER_OCR_CLIENT_ID)
    return _client['c']


def configured() -> bool:
    return bool(settings.PMSERVER_FIGURE_URL)


def enqueue(doc: Document, priority: int = StageRun.SYNC, reopen: bool = False) -> StageRun:
    """Queue a document. `reopen`: its OCR changed, so a finished run looks again
    (the walk re-assembles when the text is new, and finds nothing due otherwise)."""
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.FIGS,
                                                  defaults={'priority': priority})
    if created:
        return run
    if reopen and run.state in (StageRun.DONE, StageRun.FAILED, StageRun.GAVE_UP):
        run.state, run.attempts, run.error, run.next_check_at = StageRun.PENDING, 0, '', None
        run.priority = min(run.priority, priority)
        run.save(update_fields=['state', 'attempts', 'error', 'next_check_at', 'priority', 'updated_at'])
        Document.objects.filter(pk=doc.pk).update(figs_state=Stage.PENDING)
    elif run.state == StageRun.PENDING and priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


def pages_of(doc: Document) -> list[str] | None:
    raw = load_json(doc)
    return figure_link.pages_from_ocr(raw) if raw else None


# ── corrected text ──────────────────────────────────────────────────────────
#
# Correcting words changes the text's digest, and a new digest means "assemble and
# ask again". The figures of a corrected document are to stay as they are (devlog
# 20261215_P03), so the run is held to the text they were made from: the backup
# the correction left beside the JSON. `data['held']` = {'file': that backup's name,
# 'text': the digest of the corrected text}. A real re-OCR has another digest, so
# the hold ends by itself.

class HeldTextGone(Exception):
    """The run is held to a backup that is no longer there."""


def _backups(doc: Document) -> list[Path]:
    """The `<sha>.json.pre-<what>-<YYYYmmdd_HHMMSS>` files, oldest first."""
    path = blobs.ocr_json_path(doc.sha256)
    return sorted(path.parent.glob(f'{path.name}.pre-*'), key=lambda p: p.name[-15:])


def _read_pages(path: Path) -> list[str] | None:
    return figure_link.pages_from_ocr(json.loads(path.read_text(encoding='utf-8')))


def hold_text(doc: Document, corrected: dict) -> bool:
    """Hold the document's figures to the text they were made from, now that its OCR
    is (about to be) `corrected`. False when there is nothing to hold: no figures
    run yet, or no backup has that text."""
    run = StageRun.objects.filter(document=doc, stage=StageRun.FIGS).first()
    pages = figure_link.pages_from_ocr(corrected)
    if run is None or pages is None:
        return False
    made_from = run.data.get('digest')
    if made_from is None and run.state != StageRun.DONE:
        return False                                 # never assembled: it can read the corrected text
    for path in _backups(doc):
        old = _read_pages(path)
        if old is None:
            continue
        digest = figure_link.ocr_digest(old)
        # Imported figures have no digest: theirs is the text before any correction.
        if made_from in (None, digest):
            run.data = {**run.data, 'digest': digest,
                        'held': {'file': path.name, 'text': figure_link.ocr_digest(pages)}}
            run.save(update_fields=['data', 'updated_at'])
            return True
    return False


def text_for(run: StageRun) -> list[str] | None:
    """The pages this run works on: the document's, or the ones it is held to."""
    doc = run.document
    pages, held = pages_of(doc), run.data.get('held')
    if pages is None or not held or held['text'] != figure_link.ocr_digest(pages):
        return pages
    path = blobs.ocr_json_path(doc.sha256).with_name(held['file'])
    if not path.exists():
        raise HeldTextGone(held['file'])
    return _read_pages(path)


# ── the pass ────────────────────────────────────────────────────────────────

def run_pass(now: datetime | None = None) -> dict:
    """Collect finished jobs, then walk documents on while there is room."""
    if not configured():
        return {}
    now = now or timezone.now()
    counts = {'collected': 0, 'submitted': 0, 'done': 0, 'failed': 0, 'down': 0}
    due = Q(next_check_at__isnull=True) | Q(next_check_at__lte=now)
    for run in (StageRun.objects.filter(due, stage=StageRun.FIGS, state=StageRun.SUBMITTED)
                .select_related('document').order_by('next_check_at', 'id')):
        outcome = collect(run, now)
        if outcome == 'down':
            counts['down'] += 1
            return counts
        if outcome == 'collected':
            counts['collected'] += 1
            if run.state == StageRun.PENDING:
                # Go on at once: the next step of this document is known now.
                counts[_count(step(run, now))] += 1
    room = settings.PMSERVER_FIGS_MAX_JOBS - StageRun.objects.filter(
        stage=StageRun.FIGS, state=StageRun.SUBMITTED).count()
    pending = (StageRun.objects.filter(due, stage=StageRun.FIGS, state=StageRun.PENDING,
                                       document__ocr_state=Stage.DONE)
               .select_related('document').order_by('priority', 'id'))
    for run in pending[:STEP_BUDGET] if room > 0 else []:
        outcome = step(run, now)
        counts[_count(outcome)] += 1
        if outcome == 'down':
            break
        if outcome == 'submitted':
            room -= 1
            if room <= 0:
                break
    return counts


def _count(outcome: str) -> str:
    return {'gave_up': 'failed', 'skipped': 'done'}.get(outcome, outcome)


def step(run: StageRun, now: datetime) -> str:
    """Take one document as far as it goes without waiting: assemble if its text
    is new, then submit the first stage with something due — or finish."""
    doc = run.document
    try:
        pages = text_for(run)
    except HeldTextGone as exc:
        return _finish(run, Stage.DONE, f'held: {exc} is gone; the figures are kept as they are')
    if pages is None:
        return _finish(run, Stage.SKIPPED, 'no_layout: the OCR has no layout markup to assemble from')
    digest = figure_link.ocr_digest(pages)
    if run.data.get('digest') != digest:
        assemble(doc, pages)
        run.data = {'digest': digest, 'asked': {}}
        run.save(update_fields=['data', 'updated_at'])
    fold_logos(doc, run)
    if len(pages) > MAX_PAGES:
        return _finish(run, Stage.DONE, f'long: {len(pages)} pages, assembled only')
    try:
        for kind in KINDS:
            body = request_for(kind, doc, pages, digest)
            if body is None:
                continue
            sig = signature(kind, body)
            if sig in run.data.get('asked', {}).get(kind, []):
                continue
            prepare(kind, doc, pages, body)
            reply = client().submit(kind, body)
            run.data.setdefault('asked', {}).setdefault(kind, []).append(sig)
            run.state, run.external_id = StageRun.SUBMITTED, f'{kind}:{reply["job_id"]}'
            run.next_check_at, run.error = now + POLL, ''
            run.save(update_fields=['state', 'external_id', 'next_check_at', 'error', 'data', 'updated_at'])
            Document.objects.filter(pk=doc.pk).update(figs_state=Stage.RUNNING)
            log.info('figs doc %s: %s job %s, %d item(s)', doc.pk, kind, reply['job_id'], len(body['items']))
            return 'submitted'
    except (FigureServerError, requests.RequestException) as exc:
        return _down(run, now, f'figure_server_down: {exc}')
    return _finish(run, Stage.DONE, '')


def assemble(doc: Document, pages: list[str]) -> figure_store.StorePlan:
    assembled = figure_store.with_placeholders(figures.assemble_document(pages))
    plan = figure_store.plan_store(doc, assembled, store=STORE)
    figure_store.apply_plan(plan, store=STORE)
    log.info('figs doc %s: assembled %d (new %d, folded %d)', doc.pk, len(assembled), len(plan.create),
             len(plan.dismiss))
    return plan


def fold_logos(doc: Document, run: StageRun | None = None) -> int:
    """Fold the shown rows whose picture is in the logo library (devlog 145).

    With a run, only rows it has not checked yet are rendered — assembly and detect
    add rows, and each is looked at once. Never fails the stage: a PDF that will not
    render just leaves its rows as they are."""
    path = str(blobs.blob_path(doc.sha256))
    checked = set(run.data.get('logos', [])) if run is not None else set()
    rows = [r for r in Figure.objects.filter(document=doc, dismissed=False) if r.pk not in checked]
    if not rows:
        return 0

    def render(page_no):
        try:
            return pdfdoc.render_page(path, page_no, dpi=logos.RENDER_DPI)
        except Exception:                                   # noqa: BLE001 — a page that will not render
            return None
    try:
        found = logos.find_logos(rows, render)
    except Exception:                                       # noqa: BLE001 — never block the stage on this
        log.exception('figs doc %s: logo check failed', doc.pk)
        return 0
    if found:
        Figure.objects.filter(pk__in=[r.pk for r, _ in found], dismissed=False).update(
            dismissed=True, dismissed_by=logos.LOGO)
        log.info('figs doc %s: folded %d logo(s): %s', doc.pk, len(found),
                 ', '.join(sorted({m.label for _, m in found}))[:200])
    if run is not None:
        run.data['logos'] = sorted(checked | {r.pk for r in rows})
        run.save(update_fields=['data', 'updated_at'])
    return len(found)


def request_for(kind: str, doc: Document, pages: list[str], digest: str) -> dict | None:
    """The request body for this stage, or None when nothing is due."""
    prompt = prompts()[kind]
    cid = settings.PMSERVER_OCR_CLIENT_ID
    if kind == 'detect':
        targets = figure_detect.detect_items(doc, pages, digest, prompt['version'], store=STORE)
        return figure_detect.detect_payload(doc, digest, targets, cid, prompt) if targets.items else None
    if kind == 'link':
        targets = figure_link.link_targets(doc, digest, prompt['version'], store=STORE)
        if not targets.due:
            return None
        return figure_link.link_payload(doc, pages, targets, digest, cid, prompt, store=STORE)
    targets = figure_panels.split_targets(doc, prompt['version'], store=STORE)
    for row in targets.rematch:
        figure_panels.rematch(row, store=STORE)
    if not targets.due:
        return None
    return {'client_id': cid, 'file_hash': doc.sha256, 'prompt': prompt,
            'items': [figure_panels.panel_item(row, prompt['version']) for row in targets.due],
            'options': {'model': MODEL, 'effort': 'high', 'dpi': figure_panels.RENDER_DPI}}


def signature(kind: str, body: dict) -> str:
    """What the figure server dedups a request by (kind, text, items, prompt, options)."""
    basis = {'kind': kind, 'digest': body.get('ocr_digest', ''), 'items': body['items'],
             'prompt': body['prompt']['version'], 'options': body.get('options')}
    return hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


def prepare(kind: str, doc: Document, pages: list[str], body: dict) -> None:
    """What the job needs on the figure server first: the PDF, and for detect and
    link the paper's workspace (the reading set the request names)."""
    c = client()
    if not c.has_pdf(doc.sha256):
        reply = c.upload_pdf(str(blobs.blob_path(doc.sha256)))
        if reply.get('file_hash') and reply['file_hash'] != doc.sha256:
            raise FigureServerError(f'the figure server hashed the PDF as {reply["file_hash"][:12]}')
    if kind == 'panels':
        return
    workspace = figure_link.workspace_for(doc, pages, body)
    if not c.has_workspace(doc.sha256, workspace['ocr_digest']):
        c.upload_workspace(workspace)


# ── collecting ──────────────────────────────────────────────────────────────

def collect(run: StageRun, now: datetime) -> str:
    """'waiting' | 'collected' | 'down'."""
    kind, _, job_id = run.external_id.partition(':')
    try:
        job = client().job(kind, job_id)
    except (FigureServerError, requests.RequestException) as exc:
        return _down(run, now, f'figure_server_down: {exc}')
    if job.get('status') not in TERMINAL:
        run.next_check_at = now + POLL
        run.save(update_fields=['next_check_at', 'updated_at'])
        return 'waiting'
    replies = {it['key']: it for it in job.get('items', []) if 'key' in it}
    doc = run.document
    try:
        pages = text_for(run)
    except HeldTextGone:
        pages = None
    written = 0
    if pages is not None:
        written = apply(kind, doc, pages, replies)
    answered = any(r.get('status') == 'done' for r in replies.values())
    run.state, run.external_id, run.next_check_at = StageRun.PENDING, '', None
    if answered:
        run.attempts, run.error = 0, ''
    else:
        # Nothing came back (cancelled, every item failed on the server): ask again, up to three times.
        run.attempts += 1
        run.error = f'{kind} job {job_id}: {job.get("status")}, no reply'
        asked = run.data.get('asked', {}).get(kind, [])
        if asked:
            asked.pop()
    log.info('figs doc %s: %s job %s %s, %d written', doc.pk, kind, job_id, job.get('status'), written)
    if run.attempts >= StageRun.MAX_ATTEMPTS:
        run.save(update_fields=['state', 'external_id', 'next_check_at', 'attempts', 'error', 'data',
                                'updated_at'])
        _finish(run, Stage.FAILED, run.error, state=StageRun.GAVE_UP)
        return 'collected'
    run.save(update_fields=['state', 'external_id', 'next_check_at', 'attempts', 'error', 'data', 'updated_at'])
    return 'collected'


def apply(kind: str, doc: Document, pages: list[str], replies: dict) -> int:
    """Land a finished job's replies with the core's checks. Returns what was written."""
    digest = figure_link.ocr_digest(pages)
    version = prompts()[kind]['version']
    if kind == 'detect':
        targets = figure_detect.detect_items(doc, pages, digest, version, store=STORE)
        n = 0
        for item in targets.items:
            reply = replies.get(item['key'])
            if reply is None:
                continue
            result = reply.get('result') if reply.get('status') == 'done' else None
            figure_detect.apply_detect(doc, item, targets.rows_by_item[item['key']], result, digest, version,
                                       reply.get('model') or MODEL, store=STORE)
            n += 1 if result else 0
        return n
    if kind == 'link':
        targets = figure_link.link_targets(doc, digest, version, store=STORE)
        if not targets.due:
            return 0
        items = figure_link.items_from_replies(doc, pages, targets, digest, version, replies)
        check = figure_link.LinkCheck()
        existing = {str(r.id): r for r in targets.due}
        model = MODEL
        for item in items:
            reply = replies.get(item['key'], {})
            if reply.get('status') == 'done' and isinstance(reply.get('result'), dict):
                check.merge(figure_link.validate_link_result(item, reply['result'], pages, existing))
                model = reply.get('model') or model
        return figure_link.apply_link(targets, check, {}, digest, version, model, store=STORE).written
    n = 0
    for key, reply in replies.items():
        fid = key.split('@')[0]
        row = Figure.objects.filter(pk=int(fid), document=doc).first() if fid.isdigit() else None
        if row is None or row.dismissed:
            continue
        item = figure_panels.panel_item(row, version)
        if item['key'] != key or (row.panel_key == key.split('@', 1)[1] and row.panel_result_digest):
            continue
        result = reply.get('result') if reply.get('status') == 'done' else None
        siblings = (Figure.objects.filter(document=doc, page=row.page, dismissed=False)
                    .exclude(pk=row.pk).count())
        check = figure_panels.validate_panel_result(item, result, siblings) if result else None
        n += figure_panels.apply_panels(row, item, result, check, version, reply.get('model') or MODEL,
                                        store=STORE).written
    return n


# ── state ───────────────────────────────────────────────────────────────────

def _finish(run: StageRun, doc_state: str, error: str, state: str = StageRun.DONE) -> str:
    run.state, run.error, run.next_check_at, run.source = state, error[:2000], None, 'server'
    run.save(update_fields=['state', 'error', 'next_check_at', 'source', 'updated_at'])
    Document.objects.filter(pk=run.document_id).update(figs_state=doc_state)
    if state == StageRun.DONE and doc_state == Stage.DONE:
        from . import recon_stage  # the figures are settled: their cranidia can have 3-D models
        if recon_stage.configured():
            recon_stage.enqueue(run.document, run.priority)
    if state == StageRun.GAVE_UP:
        return 'gave_up'
    return 'skipped' if doc_state == Stage.SKIPPED else 'done'


def _down(run: StageRun, now: datetime, error: str) -> str:
    run.next_check_at, run.error = now + DOWN_WAIT, error[:2000]
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])
    log.warning('figs: %s — waiting %s', error[:200], DOWN_WAIT)
    return 'down'
