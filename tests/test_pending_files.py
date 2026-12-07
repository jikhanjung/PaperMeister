"""Which files OCR picks up: pending ones, but none in the Zotero trash.

On 2026-12-02 `cli.py process` found 19 pending files where the library had
13: the other six were trashed duplicates. Three were OCR'd and their OCR JSON
went up to trashed Zotero items before the run was stopped."""
import os
import tempfile

import pytest


@pytest.fixture
def db(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-pending-')
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    yield database
    database.close()


@pytest.fixture
def library(db):
    import datetime

    from papermeister.models import Folder, Paper, PaperFile, Source
    now = datetime.datetime(2026, 12, 2, 14, 0, tzinfo=datetime.UTC)
    source = Source.create(name='Zotero', source_type='zotero', path='1')
    folder = Folder.create(source=source, name='한지', path='한지', zotero_key='ZKDYL7U7')
    live = Paper.create(title='Go and Jeong 2018', folder=folder)
    trashed_paper = Paper.create(title='Lauriet 1997', folder=folder, trashed_at=now)
    files = {
        'live': PaperFile.create(paper=live, path='go.pdf', status='pending'),
        'file trashed': PaperFile.create(paper=live, path='go-copy.pdf', status='pending', trashed_at=now),
        'paper trashed': PaperFile.create(paper=trashed_paper, path='lauriet.pdf', status='pending'),
        'done': PaperFile.create(paper=live, path='go-old.pdf', status='processed'),
    }
    return folder, files


@pytest.mark.unit
def test_the_cli_leaves_trashed_files_out_of_ocr(library):
    import cli
    folder, files = library
    expected = [files['live'].id]
    assert [pf.id for pf in cli._get_pending_files()] == expected
    assert [pf.id for pf in cli._get_pending_files(collection='ZKDYL7U7')] == expected
    assert [pf.id for pf in cli._get_pending_files(folder_id=folder.id)] == expected


@pytest.mark.unit
def test_live_file_is_neither_a_trashed_file_nor_a_file_of_a_trashed_paper(library):
    from papermeister.models import Paper, PaperFile, live_file
    _, files = library
    picked = {pf.id for pf in PaperFile.select(PaperFile.id).join(Paper).where(live_file())}
    assert picked == {files['live'].id, files['done'].id}


def _cp949_stdout(monkeypatch):
    """What a Windows stdout redirected to a file is: cp949, strict."""
    import io
    import sys
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding='cp949', errors='strict', write_through=True)
    monkeypatch.setattr(sys, 'stdout', stream)
    return raw


def _fake_ocr(monkeypatch, processed):
    from papermeister import ocr, text_extract
    monkeypatch.setattr(ocr, 'ensure_workers_ready', lambda: None)
    monkeypatch.setattr(ocr, 'get_worker_status', lambda: {'idle': 1, 'running': 0})
    monkeypatch.setattr(ocr, 'backend_label', lambda: 'fake OCR')
    monkeypatch.setattr(text_extract, 'process_paper_file', lambda pf, **kw: processed.append(pf.id))


@pytest.mark.unit
def test_a_file_that_fails_before_processing_is_counted_not_dropped(library, monkeypatch, capsys):
    """2026-12-07: of four pending PDFs, `cli.py process` OCR'd two and said
    "2 processed, 0 failed". The header print of the other two
    ('Aktürk et al. - 2027 …') raised on a cp949 stdout, outside the try,
    and `as_completed` dropped the error."""
    import cli
    from papermeister.models import PaperFile
    _, files = library
    umlaut = PaperFile.create(paper=files['live'].paper, path='Aktürk et al. - 2027.pdf', status='pending')
    processed: list[int] = []
    _fake_ocr(monkeypatch, processed)
    raw = _cp949_stdout(monkeypatch)
    cli._run_process([files['live'], umlaut])
    out = raw.getvalue().decode('cp949')
    assert processed == [files['live'].id]
    assert f'FAILED before processing PaperFile {umlaut.id}: UnicodeEncodeError' in out
    assert 'Complete: 1 processed, 1 failed.' in out
    assert PaperFile.get_by_id(umlaut.id).status == 'pending'          # not processed: left for the next run


@pytest.mark.unit
def test_the_cli_writes_utf8_so_such_a_name_prints(library, monkeypatch):
    import cli
    from papermeister.models import PaperFile
    _, files = library
    umlaut = PaperFile.create(paper=files['live'].paper, path='Aktürk et al. - 2027.pdf', status='pending')
    processed: list[int] = []
    _fake_ocr(monkeypatch, processed)
    raw = _cp949_stdout(monkeypatch)
    cli._print_utf8()
    cli._run_process([umlaut])
    import sys
    sys.stdout.flush()
    assert processed == [umlaut.id]
    assert '[1/1] Aktürk et al. - 2027.pdf' in raw.getvalue().decode('utf-8')
