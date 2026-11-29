#!/usr/bin/env python3
"""Carry the lab's library copy to a copy at home, through a relay host both
can reach (dolfinid). Plan: devlog/20261129_P01_Library_Mirror_On_NAS.md, "집 쪽".

    python scripts/mirror_relay.py send    --source Z:\\PaperMeister\\library      # at the lab
    python scripts/mirror_relay.py receive --home "/nas/.../PaperMeister/library"  # at home
    python scripts/mirror_relay.py status

The relay keeps one package at a time, in `~/pm-relay/` (700; files 600):

    home/MANIFEST.tsv           what the home copy holds — the sender's basis
    home/ACK.json               the last package the home copy applied
    outbox/<id>/part-NNN.tar    the files (each part ≤ PART_MAX, a tar of its own)
    outbox/<id>/PACKAGE.json    basis ACK, parts with sha256, files, DB, final or not
    outbox/<id>/READY           written last: only then does the receiver touch it

**send** compares the lab copy's MANIFEST with home/MANIFEST.tsv by sha256 and
packs what differs, up to min(PACKAGE_MAX, relay free − RELAY_KEEP_FREE). The DB
(gzipped) and the removals go only in the package that holds the last files,
so the home DB never names a file the home copy lacks. Parts are streamed over
ssh, not built on the local disk. Nothing is sent while a package waits.

**receive** takes a package whose basis is its own last ACK, fetches the parts
(rsync --partial: a broken transfer resumes), checks every sha256, unpacks into
`.incoming/` and renames each file into place — never writing into an existing
file, so a hard-linked older copy keeps its content. Then the DB, removals,
MANIFEST and SNAPSHOT as mirror_library does; then it uploads its MANIFEST and
ACK and deletes the package from the relay.

Standard library only (and ssh, rsync on the receiving side).
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mirror_library as ml  # noqa: E402

RELAY_HOST = 'dolfinid'
RELAY_DIR = 'pm-relay'
GB = 1 << 30
PACKAGE_MAX = 12 * GB
PART_MAX = 2 * GB
RELAY_KEEP_FREE = 5 * GB
#: A gzipped DB is about a third of the file; the estimate decides whether the last package fits.
DB_GZIP_RATIO = 0.45
DB_MEMBER = 'papermeister.db.gz'


# ── the relay, over ssh (or a folder, in tests) ──────────────────────

class SSHRelay:
    """The relay's folder, through ssh. Paths are relative to RELAY_DIR."""

    def __init__(self, host: str = RELAY_HOST, base: str = RELAY_DIR):
        self.host, self.base = host, base

    def _p(self, rel: str) -> str:
        return shlex.quote(f'{self.base}/{rel}' if rel else self.base)

    def _run(self, command: str, data: bytes | None = None) -> bytes:
        r = subprocess.run(['ssh', '-o', 'BatchMode=yes', self.host, f'umask 077; {command}'],
                           input=data, capture_output=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f'ssh {self.host}: {command[:80]}: {r.stderr.decode(errors="replace").strip()}')
        return r.stdout

    def prepare(self) -> None:
        self._run(f'mkdir -p -m 700 {self._p("home")} {self._p("outbox")} && chmod 700 {self._p("")}')

    def read(self, rel: str) -> bytes | None:
        out = self._run(f'if [ -f {self._p(rel)} ]; then cat {self._p(rel)}; else echo -n __absent__; fi')
        return None if out == b'__absent__' else out

    def write(self, rel: str, data: bytes) -> None:
        self._run(f'cat > {self._p(rel + ".part")} && mv -f {self._p(rel + ".part")} {self._p(rel)}', data)

    def listdir(self, rel: str) -> list[str]:
        out = self._run(f'ls -1 {self._p(rel)} 2>/dev/null || true')
        return [x for x in out.decode().splitlines() if x]

    def mkdir(self, rel: str) -> None:
        self._run(f'mkdir -p -m 700 {self._p(rel)}')

    def free(self) -> int:
        out = self._run(f'df -B1 --output=avail {self._p("")} | tail -1')
        return int(out.decode().strip())

    def open_stream(self, rel: str):
        """A writable pipe whose bytes land in `rel.part` on the relay."""
        return subprocess.Popen(['ssh', '-o', 'BatchMode=yes', self.host,
                                 f'umask 077; cat > {self._p(rel + ".part")}'], stdin=subprocess.PIPE)

    def close_stream(self, proc, rel: str) -> None:
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f'ssh {self.host}: upload of {rel} failed')
        self._run(f'mv -f {self._p(rel + ".part")} {self._p(rel)}')

    def fetch(self, rel: str, local: str) -> None:
        """rsync --partial, so a broken download resumes (never --inplace / --append)."""
        subprocess.run(['rsync', '--partial', '-t', '-e', 'ssh -o BatchMode=yes',
                        f'{self.host}:{self.base}/{rel}', local], check=True)

    def remove(self, rel: str) -> None:
        self._run(f'rm -rf {self._p(rel)}')


