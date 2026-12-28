"""The assistant's tools: what a model may ask of the library (devlog 20261209_P01, stage 1).

Plain functions over the library tables, read-only. The MCP endpoint (assistant.mcp)
offers them to Claude Code (`claude -p` included) and to the API runner; a web chat
will call the same functions. Each one returns a JSON-able dict, small enough to sit in
a model's context, and every item carries what an answer cites:

    doc_id   — a document ("[doc 1234 p.5]" in an answer)
    page     — 1-based, as printed on the PDF viewer, everywhere in these tools
    figure_id

Who may see what is the web's rule: every listed document (library.queries).
"""
import base64
import html
import io
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from django.db.models import Count, Q
from django.urls import reverse

from library import errata, fulltext, recon, recon_views
from library import search as library_search
from library.models import (
    Collection,
    Document,
    Figure,
    FigureEntry,
    InfoExtraction,
    ReconModel,
    Reference,
    Source,
)
from library.queries import visible_collections, visible_documents
from library.text_view import figure_crop, page_texts
from papermeister import ocr_layout
from papermeister.figure_store import PAGE
from pipeline.ocr_stage import load_json


class ToolError(Exception):
    """A request the model can correct (unknown id, bad range): shown to it as an error."""


@dataclass
class Context:
    user: object
    url: Callable[[str], str]       # a site path → an absolute URL a person can open
    turn: object = None             # the web chat turn asking, if any — a wiki chat turn may write the wiki


# ── text helpers ────────────────────────────────────────────────────────────

_TAG = re.compile(r'<[^<>]*>')
_SPACES = re.compile(r'[ \t\r\f\v]+')
_BLANKS = re.compile(r'\n{3,}')


def plain(markup: str) -> str:
    """Layout HTML (or a piece of it) as reading text."""
    text = re.sub(r'</(p|div|li|tr|h[1-6]|table|caption)>|<br\s*/?>', '\n', markup or '', flags=re.I)
    text = re.sub(r'</t[dh]>', ' | ', text, flags=re.I)
    text = html.unescape(_TAG.sub('', text))
    lines = [_SPACES.sub(' ', line).strip() for line in text.split('\n')]
    return _BLANKS.sub('\n\n', '\n'.join(lines)).strip()


def page_text(markup: str) -> str:
    """One OCR page as text: headings marked, running heads dropped, pictures as a placeholder."""
    if not ocr_layout.is_structured(markup):
        return plain(markup)
    out = []
    for block in ocr_layout.parse_blocks(markup):
        if block.label in ocr_layout.CHROME_LABELS:
            continue
        if block.label in ocr_layout.PICTURE_LABELS:
            out.append('[figure]')
            continue
        text = plain(block.html)
        if not text:
            continue
        out.append('## ' + text if block.label in ocr_layout.HEADING_LABELS else text)
    return '\n\n'.join(out)


def clip(text: str, n: int) -> str:
    text = text or ''
    return text if len(text) <= n else text[:n].rstrip() + '…'


# ── documents ───────────────────────────────────────────────────────────────

def _visible(ctx: Context):
    return visible_documents(ctx.user)


def _document(ctx: Context, doc_id) -> Document:
    try:
        return _visible(ctx).get(pk=int(doc_id))
    except (Document.DoesNotExist, TypeError, ValueError):
        raise ToolError(f'no document {doc_id!r}') from None


def _brief(ctx: Context, doc: Document) -> dict:
    return {'doc_id': doc.pk, 'title': doc.title, 'authors': clip(doc.authors, 200),
            'year': doc.year, 'journal': doc.journal, 'url': ctx.url(reverse('web-document', args=[doc.sha256]))}


def _collection(ctx: Context, collection_id) -> Collection | None:
    if collection_id in (None, ''):
        return None
    try:
        return visible_collections(ctx.user).select_related('source').get(pk=int(collection_id))
    except (Collection.DoesNotExist, TypeError, ValueError):
        raise ToolError(f'no collection {collection_id!r} (list_collections gives the ids)') from None


def _year(value: str) -> int | None:
    m = re.search(r'\d{4}', value or '')
    return int(m.group()) if m else None


def _in_years(doc: Document, year_from, year_to) -> bool:
    if year_from is None and year_to is None:
        return True
    y = _year(doc.year)
    if y is None:
        return False
    return (year_from is None or y >= int(year_from)) and (year_to is None or y <= int(year_to))


