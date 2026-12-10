"""Ingest: one paper into the library wiki (devlog 20261210_P02; the schema is wiki/schema/AGENTS.md).

1. Read the paper: its bibliography and OCR text, page-marked. A long one is read in
   windows (notes per window), then summarised from the notes.
2. The model returns a summary, key points and the entities the paper treats — taxa,
   formations, localities, topics — each with facts and pages (JSON, checked here).
3. Each entity page gets this paper's facts as `## Literature` bullets (made by code, so the
   citations are exact), and the model rewrites its `## Overview` from all the bullets.
4. The paper page is written; its `Cites`/`Cited by` come from the references, not the model.
5. index.md is rebuilt, log.md gets a line, and it all becomes one git commit.

The model only writes prose and picks names; paths, links and citations are made and
checked here. Ingests run one at a time (store.lock): they write shared pages.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.utils import timezone

from library.models import Document, InfoExtraction, ItemCollection, ItemFile, Reference
from library.queries import hidden_collection_ids
from library.text_view import page_texts
from papermeister import biblio
from pipeline.ocr_stage import load_json

from . import store
from .models import WikiIngest

log = logging.getLogger('pmserver.wiki')

KINDS = ('taxon', 'formation', 'locality', 'topic')
MAX_ENTITIES = 12
MAX_FACTS = 3
MAX_POINTS = 8
#: Characters of OCR text the model reads at once; a longer paper is read in windows.
WINDOW = 36000
MAX_WINDOWS = 24
#: Bullets of an entity's Literature the overview is written from (the newest).
OVERVIEW_BULLETS = 60

Ask = Callable[[str, int], str]


class IngestError(Exception):
    pass


# ── the model ──────────────────────────────────────────────────────────────

def qwen(prompt: str, max_tokens: int) -> str:
    if not settings.PMSERVER_LLM_URL:
        raise IngestError('no LLM configured (PMSERVER_LLM_URL)')
    return biblio._call_qwen(prompt, settings.PMSERVER_LLM_URL, max_tokens=max_tokens, read_timeout=600,
                             retries=1, label='wiki')


def parse_json(text: str) -> dict:
    """The JSON object in a reply (fences and chatter around it ignored)."""
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', (text or '').strip())
    start = text.find('{')
    if start < 0:
        raise IngestError('the model gave no JSON')
    try:
        # The first object; anything after it (a second object, a remark) is ignored.
        out, _end = json.JSONDecoder().raw_decode(text[start:])
    except ValueError as exc:
        raise IngestError(f'the model gave bad JSON: {exc}') from None
    if not isinstance(out, dict):
        raise IngestError('the model gave JSON that is not an object')
    return out


# ── the paper ──────────────────────────────────────────────────────────────

def _ascii(s: str) -> str:
    return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()


def first_author(doc: Document) -> str:
    first = (doc.authors or '').split(';')[0].strip()
    last = first.split(',')[0].strip() if ',' in first else (first.split()[-1] if first.split() else '')
    return last


def paper_key(doc: Document) -> str:
    last = re.sub(r'[^a-z0-9]+', '', _ascii(first_author(doc)).lower())[:24] or 'anon'
    year = re.sub(r'\D', '', doc.year or '')[:4] or 'nd'
    return f'{last}-{year}-{doc.sha256[:8]}'


def paper_page(doc: Document) -> str:
    return f'papers/{paper_key(doc)}'


def paper_label(doc: Document) -> str:
    names = [a.strip() for a in (doc.authors or '').split(';') if a.strip()]
    lasts = [n.split(',')[0].strip() if ',' in n else n.split()[-1] for n in names if n.split()]
    who = (lasts[0] if len(lasts) == 1 else f'{lasts[0]} & {lasts[1]}' if len(lasts) == 2
           else f'{lasts[0]} et al.' if lasts else 'Anon.')
    who = who.title() if who.isupper() else who
    return f'{who} {(doc.year or "n.d.")[:4]}'


def shareable(doc: Document) -> bool:
    """In someone's library outside their private collections, and that someone is in a
    group: what the wiki may hold (its readers are the groups)."""
    files = ItemFile.objects.filter(document=doc, item__trashed=False, item__removed_at__isnull=True,
                                    item__source__user__groups__isnull=False)
    for owner in set(files.values_list('item__source__user_id', flat=True)):
        hidden = hidden_collection_ids([owner])
        own = files.filter(item__source__user_id=owner)
        if not hidden or own.filter(~Exists(ItemCollection.objects.filter(
                item=OuterRef('item'), collection_id__in=hidden))).exists():
            return True
    return False


def page_marked_text(doc: Document) -> list[str]:
    """Each page's text, from 1, as `=== p.N ===` blocks (empty pages left out)."""
    from assistant.tools import page_text  # the assistant's reading of the OCR layout
    raw = load_json(doc)
    if raw is None:
        raise IngestError('no OCR text')
    out = []
    for i, markup in enumerate(page_texts(raw)):
        text = page_text(markup).strip()
        if text:
            out.append(f'=== p.{i + 1} ===\n{text}')
    if not out:
        raise IngestError('the OCR text is empty')
    return out


