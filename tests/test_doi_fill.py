"""The automatic Info fill writes a DOI only when the paper prints it.

On 2026-12-03 Qwen filled 36 empty DOI slots on older papers. 17 of those
DOIs were wrong: 14 did not exist and 3 belonged to other papers. Almost all
of the wrong ones were missing from the OCR text, while almost all of the
right ones were in it."""
import os
import tempfile

import pytest


@pytest.fixture
def db(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-doi-')
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    yield database
    database.close()


def _paper(text, doi):
    from papermeister.models import Paper, PaperBiblio, Passage
    paper = Paper.create(title='Helicoprion from Elko County, Nevada')
    Passage.create(paper=paper, page=1, text=text)
    return PaperBiblio.create(paper=paper, title=paper.title, doi=doi)


def _patch(biblio):
    from papermeister.zotero_writeback import _compute_patch
    return _compute_patch(biblio, {'itemType': 'journalArticle', 'DOI': '', 'title': biblio.title},
                          force_override=False)


@pytest.mark.unit
def test_a_doi_the_paper_does_not_print_is_not_filled(db):
    biblio = _paper('<p>Journal of Paleontology, vol. 40, 1966</p>', '10.1017/S0016756800056445')
    assert 'DOI' not in _patch(biblio)


@pytest.mark.unit
def test_a_printed_doi_is_filled_even_split_or_escaped(db):
    biblio = _paper('<p>doi: 10.1098/<br/>rspb.2014.\n2490</p>', '10.1098/rspb.2014.2490')
    assert _patch(biblio)['DOI'] == '10.1098/rspb.2014.2490'
    sici = '10.1666/0022-3360(2001)075<1174:CPPF>2.0.CO;2'
    biblio = _paper('<div>DOI 10.1666/0022-3360(2001)075&lt;1174:CPPF&gt;2.0.CO;2</div>', sici)
    assert _patch(biblio)['DOI'] == sici


@pytest.mark.unit
def test_the_doi_goes_in_bare(db):
    biblio = _paper('https://doi.org/10.1144/SP485.1', 'https://doi.org/10.1144/SP485.1')
    assert _patch(biblio)['DOI'] == '10.1144/SP485.1'


@pytest.mark.unit
def test_a_doi_already_on_zotero_is_left_alone(db):
    from papermeister.zotero_writeback import _compute_patch
    biblio = _paper('doi:10.1098/rspb.2014.2490', '10.1098/rspb.2014.2490')
    data = {'itemType': 'journalArticle', 'DOI': '10.1098/rspb.2014.9999', 'title': biblio.title}
    assert 'DOI' not in _compute_patch(biblio, data, force_override=False)