def _hits(r: dict) -> list[dict]:
    return [{'page': m['page'], 'snippet': plain(m['snippet']), **({'via': m['via']} if 'via' in m else {})}
            for m in r['matches'][:3]]


def search(ctx: Context, query: str, collection_id=None, year_from=None, year_to=None,
           limit: int = 20, mode: str | None = None) -> dict:
    limit = max(1, min(int(limit or 20), 50))
    if mode is not None and mode not in library_search.MODES:
        raise ToolError(f'mode is one of {", ".join(library_search.MODES)}')
    found = library_search.search(ctx.user, query, collection=_collection(ctx, collection_id),
                                  limit=limit if year_from is None and year_to is None else 1000, mode=mode)
    results = []
    for r in found:
        doc = r['document']
        if not _in_years(doc, year_from, year_to):
            continue
        results.append({**_brief(ctx, doc), 'hits': _hits(r)})
        if len(results) >= limit:
            break
    return {'query': query, 'count': len(results), 'results': results}


def similar(ctx: Context, doc_id, page=None, limit: int = 20) -> dict:
    doc = _document(ctx, doc_id)
    limit = max(1, min(int(limit or 20), 50))
    found = library_search.similar(ctx.user, doc, None if page in (None, '') else int(page), limit)
    if found is None:
        raise ToolError(f'doc {doc.pk} has no embeddings yet' + (f' for page {page}' if page not in (None, '') else ''))
    return {'doc_id': doc.pk, 'page': page, 'count': len(found),
            'results': [{**_brief(ctx, r['document']), 'hits': _hits(r)} for r in found]}


def _collection_paths(ctx: Context, doc: Document) -> list[str]:
    """Where the document sits, in the collections this user may see."""
    paths = set()
    for c in visible_collections(ctx.user).filter(Q(items__files__document=doc)
                                                  | Q(document_links__document=doc)).distinct():
        names, node = [], c
        while node is not None:
            names.append(node.name)
            node = node.parent
        paths.add(' / '.join(reversed(names)))
    return sorted(paths)


def _outline(raw: dict | None, limit: int = 60) -> list[dict]:
    """The section headings the OCR marked, with their pages."""
    if not raw:
        return []
    out = []
    for i, markup in enumerate(page_texts(raw)):
        if not ocr_layout.is_structured(markup):
            continue
        for block in ocr_layout.parse_blocks(markup):
            if block.label in ocr_layout.HEADING_LABELS:
                text = clip(plain(block.html).replace('\n', ' '), 120)
                if text:
                    out.append({'page': i + 1, 'heading': text})
                    if len(out) >= limit:
                        return out
    return out


def get_document(ctx: Context, doc_id) -> dict:
    doc = _document(ctx, doc_id)
    info = (InfoExtraction.objects.filter(document=doc).order_by('-extracted_at').first())
    raw = load_json(doc)
    return {
        **_brief(ctx, doc), 'authors': doc.authors, 'doi': doc.doi,
        'pages': doc.page_count or (len(page_texts(raw)) if raw else None),
        'abstract': clip(info.abstract, 3000) if info else '',
        'language': info.language if info else '',
        'collections': _collection_paths(ctx, doc),
        'figures': Figure.objects.filter(document=doc, dismissed=False).exclude(assembly=PAGE).count(),
        'references': Reference.objects.filter(citing=doc).count(),
        'cited_by_in_library': _visible(ctx).filter(references__resolved=doc).exclude(pk=doc.pk).distinct().count(),
        'outline': _outline(raw),
    }


def read_pages(ctx: Context, doc_id, start: int, end: int | None = None, max_chars: int = 15000) -> dict:
    doc = _document(ctx, doc_id)
    raw = load_json(doc)
    if not raw:
        raise ToolError(f'document {doc.pk} has no OCR text yet')
    pages = page_texts(raw)
    start = int(start)
    end = int(end) if end not in (None, '') else start
    if start < 1 or start > len(pages) or end < start:
        raise ToolError(f'pages run 1..{len(pages)}')
    end = min(end, len(pages), start + 29)
    max_chars = max(2000, min(int(max_chars or 15000), 40000))
    parts, used, next_page = [], 0, None
    for n in range(start, end + 1):
        text = page_text(pages[n - 1])
        if parts and used + len(text) > max_chars:
            next_page = n
            break
        if used + len(text) > max_chars:          # one page longer than the budget
            text = clip(text, max_chars)
        parts.append(f'--- p.{n} ---\n{text}')
        used += len(text)
    out = {'doc_id': doc.pk, 'title': doc.title, 'total_pages': len(pages), 'text': '\n\n'.join(parts)}
    if next_page:
        out['continue_from'] = next_page
    return out


