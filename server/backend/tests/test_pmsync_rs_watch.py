"""The Rust PaperMeister Sync watching a source (devlog 20261221_P01, R3), against a live
server: the cases of test_pmsync_watch.py, run through `pmsync watch` driven a step at a
time on a clock of the test's own (PMSYNC_WATCH_STEPS), and `pmsync watch` as people run it.

Where the Python tests break the client (`put_blob`, `snapshot` raising), these break the
server instead — it answers 503 — since the client is another program.

Runs when PMSYNC_RS_BIN names the built program; skipped otherwise."""
import json
import os
import shutil
import subprocess
import time

import pytest
from rest_framework.response import Response

from library import api
from library.models import Collection, Document, Item, ItemFile
from pmsync import config, sent
from pmsync.client import Server
from pmsync.config import SourceConfig
from pmsync.hashcache import HashCache
from pmsync.sync import sync_source
from pmsync.watch import AGAIN, FOLDER_EVERY, SETTLE, ZOTERO_EVERY

from .conftest import make_pdf
from .test_pmsync_rs import BIN, env, logged_in, papers, rs  # noqa: F401 — fixtures
from .test_pmsync_rs_zotero import WebZotero
from .test_pmsync_zotero import FakeZotero, att, md5

pytestmark = pytest.mark.skipif(not BIN, reason='PMSYNC_RS_BIN: no Rust pmsync built')


class Steps:
    """`pmsync watch` under the test's hand: `look(after)` moves its clock on and ticks."""

    def __init__(self, *argv, **extra_env):
        self.proc = subprocess.Popen([BIN, 'watch', *argv], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True,
                                     env={**os.environ, 'PMSYNC_WATCH_STEPS': '1', **extra_env})

    def ask(self, line):
        self.proc.stdin.write(line + '\n')
        self.proc.stdin.flush()
        answer = self.proc.stdout.readline()
        assert answer, self.proc.stderr.read()
        return json.loads(answer)

    def tick(self, after: float = 0) -> list[dict]:
        return self.ask(f'tick {after}')

    def __call__(self, after: float = 0) -> dict:
        looks = self.tick(after)
        assert len(looks) == 1, looks
        return looks[0]

    def close(self):
        self.proc.stdin.close()
        assert self.proc.wait(timeout=30) == 0


def changes(look):
    return [(c['kind'], c['name'], c['to']) for c in look['changes']]


@pytest.fixture
def folder(logged_in, papers):  # noqa: F811
    """The folder synced once, and its watcher (max_new 5)."""
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    look = Steps('--max-new', '5')
    look.root, look.server = papers, Server(logged_in.url, 'alice')
    look.cfg = config.load().sources[0]
    yield look
    look.close()


def test_a_new_pdf_goes_up_once_it_stands_still(folder):
    assert folder()['kind'] == 'quiet'
    new = folder.root / 'Conodonts' / 'Upper' / 'cho2021.pdf'
    new.parent.mkdir(parents=True)
    new.write_bytes(make_pdf(2, 'cho'))
    assert folder(FOLDER_EVERY)['kind'] == 'waiting'
    look = folder(SETTLE)
    assert (look['kind'], look['new'], look['report']['uploaded']) == ('sent', 1, 1)
    assert look['text'] == '1 new PDFs, uploaded 1 (0.0 MB)'
    item = Item.objects.get(key='Conodonts/Upper/cho2021.pdf')
    assert item.files.get().document is not None
    assert Collection.objects.get(key='Conodonts/Upper').parent.key == 'Conodonts'
    assert Item.objects.filter(removed_at=None).count() == 4         # the others stay
    assert folder(FOLDER_EVERY)['kind'] == 'quiet'


def test_not_before_its_turn(folder):
    folder()
    assert folder.tick(FOLDER_EVERY - 1) == []


