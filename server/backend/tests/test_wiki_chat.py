"""The wiki chat (devlog 20261210_P02): its turns get the wiki's write tools, every change
is a commit under the person's name, and a turn can be undone."""
import json

import pytest

from assistant import runner, worker
from assistant.models import Conversation, Turn
from wiki import edit, ingest, store

from .test_chat import sign_in
from .test_wiki import READING, Model, _doc


@pytest.fixture
def wiki_dir(settings, tmp_path):
    settings.PMSERVER_WIKI_DIR = tmp_path / 'wiki'
    return settings.PMSERVER_WIKI_DIR


def _mcp(client, method, params=None, turn=None, user='alice'):
    headers = {'X-PM-User': user}
    if turn is not None:
        headers['X-PM-Turn'] = str(turn)
    return client.post('/mcp', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}),
                       content_type='application/json', headers=headers).json()['result']


def _call(client, turn, name, **args):
    out = _mcp(client, 'tools/call', {'name': name, 'arguments': args}, turn=turn)
    text = out['content'][0]['text']
    return (json.loads(text) if not out['isError'] else text), out['isError']


@pytest.fixture
def wiki(data_dir, wiki_dir, users, api):
    doc = _doc(api, 'alice', 'y', 'Redlichia nobilis, the oldest trilobite in South Korea')
    rec = ingest.ingest(doc, ask=Model(READING))
    return doc, rec


def _turn(client, kind='wiki', question='fix the wiki'):
    sign_in(client)
    j = client.post('/ask/send', {'question': question, 'backend': 'claude', 'kind': kind}).json()
    return worker.claim_next(), j


def test_write_tools_are_for_wiki_turns_only(client, wiki):
    turn, j = _turn(client)
    assert Conversation.objects.get(pk=j['conversation']).kind == 'wiki' and j['url'].startswith('/wiki/chat?c=')
    names = {t['name'] for t in _mcp(client, 'tools/list', turn=turn.pk)['tools']}
    assert {'wiki_write', 'wiki_edit', 'wiki_merge'} <= names
    Turn.objects.filter(pk=turn.pk).update(status=Turn.DONE)

    ask, _ = _turn(client, kind='ask', question='q')
    assert 'wiki_write' not in {t['name'] for t in _mcp(client, 'tools/list', turn=ask.pk)['tools']}
    assert 'wiki_write' not in {t['name'] for t in _mcp(client, 'tools/list')['tools']}
    out, err = _call(client, ask.pk, 'wiki_edit', page='taxa/Redlichia nobilis', old_text='a', new_text='b')
    assert err and 'wiki chat only' in out


