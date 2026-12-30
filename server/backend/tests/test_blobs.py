import re
from pathlib import Path

import pytest

from library.blobs import blob_path
from library.models import Document

from .conftest import make_pdf, sha256

pytestmark = pytest.mark.django_db


def test_put_by_hash_stores_once(api, users, data_dir):
    pdf = make_pdf(3, 'a')
    h = sha256(pdf)
    first = api('alice').put(f'/api/v1/blobs/{h}', pdf)
    assert first.status_code == 201
    assert first.json()['document']['page_count'] == 3
    assert blob_path(h).read_bytes() == pdf
    again = api('bob').put(f'/api/v1/blobs/{h}', pdf)
    assert again.status_code == 200 and again.json()['created'] is False
    assert Document.objects.count() == 1
    assert Document.objects.get().first_uploader.username == 'alice'


def test_put_with_the_wrong_hash_is_refused_and_leaves_nothing(api, users, data_dir):
    pdf = make_pdf(1, 'b')
    wrong = sha256(b'something else')
    resp = api('alice').put(f'/api/v1/blobs/{wrong}', pdf)
    assert resp.status_code == 400 and resp.json()['error'] == 'hash_mismatch'
    assert Document.objects.count() == 0
    assert not blob_path(sha256(pdf)).exists()
    assert list((data_dir / 'tmp').iterdir()) == []


def test_not_a_pdf_is_refused(api, users, data_dir):
    body = b'<html>blocked</html>'
    resp = api('alice').put(f'/api/v1/blobs/{sha256(body)}', body)
    assert resp.status_code == 415 and resp.json()['error'] == 'not_pdf'


def test_too_large_is_refused(api, users, data_dir, settings):
    settings.PMSERVER_MAX_UPLOAD_BYTES = 100
    pdf = make_pdf(1, 'c')
    resp = api('alice').put(f'/api/v1/blobs/{sha256(pdf)}', pdf)
    assert resp.status_code == 413
    assert list((data_dir / 'tmp').iterdir()) == []


def test_nginx_lets_the_largest_upload_through(settings):
    """The app refuses what is too large, with a reason; nginx in front must not do it first."""
    conf = Path(__file__).parents[2] / 'deploy/nginx/PaperMeister-subpath.conf'
    if not conf.exists():
        pytest.skip('the image build has no server/deploy/nginx')
    limit = int(re.search(r'^\s*client_max_body_size (\d+)M;', conf.read_text(encoding='utf-8'), re.M).group(1))
    assert limit * 1024 * 1024 > settings.PMSERVER_MAX_UPLOAD_BYTES


def test_a_bad_hash_in_the_path_is_refused(api, users, data_dir):
    assert api('alice').put('/api/v1/blobs/not-a-hash', make_pdf()).status_code == 400


def test_lookup_reports_what_the_server_has(api, users, data_dir):
    pdf = make_pdf(1, 'd')
    api('alice').put(f'/api/v1/blobs/{sha256(pdf)}', pdf)
    doc = Document.objects.get()
    other = sha256(b'x')
    resp = api('bob').post('/api/v1/blobs/lookup', {'sha256': [doc.sha256, other], 'md5': [doc.md5, '0' * 32]},
                           content_type='application/json')
    assert resp.status_code == 200
    assert resp.json() == {'sha256': [doc.sha256], 'md5': {doc.md5: doc.sha256}}


def test_an_unreadable_pdf_still_becomes_a_document(api, users, data_dir):
    junk = b'%PDF-1.4\nnot really a pdf\n'
    resp = api('alice').put(f'/api/v1/blobs/{sha256(junk)}', junk)
    assert resp.status_code == 201
    assert resp.json()['document']['page_count'] is None