class FolderRelay(SSHRelay):
    """The same, on a local folder — for tests."""

    def __init__(self, root: str):
        self.root = root

    def _f(self, rel: str) -> str:
        return os.path.join(self.root, *rel.split('/')) if rel else self.root

    def prepare(self) -> None:
        os.makedirs(self._f('home'), exist_ok=True)
        os.makedirs(self._f('outbox'), exist_ok=True)

    def read(self, rel):
        p = self._f(rel)
        return open(p, 'rb').read() if os.path.isfile(p) else None

    def write(self, rel, data):
        with open(self._f(rel) + '.part', 'wb') as f:
            f.write(data)
        os.replace(self._f(rel) + '.part', self._f(rel))

    def listdir(self, rel):
        p = self._f(rel)
        return sorted(os.listdir(p)) if os.path.isdir(p) else []

    def mkdir(self, rel):
        os.makedirs(self._f(rel), exist_ok=True)

    def free(self):
        return getattr(self, 'free_bytes', shutil.disk_usage(self.root).free)

    def open_stream(self, rel):
        f = open(self._f(rel) + '.part', 'wb')

        class _P:
            stdin = f
        return _P()

    def close_stream(self, proc, rel):
        proc.stdin.close()
        os.replace(self._f(rel) + '.part', self._f(rel))

    def fetch(self, rel, local):
        shutil.copyfile(self._f(rel), local)

    def remove(self, rel):
        shutil.rmtree(self._f(rel), ignore_errors=True)


class _Hashing(io.RawIOBase):
    """A write-only stream that hashes and counts what passes through it."""

    def __init__(self, out):
        self.out, self.h, self.size = out, hashlib.sha256(), 0

    def writable(self):
        return True

    def write(self, b):
        self.h.update(b)
        self.out.write(b)
        self.size += len(b)
        return len(b)


def _ack(relay) -> dict:
    raw = relay.read('home/ACK.json')
    return json.loads(raw) if raw else {'package': None}


def _home_manifest(relay) -> dict[str, ml.Entry]:
    raw = relay.read('home/MANIFEST.tsv')
    if not raw:
        return {}
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, ml.MANIFEST), 'wb') as f:
            f.write(raw)
        return ml.read_manifest(d)


def _manifest_bytes(entries: dict[str, ml.Entry]) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        ml.write_manifest(d, entries)
        return open(os.path.join(d, ml.MANIFEST), 'rb').read()


# ── send ─────────────────────────────────────────────────────────────

