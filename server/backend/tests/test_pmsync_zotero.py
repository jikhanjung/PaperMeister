"""PaperMeister Sync's Zotero source against a live server, with a fake Zotero —
S2's finish line for Zotero: collections sync, a second run neither calls Zotero
for items nor uploads, a collection deleted in Zotero disappears, and a PDF the
server already has is linked by md5 without being downloaded."""
import copy
import hashlib

import pytest
from django.core.management import call_command

from library.models import Collection, Document, Item
from pmsync.client import Server
from pmsync.config import SourceConfig
from pmsync.hashcache import HashCache
from pmsync.sync import sync_source

from .conftest import make_pdf

PDF_LOCAL, PDF_REMOTE, PDF_LOOSE, PDF_TRASHED = (make_pdf(1, t) for t in ('local', 'remote', 'loose', 'trashed'))


def md5(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()  # noqa: S324 — Zotero's attachment hash


def att(key, parent, pdf, filename=None, **kw):
    return {'key': key, 'itemType': 'attachment', 'parentItem': parent, 'linkMode': 'imported_file',
            'contentType': 'application/pdf', 'filename': filename or f'{key}.pdf', 'md5': md5(pdf), **kw}


class FakeZotero:
    def __init__(self):
        self.ver = 10
        self.lib = {
            'P1': {'key': 'P1', 'itemType': 'journalArticle', 'title': 'Cambrian trilobites', 'date': 'March 2020',
                   'publicationTitle': 'J. Paleontology', 'DOI': '10.1/x', 'collections': ['BBBB'],
                   'creators': [{'creatorType': 'author', 'lastName': 'Kim', 'firstName': 'J.'}]},
            'X1': att('X1', 'P1', PDF_LOCAL, 'Kim 2020.pdf'),
            'P2': {'key': 'P2', 'itemType': 'book', 'title': 'Brachiopods', 'date': '1999', 'collections': ['AAAA']},
            'X2': att('X2', 'P2', PDF_REMOTE),
            'S1': att('S1', '', PDF_LOOSE, 'scan.pdf', parentItem=None, collections=['AAAA'], title=''),
            'N1': {'key': 'N1', 'itemType': 'note', 'parentItem': 'P1'},
            'J1': att('J1', 'P1', b'{}', 'ocr.json', contentType='application/json'),
            'P3': {'key': 'P3', 'itemType': 'journalArticle', 'title': 'In the trash', 'collections': []},
            'X3': att('X3', 'P3', PDF_TRASHED),
        }
        self.colls = [{'key': 'AAAA', 'name': 'Palaeozoic', 'parentCollection': False},
                      {'key': 'BBBB', 'name': 'Cambrian', 'parentCollection': 'AAAA'}]
        self.trash = {'P3', 'X3'}
        self.files = {'X1': PDF_LOCAL, 'X2': PDF_REMOTE, 'S1': PDF_LOOSE, 'X3': PDF_TRASHED}
        self.item_calls, self.downloads, self.gone = 0, [], []

    def version(self):
        return self.ver

    def items(self, since):
        self.item_calls += 1
        return [copy.deepcopy(d) for k, d in self.lib.items() if k not in self.trash]

    def collections(self):
        return copy.deepcopy(self.colls)

    def trash_keys(self):
        return set(self.trash)

    def deleted(self, since):
        return {'items': list(self.gone), 'collections': []}

    def download(self, key):
        self.downloads.append(key)
        return self.files[key]


@pytest.fixture
def env(live_server, transactional_db, tmp_path, monkeypatch, settings):
    settings.PMSERVER_DATA_DIR = tmp_path / 'server-data'
    for user in ('alice', 'bob'):
        call_command('adduser', user, verbosity=0)
    monkeypatch.setenv('PMSYNC_DATA_DIR', str(tmp_path / 'cache'))
    storage = tmp_path / 'Zotero' / 'storage' / 'X1'
    storage.mkdir(parents=True)
    (storage / 'Kim 2020.pdf').write_bytes(PDF_LOCAL)
    cache = HashCache(tmp_path / 'cache' / 'hashes.sqlite3')
    yield live_server.url, tmp_path / 'Zotero', cache
    cache.close()


def run(url, user, cfg, zot, cache, **kw):
    return sync_source(Server(url, user), cfg, cache, api=zot, **kw)


def test_zotero_syncs_downloads_only_what_it_lacks_and_then_nothing(env, tmp_path):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='111', api_key='k', zotero_dir=str(zdir))

    r = run(url, 'alice', cfg, zot, cache)
    assert r.uploaded == 2 + 1 and sorted(zot.downloads) == ['S1', 'X2']    # X1 went up from storage/
    assert not list((tmp_path / 'cache' / 'downloads').iterdir())         # downloads deleted after upload
    # /items leaves trashed items out, so P3 (trashed before the first sync) is never seen.
    assert r.summary['items']['added'] == 3                                # P1 P2 S1
    assert Document.objects.count() == 3 and not Item.objects.filter(key='P3').exists()
    p1 = Item.objects.get(key='P1')
    assert (p1.year, p1.journal, p1.doi) == ('2020', 'J. Paleontology', '10.1/x')
    assert Collection.objects.get(key='BBBB').parent.key == 'AAAA'
    doc = Document.objects.get(sha256=hashlib.sha256(PDF_LOCAL).hexdigest())
    assert (doc.title, doc.authors) == ('Cambrian trilobites', 'Kim, J.')

    r = run(url, 'alice', cfg, zot, cache)
    assert (r.uploaded, zot.item_calls, len(zot.downloads)) == (0, 1, 2)   # same version: no item fetch
    assert r.summary['items']['unchanged'] == 3


