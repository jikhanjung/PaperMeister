"""Queue documents that have their text but not its OCR review (devlog 20261215_P03).
Dry run by default. The worker does the rest, at the pace the wrapper sets for
`backfill`; nothing is sent while PMSERVER_REVIEW is off."""
from django.core.management.base import BaseCommand, CommandError

from library.models import Document, Stage
from pipeline import review_stage
from pipeline.models import StageRun


class Command(BaseCommand):
    help = 'Queue unreviewed documents for the OCR review.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, required=True, help='how many documents to queue')
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, limit=0, execute=False, **opts):
        if execute and not review_stage.configured():
            raise CommandError('the review is off (PMSERVER_REVIEW, PMSERVER_OCR_WRAPPER_URL)')
        have = StageRun.objects.filter(stage=StageRun.REVIEW).values('document_id')
        docs = Document.objects.filter(ocr_state=Stage.DONE).exclude(pk__in=have).order_by('pk')
        total = docs.count()
        chosen = list(docs[:max(0, limit)])
        if execute:
            for doc in chosen:
                review_stage.enqueue_backfill(doc)
        self.stdout.write(f'{total} documents without a review; {"queued" if execute else "would queue"} {len(chosen)}'
                          + ('' if execute else ' (--execute to write)'))
