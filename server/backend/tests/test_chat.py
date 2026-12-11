"""The web chat (devlog 20261209_P01, stage 2): queueing, running, budget, rendering."""
import json
import os
import stat

import pytest

from assistant import render, runner, worker
from assistant.models import Conversation, Turn, TurnEvent

from .test_assistant import PAGE_1, add_doc, add_figure, rpc


def sign_in(client, name='alice'):
    from django.contrib.auth import get_user_model
    client.force_login(get_user_model().objects.get(username=name))


def send(client, question='Redlichia?', backend='claude', conversation=''):
    return client.post('/ask/send', {'question': question, 'backend': backend, 'conversation': conversation})


def test_send_queues_a_turn_in_a_new_conversation(client, users):
    sign_in(client)
    r = send(client)
    assert r.status_code == 200
    j = r.json()
    turn = Turn.objects.get(pk=j['turn']['id'])
    assert (turn.status, turn.backend, turn.conversation_id) == (Turn.QUEUED, 'claude', j['conversation'])
    assert j['turn']['ahead'] == 0
    # One question at a time per conversation; unknown models and empty questions are refused.
    assert send(client, conversation=str(j['conversation'])).status_code == 409
    assert send(client, backend='qwen').status_code == 400
    assert send(client, question='  ').status_code == 400
    # Someone else's turn and conversation are not found.
    sign_in(client, 'bob')
    assert client.get(f"/ask/turn/{turn.pk}").status_code == 404
    assert client.get(f"/ask?c={j['conversation']}").status_code == 404
    assert send(client, conversation=str(j['conversation'])).status_code == 404


def test_the_page_lists_conversations_and_turns(client, users):
    sign_in(client)
    j = send(client, question='Hyolith 계통').json()
    page = client.get('/ask').content.decode()
    assert 'Hyolith 계통' in page and '조수' in page
    page = client.get(f"/ask?c={j['conversation']}").content.decode()
    assert f'data-turn="{j["turn"]["id"]}"' in page
    assert client.get('/ask', follow=False).status_code == 200


def fake_run(answer='', fail=None, tools=()):
    def run(backend, question, history, *, user, turn_id, mcp_url, model, timeout, on_tool, stop, scoda_url=''):
        for name, args in tools:
            on_tool(name, args)
        if fail:
            raise runner.RunError(fail)
        return runner.Result(answer=answer, seconds=12.3, cost_usd=0.5, usage={'input_tokens': 10})
    return run


def test_a_turn_runs_and_its_answer_renders(client, data_dir, users, api):
    doc = add_doc(api, 'alice', 'r', [PAGE_1])
    fig = add_figure(doc, 'Redlichia')
    sign_in(client)
    j = send(client).json()
    turn = worker.claim_next()
    assert turn.pk == j['turn']['id'] and turn.status == Turn.RUNNING
    assert worker.claim_next() is None
    worker.run_turn(turn, run=fake_run(
        answer=f'**Redlichia** [doc {doc.pk} p.1], [fig {fig.pk}]. <script>alert(1)</script>'
               f'[paper](http://web:8000/d/{doc.sha256}) [elsewhere](https://example.org/x)',
        tools=[('search', {'query': 'Redlichia'}), ('read_pages', {'doc_id': doc.pk, 'start': 1})]))
    st = client.get(f"/ask/turn/{turn.pk}").json()
    assert st['status'] == 'done' and st['seconds'] == 12.3
    assert [e['text'] for e in st['events']] == ['검색: Redlichia', f'쪽 읽기: doc {doc.pk} p.1']
    assert client.get(f"/ask/turn/{turn.pk}?after=1").json()['events'][0]['seq'] == 2
    html = st['html']
    assert '<script>' not in html and '<strong>Redlichia</strong>' in html
    assert f'href="/d/{doc.sha256}?embed=1&amp;tab=text&amp;at=1#pm-page-0" target="detail" title="doc {doc.pk} p.1 · {doc.title}">{render.short_cite(doc.authors, doc.year)}, p.1</a>' in html
    assert f'href="/d/{doc.sha256}?embed=1" target="detail"' in html          # the CLI's compose address, made local
    assert 'href="https://example.org/x" target="_blank"' in html
    assert f'data-fig="{fig.pk}"' in html and 'class="figstrip"' in html
    view = f'/d/{doc.sha256}?embed=1&amp;tab=figs&amp;fig={fig.pk}'
    assert f'class="cite fig" href="{view}"' in html and f'class="thumb" href="{view}"' in html
    # A link the model wrote to the bare crop opens the same view.
    crop = render.figure_url(fig)
    again = render.answer_html(f'[image](http://web:8000{crop})')
    assert f'href="{view}" target="detail"' in again
    page = client.get(f'/d/{doc.sha256}?embed=1&tab=figs&fig={fig.pk}').content.decode()
    assert page.count('<div class="card">') == 1 and 'Redlichia' in page and 'tab=figs">' in page


