"""PUT /sources/{id}/snapshot — the server half of S2's finish line."""
import gzip
import hashlib
import json

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from library import snapshot
from library.models import Collection, Document, Item, ItemCollection, ItemFile, Source

from .conftest import make_pdf, sha256

pytestmark = pytest.mark.django_db

SYNC = {'X-PMSync-Version': '1'}
PARTIAL = {'X-PMSync-Version': '2'}


@pytest.fixture
def sync(client):
    class Sync:
        def __init__(self, user_id):
            self.h = {'X-PM-User': user_id}

        def source(self, kind='directory', name='Papers', external_id='host:/papers'):
            resp = client.post('/api/v1/sources', {'kind': kind, 'name': name, 'external_id': external_id},
                               content_type='application/json', headers=self.h)
            assert resp.status_code in (200, 201), resp.content
            return resp.json()['id']

        def snapshot(self, source_id, snap, *, status=200, headers=None, gz=False):
            body = json.dumps(snap).encode()
            h = {**self.h, **SYNC, **(headers or {})}
            if gz:
                body = gzip.compress(body)
                h['Content-Encoding'] = 'gzip'
            resp = client.put(f'/api/v1/sources/{source_id}/snapshot', body,
                              content_type='application/json', headers=h)
            assert resp.status_code == status, resp.content
            return resp.json()

        def put_blob(self, pdf):
            return client.put(f'/api/v1/blobs/{sha256(pdf)}', pdf, content_type='application/pdf', headers=self.h)

        def get(self, path):
            return client.get(path, headers=self.h).json()

    return Sync


def folder_item(path, pdf, *, collection=None, md5_only=False):
    f = {'key': path, 'filename': path.rsplit('/', 1)[-1], 'size': len(pdf)}
    if md5_only:
        f['md5'] = hashlib.md5(pdf).hexdigest()   # noqa: S324 — Zotero's attachment hash
    else:
        f['sha256'] = sha256(pdf)
    return {'key': path, 'title': '', 'collections': [collection] if collection else [], 'files': [f]}


def test_first_sync_lists_missing_files_then_a_second_sync_uploads_nothing(sync, users, data_dir):
    a, b = make_pdf(1, 'a'), make_pdf(2, 'b')
    s = sync('alice')
    src = s.source()
    snap = {'source_version': 'dir:1', 'collections': [{'key': 'Trilobites', 'name': 'Trilobites'}],
            'items': [folder_item('Trilobites/a.pdf', a, collection='Trilobites'), folder_item('b.pdf', b)]}
    first = s.snapshot(src, snap)
    assert first['items']['added'] == 2 and first['collections']['added'] == 2      # + the folder itself
    root = Collection.objects.get(source_id=src, key='/')
    assert Collection.objects.get(key='Trilobites').parent == root
    assert set(ItemCollection.objects.filter(collection=root).values_list('item__key', flat=True)) == {'b.pdf'}
    assert {m['sha256'] for m in first['missing']} == {sha256(a), sha256(b)}

    for pdf in (a, b):
        assert s.put_blob(pdf).status_code == 201
    assert ItemFile.objects.filter(document=None).count() == 0      # the uploads attached

    second = s.snapshot(src, snap)
    assert second['missing'] == []
    assert second['items'] == {'added': 0, 'updated': 0, 'removed': 0, 'revived': 0, 'unchanged': 2}
    assert s.get('/api/v1/documents?scope=mine')['count'] == 2


def test_moving_or_renaming_a_file_keeps_its_document(sync, users, data_dir):
    pdf = make_pdf(1, 'moved')
    s = sync('alice')
    src = s.source()
    s.snapshot(src, {'items': [folder_item('old/name.pdf', pdf)]})
    s.put_blob(pdf)
    doc_id = Document.objects.get().pk

    out = s.snapshot(src, {'items': [folder_item('new/Renamed.pdf', pdf)]})
    assert out['missing'] == [] and out['files']['linked'] == 1
    assert out['items']['added'] == 1 and out['items']['removed'] == 1
    assert Document.objects.get().pk == doc_id and Document.objects.count() == 1
    assert ItemFile.objects.get(item__removed_at=None).document_id == doc_id


