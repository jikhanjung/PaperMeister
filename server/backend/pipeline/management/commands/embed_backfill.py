"""Queue documents whose text has no vectors from the current model (devlog 20261225_P01).

Dry run by default: says how many there are, and how embedding stands. `--execute` queues them
(BACKFILL priority unless `--priority`), whether or not the stage is on — the worker embeds
them once PMSERVER_EMBED is. `--collection` (repeatable) puts those collections first.

    manage.py embed_backfill
    manage.py embed_backfill --collection 12 --priority 25 --execute
    manage.py embed_backfill --execute
"""
from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from library import embeddings, vectors
from library.models import Collection, Document, PassageChunk, Stage
from library.search import collection_documents
from pipeline import embed_stage
from pipeline.models import StageRun


class Command(BaseCommand):
    help = 'Queue documents for embedding (dry run unless --execute).'

    def add_arguments(self, parser):
        parser.add_argument('--collection', type=int, action='append', default=[],
                            help='only documents in this collection (and those under it); repeatable')
        parser.add_argument('--priority', type=int, default=StageRun.BACKFILL)
        parser.add_argument('--limit', type=int, default=0)
        parser.add_argument('--execute', action='store_true')

    def handle(self, *args, collection, priority, limit, execute, **options):
        tag = embeddings.model_tag()
        runs = dict(StageRun.objects.filter(stage=StageRun.EMBED).values_list('state').annotate(n=Count('id')))
        self.stdout.write(f'model {tag}; service {"set" if embeddings.configured() else "not set"}; '
                          f'stage {"on" if embed_stage.enabled() else "off"}; '
                          f'vector column {"ready" if vectors.ready() else "missing (manage.py embed_schema)"}')
        self.stdout.write(f'embed runs: {runs or "none"}; chunks {PassageChunk.objects.count()} '
                          f'(this model {PassageChunk.objects.filter(model=tag).count()})')
        sized = list(StageRun.objects.filter(stage=StageRun.EMBED, data__has_key='tokens')
                     .values_list('data', flat=True))
        if sized:
            n, t = sum(d['chunks'] for d in sized), sum(d['tokens'] for d in sized)
            self.stdout.write(f'real tokens a chunk: {t / n:.0f} over {n} chunks (chunks.TARGET is an estimate)')
        docs = Document.objects.filter(ocr_state=Stage.DONE)
        if collection:
            ids = set()
            for c in Collection.objects.filter(pk__in=collection):
                ids |= collection_documents(c)
            docs = docs.filter(pk__in=ids)
        done = StageRun.objects.filter(stage=StageRun.EMBED, state__in=(StageRun.DONE, StageRun.PENDING,
                                                                        StageRun.SUBMITTED)).values('document_id')
        stale = PassageChunk.objects.exclude(model=tag).values('document_id')    # another model made them
        todo = docs.filter(~Q(pk__in=done) | Q(pk__in=stale)).order_by('pk')
        if limit:
            todo = todo[:limit]
        ids = list(todo.values_list('pk', flat=True))
        self.stdout.write(f'{len(ids)} documents to queue at priority {priority}')
        if not execute:
            self.stdout.write('dry run: --execute to queue them')
            return
        for doc in Document.objects.filter(pk__in=ids).iterator():
            embed_stage.enqueue(doc, priority, force=True)
        self.stdout.write(f'queued {len(ids)}')
