"""Processing results a desktop made, sent with its sync (devlog 139).

The library import (importer.py) brought the desktop's OCR, Info, References and
figures over once. A document the desktop processes after that would be processed
here again: RunPod paid twice, the shared figure server asked twice. So the
desktop's sync offers what it has, and the server takes a stage's result only where
it has none of its own and isn't making one:

- a stage is open when its run is missing, pending, failed or gave up: not done,
  and not submitted (an OCR or figure job is out, and its answer is on the way);
- a partial desktop parse of the references doesn't replace rows the server has —
  `wanted` says so up front ('refs:finished'), so such a parse isn't even sent;
- figures point into the OCR's layout (blocks, boxes), so they are taken only on
  top of the desktop's own OCR: sent now, or brought by the import or a sync before;
- what comes in is stored as the import stores it (`origin` 'import': made on a
  desktop), and the stage run's `source` says 'desktop' (it came with a sync).

`wanted` answers which stages the server would take for each document, `apply`
takes one document's results and checks each stage again, in the order the stages
read each other: OCR first. All of one document in one transaction: saving the OCR
queues the server's own Info, References and Figures, and a worker that saw the OCR
done before the rest arrived would start on them (0.24.1 lost one document's figures
to the figure server that way; References take seconds to resolve). Only documents
with a file in one of the user's own sources are offered or taken.
"""
import json
import logging

from django.db import DatabaseError, transaction
from django.utils import timezone

from papermeister import ocr_text
from papermeister.desktop_rows import (
    ENTRY_COLUMNS,
    FIGURE_COLUMNS,
    INFO_COLUMNS,
    PANEL_COLUMNS,
    REF_COLUMNS,
    names,
)
from pipeline import info_stage, ocr_stage
from pipeline.models import StageRun

from . import refs
from .display import refresh_display
from .importer import child_fields, desktop_time, figure_fields
from .locks import lock_document
from .models import Document, Figure, FigureEntry, FigurePanel, InfoExtraction, Reference, Stage
from .queries import MINE, visible_documents

log = logging.getLogger(__name__)

STAGES = (StageRun.OCR, StageRun.INFO, StageRun.REFS, StageRun.FIGS)
#: A stage whose run is in one of these takes a desktop's result (None: no run yet).
OPEN = (None, StageRun.PENDING, StageRun.FAILED, StageRun.GAVE_UP)
#: StageRun.source of a result made on a desktop: the import's, or a sync's.
FROM_DESKTOP = ('import', 'desktop')
SOURCE = 'desktop'
#: In `wanted`: References are open, but there are rows here, so only a finished parse is taken.
#: (A 0.24.0 client knows only 'refs' and sends nothing for it: no harm.)
REFS_FINISHED = 'refs:finished'
WANTED_MAX = 5000


class ResultsError(ValueError):
    pass


def wanted(user, hashes: list[str]) -> dict[str, list[str]]:
    """sha256 → the stages this server would take a desktop's result for (open ones only)."""
    docs = dict(visible_documents(user, MINE).filter(sha256__in=hashes).values_list('pk', 'sha256'))
    runs = {(d, s): (state, source) for d, s, state, source in StageRun.objects.filter(
        document_id__in=list(docs)).values_list('document_id', 'stage', 'state', 'source')}
    with_figures = set(Figure.objects.filter(document_id__in=list(docs))
                       .values_list('document_id', flat=True).distinct())
    with_refs = set(Reference.objects.filter(citing_id__in=list(docs)).values_list('citing_id', flat=True).distinct())
    out = {}
    for pk, sha in docs.items():
        state = {s: runs.get((pk, s), (None, ''))[0] for s in STAGES}
        stages = [s for s in (StageRun.OCR, StageRun.INFO) if state[s] in OPEN]
        if state[StageRun.REFS] in OPEN:
            stages.append(REFS_FINISHED if pk in with_refs else StageRun.REFS)
        ocr_state, ocr_source = runs.get((pk, StageRun.OCR), (None, ''))
        desktop_ocr = StageRun.OCR in stages or (ocr_state == StageRun.DONE and ocr_source in FROM_DESKTOP)
        if state[StageRun.FIGS] in OPEN and pk not in with_figures and desktop_ocr:
            stages.append(StageRun.FIGS)
        if stages:
            out[sha] = stages
    return out


