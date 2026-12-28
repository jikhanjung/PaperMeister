"""Errors printed in a paper about its figures (devlog 20261228_181).

    manage.py figure_errata                                   # list them
    manage.py figure_errata --swap A B --evidence "..." [--confirmed] --execute
    manage.py figure_errata --error A --summary "..." --evidence "..." [--corrected "..."] [--confirmed] --execute
    manage.py figure_errata --remove A --execute              # drop figure A's errata (the lock stays)

The printed caption is not touched; recording locks it so the caption stage leaves it.
"""
from django.core.management.base import BaseCommand, CommandError

from library import errata
from library.models import Figure, FigureErratum


class Command(BaseCommand):
    help = 'List or record errors printed in a paper about its figures'

    def add_arguments(self, parser):
        parser.add_argument('--swap', nargs=2, type=int, metavar=('A', 'B'))
        parser.add_argument('--error', type=int, metavar='A')
        parser.add_argument('--remove', type=int, metavar='A')
        parser.add_argument('--summary', default='')
        parser.add_argument('--evidence', default='')
        parser.add_argument('--corrected', default='', help='the caption that describes the image')
        parser.add_argument('--confirmed', action='store_true', help='a person checked it against the PDF')
        parser.add_argument('--by', default='', help='who recorded it')
        parser.add_argument('--execute', action='store_true')

    def _fig(self, pk):
        try:
            return Figure.objects.select_related('document').get(pk=pk)
        except Figure.DoesNotExist:
            raise CommandError(f'no figure {pk}') from None

    def handle(self, *args, **o):
        status = FigureErratum.CONFIRMED if o['confirmed'] else FigureErratum.SUSPECTED
        if o['swap']:
            a, b = (self._fig(pk) for pk in o['swap'])
            if not o['evidence']:
                raise CommandError('--evidence: how it is known')
            self.stdout.write(f'swap: {a} <-> {b} ({status})')
            if o['execute']:
                errata.record_swap(a, b, evidence=o['evidence'], status=status, recorded_by=o['by'])
                self.stdout.write('recorded; both captions locked')
        elif o['error']:
            fig = self._fig(o['error'])
            if not (o['summary'] and o['evidence']):
                raise CommandError('--summary and --evidence')
            self.stdout.write(f'error: {fig} ({status}): {o["summary"]}')
            if o['execute']:
                errata.record_error(fig, summary=o['summary'], evidence=o['evidence'],
                                    corrected_caption=o['corrected'], status=status, recorded_by=o['by'])
                self.stdout.write('recorded; caption locked')
        elif o['remove']:
            rows = FigureErratum.objects.filter(figure_id=o['remove'])
            self.stdout.write(f'remove {rows.count()} erratum row(s) of figure {o["remove"]}')
            if o['execute']:
                rows.delete()
        else:
            for r in FigureErratum.objects.select_related('figure').order_by('figure__document_id', 'figure_id'):
                other = f' <-> {r.counterpart_id}' if r.counterpart_id else ''
                self.stdout.write(f'doc {r.figure.document_id} fig {r.figure_id}{other} p{r.figure.page + 1} '
                                  f'{r.kind} {r.status}: {r.summary}')
            return
        if not o['execute']:
            self.stdout.write('(dry run: --execute to record)')
