# 120 — Info for the 442 older papers, and the DOI fill guard

2026-12-03. Follows the 12-02 sync (HANDOFF "12-02 Zotero 동기화").

## 1. What was left without Info

There were 1,538 live papers with a processed PDF and no `PaperBiblio`. They fell into two groups:

| Group | Papers | What was done |
|---|---|---|
| Brachiopod and trilobite OA batches (created 2026-11, [119](./20261129_119_Brachiopod_Trilobite_OA_Batches.md)) | 1,096 | **Left alone** (user decision). Their details came in with the download: from doi.org CSL where there was a DOI, otherwise from the i2m manifest. Info would mostly add to the review queue. |
| Older main-library papers (created 2026-05; Dinosaur, Diapsid, Coral, …) | 442 | Run through Info |

Some of the older papers had broken details, such as the journal `Doi Lookup Please` or the title `from Korea`.

## 2. The run

- **Script:** `D:\ocr-jobs\info-20261203\pm_info.py`. It is the 한지 script from 12-02 with a different target query: `Paper.created_at < 2026-06-01`, processed PDF, `live_file()`, no PaperBiblio, one PDF per paper. Per paper it follows the app's path: extract → `PaperBiblio` → `evaluate` → `apply_single` or stamp.
- **Backend:** Qwen. Time: 149 minutes (10:56–13:25), about 20 s per paper. The app was closed.

| Outcome | Papers |
|---|---|
| Needs review | 334 |
| Already complete | 58 |
| Applied to Zotero | 49 |
| Already applied on Zotero (left as is) | 1 |
| Errors | 0 |

The 334 review reasons:

| Reason | Papers |
|---|---|
| `override_conflict` | 235 |
| `visual_review_flag` | 52 |
| `curated_author_shortfall` | 18 |
| `unknown_doctype` | 7 |
| `missing_title` | 7 |
| `missing_year` | 6 |
| `missing_authors` | 6 |
| `et_al_author` | 3 |

The log runs through `tr -d '\r'`, which block-buffers when writing to a file, so the log lagged a few minutes behind the run. It looked like a stall at 13:05 but wasn't one.

## 3. What the 49 applies wrote

The automatic fill only writes empty slots. Authors are written only when Zotero has none. To see exactly what changed, I compared title, year, journal, DOI and authors in the live DB against the 04:00 backup on jikhanserver (`before.tsv`). Volume, issue and pages aren't stored locally, so 5 papers showed no visible change.

- **DOI:** 36 empty slots were filled. Each was checked on doi.org with CSL content negotiation (`check_dois.py`), and the 404s again with the handle API, where code 100 means the handle doesn't exist.

  | Verdict | DOIs |
  |---|---|
  | Right paper (3 of them differ only in punctuation or are a book review's title) | 19 |
  | Do not exist | 14 |
  | Exist but belong to another paper (5630, 5680, 5805) | 3 |

  Among the 14 nonexistent ones:
  - Two were plainly invented: `10.10.1073/blastoid-hydrospire-fluid-flow` and `10.10.1062/pleiosaur-pectoral-myology`.
  - The rest looked plausible, such as Cambridge `S00…` numbers and JSTOR `10.2307/…`.
  - Two were printed or OCR'd wrong but resolve once corrected:
    - 5503: `jgeol` → `jgsk`
    - 5607: `rsps` → `rspb`
- **Journal:** 4 fills, all plausible: `Korean J Otolaryngol`, `Phil. Trans. R. Soc. B`, `GSA Today`, `Paleobiology`, `PLoS ONE`. 7476 got `TECTONICS`.
- **Filename titles:** three papers replaced a filename title with a real one (7476, 7779, 9614). 7779's PDF text is itself garbled (`Formaci>en`, `Gozalº`), and the title went in that way.

**Fixed on Zotero** with `fix_applied.py`. It uses `writeback_overrides`, the comparison-Apply path, and makes each change only if Zotero still holds what Info wrote. It wrote 20 items:
- Cleared 15 DOIs.
- Corrected 3 DOIs: 5503 and 5607, plus 5518 written as a URL.
- 7476: `Tectonics`.
- 7779: the title in its correct form, and authors Dies, M.E. and Gozalo, R.

## 4. The guard

Does the paper's OCR text contain the DOI? Tags, HTML escapes, spaces and case are ignored when checking.

| | In the text | Not in the text |
|---|---|---|
| Bad DOIs (17) | 2 (the two typos above) | 15 |
| Good DOIs (19) | 18 | 1 |

The one good DOI not in the text is 5592, a BioOne SICI that the model built from the volume and pages. Papers from before DOIs existed don't print one, and the model writes a plausible one in its place.

`zotero_writeback._compute_patch` now fills `DOI` only when `_doi_is_printed(paper_id, doi)`, and always writes the bare DOI (`_bare_doi` strips `https://doi.org/` and `doi:`). The extraction keeps the DOI, so the comparison screen can still apply it by hand. Tests: `tests/test_doi_fill.py`.

Not covered by the guard:
- Volume, issue and pages fills are still unchecked, because there is no local copy to compare against. They are printed on the page, so they should be less prone to invention, but that isn't verified.
- The 11-26 batch's bad applies, among them broken CNKI DOIs (119: 19 of 31 automatic applies were wrong), were fixed by hand then.
- Older applies have never been checked against doi.org.
