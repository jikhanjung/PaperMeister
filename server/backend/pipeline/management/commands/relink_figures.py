"""Send figures back to the caption stage (devlog 181) — the server's
`scripts/link_figures.py --relink`: for a reply the checks let through but a person
can see is wrong. The key, caption, entries and attempts go; the row and its box
stay; a row a person claimed (caption locked, confirmed) is refused. Each document
is queued again ahead of the sync queue.

    manage.py relink_figures 126 52935 ...            # dry run
    manage.py relink_figures 126 52935 ... --execute
"""
import json

from django.core.management.base import BaseCommand
from django.db import transaction

from library.models import Figure, FigureEntry
from papermeister.figure_link import SEGS_UNPARSED
from papermeister.figure_store import protection
from pipeline import figs_stage
from pipeline.models import StageRun

#: The caption stage's reasons; they go with its answer.
LINK_REASONS = ('caption_shared', 'plate_no_entries', 'entries_shrank', 'caption_not_printed', SEGS_UNPARSED)


class Command(BaseCommand):
    help = 'Send figures back to the caption stage'

    def add_arguments(self, parser):
        parser.add_argument('ids', nargs='+', type=int)
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, **o):
        rows = list(Figure.objects.filter(pk__in=o['ids']).select_related('document'))
        missing = sorted(set(o['ids']) - {r.pk for r in rows})
        refused = [r for r in rows if protection(r).caption]
        due = [r for r in rows if not protection(r).caption]
        for r in due:
            self.stdout.write(f'relink {r.pk}: doc {r.document_id} p{r.page + 1} {r.name}')
        for r in refused:
            self.stdout.write(f'refused {r.pk}: a person claimed its caption')
        if missing:
            self.stdout.write(f'no such figure: {missing}')
        if not o['execute']:
            self.stdout.write('(dry run: --execute to send them again)')
            return
        with transaction.atomic():
            for r in due:
                FigureEntry.objects.filter(figure=r).delete()
                reasons = json.loads(r.uncertain_reasons_json or '[]')
                Figure.objects.filter(pk=r.pk).update(
                    link_key='', link_result_digest='', link_model='', link_prompt_version='',
                    caption='', caption_source='', caption_page=None, caption_pages_json='[]',
                    linked_at=None, link_attempts=0,
                    uncertain_reasons_json=json.dumps([x for x in reasons if not x.startswith('link_skipped')
                                                       and x not in LINK_REASONS]))
            for doc in {r.document for r in due}:
                figs_stage.enqueue(doc, StageRun.UPLOAD, reopen=True)
        self.stdout.write(f'sent {len(due)} figure(s) of {len({r.document_id for r in due})} document(s) again')
