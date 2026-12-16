"""PaperMeister Sync — the window (devlog 20261207_P01, "동기화 클라이언트").

Server address and user ID with [확인] (asks the server whether the ID is
registered); the sources with their last sync; [지금 동기화] with a progress line
and a log. The sync runs on a worker thread. A source the server refuses because
the snapshot would remove most of it is asked about afterwards, and sent again
with allow_mass_removal only if the user says so.

With [새 PDF 지켜보기] on, a Watcher (pmsync.watch) looks at the sources on a thread of
its own and new PDFs go up by themselves; closing the window then leaves it in the tray.
The watcher only adds: what went away or changed waits for [지금 동기화]. A second start
shows the window of the first (one watcher, one tray icon).

Same settings and caches as the CLI (pmsync.config); either can be used.
"""
import getpass
import hashlib
import os
from datetime import datetime
from pathlib import Path

import requests
from PyQt6.QtCore import QObject, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSystemTrayIcon,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, autostart, config, i18n, sent, update
from .client import Server, ServerError
from .hashcache import HashCache
from .i18n import T
from .sync import sync_source
from .watch import Look, Watcher

UPDATE_CHECK_MS = 6 * 3600 * 1000
WATCH_TICK_MS = 15_000      # the watcher itself knows whose turn it is


def kind_label(kind: str) -> str:
    return {'directory': T('폴더'), 'zotero': 'Zotero'}.get(kind, kind)


def describe(src: config.SourceConfig) -> str:
    if src.kind == 'directory':
        return src.path
    where = f'library {src.library_id}'
    if src.collections:
        where += ' · ' + ', '.join(src.collections)
    return where


def short_time(iso: str | None) -> str:
    if not iso:
        return '—'
    try:
        return datetime.fromisoformat(iso).astimezone().strftime('%m-%d %H:%M')
    except ValueError:
        return iso


class SyncWorker(QObject):
    """Syncs the given sources one after another, off the GUI thread."""

    line = pyqtSignal(str)
    status = pyqtSignal(str)
    refused = pyqtSignal(str, int, int)     # source name, would remove, live — the mass-removal guard
    done = pyqtSignal(bool)                 # True when every source went through

    def __init__(self, server, sources, sync_fn, cache_path: Path, allow: set[str]):
        super().__init__()
        self.server, self.sources, self.sync_fn = server, sources, sync_fn
        self.cache_path, self.allow = cache_path, allow

    def run(self):
        ok = True
        cache = HashCache(self.cache_path)
        try:
            for src in self.sources:
                self.line.emit(f'— {src.name}')
                try:
                    r = self.sync_fn(self.server, src, cache, allow_mass_removal=src.name in self.allow,
                                     progress=lambda stage, _source=src.name, **i: self._progress(_source, stage, i))
                except ServerError as exc:
                    if exc.code == 'mass_removal':
                        self.refused.emit(src.name, exc.body.get('removing', 0), exc.body.get('live', 0))
                        self.line.emit(T('  멈춤: 항목 {live}개 중 {removing}개를 지우는 동기화',
                                                         live=exc.body.get('live'), removing=exc.body.get('removing')))
                    else:
                        self.line.emit('  ' + T('서버 오류: {error}', error=exc))
                    ok = False
                    continue
                except (OSError, ValueError, requests.RequestException) as exc:
                    self.line.emit(T('  실패: {error}', error=exc))
                    ok = False
                    continue
                except Exception as exc:  # noqa: BLE001 — PyQt aborts the whole app on an exception escaping a slot
                    self.line.emit(T('  예상하지 못한 오류: {error}', error=f'{type(exc).__name__}: {exc}'))
                    ok = False
                    continue
                it = r.summary['items']
                self.line.emit(T('  항목 {items} (+{added} ~{updated} -{removed}), 올림 {uploaded} ({mb} MB)',
                                 items=r.items, added=it['added'], updated=it['updated'], removed=it['removed'],
                                 uploaded=r.uploaded, mb=f'{r.upload_bytes / 1e6:.1f}')
                               + (T(', 실패 {n}', n=len(r.failed)) if r.failed else '')
                               + (T(', 여기에 없음 {n}', n=len(r.not_local)) if r.not_local else ''))
                for f in r.failed + r.skipped:
                    self.line.emit(f'    {f}')
                ok = ok and not r.failed
        finally:
            cache.close()
            self.done.emit(ok)

    def _progress(self, name, stage, info):
        try:
            line, status = progress_text(name, stage, info)
        except Exception:  # noqa: BLE001 — a progress line must never stop a sync
            return
        if line:
            self.line.emit(line)
        if status:
            self.status.emit(status)


