"""PostgreSQL: the generated columns of migration 0017 — `fts` (tsvector) and `fts_words`
(how many words) — with no extension.

pm_words() in the database splits text as FTS5's unicode61 does (letters and digits, no
diacritics, lower case), and gives Han, kana and Hangul one character at a time: such text
has no spaces, so a word inside a run was never found. Queries go through the same function.

The rank is FTS5's bm25 (k1 1.2, b 0.75) over what was asked for — a word, a phrase or a
prefix each counts as one term. ts_rank_cd gives 0.1 an occurrence of such a term, so ten
times that is how often it is there (devlog 20261216_P01, "순위").
"""
import math
import re
import unicodedata
from dataclasses import dataclass, field

from django.core.cache import cache
from django.db import connection

from papermeister.search_rank import repair_query

_TOKEN = re.compile(r'"[^"]*"\*?|[()]|[^\s()"]+')
_OPERATORS = ('AND', 'OR', 'NOT')
#: How long the number of rows and how many hold a term are taken as known. They only weigh terms.
COUNTS_SECONDS = 3600


@dataclass
class Term:
    words: list[str]
    prefix: bool = False

    @property
    def tsquery(self) -> str:
        # pm_words leaves letters and digits only: nothing here needs escaping.
        out = ' <-> '.join(f"'{w}'" for w in self.words) + (':*' if self.prefix else '')
        return f'({out})' if len(self.words) > 1 else out


@dataclass
class Reading:
    tsquery: str
    #: What ranks a row: (its branch of the top OR, or '' when there is only one, the term).
    terms: list[tuple[str, Term]] = field(default_factory=list)


def _fetch(sql: str, params: list) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ── reading a query ─────────────────────────────────────────────────────────

class _Parser:
    """FTS5's grammar, loosest first: OR, AND, NOT, words side by side."""

    def __init__(self, tokens: list[str], words: dict[str, list[str]]):
        self.tokens, self.words, self.i = tokens, words, 0

    def peek(self) -> str | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def either(self) -> tuple[str, list]:
        branches = [self.both()]
        while self.peek() == 'OR':
            self.i += 1
            branches.append(self.both())
        branches = [b for b in branches if b[0]]
        if len(branches) < 2:
            return branches[0] if branches else ('', [])
        # As in FTS5, the words of "a b" in `a b OR c` count only where both are there.
        terms = [(branch if len(found) > 1 and not own else own, term)
                 for branch, found in branches for own, term in found]
        return '(' + ' | '.join(b for b, _ in branches) + ')', terms

    def both(self) -> tuple[str, list]:
        parts = [self.without()]
        while self.peek() == 'AND':
            self.i += 1
            parts.append(self.without())
        return self.joined(parts)

    def without(self) -> tuple[str, list]:
        query, terms = self.beside()
        while self.peek() == 'NOT':
            self.i += 1
            other = self.beside()[0]
            if query and other:
                query = f'({query} & !{other})'
        return query, terms

    def beside(self) -> tuple[str, list]:
        parts = []
        while self.peek() not in (None, ')', *_OPERATORS):
            token = self.peek()
            self.i += 1
            if token == '(':  # noqa: S105
                parts.append(self.either())
                self.i += 1
            elif self.words[token]:
                term = Term(self.words[token], token.endswith('*'))
                parts.append((term.tsquery, [('', term)]))
        return self.joined(parts)

    @staticmethod
    def joined(parts: list) -> tuple[str, list]:
        parts = [p for p in parts if p[0]]
        if len(parts) < 2:
            return parts[0] if parts else ('', [])
        return '(' + ' & '.join(q for q, _ in parts) + ')', [t for _, terms in parts for t in terms]


def read(query: str) -> Reading | None:
    """Repaired first, always: what FTS5 could read the repair leaves as it is."""
    for text in (repair_query(query), '"' + query.replace('"', ' ') + '"'):
        tokens = _TOKEN.findall(text)
        plain = sorted({t for t in tokens if t not in _OPERATORS and t not in '()'})
        if not plain:
            continue
        words = {t: w.split() for t, w in _fetch(
            'SELECT t, public.pm_words(t) FROM unnest(%s::text[]) AS t', [plain])}
        parser = _Parser(tokens, words)
        tsquery, terms = parser.either()
        if tsquery and parser.peek() is None:
            return Reading(tsquery, terms)
    return None


# ── ranking ─────────────────────────────────────────────────────────────────

def _size(table: str) -> tuple[int, float]:
    key = f'fts-size:{table}'
    size = cache.get(key)
    if size is None:
        size = _fetch(f'SELECT count(*), coalesce(avg(fts_words), 0)::float FROM {table}', [])[0]
        cache.set(key, size, COUNTS_SECONDS)
    return size


def _holding(table: str, terms: list[str]) -> dict[str, int]:
    """How many rows hold each term."""
    keys = {t: f'fts-n:{table}:' + t.encode().hex()[:200] for t in terms}
    known = cache.get_many(keys.values())
    out = {}
    for term, key in keys.items():
        if key not in known:
            known[key] = _fetch(f'SELECT count(*) FROM {table} WHERE fts @@ %s::tsquery', [term])[0][0]
            cache.set(key, known[key], COUNTS_SECONDS)
        out[term] = known[key]
    return out


