"""Take a verified backup of the database (library/backup.py).

    python manage.py backup_db                         # hourly, keeps 24 (cron)
    python manage.py backup_db --kind pre_deploy       # deploy.sh, keeps 20
    python manage.py backup_db --kind manual --note before-import   # kept until removed

Exit 1 when the copy fails its check: nothing is pruned and INTEGRITY_FAIL is raised.
"""
from django.core.management.base import BaseCommand, CommandError

from library import backup


class Command(BaseCommand):
    help = 'Back up the SQLite database: online copy, integrity check, then rotate.'

    def add_arguments(self, parser):
        parser.add_argument('--kind', choices=backup.KINDS, default='hourly')
        parser.add_argument('--note', default='', help='a word in the file name (manual copies)')
        parser.add_argument('--keep', type=int, default=None, help='copies to keep (default per kind)')

    def handle(self, *args, kind, note, keep, **opts):
        try:
            r = backup.run(kind, note=note, keep=keep)
        except backup.BackupFailed as exc:
            raise CommandError(f'backup FAILED, nothing pruned: {exc}') from exc
        self.stdout.write(f'{r["at"]} {kind} ok: {r["file"]} ({r["bytes"] / 1e9:.2f} GB, '
                          f'{r["documents"]} documents, {r["seconds"]} s; pruned {len(r["pruned"])})')
