#!/usr/bin/env python3
"""Daily offsite copy to the NAS (.guides/web/data-safety.md §4, §7, §9, §15).

Runs on the host with the standard library only, and never opens the live DB:
  1. the NAS must be mounted (an unmounted path is an empty local directory)
  2. the newest *verified* hourly copy, which must be < 2 h old
  3. a scratch copy of it loses its sessions (the session key is the cookie), then
     VACUUM INTO the NAS as .part — freed pages with old sessions do not travel
  4. the NAS copy is checked read-only (integrity_check, no sessions) and renamed;
     a second copy the same day becomes .2, .3 (never overwritten)
     On PostgreSQL the copy is a .dump that never had sessions, with its sha256 and row
     counts in a .dump.json beside it: it is copied and read back against that.
  5. --prune: by age — all for 7 days, one a week to 30 days, one a month after
  6. --files: PDFs and OCR JSON are written once and never change, so rsync adds
     the new ones and deletes nothing
Result in <backup dir>/offsite_status.json, which /healthz reads.
Installed as /srv/pmserver/bin/offsite_backup.py; cron: crontab.PaperMeister.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

HOURLY_MAX_AGE = 2 * 3600
NAME = re.compile(r'^pmserver_(\d{8})(?:\.(\d+))?\.(?:sqlite3|dump)$')


def log(msg):
    print(f'{datetime.now().isoformat(timespec="seconds")} {msg}', flush=True)


def write_status(backup_dir: Path, record: dict):
    path = backup_dir / 'offsite_status.json'
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data['offsite'] = record
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)


def newest_hourly(backup_dir: Path) -> Path:
    copies = sorted((p for p in (backup_dir / 'hourly').glob('pmserver_*') if p.suffix in ('.sqlite3', '.dump')),
                    key=lambda p: p.stat().st_mtime)
    if not copies:
        raise RuntimeError('no hourly copy')
    age = time.time() - copies[-1].stat().st_mtime
    if age > HOURLY_MAX_AGE:
        raise RuntimeError(f'newest hourly copy is {age / 3600:.1f} h old — the hourly backup has stopped')
    return copies[-1]


def scrubbed_to(src: Path, scratch: Path, dst: Path):
    shutil.copyfile(src, scratch)
    try:
        con = sqlite3.connect(scratch)
        con.execute('DELETE FROM django_session')
        con.commit()
        con.execute('VACUUM INTO ?', (str(dst),))
        con.close()
    finally:
        scratch.unlink(missing_ok=True)


def check(path: Path) -> int:
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        result = [r[0] for r in con.execute('PRAGMA integrity_check')]
        if result != ['ok']:
            raise RuntimeError('integrity_check on the NAS copy: ' + '; '.join(result[:5]))
        if con.execute('SELECT COUNT(*) FROM django_session').fetchone()[0]:
            raise RuntimeError('sessions left in the NAS copy')
        n = con.execute('SELECT COUNT(*) FROM library_document').fetchone()[0]
    finally:
        con.close()
    if n <= 0:
        raise RuntimeError('no documents in the NAS copy')
    return n


def sha256(path: Path) -> str:
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def copy_dump(src: Path, part: Path) -> int:
    """The archive, read back from the NAS and held to the sha256 taken when it was checked."""
    manifest = json.loads(src.with_name(src.name + '.json').read_text())
    shutil.copyfile(src, part)
    if sha256(part) != manifest['sha256']:
        raise RuntimeError('the NAS copy differs from the archive')
    if manifest['rows'].get('django_session') != 0 or manifest['rows']['library_document'] <= 0:
        raise RuntimeError('the archive has sessions, or no documents')
    return manifest['rows']['library_document']


def free_name(folder: Path, day: str, suffix: str) -> Path:
    p = folder / f'pmserver_{day}{suffix}'
    n = 2
    while p.exists():
        p = folder / f'pmserver_{day}.{n}{suffix}'
        n += 1
    return p


def to_prune(names: list[str], today: date) -> list[str]:
    """All within 7 days; then the newest of each ISO week to 30 days; then of each month."""
    keep_bucket: dict = {}
    dated = []
    for name in names:
        m = NAME.match(name)
        if not m:
            continue
        ds = m.group(1)
        d = date(int(ds[:4]), int(ds[4:6]), int(ds[6:]))
        dated.append((d, int(m.group(2) or 1), name))
    gone = []
    for d, _n, name in sorted(dated, reverse=True):               # newest first
        age = (today - d).days
        if age <= 7:
            continue
        bucket = ('w', *d.isocalendar()[:2]) if age <= 30 else ('m', d.year, d.month)
        if bucket in keep_bucket:
            gone.append(name)
        else:
            keep_bucket[bucket] = name
    return gone


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--backup-dir', type=Path, default=Path('/data/pmserver/db/backup'))
    ap.add_argument('--data-dir', type=Path, default=Path('/data/pmserver/data'))
    ap.add_argument('--mount', type=Path, default=Path('/nfs/temp-share'))
    ap.add_argument('--nas', type=Path, default=Path('/nfs/temp-share/PaperMeister/server-backup'))
    ap.add_argument('--prune', action='store_true')
    ap.add_argument('--files', action='store_true', help='also add new PDFs and OCR JSON')
    a = ap.parse_args(argv)
    os.umask(0o027)
    started = time.monotonic()
    record = {'at': datetime.now(UTC).isoformat(timespec='seconds'), 'ok': False}
    try:
        if subprocess.run(['mountpoint', '-q', str(a.mount)]).returncode != 0:
            raise RuntimeError(f'{a.mount} is not mounted')
        src = newest_hourly(a.backup_dir)
        dbdir = a.nas / 'db'
        dbdir.mkdir(parents=True, exist_ok=True)
        final = free_name(dbdir, datetime.now().astimezone().strftime('%Y%m%d'), src.suffix)
        part = final.with_name(final.name + '.part')
        part.unlink(missing_ok=True)
        log(f'{src.name} -> {final}')
        if src.suffix == '.dump':
            record['documents'] = copy_dump(src, part)
            shutil.copyfile(src.with_name(src.name + '.json'), final.with_name(final.name + '.json'))
        else:
            scrubbed_to(src, a.backup_dir / 'offsite.scratch.sqlite3', part)
            record['documents'] = check(part)
        os.replace(part, final)
        record.update(file=str(final), source=src.name, bytes=final.stat().st_size)
        log(f'db ok: {final.name} {final.stat().st_size / 1e9:.2f} GB, {record["documents"]} documents')
        if a.prune:
            gone = to_prune([p.name for p in dbdir.iterdir()], datetime.now().astimezone().date())
            for name in gone:
                (dbdir / name).unlink()
                (dbdir / (name + '.json')).unlink(missing_ok=True)
            record['pruned'] = gone
            log(f'pruned {len(gone)}')
        if a.files:
            for sub in ('blobs', 'ocr_json'):
                (a.nas / sub).mkdir(parents=True, exist_ok=True)
                r = subprocess.run(['rsync', '-rt', '--ignore-existing', '--omit-dir-times', '--stats',
                                    '--chmod=D750,F640', f'{a.data_dir / sub}/', f'{a.nas / sub}/'],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError(f'rsync {sub}: exit {r.returncode}: {r.stderr.strip()[-300:]}')
                added = re.search(r'Number of regular files transferred: ([\d,]+)', r.stdout)
                record[f'{sub}_added'] = int(added.group(1).replace(',', '')) if added else None
                log(f'{sub}: +{record[f"{sub}_added"]}')
        record['ok'] = True
    except Exception as exc:  # noqa: BLE001 — every failure is reported the same way
        record['error'] = f'{exc.__class__.__name__}: {exc}'[:500]
        log(f'FAILED: {record["error"]}')
    record['seconds'] = round(time.monotonic() - started, 1)
    write_status(a.backup_dir, record)
    return 0 if record['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
