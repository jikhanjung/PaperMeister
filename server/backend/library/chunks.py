"""Cutting a page's text into the pieces that are embedded (devlog 20261225_P01).

A chunk is a span of a page's reading text (`page_text`), so a hit names its document and page
and is cited as [doc N p.M] like any other. Chunks never cross a page.

The reading text is the page's passages without the OCR's layout: Chandra2 returns HTML whose
tags and bounding boxes were 39% of what was embedded (devlog 180). Running heads and page
numbers are dropped, a picture is its description, and reference lists are left out — a
bibliography is near every question about its topic and answers none of them.

Sizes are counted in estimated tokens — the server has no tokenizer: a CJK character is
about one token, other words about one per four characters. The embedding answer reports
the real count; the target leaves room for the error.
"""
import hashlib
import html
import math
import re

from papermeister import biblio, ocr_layout

# What `page_text` makes: part of a vector's model tag, so a change embeds everything again.
# 1 was the passages as stored (layout HTML and all); 2 is the reading text.
TEXT_VERSION = 2

TARGET = 450        # estimated tokens a chunk
OVERLAP = 50        # carried into the next chunk
MIN_TAIL = 80       # a last piece smaller than this joins the one before

_CJK = 'ᄀ-ᇿ぀-ヿ㄰-㆏ㇰ-ㇿ㐀-䶿一-鿿가-힣豈-﫿'     # Hangul jamo, kana, Hangul compatibility, CJK ideographs, Hangul syllables
_CJK_CHAR = re.compile(f'[{_CJK}]')
# A run without spaces (a table squashed together, a broken text layer, a long URL) is cut every
# MAX_WORD characters: one such run made a chunk of 8,193 real tokens, past the model's 8,192.
MAX_WORD = 64
_UNIT = re.compile(f'[{_CJK}]|[^\\s{_CJK}]{{1,{MAX_WORD}}}')
_SENTENCE_END = re.compile(r'[.!?。！？]["\')\]]*$')


_TAG = re.compile(r'<[^<>]*>')
_BREAK = re.compile(r'</(?:p|div|li|tr|h[1-6]|table|caption|ol|ul)>|<br\s*/?>', re.I)
_CELL = re.compile(r'</t[dh]>', re.I)
_SPACES = re.compile(r'[ \t\r\f\v]+')
_COMMENT = re.compile(r'<!--.*?-->', re.S)
_PRE = re.compile(r'<pre\b.*?</pre>', re.S | re.I)       # Chandra's "hierarchy box" diagrams
REF_LABELS = frozenset({'Bibliography'})
MIN_ENTRIES = 3          # a block of at least this many lines …
CITATION_SHARE = 0.6     # … this share of which start like a reference, is a reference list
PROSE = 300              # on a page of references, a block longer than this is kept
# Names cited like references, but not a list of works (devlog 189): a synonymy line (the year first,
# then a name and its page or figure), a page right after the year ("EHRENBERG, 1872, p. 310"), and a
# Treatise diagnosis ("Elatogomphus BODE, 1953, p. 58 [*E. latus; OD]").
_YEAR = r'(?:1[789]|20)\d{2}[a-z]?\b'
_NAMES = re.compile(
    rf'^\W*{_YEAR}(?=.*(?:\bp\.\s*\d+(?![\d\s]*[-–]\s*\d)|\b(?:pl|pls|figs?|taf|tab)\.\s*\w))'
    rf'|^.{{0,55}}?{_YEAR}\)?\s*[,:]?\s*(?:pp?|pag|pls?|figs?|taf)\.\s*\d'
    r'|\[\s*(?:=|\*\s*[A-Z])|[;,]\s*(?:S?OD|SD)\b[^\]]{0,40}\]', re.I)
# Where a work came out. On a page without a references heading, paragraphs that start with a
# citation are a list only when most name it: "Parks (1935, p. 18) also made …" does not.
_SOURCE = re.compile(
    r'\d\s*[-–—]\s*\d+|\bpp\.|\d\s*\(\s*\d+[^)]{0,12}\)|\d\s*:\s*\d|\bin press\b|\bdoi\b|https?:'
    r'|\b(?:Univ|Press\b|Publ|Bull|Journ|J\.|Proc|Trans|M[eé]m|Rep\.|Report|Ann\.|Annal|Abh|Zeit|Z\.|Soc\.|Society|Surv'
    r'|Mus\.|Museum|Acad|Akad|Rev\.|Review|Vol\.|Ser\.|Eds?\.|Verlag|Thesis|Dissert)'
    r'|[『「《]|\d\s*[집호권号巻卷期頁页쪽]|Труды|журнал|Изд', re.I)
SOURCE_SHARE = 0.5
SENTENCE_WORDS = 6       # in a picture, a line of this many words is kept (a label is shorter)