# ── figures ─────────────────────────────────────────────────────────────────

def _figure_url(ctx: Context, fig: Figure) -> str:
    box = json.loads(fig.bbox_page_1000)
    return ctx.url(reverse('web-figure', args=[fig.document.sha256, fig.page, *box]))


def _figure_brief(ctx: Context, fig: Figure, entries: list | None = None) -> dict:
    out = {'figure_id': fig.pk, 'doc_id': fig.document_id, 'doc_title': clip(fig.document.title, 160),
           'year': fig.document.year, 'page': fig.page + 1, 'name': fig.name,
           'caption': clip(fig.caption or fig.caption_hint, 700), 'image_url': _figure_url(ctx, fig)}
    if entries:
        out['matching_entries'] = [{'label': e.label, 'specimen_number': e.specimen_number,
                                    'description': clip(e.description, 300)} for e in entries[:6]]
    printed = errata.for_figure(fig)
    if printed:   # the caption above is as printed, and the paper got it wrong
        out['printed_caption_errors'] = [{k: v for k, v in p.items() if k in ('kind', 'status', 'summary',
                                                                           'counterpart_figure_id')}
                                         for p in printed]
    return out


def find_figures(ctx: Context, query: str, collection_id=None, year_from=None, year_to=None,
                 limit: int = 20, with_3d_models: bool = False) -> dict:
    """Figures whose caption, or one of whose entries, matches."""
    query = (query or '').strip()
    if not query:
        raise ToolError('empty query')
    limit = max(1, min(int(limit or 20), 60))
    pool = 4000
    reading = fulltext.read(query)
    by_caption = fulltext.figures(reading, pool) if reading else []
    by_entry = fulltext.entries(reading, pool) if reading else []
    rank: dict[int, float] = {}
    for fid, r in by_caption:
        rank[fid] = min(rank.get(fid, 0.0), r)
    entry_ids: dict[int, list[int]] = {}
    for fid, eid, r in by_entry:
        rank[fid] = min(rank.get(fid, 0.0), r)
        entry_ids.setdefault(fid, []).append(eid)

    allowed = _visible(ctx)
    coll = _collection(ctx, collection_id)
    if coll is not None:
        allowed = allowed.filter(pk__in=library_search.collection_documents(
            coll, library_search.shown_subtree(ctx.user, coll)))
    figs = (Figure.objects.filter(pk__in=list(rank), dismissed=False, document__in=allowed)
            .exclude(assembly=PAGE).select_related('document').prefetch_related('errata'))
    figs = [f for f in figs if _in_years(f.document, year_from, year_to)]
    with_models: dict[int, list[str]] = {}
    for fid, label in (ReconModel.objects.filter(figure__in=[f.pk for f in figs], accepted=True)
                       .exclude(key='').values_list('figure_id', 'label')):
        with_models.setdefault(fid, []).append(label)
    if with_3d_models:
        figs = [f for f in figs if f.pk in with_models]
    figs.sort(key=lambda f: (rank[f.pk], f.document_id, f.page))
    total = len(figs)
    figs = figs[:limit]
    entries = FigureEntry.objects.in_bulk([e for f in figs for e in entry_ids.get(f.pk, [])])
    results = [_figure_brief(ctx, f, [entries[e] for e in entry_ids.get(f.pk, []) if e in entries])
               for f in figs]
    for r in results:
        if r['figure_id'] in with_models:   # panels with an i2m 3-D model: get_figure has the links
            r['panels_with_3d_model'] = sorted(with_models[r['figure_id']])
    return {'query': query, 'total_matches': total, 'count': len(results),
            'documents': len({r['doc_id'] for r in results}), 'results': results}


