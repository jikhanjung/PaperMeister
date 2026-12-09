import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command


def make_pdf(pages: int = 1, tag: str = '') -> bytes:
    """A minimal valid PDF with `pages` blank pages; `tag` changes the bytes (and hash)."""
    objs = ['<< /Type /Catalog /Pages 2 0 R >>',
            '<< /Type /Pages /Kids [' + ' '.join(f'{3 + i} 0 R' for i in range(pages)) + f'] /Count {pages} >>']
    objs += ['<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>'] * pages
    out = b'%PDF-1.4\n%' + tag.encode() + b'\n'
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f'{n} 0 obj\n{body}\nendobj\n'.encode()
    xref = len(out)
    out += f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    out += f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def data_dir(settings, tmp_path):
    settings.PMSERVER_DATA_DIR = tmp_path / 'data'
    return settings.PMSERVER_DATA_DIR


@pytest.fixture
def users(db):
    call_command('adduser', 'alice', verbosity=0)
    call_command('adduser', 'bob', verbosity=0)
    User = get_user_model()
    alice, bob = User.objects.get(username='alice'), User.objects.get(username='bob')
    # One lab: they see each other's documents (library.queries), as everyone did before groups.
    from django.contrib.auth.models import Group
    lab = Group.objects.create(name='lab')
    alice.groups.add(lab)
    bob.groups.add(lab)
    return alice, bob


@pytest.fixture
def api(client):
    """client.get/put/post as a user: api('alice').get(...)."""
    class As:
        def __init__(self, user_id):
            self.headers = {'X-PM-User': user_id} if user_id else {}

        def get(self, path, data=None, **kw):
            return client.get(path, data, headers=self.headers, **kw)

        def post(self, path, data=None, **kw):
            return client.post(path, data, headers=self.headers, **kw)

        def put(self, path, body: bytes, **kw):
            return client.put(path, body, content_type='application/pdf', headers=self.headers, **kw)

    return As


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Search keeps ranked lists in the cache; a test must not see another's."""
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


def unlock_admin(client):
    """Past the admin pages' password (pmserver.admin_gate), as if it had been typed."""
    import time

    from pmserver import admin_gate
    session = client.session
    session[admin_gate.SESSION_KEY] = time.time() + 600
    session.save()