def send(source: str, relay, execute: bool, say=print, package_max: int = PACKAGE_MAX,
         part_max: int = PART_MAX) -> int:
    if os.path.exists(os.path.join(source, ml.SYNCING)):
        say(f'{source} is being updated — send when it is done')
        return 1
    src = ml.read_manifest(source)
    if not src:
        say(f'no {ml.MANIFEST} in {source}')
        return 1
    relay.prepare()
    waiting = relay.listdir('outbox')
    if waiting:
        say(f'a package is waiting on the relay ({", ".join(waiting)}) — the home side has not taken it yet')
        return 0
    home = _home_manifest(relay)
    ack = _ack(relay)
    plan = ml.plan_from_manifest(src, home)
    db = src.get(ml.DB_NAME)
    db_due = db is not None and (home.get(ml.DB_NAME) is None or home[ml.DB_NAME].sha256 != db.sha256)
    if not plan.copy and not plan.delete and not db_due:
        say('the home copy is in step with this one — nothing to send')
        return 0
    relay_room = relay.free() - RELAY_KEEP_FREE
    room = min(package_max, relay_room)
    if room <= 0:
        say('the relay has no room for a package')
        return 1
    chosen, used = [], 0
    for p in plan.copy:
        size = src[p].size
        if chosen and used + size > room:
            break
        chosen.append(p)
        used += size
    db_estimate = int(db.size * DB_GZIP_RATIO) if db_due else 0
    # The last package holds the last files and the DB. When the files are all
    # home already, the DB goes alone whatever the package cap — held back for
    # the cap, it never went at all (an empty package each time).
    final = len(chosen) == len(plan.copy) and (used + db_estimate <= room or not chosen)
    if final and not chosen and db_estimate > relay_room:
        say(f'the relay has no room for the DB ({ml._human(db_estimate)} gzipped, about)')
        return 1
    say(f'to send: {len(plan.copy)} files ({ml._human(sum(src[p].size for p in plan.copy))}), '
        f'remove {len(plan.delete)}, DB {"yes" if db_due else "no"}; this package: {len(chosen)} files '
        f'({ml._human(used)})' + (' + DB + removals — the last' if final else ' — more to follow'))
    if not execute:
        say('Dry run — nothing sent. Add --execute.')
        return 0

    package = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    relay.mkdir(f'outbox/{package}')
    members = [(p, os.path.join(source, *p.split('/'))) for p in chosen]
    gz = None
    try:
        if final and db_due:
            fd, gz = tempfile.mkstemp(suffix='.db.gz')
            os.close(fd)
            with open(os.path.join(source, ml.DB_NAME), 'rb') as fi, gzip.open(gz, 'wb', compresslevel=6) as fo:
                shutil.copyfileobj(fi, fo, length=ml.CHUNK)
            members.append((DB_MEMBER, gz))
        parts = _stream_parts(relay, package, members, part_max, say)
        if final:
            relay.write(f'outbox/{package}/deletes.tsv', ''.join(f'{p}\n' for p in plan.delete).encode())
        body = {
            'id': package, 'base_ack': ack.get('package'), 'final': final,
            'source_snapshot': json.loads(open(os.path.join(source, ml.SNAPSHOT), encoding='utf-8').read())
            if os.path.isfile(os.path.join(source, ml.SNAPSHOT)) else {},
            'parts': parts,
            'files': {p: [src[p].size, src[p].mtime_ns, src[p].sha256] for p in chosen},
            'db': ({'member': DB_MEMBER, 'sha256': db.sha256, 'size': db.size, 'mtime_ns': db.mtime_ns}
                   if final and db_due else None),
            'deletes': len(plan.delete) if final else 0,
        }
        relay.write(f'outbox/{package}/PACKAGE.json', json.dumps(body, indent=1).encode())
        relay.write(f'outbox/{package}/READY', b'')
    finally:
        if gz and os.path.exists(gz):
            os.remove(gz)
    say(f'package {package}: {len(parts)} part(s), {ml._human(sum(x["size"] for x in parts))} on the relay')
    return 0


def _stream_parts(relay, package: str, members, part_max: int, say) -> list[dict]:
    parts: list[dict] = []
    current = None

    def close():
        tar, hashing, proc, name = current
        tar.close()
        relay.close_stream(proc, f'outbox/{package}/{name}')
        parts.append({'name': name, 'sha256': hashing.h.hexdigest(), 'size': hashing.size})

    held = 0                      # member bytes in the current part (the stream is buffered)
    for arcname, path in members:
        size = os.path.getsize(path)
        if current is not None and held + size > part_max:
            close()
            current = None
        if current is None:
            name = f'part-{len(parts) + 1:03d}.tar'
            proc = relay.open_stream(f'outbox/{package}/{name}')
            hashing = _Hashing(proc.stdin)
            current = (tarfile.open(fileobj=hashing, mode='w|', format=tarfile.PAX_FORMAT), hashing, proc, name)
            held = 0
        current[0].add(path, arcname=arcname, recursive=False)
        held += size
    if current is not None:
        close()
    return parts


# ── receive ──────────────────────────────────────────────────────────

