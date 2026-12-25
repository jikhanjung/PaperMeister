"""Vectors on PostgreSQL with pgvector: halfvec and an HNSW index over cosine distance.

`ensure_schema` (manage.py embed_schema) makes the extension, the column and, when asked, the
index — after the backfill is the cheaper time to build it. A search asks the index for
enough candidates (`hnsw.ef_search`) and lets it carry on past filtered rows
(`hnsw.iterative_scan`, pgvector 0.8).
"""
import time

from django.conf import settings
from django.db import connection, transaction

INDEX = 'library_passagechunk_embedding_hnsw'
_ready_until = 0.0
_ready = False


def _literal(vec) -> str:
    return '[' + ','.join(f'{x:.6g}' for x in vec) + ']'


def _parse(text: str) -> list[float]:
    return [float(x) for x in text.strip('[]').split(',')]


def ready() -> bool:
    """The column is there (asked at most once a minute a process)."""
    global _ready, _ready_until
    if time.monotonic() < _ready_until:
        return _ready
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'library_passagechunk' "
                    "AND column_name = 'embedding'")
        _ready = cur.fetchone() is not None
    _ready_until = time.monotonic() + 60
    return _ready


def available() -> bool:
    """pgvector can be installed in this database."""
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
        return cur.fetchone() is not None


def ensure_schema(index: bool = False) -> list[str]:
    """Make what is missing; say what was made."""
    global _ready_until
    made, dim = [], settings.PMSERVER_EMBED_DIM
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        if cur.fetchone() is None:
            cur.execute('CREATE EXTENSION vector')
            made.append('extension vector')
        cur.execute("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                    "WHERE attrelid = 'library_passagechunk'::regclass AND attname = 'embedding' AND NOT attisdropped")
        row = cur.fetchone()
        if row is None:
            cur.execute(f'ALTER TABLE library_passagechunk ADD COLUMN embedding halfvec({dim})')
            made.append(f'column embedding halfvec({dim})')
        elif row[0] != f'halfvec({dim})':
            raise RuntimeError(f'library_passagechunk.embedding is {row[0]}, not halfvec({dim}): '
                               'a new dimension means dropping the column and embedding everything again')
        if index:
            cur.execute('SELECT 1 FROM pg_indexes WHERE indexname = %s', [INDEX])
            if cur.fetchone() is None:
                cur.execute(f'CREATE INDEX {INDEX} ON library_passagechunk '
                            'USING hnsw (embedding halfvec_cosine_ops)')
                made.append(f'index {INDEX}')
    _ready_until = 0.0
    return made


def store(rows):
    with connection.cursor() as cur:
        cur.executemany('UPDATE library_passagechunk SET embedding = %s::halfvec WHERE id = %s',
                        [(_literal(vec), cid) for cid, vec in rows])


def nearest(vec, k, exclude=None):
    q = _literal(vec)
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute('SELECT set_config(%s, %s, true), set_config(%s, %s, true)',
                    ['hnsw.ef_search', str(max(40, min(k, 1000))), 'hnsw.iterative_scan', 'relaxed_order'])
        cur.execute('SELECT id, document_id, page, embedding <=> %s::halfvec AS d FROM library_passagechunk '
                    'WHERE embedding IS NOT NULL' + (' AND document_id <> %s' if exclude else '')
                    + ' ORDER BY embedding <=> %s::halfvec LIMIT %s',
                    [q] + ([exclude] if exclude else []) + [q, k])
        rows = cur.fetchall()
    return sorted(rows, key=lambda r: r[3])     # relaxed order: nearly sorted


def of_document(doc_id, page=None):
    with connection.cursor() as cur:
        cur.execute('SELECT embedding::text FROM library_passagechunk WHERE document_id = %s AND embedding IS NOT NULL'
                    + (' AND page = %s' if page is not None else '') + ' ORDER BY page, ord',
                    [doc_id] + ([page] if page is not None else []))
        return [_parse(t) for (t,) in cur.fetchall()]
