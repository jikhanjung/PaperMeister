"""Verified backups (.guides/web/data-safety.md §1–§6, §16).

On SQLite a copy is taken with its's online backup API (never `cp` of a live WAL file),
turned into one self-contained file (journal_mode=DELETE), and checked with
`PRAGMA integrity_check` and a row count — on the copy, not the live database.
Only then does it get its real name. If anything fails, nothing is pruned: one
evidence copy `…_INTEGRITY_FAIL.corrupt` is kept and an `INTEGRITY_FAIL` flag is
raised, which /healthz reports until a person has looked and removed it. On PostgreSQL a copy is a pg_dump archive
with its row counts beside it (library/pgbackup.py); the rest is the same.

The result of each run goes to backup_status.json, whose age /healthz watches.
"""
import json
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.db import Error as DatabaseError
from django.db import connection

KINDS = ('hourly', 'pre_deploy', 'manual')
STATUS = 'backup_status.json'
OFFSITE_STATUS = 'offsite_status.json'
FLAG = 'INTEGRITY_FAIL'
# hourly × 24 ≥ the daily offsite interval (data-safety §6): a day of hourly restores.
KEEP = {'hourly': 24, 'pre_deploy': 20, 'manual': None}   # manual: a person prunes it
SUFFIX = '.sqlite3'
PG_SUFFIX = '.dump'


class BackupFailed(Exception):
    pass


def backup_dir() -> Path:
    return Path(settings.PMSERVER_BACKUP_DIR)


def on_postgres() -> bool:
    return connection.vendor == 'postgresql'


def suffix() -> str:
    return PG_SUFFIX if on_postgres() else SUFFIX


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


def _dump(partial: Path, final: Path) -> int:
    import psycopg

    from . import pgbackup
    try:
        manifest = pgbackup.dump(partial)
        n = pgbackup.verify(partial, manifest)
        pgbackup.write_manifest(partial, manifest)
    except (pgbackup.Failed, psycopg.Error) as exc:
        raise BackupFailed(str(exc)) from exc
    os.replace(pgbackup.manifest_path(partial), pgbackup.manifest_path(final))
    return n


def newest(kind: str) -> Path:
    copies = sorted((backup_dir() / kind).glob('pmserver_*' + suffix()), key=lambda p: p.stat().st_mtime)
    if not copies:
        raise BackupFailed(f'no {kind} copy')
    return copies[-1]


def rehearse(path: Path | None, scratch: str, tell=lambda _msg: None) -> dict:
    """Restore a copy for real into a database that is dropped again. A copy that has never been
    restored is a hope; /healthz watches how old the last rehearsal is."""
    import psycopg

    from . import pgbackup
    record = {'at': _now().isoformat(timespec='seconds')}
    try:
        path = path or newest('hourly')
        record['file'] = str(path)
        pgbackup.drop(scratch)                          # one a killed rehearsal left
        result = pgbackup.restore(path, scratch, tell)
        pgbackup.drop(scratch)
    except (BackupFailed, pgbackup.Failed, psycopg.Error, OSError) as exc:
        write_status(STATUS, {'rehearsal': {**record, 'ok': False, 'error': str(exc)[:500]}})
        raise BackupFailed(str(exc)) from exc
    record.update(ok=True, documents=result['documents'], seconds=result['seconds'])
    write_status(STATUS, {'rehearsal': record})
    return record


def _prune(folder: Path, keep: int) -> list[Path]:
    """Oldest first by time, never by name (data-safety §10)."""
    copies = sorted(folder.glob('pmserver_*' + suffix()), key=lambda p: p.stat().st_mtime)
    gone = copies[:-keep] if keep and len(copies) > keep else []
    for p in gone:
        p.unlink()
        p.with_name(p.name + '.json').unlink(missing_ok=True)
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
    name = f'pmserver_{stamp}{"_" + label if label else ""}{suffix()}'
    partial = folder / (name + '.partial')
    record = {'kind': kind, 'at': _now().isoformat(timespec='seconds'), 'file': str(folder / name)}
    try:
        if on_postgres():
            record['documents'] = _dump(partial, folder / name)
        else:
            _copy(Path(settings.DATABASE_PATH), partial)
            record['documents'] = verify(partial)
    except (BackupFailed, sqlite3.Error, DatabaseError, OSError) as exc:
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
#: A rehearsal is weekly.
MAX_AGE = {'hourly': 2 * 3600, 'offsite': 2 * 86400, 'rehearsal': 9 * 86400}


def health() -> tuple[dict, list[str]]:
    """(summary, problems). Problems make /healthz degraded when backups are expected."""
    folder = backup_dir()
    problems = []
    summary: dict = {}
    if (folder / FLAG).exists():
        problems.append('integrity_fail_flag')
        summary['flag'] = (folder / FLAG).read_text()[:200].strip()
    watched = [('hourly', STATUS, 'hourly'), ('offsite', OFFSITE_STATUS, 'offsite')]
    if on_postgres():
        watched.append(('rehearsal', STATUS, 'rehearsal'))
    for key, file, kind in watched:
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