def receive(home: str, relay, execute: bool, say=print) -> int:
    relay.prepare()
    ready = [p for p in relay.listdir('outbox') if 'READY' in relay.listdir(f'outbox/{p}')]
    if not ready:
        say('nothing on the relay')
        return 0
    package = sorted(ready)[0]
    body = json.loads(relay.read(f'outbox/{package}/PACKAGE.json'))
    mine = _local_ack(home)
    if body['base_ack'] != mine.get('package'):
        say(f'package {package} was made against {body["base_ack"]}, this copy is at {mine.get("package")} — not taken')
        return 1
    say(f'package {package}: {len(body["files"])} files in {len(body["parts"])} part(s)'
        + (', DB' if body['db'] else '') + (f', {body["deletes"]} removal(s)' if body['final'] else '')
        + (' — the last' if body['final'] else ''))
    if not execute:
        say('Dry run — nothing taken. Add --execute.')
        return 0
    os.makedirs(home, exist_ok=True)
    incoming = os.path.join(home, '.incoming', package)
    unpacked = os.path.join(incoming, 'files')
    os.makedirs(unpacked, exist_ok=True)
    open(os.path.join(home, ml.SYNCING), 'w').close()
    for part in body['parts']:
        local = os.path.join(incoming, part['name'])
        relay.fetch(f'outbox/{package}/{part["name"]}', local)
        if ml.sha256_file(local) != part['sha256']:
            raise SystemExit(f'{part["name"]}: sha256 differs — fetched again next run')
        with tarfile.open(local) as tar:
            tar.extractall(unpacked, filter='data')
        os.remove(local)

    entries = ml.read_manifest(home)
    stamp = ml._stamp()
    for p, (size, mtime, sha) in body['files'].items():
        src = os.path.join(unpacked, *p.split('/'))
        if ml.sha256_file(src) != sha:
            raise SystemExit(f'{p}: sha256 differs from the package')
        dst = os.path.join(home, *p.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.utime(src, ns=(mtime, mtime))
        os.replace(src, dst)                    # a new directory entry, never a write into the old file
        entries[p] = ml.Entry(size, mtime, sha)
    if body['db']:
        db = body['db']
        tmp = os.path.join(incoming, ml.DB_NAME)
        with gzip.open(os.path.join(unpacked, db['member']), 'rb') as fi, open(tmp, 'wb') as fo:
            shutil.copyfileobj(fi, fo, length=ml.CHUNK)
        if ml.sha256_file(tmp) != db['sha256']:
            raise SystemExit('DB: sha256 differs from the package')
        ml.swap_db(home, tmp, stamp)
        entries[ml.DB_NAME] = ml.Entry(db['size'], os.stat(os.path.join(home, ml.DB_NAME)).st_mtime_ns, db['sha256'])
    if body['final']:
        raw = relay.read(f'outbox/{package}/deletes.tsv') or b''
        deletes = [x for x in raw.decode().splitlines() if x]
        ml.trash(home, deletes, stamp)
        for p in deletes:
            entries.pop(p, None)
        if body.get('source_snapshot'):
            snap = dict(body['source_snapshot'], relayed_package=package)
            ml._write_text(os.path.join(home, ml.SNAPSHOT), lambda f: json.dump(snap, f, indent=1))
        ml._write_text(os.path.join(home, 'README.md'), lambda f: f.write(ml.README))
    ml.write_manifest(home, entries)
    ack = {'package': package, 'final': body['final'],
           'db_sha256': entries.get(ml.DB_NAME).sha256 if entries.get(ml.DB_NAME) else None,
           'at': datetime.datetime.now().astimezone().isoformat(timespec='seconds')}
    ml._write_text(os.path.join(home, 'RELAY_ACK.json'), lambda f: json.dump(ack, f, indent=1))
    relay.write('home/MANIFEST.tsv', _manifest_bytes(entries))
    relay.write('home/ACK.json', json.dumps(ack, indent=1).encode())
    relay.remove(f'outbox/{package}')
    shutil.rmtree(incoming, ignore_errors=True)
    try:
        os.rmdir(os.path.dirname(incoming))     # `.incoming/` itself, once nothing else is in it
    except OSError:
        pass
    if body['final']:
        os.remove(os.path.join(home, ml.SYNCING))
    say(f'applied {package}: {len(body["files"])} files' + (', DB' if body['db'] else '')
        + ('' if body['final'] else ' — more to follow'))
    return 0


def _local_ack(home: str) -> dict:
    p = os.path.join(home, 'RELAY_ACK.json')
    return json.load(open(p, encoding='utf-8')) if os.path.isfile(p) else {'package': None}


def status(relay, say=print) -> int:
    relay.prepare()
    ack = _ack(relay)
    home = _home_manifest(relay)
    say(f'home copy: {len(home)} entries, last package {ack.get("package")} (at {ack.get("at", "-")})')
    for p in relay.listdir('outbox'):
        files = relay.listdir(f'outbox/{p}')
        say(f'waiting: {p} — {"ready" if "READY" in files else "being written"} ({len(files)} file(s))')
    say(f'relay free: {ml._human(relay.free())}')
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=('send', 'receive', 'status'))
    ap.add_argument('--source', help='send: the lab copy (mirror_library target)')
    ap.add_argument('--home', help='receive: the home copy')
    ap.add_argument('--relay-host', default=RELAY_HOST)
    ap.add_argument('--execute', action='store_true')
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
        except (AttributeError, ValueError):
            pass
    relay = SSHRelay(a.relay_host)
    if a.action == 'status':
        return status(relay)
    if a.action == 'send':
        if not a.source:
            ap.error('send needs --source')
        return send(a.source, relay, a.execute)
    if not a.home:
        ap.error('receive needs --home')
    return receive(a.home, relay, a.execute)


if __name__ == '__main__':
    sys.exit(main())
