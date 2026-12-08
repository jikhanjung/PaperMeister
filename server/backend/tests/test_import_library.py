"""The desktop library import (library/importer.py, `manage.py import_library`)."""
import hashlib
import json
import sqlite3
from datetime import datetime
from io import StringIO

import pytest
from django.core.management import call_command

from library import blobs
from library.models import (
    Collection,
    Document,
    Figure,
    InfoExtraction,
    Item,
    ItemFile,
    Reference,
    Source,
)
from pipeline.models import StageRun

from .conftest import make_pdf

OCR_A1 = {'total_pages': 1, 'done_pages': 1,
          'pages': [{'page': 0, 'markdown': 'Trilobites of the Cambrian ' * 4 + '\n\n' + 'Second paragraph ' * 5}]}

SCHEMA = '''
CREATE TABLE source (id INTEGER PRIMARY KEY, name TEXT, source_type TEXT, path TEXT);
CREATE TABLE folder (id INTEGER PRIMARY KEY, source_id INT, name TEXT, parent_id INT, path TEXT, zotero_key TEXT);
CREATE TABLE paper (id INTEGER PRIMARY KEY, title TEXT, year INT, journal TEXT, doi TEXT, folder_id INT,
                    created_at TEXT, zotero_key TEXT, date TEXT, trashed_at TEXT,
                    references_checked INT DEFAULT 0, references_attempts INT DEFAULT 0);
CREATE TABLE paperfile (id INTEGER PRIMARY KEY, paper_id INT, path TEXT, hash TEXT, status TEXT,
                        zotero_key TEXT, trashed_at TEXT);
CREATE TABLE paperfolder (id INTEGER PRIMARY KEY, paper_id INT, folder_id INT);
CREATE TABLE author (id INTEGER PRIMARY KEY, paper_id INT, name TEXT, "order" INT);
CREATE TABLE paperbiblio (id INTEGER PRIMARY KEY, paper_id INT, file_hash TEXT, title TEXT, authors_json TEXT,
    year INT, journal TEXT, doi TEXT, abstract TEXT, doc_type TEXT, language TEXT, confidence TEXT,
    needs_visual_review INT, notes TEXT, source TEXT, model_version TEXT, extracted_at DATETIME, status TEXT,
    review_reason TEXT, volume TEXT DEFAULT '', issue TEXT DEFAULT '', pages TEXT DEFAULT '');
CREATE TABLE reference (id INTEGER PRIMARY KEY, citing_paper_id INT, order_index INT, raw_text TEXT,
    authors_json TEXT, year INT, title TEXT, container TEXT, volume TEXT, issue TEXT, pages TEXT, doi TEXT,
    ref_type TEXT, resolved_paper_id INT, match_method TEXT, match_score REAL, source TEXT, model_version TEXT,
    parse_confidence TEXT, extracted_at DATETIME, resolved_work_id INT);
CREATE TABLE figure (id INTEGER PRIMARY KEY, paper_id INT, paper_file_id INT, file_hash TEXT, page INT,
    bbox_page_1000 TEXT, blocks_json TEXT DEFAULT '[]', assembly TEXT DEFAULT 'single', plate INT,
    plate_inferred INT DEFAULT 0, page_kind TEXT DEFAULT 'body', name TEXT DEFAULT '', kind TEXT DEFAULT '',
    caption_hint TEXT DEFAULT '', label_hints_json TEXT DEFAULT '[]', uncertain_reasons_json TEXT DEFAULT '[]',
    bbox_source TEXT DEFAULT 'assembly', assembled_at DATETIME, detect_key TEXT DEFAULT '',
    detect_attempts INT DEFAULT 0, detected_at DATETIME, detect_caption_json TEXT DEFAULT '{}',
    caption TEXT DEFAULT '', caption_source TEXT DEFAULT '', caption_page INT, caption_pages_json TEXT DEFAULT '[]',
    continuation_of_id INT, link_key TEXT DEFAULT '', link_result_digest TEXT DEFAULT '', link_model TEXT DEFAULT '',
    link_prompt_version TEXT DEFAULT '', link_attempts INT DEFAULT 0, linked_at DATETIME,
    panel_key TEXT DEFAULT '', panel_entries_digest TEXT DEFAULT '', panel_result_digest TEXT DEFAULT '',
    panel_model TEXT DEFAULT '', panel_prompt_version TEXT DEFAULT '', is_compound INT,
    panel_notes_json TEXT DEFAULT '[]', panel_attempts INT DEFAULT 0, paneled_at DATETIME,
    user_confirmed INT DEFAULT 0, bbox_locked INT DEFAULT 0, caption_locked INT DEFAULT 0,
    panels_locked INT DEFAULT 0, dismissed INT DEFAULT 0, dismissed_by TEXT DEFAULT '');
CREATE TABLE figureentry (id INTEGER PRIMARY KEY, figure_id INT, "order" INT, label TEXT, printed_label TEXT,
    label_status TEXT, specimen_number TEXT, description TEXT);
CREATE TABLE figurepanel (id INTEGER PRIMARY KEY, figure_id INT, "order" INT, label TEXT, bbox_figure_1000 TEXT,
    entry_orders_json TEXT, confidence TEXT, annotation INT);
'''