def _figure(ctx: Context, figure_id) -> Figure:
    try:
        return Figure.objects.select_related('document').get(pk=int(figure_id), document__in=_visible(ctx))
    except (Figure.DoesNotExist, TypeError, ValueError):
        raise ToolError(f'no figure {figure_id!r}') from None


MAX_IMAGE_SIDE = 1568      # Claude's vision works best at or under this


def figure_image(fig: Figure) -> tuple[str, str]:
    """(base64 JPEG, mime type) of the figure, cut from the PDF and scaled for a model."""
    from PIL import Image
    box = tuple(json.loads(fig.bbox_page_1000))
    with Image.open(figure_crop(fig.document.sha256, fig.page, box)) as im:
        im = im.convert('RGB')
        im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        buf = io.BytesIO()
        im.save(buf, format='JPEG', quality=85)
    return base64.b64encode(buf.getvalue()).decode('ascii'), 'image/jpeg'


def _model_brief(ctx: Context, m: ReconModel) -> dict:
    return {'model_key': m.key, 'relief_E': m.relief_e, 'symmetry': m.symmetry,
            **recon_views.links(m, ctx.url)}


def get_model_3d(ctx: Context, model_key, image: str = 'mask') -> dict:
    """One 3-D model: what it shows, its numbers, its parts legend, where to get the
    mesh and the segmentation, and one segmentation picture to look at."""
    m = (ReconModel.objects.filter(key=str(model_key or ''), accepted=True, document__in=_visible(ctx))
         .exclude(key='').select_related('document', 'figure').first())
    if m is None or not recon.has_files(m):
        raise ToolError(f'no 3-D model {model_key!r}')
    fig = m.figure
    out = {'model_key': m.key, 'doc_id': m.document_id, 'doc_title': clip(m.document.title, 160),
           'year': m.document.year, 'page': m.page + 1,
           'figure_id': fig.pk if fig else None, 'figure_name': fig.name if fig else '', 'panel': m.label,
           'specimen': m.specimen, 'description': m.description, 'relief_E': m.relief_e, 'symmetry': m.symmetry,
           'parts_legend': [p.get('name') for p in json.loads(m.legend_json or '[]')],
           'stats': json.loads(m.stats_json or '{}'), 'made_by': 'Image2Model (i2m)', 'i2m_version': m.version,
           'origin': m.origin, **recon_views.links(m, ctx.url)}
    if image in ('mask', 'parts'):
        data = recon.picture_path(m, image).read_bytes()
        out['_image'] = (base64.b64encode(data).decode('ascii'), 'image/webp')
        out['image_shown'] = ('the outline found, drawn over the photograph' if image == 'mask'
                              else 'the parts, coloured as parts_legend')
    return out


def get_figure(ctx: Context, figure_id, include_image: bool = True) -> dict:
    fig = _figure(ctx, figure_id)
    entries = sorted(fig.entries.all(), key=lambda e: e.order)
    panels = sorted(fig.panels.all(), key=lambda p: p.order)
    out = {**_figure_brief(ctx, fig), 'caption': fig.caption or fig.caption_hint,
           'entries': [{'label': e.label, 'specimen_number': e.specimen_number, 'description': e.description}
                       for e in entries],
           'panels': [{'label': p.label, 'entries': json.loads(p.entry_orders_json or '[]')} for p in panels
                      if not p.annotation]}
    if out.get('printed_caption_errors'):
        # In full: the caption and entries above are as printed; these say what the image really shows.
        out['printed_caption_errors'] = errata.for_figure(fig)
    models = recon.models_by_panel([fig])
    for p, row in zip((p for p in panels if not p.annotation), out['panels'], strict=True):
        m = recon.model_for_panel(models, fig, p.label, p.bbox_figure_1000) if models else None
        if m is not None:   # i2m's 3-D reconstruction of this panel (a cranidium in dorsal view)
            row['model_3d'] = _model_brief(ctx, m)
    if include_image:
        try:
            out['_image'] = figure_image(fig)
        except Exception as exc:  # noqa: BLE001 — no picture rather than no answer
            out['image_error'] = f'{exc.__class__.__name__}: {exc}'
    return out


# ── references ──────────────────────────────────────────────────────────────