class WatchWorker(QObject):
    """One tick of the watcher, off the GUI thread."""

    status = pyqtSignal(str)
    looked = pyqtSignal(object)     # list[Look]

    def __init__(self, watcher, server, sources):
        super().__init__()
        self.watcher, self.server, self.sources = watcher, server, sources

    def run(self):
        looks = []
        try:
            looks = self.watcher.tick(self.server, self.sources, progress=self._progress)
        finally:
            self.looked.emit(looks)

    def _progress(self, name, stage, **info):
        try:
            status = progress_text(name, stage, info)[1]
        except Exception:  # noqa: BLE001 — a progress line must never stop the watching
            return
        if status:
            self.status.emit(status)


class UpdateWorker(QObject):
    """Asks the server for a newer version, or (with an `offer`) fetches it, off the GUI thread."""

    found = pyqtSignal(object)          # update.Offer | None
    progress = pyqtSignal(int)          # per cent
    fetched = pyqtSignal(object, str)   # Path | None, error

    def __init__(self, server, offer=None):
        super().__init__()
        self.server, self.offer = server, offer

    def run(self):
        if self.offer is None:
            try:
                self.found.emit(update.look(self.server))
            except Exception:  # noqa: BLE001 — no answer about updates is no trouble: ask again later
                self.found.emit(None)
            return
        try:
            path = update.fetch(self.server, self.offer, self.progress.emit)
        except Exception as exc:  # noqa: BLE001 — said in the window; PyQt aborts on one that escapes
            self.fetched.emit(None, str(exc))
            return
        self.fetched.emit(path, '')


def look_text(look: Look) -> str:
    """The log line for what a look at a source found; '' when there is nothing to say."""
    if look.kind == 'sent':
        r = look.report
        line = T('새 PDF {n}편을 보냈습니다 (올림 {uploaded}, {mb} MB)', n=look.new, uploaded=r.uploaded,
                 mb=f'{r.upload_bytes / 1e6:.1f}')
        if r.failed:
            line += T(', 실패 {n}', n=len(r.failed)) + ' — ' + '; '.join(r.failed[:3])
        if r.not_local:
            line += T(', 여기에 없음 {n}', n=len(r.not_local))
        return line
    if look.kind == 'held':
        return T('새 PDF {n}편이 한꺼번에 들어와 멈췄습니다. [올리기]를 누르면 올립니다.', n=look.new)
    if look.kind == 'unsynced':
        return T('[지금 동기화]를 한 번 하면 그 뒤로 새 PDF를 지켜봅니다.')
    if look.kind == 'away':
        return T('닿지 않아 다시 시도합니다: {error}', error=look.error)
    if look.kind == 'error':
        return T('지켜보기 오류: {error}', error=look.error)
    if look.unready:
        return T('아직 다 받지 않은 것 같아 기다리는 파일 {n}개: {files}', n=len(look.unready),
                 files=', '.join(look.unready[:3]))
    return ''


def change_label(kind: str) -> str:
    return {'gone': T('없어짐'), 'moved': T('옮김'), 'edited': T('내용 바뀜')}.get(kind, kind)


def app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor('#2563a8'))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 12, 12)
    font = QFont()
    font.setPixelSize(30)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor('white'))
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, 'PM')
    p.end()
    return QIcon(pix)


def mb(n: float) -> str:
    return f'{n / 1e6:,.1f} MB'


