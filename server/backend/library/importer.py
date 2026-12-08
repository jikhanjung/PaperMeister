"""Bring a desktop PaperMeister library into the server, as one user's (P01 "가져오기").

The source is the library copy on the NAS (scripts/mirror_library.py): a snapshot of
the desktop DB, `pdf_cache/<attachment key>/<name>` and `ocr_json/<name>.<sha8>.json`.
The DB is read from a local copy, opened immutable — never over the share.

What comes in now (S2, S3, S6, S7):
- the desktop's Zotero library as the user's Zotero source, with the same keys a
  `pmsync` Zotero sync uses (collection, item and attachment keys) and the same
  external id — so a later sync from Zotero lands on these rows instead of
  duplicating them;
- every PDF, stored as a blob, with its Document;
- every OCR JSON, kept at `<data>/ocr_json/ab/cd/<sha256>.json` — unless the
  desktop's hash of the PDF is stale (its OCR may be of other bytes: P01);
- passages from those JSONs (the OCR stage done, source 'import'); a document
  without one is queued for the OCR stage;
- the desktop's Info (PaperBiblio rows) as InfoExtractions, origin 'import' — by
  the desktop's file hash, so a stale hash's Info (of other bytes) is left for the
  server's own Info stage; a document with OCR but no Info is queued for it.

- the desktop's references (Reference rows) under the paper's PDF's Document,
  resolved again here against every document on the server; a paper the
  desktop finished is done, a PARTIAL one carries its attempts over.

- the desktop's figures (Figure, FigureEntry, FigurePanel) under the Document of
  the PDF they were cut from, field for field — the keys on them say which stages
  are done, so the server's Figures stage has nothing left to ask of them; a
  document with OCR but no desktop figures is queued for the stage (S8).

Re-runnable: a PDF whose Document is already there is not read again, an OCR JSON
already in place is not copied again, and the snapshot is applied as a sync is.
"""
import itertools
import json
import logging
import shutil
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Max

from pipeline import figs_stage, info_stage, ocr_stage, refs_stage
from pipeline.models import StageRun

from . import blobs, refs, snapshot
from .display import refresh_display
from .documents import document_for
from .models import Document, Figure, FigureEntry, FigurePanel, InfoExtraction, Reference, Source

log = logging.getLogger(__name__)

NOT_PDF_SUFFIXES = ('.json',)


@dataclass
class FileRow:
    item: str                   # the item's key (Zotero parent, or the attachment itself)
    key: str                    # the attachment key
    filename: str
    desktop_sha256: str         # what the desktop recorded; names the OCR JSON
    path: Path | None = None    # in pdf_cache
    sha256: str = ''            # the bytes'
    md5: str = ''
    size: int = 0


@dataclass
class Report:
    papers: int = 0
    collections: int = 0
    files: int = 0
    not_in_copy: list[str] = field(default_factory=list)
    not_pdf: list[str] = field(default_factory=list)
    hash_differs: list[str] = field(default_factory=list)   # desktop's hash ≠ the bytes'
    stored: int = 0
    stored_bytes: int = 0
    known: int = 0
    documents_created: int = 0
    ocr_copied: int = 0
    ocr_present: int = 0
    ocr_missing: int = 0
    ocr_imported: int = 0
    passages: int = 0
    ocr_queued: int = 0
    info_rows: int = 0
    info_imported: int = 0
    info_present: int = 0
    info_no_document: int = 0
    info_queued: int = 0
    refs_papers: int = 0
    refs_imported: int = 0
    refs_present: int = 0
    refs_no_document: int = 0
    refs_resolved: int = 0
    refs_queued: int = 0
    figs_documents: int = 0
    figs_present: int = 0
    figs_no_document: int = 0
    figures: int = 0
    figure_entries: int = 0
    figure_panels: int = 0
    figs_queued: int = 0
    summary: dict = field(default_factory=dict)


def open_db(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'file:{path}?mode=ro&immutable=1', uri=True)


def library_id(db: sqlite3.Connection) -> str:
    rows = db.execute("SELECT path FROM source WHERE source_type = 'zotero'").fetchall()
    if len(rows) != 1:
        raise ValueError(f'expected one Zotero source in the desktop DB, found {len(rows)}')
    return rows[0][0]


