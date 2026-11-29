"""The lab copy carried home through a relay, here a local folder: packages
split by size with the DB and removals only in the last, a basis that must
match, one package at a time, nothing written into an existing file."""
import json
import os
import sqlite3

import pytest

from scripts import mirror_library as ml
from scripts import mirror_relay as mr


def _db(path, papers):
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE IF NOT EXISTS paper (id INTEGER PRIMARY KEY, title TEXT, trashed_at TEXT)')
    con.execute('DELETE FROM paper')
    con.executemany('INSERT INTO paper (title) VALUES (?)', [(f'p{i}',) for i in range(papers)])
    con.commit()
    con.close()


def _write(root, rel, data: bytes):
    path = os.path.join(root, *rel.split('/'))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def _quiet(*a, **k):
    pass


@pytest.fixture
def lab(tmp_path):
    """A library, its lab copy, a relay folder and an empty home."""
    data = str(tmp_path / 'data')
    os.makedirs(data)
    _db(os.path.join(data, 'papermeister.db'), 3)
    for i in range(6):
        _write(data, f'pdf_cache/K{i}/p{i}.pdf', bytes([65 + i]) * 1000)
    _write(data, 'ocr_json/p0.pdf.0000aaaa.json', b'{"pages": []}')
    copy = str(tmp_path / 'lab')
    ml.update(data, copy, execute=True, say=_quiet)
    relay = mr.FolderRelay(str(tmp_path / 'relay'))
    return data, copy, relay, str(tmp_path / 'home')


def _cycle(copy, relay, home, **kw):
    """Send and receive until the home copy has taken the last package."""
    for _ in range(20):
        assert mr.send(copy, relay, execute=True, say=_quiet, **kw) == 0
        if not relay.listdir('outbox'):
            return
        assert mr.receive(home, relay, execute=True, say=_quiet) == 0
    raise AssertionError('never finished')


@pytest.mark.unit
def test_the_home_copy_ends_up_the_same_as_the_lab_copy(lab):
    data, copy, relay, home = lab
    _cycle(copy, relay, home)
    assert ml.check(home, full=True, say=_quiet) == 0
    lab_m, home_m = ml.read_manifest(copy), ml.read_manifest(home)
    assert {p: e.sha256 for p, e in lab_m.items()} == {p: e.sha256 for p, e in home_m.items()}
    assert relay.listdir('outbox') == []
    assert json.loads(relay.read('home/ACK.json'))['db_sha256'] == lab_m['papermeister.db'].sha256
    assert not os.path.exists(os.path.join(home, ml.SYNCING))
    assert not os.path.exists(os.path.join(home, '.incoming'))     # nothing left behind (2026-11-29)
    assert json.load(open(os.path.join(home, ml.SNAPSHOT)))['db_sha256'] == lab_m['papermeister.db'].sha256


@pytest.mark.unit
def test_packages_are_split_and_the_db_comes_only_with_the_last(lab):
    data, copy, relay, home = lab
    seen = []
    for _ in range(20):
        mr.send(copy, relay, execute=True, say=_quiet, package_max=2500, part_max=1200)
        waiting = relay.listdir('outbox')
        if not waiting:
            break
        body = json.loads(relay.read(f'outbox/{waiting[0]}/PACKAGE.json'))
        seen.append((len(body['files']), len(body['parts']), body['db'] is not None, body['final']))
        mr.receive(home, relay, execute=True, say=_quiet)
        # until the last package, the home copy has no DB that could name a missing file
        assert os.path.isfile(os.path.join(home, 'papermeister.db')) == body['final']
    assert len(seen) >= 3 and all(not db for _, _, db, final in seen[:-1]) and seen[-1][2] and seen[-1][3]
    assert any(parts > 1 for _, parts, _, _ in seen)
    assert ml.check(home, full=True, say=_quiet) == 0


@pytest.mark.unit
def test_one_package_at_a_time_and_only_on_its_own_basis(lab):
    data, copy, relay, home = lab
    mr.send(copy, relay, execute=True, say=_quiet, package_max=2500)
    first = relay.listdir('outbox')
    mr.send(copy, relay, execute=True, say=_quiet, package_max=2500)
    assert relay.listdir('outbox') == first                       # nothing more while one waits
    # a home copy at another basis does not take it
    os.makedirs(home)
    with open(os.path.join(home, 'RELAY_ACK.json'), 'w') as f:
        json.dump({'package': 'someone-else'}, f)
    assert mr.receive(home, relay, execute=True, say=_quiet) == 1
    assert relay.listdir('outbox') == first


@pytest.mark.unit
def test_changes_and_removals_follow_and_a_hard_linked_older_copy_keeps_its_content(lab, tmp_path):
    data, copy, relay, home = lab
    _cycle(copy, relay, home)
    older = str(tmp_path / 'older-p1.pdf')
    os.link(os.path.join(home, 'pdf_cache', 'K1', 'p1.pdf'), older)
    _write(data, 'pdf_cache/K1/p1.pdf', b'changed' * 100)
    os.remove(os.path.join(data, 'pdf_cache', 'K2', 'p2.pdf'))
    _db(os.path.join(data, 'papermeister.db'), 9)
    ml.update(data, copy, execute=True, say=_quiet)
    _cycle(copy, relay, home)
    with open(older, 'rb') as f:
        assert f.read() == bytes([66]) * 1000                     # untouched
    with open(os.path.join(home, 'pdf_cache', 'K1', 'p1.pdf'), 'rb') as f:
        assert f.read() == b'changed' * 100
    assert not os.path.exists(os.path.join(home, 'pdf_cache', 'K2', 'p2.pdf'))
    assert ml.check(home, full=True, say=_quiet) == 0
    con = sqlite3.connect(os.path.join(home, 'papermeister.db'))
    assert con.execute('SELECT COUNT(*) FROM paper').fetchone()[0] == 9
    con.close()


@pytest.mark.unit
def test_files_the_home_side_already_has_are_not_sent(lab):
    data, copy, relay, home = lab
    for i in range(4):                                             # home already holds four of the PDFs
        _write(home, f'pdf_cache/K{i}/p{i}.pdf', bytes([65 + i]) * 1000)
    ml.adopt(home, execute=True, say=_quiet)
    relay.prepare()
    relay.write('home/MANIFEST.tsv', open(os.path.join(home, ml.MANIFEST), 'rb').read())
    mr.send(copy, relay, execute=True, say=_quiet)
    body = json.loads(relay.read(f'outbox/{relay.listdir("outbox")[0]}/PACKAGE.json'))
    assert sorted(body['files']) == ['ocr_json/p0.pdf.0000aaaa.json', 'pdf_cache/K4/p4.pdf', 'pdf_cache/K5/p5.pdf']
    mr.receive(home, relay, execute=True, say=_quiet)
    assert ml.check(home, full=True, say=_quiet) == 0
