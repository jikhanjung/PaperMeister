"""Vectors on SQLite: float16 BLOBs, and a scan of every row (tests, development)."""
import struct

from django.db import connection


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f'<{len(vec)}e', *vec)


def _unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f'<{len(blob) // 2}e', blob))


def ready() -> bool:
    with connection.cursor() as cur:
        cur.execute("SELECT 1 FROM pragma_table_info('library_passagechunk') WHERE name = 'embedding'")
        return cur.fetchone() is not None


def store(rows):
    with connection.cursor() as cur:
        cur.executemany('UPDATE library_passagechunk SET embedding = %s WHERE id = %s',
                        [(_pack(vec), cid) for cid, vec in rows])


def nearest(vec, k, exclude=None):
    with connection.cursor() as cur:
        cur.execute('SELECT id, document_id, page, embedding FROM library_passagechunk '
                    'WHERE embedding IS NOT NULL' + (' AND document_id != %s' if exclude else ''),
                    [exclude] if exclude else [])
        scored = [(cid, doc, page, 1.0 - sum(a * b for a, b in zip(vec, _unpack(blob), strict=True)))
                  for cid, doc, page, blob in cur.fetchall()]
    scored.sort(key=lambda r: r[3])
    return scored[:k]


def of_document(doc_id, page=None):
    with connection.cursor() as cur:
        cur.execute('SELECT embedding FROM library_passagechunk WHERE document_id = %s AND embedding IS NOT NULL'
                    + (' AND page = %s' if page is not None else '') + ' ORDER BY page, ord',
                    [doc_id] + ([page] if page is not None else []))
        return [_unpack(blob) for (blob,) in cur.fetchall()]
