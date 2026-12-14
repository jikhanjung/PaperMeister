"""Fold figure rows that are a logo, seal, stamp, icon or ornament (devlog R07).

Assembly no longer makes them (`figures.is_emblem`), but rows assembled before the
rule are still there: a publisher's tree, a university seal on a title page, a
library stamp, a repository banner — ~4,500 on the server. This folds them with
`dismissed_by='logo'` (re-assembly revives only its own folds, so they stay
folded) and writes the ids it folded, for undoing:

    python scripts/dismiss_emblem_figures.py                     # what would fold
    python scripts/dismiss_emblem_figures.py --execute
    python scripts/dismiss_emblem_figures.py --undo <ids file> --execute

A row a person has touched, a named row, or one bigger than the rule's limit is left.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from papermeister import figures  # noqa: E402
from papermeister.biblio import load_ocr_pages  # noqa: E402
from papermeister.database import init_db  # noqa: E402
from papermeister.figure_store import protection  # noqa: E402
from papermeister.models import Figure, db  # noqa: E402
from papermeister.paths import DATA_DIR  # noqa: E402

LOGO = 'logo'


def candidates():
    rows = (Figure.select().where((Figure.dismissed == False) & (Figure.name == ''))  # noqa: E712
            .order_by(Figure.file_hash, Figure.page))
    pages: dict[str, list[str]] = {}
    for row in rows:
        if protection(row).assembly:
            continue
        if row.file_hash not in pages:
            pages = {row.file_hash: load_ocr_pages(row.file_hash)}     # one file's pages at a time
        text = pages[row.file_hash]
        if row.page >= len(text):
            continue
        if figures.emblem_figure(text[row.page], tuple(json.loads(row.bbox_page_1000))):
            yield row


def fold(rows: list, data_dir: str) -> str:
    """Fold the rows as 'logo'; the ids go to a file first, for --undo."""
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    out = os.path.join(data_dir, f'logo_folded_{stamp}.txt')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(''.join(f'{r.id}\n' for r in rows))
    with db.atomic():
        for start in range(0, len(rows), 500):
            ids = [r.id for r in rows[start:start + 500]]
            Figure.update(dismissed=True, dismissed_by=LOGO).where(Figure.id.in_(ids)).execute()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--execute', action='store_true')
    ap.add_argument('--undo', metavar='IDS_FILE', help='unfold the rows listed (one id a line)')
    args = ap.parse_args()
    init_db()

    if args.undo:
        ids = [int(x) for x in open(args.undo, encoding='utf-8').read().split()]
        q = Figure.select().where(Figure.id.in_(ids) & (Figure.dismissed == True) & (Figure.dismissed_by == LOGO))  # noqa: E712
        if not args.execute:
            print(f'would unfold {q.count()} of {len(ids)} (--execute to unfold)')
            return
        n = (Figure.update(dismissed=False, dismissed_by='')
             .where(Figure.id.in_(ids) & (Figure.dismissed == True) & (Figure.dismissed_by == LOGO)).execute())  # noqa: E712
        print(f'unfolded {n}')
        return

    found = list(candidates())
    papers = len({r.paper_id for r in found})
    print(f'logo, seal, stamp or icon rows: {len(found)} in {papers} papers')
    for r in found[:20]:
        print(f'  figure {r.id}  paper {r.paper_id}  p.{r.page + 1}  {r.bbox_page_1000}')
    if not args.execute:
        print('dry run (--execute to fold them)')
        return
    out = fold(found, DATA_DIR)
    print(f'folded {len(found)}; ids in {out} (undo: --undo {out} --execute)')


if __name__ == '__main__':
    main()
