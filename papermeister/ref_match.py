"""Matching a parsed reference to a held document (P11) — pure, no database.

DOI exact, else a title score over an inverted token index. The desktop
(papermeister.references, peewee) and the server (Django) build the index from
their own tables with `build_index` and share every judgement below.
"""
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from typing import TypedDict

_WORD_RE = re.compile(r'\w+', re.UNICODE)
_STOP = {'the', 'a', 'an', 'of', 'and', 'in', 'on', 'for', 'to', 'with',
         'from', 'der', 'die', 'das', 'und', 'von', 'la', 'le', 'les', 'des'}


def normalize_doi(doi: str) -> str:
    if not doi:
        return ''
    d = doi.strip().lower()
    d = re.sub(r'^(https?://)?(dx\.)?doi\.org/', '', d)
    d = re.sub(r'^doi:\s*', '', d)
    return d.strip()


def title_tokens(title: str) -> list:
    toks = _WORD_RE.findall((title or '').lower())
    return [t for t in toks if t not in _STOP and (len(t) >= 3 or not t.isascii())]


def surname(name: str) -> str:
    """First-author surname from a stored 'Last, First' / 'First Last' string."""
    if not name:
        return ''
    if ',' in name:
        return name.split(',')[0].strip().lower()
    parts = name.split()
    return parts[-1].strip().lower() if parts else ''


def ref_surname(authors_json: str) -> str:
    try:
        authors = json.loads(authors_json or '[]')
    except (json.JSONDecodeError, TypeError):
        return ''
    if not authors:
        return ''
    a = authors[0]
    if isinstance(a, dict):
        return (a.get('family', '') or '').strip().lower()
    return surname(str(a))


class PaperIndexEntry(TypedDict):
    """One held paper as the resolver sees it.

    Declared rather than left as a plain dict so `entry['tokens']` is known to
    be a set: in a heterogeneous dict every value collapses to the union of all
    value types, and iterating it then looks like iterating an int.
    """
    tokens: set[str]
    year: int | None
    surname: str
    title: str


def build_index(papers: Iterable[tuple], dois: Iterable[tuple] = ()) -> dict:
    """Index for resolve_one from plain rows.

    papers: (id, title, year, first_author_name) — the name 'Last, First' or
    'First Last'; dois: (doi, id), first one per DOI wins.
    Returns {'doi_map': {doi: id}, 'papers': {id: PaperIndexEntry}, 'inverted': {token: {id}}}.
    """
    index_papers: dict = {}
    for pid, title, year, first in papers:
        index_papers[pid] = {'tokens': set(title_tokens(title)), 'year': year,
                             'surname': surname(first or ''), 'title': title or ''}
    doi_map: dict = {}
    for doi, pid in dois:
        nd = normalize_doi(doi)
        if nd:
            doi_map.setdefault(nd, pid)
    inverted = defaultdict(set)
    for pid, info in index_papers.items():
        for tok in info['tokens']:
            inverted[tok].add(pid)
    return {'doi_map': doi_map, 'papers': index_papers, 'inverted': inverted}


def _score_title(ref_toks, info, ref_year, ref_sn) -> float:
    """Similarity score between a reference and a held paper's title.

    Pure containment (inter/min) let a SHORT reference embedded in a LONG paper
    title score a perfect 1.0 (e.g. "On Growth and Form" inside "...the growth
    and form of teeth..."), a common false positive. We blend containment with
    Jaccard (symmetric) so a match must cover a fair share of BOTH titles —
    unless the token sets are near-identical, which is a confident same-title
    signal that also survives a missing/disagreeing year (recovers false
    negatives like exact-title refs left unresolved).
    """
    if not ref_toks or not info['tokens']:
        return 0.0
    rset = set(ref_toks)
    pset = info['tokens']
    inter = rset & pset
    if not inter:
        return 0.0
    ni, nr, npv = len(inter), len(rset), len(pset)
    # Near-identical token sets (allow one token off on the larger side, e.g. a
    # subtitle or OCR slip). A strong structural signal — trust it on its own.
    near_exact = ni >= 3 and ni >= max(nr, npv) - 1
    if near_exact:
        base = 0.95
    else:
        containment = ni / min(nr, npv)
        jaccard = ni / (nr + npv - ni)
        base = 0.5 * containment + 0.5 * jaccard

    score = base
    if ref_year and info['year']:
        if ref_year == info['year']:
            score += 0.1
        elif not near_exact:        # a near-identical title isn't vetoed by year
            score -= 0.3
    if ref_sn and info['surname'] and ref_sn == info['surname']:
        score += 0.15
    return score


def resolve_one(doi, title, year, authors_json, index,
                threshold=0.7, min_tokens=2):
    """Resolve a single reference against the index.

    Returns (paper_id|None, method, score|None) — method is 'doi'|'title'|'none'.
    """
    nd = normalize_doi(doi)
    if nd and nd in index['doi_map']:
        return index['doi_map'][nd], 'doi', 1.0

    toks = title_tokens(title)
    if not toks:
        return None, 'none', None

    counts = defaultdict(int)
    for tok in set(toks):
        for pid in index['inverted'].get(tok, ()):
            counts[pid] += 1
    rsn = ref_surname(authors_json)
    best_pid, best = None, 0.0
    for pid, c in counts.items():
        if c < min_tokens:
            continue
        s = _score_title(toks, index['papers'][pid], year, rsn)
        if s > best:
            best_pid, best = pid, s
    if best_pid is not None and best >= threshold:
        return best_pid, 'title', round(best, 3)
    return None, 'none', None
