"""The Rust PaperMeister Sync's Zotero source (devlog 20261221_P01, R2) against a live
server, with test_pmsync_zotero.py's FakeZotero served over HTTP as the Web API v3 — so the
Rust client's own requests are what is tested: paging by `Link`, the library version, the
trash keys, `deleted`, the file endpoint, 429 with Retry-After and KOPRI's block page.

Runs when PMSYNC_RS_BIN names the built program; skipped otherwise."""
import hashlib
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from django.core.management import call_command

from library.models import Collection, Document, Item
from pmsync import config
from pmsync.client import Server
from pmsync.config import SourceConfig
from pmsync.hashcache import HashCache
from pmsync.sync import sync_source

from .conftest import make_pdf
from .test_pmsync_zotero import PDF_LOCAL, PDF_REMOTE, FakeZotero, att

BIN = os.environ.get('PMSYNC_RS_BIN', '')
pytestmark = pytest.mark.skipif(not BIN, reason='PMSYNC_RS_BIN: no Rust pmsync built')

BLOCK_PAGE = b'<html><head><title>KOPRI</title></head><body>blocked</body></html>' + b' ' * 340


class WebZotero:
    """A FakeZotero as the Zotero Web API: what the Rust client asks it, it answers."""

    def __init__(self, zot: FakeZotero, page=2):
        self.zot, self.page = zot, page
        self.requests: list[str] = []
        self.block = {}           # attachment key → how many times to answer with the block page
        self.rate_limit = 0       # how many requests to answer 429 first
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()

    def _handler(self):
        web = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, status, body=b'', ctype='application/json', headers=()):
                self.send_response(status)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802 — http.server's name
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                web.requests.append(self.path)
                assert self.headers.get('Zotero-API-Key') == 'k' and self.headers.get('Zotero-API-Version') == '3'
                if web.rate_limit:
                    web.rate_limit -= 1
                    return self.send(429, b'Too many requests', 'text/plain', [('Retry-After', '0')])
                parts = u.path.strip('/').split('/')        # users, <id>, ...
                rest, zot = parts[2:], web.zot
                ver = [('Last-Modified-Version', str(zot.ver))]
                if rest == ['items'] and q.get('format') == 'keys':
                    return self.send(200, b'', 'text/plain', ver)
                if rest == ['items']:
                    since = int(q['since']) if 'since' in q else None
                    return self.paged([{'data': d} for d in zot.items(since)], q, ver)
                if rest == ['collections']:
                    return self.paged([{'data': c} for c in zot.collections()], q, ver)
                if rest == ['items', 'trash']:
                    return self.send(200, '\n'.join(sorted(zot.trash_keys())).encode(), 'text/plain', ver)
                if rest == ['deleted']:
                    return self.send(200, json.dumps(zot.deleted(int(q['since']))).encode(), headers=ver)
                if len(rest) == 3 and rest[0] == 'items' and rest[2] == 'file':
                    key = rest[1]
                    if web.block.get(key):
                        web.block[key] -= 1
                        return self.send(200, BLOCK_PAGE, 'text/html')
                    if key not in zot.files:
                        return self.send(404, b'Not found', 'text/plain')
                    return self.send(200, zot.download(key), 'application/pdf')
                return self.send(404, b'?', 'text/plain')

            def paged(self, entries, q, headers):
                """`web.page` entries a page (whatever limit was asked), the next by `Link`."""
                start = int(q.get('start', 0))
                body = json.dumps(entries[start:start + web.page]).encode()
                links = list(headers)
                if start + web.page < len(entries):
                    u = urlparse(self.path)
                    nq = {**{k: v[0] for k, v in parse_qs(u.query).items()}, 'start': str(start + web.page)}
                    nxt = f'{web.url}{u.path}?' + '&'.join(f'{k}={v}' for k, v in nq.items())
                    links.append(('Link', f'<{nxt}>; rel="next", <{web.url}{u.path}>; rel="last"'))
                links.append(('Total-Results', str(len(entries))))
                return self.send(200, body, headers=links)

        return Handler

    def item_pages(self):
        return [r for r in self.requests if r.split('?')[0].endswith('/items') and 'format=json' in r]


