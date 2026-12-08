"""The caption stage (P16 ②) as the client sees it: what to send, what to
believe, what to write.

The model (Astra, run by ocrserver) gets a paper's figures and browses the
paper's text itself; it returns, per figure, the printed caption, where it
read it, the entries the caption lists, and the figure's printed name. This
module does not call anything. It builds the request, checks the reply
against the request before a byte is written — fsis learned to verify on
both the writing and the reading side (design guide §0-5) — and applies what
survives, leaving alone what a person has claimed.

Three rules from fsis that shape every function here:

- **Only printed text goes into `caption` and entries.** A model describing
  the picture ("fossil specimen in lateral view") is not a caption, and once
  stored, nothing can tell the two apart. So a reply's caption must occur in
  the pages it says it read it from, and entry descriptions must be made of
  the caption's words.
- **A figure the model skipped keeps what it had.** fsis's sync wrote `[]`
  over 714 rows a day because "not found" and "empty" were the same value.
- **Fewer entries than before is a question, not an update** — unless the
  old entries had no source (they may be an earlier model's invention).

Identity of the input is `link_key`: the figure, the OCR text it was read
against, and the prompt. Change any of these and the row is due again;
nothing else re-runs it.
"""
from __future__ import annotations

import datetime
import hashlib
import html as html_mod
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from . import figure_segs, figures
from .figure_store import PAGE, FigureStore, by_page, protection, store_or_default

if TYPE_CHECKING:
    from .models import Figure, FigureEntry, PaperFile

#: How many times the stage may fail on a figure before it needs `--retry-errors`.
MAX_ATTEMPTS = 3
#: How much answer one request item may ask for. One item is one model
#: session, and what breaks a session is the size of the answer it has to
#: write: ocrserver's log of 52 link runs shows no drops under 5k output
#: tokens and drops in 5 of 18 runs over 15k (2026-09-18). Output tracks
#: entries, not figures — Barrande 1852's 18 plates failed where Westergård's
#: 24 figures passed — so figures are weighted: a plate's explanation runs to
#: dozens of entries, a body figure's caption to a few.
MAX_ITEM_WEIGHT = 80
PLATE_WEIGHT = 8
BODY_WEIGHT = 1
#: Figures in one item at most, whatever their weight: eighty body figures
#: weigh 80 but answer like a small book (ocrserver flagged the size, 09-23).
MAX_ITEM_FIGURES = 30


def item_limits(rows: list[Figure], per_item: int = MAX_ITEM_WEIGHT) -> tuple[int, int]:
    """(weight cap, figure cap) for an item holding these rows, halved for
    every failed attempt among them. A session that stalled on an answer
    stalls on the same answer again — the server saw the client resubmit
    failed items at the same size and fail the same way (2026-09-30)."""
    attempts = min(4, max(((r.link_attempts or 0) for r in rows), default=0))
    return max(1, per_item >> attempts), max(1, MAX_ITEM_FIGURES >> attempts)
#: Kept for callers that think in figures: the weight of that many body figures.
MAX_FIGURES_PER_ITEM = MAX_ITEM_WEIGHT
#: A caption prefix this long that two figures on one page share is the same caption.
SHARED_CAPTION_CHARS = 80
#: Share of an entry description's words that must be in the caption's pages.
PRINTED_WORD_SHARE = 0.7
#: Share of the caption's words that must be on the pages it claims — and at
#: least this many words missing before it is flagged.
CAPTION_WORD_SHARE = 0.8
MIN_MISSING_WORDS = 2

# Review reasons the stage raises (P17 §3.10). They go on the row; a person reads them.
CAPTION_NOT_PRINTED = 'caption_not_printed'
DESCRIPTION_NOT_PRINTED = 'description_not_printed'
CAPTION_SHARED = 'caption_shared'
PLATE_NO_ENTRIES = 'plate_no_entries'
ENTRIES_SHRANK = 'entries_shrank'
#: A compact (`segs`) answer with lines that did not parse.
SEGS_UNPARSED = 'segs_unparsed'

_WORD = re.compile(r'\w{4,}', re.UNICODE)
_TAG = re.compile(r'<[^>]+>')
_SPACE = re.compile(r'\s+')
#: Cyrillic letters that look like Latin ones, folded before words are compared:
#: the OCR reads "Micatheca" with a Cyrillic М and the model writes it in Latin.
_HOMOGLYPHS = str.maketrans('АВЕКМНОРСТХаеорсух', 'ABEKMHOPCTXaeopcyx')
STEM_CHARS = 5
LINK_SKIPPED = 'link_skipped'
NOT_A_FIGURE = f'{LINK_SKIPPED}:not_a_figure'


