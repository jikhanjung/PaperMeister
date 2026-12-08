"""S1's finish line (devlog 20261207_P01): two users upload the same PDF — one
Document, two owners; it shows in each one's "mine" and once in "all"."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from library.models import Document, Item, ItemFile

from .conftest import make_pdf, sha256

pytestmark = pytest.mark.django_db


def upload(api, user_id, pdf, name='paper.pdf', **extra):
    return api(user_id).post('/api/v1/uploads', {'file': SimpleUploadedFile(name, pdf), **extra})


def listing(api, user_id, scope):
    resp = api(user_id).get(f'/api/v1/documents?scope={scope}')
    assert resp.status_code == 200
    return resp.json()


def test_two_users_one_pdf_one_document_two_owners(api, users, data_dir):
    pdf = make_pdf(2, 'shared')
    assert upload(api, 'alice', pdf, 'Smith 2020.pdf').status_code == 201
    assert upload(api, 'bob', pdf, 'smith2020.pdf').status_code == 200

    assert Document.objects.count() == 1
    owners = set(ItemFile.objects.values_list('item__source__user__username', flat=True))
    assert owners == {'alice', 'bob'}

    for who in ('alice', 'bob'):
        mine = listing(api, who, 'mine')
        assert mine['count'] == 1
        assert mine['results'][0]['sha256'] == sha256(pdf)
        assert [i['filename'] for i in mine['results'][0]['my_items']] == \
            ['Smith 2020.pdf' if who == 'alice' else 'smith2020.pdf']
    assert listing(api, 'alice', 'all')['count'] == 1


def test_mine_holds_only_my_documents(api, users, data_dir):
    upload(api, 'alice', make_pdf(1, 'alice-only'))
    upload(api, 'bob', make_pdf(1, 'bob-only'))
    assert listing(api, 'alice', 'mine')['count'] == 1
    assert listing(api, 'alice', 'all')['count'] == 2


def test_the_same_pdf_twice_is_one_item(api, users, data_dir):
    pdf = make_pdf(1, 'twice')
    upload(api, 'alice', pdf, 'first.pdf')
    upload(api, 'alice', pdf, 'second.pdf', collection='Trilobites')
    item = Item.objects.get()
    assert item.files.get().filename == 'second.pdf'
    assert [c.name for c in item.collections.all()] == ['Trilobites']


def test_the_display_title_comes_from_the_file_name_until_an_item_has_one(api, users, data_dir):
    pdf = make_pdf(1, 'titles')
    upload(api, 'alice', pdf, 'Smith 2020 Trilobites.pdf')
    doc = Document.objects.get()
    assert (doc.title, doc.display_source) == ('Smith 2020 Trilobites', 'filename')

    from library.display import refresh_display
    item = Item.objects.get()
    item.title, item.year = 'Cambrian trilobites of Korea', '2020'
    item.creators_json = [{'lastName': 'Smith', 'firstName': 'J.'}, {'name': 'KOPRI'}]
    item.save()
    refresh_display(doc)
    doc.refresh_from_db()
    assert (doc.title, doc.authors, doc.year, doc.display_source) == \
        ('Cambrian trilobites of Korea', 'Smith, J.; KOPRI', '2020', 'item')


def test_a_document_nobody_holds_is_kept_but_hidden(api, users, data_dir):
    pdf = make_pdf(1, 'orphan')
    upload(api, 'alice', pdf)
    Item.objects.update(trashed=True)
    assert listing(api, 'alice', 'all')['count'] == 0
    assert api('alice').get(f'/api/v1/documents/{sha256(pdf)}').status_code == 404
    assert Document.objects.count() == 1
    # The same bytes arriving again bring it back.
    upload(api, 'alice', pdf)
    assert listing(api, 'alice', 'all')['count'] == 1


def test_document_detail_shows_my_items(api, users, data_dir):
    pdf = make_pdf(1, 'detail')
    upload(api, 'alice', pdf, 'a.pdf')
    body = api('bob').get(f'/api/v1/documents/{sha256(pdf)}').json()
    assert body['my_items'] == []                    # bob sees it in "all", owns none of it
    assert body['stages'] == {'ocr': 'pending', 'info': 'pending', 'refs': 'pending', 'figs': 'pending'}
    assert [i['filename'] for i in api('alice').get(f'/api/v1/documents/{sha256(pdf)}').json()['my_items']] == ['a.pdf']


def test_an_upload_without_a_file_is_refused(api, users, data_dir):
    assert api('alice').post('/api/v1/uploads', {}).status_code == 400


def test_a_bad_scope_is_refused(api, users, data_dir):
    assert api('alice').get('/api/v1/documents?scope=everyone').status_code == 400
