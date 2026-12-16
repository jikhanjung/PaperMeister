"""Full-text search over passages and the display bibliography — the desktop's
`papermeister.search` in Django (devlog 20261207_P01, "검색").

Same shape: passage_fts (body) and document_fts (title, authors) queried with bm25,
a distinct-document `limit`, up to five snippets a document, and the title tier
of papermeister.search_rank. The result is restricted to what the user may see:
every listed document (`all`), their own (`mine`), or one of their collections
with the collections under it.
"""
from django.db import connection

from papermeister.search_rank import fts_attempts, query_terms, title_tier

from .models import Collection, CollectionDocument, Document, ItemFile, Source
from .queries import ALL, hidden_collection_ids, visible_documents

SNIPPETS_PER_DOCUMENT = 5


def subtree_ids(collection: Collection) -> set[int]:
    """This collection and every live one under it."""
    ids, frontier = {collection.pk}, [collection.pk]
    while frontier:
        frontier = list(Collection.objects.filter(parent_id__in=frontier, removed_at__isnull=True)
                        .values_list('pk', flat=True))
        ids.update(frontier)
    return ids


def shown_subtree(user, collection: Collection) -> set[int]:
    """The collection and those under it, less any its owner keeps private from `user`."""
    ids = subtree_ids(collection)
    if collection.source.user_id != user.id:
        ids -= hidden_collection_ids([collection.source.user_id])
    return ids


def collection_documents(collection: Collection, ids: set[int] | None = None) -> set[int]:
    """Documents of the live items in this collection and every one under it (or in `ids`)
    — and, in a server collection, the documents put there (CollectionDocument). Callers
    intersect with what the reader may see."""
    ids = subtree_ids(collection) if ids is None else ids
    if collection.source.kind == Source.SERVER:
        return set(CollectionDocument.objects.filter(collection_id__in=ids).values_list('document_id', flat=True))
    return set(ItemFile.objects.filter(item__collections__in=ids, item__trashed=False,
                                       item__removed_at__isnull=True, document__isnull=False)
               .values_list('document_id', flat=True))


def _fetch(sql: str, params: list) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _body(q: str, max_passages: int) -> list[tuple]:
    """(document, page, passage id, rank) of every matching page, best first — without reading
    a page's text: the index named here has all three columns (the planner would go to the
    rows, where document_id lies behind the text). A common word matches 40,000 pages, and
    reading them took 8 s from a cold disk; excerpts are made afterwards, for what is shown."""
    return _fetch(
        'SELECT p.document_id, p.page, p.id, bm25(passage_fts) AS rank '
        'FROM passage_fts JOIN library_passage p INDEXED BY passage_id_doc_page_idx ON p.id = passage_fts.rowid '
        'WHERE passage_fts MATCH %s ORDER BY rank LIMIT %s', [q, max_passages])


def _snippets(q: str, passage_ids: list[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for start in range(0, len(passage_ids), 500):       # SQLite's limit on parameters
        part = passage_ids[start:start + 500]
        marks = ', '.join(['%s'] * len(part))
        out.update(_fetch("SELECT rowid, snippet(passage_fts, 0, '**', '**', '...', 32) FROM passage_fts "
                          f'WHERE passage_fts MATCH %s AND rowid IN ({marks})', [q, *part]))
    return out


def _meta(q: str, n: int) -> list[tuple]:
    return _fetch('SELECT rowid, bm25(document_fts) AS rank FROM document_fts '
                  'WHERE document_fts MATCH %s ORDER BY rank LIMIT %s', [q, n])


def search(user, query: str, *, scope: str = 'all', collection: Collection | None = None,
           limit: int = 50, max_passages: int = 200_000) -> list[dict]:
    """[{'document': Document, 'rank': float, 'matches': [{'page', 'snippet'}]}], best first."""
    query = (query or '').strip()
    if not query:
        return []
    if collection is None:
        allowed = set(visible_documents(user, scope).values_list('pk', flat=True))
    elif collection.source.user_id == user.id:
        allowed = collection_documents(collection)
    else:     # a group member's: not what they keep private, and only what I may see
        allowed = collection_documents(collection, shown_subtree(user, collection)) & set(visible_documents(user, ALL).values_list('pk', flat=True))
    if not allowed:
        return []
    for attempt in fts_attempts(query):
        try:
            rows, meta = _body(attempt, max_passages), _meta(attempt, max_passages)
            break
        except Exception:  # noqa: BLE001, S112 — FTS5 syntax error: the next reading of it
            continue
    else:
        return []

    found: dict[int, dict] = {}
    for doc_id, page, passage_id, rank in rows:
        if doc_id not in allowed:
            continue
        entry = found.get(doc_id)
        if entry is None:
            if len(found) >= limit:
                continue
            entry = found[doc_id] = {'rank': rank, 'matches': []}
        if len(entry['matches']) < SNIPPETS_PER_DOCUMENT:
            entry['matches'].append({'page': page, 'passage': passage_id})
    snippets = _snippets(attempt, [m['passage'] for e in found.values() for m in e['matches']])
    for entry in found.values():
        entry['matches'] = [{'page': m['page'], 'snippet': snippets[m['passage']]} for m in entry['matches']
                            if m['passage'] in snippets]     # rewritten between the two queries: gone
    # Title/author-only matches (no body hit): no snippet; the title tier places them.
    for doc_id, rank in meta:
        if len(found) >= limit:
            break
        if doc_id in allowed and doc_id not in found:
            found[doc_id] = {'rank': rank, 'matches': []}

    docs = Document.objects.in_bulk(list(found))
    terms = query_terms(query)
    results = [dict(entry, document=docs[doc_id]) for doc_id, entry in found.items() if doc_id in docs]
    return sorted(results, key=lambda r: (title_tier(r['document'].title, terms), r['rank']))
