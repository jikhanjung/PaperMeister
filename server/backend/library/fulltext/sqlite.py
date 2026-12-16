"""SQLite: the FTS5 tables of migrations 0003 and 0007. A reading is the query as FTS5 takes it."""
from django.db import DatabaseError, connection

from papermeister.search_rank import fts_attempts


def _fetch(sql: str, params: list) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def read(query: str) -> str | None:
    for attempt in fts_attempts(query):
        try:
            _fetch('SELECT rowid FROM passage_fts WHERE passage_fts MATCH %s LIMIT 1', [attempt])
            return attempt
        except DatabaseError as exc:     # FTS5 syntax: the next reading of it
            if 'locked' in str(exc):
                raise
    return None


def passages(q: str, n: int) -> list[tuple]:
    """Without reading a page's text: the index named here has all three columns (the planner
    would go to the rows, where document_id lies behind the text). A common word matches
    40,000 pages, and reading them took 8 s from a cold disk."""
    return _fetch(
        'SELECT p.document_id, p.page, p.id, bm25(passage_fts) AS rank '
        'FROM passage_fts JOIN library_passage p INDEXED BY passage_id_doc_page_idx ON p.id = passage_fts.rowid '
        'WHERE passage_fts MATCH %s ORDER BY rank LIMIT %s', [q, n])


def documents(q: str, n: int) -> list[tuple]:
    return _fetch('SELECT rowid, bm25(document_fts) AS rank FROM document_fts '
                  'WHERE document_fts MATCH %s ORDER BY rank LIMIT %s', [q, n])


def figures(q: str, n: int) -> list[tuple]:
    return _fetch('SELECT rowid, bm25(figure_fts) AS rank FROM figure_fts '
                  'WHERE figure_fts MATCH %s ORDER BY rank LIMIT %s', [q, n])


def entries(q: str, n: int) -> list[tuple]:
    return _fetch('SELECT e.figure_id, e.id, bm25(figure_entry_fts) AS rank FROM figure_entry_fts '
                  'JOIN library_figureentry e ON e.id = figure_entry_fts.rowid '
                  'WHERE figure_entry_fts MATCH %s ORDER BY rank LIMIT %s', [q, n])


def snippets(q: str, passage_ids: list[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for start in range(0, len(passage_ids), 500):       # SQLite's limit on parameters
        part = passage_ids[start:start + 500]
        marks = ', '.join(['%s'] * len(part))
        out.update(_fetch("SELECT rowid, snippet(passage_fts, 0, '**', '**', '...', 32) FROM passage_fts "
                          f'WHERE passage_fts MATCH %s AND rowid IN ({marks})', [q, *part]))
    return out
