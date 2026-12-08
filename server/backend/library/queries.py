"""Which Documents a user sees (devlog 20261207_P01, "보이는 범위").

- all:  every Document some live item points at — anyone signed in sees these.
- mine: those my own sources' live items point at.
A Document no live item points at is kept but listed by neither.
"""
from django.db.models import Exists, OuterRef, QuerySet

from .models import Document, ItemFile

ALL, MINE = 'all', 'mine'
SCOPES = (ALL, MINE)


def _live_files():
    return ItemFile.objects.filter(document=OuterRef('pk'), item__trashed=False,
                                   item__removed_at__isnull=True)


def visible_documents(user, scope: str = ALL) -> QuerySet[Document]:
    files = _live_files()
    if scope == MINE:
        files = files.filter(item__source__user=user)
    return Document.objects.filter(Exists(files))


def my_item_files(user, doc: Document):
    return (ItemFile.objects.filter(document=doc, item__source__user=user)
            .select_related('item', 'item__source').order_by('item__created_at', 'id'))