def _ranked(table: str, columns: str, reading: Reading, n: int) -> list[tuple]:
    rows, mean = _size(table)
    terms = list(dict.fromkeys((branch, t.tsquery) for branch, t in reading.terms))
    holding = _holding(table, list(dict.fromkeys(t for _, t in terms)))
    parts, params = [], []
    for branch, term in terms:
        with_it = holding[term]
        weight = max(math.log((max(rows, with_it) - with_it + 0.5) / (with_it + 0.5)), 1e-6)
        part = (f'{weight!r} * 2.2 / (1 + 1.2 * (0.25 + 0.75 * fts_words / {max(mean, 1.0)!r})'
                ' / nullif(10 * ts_rank_cd(fts, %s::tsquery, 0), 0))')
        params.append(term)
        if branch:
            part = f'CASE WHEN fts @@ %s::tsquery THEN {part} END'
            params.insert(-1, branch)
        parts.append(f'coalesce({part}, 0)')
    return _fetch(f'SELECT {columns}, -({" + ".join(parts)})::float AS rank FROM {table} '
                  'WHERE fts @@ %s::tsquery ORDER BY rank, id LIMIT %s', [*params, reading.tsquery, n])


def passages(reading: Reading, n: int) -> list[tuple]:
    return _ranked('library_passage', 'document_id, page, id', reading, n)


def documents(reading: Reading, n: int) -> list[tuple]:
    return _ranked('library_document', 'id', reading, n)


def figures(reading: Reading, n: int) -> list[tuple]:
    return _ranked('library_figure', 'id', reading, n)


def entries(reading: Reading, n: int) -> list[tuple]:
    return _ranked('library_figureentry', 'figure_id, id', reading, n)


# ── excerpts ────────────────────────────────────────────────────────────────

class _Fold(dict):
    """For str.translate: each character without its diacritics, lower case — always one for
    one, so a place in the folded text is the same place in the text."""

    def __missing__(self, code: int) -> str:
        char = chr(code)
        first, *rest = unicodedata.normalize('NFD', char)
        low = (first if all(unicodedata.combining(c) for c in rest) else char).lower()
        self[code] = low if len(low) == 1 else char
        return self[code]


_fold = _Fold()
_CJK_SET = ('[ᄀ-ᇿ぀-ヿ㄰-㆏ㇰ-ㇿ㐀-䶿一-鿿'
            '가-힣豈-﫿\U00020000-\U0003134f]')
_CJK = re.compile(_CJK_SET)
#: A word's ends: no letter or digit beyond, or one that is a word by itself.
_START, _END = rf'(?:(?<![^\W_])|(?<={_CJK_SET}))', rf'(?:(?![^\W_])|(?={_CJK_SET}))'
#: About FTS5's 32 words.
SPAN, LEAD = 230, 60


def _pattern(term: Term) -> str:
    out, before = '', None
    for word in term.words:
        cjk = bool(_CJK.match(word))
        if before is None:
            out += '' if cjk else _START
        else:
            out += r'[\W_]*' if cjk or before else r'[\W_]+'
        out += re.escape(word)
        before = cjk
    return out + (r'[^\W_]*' if term.prefix else '' if before else _END)


#: A passage is the OCR's layout HTML: words are read, tags are not — but for a picture's
#: description, which is searched like the rest.
_ALT = re.compile(r'<img\b[^<>]*?\balt="([^"<>]*)"[^<>]*>', re.I)
_TAG = re.compile(r'<(script|style)\b.*?</\1\s*>|<[^<>]*>', re.I | re.S)


def excerpt(text: str, pattern: re.Pattern) -> str:
    """The stretch of `text` that holds the most of what was asked for, marked."""
    text = ' '.join(_TAG.sub(' ', _ALT.sub(r' \1 ', text)).split())
    hits = []
    for m in pattern.finditer(text.translate(_fold)):
        hits.append((m.start(), m.end(), m.lastindex))
        if len(hits) == 300:
            break
    start = 0
    if hits:
        best = max(range(len(hits)), key=lambda i: (
            len({h[2] for h in hits[i:i + 60] if h[1] <= hits[i][0] + SPAN - LEAD}), -i))
        start = max(0, hits[best][0] - LEAD)
        if start:                                   # at a word's start
            gap = re.compile(r'\s').search(text, start, hits[best][0])
            start = gap.end() if gap else start
    end = min(len(text), start + SPAN)
    if end < len(text):
        gap = text.rfind(' ', start + SPAN // 2, end)
        end = gap if gap > 0 else end
    out, at = [], start
    for a, b, _ in hits:
        if a >= at and b <= end:
            out += [text[at:a], '**', text[a:b], '**']
            at = b
    out.append(text[at:end])
    return ('...' if start else '') + ''.join(out) + ('...' if end < len(text) else '')


def snippets(reading: Reading, passage_ids: list[int]) -> dict[int, str]:
    terms = {t.tsquery: t for _, t in reading.terms}.values()
    pattern = re.compile('|'.join(f'({_pattern(t)})' for t in terms))
    rows = _fetch('SELECT id, text FROM library_passage WHERE id = ANY(%s)', [list(passage_ids)])
    return {pk: excerpt(text, pattern) for pk, text in rows}
