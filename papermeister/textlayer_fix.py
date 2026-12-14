"""Correct OCR words against a PDF's own text layer.

Some PDFs are the publisher's typeset files, and their text layer is the printed text
exactly. Chandra2 still misreads such pages (Treatise Part O: `cranium` for
`cranidium`, `doubleure` for `doublure`, `Redlichina` for `Redlichiina`). This aligns
each OCR page with the PDF text of the same page and swaps only the words that
differ. Everything else (layout HTML, bbox, block order) stays as the OCR made it.

A word is replaced only when:
- its block is text, not an image, figure, diagram or table;
- it sits in a 1:1 word pair between matching runs of the two word sequences;
- it does not occur anywhere in that page's text layer;
- both words are at least 3 letters long and alike (ratio >= MIN_RATIO);
- the words differ in more than letter case.

A run of up to MAX_JOIN words that differs only in where the spaces fall
(`ab axial` → `abaxial`, `RedlichinidaeZHANG` → `Redlichinidae ZHANG`) is respaced,
when nothing but white space lies between the OCR words.

The layer drops accents Mac Roman cannot hold (the caron is drawn as a separate
glyph, so `ŠNAJDR` comes out as `SNAJDR`). Where the layer has the bare letter, the
OCR's letter is kept.

What the rules cannot reach is corrected by hand: `textlayer_manual.json` (per PDF
hash) is applied after the planner by `apply_manual`.

Pure functions apart from `layer_pages` (pdfdoc) and the manual file. The desktop script
(`scripts/fix_ocr_textlayer.py`) and the server command (`fix_ocr_textlayer`) both
use them, so the two sides make the same changes.
"""
from __future__ import annotations

import copy
import difflib
import os
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass

SKIP_BLOCKS = frozenset({'Image', 'Figure', 'Diagram', 'Table'})
MIN_RATIO = 0.6
MIN_LEN = 3
MAX_JOIN = 3
ANCHOR = 3  # words in a row that place a block in the layer
MIN_LAYER_WORDS = 10  # fewer than this on a page: scanned or blank, leave it alone

_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
_BLOCK = re.compile(r'<div[^>]*data-label="([^"]+)"[^>]*>(.*?)</div>', re.S)
_TAG = re.compile(r'<[^>]+>|&[a-zA-Z#0-9]+;')


@dataclass(frozen=True)
class Fix:
    page: int  # 1-based
    offset: int  # into the page's OCR text
    old: str
    new: str
    category: str  # 'spelling' | 'accent' | 'spacing' | 'manual'
    ratio: float
    block: str


def fold(word: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', word)
                   if not unicodedata.combining(c)).casefold()


def _macroman(c: str) -> bool:
    try:
        c.encode('mac_roman')
        return True
    except UnicodeEncodeError:
        return False


def keep_marks(old: str, new: str) -> str:
    """`new` with the OCR's accented letters wherever the layer has only the base
    letter and the accent is one Mac Roman cannot hold."""
    out = list(new)
    sm = difflib.SequenceMatcher(None, [fold(c) for c in old], [fold(c) for c in new],
                                 autojunk=False)
    for tag, i1, i2, j1, _ in sm.get_opcodes():
        if tag != 'equal':
            continue
        for k in range(i2 - i1):
            o, n = old[i1 + k], new[j1 + k]
            if o != n and not _macroman(o) and fold(o) == fold(n):
                out[j1 + k] = o
    return ''.join(out)


def layer_words(text: str) -> list[str]:
    # Discretionary hyphens: U+FFFE in these Distiller files (`incom\ufffeplete`,
    # 6,435 a volume), U+00AD / U+0002 elsewhere. Left in, they split the word.
    text = _strip_marks(text)
    text = re.sub(r'(\w)-\r?\n(\w)', r'\1\2', text)  # line-end hyphenation
    return _WORD.findall(text)


def ocr_blocks(html: str) -> list[list[tuple[str, int, str]]]:
    """Per kept block: (word, offset in `html`, block label) for its text."""
    out = []
    for b in _BLOCK.finditer(html):
        if b.group(1) in SKIP_BLOCKS:
            continue
        start, body = b.start(2), b.group(2)
        words, pos = [], 0
        for m in _TAG.finditer(body + '<>'):
            for w in _WORD.finditer(body[pos:m.start()]):
                words.append((w.group(), start + pos + w.start(), b.group(1)))
            pos = m.end()
        if words:
            out.append(words)
    return out


def ocr_words(html: str) -> list[tuple[str, int, str]]:
    return [w for block in ocr_blocks(html) for w in block]


def _window(words: list[str], lw: list[str]) -> tuple[int, int] | None:
    """Where in the layer this block is: the span of its matching runs of
    ANCHOR words or more. Aligning block by block, not the page at once, keeps
    pages whose layer runs the columns in another order from losing whole
    stretches to one long unmatched run."""
    runs = [m for m in difflib.SequenceMatcher(None, words, lw, autojunk=False).get_matching_blocks()
            if m.size >= min(ANCHOR, len(words))]
    if not runs:
        return None
    first, last = runs[0], runs[-1]
    tail = len(words) - (last.a + last.size)
    return max(0, first.b - first.a - 3), min(len(lw), last.b + last.size + tail + 3)


