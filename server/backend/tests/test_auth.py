import pytest

pytestmark = pytest.mark.django_db


def test_the_api_wants_an_id(api, users):
    assert api(None).get('/api/v1/me').status_code == 401


def test_an_unregistered_id_is_refused_not_created(api, users, django_user_model):
    resp = api('mallory').get('/api/v1/me')
    assert resp.status_code == 401
    assert not django_user_model.objects.filter(username='mallory').exists()


def test_an_inactive_id_is_refused(api, users):
    alice, _ = users
    alice.is_active = False
    alice.save()
    assert api('alice').get('/api/v1/me').status_code == 401


def test_me_lists_my_upload_source(api, users):
    body = api('alice').get('/api/v1/me').json()
    assert body['id'] == 'alice'
    assert [s['kind'] for s in body['sources']] == ['upload']


def test_healthz_needs_no_id(client, users):
    assert client.get('/healthz').status_code == 200


def test_web_sign_in_by_id_opens_a_session(client, users):
    resp = client.post('/sign-in', {'user_id': 'alice'})
    assert resp.status_code == 302
    assert client.get('/api/v1/me').json()['id'] == 'alice'     # the session, no header
    assert 'alice' in client.get('/').content.decode()


def test_web_sign_in_refuses_an_unknown_id(client, users):
    resp = client.post('/sign-in', {'user_id': 'mallory'})
    assert resp.status_code == 401
    assert client.get('/api/v1/me').status_code == 401


def test_sign_in_does_not_redirect_off_site(client, users):
    resp = client.post('/sign-in', {'user_id': 'alice', 'next': 'http://evil.example/'})
    assert resp['Location'] == '/'


def test_adduser_refuses_a_duplicate(users):
    from django.core.management import CommandError, call_command
    with pytest.raises(CommandError):
        call_command('adduser', 'alice')
