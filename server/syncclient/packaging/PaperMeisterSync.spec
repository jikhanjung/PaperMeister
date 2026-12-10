# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for PaperMeister Sync (onedir, two programs in one folder).

Build from the repository root, in an environment with requests, platformdirs,
pyzotero and PyQt6 (the root requirements.lock has them all):

    pip install pyinstaller
    pyinstaller server/syncclient/packaging/PaperMeisterSync.spec --noconfirm

Output dist/PaperMeisterSync/:
  PaperMeisterSync(.exe)  the window, no console
  pmsync(.exe)            the command line (pmsync sync, pmsync status, …)
They share _internal/ and the settings (<OS config>/PaleoBytes/PaperMeisterSync).
Smoke test: `PaperMeisterSync --self-test` opens the window and exits 0.
The workflow .github/workflows/pmsync.yml builds it on Windows for a `pmsync-v*` tag.
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, '..', '..', '..'))   # noqa: F821 — set by PyInstaller
SYNC = os.path.join(ROOT, 'server', 'syncclient')
HERE = os.path.join(SYNC, 'packaging')

# Both on the path: pmsync from server/syncclient, the Zotero source's papermeister core from the root.
pathex = [SYNC, ROOT]
# The Zotero source imports the core inside a function, and pmsync.cli imports the window lazily.
hiddenimports = ['papermeister.zotero_client', 'pmsync.window', 'pmsync.sources.directory',
                 'pmsync.sources.zotero']
excludes = ['tkinter', 'PySide6', 'PySide2', 'PyQt5', 'numpy', 'scipy', 'pandas', 'matplotlib',
            'IPython', 'pytest', 'sphinx', 'peewee', 'pypdfium2', 'django',
            'PyQt6.QtWebEngineCore', 'PyQt6.QtWebEngineWidgets', 'PyQt6.QtMultimedia',
            'PyQt6.QtQml', 'PyQt6.QtQuick', 'PyQt6.Qt3DCore', 'PyQt6.QtPdf']


def analysis(script):
    return Analysis([os.path.join(HERE, script)], pathex=pathex, hiddenimports=hiddenimports,  # noqa: F821
                    excludes=excludes, noarchive=False, optimize=0)


gui = analysis('pmsync_gui.py')
cli = analysis('pmsync_cli.py')

gui_exe = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name='PaperMeisterSync',  # noqa: F821
              console=False, upx=False)
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name='pmsync',  # noqa: F821
              console=True, upx=False)

COLLECT(gui_exe, gui.binaries, gui.datas, cli_exe, cli.binaries, cli.datas,  # noqa: F821
        name='PaperMeisterSync', upx=False)
