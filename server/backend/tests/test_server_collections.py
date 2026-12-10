"""Server collections: made, changed and filled on the web only (P01 2026-12-10)."""
from django.contrib.auth import get_user_model
from django.core.management import call_command

from assistant import tools
from library.models import Collection, CollectionDocument, Source

from .test_web import put_doc

LIB = '/library'


def _ids(page: str, docs) -> set[str]:
    return {d.sha256 for d in docs if d.sha256 in page}


def _new(client, name, parent=None) -> Collection:
    client.post('/collections/new', {'name': name, 'parent': parent.pk if parent else ''})
    return Collection.objects.filter(name=name, source__kind=Source.SERVER).latest('pk')


def test_make_fill_rename_move_and_delete(client, data_dir, users, api):
    alice, bob = users
    a, _ = put_doc(api, 'alice', 'a', title='Alpha', collection='Zot')
    b, _ = put_doc(api, 'bob', 'b', title='Beta')          # a group member's: alice sees it
    client.force_login(alice)
    page = client.get(LIB).content.decode()
    assert '서버 컬렉션' in page or 'Server collections' in page              # the tree has the place from the start
    eras = _new(client, 'Eras')
    cam = _new(client, 'Cambrian', parent=eras)
    assert cam.parent == eras and cam.source.user == alice and cam.key.startswith('s:')

    r = client.post('/collections/add', {'target': cam.pk, 'doc': [a.sha256, b.sha256, 'f' * 64],
                                         'next': f'/library?collection={cam.pk}'})
    assert r.status_code == 302 and r['Location'] == f'/library?collection={cam.pk}'
    assert set(CollectionDocument.objects.filter(collection=cam).values_list('document__sha256', flat=True)) == \
        {a.sha256, b.sha256}
    client.post('/collections/add', {'target': cam.pk, 'doc': [a.sha256]})      # again: once
    assert CollectionDocument.objects.filter(collection=cam).count() == 2
    listed = client.get(f'{LIB}?scope=mine&collection={eras.pk}').content.decode()  # the parent lists its subtree
    assert _ids(listed, [a, b]) == {a.sha256, b.sha256}
    assert f'/collections/{eras.pk}/remove' in listed and f'/collections/{eras.pk}/rename' in listed

    # Put into a new collection straight from the bar.
    client.post('/collections/add', {'target': '', 'new_name': '  Reading   list ', 'doc': [a.sha256]})
    assert CollectionDocument.objects.filter(collection__name='Reading list', document=a).exists()

    client.post(f'/collections/{cam.pk}/remove', {'doc': [b.sha256]})
    assert list(CollectionDocument.objects.filter(collection=cam).values_list('document__sha256', flat=True)) == \
        [a.sha256]
    client.post(f'/collections/{cam.pk}/rename', {'name': 'Cambrian period'})
    cam.refresh_from_db()
    assert cam.name == 'Cambrian period'
    client.post(f'/collections/{eras.pk}/move', {'parent': cam.pk})              # under itself: refused
    eras.refresh_from_db()
    assert eras.parent is None
    client.post(f'/collections/{cam.pk}/move', {'parent': ''})
    cam.refresh_from_db()
    assert cam.parent is None

    zot = Collection.objects.get(name='Zot')                                     # a synced one: not editable here
    assert client.post(f'/collections/{zot.pk}/rename', {'name': 'x'}).status_code == 404
    assert client.post('/collections/add', {'target': zot.pk, 'doc': [a.sha256]}).status_code == 404

    client.force_login(bob)                                                      # not his
    assert client.post(f'/collections/{cam.pk}/rename', {'name': 'x'}).status_code == 404
    assert client.post(f'/collections/{cam.pk}/remove', {'doc': [a.sha256]}).status_code == 404

    client.force_login(alice)
    client.post(f'/collections/{eras.pk}/delete')
    assert not Collection.objects.filter(pk=eras.pk).exists()
    assert Collection.objects.filter(pk=cam.pk).exists()                         # moved out before: kept
    assert CollectionDocument.objects.filter(document=a).exists()