def plan_page(page: int, html: str, layer_text: str, stats: Counter | None = None) -> list[Fix]:
    stats = Counter() if stats is None else stats
    lw = layer_words(layer_text)
    if len(lw) < MIN_LAYER_WORDS:
        stats['pages without text layer'] += 1
        return []
    vocab = set(lw)
    # For respacing: words as printed, line-end hyphens not joined and U+FFFE taken
    # as a break, since it also stands for a real hyphen (`lower\ufffeank`).
    plain = set(_WORD.findall(_strip_marks(layer_text.replace('\ufffe', ' '))))
    fixes, unplaced = [], []
    for block in ocr_blocks(html):
        span = _window([w for w, _, _ in block], lw)
        if span is None:
            unplaced += block  # a short heading has no anchor: aligned with the page below
            continue
        fixes += _align(page, html, block, lw[span[0]:span[1]], vocab, plain, stats)
    if unplaced:
        offsets = {o for _, o, _ in unplaced}
        everything = [w for b in ocr_blocks(html) for w in b]
        fixes += [f for f in _align(page, html, everything, lw, vocab, plain, Counter())
                  if f.offset in offsets]
        stats['blocks placed by the whole page'] += 1
    return sorted(fixes, key=lambda f: f.offset)


def _align(page, html, words, window, vocab, plain, stats) -> list[Fix]:
    fixes = []
    sm = difflib.SequenceMatcher(None, [w for w, _, _ in words], window, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'replace':
            continue
        n = i2 - i1
        # A block's edge words meet the window's slack: pair them with the layer
        # words next to the matched run, not with the whole slack.
        if j2 - j1 > n and i2 == len(words):
            j2 = j1 + n
        elif j2 - j1 > n and i1 == 0:
            j1 = j2 - n
        if n != j2 - j1:
            fix = _respace(page, html, words[i1:i2], window[j1:j2], plain)
            if fix:
                stats['spacing'] += 1
                fixes.append(fix)
            continue
        for k in range(i2 - i1):
            fix = _replace(page, words[i1 + k], window[j1 + k], vocab, stats)
            if fix:
                fixes.append(fix)
    return fixes


def _strip_marks(text: str) -> str:
    return text.replace('\ufffe', '').replace('\xad', '').replace('\x02', '')


def _replace(page: int, word: tuple[str, int, str], new: str, vocab: set, stats: Counter) -> Fix | None:
    old, offset, block = word
    if "'" in old:
        new = new.replace('’', "'")
    new = keep_marks(old, new)
    if old == new or old in vocab:
        return None
    if '-' in old and old.replace('-', '') == new:
        stats['rejected: hyphen joined by layer'] += 1  # lower-rank, not lowerrank
        return None
    if min(len(old), len(new)) < MIN_LEN:
        stats['rejected: short'] += 1
        return None
    if old.casefold() == new.casefold():
        stats['rejected: case only'] += 1
        return None
    ratio = difflib.SequenceMatcher(None, fold(old), fold(new)).ratio()
    if ratio < MIN_RATIO:
        stats['rejected: unlike'] += 1
        return None
    category = 'accent' if fold(old) == fold(new) else 'spelling'
    stats[category] += 1
    return Fix(page, offset, old, new, category, round(ratio, 2), block)


def _respace(page: int, html: str, old: list, new: list[str], plain: set) -> Fix | None:
    if len(old) > MAX_JOIN or len(new) > MAX_JOIN:
        return None
    if ''.join(w for w, _, _ in old) != ''.join(new):
        return None
    if any(w not in plain for w in new):
        return None  # the layer word only exists by joining a line-end hyphen
    start = old[0][1]
    end = old[-1][1] + len(old[-1][0])
    span = html[start:end]
    if '<' in span or '&' in span:
        return None
    return Fix(page, start, span, ' '.join(new), 'spacing', 1.0, old[0][2])


def apply_page(html: str, fixes: list[Fix]) -> str:
    """`html` with `fixes` made, last first so offsets hold. Refuses a fix whose
    old word is not where the plan says (the text changed since)."""
    for f in sorted(fixes, key=lambda f: f.offset, reverse=True):
        if html[f.offset:f.offset + len(f.old)] != f.old:
            raise ValueError(f'p{f.page}@{f.offset}: expected {f.old!r}')
        html = html[:f.offset] + f.new + html[f.offset + len(f.old):]
    return html


def _field(page_data: dict) -> str | None:
    """The key `ocr_text.pages_from_raw` reads the page text from."""
    for key in ('markdown', 'text'):
        if page_data.get(key):
            return key
    return None


def plan_raw(raw: dict, layer: dict[int, str], stats: Counter | None = None) -> list[Fix]:
    """Fixes for every page of a raw OCR result. `layer`: 1-based page → PDF text."""
    stats = Counter() if stats is None else stats
    fixes = []
    for page_data in raw.get('pages', []):
        key = _field(page_data)
        page = page_data.get('page', 0) + 1
        if key and page in layer:
            fixes += plan_page(page, page_data[key], layer[page], stats)
    return fixes


def apply_raw(raw: dict, fixes: list[Fix]) -> dict:
    """A copy of `raw` with the fixes made."""
    out = copy.deepcopy(raw)
    by_page: dict[int, list[Fix]] = {}
    for f in fixes:
        by_page.setdefault(f.page, []).append(f)
    for page_data in out.get('pages', []):
        page = page_data.get('page', 0) + 1
        key = _field(page_data)
        if key and page in by_page:
            page_data[key] = apply_page(page_data[key], by_page.pop(page))
    if by_page:
        raise ValueError(f'pages not in the OCR result: {sorted(by_page)}')
    return out


def layer_pages(pdf_path: str) -> dict[int, str]:
    """1-based page → the PDF's own text for that page."""
    from . import pdfdoc
    with pdfdoc.open_document(pdf_path) as doc:
        return {n + 1: doc.text(n) for n in range(len(doc))}


def context(raw: dict, fix: Fix, width: int = 40) -> str:
    for page_data in raw.get('pages', []):
        if page_data.get('page', 0) + 1 == fix.page:
            text = page_data[_field(page_data) or 'markdown']
            around = text[max(0, fix.offset - width):fix.offset + len(fix.old) + width]
            return _TAG.sub(' ', around).replace('\n', ' ').replace('\t', ' ')
    return ''


TSV_HEADER = ('page', 'block', 'category', 'ratio', 'ocr', 'text_layer', 'context')


def tsv_rows(raw: dict, fixes: list[Fix]):
    for f in fixes:
        yield (f.page, f.block, f.category, f.ratio, f.old, f.new, context(raw, f))


def as_dicts(fixes: list[Fix]) -> list[dict]:
    return [asdict(f) for f in fixes]


def fix_raw(raw: dict, layer: dict[int, str], stats: Counter | None = None,
            passes: int = 3) -> tuple[dict, list[Fix], list[tuple]]:
    """Plan and make the fixes, again on the result until nothing is left (a fix can
    let its neighbours line up), at most `passes` times. Returns the fixed result,
    every fix, and TSV rows whose context is the text each pass saw."""
    stats = Counter() if stats is None else stats
    fixes, rows = [], []
    for _ in range(passes):
        found = plan_raw(raw, layer, stats)
        if not found:
            break
        rows += list(tsv_rows(raw, found))
        fixes += found
        raw = apply_raw(raw, found)
    return raw, fixes, rows


def original_backup(json_path: str) -> str | None:
    """The OCR result as it was before the first text-layer fix, if one was made."""
    import glob
    found = sorted(glob.glob(glob.escape(json_path) + '.pre-textlayer-*'))
    return found[0] if found else None


MANUAL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'textlayer_manual.json')


