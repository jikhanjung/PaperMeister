"""Find where each model's segmentation pictures sit in its panel (`recon.locate_seg`),
for models that have not been looked at — the worker does a few each pass; this does
them all at once. Dry run by default."""
import time

from django.core.management.base import BaseCommand
from django.db import OperationalError

from library import recon
from library.models import ReconModel


class Command(BaseCommand):
    help = "Place 3-D models' segmentation pictures in their panels."

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--limit', type=int, default=0)

    def handle(self, *args, execute=False, limit=0, **opts):
        todo = recon.seg_unplaced().select_related('document').order_by('pk')
        n = todo.count()
        self.stdout.write(f'not placed yet: {n}')
        if not execute:
            self.stdout.write('dry run (--execute to place them)')
            return
        # The ids first: an open read over the table while writing it meets the worker's
        # writes as "database is locked" (12-14). A row the worker placed meanwhile is skipped.
        ids = list(todo.values_list('pk', flat=True)[:limit] if limit else todo.values_list('pk', flat=True))
        placed = failed = 0
        started = time.monotonic()
        for i, pk in enumerate(ids, 1):
            model = ReconModel.objects.select_related('document').filter(pk=pk, seg_fit__isnull=True).first()
            if model is None:
                continue
            for _attempt in range(5):
                try:
                    ok = recon.place_seg(model)
                    break
                except OperationalError:
                    time.sleep(2)
            else:
                ok = False
            placed += ok
            failed += not ok
            if i % 200 == 0:
                self.stdout.write(f'  … {i}/{n} ({time.monotonic() - started:.0f} s)')
        self.stdout.write(f'placed {placed}, could not place {failed}')