def windows(blocks: list[str]) -> list[str]:
    total = sum(len(b) for b in blocks)
    size = max(WINDOW, total // MAX_WINDOWS + 1)
    out, cur = [], ''
    for b in blocks:
        if cur and len(cur) + len(b) > size:
            out.append(cur)
            cur = ''
        cur += b[:size] + '\n\n'
    if cur:
        out.append(cur)
    return out


def bibliography(doc: Document) -> str:
    info = InfoExtraction.objects.filter(document=doc).order_by('-extracted_at', '-id').first()
    lines = [f'Title: {doc.title}', f'Authors: {doc.authors}', f'Year: {doc.year}', f'Journal: {doc.journal}']
    if info and info.abstract:
        lines.append(f'Abstract: {info.abstract[:2500]}')
    return '\n'.join(lines)


RULES = """Rules:
- Entities are what the paper substantively treats (describes, revises, dates, maps, discusses at
  length) — not every name it mentions. type is one of: taxon, formation, locality, topic.
- taxon: a taxon of any rank, its name as accepted in the paper, WITHOUT authority or year
  ("Glyptagnostus reticulatus", "Eurekiidae"). formation: a group, formation or member
  ("Machari Formation"). locality: a place, section or area ("Yeongwol", "Seokgaejae section").
  topic: a concept, problem, method or time interval ("Cambrian–Ordovician boundary").
- aliases: other spellings or synonyms the paper itself uses (may be empty).
- A fact is one specific sentence from this paper (occurrence, age, zone, diagnosis, revision,
  interpretation), with the PDF page (the number in "=== p.N ===") where it is stated.
- English. Names as printed. No facts that are not in the text."""


def _analyse_prompt(biblio_text: str, text: str) -> str:
    return f"""You are writing a page for a paleontology literature wiki about ONE paper.

{biblio_text}

The paper's OCR text, with page markers:
<<<
{text}
>>>

Return ONLY a JSON object:
{{"summary": "1-3 paragraphs: what the paper is, what it does and finds (markdown, no headings)",
 "key_points": [{{"text": "one sentence", "page": 3}}],
 "entities": [{{"type": "taxon", "name": "...", "aliases": [], "facts": [{{"text": "...", "page": 7}}]}}]}}
At most {MAX_POINTS} key points and {MAX_ENTITIES} entities, each with 1-{MAX_FACTS} facts.
{RULES}"""


def _notes_prompt(biblio_text: str, text: str, n: int, of: int) -> str:
    return f"""You are taking notes on part {n} of {of} of ONE long paper, for a paleontology literature wiki.

{biblio_text}

This part's OCR text, with page markers:
<<<
{text}
>>>

Return ONLY a JSON object:
{{"key_points": [{{"text": "one sentence", "page": 3}}],
 "entities": [{{"type": "taxon", "name": "...", "aliases": [], "facts": [{{"text": "...", "page": 7}}]}}]}}
At most 5 key points and {MAX_ENTITIES} entities for this part, each with 1-{MAX_FACTS} facts.
{RULES}"""


def _summary_prompt(biblio_text: str, opening: str, points: list[dict]) -> str:
    notes = '\n'.join(f'- {p["text"]} (p. {p["page"]})' for p in points)
    return f"""You are writing the summary of ONE long paper for a paleontology literature wiki.

{biblio_text}

Its opening pages:
<<<
{opening}
>>>

Notes taken through the whole paper:
{notes}

Return ONLY a JSON object:
{{"summary": "1-3 paragraphs: what the paper is, what it does and finds (markdown, no headings)",
 "key_points": [{{"text": "one sentence", "page": 3}}]}}
At most {MAX_POINTS} key points, chosen from the notes, keeping their pages. English."""


def _page(v, last: int) -> int | None:
    try:
        n = int(str(v).strip().lstrip('p.').strip())
    except ValueError:
        return None
    return n if 1 <= n <= last else None


def _points(raw, last: int, n: int) -> list[dict]:
    out = []
    for p in raw if isinstance(raw, list) else []:
        if isinstance(p, dict) and str(p.get('text', '')).strip():
            out.append({'text': ' '.join(str(p['text']).split())[:400], 'page': _page(p.get('page'), last)})
    return out[:n]


def _entities(raw, last: int) -> list[dict]:
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict):
            continue
        kind = str(e.get('type', '')).strip().lower()
        name = store.clean_name(str(e.get('name', '')))
        if kind not in KINDS or not name:
            continue
        aliases = [store.clean_name(str(a)) for a in (e.get('aliases') or []) if isinstance(a, str)]
        out.append({'type': kind, 'name': name, 'aliases': [a for a in aliases if a and a != name][:6],
                    'facts': _points(e.get('facts'), last, MAX_FACTS)})
    return out