def plain(markup: str) -> str:
    """Markup as text: one line a paragraph, entities read, spaces squeezed."""
    text = _PRE.sub('\n', _COMMENT.sub('', markup or ''))
    text = _CELL.sub(' | ', _BREAK.sub('\n', text))
    text = html.unescape(_TAG.sub('', text))
    lines = (_SPACES.sub(' ', line).strip() for line in text.split('\n'))
    return '\n'.join(line for line in lines if line)


def is_entry(line: str) -> bool:
    """The line starts like a reference entry (author, year) and is not about a name."""
    return biblio.looks_like_citation(line) and not _NAMES.search(line)


def is_reference_list(text: str) -> bool:
    """Most of its lines start like a reference entry."""
    lines = [line for line in text.split('\n') if line.strip()]
    if len(lines) < MIN_ENTRIES:
        return False
    return sum(1 for line in lines if is_entry(line)) >= CITATION_SHARE * len(lines)


def _structured(markup: str) -> list[str]:
    out, in_refs = [], False
    for block in ocr_layout.parse_blocks(markup):
        if block.label in ocr_layout.CHROME_LABELS or block.label in REF_LABELS:
            continue
        if block.label in ocr_layout.PICTURE_LABELS:
            # its description, and any sentences inside: a core log or a table the OCR calls a
            # figure has its words there, a drawing has scattered labels (left out)
            alt = ' '.join(ocr_layout.alt_text(block.html).split())
            said = [line for line in plain(block.html).split('\n') if len(line.split()) >= SENTENCE_WORDS]
            text = '\n'.join(([alt] if alt else []) + said)
            if text:
                out.append(text)
            continue
        text = plain(block.html)
        if not text:
            continue
        if block.label in ocr_layout.HEADING_LABELS:
            in_refs = biblio.is_references_heading(text)
            if in_refs:
                continue
        elif in_refs or is_reference_list(text):
            continue
        out.append(text)
    return out


def _markdown(text: str) -> list[str]:
    out, in_refs = [], False
    for raw in re.split(r'\n\s*\n', text):
        para = plain(raw)
        if not para:
            continue
        first = para.split('\n', 1)[0]
        if biblio.is_references_heading(first):
            in_refs = True
            continue
        if first.startswith('#') or (in_refs and biblio.is_back_matter_heading(first)):
            in_refs = False                     # another section
            para = para.lstrip('# ')
        if in_refs or is_reference_list(para):
            continue
        out.append(para)
    return out


def _without_scattered_refs(blocks: list[str]) -> list[str]:
    """A page that is mostly reference lines, one a block (a list carried over from the page
    before, no heading): only its long prose stays."""
    if not is_reference_list('\n'.join(blocks)):
        return blocks
    entries = [line for b in blocks for line in b.split('\n') if is_entry(line)]
    if sum(1 for line in entries if _SOURCE.search(line)) < SOURCE_SHARE * len(entries):
        return blocks                   # paragraphs that open with a citation, not a list
    return [b for b in blocks if len(b) > PROSE and not is_entry(b)]


def page_text(passages: list[str]) -> str:
    """The page's reading text (see the module's docstring): what is cut into chunks."""
    markup = '\n'.join(passages)
    blocks = _structured(markup) if ocr_layout.is_structured(markup) else _markdown(markup)
    blocks = _without_scattered_refs(blocks)
    return '\n\n'.join(blocks)


def _cost(unit: str) -> int:
    return 1 if len(unit) == 1 and _CJK_CHAR.match(unit) else max(1, math.ceil(len(unit) / 4))


def spans(text: str, target: int = TARGET, overlap: int = OVERLAP) -> list[tuple[int, int]]:
    """[(start, end)] character spans of `text`, about `target` tokens each, each starting
    about `overlap` tokens before the previous one ended; preferably at a sentence's end."""
    units = [(m.start(), m.end(), _cost(m.group())) for m in _UNIT.finditer(text)]
    if not units:
        return []
    out, i, n = [], 0, len(units)
    while i < n:
        total, j, cut = 0, i, None
        while j < n and total + units[j][2] <= target:
            total += units[j][2]
            if total >= target * 0.8 and _SENTENCE_END.search(text[units[j][0]:units[j][1]]):
                cut = j + 1        # a sentence ends late enough: end here
                break
            j += 1
        end = cut if cut is not None else max(j, i + 1)
        if end >= n:
            end = n
        elif sum(u[2] for u in units[end:]) < MIN_TAIL:
            end = n                # a scrap at the end: keep it with this one
        out.append((units[i][0], units[end - 1][1]))
        if end >= n:
            break
        back, k = 0, end           # step back `overlap` tokens for the next start
        while k > i + 1 and back + units[k - 1][2] <= overlap:
            k -= 1
            back += units[k][2]
        i = k
    return out


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode('utf-8'), usedforsecurity=False).hexdigest()
