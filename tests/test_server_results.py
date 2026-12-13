"""Sending this desktop's processing results to the server (devlog 139): the rows go
in the shape the server's import reads (papermeister.desktop_rows), only for the
stages the server wants, and one document's failure doesn't stop the rest. The
server side is tested in server/backend/tests/test_results.py."""
import json
import os
import tempfile

import pytest

H = 'ab12cd34' + '1' * 56
OTHER = 'ab12cd34' + '2' * 56          # same first 8 characters: OCR file names collide
OCR = {'pages': [{'page': 0, 'markdown': 'Trilobites of the Cambrian'}]}


@pytest.fixture
def db(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-results-')
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    yield database
    database.close()


@pytest.fixture
def library(db, tmp_path):
    """One paper with OCR, Info, references and a plate continued on a second figure."""
    from papermeister.models import (
        Figure,
        FigureEntry,
        FigurePanel,
        Paper,
        PaperBiblio,
        PaperFile,
        Reference,
    )
    paper = Paper.create(title='A paper', zotero_key='P1', references_checked=True)
    pf = PaperFile.create(paper=paper, path='C:\\cache\\A1\\Smith 2001.pdf', hash=H, status='processed',
                          zotero_key='A1')
    PaperBiblio.create(paper=paper, file_hash=H, title='Cambrian trilobites', authors_json='["Ann Lee"]',
                       year=2001, source='llm-haiku', model_version='claude-haiku')
    for i, title in enumerate(('Loose trilobites', 'Not here')):
        Reference.create(citing_paper=paper, order_index=i, raw_text=f'{title}.', title=title, source='llm-qwen')
    plate = Figure.create(paper=paper, paper_file=pf, file_hash=H, page=0, bbox_page_1000='[0, 0, 1000, 500]',
                          name='Plate 1', caption='PLATE 1.', link_key='k|0')
    Figure.create(paper=paper, paper_file=pf, file_hash=H, page=1, bbox_page_1000='[0, 0, 1000, 500]',
                  name='Plate 1 (cont.)', continuation_of=plate)
    FigureEntry.create(figure=plate, order=0, label='1', description='Dorsal view')
    FigurePanel.create(figure=plate, order=0, label='1', bbox_figure_1000='[0, 0, 500, 1000]')
    ocr_dir = tmp_path / 'ocr_json'
    ocr_dir.mkdir()
    (ocr_dir / f'Smith 2001.pdf.{H[:8]}.json').write_text(json.dumps(OCR))
    return db.connection(), str(ocr_dir)


class FakeServer:
    def __init__(self, wanted, fail=()):
        self.wanted, self.fail, self.sent = wanted, set(fail), {}

    def results_wanted(self, hashes):
        self.asked = list(hashes)
        return {h: s for h, s in self.wanted.items() if h in hashes}

    def put_results(self, sha256, body):
        if sha256 in self.fail:
            from desktop.services.server_sync import ServerError
            raise ServerError(500, {'error': 'boom'})
        self.sent[sha256] = body
        return dict.fromkeys(body, 'saved')


def test_what_the_server_wants_goes_up_in_the_imports_shape(library):
    from desktop.services import server_results
    conn, ocr_dir = library
    server = FakeServer({H: ['ocr', 'info', 'refs', 'figs']})
    report = server_results.push(server, conn, ocr_dir=ocr_dir)

    assert server.asked == [H]
    body = server.sent[H]
    assert body['ocr'] == OCR
    assert [(r['title'], r['authors_json'], r['source']) for r in body['info']] == \
        [('Cambrian trilobites', '["Ann Lee"]', 'llm-haiku')]
    assert body['refs']['checked'] is True and [r['title'] for r in body['refs']['rows']] == \
        ['Loose trilobites', 'Not here']
    plate, cont = body['figs']['figures']
    assert (plate['name'], plate['caption'], cont['continuation_of_id']) == ('Plate 1', 'PLATE 1.', plate['id'])
    assert body['figs']['entries'][0]['description'] == 'Dorsal view' and \
        body['figs']['entries'][0]['figure_id'] == plate['id']
    assert body['figs']['panels'][0]['order'] == 0
    assert (report.offered, report.sent, dict(report.saved)) == (1, 1, {'ocr': 1, 'info': 1, 'refs': 1, 'figs': 1})
    assert server_results.describe(report) == ('Results: the server wanted 1 documents, we had results for 1; '
                                               'it took OCR 1, Info 1, References 1, Figures 1')


def test_only_the_wanted_stages_go_and_a_document_with_none_of_them_is_not_sent(library):
    from desktop.services import server_results
    from papermeister.models import Paper, PaperFile
    conn, ocr_dir = library
    # OTHER: OCR done, but its file isn't here — and Smith's, with the same prefix, isn't its.
    PaperFile.create(paper=Paper.create(title='Other'), path='Jones 1999.pdf', hash=OTHER, status='processed',
                     zotero_key='B1')
    server = FakeServer({H: ['info'], OTHER: ['ocr']})
    report = server_results.push(server, conn, ocr_dir=ocr_dir)
    assert list(server.sent) == [H] and set(server.sent[H]) == {'info'}
    assert (report.offered, report.sent) == (2, 1)


def test_an_ocr_file_name_shared_by_two_pdfs_goes_by_the_pdf_name_or_not_at_all(library, tmp_path):
    from desktop.services import server_results
    from papermeister.models import Paper, PaperFile
    conn, ocr_dir = library
    other = Paper.create(title='Other')
    PaperFile.create(paper=other, path='Jones 1999.pdf', hash=OTHER, status='processed', zotero_key='B1')
    index = server_results._ocr_index(ocr_dir)
    shared = server_results.shared_prefixes(conn)
    assert shared == {H[:8]}
    assert server_results.ocr_json(conn, ocr_dir, index, OTHER, shared) is None    # Smith's file isn't Jones's
    (tmp_path / 'ocr_json' / f'Jones 1999.pdf.{H[:8]}.json').write_text(json.dumps({'pages': []}))
    index = server_results._ocr_index(ocr_dir)
    assert server_results.ocr_json(conn, ocr_dir, index, H, shared) == OCR
    assert server_results.ocr_json(conn, ocr_dir, index, OTHER, shared) == {'pages': []}
    PaperFile.update(path='renamed.pdf').where(PaperFile.hash == H).execute()
    assert server_results.ocr_json(conn, ocr_dir, index, H, shared) is None    # can't tell which is ours
    # With a prefix of its own, a renamed PDF's OCR is still found.
    assert server_results.ocr_json(conn, ocr_dir, index, H, set()) is not None


def test_where_the_server_has_references_only_a_finished_parse_goes(library):
    from desktop.services import server_results
    from papermeister.models import Paper
    conn, ocr_dir = library
    server = FakeServer({H: ['refs:finished']})
    server_results.push(server, conn, ocr_dir=ocr_dir)
    assert server.sent[H]['refs']['checked'] is True                 # ours is finished: it goes
    Paper.update(references_checked=False, references_attempts=3).execute()
    server = FakeServer({H: ['refs:finished']})
    report = server_results.push(server, conn, ocr_dir=ocr_dir)
    assert server.sent == {} and (report.offered, report.sent) == (1, 0)   # partial: it would be kept


def test_one_documents_failure_does_not_stop_the_rest(library):
    from desktop.services import server_results
    from papermeister.models import Paper, PaperBiblio
    conn, ocr_dir = library
    PaperBiblio.create(paper=Paper.create(title='Other'), file_hash=OTHER, title='Other', source='llm-haiku')
    server = FakeServer({H: ['info'], OTHER: ['info']}, fail={H})
    report = server_results.push(server, conn, ocr_dir=ocr_dir)
    assert list(server.sent) == [OTHER] and report.saved['info'] == 1
    assert len(report.failed) == 1 and report.failed[0].startswith(H[:12])


def test_a_server_before_024_takes_no_results(library):
    from desktop.services import server_results
    from desktop.services.server_sync import ServerError
    conn, ocr_dir = library

    class OldServer(FakeServer):
        def results_wanted(self, hashes):
            raise ServerError(404, '<h1>Not Found</h1>')

    report = server_results.push(OldServer({}), conn, ocr_dir=ocr_dir)
    assert report.unsupported and server_results.describe(report).startswith('Results: this server takes none')
