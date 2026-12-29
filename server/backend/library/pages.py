"""The web screens (S4, devlog 20261207_P01 "웹 화면"): list, search, document
(Metadata · PDF · Text), upload, and the processing status for admins.

Server-rendered Django templates, no JavaScript framework. What a page may show
follows the API: every listed document for anyone signed in, one's own sources
and collections only to oneself, orphan documents only to admins.
"""
import hashlib
import re
import time
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import (
    Case,
    Count,
    F,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
    TextField,
    Value,
    When,
)
from django.db.models.fields.json import KT
from django.db.models.functions import Coalesce, Lower
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from pipeline.models import StageRun, WorkerHeartbeat
from pipeline.ocr_stage import enqueue, load_json
from pmserver import admin_gate

from . import blobs, figure_rows, refs, server_collections
from . import items as item_edits
from .blobs import BlobError, store
from .display import format_creators
from .documents import add_upload, document_for
from .models import (
    Collection,
    CollectionDocument,
    Document,
    Item,
    ItemFile,
    Reference,
    Source,
    Stage,
)
from .queries import (
    ALL,
    MINE,
    hidden_collection_ids,
    my_item_files,
    peer_ids,
    shared_source_documents,
    visible_collections,
    visible_documents,
)
from .search import MODES as SEARCH_MODES
from .search import collection_documents, search, shown_subtree, subtree_ids, with_snippets
from .snapshot import FOLDER_ROOT
from .text_view import (
    PAGES_PER_VIEW,
    document_html,
    figure_crop,
    page_texts,
    snippet_html,
    view_start,
)

PAGE_SIZE = 50
QUEUE_PAGE = 100          # rows of the OCR queue fetched at a time (processing status)
#: Items that carry no bibliography of their own: a folder's PDF ('document'; '' from an older client),
#: a Zotero PDF with no parent ('attachment').
BARE_ITEM_TYPES = ('', 'document', 'attachment')


def _edit_form(item, doc, info) -> dict:
    """The edit form's values: the item's own once edited, else what is shown for it now
    (the display bibliography, Info's volume·issue·pages) — so a save keeps what was right."""
    if not _bare(item):
        return {'title': item.title, 'authors': item_edits.author_lines(item.creators_json), 'year': item.year,
                'journal': item.journal, 'volume': item.volume, 'issue': item.issue, 'pages': item.pages,
                'doi': item.doi}
    return {'title': doc.title, 'authors': '\n'.join(a.strip() for a in doc.authors.split(';') if a.strip()),
            'year': doc.year, 'journal': doc.journal, 'volume': getattr(info, 'volume', '') or '',
            'issue': getattr(info, 'issue', '') or '', 'pages': getattr(info, 'pages', '') or '', 'doi': doc.doi}


def _bare(item) -> bool:
    """No record of its own, and none written on the web (library.items)."""
    return item.item_type in BARE_ITEM_TYPES and item.edited_at is None
SORT_COLUMNS = (('title', gettext_lazy('Title')), ('authors', gettext_lazy('Authors')), ('year', gettext_lazy('Year')))
SORTS = {k for k, _ in SORT_COLUMNS}
SHA256_RE = re.compile(r'[0-9a-f]{64}')
TABS = ('metadata', 'pdf', 'text', 'refs', 'figs')
#: Figures in one view of the Figures tab: a monograph has hundreds of plates.
FIGURES_PER_VIEW = 40
PAUSE_NAME = 'pipeline.stop'      # the worker's pause file (pipeline_worker.PAUSE_NAME)


def _reach(request):
    """The documents a reader may open: those in anyone's list — and, for an admin past
    the admin password (pmserver.admin_gate), also those no list holds any more."""
    if request.user.is_staff and admin_gate.unlocked(request):
        return Document.objects
    return visible_documents(request.user, ALL)


def _visible(request, sha256: str) -> Document:
    base = _reach(request)
    doc = base.filter(sha256=sha256.lower()).first()
    if doc is None:
        raise Http404('no such document')
    return doc


