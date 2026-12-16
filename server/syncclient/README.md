# PaperMeister Sync (`pmsync`)

A user's sources — folders and Zotero libraries — sent to a PaperMeister Server.
Each sync reads the whole source into a snapshot, `PUT`s it, and uploads only the files
the server says it lacks. Plan: [`devlog/20261207_P01`](../../devlog/20261207_P01_Server_Version_Plan.md) "동기화".

```bash
cd server/syncclient        # or put it on PYTHONPATH
python -m pmsync login --user <ID>       # --server defaults to http://172.16.116.98/PaperMeister
python -m pmsync add-folder ~/papers/trilobites --name Trilobites
python -m pmsync add-zotero --library <user id> --key <API key> --name Zotero \
    --zotero-dir ~/Zotero --collection "Earth Science Informatics"   # optional; repeatable
python -m pmsync sync --dry-run          # what would go up, changes nothing
python -m pmsync sync                    # all sources, or --source NAME
python -m pmsync watch                   # keep running: new PDFs go up as they appear
python -m pmsync status
python -m pmsync gui                     # the window (needs PyQt6)
```

The **window** (Korean or English — the Language box, remembered; the OS locale until chosen,
`pmsync/i18n.py`) does the same: server address and ID with [확인] (asks the server whether
the ID is registered), the sources with their last sync, [폴더 추가] [Zotero 추가] [빼기],
[지금 동기화] with an "올림 n / 남음 m" line and a log. The sync runs on a worker thread.
A source refused for removing most of its items is asked about afterwards and sent again
only if the user agrees. CLI and window share settings and caches.

**Watching** (`pmsync/watch.py`; the window's [새 PDF 지켜보기], or `pmsync watch`):

- **It only adds.** New PDFs go as partial snapshots, which remove nothing. Files deleted or
  moved away, and files whose content changed (a PDF saved again with notes in it is another
  document to the server, read from the start), wait for [지금 동기화]. So a moved file is on
  the server under both paths until then. The window lists them, file by file (gone, moved and
  where to, edited), and `pmsync watch` prints them: what that sync would tell the server.
- A folder is listed every minute (sizes and times, no file read; no change notifications —
  network drives lose them). A new file goes after 90 s unchanged, and only with a PDF's
  beginning and end. Zotero is asked its library version every 10 minutes.
- More than 100 new PDFs at once are held for a yes: [올리기] in the window, `--max-new` on
  the command line.
- A source must have been synced once from this computer: `<data>/sent/` records what went,
  and what isn't in it is new. (Sources synced by 0.3 need one more sync.)
- A server out of reach is tried again at growing intervals up to 10 minutes; a file that fails,
  after 5 minutes, then twice as long, up to 6 hours.
- The window, closed while watching, stays in the tray; a second start shows the first. On
  Windows the installed program can start with the computer (the user's `Run` key,
  `--background`: straight to the tray).

**Its own update** (`pmsync/update.py`; the installed Windows program only, server 0.30+): when it signs
in and every 6 hours the window asks `GET /api/v1/sync-client` for the newest installer on the
server's download page — so `server/deploy/fetch_pmsync.sh X.Y.Z` is what releases a version to
everyone. [업데이트] downloads it from the server, checks size and sha256, waits for an upload
under way, installs it silently and starts again. The sum comes from the same server over plain
http: it shows the file came over whole, not who made it. The release workflow installs the
build, updates it while it is open, and uninstalls it.

- **Needs** `requests` and `platformdirs` (both in the desktop and server environments); the
  window needs PyQt6, the Zotero source pyzotero — the desktop environment has all of them. No Django.
- **Settings**: `<OS config>/PaleoBytes/PaperMeisterSync/preferences.json` (server, ID, sources;
  Zotero keys in plain text, as on the desktop — R02). **Hash cache**:
  `~/PaleoBytes/PaperMeisterSync/hashes.sqlite3` (path, size, mtime → sha256, md5), so an
  unchanged folder is not read again. `PMSYNC_CONFIG_DIR` / `PMSYNC_DATA_DIR` override both.
- **Folder source**: every PDF is an item keyed by its path relative to the folder; every
  sub-folder holding PDFs is a collection. Hidden files and folders are skipped. Moving or
  renaming a file keeps its hash, so the server ties it to the same document and redoes nothing.
- **Zotero source** (needs `pyzotero`, through the desktop's `papermeister.zotero_client`):
  collections by key; an item is a regular item, or a PDF attachment with no parent. Its files
  are its PDF attachments with Zotero's md5 — and the sha256 when the local data folder
  (`--zotero-dir`, `storage/<key>/`) has the file, which then goes up from there. A file the
  server lacks and the folder doesn't have is downloaded from the Web API inside the upload
  worker and deleted after. The library is cached (`zotero/<library>.json`) and refreshed by
  library version: unchanged means no item calls. `--collection` (key or name, repeatable)
  takes those collections and everything under them; an unknown name is an error.
  `SourceConfig.storage_dir` (no CLI flag; the desktop app sets it to its `pdf_cache`) is a
  folder laid out like `storage/` (`<attachment key>/<file>`, or that folder's only PDF). A
  file found there is **not read up front** when Zotero gives its md5 — the md5 ties it to its
  document — and is read only if the server lacks it; if its md5 then isn't Zotero's (another
  edition), Zotero's own file is downloaded instead (desktop devlog 137).
- **Uploads** go 3 at a time (`--workers`, at most 4), streamed. A failed upload is retried by
  the next sync, which lists it as missing again.
- A sync that would remove more than half of a source's items is refused by the server;
  `--allow-mass-removal` sends it anyway.
- A source of more than 500 items goes as **partial snapshots** of 500 (sync protocol 2,
  server 0.23+), then whole: one request each stays inside the server's time limit even when
  every item changed. A piece only adds and updates; the whole that follows removes and lists
  the missing files. Each piece names the whole's live item keys, so a sync the guard would
  refuse is refused at its first piece, before anything lands. An older server answers 426
  and gets the whole in one request, as before (devlog 138).

## Windows build (PyInstaller + Inno Setup)

`packaging/PaperMeisterSync.spec` makes one folder with two programs sharing `_internal/`:
`PaperMeisterSync.exe` (the window, no console) and `pmsync.exe` (the command line).
`PaperMeisterSync --self-test` opens the window and exits 0 — the smoke test.
`.github/workflows/pmsync.yml` builds it on Windows with the root `requirements.lock`, runs
the smoke test, and makes a per-user installer (`packaging/PaperMeisterSync.iss.template`,
own `AppId` — never change it) and a portable zip, kept as the run's artifact. Run it by hand
(Actions → PaperMeister Sync → Run workflow) or push a tag `pmsync-vX.Y.Z` matching
`pmsync.__version__`, which also publishes a GitHub release (not marked latest).
To offer a release on the server's `/download` page, on paleoserver:
`server/deploy/fetch_pmsync.sh X.Y.Z` (checks the sums, puts the files in `<data>/downloads/`;
no deploy needed). The same spec builds on Linux for a local check.

Tests: `server/backend/tests/test_pmsync.py` drives this CLI against a live server;
`test_pmsync_zotero.py` the Zotero source, with a fake Zotero; `test_pmsync_watch.py` the watching; the window is tested with the
desktop suite (`tests/test_pmsync_window.py`, where PyQt6 is).