def pages_from_ocr(data: dict) -> list[str] | None:
    """The page texts the figure stages read from an OCR cache JSON, in page
    order (a missing page is skipped, not blanked — the digest and the rows'
    page numbers depend on it); None when no page has the layout markup the
    rules need (a legacy markdown cache)."""
    from . import ocr_layout
    pages = [(p.get('markdown') or '') for p in sorted(data.get('pages') or [], key=lambda p: p.get('page', 0))]
    return pages if any(ocr_layout.is_structured(t) for t in pages) else None


def ocr_digest(pages: list[str]) -> str:
    """The identity of the OCR text the model reads — the cache, page by page."""
    h = hashlib.sha256()
    for text in pages:
        h.update((text or '').encode('utf-8'))
        h.update(b'\x00')
    return h.hexdigest()


def link_key(row: Figure, digest: str, prompt_version: str) -> str:
    return f'{row.file_hash}|{row.page}|{row.bbox_page_1000}|{digest}|{prompt_version}'


def is_linked(row: Figure, digest: str, prompt_version: str) -> bool:
    """The row holds a result for this text under this prompt — or under an
    earlier prompt listed as still good (`figure_prompts.ACCEPTED_VERSIONS`):
    a new answer format is no reason to ask about 6,000 figures again."""
    from .figure_prompts import accepted
    head = link_key(row, digest, '')
    return (row.link_key or '').startswith(head) and row.link_key[len(head):] in accepted('link', prompt_version)


# ── what to send ─────────────────────────────────────────────────────

@dataclass
class LinkTargets:
    due: list[Figure] = field(default_factory=list)        # need linking
    context: list[Figure] = field(default_factory=list)    # settled rows the model must see, not touch
    excluded: list[tuple[Figure, str]] = field(default_factory=list)


def link_targets(paper_file: PaperFile, digest: str, prompt_version: str,
                 retry_errors: bool = False, store: FigureStore | None = None) -> LinkTargets:
    """Which of a file's figures the caption stage is due on, and why the rest are not.

    Every exclusion is named (fsis: a lane that "did nothing, no error" cost a
    morning). Captioned-plate photographs carry their own caption and are left
    out of the input altogether — given the plate's explanation too, the model
    poured it into them (fsis ref 2360). Rows a person locked are sent as
    context: left out, the model attaches their explanation to a neighbour.
    """
    out = LinkTargets()
    for row in by_page(store_or_default(store).rows(paper_file)):
        if row.dismissed:
            out.excluded.append((row, 'dismissed'))
        elif row.assembly == PAGE:
            out.excluded.append((row, 'page_placeholder'))
        elif row.page_kind == figures.CAPTIONED_PLATE:
            out.excluded.append((row, 'own_caption'))
        elif protection(row).caption:
            out.context.append(row)
        elif is_linked(row, digest, prompt_version):
            out.excluded.append((row, 'linked'))
        elif row.link_attempts >= MAX_ATTEMPTS and not retry_errors:
            out.excluded.append((row, 'attempts_exhausted'))
        else:
            out.due.append(row)
    return out


def _figure_item(row: Figure, locked: bool) -> dict:
    item = {
        'figure_id': str(row.id),
        'page': row.page,                                   # 0-based, as the OCR cache and the workspace
        'bbox_page_1000': json.loads(row.bbox_page_1000),
        'assembly': row.assembly,
        'page_kind': row.page_kind,
        'name_hint': row.name,
        'plate': row.plate,
        'plate_inferred': row.plate_inferred,
        'caption_hint': row.caption_hint,                   # the rule's guess; may be wrong
        'label_hints': json.loads(row.label_hints_json or '[]'),
        'reasons': json.loads(row.uncertain_reasons_json or '[]'),
        'locked': locked,
    }
    detect = json.loads(row.detect_caption_json or '{}')
    if detect:
        item['detect_caption'] = detect
    if locked:
        item['caption'] = row.caption
        item['entries'] = [{'label': e.label, 'description': e.description}
                           for e in row.ordered_entries()]
    return item


def link_items(paper_file: PaperFile, pages: list[str], targets: LinkTargets, digest: str,
               prompt_version: str, per_item: int = MAX_ITEM_WEIGHT) -> list[dict]:
    """A paper's link job as items (wrapper API: `POST /figures/link`).

    Page texts are not in here: the server holds them as the paper's
    workspace, keyed by the same `ocr_digest` (client plan §10.1). What is
    here is every figure the model must consider and the pages the rule
    thinks talk about plates — hints, not instructions. `key` comes back on
    the result unchanged.

    The figures due are split, in page order, into items whose weight (plates
    PLATE_WEIGHT, others BODY_WEIGHT) stays within `per_item`; every item also
    carries the locked context rows. Each item is its own model session on
    the server, and its answer is what must fit through the connection.
    """
    facts = [figures.read_page(i, t or '') for i, t in enumerate(pages)]
    hints = {
        'plate_pages': [f.page for f in facts if f.printed],
        'explanation_pages': [f.page for f in facts if f.explained],
        'caption_pages': [f.page for f in facts
                          if any(r.label == 'Caption' and r.is_numbered_caption for r in f.regs)],
    }
    context = [_figure_item(r, locked=True) for r in targets.context]
    due = sorted(targets.due, key=lambda r: (r.page, r.id))
    weight_cap, figure_cap = item_limits(due, per_item)
    chunks: list[list[Figure]] = [[]]
    weight = 0
    for row in due:
        w = figure_weight(row)
        if chunks[-1] and (weight + w > weight_cap or len(chunks[-1]) >= figure_cap):
            chunks.append([])
            weight = 0
        chunks[-1].append(row)
        weight += w
    base = f'{paper_file.hash[:12]}@{digest[:12]}@{prompt_version}'
    items = []
    for index, chunk in enumerate(chunks):
        items.append({
            'key': base if len(chunks) == 1 else f'{base}#{index + 1}/{len(chunks)}',
            'page_count': len(pages),
            'part': [index + 1, len(chunks)],
            'figures': [_figure_item(r, locked=False) for r in chunk] + context,
            'hints': hints,
        })
    return items


