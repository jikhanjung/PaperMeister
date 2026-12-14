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

The layer drops accents Mac Roman cannot hold (the caron is drawn as a separate
glyph, so `ŠNAJDR` comes out as `SNAJDR`). Where the layer has the bare letter, the
OCR's letter is kept.

Pure functions apart from `layer_pages` (pdfdoc). The desktop script
(`scripts/fix_ocr_textlayer.py`) and the server command (`fix_ocr_textlayer`) both
use them, so the two sides make the same changes.
"""
from __future__ import annotations

import copy
import difflib
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass

SKIP_BLOCKS = frozenset({'Image', 'Figure', 'Diagram', 'Table'})
MIN_RATIO = 0.6
MIN_LEN = 3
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
    category: str  # 'spelling' | 'accent'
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
    text = text.replace('\xad', '').replace('\x02', '')
    text = re.sub(r'(\w)-\r?\n(\w)', r'\1\2', text)  # line-end hyphenation
    return _WORD.findall(text)


def ocr_words(html: str) -> list[tuple[str, int, str]]:
    """(word, offset in `html`, block label) for the text of the kept blocks."""
    out = []
    for b in _BLOCK.finditer(html):
        if b.group(1) in SKIP_BLOCKS:
            continue
        start, body = b.start(2), b.group(2)
        pos = 0
        for m in _TAG.finditer(body + '<>'):
            for w in _WORD.finditer(body[pos:m.start()]):
                out.append((w.group(), start + pos + w.start(), b.group(1)))
            pos = m.end()
    return out


def plan_page(page: int, html: str, layer_text: str, stats: Counter | None = None) -> list[Fix]:
    stats = Counter() if stats is None else stats
    lw = layer_words(layer_text)
    if len(lw) < MIN_LAYER_WORDS:
        stats['pages without text layer'] += 1
        return []
    ow = ocr_words(html)
    vocab = set(lw)
    fixes = []
    sm = difflib.SequenceMatcher(None, [w for w, _, _ in ow], lw, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'replace' or i2 - i1 != j2 - j1:
            continue
        for k in range(i2 - i1):
            old, offset, block = ow[i1 + k]
            new = lw[j1 + k]
            if "'" in old:
                new = new.replace('’', "'")
            new = keep_marks(old, new)
            if old == new or old in vocab:
                continue
            if min(len(old), len(new)) < MIN_LEN:
                stats['rejected: short'] += 1
                continue
            if old.casefold() == new.casefold():
                stats['rejected: case only'] += 1
                continue
            ratio = difflib.SequenceMatcher(None, fold(old), fold(new)).ratio()
            if ratio < MIN_RATIO:
                stats['rejected: unlike'] += 1
                continue
            category = 'accent' if fold(old) == fold(new) else 'spelling'
            stats[category] += 1
            fixes.append(Fix(page, offset, old, new, category, round(ratio, 2), block))
    return fixes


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