def creators(names: list[str]) -> list[dict]:
    out = []
    for name in names:
        last, sep, first = name.partition(',')
        out.append({'creatorType': 'author', 'lastName': last.strip(), 'firstName': first.strip()}
                   if sep else {'creatorType': 'author', 'name': name.strip()})
    return out


def read_library(db: sqlite3.Connection, root: Path) -> tuple[dict, list[FileRow]]:
    """The snapshot (without file hashes yet) and the PDF files it names."""
    folders = db.execute('SELECT id, name, parent_id, zotero_key FROM folder').fetchall()
    key_of = {fid: key for fid, _, _, key in folders}
    collections = [{'key': key, 'name': name, 'parent': key_of.get(parent, '') if parent else ''}
                   for _, name, parent, key in folders]

    member: dict[int, list[str]] = {}
    for paper_id, folder_id in db.execute('SELECT paper_id, folder_id FROM paperfolder'):
        if folder_id in key_of:
            member.setdefault(paper_id, []).append(key_of[folder_id])
    authors: dict[int, list[str]] = {}
    for paper_id, name in db.execute('SELECT paper_id, name FROM author ORDER BY paper_id, "order"'):
        authors.setdefault(paper_id, []).append(name)

    files: dict[int, list[FileRow]] = {}
    paper_key = dict(db.execute('SELECT id, zotero_key FROM paper'))
    for paper_id, path, sha, key in db.execute(
            'SELECT paper_id, path, hash, zotero_key FROM paperfile WHERE trashed_at IS NULL ORDER BY zotero_key'):
        name = Path(path.replace('\\', '/')).name
        if name.lower().endswith(NOT_PDF_SUFFIXES):
            continue
        files.setdefault(paper_id, []).append(
            FileRow(item=paper_key[paper_id], key=key, filename=name, desktop_sha256=(sha or '').lower(),
                    path=_locate(root / 'pdf_cache' / key, name)))

    items = []
    for pid, key, title, year, journal, doi, date, trashed in db.execute(
            'SELECT id, zotero_key, title, year, journal, doi, date, trashed_at FROM paper ORDER BY zotero_key'):
        own = files.get(pid, [])
        standalone = len(own) == 1 and own[0].key == key
        items.append({
            'key': key, 'item_type': 'attachment' if standalone else '',
            'title': title or '', 'creators': creators(authors.get(pid, [])),
            'year': str(year) if year else '', 'date': date or '', 'journal': journal or '', 'doi': doi or '',
            'collections': sorted(set(member.get(pid, []))), 'trashed': trashed is not None,
            '_files': own,
        })
    snap = {'source_version': 'import', 'collections': collections, 'items': items}
    return snap, [f for fs in files.values() for f in fs]


def _locate(folder: Path, name: str) -> Path | None:
    p = folder / name
    if p.is_file():
        return p
    if folder.is_dir():
        found = [c for c in folder.iterdir() if c.is_file()]
        if len(found) == 1:          # the name was changed on one side only
            return found[0]
    return None


def store_files(rows: list[FileRow], user, report: Report, *, workers: int = 4,
                tell: Callable[[str], None] = print) -> None:
    """Every PDF in as a blob and a Document. Already-known ones are not read again."""
    todo = []
    for f in rows:
        if f.path is None:
            report.not_in_copy.append(f'{f.item}/{f.key} {f.filename}')
            continue
        doc = Document.objects.filter(sha256=f.desktop_sha256).first() if f.desktop_sha256 else None
        if doc is not None and blobs.blob_path(doc.sha256).exists():
            f.sha256, f.md5, f.size = doc.sha256, doc.md5, doc.size
            report.known += 1
            continue
        todo.append(f)
    tell(f'PDFs: {len(rows)}, already here {report.known}, to read {len(todo)}, '
         f'not in the copy {len(report.not_in_copy)}')

    def read(f: FileRow):
        with open(f.path, 'rb') as fh:
            return blobs.store(fh, limit=1 << 40)

    started, done_bytes = time.monotonic(), 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # map keeps order and runs ahead by `workers`; the DB work stays on this thread.
        for n, (f, result) in enumerate(zip(todo, pool.map(_catching(read), todo), strict=True), start=1):
            if isinstance(result, blobs.BlobError):
                report.not_pdf.append(f'{f.item}/{f.key} {f.filename}: {result.code}')
            elif isinstance(result, Exception):
                report.not_in_copy.append(f'{f.item}/{f.key} {f.filename}: {result}')
            else:
                doc, created = document_for(result, user, priority=StageRun.IMPORT)
                f.sha256, f.md5, f.size = doc.sha256, doc.md5, doc.size
                report.documents_created += created
                report.stored += 1
                report.stored_bytes += result.size
                done_bytes += result.size
                if f.desktop_sha256 and f.desktop_sha256 != doc.sha256:
                    report.hash_differs.append(f'{f.item}/{f.key} {f.filename}')
            if n % 200 == 0 or n == len(todo):
                secs = time.monotonic() - started
                tell(f'  {n}/{len(todo)} read, {done_bytes / 1e9:.1f} GB, {done_bytes / 1e6 / max(secs, 1e-6):.0f} MB/s')