def items_from_replies(paper_file: PaperFile, pages: list[str], targets: LinkTargets, digest: str,
                       prompt_version: str, replies: dict) -> list[dict]:
    """Rebuild a job's request items from its replies, for a job whose keys no
    longer reproduce: the due set moved since submission (a row folded, a
    row exhausted, a twin's answer copied in) or the reading set did, so no
    key matches. The reply itself
    says which figures each item asked about (`figures[].figure_id` and
    `skipped[].figure_id`); those still due are the item's figures, and the
    locked rows go along as context, as on the way out. Items whose reply
    names nothing still due are dropped."""
    # The reply is matched by file and prompt version, not by the request's
    # digest: a reading-set digest depends on what the paper's other rows
    # knew at submit time, which a collect in between may have changed. The
    # text itself is checked where it matters — `validate_link_result` reads
    # the caption off the current pages.
    due = {str(r.id): r for r in targets.due}
    context = [_figure_item(r, locked=True) for r in targets.context]
    items = []
    for key, reply in replies.items():
        head = key.split('#')[0].split('@')
        if len(head) != 3 or head[0] != paper_file.hash[:12] or head[2] != prompt_version:
            continue
        result = reply.get('result') if isinstance(reply.get('result'), dict) else {}
        named = [str(f.get('figure_id')) for f in (result.get('figures') or []) + (result.get('skipped') or [])]
        rows = [due[fid] for fid in dict.fromkeys(named) if fid in due]
        if not rows:
            continue
        part = key.split('#')[1].split('/') if '#' in key else ['1', '1']
        items.append({
            'key': key,
            'page_count': len(pages),
            'part': [int(part[0]), int(part[1])],
            'figures': [_figure_item(r, locked=False) for r in sorted(rows, key=lambda r: (r.page, r.id))] + context,
            'hints': {},
        })
    return sorted(items, key=lambda it: it['part'])


def figure_weight(row: Figure) -> int:
    """How much answer a figure is likely to need — a plate's explanation is long."""
    return PLATE_WEIGHT if row.page_kind == figures.PLATE_KIND or row.plate is not None else BODY_WEIGHT


def link_item(paper_file: PaperFile, pages: list[str], targets: LinkTargets, digest: str,
              prompt_version: str) -> dict:
    """The first (often only) item — kept for callers that expect one."""
    return link_items(paper_file, pages, targets, digest, prompt_version)[0]


DEFAULT_EFFORT = 'high'


def link_payload(paper_file: PaperFile, pages: list[str], targets: LinkTargets,
                 digest: str, client_id: str, prompt: dict | None = None,
                 per_item: int = MAX_ITEM_WEIGHT, effort: str = DEFAULT_EFFORT,
                 store: FigureStore | None = None) -> dict:
    """The request body of `POST /figures/link`: the items, plus the prompt block.
    `effort` is the model's reasoning effort; it is part of the server's
    dedup key, not of the row's `link_key`."""
    version = (prompt or {}).get('version', '')
    # The reading set for the figures' attempt tier; the whole text at tier 2.
    only = reading_set(pages, targets.due, reading_tier(targets.due), known_caption_pages(paper_file, store))
    request_digest = reading_digest(pages, only) if only is not None else digest
    body = {
        'client_id': client_id,
        'file_hash': paper_file.hash,
        'ocr_digest': request_digest,
        'items': link_items(paper_file, pages, targets, request_digest, version, per_item),
        'options': {'model': 'gpt-6-astra', 'effort': effort},
    }
    if only is not None:
        body['reading_pages'] = only
    if prompt:
        body['prompt'] = prompt
    return body