def test_a_collection_removed_at_the_source_disappears(sync, users, data_dir):
    pdf = make_pdf(1, 'c')
    s = sync('alice')
    src = s.source(kind='zotero', name='My Zotero', external_id='users/1')
    colls = [{'key': 'AAAA1111', 'name': 'Cambrian'}, {'key': 'BBBB2222', 'name': 'Sub', 'parent': 'AAAA1111'}]
    item = folder_item('ITEM0001', pdf, collection='BBBB2222')
    s.snapshot(src, {'collections': colls, 'items': [item]})
    assert [c['name'] for c in s.get(f'/api/v1/collections?source={src}')] == ['Cambrian', 'Sub']
    assert Collection.objects.get(key='BBBB2222').parent.key == 'AAAA1111'

    item['collections'] = []
    out = s.snapshot(src, {'collections': colls[:1], 'items': [item]})
    assert out['collections']['removed'] == 1
    assert [c['name'] for c in s.get(f'/api/v1/collections?source={src}')] == ['Cambrian']

    out = s.snapshot(src, {'collections': colls, 'items': [item]})        # and back
    assert out['collections']['revived'] == 1


def test_a_file_known_by_md5_links_to_a_document_the_server_has(sync, users, data_dir):
    pdf = make_pdf(1, 'md5')
    sync('bob').put_blob(pdf)                                      # someone already brought it
    s = sync('alice')
    out = s.snapshot(s.source(kind='zotero', external_id='users/2'), {'items': [folder_item('K1', pdf, md5_only=True)]})
    assert out['missing'] == [] and out['files']['linked'] == 1
    assert ItemFile.objects.get().sha256 == sha256(pdf)


def test_a_file_known_by_md5_attaches_when_its_bytes_arrive(sync, users, data_dir):
    pdf = make_pdf(1, 'md5-later')
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/3')
    out = s.snapshot(src, {'items': [folder_item('K2', pdf, md5_only=True)]})
    assert [m['md5'] for m in out['missing']] == [hashlib.md5(pdf).hexdigest()]  # noqa: S324
    s.put_blob(pdf)
    assert ItemFile.objects.get().document is not None
    assert s.snapshot(src, {'items': [folder_item('K2', pdf, md5_only=True)]})['missing'] == []


def test_zotero_bibliography_shows_in_the_all_list(sync, users, data_dir):
    pdf = make_pdf(1, 'biblio')
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/4')
    item = folder_item('K3', pdf) | {'title': 'Trilobites of Korea', 'year': 2020, 'journal': 'J. Paleo',
                                     'creators': [{'lastName': 'Kim', 'firstName': 'J.'}]}
    s.snapshot(src, {'items': [item]})
    s.put_blob(pdf)
    row = s.get('/api/v1/documents?scope=all')['results'][0]
    assert (row['title'], row['authors'], row['year'], row['display_source']) == \
        ('Trilobites of Korea', 'Kim, J.', '2020', 'item')

    item['title'] = 'Cambrian trilobites of Korea'
    s.snapshot(src, {'items': [item]})
    assert s.get('/api/v1/documents?scope=all')['results'][0]['title'] == 'Cambrian trilobites of Korea'


def test_trashed_items_leave_mine(sync, users, data_dir):
    pdf = make_pdf(1, 'trash')
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/5')
    item = folder_item('K4', pdf)
    s.snapshot(src, {'items': [item]})
    s.put_blob(pdf)
    out = s.snapshot(src, {'items': [item | {'trashed': True}]})
    assert out['items']['removed'] == 1
    assert s.get('/api/v1/documents?scope=mine')['count'] == 0


def test_removing_most_of_a_source_needs_allow_mass_removal(sync, users, data_dir):
    s = sync('alice')
    src = s.source()
    pdfs = [make_pdf(1, f'm{i}') for i in range(8)]
    s.snapshot(src, {'items': [folder_item(f'p{i}.pdf', p) for i, p in enumerate(pdfs)]})

    refused = s.snapshot(src, {'items': [folder_item('p0.pdf', pdfs[0])]}, status=409)
    assert refused['error'] == 'mass_removal' and (refused['removing'], refused['live']) == (7, 8)
    assert Item.objects.live().count() == 8                       # nothing changed

    out = s.snapshot(src, {'items': [folder_item('p0.pdf', pdfs[0])], 'allow_mass_removal': True})
    assert out['items']['removed'] == 7