def _merge_entities(groups: list[list[dict]]) -> list[dict]:
    """Entities from several windows: one per (type, name), facts pooled; the most-supported first."""
    seen: dict = {}
    for group in groups:
        for e in group:
            k = (e['type'], e['name'].casefold())
            if k in seen:
                seen[k]['facts'] += e['facts']
                seen[k]['aliases'] = list(dict.fromkeys(seen[k]['aliases'] + e['aliases']))
            else:
                seen[k] = {**e, 'facts': list(e['facts'])}
    ranked = sorted(seen.values(), key=lambda e: -len(e['facts']))[:MAX_ENTITIES]
    for e in ranked:
        e['facts'] = e['facts'][:MAX_FACTS]
    return ranked


def analyse(doc: Document, ask: Ask) -> tuple[dict, int]:
    """The model's reading of the paper (summary, key points, entities) and the calls it took."""
    blocks = page_marked_text(doc)
    last = int(re.match(r'=== p\.(\d+)', blocks[-1]).group(1))
    bib = bibliography(doc)
    parts = windows(blocks)
    if len(parts) == 1:
        out = parse_json(ask(_analyse_prompt(bib, parts[0]), 6000))
        return {'summary': str(out.get('summary', '')).strip(), 'key_points': _points(out.get('key_points'), last, MAX_POINTS),
                'entities': _merge_entities([_entities(out.get('entities'), last)])}, 1
    points, groups, failed = [], [], 0
    for i, part in enumerate(parts, 1):
        try:
            notes = parse_json(ask(_notes_prompt(bib, part, i, len(parts)), 5000))
        except IngestError as exc:      # one bad window of many: go on without it
            failed += 1
            log.warning('doc %s window %d/%d: %s', doc.pk, i, len(parts), exc)
            continue
        points += _points(notes.get('key_points'), last, 5)
        groups.append(_entities(notes.get('entities'), last))
    if failed * 2 > len(parts):
        raise IngestError(f'the model failed on {failed} of {len(parts)} parts')
    out = parse_json(ask(_summary_prompt(bib, parts[0][:8000], points), 4000))
    return {'summary': str(out.get('summary', '')).strip(), 'key_points': _points(out.get('key_points'), last, MAX_POINTS),
            'entities': _merge_entities(groups)}, len(parts) + 1


