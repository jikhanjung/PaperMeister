"""Full-text search over passages and the display bibliography — the desktop's
`papermeister.search` in Django (devlog 20261207_P01, "검색").

Same shape: the body and the title and authors, each ranked by bm25
(library.fulltext), a distinct-document `limit`, up to five snippets a document, and the title tier
of papermeister.search_rank. The result is restricted to what the user may see:
every listed document (`all`), their own (`mine`), or one of their collections
with the collections under it.
"""
import logging

from django.conf import settings
from django.db.models import Q

from papermeister.search_rank import query_terms, title_tier

from . import embeddings, fulltext, vectors
from .chunks import page_text
from .models import (
    Collection,
    CollectionDocument,
    Document,
    ItemFile,
    Passage,
    PassageChunk,
    Source,
)
from .queries import ALL, hidden_collection_ids, visible_documents

log = logging.getLogger('pmserver.search')

SNIPPETS_PER_DOCUMENT = 5
MODES = ('text', 'semantic', 'hybrid')
RRF_K = 60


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


def semantic_ready() -> bool:
    """Meaning search can be asked for: the service is set and vectors can be kept."""
    return embeddings.configured() and vectors.ready()


def _allowed(user, scope: str, collection: Collection | None) -> set[int]:
    if collection is None:
        return set(visible_documents(user, scope).values_list('pk', flat=True))
    if collection.source.user_id == user.id:
        return collection_documents(collection)
    # a group member's: not what they keep private, and only what I may see
    return collection_documents(collection, shown_subtree(user, collection)) & set(visible_documents(user, ALL).values_list('pk', flat=True))


def _by_words(query: str, allowed: set[int], limit: int, max_passages: int) -> dict[int, dict]:
    """bm25 over the body, then title and authors: {doc: {'rank', 'matches'}}, best first."""
    reading = fulltext.read(query)
    if reading is None:
        return {}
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
    return dict(sorted(found.items(), key=lambda kv: kv[1]['rank']))


def _group(rows, allowed: set[int], limit: int) -> dict[int, dict]:
    """Nearest chunks → {doc: {'rank': distance of its nearest, 'matches'}}, nearest first."""
    found: dict[int, dict] = {}
    for chunk_id, doc_id, page, distance in rows:
        if doc_id not in allowed:
            continue
        entry = found.get(doc_id)
        if entry is None:
            if len(found) >= limit:
                continue
            entry = found[doc_id] = {'rank': distance, 'matches': []}
        if len(entry['matches']) < SNIPPETS_PER_DOCUMENT and all(m['page'] != page for m in entry['matches']):
            entry['matches'].append({'page': page, 'chunk': chunk_id})
    return found


def _candidates(limit: int) -> int:
    return max(100, min(2000, limit * 10))


def _by_meaning(query: str, allowed: set[int], limit: int) -> dict[int, dict] | None:
    """Nearest chunks to the question; None when there is no vector to be had for it."""
    if not semantic_ready():
        return None
    try:
        qvec = embeddings.embed([query], query=True, timeout=settings.PMSERVER_EMBED_QUERY_TIMEOUT)[0]
    except embeddings.EmbedError as exc:
        log.info('search by meaning unavailable, words only: %s', str(exc)[:200])
        return None
    return _group(vectors.nearest(qvec, _candidates(limit)), allowed, limit)


def _fuse(lists: list[dict[int, dict]], limit: int) -> dict[int, dict]:
    """Reciprocal rank fusion (k = RRF_K) of best-first lists; matches by words first."""
    score: dict[int, float] = {}
    merged: dict[int, dict] = {}
    for found in lists:
        for pos, (doc_id, entry) in enumerate(found.items()):
            score[doc_id] = score.get(doc_id, 0.0) + 1.0 / (RRF_K + pos + 1)
            into = merged.setdefault(doc_id, {'matches': []})
            pages = {m['page'] for m in into['matches']}
            for m in entry['matches']:
                if len(into['matches']) < SNIPPETS_PER_DOCUMENT and m['page'] not in pages:
                    into['matches'].append(m)
                    pages.add(m['page'])
    for doc_id, entry in merged.items():
        entry['rank'] = -score[doc_id]
    return dict(sorted(merged.items(), key=lambda kv: kv[1]['rank'])[:limit])