def workspace_payload(paper_file: PaperFile, pages: list[str], only: list[int] | None = None) -> dict:
    """What the server builds the paper's workspace from — the client's cache,
    verbatim; or, with `only`, just those pages (their own numbers kept), under
    the digest `reading_digest` gives that selection."""
    if only is None:
        return {'file_hash': paper_file.hash, 'ocr_digest': ocr_digest(pages),
                'pages': [{'page': i, 'markdown': t or ''} for i, t in enumerate(pages)]}
    return {'file_hash': paper_file.hash, 'ocr_digest': reading_digest(pages, only),
            'pages': [{'page': i, 'markdown': pages[i] or ''} for i in only]}


def workspace_for(paper_file: PaperFile, pages: list[str], request: dict) -> dict:
    """The workspace a link request expects: the reading set it names, or the whole text."""
    return workspace_payload(paper_file, pages, request.get('reading_pages'))


# ── the reading set ──────────────────────────────────────────────────
#
# Given the whole paper, the model read the whole paper — 231 pages for a
# plate whose explanation was on the facing page, every time, ~3 minutes an
# item of fixed cost (devlog 113). The caption is almost always close by, so
# the first attempt gets only the pages nearest the figures; each failed
# attempt (`explanation_not_found`, a rejection, no reply) widens the next:
#
#   tier 0  the figure's page ±2, and every page the rule saw a plate
#           explanation on ("Explanation of Plate …")
#   tier 1  tier 0, plus every page with a numbered caption and every page
#           that mentions the figure's designation ("Pl. 3", "Fig. 15")
#   tier 2  the whole text
#
# The tier is the figures' attempt count (the widest among an item's rows).

READING_NEAR = 2
#: Pages before a run of plates that tier 0 reads (a plate section's explanations).
READING_BLOCK_BEFORE_RUN = 8
#: Beyond this share of the paper a reading set saves nothing; send it all.
READING_SET_MAX_SHARE = 0.6
_PLATE_WORD = (r'(?i:\bpl\.?|\bplates?|\bplanche|\btafel|\btaf\.|\btabl\.|\bтабл(?:ица)?\.?)'
               r'|도\s?판|圖\s?版|図\s?版|图\s?版')
_FIG_WORD = r'(?i:\bfigs?\.?|\btext-?figs?\.?|\babb\.?|\bрис\.?)|그림|図|图'


def reading_tier(rows: list[Figure]) -> int:
    return min(2, max(((r.link_attempts or 0) for r in rows), default=0))


def _designation_regex(row: Figure) -> re.Pattern | None:
    """Where the paper talks about this figure: its plate number after a plate
    word, or its figure number after a figure word (arabic or roman, either
    way round — 'Pl. III' is mentioned as 'Pl. 3' as often as not)."""
    number = row.plate
    word = _PLATE_WORD
    if number is None:
        m = re.search(r'(\d{1,3}|[IVXLC]{1,6})\b', row.name or '')
        if not m:
            return None
        number = m.group(1)
        word = _PLATE_WORD if figures.PLATE_KIND == row.page_kind else _FIG_WORD
    forms = _number_forms(number)
    if not forms:
        return None
    return re.compile(r'(?:' + word + r')\s*\.?\s*(?:' + '|'.join(forms) + r')(?![\dA-Za-z])')


def _number_forms(number) -> list[str]:
    """'3' → ['3', 'III']; 'III' → ['III', '3']."""
    text = str(number).strip()
    if text.isdigit():
        n = int(text)
        return [text, _roman(n)] if 0 < n < 400 else [text]
    n = _from_roman(text.upper())
    return [re.escape(text), str(n)] if n else [re.escape(text)]