def _tree(sources, selected: Collection | None = None, hidden: frozenset = frozenset()) -> list[dict]:
    """These sources, each with its live collections depth-first, by name — leaving out
    `hidden` ones (a group member's private collections). Each entry says whether it has
    children (a foldable <details>), whether it starts open (on the way to the selected
    collection), whether it is private (itself or under a private one) and how many
    <details> close after it."""
    open_ids: set = set()
    c = selected
    while c is not None:
        open_ids.add(c.pk)
        c = c.parent
    out = []
    for source in sources:
        colls = [c for c in Collection.objects.filter(source=source, removed_at__isnull=True).order_by('name')
                 if c.pk not in hidden]
        private = hidden_collection_ids([source.user_id])
        children: dict = {}
        for c in colls:
            children.setdefault(c.parent_id, []).append(c)
        flat: list = []

        def walk(parent_id, depth, children=children, flat=flat, private=private):
            for c in children.get(parent_id, []):
                flat.append({'collection': c, 'depth': depth, 'branch': c.pk in children,
                             'open': c.pk in open_ids, 'private': c.pk in private})
                walk(c.pk, depth + 1)
        # A folder source is itself a collection (snapshot.with_folder_root): its line in
        # the tree stands for that collection, and its sub-folders hang under it.
        root = next((c for c in children.get(None, []) if source.kind == Source.DIRECTORY and c.key == FOLDER_ROOT),
                    None)
        walk(root.pk if root else None, 0)
        for i, e in enumerate(flat):
            following = flat[i + 1]['depth'] if i + 1 < len(flat) else 0
            e['closes'] = range(e['depth'] + e['branch'] - following)
        out.append({'source': source, 'collections': flat, 'root': root,
                    'root_private': root is not None and root.pk in private})
    return out


def _shared_tree(user, selected: Collection | None = None) -> list[dict]:
    """My groups' sources and their collections, private ones left out — and a source with
    nothing left to show (no shared collection, no shared document: an empty Uploads, say)
    not at all; every member has one (12-10). A source of loose PDFs with no collection
    stays: its name lists them."""
    peers = peer_ids(user)
    sources = Source.objects.filter(user_id__in=peers).select_related('user').order_by('user__username', 'kind', 'name')
    return [s for s in _tree(sources, selected, frozenset(hidden_collection_ids(peers)))
            if s['collections'] or shared_source_documents(user, s['source']).exists()]


def _my_collection(request) -> Collection | None:
    """The selected collection: one of mine, or (in "all") one my groups share."""
    cid = request.GET.get('collection', '')
    if not cid:
        return None
    c = visible_collections(request.user).filter(pk=cid if cid.isdigit() else 0).select_related('source').first()
    if c is None:
        raise Http404('no such collection')
    return c


@login_required
@require_POST
def collection_private(request, pk: int):
    """The owner marks a collection private (only me) or shared with their groups again."""
    c = Collection.objects.filter(pk=pk, source__user=request.user).first()
    if c is None:
        raise Http404('no such collection of yours')
    c.private = request.POST.get('private') == '1'
    c.save(update_fields=['private'])
    return redirect(reverse('web-library') + f'?scope=mine&collection={c.pk}')


# ── list ────────────────────────────────────────────────────────────────────