def references(ctx: Context, doc_id, limit: int = 150, offset: int = 0) -> dict:
    doc = _document(ctx, doc_id)
    limit, offset = max(1, min(int(limit or 150), 400)), max(0, int(offset or 0))
    qs = Reference.objects.filter(citing=doc).order_by('order_index')
    total = qs.count()
    held = set(_visible(ctx).filter(pk__in=qs.exclude(resolved=None).values('resolved')).values_list('pk', flat=True))
    rows = [{'n': r.order_index + 1, 'text': clip(r.raw_text, 300), 'year': r.year,
             **({'in_library': r.resolved_id} if r.resolved_id in held else {})}
            for r in qs[offset:offset + limit]]
    out = {'doc_id': doc.pk, 'title': doc.title, 'total': total, 'references': rows}
    if offset + limit < total:
        out['continue_offset'] = offset + limit
    return out


def cited_by(ctx: Context, doc_id, limit: int = 100) -> dict:
    doc = _document(ctx, doc_id)
    limit = max(1, min(int(limit or 100), 300))
    citing = (_visible(ctx).filter(references__resolved=doc).exclude(pk=doc.pk).distinct()
              .order_by('year', 'pk'))
    total = citing.count()
    return {'doc_id': doc.pk, 'title': doc.title, 'total': total,
            'cited_by': [_brief(ctx, d) for d in citing[:limit]]}


# ── collections ─────────────────────────────────────────────────────────────

def list_collections(ctx: Context, under=None, depth: int = 2) -> dict:
    """The collection trees as indented text: `id  name  (items)`."""
    depth = max(1, min(int(depth or 2), 6))
    live = visible_collections(ctx.user).select_related('source', 'source__user')
    counts = dict(live.annotate(n=Count('items', filter=Q(items__trashed=False, items__removed_at__isnull=True)))
                  .values_list('pk', 'n'))
    # Server collections hold documents (library.server_collections).
    counts.update(live.filter(source__kind=Source.SERVER).annotate(n=Count('document_links'))
                  .values_list('pk', 'n'))
    kids: dict = {}
    for c in live:
        kids.setdefault(c.parent_id, []).append(c)
    lines: list[str] = []

    def walk(parent_id, level):
        for c in sorted(kids.get(parent_id, []), key=lambda c: c.name.lower()):
            lines.append(f"{'  ' * level}{c.pk}  {c.name}  ({counts.get(c.pk, 0)})")
            if level + 1 < depth:
                walk(c.pk, level + 1)

    if under not in (None, ''):
        root = _collection(ctx, under)
        lines.append(f'{root.pk}  {root.name}  ({counts.get(root.pk, 0)})')
        walk(root.pk, 1)
    else:
        roots = sorted(kids.get(None, []), key=lambda c: (str(c.source), c.name.lower()))
        source = None
        for c in roots:
            if c.source != source:
                source = c.source
                lines.append(f'# {source.user} · {source.name}')
            lines.append(f'{c.pk}  {c.name}  ({counts.get(c.pk, 0)})')
            if depth > 1:
                walk(c.pk, 1)
    return {'tree': '\n'.join(lines)}


# ── the wiki (devlog 20261210_P02) ──────────────────────────────────────────

def _wiki_reader(ctx: Context) -> None:
    from wiki.views import can_read
    if not can_read(ctx.user):
        raise ToolError('the wiki is for group members')


def wiki_search(ctx: Context, query: str, limit: int = 20) -> dict:
    from wiki import store
    _wiki_reader(ctx)
    words = [w.casefold() for w in str(query).split()]
    if not words:
        raise ToolError('empty query')
    hits = []
    for p in store.pages():
        name = p.split('/', 1)[1]
        text = store.read(p)
        hay = text.casefold()
        if all(w in hay or w in name.casefold() for w in words):
            at = hay.find(words[0])
            hits.append({'page': p, 'in_name': all(w in name.casefold() for w in words),
                         'snippet': clip(' '.join(text[max(0, at - 100):at + 200].split()), 300)})
    hits.sort(key=lambda h: (not h['in_name'], len(h['page'])))
    return {'pages': hits[:max(1, min(int(limit or 20), 50))], 'total': len(hits),
            'url': ctx.url(reverse('wiki-index'))}


