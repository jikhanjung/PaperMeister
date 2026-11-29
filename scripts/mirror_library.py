#!/usr/bin/env python3
"""Keep a read-only copy of the library (DB + PDFs + OCR JSON) on a share,
updated by manifest: the DB whole, the files only where they changed.
Plan and reader rules: devlog/20261129_P01_Library_Mirror_On_NAS.md.

    python scripts/mirror_library.py --target Z:\\PaperMeister\\library            # dry run: what would change
    python scripts/mirror_library.py --target Z:\\PaperMeister\\library --execute  # update the copy
    python scripts/mirror_library.py --check --target /nfs/temp-share/PaperMeister/library [--full]
    python scripts/mirror_library.py --source <mirror> --target <local data dir> --execute   # pull a copy
    python scripts/mirror_library.py --adopt <folder> --execute   # MANIFEST.tsv for files already there

The copy is laid out like the data directory:

    papermeister.db     a snapshot (online backup, journal_mode=DELETE: no WAL beside it)
    pdf_cache/ ocr_json/
    MANIFEST.tsv        path, size, mtime_ns, sha256 — every file, the DB too
    SNAPSHOT.json       when, from where, the DB's sha256 and counts
    README.md           how to read it
    .syncing            present while an update runs
    .trash/<ts>/        what the last update removed (one generation)
    db-history/         the DB before the last one

Order of an update: files in, then the DB, then removals, then MANIFEST and
SNAPSHOT — a reader that sees the old DB or the new one finds every file it
names. Nothing is written in place: a file goes to `<name>.part` and is
renamed over the old one, which also keeps a hard-linked older copy intact.
A file's sha256 is taken from the last MANIFEST when its size and mtime are
unchanged, so after the first run only changed files are read.

The source machine's lock `figure_queue.lock` is held while updating, so the
figure queue's ticks skip. Standard library only: the same file checks and
pulls on Linux.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile

FILE_DIRS = ('pdf_cache', 'ocr_json')
DB_NAME = 'papermeister.db'
MANIFEST = 'MANIFEST.tsv'
SNAPSHOT = 'SNAPSHOT.json'
SYNCING = '.syncing'
TRASH = '.trash'
DB_HISTORY = 'db-history'
SKIP_SUFFIXES = ('.part', '.tmp')
CHUNK = 8 << 20
#: Free space kept on the target beyond what an update writes.
MARGIN = 2 << 30


# ── manifest ─────────────────────────────────────────────────────────

class Entry:
    __slots__ = ('size', 'mtime_ns', 'sha256')

    def __init__(self, size: int, mtime_ns: int, sha256: str = ''):
        self.size, self.mtime_ns, self.sha256 = size, mtime_ns, sha256

    def __eq__(self, other):
        return (self.size, self.mtime_ns, self.sha256) == (other.size, other.mtime_ns, other.sha256)

    def __repr__(self):
        return f'Entry({self.size}, {self.mtime_ns}, {self.sha256[:8]})'


def read_manifest(root: str) -> dict[str, Entry]:
    path = os.path.join(root, MANIFEST)
    if not os.path.isfile(path):
        return {}
    out: dict[str, Entry] = {}
    with open(path, encoding='utf-8', newline='') as f:
        header = f.readline().rstrip('\n').split('\t')
        if header != ['path', 'size', 'mtime_ns', 'sha256']:
            raise SystemExit(f'{path}: unexpected header {header}')
        for line in f:
            p, size, mtime, sha = line.rstrip('\n').split('\t')
            out[p] = Entry(int(size), int(mtime), sha)
    return out


def write_manifest(root: str, entries: dict[str, Entry]) -> None:
    def write(f):
        f.write('path\tsize\tmtime_ns\tsha256\n')
        for p in sorted(entries):
            e = entries[p]
            f.write(f'{p}\t{e.size}\t{e.mtime_ns}\t{e.sha256}\n')
    _write_text(os.path.join(root, MANIFEST), write)


def _write_text(path: str, writer) -> None:
    """Write a small text file by `.part` + rename — never in place."""
    part = path + '.part'
    with open(part, 'w', encoding='utf-8', newline='\n') as f:
        writer(f)
    os.replace(part, path)


# ── files ────────────────────────────────────────────────────────────

def scan(root: str) -> dict[str, tuple[int, int]]:
    """Every file under the data folders: relative path ('/'-separated) → (size, mtime_ns)."""
    out: dict[str, tuple[int, int]] = {}
    for top in FILE_DIRS:
        base = os.path.join(root, top)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for name in filenames:
                if name.endswith(SKIP_SUFFIXES) or name.startswith('.'):
                    continue
                full = os.path.join(dirpath, name)
                st = os.stat(full)
                rel = os.path.relpath(full, root).replace(os.sep, '/')
                out[rel] = (st.st_size, st.st_mtime_ns)
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(CHUNK), b''):
            h.update(block)
    return h.hexdigest()


def copy_hashed(src: str, dst: str, mtime_ns: int | None = None) -> tuple[str, int]:
    """Copy through `dst.part` and rename, hashing what is written: the sha256
    names the bytes the copy holds even if the source changes meanwhile.
    The rename replaces the directory entry, so a hard link that shared the
    old file keeps the old content."""
    os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
    part = dst + '.part'
    h = hashlib.sha256()
    size = 0
    with open(src, 'rb') as fi, open(part, 'wb') as fo:
        for block in iter(lambda: fi.read(CHUNK), b''):
            h.update(block)
            fo.write(block)
            size += len(block)
    if mtime_ns is not None:
        os.utime(part, ns=(mtime_ns, mtime_ns))
    os.replace(part, dst)
    if os.path.getsize(dst) != size:
        raise OSError(f'{dst}: wrote {size} bytes, found {os.path.getsize(dst)}')
    return h.hexdigest(), size


# ── the plan ─────────────────────────────────────────────────────────

class Plan:
    def __init__(self):
        self.copy: list[str] = []          # new or stat changed: copied (and hashed) again
        self.keep: dict[str, Entry] = {}   # unchanged: sha256 reused
        self.delete: list[str] = []        # in the copy, gone from the source

    def bytes_to_copy(self, sizes: dict[str, int]) -> int:
        return sum(sizes[p] for p in self.copy)


def plan_from_stat(current: dict[str, tuple[int, int]], previous: dict[str, Entry]) -> Plan:
    """Source machine → copy: a file whose size and mtime match the last
    manifest is the same file; anything else is copied (and hashed on the way)."""
    plan = Plan()
    for p, (size, mtime) in current.items():
        old = previous.get(p)
        if old is not None and old.size == size and old.mtime_ns == mtime and old.sha256:
            plan.keep[p] = old
        else:
            plan.copy.append(p)
    plan.delete = sorted(p for p in previous if p != DB_NAME and p not in current)
    plan.copy.sort()
    return plan


def plan_from_manifest(source: dict[str, Entry], have: dict[str, Entry]) -> Plan:
    """Copy → another copy: both sides' sha256 are known; only content counts."""
    plan = Plan()
    for p, e in source.items():
        if p == DB_NAME:
            continue
        old = have.get(p)
        if old is not None and old.sha256 == e.sha256:
            plan.keep[p] = Entry(e.size, e.mtime_ns, e.sha256)
        else:
            plan.copy.append(p)
    plan.delete = sorted(p for p in have if p != DB_NAME and p not in source)
    plan.copy.sort()
    return plan