# ── one document ────────────────────────────────────────────────────────────

def _rows(value, columns, what: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise ResultsError(f'{what}: a list of rows')
    keep = set(columns)
    return [{k: r.get(k) for k in keep} for r in value]


def clean(payload) -> dict:
    """The parts of a results body, checked for shape; unknown keys are an error."""
    if not isinstance(payload, dict):
        raise ResultsError('the body is an object of stage results')
    extra = set(payload) - set(STAGES)
    if extra:
        raise ResultsError(f'unknown stages: {", ".join(sorted(extra))}')
    out: dict = {}
    if payload.get(StageRun.OCR) is not None:
        if not isinstance(payload[StageRun.OCR], dict):
            raise ResultsError('ocr: the OCR JSON, an object')
        out[StageRun.OCR] = payload[StageRun.OCR]
    if payload.get(StageRun.INFO):
        out[StageRun.INFO] = _rows(payload[StageRun.INFO], INFO_COLUMNS, 'info')
    if payload.get(StageRun.REFS):
        r = payload[StageRun.REFS]
        if not isinstance(r, dict) or not isinstance(r.get('attempts', 0), int):
            raise ResultsError('refs: {"checked", "attempts", "rows"}')
        out[StageRun.REFS] = {'checked': bool(r.get('checked')), 'attempts': r.get('attempts') or 0,
                              'rows': _rows(r.get('rows') or [], REF_COLUMNS, 'refs.rows')}
    if payload.get(StageRun.FIGS):
        f = payload[StageRun.FIGS]
        if not isinstance(f, dict):
            raise ResultsError('figs: {"figures", "entries", "panels"}')
        figures = _rows(f.get('figures') or [], ('id', 'continuation_of_id', *FIGURE_COLUMNS), 'figs.figures')
        if not all(isinstance(r['id'], int) for r in figures):
            raise ResultsError('figs.figures: each with its desktop id')
        out[StageRun.FIGS] = {'figures': figures,
                              'entries': _rows(f.get('entries') or [], names(ENTRY_COLUMNS), 'figs.entries'),
                              'panels': _rows(f.get('panels') or [], names(PANEL_COLUMNS), 'figs.panels')}
    return out


def apply(doc: Document, payload) -> dict:
    """Take what is still open of one document's results: {stage: outcome}, where the
    outcome is 'saved', 'kept' (the server has its own, or is making it) or
    'rejected: …'."""
    parts = clean(payload)
    out = {}
    with transaction.atomic():
        lock_document(doc.pk)
        for stage, take in ((StageRun.OCR, _ocr), (StageRun.INFO, _info), (StageRun.REFS, _refs),
                            (StageRun.FIGS, _figs)):
            if stage in parts:
                out[stage] = take(doc, parts[stage])
    return out


def _run(doc: Document, stage: str) -> tuple[str | None, str]:
    row = StageRun.objects.filter(document=doc, stage=stage).values_list('state', 'source').first()
    return row if row is not None else (None, '')


def _ocr(doc: Document, raw: dict) -> str:
    if _run(doc, StageRun.OCR)[0] not in OPEN:
        return 'kept'
    # Judge it before writing anything: a rejected JSON must not replace one already here.
    if not any(ocr_text.split_into_passages(text) for _, text in ocr_text.pages_from_raw(raw)):
        return 'rejected: no text'
    ocr_stage.write_json(doc, raw)      # before the passages: the stages they queue read it
    ocr_stage.save_passages(doc, raw, source=SOURCE)
    return 'saved'


def _info(doc: Document, rows: list[dict]) -> str:
    if _run(doc, StageRun.INFO)[0] not in OPEN:
        return 'kept'
    have = set(doc.info_extractions.filter(origin=InfoExtraction.IMPORT).values_list('source', 'extracted_at'))
    saved = 0
    for r in rows:
        at = desktop_time(r['extracted_at']) if r['extracted_at'] else timezone.now()
        source = str(r['source'] or 'desktop')[:32]
        if (source, at) in have:
            continue
        try:
            authors = json.loads(r['authors_json'] or '[]')
        except (TypeError, ValueError):
            authors = []
        info_stage.save_extraction(doc, {**r, 'authors': authors if isinstance(authors, list) else []},
                                   source=source, model_version=str(r['model_version'] or '')[:64],
                                   origin=InfoExtraction.IMPORT, extracted_at=at, refresh=False,
                                   run_source=SOURCE)
        saved += 1
    if not saved:
        return 'kept'
    refresh_display(doc)
    return 'saved'


def _refs(doc: Document, part: dict) -> str:
    if _run(doc, StageRun.REFS)[0] not in OPEN:
        return 'kept'
    rows, checked, attempts = part['rows'], part['checked'], part['attempts']
    if not checked and (not rows or Reference.objects.filter(citing=doc).exists()):
        return 'kept'
    entries = []
    for r in rows:
        try:
            authors = json.loads(r['authors_json'] or '[]')
        except (TypeError, ValueError):
            authors = []
        entries.append({'raw': r['raw_text'], 'authors': authors, 'year': r['year'], 'title': r['title'],
                        'container': r['container'], 'volume': r['volume'], 'issue': r['issue'],
                        'pages': r['pages'], 'doi': r['doi'], 'type': r['ref_type'],
                        'parse_confidence': r['parse_confidence']})
    first = rows[0] if rows else {}
    refs.save(doc, entries, source=str(first.get('source') or SOURCE)[:32],
              model_version=str(first.get('model_version') or '')[:64], origin=Reference.IMPORT)
    # The import's reading of the desktop's state (importer.refs_from_db).
    if checked:
        defaults, doc_state = {'state': StageRun.DONE, 'attempts': 0, 'error': ''}, Stage.DONE
    elif attempts >= StageRun.MAX_ATTEMPTS:
        defaults = {'state': StageRun.GAVE_UP, 'attempts': attempts, 'error': 'partial on the desktop'}
        doc_state = Stage.DONE
    else:
        defaults = {'state': StageRun.PENDING, 'attempts': attempts, 'error': 'partial on the desktop'}
        doc_state = Stage.PENDING
    StageRun.objects.update_or_create(document=doc, stage=StageRun.REFS,
                                      defaults={**defaults, 'source': SOURCE, 'next_check_at': None})
    Document.objects.filter(pk=doc.pk).update(refs_state=doc_state)
    return 'saved'


def _figs(doc: Document, part: dict) -> str:
    if _run(doc, StageRun.FIGS)[0] not in OPEN or doc.figures.exists():
        return 'kept'
    ocr_state, ocr_source = _run(doc, StageRun.OCR)
    if ocr_state != StageRun.DONE or ocr_source not in FROM_DESKTOP:
        return 'kept'                   # its boxes point into an OCR this server doesn't have
    if not part['figures']:
        return 'kept'
    try:
        with transaction.atomic():
            objs = [Figure(document=doc, origin=Figure.IMPORT,
                           **figure_fields({k: r[k] for k in FIGURE_COLUMNS})) for r in part['figures']]
            Figure.objects.bulk_create(objs, batch_size=1000)
            new_id = {r['id']: obj.pk for r, obj in zip(part['figures'], objs, strict=True)}
            links = [Figure(pk=new_id[r['id']], continuation_of_id=new_id[r['continuation_of_id']])
                     for r in part['figures'] if r['continuation_of_id'] in new_id]
            Figure.objects.bulk_update(links, ['continuation_of'])
            for key, model in (('entries', FigureEntry), ('panels', FigurePanel)):
                model.objects.bulk_create(
                    [model(figure_id=new_id[r['figure_id']],
                           **child_fields({k: v for k, v in r.items() if k != 'figure_id'}))
                     for r in part[key] if r['figure_id'] in new_id], batch_size=1000)
            StageRun.objects.update_or_create(
                document=doc, stage=StageRun.FIGS,
                defaults={'state': StageRun.DONE, 'source': SOURCE, 'attempts': 0, 'error': '',
                          'external_id': '', 'next_check_at': None})
            Document.objects.filter(pk=doc.pk).update(figs_state=Stage.DONE)
    except (TypeError, ValueError, KeyError, DatabaseError) as exc:
        log.warning('figures from a desktop for doc %s rejected: %s', doc.pk, exc)
        return f'rejected: {exc}'[:300]
    return 'saved'
