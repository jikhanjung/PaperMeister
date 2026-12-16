"""References on the server: saving parsed entries and resolving them (S7).

The judgement is the desktop's (papermeister.ref_match: DOI exact, else the
title score); only the index is built here, over every Document on the server —
anyone's, so a citation in one person's paper finds another person's copy.

The index is cached and rebuilt when the documents or their bibliographies
change (`index_key`). References that found nothing are swept again in the
background when it does (`sweep`), so a paper that arrives later is found by
the papers that cited it before.
"""
import json
import time

from django.db import transaction
from django.db.models import Max

from papermeister import ref_match

from .locks import lock_document
from .models import Document, InfoExtraction, Item, ItemFile, Reference

_cache: dict = {'key': None, 'index': None}


def _first_author(authors: str) -> str:
    return (authors or '').split(';', 1)[0].strip()


def _year(value) -> int | None:
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


#: Bibliographies change in place (a Zotero edit, a new Info) without a new id;
#: the index is rebuilt at least this often anyway.
REBUILD_EVERY = 6 * 3600


def index_key() -> tuple:
    """Changes whenever documents, Info rows, items or files are added — and every
    REBUILD_EVERY seconds, for edits in place."""
    return (Document.objects.count(), Document.objects.aggregate(n=Max('id'))['n'],
            InfoExtraction.objects.aggregate(n=Max('id'))['n'], Item.objects.aggregate(n=Max('id'))['n'],
            ItemFile.objects.aggregate(n=Max('id'))['n'], int(time.time() // REBUILD_EVERY))


def build_index() -> dict:
    papers = [(pk, title, _year(year), _first_author(authors))
              for pk, title, year, authors in Document.objects.exclude(title='')
              .values_list('pk', 'title', 'year', 'authors')]
    dois = list(Document.objects.exclude(doi='').values_list('doi', 'pk'))
    dois += list(Item.objects.exclude(doi='').filter(files__document__isnull=False)
                 .values_list('doi', 'files__document'))
    dois += list(InfoExtraction.objects.exclude(doi='').values_list('doi', 'document'))
    return ref_match.build_index(papers, dois)


def index() -> dict:
    key = index_key()
    if _cache['key'] != key:
        _cache.update(key=key, index=build_index())
    return _cache['index']


def resolve(refs, idx: dict) -> int:
    """Resolve these Reference rows; saves only those whose answer changed. Returns how
    many point at a document. A paper never resolves to itself."""
    found, changed = 0, []
    for r in refs:
        pk, method, score = ref_match.resolve_one(r.doi, r.title, r.year, json.dumps(r.authors_json), idx)
        if pk == r.citing_id:
            pk, method, score = None, 'none', None
        found += pk is not None
        if (r.resolved_id, r.match_method, r.match_score) != (pk, method, score):
            r.resolved_id, r.match_method, r.match_score = pk, method, score
            changed.append(r)
    Reference.objects.bulk_update(changed, ['resolved', 'match_method', 'match_score'], batch_size=1000)
    return found


def _text(value, limit: int | None = None) -> str:
    s = '' if value is None else str(value).strip()
    return s[:limit] if limit else s


def save(doc: Document, entries: list, *, source: str, model_version: str,
         origin: str = Reference.SERVER, idx: dict | None = None) -> int:
    """Replace the document's references with `entries` (desktop-shaped dicts) and resolve them."""
    rows = []
    for i, e in enumerate(entries):
        year = e.get('year')
        authors = e.get('authors') or []
        rows.append(Reference(
            citing=doc, order_index=i, raw_text=_text(e.get('raw'), 4000),
            authors_json=authors if isinstance(authors, list) else [], year=year if isinstance(year, int) else None,
            title=_text(e.get('title')), container=_text(e.get('container')), volume=_text(e.get('volume'), 64),
            issue=_text(e.get('issue'), 64), pages=_text(e.get('pages'), 64), doi=_text(e.get('doi'), 255),
            ref_type=_text(e.get('type') or e.get('ref_type'), 16),
            parse_confidence=_text(e.get('parse_confidence'), 8),
            source=source, model_version=model_version, origin=origin))
    with transaction.atomic():
        lock_document(doc.pk)
        Reference.objects.filter(citing=doc).delete()
        Reference.objects.bulk_create(rows, batch_size=1000)
    if rows:
        resolve(list(Reference.objects.filter(citing=doc)), idx if idx is not None else index())
    return len(rows)


# ── the background sweep ────────────────────────────────────────────────────

_sweep: dict = {'done': None, 'running': None, 'after': 0, 'finished': 0.0}
SWEEP_CHUNK = 2000
#: Seconds between sweeps. While Info runs the index key changes every few seconds;
#: a sweep restarted on every change would never reach the end.
SWEEP_EVERY = 1800


def sweep(budget: float = 5.0) -> int:
    """Re-resolve references that found nothing, a chunk per pass, when the index
    has changed since the last full sweep and that sweep is SWEEP_EVERY old. A
    sweep under way runs to the end with the current index. Returns how many now
    resolve."""
    idx, key = index(), _cache['key']
    if _sweep['running'] is None:
        if _sweep['done'] == key or time.time() - _sweep['finished'] < SWEEP_EVERY:
            return 0
        _sweep.update(running=key, after=0)
    started, found = time.monotonic(), 0
    while time.monotonic() - started < budget:
        chunk = list(Reference.objects.filter(resolved__isnull=True, id__gt=_sweep['after'])
                     .order_by('id')[:SWEEP_CHUNK])
        if not chunk:
            _sweep.update(done=_sweep['running'], running=None, after=0, finished=time.time())
            break
        found += resolve(chunk, idx)
        _sweep['after'] = chunk[-1].id
    return found


def reset_cache() -> None:
    _cache.update(key=None, index=None)
    _sweep.update(done=None, running=None, after=0, finished=0.0)


# ── showing them ────────────────────────────────────────────────────────────

def _name(a) -> str:
    if isinstance(a, dict):
        family, given = (a.get('family') or '').strip(), (a.get('given') or '').strip()
        return f'{family}, {given}' if family and given else family or given
    return str(a).strip()


def cite_line(r: Reference) -> dict:
    """The parts of one reference as a list shows them."""
    names = [n for n in (_name(a) for a in r.authors_json or []) if n]
    authors = '; '.join(names[:3]) + (' et al.' if len(names) > 3 else '')
    where = r.container
    if r.volume:
        where += f' {r.volume}' + (f'({r.issue})' if r.issue else '')
    if r.pages:
        where += f': {r.pages}'
    return {'authors': authors, 'year': r.year or '', 'title': r.title, 'where': where.strip(),
            'doi': r.doi, 'raw': r.raw_text}


def for_document(doc: Document, visible_ids) -> dict:
    """{'cites': [...], 'cited_by': [...]} for the References tab and the API.
    `visible_ids`: the documents this user may open. Others are left out entirely —
    a cited one is shown as a plain reference, a citing one not at all — so a private
    collection's papers don't show through their citations (12-10)."""
    cites = []
    for r in Reference.objects.filter(citing=doc).select_related('resolved').order_by('order_index'):
        line = cite_line(r)
        line.update(n=r.order_index + 1, method=r.match_method, score=r.match_score,
                    document=r.resolved if r.resolved_id in visible_ids else None,
                    linked=r.resolved_id in visible_ids)
        cites.append(line)
    cited_by, seen = [], set()
    for r in (Reference.objects.filter(resolved=doc).select_related('citing')
              .order_by('citing__year', 'citing__title', 'order_index')):
        if r.citing_id in seen or r.citing_id not in visible_ids:
            continue
        seen.add(r.citing_id)
        cited_by.append({'document': r.citing, 'linked': r.citing_id in visible_ids, 'method': r.match_method})
    return {'cites': cites, 'cited_by': cited_by}