@pytest.fixture
def env(live_server, transactional_db, tmp_path, monkeypatch, settings):
    settings.PMSERVER_DATA_DIR = tmp_path / 'server-data'
    for user in ('alice', 'bob'):
        call_command('adduser', user, verbosity=0)
    monkeypatch.setenv('PMSYNC_CONFIG_DIR', str(tmp_path / 'cfg'))
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'cache'))
    storage = tmp_path / 'Zotero' / 'storage' / 'X1'
    storage.mkdir(parents=True)
    (storage / 'Kim 2020.pdf').write_bytes(PDF_LOCAL)
    return live_server.url, tmp_path / 'Zotero'


@pytest.fixture
def web():
    servers = []

    def make(zot=None, **kw):
        servers.append(WebZotero(zot or FakeZotero(), **kw))
        return servers[-1]
    yield make
    for s in servers:
        s.close()


def rs(web, *argv, ok=True, user_dir=None):
    env = {**os.environ, 'PMSYNC_ZOTERO_API': web.url}
    if user_dir:
        env.update(PMSYNC_CONFIG_DIR=str(user_dir / 'cfg'), PMSYNC_DATA_DIR=str(user_dir / 'cache'))
    proc = subprocess.run([BIN, *argv], capture_output=True, text=True, timeout=120, env=env)
    if ok:
        assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc


def setup(web, url, user='alice', *add, user_dir=None):
    rs(web, 'login', '--server', url, '--user', user, user_dir=user_dir)
    rs(web, 'add-zotero', '--library', '111', '--key', 'k', *add, user_dir=user_dir)


def test_zotero_syncs_downloads_only_what_it_lacks_and_then_nothing(env, web, tmp_path):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    out = rs(w, 'sync').stdout
    assert 'uploaded 3' in out and '(+3 ~0 -0)' in out           # P1 P2 S1; P3 is in the trash
    assert sorted(w.zot.downloads) == ['S1', 'X2']                 # X1 went up from storage/
    assert not list((tmp_path / 'cache' / 'downloads').iterdir())
    assert len(w.item_pages()) == 4                                # 9 items less 2 trashed, 2 a page
    assert Document.objects.count() == 3 and not Item.objects.filter(key='P3').exists()
    p1 = Item.objects.get(key='P1')
    assert (p1.year, p1.journal, p1.doi) == ('2020', 'J. Paleontology', '10.1/x')
    assert Collection.objects.get(key='BBBB').parent.key == 'AAAA'
    doc = Document.objects.get(sha256=hashlib.sha256(PDF_LOCAL).hexdigest())
    assert (doc.title, doc.authors) == ('Cambrian trilobites', 'Kim, J.')

    w.requests.clear()
    out = rs(w, 'sync').stdout
    assert 'uploaded 0' in out and '(+0 ~0 -0)' in out
    assert (w.item_pages(), len(w.zot.downloads)) == ([], 2)       # same version: no item fetch


