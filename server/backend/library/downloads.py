"""The sync client (PaperMeister Sync, `server/syncclient/pmsync`) to download from the web.

Windows: the installer and portable zip that .github/workflows/pmsync.yml builds
(PyInstaller + Inno Setup), fetched onto the server with server/deploy/fetch_pmsync.sh
into <data>/downloads/ — the page offers the newest there, and none if it is empty.

Any OS with Python: the client is a small package, so the server also zips it on
request — pmsync itself, the three core modules its Zotero source imports
(papermeister/paths.py and zotero_client.py), a requirements.txt, a launcher for
Windows and a short README. The image carries server/syncclient for this
(Dockerfile); a checkout finds it beside backend/. The zip is built once per process —
the files cannot change under a running image.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render
from django.urls import get_script_prefix
from django.views.decorators.http import require_GET

import papermeister

SYNC_DIR = Path(__file__).resolve().parents[2] / 'syncclient'
CORE_DIR = Path(papermeister.__file__).resolve().parent
#: What the Zotero source needs of the desktop core (pmsync/sources/zotero.py).
CORE_FILES = ('__init__.py', 'paths.py', 'zotero_client.py', 'file_utils.py')
#: The Windows builds, as the workflow names them.
WINDOWS_FILES = {'installer': re.compile(r'PaperMeisterSync_v(\d+(?:\.\d+)*)_Setup\.exe'),
                 'portable': re.compile(r'PaperMeisterSync-Windows-Portable-v(\d+(?:\.\d+)*)\.zip')}
#: Zip entries get this time, so the same files make the same zip.
STAMP = (2026, 1, 1, 0, 0, 0)

REQUIREMENTS = """\
# PaperMeister Sync. Python 3.10 or newer.
requests
platformdirs
pyzotero     # only for a Zotero source
PyQt6        # only for the window (python -m pmsync gui)
"""

LAUNCHER = """\
@echo off
rem PaperMeister Sync window. Install once first:  python -m pip install -r requirements.txt
cd /d "%~dp0"
python -m pmsync gui
if errorlevel 1 pause
"""

README = """\
PaperMeister Sync {version}
=====================

Sends your PDF folders and Zotero libraries to the PaperMeister Server.
Only the files the server does not have yet go up.

1. Python 3.10 or newer (https://www.python.org). On Windows tick "Add python.exe to PATH".
2. In this folder, once:
       python -m pip install -r requirements.txt
3. Run the window:
       Windows: double-click pmsync-gui.bat
       others:  python -m pmsync gui
   Server address: {server}
   ID: your PaperMeister ID
4. Add a folder or a Zotero library, then "Sync now".

Command line (same settings as the window):
       python -m pmsync login --server {server} --user <ID>
       python -m pmsync add-folder <folder> --name <name>
       python -m pmsync add-zotero --library <user id> --key <API key> --name Zotero --zotero-dir <Zotero folder>
       python -m pmsync sync --dry-run
       python -m pmsync sync
       python -m pmsync --help

PaperMeister is free software under the GNU GPL v3 or later:
https://github.com/jikhanjung/PaperMeister
"""


def sync_version() -> str:
    """pmsync's __version__, read from the source (importing it is not needed)."""
    for line in (SYNC_DIR / 'pmsync' / '__init__.py').read_text(encoding='utf-8').splitlines():
        if line.startswith('__version__'):
            return line.split('=', 1)[1].strip().strip('\'"')
    return '0'


def available() -> bool:
    return (SYNC_DIR / 'pmsync' / '__init__.py').is_file()


def downloads_dir() -> Path:
    return Path(settings.PMSERVER_DATA_DIR) / 'downloads'


def windows_builds() -> dict:
    """{'installer': (name, version, size), 'portable': …} — the newest of each kind there is."""
    found = {}
    folder = downloads_dir()
    if not folder.is_dir():
        return found
    for path in folder.iterdir():
        for kind, pattern in WINDOWS_FILES.items():
            m = pattern.fullmatch(path.name)
            if m and path.is_file():
                version = tuple(int(x) for x in m.group(1).split('.'))
                if kind not in found or version > found[kind][1]:
                    found[kind] = (path.name, version, path.stat().st_size)
    return {kind: {'name': name, 'version': '.'.join(map(str, v)), 'mb': max(1, round(size / 2**20))}
            for kind, (name, v, size) in found.items()}


@lru_cache(maxsize=8)
def _sha256(path: str, _size: int, _mtime_ns: int) -> str:
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def newest_installer() -> dict | None:
    """What an installed PaperMeister Sync is offered as its update: the newest installer
    in downloads/ — so putting one there (fetch_pmsync.sh) is what releases it to everyone."""
    found = windows_builds().get('installer')
    if found is None:
        return None
    path = downloads_dir() / found['name']
    st = path.stat()
    return {'version': found['version'], 'name': found['name'], 'size': st.st_size,
            'sha256': _sha256(str(path), st.st_size, st.st_mtime_ns)}


def server_url(request) -> str:
    """The address pmsync signs in to: this site's root, sub-path included, no slash."""
    # FORCE_SCRIPT_NAME first: the prefix set for a request is not always there (admin_gate).
    return request.build_absolute_uri((settings.FORCE_SCRIPT_NAME or get_script_prefix()).rstrip('/') + '/').rstrip('/')


def zip_name() -> str:
    return f'PaperMeisterSync-{sync_version()}.zip'


@lru_cache(maxsize=4)
def build_zip(server: str) -> bytes:
    root = zip_name().removesuffix('.zip')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        def put(name: str, data: bytes | str) -> None:
            info = zipfile.ZipInfo(f'{root}/{name}', date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)

        for path in sorted((SYNC_DIR / 'pmsync').rglob('*.py')):
            put(path.relative_to(SYNC_DIR).as_posix(), path.read_bytes())
        for name in CORE_FILES:
            put(f'papermeister/{name}', (CORE_DIR / name).read_bytes())
        put('requirements.txt', REQUIREMENTS)
        put('pmsync-gui.bat', LAUNCHER.replace('\n', '\r\n'))
        put('README.txt', README.format(version=sync_version(), server=server))
    return out.getvalue()


@login_required
@require_GET
def page(request):
    return render(request, 'library/download.html', {
        'section': 'download', 'available': available(), 'version': sync_version() if available() else '',
        'zip_name': zip_name() if available() else '', 'server': server_url(request),
        'windows': windows_builds()})


@login_required
@require_GET
def windows_file(request, name: str):
    """One of the Windows builds; only names the workflow makes, only from downloads/."""
    if not any(p.fullmatch(name) for p in WINDOWS_FILES.values()):
        raise Http404('not a download')
    path = downloads_dir() / name
    if not path.is_file():
        raise Http404('not on this server')
    return FileResponse(path.open('rb'), as_attachment=True, filename=name)


@login_required
@require_GET
def sync_zip(request):
    if not available():
        raise Http404('the sync client is not in this image')
    resp = HttpResponse(build_zip(server_url(request)), content_type='application/zip')
    resp['Content-Disposition'] = f'attachment; filename="{zip_name()}"'
    return resp
