"""Server collections: the user's own collections, made and changed on the web (P01 2026-12-10).

Zotero, folder and upload collections mirror their source and are read-only here (a
snapshot would undo an edit). Each user has one server source; its collections are made,
renamed, moved and deleted on the web, and hold documents — put in and taken out freely —
rather than items, so a paper that is both in Zotero and in a folder is one line.
"Copy to server collections" starts one from any collection the reader can see.

A server collection shows a reader only documents they may see anyway, and only
documents the owner may see go in: putting a document in a collection never shows it to
anyone new. Private works as for every collection (the collection and those under it).
"""
import uuid

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .models import Collection, CollectionDocument, Document, ItemFile, Source
from .queries import ALL, hidden_collection_ids, visible_collections, visible_documents
from .search import subtree_ids

NAME_MAX = 255
#: Documents put in or taken out at once — a page of the list is 50; "select all" may grow.
DOCS_MAX = 2000


def server_source(user) -> Source:
    """The user's server source, made on first use."""
    source, _created = Source.objects.get_or_create(
        user=user, kind=Source.SERVER, defaults={'name': 'Server collections', 'external_id': ''})
    return source


def mine(user):
    """My live server collections."""
    return Collection.objects.filter(source__user=user, source__kind=Source.SERVER, removed_at__isnull=True)


def choices(user) -> list[dict]:
    """My server collections as a flat, indented list for a <select>: depth-first by name."""
    colls = list(mine(user).order_by('name'))
    kids: dict = {}
    for c in colls:
        kids.setdefault(c.parent_id, []).append(c)
    out: list[dict] = []

    def walk(parent_id, depth):
        for c in kids.get(parent_id, []):
            out.append({'pk': c.pk, 'name': c.name, 'depth': depth, 'pad': '  ' * depth})
            walk(c.pk, depth + 1)
    walk(None, 0)
    return out


def _new_key() -> str:
    return f's:{uuid.uuid4().hex}'


def _name(request, field='name') -> str:
    return ' '.join(request.POST.get(field, '').split())[:NAME_MAX]


def _mine_or_404(user, pk) -> Collection:
    c = mine(user).filter(pk=pk).first()
    if c is None:
        raise Http404('no such server collection of yours')
    return c


def _parent(user, raw) -> Collection | None:
    """The parent picked in a form: '' for the top, else one of my server collections."""
    raw = (raw or '').strip()
    return _mine_or_404(user, int(raw)) if raw.isdigit() else None


def _back(request, fallback: str):
    nxt = request.POST.get('next', '')
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect(fallback)


def _list_url(c: Collection) -> str:
    return reverse('web-library') + f'?scope=mine&collection={c.pk}'


def _docs(request) -> list[Document]:
    """The documents named in the form (`doc`: sha256, repeated) that the user may see."""
    shas = [s.lower() for s in request.POST.getlist('doc')][:DOCS_MAX]
    return list(visible_documents(request.user, ALL).filter(sha256__in=shas))


# ── collections ────────────────────────────────────────────────────────────

@login_required
@require_POST
def create(request):
    name = _name(request)
    parent = _parent(request.user, request.POST.get('parent'))
    if not name:
        return _back(request, reverse('web-library'))
    c = Collection.objects.create(source=server_source(request.user), parent=parent, key=_new_key(), name=name)
    return redirect(_list_url(c))


@login_required
@require_POST
def rename(request, pk: int):
    c = _mine_or_404(request.user, pk)
    name = _name(request)
    if name:
        c.name = name
        c.save(update_fields=['name'])
    return redirect(_list_url(c))


@login_required
@require_POST
def move(request, pk: int):
    """Under another of my server collections, or to the top — never under itself."""
    c = _mine_or_404(request.user, pk)
    parent = _parent(request.user, request.POST.get('parent'))
    if parent is not None and parent.pk in subtree_ids(c):
        raise Http404('a collection cannot go under itself')
    c.parent = parent
    c.save(update_fields=['parent'])
    return redirect(_list_url(c))


@login_required
@require_POST
def delete(request, pk: int):
    """The collection and those under it go; the documents stay where else they are."""
    c = _mine_or_404(request.user, pk)
    parent = c.parent
    c.delete()                                   # cascades: children, document links
    return redirect(_list_url(parent) if parent else reverse('web-library') + '?scope=mine')


# ── documents in and out ───────────────────────────────────────────────────

@login_required
@require_POST
def add(request):
    """Put the chosen documents into one of my server collections (`target`)."""
    target = _mine_or_404(request.user, request.POST.get('target', '0') or 0) \
        if (request.POST.get('target') or '').isdigit() else None
    if target is None and request.POST.get('new_name', '').strip():
        target = Collection.objects.create(source=server_source(request.user), key=_new_key(),
                                           name=_name(request, 'new_name'))
    if target is None:
        raise Http404('no target collection')
    docs = _docs(request)
    have = set(CollectionDocument.objects.filter(collection=target, document__in=docs)
               .values_list('document_id', flat=True))
    CollectionDocument.objects.bulk_create([CollectionDocument(collection=target, document=d)
                                            for d in docs if d.pk not in have])
    return _back(request, _list_url(target))


@login_required
@require_POST
def remove(request, pk: int):
    """Take the chosen documents out of this server collection (not out of those under it)."""
    c = _mine_or_404(request.user, pk)
    shas = [s.lower() for s in request.POST.getlist('doc')][:DOCS_MAX]
    CollectionDocument.objects.filter(collection=c, document__sha256__in=shas).delete()
    return _back(request, _list_url(c))


# ── copy ───────────────────────────────────────────────────────────────────

@login_required
@require_POST
def copy(request, pk: int):
    """Copy a collection I can see — mine from any source, or a group member's shared one —
    with those under it into my server collections (under `parent`, or at the top). Each copy
    holds the documents directly in its original that I may see. The copy keeps no tie to it."""
    src = visible_collections(request.user).filter(pk=pk).select_related('source').first()
    if src is None:
        raise Http404('no such collection')
    parent = _parent(request.user, request.POST.get('parent'))
    hidden = set() if src.source.user_id == request.user.id else hidden_collection_ids([src.source.user_id])
    tree = [c for c in Collection.objects.filter(pk__in=subtree_ids(src)) if c.pk not in hidden]
    kids: dict = {}
    for c in tree:
        kids.setdefault(c.parent_id, []).append(c)
    seen = set(visible_documents(request.user, ALL).values_list('pk', flat=True))
    server = server_source(request.user)

    def docs_of(c: Collection) -> set[int]:
        if c.source.kind == Source.SERVER:
            ids = CollectionDocument.objects.filter(collection=c).values_list('document_id', flat=True)
        else:
            ids = ItemFile.objects.filter(item__collections=c, item__trashed=False, item__removed_at__isnull=True,
                                          document__isnull=False).values_list('document_id', flat=True)
        return set(ids) & seen

    with transaction.atomic():
        def clone(c: Collection, under: Collection | None) -> Collection:
            # A folder's own collection is named "/" in the tree's eyes; its copy takes the source's name.
            name = c.source.name if (c.parent_id is None and c.source.kind == Source.DIRECTORY and c.key == '/') \
                else c.name
            new = Collection.objects.create(source=server, parent=under, key=_new_key(), name=name)
            CollectionDocument.objects.bulk_create([CollectionDocument(collection=new, document_id=d)
                                                    for d in sorted(docs_of(c))])
            for k in sorted(kids.get(c.pk, []), key=lambda k: k.name.lower()):
                k.source = c.source
                clone(k, new)
            return new
        top = clone(src, parent)
    return redirect(_list_url(top))