def _catching(fn):
    def run(arg):
        try:
            return fn(arg)
        except Exception as exc:  # noqa: BLE001 — reported per file; one bad file must not stop the import
            return exc
    return run


def copy_ocr(rows: list[FileRow], root: Path, report: Report) -> None:
    """Each PDF's OCR JSON, found by the desktop hash's first 8 characters (the name
    the desktop gave it), kept under the bytes' sha256."""
    by_sha8: dict[str, Path] = {}
    folder = root / 'ocr_json'
    if folder.is_dir():
        for p in folder.iterdir():
            parts = p.name.rsplit('.', 2)
            if len(parts) == 3 and parts[2] == 'json' and len(parts[1]) == 8:
                by_sha8.setdefault(parts[1], p)
    seen = set()
    for f in rows:
        if not f.sha256 or f.sha256 in seen:
            continue
        seen.add(f.sha256)
        target = blobs.ocr_json_path(f.sha256)
        if target.exists():
            report.ocr_present += 1
            continue
        # A stale desktop hash: its OCR may be of other bytes — the stage runs again instead (P01).
        src = by_sha8.get(f.sha256[:8]) if f.desktop_sha256 == f.sha256 else None
        if src is None:
            report.ocr_missing += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix('.part')
        shutil.copyfile(src, tmp)
        tmp.replace(target)
        report.ocr_copied += 1


def _done(stage: str):
    """Documents whose `stage` is done. A subquery, not exclude(stage_runs__stage=…,
    stage_runs__state=…): across a multi-valued relation those two conditions may
    match different rows (another stage done) and wrongly exclude the document."""
    return StageRun.objects.filter(stage=stage, state=StageRun.DONE).values('document_id')


def ocr_from_json(report: 'Report', tell: Callable[[str], None] = print) -> None:
    """Every document without finished OCR: passages from its OCR JSON if the server
    has one, otherwise queued for the OCR stage (at import priority)."""
    # The ids first, not an open cursor: a read snapshot held across the writes below
    # can't be upgraded once another process (the worker's heartbeat) has written —
    # SQLite then fails at once with "database is locked" instead of waiting.
    ids = list(Document.objects.exclude(pk__in=_done(StageRun.OCR)).order_by('pk').values_list('pk', flat=True))
    total = len(ids)
    tell(f'passages: {total} documents without finished OCR')
    for n, pk in enumerate(ids, start=1):
        doc = Document.objects.get(pk=pk)
        try:
            raw = ocr_stage.load_json(doc)
        except (OSError, ValueError) as exc:
            raw = None
            tell(f'  unreadable OCR JSON for {doc.sha256[:12]}: {exc}')
        if raw is None:
            ocr_stage.enqueue(doc, StageRun.IMPORT)
            report.ocr_queued += 1
        else:
            try:
                report.passages += ocr_stage.save_passages(doc, raw, source='import')
                report.ocr_imported += 1
            except ocr_stage.OCRRejected:
                ocr_stage.enqueue(doc, StageRun.IMPORT)
                report.ocr_queued += 1
        if n % 500 == 0 or n == total:
            tell(f'  {n}/{total}: imported {report.ocr_imported} ({report.passages} passages), '
                 f'queued for OCR {report.ocr_queued}')