# ── the DB ───────────────────────────────────────────────────────────

def snapshot_db(src: str, work_dir: str) -> tuple[str, str, dict]:
    """A consistent copy of a live DB (online backup — safe while the app or
    the queue writes), in journal_mode=DELETE so it is one file, checked.
    Returns (path, sha256, counts)."""
    if not os.path.isfile(src):
        raise SystemExit(f'no database at {src}')   # connect() would create an empty one
    fd, tmp = tempfile.mkstemp(suffix='.db', dir=work_dir)
    os.close(fd)
    # As _db_snapshot.py: a plain connection, which only reads here. A
    # read-only one cannot open a WAL database whose -shm is not there yet.
    s = sqlite3.connect(src)
    d = sqlite3.connect(tmp)
    s.backup(d)
    s.close()
    d.execute('PRAGMA journal_mode=DELETE')
    ok = d.execute('PRAGMA quick_check').fetchone()[0]
    counts = {}
    for table, where in (('paper', 'trashed_at IS NULL'), ('paperfile', 'trashed_at IS NULL'),
                         ('figure', 'dismissed = 0')):
        try:
            counts[table] = d.execute(f'SELECT COUNT(*) FROM {table} WHERE {where}').fetchone()[0]
        except sqlite3.Error:
            pass
    d.close()
    if ok != 'ok':
        os.remove(tmp)
        raise SystemExit(f'snapshot failed quick_check: {ok}')
    return tmp, sha256_file(tmp), counts


