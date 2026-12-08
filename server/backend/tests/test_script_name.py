"""PMSERVER_SCRIPT_NAME: the server mounted under a sub-path of a shared nginx block.

Settings are read once per process, so each case runs in a fresh interpreter.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

PROBE = '''
import json, django
from django.conf import settings
# As gunicorn's WSGI handler does: no script prefix at setup time. Read
# STATIC_URL first, as WhiteNoise does when the middleware is built.
django.setup(set_prefix=False)
static = settings.STATIC_URL
# A real request through the WSGI handler gunicorn uses: it sets the script
# prefix per request (the test Client does not). nginx has stripped the prefix.
from django.core.handlers.wsgi import WSGIHandler
from wsgiref.util import setup_testing_defaults
environ = {"PATH_INFO": "/admin/", "HTTP_HOST": "localhost"}
setup_testing_defaults(environ)
headers = {}
WSGIHandler()(environ, lambda status, hs, exc=None: headers.update(hs))
login = headers["Location"]
print(json.dumps({
    "script": settings.FORCE_SCRIPT_NAME,
    "login": login,
    "static": static,
    "cookie_path": settings.SESSION_COOKIE_PATH,
    "csrf_path": settings.CSRF_COOKIE_PATH,
    "names": [settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME],
}))
'''


def probe(script_name: str | None) -> dict:
    # The child needs this process's import path: the URLconf now pulls in the
    # shared papermeister/ core (pytest's `pythonpath` doesn't reach a subprocess).
    env = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'pmserver.settings_test',
           'PYTHONPATH': os.pathsep.join(p for p in sys.path if p)}
    env.pop('PMSERVER_SCRIPT_NAME', None)
    if script_name is not None:
        env['PMSERVER_SCRIPT_NAME'] = script_name
    env.pop('DJANGO_DEBUG', None)
    out = subprocess.run([sys.executable, '-c', PROBE], cwd=BACKEND, env=env,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_at_the_root_urls_and_cookies_are_unprefixed():
    got = probe(None)
    assert got['script'] is None
    assert got['login'].startswith('/admin/login/')
    assert got['static'] == '/static/'
    assert got['cookie_path'] == got['csrf_path'] == '/'


def test_under_a_sub_path_urls_and_cookies_carry_it():
    got = probe('/PaperMeister/')  # a trailing slash is tolerated
    assert got['script'] == '/PaperMeister'
    assert got['login'].startswith('/PaperMeister/admin/login/')
    assert got['static'] == '/PaperMeister/static/'
    assert got['cookie_path'] == got['csrf_path'] == '/PaperMeister/'


def test_cookie_names_differ_from_django_defaults():
    # phyloserver, at / on the same host, uses sessionid / csrftoken.
    assert set(probe(None)['names']).isdisjoint({'sessionid', 'csrftoken'})
