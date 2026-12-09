"""Admins manage users: add, switch off, make admin. IDs are the only credential."""
import pytest
from django.contrib.auth import get_user_model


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


def test_an_admin_adds_switches_off_and_promotes(client, admin, users):
    User = get_user_model()
    _alice, bob = users
    client.force_login(admin)
    page = client.get('/users').content.decode()
    assert 'href="/users"' in page and 'bob' in page
    client.post('/users/add', {'user_id': 'carol', 'name': 'Carol Kim'})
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
    client.post(f'/users/{carol.pk}', {'what': 'admin', 'on': '1'})
    carol.refresh_from_db()
    assert carol.is_staff and carol.is_superuser
    client.post(f'/users/{carol.pk}', {'what': 'name', 'name': 'Carol Park'})
    carol.refresh_from_db()
    assert carol.get_full_name() == 'Carol Park'


def test_an_admin_cannot_lock_themselves_out(client, admin):
    client.force_login(admin)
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