def swap_db(target: str, new_db: str, stamp: str) -> None:
    """The DB before goes to db-history/ (one kept); the new one goes in by `.part` + rename."""
    dst = os.path.join(target, DB_NAME)
    hist = os.path.join(target, DB_HISTORY)
    if os.path.isfile(dst):
        os.makedirs(hist, exist_ok=True)
        for old in os.listdir(hist):
            os.remove(os.path.join(hist, old))
        os.replace(dst, os.path.join(hist, f'papermeister-{stamp}.db'))
    copy_hashed(new_db, dst)


# ── removals ─────────────────────────────────────────────────────────

def trash(target: str, paths: list[str], stamp: str) -> None:
    """Move removed files to .trash/<stamp>/, dropping the generation before."""
    base = os.path.join(target, TRASH)
    if os.path.isdir(base):
        for old in os.listdir(base):
            if old != stamp:
                shutil.rmtree(os.path.join(base, old), ignore_errors=True)
    for p in paths:
        src = os.path.join(target, *p.split('/'))
        if not os.path.exists(src):
            continue
        dst = os.path.join(base, stamp, *p.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)


# ── the lock the figure queue's ticks honour ─────────────────────────

class QueueLock:
    """`<data>/figure_queue.lock`, taken the way `figure_queue.RunLock` takes
    it (an OS lock on byte 0), so the ticks skip while the copy is made."""

    def __init__(self, path: str):
        self.path, self._f = path, None

    def acquire(self) -> bool:
        f = open(self.path, 'a+')
        try:
            if os.name == 'nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._f = f
        return True

    def release(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None


# ── update ───────────────────────────────────────────────────────────

README = """# PaperMeister library copy

Written by `scripts/mirror_library.py` on the machine named in SNAPSHOT.json — the
only place the library is changed. Read it; never write here.

- **Do not open `papermeister.db` here.** Copy it to a local disk, then open the copy
  read-only: `sqlite3.connect('file:<local copy>?mode=ro&immutable=1', uri=True)`.
  SQLite locking is not to be trusted on a network share. When SNAPSHOT.json's
  `db_sha256` equals your local copy's, there is nothing new to copy.
- PDFs (`pdf_cache/<attachment key>/<name>`) and OCR JSON (`ocr_json/<name>.<sha8>.json`)
  may be read in place.
- `.syncing` present: an update is running; some files may already be newer than the DB.
- Do not point the PaperMeister app at this folder. To use the app, pull a local copy:
  `python scripts/mirror_library.py --source <this folder> --target <local folder> --execute`
  (changes made there never come back here).
- `python scripts/mirror_library.py --check --target <this folder> [--full]` compares
  the files with MANIFEST.tsv.

Plan and rules: PaperMeister repository, devlog/20261129_P01_Library_Mirror_On_NAS.md.
"""


def _stamp() -> str:
    return datetime.datetime.now().strftime('%Y%m%d-%H%M%S')


def _commit() -> str:
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(['git', '-C', here, 'rev-parse', '--short', 'HEAD'], capture_output=True,
                              text=True, timeout=10).stdout.strip()
    except Exception:
        return ''


def _app_running() -> bool:
    if os.name != 'nt':
        return False
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq PaperMeister.exe'], capture_output=True,
                             text=True, timeout=20).stdout
        return 'PaperMeister.exe' in out
    except Exception:
        return False