@login_required
@require_GET
def library(request):
    scope = request.GET.get('scope', MINE)
    scope = scope if scope in (ALL, MINE) else MINE
    collection = _my_collection(request)
    source_id = request.GET.get('source', '')
    server = server_collections.server_source(request.user)
    picked_source = (Source.objects.filter(pk=int(source_id)).select_related('user').first()
                     if source_id.isdigit() else None)
    section = scope
    if collection is not None and collection.source.kind == Source.SERVER or \
            picked_source is not None and picked_source.kind == Source.SERVER:
        # A server collection holds documents, not items (library.server_collections).
        owner = (collection.source if collection is not None else picked_source).user_id
        section = MINE if owner == request.user.id else ALL
        scope = ALL
    elif collection is not None and scope == MINE and collection.source.user_id != request.user.id:
        scope = ALL                       # a group member's collection lists documents, not my items
    selected = request.GET.get('d', '').lower()
    mine_sources = sorted(Source.objects.filter(user=request.user),
                          key=lambda s: (s.kind != Source.SERVER, s.kind, s.name))   # server collections first
    ctx = {'scope': scope, 'section': section, 'collection': collection,
           'server_source': server, 'server_choices': server_collections.choices(request.user),
           'own_server': collection is not None and collection.source_id == server.pk,
           'tree': _tree(mine_sources, collection),
           'shared_tree': _shared_tree(request.user, collection),
           'selected': selected if SHA256_RE.fullmatch(selected) else ''}

    sort = request.GET.get('sort', 'title')
    sort = sort if sort in SORTS else 'title'
    direction = 'desc' if request.GET.get('dir') == 'desc' else 'asc'
    base = {'scope': scope}
    if collection is not None:
        base['collection'] = collection.pk
    elif source_id.isdigit():
        base['source'] = source_id
    ctx.update(sort=sort, dir=direction, sort_columns=SORT_COLUMNS, qs_base=urlencode(base) + '&')

    if scope == MINE:
        # My items — with my bibliography — rather than documents (P01 "표시 서지").
        items = Item.objects.live().filter(source__user=request.user)
        if collection is not None:
            items = items.filter(collections__in=subtree_ids(collection)).distinct()
            ctx['private_from'] = _private_ancestor(collection)
        elif source_id.isdigit():
            items = items.filter(source_id=int(source_id))
            ctx['source_id'] = int(source_id)
        # An item with no record of its own — a PDF in a synced folder, a Zotero PDF with no
        # parent — shows (and sorts by) its document's display bibliography: the Info
        # extraction once there is one, else the file name (12-10).
        first_file = ItemFile.objects.filter(item=OuterRef('pk'), document__isnull=False).order_by('key')
        doc_field = lambda f: Subquery(first_file.values(f'document__{f}')[:1])  # noqa: E731
        bare = Q(item_type__in=BARE_ITEM_TYPES, edited_at__isnull=True)
        items = _sorted(items.annotate(
            show_title=Case(When(bare, then=Coalesce(doc_field('title'), Value(''))), default=F('title'),
                            output_field=TextField()),
            show_year=Case(When(bare, then=Coalesce(doc_field('year'), Value(''))), default=F('year'),
                           output_field=TextField()),
            first_author=Case(When(bare, then=Coalesce(doc_field('authors'), Value(''))),
                              default=Coalesce(KT('creators_json__0__lastName'), KT('creators_json__0__name'),
                                               Value(''), output_field=TextField()),
                              output_field=TextField())),
                        {'title': 'show_title', 'authors': 'first_author', 'year': 'show_year'}[sort], direction)
        items = items.prefetch_related(
            Prefetch('files', queryset=ItemFile.objects.select_related('document').order_by('key')))
        page = Paginator(items, PAGE_SIZE).get_page(request.GET.get('page'))
        ctx['rows'] = [{'item': it, 'title': it.show_title, 'year': it.show_year,
                        'creators': (it.first_author if _bare(it)
                                     else format_creators(it.creators_json)),
                        'docs': [f.document for f in it.files.all() if f.document]} for it in page]
    else:
        docs = visible_documents(request.user, ALL)
        if collection is not None:
            docs = docs.filter(pk__in=collection_documents(collection, shown_subtree(request.user, collection)))
        elif source_id.isdigit():
            # A group member's source (the shared tree's link to it); my own lists under "mine".
            src = picked_source
            if src is None:
                raise Http404('no such source')
            if src.kind == Source.SERVER:          # every document in its (shown) collections
                if src.user_id != request.user.id and src.user_id not in peer_ids(request.user):
                    raise Http404('no such source')
                hidden = hidden_collection_ids([src.user_id]) if src.user_id != request.user.id else set()
                docs = docs.filter(pk__in=CollectionDocument.objects.filter(collection__source=src)
                                   .exclude(collection_id__in=hidden).values('document_id'))
            else:
                docs = docs.filter(pk__in=shared_source_documents(request.user, src).values('pk'))
            ctx.update(source_id=src.pk, shared_source=src)
        docs = _sorted(docs, sort, direction)
        page = Paginator(docs, PAGE_SIZE).get_page(request.GET.get('page'))
        ctx['documents'] = page
    ctx['page'] = page
    if request.GET.get('part'):          # endless scrolling asks for the next rows only
        return render(request, 'library/_rows.html', ctx)
    return render(request, 'library/list.html', ctx)


def _private_ancestor(collection: Collection) -> Collection | None:
    """The collection itself if private, else the nearest private one above it."""
    c = collection
    while c is not None:
        if c.private:
            return c
        c = c.parent
    return None


