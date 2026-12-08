"""Verified SQLite backups (.guides/web/data-safety.md §1–§6, §16).

A copy is taken with SQLite's online backup API (never `cp` of a live WAL file),
turned into one self-contained file (journal_mode=DELETE), and checked with
`PRAGMA integrity_check` and a row count — on the copy, not the live database.
Only then does it get its real name. If anything fails, nothing is pruned: one
evidence copy `…_INTEGRITY_FAIL.corrupt` is kept and an `INTEGRITY_FAIL` flag is
raised, which /healthz reports until a person has looked and removed it.

The result of each run goes to backup_status.json, whose age /healthz watches.
"""
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings

KINDS = ('hourly', 'pre_deploy', 'manual')
STATUS = 'backup_status.json'
OFFSITE_STATUS = 'offsite_status.json'
FLAG = 'INTEGRITY_FAIL'
# hourly × 24 ≥ the daily offsite interval (data-safety §6): a day of hourly restores.
KEEP = {'hourly': 24, 'pre_deploy': 20, 'manual': None}   # manual: a person prunes it
SUFFIX = '.sqlite3'


class BackupFailed(Exception):
    pass


def backup_dir() -> Path:
    return Path(settings.PMSERVER_BACKUP_DIR)


def _now() -> datetime:
    return datetime.now(UTC)


def _copy(src: Path, dst: Path) -> None:
    source = sqlite3.connect(f'file:{src}?mode=ro', uri=True, timeout=60)
    target = sqlite3.connect(dst)
    try:
        source.backup(target, pages=4096, sleep=0.01)   # steps, so writers are not held off
        target.execute('PRAGMA journal_mode=DELETE')     # one file, no -wal/-shm to orphan
        target.commit()
    finally:
        target.close()
        source.close()


def verify(path: Path) -> int:
    """integrity_check, then the invariant (documents > 0). Returns the document count."""
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        result = [r[0] for r in con.execute('PRAGMA integrity_check')]
        if result != ['ok']:
            raise BackupFailed('integrity_check: ' + '; '.join(result[:5]))
        n = con.execute('SELECT COUNT(*) FROM library_document').fetchone()[0]
    except sqlite3.Error as exc:
        raise BackupFailed(f'{exc.__class__.__name__}: {exc}') from exc
    finally:
        con.close()
    if n <= 0:
        raise BackupFailed('no documents in the copy')
    return n


def _prune(folder: Path, keep: int) -> list[Path]:
    """Oldest first by time, never by name (data-safety §10)."""
    copies = sorted(folder.glob('pmserver_*' + SUFFIX), key=lambda p: p.stat().st_mtime)
    gone = copies[:-keep] if keep and len(copies) > keep else []
    for p in gone:
        p.unlink()
    return gone


def write_status(name: str, record: dict) -> None:
    path = backup_dir() / name
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data.update(record)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)


def run(kind: str = 'hourly', note: str = '', keep: int | None = None) -> dict:
    if kind not in KINDS:
        raise ValueError(kind)
    folder = backup_dir() / kind
    folder.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    stamp = _now().strftime('%Y%m%d_%H%M%S')
    label = ''.join(c if c.isalnum() or c in '-_' else '-' for c in note)[:40]
    name = f'pmserver_{stamp}{"_" + label if label else ""}{SUFFIX}'
    partial = folder / (name + '.partial')
    record = {'kind': kind, 'at': _now().isoformat(timespec='seconds'), 'file': str(folder / name)}
    try:
        _copy(Path(settings.DATABASE_PATH), partial)
        record['documents'] = verify(partial)
    except (BackupFailed, sqlite3.Error, OSError) as exc:
        record.update(ok=False, error=str(exc)[:500], seconds=round(time.monotonic() - started, 1))
        if partial.exists():
            for old in folder.glob('*_INTEGRITY_FAIL.corrupt'):   # keep one piece of evidence
                old.unlink()
            partial.rename(folder / f'pmserver_{stamp}_INTEGRITY_FAIL.corrupt')
        (backup_dir() / FLAG).write_text(f'{record["at"]} {kind}: {record["error"]}\n')
        write_status(STATUS, {kind: record})
        raise BackupFailed(record['error']) from exc
    os.replace(partial, folder / name)
    record.update(ok=True, bytes=(folder / name).stat().st_size, seconds=round(time.monotonic() - started, 1))
    record['pruned'] = [p.name for p in _prune(folder, KEEP[kind] if keep is None else keep)]
    write_status(STATUS, {kind: record})
    return record


# ── what /healthz reads ─────────────────────────────────────────────────────

#: Older than this and the job has stopped (data-safety §16): hourly 2 h, daily 2 days.
MAX_AGE = {'hourly': 2 * 3600, 'offsite': 2 * 86400}


def health() -> tuple[dict, list[str]]:
    """(summary, problems). Problems make /healthz degraded when backups are expected."""
    folder = backup_dir()
    problems = []
    summary: dict = {}
    if (folder / FLAG).exists():
        problems.append('integrity_fail_flag')
        summary['flag'] = (folder / FLAG).read_text()[:200].strip()
    for key, file, kind in (('hourly', STATUS, 'hourly'), ('offsite', OFFSITE_STATUS, 'offsite')):
        try:
            rec = json.loads((folder / file).read_text()).get(kind)
        except (OSError, ValueError):
            rec = None
        if not rec:
            summary[key] = 'never'
            problems.append(f'{key}_never')
            continue
        age = (_now() - datetime.fromisoformat(rec['at'])).total_seconds()
        summary[key] = {'ok': rec.get('ok', False), 'age_s': round(age)}
        if not rec.get('ok'):
            problems.append(f'{key}_failed')
        elif age > MAX_AGE[key]:
            problems.append(f'{key}_stale')
    return summary, problems
