"""Move a SQLite copy of this server into PostgreSQL (library/sqliteimport.py).

    python manage.py import_sqlite FILE               # into the configured database, if it is empty
    python manage.py import_sqlite FILE --into NAME   # into a new one, to look at

The file is only read. Every row is read back from PostgreSQL and compared; a database that
does not pass is dropped, and the configured one stays as it was.
"""
from pathlib import Path

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = 'Copy a SQLite database of this server into PostgreSQL, and check every row.'
    requires_system_checks = ()

    def add_arguments(self, parser):
        parser.add_argument('file', type=Path)
        parser.add_argument('--into', metavar='NAME', help='a new database to make and keep')

    def handle(self, *args, file, into, **opts):
        if connection.vendor != 'postgresql':
            raise CommandError('set PMSERVER_PG_HOST: the server is on SQLite')
        from library import pgbackup, sqliteimport
        connection.close()
        try:
            r = sqliteimport.run(file, into, lambda m: self.stdout.write(m, ending='\n') or self.stdout.flush())
        except (pgbackup.Failed, psycopg.Error, OSError) as exc:
            raise CommandError(f'import FAILED, nothing changed: {exc}') from exc
        for table, n in r['nuls'].items():
            self.stdout.write(f'left out: {n} NUL characters in {table}')
        self.stdout.write(f'imported and compared: {r["database"]}, {len(r["rows"])} tables, '
                          f'{sum(r["rows"].values()):,} rows, {r["seconds"]} s')