def wiki_read(ctx: Context, page: str) -> dict:
    from wiki import store
    _wiki_reader(ctx)
    try:
        page = store.normal(page)
        text = store.read(page)
    except store.WikiError as exc:
        raise ToolError(str(exc)) from None
    from wiki.models import WikiIngest
    keys = {f'papers/{k}' for k in re.findall(r'\[\[papers/([^\]|#\n]+)', text)}
    if page.startswith('papers/'):
        keys.add(page)
    ids = dict(WikiIngest.objects.filter(page__in=keys, document__in=_visible(ctx)).values_list('page', 'document_id'))
    return {'page': page, 'text': clip(text, 60000), 'url': ctx.url(reverse('wiki-page', args=[page])),
            # cite these as [doc N p.M]: the wiki's [[papers/<key>]] p.M is the same page of the same PDF
            'doc_ids': ids}


# ── changing the wiki: a wiki chat turn only (wiki.edit) ───────────────────

def _writer(ctx: Context) -> tuple[object, str]:
    _wiki_reader(ctx)
    turn = ctx.turn
    if turn is None or turn.conversation.kind != 'wiki':
        raise ToolError('the wiki is changed from the wiki chat only')
    return turn, ctx.user.username


def _edited(fn, ctx: Context, **kw) -> dict:
    from wiki import store
    turn, user = _writer(ctx)
    try:
        out = fn(**kw, user=user, turn=turn)
    except store.WikiError as exc:
        raise ToolError(str(exc)) from None
    if isinstance(out.get('page'), str):
        out['url'] = ctx.url(reverse('wiki-page', args=[out['page']]))
    return out


def wiki_write(ctx: Context, page: str, text: str) -> dict:
    from wiki import edit
    return _edited(edit.write, ctx, page=page, text=text)


def wiki_edit(ctx: Context, page: str, old_text: str, new_text: str) -> dict:
    from wiki import edit
    return _edited(edit.edit, ctx, page=page, old_text=old_text, new_text=new_text)


def wiki_move(ctx: Context, page: str, to: str) -> dict:
    from wiki import edit
    return _edited(edit.move, ctx, page=page, to=to)


def wiki_merge(ctx: Context, page: str, into: str) -> dict:
    from wiki import edit
    return _edited(edit.merge, ctx, page=page, into=into)


def wiki_delete(ctx: Context, page: str, force: bool = False) -> dict:
    from wiki import edit
    return _edited(edit.delete, ctx, page=page, force=bool(force))


def scoda_genus(ctx: Context, name: str, package: str = 'trilobita') -> dict:
    from . import scoda
    try:
        return scoda.genus(name, package)
    except scoda.ScodaError as exc:
        raise ToolError(str(exc)) from exc


# ── the catalogue ───────────────────────────────────────────────────────────

_COLLECTION = {'type': 'integer', 'description': 'Only documents in this collection and those under it '
                                                 '(ids from list_collections).'}
_YEARS = {'year_from': {'type': 'integer'}, 'year_to': {'type': 'integer'}}