def search(user, query: str, *, scope: str = 'all', collection: Collection | None = None,
           limit: int = 50, max_passages: int = 200_000, snippets: bool = True,
           mode: str | None = None) -> list[dict]:
    """[{'document': Document, 'rank': float, 'matches': [{'page', 'snippet'}]}], best first.

    `mode`: 'text' (bm25), 'semantic' (embeddings) or 'hybrid' (both, fused by rank);
    PMSERVER_SEARCH_MODE when not given. Without a vector for the question (the service is
    off, away or slow) every mode is 'text'.

    Without `snippets` the matches name their passage (or chunk) instead; give what is shown
    to `with_snippets`. An excerpt means reading the page it comes from, and a screen shows
    50 documents of up to 1,000."""
    query = (query or '').strip()
    if not query:
        return []
    mode = mode if mode in MODES else (settings.PMSERVER_SEARCH_MODE if settings.PMSERVER_SEARCH_MODE in MODES else 'text')
    allowed = _allowed(user, scope, collection)
    if not allowed:
        return []
    meaning = _by_meaning(query, allowed, limit) if mode != 'text' else None
    if meaning is None or mode == 'text':
        found = _by_words(query, allowed, limit, max_passages)
    elif mode == 'semantic':
        found = meaning
    else:
        found = _fuse([_by_words(query, allowed, limit, max_passages), meaning], limit)

    docs = Document.objects.in_bulk(list(found))
    terms = query_terms(query)
    results = [dict(entry, document=docs[doc_id]) for doc_id, entry in found.items() if doc_id in docs]
    results.sort(key=lambda r: (title_tier(r['document'].title, terms), r['rank']))
    return with_snippets(query, results) if snippets else results


def similar(user, doc: Document, page: int | None = None, limit: int = 20) -> list[dict] | None:
    """Papers whose text is nearest a page of `doc` (or the whole of it), with the pages that
    are; None when `doc` has no vectors yet."""
    own = vectors.of_document(doc.pk, page)
    if not own:
        return None
    allowed = set(visible_documents(user, ALL).values_list('pk', flat=True))
    found = _group(vectors.nearest(vectors.mean(own), _candidates(limit), exclude=doc.pk), allowed, limit)
    docs = Document.objects.in_bulk(list(found))
    results = [dict(entry, document=docs[doc_id]) for doc_id, entry in found.items() if doc_id in docs]
    return with_snippets('', results)


def chunk_texts(chunk_ids: list[int]) -> dict[int, str]:
    """{chunk: its words}, cut from its page's text as it is now."""
    rows = list(PassageChunk.objects.filter(pk__in=chunk_ids).values_list('pk', 'document_id', 'page', 'start', 'end'))
    pages = {(d, p) for _, d, p, _, _ in rows}
    texts: dict[tuple[int, int], list[str]] = {}
    if pages:
        q = Q()
        for d, p in pages:
            q |= Q(document_id=d, page=p)
        for d, p, t in Passage.objects.filter(q).order_by('document_id', 'page', 'id').values_list('document_id', 'page', 'text'):
            texts.setdefault((d, p), []).append(t)
    out = {}
    for pk, d, p, start, end in rows:
        if (d, p) in texts:
            out[pk] = page_text(texts[(d, p)])[start:end]
    return out


def _excerpt(text: str, size: int = 300) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= size else text[:size].rsplit(' ', 1)[0] + ' …'


def with_snippets(query: str, results: list[dict]) -> list[dict]:
    """Results of `search(…, snippets=False)`, with an excerpt for each match. A match by
    words marks the words; one by meaning shows the start of its chunk (`via` says which)."""
    reading = fulltext.read((query or '').strip())
    passage_ids = [m['passage'] for r in results for m in r['matches'] if 'passage' in m]
    made = fulltext.snippets(reading, passage_ids) if reading is not None else {}
    chunk_ids = [m['chunk'] for r in results for m in r['matches'] if 'chunk' in m]
    near = {k: _excerpt(v) for k, v in chunk_texts(chunk_ids).items()} if chunk_ids else {}

    def shown(m):
        if 'passage' in m:
            return {'page': m['page'], 'snippet': made[m['passage']], 'via': 'words'} if m['passage'] in made else None
        if 'chunk' in m:
            return {'page': m['page'], 'snippet': near[m['chunk']], 'via': 'meaning'} if m['chunk'] in near else None
        return m                                            # already shown
    # rewritten since the search: gone
    return [dict(r, matches=[x for x in map(shown, r['matches']) if x is not None]) for r in results]