def _roman(n: int) -> str:
    out = ''
    for value, sym in ((100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')):
        while n >= value:
            out += sym
            n -= value
    return out


def _from_roman(text: str) -> int:
    values = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100}
    if not text or any(c not in values for c in text):
        return 0
    total = 0
    for i, c in enumerate(text):
        v = values[c]
        total += -v if i + 1 < len(text) and values[text[i + 1]] > v else v
    return total


def reading_set(pages: list[str], rows: list[Figure], tier: int = 0,
                known_pages: set[int] | None = None) -> list[int] | None:
    """The pages an item's figures can be explained on at this tier, sorted;
    None for the whole text (tier 2, or a set that is most of the paper).

    Papers keep their explanations in different places, so tier 0 follows
    the paper's own habit where it can be seen: `known_pages` are the pages
    this paper's already-linked figures were explained on, and a run of
    consecutive plate pages gets the block of pages just before it (where a
    monograph gathers the explanations of a plate section).
    """
    if tier >= 2 or not pages or not rows:
        return None
    facts = [figures.read_page(i, t or '') for i, t in enumerate(pages)]
    plate_pages = {f.page for f in facts if f.printed}
    chosen: set[int] = set(known_pages or ())
    for f in facts:
        if f.explained:
            chosen.add(f.page)
        elif tier >= 1 and any(r.label == 'Caption' and r.is_numbered_caption for r in f.regs):
            chosen.add(f.page)
    for row in rows:
        for d in range(-READING_NEAR, READING_NEAR + 1):
            if 0 <= row.page + d < len(pages):
                chosen.add(row.page + d)
        if row.page in plate_pages:
            chosen.update(_block_before_run(row.page, plate_pages))
        if tier >= 1:
            pattern = _designation_regex(row)
            if pattern is not None:
                for i, text in enumerate(pages):
                    if text and pattern.search(text):
                        chosen.add(i)
    chosen = {i for i in chosen if 0 <= i < len(pages)}
    if len(chosen) >= READING_SET_MAX_SHARE * len(pages):
        return None
    return sorted(chosen)


def _block_before_run(page: int, plate_pages: set[int]) -> set[int]:
    """The non-plate pages just before the run of plate pages holding `page`."""
    first = page
    while first - 1 in plate_pages:
        first -= 1
    return {p for p in range(first - READING_BLOCK_BEFORE_RUN, first) if p >= 0 and p not in plate_pages}


def known_caption_pages(paper_file: PaperFile, store: FigureStore | None = None) -> set[int]:
    """Where this paper's already-linked figures were explained — the paper's habit."""
    out: set[int] = set()
    for row in store_or_default(store).rows(paper_file):
        if not row.link_key:
            continue
        try:
            out.update(int(p) for p in json.loads(row.caption_pages_json or '[]'))
        except (TypeError, ValueError):
            continue
    return out


def reading_digest(pages: list[str], only: list[int]) -> str:
    """The identity of a reading set: the whole text's digest and the pages kept."""
    h = hashlib.sha256()
    h.update(ocr_digest(pages).encode('ascii'))
    h.update(('|' + ','.join(str(i) for i in only)).encode('ascii'))
    return h.hexdigest()


# ── what to believe ──────────────────────────────────────────────────

@dataclass
class LinkCheck:
    accepted: dict[str, dict] = field(default_factory=dict)    # figure_id -> the model's figure result
    rejected: list[tuple[str, str]] = field(default_factory=list)
    review: dict[str, list[str]] = field(default_factory=dict)  # figure_id -> reasons for a person
    skipped: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)            # ids the reply names that we never sent
    reply_digest: dict[str, str] = field(default_factory=dict)  # figure_id -> digest of the reply that covered it

    def flag(self, figure_id: str, reason: str) -> None:
        self.review.setdefault(figure_id, [])
        if reason not in self.review[figure_id]:
            self.review[figure_id].append(reason)

    def merge(self, other: LinkCheck) -> LinkCheck:
        """The checks of a job's items, as one."""
        self.accepted.update(other.accepted)
        self.rejected += other.rejected
        for fid, reasons in other.review.items():
            for r in reasons:
                self.flag(fid, r)
        self.skipped += other.skipped
        self.unknown += other.unknown
        self.reply_digest.update(other.reply_digest)
        return self


def _words(text: str) -> set[str]:
    """Word stems, folded: inflection ("спинной"/"спинная") and a misread
    letter or two in a Latin name should not read as an invented caption."""
    return {w.lower().translate(_HOMOGLYPHS)[:STEM_CHARS] for w in _WORD.findall(text or '')}


def _page_words(pages: list[str], page_numbers) -> set[str]:
    words: set[str] = set()
    for p in page_numbers:
        if 0 <= p < len(pages):
            words |= _words(html_mod.unescape(_TAG.sub(' ', pages[p] or '')))
    return words


def _share(words: set[str], within: set[str]) -> float:
    return 1.0 if not words else len(words & within) / len(words)


