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
            parent = rel.parent
            coll = '' if str(parent) == '.' else str(parent)
            while str(parent) != '.':
                folders.add(str(parent))
                parent = parent.parent
            key = str(rel)
            items.append({'key': key, 'item_type': 'document', 'title': '',
                          'collections': [coll] if coll else [],
                          'files': [{'key': key, 'filename': name, 'sha256': sha, 'md5': md5, 'size': size}]})
            out.local[(key, key)] = path
    collections = [{'key': f, 'name': PurePosixPath(f).name,
                    'parent': '' if str(PurePosixPath(f).parent) == '.' else str(PurePosixPath(f).parent)}
                   for f in sorted(folders)]
    out.snapshot = {'source_version': version_tag, 'collections': collections, 'items': items}
    return out
