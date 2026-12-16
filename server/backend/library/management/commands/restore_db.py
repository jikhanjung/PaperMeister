"""Bring a PostgreSQL copy back (library/pgbackup.py). The live database is never written to.

    python manage.py restore_db                      # rehearsal: newest hourly copy → a scratch
                                                     # database, checked, then dropped (cron, weekly)
    python manage.py restore_db FILE --into NAME     # keep it, to look at
    python manage.py restore_db --swap NAME          # make NAME the live database; the old one stays
                                                     # (web, worker and assistant stopped)
"""
from datetime import UTC, datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from library import backup

SCRATCH = 'pmserver_rehearsal'


class Command(BaseCommand):
    help = 'Restore a PostgreSQL backup into a new database; without --into, a rehearsal.'

    def add_arguments(self, parser):
        parser.add_argument('file', nargs='?', type=Path, help='a .dump (default: the newest hourly)')
        parser.add_argument('--into', metavar='NAME', help='the database to make and keep')
        parser.add_argument('--swap', metavar='NAME', help='make this restored database the live one')

    def handle(self, *args, file, into, swap, **opts):
        if connection.vendor != 'postgresql':
            raise CommandError('the server runs on SQLite: copy the file back (server/README.md)')
        from library import pgbackup
        connection.close()
        try:
            if swap:
                old = pgbackup.swap(swap, datetime.now(UTC).strftime('%Y%m%d_%H%M%S'))
                self.stdout.write(f'{swap} is live now; the one before is {old}')
                return
            if into:
                r = pgbackup.restore(file or backup.newest('hourly'), into, self.stdout.write)
                self.stdout.write(f'restored and checked: {r["database"]}, {r["documents"]} documents, '
                                  f'{r["seconds"]} s')
                return
            r = backup.rehearse(file, SCRATCH, self.stdout.write)
            self.stdout.write(f'rehearsal ok: {r["file"]}, {r["documents"]} documents, {r["seconds"]} s')
        except (pgbackup.Failed, backup.BackupFailed) as exc:
            raise CommandError(f'restore FAILED: {exc}') from exc