def validate_link_result(payload: dict, result: dict, pages: list[str],
                         existing: dict[str, Figure] | None = None) -> LinkCheck:
    """Check a reply against the request and the paper before anything is written.

    Rejections are the reply's fault (an id we did not send, a page the paper
    does not have, a shape that is not a caption). Review reasons are for a
    person: the reply may be right, and the rule cannot tell.
    """
    check = LinkCheck()
    # The digest is of the reply as it came: the same answer read again is
    # recognised whatever shape it was in.
    digest = result_digest(result)
    # A compact answer is rebuilt into the full shape first, so every check
    # below reads the caption and entries the model meant.
    result, segs_warnings = figure_segs.expand(result)
    # `payload` is one request item, or a whole one-item body.
    item = payload['items'][0] if 'items' in payload else payload
    sent = {f['figure_id']: f for f in item['figures']}
    page_count = item.get('page_count', len(pages))
    for fid in sent:
        check.reply_digest[fid] = digest
    seen_captions: dict[tuple[int, str], str] = {}
    existing = existing or {}

    for item in result.get('skipped', []) or []:
        fid = str(item.get('figure_id', ''))
        (check.skipped if fid in sent else check.unknown).append(fid)
        if fid in sent:
            check.flag(fid, f'{LINK_SKIPPED}:{item.get("reason") or "other"}')

    for item in result.get('figures', []) or []:
        fid = str(item.get('figure_id', ''))
        if fid not in sent:
            check.unknown.append(fid)
            continue
        if sent[fid].get('locked'):
            check.rejected.append((fid, 'locked'))
            continue
        caption = _SPACE.sub(' ', str(item.get('caption') or '')).strip()
        caption_pages = item.get('caption_pages')
        if caption_pages is None and item.get('caption_page') is not None:
            caption_pages = [item['caption_page']]
        caption_pages = [int(p) for p in (caption_pages or [])]
        if not caption:
            check.rejected.append((fid, 'empty_caption'))
            continue
        if not caption_pages or any(p < 0 or p >= page_count for p in caption_pages):
            check.rejected.append((fid, 'caption_pages_outside_paper'))
            continue
        entries = item.get('entries') or []
        if not isinstance(entries, list) or any(
                not isinstance(e, dict) or not isinstance(e.get('label', ''), str) for e in entries):
            check.rejected.append((fid, 'malformed_entries'))
            continue
        # A remark aimed at labels this figure lacks is usually aimed at a
        # sibling row of the same caption (pilot: 48 of 49 warnings); its text
        # is in the caption either way. Only a line that did not parse asks.
        if any(w.startswith('unparsed') for w in segs_warnings.get(fid, [])):
            check.flag(fid, SEGS_UNPARSED)
        cont = item.get('continuation_of')
        if cont is not None and str(cont) not in sent:
            check.rejected.append((fid, 'continuation_of_unknown'))
            continue

        # Printed, not invented: the caption's words are on the pages it names,
        # and the entries are made of the caption's (and those pages') words.
        printed = _page_words(pages, caption_pages)
        caption_words = _words(caption)
        # One word the page lacks is usually the OCR's error, corrected by the
        # model ("Œlandicus" for "'Glandicus'", Westergård 1936); a short
        # caption should not be flagged for that alone.
        if (_share(caption_words, printed) < CAPTION_WORD_SHARE
                and len(caption_words - printed) >= MIN_MISSING_WORDS):
            check.flag(fid, CAPTION_NOT_PRINTED)
        allowed = printed | _words(caption)
        for e in entries:
            if _share(_words(e.get('description', '')), allowed) < PRINTED_WORD_SHARE:
                check.flag(fid, DESCRIPTION_NOT_PRINTED)
                break

        # The same caption on two figures of one page (fsis EC §3-3: 190 rows).
        key = (sent[fid]['page'], caption[:SHARED_CAPTION_CHARS].lower())
        other = seen_captions.get(key)
        if other is not None and other != fid:
            check.flag(fid, CAPTION_SHARED)
            check.flag(other, CAPTION_SHARED)
        seen_captions.setdefault(key, fid)

        # A plate with a caption but no entries: the explanation was found but
        # not read, or a batch dropped it (fsis DG §4-3).
        if sent[fid].get('page_kind') == figures.PLATE_KIND and not entries:
            check.flag(fid, PLATE_NO_ENTRIES)

        # Fewer entries than a sourced earlier result: ask, do not overwrite.
        row = existing.get(fid)
        if row is not None and row.caption_source and row.caption_source != 'none':
            had = len(row.ordered_entries())
            if entries and had > len(entries):
                check.flag(fid, ENTRIES_SHRANK)
                check.rejected.append((fid, ENTRIES_SHRANK))
                continue

        check.accepted[fid] = {**item, 'caption': caption, 'caption_pages': caption_pages, 'entries': entries}
    return check


# ── what to write ────────────────────────────────────────────────────

@dataclass
class LinkApplied:
    written: int = 0
    unchanged: int = 0
    protected: int = 0
    failed: int = 0          # attempts counted on figures that were due but got nothing usable
    reviewed: int = 0


def result_digest(item: dict) -> str:
    return hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def reset_link(ids: list[int]) -> tuple[list[int], list[int]]:
    """Make these figures due for the caption stage again: the key, caption,
    entries and attempts go; the row and its box stay. For a reply the checks
    let through but a person can see is wrong (Barrande Pl. 1 given one
    entry that names five figures), and for rows a bad session exhausted.
    A row a person claimed is refused. Returns (reset ids, refused ids)."""
    from .models import Figure, FigureEntry, db
    done, refused = [], []
    with db.atomic():
        for row in Figure.select().where(Figure.id << list(ids)):
            if protection(row).caption:
                refused.append(row.id)
                continue
            FigureEntry.delete().where(FigureEntry.figure == row.id).execute()
            row.link_key = row.link_result_digest = row.link_model = row.link_prompt_version = ''
            row.caption = row.caption_source = ''
            row.caption_page = None
            row.caption_pages_json = '[]'
            row.linked_at = None
            row.link_attempts = 0
            reasons = json.loads(row.uncertain_reasons_json or '[]')
            row.uncertain_reasons_json = json.dumps([r for r in reasons if not r.startswith('link_skipped')
                                                     and r not in ('caption_shared', 'plate_no_entries',
                                                                   'entries_shrank', 'caption_not_printed',
                                                                   SEGS_UNPARSED)])
            row.save()
            done.append(row.id)
    return done, refused


