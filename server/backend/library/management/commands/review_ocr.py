"""Review documents' OCR now, one after another, waiting for each (devlog 20261215_P03).

Without --execute the wrapper judges but nothing is changed here: what it would
correct goes to `review_<doc>_<ts>.tsv` under the data dir. It is a real request all
the same — the final judge is Claude, and the verdicts stay in the wrapper's cache,
so a later --execute asks nothing twice. With --execute the corrections go in as a
backfill's do. Run as the app user (`docker exec -u app …`)."""
import os
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from library import blobs
from library.models import Document, Stage
from papermeister import review_client
from pipeline import ocr_stage, review_stage
from pipeline.models import StageRun

HEADER = ('status', 'old', 'new', 'cand', 'page', 'screen', 'screen_read', 'final', 'final_read', 'reread',
          'needs_opus', 'italic', 'cached', 'context')


class Command(BaseCommand):
    help = 'Review the OCR of documents now (a preview unless --execute).'

    def add_arguments(self, parser):
        parser.add_argument('--docs', required=True, help='comma-separated document ids')
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--priority', default='normal', choices=('high', 'normal', 'backfill'))
        parser.add_argument('--timeout', type=float, default=3600, help='seconds to wait for one document')

    def handle(self, *args, docs='', execute=False, priority='normal', timeout=3600, **opts):
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise CommandError('run as the app user (docker exec -u app …)')
        if not settings.PMSERVER_OCR_WRAPPER_URL:
            raise CommandError('no wrapper (PMSERVER_OCR_WRAPPER_URL)')
        self.client = review_stage.client()
        for doc_id in [int(d) for d in docs.split(',') if d.strip()]:
            doc = Document.objects.filter(pk=doc_id, ocr_state=Stage.DONE).first()
            raw = ocr_stage.load_json(doc) if doc else None
            if raw is None:
                raise CommandError(f'doc {doc_id}: no such document with a finished OCR')
            if raw.get('review'):
                self.stdout.write(f'doc {doc_id}: reviewed already ({raw["review"].get("review_version")})')
                continue
            self.one(doc, raw, execute, priority, timeout)
        if not execute:
            self.stdout.write('preview (--execute to write)')

    def one(self, doc, raw, execute, priority, timeout):
        try:
            job = self.client.submit(str(blobs.blob_path(doc.sha256)), raw, priority=priority,
                                     profile=settings.PMSERVER_REVIEW_PROFILE, apply=execute)
            job_id, until = job['job_id'], time.monotonic() + timeout
            while (job := self.client.poll(job_id))['status'] not in (review_client.DONE, *review_client.ENDED):
                if time.monotonic() > until:
                    raise CommandError(f'doc {doc.pk}: job {job_id} is still {job["status"]}')
                time.sleep(5)
            if job['status'] != review_client.DONE:
                raise CommandError(f'doc {doc.pk}: job {job_id} {job["status"]}: {job.get("error")}')
            version, items = review_client.items_of(job)
        except (review_client.ReviewRejected, review_client.ReviewMismatch) as exc:
            raise CommandError(f'doc {doc.pk}: {exc}') from exc
        now = timezone.now()
        out = settings.PMSERVER_DATA_DIR / f'review_{doc.pk}_{review_stage.stamp(now)}.tsv'
        pages = {p.get('page'): p.get('markdown') or '' for p in raw['pages']}
        with open(out, 'w', encoding='utf-8') as f:
            f.write('\t'.join(HEADER) + '\n')
            for it in sorted(items, key=lambda i: (i['status'], i['page'], i.get('offset') or 0)):
                at = it.get('offset') or 0
                context = pages.get(it['page'], '')[max(0, at - 50):at + len(it['old']) + 50]
                cells = [context if k == 'context' else it['page'] + 1 if k == 'page' else it.get(k) for k in HEADER]
                f.write('\t'.join(' '.join(str('' if c is None else c).split()) for c in cells) + '\n')
        review = job['review']
        self.stdout.write(f'doc {doc.pk} ({doc.sha256[:12]}): {review.get("counts")}, ${review.get("cost_usd") or 0:.3f}, '
                          f'{version}\n  list: {out}')
        for it in items:
            if it['status'] == review_client.APPLIED:
                self.stdout.write(f'  p.{it["page"] + 1} {it["old"]} → {it.get("new")}')
        if not execute:
            return
        current = ocr_stage.load_json(doc)
        if review_client.text_digest(current) != review_client.text_digest(raw):
            raise CommandError(f'doc {doc.pk}: its text changed while it was reviewed; nothing written')
        run = review_stage.enqueue_backfill(doc)
        if review_stage.held(run) or run.state == StageRun.SUBMITTED:
            raise CommandError(f'doc {doc.pk}: the worker is reviewing it; nothing written')
        try:
            n = review_stage.land(run, review_client.corrected(current, job), now)
        except review_client.ReviewMismatch as exc:
            raise CommandError(f'doc {doc.pk}: reply not taken: {exc}') from exc
        self.stdout.write(f'  written: {n} words')
