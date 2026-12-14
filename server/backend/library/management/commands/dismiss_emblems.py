"""Fold shown figures that are a logo, seal, stamp, icon or ornament by today's
assembly rule (`papermeister.figures.emblem_figure`, devlog R07) — the same rule
as the desktop's `scripts/dismiss_emblem_figures.py`. Rows a person has touched,
named rows and big boxes are left. Folds with dismissed_by='logo' and writes the
ids it folded under the data dir. Dry run by default."""
import json
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from library.models import Figure
from library.text_view import page_texts
from papermeister import figures
from papermeister.figure_store import protection
from pipeline.ocr_stage import load_json

LOGO = 'logo'


class Command(BaseCommand):
    help = 'Fold figures that are logos, seals, stamps or icons.'

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, execute=False, **opts):
        found: list[Figure] = []
        rows = (Figure.objects.filter(dismissed=False, name='').exclude(assembly='page')
                .select_related('document').order_by('document_id', 'page'))
        doc_id, pages = None, []
        for row in rows.iterator():
            if protection(row).assembly:
                continue
            if row.document_id != doc_id:
                doc_id = row.document_id
                raw = load_json(row.document)
                pages = page_texts(raw) if raw else []
            if row.page < len(pages) and figures.emblem_figure(pages[row.page], tuple(json.loads(row.bbox_page_1000))):
                found.append(row)
        docs = len({r.document_id for r in found})
        self.stdout.write(f'logo, seal, stamp or icon figures: {len(found)} in {docs} documents')
        for r in found[:15]:
            self.stdout.write(f'  figure {r.pk}  doc {r.document_id}  p.{r.page + 1}  {r.bbox_page_1000}')
        if not execute:
            self.stdout.write('dry run (--execute to fold them)')
            return
        out = settings.PMSERVER_DATA_DIR / f'logo_folded_{datetime.now():%Y%m%d_%H%M%S}.txt'
        out.write_text(''.join(f'{r.pk}\n' for r in found), encoding='utf-8')
        ids = [r.pk for r in found]
        n = sum(Figure.objects.filter(pk__in=ids[i:i + 500], dismissed=False).update(dismissed=True, dismissed_by=LOGO)
                for i in range(0, len(ids), 500))
        self.stdout.write(f'folded {n}; ids in {out}')
