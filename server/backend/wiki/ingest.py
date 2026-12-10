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
#: Entities a paper may bring: 12 for a short paper, more for a long one (entity_cap).
MAX_ENTITIES = 12
MAX_ENTITIES_LONG = 40
#: Topics a paper may bring: a paper's own small notions belong in the facts of a broader page.
MAX_TOPICS = 3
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


# Korean surnames as they are usually written in English; others by Revised Romanization.
SURNAMES = {
    '김': 'kim', '이': 'lee', '박': 'park', '최': 'choi', '정': 'jung', '강': 'kang', '조': 'cho', '윤': 'yoon',
    '장': 'jang', '임': 'lim', '한': 'han', '오': 'oh', '서': 'seo', '신': 'shin', '권': 'kwon', '황': 'hwang',
    '안': 'ahn', '송': 'song', '류': 'ryu', '유': 'yoo', '홍': 'hong', '전': 'jeon', '고': 'ko', '문': 'moon',
    '양': 'yang', '손': 'sohn', '배': 'bae', '백': 'baek', '허': 'heo', '노': 'noh', '심': 'shim', '하': 'ha',
    '곽': 'kwak', '성': 'sung', '차': 'cha', '주': 'joo', '우': 'woo', '구': 'koo', '민': 'min', '진': 'jin',
    '지': 'ji', '엄': 'eom', '채': 'chae', '원': 'won', '천': 'chun', '방': 'bang', '공': 'kong', '현': 'hyun',
    '함': 'ham', '변': 'byun', '염': 'yeom', '여': 'yeo', '추': 'choo', '도': 'do', '석': 'seok', '선': 'sun',
    '설': 'seol', '길': 'gil', '연': 'yeon', '표': 'pyo', '명': 'myung', '기': 'ki', '반': 'ban', '남': 'nam',
    '경': 'kyung', '국': 'kook', '맹': 'maeng', '탁': 'tak', '옥': 'ok', '육': 'yook', '은': 'eun', '편': 'pyun',
}
_INITIAL = ['g', 'kk', 'n', 'd', 'tt', 'r', 'm', 'b', 'pp', 's', 'ss', '', 'j', 'jj', 'ch', 'k', 't', 'p', 'h']
_MEDIAL = ['a', 'ae', 'ya', 'yae', 'eo', 'e', 'yeo', 'ye', 'o', 'wa', 'wae', 'oe', 'yo', 'u', 'wo', 'we', 'wi',
           'yu', 'eu', 'ui', 'i']
_FINAL = ['', 'k', 'k', 'k', 'n', 'n', 'n', 't', 'l', 'k', 'm', 'l', 'l', 'l', 'p', 'l', 'm', 'p', 'p', 't', 't',
          'ng', 't', 't', 'k', 't', 'p', 't']


