"""Fold shown figures whose picture is in the logo library (`papermeister.logos`,
devlog 145) — the check the Figures stage now makes on every new row, run over the
figures that were stored before it. Small, unnamed rows nobody has touched are
rendered and matched; a match is folded with dismissed_by='logo' and its id
written under the data dir (with what it matched), for undoing. Dry run by default.

Reads the database in one pass first and writes only at the end, in short batches
that wait out a locked database — a long write blocks the online backup (devlog 143)."""
import time
from collections import Counter
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import OperationalError

from library import blobs
from library.models import Figure
from papermeister import logos, pdfdoc


class Command(BaseCommand):
    help = 'Fold figures that match the logo library.'

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--limit', type=int, default=0, help='check at most this many documents')
        parser.add_argument('--docs', default='', help='comma-separated document ids')

    def handle(self, *args, execute=False, limit=0, docs='', **opts):
        rows = Figure.objects.filter(dismissed=False, name='').select_related('document').order_by('document_id', 'page')
        if docs:
            rows = rows.filter(document_id__in=[int(d) for d in docs.split(',')])
        by_doc: dict[int, list[Figure]] = {}
        for row in rows:
            by_doc.setdefault(row.document_id, []).append(row)
        doc_ids = sorted(by_doc)[:limit] if limit else sorted(by_doc)
        found: list[tuple[Figure, logos.Match]] = []
        started = time.monotonic()
        for n, doc_id in enumerate(doc_ids, 1):
            doc_rows = by_doc[doc_id]
            path = str(blobs.blob_path(doc_rows[0].document.sha256))

            def render(page_no, path=path):
                try:
                    return pdfdoc.render_page(path, page_no, dpi=logos.RENDER_DPI)
                except Exception:                           # noqa: BLE001 — a page that will not render
                    return None
            found += logos.find_logos(doc_rows, render)
            if n % 500 == 0:
                self.stdout.write(f'  {n}/{len(doc_ids)} documents, {len(found)} logos '
                                  f'({time.monotonic() - started:.0f} s)')
        labels = Counter(m.label for _, m in found)
        self.stdout.write(f'logo library matches: {len(found)} in {len({r.document_id for r, _ in found})} documents')
        for label, k in labels.most_common(15):
            self.stdout.write(f'  {k:5d}  {label}')
        if not execute:
            self.stdout.write('dry run (--execute to fold them)')
            return
        out = settings.PMSERVER_DATA_DIR / f'logo_library_folded_{datetime.now():%Y%m%d_%H%M%S}.tsv'
        out.write_text(''.join(f'{r.pk}\t{m.distance}\t{m.label}\n' for r, m in found), encoding='utf-8')
        ids = [r.pk for r, _ in found]
        folded = 0
        for i in range(0, len(ids), 200):
            for attempt in range(5):
                try:
                    folded += Figure.objects.filter(pk__in=ids[i:i + 200], dismissed=False).update(
                        dismissed=True, dismissed_by=logos.LOGO)
                    break
                except OperationalError:
                    if attempt == 4:
                        raise
                    time.sleep(2)
        self.stdout.write(f'folded {folded}; ids in {out}')