# ── entity pages ───────────────────────────────────────────────────────────

def _names(kind: str) -> dict[str, str]:
    """casefolded name or alias → page, for the pages of a kind."""
    out = {}
    for page in store.pages(kind):
        out[page.split('/', 1)[1].casefold()] = page
        meta, _body = store.front_matter(store.read(page))
        for a in (meta.get('aliases') or '').strip('[]').split(','):
            a = a.strip().strip('"\'')
            if a:
                out.setdefault(a.casefold(), page)
    return out


def resolve(kind: str, name: str, aliases: list[str], known: dict[str, str]) -> str:
    """The page an entity belongs on: an existing one by name, alias or a near-identical
    spelling, else a new one under its own name."""
    for n in [name, *aliases]:
        if n.casefold() in known:
            return known[n.casefold()]
    close = difflib.get_close_matches(name.casefold(), list(known), n=1, cutoff=0.93)
    if close:
        return known[close[0]]
    return f'{store.DIRS[kind]}/{name}'


def _entity_text(page: str, kind: str, name: str, aliases: list[str], text: str | None) -> str:
    if text is None:
        return (f'---\ntype: {kind}\nname: {name}\naliases: [{", ".join(aliases)}]\n---\n# {name}\n\n'
                '## Overview\n_Not written yet._\n\n## Literature\n')
    if aliases:
        meta, _body = store.front_matter(text)
        have = [a.strip() for a in (meta.get('aliases') or '').strip('[]').split(',') if a.strip()]
        new = list(dict.fromkeys(have + [a for a in aliases if a != page.split('/', 1)[1]]))
        if new != have:
            text = re.sub(r'^aliases:.*$', f'aliases: [{", ".join(new)}]', text, count=1, flags=re.M) \
                if re.search(r'^aliases:', text, re.M) else text
    return text


def add_literature(text: str, key: str, label: str, facts: list[dict]) -> str:
    """This paper's bullets in `## Literature`, replacing any it had there."""
    span = store.section(text, 'Literature')
    body = text[span[0]:span[1]] if span else ''
    kept = [line for line in body.splitlines() if line.strip() and not line.startswith(f'- [[papers/{key}')]
    for f in facts:
        where = f' p.{f["page"]}' if f['page'] else ''
        kept.append(f'- [[papers/{key}|{label}]]{where} — {f["text"]}')
    return store.set_section(text, 'Literature', '\n'.join(kept))


CITE = re.compile(r'\[\[papers/([^\]\|#]+)(?:\|[^\]]*)?\]\]')


def _overview_prompt(kind: str, name: str, overview: str, bullets: list[str]) -> str:
    return f"""You keep the page on the {kind} "{name}" in a paleontology literature wiki.

Its current overview:
<<<
{overview}
>>>

What the papers in the library say about it (one bullet per statement, with its source):
{chr(10).join(bullets)}

Write the new overview: a short synthesis, at most 250 words, of what these papers say — what it
is, its age and occurrence, how it was treated and revised, where papers disagree (give both
views). End EVERY sentence with its source(s), copied exactly from the bullets, like
[[papers/kim-2021-ab12cd34]] p.12. Use no source that is not in the bullets and add nothing they
do not say. English. Return ONLY the overview text (markdown, no heading)."""


def rewrite_overview(page: str, text: str, ask: Ask) -> str:
    meta, _body = store.front_matter(text)
    span = store.section(text, 'Literature')
    bullets = [b for b in (text[span[0]:span[1]] if span else '').splitlines() if b.startswith('- ')]
    if not bullets:
        return text
    old = store.section(text, 'Overview')
    overview = text[old[0]:old[1]].strip() if old else ''
    reply = ask(_overview_prompt(meta.get('type', 'entity'), meta.get('name') or page.split('/', 1)[1],
                                 overview, bullets[-OVERVIEW_BULLETS:]), 1500).strip()
    reply = re.sub(r'^```(?:markdown)?\s*|\s*```$', '', reply).strip()
    allowed = {m.group(1) for b in bullets for m in CITE.finditer(b)}
    cited = {m.group(1) for m in CITE.finditer(reply)}
    if not reply or not cited or not cited <= allowed:
        # No sources, or sources it was not given: keep what was there.
        log.warning('overview of %s refused (cited %s)', page, sorted(cited - allowed)[:5])
        return text
    return store.set_section(text, 'Overview', reply, before='Literature')


