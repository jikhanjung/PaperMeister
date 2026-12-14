"""The 3-D models stage: i2m makes a model of each cranidium photographed in dorsal
view, and the server keeps it (devlog 20261214_P01).

i2m already made models for the library as it stood on 10-22; `manage.py
import_recon` brings those over. This stage covers what came later: a document's
run is queued when its Figures run finishes (`figs_stage._finish`), or by hand
(`manage.py recon_queue`). Its step looks at the document's shown figures, picks
the panels whose entry describes a cranidium in dorsal view
(`library.recon.dorsal_cranidium_panels` — i2m's gate looks at the mask's shape
only, so that judgement is ours), cuts each from the PDF and sends it to
`POST <i2m>/recon/make`.

`recon/make` answers at once (CPU, 2–5 s) and does one at a time behind a lock, so
the worker sends one panel after another — never in parallel — within a time budget
per pass, and a document not finished in one pass goes on in the next. Every answer
leaves a row (`ReconModel`): a model, or a refusal with i2m's gate, so a panel is
asked once. A panel that already has a row — from the import or before — is not sent.
i2m keeps nothing it makes this way: the server's cache is the only copy.
"""
import json
import logging
import time
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from library import recon
from library.figure_rows import shown
from library.models import Document, ReconModel, Stage

from .models import StageRun

log = logging.getLogger('pmserver.recon')

#: Seconds of sending per pass: the worker's heartbeat goes stale at 120.
BUDGET = 45.0
PLACE_BUDGET = 10.0   # of each pass, for placing imported models' segmentation pictures
DOWN_WAIT = timedelta(minutes=10)
TIMEOUT = 120


def configured() -> bool:
    return bool(settings.PMSERVER_I2M_URL)


def enqueue(doc: Document, priority: int = StageRun.SYNC) -> StageRun:
    """Queue a document (again): a finished run looks once more for panels without a row."""
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.RECON,
                                                  defaults={'priority': priority})
    if not created and run.state != StageRun.PENDING:
        run.state, run.attempts, run.error, run.next_check_at = StageRun.PENDING, 0, '', None
        run.priority = min(run.priority, priority)
        run.save(update_fields=['state', 'attempts', 'error', 'next_check_at', 'priority', 'updated_at'])
    elif not created and priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


class Down(Exception):
    """i2m did not answer: wait, count nothing."""


def make(image: bytes, sha256: str, page: int, figure_bbox, label: str) -> dict:
    """One `POST recon/make`: the panel image and the server's key for it."""
    try:
        r = requests.post(f'{settings.PMSERVER_I2M_URL}/recon/make', timeout=TIMEOUT,
                          files={'image': ('panel.png', image, 'image/png')},
                          data={'hash': sha256, 'page': str(page), 'bbox': ','.join(str(v) for v in figure_bbox),
                                'label': label})
    except requests.RequestException as exc:
        raise Down(f'{exc.__class__.__name__}: {exc}') from exc
    if r.status_code >= 500 or r.status_code in (404, 429):
        raise Down(f'HTTP {r.status_code}: {r.text[:200]}')
    if r.status_code >= 400:
        return {'gate': {'accepted': False, 'why': f'HTTP {r.status_code}: {r.text[:500]}'}}
    return r.json()


def key_for(fig, panel) -> str:
    """The cache key of a model the server had made: its figure and panel, ours."""
    return f'pm{fig.pk}_{panel.order}'


def due_panels(doc: Document) -> list[tuple]:
    """(figure, panel) pairs to send: dorsal cranidium panels with no row yet."""
    out = []
    for fig in shown(doc):
        panels = recon.dorsal_cranidium_panels(fig)
        if not panels:
            continue
        rows = list(ReconModel.objects.filter(figure=fig))
        labels = [p.label for p in fig.panels.all()]
        for p in panels:
            same = [r for r in rows if r.label == p.label]
            # A row for this panel: the same box, or — the label being the figure's only one
            # of its kind — any box (the import's, or one from before the panels were redone).
            if any(r.panel_bbox == p.bbox_figure_1000 for r in same) or (same and labels.count(p.label) == 1):
                continue
            out.append((fig, p))
    return out


def send(doc: Document, fig, panel) -> str:
    box = json.loads(fig.bbox_page_1000)
    try:
        image = recon.panel_image(fig, panel)
    except Exception as exc:  # noqa: BLE001 — PDFium refuses the page: note it, don't retry forever
        recon.save_refusal(doc, fig, panel, {'accepted': False, 'why': f'crop: {exc.__class__.__name__}: {exc}'})
        return 'refused'
    reply = make(image, doc.sha256, fig.page, box, panel.label)
    gate = reply.get('gate') or {}
    if not gate.get('accepted') or 'V' not in reply:
        recon.save_refusal(doc, fig, panel, gate or {'accepted': False, 'why': 'no model in the reply'},
                           version=(reply.get('source') or {}).get('version', ''))
        return 'refused'
    entry = recon.panel_entry(fig, panel)   # i2m's reply names no specimen: the entry does
    model = recon.save_model(doc, fig, fig.page, box, panel.label, json.loads(panel.bbox_figure_1000), reply,
                     key=key_for(fig, panel), origin=ReconModel.GENERATED,
                     specimen=entry.specimen_number if entry else '',
                     description=entry.description if entry else '')
    recon.place_seg(model)
    return 'made'


def step(run: StageRun, deadline: float, now: datetime) -> tuple[str, dict]:
    """Send the document's due panels one by one until done or out of time."""
    counts = {'made': 0, 'refused': 0}
    doc = run.document
    for fig, panel in due_panels(doc):
        if time.monotonic() >= deadline:
            return 'more', counts
        try:
            counts[send(doc, fig, panel)] += 1
        except Down as exc:
            run.next_check_at, run.error = now + DOWN_WAIT, str(exc)[:2000]
            run.save(update_fields=['next_check_at', 'error', 'updated_at'])
            log.warning('recon: i2m down (%s) — waiting %s', str(exc)[:200], DOWN_WAIT)
            return 'down', counts
    run.state, run.error, run.next_check_at, run.source = StageRun.DONE, '', None, 'server'
    run.save(update_fields=['state', 'error', 'next_check_at', 'source', 'updated_at'])
    return 'done', counts


def run_pass(now: datetime | None = None, budget: float = BUDGET) -> dict:
    if not configured():
        return {}
    now = now or timezone.now()
    deadline = time.monotonic() + budget
    totals = {'documents': 0, 'made': 0, 'refused': 0, 'down': 0}
    due = Q(next_check_at__isnull=True) | Q(next_check_at__lte=now)
    runs = (StageRun.objects.filter(due, stage=StageRun.RECON, state=StageRun.PENDING,
                                    document__figs_state=Stage.DONE)
            .select_related('document').order_by('priority', 'id'))
    for run in runs.iterator():
        if time.monotonic() >= deadline:
            break
        outcome, counts = step(run, deadline, now)
        totals['made'] += counts['made']
        totals['refused'] += counts['refused']
        if outcome == 'done':
            totals['documents'] += 1
            if counts['made'] or counts['refused']:
                log.info('recon doc %d: %d made, %d refused', run.document_id, counts['made'], counts['refused'])
        if outcome == 'down':
            totals['down'] += 1
            break
    # Imported models: where their segmentation pictures sit, a few each pass (~1 s each).
    placing = time.monotonic() + PLACE_BUDGET
    for model in recon.seg_unplaced().select_related('document')[:50]:
        if time.monotonic() >= placing:
            break
        recon.place_seg(model)
        totals['placed'] = totals.get('placed', 0) + 1
    return totals
