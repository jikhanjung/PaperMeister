"""SCODA for the assistant: the name lookup (assistant.scoda), its tool, and the CLI wiring."""
import json

import pytest

from assistant import chat, runner, scoda, tools
from assistant.models import TurnEvent

from .test_chat import fake_cli, on_path  # noqa: F401 — fixture

GENERA = [
    {'id': 1, 'name': 'Peratagnostus', 'author': 'OPIK', 'year': '1967', 'family': None,
     'temporal_code': None, 'is_valid': 0, 'location': None},
    {'id': 2, 'name': 'Phaldagnostus', 'author': 'IVSHIN in KHALFIN', 'year': '1960', 'family': None,
     'temporal_code': 'UCAM', 'is_valid': 1, 'location': 'Kazakhstan'},
    {'id': 3, 'name': 'Groenwallia', 'author': 'X', 'year': '1900', 'family': 'F', 'temporal_code': '',
     'is_valid': 1, 'location': ''},
]
ASSERTIONS = [
    {'predicate': 'SYNONYM_OF', 'subject_name': 'Peratagnostus', 'object_name': 'Phaldagnostus',
     'ref_authors': 'JELL, P.A. & ADRAIN, J.M.', 'ref_year': 2002, 'assertion_status': 'asserted'},
    {'predicate': 'PLACED_IN', 'subject_name': 'Peratagnostus', 'object_name': 'Spinagnostinae',
     'ref_authors': 'SHERGOLD, J.H.', 'ref_year': 1997, 'assertion_status': 'asserted'},
]


@pytest.fixture
def fake_scoda(settings, monkeypatch):
    settings.SCODA_URL = 'http://scoda.test/mcp'
    scoda._cache.clear()
    calls = []

    def rpc(tool, arguments):
        calls.append((tool, arguments.get('query_name')))
        if tool == 'get_metadata':
            return {'version': '0.3.6'}
        q, params = arguments['query_name'], arguments.get('params') or {}
        rows = {
            'genera_list': GENERA, 'assertion_list': ASSERTIONS,
            'profile_list': [{'id': 1, 'name': 'Jell & Adrain 2002 + Adrain 2011'}, {'id': 3, 'name': 'treatise1997'}],
            'taxon_detail': [{'type_species': 'nobilis', 'formation': None,
                              'raw_entry': 'Peratagnostus OPIK, 1967 [nobilis] … [j.s.s. of Phaldagnostus, fide SHERGOLD, 1982].'}],
            'genus_synonyms': [{'synonym_type': 'j.s.s.', 'senior_name': 'Phaldagnostus',
                                'fide_author': 'JELL, P.A. & ADRAIN, J.M.', 'fide_year': '2002',
                                'notes': 'j.s.s., fide SHERGOLD, 1982'}] if params.get('taxon_id') == 1 else [],
            'genus_hierarchy': [{'rank': 'Phylum', 'name': 'Arthropoda'}, {'rank': 'Class', 'name': 'Trilobita'},
                                {'rank': 'Family', 'name': 'UNCERTAIN' if params.get('profile_id') == 1 else 'Spinagnostidae'}],
        }[q]
        return {'rows': rows}
    monkeypatch.setattr(scoda, '_rpc', rpc)
    return calls


def test_a_genus_by_name_with_its_sources_and_profiles(fake_scoda):
    out = scoda.genus('peratagnostus')
    m, = out['matches']
    assert out['version'] == '0.3.6' and m['taxon_id'] == 1 and m['valid'] is False
    assert m['entry'].startswith('Peratagnostus OPIK, 1967')
    assert m['synonyms'] == ['j.s.s. of Phaldagnostus — JELL, P.A. & ADRAIN, J.M., 2002 (j.s.s., fide SHERGOLD, 1982)']
    assert 'PLACED_IN Spinagnostinae — SHERGOLD, J.H. 1997' in m['assertions']
    assert m['placement'] == {'Jell & Adrain 2002 + Adrain 2011': 'Class Trilobita > Family UNCERTAIN',
                              'treatise1997': 'Class Trilobita > Family Spinagnostidae'}
    # The senior name lists its junior synonyms.
    assert scoda.genus('Phaldagnostus')['matches'][0]['junior_synonyms'] == ['Peratagnostus — JELL, P.A. & ADRAIN, J.M. 2002']


def test_accents_and_close_spellings(fake_scoda):
    assert scoda.genus('Grönwallia')['matches'][0]['name'] == 'Groenwallia'
    out = scoda.genus('Phalagnostus')        # not there: the OCR-near name is offered
    assert out['matches'] == [] and 'Phaldagnostus' in out['close']


