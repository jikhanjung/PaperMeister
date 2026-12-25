"""Make the vector column (and the HNSW index) for embeddings (devlog 20261225_P01).

PostgreSQL only — SQLite has its column from migration 0018. Needs pgvector in the database
image (pgvector/pgvector:pg18). Safe to run again: it makes only what is missing.

    manage.py embed_schema            # extension + column
    manage.py embed_schema --index    # and the HNSW index (cheaper after the backfill)
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = 'Make the pgvector column (and with --index the HNSW index) for embeddings.'

    def add_arguments(self, parser):
        parser.add_argument('--index', action='store_true', help='also build the HNSW index')

    def handle(self, *args, index=False, **options):
        if connection.vendor != 'postgresql':
            self.stdout.write('SQLite: the column comes with migration 0018; nothing to do')
            return
        from library.vectors import postgres
        if not postgres.available():
            raise CommandError('pgvector is not installed in this database image (use pgvector/pgvector:pg18)')
        made = postgres.ensure_schema(index=index)
        self.stdout.write('made: ' + ', '.join(made) if made else 'nothing to make')