def test_a_few_removals_from_a_small_source_pass(sync, users, data_dir):
    s = sync('alice')
    src = s.source()
    pdfs = [make_pdf(1, f's{i}') for i in range(4)]
    s.snapshot(src, {'items': [folder_item(f'p{i}.pdf', p) for i, p in enumerate(pdfs)]})
    assert s.snapshot(src, {'items': []})['items']['removed'] == 4


def test_gzip_body(sync, users, data_dir):
    s = sync('alice')
    out = s.snapshot(s.source(), {'items': [folder_item('g.pdf', make_pdf(1, 'gz'))]}, gz=True)
    assert out['items']['added'] == 1


@pytest.mark.parametrize('snap', [
    [],
    {'items': [{'title': 'no key'}]},
    {'items': [{'key': 'a'}, {'key': 'a'}]},
    {'collections': [{'key': 'c', 'parent': 'nowhere'}]},
    {'items': [{'key': 'a', 'collections': ['nowhere']}]},
    {'items': [{'key': 'a', 'files': [{'key': 'f', 'sha256': 'xyz'}]}]},
    {'items': [{'key': 'a', 'files': [{'key': 'f', 'size': -1}]}]},
    {'partial': True, 'items': [{'key': 'a'}]},                       # a piece without the whole's keys
])
def test_a_malformed_snapshot_is_refused_whole(sync, users, data_dir, snap):
    s = sync('alice')
    assert s.snapshot(s.source(), snap, status=400)['error'] == 'bad_snapshot'
    assert Item.objects.count() == 0


def test_an_old_or_missing_sync_version_is_told_what_to_get(sync, users, data_dir, client):
    s = sync('alice')
    src = s.source()
    resp = client.put(f'/api/v1/sources/{src}/snapshot', b'{}', content_type='application/json',
                      headers={'X-PM-User': 'alice'})
    assert resp.status_code == 426 and resp.json()['accepted'] == [1, 2]


def test_only_my_own_non_upload_sources_take_snapshots(sync, users, data_dir):
    src = sync('alice').source()
    sync('bob').snapshot(src, {}, status=404)
    upload_src = sync('alice').get('/api/v1/me')['sources'][0]
    assert upload_src['kind'] == 'upload'
    sync('alice').snapshot(upload_src['id'], {}, status=400)


def test_registering_a_source_twice_returns_the_same_one(sync, users):
    s = sync('alice')
    assert s.source(name='A') == s.source(name='B')
    assert [x['name'] for x in s.get('/api/v1/sources') if x['kind'] == 'directory'] == ['B']


def test_source_status_counts(sync, users, data_dir):
    s = sync('alice')
    src = s.source()
    a = make_pdf(1, 'st')
    s.snapshot(src, {'collections': [{'key': 'x', 'name': 'x'}], 'items': [folder_item('x/a.pdf', a, collection='x')]})
    st = s.get(f'/api/v1/sources/{src}/status')
    assert (st['items'], st['collections'], st['files'], st['files_on_server'], len(st['missing'])) == (1, 2, 1, 0, 1)


def test_a_folder_is_its_own_collection_and_opens_and_goes_private(sync, users, data_dir, client):
    """12-10: a folder source's line in the tree is the folder's collection — listing all
    of it, sub-folders included — and making it private hides the whole folder."""
    alice, bob = users
    s = sync('alice')
    src = s.source(name='Papers')
    a, b = make_pdf(1, 'fa'), make_pdf(1, 'fb')
    s.snapshot(src, {'collections': [{'key': 'Sub', 'name': 'Sub'}],
                     'items': [folder_item('loose.pdf', a), folder_item('Sub/in.pdf', b, collection='Sub')]})
    root = Collection.objects.get(source_id=src, key='/')
    client.force_login(alice)
    page = client.get('/library').content.decode()
    tree = page.split('class="tree"')[1].split('</aside>')[0]
    assert f'?scope=mine&collection={root.pk}"' in tree and tree.count('>Papers<') == 1
    assert tree.index(f'collection={root.pk}"') < tree.index('>Sub<')
    listed = client.get(f'/library?collection={root.pk}').content.decode()
    assert listed.count('class="row') == 2                   # the loose PDF and the one in Sub
    client.post(f'/collections/{root.pk}/private', {'private': '1'})
    client.force_login(bob)
    assert 'Papers' not in client.get('/library').content.decode().split('class="tree"')[1].split('</aside>')[0]


