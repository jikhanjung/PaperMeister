"""Send this desktop's processing results to the PaperMeister server (devlog 139).

After the library sync, the server says which stages of which documents it would
take (`results/wanted`: its own result is missing and not being made), and the
desktop sends those it has (OCR JSON, Info, References, figures), one document per
request. The rows are read with `papermeister.desktop_rows`, the reader the server's
library import uses, so both arrive in one shape. The server checks every stage
again when the document arrives and answers 'saved', 'kept' or 'rejected: …'.
"""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field

import requests

from papermeister import desktop_rows
from papermeister.paths import OCR_JSON_DIR

from .server_sync import ServerError

STAGE_NAMES = {'ocr': 'OCR', 'info': 'Info', 'refs': 'References', 'figs': 'Figures'}


@dataclass
class ResultsReport:
    offered: int = 0                                     # documents the server would take something for
    sent: int = 0                                        # of those, documents we had something for
    saved: Counter = field(default_factory=Counter)      # stage → documents the server took it for
    rejected: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    unsupported: bool = False                            # a server before 0.24: no results calls
    error: str = ''                                      # the whole step failed (the library sync did not)


def _ocr_index(folder: str) -> dict[str, list[str]]:
    """hash[:8] → OCR JSON file names (`{pdf name}.{hash[:8]}.json`, text_extract)."""
    out: dict[str, list[str]] = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        parts = name.rsplit('.', 2)
        if len(parts) == 3 and parts[2] == 'json' and len(parts[1]) == 8:
            out.setdefault(parts[1], []).append(name)
    return out


def shared_prefixes(db) -> set[str]:
    """hash[:8] of two or more different PDFs here: their OCR file names can't tell them apart."""
    seen = Counter(h[:8] for (h,) in db.execute("SELECT DISTINCT hash FROM paperfile WHERE hash != ''"))
    return {p for p, n in seen.items() if n > 1}


def ocr_json(db, folder: str, index: dict[str, list[str]], file_hash: str, shared: set[str]) -> dict | None:
    """The OCR JSON of this PDF. Files are named by the hash's first 8 characters only.
    Copies under one prefix are of the same bytes (the PDF under two parents) unless
    another PDF here shares the prefix: then only a file named after this PDF's file
    is taken, and none if there is no such file (an OCR of other bytes must not go up)."""
    names = index.get(file_hash[:8], [])
    if file_hash[:8] in shared:
        pdfs = {os.path.basename(p.replace('\\', '/')) for (p,) in
                db.execute('SELECT path FROM paperfile WHERE hash = ?', (file_hash,))}
        names = [n for n in names if n.rsplit('.', 2)[0] in pdfs]
    if not names:
        return None
    try:
        with open(os.path.join(folder, names[0]), encoding='utf-8') as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def build(db, file_hash: str, stages: list[str], ocr) -> dict:
    """What we have of the stages the server wants for this PDF."""
    out: dict = {}
    if 'ocr' in stages and (raw := ocr(file_hash)) is not None:
        out['ocr'] = raw
    if 'info' in stages and (rows := desktop_rows.info_rows(db, file_hash)):
        out['info'] = rows
    # 'refs:finished': the server has references of its own and takes only a finished parse.
    if ('refs' in stages or 'refs:finished' in stages) and (refs := desktop_rows.refs_of(db, file_hash)) \
            and ('refs' in stages or refs['checked']):
        out['refs'] = refs
    if 'figs' in stages and (figs := desktop_rows.figures_of(db, file_hash)):
        out['figs'] = figs
    return out


def push(server, db, *, ocr_dir: str = OCR_JSON_DIR, progress=None) -> ResultsReport:
    """Offer every PDF we have results for; send what the server wants. `db`: a sqlite3
    connection to the desktop database (this thread's)."""
    tell = progress or (lambda stage, **info: None)
    report = ResultsReport()
    started = time.monotonic()
    hashes = desktop_rows.result_hashes(db)
    tell('results_checking', total=len(hashes))
    try:
        wanted = server.results_wanted(hashes)
    except ServerError as exc:
        if exc.status != 404:
            raise
        report.unsupported = True
        return report
    report.offered = len(wanted)
    index = _ocr_index(ocr_dir) if any('ocr' in s for s in wanted.values()) else {}
    shared = shared_prefixes(db) if index else set()
    for n, (file_hash, stages) in enumerate(sorted(wanted.items()), start=1):
        tell('results', done=n - 1, total=len(wanted))
        body = build(db, file_hash, stages, lambda h: ocr_json(db, ocr_dir, index, h, shared))
        if not body:
            continue
        report.sent += 1
        try:
            answer = server.put_results(file_hash, body)
        except (ServerError, requests.RequestException) as exc:
            report.failed.append(f'{file_hash[:12]}: {exc}')
            continue
        for stage, outcome in answer.items():
            if outcome == 'saved':
                report.saved[stage] += 1
            elif str(outcome).startswith('rejected'):
                report.rejected.append(f'{file_hash[:12]} {STAGE_NAMES.get(stage, stage)}: {outcome}')
    tell('results_done', elapsed=time.monotonic() - started, sent=report.sent)
    return report


def describe(report: ResultsReport) -> str:
    if report.unsupported:
        return 'Results: this server takes none (it is older than 0.24)'
    if report.error:
        return f'Results: failed: {report.error}'
    saved = ', '.join(f'{STAGE_NAMES[s]} {report.saved[s]}' for s in STAGE_NAMES if report.saved[s])
    return (f'Results: the server wanted {report.offered} documents, we had results for {report.sent}'
            + (f'; it took {saved}' if saved else '')
            + (f'; rejected {len(report.rejected)}' if report.rejected else '')
            + (f'; failed {len(report.failed)}' if report.failed else ''))
