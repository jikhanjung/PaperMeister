# R06 — Wiki taxa checked against Jell & Adrain 2002 and Adrain 2011

2026-12-11. The 303 taxon pages of the pilot wiki (R05 re-run, 0.22.1) checked against the
trilobite genus list of SCODA (trilobita 0.3.5, profile 1 "Jell & Adrain 2002 + Adrain 2011")
and then against the two sources themselves, which are in the library. The user chose those
two as the basis of the systematics.

## Sources put into the wiki

The wiki cites only papers that have a page, so the two sources were ingested first:

- `papers/adrain-2011-0fb0947d` — Adrain 2011, *Class Trilobita* (doc 10162).
- `papers/jell-2002-e01a0740` — Jell & Adrain 2002, *Available generic names for trilobites*
  (doc 5065; docs 4183 and 10806 are copies).

The ingest of Jell & Adrain (64 calls, 700 s) also made 30 new taxon pages for genera it happened
to pick out of the list (Acidaspis, Phacops, Calymene …). They are correct but random; whether
a name list like this should be ingested by the normal rules is for the backfill plan.

## What was changed (66 changes, wiki commits `2c52a86`…`1f16cc7`)

Each change is its own commit, author jikhanjung, message `review R06: <page> — <reason>`;
moves and merges are `edit: move/merge …` commits right before. Every fact added cites a page
of Jell & Adrain 2002 (J&A) or Adrain 2011.

**Errors**

| Page | Change | Why / source |
|---|---|---|
| Basiliella | Bailiella facts moved out to a new page **Bailiella** | Kobayashi 1960 pp.46–47 is about *Bailiella* Matthew, 1885 (Conocoryphidae, J&A p.16), not *Basiliella* Kobayashi, 1934 (Asaphidae, J&A p.17) |
| Baijiella ulrichi → **Bailiella ulrichi** | moved, spelling fixed | OCR misreading; Kobayashi 1960 p.47 and J&A p.121 print *Bailiella ulrichi* |
| Cyclorenzella rotundata → **Jiulongshania rotundata** | moved, overview retold in order of revision | Park et al. 2008 p.12 transfer the species; *Cyclolorenzella* is the genus spelling (J&A p.32) |
| Quadraticcephalus (genus page holding fauna facts) | merged into **topics/Quadraticephalus fauna** | a fauna is a topic (AGENTS.md) |
| Quadraticcephalus coreanicus → **Quadraticephalus coreanicus** | moved (after the correction below) | "cc" is an OCR misreading (J&A copy doc 10806 p.107 prints *Quadraticephalus*) |
| Erixonium → **Erixanium** | moved | J&A p.44; Lee & Choi 1995 print *Erixanium* in most places |
| Charchaquia → **Charchaqia** | moved | J&A p.27 |
| Grönwallia → **Groenwallia** | moved | J&A p.50 |
| Shumardidae → **Shumardiidae** | moved | Adrain 2011 p.5 |
| Hedinia, Hedinia regalis → **Hedinaspis**, **Hedinaspis regalis** | moved | *Hedinia* is preoccupied; *Hedinaspis* Troedsson, 1951 replaces it (J&A p.53) |
| Anomocare | "established by Angelin in 1878" reworded | 1878 is the heading of Kobayashi 1935 p.191 (a later edition); J&A p.12 give Angelin, 1851 |
| Pseudoliostracina | status added | junior objective synonym of *Lioparia* (J&A p.104) |

