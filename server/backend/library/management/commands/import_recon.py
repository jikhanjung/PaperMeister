"""Bring i2m's 3-D models over to the server's cache (devlog 20261214_P01).

    manage.py import_recon                 # what it would do (reads i2m's index only)
    manage.py import_recon --execute       # fetch and cache
    manage.py import_recon --execute --limit 20

Reads `<i2m>/recon/index.jsonl` (one panel = one model per line), finds each
model's figure on the server by (PDF sha256, page, figure box) — the same box, else
the most overlapping on the page — and its panel by label (by box when the label
repeats), then fetches `recon/<key>.json` and caches it (`library.recon`). Run it
again to take up what changed: a model whose i2m version is the same and whose files
are here is not fetched again. Models whose PDF is not on the server are reported.
"""
import json
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from library import recon
from library.models import Document, Figure, ReconModel
from papermeister.figure_store import PAGE

log = logging.getLogger('pmserver.recon')


def load_index(source: str) -> list[dict]:
    if source.startswith(('http://', 'https://')):
        r = requests.get(source, timeout=120)
        r.raise_for_status()
        text = r.text
    else:
        with open(source, encoding='utf-8') as f:
            text = f.read()
    rows, seen = [], set()
    for line in text.splitlines():
        if line.strip():
            row = json.loads(line)
            if row['key'] not in seen:
                seen.add(row['key'])
                rows.append(row)
    return rows


class Command(BaseCommand):
    help = "Cache i2m's 3-D models of figure panels on the server (dry run unless --execute)."

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true', help='fetch and cache (default: only report)')
        parser.add_argument('--index', default='', help='index.jsonl: a URL or a file (default: i2m\'s)')
        parser.add_argument('--limit', type=int, default=0, help='fetch at most this many models')
        parser.add_argument('--workers', type=int, default=4, help='fetches at a time (default 4)')
        parser.add_argument('--report', default='', help='write the models that found no figure here (TSV)')

    def handle(self, *args, execute=False, index='', limit=0, workers=4, report='', **opts):
        base = settings.PMSERVER_I2M_URL
        if not base and not index:
            raise CommandError('no i2m: set PMSERVER_I2M_URL or pass --index')
        rows = load_index(index or f'{base}/recon/index.jsonl')
        self.stdout.write(f'index: {len(rows)} models')

        docs = {d.sha256: d for d in Document.objects.filter(sha256__in={r['file_hash'] for r in rows})}
        figures: dict[int, list[Figure]] = {}
        for f in (Figure.objects.filter(document__in=docs.values()).exclude(assembly=PAGE)
                  .prefetch_related('panels')):
            figures.setdefault(f.document_id, []).append(f)
        existing = {m.key: m for m in ReconModel.objects.filter(key__in=[r['key'] for r in rows])
                    .select_related('document')}

        counts, unmatched, todo, relink = Counter(), [], [], []
        for r in rows:
            doc = docs.get(r['file_hash'])
            if doc is None:
                counts['no document'] += 1
                unmatched.append((r, 'no document'))
                continue
            fig, how = recon.match_figure(figures.get(doc.pk, []), r['page'], r['bbox'])
            if fig is None:
                counts['no figure'] += 1
                unmatched.append((r, 'no figure'))
                continue
            counts[f'figure {how}'] += 1
            if fig.dismissed:
                counts['on a folded figure'] += 1
            panel = recon.match_panel(list(fig.panels.all()), r['label'], r.get('panel_bbox_figure_1000'))
            if panel is None:
                counts['no panel (kept with i2m\'s label)'] += 1
                label, pbox = r['label'], r.get('panel_bbox_figure_1000') or []
            else:
                label, pbox = panel.label, json.loads(panel.bbox_figure_1000)
            target = (doc, fig, label, pbox)
            old = existing.get(r['key'])
            if old is not None and old.version == r.get('version') and recon.has_files(old):
                counts['cached already'] += 1
                if (old.figure_id, old.label, old.panel_bbox) != (fig.pk, label, json.dumps(list(pbox))):
                    relink.append((old, target))
                continue
            todo.append((r, target))
        for name, n in sorted(counts.items()):
            self.stdout.write(f'  {name}: {n}')
        self.stdout.write(f'to fetch: {len(todo)}' + (f' (limit {limit})' if limit else '')
                          + (f'; to relink: {len(relink)}' if relink else ''))
        if report:
            with open(report, 'w', encoding='utf-8') as f:
                f.write('key\tfile_hash\tpage\tbbox\tlabel\twhy\n')
                for r, why in unmatched:
                    f.write(f"{r['key']}\t{r['file_hash']}\t{r['page']}\t{r['bbox']}\t{r['label']}\t{why}\n")
            self.stdout.write(f'report: {report} ({len(unmatched)} rows)')
        if not execute:
            self.stdout.write('dry run: nothing fetched (--execute to fetch)')
            return

        for old, (_doc, fig, label, pbox) in relink:
            old.figure, old.label, old.panel_bbox = fig, label, json.dumps(list(pbox))
            old.save(update_fields=['figure', 'label', 'panel_bbox', 'fetched_at'])
        if limit:
            todo = todo[:limit]
        done = failed = 0
        session = requests.Session()

        def fetch(r: dict, sha256: str) -> dict:
            resp = session.get(f"{base}/recon/{r['key']}.json", timeout=120)
            resp.raise_for_status()
            data = resp.json()
            recon.write_files(r['key'], sha256, data)     # the heavy part, off the main thread
            return data

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {pool.submit(fetch, r, target[0].sha256): (r, target) for r, target in todo
                       if recon.safe_key(r['key'])}
            for fut in as_completed(futures):
                r, (doc, fig, label, pbox) = futures[fut]
                try:
                    data = fut.result()
                    data.setdefault('source', {}).update({k: r.get(k) for k in ('specimen', 'desc', 'version', 'updated')
                                                          if r.get(k) is not None})
                    recon.save_model(doc, fig, r['page'], r['bbox'], label, pbox, data,
                                     key=r['key'], origin=ReconModel.INDEX, written=True)
                    done += 1
                except Exception as exc:  # noqa: BLE001 — one bad model doesn't stop the rest
                    failed += 1
                    self.stderr.write(f"{r['key']}: {exc.__class__.__name__}: {exc}")
                if (done + failed) % 200 == 0:
                    self.stdout.write(f'  … {done + failed}/{len(futures)}')
        self.stdout.write(f'fetched {done}, failed {failed}')
