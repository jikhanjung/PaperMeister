# 121 — The figure queue picks up PDFs that arrive after their collection was planned

2026-12-03. Follows [120](./20261203_120_Info_For_Older_Papers_And_DOI_Guard.md). Also covers References for the 12 한지 papers.

## 1. What was wrong

`figure_queue.py` takes a collection's file list once, the first time the plan reaches it (`figure_queue.json` → `files_cache`). A batch that has walked its list is marked done (`done_batches`) and never looked at again.

The new collection 한지 (Folder 579, under 358 Other Topics) came in with the 12-02 sync. The 14:34 tick planned it while its 12 PDFs were still in OCR, so the list was empty and the batch was done at once:

```
12-02 14:34:29  batch 579 한지: sweep 1 found nothing more to ask
12-02 14:34:29  batch 579 한지: captions and splits all asked for — next batch
```

When the OCR finished, nothing looked again, and the 12 papers had no figures. The same gap had already been noted in HANDOFF: a PDF added to a finished collection was never picked up. The workaround was to delete the batch from `files_cache` and `done_batches` by hand, or to run Process Figures from the app.

## 2. The change

`refresh_batches()` now runs on every pass, right after collecting, and also for `--status`:

1. **One query** fetches every folder's eligible PDFs. The condition is `assemble_figures.figure_file_filter()`, now shared with `collection_files`, so the two can't disagree.
2. A file that **no list holds yet** goes at the end of the list of every batch whose subtree contains it: its own collection and each ancestor. This matches how `collection_files` builds the lists, recursively.
3. A finished batch that gets new files is **reopened**:
   - It comes out of `done`.
   - Its cursor is set to the old list length, so the walk covers only the new files.
   - Its sweep starts at the first new file (`sweep['start']`). A finished batch has forgotten its `asked` memory, so a sweep from the top would ask again about the old files' skipped figures. The test checks exactly that.
4. Files over the page cap are remembered with their page count (`state['long_files']`). The pass then doesn't re-read a 300-page OCR cache every five minutes. If the cap is raised, they're taken in.

**Why "no list holds it" and not "this list lacks it".** The first version added any file missing from a batch's own list. In the dry run that reopened **87 batches with 987 additions**. Most were the 361 trilobite OA PDFs, which are also filed in the year collections (1900s … 2020~2025) and were already walked as their own OA collection. Figures are per file, so walking them again would only resend requests the server has already answered. With the narrower rule the run reopened **22 batches with 124 additions, 103 distinct files**.

## 3. First run (12-03 17:49 tick)

Dry run against the live state, nothing saved:

| | Files |
|---|---|
| Eligible PDFs in Zotero collections | 10,937 |
| Never on any list, now added | 103 (84 without a single Figure row, 19 with some captions from the app) |
| Still off every list: over 200 pages | 372 (remembered in `long_files`) |
| Still off every list: no OCR cache under their own name | 8 (the same PDF under another Zotero parent; its cache carries the other name, and they were skipped before too) |

When the 103 papers were created: 2026-06 to 10 had 22, 2026-11 had 69, 2026-12 had 12 (the 한지 papers).

**Cost:** the first refresh took 6.8 s, mostly reading the 372 long caches once. Later ones take 0.1 s.

**The 17:49 tick:**
- It reopened the same 22 batches, among them 358 Other Topics and 579 한지.
- It submitted **112 items on 80 files**, 0 errors.
- All 12 한지 papers were included: 10 caption-link requests, plus detect first for 11111 and 11114.
- The server works first in, first out at about 10 items an hour. The 한지 papers sit behind the 0.* manuscript collections, so they'll land over the next hours.

## 4. References for the 한지 papers

`extract_references.py --paper-ids … --workers 4 --execute` ran on Qwen in 536 s:

| | |
|---|---|
| Papers | 12 ok, 0 errors |
| References | 259 |
| Linked to papers in the library | 2 |

Paper 11111 has 84 references for a block of 52 numbered entries. Its reference list carries both Korean and English entries, which is common in Korean journals, and the parse keeps both.

## 5. Tests

Four tests in `tests/test_figure_pipeline.py`:
- A PDF still in OCR when its collection was planned is picked up once processed. The collection and its parent both reopen, only the new file is walked, and the walked file isn't asked again.
- A PDF already on one list is not added to another.
- A file over the page cap is read once, and taken in if the cap is raised.
- A reopened batch's sweep skips the old files' still-skipped figures. Without `start`, the old paper is asked again; I checked this by reverting the change.

688 passed, 1 skipped; ruff and mypy are clean.