def sha(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def library(tmp_path):
    """Two collections (one inside the other); a paper with a PDF and its OCR JSON, a
    paper whose PDF is not in the copy, a standalone PDF, a trashed paper, a JSON
    attachment, and a PDF whose desktop hash is stale."""
    root = tmp_path / 'library'
    pdfs = {k: make_pdf(1, k) for k in ('A1', 'S1', 'T1', 'R1')}

    def put(key, name, data):
        (root / 'pdf_cache' / key).mkdir(parents=True)
        (root / 'pdf_cache' / key / name).write_bytes(data)

    put('A1', 'Smith 2001.pdf', pdfs['A1'])
    put('S1', 'loose.pdf', pdfs['S1'])
    put('T1', 'gone.pdf', pdfs['T1'])
    put('R1', 'Renamed here.pdf', pdfs['R1'])
    (root / 'ocr_json').mkdir()
    (root / 'ocr_json' / f'Smith 2001.pdf.{sha(pdfs["A1"])[:8]}.json').write_text(json.dumps(OCR_A1))
    (root / 'ocr_json' / f'old.pdf.{"0" * 8}.json').write_text('[]')    # the stale hash's

    db_path = tmp_path / 'papermeister.db'
    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)
    db.execute("INSERT INTO source VALUES (1, 'Zotero (42)', 'zotero', '42')")
    db.executemany('INSERT INTO folder VALUES (?, 1, ?, ?, "", ?)',
                   [(1, 'Trilobites', None, 'C1'), (2, 'Cambrian', 1, 'C2')])
    db.executemany('INSERT INTO paper (id, title, year, journal, doi, folder_id, created_at, zotero_key, date, '
                   'trashed_at) VALUES (?, ?, ?, ?, ?, NULL, "", ?, ?, ?)', [
        (1, 'A paper', 2001, 'J. Paleo', '10.1/x', 'P1', '2001-05', None),
        (2, 'No file here', 1999, '', '', 'P2', '', None),
        (3, 'loose.pdf', None, '', '', 'S1', '', None),
        (4, 'Trashed', 2010, '', '', 'P4', '', '2026-01-01'),
        (5, 'Stale hash', 2011, '', '', 'P5', '', None),
    ])
    db.executemany('INSERT INTO paperfile VALUES (?, ?, ?, ?, "processed", ?, NULL)', [
        (1, 1, 'Smith 2001.pdf', sha(pdfs['A1']), 'A1'),
        (2, 1, 'Smith 2001.pdf.abcd1234.json', 'j' * 64, 'J1'),
        (3, 2, 'missing.pdf', 'f' * 64, 'M1'),
        (4, 3, 'loose.pdf', sha(pdfs['S1']), 'S1'),
        (5, 4, 'gone.pdf', sha(pdfs['T1']), 'T1'),
        (6, 5, 'Original name.pdf', '0' * 64, 'R1'),
    ])
    db.executemany('INSERT INTO paperfolder VALUES (NULL, ?, ?)', [(1, 2), (1, 1), (2, 1), (3, 2), (5, 2)])
    db.executemany('INSERT INTO author VALUES (NULL, ?, ?, ?)',
                   [(1, 'Smith, John', 0), (1, 'Kim Lab', 1)])
    info = 'INSERT INTO paperbiblio VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, "", "article", "en", "high", 0, "", ' \
           '"llm-qwen", "qwen3-14b", ?, "needs_review", "", "12", "3", "1-9")'
    db.executemany(info, [
        (3, sha(pdfs['S1']), 'Loose trilobites', '["Ann Lee"]', 1987, 'Lethaia', '10.9/made-up',
         '2026-11-02 10:00:00.123456'),
        (5, '0' * 64, 'Of other bytes', '[]', 2011, '', '', '2026-11-02 10:00:00'),     # the stale hash
    ])
    ref = ('INSERT INTO reference VALUES (NULL, ?, ?, ?, ?, ?, ?, "", "", "", "", "", "article", NULL, "none", '
           'NULL, "llm-qwen", "qwen3-32b", "high", "2026-11-01", NULL)')
    db.executemany(ref, [
        (1, 0, 'Lee, A. 1987. Loose trilobites.', '[{"family": "Lee", "given": "A."}]', 1987, 'Loose trilobites'),
        (1, 1, 'Nobody 1900. Not here at all.', '["Nobody"]', 1900, 'Not here at all'),
        (3, 0, 'Half parsed 2000.', '[]', 2000, 'Half parsed'),
        (5, 0, 'Of other bytes.', '[]', 2001, 'Of other bytes'),
    ])
    fig = ('INSERT INTO figure (id, paper_id, paper_file_id, file_hash, page, bbox_page_1000, assembly, name, '
           'caption, caption_pages_json, continuation_of_id, link_key, linked_at, is_compound, panel_key, '
           'user_confirmed, assembled_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "2026-10-01 09:00:00")')
    db.executemany(fig, [
        (10, 1, 1, sha(pdfs['A1']), 0, '[100, 100, 900, 480]', 'plate_page_union', 'Plate 1', 'PLATE 1. Agnostus.',
         '[0]', None, 'k|0', '2026-10-02 09:00:00', 1, 'p|0', 1),
        (11, 1, 1, sha(pdfs['A1']), 0, '[100, 500, 900, 900]', 'single', 'Plate 1 (cont.)', '', '[]', 10, '', None,
         None, '', 0),
        (12, 5, 6, '0' * 64, 0, '[0, 0, 1000, 1000]', 'single', 'Of other bytes', '', '[]', None, '', None, None,
         '', 0),
    ])
    db.executemany('INSERT INTO figureentry VALUES (NULL, ?, ?, ?, ?, "printed", ?, ?)', [
        (10, 0, '1', '1', 'CPC 1', 'Dorsal view'), (10, 1, '2', '2', '', 'Lateral view')])
    db.execute('INSERT INTO figurepanel VALUES (NULL, 10, 0, "1", "[0, 0, 500, 1000]", "[0]", "high", 0)')
    db.execute('UPDATE paper SET references_checked = 1 WHERE id = 1')
    db.execute('UPDATE paper SET references_attempts = 1 WHERE id = 3')
    db.commit()
    db.close()
    return db_path, root, pdfs