def _human(n: int) -> str:
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n} B'
        n /= 1024
    return str(n)


def update(data_dir: str, target: str, execute: bool, verify: bool = False, say=print) -> int:
    """The source machine's update of the copy."""
    if not os.path.isdir(target):
        if not execute:
            say(f'{target} does not exist yet; --execute creates it')
        else:
            os.makedirs(target)
    previous = read_manifest(target) if os.path.isdir(target) else {}
    current = scan(data_dir)
    plan = plan_from_stat(current, previous)
    sizes = {p: s for p, (s, _) in current.items()}
    total = sum(sizes.values())
    say(f'source {data_dir}: {len(current)} files, {_human(total)}')
    say(f'copy {target}: {len(previous)} entries in {MANIFEST}')
    say(f'  to copy   {len(plan.copy):>7} files  {_human(plan.bytes_to_copy(sizes))}')
    say(f'  unchanged {len(plan.keep):>7} files')
    say(f'  to remove {len(plan.delete):>7} files (to {TRASH}/)')
    if not execute:
        say('Dry run — nothing written. The DB is always snapshotted and compared. Add --execute.')
        return 0
    if os.path.exists(os.path.join(target, SYNCING)):
        say(f'note: {SYNCING} was left by an unfinished update — this one repairs it')
    if _app_running():
        say('warning: the PaperMeister app is running; what it writes during the update may be half in')

    lock = QueueLock(os.path.join(data_dir, 'figure_queue.lock'))
    if not lock.acquire():
        say('the figure queue is running a pass — try again in a few minutes')
        return 1
    work = os.path.join(data_dir, 'tmp')
    os.makedirs(work, exist_ok=True)
    stamp = _stamp()
    snap = None
    try:
        snap, db_sha, counts = snapshot_db(os.path.join(data_dir, DB_NAME), work)
        db_size = os.path.getsize(snap)
        need = plan.bytes_to_copy(sizes) + db_size + MARGIN
        free = shutil.disk_usage(target).free
        if free < need:
            say(f'not enough room on the target: {_human(free)} free, {_human(need)} needed')
            return 1
        open(os.path.join(target, SYNCING), 'w').close()

        entries = dict(plan.keep)
        for i, p in enumerate(plan.copy, 1):
            src = os.path.join(data_dir, *p.split('/'))
            if not os.path.isfile(src):          # gone since the scan
                continue
            mtime = os.stat(src).st_mtime_ns
            sha, size = copy_hashed(src, os.path.join(target, *p.split('/')), mtime)
            entries[p] = Entry(size, mtime, sha)
            if i % 500 == 0:
                say(f'  copied {i}/{len(plan.copy)}')
        if verify:
            for p in plan.copy:
                if p in entries and sha256_file(os.path.join(target, *p.split('/'))) != entries[p].sha256:
                    raise SystemExit(f'verify failed: {p}')

        old_db = previous.get(DB_NAME)
        if old_db is None or old_db.sha256 != db_sha or not os.path.isfile(os.path.join(target, DB_NAME)):
            swap_db(target, snap, stamp)
            say(f'  DB replaced ({_human(db_size)}, sha256 {db_sha[:12]})')
        else:
            say('  DB unchanged')
        entries[DB_NAME] = Entry(db_size, os.stat(os.path.join(target, DB_NAME)).st_mtime_ns, db_sha)

        trash(target, plan.delete, stamp)

        write_manifest(target, entries)
        files = {p: e for p, e in entries.items() if p != DB_NAME}
        snapshot = {
            'created': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
            'source_host': platform.node(), 'source_dir': data_dir, 'commit': _commit(),
            'db_sha256': db_sha, 'db_size': db_size, 'counts': counts,
            'files': len(files), 'bytes': sum(e.size for e in files.values()),
            'copied': len(plan.copy), 'removed': len(plan.delete),
        }
        _write_text(os.path.join(target, SNAPSHOT), lambda f: json.dump(snapshot, f, indent=1))
        _write_text(os.path.join(target, 'README.md'), lambda f: f.write(README))
        os.remove(os.path.join(target, SYNCING))
        say(f'done: {len(plan.copy)} copied, {len(plan.delete)} removed; {len(files)} files, '
            f'{_human(snapshot["bytes"])} + DB')
        return 0
    finally:
        lock.release()
        if snap and os.path.exists(snap):
            os.remove(snap)