def finish_snapshot(snap: dict) -> dict:
    """The snapshot with each item's stored files (hash, size) in place of `_files`."""
    items = []
    for it in snap['items']:
        it = dict(it)
        it['files'] = [{'key': f.key, 'filename': f.filename, 'sha256': f.sha256, 'md5': f.md5, 'size': f.size}
                       for f in it.pop('_files') if f.sha256]
        items.append(it)
    return dict(snap, items=items)


def run(db_path: Path, root: Path, user, *, execute: bool, workers: int = 4,
        tell: Callable[[str], None] = print) -> Report:
    report = Report()
    with open_db(db_path) as db:
        lib = library_id(db)
        snap, rows = read_library(db, root)
    report.papers, report.collections, report.files = len(snap['items']), len(snap['collections']), len(rows)
    tell(f'desktop library {lib}: {report.papers} items, {report.collections} collections, {report.files} PDFs')
    if not execute:
        report.not_in_copy = [f'{f.item}/{f.key} {f.filename}' for f in rows if f.path is None]
        report.known = sum(1 for f in rows if f.desktop_sha256 and Document.objects.filter(sha256=f.desktop_sha256).exists())
        return report

    store_files(rows, user, report, workers=workers, tell=tell)
    tell('OCR JSON …')
    copy_ocr(rows, root, report)
    source, _ = Source.objects.get_or_create(
        user=user, kind=Source.ZOTERO, external_id=f'zotero:users/{lib}',
        defaults={'name': f'Zotero ({lib})'})
    tell(f'applying the snapshot to source {source.pk} …')
    result = snapshot.apply(source, finish_snapshot(snap))
    report.summary = {k: result[k] for k in ('collections', 'items', 'files')}
    ocr_from_json(report, tell)
    with open_db(db_path) as db:
        info_from_db(db, report, tell)
        refs_from_db(db, report, tell)
        figures_from_db(db, report, tell)
    return report


INFO_COLUMNS = ('file_hash', 'title', 'authors_json', 'year', 'journal', 'volume', 'issue', 'pages', 'doi',
                'abstract', 'doc_type', 'language', 'confidence', 'needs_visual_review', 'notes', 'source',
                'model_version', 'extracted_at')
#: The desktop writes local (KST) naive times.
DESKTOP_TZ = ZoneInfo('Asia/Seoul')


def _desktop_time(value: str) -> datetime:
    dt = datetime.fromisoformat(str(value))
    return dt if dt.tzinfo else dt.replace(tzinfo=DESKTOP_TZ)


def info_from_db(db: sqlite3.Connection, report: Report, tell: Callable[[str], None] = print) -> None:
    """PaperBiblio → InfoExtraction (origin import), then the Info stage for the rest."""
    rows = db.execute(f'SELECT {", ".join(INFO_COLUMNS)} FROM paperbiblio ORDER BY id').fetchall()
    report.info_rows = len(rows)
    tell(f'Info: {len(rows)} desktop extractions')
    doc_ids = dict(Document.objects.values_list('sha256', 'pk'))
    have = set(InfoExtraction.objects.filter(origin=InfoExtraction.IMPORT)
               .values_list('document_id', 'source', 'extracted_at'))
    touched = set()
    for n, row in enumerate(rows, start=1):
        r = dict(zip(INFO_COLUMNS, row, strict=True))
        pk = doc_ids.get(r['file_hash'])
        if pk is None:
            report.info_no_document += 1
            continue
        at = _desktop_time(r['extracted_at'])
        if (pk, r['source'], at) in have:
            report.info_present += 1
            continue
        try:
            authors = json.loads(r['authors_json'] or '[]')
        except ValueError:
            authors = []
        pred = {**r, 'authors': authors}
        info_stage.save_extraction(Document.objects.get(pk=pk), pred, source=r['source'],
                                   model_version=r['model_version'], origin=InfoExtraction.IMPORT,
                                   extracted_at=at, refresh=False)
        touched.add(pk)
        report.info_imported += 1
        if n % 1000 == 0:
            tell(f'  {n}/{len(rows)}')
    tell(f'display bibliography for {len(touched)} documents …')
    for n, pk in enumerate(sorted(touched), start=1):
        refresh_display(Document.objects.get(pk=pk))
        if n % 2000 == 0:
            tell(f'  {n}/{len(touched)}')
    waiting = list(Document.objects.filter(ocr_state='done').exclude(pk__in=_done(StageRun.INFO))
                   .values_list('pk', flat=True))
    for pk in waiting:
        run = info_stage.enqueue(Document.objects.get(pk=pk), StageRun.IMPORT)
        report.info_queued += run.state == StageRun.PENDING
    tell(f'Info: imported {report.info_imported}, already here {report.info_present}, '
         f'no matching document {report.info_no_document}, queued for the Info stage {report.info_queued}')


