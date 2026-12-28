"""The server's figure rows for the core figure stages (S8).

papermeister.figure_store / figure_link / figure_panels / figure_detect judge
and write a file's figures through a `FigureStore`; on the desktop that is
peewee, here it is this. The owner of a figure is the Document — the server
keeps one per PDF, so the desktop's "same PDF under several Zotero parents"
(siblings, propagate_link) has no counterpart here.
"""
import json

from django.db import transaction

from papermeister.figure_store import PAGE

from . import errata
from .models import Document, Figure, FigureEntry, FigurePanel


class DjangoStore:
    def atomic(self):
        return transaction.atomic()

    def rows(self, owner: Document) -> list[Figure]:
        return list(Figure.objects.filter(document=owner).order_by('id'))

    def file_hash(self, owner: Document) -> str:
        return owner.sha256

    def new(self, owner: Document, **fields) -> Figure:
        return Figure(document=owner, file_hash=owner.sha256, **fields)

    def replace_entries(self, row: Figure, entries: list[dict]) -> None:
        FigureEntry.objects.filter(figure=row).delete()
        FigureEntry.objects.bulk_create([FigureEntry(figure=row, **e) for e in entries])

    def replace_panels(self, row: Figure, panels: list[dict]) -> None:
        FigurePanel.objects.filter(figure=row).delete()
        FigurePanel.objects.bulk_create([FigurePanel(figure=row, **p) for p in panels])


STORE = DjangoStore()


def shown(doc: Document) -> list[Figure]:
    """A document's figures as a reader sees them: in page order, without folded
    rows or page placeholders (the desktop's `figures_for_paper`)."""
    return list(Figure.objects.filter(document=doc, dismissed=False).exclude(assembly=PAGE)
                .order_by('page', 'id').prefetch_related('entries', 'panels', 'errata'))


def view(fig: Figure) -> dict:
    """One figure for the Figures tab and the API: its box, caption, entries, and
    panels with the entries each one shows."""
    entries = sorted(fig.entries.all(), key=lambda e: e.order)
    panels = sorted(fig.panels.all(), key=lambda p: p.order)
    box = json.loads(fig.bbox_page_1000)
    by_order = {e.order: e for e in entries}
    out_panels = []
    for p in panels:
        x0, y0, x1, y1 = json.loads(p.bbox_figure_1000)
        orders = json.loads(p.entry_orders_json or '[]')
        # The panel's tooltip: the caption entries it shows (label, description, specimen), else its label.
        lines = [' '.join(x for x in (e.label, e.description, f'({e.specimen_number})'
                                      if e.specimen_number and e.specimen_number not in (e.description or '') else '') if x)
                 for e in (by_order[o] for o in orders if o in by_order)]
        out_panels.append({'label': p.label, 'bbox_figure_1000': [x0, y0, x1, y1],
                           'entries': orders, 'entries_attr': ' '.join(map(str, orders)),
                           'tip': '\n'.join(lines) or p.label or '', 'annotation': p.annotation, 'confidence': p.confidence,
                           # CSS percentages over the figure image
                           'style': f'left:{x0 / 10:.1f}%;top:{y0 / 10:.1f}%;'
                                    f'width:{(x1 - x0) / 10:.1f}%;height:{(y1 - y0) / 10:.1f}%'})
    return {
        'id': fig.pk, 'page': fig.page, 'bbox_page_1000': box, 'name': fig.name, 'kind': fig.kind,
        'page_kind': fig.page_kind, 'caption': fig.caption, 'caption_source': fig.caption_source,
        'caption_pages': json.loads(fig.caption_pages_json or '[]'),
        'entries': [{'order': e.order, 'label': e.label, 'specimen_number': e.specimen_number,
                     'description': e.description} for e in entries],
        'panels': out_panels,
        'reasons': json.loads(fig.uncertain_reasons_json or '[]'),
        'origin': fig.origin,
        # errors printed in the paper itself; the caption above stays as printed
        'printed_errors': errata.for_figure(fig),
    }