def _sorted(qs, field, direction):
    """Case-blind, blanks last either way, ties by pk — so pages never overlap."""
    key = Lower(field) if field != 'year' else F(field)
    blank = Case(When(**{field: ''}, then=1), default=0, output_field=IntegerField())
    return qs.order_by(blank, key.desc() if direction == 'desc' else key.asc(),
                       '-pk' if direction == 'desc' else 'pk')


# ── search ──────────────────────────────────────────────────────────────────

#: Results are ranked as a whole (the title tier reorders), then shown a page at a time.
SEARCH_CAP = 1000
SEARCH_PER_PAGE = 50
SEARCH_CACHE_SECONDS = 600


@login_required
@require_GET
def search_page(request):
    q = request.GET.get('q', '').strip()
    scope = request.GET.get('scope', MINE)
    scope = scope if scope in (ALL, MINE) else MINE
    collection = _my_collection(request)
    results, took = [], None
    if q:
        # Endless scrolling asks again for each 50; a common word takes seconds, so the ranked
        # list is kept a while (a file cache the gunicorn workers share).
        # Who I share with and what they keep private are part of the key: a change shows at once.
        peers = sorted(peer_ids(request.user))
        sharing = (peers, sorted(hidden_collection_ids(peers)))
        mode = request.GET.get('mode') if request.GET.get('mode') in SEARCH_MODES else None
        key = 'search-ranked:' + hashlib.sha256(repr((request.user.pk, q, scope, collection and collection.pk, sharing,
                                                      mode or settings.PMSERVER_SEARCH_MODE)).encode()).hexdigest()
        cached = cache.get(key)
        if cached is None:
            started = time.monotonic()
            results = search(request.user, q, scope=scope, collection=collection, limit=SEARCH_CAP,
                             snippets=False, mode=mode)
            took = time.monotonic() - started
            cache.set(key, (results, took), SEARCH_CACHE_SECONDS)
        else:
            results, took = cached
    page = Paginator(results, SEARCH_PER_PAGE).get_page(request.GET.get('page'))
    hits = [dict(r, snippets=[{'page': m['page'], 'html': snippet_html(m['snippet'])} for m in r['matches']])
            for r in with_snippets(q, page.object_list)]
    selected = request.GET.get('d', '').lower()
    if request.GET.get('part'):
        return render(request, 'library/_hits.html', {'results': hits, 'page': page, 'selected': selected})
    return render(request, 'library/search.html', {
        'q': q, 'scope': scope, 'section': scope, 'collection': collection, 'results': hits,
        'page': page, 'total': len(results), 'capped': len(results) >= SEARCH_CAP, 'took': took,
        'tree': _tree(Source.objects.filter(user=request.user).order_by('kind', 'name'), collection),
        'shared_tree': _shared_tree(request.user, collection), 'selected': selected if SHA256_RE.fullmatch(selected) else ''})


# ── one document ────────────────────────────────────────────────────────────

def refs_page(request, doc) -> dict:
    ids = set(Reference.objects.filter(citing=doc, resolved__isnull=False).values_list('resolved_id', flat=True))
    ids |= set(Reference.objects.filter(resolved=doc).values_list('citing_id', flat=True))
    visible = set(_reach(request).filter(pk__in=ids).values_list('pk', flat=True))
    return refs.for_document(doc, visible)


