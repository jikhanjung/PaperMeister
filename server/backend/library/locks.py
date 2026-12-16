"""One writer at a time for one document, or one source.

On SQLite a transaction holds the whole file from its first line, so whatever it reads
stays true until it commits. On PostgreSQL two overlap: the same document's passages
replaced twice at once would both stay. Whoever replaces a document's rows, or reads them to
decide what to write, takes the document first. Always inside transaction.atomic(), documents
in the order of their ids, and a source before its documents — then no two wait for each other.
"""
from collections.abc import Iterable

from .models import Document, Source


def lock_document(pk: int) -> None:
    lock_documents([pk])


def lock_documents(pks: Iterable[int]) -> None:
    # no_key: rows that point to the document (its passages, its files) can still be added.
    list(Document.objects.select_for_update(no_key=True).filter(pk__in=sorted(pks)).order_by('pk').values_list('pk'))


def lock_source(pk: int) -> Source:
    """The source as it is now, held."""
    return Source.objects.select_for_update(no_key=True).get(pk=pk)
