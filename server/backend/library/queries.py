"""Which Documents and Collections a user sees (devlog 20261207_P01 "보이는 범위";
groups and private collections, 12-09).

- mine: documents my own sources' live items point at.
- all:  mine, and those of the people who share a group with me — except items in a
        collection its owner made private (or one under it). Someone in no group sees
        only their own.
A Document no live item points at is kept but listed by neither (the admin, past the
admin password, may still open it — pages._reach).
"""
from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q, QuerySet

from .models import Collection, Document, ItemCollection, ItemFile

ALL, MINE = 'all', 'mine'
SCOPES = (ALL, MINE)


def _live_files():
    return ItemFile.objects.filter(document=OuterRef('pk'), item__trashed=False,
                                   item__removed_at__isnull=True)


def peer_ids(user) -> set[int]:
    """The people who share a group with this user (not the user)."""
    groups = user.groups.all()
    return set(get_user_model().objects.filter(groups__in=groups, is_active=True)
               .exclude(pk=user.pk).values_list('pk', flat=True))


def hidden_collection_ids(owner_ids) -> set[int]:
    """Collections of these owners that others don't see: a private one and every one under it."""
    rows = list(Collection.objects.filter(source__user_id__in=owner_ids).values_list('pk', 'parent_id', 'private'))
    kids: dict = {}
    for pk, parent, _private in rows:
        kids.setdefault(parent, []).append(pk)
    hidden, frontier = set(), [pk for pk, _parent, private in rows if private]
    while frontier:
        hidden.update(frontier)
        frontier = [k for f in frontier for k in kids.get(f, []) if k not in hidden]
    return hidden


def visible_documents(user, scope: str = ALL) -> QuerySet[Document]:
    files = _live_files()
    if scope == MINE:
        return Document.objects.filter(Exists(files.filter(item__source__user=user)))
    peers = peer_ids(user)
    shared = Q(item__source__user_id__in=peers)
    if peers:
        hidden = hidden_collection_ids(peers)
        if hidden:
            shared &= ~Exists(ItemCollection.objects.filter(item=OuterRef('item'), collection_id__in=hidden))
    return Document.objects.filter(Exists(files.filter(Q(item__source__user=user) | shared)))


def shared_source_documents(user, source) -> QuerySet[Document]:
    """A group member's source as this user sees it: documents of its live items that are
    in none of the owner's private collections. Nothing if the owner is not a group member."""
    if source.user_id not in peer_ids(user):
        return Document.objects.none()
    files = _live_files().filter(item__source=source)
    hidden = hidden_collection_ids([source.user_id])
    if hidden:
        files = files.filter(~Exists(ItemCollection.objects.filter(item=OuterRef('item'), collection_id__in=hidden)))
    return Document.objects.filter(Exists(files))


def visible_collections(user) -> QuerySet[Collection]:
    """Live collections: my own, and my group's that aren't private (or under a private one)."""
    peers = peer_ids(user)
    live = Collection.objects.filter(removed_at__isnull=True)
    return live.filter(Q(source__user=user) | (Q(source__user_id__in=peers) & ~Q(pk__in=hidden_collection_ids(peers))))


def my_item_files(user, doc: Document):
    return (ItemFile.objects.filter(document=doc, item__source__user=user)
            .select_related('item', 'item__source').order_by('item__created_at', 'id'))
