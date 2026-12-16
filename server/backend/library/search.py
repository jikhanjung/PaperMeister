"""Full-text search over passages and the display bibliography — the desktop's
`papermeister.search` in Django (devlog 20261207_P01, "검색").

Same shape: the body and the title and authors, each ranked by bm25
(library.fulltext), a distinct-document `limit`, up to five snippets a document, and the title tier
of papermeister.search_rank. The result is restricted to what the user may see:
every listed document (`all`), their own (`mine`), or one of their collections
with the collections under it.
"""
from papermeister.search_rank import query_terms, title_tier

from . import fulltext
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


def search(user, query: str, *, scope: str = 'all', collection: Collection | None = None,
           limit: int = 50, max_passages: int = 200_000, snippets: bool = True) -> list[dict]:
    """[{'document': Document, 'rank': float, 'matches': [{'page', 'snippet'}]}], best first.

    Without `snippets` the matches name their passage instead; give what is shown to
    `with_snippets`. An excerpt means reading the page it comes from, and a screen shows 50
    documents of up to 1,000."""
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
    reading = fulltext.read(query)
    if reading is None:
        return []
    rows, meta = fulltext.passages(reading, max_passages), fulltext.documents(reading, max_passages)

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
    # Title/author-only matches (no body hit): no snippet; the title tier places them.
    for doc_id, rank in meta:
        if len(found) >= limit:
            break
        if doc_id in allowed and doc_id not in found:
            found[doc_id] = {'rank': rank, 'matches': []}

    docs = Document.objects.in_bulk(list(found))
    terms = query_terms(query)
    results = [dict(entry, document=docs[doc_id]) for doc_id, entry in found.items() if doc_id in docs]
    results.sort(key=lambda r: (title_tier(r['document'].title, terms), r['rank']))
    return with_snippets(query, results) if snippets else results


def with_snippets(query: str, results: list[dict]) -> list[dict]:
    """Results of `search(…, snippets=False)`, with an excerpt for each match."""
    reading = fulltext.read((query or '').strip())
    if reading is None:
        return results
    made = fulltext.snippets(reading, [m['passage'] for r in results for m in r['matches']])
    return [dict(r, matches=[{'page': m['page'], 'snippet': made[m['passage']]} for m in r['matches']
                             if m['passage'] in made])       # rewritten since the search: gone
            for r in results]
