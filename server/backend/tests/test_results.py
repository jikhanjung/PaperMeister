"""A desktop's processing results, sent with its sync (library/results.py, devlog 139):
the server takes a stage's result only where it has none of its own and isn't making
one, and figures only on top of the desktop's own OCR."""
import gzip
import json
import sqlite3

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from library import blobs
from library.models import (
    Document,
    Figure,
    FigureEntry,
    FigurePanel,
    InfoExtraction,
    Passage,
    Reference,
)
from papermeister.desktop_rows import figures_of, info_rows, refs_of, result_hashes
from pipeline.models import StageRun
from pmsync.client import Server

from .conftest import make_pdf, sha256
from .test_import_library import SCHEMA

OCR = {'total_pages': 1, 'done_pages': 1,
       'pages': [{'page': 0, 'markdown': 'Trilobites of the Cambrian of Korea ' * 4 + '\n\n'
                  + 'Lee, A. 1987. Loose trilobites. Lethaia. ' * 3}]}


def upload(client, user_id, pdf, name='paper.pdf'):
    resp = client.post('/api/v1/uploads', {'file': SimpleUploadedFile(name, pdf)}, headers={'X-PM-User': user_id})
    assert resp.status_code in (200, 201)
    return Document.objects.get(sha256=sha256(pdf))


def desktop(tmp_path, h, *, checked=True, attempts=0):
    """A desktop database with one paper whose PDF has Info, references and figures."""
    db = sqlite3.connect(tmp_path / f'desktop-{h[:6]}.db')
    db.executescript(SCHEMA)
    db.execute('INSERT INTO paper (id, title, zotero_key, references_checked, references_attempts) '
               "VALUES (1, 'A paper', 'P1', ?, ?)", (int(checked), attempts))
    db.execute("INSERT INTO paperfile VALUES (1, 1, 'Smith 2001.pdf', ?, 'processed', 'A1', NULL)", (h,))
    db.execute("INSERT INTO paperfile VALUES (2, 1, 'Smith 2001.pdf.abcd1234.json', ?, 'processed', 'J1', NULL)",
               ('j' * 64,))
    db.execute('INSERT INTO paperbiblio VALUES (NULL, 1, ?, "Cambrian trilobites of Korea", \'["Ann Lee"]\', 2001, '
               '"J. Paleo", "10.1/x", "", "article", "en", "high", 0, "", "llm-haiku", "claude-haiku", '
               '"2026-12-10 09:00:00", "needs_review", "", "12", "3", "1-9")', (h,))
    ref = ('INSERT INTO reference VALUES (NULL, 1, ?, ?, ?, ?, ?, "", "", "", "", "", "article", NULL, "none", '
           'NULL, "llm-qwen", "qwen3-32b", "high", "2026-12-10", NULL)')
    db.executemany(ref, [(0, 'Lee, A. 1987. Loose trilobites.', '["Lee"]', 1987, 'Loose trilobites'),
                         (1, 'Nobody 1900. Not here.', '["Nobody"]', 1900, 'Not here')])
    fig = ('INSERT INTO figure (id, paper_id, paper_file_id, file_hash, page, bbox_page_1000, assembly, name, '
           'caption, continuation_of_id, link_key, linked_at, is_compound, user_confirmed, assembled_at) '
           'VALUES (?, 1, 1, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, "2026-12-10 09:00:00")')
    db.executemany(fig, [(20, h, '[100, 100, 900, 480]', 'plate_page_union', 'Plate 1', 'PLATE 1. Agnostus.', None,
                          'k|0', '2026-12-10 10:00:00', 1, 1),
                         (21, h, '[100, 500, 900, 900]', 'single', 'Plate 1 (cont.)', '', 20, '', None, None, 0)])
    db.execute('INSERT INTO figureentry VALUES (NULL, 20, 0, "1", "1", "printed", "CPC 1", "Dorsal view")')
    db.execute('INSERT INTO figurepanel VALUES (NULL, 20, 0, "1", "[0, 0, 500, 1000]", "[0]", "high", 0)')
    db.commit()
    return db


def payload(db, h, stages=('ocr', 'info', 'refs', 'figs')):
    """What the desktop sends (desktop/services/server_results.py builds the same)."""
    out = {'ocr': OCR, 'info': info_rows(db, h), 'refs': refs_of(db, h), 'figs': figures_of(db, h)}
    return {k: v for k, v in out.items() if k in stages and v}


def put(client, user_id, h, body, *, raw=False):
    data = body if raw else gzip.compress(json.dumps(body).encode())
    return client.put(f'/api/v1/documents/{h}/results', data, content_type='application/json',
                      headers={'X-PM-User': user_id, 'Content-Encoding': 'gzip'})


def run_of(doc, stage):
    return StageRun.objects.get(document=doc, stage=stage)