def test_a_file_still_arriving_waits(folder):
    folder()
    whole, path = make_pdf(3, 'long'), folder.root / 'long.pdf'
    path.write_bytes(whole[:len(whole) // 2])
    assert folder(FOLDER_EVERY)['kind'] == 'waiting'
    look = folder(SETTLE * 2)                        # stands still, but has no end
    assert (look['kind'], look['unready']) == ('waiting', ['long.pdf'])
    assert look['text'] == '1 not complete yet: long.pdf'
    time.sleep(0.01)                                 # a modification time of its own
    path.write_bytes(whole)
    assert folder(FOLDER_EVERY)['kind'] == 'waiting'    # changed: the count starts again
    assert folder(SETTLE)['kind'] == 'sent'


def test_what_went_away_or_changed_is_left_for_a_sync(folder):
    folder()
    shutil.rmtree(folder.root / 'Trilobites')
    (folder.root / 'Brachiopods' / 'park2018.PDF').write_bytes(make_pdf(2, 'park with a longer note'))
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)
    look = folder(SETTLE)
    waiting = [('edited', 'Brachiopods/park2018.PDF', ''), ('gone', 'Trilobites/Cambrian/kim2020.pdf', ''),
               ('gone', 'Trilobites/lee2019.pdf', '')]
    assert (look['kind'], look['new'], changes(look)) == ('sent', 1, waiting)
    look = folder(FOLDER_EVERY)
    assert changes(look) == waiting
    assert look['text'] == ('3 files gone, moved or edited since they were sent: run `sync` to tell the server'
                            '\n  edited: Brachiopods/park2018.PDF\n  gone: Trilobites/Cambrian/kim2020.pdf'
                            '\n  gone: Trilobites/lee2019.pdf')
    assert Item.objects.filter(removed_at=None).count() == 4 and Document.objects.count() == 4
    assert Collection.objects.filter(removed_at=None, key='Trilobites').exists()

    rs('sync')
    assert Item.objects.filter(removed_at=None).count() == 2
    assert folder.ask('soon') == 'ok'
    look = folder()
    assert (look['kind'], look['changes']) == ('quiet', [])


def test_a_moved_file_is_listed_with_where_it_is_now(folder):
    folder()
    (folder.root / 'Trilobites' / 'lee2019.pdf').rename(folder.root / 'Brachiopods' / 'lee.pdf')
    look = folder(FOLDER_EVERY)
    assert (look['kind'], look['changes']) == ('waiting', [])       # not called gone in the meantime
    look = folder(SETTLE)
    assert (look['kind'], look['report']['uploaded']) == ('sent', 0)    # the server has those bytes
    assert changes(look) == [('moved', 'Trilobites/lee2019.pdf', 'Brachiopods/lee.pdf')]


def test_a_file_only_touched_is_no_change_and_is_read_once(folder):
    folder()
    path = folder.root / 'Trilobites' / 'lee2019.pdf'
    path.touch()
    assert folder(FOLDER_EVERY)['changes'] == []
    path.write_bytes(path.read_bytes().replace(b'lee', b'LEE'))
    assert changes(folder(FOLDER_EVERY)) == [('edited', 'Trilobites/lee2019.pdf', '')]


def test_an_empty_or_missing_folder_takes_nothing_away(folder):
    folder()
    away = folder.root.with_name('elsewhere')
    folder.root.rename(away)
    look = folder(FOLDER_EVERY)
    assert look['kind'] == 'away' and look['text'].startswith('cannot be reached, trying again: FileNotFoundError')
    folder.root.mkdir()
    look = folder(FOLDER_EVERY * 2)
    assert look['kind'] == 'quiet' and [c['kind'] for c in look['changes']] == ['gone'] * 3
    assert Item.objects.filter(removed_at=None).count() == 3


def test_many_at_once_wait_for_a_yes(folder):
    folder()
    for i in range(6):
        (folder.root / f'n{i}.pdf').write_bytes(make_pdf(1, f'n{i}'))
    assert folder(FOLDER_EVERY)['kind'] == 'held'
    look = folder(SETTLE)
    assert (look['kind'], look['new']) == ('held', 6) and Document.objects.count() == 3
    assert look['text'] == '6 new PDFs at once: held. Run `sync`, or `watch` with a larger --max-new (0: no limit)'
    assert folder.ask('allow Papers') == 'ok'
    assert folder()['kind'] == 'sent' and Document.objects.count() == 9
    assert folder(FOLDER_EVERY)['kind'] == 'quiet'
    for i in range(6):
        (folder.root / f'm{i}.pdf').write_bytes(make_pdf(1, f'm{i}'))
    assert folder(FOLDER_EVERY)['kind'] == 'held'       # the yes was for those


def _down(*a, **kw):
    return Response({'detail': 'down for a moment'}, status=503)


def test_a_file_that_fails_goes_later_and_not_every_minute(folder, monkeypatch):
    folder()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)
    tries, put = [], api.BlobView.put

    def refuse(self, request, sha256):
        tries.append(sha256)
        return _down()
    monkeypatch.setattr(api.BlobView, 'put', refuse)
    look = folder(SETTLE)
    assert look['kind'] == 'sent' and len(look['report']['failed']) == 1
    assert look['text'].startswith('1 new PDFs, uploaded 0 (0.0 MB), 1 failed (tried again later): new.pdf: 503')
    assert folder(FOLDER_EVERY)['kind'] == 'waiting' and len(tries) == 1
    monkeypatch.setattr(api.BlobView, 'put', put)
    assert folder(AGAIN)['report']['uploaded'] == 1
    assert ItemFile.objects.filter(document=None).count() == 0


