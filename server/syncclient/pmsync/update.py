"""PaperMeister Sync's own update, for the installed Windows program.

The server says which version it offers — the newest installer on its download page — and
sends it; the size and sha256 it names must match. Installing is the user's press of a
button. The installer runs silently, replaces the program, and starts it again.

The check proves the file came over whole, not who made it: version, sum and file all come
from the same server over plain http, so this trusts the lab's network as much as
downloading the installer from the web page does (the user's choice, 2026-12-16).
"""
import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .client import Server, ServerError
from .config import data_dir

VERSION = re.compile(r'\d+(?:\.\d+)*')
CHUNK = 1 << 18


@dataclass(frozen=True)
class Offer:
    version: str
    size: int
    sha256: str


def supported() -> bool:
    """The program the installer put here (its uninstaller is beside it) — not the portable
    zip, which has no place to update, nor a checkout."""
    return (sys.platform == 'win32' and bool(getattr(sys, 'frozen', False))
            and (Path(sys.executable).parent / 'unins000.exe').is_file())


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split('.'))


def look(server: Server, now: str = __version__) -> Offer | None:
    """The server's version, if it is newer than this one."""
    try:
        got = server.sync_client()
    except ServerError as exc:
        if exc.status == 404:       # a server before 0.30
            return None
        raise
    version = got.get('version') or ''
    if not VERSION.fullmatch(version) or _number(version) <= _number(now):
        return None
    return Offer(version, int(got['size']), str(got['sha256']).lower())


def fetch(server: Server, offer: Offer, progress=None) -> Path:
    """The installer, downloaded and checked. Raises ValueError when it is not what was offered."""
    folder = data_dir() / 'updates'
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():    # an earlier update's
        old.unlink(missing_ok=True)
    path = folder / f'PaperMeisterSync_v{offer.version}_Setup.exe'
    part, digest, size, said = path.with_suffix('.part'), hashlib.sha256(), 0, -1
    with server.get_installer(offer.version) as resp, open(part, 'wb') as f:
        for chunk in resp.iter_content(CHUNK):
            f.write(chunk)
            digest.update(chunk)
            size += len(chunk)
            if size > offer.size:
                break
            percent = size * 100 // max(1, offer.size)
            if progress is not None and percent != said:
                said = percent
                progress(percent)
    if (size, digest.hexdigest()) != (offer.size, offer.sha256):
        part.unlink(missing_ok=True)
        raise ValueError('the file is not the one the server named')
    os.replace(part, path)
    return path


def install_command(path: Path, *, background: bool) -> list[str]:
    return [str(path), '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS',
            f'/relaunch={"--background" if background else "--updated"}']


def install(path: Path, *, background: bool) -> None:
    """Start the installer; the caller ends the program at once, so its files can be replaced."""
    if sys.platform == 'win32':
        # PyInstaller's program hands its DLL folder down to what it starts; the installer
        # must not load from — and so hold — the files it is about to replace.
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')   # the program it starts is a new one
    subprocess.Popen(install_command(path, background=background), env=env, close_fds=True)  # noqa: S603