def test_a_failed_turn_shows_why_and_history_feeds_the_next(client, users):
    sign_in(client)
    j = send(client, question='first').json()
    worker.run_turn(worker.claim_next(), run=fake_run(answer='the first answer'))
    j2 = send(client, question='second', conversation=str(j['conversation'])).json()
    turn = worker.claim_next()
    assert worker.history_for(turn) == [('first', 'the first answer')]
    worker.run_turn(turn, run=fake_run(fail='codex가 답을 내지 못했습니다'))
    st = client.get(f"/ask/turn/{j2['turn']['id']}").json()
    assert st['status'] == 'failed' and '답을 내지 못했' in st['error']


def test_cancel_stops_a_running_turn(client, users):
    sign_in(client)
    j = send(client).json()
    turn = worker.claim_next()
    seen = {}

    def run(backend, question, history, *, stop, **kw):
        assert stop() is False
        client.post(f"/ask/turn/{turn.pk}/cancel")
        seen['stop'] = stop()
        raise runner.RunError('취소했습니다.')
    worker.run_turn(turn, run=run)
    assert seen['stop'] is True
    assert client.get(f"/ask/turn/{j['turn']['id']}").json()['status'] == 'cancelled'


def test_deleting_a_conversation_mid_turn(client, users):
    sign_in(client)
    j = send(client).json()
    turn = worker.claim_next()
    client.post(f"/ask/c/{j['conversation']}/delete")
    worker.run_turn(turn, run=fake_run(answer='late'))      # nothing to write to; must not raise
    assert not Conversation.objects.exists() and not Turn.objects.exists()


def test_orphans_fail_on_restart(client, users):
    sign_in(client)
    send(client)
    worker.claim_next()
    assert worker.fail_orphans('restart') == 1
    assert Turn.objects.get().status == Turn.FAILED


def test_the_mcp_budget_counts_a_running_turn(client, data_dir, users, api, settings):
    add_doc(api, 'alice', 'b', [PAGE_1])
    settings.ASSISTANT_TOOL_BUDGET = 2
    sign_in(client)
    send(client)
    turn = worker.claim_next()

    def call(user='alice', turn_id=turn.pk):
        body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                'params': {'name': 'search', 'arguments': {'query': 'Redlichia'}}}
        return client.post('/mcp', json.dumps(body), content_type='application/json',
                           headers={'X-PM-User': user, 'X-PM-Turn': str(turn_id)}).json()['result']
    assert call()['isError'] is False
    assert call()['isError'] is False
    third = call()
    assert third['isError'] is True and 'budget' in third['content'][0]['text']
    assert Turn.objects.get(pk=turn.pk).tool_calls == 3
    # Another user's turn id is not counted against (or for) them.
    assert call(user='bob')['isError'] is False
    assert rpc(client, 'tools/list').status_code == 200


def test_prompt_carries_the_last_turns():
    p = runner.prompt_for('new?', [(f'q{i}', 'a' * 7000) for i in range(6)])
    assert 'q1' not in p and 'q2' in p and 'q5' in p
    assert p.endswith('new?') and '[…answer clipped…]' in p
    assert runner.prompt_for('only', []) == 'only'


