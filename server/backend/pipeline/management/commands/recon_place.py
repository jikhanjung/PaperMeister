"""Find where each model's segmentation pictures sit in its panel (`recon.locate_seg`),
for models that have not been looked at — the worker does a few each pass; this does
them all at once. Dry run by default."""
import time

from django.core.management.base import BaseCommand

from library import recon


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
        placed = failed = 0
        started = time.monotonic()
        for i, model in enumerate(todo[:limit] if limit else todo.iterator(), 1):
            if recon.place_seg(model):
                placed += 1
            else:
                failed += 1
            if i % 200 == 0:
                self.stdout.write(f'  … {i}/{n} ({time.monotonic() - started:.0f} s)')
        self.stdout.write(f'placed {placed}, could not place {failed}')