def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}' if seconds >= 3600 \
        else f'{seconds // 60}:{seconds % 60:02d}'


HASH_EVERY = 25         # a first sync reads hundreds of files: a log line per 25, every one in the status


def progress_text(name: str, stage: str, i: dict) -> tuple[str, str]:
    """(log line, status line) for one progress event of sync_source; either may be ''."""
    if stage == 'scanning':
        return T('  읽는 중: {where}', where=i['where']), T('{name}: 읽는 중', name=name)
    if stage == 'hashing':
        line = T('  해시 계산 {n}개째: {file}', n=i['n'], file=i['name']) if i['n'] == 1 or i['n'] % HASH_EVERY == 0 else ''
        return line, T('{name}: 해시 계산 {n} — {file} ({size})', name=name, n=i['n'], file=i['name'], size=mb(i['size']))
    if stage == 'scanned':
        line = T('  읽음: 항목 {items}, 파일 {files} (새로 해시 {hashed}, 캐시 {cached})',
                 items=i['items'], files=i['files'], hashed=i['hashed'], cached=i['cached'])
        if i['skipped']:
            line += T(', 건너뜀 {n}', n=i['skipped'])
        return line, T('{name}: 서버에 보내는 중', name=name)
    if stage == 'registered':
        return T('  서버에 새 소스로 등록 (id {id})', id=i['id']), ''
    if stage == 'sending':
        return '', T('{name}: 서버에 보내는 중 {done} / {total}', name=name, done=i['done'], total=i['total'])
    if stage == 'snapshot':
        c, it, f = i['summary']['collections'], i['summary']['items'], i['summary']['files']
        return T('  서버 반영: 컬렉션 +{c_added} ~{c_updated} -{c_removed}, '
                 '항목 +{i_added} ~{i_updated} -{i_removed} (그대로 {unchanged}), '
                 '파일 +{f_added} -{f_removed}, 이미 서버에 있어 연결 {linked}, 서버에 없는 파일 {missing}',
                 c_added=c['added'], c_updated=c['updated'], c_removed=c['removed'],
                 i_added=it['added'], i_updated=it['updated'], i_removed=it['removed'], unchanged=it['unchanged'],
                 f_added=f['added'], f_removed=f['removed'], linked=f['linked'], missing=i['missing']), ''
    if stage == 'uploading':
        if not i['total']:
            return T('  올릴 파일 없음'), ''
        line = T('  올리기 시작: {total}개, {size}', total=i['total'], size=mb(i['bytes']))
        if i['duplicates']:
            line += T(' (같은 파일이 여러 항목에 있어 한 번만: {n})', n=i['duplicates'])
        if i['not_local']:
            line += T(', 여기에 없어 못 올림 {n}', n=i['not_local'])
        return line, T('{name}: 올리는 중 0 / {total}', name=name, total=i['total'])
    if stage == 'fetching':
        return T('  Zotero에서 받는 중: {file}', file=i['name']), ''
    if stage in ('uploaded', 'failed'):
        rate = i['sent'] / i['elapsed'] if i['elapsed'] > 0 else 0
        left = i['total'] - i['done']
        status = T('{name}: 올림 {done} / {total} · {sent} · {rate} MB/s', name=name, done=i['done'],
                   total=i['total'], sent=mb(i['sent']), rate=f'{rate / 1e6:.1f}')
        if left and i['done']:
            status += T(' · 남은 시간 약 {left}', left=clock(i['elapsed'] / i['done'] * left))
        if stage == 'failed':
            return T('  [{done}/{total}] 실패: {file}: {error}', done=i['done'], total=i['total'],
                     file=i['name'], error=i['error']), status
        return f'  [{i["done"]}/{i["total"]}] {i["name"]} ({mb(i["size"])})', status
    if stage == 'finished':
        return T('  걸린 시간 {elapsed}', elapsed=clock(i['elapsed'])), ''
    return '', ''


class ZoteroDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(T('Zotero 추가'))
        form = QFormLayout(self)
        self.name = QLineEdit('Zotero')
        self.library = QLineEdit()
        self.library.setPlaceholderText(T('zotero.org/settings/keys 의 userID'))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.folder = QLineEdit()
        self.folder.setPlaceholderText(T('선택: storage/ 가 있는 Zotero 데이터 폴더'))
        browse = QPushButton('…')
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(browse)
        self.collections = QLineEdit()
        self.collections.setPlaceholderText(T('선택: 컬렉션 이름이나 키, 쉼표로 (비우면 전체)'))
        form.addRow(T('이름'), self.name)
        form.addRow(T('라이브러리 ID'), self.library)
        form.addRow(T('API 키'), self.key)
        form.addRow(T('데이터 폴더'), row)
        form.addRow(T('컬렉션'), self.collections)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, T('Zotero 데이터 폴더'))
        if d:
            self.folder.setText(d)

    def _accept(self):
        if self.name.text().strip() and self.library.text().strip() and self.key.text().strip():
            self.accept()

    def source(self) -> config.SourceConfig:
        return config.SourceConfig(
            name=self.name.text().strip(), kind='zotero', library_id=self.library.text().strip(),
            api_key=self.key.text().strip(), zotero_dir=self.folder.text().strip(),
            collections=[c.strip() for c in self.collections.text().split(',') if c.strip()])