def test_an_item_moved_to_the_trash_leaves_mine(env):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='117', api_key='k', zotero_dir=str(zdir))
    run(url, 'alice', cfg, zot, cache)
    zot.ver += 1
    zot.trash |= {'P2', 'X2'}          # items(since) won't list it; the trash keys will
    r = run(url, 'alice', cfg, zot, cache)
    assert r.summary['items']['removed'] == 1 and Item.objects.get(key='P2').trashed
    zot.ver += 1
    zot.trash -= {'P2', 'X2'}          # restored: it comes back in items(since)
    run(url, 'alice', cfg, zot, cache)
    assert not Item.objects.get(key='P2').trashed


def test_a_file_moved_to_the_trash_leaves_its_item(env):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='118', api_key='k', zotero_dir=str(zdir))
    run(url, 'alice', cfg, zot, cache)
    # A file replaced in Zotero (Manuel 2009, 12-13): the old one to the trash, the new one beside it.
    zot.ver += 1
    zot.trash.add('X2')                # items(since) won't list it; the cache still has it
    new = make_pdf(1, 'replacement')
    zot.lib['X4'], zot.files['X4'] = att('X4', 'P2', new), new
    r = run(url, 'alice', cfg, zot, cache)
    assert (r.uploaded, zot.downloads[-1], r.failed) == (1, 'X4', [])
    assert r.summary['files']['removed'] == 1
    p2 = Item.objects.get(key='P2')
    assert not p2.trashed and list(p2.files.values_list('key', flat=True)) == ['X4']


def test_a_collection_deleted_in_zotero_disappears(env):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='112', api_key='k', zotero_dir=str(zdir))
    run(url, 'alice', cfg, zot, cache)

    zot.ver += 1
    zot.colls = zot.colls[:1]
    zot.lib['P1']['collections'] = []
    run(url, 'alice', cfg, zot, cache)
    assert Collection.objects.get(key='BBBB').removed_at is not None
    assert Collection.objects.get(key='AAAA').removed_at is None


def test_an_item_deleted_for_good_in_zotero_is_removed(env):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Zotero', kind='zotero', library_id='113', api_key='k', zotero_dir=str(zdir))
    run(url, 'alice', cfg, zot, cache)
    zot.ver += 1
    del zot.lib['P2'], zot.lib['X2']
    zot.gone = ['P2', 'X2']
    r = run(url, 'alice', cfg, zot, cache)
    assert r.summary['items']['removed'] == 1
    assert Item.objects.get(key='P2').removed_at is not None


def test_a_pdf_the_server_has_is_linked_by_md5_without_downloading(env):
    url, zdir, cache = env
    alice_zot = FakeZotero()
    run(url, 'alice', SourceConfig(name='Z', kind='zotero', library_id='114', api_key='k', zotero_dir=str(zdir)),
        alice_zot, cache)

    bob_zot = FakeZotero()          # bob holds the same PDFs, no local Zotero folder
    r = run(url, 'bob', SourceConfig(name='Z', kind='zotero', library_id='115', api_key='k'), bob_zot, cache)
    assert (r.uploaded, bob_zot.downloads) == (0, [])
    assert r.summary['files']['linked'] == 3
    assert Document.objects.count() == 3


