"""A folder as a source: every PDF under it is an item (keyed by its path relative
to the folder), every sub-folder holding PDFs a collection (keyed by its relative
path, parent = the folder above). Hidden folders and files are skipped.

Moving or renaming a file is, to the server, one item removed and one added —
with the same hash, so it ties to the same Document and nothing is redone.
"""
import os
from pathlib import Path, PurePosixPath

from ..hashcache import HashCache
from . import Scan


def scan(root: Path, cache: HashCache, *, version_tag: str = '') -> Scan:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f'not a folder: {root}')
    out = Scan(snapshot={})
    items, folders = [], set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
        for name in sorted(filenames):
            if name.startswith('.') or not name.lower().endswith('.pdf'):
                continue
            path = Path(dirpath) / name
            rel = PurePosixPath(path.relative_to(root).as_posix())
            try:
                sha, md5, size = cache.get(path)
            except OSError as exc:
                out.skipped.append(f'{rel}: {exc}')
                continue
            folders.update(folders_above(rel))
            item = pdf_item(rel, sha, md5, size)
            items.append(item)
            out.local[(item['key'], item['key'])] = path
    collections = folder_collections(folders)
    out.snapshot = {'source_version': version_tag, 'collections': collections, 'items': items}
    return out


def folders_above(rel: PurePosixPath) -> list[str]:
    return [str(p) for p in rel.parents if str(p) != '.']


def pdf_item(rel: PurePosixPath, sha: str, md5: str, size: int) -> dict:
    key, coll = str(rel), '' if str(rel.parent) == '.' else str(rel.parent)
    return {'key': key, 'item_type': 'document', 'title': '', 'collections': [coll] if coll else [],
            'files': [{'key': key, 'filename': rel.name, 'sha256': sha, 'md5': md5, 'size': size}]}


def folder_collections(folders: set[str]) -> list[dict]:
    return [{'key': f, 'name': PurePosixPath(f).name,
             'parent': '' if str(PurePosixPath(f).parent) == '.' else str(PurePosixPath(f).parent)}
            for f in sorted(folders)]


def listing(root: Path) -> dict[str, tuple[int, int]]:
    """Every PDF under the folder, as `scan` would take it: relative path → (size, mtime_ns).
    Reads directory entries only, no file — cheap enough for every minute, on a network
    drive too. A sub-folder that cannot be read is passed over, as os.walk does in `scan`."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f'not a folder: {root}')
    out: dict[str, tuple[int, int]] = {}
    stack = [(str(root), '')]
    while stack:
        folder, prefix = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            if not prefix:
                raise
            continue
        for e in entries:
            if e.name.startswith('.'):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if not e.is_junction():
                        stack.append((e.path, f'{prefix}{e.name}/'))
                elif e.name.lower().endswith('.pdf') and e.is_file():
                    st = e.stat()
                    out[prefix + e.name] = (st.st_size, st.st_mtime_ns)
            except OSError:     # gone between the two
                continue
    return out