# `embed=1`: the library's right-hand panel shows this page in an <iframe>, without
# the header; its own links keep `embed`.
@xframe_options_sameorigin
@login_required
@require_GET
def document(request, sha256: str):
    doc = _visible(request, sha256)
    tab = request.GET.get('tab', 'metadata')
    tab = tab if tab in TABS else 'metadata'
    embed = request.GET.get('embed') == '1'
    ctx = {'doc': doc, 'tab': tab, 'embed': embed, 'eq': 'embed=1&' if embed else '',
           'model_figures': len(model_figure_ids(doc))}
    if tab == 'metadata':
        mine = list(my_item_files(request.user, doc).prefetch_related('item__collections'))
        ctx['infos'] = list(doc.info_extractions.order_by('-extracted_at', '-id')[:5])
        ctx['my_items'] = [{'file': f, 'item': f.item, 'creators': format_creators(f.item.creators_json),
                            'bare': _bare(f.item), 'editable': item_edits.editable(request.user, f.item),
                            'form': _edit_form(f.item, doc, ctx['infos'][0] if ctx['infos'] else None),
                            'collections': [c.name for c in f.item.collections.all()]} for f in mine]
        from wiki.models import WikiIngest
        from wiki.views import can_read
        ctx['wiki_page'] = (WikiIngest.objects.filter(document=doc, state=WikiIngest.DONE).values_list('page', flat=True)
                            .first() if can_read(request.user) else None)
        ctx['server_in'] = list(server_collections.mine(request.user).filter(document_links__document=doc)
                                .order_by('name'))
        ctx['server_choices'] = [c for c in server_collections.choices(request.user)
                                 if c['pk'] not in {x.pk for x in ctx['server_in']}]
        ctx['holders'] = (ItemFile.objects.filter(document=doc, item__trashed=False, item__removed_at__isnull=True)
                          .values('item__source__user').distinct().count())
        ctx['runs'] = list(StageRun.objects.filter(document=doc).order_by('stage'))
    elif tab == 'text':
        raw = load_json(doc)
        if raw is not None:
            prefix = reverse('web-figure', args=[doc.sha256, 0, 0, 0, 0, 1]).rsplit('/0/0/0/0/1', 1)[0] + '/'
            total = len(page_texts(raw))
            at = request.GET.get('at', '1')
            start = view_start(total, int(at) if at.isdigit() else 1)
            ctx['text_html'], ctx['structured'] = document_html(doc, raw, prefix, start)
            if total > PAGES_PER_VIEW:
                ctx['windows'] = [{'first': w + 1, 'last': min(w + PAGES_PER_VIEW, total), 'on': w == start}
                                  for w in range(0, total, PAGES_PER_VIEW)]
    if tab == 'refs':
        ctx.update(refs_page(request, doc))
    if tab == 'figs':
        ctx.update(figures_page(doc, request.GET.get('at', '1'), request.GET.get('fig', '')))
    return render(request, 'library/document.html', ctx)


def model_figure_ids(doc) -> set[int]:
    """The document's figures with a 3-D model (and so a segmentation) on a panel —
    for the 3D chips on the Figures tab, its windows and its card headings, as the
    assistant marks them."""
    from .models import ReconModel
    return set(ReconModel.objects.filter(figure__document=doc, figure__dismissed=False, accepted=True)
               .exclude(key='').values_list('figure_id', flat=True))


def figures_page(doc, at: str, fig_id: str = '') -> dict:
    """The Figures tab: each figure cut from the PDF, its panel boxes over it, its
    caption and entries beside; a window of FIGURES_PER_VIEW at a time — or, with
    `fig`, that one figure alone (the assistant's answers link to it)."""
    from . import recon_views  # it imports this module
    rows = figure_rows.shown(doc)
    one = doc.figures.filter(pk=int(fig_id)).first() if fig_id.isdigit() else None
    if one is not None:
        v = figure_rows.view(one)
        v['img'] = reverse('web-figure', args=[doc.sha256, one.page, *v['bbox_page_1000']])
        recon_views.panel_links([one], [v])
        return {'figures': [v], 'figure_count': len(rows), 'one_figure': True,
                'figures_have_models': bool(v.get('models'))}
    first = (int(at) - 1) if at.isdigit() and int(at) > 0 else 0
    first = min(first, max(0, len(rows) - 1))
    first -= first % FIGURES_PER_VIEW
    out = []
    for fig in rows[first:first + FIGURES_PER_VIEW]:
        v = figure_rows.view(fig)
        v['img'] = reverse('web-figure', args=[doc.sha256, fig.page, *v['bbox_page_1000']])
        out.append(v)
    recon_views.panel_links(rows[first:first + FIGURES_PER_VIEW], out)
    ctx: dict = {'figures': out, 'figure_count': len(rows),
                 'figures_have_models': any(v.get('models') for v in out)}
    if len(rows) > FIGURES_PER_VIEW:
        modelled = model_figure_ids(doc)
        ctx['figure_windows'] = [{'first': w + 1, 'last': min(w + FIGURES_PER_VIEW, len(rows)), 'on': w == first,
                                  'models': sum(f.pk in modelled for f in rows[w:w + FIGURES_PER_VIEW])}
                                 for w in range(0, len(rows), FIGURES_PER_VIEW)]
    return ctx


