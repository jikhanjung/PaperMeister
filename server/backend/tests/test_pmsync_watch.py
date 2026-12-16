"""PaperMeister Sync watching a source, against a live server: new PDFs go up by
themselves, whole ones only, and nothing is ever taken away by it."""
import shutil

import pytest
import requests

from library.models import Collection, Document, Item, ItemFile
from pmsync import config, sent
from pmsync.client import Server
from pmsync.config import SourceConfig
from pmsync.hashcache import HashCache
from pmsync.sync import sync_source
from pmsync.watch import AGAIN, FOLDER_EVERY, SETTLE, ZOTERO_EVERY, Change, Watcher

from .conftest import make_pdf
from .test_pmsync import papers, pmsync  # noqa: F401 — fixtures
from .test_pmsync_zotero import FakeZotero, att, md5


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def folder(pmsync, papers, clock):  # noqa: F811
    """The folder synced once, and a function that lets time pass and looks."""
    assert pmsync(['add-folder', str(papers), '--name', 'Papers']) == 0
    assert pmsync(['sync']) == 0
    prefs = config.load()
    server, watcher = Server(prefs.server, prefs.user_id), Watcher(config.data_dir() / 'h.sqlite3', max_new=5,
                                                                   clock=clock)

    def look(after: float = 0):
        clock.now += after
        return watcher.tick(server, prefs.sources)[0]
    look.watcher, look.server, look.root, look.cfg = watcher, server, papers, prefs.sources[0]
    return look


def test_a_new_pdf_goes_up_once_it_stands_still(folder):
    assert folder().kind == 'quiet'
    new = folder.root / 'Conodonts' / 'Upper' / 'cho2021.pdf'
    new.parent.mkdir(parents=True)
    new.write_bytes(make_pdf(2, 'cho'))
    assert folder(FOLDER_EVERY).kind == 'waiting'
    look = folder(SETTLE)
    assert (look.kind, look.new, look.report.uploaded) == ('sent', 1, 1)
    item = Item.objects.get(key='Conodonts/Upper/cho2021.pdf')
    assert item.files.get().document is not None
    assert Collection.objects.get(key='Conodonts/Upper').parent.key == 'Conodonts'
    assert Item.objects.filter(removed_at=None).count() == 4         # the others stay
    assert folder(FOLDER_EVERY).kind == 'quiet'


def test_not_before_its_turn(folder, clock):
    folder()
    clock.now += FOLDER_EVERY - 1
    assert folder.watcher.tick(folder.server, [folder.cfg]) == []


def test_a_file_still_arriving_waits(folder):
    folder()
    whole, path = make_pdf(3, 'long'), folder.root / 'long.pdf'
    path.write_bytes(whole[:len(whole) // 2])
    assert folder(FOLDER_EVERY).kind == 'waiting'
    look = folder(SETTLE * 2)                        # stands still, but has no end
    assert (look.kind, look.unready) == ('waiting', ['long.pdf'])
    path.write_bytes(whole)
    assert folder(FOLDER_EVERY).kind == 'waiting'    # changed: the count starts again
    assert folder(SETTLE).kind == 'sent'


def test_what_went_away_or_changed_is_left_for_a_sync(folder, pmsync):  # noqa: F811
    folder()
    shutil.rmtree(folder.root / 'Trilobites')
    (folder.root / 'Brachiopods' / 'park2018.PDF').write_bytes(make_pdf(2, 'park with a longer note'))
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)
    look = folder(SETTLE)
    waiting = [Change('edited', 'Brachiopods/park2018.PDF'), Change('gone', 'Trilobites/Cambrian/kim2020.pdf'),
               Change('gone', 'Trilobites/lee2019.pdf')]
    assert (look.kind, look.new, look.changes) == ('sent', 1, waiting)
    assert folder(FOLDER_EVERY).changes == waiting
    assert Item.objects.filter(removed_at=None).count() == 4 and Document.objects.count() == 4
    assert Collection.objects.filter(removed_at=None, key='Trilobites').exists()

    assert pmsync(['sync']) == 0
    assert Item.objects.filter(removed_at=None).count() == 2
    folder.watcher.look_soon()
    look = folder()
    assert (look.kind, look.changes) == ('quiet', [])


def test_a_moved_file_is_listed_with_where_it_is_now(folder, pmsync):  # noqa: F811
    folder()
    (folder.root / 'Trilobites' / 'lee2019.pdf').rename(folder.root / 'Brachiopods' / 'lee.pdf')
    look = folder(FOLDER_EVERY)
    assert (look.kind, look.changes) == ('waiting', [])         # not called gone in the meantime
    look = folder(SETTLE)
    assert (look.kind, look.report.uploaded) == ('sent', 0)     # the server has those bytes
    assert look.changes == [Change('moved', 'Trilobites/lee2019.pdf', 'Brachiopods/lee.pdf')]


def test_a_file_only_touched_is_no_change_and_is_read_once(folder):
    folder()
    path = folder.root / 'Trilobites' / 'lee2019.pdf'
    path.touch()
    assert folder(FOLDER_EVERY).changes == []
    same_size = path.read_bytes().replace(b'lee', b'LEE')
    path.write_bytes(same_size)
    assert folder(FOLDER_EVERY).changes == [Change('edited', 'Trilobites/lee2019.pdf')]


def test_an_empty_or_missing_folder_takes_nothing_away(folder):
    folder()
    away = folder.root.with_name('elsewhere')
    folder.root.rename(away)
    assert folder(FOLDER_EVERY).kind == 'away'
    folder.root.mkdir()
    look = folder(FOLDER_EVERY * 2)
    assert look.kind == 'quiet' and [c.kind for c in look.changes] == ['gone'] * 3
    assert Item.objects.filter(removed_at=None).count() == 3


def test_many_at_once_wait_for_a_yes(folder):
    folder()
    for i in range(6):
        (folder.root / f'n{i}.pdf').write_bytes(make_pdf(1, f'n{i}'))
    assert folder(FOLDER_EVERY).kind == 'held'
    look = folder(SETTLE)
    assert (look.kind, look.new) == ('held', 6) and Document.objects.count() == 3
    folder.watcher.allow(folder.cfg)
    assert folder().kind == 'sent' and Document.objects.count() == 9
    assert folder(FOLDER_EVERY).kind == 'quiet'
    for i in range(6):
        (folder.root / f'm{i}.pdf').write_bytes(make_pdf(1, f'm{i}'))
    assert folder(FOLDER_EVERY).kind == 'held'       # the yes was for those


def test_a_file_that_fails_goes_later_and_not_every_minute(folder, monkeypatch):
    folder()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)
    tries, put = [], folder.server.put_blob

    def refuse(sha, path):
        tries.append(path.name)
        raise requests.ConnectionError('cut')
    monkeypatch.setattr(folder.server, 'put_blob', refuse)
    look = folder(SETTLE)
    assert look.kind == 'sent' and len(look.report.failed) == 1
    assert folder(FOLDER_EVERY).kind == 'waiting' and tries == ['new.pdf']
    monkeypatch.setattr(folder.server, 'put_blob', put)
    assert folder(AGAIN).report.uploaded == 1
    assert ItemFile.objects.filter(document=None).count() == 0