def pull(source: str, target: str, execute: bool, say=print) -> int:
    """Copy → a local folder (for the app, or another machine's copy)."""
    if os.path.exists(os.path.join(source, SYNCING)):
        say(f'{source} is being updated ({SYNCING}) — try again when it is done')
        return 1
    src_entries = read_manifest(source)
    if not src_entries:
        say(f'no {MANIFEST} in {source}')
        return 1
    have = read_manifest(target) if os.path.isdir(target) else {}
    plan = plan_from_manifest(src_entries, have)
    sizes = {p: e.size for p, e in src_entries.items()}
    db = src_entries.get(DB_NAME)
    db_new = db is not None and (have.get(DB_NAME) is None or have[DB_NAME].sha256 != db.sha256)
    say(f'from {source} to {target}: copy {len(plan.copy)} files ({_human(plan.bytes_to_copy(sizes))}), '
        f'unchanged {len(plan.keep)}, remove {len(plan.delete)}, DB {"new" if db_new else "unchanged"}')
    if not execute:
        say('Dry run — nothing written. Add --execute.')
        return 0
    os.makedirs(target, exist_ok=True)
    stamp = _stamp()
    open(os.path.join(target, SYNCING), 'w').close()
    entries = dict(plan.keep)
    for p in plan.copy:
        e = src_entries[p]
        sha, size = copy_hashed(os.path.join(source, *p.split('/')), os.path.join(target, *p.split('/')), e.mtime_ns)
        if sha != e.sha256:
            raise SystemExit(f'{p}: the copy is not what {MANIFEST} says (changed under us?)')
        entries[p] = Entry(size, e.mtime_ns, sha)
    if db is not None:
        if db_new:
            tmp = os.path.join(target, DB_NAME + '.incoming')
            sha, _ = copy_hashed(os.path.join(source, DB_NAME), tmp)
            if sha != db.sha256:
                os.remove(tmp)
                raise SystemExit(f'{DB_NAME}: sha256 differs from {MANIFEST}')
            swap_db(target, tmp, stamp)
            os.remove(tmp)
        entries[DB_NAME] = Entry(db.size, db.mtime_ns, db.sha256)
    trash(target, plan.delete, stamp)
    write_manifest(target, entries)
    snap = os.path.join(source, SNAPSHOT)
    if os.path.isfile(snap):
        copy_hashed(snap, os.path.join(target, SNAPSHOT))
    os.remove(os.path.join(target, SYNCING))
    say(f'done: {len(plan.copy)} copied, {len(plan.delete)} removed')
    return 0