def run(db_path, root, *extra):
    out = StringIO()
    call_command('import_library', '--db', str(db_path), '--library', str(root), '--user', 'alice',
                 *extra, stdout=out)
    return out.getvalue()


def test_a_dry_run_reads_and_changes_nothing(data_dir, users, library):
    db_path, root, _ = library
    out = run(db_path, root)
    assert 'library 42: 5 items, 2 collections, 5 PDFs' in out
    assert 'not in the copy: 1' in out and 'dry run' in out
    assert not Source.objects.filter(kind='zotero').exists() and not Document.objects.exists()


def test_the_import_brings_the_library_in_as_the_users_zotero_source(data_dir, users, library):
    db_path, root, pdfs = library
    out = run(db_path, root, '--execute')

    src = Source.objects.get(kind='zotero', user__username='alice')
    assert src.external_id == 'zotero:users/42'           # what pmsync registers: a later sync lands here
    assert {c.key: (c.parent.key if c.parent else '') for c in Collection.objects.filter(source=src)} == \
        {'C1': '', 'C2': 'C1'}

    p1 = Item.objects.get(source=src, key='P1')
    assert (p1.title, p1.year, p1.journal, p1.doi) == ('A paper', '2001', 'J. Paleo', '10.1/x')
    assert p1.creators_json == [{'creatorType': 'author', 'lastName': 'Smith', 'firstName': 'John'},
                                {'creatorType': 'author', 'name': 'Kim Lab'}]
    assert sorted(p1.collections.values_list('key', flat=True)) == ['C1', 'C2']
    assert list(p1.files.values_list('key', flat=True)) == ['A1']        # the JSON attachment is not a file here
    assert Item.objects.get(source=src, key='S1').item_type == 'attachment'
    assert Item.objects.get(source=src, key='P4').trashed

    # PDFs: stored and linked; the one missing from the copy is left for a later sync.
    for key in ('A1', 'S1', 'R1'):
        f = ItemFile.objects.get(item__source=src, key=key)
        assert f.document and blobs.blob_path(f.document.sha256).read_bytes() == pdfs[key]
        assert f.md5 == hashlib.md5(pdfs[key], usedforsecurity=False).hexdigest()
    assert not ItemFile.objects.filter(key='M1').exists()
    assert 'not in the copy: 1' in out
    # The trashed paper's file is still a file of the (trashed) item.
    assert ItemFile.objects.get(key='T1').document is not None

    # The stale desktop hash: stored under the bytes' hash, and reported.
    assert "hash differs from the desktop's: 1" in out
    # OCR JSON under the bytes' sha256 — not for the stale hash (its OCR may be of other bytes).
    assert json.loads(blobs.ocr_json_path(sha(pdfs['A1'])).read_text()) == OCR_A1
    assert 'OCR JSON: copied 1' in out
    assert not blobs.ocr_json_path(sha(pdfs['R1'])).exists()
    # Passages from the JSON: OCR done; the rest queued for the OCR stage at import priority.
    a1 = Document.objects.get(sha256=sha(pdfs['A1']))
    assert list(a1.passages.values_list('page', flat=True)) == [1, 1] and a1.ocr_state == 'done'
    assert StageRun.objects.get(document=a1, stage='ocr').source == 'import'
    queued = StageRun.objects.filter(stage='ocr', state='pending')
    assert queued.count() == 3 and set(queued.values_list('priority', flat=True)) == {StageRun.IMPORT}
    assert 'passages: from OCR JSON for 1 documents (2 passages), queued for OCR 3' in out
    assert Document.objects.get(sha256=sha(pdfs['A1'])).title == 'A paper'
    assert Item.objects.get(source=src, key='P1').date == '2001-05'


