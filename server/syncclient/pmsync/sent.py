"""What each source has sent: item key → {file key: [md5, size, file name]}.

Written at the end of every sync, from what the server took. The watcher (pmsync.watch)
reads it to tell a new PDF from one that was there before, without asking the server or
reading a file. An item whose file failed to go up is left out, so it counts as new and
goes again. No record: this source has not been synced whole from here yet.
"""
import hashlib
import json
import logging
import os
from pathlib import Path

from .config import data_dir

log = logging.getLogger(__name__)


def record_path(server, source_id: int) -> Path:
    ident = f'{getattr(server, "base", "")}|{source_id}'
    return data_dir() / 'sent' / f'{hashlib.sha256(ident.encode()).hexdigest()[:16]}.json'


def load(server, source_id: int | None) -> dict[str, dict[str, list]] | None:
    if not source_id:
        return None
    try:
        return json.loads(record_path(server, source_id).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def remember(server, source_id: int, items: list[dict], *, without: set[str] = frozenset(),
             add: bool = False) -> None:
    """Record these items as sent: instead of what was recorded (a whole sync), or beside it (`add`)."""
    record = (load(server, source_id) or {}) if add else {}
    for it in items:
        if it['key'] not in without and not it.get('trashed'):
            record[it['key']] = {f['key']: [f.get('md5') or '', f.get('size'), f.get('filename') or '']
                                 for f in it['files']}
    path = record_path(server, source_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError as exc:      # the sync itself went through
        log.warning('could not write %s: %s', path, exc)