REF_COLUMNS = ('order_index', 'raw_text', 'authors_json', 'year', 'title', 'container', 'volume', 'issue',
               'pages', 'doi', 'ref_type', 'parse_confidence', 'source', 'model_version')


def _paper_documents(db: sqlite3.Connection) -> dict[int, int]:
    """Desktop paper id → the Document of its first PDF the server has. A PDF under
    two parents goes to the first paper only (its references are one paper's)."""
    doc_ids = dict(Document.objects.values_list('sha256', 'pk'))
    out: dict[int, int] = {}
    claimed: set[int] = set()
    for paper_id, h in db.execute("SELECT paper_id, hash FROM paperfile WHERE lower(path) LIKE '%.pdf' "
                                  'ORDER BY paper_id, id'):
        pk = doc_ids.get(h)
        if paper_id in out or pk is None or pk in claimed:
            continue
        out[paper_id] = pk
        claimed.add(pk)
    return out


def refs_from_db(db: sqlite3.Connection, report: Report, tell: Callable[[str], None] = print) -> None:
    """Reference rows → the server's, then the stage state per paper, then resolution."""
    paper_doc = _paper_documents(db)
    state = {pid: (bool(c), a or 0) for pid, c, a in
             db.execute('SELECT id, references_checked, references_attempts FROM paper')}
    # A document the server already parsed, or imported before, is left as it is.
    skip = set(Reference.objects.values_list('citing_id', flat=True).distinct())
    skip |= set(StageRun.objects.filter(stage=StageRun.REFS, state=StageRun.DONE)
                .values_list('document_id', flat=True))
    with_rows: set[int] = set()
    batch: list[Reference] = []
    first_new = Reference.objects.aggregate(n=Max('id'))['n'] or 0     # what this run adds comes after

    def flush():
        if batch:
            with transaction.atomic():
                Reference.objects.bulk_create(batch, batch_size=2000)
            batch.clear()

    cur = db.execute(f'SELECT citing_paper_id, {", ".join(REF_COLUMNS)} FROM reference '
                     'ORDER BY citing_paper_id, order_index')
    tell('References: reading the desktop rows …')
    for paper_id, group in itertools.groupby(cur, key=lambda r: r[0]):
        with_rows.add(paper_id)
        report.refs_papers += 1
        pk = paper_doc.get(paper_id)
        if pk is None:
            report.refs_no_document += 1
            continue
        if pk in skip:
            report.refs_present += 1
            continue
        for row in group:
            r = dict(zip(REF_COLUMNS, row[1:], strict=True))
            try:
                authors = json.loads(r['authors_json'] or '[]')
            except ValueError:
                authors = []
            batch.append(Reference(
                citing_id=pk, order_index=r['order_index'], raw_text=r['raw_text'] or '',
                authors_json=authors if isinstance(authors, list) else [],
                year=r['year'] if isinstance(r['year'], int) else None, title=r['title'] or '',
                container=r['container'] or '', volume=(r['volume'] or '')[:64], issue=(r['issue'] or '')[:64],
                pages=(r['pages'] or '')[:64], doi=(r['doi'] or '')[:255], ref_type=(r['ref_type'] or '')[:16],
                parse_confidence=(r['parse_confidence'] or '')[:8], source=r['source'],
                model_version=r['model_version'], origin=Reference.IMPORT))
            report.refs_imported += 1
        if len(batch) >= 20000:
            flush()
            tell(f'  {report.refs_imported} references')
    flush()

    tell('References: stage state …')
    for paper_id, pk in paper_doc.items():
        if pk in skip:
            continue
        checked, attempts = state.get(paper_id, (False, 0))
        has_rows = paper_id in with_rows
        if checked:
            defaults = {'state': StageRun.DONE, 'source': 'import', 'attempts': 0, 'error': ''}
            doc_state = 'done'
        elif has_rows and attempts >= StageRun.MAX_ATTEMPTS:
            defaults = {'state': StageRun.GAVE_UP, 'source': 'import', 'attempts': attempts,
                        'error': 'partial on the desktop'}
            doc_state = 'done'
        elif has_rows:
            defaults = {'state': StageRun.PENDING, 'source': 'import', 'attempts': attempts,
                        'error': 'partial on the desktop', 'priority': StageRun.IMPORT}
            doc_state = 'pending'
        else:
            continue
        StageRun.objects.update_or_create(document_id=pk, stage=StageRun.REFS, defaults=defaults)
        Document.objects.filter(pk=pk).update(refs_state=doc_state)
    has_run = StageRun.objects.filter(stage=StageRun.REFS).values('document_id')
    waiting = list(Document.objects.filter(ocr_state='done').exclude(pk__in=has_run).values_list('pk', flat=True))
    for pk in waiting:
        refs_stage.enqueue(Document.objects.get(pk=pk), StageRun.IMPORT)
        report.refs_queued += 1

    tell(f'References: resolving {report.refs_imported} against every document on the server …')
    refs.reset_cache()
    idx = refs.index()
    last = first_new
    while True:
        chunk = list(Reference.objects.filter(id__gt=last).order_by('id')[:5000])
        if not chunk:
            break
        report.refs_resolved += refs.resolve(chunk, idx)
        last = chunk[-1].id
    tell(f'References: {report.refs_papers} desktop papers, imported {report.refs_imported} references, '
         f'already here {report.refs_present}, no matching document {report.refs_no_document}; '
         f'resolved {report.refs_resolved}; queued for the References stage {report.refs_queued}')