# ── the paper page ─────────────────────────────────────────────────────────

def _held(docs) -> list[Document]:
    return sorted({d for d in docs if d is not None and shareable(d)}, key=lambda d: (d.year or '', d.pk))


def cites_of(doc: Document) -> list[Document]:
    return _held(Document.objects.filter(pk__in=Reference.objects.filter(citing=doc, resolved__isnull=False)
                                         .exclude(resolved=doc).values('resolved')))


def cited_by_of(doc: Document) -> list[Document]:
    return _held(Document.objects.filter(pk__in=Reference.objects.filter(resolved=doc).exclude(citing=doc)
                                         .values('citing')))


def _doc_list(docs: list[Document]) -> str:
    return '\n'.join(f'- [[{paper_page(d)}|{paper_label(d)}]] {_q(d.title)[:200]}' for d in docs) or '_None._'


def _q(v: str) -> str:
    """A bibliographic value on one line, without markup (titles carry <i> from Zotero)."""
    return ' '.join(re.sub(r'<[^<>]*>', '', str(v or '')).split()).replace('---', '—')


def paper_text(doc: Document, reading: dict, covers: dict[str, list[str]]) -> str:
    front = (f'---\ntype: paper\nsha256: {doc.sha256}\ntitle: {_q(doc.title)}\nauthors: {_q(doc.authors)}\n'
             f'year: {_q(doc.year)}\njournal: {_q(doc.journal)}\ndoi: {_q(doc.doi)}\n---\n')
    head = f'# {_q(doc.title) or paper_label(doc)}\n\n**{_q(doc.authors)}** ({_q(doc.year) or "n.d."})'
    head += f'. *{_q(doc.journal)}*.' if doc.journal else '.'
    points = '\n'.join(f'- {p["text"]}' + (f' (p. {p["page"]})' if p['page'] else '') for p in reading['key_points'])
    names = {'taxon': 'Taxa', 'formation': 'Formations', 'locality': 'Localities', 'topic': 'Topics'}
    cover = '\n'.join(f'- {names[k]}: ' + ', '.join(f'[[{p}]]' for p in covers[k]) for k in KINDS if covers.get(k))
    return (f'{front}{head}\n\n## Summary\n{reading["summary"] or "_No summary._"}\n\n'
            f'## Key points\n{points or "_None._"}\n\n## Covers\n{cover or "_None._"}\n\n'
            f'## Cites (in the library)\n{_doc_list(cites_of(doc))}\n\n'
            f'## Cited by (in the library)\n{_doc_list(cited_by_of(doc))}\n')


def refresh_cited_by(doc: Document) -> None:
    """A paper page's `Cited by` from the references, if it has a page."""
    page = paper_page(doc)
    if store.exists(page):
        store.write_page(page, store.set_section(store.read(page), 'Cited by (in the library)',
                                                 _doc_list(cited_by_of(doc))))


# ── index and log ──────────────────────────────────────────────────────────

def _one_line(page: str, text: str) -> str:
    meta, body = store.front_matter(text)
    if meta.get('type') == 'paper':
        return f'{meta.get("authors", "")[:80]} ({meta.get("year", "")}) {meta.get("title", "")[:160]}'.strip()
    span = store.section(text, 'Overview')
    first = re.split(r'(?<=[.!?])\s', store.LINK.sub(lambda m: m.group(3) or m.group(1).split('/')[-1],
                                                     (text[span[0]:span[1]] if span else '').strip()), maxsplit=1)[0]
    first = re.sub(r'\s*p\.\d+', '', first)
    return first[:160] if first and not first.startswith('_') else ''