# The PDF tab shows this in an <iframe> on our own page: same origin may frame it
# (everything else keeps DENY).
@xframe_options_sameorigin
@login_required
@require_GET
def document_pdf(request, sha256: str):
    doc = _visible(request, sha256)
    path = blobs.blob_path(doc.sha256)
    if not path.exists():
        raise Http404('the PDF is not on the server')
    name = ''.join(c for c in (doc.title or doc.sha256)[:120] if c.isalnum() or c in ' -_.,()') or doc.sha256
    response = FileResponse(open(path, 'rb'), content_type='application/pdf')   # noqa: SIM115 — FileResponse closes it
    response['Content-Disposition'] = f'inline; filename="{name.strip()}.pdf"'
    return response


# The chat's source pane opens a figure on its own in an <iframe>: same origin may frame it.
@xframe_options_sameorigin
@login_required
@require_GET
def document_figure(request, sha256: str, page: int, x0: int, y0: int, x1: int, y1: int):
    doc = _visible(request, sha256)
    try:
        path = figure_crop(doc.sha256, page, (x0, y0, x1, y1))
    except (ValueError, IndexError, OSError) as exc:
        raise Http404(str(exc)) from None
    except Exception:  # noqa: BLE001 — PDFium refuses the page: no picture rather than an error page
        raise Http404('cannot render this page') from None
    response = FileResponse(open(path, 'rb'), content_type='image/png')   # noqa: SIM115
    response['Cache-Control'] = 'private, max-age=86400'
    return response


# ── upload ──────────────────────────────────────────────────────────────────