FIGURE_COLUMNS = (
    'file_hash', 'page', 'bbox_page_1000', 'blocks_json', 'assembly', 'plate', 'plate_inferred', 'page_kind',
    'name', 'kind', 'caption_hint', 'label_hints_json', 'uncertain_reasons_json', 'bbox_source', 'assembled_at',
    'detect_key', 'detect_attempts', 'detected_at', 'detect_caption_json',
    'caption', 'caption_source', 'caption_page', 'caption_pages_json', 'link_key', 'link_result_digest',
    'link_model', 'link_prompt_version', 'link_attempts', 'linked_at',
    'panel_key', 'panel_entries_digest', 'panel_result_digest', 'panel_model', 'panel_prompt_version',
    'is_compound', 'panel_notes_json', 'panel_attempts', 'paneled_at',
    'user_confirmed', 'bbox_locked', 'caption_locked', 'panels_locked', 'dismissed', 'dismissed_by')
_FIGURE_TIMES = ('assembled_at', 'detected_at', 'linked_at', 'paneled_at')
_FIGURE_BOOLS = ('plate_inferred', 'user_confirmed', 'bbox_locked', 'caption_locked', 'panels_locked', 'dismissed')
ENTRY_COLUMNS = ('figure_id', '"order"', 'label', 'printed_label', 'label_status', 'specimen_number', 'description')
PANEL_COLUMNS = ('figure_id', '"order"', 'label', 'bbox_figure_1000', 'entry_orders_json', 'confidence', 'annotation')


def _figure_files(db: sqlite3.Connection) -> dict[str, int]:
    """PDF hash → the desktop file whose figures come over. The same PDF under two
    Zotero parents has a set of rows per file (captions copied across); the one
    with the most captions is taken, then the most rows, then the first."""
    best: dict[str, tuple] = {}
    for file_hash, pf, linked, n in db.execute(
            "SELECT pf.hash, f.paper_file_id, SUM(f.link_key != ''), COUNT(*) FROM figure f "
            'JOIN paperfile pf ON pf.id = f.paper_file_id GROUP BY f.paper_file_id'):
        rank = (linked, n, -pf)
        if file_hash not in best or rank > best[file_hash][0]:
            best[file_hash] = (rank, pf)
    return {h: pf for h, (_, pf) in best.items()}