def test_the_lists_are_read_once_per_version(fake_scoda):
    scoda.genus('Peratagnostus')
    scoda.genus('Phaldagnostus')
    assert [c for c in fake_scoda if c[1] == 'genera_list'] == [('execute_named_query', 'genera_list')]


def test_the_tool_is_offered_only_when_scoda_is_set_up(settings, fake_scoda):
    assert 'scoda_genus' in [t['name'] for t in tools.catalogue()]
    settings.SCODA_URL = ''
    assert 'scoda_genus' not in [t['name'] for t in tools.catalogue()]
    with pytest.raises(tools.ToolError, match='not set up'):
        tools.scoda_genus(None, 'Peratagnostus')


def test_claude_gets_the_scoda_server_and_its_tools_are_named(on_path):  # noqa: F811
    fake_cli(on_path, 'claude', '''
import json, sys
sys.stdin.read()
cfg = json.load(open(sys.argv[sys.argv.index('--mcp-config') + 1]))
assert cfg['mcpServers']['scoda']['url'] == 'http://scoda.test/mcp'
assert sys.argv[sys.argv.index('--allowedTools') + 1] == 'mcp__papermeister,mcp__scoda'
assert 'SCODA' in sys.argv[sys.argv.index('--append-system-prompt') + 1]
print(json.dumps({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "mcp__scoda__execute_named_query", "input": {"query_name": "family_genera"}},
    {"type": "tool_use", "name": "mcp__papermeister__scoda_genus", "input": {"name": "X"}}]}}))
print(json.dumps({"type": "result", "result": "ok"}))
''')
    calls = []
    runner.run('claude', 'q', [], user='alice', turn_id=1, mcp_url='http://web:8000/mcp',
               scoda_url='http://scoda.test/mcp', on_tool=lambda n, a: calls.append(n))
    assert calls == ['scoda.execute_named_query', 'scoda_genus']


def test_without_scoda_the_cli_gets_only_the_library(on_path):  # noqa: F811
    fake_cli(on_path, 'claude', '''
import json, sys
sys.stdin.read()
cfg = json.load(open(sys.argv[sys.argv.index('--mcp-config') + 1]))
assert list(cfg['mcpServers']) == ['papermeister'] and 'SCODA' not in ' '.join(sys.argv)
print(json.dumps({"type": "result", "result": "ok"}))
''')
    assert runner.run('claude', 'q', [], user='alice', turn_id=1, mcp_url='http://web:8000/mcp').answer == 'ok'


def test_codex_gets_the_scoda_server(on_path):  # noqa: F811
    fake_cli(on_path, 'codex', '''
import json, sys
sys.stdin.read()
cfg = ' '.join(sys.argv)
assert 'mcp_servers.scoda.url="http://scoda.test/mcp"' in cfg
assert 'mcp_servers.scoda.default_tools_approval_mode="approve"' in cfg
print(json.dumps({"type": "item.started", "item": {"type": "mcp_tool_call", "server": "scoda",
                  "tool": "execute_named_query", "arguments": {"query_name": "taxon_children"}}}))
open(sys.argv[sys.argv.index('-o') + 1], 'w').write('ok')
''')
    calls = []
    runner.run('codex', 'q', [], user='alice', turn_id=1, mcp_url='http://web:8000/mcp',
               scoda_url='http://scoda.test/mcp', on_tool=lambda n, a: calls.append(n))
    assert calls == ['scoda.execute_named_query']


def test_scoda_calls_read_on_the_page():
    from django.utils import translation
    with translation.override('en'):
        ev = TurnEvent(kind=TurnEvent.TOOL, name='scoda.execute_named_query',
                       detail=json.dumps({'query_name': 'family_genera'}))
        assert chat.event_text(ev) == 'SCODA query: family_genera'
        ev = TurnEvent(kind=TurnEvent.TOOL, name='scoda_genus', detail=json.dumps({'name': 'Peratagnostus'}))
        assert chat.event_text(ev) == 'Look up in SCODA: Peratagnostus'


def test_a_package_with_unchecked_synonymy_says_so(fake_scoda):
    assert 'note' not in scoda.genus('Peratagnostus')
    assert 'not checked' in scoda.genus('Peratagnostus', 'brachiopoda')['note']


def test_a_query_a_package_lacks_is_left_out(fake_scoda, monkeypatch):
    real = scoda._rpc

    def rpc(tool, arguments):
        if arguments.get('query_name') == 'genus_synonyms':
            raise scoda.ScodaError("SCODA: Named query 'genus_synonyms' not found.")
        return real(tool, arguments)
    monkeypatch.setattr(scoda, '_rpc', rpc)
    m, = scoda.genus('Peratagnostus', 'brachiopoda')['matches']
    assert m['synonyms'] == [] and 'SYNONYM_OF Phaldagnostus — JELL, P.A. & ADRAIN, J.M. 2002' in m['assertions']
