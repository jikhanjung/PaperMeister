# PaperMeister library wiki — schema

This wiki is kept by language models from the papers in the PaperMeister library
(the method of Karpathy's "LLM Wiki"): the papers are the sources and are never changed;
the pages are written and kept up to date by models; this file is the rules, and only
people edit it.

## Pages

| Directory | One page per | Named |
|---|---|---|
| `papers/` | paper (document) in the library | `<first author>-<year>-<8 hex of sha256>`, made by the server |
| `taxa/` | taxon (any rank) | the name as written, no authority: `Redlichia nobilis`, `Eurekiidae` |
| `formations/` | lithostratigraphic unit (group, formation, member) | `Machari Formation`, `Taebaek Group` |
| `localities/` | place, section or area | `Yeongwol`, `Seokgaejae section` |
| `topics/` | concept, method, problem, time interval, biozone, fauna | `Cambrian–Ordovician boundary`, `Glyptagnostus reticulatus Zone` |

`index.md` lists every page and is rebuilt by the server. `log.md` records each ingest and
each chat turn, one line each: `## [YYYY-MM-DD] ingest | <paper>` or `## [YYYY-MM-DD] chat | <user> | <summary>`.

Names: one page per thing. Use the accepted spelling; put other spellings and synonyms in
the page's `aliases:` line and mention them in the text — do not make a second page.
Write genus and species names in full; no authority or year in a page name. Spell a taxon
as the paper's systematic part does: OCR misreads names, so when a paper spells one several
ways, the spelling it uses most is the name. A biozone or fauna is a topic (`<taxon> Zone`,
`<taxon> fauna`), never a taxon. A topic is something several papers would treat; a paper's
own labels and sub-aspects go in the facts of the broader topic, not on pages of their own.
Formations and localities go under their current English names (below); older names and
spellings are aliases.

## Names

Older (mostly Japanese-era) and other spellings → the name the wiki uses. People keep this
table; ingest reads it.

| Wiki name | Also written |
|---|---|
| Joseon Supergroup | Choson Supergroup, Chosen Group |
| Taebaek Group | Taebaeg Group |
| Yeongwol Group | Yongwol Group, Yeongweol Group |
| Yeongwol | Yongwol, Yeongweol, Neietsu |
| Jangsan Formation | Sohsan quartzite, Jangsan Quartzite |
| Daegi Formation | Taiki limestone, Taegi Formation |
| Sesong Formation | Seison slate, Seisong Formation |
| Hwajeol Formation | Kasetsu formation, Hwajol Formation |
| Duwibong Formation | Tsuibon limestone, Tsuibon beds |
| Jigunsan Formation | Chikunsan shale, Jikunsan Formation |
| Wagok Formation | Gakoku formation |
| Sambangsan Formation | Samposan formation |
| Mungok Formation | Mungog Formation |
| Okcheon Belt | Okchon Belt |
| Jiangnan faunal province | Gangnam (강남) faunal province |
| Hwangho faunal province | Huanghe, Hwangha, Hwanghae (황하) faunal province |


## Every page

A `---` block on top (`type:`, and for papers `sha256:`, `title:`, `authors:`, `year:`,
`journal:`, `doi:`; for others `name:` and `aliases:`), then a `# Title`.

**Every statement of fact cites its source**: `[[papers/<key>]] p.12` — the page of the PDF
(from 1) where the statement begins; usually one source, two at most. A statement no paper
supports does not go in, and neither does the writer's own interpretation or remarks on what
the wiki lacks. When papers give different values for the same thing (a thickness, an age,
a zone scheme), write each with its source; do not choose silently. A later paper revising
an earlier one is a revision, told in order; different spellings or older names of the same
thing are not a disagreement. Two copies of the same paper are one source.

Links: `[[taxa/Redlichia nobilis]]`, `[[papers/kim-2021-ab12cd34|Kim et al. 2021]]`.
Link the first mention of a taxon, formation, locality or topic that has (or should have) a page.

## Paper pages (`papers/`)

Sections, in order: `## Summary` (what the paper is and finds, 1–3 paragraphs),
`## Key points` (bullets, each with its page `(p. 12)`), `## Covers` (links to the taxa,
formations, localities and topics it treats), `## Cites (in the library)`,
`## Cited by (in the library)`. The last two are made by the server from the references.

## Entity pages (`taxa/`, `formations/`, `localities/`, `topics/`)

`## Overview`: a short synthesis (up to ~250 words) of what the literature in the library
says, every sentence cited. `## Literature`: one bullet per paper, made at ingest:
`- [[papers/<key>|Author Year]] p.12 — what this paper says about it`. Keep the bullets; the
overview is rewritten from them.

## Language

English. Names, formation names and quotations as printed in the papers.
