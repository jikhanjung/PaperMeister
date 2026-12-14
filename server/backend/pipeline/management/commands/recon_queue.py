"""Queue documents for the 3-D models stage (devlog 20261214_P01).

    manage.py recon_queue --server-figures          # what it would queue
    manage.py recon_queue --server-figures --execute
    manage.py recon_queue --docs 123,456 --execute

New documents are queued when their Figures run finishes. This is for the rest:
`--server-figures` takes documents with figures the server found itself (those
i2m's 10-22 batch never saw), `--docs` names documents — a PDF replaced after
10-22, say, whose old models no longer fit.
"""
from django.core.management.base import BaseCommand, CommandError

from library.models import Document, Figure, Stage
from pipeline import recon_stage
from pipeline.models import StageRun


class Command(BaseCommand):
    help = 'Queue documents for i2m 3-D models (dry run unless --execute).'

    def add_arguments(self, parser):
        parser.add_argument('--server-figures', action='store_true',
                            help='documents with figures the server found (not imported)')
        parser.add_argument('--docs', default='', help='document ids, comma-separated')
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, server_figures=False, docs='', execute=False, **opts):
        ids: set[int] = set()
        if server_figures:
            ids |= set(Figure.objects.filter(origin=Figure.SERVER).values_list('document_id', flat=True))
        if docs:
            try:
                ids |= {int(x) for x in docs.split(',') if x.strip()}
            except ValueError:
                raise CommandError('--docs takes document ids, comma-separated') from None
        if not ids:
            raise CommandError('nothing named: --server-figures and/or --docs')
        chosen = list(Document.objects.filter(pk__in=ids, figs_state=Stage.DONE))
        self.stdout.write(f'{len(chosen)} documents with finished figures (of {len(ids)} named)')
        if not execute:
            self.stdout.write('dry run: nothing queued (--execute to queue)')
            return
        for doc in chosen:
            recon_stage.enqueue(doc, StageRun.IMPORT)
        self.stdout.write(f'queued {len(chosen)}')
