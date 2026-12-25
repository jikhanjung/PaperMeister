"""Stored embeddings and the nearest of them, whichever database holds them (devlog 20261225_P01).

PostgreSQL: a `halfvec(PMSERVER_EMBED_DIM)` column with an HNSW index (cosine), made by
`manage.py embed_schema` — pgvector must be in the database image. SQLite: a float16 BLOB,
searched by reading every row — for tests and development, not for a library.

    vectors.ready()                          # the column is there: vectors can be kept
    vectors.store([(chunk_id, vec), ...])
    vectors.nearest(vec, k, exclude=doc_id)  # [(chunk, document, page, distance)], nearest first
    vectors.of_document(doc_id, page=None)   # [vec]
Vectors given are L2-normalised (library.embeddings); distance is 1 − cosine.
"""
from django.db import connection


def _engine():
    if connection.vendor == 'postgresql':
        from . import postgres
        return postgres
    from . import sqlite
    return sqlite


def ready() -> bool:
    return _engine().ready()


def store(rows: list[tuple[int, list[float]]]) -> None:
    if rows:
        _engine().store(rows)


def nearest(vec: list[float], k: int, exclude: int | None = None) -> list[tuple[int, int, int, float]]:
    return _engine().nearest(vec, k, exclude)


def of_document(doc_id: int, page: int | None = None) -> list[list[float]]:
    return _engine().of_document(doc_id, page)


def mean(vectors: list[list[float]]) -> list[float]:
    """The normalised mean: one vector for a page or a paper."""
    from library.embeddings import normalise
    n = len(vectors)
    return normalise([sum(col) / n for col in zip(*vectors, strict=True)])
