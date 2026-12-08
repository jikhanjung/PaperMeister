"""Import a desktop PaperMeister library (the NAS copy) as one user's — see library/importer.py.

    python manage.py import_library --db <copy of papermeister.db> --library <library folder> \\
        --user <ID> [--execute]

Without --execute it only reads and counts. `--only info|refs|figs --execute` brings in
just the desktop's Info (PaperBiblio), references or figures on top of an earlier import. The library folder
holds pdf_cache/ and ocr_json/; mount the NAS copy read-only for the run, e.g.
    docker compose run --rm -v /nfs/temp-share/PaperMeister/library:/library:ro web \\
        python manage.py import_library --db /app/data/import/papermeister-20261129.db \\
        --library /library --user jikhanjung --execute
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from library import importer
from library.auth import find_user


class Command(BaseCommand):
    help = 'Import a desktop PaperMeister library (PDFs, OCR JSON, Zotero structure) as a user\'s.'

    def add_arguments(self, parser):
        parser.add_argument('--db', required=True, type=Path, help='a local copy of the desktop papermeister.db')
        parser.add_argument('--library', required=True, type=Path, help='the folder with pdf_cache/ and ocr_json/')
        parser.add_argument('--user', required=True)
        parser.add_argument('--workers', type=int, default=4)
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--only', choices=['info', 'refs', 'figs'],
                            help='run one step on an already imported library '
                                 '(info: PaperBiblio → Info, refs: Reference rows, figs: Figure/Entry/Panel rows)')

    def handle(self, *args, **o):
        user = find_user(o['user'])
        if user is None:
            raise CommandError(f'unknown user ID {o["user"]}')
        if not o['db'].is_file() or not (o['library'] / 'pdf_cache').is_dir():
            raise CommandError('--db must be a file and --library must hold pdf_cache/')
        say = self.stdout.write
        if o['only']:
            if not o['execute']:
                raise CommandError(f'--only {o["only"]} writes; add --execute')
            step = {'info': importer.info_from_db, 'refs': importer.refs_from_db,
                    'figs': importer.figures_from_db}[o['only']]
            with importer.open_db(o['db']) as db:
                step(db, importer.Report(), tell=say)
            return
        r = importer.run(o['db'], o['library'], user, execute=o['execute'], workers=o['workers'], tell=say)
        say(f'not in the copy: {len(r.not_in_copy)}')
        for line in r.not_in_copy[:20]:
            say(f'  {line}')
        if not o['execute']:
            say(f'already on the server: {r.known} — dry run; add --execute to import')
            return
        say(f'PDFs: stored {r.stored} ({r.stored_bytes / 1e9:.1f} GB, {r.documents_created} new documents), '
            f'already here {r.known}')
        for title, rows in (('not a PDF', r.not_pdf), ('hash differs from the desktop\'s', r.hash_differs)):
            say(f'{title}: {len(rows)}')
            for line in rows[:20]:
                say(f'  {line}')
        say(f'OCR JSON: copied {r.ocr_copied}, already here {r.ocr_present}, none in the copy {r.ocr_missing}')
        say(f'passages: from OCR JSON for {r.ocr_imported} documents ({r.passages} passages), '
            f'queued for OCR {r.ocr_queued}')
        s = r.summary
        say(f'snapshot: collections +{s["collections"]["added"]}, items +{s["items"]["added"]} '
            f'~{s["items"]["updated"]} -{s["items"]["removed"]}, files +{s["files"]["added"]}, '
            f'linked {s["files"]["linked"]}, missing {s["files"]["missing"]}')
