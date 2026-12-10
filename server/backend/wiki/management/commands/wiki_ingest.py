"""Ingest papers into the library wiki, one at a time (devlog 20261210_P02).

    manage.py wiki_ingest --docs 1713,8019        these documents
    manage.py wiki_ingest --collection 552        the documents of a collection (and under it)
    manage.py wiki_ingest --pending               whatever is pending (failed ones: --retry)
    manage.py wiki_ingest --adopt                 record the paper pages already in the wiki as done
                                                  (a wiki made elsewhere and copied in)

Documents already done are left alone unless --again. Not yet a pipeline stage: the
pilot runs this by hand (`docker exec … python manage.py wiki_ingest …`).
"""
import time

from django.core.management.base import BaseCommand, CommandError

from library.models import Collection, Document
from library.search import collection_documents
from wiki.ingest import ingest
from wiki.models import WikiIngest


class Command(BaseCommand):
    help = 'Ingest papers into the library wiki.'

    def add_arguments(self, parser):
        parser.add_argument('--docs', default='', help='Document ids, comma-separated.')
        parser.add_argument('--collection', type=int, help='A collection id (with those under it).')
        parser.add_argument('--pending', action='store_true', help='Documents waiting (WikiIngest pending).')
        parser.add_argument('--retry', action='store_true', help='Also documents that failed before.')
        parser.add_argument('--again', action='store_true', help='Also documents already done.')
        parser.add_argument('--limit', type=int, default=0)
        parser.add_argument('--adopt', action='store_true', help='Mark the paper pages in the wiki as done.')

    def handle(self, *args, docs='', collection=None, pending=False, retry=False, again=False, limit=0,
               adopt=False, **options):
        if adopt:
            return self.adopt()
        ids: list[int] = [int(x) for x in docs.split(',') if x.strip().isdigit()]
        if collection:
            c = Collection.objects.filter(pk=collection).select_related('source').first()
            if c is None:
                raise CommandError(f'no collection {collection}')
            ids += sorted(collection_documents(c))
        if pending:
            ids += list(WikiIngest.objects.filter(state=WikiIngest.PENDING).values_list('document_id', flat=True))
        skip = {WikiIngest.DONE, WikiIngest.SKIPPED} if not again else set()
        if not retry and not again:
            skip.add(WikiIngest.FAILED)
        state = dict(WikiIngest.objects.filter(document_id__in=ids).values_list('document_id', 'state'))
        todo = [i for i in dict.fromkeys(ids) if state.get(i) not in skip]
        if limit:
            todo = todo[:limit]
        self.stdout.write(f'{len(todo)} to ingest')
        t0 = time.monotonic()
        for n, pk in enumerate(todo, 1):
            doc = Document.objects.filter(pk=pk).first()
            if doc is None:
                continue
            rec = ingest(doc)
            self.stdout.write(f'[{n}/{len(todo)}] doc {pk} {rec.state} {rec.page or ""} '
                              f'{len(rec.touched)} pages {rec.llm_calls} calls {rec.seconds or 0:.0f}s'
                              + (f' — {rec.error[:200]}' if rec.error else ''))
            self.stdout.flush()
        self.stdout.write(f'done in {time.monotonic() - t0:.0f}s')

    def adopt(self):
        from wiki import store
        n = 0
        for page in store.pages('paper'):
            meta, _body = store.front_matter(store.read(page))
            doc = Document.objects.filter(sha256=meta.get('sha256', '')).first()
            if doc is None:
                self.stdout.write(f'{page}: no document {meta.get("sha256", "")[:12]}')
                continue
            WikiIngest.objects.update_or_create(document=doc, defaults={'state': WikiIngest.DONE, 'page': page,
                                                                         'error': ''})
            n += 1
        self.stdout.write(f'adopted {n} paper pages')