def figures_from_db(db: sqlite3.Connection, report: Report, tell: Callable[[str], None] = print) -> None:
    """Figure / FigureEntry / FigurePanel rows → the server's, then the stage state."""
    files = _figure_files(db)
    doc_ids = dict(Document.objects.values_list('sha256', 'pk'))
    # A document the server already has figures for (its own stage, or an earlier import) is left alone.
    skip = set(Figure.objects.values_list('document_id', flat=True).distinct())
    new_id: dict[int, int] = {}            # desktop figure id → server figure id
    continuation: dict[int, int] = {}      # desktop figure id → desktop figure id it continues
    imported_docs: set[int] = set()
    cols = ', '.join(FIGURE_COLUMNS)
    tell(f'Figures: {len(files)} desktop PDFs with figures')
    for n, (file_hash, pf) in enumerate(sorted(files.items()), start=1):
        pk = doc_ids.get(file_hash)
        if pk is None:
            report.figs_no_document += 1
            continue
        if pk in skip:
            report.figs_present += 1
            continue
        rows = db.execute(f'SELECT id, continuation_of_id, {cols} FROM figure WHERE paper_file_id = ? ORDER BY id',
                          (pf,)).fetchall()
        objs = []
        for row in rows:
            r = dict(zip(FIGURE_COLUMNS, row[2:], strict=True))
            for name in _FIGURE_TIMES:
                r[name] = _desktop_time(r[name]) if r[name] else None
            for name in _FIGURE_BOOLS:
                r[name] = bool(r[name])
            r['is_compound'] = None if r['is_compound'] is None else bool(r['is_compound'])
            r = {k: ('' if v is None and k not in _FIGURE_TIMES + ('plate', 'caption_page', 'is_compound') else v)
                 for k, v in r.items()}
            objs.append(Figure(document_id=pk, origin=Figure.IMPORT, **r))
            if row[1] is not None:
                continuation[row[0]] = row[1]
        with transaction.atomic():
            Figure.objects.bulk_create(objs, batch_size=1000)
        for row, obj in zip(rows, objs, strict=True):
            new_id[row[0]] = obj.pk
        imported_docs.add(pk)
        report.figures += len(objs)
        report.figs_documents += 1
        if n % 1000 == 0:
            tell(f'  {n}/{len(files)} files, {report.figures} figures')
    links = [Figure(pk=new_id[a], continuation_of_id=new_id[b]) for a, b in continuation.items()
             if a in new_id and b in new_id]
    Figure.objects.bulk_update(links, ['continuation_of'], batch_size=1000)

    for table, model, columns, counter in (('figureentry', FigureEntry, ENTRY_COLUMNS, 'figure_entries'),
                                           ('figurepanel', FigurePanel, PANEL_COLUMNS, 'figure_panels')):
        tell(f'Figures: {table} …')
        batch: list = []
        names = [c.strip('"') for c in columns[1:]]
        for row in db.execute(f'SELECT {", ".join(columns)} FROM {table} ORDER BY figure_id, "order"'):
            fid = new_id.get(row[0])
            if fid is None:
                continue
            values = dict(zip(names, row[1:], strict=True))
            if 'annotation' in values:
                values['annotation'] = bool(values['annotation'])
            batch.append(model(figure_id=fid, **{k: ('' if v is None else v) for k, v in values.items()}))
            if len(batch) >= 20000:
                model.objects.bulk_create(batch, batch_size=2000)
                setattr(report, counter, getattr(report, counter) + len(batch))
                batch.clear()
        model.objects.bulk_create(batch, batch_size=2000)
        setattr(report, counter, getattr(report, counter) + len(batch))

    tell('Figures: stage state …')
    for pk in imported_docs:
        StageRun.objects.update_or_create(
            document_id=pk, stage=StageRun.FIGS,
            defaults={'state': StageRun.DONE, 'source': 'import', 'attempts': 0, 'error': '', 'external_id': ''})
    Document.objects.filter(pk__in=imported_docs).update(figs_state='done')
    has_run = StageRun.objects.filter(stage=StageRun.FIGS).values('document_id')
    waiting = list(Document.objects.filter(ocr_state='done').exclude(pk__in=has_run).values_list('pk', flat=True))
    for pk in waiting:
        figs_stage.enqueue(Document.objects.get(pk=pk), StageRun.IMPORT)
        report.figs_queued += 1
    tell(f'Figures: {report.figs_documents} documents, {report.figures} figures, {report.figure_entries} entries, '
         f'{report.figure_panels} panels; already here {report.figs_present}, '
         f'no matching document {report.figs_no_document}; queued for the Figures stage {report.figs_queued}')
