"""Full-text search of the server's four texts, whichever database holds them.

The query language is FTS5's (words are ANDed, "a phrase", OR, NOT, prefix*), and so is
the ranking: `sqlite` asks FTS5, `postgres` computes the same over a tsvector. Nothing
outside this package names an FTS table or an operator of either.

    reading = fulltext.read(query)        # None: nothing in it to look for
    fulltext.passages(reading, n)         # [(document, page, passage, rank)], best (lowest) first
    fulltext.documents(reading, n)        # [(document, rank)]  — title and authors
    fulltext.figures(reading, n)          # [(figure, rank)]    — name and caption
    fulltext.entries(reading, n)          # [(figure, entry, rank)]
    fulltext.snippets(reading, ids)       # {passage: '... **word** ...'}
"""
from django.db import connection


def _engine():
    if connection.vendor == 'postgresql':
        from . import postgres
        return postgres
    from . import sqlite
    return sqlite


def read(query: str):
    query = (query or '').replace('\x00', ' ').strip()
    return _engine().read(query) if query else None


def passages(reading, n: int) -> list[tuple]:
    return _engine().passages(reading, n)


def documents(reading, n: int) -> list[tuple]:
    return _engine().documents(reading, n)


def figures(reading, n: int) -> list[tuple]:
    return _engine().figures(reading, n)


def entries(reading, n: int) -> list[tuple]:
    return _engine().entries(reading, n)


def snippets(reading, passage_ids: list[int]) -> dict[int, str]:
    return _engine().snippets(reading, passage_ids) if passage_ids else {}
