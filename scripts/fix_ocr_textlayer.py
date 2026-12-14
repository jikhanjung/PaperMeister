"""Correct OCR words against the PDF's own text layer (`papermeister.textlayer_fix`).

For publisher PDFs whose text layer is the printed text. Treatise Part O was the
first (12-15, PalaeoAngelo report): `6da83e8d…` (server doc 8766) and `75bf277f…`
(doc 10809), two different files of the same volume.

Only words are swapped. Layout HTML, bbox and block order stay as the OCR made them.
With --execute, for each file:
- the old OCR cache is kept as `<name>.pre-textlayer-<ts>` and the new one written,
- the paper's passages are rebuilt from it (search follows by trigger),
- the Zotero sibling JSON is replaced in place (key kept), when the
  `zotero_upload_ocr_json` pref is on and the sibling exists.

A list of every change goes to `<data>/logs/textlayer_<hash8>_<ts>.tsv`.

    python scripts/fix_ocr_textlayer.py --hashes 6da83e8d,75bf277f            # dry run
    python scripts/fix_ocr_textlayer.py --hashes 6da83e8d,75bf277f --execute

The server does the same with `manage.py fix_ocr_textlayer --docs …`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from papermeister import figure_lane, textlayer_fix  # noqa: E402
from papermeister.database import init_db  # noqa: E402
from papermeister.models import PaperFile, Passage, db  # noqa: E402
from papermeister.nettls import install_system_trust  # noqa: E402
from papermeister.ocr_text import pages_from_raw, split_into_passages  # noqa: E402
from papermeister.paths import LOG_DIR, OCR_JSON_DIR  # noqa: E402
from papermeister.text_extract import (  # noqa: E402
    ocr_json_filename,
    push_sibling_json,
    write_ocr_json,
)

install_system_trust()
sys.stdout.reconfigure(encoding='utf-8')


def find_files(prefixes: list[str]) -> list[PaperFile]:
    files = []
    for prefix in prefixes:
        rows = list(PaperFile.select().where(PaperFile.hash.startswith(prefix)
                                             & (PaperFile.status == 'processed')))
        if not rows:
            print(f'{prefix}: no processed PDF with this hash')
        files += rows
    return files


def fix_file(pf: PaperFile, execute: bool, stamp: str) -> None:
    name = ocr_json_filename(pf)
    json_path = os.path.join(OCR_JSON_DIR, name)
    print(f'file {pf.id} (paper {pf.paper_id}, {pf.hash[:12]}): {name}')
    if not os.path.isfile(json_path):
        print('  no OCR cache on this machine')
        return
    others = (PaperFile.select().where((PaperFile.paper == pf.paper_id) & (PaperFile.id != pf.id)
                                       & (PaperFile.status == 'processed')
                                       & PaperFile.path.endswith('.pdf')).count())
    if others:
        # Passages are per paper: rebuilding from this file would drop the other's.
        print(f'  paper {pf.paper_id} has {others} other processed PDF(s) — skipped')
        return
    pdf = figure_lane.fetch_pdf(pf)
    if not pdf or not os.path.isfile(pdf):
        print('  no PDF on this machine')
        return
    with open(json_path, encoding='utf-8') as f:
        raw = json.load(f)
    stats: Counter = Counter()
    fixes = textlayer_fix.plan_raw(raw, textlayer_fix.layer_pages(pdf), stats)
    pages = sorted({f.page for f in fixes})
    os.makedirs(LOG_DIR, exist_ok=True)
    out = os.path.join(LOG_DIR, f'textlayer_{pf.hash[:8]}_{stamp}.tsv')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\t'.join(textlayer_fix.TSV_HEADER) + '\n')
        for row in textlayer_fix.tsv_rows(raw, fixes):
            f.write('\t'.join(map(str, row)) + '\n')
    pairs = Counter((f.old, f.new) for f in fixes)
    print(f'  {len(fixes)} words on {len(pages)} pages {dict(stats)}')
    print('  ' + ', '.join(f'{o}→{n} {k}' for (o, n), k in pairs.most_common(12)))
    print(f'  list: {out}')
    if not execute or not fixes:
        return

    fixed = textlayer_fix.apply_raw(raw, fixes)
    shutil.copy2(json_path, f'{json_path}.pre-textlayer-{stamp}')
    write_ocr_json(json_path, fixed)
    with db.atomic():
        Passage.delete().where(Passage.paper == pf.paper_id).execute()
        n = 0
        for page, text in pages_from_raw(fixed):
            for passage in split_into_passages(text):
                Passage.create(paper=pf.paper_id, page=page, text=passage)
                n += 1
    print(f'  written: {n} passages')
    outcome = push_sibling_json(pf.paper_id, name, json_path)
    print(f'  Zotero sibling JSON: {outcome or "not pushed (pref off or no sibling)"}')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hashes', required=True, help='comma-separated PDF sha256 prefixes')
    ap.add_argument('--execute', action='store_true')
    args = ap.parse_args()
    init_db()
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    for pf in find_files([h.strip().lower() for h in args.hashes.split(',') if h.strip()]):
        fix_file(pf, args.execute, stamp)
    if not args.execute:
        print('dry run (--execute to write)')


if __name__ == '__main__':
    main()
