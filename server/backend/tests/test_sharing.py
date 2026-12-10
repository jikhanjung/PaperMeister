"""Groups and private collections (12-09): who sees whose documents."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command

from assistant import tools
from library.models import Collection
from library.queries import visible_collections, visible_documents
from library.search import search

from .conftest import unlock_admin
from .test_web import put_doc


def _ids(user):
    return set(visible_documents(user).values_list('sha256', flat=True))


def test_groups_share_and_private_collections_dont(data_dir, users, api):
    alice, bob = users
    call_command('adduser', 'carol', verbosity=0)
    carol = get_user_model().objects.get(username='carol')
    pub, _ = put_doc(api, 'alice', 'pub', collection='Trilobites')
    sec, _ = put_doc(api, 'alice', 'sec', collection='Drafts')
    loose, _ = put_doc(api, 'alice', 'loose')
    mine, _ = put_doc(api, 'carol', 'carol')
    every = {pub.sha256, sec.sha256, loose.sha256}
    assert _ids(bob) >= every                               # same group: everything
    assert _ids(carol) == {mine.sha256}                     # no group: only her own
    assert not (_ids(alice) & {mine.sha256})

    drafts = Collection.objects.get(name='Drafts')
    child = Collection.objects.create(source=drafts.source, parent=drafts, key='child', name='Child')
    Collection.objects.filter(pk=drafts.pk).update(private=True)
    assert sec.sha256 not in _ids(bob) and {pub.sha256, loose.sha256} <= _ids(bob)
    assert sec.sha256 in _ids(alice)                        # the owner still sees it
    assert set(visible_collections(bob).values_list('name', flat=True)) & {'Drafts', 'Child'} == set()
    assert {'Drafts', 'Child'} <= set(visible_collections(alice).values_list('name', flat=True))
    assert child.pk not in set(visible_collections(bob).values_list('pk', flat=True))

    # Search and the assistant's tools follow the same rule.
    assert sec.pk not in {r['document'].pk for r in search(bob, 'sec')}
    ctx = tools.Context(user=bob, url=lambda p: 'http://x' + p)
    assert 'Drafts' not in tools.list_collections(ctx)['tree'] and 'Trilobites' in tools.list_collections(ctx)['tree']

    # Carol joins the lab: she sees Alice's shared documents, and Alice sees hers.
    carol.groups.add(Group.objects.get(name='lab'))
    assert {pub.sha256, loose.sha256} <= _ids(carol) and sec.sha256 not in _ids(carol)
    assert mine.sha256 in _ids(alice)


def test_the_owner_toggles_private_and_others_see_the_tree(client, data_dir, users, api):
    alice, bob = users
    put_doc(api, 'alice', 'pub', collection='Trilobites')
    coll = Collection.objects.get(name='Trilobites')
    client.force_login(bob)
    page = client.get('/library?scope=all').content.decode()
    assert '내 그룹의 공유' in page and f'collection={coll.pk}' in page
    assert client.post(f'/collections/{coll.pk}/private', {'private': '1'}).status_code == 404   # not his
    client.force_login(alice)
    page = client.get(f'/library?scope=mine&collection={coll.pk}').content.decode()
    assert '비공개로' in page
    client.post(f'/collections/{coll.pk}/private', {'private': '1'})
    coll.refresh_from_db()
    assert coll.private
    assert '🔒' in client.get(f'/library?scope=mine&collection={coll.pk}').content.decode()
    client.force_login(bob)
    assert f'collection={coll.pk}' not in client.get('/library?scope=all').content.decode()


def test_admin_manages_groups(client, users):
    alice, bob = users
    alice.is_staff = alice.is_superuser = True
    alice.save()
    client.force_login(alice)
    unlock_admin(client)
    client.post('/users/groups/add', {'name': 'Paleo'})
    paleo = Group.objects.get(name='Paleo')
    client.post('/users/groups/add', {'name': 'paleo'})
    assert Group.objects.filter(name__iexact='paleo').count() == 1
    client.post(f'/users/{bob.pk}', {'what': 'groups', 'group': [str(paleo.pk)]})
    assert list(bob.groups.values_list('name', flat=True)) == ['Paleo']
    assert 'Paleo · 1' in client.get('/users').content.decode()
    client.post(f'/users/groups/{paleo.pk}/delete')
    assert not Group.objects.filter(name='Paleo').exists() and bob.groups.count() == 0


def test_a_private_paper_does_not_show_through_citations(client, data_dir, users, api):
    """Q is shared; P sits in Alice's private collection. Q cites P and P cites Q:
    Bob sees Q's references without a trace of P — no "on the server", no citing title,
    no doc id or count from the assistant's tools (12-10)."""
    from library.models import Reference
    alice, bob = users
    q, _ = put_doc(api, 'alice', 'shared paper', collection='Trilobites')
    p, _ = put_doc(api, 'alice', 'secret paper', collection='Drafts')
    Document = type(p)
    Document.objects.filter(pk=p.pk).update(title='Secret Title Xyz')
    Reference.objects.create(citing=q, order_index=0, raw_text='Someone 2001. A cited work.', source='t', resolved=p)
    Reference.objects.create(citing=p, order_index=0, raw_text='Q again.', source='t', resolved=q)
    Collection.objects.filter(name='Drafts').update(private=True)

    client.force_login(bob)
    page = client.get(f'/d/{q.sha256}?tab=refs').content.decode()
    assert 'A cited work' in page and 'Secret Title Xyz' not in page and p.sha256 not in page
    assert 'held badge' not in page
    ctx = tools.Context(user=bob, url=lambda path: 'http://x' + path)
    assert 'in_library' not in tools.references(ctx, q.pk)['references'][0]
    assert tools.get_document(ctx, q.pk)['cited_by_in_library'] == 0
    assert tools.cited_by(ctx, q.pk)['total'] == 0

    client.force_login(alice)                                 # the owner sees both ways
    page = client.get(f'/d/{q.sha256}?tab=refs').content.decode()
    assert 'Secret Title Xyz' in page and 'held badge' in page
    ctx = tools.Context(user=alice, url=lambda path: 'http://x' + path)
    assert tools.references(ctx, q.pk)['references'][0]['in_library'] == p.pk
    assert tools.get_document(ctx, q.pk)['cited_by_in_library'] == 1


