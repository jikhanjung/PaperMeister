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

It also applies the calls people made on the server (`scripts/figure_decisions/*.json`,
devlog 144): a row they judged a logo folds even when the rule would keep it (big
watermarks, blank pages, screenshots), and a row they judged a real figure is never
folded — and a logo fold of it is undone. Rows are matched by file hash, page and a
box overlapping by IoU >= 0.8, since figure ids differ between the two databases.

`--library` instead renders each file's small unnamed rows and folds those whose
picture is in the logo library (`papermeister/logo_library.json`, devlog 145) — the
check assembly now makes on new rows, over rows stored before it. Only files whose
PDF is on this machine are checked; rows people judged real figures are kept.

    python scripts/dismiss_emblem_figures.py --library [--execute]
"""
from __future__ import annotations

import argparse
import datetime
import glob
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
DECISIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'figure_decisions')
MATCH_IOU = 0.8


def load_decisions(folder: str = DECISIONS_DIR) -> dict[tuple[str, int], list[tuple[list, str]]]:
    """(file hash, page) -> [(box, 'logo'|'figure')] from every decisions file."""
    out: dict[tuple[str, int], list[tuple[list, str]]] = {}
    for path in sorted(glob.glob(os.path.join(folder, '*.json'))):
        with open(path, encoding='utf-8') as f:
            for d in json.load(f)['decisions']:
                out.setdefault((d['sha256'], d['page']), []).append((d['bbox'], d['decision']))
    return out


def _iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def decision(row, decisions) -> str | None:
    """What a person decided about this row, if anything."""
    box = json.loads(row.bbox_page_1000)
    best = max(((_iou(box, b), d) for b, d in decisions.get((row.file_hash, row.page), [])), default=(0.0, None))
    return best[1] if best[0] >= MATCH_IOU else None


def candidates(decisions=None):
    rows = (Figure.select().where((Figure.dismissed == False) & (Figure.name == ''))  # noqa: E712
            .order_by(Figure.file_hash, Figure.page))
    decisions = decisions if decisions is not None else load_decisions()
    pages: dict[str, list[str]] = {}
    for row in rows:
        if protection(row).assembly:
            continue
        said = decision(row, decisions)
        if said == LOGO:
            yield row
            continue
        if said == 'figure':
            continue
        if row.file_hash not in pages:
            pages = {row.file_hash: load_ocr_pages(row.file_hash)}     # one file's pages at a time
        text = pages[row.file_hash]
        if row.page >= len(text):
            continue
        if figures.emblem_figure(text[row.page], tuple(json.loads(row.bbox_page_1000))):
            yield row


def revivals(decisions=None) -> list:
    """Rows folded as 'logo' that a person judged a real figure."""
    decisions = decisions if decisions is not None else load_decisions()
    rows = Figure.select().where((Figure.dismissed == True) & (Figure.dismissed_by == LOGO))  # noqa: E712
    return [r for r in rows if decision(r, decisions) == 'figure']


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


def library_matches(decisions: list[dict]) -> list:
    """(row, Match) for shown rows whose picture is in the logo library."""
    from papermeister import logos, pdfdoc
    from papermeister.figure_lane import local_pdf
    from papermeister.models import PaperFile
    by_file: dict[int, list] = {}
    for row in Figure.select().where((Figure.dismissed == False) & (Figure.name == '')):  # noqa: E712
        by_file.setdefault(row.paper_file_id, []).append(row)
    found, skipped = [], 0
    for n, (pf_id, rows) in enumerate(sorted(by_file.items()), 1):
        path = local_pdf(PaperFile.get_by_id(pf_id))
        if not path:
            skipped += 1
            continue

        def render(page_no, path=path):
            try:
                return pdfdoc.render_page(path, page_no, dpi=logos.RENDER_DPI)
            except Exception:                               # noqa: BLE001 — a page that will not render
                return None
        found += [(r, m) for r, m in logos.find_logos(rows, render) if decision(r, decisions) != 'figure']
        if n % 500 == 0:
            print(f'  {n}/{len(by_file)} files, {len(found)} logos', flush=True)
    if skipped:
        print(f'{skipped} files skipped: no PDF on this machine')
    return found


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--execute', action='store_true')
    ap.add_argument('--undo', metavar='IDS_FILE', help='unfold the rows listed (one id a line)')
    ap.add_argument('--library', action='store_true', help='fold rows whose picture is in the logo library')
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

    decisions = load_decisions()
    if args.library:
        matched = library_matches(decisions)
        labels: dict[str, int] = {}
        for _, m in matched:
            labels[m.label] = labels.get(m.label, 0) + 1
        print(f'logo library matches: {len(matched)} in {len({r.paper_id for r, _ in matched})} papers')
        for label, k in sorted(labels.items(), key=lambda kv: -kv[1])[:15]:
            print(f'  {k:5d}  {label}')
        if not args.execute:
            print('dry run (--execute to fold them)')
        elif matched:
            out = fold([r for r, _ in matched], DATA_DIR)
            print(f'folded {len(matched)}; ids in {out} (undo: --undo {out} --execute)')
        return

    found = list(candidates(decisions))
    back = revivals(decisions)
    papers = len({r.paper_id for r in found})
    print(f'logo, seal, stamp or icon rows: {len(found)} in {papers} papers')
    for r in found[:20]:
        print(f'  figure {r.id}  paper {r.paper_id}  p.{r.page + 1}  {r.bbox_page_1000}')
    print(f'logo folds a person judged a real figure: {len(back)}')
    if not args.execute:
        print('dry run (--execute to fold them and unfold those)')
        return
    if found:
        out = fold(found, DATA_DIR)
        print(f'folded {len(found)}; ids in {out} (undo: --undo {out} --execute)')
    if back:
        n = (Figure.update(dismissed=False, dismissed_by='')
             .where(Figure.id.in_([r.id for r in back])).execute())
        print(f'unfolded {n} real figures')


if __name__ == '__main__':
    main()