def test_a_second_run_reads_nothing_again(data_dir, users, library):
    db_path, root, _ = library
    run(db_path, root, '--execute')
    out = run(db_path, root, '--execute')
    assert 'to read 1' in out          # only the stale-hash PDF: its desktop hash names no Document
    assert 'OCR JSON: copied 0, already here 1, none in the copy 3' in out
    assert 'items +0 ~0 -0' in out
    assert 'passages: from OCR JSON for 0 documents (0 passages), queued for OCR 3' in out


def test_an_unknown_user_is_refused(data_dir, users, library):
    from django.core.management.base import CommandError
    db_path, root, _ = library
    with pytest.raises(CommandError, match='unknown user'):
        call_command('import_library', '--db', str(db_path), '--library', str(root), '--user', 'mallory')


def test_the_desktops_info_comes_in_and_feeds_the_display(data_dir, users, library):
    db_path, root, pdfs = library
    out = run(db_path, root, '--execute')
    s1 = Document.objects.get(sha256=sha(pdfs['S1']))
    info = s1.info_extractions.get()
    assert (info.title, info.authors_json, info.year, info.origin, info.pages) == \
        ('Loose trilobites', ['Ann Lee'], 1987, 'import', '1-9')
    assert info.extracted_at.isoformat() == '2026-11-02T01:00:00.123456+00:00'      # desktop KST
    assert s1.info_state == 'done' and StageRun.objects.get(document=s1, stage='info').source == 'import'
    # The item's title is the file name, so Info leads; its DOI is not printed anywhere: left out.
    assert (s1.title, s1.authors, s1.year, s1.journal, s1.doi, s1.display_source) == \
        ('Loose trilobites', 'Ann Lee', '1987', 'Lethaia', '', 'info')
    # The stale hash's Info is of other bytes: not brought in.
    assert 'imported 1, already here 0, no matching document 1' in out
    # A1 has OCR and no desktop Info: queued for the server's Info stage.
    a1 = Document.objects.get(sha256=sha(pdfs['A1']))
    run_ = StageRun.objects.get(document=a1, stage='info')
    assert (run_.state, run_.priority) == ('pending', StageRun.IMPORT)
    again = run(db_path, root, '--only', 'info', '--execute')
    assert 'imported 0, already here 1' in again and InfoExtraction.objects.count() == 1