def manual_edits(sha256: str, path: str = MANUAL_PATH) -> list[dict]:
    """Hand corrections recorded for the PDF with this hash."""
    import json
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f).get(sha256, [])
    except FileNotFoundError:
        return []


def apply_manual(raw: dict, edits: list[dict], stats: Counter | None = None) -> tuple[dict, list[Fix], list[tuple]]:
    """`raw` with the hand corrections made. An edit applies only where its old text
    occurs exactly once on the page, outside tags; one already made (old gone, new
    there) is skipped, anything else is reported in `stats` and left alone."""
    stats = Counter() if stats is None else stats
    fixes = []
    pages = {p.get('page', 0) + 1: p for p in raw.get('pages', [])}
    for e in edits:
        page_data = pages.get(e['page'])
        key = _field(page_data) if page_data else None
        html = page_data[key] if key else ''
        hits = [i for i in _find_all(html, e['old']) if not _in_tag(html, i)]
        if len(hits) == 1:
            fixes.append(Fix(e['page'], hits[0], e['old'], e['new'], 'manual', 1.0, ''))
            stats['manual'] += 1
        elif not hits and e['new'] in html:
            stats['manual: already made'] += 1
        else:
            stats[f"manual: {len(hits)} matches p{e['page']} {e['old']!r}"] += 1
    rows = list(tsv_rows(raw, fixes))
    return (apply_raw(raw, fixes) if fixes else raw), fixes, rows


def _find_all(text: str, sub: str) -> list[int]:
    out, i = [], text.find(sub)
    while i >= 0:
        out.append(i)
        i = text.find(sub, i + 1)
    return out


def _in_tag(html: str, i: int) -> bool:
    return html.rfind('<', 0, i) > html.rfind('>', 0, i)