def test_my_library_shows_a_folder_pdf_by_its_document_bibliography(sync, users, data_dir, client):
    """A folder's PDF has no record of its own: My library shows its document's display
    bibliography (from Info once extracted) and sorts by it, not the file path (12-10)."""
    alice, _bob = users
    s = sync('alice')
    src = s.source(name='Papers')
    a, b = make_pdf(1, 'ba'), make_pdf(1, 'bb')
    s.snapshot(src, {'collections': [], 'items': [folder_item('zz-scan-001.pdf', a), folder_item('aa-scan-002.pdf', b)]})
    s.put_blob(a)
    s.put_blob(b)
    Document.objects.filter(sha256=sha256(a)).update(title='Alpha trilobites', authors='Kim, A.', year='1990')
    Document.objects.filter(sha256=sha256(b)).update(title='Zeta brachiopods', authors='Lee, B.', year='2001')
    client.force_login(alice)
    page = client.get('/library?scope=mine&sort=title').content.decode()
    assert 'Alpha trilobites' in page and 'Kim, A.' in page and '>1990<' in page
    assert page.index('Alpha trilobites') < page.index('Zeta brachiopods')
    assert 'title="zz-scan-001.pdf"' not in page
    by_year = client.get('/library?scope=mine&sort=year&dir=desc').content.decode()
    assert by_year.index('Zeta brachiopods') < by_year.index('Alpha trilobites')


# ── the owner edits a folder's or an upload's bibliography (library.items, 12-10) ──


def _folder_doc(sync, title='Extracted title'):
    s = sync('alice')
    src = s.source(name='Papers')
    pdf = make_pdf(1, 'edit')
    snap = {'collections': [], 'items': [folder_item('scan-001.pdf', pdf)]}
    s.snapshot(src, snap)
    s.put_blob(pdf)
    doc = Document.objects.get(sha256=sha256(pdf))
    Document.objects.filter(pk=doc.pk).update(title=title, authors='Kim, A.', year='1990')
    return s, src, snap, Item.objects.get(key='scan-001.pdf'), doc


def test_the_owner_edits_and_a_sync_keeps_it(sync, users, data_dir, client):
    alice, bob = users
    s, src, snap, item, doc = _folder_doc(sync)
    client.force_login(alice)
    page = client.get(f'/d/{doc.sha256}?tab=metadata').content.decode()
    assert f'/items/{item.pk}/bibliography' in page and 'Extracted title' in page   # prefilled from what shows
    r = client.post(f'/items/{item.pk}/bibliography', {
        'title': 'Cambrian  trilobites of Korea', 'authors': 'Park, Tae-Yoon\nChoi, Duck K.', 'year': '2011',
        'journal': 'J. Paleont.', 'volume': '85', 'issue': '2', 'pages': '1-20', 'doi': ''})
    assert r.status_code == 302
    item.refresh_from_db()
    doc.refresh_from_db()
    assert item.edited_at and item.title == 'Cambrian trilobites of Korea'
    assert item.creators_json[1] == {'creatorType': 'author', 'lastName': 'Choi', 'firstName': 'Duck K.'}
    assert doc.title == 'Cambrian trilobites of Korea' and doc.display_source == 'item'   # the All view too
    listed = client.get('/library?scope=mine').content.decode()
    assert 'Cambrian trilobites of Korea' in listed and 'Park, Tae-Yoon; Choi, Duck K.' in listed

    s.snapshot(src, snap)                                   # the folder syncs again: the edit stays
    item.refresh_from_db()
    assert item.title == 'Cambrian trilobites of Korea' and item.year == '2011'

    client.post(f'/items/{item.pk}/bibliography', {'reset': '1'})
    item.refresh_from_db()
    assert item.edited_at is None and item.title == '' and item.creators_json == []

    client.force_login(bob)                                 # not his
    assert client.post(f'/items/{item.pk}/bibliography', {'title': 'x'}).status_code == 404


