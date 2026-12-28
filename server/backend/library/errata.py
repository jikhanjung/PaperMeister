"""Errors printed in a paper about its figures (devlog 20261228_181).

The printed caption, entries and panels are left as they are; a `FigureErratum`
says what is wrong with them and what is right. Recording one locks the
figure's caption, so the caption stage does not take the printed text back as
something to fix.
"""
import json

from django.db import transaction

from .models import Figure, FigureErratum


def _entries(fig: Figure) -> list[dict]:
    return [{'label': e.label, 'specimen_number': e.specimen_number, 'description': e.description}
            for e in fig.ordered_entries()]


def _lock(*figs: Figure) -> None:
    Figure.objects.filter(pk__in=[f.pk for f in figs]).update(caption_locked=True)


@transaction.atomic
def record_swap(a: Figure, b: Figure, *, evidence: str, status: str = FigureErratum.SUSPECTED,
                recorded_by: str = '') -> list[FigureErratum]:
    """The paper printed `a`'s caption under `b` and `b`'s under `a`: one row on each,
    whose correction is the other's printed caption and entries."""
    if a.pk == b.pk or a.document_id != b.document_id:
        raise ValueError('a swap is between two figures of one document')
    rows = []
    for fig, other in ((a, b), (b, a)):
        FigureErratum.objects.filter(figure=fig, kind=FigureErratum.SWAPPED).delete()
        rows.append(FigureErratum.objects.create(
            figure=fig, kind=FigureErratum.SWAPPED, status=status, counterpart=other,
            summary=(f'The paper printed the caption of this image under {other.name or "another figure"} '
                     f'(p. {other.page + 1}); the caption printed here describes that image.'),
            corrected_caption=other.caption, corrected_entries_json=json.dumps(_entries(other), ensure_ascii=False),
            evidence=evidence, recorded_by=recorded_by))
    _lock(a, b)
    return rows


@transaction.atomic
def record_error(fig: Figure, *, summary: str, evidence: str, corrected_caption: str = '',
                 status: str = FigureErratum.SUSPECTED, recorded_by: str = '') -> FigureErratum:
    """The printed caption is wrong about this image in some other way."""
    row = FigureErratum.objects.create(figure=fig, kind=FigureErratum.ERROR, status=status, summary=summary,
                                       corrected_caption=corrected_caption, evidence=evidence,
                                       recorded_by=recorded_by)
    _lock(fig)
    return row


def brief(row: FigureErratum) -> dict:
    """One erratum as the API, the assistant and the Figures tab show it."""
    out = {'kind': row.kind, 'status': row.status, 'summary': row.summary}
    if row.counterpart_id:
        out['counterpart_figure_id'] = row.counterpart_id
    if row.corrected_caption:
        out['corrected_caption'] = row.corrected_caption
    entries = json.loads(row.corrected_entries_json or '[]')
    if entries:
        out['corrected_entries'] = entries
    if row.evidence:
        out['evidence'] = row.evidence
    return out


def for_figure(fig: Figure) -> list[dict]:
    return [brief(r) for r in sorted(fig.errata.all(), key=lambda r: r.pk)]
