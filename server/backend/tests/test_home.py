import pytest

from pmserver.version import __version__

pytestmark = pytest.mark.django_db


def test_the_front_page_shows_health_without_sign_in(client):
    resp = client.get('/')
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'PaperMeister Server' in html
    assert __version__ in html
    assert 'degraded' in html      # no worker in tests
    assert 'href="/healthz"' in html