def test_dry_run_counts_without_touching_the_server(env):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Z', kind='zotero', library_id='116', api_key='k', zotero_dir=str(zdir))
    r = run(url, 'alice', cfg, zot, cache, dry_run=True)
    assert (r.would_upload, zot.downloads, Item.objects.count()) == (3, [], 0)


def test_only_chosen_collections_and_those_under_them(env):
    url, zdir, cache = env
    zot = FakeZotero()
    zot.colls.append({'key': 'CCCC', 'name': 'Elsewhere', 'parentCollection': False})
    zot.lib['P2']['collections'] = ['CCCC']
    cfg = SourceConfig(name='Z', kind='zotero', library_id='118', api_key='k', zotero_dir=str(zdir),
                       collections=['Palaeozoic'])               # by name; BBBB comes along as its child
    run(url, 'alice', cfg, zot, cache)
    assert sorted(Collection.objects.values_list('key', flat=True)) == ['AAAA', 'BBBB']
    assert sorted(Item.objects.values_list('key', flat=True)) == ['P1', 'S1']     # P2 lives in CCCC only
    assert 'X2' not in zot.downloads


def test_an_unknown_collection_name_is_an_error_not_an_empty_sync(env):
    url, zdir, cache = env
    cfg = SourceConfig(name='Z', kind='zotero', library_id='119', api_key='k', collections=['Typo'])
    with pytest.raises(ValueError, match='Typo'):
        run(url, 'alice', cfg, FakeZotero(), cache)
    assert Item.objects.count() == 0


def stored(tmp_path, files: dict) -> str:
    """A storage/-like folder (the desktop's pdf_cache): <attachment key>/<any name>.pdf."""
    root = tmp_path / 'pdf_cache'
    for key, data in files.items():
        (root / key).mkdir(parents=True, exist_ok=True)
        (root / key / f'cached {key}.pdf').write_bytes(data)
    return str(root)


def test_a_storage_dir_sends_its_files_and_reads_none_the_server_has(env, tmp_path):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Z', kind='zotero', library_id='120', api_key='k',
                       storage_dir=stored(tmp_path, {'X1': PDF_LOCAL, 'X2': PDF_REMOTE}))
    r = run(url, 'alice', cfg, zot, cache)
    assert (r.uploaded, zot.downloads) == (3, ['S1'])          # X1 and X2 went up from the folder
    assert Document.objects.count() == 3

    bob_zot, misses = FakeZotero(), cache.misses
    cfg = SourceConfig(name='Z', kind='zotero', library_id='121', api_key='k',
                       storage_dir=stored(tmp_path / 'bob', {'X1': PDF_LOCAL, 'X2': PDF_REMOTE}))
    r = run(url, 'bob', cfg, bob_zot, cache)
    assert (r.uploaded, bob_zot.downloads, cache.misses) == (0, [], misses)   # matched by md5, nothing read
    assert r.summary['files']['linked'] == 3


def test_a_stored_copy_that_is_not_zoteros_file_is_downloaded_instead(env, tmp_path):
    url, zdir, cache = env
    zot = FakeZotero()
    cfg = SourceConfig(name='Z', kind='zotero', library_id='122', api_key='k',
                       storage_dir=stored(tmp_path, {'X2': PDF_LOOSE}))       # another PDF under X2's key
    r = run(url, 'alice', cfg, zot, cache)
    assert sorted(zot.downloads) == ['S1', 'X1', 'X2'] and r.uploaded == 3
    assert Document.objects.filter(sha256=hashlib.sha256(PDF_REMOTE).hexdigest()).exists()


def test_a_lookup_bigger_than_one_request_goes_in_batches(env, monkeypatch):
    url, zdir, cache = env
    run(url, 'alice', SourceConfig(name='Z', kind='zotero', library_id='123', api_key='k', zotero_dir=str(zdir)),
        FakeZotero(), cache)
    monkeypatch.setattr(Server, 'LOOKUP_BATCH', 2)
    shas = [hashlib.sha256(p).hexdigest() for p in (PDF_LOCAL, PDF_REMOTE)] + ['0' * 64]
    have = Server(url, 'alice').lookup(sha256=shas, md5=[md5(PDF_LOOSE), 'f' * 32])
    assert sorted(have['sha256']) == sorted(shas[:2])
    assert list(have['md5']) == [md5(PDF_LOOSE)]