def test_a_server_out_of_reach_is_tried_less_and_less_often(folder, monkeypatch, clock):
    folder()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    folder(FOLDER_EVERY)

    def cut(*a, **kw):
        raise requests.ConnectionError('no route')
    with monkeypatch.context() as m:
        m.setattr(folder.server, 'snapshot', cut)
        assert folder(SETTLE).kind == 'away'
        assert folder(FOLDER_EVERY).kind == 'away'
        clock.now += FOLDER_EVERY
        assert folder.watcher.tick(folder.server, [folder.cfg]) == []
    assert folder(FOLDER_EVERY).kind == 'sent'


def test_a_source_never_synced_from_here_is_not_guessed_at(folder):
    sent.record_path(folder.server, folder.cfg.server_id).unlink()
    (folder.root / 'new.pdf').write_bytes(make_pdf(1, 'new'))
    assert folder().kind == 'unsynced' and folder(SETTLE).kind == 'unsynced'
    assert Document.objects.count() == 3


def test_zotero_new_items_go_and_nothing_goes_away(pmsync, clock):  # noqa: F811
    prefs, zot = config.load(), FakeZotero()
    server = Server(prefs.server, prefs.user_id)
    cfg = SourceConfig(name='Z', kind='zotero', library_id='1', api_key='k')
    cache = HashCache(config.data_dir() / 'h.sqlite3')
    sync_source(server, cfg, cache, api=zot)
    cache.close()
    watcher = Watcher(config.data_dir() / 'h.sqlite3', clock=clock, zotero_api=lambda _cfg: zot)

    def look():
        clock.now += ZOTERO_EVERY
        return watcher.tick(server, [cfg])[0]
    assert look().kind == 'quiet'
    before, calls = Item.objects.filter(removed_at=None, trashed=False).count(), zot.item_calls
    assert look().kind == 'quiet' and zot.item_calls == calls        # same version: not read

    # One new paper, one whose file Zotero hasn't got yet, and one paper's file thrown away.
    pdf = make_pdf(1, 'brand new')
    zot.lib['P9'] = {'key': 'P9', 'itemType': 'journalArticle', 'title': 'New', 'collections': ['AAAA']}
    zot.lib['X9'] = att('X9', 'P9', pdf)
    zot.files['X9'] = pdf
    zot.lib['P8'] = {'key': 'P8', 'itemType': 'journalArticle', 'title': 'Not up yet', 'collections': []}
    zot.lib['X8'] = att('X8', 'P8', pdf, md5=None)
    zot.trash.add('X2')
    zot.ver += 1
    got = look()
    assert (got.kind, got.new, got.unready) == ('sent', 1, ['Not up yet'])
    assert got.changes == [Change('gone', 'X2.pdf')] == look().changes
    assert Item.objects.get(key='P9').files.get().document.md5 == md5(pdf)
    assert not Item.objects.filter(key='P8').exists()
    assert Item.objects.get(key='P2').files.count() == 1
    assert Item.objects.filter(removed_at=None, trashed=False).count() == before + 1

    late = make_pdf(2, 'late')
    zot.lib['X8'], zot.files['X8'] = att('X8', 'P8', late), late
    zot.ver += 1
    assert look().new == 1 and Item.objects.get(key='P8').files.get().document is not None
    calls = zot.item_calls
    assert look().kind == 'quiet' and zot.item_calls == calls