class SyncWindow(QWidget):
    def __init__(self, *, server_factory=Server, sync_fn=sync_source, ask=None, background=False,
                 watcher: Watcher | None = None):
        super().__init__()
        self.server_factory, self.sync_fn = server_factory, sync_fn
        # ask(title, text) -> bool; a dialog by default, a stub in tests.
        self.ask = ask or (lambda title, text: QMessageBox.question(self, title, text) ==
                           QMessageBox.StandardButton.Yes)
        self.prefs = config.load()
        i18n.set_language(self.prefs.language or i18n.system_language())
        self.server: Server | None = None
        self.last_sync: dict[int, str] = {}
        self._thread: QThread | None = None
        self._refused: list[str] = []
        self.watcher = watcher or Watcher(config.data_dir() / 'hashes.sqlite3')
        self._watch_thread: QThread | None = None
        self._update_thread: QThread | None = None
        self.offer: update.Offer | None = None
        self._after_watch = None        # a sync asked for while the watcher was at work
        self._held: dict[str, int] = {}             # source → new PDFs waiting for a yes
        self._changes: dict[str, list] = {}         # source → what waits for a sync (watch.Change)
        self._said: dict[str, str] = {}             # source → the watcher's last line about it
        self.tray: QSystemTrayIcon | None = None
        self._quitting = self._told_of_tray = False
        self.setWindowIcon(app_icon())
        self.setWindowTitle(f'PaperMeister Sync {__version__}')
        self.resize(760, 560)
        self._build()
        self._fill_sources()
        if self.prefs.server and self.prefs.user_id and not background:
            self.check_login()          # in the background the watcher tries by itself: no network yet, maybe
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(UPDATE_CHECK_MS)
        self.update_timer.timeout.connect(self.check_update)
        self.update_timer.start()
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(WATCH_TICK_MS)
        self.watch_timer.timeout.connect(self.watch_tick)
        if self.prefs.watch:
            self.watch_timer.start()
            QTimer.singleShot(0, self.watch_tick)

    # ── layout ──
    def _build(self):
        v = QVBoxLayout(self)
        form = QFormLayout()
        self.server_edit = QLineEdit(self.prefs.server or config.DEFAULT_SERVER)
        self.user_edit = QLineEdit(self.prefs.user_id)
        self.confirm_btn = QPushButton(T('확인'))
        self.confirm_btn.clicked.connect(self.check_login)
        self.lang_box = QComboBox()
        for code, label in i18n.LANGUAGES.items():
            self.lang_box.addItem(label, code)
        self.lang_box.setCurrentIndex(list(i18n.LANGUAGES).index(i18n.language()))
        self.lang_box.currentIndexChanged.connect(lambda _i: self.set_language(self.lang_box.currentData()))
        row = QHBoxLayout()
        row.addWidget(self.user_edit)
        row.addWidget(self.confirm_btn)
        top = QHBoxLayout()
        top.addWidget(self.server_edit)
        top.addWidget(QLabel(T('언어')))
        top.addWidget(self.lang_box)
        form.addRow(T('서버'), top)
        form.addRow(T('사용자 ID'), row)
        self.login_label = QLabel('')
        form.addRow('', self.login_label)
        v.addLayout(form)
        row = QHBoxLayout()
        self.update_label = QLabel('')
        self.update_btn = QPushButton(T('업데이트'))
        self.update_btn.clicked.connect(self.start_update)
        row.addWidget(self.update_label, 1)
        row.addWidget(self.update_btn)
        v.addLayout(row)
        self._show_offer()

        v.addWidget(QLabel(T('소스')))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([T('이름'), T('종류'), T('위치'), T('마지막 동기화')])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.tree, 2)
        row = QHBoxLayout()
        for label, slot in ((T('폴더 추가'), self.pick_folder), (T('Zotero 추가'), self.pick_zotero),
                            (T('빼기'), self.remove_selected)):
            b = QPushButton(label)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        v.addLayout(row)

        self.changes_label = QLabel('')
        self.changes_label.setWordWrap(True)
        v.addWidget(self.changes_label)
        self.changes_tree = QTreeWidget()
        self.changes_tree.setHeaderLabels([T('변경'), T('파일'), T('지금 위치'), T('소스')])
        self.changes_tree.setRootIsDecorated(False)
        self.changes_tree.setUniformRowHeights(True)
        self.changes_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.changes_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.changes_tree, 2)
        self._show_changes()

        row = QHBoxLayout()
        self.sync_btn = QPushButton(T('지금 동기화'))
        self.sync_btn.clicked.connect(self.start_sync)
        self.status_label = QLabel('')
        row.addWidget(self.sync_btn)
        row.addWidget(self.status_label, 1)
        v.addLayout(row)
        row = QHBoxLayout()
        self.watch_box = QCheckBox(T('새 PDF 지켜보기'))
        self.watch_box.setToolTip(T('새 PDF가 들어오면 저절로 올립니다. 지우거나 바꾼 것은 [지금 동기화]를 눌러야 반영합니다.'))
        self.watch_box.setChecked(self.prefs.watch)
        self.watch_box.toggled.connect(self.set_watch)
        self.start_box = QCheckBox(T('Windows를 켤 때 자동으로 시작'))
        self.start_box.setVisible(autostart.available())
        if autostart.available():
            self.start_box.setChecked(autostart.enabled())
        self.start_box.toggled.connect(self.set_autostart)
        self.held_label = QLabel('')
        self.held_btn = QPushButton(T('올리기'))
        self.held_btn.clicked.connect(self.allow_held)
        row.addWidget(self.watch_box)
        row.addWidget(self.start_box)
        row.addStretch()
        row.addWidget(self.held_label)
        row.addWidget(self.held_btn)
        v.addLayout(row)
        self._show_held()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        v.addWidget(self.log, 3)
        self._update_buttons()

    def _fill_sources(self):
        self.tree.clear()
        for s in self.prefs.sources:
            item = QTreeWidgetItem([s.name, kind_label(s.kind), describe(s),
                                    short_time(self.last_sync.get(s.server_id))])
            item.setData(0, Qt.ItemDataRole.UserRole, s.name)
            item.setToolTip(2, describe(s))         # the column elides a long path
            self.tree.addTopLevelItem(item)
        for col in (0, 1, 3):
            self.tree.resizeColumnToContents(col)

    def _update_buttons(self):
        busy = self._thread is not None
        self.sync_btn.setEnabled(self.server is not None and bool(self.prefs.sources) and not busy)
        self.confirm_btn.setEnabled(not busy)
        self.lang_box.setEnabled(not busy)

    def say(self, text: str):
        self.log.appendPlainText(text)

    # ── login ──
    def check_login(self):
        url, user = self.server_edit.text().strip().rstrip('/'), self.user_edit.text().strip()
        if not url or not user:
            self.login_label.setText(T('서버 주소와 ID를 넣어 주세요.'))
            return False
        server = self.server_factory(url, user)
        try:
            me = server.me()
        except ServerError as exc:
            self.server = None
            self.login_label.setText(T('등록되지 않은 ID입니다.') if exc.status == 401 else T('서버 오류: {error}', error=exc))
            self._update_buttons()
            return False
        except requests.RequestException as exc:
            self.server = None
            self.login_label.setText(T('서버에 닿지 않습니다: {error}', error=type(exc).__name__))
            self._update_buttons()
            return False
        self.server = server
        self.prefs.server, self.prefs.user_id = url, me['id']
        config.save(self.prefs)
        self.login_label.setText(T('✓ {user} · 서버 {version}', user=me['id'], version=me['server_version']))
        self.refresh_last_sync()
        self._update_buttons()
        self.check_update()
        return True

    def refresh_last_sync(self):
        if self.server is None:
            return
        try:
            self.last_sync = {s['id']: s['last_snapshot_at'] for s in self.server.sources()}
        except (ServerError, requests.RequestException):
            return
        self._fill_sources()

    # ── sources ──
    def _add(self, src: config.SourceConfig) -> bool:
        if self.prefs.source(src.name):
            QMessageBox.warning(self, T('소스'), T('"{name}" 이름의 소스가 이미 있습니다.', name=src.name))
            return False
        self.prefs.sources.append(src)
        config.save(self.prefs)
        self._fill_sources()
        self._update_buttons()
        self.watcher.look_soon()
        return True

    def add_folder(self, path: str, name: str = '') -> bool:
        p = Path(path).expanduser().resolve()
        return self._add(config.SourceConfig(name=name or p.name, kind='directory', path=str(p)))

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, T('동기화할 폴더'))
        if not d:
            return
        name, ok = QInputDialog.getText(self, T('폴더 추가'), T('서버에 보일 이름'), text=Path(d).name)
        if ok and name.strip():
            self.add_folder(d, name.strip())

    def pick_zotero(self):
        dlg = ZoteroDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._add(dlg.source())

    def remove_selected(self):
        item = self.tree.currentItem()
        if item is None:
            return
        name = item.data(0, Qt.ItemDataRole.UserRole)
        if not self.ask(T('빼기'), T('"{name}" 소스를 이 목록에서 뺄까요?\n서버에 이미 올라간 것은 그대로 남습니다.', name=name)):
            return
        self.prefs.sources = [s for s in self.prefs.sources if s.name != name]
        self._changes.pop(name, None)
        self._show_changes()
        config.save(self.prefs)
        self._fill_sources()
        self._update_buttons()

    # ── sync ──
    def start_sync(self, *, only: list[str] | None = None, allow: set[str] = frozenset()):
        if self.server is None or self._thread is not None:
            return
        if self._watch_thread is not None:      # one at a time: it goes when the watcher is done
            self._after_watch = lambda: self.start_sync(only=only, allow=allow)
            self.status_label.setText(T('지켜보기가 올리는 중 — 끝나면 동기화합니다'))
            return
        sources = [s for s in self.prefs.sources if only is None or s.name in only]
        self._refused = []
        self.say(T('동기화 시작 {time}', time=f'{datetime.now():%H:%M:%S}'))
        self._thread = QThread(self)
        self._worker = SyncWorker(self.server, sources, self.sync_fn,
                                  config.data_dir() / 'hashes.sqlite3', set(allow))
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.line.connect(self.say)
        self._worker.status.connect(self.status_label.setText)
        self._worker.refused.connect(lambda name, *_: self._refused.append(name))
        self._worker.done.connect(self._finished)
        self._thread.start()
        self._update_buttons()

    def _finished(self, ok: bool):
        self._thread.quit()
        self._thread.wait()
        self._thread = None
        config.save(self.prefs)            # server ids given during the sync
        self.status_label.setText(T('끝') if ok else T('끝 — 로그를 보세요'))
        self.refresh_last_sync()
        self._update_buttons()
        self._said.clear()
        self._held.clear()
        self._show_held()
        self.watcher.look_soon()
        if self.prefs.watch:
            QTimer.singleShot(0, self.watch_tick)       # the list of changes: what is left of it
        refused, self._refused = self._refused, []
        allowed = {n for n in refused if self.ask(
            T('많이 지우는 동기화'),
            T('"{name}" 동기화가 서버의 항목을 절반 넘게 지우려 해서 멈췄습니다.\n'
              '폴더가 안 붙어 있거나 컬렉션 설정이 바뀐 것은 아닌지 확인하세요.\n\n정말 지울까요?', name=n))}
        if allowed:
            self.start_sync(only=sorted(allowed), allow=allowed)

    def set_language(self, code: str):
        """Switch the window's language now, and remember it. The layout is built again;
        what was typed, the login state and the log stay."""
        if code == i18n.language() or self.busy() or self._update_thread is not None:
            return
        self.prefs.language = code
        config.save(self.prefs)
        i18n.set_language(code)
        server_text, user_text, log_text = self.server_edit.text(), self.user_edit.text(), self.log.toPlainText()
        # The old layout and its widgets go with a hidden holder, deleted later: this runs
        # inside the language box's own signal, and the box goes on after we return
        # (currentTextChanged comes next). Deleting it now crashed on Windows (12-14).
        holder = QWidget(self)
        holder.hide()
        holder.setLayout(self.layout())
        holder.deleteLater()
        self._build()
        self.server_edit.setText(server_text)
        self.user_edit.setText(user_text)
        self.log.setPlainText(log_text)
        self._fill_sources()
        self._tray_menu()
        if self.server is not None:
            self.check_login()

    def busy(self) -> bool:
        return self._thread is not None or self._watch_thread is not None

    # ── watching ──
    def set_watch(self, on: bool):
        self.prefs.watch = on
        config.save(self.prefs)
        if not on:
            self.watch_timer.stop()
            self._changes.clear()           # not looked after any more: it would go stale
            self._show_changes()
            self._held.clear()
            self._show_held()
            return
        self._said.clear()
        self.watcher.look_soon()
        self.watch_timer.start()
        fresh = [s.name for s in self.prefs.sources if sent.load(self.server, s.server_id) is None]
        if self.server is not None and fresh and self._thread is None and self.ask(T('새 PDF 지켜보기'), T(
                '지켜보려면 먼저 한 번 동기화해야 합니다: {names}\n지금 할까요?', names=', '.join(fresh))):
            self.start_sync(only=fresh)
        else:
            self.watch_tick()

    def set_autostart(self, on: bool):
        try:
            autostart.set_enabled(on)
        except OSError as exc:
            self.say(T('자동 시작을 바꾸지 못했습니다: {error}', error=exc))
        if on and not self.prefs.watch:
            self.watch_box.setChecked(True)

    def watch_tick(self):
        if not self.prefs.watch or self.busy() or not (self.prefs.server and self.prefs.user_id and self.prefs.sources):
            return
        server = self.server or self.server_factory(self.prefs.server, self.prefs.user_id)
        self._watch_thread = QThread(self)
        self._watch_worker = WatchWorker(self.watcher, server, list(self.prefs.sources))
        self._watch_worker.moveToThread(self._watch_thread)
        self._watch_thread.started.connect(self._watch_worker.run)
        self._watch_worker.status.connect(self.status_label.setText)
        self._watch_worker.looked.connect(self._looked)
        self._watch_thread.start()

    def _looked(self, looks: list):
        self._watch_thread.quit()
        self._watch_thread.wait()
        self._watch_thread = None
        went, knew = 0, sum(map(len, self._changes.values()))
        for look in looks:
            text = look_text(look)
            if text and (look.kind == 'sent' or text != self._said.get(look.source)):
                self.say(f'{datetime.now():%m-%d %H:%M} {look.source}: {text}')
            self._said[look.source] = text
            if look.kind == 'sent':
                went += look.new - len(look.report.failed) - len(look.report.not_local)
                self.status_label.setText(T('지켜보는 중'))
            if look.kind == 'held' and look.source not in self._held:
                self.notify(f'{look.source}: {text}')
            if look.kind == 'held':
                self._held[look.source] = look.new
            else:
                self._held.pop(look.source, None)
            if look.kind not in ('away', 'error'):      # out of reach: keep what was known
                self._changes[look.source] = look.changes
        self._show_changes()
        n = sum(map(len, self._changes.values()))
        if n and not knew:
            self.notify(T('없어지거나 바뀐 파일이 {n}개 있습니다. [지금 동기화]를 누르면 서버에 반영합니다.', n=n))
        self._show_held()
        if went > 0:
            self.notify(T('새 PDF {n}편을 올렸습니다.', n=went))
        if self.server is None and any(k.kind in ('quiet', 'waiting', 'sent', 'held') for k in looks):
            self.check_login()          # the server answers: fill in the login line and the last syncs
        after, self._after_watch = self._after_watch, None
        if after is not None:
            after()

    def _show_changes(self):
        self.changes_tree.clear()
        rows = [(name, c) for name, changes in self._changes.items() for c in changes]
        self.changes_tree.addTopLevelItems(
            [QTreeWidgetItem([change_label(c.kind), c.name, c.to, name]) for name, c in rows])
        for item in (self.changes_tree.topLevelItem(i) for i in range(len(rows))):
            for col in (1, 2):
                item.setToolTip(col, item.text(col))
        self.changes_label.setText(T('서버에 아직 반영하지 않은 변경 {n}개 — [지금 동기화]를 누르면 반영합니다. '
                                     '없어진 파일은 서버의 이 소스에서도 빠지고, 내용이 바뀐 파일은 새 문서로 처리합니다.',
                                     n=len(rows)))
        self.changes_label.setVisible(bool(rows))
        self.changes_tree.setVisible(bool(rows))

    def _show_held(self):
        n = sum(self._held.values())
        self.held_label.setText(T('새 PDF {n}편이 기다립니다', n=n) if n else '')
        self.held_label.setVisible(bool(n))
        self.held_btn.setVisible(bool(n))

    def allow_held(self):
        for src in self.prefs.sources:
            if src.name in self._held:
                self.watcher.allow(src)
        self._held.clear()
        self._show_held()
        self.watch_tick()

    # ── its own update ──
    def _run_update(self, worker: UpdateWorker):
        self._update_worker, self._update_thread = worker, QThread(self)
        worker.moveToThread(self._update_thread)
        self._update_thread.started.connect(worker.run)
        self._update_thread.start()

    def _end_update(self):
        self._update_thread.quit()
        self._update_thread.wait()
        self._update_thread = None

    def check_update(self):
        if not update.supported() or self.server is None or self._update_thread is not None:
            return
        worker = UpdateWorker(self.server)
        worker.found.connect(self._update_found)
        self._run_update(worker)

    def _update_found(self, offer):
        self._end_update()
        if offer is None:
            return
        if self.offer is None or self.offer.version != offer.version:
            self.notify(T('새 버전 {version}이 있습니다. 창에서 [업데이트]를 누르면 설치합니다.', version=offer.version))
        self.offer = offer
        self._show_offer()

    def _show_offer(self, text: str = ''):
        on = self.offer is not None
        if on and not text:
            text = T('새 버전 {version}이 있습니다 (지금 {now}).', version=self.offer.version, now=__version__)
        self.update_label.setText(text)
        self.update_label.setVisible(on)
        self.update_btn.setVisible(on)
        self.update_btn.setEnabled(on and self._update_thread is None)

    def start_update(self):
        if self.offer is None or self.server is None or self._update_thread is not None:
            return
        worker = UpdateWorker(self.server, self.offer)
        worker.progress.connect(lambda n: self._show_offer(T('새 버전을 받는 중 {n}%', n=n)))
        worker.fetched.connect(self._update_fetched)
        self._run_update(worker)
        self._show_offer(T('새 버전을 받는 중 {n}%', n=0))

    def _update_fetched(self, path, error: str):
        self._end_update()
        if path is None:
            self._show_offer()
            self.say(T('업데이트를 받지 못했습니다: {error}', error=error))
            return
        self._install_when_idle(path)

    def _install_when_idle(self, path):
        if self.busy():                 # never in the middle of an upload
            self._show_offer(T('올리기가 끝나면 설치합니다'))
            self.update_btn.setEnabled(False)
            self._idle_timer = QTimer(self)
            self._idle_timer.setSingleShot(True)
            self._idle_timer.timeout.connect(lambda: self._install_when_idle(path))
            self._idle_timer.start(1000)
            return
        try:
            update.install(path, background=self.isHidden())
        except OSError as exc:
            self._show_offer()
            self.say(T('설치를 시작하지 못했습니다: {error}', error=exc))
            return
        self.quit()                     # the installer replaces the files and starts us again

    # ── the tray ──
    def add_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip('PaperMeister Sync')
        self.tray.activated.connect(lambda why: self.show_up() if why in (
            QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick) else None)
        self.tray.messageClicked.connect(self.show_up)
        self._tray_menu()
        self.tray.show()

    def _tray_menu(self):
        if self.tray is None:
            return
        menu = QMenu(self)
        menu.addAction(T('열기'), self.show_up)
        menu.addAction(T('지금 동기화'), self.start_sync)
        menu.addSeparator()
        menu.addAction(T('끝내기'), self.quit)
        self.tray.setContextMenu(menu)

    def notify(self, text: str):
        if self.tray is not None:
            self.tray.showMessage('PaperMeister Sync', text, app_icon())

    def show_up(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.server is None and self.prefs.server and self.prefs.user_id and not self.busy():
            self.check_login()

    def closeEvent(self, event):
        if self.prefs.watch and self.tray is not None and not self._quitting:
            event.ignore()
            self.hide()
            if not self._told_of_tray:
                self._told_of_tray = True
                self.notify(T('계속 지켜봅니다. 끝내려면 이 아이콘의 메뉴에서 [끝내기]를 고르세요.'))
            return
        event.accept()
        if self.tray is not None:
            self.quit()

    def session_ending(self, *_):
        """Windows is shutting down, or an installer is replacing us: close for real."""
        self._quitting = True

    def quit(self):
        self._quitting = True
        self.watch_timer.stop()
        if self.tray is not None:
            self.tray.hide()
        if self.busy() or self._update_thread is not None:
            # An upload is under way on a thread that can't be stopped half-way. Nothing is lost
            # by leaving: the file is not in the record of what was sent, so it goes next time.
            os._exit(0)
        QApplication.quit()


class OneInstance:
    """The first window listens on a name of this user's and this settings folder's; a later
    start tells it to show itself, and ends."""

    def __init__(self):
        ident = hashlib.sha256(f'{getpass.getuser()}|{config.config_dir()}'.encode()).hexdigest()[:16]
        self.name = f'pmsync-{ident}'
        self.listener: QLocalServer | None = None

    def taken(self) -> bool:
        """Is there one already? Asking is what makes it show itself: the connection is the
        whole message (on Windows, words written just before we end are not always read)."""
        sock = QLocalSocket()
        sock.connectToServer(self.name)
        if not sock.waitForConnected(500):
            return False
        sock.disconnectFromServer()
        return True

    def listen(self, on_show) -> None:
        QLocalServer.removeServer(self.name)        # left by a crash
        self.listener = QLocalServer()
        self.listener.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

        def incoming():
            while (sock := self.listener.nextPendingConnection()) is not None:
                sock.deleteLater()
            on_show()
        self.listener.newConnection.connect(incoming)
        self.listener.listen(self.name)


def run(self_test: bool = False, background: bool = False) -> int:
    """The window. `background` (the start with Windows) leaves it in the tray. `self_test` shows
    it and quits at once with 0 — the frozen build's smoke test: it proves Qt, its platform
    plugin and every module the window imports made it in."""
    app = QApplication.instance() or QApplication([])
    if self_test:
        w = SyncWindow()
        w.show()
        QTimer.singleShot(0, lambda: app.exit(0 if w.isVisible() else 1))
        return app.exec()
    one = OneInstance()
    if one.taken():
        return 0
    w = SyncWindow(background=background)
    w.add_tray()
    one.listen(w.show_up)
    app.setQuitOnLastWindowClosed(w.tray is None)
    app.commitDataRequest.connect(w.session_ending)
    if not (background and w.prefs.watch and w.tray is not None):
        w.show()
    return app.exec()