def check(target: str, full: bool, say=print) -> int:
    """Compare a copy with its MANIFEST: missing, wrong size (or sha256 with
    --full), and files the manifest does not name."""
    entries = read_manifest(target)
    if not entries:
        say(f'no {MANIFEST} in {target}')
        return 1
    if os.path.exists(os.path.join(target, SYNCING)):
        say(f'note: {SYNCING} present — an update is running or was cut short')
    missing, wrong_size, wrong_sha = [], [], []
    for p, e in sorted(entries.items()):
        full_path = os.path.join(target, *p.split('/'))
        if not os.path.isfile(full_path):
            missing.append(p)
        elif os.path.getsize(full_path) != e.size:
            wrong_size.append(p)
        elif full and sha256_file(full_path) != e.sha256:
            wrong_sha.append(p)
    extra = sorted(set(scan(target)) - set(entries))
    say(f'{target}: {len(entries)} entries; missing {len(missing)}, wrong size {len(wrong_size)}'
        + (f', wrong sha256 {len(wrong_sha)}' if full else ' (sizes only; --full for sha256)')
        + f', not in manifest {len(extra)}')
    for name, rows in (('missing', missing), ('wrong size', wrong_size), ('wrong sha256', wrong_sha),
                       ('not in manifest', extra)):
        for p in rows[:20]:
            say(f'  {name}: {p}')
    return 1 if (missing or wrong_size or wrong_sha) else 0


def adopt(folder: str, execute: bool, say=print) -> int:
    """MANIFEST.tsv for a folder that already holds files in this layout, so a
    later pull or relay sends only what differs."""
    current = scan(folder)
    db = os.path.join(folder, DB_NAME)
    say(f'{folder}: {len(current)} files' + (' + DB' if os.path.isfile(db) else ''))
    if not execute:
        say('Dry run — nothing hashed or written. Add --execute.')
        return 0
    entries = {}
    for i, (p, (size, mtime)) in enumerate(sorted(current.items()), 1):
        entries[p] = Entry(size, mtime, sha256_file(os.path.join(folder, *p.split('/'))))
        if i % 1000 == 0:
            say(f'  hashed {i}/{len(current)}')
    if os.path.isfile(db):
        st = os.stat(db)
        entries[DB_NAME] = Entry(st.st_size, st.st_mtime_ns, sha256_file(db))
    write_manifest(folder, entries)
    say(f'wrote {os.path.join(folder, MANIFEST)} ({len(entries)} entries)')
    return 0


def _default_data_dir() -> str | None:
    env = os.environ.get('PAPERMEISTER_DATA_DIR')
    if env:
        return os.path.expanduser(env)
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from papermeister.paths import DATA_DIR
        return DATA_DIR
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--target', help='the copy (to update, check, or pull into)')
    ap.add_argument('--data-dir', help='the library to copy (default: the app data folder)')
    ap.add_argument('--check', action='store_true', help='compare --target with its MANIFEST.tsv')
    ap.add_argument('--full', action='store_true', help='with --check: sha256 too')
    ap.add_argument('--source', help='pull this copy into --target')
    ap.add_argument('--adopt', metavar='FOLDER', help='write MANIFEST.tsv for files already in FOLDER')
    ap.add_argument('--verify', action='store_true', help='update: read every copied file back')
    ap.add_argument('--execute', action='store_true')
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        except (AttributeError, ValueError):
            pass
    if a.adopt:
        return adopt(a.adopt, a.execute)
    if not a.target:
        ap.error('--target is required')
    if a.check:
        return check(a.target, a.full)
    if a.source:
        return pull(a.source, a.target, a.execute)
    data_dir = a.data_dir or _default_data_dir()
    if not data_dir or not os.path.isfile(os.path.join(data_dir, DB_NAME)):
        ap.error('no library found: give --data-dir')
    if os.path.abspath(a.target).startswith(os.path.abspath(data_dir)):
        ap.error('the copy cannot be inside the library')
    return update(data_dir, a.target, a.execute, a.verify)


if __name__ == '__main__':
    sys.exit(main())
