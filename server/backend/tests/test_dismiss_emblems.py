"""Logos, seals and stamps stored as figures are folded by the assembly's own rule (R07)."""
import io

from django.core.management import call_command

from library.models import Figure
from tests.test_assistant import add_doc


def div(label, box, inner=''):
    return f'<div data-bbox="{box[0]} {box[1]} {box[2]} {box[3]}" data-label="{label}">{inner}</div>'


PAGE = (div('Image', (400, 600, 600, 760), '<img alt="Field Museum of Natural History seal"/>')
        + div('Image', (100, 100, 900, 500), '<img alt="Photograph of a seal colony on ice"/>'))


def test_logo_rows_fold_and_the_rest_stay(settings, data_dir, users, api):
    doc = add_doc(api, 'alice', 'e', [PAGE])
    seal = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, bbox_page_1000='[400, 600, 600, 760]')
    photo = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, bbox_page_1000='[100, 100, 900, 500]')
    mine = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, bbox_page_1000='[400, 600, 600, 760]',
                                 user_confirmed=True)
    out = io.StringIO()
    call_command('dismiss_emblems', stdout=out)
    assert 'figures: 1 in 1 documents' in out.getvalue() and not Figure.objects.filter(dismissed=True).exists()
    call_command('dismiss_emblems', '--execute', stdout=out)
    seal.refresh_from_db(), photo.refresh_from_db(), mine.refresh_from_db()
    assert (seal.dismissed, seal.dismissed_by) == (True, 'logo')
    assert not photo.dismissed and not mine.dismissed
    assert list(data_dir.glob('logo_folded_*.txt'))[0].read_text().split() == [str(seal.pk)]
