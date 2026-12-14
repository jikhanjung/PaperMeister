"""scripts/dismiss_emblem_figures.py: stored logo rows fold, the rest stay (devlog R07)."""
import importlib.util
import os
import tempfile

import pytest

HASH = 'ab' * 32
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def div(label, box, inner=''):
    return f'<div data-bbox="{box[0]} {box[1]} {box[2]} {box[3]}" data-label="{label}">{inner}</div>'


PAGE = (div('Image', (400, 600, 600, 760), '<img alt="Field Museum of Natural History seal"/>')
        + div('Image', (100, 100, 900, 500), '<img alt="Photograph of a seal colony on ice"/>'))


@pytest.fixture
def db(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-emblem-')
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    yield work
    database.close()


@pytest.mark.unit
def test_logo_rows_fold_and_can_be_unfolded(db, monkeypatch):
    from papermeister.models import Figure, Paper, PaperFile
    spec = importlib.util.spec_from_file_location('dismiss_emblem_figures',
                                                  os.path.join(ROOT, 'scripts', 'dismiss_emblem_figures.py'))
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, 'load_ocr_pages', lambda h: [PAGE] if h == HASH else [])

    pf = PaperFile.create(paper=Paper.create(title='t'), path='t.pdf', hash=HASH, status='processed')

    def fig(box, **kw):
        return Figure.create(paper=pf.paper_id, paper_file=pf.id, file_hash=HASH, page=0,
                             bbox_page_1000=str(list(box)), **kw)
    seal, photo = fig((400, 600, 600, 760)), fig((100, 100, 900, 500))
    fig((400, 600, 600, 760), user_confirmed=True)                       # a person's row
    fig((400, 600, 600, 760), name='Fig. 2')                             # a named row

    found = list(script.candidates())
    assert [r.id for r in found] == [seal.id]
    out = script.fold(found, db)
    assert open(out).read().split() == [str(seal.id)]
    assert Figure.get_by_id(seal.id).dismissed_by == 'logo' and not Figure.get_by_id(photo.id).dismissed