def test_the_desktops_references_come_in_and_resolve_here(data_dir, users, library):
    db_path, root, pdfs = library
    out = run(db_path, root, '--execute')
    a1 = Document.objects.get(sha256=sha(pdfs['A1']))
    s1 = Document.objects.get(sha256=sha(pdfs['S1']))
    rows = list(Reference.objects.filter(citing=a1).order_by('order_index'))
    assert [r.title for r in rows] == ['Loose trilobites', 'Not here at all']
    assert rows[0].authors_json == [{'family': 'Lee', 'given': 'A.'}] and rows[0].origin == 'import'
    # Resolved here, against the server's documents (S1's title came from its Info).
    assert (rows[0].resolved_id, rows[0].match_method) == (s1.pk, 'title') and rows[1].resolved_id is None
    assert StageRun.objects.get(document=a1, stage='refs').state == 'done'
    assert Document.objects.get(pk=a1.pk).refs_state == 'done'
    # S1 was PARTIAL on the desktop: its row is shown, the attempt carries over, parsed again later.
    run_ = StageRun.objects.get(document=s1, stage='refs')
    assert (run_.state, run_.attempts, run_.priority) == ('pending', 1, StageRun.IMPORT)
    assert 'imported 3 references' in out and 'no matching document 1' in out and 'resolved 1' in out
    # Documents with OCR and nothing from the desktop: queued.
    assert StageRun.objects.filter(stage='refs', state='pending').exclude(document=s1).count() == 0
    again = run(db_path, root, '--only', 'refs', '--execute')
    assert 'imported 0 references, already here 2' in again and Reference.objects.count() == 3


def test_the_desktops_figures_come_in_field_for_field(data_dir, users, library):
    db_path, root, pdfs = library
    out = run(db_path, root, '--execute')
    assert 'Figures: 1 documents, 2 figures, 2 entries, 1 panels' in out
    assert 'no matching document 1' in out                      # the stale hash's figure
    doc = Document.objects.get(sha256=sha(pdfs['A1']))
    plate, cont = Figure.objects.filter(document=doc).order_by('id')
    assert (plate.bbox_page_1000, plate.assembly, plate.caption, plate.link_key) == \
        ('[100, 100, 900, 480]', 'plate_page_union', 'PLATE 1. Agnostus.', 'k|0')     # keys keep their text
    assert plate.is_compound is True and plate.user_confirmed and plate.origin == 'import'
    assert plate.linked_at == datetime.fromisoformat('2026-10-02T09:00:00+09:00')       # the desktop's KST
    assert cont.continuation_of_id == plate.pk and cont.is_compound is None and cont.linked_at is None
    assert [(e.label, e.specimen_number) for e in plate.ordered_entries()] == [('1', 'CPC 1'), ('2', '')]
    assert [p.bbox_figure_1000 for p in plate.ordered_panels()] == ['[0, 0, 500, 1000]']
    assert StageRun.objects.get(document=doc, stage='figs').state == 'done'
    assert Document.objects.get(pk=doc.pk).figs_state == 'done'
    # Again: nothing doubles.
    assert 'already here 1' in run(db_path, root, '--only', 'figs', '--execute')
    assert Figure.objects.count() == 2