def apply_link(targets: LinkTargets, check: LinkCheck, result: dict, digest: str,
               prompt_version: str, model: str, store: FigureStore | None = None) -> LinkApplied:
    """Write what the check accepted, in one transaction per file.

    Skipped and rejected figures keep what they had and count an attempt.
    A figure whose result is byte-for-byte what it already has is unchanged —
    the same file name with new content is what fsis missed on 157 plates,
    so it is the content that is compared.
    """
    out = LinkApplied()
    now = datetime.datetime.now()
    by_id = {str(r.id): r for r in targets.due}
    store = store_or_default(store)
    with store.atomic():
        for fid, row in by_id.items():
            if protection(row).caption:
                out.protected += 1
                continue
            reasons = check.review.get(fid, [])
            item = check.accepted.get(fid)
            if item is None:
                # The same reply seen again (a collect that re-reads an old job)
                # is not another attempt: the digest of the reply that skipped
                # or rejected the figure is kept on the row.
                seen = check.reply_digest.get(fid)
                if seen and row.link_result_digest == seen:
                    out.unchanged += 1
                    continue
                # A box the model calls no figure stays none when asked again
                # with more pages (1 of 244 over 35 hours, 2026-10-10; a caption
                # not found came back 11 of 31). It is asked once; its reason
                # sends it to the re-judgement, which is shown the page.
                if NOT_A_FIGURE in reasons:
                    row.link_attempts = max(row.link_attempts, MAX_ATTEMPTS)
                else:
                    row.link_attempts += 1
                if seen:
                    row.link_result_digest = seen
                if reasons:
                    _store_reasons(row, reasons)
                    out.reviewed += 1
                row.save()
                out.failed += 1
                continue
            new_digest = result_digest(item)
            if row.link_result_digest == new_digest and row.link_key == link_key(row, digest, prompt_version):
                out.unchanged += 1
                continue
            row.caption = item['caption']
            row.caption_source = item.get('caption_source') or 'explanation_page'
            row.caption_page = item['caption_pages'][0]
            row.caption_pages_json = json.dumps(item['caption_pages'])
            if item.get('name'):
                row.name = str(item['name']).strip()
            cont = item.get('continuation_of')
            row.continuation_of_id = int(cont) if cont is not None else None
            row.link_key = link_key(row, digest, prompt_version)
            row.link_result_digest = new_digest
            row.link_model = model
            row.link_prompt_version = prompt_version
            row.linked_at = now
            row.link_attempts = 0
            _store_reasons(row, reasons)
            row.save()
            store.replace_entries(row, [{
                'order': order,
                'label': str(e.get('label', '')).strip(),
                'printed_label': str(e.get('printed_label') or e.get('label', '')).strip(),
                'label_status': 'printed',
                'specimen_number': str(e.get('specimen_number') or '').strip(),
                'description': _SPACE.sub(' ', str(e.get('description', ''))).strip(),
            } for order, e in enumerate(item['entries'])])
            out.written += 1
            if reasons:
                out.reviewed += 1
    return out


_DESIGNATION_NUMBER = re.compile(r'(\d+|[IVXLCivxlc]+)\s*([A-Za-z]?)\W*$')
#: "Figs. 1-3. Chasmops odini …": a caption heading several figures at once.
_GROUP_RANGE = re.compile(r'(?:(?i:\b(?:figs?|abb|text-?figs?|pl|plates?|taf)\.?)|図|第)\s*(\d+)\s*[-–—~～]\s*(\d+)')


def own_number_entry(row: Figure) -> FigureEntry | None:
    """The row's only entry when it is just the figure's own number — "Fig. 14"
    given entry "14" — not a panel. Entries are the parts a caption labels; a
    figure without printed panel labels has none (decided 2026-09-30), and a
    figure's number is its `name` already. A name with a part letter
    ("Figure 4b": the parser cut one figure into parts) is not this case —
    that entry says which part. Nor is a figure under a group caption ("Figs.
    8-12. Cythodictya … Fig. 8. Group of specimens …"): the caption stored on
    it is the whole group's, and its entry is the only place that says what
    this figure shows (pilot 2026-09-30: the model kept 24 of 27 of these and
    dropped 77 of 79 of the rest)."""
    entries = row.ordered_entries()[:2]
    if len(entries) != 1 or not row.name:
        return None
    m = _DESIGNATION_NUMBER.search(row.name)
    if not m or m.group(2):
        return None
    label = (entries[0].label or '').strip().rstrip('.')
    if not label or not any(re.fullmatch(f, label) for f in _number_forms(m.group(1))):
        return None
    if m.group(1).isdigit():
        n = int(m.group(1))
        for g in _GROUP_RANGE.finditer(row.caption or ''):
            if int(g.group(1)) <= n <= int(g.group(2)) and int(g.group(1)) < int(g.group(2)):
                return None
    return entries[0]