def test_edits_are_checked_committed_and_undone(client, wiki):
    doc, rec = wiki
    key = rec.page.split('/', 1)[1]
    turn, _ = _turn(client)
    # A new topic page citing the paper.
    page = (f'---\ntype: topic\nname: Korean Redlichia\naliases: []\n---\n# Korean Redlichia\n\n## Overview\n'
            f'The oldest trilobite in Korea is [[taxa/Redlichia nobilis]] [[papers/{key}]] p.1.\n\n## Literature\n')
    out, err = _call(client, turn.pk, 'wiki_write', page='topics/Korean Redlichia', text=page)
    assert not err and out['created'] and out['url'].endswith('/wiki/p/topics/Korean%20Redlichia')
    # Refused: a made-up source, a wrong type, a paper page made by hand, the index.
    bad, err = _call(client, turn.pk, 'wiki_write', page='topics/X',
                     text=page.replace(key, 'nobody-1999-deadbeef'))
    assert err and 'no wiki page' in bad
    assert _call(client, turn.pk, 'wiki_write', page='taxa/X', text=page)[1]
    assert _call(client, turn.pk, 'wiki_write', page='papers/new-2000-00000000', text=page)[1]
    assert _call(client, turn.pk, 'wiki_write', page='index', text='x')[1]
    # Edit one passage; move a page and its links follow; merge a duplicate.
    out, err = _call(client, turn.pk, 'wiki_edit', page='topics/Korean Redlichia',
                     old_text='The oldest trilobite', new_text='The earliest trilobite')
    assert not err
    out, err = _call(client, turn.pk, 'wiki_move', page='formations/Gurangri Formation', to='formations/Gurangri Fm')
    assert not err and rec.page in out['links_fixed_in']
    assert '[[formations/Gurangri Fm]]' in store.read(rec.page)
    store_dup = store.read('taxa/Redlichia nobilis').replace('name: Redlichia nobilis', 'name: Redlichia nobilia')
    _call(client, turn.pk, 'wiki_write', page='taxa/Redlichia nobilia', text=store_dup.replace('# Redlichia nobilis', '# Redlichia nobilia'))
    out, err = _call(client, turn.pk, 'wiki_merge', page='taxa/Redlichia nobilia', into='taxa/Redlichia nobilis')
    assert not err and not store.exists('taxa/Redlichia nobilia')
    assert 'Redlichia nobilia' in store.front_matter(store.read('taxa/Redlichia nobilis'))[0]['aliases']
    # Delete: refused while linked, unless forced.
    assert 'link here' in _call(client, turn.pk, 'wiki_delete', page='taxa/Redlichia nobilis')[0]

    turn.refresh_from_db()
    assert len(turn.wiki_commits) == 5 and all(c['author'] == 'alice' for c in store.history(None, 5))
    # The turn ends: a log line; its JSON lists the changes and offers undo.
    worker.run_turn(turn, run=lambda *a, **k: runner.Result(answer='Changed [[topics/Korean Redlichia]].', seconds=1))
    assert 'chat | alice | #' in store.read('log')
    st = client.get(f'/ask/turn/{turn.pk}').json()
    assert st['undo'] and len(st['changes']) == 5 and '/wiki/p/topics/Korean%20Redlichia' in st['html']

    # Someone changes one page again; undo puts the rest back and leaves that one.
    edit.edit('topics/Korean Redlichia', 'earliest', 'first', user='bob')
    st = client.post(st['undo']).json()
    assert st['reverted'] and st['kept'] == ['topics/Korean Redlichia']
    assert store.exists('formations/Gurangri Formation') and not store.exists('formations/Gurangri Fm')
    assert store.exists('taxa/Redlichia nobilis') and '[[formations/Gurangri Formation]]' in store.read(rec.page)
    assert client.post(st['undo'] if st.get('undo') else f'/ask/turn/{turn.pk}/undo').status_code == 200


def test_the_wiki_chat_page_and_its_instructions(client, wiki, settings):
    sign_in(client)
    assert client.get('/wiki/chat').status_code == 200
    turn, j = _turn(client)
    assert client.get(f"/ask?c={j['conversation']}").status_code == 302         # its own page
    seen = {}

    def run(backend, question, history, *, system='', **kw):
        seen['system'], seen['timeout'] = system, kw['timeout']
        return runner.Result(answer='nothing changed', seconds=1)
    worker.run_turn(turn, run=run)
    assert 'You keep the library wiki' in seen['system'] and 'library wiki — schema' in seen['system']
    assert seen['timeout'] == settings.ASSISTANT_WIKI_TIMEOUT
    assert 'chat |' not in store.read('log')                                      # nothing changed, no line
    from django.core.management import call_command
    call_command('adduser', 'carol', verbosity=0)
    sign_in(client, 'carol')
    assert client.get('/wiki/chat').status_code == 404
    assert client.post('/ask/send', {'question': 'q', 'backend': 'claude', 'kind': 'wiki'}).status_code == 403


def test_the_wiki_chat_docks_beside_the_wiki(client, wiki):
    sign_in(client)
    page = client.get('/wiki/').content.decode()
    assert 'id="chatpane"' in page and 'id="chat-toggle"' in page                 # the panel, closed until asked
    turn, j = _turn(client)
    framed = client.get(f"/wiki/chat?embed=1&c={j['conversation']}")
    assert framed['X-Frame-Options'] == 'SAMEORIGIN'                              # the wiki frames it
    html = framed.content.decode()
    assert 'class="embed"' in html and 'id="convs"' in html and '<header>' not in html
    assert '<header>' in client.get('/wiki/chat').content.decode()                 # its own page as before
    assert client.get('/ask?embed=1').status_code == 200 and 'class="embed"' not in client.get('/ask?embed=1').content.decode()
    gone = client.post(f"/ask/c/{j['conversation']}/delete?embed=1")
    assert gone.status_code == 302 and gone['Location'] == '/wiki/chat?embed=1'
