"""The sync client's download page and zip (library/downloads.py)."""
import io
import subprocess
import sys
import zipfile

from library import downloads


def test_signed_out_is_sent_to_sign_in(client):
    assert client.get('/download').status_code == 302
    assert client.get('/download/sync.zip').status_code == 302


def test_the_page_is_in_the_menu_and_names_this_server(client, users):
    alice, _bob = users
    client.force_login(alice)
    assert 'href="/download"' in client.get('/library').content.decode()
    page = client.get('/download', HTTP_HOST='testserver').content.decode()
    assert f'PaperMeisterSync-{downloads.sync_version()}.zip' in page
    assert 'login --server http://testserver --user alice' in page


def test_the_zip_runs_on_its_own(client, users, tmp_path):
    alice, _bob = users
    client.force_login(alice)
    r = client.get('/download/sync.zip', HTTP_HOST='testserver')
    assert r.status_code == 200 and r['Content-Type'] == 'application/zip'
    assert f'PaperMeisterSync-{downloads.sync_version()}.zip' in r['Content-Disposition']
    with zipfile.ZipFile(io.BytesIO(b''.join(r.streaming_content) if r.streaming else r.content)) as zf:
        names = zf.namelist()
        root = names[0].split('/')[0]
        for need in ('pmsync/__main__.py', 'pmsync/sources/zotero.py', 'papermeister/zotero_client.py',
                     'papermeister/paths.py', 'papermeister/file_utils.py', 'requirements.txt', 'pmsync-gui.bat', 'README.txt'):
            assert f'{root}/{need}' in names
        assert not [n for n in names if '__pycache__' in n or n.endswith('.pyc')]
        assert 'http://testserver' in zf.read(f'{root}/README.txt').decode()
        zf.extractall(tmp_path)
    # Runs from the unzipped folder, not from this checkout; the core is found beside it.
    out = subprocess.run([sys.executable, '-I', '-c',
                          'import runpy, sys; sys.path.insert(0, "."); sys.argv = ["pmsync", "--help"]; '
                          'runpy.run_module("pmsync", run_name="__main__")'],
                         cwd=tmp_path / root, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert 'sync' in out.stdout
    found = subprocess.run([sys.executable, '-I', '-c', 'import sys; sys.path.insert(0, "."); '
                            'import papermeister.paths, pmsync; print(papermeister.paths.__file__)'],
                           cwd=tmp_path / root, capture_output=True, text=True, timeout=60)
    assert found.returncode == 0 and str(tmp_path) in found.stdout, found.stderr


def test_behind_a_sub_path_the_address_keeps_it(client, users, settings):
    settings.FORCE_SCRIPT_NAME = '/PaperMeister'
    alice, _bob = users
    client.force_login(alice)
    page = client.get('/download').content.decode()
    assert 'login --server http://testserver/PaperMeister --user alice' in page


def test_the_newest_windows_builds_on_the_server_are_offered(client, users, settings, tmp_path):
    settings.PMSERVER_DATA_DIR = tmp_path
    alice, _bob = users
    client.force_login(alice)
    assert '/download/windows/' not in client.get('/download').content.decode()
    folder = tmp_path / 'downloads'
    folder.mkdir()
    for name in ('PaperMeisterSync_v0.1.0_Setup.exe', 'PaperMeisterSync_v0.10.0_Setup.exe',
                 'PaperMeisterSync_v0.9.0_Setup.exe', 'PaperMeisterSync-Windows-Portable-v0.10.0.zip', 'notes.txt'):
        (folder / name).write_bytes(b'MZ' + name.encode())
    page = client.get('/download').content.decode()
    assert 'href="/download/windows/PaperMeisterSync_v0.10.0_Setup.exe"' in page
    assert 'v0.9.0' not in page and 'Portable-v0.10.0.zip' in page
    r = client.get('/download/windows/PaperMeisterSync_v0.10.0_Setup.exe')
    assert r.status_code == 200 and b''.join(r.streaming_content) == b'MZPaperMeisterSync_v0.10.0_Setup.exe'
    assert 'attachment' in r['Content-Disposition']
    assert client.get('/download/windows/notes.txt').status_code == 404
    assert client.get('/download/windows/PaperMeisterSync_v9.9.9_Setup.exe').status_code == 404
    client.logout()
    assert client.get('/download/windows/PaperMeisterSync_v0.10.0_Setup.exe').status_code == 302
