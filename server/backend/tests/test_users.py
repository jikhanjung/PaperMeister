"""Admins manage users: add, switch off, make admin. IDs are the only credential."""
import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from .conftest import unlock_admin


@pytest.fixture
def admin(users):
    alice, _bob = users
    alice.is_staff = alice.is_superuser = True
    alice.save()
    return alice


def test_only_admins_see_users(client, users):
    _alice, bob = users
    client.force_login(bob)
    assert client.get('/users').status_code == 302
    assert 'href="/users"' not in client.get('/library').content.decode()


def test_an_admin_adds_switches_off_and_renames(client, admin, users):
    User = get_user_model()
    _alice, bob = users
    client.force_login(admin)
    unlock_admin(client)
    page = client.get('/users').content.decode()
    assert 'href="/users"' in page and 'bob' in page
    client.post('/users/add', {'user_id': 'carol', 'name': 'Carol Kim', 'admin': '1'})
    carol = User.objects.get(username='carol')
    assert carol.get_full_name() == 'Carol Kim' and not carol.is_staff and not carol.has_usable_password()
    assert carol.sources.filter(kind='upload').exists()
    r = client.post('/users/add', {'user_id': 'CAROL'}, follow=True)
    assert '이미 등록' in r.content.decode() and User.objects.filter(username__iexact='carol').count() == 1
    client.post('/users/add', {'user_id': 'two words'})
    assert not User.objects.filter(username='two words').exists()

    client.post(f'/users/{bob.pk}', {'what': 'active', 'on': '0'})
    bob.refresh_from_db()
    assert not bob.is_active
    assert client.post('/sign-in', {'user_id': 'bob'}).status_code == 401
    client.post(f'/users/{carol.pk}', {'what': 'admin', 'on': '1'})      # admins are made on the server only
    carol.refresh_from_db()
    assert not carol.is_staff and not carol.is_superuser
    client.post(f'/users/{carol.pk}', {'what': 'name', 'name': 'Carol Park'})
    carol.refresh_from_db()
    assert carol.get_full_name() == 'Carol Park'


def test_an_admin_cannot_lock_themselves_out(client, admin):
    client.force_login(admin)
    unlock_admin(client)
    client.post(f'/users/{admin.pk}', {'what': 'active', 'on': '0'})
    client.post(f'/users/{admin.pk}', {'what': 'admin', 'on': '0'})
    admin.refresh_from_db()
    assert admin.is_active and admin.is_staff


def test_a_switched_off_user_is_signed_out_and_refused_by_the_api(client, users, api):
    _alice, bob = users
    client.force_login(bob)
    assert client.get('/library').status_code == 200
    get_user_model().objects.filter(pk=bob.pk).update(is_active=False)
    assert client.get('/library').status_code == 302
    assert api('bob').get('/api/v1/me').status_code in (401, 403)


def test_admin_pages_want_the_password(client, admin, settings):
    cache.clear()
    client.force_login(admin)
    for path in ('/users', '/status', '/admin/'):
        r = client.get(path)
        assert r.status_code == 302 and r['Location'] == f'/admin-unlock?next={path}', path
    assert client.get('/library').status_code == 200                    # the rest needs no password
    admin.set_password('s3cret-pw')
    admin.save()
    client.force_login(admin)
    assert client.post('/admin-unlock', {'password': 'nope', 'next': '/users'}).status_code == 401
    r = client.post('/admin-unlock', {'password': 's3cret-pw', 'next': '/users'})
    assert r.status_code == 302 and r['Location'] == '/users'
    assert client.get('/users').status_code == 200 and client.get('/admin/').status_code == 200
    # Only to an admin page: an outside or ordinary next goes to the status page instead.
    client.post('/admin-lock')
    assert client.get('/users').status_code == 302
    r = client.post('/admin-unlock', {'password': 's3cret-pw', 'next': 'https://evil.example/'})
    assert r['Location'] == '/status'


def test_wrong_passwords_lock_the_gate(client, admin):
    cache.clear()
    admin.set_password('s3cret-pw')
    admin.save()
    client.force_login(admin)
    for _ in range(5):
        client.post('/admin-unlock', {'password': 'nope'})
    assert client.post('/admin-unlock', {'password': 's3cret-pw'}).status_code == 429
    cache.clear()


def test_an_admin_without_a_password_is_told_how(client, admin):
    cache.clear()
    client.force_login(admin)
    r = client.get('/admin-unlock?next=/users')
    assert r.status_code == 403 and 'changepassword alice' in r.content.decode()


def test_ordinary_users_are_sent_away_not_asked(client, users):
    _alice, bob = users
    client.force_login(bob)
    assert client.get('/admin-unlock').status_code == 302
    assert '/admin-unlock' not in client.get('/users')['Location']


def test_behind_a_sub_path_the_password_leads_back_to_the_page(client, admin, settings):
    cache.clear()
    settings.FORCE_SCRIPT_NAME = '/PaperMeister'
    admin.set_password('s3cret-pw')
    admin.save()
    client.force_login(admin)
    r = client.get('/users')
    assert r['Location'].endswith('admin-unlock?next=/PaperMeister/users')
    r = client.post('/admin-unlock', {'password': 's3cret-pw', 'next': '/PaperMeister/users'})
    assert r['Location'] == '/PaperMeister/users'
