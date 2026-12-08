# PaperMeister Sync (`pmsync`)

A user's sources — folders and (soon) a Zotero library — sent to a PaperMeister Server.
Each sync reads the whole source into a snapshot, `PUT`s it, and uploads only the files
the server says it lacks. Plan: [`devlog/20261207_P01`](../../devlog/20261207_P01_Server_Version_Plan.md) "동기화".

```bash
cd server/syncclient        # or put it on PYTHONPATH
python -m pmsync login --server http://paleolab/PaperMeister --user <ID>
python -m pmsync add-folder ~/papers/trilobites --name Trilobites
python -m pmsync sync --dry-run          # what would go up, changes nothing
python -m pmsync sync                    # all sources, or --source NAME
python -m pmsync status
```

- **Needs** `requests` and `platformdirs` (both in the desktop and server environments). No Django.
- **Settings**: `<OS config>/PaleoBytes/PaperMeisterSync/preferences.json` (server, ID, sources;
  Zotero keys in plain text, as on the desktop — R02). **Hash cache**:
  `~/PaleoBytes/PaperMeisterSync/hashes.sqlite3` (path, size, mtime → sha256, md5), so an
  unchanged folder is not read again. `PMSYNC_CONFIG_DIR` / `PMSYNC_DATA_DIR` override both.
- **Folder source**: every PDF is an item keyed by its path relative to the folder; every
  sub-folder holding PDFs is a collection. Hidden files and folders are skipped. Moving or
  renaming a file keeps its hash, so the server ties it to the same document and redoes nothing.
- **Uploads** go 3 at a time (`--workers`, at most 4), streamed. A failed upload is retried by
  the next sync, which lists it as missing again.
- A sync that would remove more than half of a source's items is refused by the server;
  `--allow-mass-removal` sends it anyway.

Tests: `server/backend/tests/test_pmsync.py` drives this CLI against a live server.