def recheck_printed(row: Figure, pages: list[str]) -> list[str]:
    """Re-run the printed-text checks on a stored caption and its entries —
    for when the checks change after the reply was applied. Returns the
    reasons that hold now; the caller replaces the old ones."""
    caption_pages = json.loads(row.caption_pages_json or '[]') or ([row.caption_page] if row.caption_page is not None else [])
    printed = _page_words(pages, caption_pages)
    reasons = []
    caption_words = _words(row.caption)
    if row.caption and _share(caption_words, printed) < CAPTION_WORD_SHARE \
            and len(caption_words - printed) >= MIN_MISSING_WORDS:
        reasons.append(CAPTION_NOT_PRINTED)
    allowed = printed | caption_words
    for e in row.ordered_entries():
        if _share(_words(e.description), allowed) < PRINTED_WORD_SHARE:
            reasons.append(DESCRIPTION_NOT_PRINTED)
            break
    return reasons


def apply_recheck(row: Figure, pages: list[str]) -> bool:
    """Replace the printed-text reasons on a row with what holds now. True when changed."""
    now = set(recheck_printed(row, pages))
    have = json.loads(row.uncertain_reasons_json or '[]')
    kept = [r for r in have if r not in (CAPTION_NOT_PRINTED, DESCRIPTION_NOT_PRINTED)]
    new = kept + sorted(now)
    if new == have:
        return False
    row.uncertain_reasons_json = json.dumps(new)
    row.save()
    return True


# ── the same PDF under several library entries ───────────────────────

def siblings(paper_file: PaperFile) -> list[PaperFile]:
    """Other library entries holding the very same PDF (one file, several Zotero parents)."""
    from .models import PaperFile
    return list(PaperFile.select().where((PaperFile.hash == paper_file.hash) & (PaperFile.id != paper_file.id)
                                         & PaperFile.trashed_at.is_null() & ~PaperFile.path.endswith('.json')))


def propagate_link(paper_file: PaperFile) -> int:
    """Copy this file's linked captions to its siblings' rows of the same page
    and box. One paper is one model call: the thesis filed under three Zotero
    parents went to the server three times before this (2026-09-17). Returns
    the rows written. Protected or already-linked sibling rows are left alone."""
    from .models import Figure, FigureEntry, db
    others = siblings(paper_file)
    if not others:
        return 0
    source_rows = {(r.page, r.bbox_page_1000): r for r in Figure.select().where(
        (Figure.paper_file == paper_file.id) & (Figure.linked_at.is_null(False)) & (Figure.dismissed == False))}  # noqa: E712
    if not source_rows:
        return 0
    written = 0
    with db.atomic():
        for other in others:
            targets = {(r.page, r.bbox_page_1000): r for r in Figure.select().where(
                (Figure.paper_file == other.id) & (Figure.dismissed == False))}  # noqa: E712
            for key, src in source_rows.items():
                dst = targets.get(key)
                if dst is None or protection(dst).caption:
                    continue
                if dst.link_key == src.link_key and dst.link_result_digest == src.link_result_digest:
                    continue
                for name in ('caption', 'caption_source', 'caption_page', 'caption_pages_json', 'link_key',
                             'link_result_digest', 'link_model', 'link_prompt_version', 'linked_at'):
                    setattr(dst, name, getattr(src, name))
                if dst.linked_at is None or not dst.name:
                    dst.name = src.name
                dst.link_attempts = 0
                if src.continuation_of_id is not None:
                    first = Figure.get_or_none(Figure.id == src.continuation_of_id)
                    twin = targets.get((first.page, first.bbox_page_1000)) if first else None
                    dst.continuation_of = twin.id if twin else None
                dst.save()
                FigureEntry.delete().where(FigureEntry.figure == dst.id).execute()
                for e in src.entries.order_by(FigureEntry.order):
                    FigureEntry.create(figure=dst.id, order=e.order, label=e.label, printed_label=e.printed_label,
                                       label_status=e.label_status, specimen_number=e.specimen_number,
                                       description=e.description)
                written += 1
    return written


def _store_reasons(row: Figure, reasons: list[str]) -> None:
    """Keep the rule's own doubts; add the stage's, without repeating."""
    have = json.loads(row.uncertain_reasons_json or '[]')
    rule = [r for r in have if r not in _LINK_REASONS]
    row.uncertain_reasons_json = json.dumps(rule + [r for r in reasons if r not in rule])


_LINK_REASONS = frozenset({CAPTION_NOT_PRINTED, DESCRIPTION_NOT_PRINTED, CAPTION_SHARED,
                           PLATE_NO_ENTRIES, ENTRIES_SHRANK, SEGS_UNPARSED,
                           f'{LINK_SKIPPED}:explanation_not_found', f'{LINK_SKIPPED}:not_a_figure',
                           f'{LINK_SKIPPED}:ambiguous', f'{LINK_SKIPPED}:other'})
