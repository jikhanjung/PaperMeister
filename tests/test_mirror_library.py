"""The library copy on a share: what an update copies, keeps, removes and in
what order; that nothing is written in place (a hard-linked older copy keeps
its content); the check; pulling a copy; adopting files already there."""
import json
import os
import sqlite3

import pytest

from scripts import mirror_library as ml


def _db(path, papers=2):
    con = sqlite3.connect(path)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE IF NOT EXISTS paper (id INTEGER PRIMARY KEY, title TEXT, trashed_at TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS paperfile (id INTEGER PRIMARY KEY, trashed_at TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS figure (id INTEGER PRIMARY KEY, dismissed INTEGER)')
    con.execute('DELETE FROM paper')
    con.executemany('INSERT INTO paper (title) VALUES (?)', [(f'p{i}',) for i in range(papers)])
    con.commit()
    con.close()


def _write(root, rel, data: bytes):
    path = os.path.join(root, *rel.split('/'))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return path


@pytest.fixture
def lib(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    _db(str(data / 'papermeister.db'))
    _write(str(data), 'pdf_cache/AAAA1111/a.pdf', b'%PDF-a' * 100)
    _write(str(data), 'pdf_cache/BBBB2222/b.pdf', b'%PDF-b' * 100)
    _write(str(data), 'ocr_json/a.pdf.12345678.json', b'{"pages": []}')
    _write(str(data), 'tmp/scratch.bin', b'not copied')
    _write(str(data), 'preferences.json', b'{"secret": 1}')
    _write(str(data), 'ocr_json/tmpq1w2e3.tmp', b'half written')
    return str(data), str(tmp_path / 'copy')


def _quiet(*a, **k):
    pass


@pytest.mark.unit
def test_the_first_update_copies_the_library_and_only_the_library(lib):
    data, copy = lib
    assert ml.update(data, copy, execute=True, say=_quiet) == 0
    entries = ml.read_manifest(copy)
    assert sorted(entries) == ['ocr_json/a.pdf.12345678.json', 'papermeister.db',
                               'pdf_cache/AAAA1111/a.pdf', 'pdf_cache/BBBB2222/b.pdf']
    assert not os.path.exists(os.path.join(copy, 'tmp'))
    assert not os.path.exists(os.path.join(copy, 'preferences.json'))
    assert not os.path.exists(os.path.join(copy, ml.SYNCING))
    # the DB is one file, checked, and what the manifest and snapshot say
    con = sqlite3.connect(f'file:{os.path.join(copy, "papermeister.db")}?mode=ro', uri=True)
    assert con.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
    assert con.execute('SELECT COUNT(*) FROM paper').fetchone()[0] == 2
    con.close()
    snap = json.load(open(os.path.join(copy, ml.SNAPSHOT)))
    assert snap['db_sha256'] == entries['papermeister.db'].sha256 == ml.sha256_file(os.path.join(copy, 'papermeister.db'))
    assert snap['counts']['paper'] == 2 and snap['files'] == 3
    assert entries['pdf_cache/AAAA1111/a.pdf'].sha256 == ml.sha256_file(os.path.join(data, 'pdf_cache', 'AAAA1111', 'a.pdf'))
    assert ml.check(copy, full=True, say=_quiet) == 0


@pytest.mark.unit
def test_an_update_reads_only_what_changed_and_keeps_what_it_removed(lib, monkeypatch):
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    copied = []
    real = ml.copy_hashed
    monkeypatch.setattr(ml, 'copy_hashed', lambda src, dst, *a: copied.append(os.path.basename(dst)) or real(src, dst, *a))
    ml.update(data, copy, execute=True, say=_quiet)
    assert [c for c in copied if c != 'papermeister.db'] == []          # unchanged: nothing read again

    _write(data, 'pdf_cache/BBBB2222/b.pdf', b'%PDF-b2' * 100)
    os.remove(os.path.join(data, 'ocr_json', 'a.pdf.12345678.json'))
    _write(data, 'pdf_cache/CCCC3333/c.pdf', b'%PDF-c')
    copied.clear()
    ml.update(data, copy, execute=True, say=_quiet)
    assert sorted(c for c in copied if c != 'papermeister.db') == ['b.pdf', 'c.pdf']
    entries = ml.read_manifest(copy)
    assert 'ocr_json/a.pdf.12345678.json' not in entries
    trashed = os.listdir(os.path.join(copy, ml.TRASH))
    assert len(trashed) == 1
    assert os.path.isfile(os.path.join(copy, ml.TRASH, trashed[0], 'ocr_json', 'a.pdf.12345678.json'))
    with open(os.path.join(copy, 'pdf_cache', 'BBBB2222', 'b.pdf'), 'rb') as f:
        assert f.read() == b'%PDF-b2' * 100
    assert ml.check(copy, full=True, say=_quiet) == 0


@pytest.mark.unit
def test_files_go_in_before_the_db_and_removals_and_the_manifest_last(lib, monkeypatch):
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    _write(data, 'pdf_cache/DDDD4444/d.pdf', b'%PDF-d')
    os.remove(os.path.join(data, 'pdf_cache', 'AAAA1111', 'a.pdf'))
    _db(os.path.join(data, 'papermeister.db'), papers=5)
    steps = []
    real_copy, real_swap, real_trash, real_manifest = ml.copy_hashed, ml.swap_db, ml.trash, ml.write_manifest

    def counting_copy(src, dst, *a):
        steps.append('file' if not dst.endswith('papermeister.db') else 'db-copy')
        return real_copy(src, dst, *a)
    monkeypatch.setattr(ml, 'copy_hashed', counting_copy)
    monkeypatch.setattr(ml, 'swap_db', lambda *a: steps.append('db') or real_swap(*a))
    monkeypatch.setattr(ml, 'trash', lambda *a: steps.append('trash') or real_trash(*a))
    monkeypatch.setattr(ml, 'write_manifest', lambda *a: steps.append('manifest') or real_manifest(*a))
    ml.update(data, copy, execute=True, say=_quiet)
    order = [s for s in steps if s != 'db-copy']
    assert order == ['file', 'db', 'trash', 'manifest']
    history = os.listdir(os.path.join(copy, ml.DB_HISTORY))
    assert len(history) == 1                                              # the DB before, kept once


@pytest.mark.unit
def test_nothing_is_written_in_place_so_a_hard_linked_older_copy_keeps_its_content(lib, tmp_path):
    """The home copy's pdf_cache is hard-linked from an older copy; writing into
    a linked file would change the older copy too (pm - m710q, 2026-11-29)."""
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    older = tmp_path / 'older-b.pdf'
    os.link(os.path.join(copy, 'pdf_cache', 'BBBB2222', 'b.pdf'), older)
    assert os.stat(older).st_nlink == 2
    _write(data, 'pdf_cache/BBBB2222/b.pdf', b'%PDF-new' * 100)
    ml.update(data, copy, execute=True, say=_quiet)
    with open(older, 'rb') as f:
        assert f.read() == b'%PDF-b' * 100                                # untouched
    with open(os.path.join(copy, 'pdf_cache', 'BBBB2222', 'b.pdf'), 'rb') as f:
        assert f.read() == b'%PDF-new' * 100
    assert os.stat(older).st_nlink == 1                                   # the link was broken, not written through


@pytest.mark.unit
def test_the_check_finds_a_missing_a_cut_and_a_changed_file(lib):
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    assert ml.check(copy, full=False, say=_quiet) == 0
    path = os.path.join(copy, 'pdf_cache', 'AAAA1111', 'a.pdf')
    with open(path, 'r+b') as f:                       # same size, other bytes
        f.write(b'X')
    assert ml.check(copy, full=False, say=_quiet) == 0  # sizes alone do not see it
    assert ml.check(copy, full=True, say=_quiet) == 1
    os.remove(path)
    assert ml.check(copy, full=False, say=_quiet) == 1


@pytest.mark.unit
def test_an_update_waits_while_the_figure_queue_holds_its_lock(lib):
    data, copy = lib
    held = ml.QueueLock(os.path.join(data, 'figure_queue.lock'))
    assert held.acquire()
    try:
        assert ml.update(data, copy, execute=True, say=_quiet) == 1
        assert not os.path.exists(os.path.join(copy, ml.MANIFEST))
    finally:
        held.release()
    assert ml.update(data, copy, execute=True, say=_quiet) == 0


@pytest.mark.unit
def test_a_dry_run_writes_nothing(lib):
    data, copy = lib
    assert ml.update(data, copy, execute=False, say=_quiet) == 0
    assert not os.path.exists(copy)


@pytest.mark.unit
def test_a_pulled_copy_matches_and_a_second_pull_copies_nothing(lib, tmp_path, monkeypatch):
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    local = str(tmp_path / 'local')
    assert ml.pull(copy, local, execute=True, say=_quiet) == 0
    assert ml.check(local, full=True, say=_quiet) == 0
    assert ml.sha256_file(os.path.join(local, 'papermeister.db')) == ml.read_manifest(copy)['papermeister.db'].sha256
    copied = []
    real = ml.copy_hashed
    monkeypatch.setattr(ml, 'copy_hashed', lambda src, dst, *a: copied.append(dst) or real(src, dst, *a))
    ml.pull(copy, local, execute=True, say=_quiet)
    assert [c for c in copied if not c.endswith(ml.SNAPSHOT)] == []


@pytest.mark.unit
def test_files_already_there_are_adopted_and_not_sent_again(lib, tmp_path, monkeypatch):
    data, copy = lib
    ml.update(data, copy, execute=True, say=_quiet)
    # another machine already holds one of the PDFs, in the same layout
    home = str(tmp_path / 'home')
    _write(home, 'pdf_cache/AAAA1111/a.pdf', open(os.path.join(data, 'pdf_cache', 'AAAA1111', 'a.pdf'), 'rb').read())
    assert ml.adopt(home, execute=True, say=_quiet) == 0
    copied = []
    real = ml.copy_hashed
    monkeypatch.setattr(ml, 'copy_hashed', lambda src, dst, *a: copied.append(os.path.basename(dst)) or real(src, dst, *a))
    ml.pull(copy, home, execute=True, say=_quiet)
    names = [c for c in copied if c not in (ml.SNAPSHOT,)]
    assert 'a.pdf' not in names and 'b.pdf' in names
    assert ml.check(home, full=True, say=_quiet) == 0