TOOLS = {
    'search': (search, (
        'Full-text search over the OCR text, titles and authors of every paper in the library '
        '(SQLite FTS5: words are ANDed; "exact phrase", OR, NOT and prefix* work). '
        'Returns papers best first, each with up to 3 page hits and snippets. '
        'Search for names as they are printed (genus names, formations, places), and try '
        'variants and synonyms when results are thin.'),
        {'query': {'type': 'string'}, 'collection_id': _COLLECTION, **_YEARS,
         'limit': {'type': 'integer', 'description': 'papers, at most 50 (default 20)'},
         'mode': {'type': 'string', 'enum': ['text', 'semantic', 'hybrid'],
                  'description': 'text: the words as written (default); semantic: by meaning, for a question '
                                 'put in your own words or papers in other languages; hybrid: both, fused. '
                                 'A hit found by meaning says via "meaning". Without embeddings every mode is text.'}},
        ['query']),
    'similar': (similar, (
        'Papers whose text is closest in meaning to a page of this paper (or the whole paper), with the '
        'pages that are — other papers on the same taxa, beds or question, in any language.'),
        {'doc_id': {'type': 'integer'}, 'page': {'type': 'integer', 'description': '1-based; default: the whole paper'},
         'limit': {'type': 'integer', 'description': 'papers, at most 50 (default 20)'}}, ['doc_id']),
    'get_document': (get_document, (
        'One paper: bibliography, abstract, collections it is filed in, page count, how many figures '
        'and references it has, how often papers in the library cite it, and its section outline with pages.'),
        {'doc_id': {'type': 'integer'}}, ['doc_id']),
    'read_pages': (read_pages, (
        'Read a paper\'s OCR text, pages start..end (1-based, at most 30 pages a call). Long reads stop '
        'at max_chars and say continue_from. Use the outline from get_document to read the part you need.'),
        {'doc_id': {'type': 'integer'}, 'start': {'type': 'integer'}, 'end': {'type': 'integer'},
         'max_chars': {'type': 'integer', 'description': 'default 15000, at most 40000'}}, ['doc_id', 'start']),
    'find_figures': (find_figures, (
        'Find figures and plates by their caption and by their entries (each figured specimen: label, '
        'specimen number, description — usually the taxon name). Same query syntax as search. '
        'Returns figures with caption, matching entries, page and an image_url a person can open. '
        'printed_caption_errors marks a figure whose printed caption the paper itself got wrong '
        '(get_figure has the correction).'),
        {'query': {'type': 'string'}, 'collection_id': _COLLECTION, **_YEARS,
         'limit': {'type': 'integer', 'description': 'figures, at most 60 (default 20)'},
         'with_3d_models': {'type': 'boolean', 'description': 'only figures with a 3-D model of a panel'}},
        ['query']),
    'get_figure': (get_figure, (
        'One figure in full: caption, every entry, the panels, and the image itself so you can look at it. '
        'A panel with a 3-D model of its specimen (a trilobite cranidium in dorsal view, reconstructed '
        'by Image2Model) carries model_3d: model_key, relief_E, and URLs for the viewer, the mesh (PLY), '
        'the model data (JSON) and the two segmentation pictures. Caption and entries are as printed; '
        'printed_caption_errors, when present, says what the paper got wrong and gives the corrected '
        'caption and entries (status confirmed: checked against the PDF; suspected: not yet).'),
        {'figure_id': {'type': 'integer'},
         'include_image': {'type': 'boolean', 'description': 'default true'}}, ['figure_id']),
    'get_model_3d': (get_model_3d, (
        'One 3-D model of a figured specimen (model_key from get_figure\'s model_3d): the specimen, '
        'relief (height over half-width, relief_E), mask symmetry, the parts it was segmented into, '
        'URLs to download the mesh (PLY, colours=parts|photo), the model data (JSON) and the '
        'segmentation pictures, and one segmentation picture to look at.'),
        {'model_key': {'type': 'string'},
         'image': {'type': 'string', 'enum': ['mask', 'parts', 'none'],
                   'description': 'mask: the outline over the photograph (default); parts: the parts coloured'}},
        ['model_key']),
    'references': (references, (
        'The reference list of a paper, in order. Entries that are papers in this library carry '
        'in_library (their doc_id).'),
        {'doc_id': {'type': 'integer'}, 'limit': {'type': 'integer'}, 'offset': {'type': 'integer'}},
        ['doc_id']),
    'cited_by': (cited_by, (
        'Papers in the library whose reference lists cite this paper, oldest first.'),
        {'doc_id': {'type': 'integer'}, 'limit': {'type': 'integer'}}, ['doc_id']),
    'list_collections': (list_collections, (
        'The library\'s collection trees (topic folders people filed papers in) as "id name (items)". '
        'Use an id as collection_id in search and find_figures.'),
        {'under': {'type': 'integer', 'description': 'only this collection\'s subtree'},
         'depth': {'type': 'integer', 'description': 'levels to show, default 2'}}, []),
    'wiki_search': (wiki_search, (
        'Search the library wiki: pages written from the papers — one per paper (papers/), taxon '
        '(taxa/), formation (formations/), locality (localities/) and topic (topics/), each statement '
        'cited as [[papers/<key>]] p.N. Words are ANDed over page names and text. Start here for '
        'what the library says about a taxon, formation, place or topic; check the papers themselves '
        '(read_pages) before relying on a detail.'),
        {'query': {'type': 'string'}, 'limit': {'type': 'integer', 'description': 'at most 50 (default 20)'}},
        ['query']),
    'wiki_read': (wiki_read, (
        'One wiki page in full (markdown): "index" lists every page; "taxa/Redlichia nobilis", '
        '"papers/<key>" (its front matter has the paper\'s sha256 and bibliography).'),
        {'page': {'type': 'string'}}, ['page']),
    'wiki_write': (wiki_write, (
        'Write a whole wiki page: make a new taxon/formation/locality/topic page, or replace one. '
        'The text follows the schema (AGENTS.md): a front matter block with type (and name, aliases), '
        'a "# Title", and for entities "## Overview" and "## Literature"; every statement cited '
        '[[papers/<key>]] p.N to a paper page that exists. Prefer wiki_edit for a small change. '
        'Each call is saved at once as one change in the wiki history.'),
        {'page': {'type': 'string', 'description': 'e.g. "taxa/Redlichia nobilis", "topics/Cambrian–Ordovician boundary"'},
         'text': {'type': 'string', 'description': 'the whole page, markdown'}}, ['page', 'text']),
    'wiki_edit': (wiki_edit, (
        'Change one passage of a wiki page: old_text must occur exactly once in it (copy it from '
        'wiki_read) and is replaced by new_text. Saved at once.'),
        {'page': {'type': 'string'}, 'old_text': {'type': 'string'}, 'new_text': {'type': 'string'}},
        ['page', 'old_text', 'new_text']),
    'wiki_move': (wiki_move, (
        'Rename a taxon/formation/locality/topic page, or make it another kind (topics/X → localities/X); '
        'every link to it is changed too. Saved at once.'),
        {'page': {'type': 'string'}, 'to': {'type': 'string'}}, ['page', 'to']),
    'wiki_merge': (wiki_merge, (
        'Fold a page into another — a synonym, a misspelling, a duplicate: its Literature bullets and '
        'names (as aliases) go to `into`, links follow, and the page is deleted. Then rewrite the '
        'Overview of `into` with wiki_edit. Saved at once.'),
        {'page': {'type': 'string'}, 'into': {'type': 'string'}}, ['page', 'into']),
    'wiki_delete': (wiki_delete, (
        'Delete a taxon/formation/locality/topic page. Refused while other pages link to it unless '
        'force is true (their links are then shown as unwritten). Saved at once.'),
        {'page': {'type': 'string'}, 'force': {'type': 'boolean'}}, ['page']),
    'scoda_genus': (scoda_genus, (
        'Look a genus up in SCODA, the lab\'s systematics database (package trilobita: every trilobite '
        'genus in Jell & Adrain 2002, families from Adrain 2011, and the Treatise 1959 and 1997 '
        'classifications as further profiles). Returns its entry as printed in Jell & Adrain, whether it '
        'is valid, what each source asserts of it (placement, synonymy, with author and year), its junior '
        'synonyms, and its place in each profile; close spellings when the name is not there (an OCR '
        'variant, a misspelling). Genus names only.'),
        {'name': {'type': 'string', 'description': 'a genus name, e.g. "Peratagnostus"'},
         'package': {'type': 'string', 'description': 'default trilobita; also brachiopoda, bryozoa, '
                     'chelicerata, coelenterata, echinodermata, graptolithina, hexapoda, mollusca, ostracoda, porifera'}},
        ['name']),
}

