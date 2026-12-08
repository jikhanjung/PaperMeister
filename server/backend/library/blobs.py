"""PDF bytes on disk: `<data>/blobs/ab/cd/<sha256>.pdf`, written once, never edited.

An upload streams into `<data>/tmp/`, hashing as it goes. Only when the bytes look
like a PDF, fit the size limit and (for a PUT by hash) match the hash the client
named does the file move into place — a rename within one filesystem, so a reader
never sees half a file. If the blob is already there the new copy is dropped.
"""
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

CHUNK = 1 << 20
#: PDF readers accept up to 1 KiB of junk before the header; so do we.
HEADER_WINDOW = 1024


class BlobError(Exception):
    """The upload was refused. `code` names why, for the API's error body."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Stored:
    sha256: str
    md5: str
    size: int
    path: Path
    created: bool        # False: the blob was already there


def data_dir() -> Path:
    return Path(settings.PMSERVER_DATA_DIR)


def blob_path(sha256: str) -> Path:
    return data_dir() / 'blobs' / sha256[:2] / sha256[2:4] / f'{sha256}.pdf'


def ocr_json_path(sha256: str) -> Path:
    """The OCR result (Chandra2 JSON) for the PDF with this hash, beside the blobs."""
    return data_dir() / 'ocr_json' / sha256[:2] / sha256[2:4] / f'{sha256}.json'


def is_sha256(value: str) -> bool:
    return len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def store(stream, *, expect_sha256: str | None = None, limit: int | None = None) -> Stored:
    """Read `stream` (anything with .read(n)) to the end and keep it as a blob.
    `limit` overrides the upload size limit (the library import takes any size)."""
    limit = settings.PMSERVER_MAX_UPLOAD_BYTES if limit is None else limit
    tmp_dir = data_dir() / 'tmp'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    sha, md5, size = hashlib.sha256(), hashlib.md5(usedforsecurity=False), 0
    head = b''
    fd, tmp_name = tempfile.mkstemp(dir=tmp_dir, suffix='.part')
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, 'wb') as out:
            while chunk := stream.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise BlobError('too_large', f'larger than {limit} bytes')
                if len(head) < HEADER_WINDOW:
                    head += chunk[:HEADER_WINDOW - len(head)]
                sha.update(chunk)
                md5.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if size == 0:
            raise BlobError('empty', 'no bytes received')
        if b'%PDF-' not in head:
            raise BlobError('not_pdf', 'not a PDF (no %PDF- header)')
        digest = sha.hexdigest()
        if expect_sha256 is not None and digest != expect_sha256:
            raise BlobError('hash_mismatch', f'received bytes hash to {digest}')

        final = blob_path(digest)
        if final.exists():
            return Stored(digest, md5.hexdigest(), size, final, created=False)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, final)
        return Stored(digest, md5.hexdigest(), size, final, created=True)
    finally:
        tmp.unlink(missing_ok=True)