def fake_cli(tmp_path, name, script):
    path = tmp_path / name
    path.write_text('#!/usr/bin/env python3\n' + script)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def on_path(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return tmp_path


def test_runner_reads_claude_stream_json(on_path):
    fake_cli(on_path, 'claude', '''
import json, sys
prompt = sys.stdin.read()
assert '--tools' in sys.argv and 'X-PM-Turn' in open(sys.argv[sys.argv.index('--mcp-config') + 1]).read()
print(json.dumps({"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "mcp__papermeister__search", "input": {"query": "x"}}]}}))
print(json.dumps({"type": "result", "result": "answer to " + prompt[-3:], "total_cost_usd": 0.2, "usage": {"a": 1}}))
''')
    calls = []
    out = runner.run('claude', 'why', [], user='alice', turn_id=7, mcp_url='http://web:8000/mcp',
                     on_tool=lambda n, a: calls.append((n, a)))
    assert out.answer == 'answer to why' and out.cost_usd == 0.2
    assert calls == [('search', {'query': 'x'})]


def test_runner_reads_codex_json_and_its_answer_file(on_path):
    fake_cli(on_path, 'codex', '''
import json, sys
sys.stdin.read()
cfg = ' '.join(sys.argv)
assert 'default_tools_approval_mode="approve"' in cfg and '"X-PM-Turn" = "7"' in cfg
print(json.dumps({"type": "item.started", "item": {"type": "mcp_tool_call", "tool": "find_figures", "arguments": {"query": "y"}}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 5}}))
open(sys.argv[sys.argv.index('-o') + 1], 'w').write('codex answer')
''')
    calls = []
    out = runner.run('codex', 'q', [], user='alice', turn_id=7, mcp_url='http://web:8000/mcp',
                     on_tool=lambda n, a: calls.append(n))
    assert out.answer == 'codex answer' and out.usage == {'input_tokens': 5} and calls == ['find_figures']


def test_runner_stops_a_cli_that_hangs(on_path):
    fake_cli(on_path, 'codex', 'import sys, time\nsys.stdin.read()\ntime.sleep(30)\n')
    with pytest.raises(runner.RunError, match='Cancelled'):     # message ids; the page translates them
        runner.run('codex', 'q', [], user='alice', turn_id=1, mcp_url='http://x/mcp', stop=lambda: True)
    with pytest.raises(runner.RunError, match='time limit'):
        runner.run('codex', 'q', [], user='alice', turn_id=1, mcp_url='http://x/mcp', timeout=1)


def test_render_leaves_unknown_citations_and_links_in_code_alone(db):
    html = render.answer_html('[doc 999999 p.1] and `[doc 1]` and [fig 424242]')
    assert '[doc 999999 p.1]' in html and 'class="cite"' not in html and 'figstrip' not in html
    assert TurnEvent.objects.count() == 0


def test_a_bracket_of_several_sources_makes_a_chip_each(data_dir, users, api):
    a = add_doc(api, 'alice', 'one', [PAGE_1])
    b = add_doc(api, 'alice', 'two', [PAGE_1, PAGE_1])
    f1, f2 = add_figure(a, 'x'), add_figure(b, 'y', name='Fig. 2')
    html = render.answer_html(f'see [doc {a.pk} p.1; doc {b.pk} p.2] and [doc {a.pk}, doc 999999 p.3] '
                              f'and [fig {f1.pk}, fig {f2.pk}] and [fig {f1.pk}, {f2.pk}]')
    assert html.count('#pm-page-0" target="detail" title="doc ') == 1 and '#pm-page-1" target="detail" title="doc ' in html
    assert ', p.1</a> <a class="cite"' in html
    assert '[doc 999999 p.3]' in html                    # unknown: plain text beside the known chip
    assert html.count(f'title="fig {f2.pk}" data-fig="{f2.pk}">') == 2
    assert html.count('class="thumb"') == 2


def test_citations_read_as_author_year_and_prose_mentions_link(data_dir, users, api):
    from library.models import Document
    a = add_doc(api, 'alice', 'one', [PAGE_1] * 10)
    Document.objects.filter(pk=a.pk).update(authors='POCOCK, K. J.', year='1964')
    b = add_doc(api, 'alice', 'two', [PAGE_1])
    Document.objects.filter(pk=b.pk).update(authors='Dai, Tao; Zhang, Xingliang', year='2012')
    c = add_doc(api, 'alice', 'three', [PAGE_1])
    Document.objects.filter(pk=c.pk).update(authors='Myrow, Paul; Pope, M.; Goodge, J.', year='2002')
    assert render.short_cite('김, 덕성', '1987') == '김덕성 1987'
    html = render.answer_html(f'Pocock (1964) named it; Dai and Zhang, 2012 agreed, as did Myrow et al. (2002) '
                              f'[doc {a.pk} p.9; doc {b.pk} p.3; doc {c.pk}]. Pocock 1970 is another paper.')
    assert '>Pocock 1964, p.9</a>' in html and '>Dai &amp; Zhang 2012, p.3</a>' in html and '>Myrow et al. 2002</a>' in html
    assert f'class="ref" href="/d/{a.sha256}?embed=1&amp;tab=text&amp;at=9#pm-page-8"' in html
    assert '>Pocock (1964)</a>' in html and '>Dai and Zhang, 2012</a>' in html and '>Myrow et al. (2002)</a>' in html
    assert 'Pocock 1970 is' in html                       # not a paper the answer cites
    # A reference list entry already written out: the bracket becomes an arrow, not a second citation.
    entry = render.answer_html(f'- Pocock, K. J. 1964. Estaingia, a new trilobite genus. Palaeontology 7. [doc {a.pk}]')
    assert 'class="cite go"' in entry and '>↗</a>' in entry and 'Pocock 1964</a>' not in entry
