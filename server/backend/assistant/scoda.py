"""SCODA (trilobase's systematics) for the assistant: one lookup by genus name.

SCODA's MCP server (settings.SCODA_URL; trilobase's packages, engine scoda-engine)
finds a name with `search_taxa` (engine 0.3.14: case, accents and umlaut spellings
folded) and answers named queries by taxon id. `genus` puts those together: the genus,
what each source asserts of it, its synonyms both ways, and its place in each
classification profile — one tool call (`scoda_genus`) instead of five.

The model CLI may also get SCODA's own server for the other queries (runner.py).
"""
from __future__ import annotations

import difflib
import json
import threading
import time

import requests
from django.conf import settings

#: How long a package's profile list is kept.
CHECK_SECONDS = 600
TIMEOUT = 30
#: How much of a missing name is searched for close spellings.
CLOSE_PREFIX = 3

_lock = threading.Lock()
_profiles: dict[str, tuple[float, list[dict]]] = {}     # package → (when read, profiles)
_queries: dict[str, tuple[float, set[str]]] = {}        # package → (when read, its named queries)


class ScodaError(Exception):
    """SCODA is not set up, did not answer, or refused the query."""


def enabled() -> bool:
    return bool(settings.SCODA_URL)


def _rpc(tool: str, arguments: dict):
    body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': arguments}}
    try:
        resp = requests.post(settings.SCODA_URL, json=body, timeout=TIMEOUT,
                             headers={'Accept': 'application/json, text/event-stream'})
        resp.raise_for_status()
        reply = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise ScodaError(f'SCODA did not answer: {exc}') from exc
    if 'error' in reply:
        raise ScodaError(f"SCODA: {reply['error'].get('message', reply['error'])}")
    try:
        out = json.loads(reply['result']['content'][0]['text'])
    except (KeyError, IndexError, ValueError) as exc:
        raise ScodaError('SCODA gave an answer this server cannot read') from exc
    if isinstance(out, dict) and 'error' in out:
        raise ScodaError(f"SCODA: {out['error']}")
    return out


def query(package: str, name: str, params: dict | None = None) -> list[dict]:
    return _rpc('execute_named_query', {'package': package, 'query_name': name, 'params': params or {}})['rows']


def search(name: str, package: str, match: str = 'exact', limit: int = 5) -> list[dict]:
    return _rpc('search_taxa', {'name': name, 'package': package, 'rank': 'Genus',
                                'match': match, 'limit': limit}).get('results', [])


def profiles(package: str) -> list[dict]:
    with _lock:
        held = _profiles.get(package)
        if held and time.monotonic() - held[0] < CHECK_SECONDS:
            return held[1]
    try:
        rows = [{'id': p['id'], 'name': p['name']} for p in query(package, 'profile_list')]
    except ScodaError:
        rows = []
    with _lock:
        _profiles[package] = (time.monotonic(), rows)
    return rows


def _placement(package: str, taxon_id: int, profiles: list[dict]) -> dict:
    out = {}
    for p in profiles:
        try:
            chain = query(package, 'genus_hierarchy', {'taxon_id': taxon_id, 'profile_id': p['id']})
        except ScodaError:
            continue
        if chain:
            out[p['name']] = ' > '.join(f"{r['rank']} {r['name']}" for r in chain if r['rank'] != 'Phylum')
    return out


def queries(package: str) -> set[str]:
    """The named queries a package has; empty when SCODA could not say."""
    with _lock:
        held = _queries.get(package)
        if held and time.monotonic() - held[0] < CHECK_SECONDS:
            return held[1]
    try:
        names = {q['name'] for q in _rpc('list_available_queries', {'package': package})}
    except (ScodaError, KeyError, TypeError):
        names = set()
    with _lock:
        _queries[package] = (time.monotonic(), names)
    return names


def _optional(package: str, name: str, params: dict) -> list[dict]:
    """A query not every package has: none of its rows when it is missing. Not asked at all when
    the package's list says it lacks it — otherwise SCODA logs "Named query not found" each time."""
    have = queries(package)
    if have and name not in have:
        return []
    try:
        return query(package, name, params)
    except ScodaError:
        return []


def _source(a: dict) -> str:
    return f"{a.get('ref_authors') or 'source not given'} {a.get('ref_year') or ''}".strip()


def genus(name: str, package: str = 'trilobita') -> dict:
    """A genus by name: its entry, what each source asserts of it, its synonyms both ways, and
    its place in each profile; close spellings when there is no such name."""
    if not enabled():
        raise ScodaError('SCODA is not set up on this server')
    found = search(name, package)
    held = profiles(package)
    out: dict = {'package': package, 'profiles': [p['name'] for p in held], 'matches': []}
    for g in found[:3]:
        first = held[0]['id'] if held else 1
        detail = (_optional(package, 'taxon_detail', {'taxon_id': g['id'], 'profile_id': first}) or [{}])[0]
        mine = _optional(package, 'taxon_assertions', {'taxon_id': g['id']})
        out['matches'].append({
            'taxon_id': g['id'], 'name': g['name'], 'author': g.get('author'), 'year': g.get('year'),
            'valid': bool(g.get('is_valid')), 'family': g.get('family'), 'age': g.get('temporal_code'),
            'type_species': detail.get('type_species'), 'formation': detail.get('formation'),
            'location': detail.get('location'),
            'entry': detail.get('raw_entry'),     # the source's own line (Jell & Adrain 2002)
            # Only trilobita has genus_synonyms (with its fide); elsewhere the assertions say it.
            'synonyms': [_synonym(r) for r in _optional(package, 'genus_synonyms', {'taxon_id': g['id']})],
            'assertions': [f"{a['predicate']} {a.get('object_name')}"
                           + (f" ({a['synonym_type']})" if a.get('synonym_type') else '') + f' — {_source(a)}'
                           + ('' if a.get('assertion_status') in (None, 'asserted') else f" ({a['assertion_status']})")
                           + (f" [{a['notes']}]" if a.get('notes') else '')
                           for a in mine],
            'junior_synonyms': [s['name'] + (f" ({s['synonym_type']})" if s.get('synonym_type') else '')
                                for s in g.get('synonyms') or []],
            'placement': _placement(package, g['id'], held),
        })
    if not found:
        near = search(name[:CLOSE_PREFIX], package, match='prefix', limit=200)
        out['close'] = difflib.get_close_matches(name, [g['name'] for g in near], n=8, cutoff=0.75)
    return out


def _synonym(r: dict) -> str:
    fide = ', '.join(x for x in (r.get('fide_author'), str(r.get('fide_year') or '')) if x)
    note = f" ({r['notes']})" if r.get('notes') else ''
    head = f"{r.get('synonym_type') or 'synonym'} of {r.get('senior_name') or r.get('senior_taxon_name')}"
    return head + (f' — {fide}' if fide else '') + note
