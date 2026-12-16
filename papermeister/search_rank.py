"""Query terms and the title boost of full-text search — shared by the desktop
(`search.py`) and the server's search API, so both rank alike — and the repair of a
query FTS5 cannot read (the server's searches)."""
import re

_TOKEN = re.compile(r'"[^"]*"?\*?|[()]|[^\s()"]+')
_OPERATORS = ('AND', 'OR', 'NOT')


def repair_query(query):
    """`query` as FTS5 will read it, or '' when there is no telling what was meant.

    For a query FTS5 refused. People and models write `Cuen-Romero`, `M'Coy`, `St.`
    and `Lichidae (unusual OR bizarre)`: a word with a mark in it has to be quoted,
    and beside a parenthesis AND has to be spelled out."""
    parts = _TOKEN.findall(query or '')
    if parts.count('(') != parts.count(')'):
        parts = [t for t in parts if t not in ('(', ')')]
    out = []

    def open_end():
        """Where a word is due: at the start, after an operator, after '('."""
        return not out or out[-1] in _OPERATORS or out[-1] == '('

    for part in parts:
        if part in _OPERATORS:
            if part == 'NOT' and out and out[-1] in _OPERATORS:
                out[-1] = 'NOT'                  # "a AND NOT b": FTS5's NOT stands between two
            elif part == 'NOT' and open_end():
                return ''                        # without it the query would ask for the opposite
            elif not open_end():
                out.append(part)
            continue
        if part == ')':
            while out and out[-1] in _OPERATORS:
                out.pop()
            if out and out[-1] == '(':
                out.pop()
            elif out:
                out.append(part)
            continue
        if part != '(':
            if not re.search(r'\w', part):
                continue                         # a dash or an ampersand on its own
            if not re.fullmatch(r'\w+\*?', part):
                word = part.rstrip('*')
                part = '"' + word.strip('"') + '"' + ('*' if part.endswith('*') else '')
        if not open_end() and (part == '(' or out[-1] == ')'):
            out.append('AND')
        out.append(part)
    while out and (out[-1] in _OPERATORS or out[-1] == '('):
        out.pop()
    return ' '.join(out)


def fts_attempts(query):
    """What to give FTS5, in turn, until it can read one: the query as it is, the query
    repaired, and all of it as one phrase."""
    tries = [query, repair_query(query), '"' + query.replace('"', '""') + '"']
    return [q for n, q in enumerate(tries) if q and q not in tries[:n]]


def query_terms(query):
    """Lowercased word tokens from a query, stripped of FTS5 syntax.

    Used for the document-level title boost (below) and for UI highlighting.
    Keeps tokens ≥2 chars or any non-ASCII run (so CJK queries survive).
    """
    toks = re.findall(r'\w+', (query or '').lower(), re.UNICODE)
    stop = {'and', 'or', 'not', 'near'}
    return [t for t in toks if t not in stop and (len(t) >= 2 or not t.isascii())]


def title_tier(title, terms):
    """0 when every query term is in the title, 1 when some are, 2 when none (or
    no terms). Results sort by (tier, BM25 rank): a paper whose query is in its
    TITLE but sparse in the body still ranks above body-heavy papers (the
    classic "trilobite" problem)."""
    if not terms:
        return 2
    title = (title or '').lower()
    hits = sum(1 for t in terms if t in title)
    if hits == len(terms):
        return 0
    if hits:
        return 1
    return 2
