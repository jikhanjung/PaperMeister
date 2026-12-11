"""SCODA (trilobase's systematics) for the assistant: one lookup by genus name.

SCODA's MCP server (settings.SCODA_URL; trilobase's packages, engine scoda-engine)
answers named queries by taxon id, but has no lookup by name: the one way in is
`genera_list`, every genus at once (trilobita: 5,155 rows, 900 KB), which does not fit
in a model's context. So this module reads that list and `assertion_list` (every
placement and synonymy with its source, 8,383 rows) once per package version, keeps
them in memory, and answers a name with the genus, what each source says of it, and its
place in each classification profile — one tool call (`scoda_genus`).

The model CLI may also get SCODA's own server for the other queries (runner.py).
When SCODA gains a name query of its own, `_genera` can use it.
"""
from __future__ import annotations

import difflib
import json
import threading
import time
import unicodedata

import requests
from django.conf import settings

#: Packages whose synonymy has been checked (trilobase's own). In the Treatise packages of
#: 2026-12-11 the SYNONYM_OF assertions run senior → junior ("Lingula SYNONYM_OF Pharetra" is
#: the Treatise's "Lingula [=Pharetra]") and the junior names are listed as valid genera.
CHECKED = ('trilobita',)
UNCHECKED_NOTE = ('Synonymy in this package is not checked: its SYNONYM_OF assertions may run from the '
                  'senior name to the junior (read "A SYNONYM_OF B" as "A [=B]"), and junior names may be '
                  'listed as valid genera. Rely on the placements; check synonymy in the papers.')

#: How long a package's lists are trusted before its version is checked again.
CHECK_SECONDS = 600
TIMEOUT = 30

_lock = threading.Lock()
_cache: dict[str, dict] = {}     # package → {'version', 'checked', 'genera', 'by_key', 'assertions', 'profiles'}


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


def key(name: str) -> str:
    """A name as compared: case, accents and spaces aside."""
    folded = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()
    return ''.join(folded.lower().split())


_UMLAUT = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'Ä': 'Ae', 'Ö': 'Oe', 'Ü': 'Ue'})


def keys(name: str) -> list[str]:
    """The keys a name may be listed under: an umlaut dropped (Grönwallia → Gronwallia) or
    written out, as the Code has it for older German names (→ Groenwallia)."""
    return list(dict.fromkeys((key(name), key(name.translate(_UMLAUT)))))


def _load(package: str) -> dict:
    version = _rpc('get_metadata', {'package': package}).get('version', '')
    genera = query(package, 'genera_list')
    by_key: dict[str, list[dict]] = {}
    for g in genera:
        by_key.setdefault(key(g['name']), []).append(g)
    try:
        assertions = query(package, 'assertion_list')
    except ScodaError:
        assertions = []
    try:
        profiles = [{'id': p['id'], 'name': p['name']} for p in query(package, 'profile_list')]
    except ScodaError:
        profiles = []
    return {'version': version, 'checked': time.monotonic(), 'genera': genera, 'by_key': by_key,
            'assertions': assertions, 'profiles': profiles}


def _package(package: str) -> dict:
    """The package's lists, read again when its version has changed."""
    with _lock:
        held = _cache.get(package)
        if held and time.monotonic() - held['checked'] < CHECK_SECONDS:
            return held
        if held:
            version = _rpc('get_metadata', {'package': package}).get('version', '')
            if version == held['version']:
                held['checked'] = time.monotonic()
                return held
        _cache[package] = _load(package)
        return _cache[package]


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


def _optional(package: str, name: str, params: dict) -> list[dict]:
    """A query not every package has: none of its rows when it is missing."""
    try:
        return query(package, name, params)
    except ScodaError:
        return []


def _source(a: dict) -> str:
    return f"{a.get('ref_authors') or 'source not given'} {a.get('ref_year') or ''}".strip()


def genus(name: str, package: str = 'trilobita') -> dict:
    """A genus by name: its entry, what each source asserts of it, its junior synonyms, and its
    place in each profile; close spellings when there is no such name."""
    if not enabled():
        raise ScodaError('SCODA is not set up on this server')
    held = _package(package)
    found = [g for k in keys(name) for g in held['by_key'].get(k, [])]
    out: dict = {'package': package, 'version': held['version'],
                 'profiles': [p['name'] for p in held['profiles']], 'matches': []}
    if package not in CHECKED:
        out['note'] = UNCHECKED_NOTE
    for g in found[:3]:
        first = held['profiles'][0]['id'] if held['profiles'] else 1
        detail = (_optional(package, 'taxon_detail', {'taxon_id': g['id'], 'profile_id': first}) or [{}])[0]
        mine = [a for a in held['assertions'] if key(a.get('subject_name') or '') == key(g['name'])]
        juniors = [a for a in held['assertions'] if a.get('predicate') == 'SYNONYM_OF'
                   and key(a.get('object_name') or '') == key(g['name'])]
        out['matches'].append({
            'taxon_id': g['id'], 'name': g['name'], 'author': g.get('author'), 'year': g.get('year'),
            'valid': bool(g.get('is_valid')), 'family': g.get('family'), 'age': g.get('temporal_code'),
            'type_species': detail.get('type_species'), 'formation': detail.get('formation'),
            'location': g.get('location'),
            'entry': detail.get('raw_entry'),     # the source's own line (Jell & Adrain 2002)
            # Only trilobita has genus_synonyms; elsewhere the SYNONYM_OF assertions say it.
            'synonyms': [_synonym(r) for r in _optional(package, 'genus_synonyms', {'taxon_id': g['id']})],
            'assertions': [f"{a['predicate']} {a.get('object_name')} — {_source(a)}"
                           + ('' if a.get('assertion_status') in (None, 'asserted') else f" ({a['assertion_status']})")
                           for a in mine],
            'junior_synonyms': [f"{a.get('subject_name')} — {_source(a)}" for a in juniors],
            'placement': _placement(package, g['id'], held['profiles']),
        })
    if not found:
        names = [g['name'] for g in held['genera']]
        out['close'] = difflib.get_close_matches(name, names, n=8, cutoff=0.75)
    return out


def _synonym(r: dict) -> str:
    fide = ', '.join(x for x in (r.get('fide_author'), str(r.get('fide_year') or '')) if x)
    note = f" ({r['notes']})" if r.get('notes') else ''
    head = f"{r.get('synonym_type') or 'synonym'} of {r.get('senior_name') or r.get('senior_taxon_name')}"
    return head + (f' — {fide}' if fide else '') + note