def test_an_item_moved_to_the_trash_leaves_mine(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    rs(w, 'sync')
    w.zot.ver += 1
    w.zot.trash |= {'P2', 'X2'}
    assert '(+0 ~1 -1)' in rs(w, 'sync').stdout                  # the server counts the flag as a change too
    assert Item.objects.get(key='P2').trashed
    w.zot.ver += 1
    w.zot.trash -= {'P2', 'X2'}
    rs(w, 'sync')
    assert not Item.objects.get(key='P2').trashed


def test_a_file_moved_to_the_trash_leaves_its_item(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    rs(w, 'sync')
    w.zot.ver += 1
    w.zot.trash.add('X2')
    new = make_pdf(1, 'replacement')
    w.zot.lib['X4'], w.zot.files['X4'] = att('X4', 'P2', new), new
    out = rs(w, 'sync').stdout
    assert 'uploaded 1' in out and w.zot.downloads[-1] == 'X4' and 'failed' not in out
    p2 = Item.objects.get(key='P2')
    assert not p2.trashed and list(p2.files.values_list('key', flat=True)) == ['X4']


def test_a_collection_deleted_in_zotero_disappears(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    rs(w, 'sync')
    w.zot.ver += 1
    w.zot.colls = w.zot.colls[:1]
    w.zot.lib['P1']['collections'] = []
    rs(w, 'sync')
    assert Collection.objects.get(key='BBBB').removed_at is not None
    assert Collection.objects.get(key='AAAA').removed_at is None


def test_an_item_deleted_for_good_in_zotero_is_removed(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    rs(w, 'sync')
    w.zot.ver += 1
    del w.zot.lib['P2'], w.zot.lib['X2']
    w.zot.gone = ['P2', 'X2']
    assert '(+0 ~0 -1)' in rs(w, 'sync').stdout
    assert Item.objects.get(key='P2').removed_at is not None


def test_a_pdf_the_server_has_is_linked_by_md5_without_downloading(env, web, tmp_path):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    rs(w, 'sync')
    bob = web()                                    # bob holds the same PDFs, no local Zotero folder
    setup(bob, url, 'bob', user_dir=tmp_path / 'bob')
    out = rs(bob, 'sync', user_dir=tmp_path / 'bob').stdout
    assert 'uploaded 0' in out and bob.zot.downloads == []
    assert Document.objects.count() == 3


def test_dry_run_counts_without_touching_the_server(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    assert 'would upload 3 (dry run)' in rs(w, 'sync', '--dry-run').stdout
    assert (w.zot.downloads, Item.objects.count()) == ([], 0)


def test_only_chosen_collections_and_those_under_them(env, web):
    url, zdir = env
    zot = FakeZotero()
    zot.colls.append({'key': 'CCCC', 'name': 'Elsewhere', 'parentCollection': False})
    zot.lib['P2']['collections'] = ['CCCC']
    w = web(zot)
    setup(w, url, 'alice', '--zotero-dir', str(zdir), '--collection', 'Palaeozoic')
    rs(w, 'sync')
    assert sorted(Collection.objects.values_list('key', flat=True)) == ['AAAA', 'BBBB']
    assert sorted(Item.objects.values_list('key', flat=True)) == ['P1', 'S1']
    assert 'X2' not in w.zot.downloads


def test_an_unknown_collection_name_is_an_error_not_an_empty_sync(env, web):
    url, _ = env
    w = web()
    setup(w, url, 'alice', '--collection', 'Typo')
    proc = rs(w, 'sync', ok=False)
    assert proc.returncode == 1 and "no Zotero collection 'Typo'" in proc.stderr
    assert Item.objects.count() == 0


def _set_storage_dir(cfg_dir: Path, folder: str):
    p = cfg_dir / 'preferences.json'
    prefs = json.loads(p.read_text())
    prefs['sources'][0]['storage_dir'] = folder
    p.write_text(json.dumps(prefs))


def stored(root: Path, files: dict) -> str:
    for key, data in files.items():
        (root / key).mkdir(parents=True, exist_ok=True)
        (root / key / f'cached {key}.pdf').write_bytes(data)
    return str(root)


def test_a_storage_dir_sends_its_files_and_reads_none_the_server_has(env, web, tmp_path):
    url, _ = env
    w = web()
    setup(w, url, 'alice')
    _set_storage_dir(tmp_path / 'cfg', stored(tmp_path / 'pdf_cache', {'X1': PDF_LOCAL, 'X2': PDF_REMOTE}))
    assert 'uploaded 3' in rs(w, 'sync').stdout and w.zot.downloads == ['S1']

    bob = web()
    setup(bob, url, 'bob', user_dir=tmp_path / 'bob')
    _set_storage_dir(tmp_path / 'bob' / 'cfg', stored(tmp_path / 'bob_cache', {'X1': PDF_LOCAL, 'X2': PDF_REMOTE}))
    out = rs(bob, 'sync', user_dir=tmp_path / 'bob').stdout
    assert 'uploaded 0' in out and 'hash cache: 0 known, 0 hashed' in out and bob.zot.downloads == []


def test_a_stored_copy_that_is_not_zoteros_file_is_downloaded_instead(env, web, tmp_path):
    url, _ = env
    w = web()
    setup(w, url, 'alice')
    from .test_pmsync_zotero import PDF_LOOSE
    _set_storage_dir(tmp_path / 'cfg', stored(tmp_path / 'pdf_cache', {'X2': PDF_LOOSE}))
    assert 'uploaded 3' in rs(w, 'sync').stdout
    assert sorted(w.zot.downloads) == ['S1', 'X1', 'X2']
    assert Document.objects.filter(sha256=hashlib.sha256(PDF_REMOTE).hexdigest()).exists()


# ── what the Web API does that a fake object could not ──────────────────────────────────

def test_a_block_page_is_asked_for_again(env, web):
    url, zdir = env
    w = web()
    w.block['X2'] = 1                       # KOPRI's filter, once (devlog 116)
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    out = rs(w, 'sync').stdout
    assert 'uploaded 3' in out and 'failed' not in out
    assert Document.objects.filter(sha256=hashlib.sha256(PDF_REMOTE).hexdigest()).exists()


def test_a_block_page_every_time_fails_that_file_only(env, web):
    url, zdir = env
    w = web()
    w.block['X2'] = 99
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    proc = rs(w, 'sync', ok=False)
    assert proc.returncode == 1 and 'uploaded 2' in proc.stdout and '1 failed' in proc.stdout
    assert 'X2: not a PDF (' in proc.stderr and 'web filter block page' in proc.stderr
    assert sum(1 for r in w.requests if r.endswith('/X2/file')) == 3
    # The item whose file did not go up is not recorded as sent: the watcher will try it again.
    sent = next((Path(os.environ['PMSYNC_DATA_DIR']) / 'sent').iterdir())
    assert 'P2' not in json.loads(sent.read_text()) and 'P1' in json.loads(sent.read_text())


def test_too_many_requests_is_waited_out(env, web):
    url, zdir = env
    w = web()
    setup(w, url, 'alice', '--zotero-dir', str(zdir))
    w.rate_limit = 2
    assert 'uploaded 3' in rs(w, 'sync').stdout


# ── the Python client's cache and snapshot ───────────────────────────────────────────────

def test_rust_and_python_send_the_same_library(env, web, monkeypatch, tmp_path):
    from library import api
    seen, real = [], api.apply_snapshot
    monkeypatch.setattr(api, 'apply_snapshot', lambda source, payload: (seen.append(payload), real(source, payload))[1])
    url, zdir = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='111', api_key='k', zotero_dir=str(zdir))
    cache = HashCache(tmp_path / 'cache' / 'hashes.sqlite3')
    sync_source(Server(url, 'alice'), cfg, cache, api=zot)       # Python 0.5, with the fake as its API
    cache.close()
    prefs = config.load()
    prefs.server, prefs.user_id, prefs.sources = url, 'alice', [cfg]
    config.save(prefs)

    zcache = tmp_path / 'cache' / 'zotero' / '111.json'
    py_cache, py_sent = zcache.read_bytes(), {p.name: p.read_bytes() for p in (tmp_path / 'cache' / 'sent').iterdir()}
    w = web(zot)
    out = rs(w, 'sync').stdout
    assert '(+0 ~0 -0)' in out and 'uploaded 0' in out and 'hash cache: 1 known, 0 hashed' in out
    assert w.item_pages() == [] and zot.item_calls == 1           # Python's zotero/111.json: same version
    keep = ('source_version', 'collections', 'items')
    assert {k: seen[1][k] for k in keep} == {k: seen[0][k] for k in keep}
    # Rewritten, byte for byte as Python wrote them.
    assert zcache.read_bytes() == py_cache
    assert {p.name: p.read_bytes() for p in (tmp_path / 'cache' / 'sent').iterdir()} == py_sent
