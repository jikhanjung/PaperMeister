"""Cutting a page's text into the pieces that are embedded (devlog 20261225_P01).

A page's text is its passages, in order, joined by a newline (`page_text`). A chunk is a span
of it, so a hit names its document and page and is cited as [doc N p.M] like any other.
Chunks never cross a page.

Sizes are counted in estimated tokens — the server has no tokenizer: a CJK character is
about one token, other words about one per four characters. The embedding answer reports
the real count; the target leaves room for the error.
"""
import hashlib
import math
import re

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


def page_text(passages: list[str]) -> str:
    return '\n'.join(passages)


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