def test_a_zotero_item_is_not_edited_here(sync, users, data_dir, client):
    alice, _ = users
    s = sync('alice')
    zid = s.source(kind='zotero', name='Zotero', external_id='zotero:1')
    pdf = make_pdf(1, 'z')
    s.snapshot(zid, {'collections': [], 'items': [{**folder_item('Z1', pdf), 'item_type': 'journalArticle',
                                                    'title': 'From Zotero'}]})
    item = Item.objects.get(source__kind=Source.ZOTERO)
    client.force_login(alice)
    assert client.post(f'/items/{item.pk}/bibliography', {'title': 'x'}).status_code == 404
    item.refresh_from_db()
    assert item.title == 'From Zotero'


def test_a_partial_snapshot_changes_only_what_it_carries(sync, users, data_dir):
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/9')
    coll = [{'key': 'C1', 'name': 'Trilobites'}]
    whole = [folder_item(f'K{i}', make_pdf(1, f'p{i}'), collection='C1') for i in range(3)]
    s.snapshot(src, {'source_version': '7', 'collections': coll, 'items': whole})
    before = Source.objects.get(pk=src)

    new = folder_item('K3', make_pdf(1, 'p3'))
    piece = {'partial': True, 'keys': ['K0', 'K1', 'K2', 'K3'], 'source_version': '8', 'collections': coll,
             'items': [whole[0] | {'title': 'Agnostida'}, new]}
    out = s.snapshot(src, piece, headers=PARTIAL)
    assert out['items'] == {'added': 1, 'updated': 1, 'removed': 0, 'revived': 0, 'unchanged': 0}
    assert out['missing'] == [] and out['collections']['removed'] == 0
    assert Item.objects.live().filter(source_id=src).count() == 4          # K1, K2 left out, not removed
    assert Item.objects.get(key='K0').title == 'Agnostida'
    after = Source.objects.get(pk=src)
    assert (after.source_version, after.last_snapshot_at) == (before.source_version, before.last_snapshot_at)

    # The full snapshot that ends the sync finds it done, and lists what to upload.
    full = s.snapshot(src, {'source_version': '8', 'collections': coll, 'items': [*piece['items'], *whole[1:]]})
    assert full['items']['unchanged'] == 4 and full['files']['missing'] == 4


def test_a_partial_is_refused_when_its_whole_would_remove_most_of_the_source(sync, users, data_dir):
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/10')
    s.snapshot(src, {'items': [folder_item(f'K{i}', make_pdf(1, f'g{i}')) for i in range(8)]})

    piece = {'partial': True, 'keys': ['K0', 'X1'], 'items': [folder_item('X1', make_pdf(1, 'x'))]}
    refused = s.snapshot(src, piece, headers=PARTIAL, status=409)
    assert (refused['error'], refused['removing'], refused['live']) == ('mass_removal', 7, 8)
    assert not Item.objects.filter(key='X1').exists()                    # nothing landed

    out = s.snapshot(src, piece | {'allow_mass_removal': True}, headers=PARTIAL)
    assert out['items']['added'] == 1
    assert Item.objects.live().filter(source_id=src).count() == 9          # a piece still removes nothing


def test_an_unchanged_snapshot_writes_nothing_and_refreshes_no_display(sync, users, data_dir, monkeypatch):
    s = sync('alice')
    src = s.source(kind='zotero', external_id='users/11')
    pdfs = [make_pdf(1, f'u{i}') for i in range(12)]
    items = [folder_item(f'K{i:02d}', p, collection='C1') | {'title': f'Title {i}'} for i, p in enumerate(pdfs)]
    snap = {'collections': [{'key': 'C1', 'name': 'C'}], 'items': items}
    s.snapshot(src, snap)
    for p in pdfs:
        s.put_blob(p)
    refreshed = []
    monkeypatch.setattr(snapshot, 'refresh_display', lambda doc: refreshed.append(doc.sha256))

    with CaptureQueriesContext(connection) as q:
        assert s.snapshot(src, snap)['items']['unchanged'] == 12
    writes = [x['sql'] for x in q.captured_queries if x['sql'].split()[0] in ('INSERT', 'UPDATE', 'DELETE')]
    assert all('"library_source"' in w for w in writes), writes              # only its last-sync time
    assert len(q.captured_queries) < 20                                      # not a few per item
    assert refreshed == []

    items[3] = items[3] | {'title': 'Retitled'}
    items[5] = items[5] | {'files': [items[5]['files'][0] | {'filename': 'renamed.pdf'}]}
    s.snapshot(src, snap)
    assert sorted(refreshed) == sorted([sha256(pdfs[3]), sha256(pdfs[5])])