@login_required
@require_http_methods(['GET', 'POST'])
def upload(request):
    error = ''
    if request.method == 'POST':
        f = request.FILES.get('file')
        collection = (request.POST.get('collection') or '').strip()[:255]
        if f is None:
            error = _('Choose a PDF file.')
        else:
            try:
                stored = store(f)
            except BlobError as exc:
                error = {'not_pdf': _('This is not a PDF.'), 'too_large': _('The file is too large.'),
                         'empty': _('The file is empty.')}.get(exc.code, str(exc))
            else:
                doc, _created = document_for(stored, request.user, priority=StageRun.UPLOAD)
                if doc.ocr_state != Stage.DONE:
                    enqueue(doc, StageRun.UPLOAD)
                add_upload(request.user, doc, f.name or 'upload.pdf', collection)
                return redirect('web-document', sha256=doc.sha256)
    return render(request, 'library/upload.html', {'error': error, 'section': 'upload',
                                                   'max_mb': settings.PMSERVER_MAX_UPLOAD_BYTES // (1024 * 1024)},
                  status=400 if error else 200)


# ── processing status (admins) ──────────────────────────────────────────────

#: The per-user table's columns after documents and pages: stage and the states counted.
_WAITING = (StageRun.PENDING, StageRun.SUBMITTED)
USER_COLUMNS = {'ocr_done': (StageRun.OCR, (StageRun.DONE,)), 'ocr_wait': (StageRun.OCR, _WAITING),
                'review_wait': (StageRun.REVIEW, _WAITING), 'figs_done': (StageRun.FIGS, (StageRun.DONE,)),
                'figs_wait': (StageRun.FIGS, _WAITING), 'embed_done': (StageRun.EMBED, (StageRun.DONE,))}


def _by_user() -> list[dict]:
    """How far each user's documents are, most documents first. A PDF several people
    have counts once, for whoever brought it first."""
    rows = {r['first_uploader']: {'name': r['first_uploader__username'], 'documents': r['n'], 'pages': r['pages'] or 0,
                                  'trouble': 0, **dict.fromkeys(USER_COLUMNS, 0)}
            for r in Document.objects.order_by().values('first_uploader', 'first_uploader__username')
            .annotate(n=Count('id'), pages=Sum('page_count'))}
    for r in (StageRun.objects.order_by().values('document__first_uploader', 'stage', 'state').annotate(n=Count('id'))):
        row = rows.get(r['document__first_uploader'])
        if row is None:                 # a document that came between the two queries
            continue
        if r['state'] in (StageRun.FAILED, StageRun.GAVE_UP):
            row['trouble'] += r['n']
        for column, (stage, states) in USER_COLUMNS.items():
            if r['stage'] == stage and r['state'] in states:
                row[column] += r['n']
    return sorted(rows.values(), key=lambda r: (-r['documents'], r['name'] or ''))


def _ocr_queue(after: tuple[int, int] | None = None, start: int = 0) -> dict:
    """The next rows of the OCR queue, in the order the worker takes them
    (`ocr_stage.run_pass`: priority, then id). Read on from the last row's (priority, id),
    not from a page number: the queue's head moves on while it is being read, and page
    numbers would skip as many rows as have left."""
    waiting = StageRun.objects.filter(stage=StageRun.OCR, state=StageRun.PENDING)
    if after is not None:
        waiting = waiting.filter(Q(priority__gt=after[0]) | Q(priority=after[0], id__gt=after[1]))
    runs = list(waiting.select_related('document__first_uploader').order_by('priority', 'id')[:QUEUE_PAGE + 1])
    more = len(runs) > QUEUE_PAGE
    runs = runs[:QUEUE_PAGE]
    now = timezone.now()
    for n, run in enumerate(runs, start + 1):
        run.place = n
        run.held = run.next_check_at is not None and run.next_check_at > now     # passed over until then
    return {'queue': runs, 'queue_next': f'{runs[-1].priority}:{runs[-1].pk}:{runs[-1].place}' if more else ''}


@staff_member_required(login_url='sign-in')
@require_GET
def status_queue(request):
    """The rows after `?after=<priority>:<id>:<place>`, for the queue's endless scrolling."""
    m = re.fullmatch(r'(\d{1,9}):(\d{1,18}):(\d{1,9})', request.GET.get('after', ''), re.ASCII)
    if m is None:
        raise Http404('no such place in the queue')
    priority, pk, place = map(int, m.groups())
    return render(request, 'library/_queue_rows.html', _ocr_queue((priority, pk), place))


def _pause_file() -> Path:
    return Path(settings.PMSERVER_DATA_DIR) / PAUSE_NAME


@staff_member_required(login_url='sign-in')
@require_GET
def status(request):
    by_stage: dict = {}
    for row in StageRun.objects.values('stage', 'state').annotate(n=Count('id')):
        by_stage.setdefault(row['stage'], {})[row['state']] = row['n']
    states = [s for s, _ in StageRun.STATES]
    counts = [(stage, [c.get(s, 0) for s in states]) for stage, c in sorted(by_stage.items())]
    beat = WorkerHeartbeat.objects.filter(name=WorkerHeartbeat.PIPELINE).first()
    return render(request, 'library/status.html', {
        'counts': counts, 'states': states, 'section': 'status',
        'beat': beat, 'beat_age': (timezone.now() - beat.beat_at).total_seconds() if beat else None,
        'paused': _pause_file().exists(),
        'trouble_total': sum(c.get(s, 0) for c in by_stage.values() for s in (StageRun.FAILED, StageRun.GAVE_UP)),
        'trouble': StageRun.objects.filter(state__in=[StageRun.FAILED, StageRun.GAVE_UP])
                   .select_related('document').order_by('-updated_at')[:100],
        'running': StageRun.objects.filter(state=StageRun.SUBMITTED).select_related('document').order_by('updated_at'),
        'documents': Document.objects.count(),
        'users': _by_user(),
        'reading': StageRun.objects.filter(stage=StageRun.OCR, state=StageRun.SUBMITTED)
                   .select_related('document__first_uploader').order_by('priority', 'id'),
        'queue_total': StageRun.objects.filter(stage=StageRun.OCR, state=StageRun.PENDING).count(),
        **_ocr_queue(),
    })


@staff_member_required(login_url='sign-in')
@require_POST
def status_pause(request):
    flag = _pause_file()
    if request.POST.get('pause') == '1':
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    else:
        flag.unlink(missing_ok=True)
    return redirect('web-status')


@staff_member_required(login_url='sign-in')
@require_POST
def status_retry(request, run_id: int):
    StageRun.objects.filter(pk=run_id, state__in=[StageRun.FAILED, StageRun.GAVE_UP]).update(
        state=StageRun.PENDING, attempts=0, error='', next_check_at=None, external_id='')
    return redirect(reverse('web-status') + '#failed')          # back to the list it was pressed in


@require_GET
def robots(request):
    return HttpResponse('User-agent: *\nDisallow: /\n', content_type='text/plain')