def rebuild_index() -> None:
    names = {'taxon': 'Taxa', 'formation': 'Formations', 'locality': 'Localities', 'topic': 'Topics', 'paper': 'Papers'}
    parts = ['# Index\n', 'Every page of the wiki, by kind (rebuilt by the server at each change).\n']
    for kind in (*KINDS, 'paper'):
        pages = store.pages(kind)
        parts.append(f'\n## {names[kind]} ({len(pages)})\n')
        for p in pages:
            line = _one_line(p, store.read(p))
            label = p.split('/', 1)[1]
            parts.append(f'- [[{p}|{label}]]' + (f' — {line}' if line and kind != 'paper' else f' — {line}' if line else ''))
    store.write_page(store.INDEX, '\n'.join(parts))


def append_log(kind: str, who: str, what: str) -> None:
    path = store.path_of(store.LOG)
    text = path.read_text(encoding='utf-8') if path.exists() else '# Log\n'
    path.write_text(text.rstrip('\n') + f'\n\n## [{timezone.localdate().isoformat()}] {kind} | {who} | {what}\n', encoding='utf-8')


# ── one paper ──────────────────────────────────────────────────────────────

def ingest(doc: Document, ask: Ask = qwen) -> WikiIngest:
    """Ingest one paper (under the wiki lock); never raises — the record says what happened."""
    rec, _created = WikiIngest.objects.get_or_create(document=doc)
    rec.state, rec.attempts, rec.error = WikiIngest.RUNNING, rec.attempts + 1, ''
    rec.save(update_fields=['state', 'attempts', 'error', 'updated_at'])
    started = time.monotonic()
    calls = [0]

    def counted(prompt: str, max_tokens: int) -> str:
        calls[0] += 1
        return ask(prompt, max_tokens)

    if not shareable(doc):
        rec.state, rec.error = WikiIngest.SKIPPED, 'not shared with any group'
        rec.save(update_fields=['state', 'error', 'updated_at'])
        return rec
    with store.lock():
        store.ensure()
        try:
            reading, _n = analyse(doc, counted)
            key, label = paper_key(doc), paper_label(doc)
            covers: dict[str, list[str]] = {k: [] for k in KINDS}
            touched = []
            for e in reading['entities']:
                page = resolve(e['type'], e['name'], e['aliases'], _names(e['type']))
                text = _entity_text(page, e['type'], e['name'], e['aliases'],
                                    store.read(page) if store.exists(page) else None)
                text = add_literature(text, key, label, e['facts'] or [{'text': 'Treated in this paper.', 'page': None}])
                text = rewrite_overview(page, text, counted)
                touched.append(store.write_page(page, text))
                if page not in covers[e['type']]:
                    covers[e['type']].append(page)
            page = store.write_page(paper_page(doc), paper_text(doc, reading, covers))
            for cited in cites_of(doc):
                refresh_cited_by(cited)
            rebuild_index()
            append_log('ingest', 'PaperMeister', f'[[{page}|{label}]] {_q(doc.title)[:120]}')
            commit = store.commit(f'ingest: {label} — {_q(doc.title)[:100]}')
        except Exception as exc:  # noqa: BLE001 — one paper's failure is recorded, the batch goes on
            store._git('reset', '-q', '--hard', 'HEAD', check=False)
            store._git('clean', '-q', '-fd', check=False)
            rec.state, rec.error = WikiIngest.FAILED, str(exc)[:2000]
            rec.seconds, rec.llm_calls = round(time.monotonic() - started, 1), calls[0]
            rec.save(update_fields=['state', 'error', 'seconds', 'llm_calls', 'updated_at'])
            log.warning('wiki ingest %s failed: %s', doc.pk, exc)
            return rec
    rec.state, rec.page, rec.commit, rec.touched = WikiIngest.DONE, page, commit, [page, *touched]
    rec.seconds, rec.llm_calls = round(time.monotonic() - started, 1), calls[0]
    rec.save()
    log.info('wiki ingest %s: %s, %d pages, %d calls, %.0f s', doc.pk, page, len(rec.touched), calls[0], rec.seconds)
    return rec
