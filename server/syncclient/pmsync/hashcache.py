"""sha256 + md5 of local files, remembered by (path, size, mtime) so a second
sync of an unchanged folder reads nothing. One SQLite file in the data dir."""
import hashlib
import os
import sqlite3
import threading
from pathlib import Path

CHUNK = 1 << 20


def hash_file(path: Path) -> tuple[str, str]:
    sha, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
    with open(path, 'rb') as f:
        while chunk := f.read(CHUNK):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), md5.hexdigest()


class HashCache:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute('CREATE TABLE IF NOT EXISTS hashes (path TEXT PRIMARY KEY, size INTEGER, '
                         'mtime_ns INTEGER, sha256 TEXT, md5 TEXT)')
        self.hits = self.misses = 0
        self.on_hash = None     # on_hash(path, size): told before a file is read through, for progress

    def get(self, path: Path) -> tuple[str, str, int]:
        """(sha256, md5, size) of the file, hashing it only if it changed."""
        st = os.stat(path)
        key = str(Path(path).resolve())
        with self._lock:
            row = self._db.execute('SELECT size, mtime_ns, sha256, md5 FROM hashes WHERE path = ?',
                                   (key,)).fetchone()
        if row and row[0] == st.st_size and row[1] == st.st_mtime_ns:
            self.hits += 1
            return row[2], row[3], st.st_size
        if self.on_hash is not None:
            self.on_hash(Path(path), st.st_size)
        sha, md5 = hash_file(path)
        self.misses += 1
        with self._lock:
            self._db.execute('INSERT OR REPLACE INTO hashes VALUES (?, ?, ?, ?, ?)',
                             (key, st.st_size, st.st_mtime_ns, sha, md5))
            self._db.commit()
        return sha, md5, st.st_size

    def close(self) -> None:
        self._db.close()