#: Tools that change the wiki: offered to a wiki chat turn only.
WIKI_WRITE = ('wiki_write', 'wiki_edit', 'wiki_move', 'wiki_merge', 'wiki_delete')


def catalogue(writes: bool = False) -> list[dict]:
    return [{'name': name, 'description': desc,
             'inputSchema': {'type': 'object', 'properties': props, 'required': required}}
            for name, (_, desc, props, required) in TOOLS.items()
            if (writes or name not in WIKI_WRITE) and (name != 'scoda_genus' or _scoda_on())
            and (name != 'similar' or library_search.semantic_ready())]


def _scoda_on() -> bool:
    from . import scoda
    return scoda.enabled()


def call(ctx: Context, name: str, arguments: dict) -> dict:
    if name not in TOOLS:
        raise ToolError(f'no tool {name!r}')
    fn, _, props, required = TOOLS[name]
    arguments = arguments or {}
    missing = [k for k in required if arguments.get(k) in (None, '')]
    if missing:
        raise ToolError(f'missing {", ".join(missing)}')
    unknown = set(arguments) - set(props)
    if unknown:
        raise ToolError(f'unknown argument {", ".join(sorted(unknown))}')
    try:
        return fn(ctx, **arguments)
    except (TypeError, ValueError) as exc:
        raise ToolError(str(exc)) from None