def romanize(hangul: str) -> str:
    """Hangul syllables in Latin letters (Revised Romanization, no sound changes); others kept."""
    out = []
    for ch in hangul:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            out.append(_INITIAL[code // 588] + _MEDIAL[code % 588 // 28] + _FINAL[code % 28])
        else:
            out.append(ch)
    return ''.join(out)


def _latin_surname(last: str) -> str:
    if last and all(0xAC00 <= ord(c) < 0xAC00 + 11172 for c in last):
        # "손장원" (no comma): the first syllable is the surname; "손" as given in "손, 장원".
        return SURNAMES.get(last[0]) or romanize(last[0])
    return _ascii(last)


def paper_key(doc: Document) -> str:
    last = re.sub(r'[^a-z0-9]+', '', _latin_surname(first_author(doc)).lower())[:24] or 'anon'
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
  ("Glyptagnostus reticulatus", "Eurekiidae"). A biozone or a fauna is NOT a taxon: it is a topic
  named "<taxon> Zone" or "<taxon> fauna". Spell names as the paper's systematic part does; the
  OCR text has misreadings — when a name is spelled several ways, use the spelling the paper uses
  most, and keep "(?)" or "cf." as printed.
- formation: a group, formation or member ("Machari Formation"). locality: a place, section or
  area ("Yeongwol", "Seokgaejae section"). Use the current English names below, giving the
  paper's own spelling as an alias.
- topic: a broad concept, problem, method, time interval, biozone or fauna that other papers would
  also treat ("Cambrian–Ordovician boundary", "trilobite ontogeny", "Glyptagnostus reticulatus
  Zone"). At most {max_topics} topics. Not this paper's own labels or sub-aspects ("Surface 1",
  "depletion phase"): put those in a fact of the broader topic. Reuse an existing page name
  below when it fits.
- aliases: other spellings or synonyms the paper itself uses (may be empty).
- A fact is one specific sentence from this paper (occurrence, age, zone, diagnosis, revision,
  interpretation), with the PDF page (the number in "=== p.N ===") where the statement BEGINS.
- English. No facts that are not in the text.

{names}"""


def entity_cap(pages: int) -> int:
    """Entities kept from a paper: 12 up to 20 pages, then one more per 8 pages, at most 40."""
    return min(MAX_ENTITIES_LONG, MAX_ENTITIES + max(0, pages - 20) // 8)


def schema_part(heading: str) -> str:
    """A section of the live AGENTS.md (people edit it; ingest follows it)."""
    path = store.root() / store.SCHEMA_FILE
    text = path.read_text(encoding='utf-8') if path.exists() else ''
    span = store.section(text, heading)
    return text[span[0]:span[1]].strip() if span else ''


def known_names() -> str:
    """The names table of the schema and the existing formation, locality and topic pages."""
    parts = []
    table = schema_part('Names')
    if table:
        parts.append('Current English names (and older or other spellings):\n' + table)
    for kind in ('formation', 'locality', 'topic'):
        names = [p.split('/', 1)[1] for p in store.pages(kind)][:300]
        if names:
            parts.append(f'Existing {kind} pages: ' + '; '.join(names))
    return '\n\n'.join(parts)


def _rules(names: str) -> str:
    return RULES.format(max_topics=MAX_TOPICS, names=names)


def _analyse_prompt(biblio_text: str, text: str, cap: int = MAX_ENTITIES, names: str = '') -> str:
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
At most {MAX_POINTS} key points and {cap} entities, each with 1-{MAX_FACTS} facts.
{_rules(names)}"""


def _notes_prompt(biblio_text: str, text: str, n: int, of: int, names: str = '') -> str:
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
{_rules(names)}"""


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
At most {MAX_POINTS} key points, chosen from the notes, keeping their pages. English. Write about
the paper directly — never "the notes", "the provided text" or "based on"."""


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
        printed = ' '.join(str(e.get('name', '')).split())
        # "Megagraulos (?) semicircularis": a page name cannot hold "?", the alias line can.
        name = store.clean_name(re.sub(r'\s*\((?:\?|\s*)\)\s*', ' ', printed))
        if kind not in KINDS or not name:
            continue
        aliases = [store.clean_name(str(a)) for a in (e.get('aliases') or []) if isinstance(a, str)]
        if '(?)' in printed:
            aliases.insert(0, printed.replace(',', ''))
        out.append({'type': kind, 'name': name, 'aliases': [a for a in aliases if a and a != name][:6],
                    'facts': _points(e.get('facts'), last, MAX_FACTS)})
    return out


def _merge_entities(groups: list[list[dict]], cap: int = MAX_ENTITIES) -> list[dict]:
    """Entities from several windows: one per (type, name), facts pooled; the most-supported
    first, at most `cap` and MAX_TOPICS topics."""
    seen: dict = {}
    for group in groups:
        for e in group:
            k = (e['type'], e['name'].casefold())
            if k in seen:
                seen[k]['facts'] += e['facts']
                seen[k]['aliases'] = list(dict.fromkeys(seen[k]['aliases'] + e['aliases']))
            else:
                seen[k] = {**e, 'facts': list(e['facts'])}
    ranked, topics = [], 0
    for e in sorted(seen.values(), key=lambda e: -len(e['facts'])):
        if e['type'] == 'topic':
            if topics >= MAX_TOPICS:
                continue
            topics += 1
        ranked.append(e)
    ranked = ranked[:cap]
    for e in ranked:
        e['facts'] = e['facts'][:MAX_FACTS]
    return ranked


def analyse(doc: Document, ask: Ask) -> tuple[dict, int]:
    """The model's reading of the paper (summary, key points, entities) and the calls it took."""
    blocks = page_marked_text(doc)
    last = int(re.match(r'=== p\.(\d+)', blocks[-1]).group(1))
    bib = bibliography(doc)
    parts = windows(blocks)
    cap, names = entity_cap(last), known_names()
    pages = {int(re.match(r'=== p\.(\d+)', b).group(1)): b for b in blocks}
    if len(parts) == 1:
        out = parse_json(ask(_analyse_prompt(bib, parts[0], cap, names), 6000))
        return checked({'summary': clean_prose(str(out.get('summary', ''))),
                        'key_points': _points(out.get('key_points'), last, MAX_POINTS),
                        'entities': _merge_entities([_entities(out.get('entities'), last)], cap)}, pages), 1
    points, groups, failed = [], [], 0
    for i, part in enumerate(parts, 1):
        try:
            notes = parse_json(ask(_notes_prompt(bib, part, i, len(parts), names), 5000))
        except IngestError as exc:      # one bad window of many: go on without it
            failed += 1
            log.warning('doc %s window %d/%d: %s', doc.pk, i, len(parts), exc)
            continue
        points += _points(notes.get('key_points'), last, 5)
        groups.append(_entities(notes.get('entities'), last))
    if failed * 2 > len(parts):
        raise IngestError(f'the model failed on {failed} of {len(parts)} parts')
    out = parse_json(ask(_summary_prompt(bib, parts[0][:8000], points), 4000))
    return checked({'summary': clean_prose(str(out.get('summary', ''))),
                    'key_points': _points(out.get('key_points'), last, MAX_POINTS),
                    'entities': _merge_entities(groups, cap)}, pages), len(parts) + 1


# ── checking what the model says against the pages ─────────────────────────

STOP = set('''about after also among another around based been being below between both cambrian could
described during each early either first from further genus have here into late later lower middle
most much only other over paper same several should since some species such than that their them
then there these they this those through under upper very were what when where which while with
within would zone formation trilobite trilobites'''.split())


def _terms(text: str) -> set[str]:
    """What identifies a statement on a page: its numbers and its uncommon words."""
    words = re.findall(r'[A-Za-z][A-Za-z\-]{3,}|\d+(?:\.\d+)?', text)
    return {w.lower() for w in words if w.lower() not in STOP and (w[0].isdigit() or len(w) >= 5 or w[0].isupper())}


def _latin(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) / len(letters) > 0.8


def check_page(text: str, page: int | None, pages: dict[int, str]) -> tuple[int | None, bool]:
    """The page a statement is on: the cited one if its terms are there, else the nearby page
    (±2) that has clearly more of them. And whether the statement is found at all — only
    judged on a paper written in Latin letters (an English fact on a Korean page shares few words)."""
    terms = _terms(text)
    if page is None or len(terms) < 3:
        return page, True
    def share(n: int) -> float:
        body = pages.get(n, '').lower()
        return sum(t in body for t in terms) / len(terms)
    if not _latin(pages.get(page, '')):
        return page, True           # an English statement against a Korean page: cannot judge by words
    here = share(page)
    # Not onto a reference list: its titles share words with anything the paper is about.
    near = [n for n in range(page - 2, page + 3) if n in pages and _latin(pages[n]) and not _references(pages[n])]
    best = max(near, key=lambda n: (share(n), -abs(n - page)), default=page)
    # Moved only when the cited page plainly lacks it and a near one plainly has it.
    if here < 0.5 and share(best) >= here + 0.25:
        page, here = best, share(best)
    return page, here >= 0.25


#: A reference-list entry: "Choi, D. K., 1998:", "Hong, P., Lee, J. G. and …, 2003." — a surname
#: and initials, then a year (a synonymy line starts with its year, so is not one).
ENTRY = re.compile(r'^[-*\s]*[A-Z][A-Za-z\'\-]+(?: [A-Z][A-Za-z\'\-]+)?,\s+(?:[A-Z]\.[\s\-]*)+.{0,200}?\b(?:1[89]\d\d|20[0-4]\d)')


def _references(text: str) -> bool:
    """A page that is mostly a reference list."""
    lines = [ln.strip() for ln in text.splitlines()[1:] if len(ln.strip()) > 30]
    return len(lines) >= 4 and sum(bool(ENTRY.match(ln)) for ln in lines) / len(lines) > 0.5


def checked(reading: dict, pages: dict[int, str]) -> dict:
    """Pages of facts and key points put right; facts the paper does not seem to state dropped."""
    moved = dropped = 0
    def fix(items: list[dict]) -> list[dict]:
        nonlocal moved, dropped
        out = []
        for it in items:
            page, found = check_page(it['text'], it['page'], pages)
            if not found:
                dropped += 1
                continue
            moved += page != it['page']
            out.append({**it, 'page': page})
        return out
    reading['key_points'] = fix(reading['key_points'])
    kept = []
    for e in reading['entities']:
        had = bool(e['facts'])
        e['facts'] = fix(e['facts'])
        if e['facts'] or not had:          # an entity whose every fact was dropped goes too
            kept.append(e)
    reading['entities'] = kept
    reading['checks'] = {'moved': moved, 'dropped': dropped}
    return reading


RESIDUE = re.compile(r'^(?:based on|according to) (?:the )?(?:provided|given|above|library|available)[^,]*,\s*', re.I)


def clean_prose(text: str) -> str:
    """What the model says about its own instructions, taken out."""
    out = []
    for para in text.strip().split('\n'):
        para = RESIDUE.sub('', para.strip())
        out.append(para[:1].upper() + para[1:] if para else para)
    return '\n'.join(out).strip()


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
    table = schema_part('Names')
    names_hint = 'e.g. Choson = Joseon, Seison = Sesong' + (f'; the full table:\n{table}\n' if table else '')
    return f"""You keep the page on the {kind} "{name}" in a paleontology literature wiki.

Its current overview:
<<<
{overview}
>>>

What the papers in the library say about it (one bullet per statement, with its source):
{chr(10).join(bullets)}

Write the new overview: a short synthesis, at most 250 words, of what these papers say — what it
is, its age and occurrence, and how it was treated and revised, in order of publication.
- End EVERY sentence with the source that states it, copied exactly from the bullets, like
  [[papers/kim-2021-ab12cd34]] p.12 — normally one, two at most. Use no source that is not in the
  bullets and add nothing they do not say: no interpretation, no remarks on what is missing.
- Say papers disagree ONLY when they give different values for the same thing (a thickness, an
  age, a zone scheme, an assignment) — then give each with its source. A later paper revising an
  earlier one is a revision, not a disagreement. Different spellings or older names of the same
  thing (romanizations, Japanese readings: {names_hint}) are not disagreements: give one name and
  the other in brackets.
- Two bullets from copies of the same paper are one source.
- Write about the subject directly: never mention "the bullets", "the provided", "the library
  statements" or "based on".
English. Return ONLY the overview text (markdown, no heading)."""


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
    reply = clean_prose(re.sub(r'^```(?:markdown)?\s*|\s*```$', '', reply))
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

def _title_key(title: str) -> str:
    return re.sub(r'\W+', '', _q(title).casefold())


def same_paper(doc: Document) -> WikiIngest | None:
    """An ingested copy of this paper under another file (same title and year): one source,
    not two. The copy's page must still be in the wiki: a record from a wiki since set aside
    is no copy."""
    key = _title_key(doc.title)
    if len(key) < 20:
        return None
    for rec in (WikiIngest.objects.filter(state=WikiIngest.DONE, document__year=doc.year)
                .exclude(document=doc).select_related('document')):
        if _title_key(rec.document.title) == key and rec.page and store.exists(rec.page):
            return rec
    return None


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
    twin = same_paper(doc)
    if twin is not None:
        rec.state, rec.error = WikiIngest.SKIPPED, f'another copy of the paper on {twin.page}'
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
    log.info('wiki ingest %s: %s, %d pages, %d calls, %.0f s, pages moved %d, facts dropped %d', doc.pk, page,
             len(rec.touched), calls[0], rec.seconds, reading['checks']['moved'], reading['checks']['dropped'])
    return rec
