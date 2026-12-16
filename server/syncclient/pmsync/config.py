"""Where PaperMeister Sync keeps its settings and caches (R02 convention).

- preferences.json (server, user ID, sources — Zotero keys in plain text, as on
  the desktop) in the OS config location: <config>/PaleoBytes/PaperMeisterSync/.
- caches (file hashes, Zotero) in ~/PaleoBytes/PaperMeisterSync/ — a different
  app name from the desktop's, so the two never mix.
PMSYNC_CONFIG_DIR / PMSYNC_DATA_DIR name either directory outright (tests).
"""
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import platformdirs

COMPANY, PROGRAM = 'PaleoBytes', 'PaperMeisterSync'
#: The lab's server — the address the window starts with and `login` uses unless told.
DEFAULT_SERVER = 'http://172.16.116.98/PaperMeister'


def config_dir() -> Path:
    return Path(os.environ.get('PMSYNC_CONFIG_DIR')
                or Path(platformdirs.user_config_dir()) / COMPANY / PROGRAM)


def data_dir() -> Path:
    return Path(os.environ.get('PMSYNC_DATA_DIR') or Path.home() / COMPANY / PROGRAM)


@dataclass
class SourceConfig:
    name: str
    kind: str                     # directory | zotero
    path: str = ''                # directory: the folder
    library_id: str = ''          # zotero: user library id
    api_key: str = ''             # zotero
    zotero_dir: str = ''          # zotero: local data folder (storage/), optional
    #: zotero: a folder laid out like Zotero's storage/ (<attachment key>/<file>) —
    #: the desktop app's pdf_cache. Optional. A file found here that Zotero gave an
    #: md5 for is not read up front: the md5 ties it to its document, and it is read
    #: only if the server lacks it (sources.zotero, sync.upload).
    storage_dir: str = ''
    #: zotero: only these collections (keys or names) and everything under them;
    #: empty = the whole library.
    collections: list[str] = field(default_factory=list)
    server_id: int | None = None  # the server's id for this source, once registered


@dataclass
class Preferences:
    server: str = ''
    user_id: str = ''
    sources: list[SourceConfig] = field(default_factory=list)
    language: str = ''            # the window's: ko | en; '' = the OS locale's (pmsync.i18n)
    watch: bool = False           # the window's: look for new PDFs by itself (pmsync.watch)

    def source(self, name: str) -> SourceConfig | None:
        return next((s for s in self.sources if s.name == name), None)


def prefs_path() -> Path:
    return config_dir() / 'preferences.json'


def load() -> Preferences:
    p = prefs_path()
    if not p.exists():
        return Preferences()
    raw = json.loads(p.read_text(encoding='utf-8'))
    fields = SourceConfig.__dataclass_fields__
    return Preferences(server=raw.get('server', ''), user_id=raw.get('user_id', ''), language=raw.get('language', ''),
                       watch=bool(raw.get('watch', False)),
                       sources=[SourceConfig(**{k: v for k, v in s.items() if k in fields})
                                for s in raw.get('sources', [])])


def save(prefs: Preferences) -> None:
    p = prefs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(asdict(prefs), indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, p)