def test_a_server_out_of_reach_is_tried_less_and_less_often(folder, monkeypatch):
    folder()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)
    with monkeypatch.context() as m:
        m.setattr(api.SnapshotView, 'put', lambda self, request, source_id: _down())
        assert folder(SETTLE)['kind'] == 'away'
        assert folder(FOLDER_EVERY)['kind'] == 'away'
        assert folder.tick(FOLDER_EVERY) == []
    assert folder(FOLDER_EVERY)['kind'] == 'sent'


def test_a_source_never_synced_from_here_is_not_guessed_at(folder):
    sent.record_path(folder.server, folder.cfg.server_id).unlink()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    look = folder()
    assert look['kind'] == 'unsynced' and folder(SETTLE)['kind'] == 'unsynced'
    assert look['text'] == 'not synced from here yet: run `sync` once, then new PDFs go by themselves'
    assert Document.objects.count() == 3


def test_zotero_new_items_go_and_nothing_goes_away(logged_in, tmp_path):  # noqa: F811
    zot = FakeZotero()
    cfg = SourceConfig(name='Z', kind='zotero', library_id='1', api_key='k')
    cache = HashCache(tmp_path / 'cache' / 'hashes.sqlite3')
    sync_source(Server(logged_in.url, 'alice'), cfg, cache, api=zot)       # synced once (Python 0.5)
    cache.close()
    prefs = config.load()
    prefs.sources = [cfg]
    config.save(prefs)
    web = WebZotero(zot)
    look = Steps(PMSYNC_ZOTERO_API=web.url)
    try:
        assert look(ZOTERO_EVERY)['kind'] == 'quiet'
        before = Item.objects.filter(removed_at=None, trashed=False).count()
        web.requests.clear()
        assert look(ZOTERO_EVERY)['kind'] == 'quiet' and web.item_pages() == []      # same version: not read

        # One new paper, one whose file Zotero hasn't got yet, and one paper's file thrown away.
        pdf = make_pdf(1, 'brand new')
        zot.lib['P9'] = {'key': 'P9', 'itemType': 'journalArticle', 'title': 'New', 'collections': ['AAAA']}
        zot.lib['X9'] = att('X9', 'P9', pdf)
        zot.files['X9'] = pdf
        zot.lib['P8'] = {'key': 'P8', 'itemType': 'journalArticle', 'title': 'Not up yet', 'collections': []}
        zot.lib['X8'] = att('X8', 'P8', pdf, md5=None)
        zot.trash.add('X2')
        zot.ver += 1
        got = look(ZOTERO_EVERY)
        assert (got['kind'], got['new'], got['unready']) == ('sent', 1, ['Not up yet'])
        assert changes(got) == [('gone', 'X2.pdf', '')] == changes(look(ZOTERO_EVERY))
        assert Item.objects.get(key='P9').files.get().document.md5 == md5(pdf)
        assert not Item.objects.filter(key='P8').exists()
        assert Item.objects.get(key='P2').files.count() == 1
        assert Item.objects.filter(removed_at=None, trashed=False).count() == before + 1

        late = make_pdf(2, 'late')
        zot.lib['X8'], zot.files['X8'] = att('X8', 'P8', late), late
        zot.ver += 1
        assert look(ZOTERO_EVERY)['new'] == 1 and Item.objects.get(key='P8').files.get().document is not None
        web.requests.clear()
        assert look(ZOTERO_EVERY)['kind'] == 'quiet' and web.item_pages() == []
    finally:
        look.close()
        web.close()