@pytest.mark.django_db
def test_wanted_offers_the_open_stages_of_my_own_documents(client, users, data_dir):
    fresh = upload(client, 'alice', make_pdf(1, 'fresh'))
    by_server = upload(client, 'alice', make_pdf(1, 'by server'))
    out_now = upload(client, 'alice', make_pdf(1, 'out now'))
    bobs = upload(client, 'bob', make_pdf(1, 'bob'))
    # The server did by_server's OCR itself: figures from a desktop would point into another OCR.
    StageRun.objects.filter(document=by_server, stage='ocr').update(state='done', source='wrapper')
    StageRun.objects.filter(document=out_now, stage='ocr').update(state='submitted')      # a job is out
    # The server's own parse of out_now stopped partway: only a finished one replaces it.
    Reference.objects.create(citing=out_now, order_index=0, raw_text='Ours 2000.', source='llm-qwen')
    StageRun.objects.create(document=out_now, stage='refs', state='gave_up', attempts=3, source='qwen')

    resp = client.post('/api/v1/results/wanted', {'sha256': [d.sha256 for d in (fresh, by_server, out_now, bobs)]
                                                  + ['0' * 64]},
                       content_type='application/json', headers={'X-PM-User': 'alice'})
    assert resp.status_code == 200
    assert resp.json()['wanted'] == {fresh.sha256: ['ocr', 'info', 'refs', 'figs'],
                                     by_server.sha256: ['info', 'refs'],
                                     out_now.sha256: ['info', 'refs:finished']}   # bob's (seen, not owned) left out


@pytest.mark.django_db
def test_a_documents_results_come_in_and_close_its_stages(client, users, data_dir, tmp_path):
    cited = upload(client, 'alice', make_pdf(1, 'cited'))
    InfoExtraction.objects.create(document=cited, title='Loose trilobites', year=1987, authors_json=['A. Lee'],
                                  source='llm-qwen', extracted_at='2026-12-01T00:00:00Z')
    Document.objects.filter(pk=cited.pk).update(title='Loose trilobites', year='1987', authors='Lee, A.')
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    db = desktop(tmp_path, doc.sha256)
    assert doc.sha256 in result_hashes(db)

    resp = put(client, 'alice', doc.sha256, payload(db, doc.sha256))
    assert resp.status_code == 200
    assert resp.json() == {'ocr': 'saved', 'info': 'saved', 'refs': 'saved', 'figs': 'saved'}

    doc.refresh_from_db()
    assert (doc.ocr_state, doc.info_state, doc.refs_state, doc.figs_state) == ('done',) * 4
    assert {r.stage: (r.state, r.source) for r in doc.stage_runs.all()} == dict.fromkeys(('ocr', 'info', 'refs', 'figs'), ('done', 'desktop'))
    assert Passage.objects.filter(document=doc).exists()
    assert json.loads(blobs.ocr_json_path(doc.sha256).read_text()) == OCR
    info = InfoExtraction.objects.get(document=doc)
    assert (info.origin, info.source, info.title, info.year) == ('import', 'llm-haiku',
                                                                'Cambrian trilobites of Korea', 2001)
    refs = list(Reference.objects.filter(citing=doc).order_by('order_index'))
    assert [r.title for r in refs] == ['Loose trilobites', 'Not here'] and refs[0].origin == 'import'
    assert refs[0].resolved_id == cited.pk and refs[1].resolved_id is None
    plate, cont = Figure.objects.filter(document=doc).order_by('id')
    assert (plate.origin, plate.caption, plate.is_compound, plate.user_confirmed) == \
        ('import', 'PLATE 1. Agnostus.', True, True)
    assert cont.continuation_of_id == plate.pk
    assert FigureEntry.objects.get(figure=plate).description == 'Dorsal view'
    assert FigurePanel.objects.get(figure=plate).entry_orders_json == '[0]'

    # Nothing is open any more: not offered again, and a second send changes nothing.
    wanted = client.post('/api/v1/results/wanted', {'sha256': [doc.sha256]}, content_type='application/json',
                         headers={'X-PM-User': 'alice'}).json()['wanted']
    assert wanted == {}
    assert put(client, 'alice', doc.sha256, payload(db, doc.sha256)).json() == \
        {'ocr': 'kept', 'info': 'kept', 'refs': 'kept', 'figs': 'kept'}
    assert InfoExtraction.objects.filter(document=doc).count() == 1 and Figure.objects.count() == 2


@pytest.mark.django_db
def test_one_documents_results_go_in_together_or_not_at_all(client, users, data_dir, tmp_path, monkeypatch):
    # Saving the OCR queues the server's own stages; a worker must not see it before the rest.
    from library import refs as refs_module
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    db = desktop(tmp_path, doc.sha256)

    def boom(*a, **k):
        raise RuntimeError('resolving failed')

    monkeypatch.setattr(refs_module, 'save', boom)
    with pytest.raises(RuntimeError):
        put(client, 'alice', doc.sha256, payload(db, doc.sha256))
    doc.refresh_from_db()
    assert (doc.ocr_state, doc.info_state) == ('pending', 'pending')
    assert run_of(doc, 'ocr').state == 'pending' and not Passage.objects.filter(document=doc).exists()
    assert not InfoExtraction.objects.filter(document=doc).exists()