def test_shared_sources_with_nothing_to_show_are_not_listed(client, data_dir, users, api):
    alice, bob = users
    client.force_login(bob)
    put_doc(api, 'bob', 'his own')                          # Alice has no source yet
    assert '내 그룹의 공유' not in client.get('/library').content.decode()
    put_doc(api, 'alice', 'filed', collection='Drafts')
    assert '내 그룹의 공유' in client.get('/library').content.decode()
    Collection.objects.filter(name='Drafts').update(private=True)   # all she has is private
    assert '내 그룹의 공유' not in client.get('/library').content.decode()


def test_a_members_source_of_loose_pdfs_is_listed_and_opens(client, data_dir, users, api):
    """Uploads (or a folder) with documents but no collection: in the shared tree, and its
    link lists them — the private ones left out."""
    from library.models import Source
    alice, bob = users
    loose, _ = put_doc(api, 'alice', 'loose one')
    secret, _ = put_doc(api, 'alice', 'secret one', collection='Drafts')
    Collection.objects.filter(name='Drafts').update(private=True)
    src = Source.objects.get(user=alice, kind='upload')
    client.force_login(bob)
    page = client.get('/library').content.decode()
    assert '내 그룹의 공유' in page and f'?scope=all&source={src.pk}' in page
    listed = client.get(f'/library?scope=all&source={src.pk}').content.decode()
    assert loose.sha256 in listed and secret.sha256 not in listed
    assert 'Uploads <span class="muted small">· alice' in listed
    carol_src = Source.objects.create(user=get_user_model().objects.create(username='carol'), kind='upload', name='Uploads')
    assert client.get(f'/library?scope=all&source={carol_src.pk}').content.decode().count('data-sha=') == 0
