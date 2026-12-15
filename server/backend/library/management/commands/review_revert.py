"""Undo documents' OCR review, from the record in the OCR JSON (devlog 20261215_P03):
the text, the captions, and the references parsed again. Dry run by default. A text
that changed since its review is refused; then `<sha>.json.pre-review-*` has the old one.
Run as the app user (`docker exec -u app …`)."""
import os

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from library.models import Document
from papermeister import review_client
from pipeline import ocr_stage, review_stage


class Command(BaseCommand):
    help = 'Undo the OCR review of documents.'

    def add_arguments(self, parser):
        parser.add_argument('--docs', required=True, help='comma-separated document ids')
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, docs='', execute=False, **opts):
        if execute and hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise CommandError('run as the app user (docker exec -u app …)')
        for doc_id in [int(d) for d in docs.split(',') if d.strip()]:
            doc = Document.objects.filter(pk=doc_id).first()
            raw = ocr_stage.load_json(doc) if doc else None
            if not raw or not raw.get('review'):
                raise CommandError(f'doc {doc_id}: no reviewed text')
            try:
                review_client.reverted(raw)
                n = (review_stage.revert(doc, timezone.now()) if execute else
                     sum(it['status'] == review_client.APPLIED for it in raw['review']['items']))
            except review_client.ReviewMismatch as exc:
                raise CommandError(f'doc {doc_id}: {exc}') from exc
            self.stdout.write(f'doc {doc_id}: {n} words {"put back" if execute else "to put back"}')
        if not execute:
            self.stdout.write('dry run (--execute to write)')