def test_a_server_collection_shows_no_one_more_than_they_see(client, data_dir, users, api):
    alice, bob = users
    call_command('adduser', 'carol', verbosity=0)
    carol = get_user_model().objects.get(username='carol')                       # in no group
    pub, _ = put_doc(api, 'alice', 'pub', title='Public')
    sec, _ = put_doc(api, 'alice', 'sec', title='Secret', collection='Drafts')
    hers, _ = put_doc(api, 'carol', 'hers', title='Carols')
    client.force_login(alice)
    shelf = _new(client, 'Shelf')
    client.post('/collections/add', {'target': shelf.pk, 'doc': [pub.sha256, sec.sha256, hers.sha256]})
    assert CollectionDocument.objects.filter(collection=shelf).count() == 2      # not carol's: alice can't see it
    Collection.objects.filter(name='Drafts').update(private=True)

    client.force_login(bob)                                                      # same group
    page = client.get(f'{LIB}?scope=all&collection={shelf.pk}').content.decode()
    assert pub.sha256 in page and sec.sha256 not in page                         # the private one stays hidden
    tree = tools.list_collections(tools.Context(user=bob, url=lambda p: p))['tree']
    assert 'Shelf  (2)' in tree                                                  # the count is the owner's links
    assert tools.get_document(tools.Context(user=bob, url=lambda p: p), pub.pk)['collections'] == ['Shelf']

    Collection.objects.filter(pk=shelf.pk).update(private=True)
    assert client.get(f'{LIB}?scope=all&collection={shelf.pk}').status_code == 404
    client.force_login(carol)
    assert client.get(f'{LIB}?scope=all&collection={shelf.pk}').status_code == 404


def test_copy_a_collection_tree_into_server_collections(client, data_dir, users, api):
    alice, bob = users
    x, _ = put_doc(api, 'bob', 'x', title='X', collection='Trilobites')
    y, _ = put_doc(api, 'bob', 'y', title='Y', collection='Agnostids')
    z, _ = put_doc(api, 'bob', 'z', title='Z', collection='Hidden')
    tri = Collection.objects.get(name='Trilobites')
    Collection.objects.filter(name='Agnostids').update(parent=tri)
    Collection.objects.filter(name='Hidden').update(parent=tri, private=True)
    client.force_login(alice)
    target = _new(client, 'Mine')
    r = client.post(f'/collections/{tri.pk}/copy', {'parent': target.pk})
    copy = Collection.objects.get(name='Trilobites', source__kind=Source.SERVER)
    assert r['Location'].endswith(f'collection={copy.pk}') and copy.parent == target and copy.source.user == alice
    kids = list(copy.children.values_list('name', flat=True))
    assert kids == ['Agnostids']                                                 # bob's private one is not copied
    assert list(CollectionDocument.objects.filter(collection=copy).values_list('document', flat=True)) == [x.pk]
    agn = copy.children.get()
    assert list(CollectionDocument.objects.filter(collection=agn).values_list('document', flat=True)) == [y.pk]
    assert not CollectionDocument.objects.filter(document=z).exists()
    page = client.get(f'{LIB}?scope=mine&collection={copy.pk}').content.decode()
    assert x.sha256 in page and y.sha256 in page                                # the copy lists its subtree


def test_the_sync_api_cannot_touch_server_collections(client, data_dir, users, api):
    alice, _ = users
    client.force_login(alice)
    shelf = _new(client, 'Shelf')
    src = shelf.source
    r = client.put(f'/api/v1/sources/{src.pk}/snapshot', b'{}', content_type='application/json',
                   headers={'X-PM-User': 'alice', 'X-PMSync-Version': '1'})
    assert r.status_code == 400 and Collection.objects.filter(pk=shelf.pk).exists()
    r = client.post('/api/v1/sources', {'kind': 'server', 'name': 'n', 'external_id': 'e'},
                    content_type='application/json', headers={'X-PM-User': 'alice'})
    assert r.status_code == 400


def test_the_document_page_puts_in_and_takes_out(client, data_dir, users, api):
    alice, _ = users
    a, _ = put_doc(api, 'alice', 'a', title='Alpha')
    client.force_login(alice)
    shelf = _new(client, 'Shelf')
    page = client.get(f'/d/{a.sha256}?tab=metadata').content.decode()
    assert '/collections/add' in page and f'<option value="{shelf.pk}">' in page
    client.post('/collections/add', {'target': shelf.pk, 'doc': a.sha256, 'next': f'/d/{a.sha256}?tab=metadata'})
    page = client.get(f'/d/{a.sha256}?tab=metadata').content.decode()
    assert f'/collections/{shelf.pk}/remove' in page
    listed = client.get(f'{LIB}?scope=mine').content.decode()
    assert 'name="doc"' in listed and 'id="pick"' in listed
