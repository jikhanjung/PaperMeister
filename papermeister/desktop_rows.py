"""The desktop's processing results as plain rows: what the server's library import
(server/backend/library/importer.py) and the desktop's server sync
(desktop/services/server_results.py) read out of a desktop database, in one shape
(devlog 139).

Plain sqlite3 on purpose — the server reads a copy of the database without peewee,
the desktop passes its own connection. Values stay as the database holds them
(times as the desktop's naive local strings, booleans as 0/1): the server converts.
"""
from __future__ import annotations

import sqlite3

INFO_COLUMNS = ('file_hash', 'title', 'authors_json', 'year', 'journal', 'volume', 'issue', 'pages', 'doi',
                'abstract', 'doc_type', 'language', 'confidence', 'needs_visual_review', 'notes', 'source',
                'model_version', 'extracted_at')
REF_COLUMNS = ('order_index', 'raw_text', 'authors_json', 'year', 'title', 'container', 'volume', 'issue',
               'pages', 'doi', 'ref_type', 'parse_confidence', 'source', 'model_version')
FIGURE_COLUMNS = (
    'file_hash', 'page', 'bbox_page_1000', 'blocks_json', 'assembly', 'plate', 'plate_inferred', 'page_kind',
    'name', 'kind', 'caption_hint', 'label_hints_json', 'uncertain_reasons_json', 'bbox_source', 'assembled_at',
    'detect_key', 'detect_attempts', 'detected_at', 'detect_caption_json',
    'caption', 'caption_source', 'caption_page', 'caption_pages_json', 'link_key', 'link_result_digest',
    'link_model', 'link_prompt_version', 'link_attempts', 'linked_at',
    'panel_key', 'panel_entries_digest', 'panel_result_digest', 'panel_model', 'panel_prompt_version',
    'is_compound', 'panel_notes_json', 'panel_attempts', 'paneled_at',
    'user_confirmed', 'bbox_locked', 'caption_locked', 'panels_locked', 'dismissed', 'dismissed_by')
FIGURE_TIMES = ('assembled_at', 'detected_at', 'linked_at', 'paneled_at')
FIGURE_BOOLS = ('plate_inferred', 'user_confirmed', 'bbox_locked', 'caption_locked', 'panels_locked', 'dismissed')
ENTRY_COLUMNS = ('figure_id', '"order"', 'label', 'printed_label', 'label_status', 'specimen_number', 'description')
PANEL_COLUMNS = ('figure_id', '"order"', 'label', 'bbox_figure_1000', 'entry_orders_json', 'confidence', 'annotation')

_PDF = "lower(path) LIKE '%.pdf'"


def names(columns: tuple[str, ...]) -> list[str]:
    """Column names as dict keys ("order" is quoted in SQL only)."""
    return [c.strip('"') for c in columns]


def result_hashes(db: sqlite3.Connection) -> list[str]:
    """The PDFs the desktop has results for: OCR done (not in the trash), or Info read
    off the pages without it (the vision pass)."""
    return [h for (h,) in db.execute(
        f"SELECT hash FROM paperfile WHERE status = 'processed' AND trashed_at IS NULL AND {_PDF} "
        "AND hash IS NOT NULL AND hash != '' "
        "UNION SELECT file_hash FROM paperbiblio WHERE file_hash IS NOT NULL AND file_hash != '' ORDER BY 1")]


def info_rows(db: sqlite3.Connection, file_hash: str) -> list[dict]:
    cur = db.execute(f'SELECT {", ".join(INFO_COLUMNS)} FROM paperbiblio WHERE file_hash = ? ORDER BY id',
                     (file_hash,))
    return [dict(zip(INFO_COLUMNS, row, strict=True)) for row in cur]


def figure_files(db: sqlite3.Connection, file_hash: str | None = None) -> dict[str, int]:
    """PDF hash → the desktop file whose figures go to the server. The same PDF under two
    Zotero parents has a set of rows per file (captions copied across); the one with the
    most captions is taken, then the most rows, then the first."""
    where, args = ('WHERE pf.hash = ? ', (file_hash,)) if file_hash else ('', ())
    best: dict[str, tuple] = {}
    for h, pf, linked, n in db.execute(
            "SELECT pf.hash, f.paper_file_id, SUM(f.link_key != ''), COUNT(*) FROM figure f "
            f'JOIN paperfile pf ON pf.id = f.paper_file_id {where}GROUP BY f.paper_file_id', args):
        rank = (linked, n, -pf)
        if h not in best or rank > best[h][0]:
            best[h] = (rank, pf)
    return {h: pf for h, (_, pf) in best.items()}


def figures_of(db: sqlite3.Connection, file_hash: str) -> dict | None:
    """{'figures', 'entries', 'panels'} of one PDF, as `figure_files` picks the file; None
    when the desktop has none. Figures carry their desktop `id` and `continuation_of_id`
    (the other rows point at them by those)."""
    pf = figure_files(db, file_hash).get(file_hash)
    if pf is None:
        return None
    cols = ('id', 'continuation_of_id', *FIGURE_COLUMNS)
    figures = [dict(zip(cols, row, strict=True)) for row in
               db.execute(f'SELECT {", ".join(cols)} FROM figure WHERE paper_file_id = ? ORDER BY id', (pf,))]
    out = {'figures': figures}
    for key, table, columns in (('entries', 'figureentry', ENTRY_COLUMNS), ('panels', 'figurepanel', PANEL_COLUMNS)):
        out[key] = [dict(zip(names(columns), row, strict=True)) for row in db.execute(
            f'SELECT {", ".join("t." + c for c in columns)} FROM {table} t JOIN figure f ON f.id = t.figure_id '
            'WHERE f.paper_file_id = ? ORDER BY t.figure_id, t."order"', (pf,))]
    return out


def refs_of(db: sqlite3.Connection, file_hash: str) -> dict | None:
    """{'checked', 'attempts', 'rows'} of the paper this PDF is the first PDF of — the
    import's rule: references are one paper's, so a PDF under two parents goes with the
    first paper. None when that paper has neither rows nor a finished check."""
    first: dict[int, str] = {}
    for paper_id, h in db.execute(
            f'SELECT paper_id, hash FROM paperfile WHERE {_PDF} AND paper_id IN '
            '(SELECT paper_id FROM paperfile WHERE hash = ?) ORDER BY paper_id, id', (file_hash,)):
        first.setdefault(paper_id, h)
    papers = sorted(p for p, h in first.items() if h == file_hash)
    if not papers:
        return None
    checked, attempts = db.execute('SELECT references_checked, references_attempts FROM paper WHERE id = ?',
                                   (papers[0],)).fetchone()
    rows = [dict(zip(REF_COLUMNS, row, strict=True)) for row in db.execute(
        f'SELECT {", ".join(REF_COLUMNS)} FROM reference WHERE citing_paper_id = ? ORDER BY order_index',
        (papers[0],))]
    if not checked and not rows:
        return None
    return {'checked': bool(checked), 'attempts': attempts or 0, 'rows': rows}