@pytest.mark.django_db
def test_what_the_server_made_or_is_making_is_kept(client, users, data_dir, tmp_path):
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    db = desktop(tmp_path, doc.sha256)
    StageRun.objects.filter(document=doc, stage='ocr').update(state='submitted', external_id='job-1')
    StageRun.objects.create(document=doc, stage='info', state='done', source='qwen')

    assert put(client, 'alice', doc.sha256, payload(db, doc.sha256)).json() == \
        {'ocr': 'kept', 'info': 'kept', 'refs': 'saved', 'figs': 'kept'}   # no OCR of the desktop's here
    assert run_of(doc, 'ocr').state == 'submitted' and not Passage.objects.filter(document=doc).exists()
    assert not blobs.ocr_json_path(doc.sha256).exists() and not Figure.objects.exists()
    assert not InfoExtraction.objects.filter(document=doc).exists()


@pytest.mark.django_db
def test_a_partial_desktop_parse_does_not_replace_the_servers_references(client, users, data_dir, tmp_path):
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    Reference.objects.create(citing=doc, order_index=0, raw_text='Ours 2000.', source='llm-qwen')
    StageRun.objects.create(document=doc, stage='refs', state='pending', attempts=1, source='qwen')

    partial = desktop(tmp_path, doc.sha256, checked=False, attempts=1)
    assert put(client, 'alice', doc.sha256, payload(partial, doc.sha256, ('refs',))).json() == {'refs': 'kept'}
    assert list(Reference.objects.filter(citing=doc).values_list('raw_text', flat=True)) == ['Ours 2000.']

    partial.execute('UPDATE paper SET references_checked = 1')     # the desktop finished it since
    assert put(client, 'alice', doc.sha256, payload(partial, doc.sha256, ('refs',))).json() == {'refs': 'saved'}
    assert Reference.objects.filter(citing=doc).count() == 2
    assert (run_of(doc, 'refs').state, run_of(doc, 'refs').attempts) == ('done', 0)


@pytest.mark.django_db
def test_a_partial_parse_on_a_document_without_references_waits_for_more(client, users, data_dir, tmp_path):
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    db = desktop(tmp_path, doc.sha256, checked=False, attempts=1)
    assert put(client, 'alice', doc.sha256, payload(db, doc.sha256, ('refs',))).json() == {'refs': 'saved'}
    run = run_of(doc, 'refs')
    assert (run.state, run.attempts, run.error) == ('pending', 1, 'partial on the desktop')


@pytest.mark.django_db
def test_bad_results_are_refused_and_an_empty_ocr_is_rejected(client, users, data_dir, tmp_path):
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    bobs = upload(client, 'bob', make_pdf(1, 'bob'))
    assert put(client, 'alice', doc.sha256, {'ocr': {'pages': [{'page': 0, 'markdown': ''}]}}).json() == \
        {'ocr': 'rejected: no text'}
    assert not blobs.ocr_json_path(doc.sha256).exists() and run_of(doc, 'ocr').state == 'pending'
    assert put(client, 'alice', doc.sha256, {'passages': []}).status_code == 400
    assert put(client, 'alice', doc.sha256, {'info': 'not rows'}).status_code == 400
    assert put(client, 'alice', doc.sha256, b'not gzip', raw=True).status_code == 400
    assert put(client, 'alice', bobs.sha256, {'ocr': OCR}).status_code == 404      # seen, not owned
    resp = client.post('/api/v1/results/wanted', {'sha256': ['a'] * 5001}, content_type='application/json',
                       headers={'X-PM-User': 'alice'})
    assert resp.status_code == 400


@pytest.fixture
def live(live_server, transactional_db, settings, tmp_path):
    from django.core.management import call_command
    settings.PMSERVER_DATA_DIR = tmp_path / 'server-data'
    call_command('adduser', 'alice', verbosity=0)
    return live_server.url


def test_the_sync_clients_calls_go_in_batches_and_gzip(live, client, tmp_path, monkeypatch):
    doc = upload(client, 'alice', make_pdf(1, 'mine'))
    db = desktop(tmp_path, doc.sha256)
    server = Server(live, 'alice')
    monkeypatch.setattr(Server, 'LOOKUP_BATCH', 1)
    assert server.results_wanted(['0' * 64, doc.sha256]) == {doc.sha256: ['ocr', 'info', 'refs', 'figs']}
    assert server.put_results(doc.sha256, payload(db, doc.sha256)) == \
        {'ocr': 'saved', 'info': 'saved', 'refs': 'saved', 'figs': 'saved'}