# ── `pmsync watch` as people run it ──────────────────────────────────────────────────────

def test_watch_says_what_it_watches_and_keeps_going(logged_in, papers):  # noqa: F811
    rs('add-folder', str(papers), '--name', 'Papers')
    rs('sync')
    proc = subprocess.Popen([BIN, 'watch', '--every', '1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline() == 'watching Papers (Ctrl-C to stop)\n'
        time.sleep(1.5)
        assert proc.poll() is None
    finally:
        proc.terminate()
        proc.communicate(timeout=30)


def test_verbose_prints_each_request(logged_in, papers):  # noqa: F811
    rs('add-folder', str(papers), '--name', 'Papers')
    err = rs('-v', 'sync').stderr
    lines = [ln for ln in err.splitlines() if ln.startswith(('GET ', 'POST ', 'PUT '))]
    assert any(ln.startswith(f'POST {logged_in.url}/api/v1/sources ') and ' 201 ' in ln for ln in lines), err
    assert any('/api/v1/sources/' in ln and '/snapshot 200 ' in ln for ln in lines), err
    assert sum(1 for ln in lines if '/api/v1/blobs/' in ln and ln.startswith('PUT ')) == 3
    assert all(ln.endswith(' s') for ln in lines)
    assert 'alice' not in ' '.join(lines)                    # headers are not printed


# ── files that are no PDF (0.7.1): all of them told, at once, once ───────────────────────

BLOCKED = b'<html><body>This site is blocked.</body></html>'


def _problems():
    """What the program keeps of the files it could not send."""
    return [p for f in (config.data_dir() / 'problems').glob('*.json') for p in json.loads(f.read_text())]


def test_a_sync_sends_the_good_and_names_every_bad_file(logged_in, papers, monkeypatch):  # noqa: F811
    for name in ('bad1.pdf', 'bad2.pdf', 'Trilobites/bad3.pdf'):
        (papers / name).write_bytes(BLOCKED)                    # the same bytes under three names
    (papers / 'empty.pdf').write_bytes(b'')
    sent_up, put = [], api.BlobView.put

    def spy(self, request, sha256):
        sent_up.append(sha256)
        return put(self, request, sha256)
    monkeypatch.setattr(api.BlobView, 'put', spy)
    rs('add-folder', str(papers), '--name', 'Papers')
    proc = rs('sync', ok=False)
    assert proc.returncode == 1 and 'uploaded 3' in proc.stdout and ', 4 not PDFs' in proc.stdout
    assert 'failed' not in proc.stdout
    for name in ('bad1.pdf', 'bad2.pdf', 'bad3.pdf'):
        assert f'{name}: not a PDF (HTML' in proc.stderr
    assert len(sent_up) == 3                                    # not one bad byte went up
    assert sorted((p['item'], p['kind']) for p in _problems()) == [
        ('Trilobites/bad3.pdf', 'html'), ('bad1.pdf', 'html'), ('bad2.pdf', 'html'), ('empty.pdf', 'empty')]

    # Fixed: it goes, and leaves the list; the others stay on it.
    (papers / 'bad2.pdf').write_bytes(make_pdf(1, 'mended'))
    assert 'uploaded 1' in rs('sync', ok=False).stdout
    assert 'bad2.pdf' not in {p['item'] for p in _problems()} and len(_problems()) == 3


def test_a_failed_upload_names_every_file_with_those_bytes(logged_in, papers, monkeypatch):  # noqa: F811
    same = make_pdf(1, 'twice')
    (papers / 'one.pdf').write_bytes(same)
    (papers / 'two.pdf').write_bytes(same)
    monkeypatch.setattr(api.BlobView, 'put', lambda self, request, sha256: _down())
    rs('add-folder', str(papers), '--name', 'Papers')
    proc = rs('sync', ok=False)
    assert ', 5 failed' in proc.stdout                          # files, not the 4 contents
    assert 'one.pdf: 503' in proc.stderr and 'two.pdf: 503' in proc.stderr


def test_the_watcher_tells_of_a_bad_file_once(folder):
    folder()
    (folder.root / 'blocked.pdf').write_bytes(BLOCKED)
    (folder.root / 'good.pdf').write_bytes(make_pdf(1, 'good'))
    (folder.root / 'copying.pdf').write_bytes(b'\0' * 4096)     # room reserved, nothing in it yet
    folder(FOLDER_EVERY)
    look = folder(SETTLE)
    assert (look['kind'], look['new'], look['refused'], look['unready']) == (
        'sent', 1, ['blocked.pdf'], ['copying.pdf'])
    os.remove(folder.root / 'copying.pdf')
    look = folder(FOLDER_EVERY)
    assert (look['kind'], look['new'], look['refused']) == ('quiet', 0, [])
    folder.close()

    # The next run knows it too.
    again = Steps('--max-new', '5')
    try:
        assert (lambda x: (x['kind'], x['new'], x['refused']))(again()) == ('quiet', 0, [])
        time.sleep(0.01)
        (folder.root / 'blocked.pdf').write_bytes(make_pdf(1, 'mended'))
        assert again(FOLDER_EVERY)['new'] == 1
        assert again(SETTLE)['report']['uploaded'] == 1 and _problems() == []
    finally:
        folder.proc = again.proc                                # the fixture closes this one


def test_zotero_block_pages_are_told_once_and_not_asked_for_again(logged_in, tmp_path):  # noqa: F811
    zot, zdir = FakeZotero(), tmp_path / 'Zotero'
    cfg = SourceConfig(name='Z', kind='zotero', library_id='1', api_key='k', zotero_dir=str(zdir))
    cache = HashCache(tmp_path / 'cache' / 'hashes.sqlite3')
    sync_source(Server(logged_in.url, 'alice'), cfg, cache, api=zot)
    cache.close()
    prefs = config.load()
    prefs.sources = [cfg]
    config.save(prefs)

    def add(n, content):
        zot.lib[f'P{n}'] = {'key': f'P{n}', 'itemType': 'journalArticle', 'title': f'T{n}', 'collections': []}
        zot.lib[f'X{n}'], zot.files[f'X{n}'] = att(f'X{n}', f'P{n}', content), content
        at = zdir / 'storage' / f'X{n}' / zot.lib[f'X{n}']['filename']
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_bytes(content)
        zot.ver += 1
    for n in (71, 72, 73):
        add(n, BLOCKED)
    add(74, make_pdf(1, 'good'))
    web = WebZotero(zot)
    look = Steps(PMSYNC_ZOTERO_API=web.url)
    try:
        got = look(ZOTERO_EVERY)
        report = got['report']
        assert (got['kind'], got['new'], report['uploaded'], report['failed']) == ('sent', 4, 1, [])
        assert len(report['not_pdf']) == 3 and got['text'] == '4 new PDFs, uploaded 1 (0.0 MB), 3 not PDFs, left out'
        assert {(p['item'], p['key'], p['kind']) for p in _problems()} == {
            (f'P{n}', f'X{n}', 'html') for n in (71, 72, 73)}
        web.requests.clear()
        assert look(ZOTERO_EVERY)['kind'] == 'quiet' and web.item_pages() == []     # nothing left to try
        add(72, make_pdf(1, 'mended'))
        got = look(ZOTERO_EVERY)
        assert (got['kind'], got['new'], got['report']['uploaded']) == ('sent', 1, 1)
        assert {p['item'] for p in _problems()} == {'P71', 'P73'}
    finally:
        look.close()
        web.close()
