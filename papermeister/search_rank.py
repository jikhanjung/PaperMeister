"""Query terms and the title boost of full-text search — shared by the desktop
(`search.py`) and the server's search API, so both rank alike."""
import re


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
