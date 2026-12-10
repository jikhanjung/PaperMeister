"""python -m pmsync — PaperMeister Sync from the command line.

  login --server URL --user ID         check the ID with the server and remember both
  add-folder PATH --name NAME          a folder as a source
  add-zotero --library ID --key KEY --name NAME [--zotero-dir DIR] [--collection KEY_OR_NAME ...]
  sources                              list what is configured
  sync [--source NAME] [--dry-run] [--allow-mass-removal] [--workers N]
  status [--source NAME]               the server's counts for each source
  gui                                  the window (needs PyQt6)
"""
import argparse
import logging
import sys
from pathlib import Path

import requests

from . import __version__, config
from .client import Server, ServerError
from .hashcache import HashCache
from .sync import sync_source


def _server(prefs) -> Server:
    if not prefs.server or not prefs.user_id:
        raise SystemExit('not logged in: run `python -m pmsync login --server URL --user ID` first')
    return Server(prefs.server, prefs.user_id)


def cmd_login(args, prefs):
    server = Server(args.server, args.user)
    me = server.me()
    prefs.server, prefs.user_id = args.server.rstrip('/'), me['id']
    config.save(prefs)
    print(f'{me["id"]} on {prefs.server} (server {me["server_version"]})')


def _add(prefs, src: config.SourceConfig):
    if prefs.source(src.name):
        raise SystemExit(f'a source named {src.name!r} already exists')
    prefs.sources.append(src)
    config.save(prefs)
    print(f'added {src.kind} source {src.name!r}')


def cmd_add_folder(args, prefs):
    path = Path(args.path).expanduser().resolve()
    if not path.is_dir():
        raise SystemExit(f'not a folder: {path}')
    _add(prefs, config.SourceConfig(name=args.name or path.name, kind='directory', path=str(path)))


def cmd_add_zotero(args, prefs):
    _add(prefs, config.SourceConfig(name=args.name, kind='zotero', library_id=args.library, api_key=args.key,
                                    zotero_dir=str(Path(args.zotero_dir).expanduser()) if args.zotero_dir else '',
                                    collections=args.collection or []))


def cmd_sources(args, prefs):
    if not prefs.sources:
        print('no sources')
    for s in prefs.sources:
        where = s.path if s.kind == 'directory' else (
            f'library {s.library_id}' + (f', {s.zotero_dir}' if s.zotero_dir else '')
            + (f', collections {", ".join(s.collections)}' if s.collections else ''))
        print(f'{s.name}\t{s.kind}\t{where}\tserver id {s.server_id or "-"}')


def _chosen(prefs, name):
    chosen = [s for s in prefs.sources if name in (None, s.name)]
    if not chosen:
        raise SystemExit(f'no source named {name!r}' if name else 'no sources: add-folder or add-zotero first')
    return chosen


def cmd_sync(args, prefs):
    server = _server(prefs)
    cache = HashCache(config.data_dir() / 'hashes.sqlite3')
    status = 0
    try:
        for src in _chosen(prefs, args.source):
            try:
                r = sync_source(server, src, cache, dry_run=args.dry_run,
                                allow_mass_removal=args.allow_mass_removal, workers=args.workers)
            except ServerError as exc:
                print(f'{src.name}: {exc}', file=sys.stderr)
                if exc.code == 'mass_removal':
                    print('  (re-run with --allow-mass-removal if that is really meant)', file=sys.stderr)
                status = 1
                continue
            except (FileNotFoundError, ValueError, requests.RequestException) as exc:
                print(f'{src.name}: {exc}', file=sys.stderr)
                status = 1
                continue
            config.save(prefs)          # keeps the server id it was given
            if r.dry_run:
                print(f'{r.source}: {r.items} items, would upload {r.would_upload} (dry run)')
            else:
                it = r.summary['items']
                print(f'{r.source}: {r.items} items (+{it["added"]} ~{it["updated"]} -{it["removed"]}), '
                      f'uploaded {r.uploaded} ({r.upload_bytes / 1e6:.1f} MB)'
                      + (f', {len(r.failed)} failed' if r.failed else '')
                      + (f', {len(r.not_local)} not available here' if r.not_local else ''))
            for line in r.failed + r.skipped:
                print(f'  {line}', file=sys.stderr)
            if r.failed:
                status = 1
        print(f'hash cache: {cache.hits} known, {cache.misses} hashed')
    finally:
        cache.close()
    return status


def cmd_status(args, prefs):
    server = _server(prefs)
    for src in _chosen(prefs, args.source):
        if not src.server_id:
            print(f'{src.name}: not synced yet')
            continue
        st = server.source_status(src.server_id)
        print(f'{src.name}: {st["items"]} items, {st["collections"]} collections, '
              f'{st["files_on_server"]}/{st["files"]} files on the server, last sync {st["last_snapshot_at"]}')


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog='pmsync', description='PaperMeister Sync')
    p.add_argument('--version', action='version', version=f'pmsync {__version__}')
    p.add_argument('-v', '--verbose', action='store_true')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('login')
    s.add_argument('--server', default=config.DEFAULT_SERVER, help=f'default {config.DEFAULT_SERVER}')
    s.add_argument('--user', required=True)
    s = sub.add_parser('add-folder')
    s.add_argument('path')
    s.add_argument('--name')
    s = sub.add_parser('add-zotero')
    s.add_argument('--library', required=True, help='Zotero user library id')
    s.add_argument('--key', required=True, help='Zotero API key')
    s.add_argument('--name', default='Zotero')
    s.add_argument('--zotero-dir', help='local Zotero data folder (with storage/), to skip downloads')
    s.add_argument('--collection', action='append',
                   help='only this collection (key or name) and those under it; repeat for more. Default: all')
    sub.add_parser('sources')
    s = sub.add_parser('sync')
    s.add_argument('--source')
    s.add_argument('--dry-run', action='store_true')
    s.add_argument('--allow-mass-removal', action='store_true')
    s.add_argument('--workers', type=int, default=3)
    s = sub.add_parser('status')
    s.add_argument('--source')
    s = sub.add_parser('gui')
    s.add_argument('--self-test', action='store_true', help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format='%(message)s')
    if args.cmd == 'gui':
        from .window import run
        return run(self_test=args.self_test)
    prefs = config.load()
    try:
        return {'login': cmd_login, 'add-folder': cmd_add_folder, 'add-zotero': cmd_add_zotero,
                'sources': cmd_sources, 'sync': cmd_sync, 'status': cmd_status}[args.cmd](args, prefs) or 0
    except ServerError as exc:
        print(f'server: {exc}', file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        # No server at that address, a name that doesn't resolve, a timeout: one line, not a traceback.
        print(f'cannot reach the server: {type(exc).__name__}: {_reason(exc)}', file=sys.stderr)
        return 1


def _reason(exc: Exception) -> str:
    inner = exc
    while inner.__context__ is not None and inner.__context__ is not inner:
        inner = inner.__context__
    return str(inner)[:200]