**Families** — the J&A family (and Adrain 2011 where it bears) added beside the older placement,
which is kept: Protopliomerops (Pliomeridae, J&A p.102, Adrain p.3), Wutingaspis (Redlichiidae,
J&A p.130; Kobayashi's Dolerolenidae is still a family in Adrain 2011), Yosimuraspis
(Remopleurididae, J&A p.132), Aotiaspis (Remopleurididae, J&A p.12; Adrain p.4 includes
Richardsonellidae), Platysaukia (Saukiidae, J&A p.97; Adrain p.5 includes Saukiidae in
Dikelocephalidae, which agrees with the page's Sohn & Choi 2005), Prolloydia (Kaolishaniidae,
J&A p.101), Mapania (Mapaniidae, J&A p.73).

**Junior synonyms in J&A** — a status sentence and a J&A bullet on the genus page and its
species pages: Parabasilicus, Basiliella (→ Basilicus), Coreanocephalus (→ Changia), Iwayaspis
(→ Pseudoyuepingia), Komaspis (→ Irvingella), Lakella (→ Richardsonella), Leiostegioides
(→ Chosenia), Mesocrepicephalus (→ Crepicephalina), Saukiandops (→ Eoredlichia), Dainellicauda
(→ Asaphopsoides), Hederacauda (→ Pterocephalia), Innitagnostus (→ Agnostus or Micragnostus).
Where later papers in the library still use the name, they are cited beside it, not overruled:
Asioptychaspis (Kihm et al. 2013, Park & Kihm 2015, Choi et al. 2016), Akoldinioidia (Park &
Kihm 2015), Peratagnostus (Lee & Choi 1994, 1995; 정 & 최 2007), Placosema (박 et al. 2007).
Two species that had two pages were merged: Parabasilicus shirakii → **Basilicus shirakii**
(Kobayashi 1930 described it in *Basilicus*), Iwayaspis asaphoides → **Pseudoyuepingia
asaphoides** (Lee & Choi 1996 p.12).

Genus pages that are junior synonyms were kept (with the status), not merged into the senior
genus: subjective synonymy is an opinion, and several are disputed in the library.

## Correction the same day (from the trilobase session)

The J&A copy cited (doc 5065) has OCR misreadings, and two changes were built on them:

- **Quadraticephalus.** Doc 5065 reads "Quadraticcephalus", and so do the scans of Sun 1924 and
  Kobayashi 1960 — but in the same scans the capitalised headings read "QUADRATICEPHALUS", and
  copy doc 10806 p.107 reads "Quadraticephalus SUN, 1924". The double c is an OCR artefact.
  The pages first moved to the cc spelling were moved back (topics/Quadraticephalus fauna,
  taxa/Quadraticephalus elongatus), Quadraticcephalus coreanicus was moved to the single c,
  and the cc form stays only as an alias so OCR text still finds the page.
- **Peratagnostus** is a junior synonym of *Phaldagnostus* (copies doc 10806 and 4183, p.93),
  not *Phalagnostus*. Fixed on both species pages.

Every other J&A entry cited was checked against copy doc 10806 (and 4183 where 10806 has no
entry): they agree. Lesson: check a name against a second copy or the capitalised heading
before acting on one OCR reading.

## Where the first (SCODA-only) review was wrong

- *Quadraticephalus*: SCODA's spelling was right; it was the OCR that was wrong (above).
- Platysaukia's Dikelocephalidae is Adrain 2011's placement, not an error.
- Wutingaspis and Yosimuraspis: older families that Adrain 2011 still recognises — a difference
  of placement, not an error.
- Anomocare 1878 is Kobayashi's own heading, not a misreading.

## SCODA (trilobita 0.3.5) — reported to the trilobase session

Its answer: *Quadraticephalus* spelling right but is_valid wrong (it has a SYNONYM_OF Changia
assertion; 97 genera have the same contradiction, is_valid copied from the old DB);
*Peratagnostus* → *Phaldagnostus* right (our OCR was wrong); *Innitagnostus* a real parsing
error (18 synonym lines of the form "X or Y", "X (=Z)"); Adrain 2011's "Includes …" notes not
applied (about 27 pairs; 71 genera in profile 1: Saukiidae 32, Pagodiidae 19, Pilekiidae 17,
Bohemillidae 2, Scutelluidae 1). Fixes and a re-release are with the user there.

## Phalagnostus vs Phaldagnostus (literature check, same day)

The deciding entries were read from page images rendered from the PDFs, not from OCR text.

**They are two different genera, and both names are correct.**

- *Phalagnostus* Howell, 1955 (J. Paleont. 29: 925; heading seen in the image, doc 7142 p.2).
  - Type species *Battus nudus* Beyrich, 1845; Jince Fm, Czech Republic; Middle Cambrian.
  - J&A p.94 places it in Agnostidae (image, doc 4183). Pratt 1992 erected Phalagnostidae for it.
  - Senior synonym of *Phalacromina* Kobayashi, 1962 (J&A p.94; Treatise 1997, doc 2113 p.50).
- *Phaldagnostus* Ivshin in Khalfin, 1960.
  - Type species *P. orbiformis*; Kulbich Fm, Kazakhstan; Upper Cambrian.
  - J&A p.95 places it in Agnostina, family uncertain (image, doc 4183).
  - Treatise 1997 (doc 2113 p.50): "type specimen has never been satisfactorily illustrated …
    does not permit distinction between this and other effaced genera".

**What is disputed is whether *Peratagnostus* Öpik, 1967 is a synonym of *Phaldagnostus*.**

- J&A p.93 (image, all three copies): "j.s.s. of Phaldagnostus, fide SHERGOLD, 1982".
- J&A p.78 (image): *Monaxagnostus* is a "j.s.s. of Peratagnostus (=Phaldagnostus), fide PENG &
  ROBISON, 2000". This says the same thing as p.93; it is not a reverse synonymy, as I first read it.
- J&A p.151 (image): the family list has "Peratagnostus (=Monaxagnostus), Phaldagnostus" as two
  separate genera. J&A is inconsistent with itself here.
- Treatise 1997 (Shergold & Laurie, later than Shergold 1982): *Peratagnostus* is a valid genus
  in Spinagnostidae (doc 2113 p.27), and *Phaldagnostus* is unrecognisable (p.50).
- Shergold 1982 and Peng & Robison 2000 are not in the library.
  - Rushton (doc 1233 p.11) and Pratt 1992 (doc 10776 p.12) report Shergold's argument.
  - Pratt still uses *Peratagnostus*.
- Every later paper in the library uses *Peratagnostus*: Paterson & Laurie 2004, Choi et al.
  2004 and Choi et al. 2016.
- Robison 1994 (doc 7732 p.42) calls *Peratagnostus* and *Phalagnostus* (with an l, not
  *Phaldagnostus*) "closely related"; this is not a synonymy.

**Errors found on the way:**

| Where | What the text says | What is printed | Kind of error |
|---|---|---|---|
| doc 5065 p.93 | OCR "Phalagnostus" | "Phaldagnostus" | OCR |
| Treatise 1959, doc 3903 p.201 | OCR "Phalagnostus HOWELL, 1935" | "1955" | OCR |
| Rudolph 1994, doc 1690 p.150 | "Phalagnostus HOWELL 1935" | the same | the author's own error |

Lu & Lin 1989 (doc 3994 p.100) gives "Phalagnostus Whitehouse, 1936". This is probably the
authors' error; it was not checked against the image.

**The wiki is left as it is.** The *Peratagnostus* species pages say "J&A list the genus as a
j.s.s. of *Phaldagnostus* following Shergold 1982; later papers use *Peratagnostus*", which
matches all of the above. A line on the Treatise 1997 treatment could be added.

## Not done

- Non-trilobite taxon pages (about 50: brachiopods, molluscs, conodonts …) were not checked.
- Genera named after 2002 (Jiulongshania, Taebaeksaukia, Gumunsoia …) cannot be checked here.
- Ingest rules: look a genus up in SCODA at ingest, flag names one or two letters from a known
  genus as possible OCR errors, and never fold two different genus names into one page
  (Bailiella → Basiliella happened in name resolution).
