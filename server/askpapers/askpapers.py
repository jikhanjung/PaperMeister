#!/usr/bin/env python3
"""Ask the paper library a question — the assistant's runner (devlog 20261209_P01, stage 1).

The tools live on the server (POST <server>/mcp, MCP over HTTP); this script puts a model
on them, two ways:

  --backend claude   `claude -p` with the server as its only MCP server and no built-in
                     tools (Claude Code's own harness; a Claude subscription's usage)
  --backend api      the Messages API in a tool loop here (ANTHROPIC_API_KEY; billed per token)
  --backend codex    `codex exec` (OpenAI Codex CLI) with the server as an MCP server, read-only
                     sandbox in an empty folder (a ChatGPT login's usage, or an OpenAI key)
  --backend qwen     ocrserver's local LLM (OpenAI-compatible /llm, free). 128K a request:
                     long tool results are cut, the oldest folded away if needed; figure images if the server takes them

    askpapers.py "Redlichia 도판을 모아 보여줘"
    askpapers.py --backend api --model claude-opus-5-5 "…"
    askpapers.py --eval questions.json --out runs/2026-12-09 [--only F01,R02]

Standard library only, so it runs on any machine that reaches the server.
For interactive use, add the server to Claude Code instead:
    claude mcp add --transport http papermeister <server>/mcp --header "X-PM-User: <ID>"
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SERVER = os.environ.get('PAPERMEISTER_URL', 'http://172.16.116.98/PaperMeister')
# One prompt for this runner and the web chat: the server app keeps it.
SYSTEM = (HERE.parent / 'backend' / 'assistant' / 'system_prompt.md').read_text(encoding='utf-8')
API_URL = 'https://api.anthropic.com/v1/messages'
DEFAULT_MODEL = {'claude': 'opus', 'api': 'claude-opus-5-5', 'qwen': 'qwen', 'codex': ''}   # '' = Codex's own default
QWEN_URL = os.environ.get('QWEN_URL', 'http://172.16.112.150:8080/llm/v1/chat/completions')
#: Per-request context of the /llm slot; corrected from the server's own error when it differs
#: (llama.cpp divides LLM_CTX among LLM_PARALLEL slots). Env QWEN_CONTEXT to start elsewhere.
QWEN_CONTEXT = int(os.environ.get('QWEN_CONTEXT', '131072'))     # 2 slots × 128K since 12-09
#: What the conversation may grow to before old results fold, well under the slot: at 115K+ every
#: turn re-reads a long prompt (F04 took 10 min) and a waiting request can hit ocrserver's 504.
QWEN_WORKING = int(os.environ.get('QWEN_WORKING', '60000'))
QWEN_ANSWER_TOKENS = 6000
QWEN_RESULT_CHARS = 20000       # one tool result as the model sees it
QWEN_TOOL_BUDGET = 40           # tool calls; past it the model must answer with what it has
QWEN_NOTE = '''
Do not repeat a search or a read you have already made. Read a paper's relevant pages once, in one
read_pages call where you can. If earlier tool results are folded away to make room, rely on what you
noted from them. Write in the language of the question only: no Chinese characters in a Korean answer.'''
#: Qwen's recommended sampling for non-thinking mode (the server's defaults are for thinking).
QWEN_SAMPLING = {'temperature': 0.7, 'top_p': 0.8, 'top_k': 20, 'min_p': 0, 'presence_penalty': 1.5}
MAX_TURNS = 40


# ── the server's tools (an MCP client in a few lines) ───────────────────────

class Library:
    def __init__(self, server: str, user: str):
        if not server.startswith(('http://', 'https://')):
            raise SystemExit(f'--server must be an http(s) URL, not {server!r}')
        self.url, self.user, self.ids = server.rstrip('/') + '/mcp', user, 0
        self._rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                 'clientInfo': {'name': 'askpapers', 'version': '1'}})
        self.tools = self._rpc('tools/list')['tools']

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self.ids += 1
        body = json.dumps({'jsonrpc': '2.0', 'id': self.ids, 'method': method, 'params': params or {}}).encode()
        # http(s) only: checked in __init__
        req = urllib.request.Request(self.url, body,  # noqa: S310
                                     {'Content-Type': 'application/json', 'X-PM-User': self.user})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:  # noqa: S310
                msg = json.load(r)
        except urllib.error.HTTPError as exc:
            raise SystemExit(f'{self.url}: {exc.code} {exc.read()[:300]!r}') from None
        if 'error' in msg:
            raise RuntimeError(msg['error'].get('message'))
        return msg['result']

    def call(self, name: str, arguments: dict) -> dict:
        return self._rpc('tools/call', {'name': name, 'arguments': arguments})


# ── backend: the Messages API ───────────────────────────────────────────────

def _api_post(body: dict, key: str) -> dict:
    req = urllib.request.Request(API_URL, json.dumps(body).encode(), {
        'Content-Type': 'application/json', 'x-api-key': key, 'anthropic-version': '2023-06-01'})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:  # noqa: S310 — API_URL, a constant https URL
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 529) and attempt < 4:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit(f'API {exc.code}: {exc.read()[:500]!r}') from None
    raise SystemExit('API: no answer')


def _tool_result(block_id: str, result: dict) -> dict:
    content = []
    for c in result.get('content', []):
        if c['type'] == 'text':
            content.append({'type': 'text', 'text': c['text']})
        elif c['type'] == 'image':
            content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': c['mimeType'],
                                                         'data': c['data']}})
    return {'type': 'tool_result', 'tool_use_id': block_id, 'content': content,
            'is_error': bool(result.get('isError'))}


def ask_api(question: str, lib: Library, model: str, log) -> dict:
    key = os.environ.get('ANTHROPIC_API_KEY')
    if not key:
        raise SystemExit('ANTHROPIC_API_KEY is not set')
    tools = [{'name': t['name'], 'description': t['description'], 'input_schema': t['inputSchema']}
             for t in lib.tools]
    tools[-1]['cache_control'] = {'type': 'ephemeral'}
    system = [{'type': 'text', 'text': SYSTEM, 'cache_control': {'type': 'ephemeral'}}]
    messages: list = [{'role': 'user', 'content': question}]
    usage: dict = {}
    calls = 0
    for _ in range(MAX_TURNS):
        resp = _api_post({'model': model, 'max_tokens': 16000, 'system': system, 'tools': tools,
                          'messages': messages}, key)
        for k, v in (resp.get('usage') or {}).items():
            if isinstance(v, int):
                usage[k] = usage.get(k, 0) + v
        messages.append({'role': 'assistant', 'content': resp['content']})
        log({'type': 'assistant', 'content': resp['content']})
        uses = [b for b in resp['content'] if b['type'] == 'tool_use']
        if resp.get('stop_reason') != 'tool_use' or not uses:
            text = '\n'.join(b['text'] for b in resp['content'] if b['type'] == 'text')
            return {'answer': text, 'tool_calls': calls, 'usage': usage}
        results = []
        for b in uses:
            calls += 1
            try:
                out = lib.call(b['name'], b['input'])
            except RuntimeError as exc:
                out = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}
            log({'type': 'tool', 'name': b['name'], 'input': b['input'],
                 'result': [c.get('text', '<image>')[:2000] for c in out.get('content', [])]})
            results.append(_tool_result(b['id'], out))
        messages.append({'role': 'user', 'content': results})
    return {'answer': '(stopped: too many turns)', 'tool_calls': calls, 'usage': usage}


# ── backend: ocrserver Qwen (OpenAI-compatible) ─────────────────────────────

class ImagesRefused(Exception):
    """The /llm server has no vision part loaded (no mmproj): it refuses image content."""


class ContextExceeded(Exception):
    def __init__(self, n_ctx: int):
        super().__init__(n_ctx)
        self.n_ctx = n_ctx


def _post_json(url: str, body: dict, timeout: int = 600) -> dict:
    if not url.startswith(('http://', 'https://')):
        raise SystemExit(f'not an http(s) URL: {url!r}')
    req = urllib.request.Request(url, json.dumps(body).encode(),  # noqa: S310 — checked above
                                 {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return json.load(r)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if exc.code == 400:
            try:
                err = json.loads(raw)['error']
            except (ValueError, KeyError, TypeError):
                err = {}
            if err.get('type') == 'exceed_context_size_error' and err.get('n_ctx'):
                raise ContextExceeded(int(err['n_ctx'])) from None
            if 'image' in str(err.get('message', raw[:500])).lower():
                raise ImagesRefused() from None
        raise SystemExit(f'{url}: {exc.code} {raw[:500]!r}') from None


def _compact(result: dict) -> str:
    """A tool result for a small-context model: text only, document URLs dropped, cut at QWEN_RESULT_CHARS."""
    text = ' '.join(c['text'] for c in result.get('content', []) if c['type'] == 'text')
    try:
        data = json.loads(text)

        def strip(o):
            if isinstance(o, dict):
                return {k: strip(v) for k, v in o.items() if k != 'url'}
            if isinstance(o, list):
                return [strip(v) for v in o]
            return o
        text = json.dumps(strip(data), ensure_ascii=False)
    except ValueError:
        pass
    if len(text) > QWEN_RESULT_CHARS:
        text = text[:QWEN_RESULT_CHARS] + ' …[cut: ask for fewer results or fewer pages]'
    return text


QWEN_IMAGES_KEPT = 4            # figure images kept in the conversation; older ones become a note
IMAGE_TOKENS = 2000             # one figure image (1568 px at most): ocrserver measured ~1,900 at 1600×1200


def _size(m: dict) -> int:
    """A message's rough size in tokens (≈ 3 chars a token)."""
    c = m.get('content') or ''
    if isinstance(c, list):
        return sum(IMAGE_TOKENS if p.get('type') == 'image_url' else len(p.get('text', '')) // 3 for p in c)
    return len(c) // 3


def _drop_images(messages: list, keep: int) -> None:
    """Turn all but the last `keep` figure images into a one-line note."""
    shown = [m for m in messages if isinstance(m.get('content'), list)]
    for m in shown[:max(0, len(shown) - keep)]:
        m['content'] = ' '.join(p.get('text', '') for p in m['content'] if p.get('type') == 'text') + \
            ' [image removed to make room]'


def _fold(messages: list, prompt_tokens: int, context: int) -> None:
    """Fold the oldest tool results until the next prompt should fit (≈ 3 chars a token)."""
    budget = min(context, QWEN_WORKING) - QWEN_ANSWER_TOKENS - 1000
    over = prompt_tokens - budget
    for m in messages:
        if over <= 0:
            break
        if m['role'] == 'tool' and not m['content'].startswith('[folded'):
            over -= _size(m)
            m['content'] = '[folded: an earlier result, removed to make room]'


def ask_qwen(question: str, lib: Library, model: str, thinking: bool, log) -> dict:
    tools = [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'],
                                               'parameters': t['inputSchema']}}
             for t in lib.tools]
    messages: list = [{'role': 'system', 'content': SYSTEM + QWEN_NOTE}, {'role': 'user', 'content': question}]
    usage: dict = {}
    calls, last_prompt, context, nudges = 0, 0, QWEN_CONTEXT, 0
    images = os.environ.get('QWEN_IMAGES', '1') != '0'     # try; off for good once the server refuses
    seen: set = set()
    for _ in range(MAX_TURNS):
        if calls >= QWEN_TOOL_BUDGET:
            # Folding makes it forget what it read, and it reads it again, round and round:
            # a budget, then an answer with no tools on offer.
            messages.append({'role': 'user', 'content': 'You have used your tool budget. Answer now from '
                                                       'what you found, citing it; say what you could not check.'})
            _fold(messages, last_prompt + 1000, context)
            resp = _post_json(QWEN_URL, {'model': model, 'messages': messages, 'max_tokens': QWEN_ANSWER_TOKENS,
                                         **QWEN_SAMPLING, 'chat_template_kwargs': {'enable_thinking': thinking}})
            text = resp['choices'][0]['message'].get('content') or ''
            log({'type': 'assistant', 'content': text, 'budget': True})
            return {'answer': text, 'tool_calls': calls, 'usage': usage}
        while True:
            _drop_images(messages, QWEN_IMAGES_KEPT if images else 0)
            _fold(messages, last_prompt + sum(_size(m) for m in messages[-3:]), context)
            try:
                # It answered from memory, with invented [doc N] citations, when left to choose.
                # 'required' is not enforced by llama.cpp, but it tips the odds; see the nudge below.
                resp = _post_json(QWEN_URL, {'model': model, 'messages': messages, 'tools': tools,
                                             'tool_choice': 'required' if calls == 0 else 'auto',
                                             'max_tokens': QWEN_ANSWER_TOKENS, **QWEN_SAMPLING,
                                             'chat_template_kwargs': {'enable_thinking': thinking}})
                break
            except ImagesRefused:
                if not images:
                    raise SystemExit('the LLM server refused the request') from None
                images = False                                   # no vision part: text from here on
                log({'type': 'images', 'enabled': False})
            except ContextExceeded as exc:
                if exc.n_ctx >= context and last_prompt > context:
                    raise SystemExit('the conversation no longer fits, even folded') from None
                context, last_prompt = exc.n_ctx, max(last_prompt, exc.n_ctx)   # fold harder, retry
                log({'type': 'context', 'n_ctx': context})
        u = resp.get('usage') or {}
        last_prompt = u.get('prompt_tokens', last_prompt)
        for k in ('prompt_tokens', 'completion_tokens'):
            usage[k] = usage.get(k, 0) + u.get(k, 0)
        msg = resp['choices'][0]['message']
        tool_calls = msg.get('tool_calls') or []
        messages.append({'role': 'assistant', 'content': msg.get('content') or '',
                         **({'tool_calls': tool_calls} if tool_calls else {})})
        log({'type': 'assistant', 'content': msg.get('content'), 'tool_calls': tool_calls,
             'prompt_tokens': u.get('prompt_tokens')})
        if not tool_calls and calls == 0 and nudges < 2:
            # Answered without looking (tool_choice=required is not enforced by llama.cpp):
            # drop the answer and send it to the library.
            nudges += 1
            messages[-1:] = [{'role': 'user', 'content': 'Do not answer from memory. Search the library with '
                                                       'the tools first, then answer only from what you find.'}]
            continue
        if not tool_calls:
            return {'answer': msg.get('content') or '', 'tool_calls': calls, 'usage': usage}
        pending_images: list = []
        for tc in tool_calls:
            calls += 1
            name = tc['function']['name']
            try:
                arguments = json.loads(tc['function'].get('arguments') or '{}')
            except ValueError:
                arguments = None
            if name == 'get_figure' and isinstance(arguments, dict) and not images:
                arguments['include_image'] = False
            key = json.dumps([name, arguments], sort_keys=True, ensure_ascii=False)
            if arguments is None:
                out = {'content': [{'type': 'text', 'text': 'arguments were not valid JSON'}], 'isError': True}
            elif key in seen:
                out = {'content': [{'type': 'text', 'text': 'You already made exactly this call. Do not repeat '
                                    'it: use what you noted from it, try something different, or answer.'}],
                       'isError': True}
            else:
                try:
                    out = lib.call(name, arguments)
                except RuntimeError as exc:
                    out = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}
            seen.add(key)
            text = _compact(out)
            log({'type': 'tool', 'name': name, 'input': arguments, 'result': [text]})
            messages.append({'role': 'tool', 'tool_call_id': tc.get('id', ''), 'content': text})
            picture = next((c for c in out.get('content', []) if c.get('type') == 'image'), None)
            if picture and images:
                # A tool message carries text only; the picture goes in a user turn after it.
                pending_images.append({'role': 'user', 'content': [
                    {'type': 'text', 'text': f"The image of figure {arguments.get('figure_id')}:"},
                    {'type': 'image_url', 'image_url': {'url': f"data:{picture['mimeType']};base64,{picture['data']}"}}]})
        messages.extend(pending_images)
        pending_images.clear()
    return {'answer': '(stopped: too many turns)', 'tool_calls': calls, 'usage': usage}


# ── backend: claude -p ──────────────────────────────────────────────────────

def ask_claude(question: str, server: str, user: str, model: str, log) -> dict:
    exe = shutil.which('claude')
    if not exe:
        raise SystemExit('claude (Claude Code) is not on PATH')
    with tempfile.TemporaryDirectory(prefix='askpapers-') as tmp:
        cfg = Path(tmp) / 'mcp.json'
        cfg.write_text(json.dumps({'mcpServers': {'papermeister': {
            'type': 'http', 'url': server.rstrip('/') + '/mcp', 'headers': {'X-PM-User': user}}}}))
        cmd = [exe, '-p', question, '--model', model,
               '--mcp-config', str(cfg), '--strict-mcp-config',
               '--tools', '', '--allowedTools', 'mcp__papermeister',
               '--append-system-prompt', SYSTEM,
               '--output-format', 'stream-json', '--verbose', '--no-session-persistence']
        # An empty working directory: no project CLAUDE.md is read into the conversation.
        proc = subprocess.Popen(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        result: dict = {}
        calls = 0
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            log(ev)
            if ev.get('type') == 'assistant':
                calls += sum(1 for b in ev['message'].get('content', []) if b.get('type') == 'tool_use')
            if ev.get('type') == 'result':
                result = ev
        err = proc.stderr.read()
        proc.wait()
    if not result:
        raise SystemExit(f'claude -p gave no result (exit {proc.returncode}): {err[-800:]}')
    return {'answer': result.get('result', ''), 'tool_calls': calls, 'usage': result.get('usage', {}),
            'cost_usd': result.get('total_cost_usd'), 'turns': result.get('num_turns')}


# ── backend: codex exec ─────────────────────────────────────────────────────

def _toml_str(v: str) -> str:
    return json.dumps(v)          # a JSON string is a valid TOML basic string


def ask_codex(question: str, server: str, user: str, model: str, log) -> dict:
    exe = shutil.which('codex')
    if not exe:
        raise SystemExit('codex (OpenAI Codex CLI) is not on PATH')
    with tempfile.TemporaryDirectory(prefix='askpapers-') as tmp:
        last = Path(tmp) / 'answer.md'
        cmd = [exe, 'exec', '--json', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config',
               '--sandbox', 'read-only', '-C', tmp, '-o', str(last),
               '-c', 'approval_policy="never"',
               '-c', f"mcp_servers.papermeister.url={_toml_str(server.rstrip('/') + '/mcp')}",
               '-c', f'mcp_servers.papermeister.http_headers={{ "X-PM-User" = {_toml_str(user)} }}',
               # Read-only tools on our own server: run them without asking (approval_policy=never
               # alone makes exec decline every MCP call).
               '-c', 'mcp_servers.papermeister.default_tools_approval_mode="approve"']
        if model:
            cmd += ['-m', model]
        # Codex has no flag for extra system text: the instructions lead the prompt.
        prompt = (SYSTEM + '\nUse only the papermeister tools; do not run shell commands.\n\n'
                  '# Question\n\n' + question)
        proc = subprocess.Popen(cmd + ['-'], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        proc.stdin.write(prompt)
        proc.stdin.close()
        calls, usage = 0, {}
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            log(ev)
            item = ev.get('item') or {}
            if ev.get('type') == 'item.completed' and item.get('type') == 'mcp_tool_call':
                calls += 1
            if ev.get('type') == 'turn.completed':
                usage = ev.get('usage') or usage
        err = proc.stderr.read()
        proc.wait()
        answer = last.read_text(encoding='utf-8') if last.exists() else ''
    if proc.returncode != 0 and not answer:
        raise SystemExit(f'codex exec failed (exit {proc.returncode}): {err[-800:]}')
    return {'answer': answer, 'tool_calls': calls, 'usage': usage}


# ── running ─────────────────────────────────────────────────────────────────

def run_one(question: str, args, lib: Library | None, transcript: Path | None) -> dict:
    sink = open(transcript, 'w', encoding='utf-8') if transcript else None   # noqa: SIM115

    def log(ev):
        if sink:
            sink.write(json.dumps(ev, ensure_ascii=False) + '\n')
            sink.flush()
        if args.verbose and ev.get('type') == 'tool':
            print(f"  · {ev['name']} {json.dumps(ev['input'], ensure_ascii=False)}", file=sys.stderr)
        item = ev.get('item') or {}
        if args.verbose and ev.get('type') == 'item.started' and item.get('type') == 'mcp_tool_call':
            print(f"  · {item.get('tool')} {json.dumps(item.get('arguments'), ensure_ascii=False)}", file=sys.stderr)
        if args.verbose and ev.get('type') == 'assistant' and 'message' in ev:
            for b in ev['message'].get('content', []):
                if b.get('type') == 'tool_use':
                    print(f"  · {b['name'].split('__')[-1]} {json.dumps(b['input'], ensure_ascii=False)}",
                          file=sys.stderr)

    started = time.monotonic()
    try:
        if args.backend == 'api':
            out = ask_api(question, lib, args.model, log)
        elif args.backend == 'codex':
            out = ask_codex(question, args.server, args.user, args.model, log)
        elif args.backend == 'qwen':
            out = ask_qwen(question, lib, args.model, args.thinking, log)
        else:
            out = ask_claude(question, args.server, args.user, args.model, log)
    finally:
        if sink:
            sink.close()
    out['seconds'] = round(time.monotonic() - started)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('question', nargs='?')
    ap.add_argument('--backend', choices=('claude', 'api', 'qwen', 'codex'), default='claude')
    ap.add_argument('--thinking', action='store_true', help='qwen: let the model think first (slower)')
    ap.add_argument('--model', help="default: opus (claude) / claude-opus-5-5 (api) / Codex's own (codex)")
    ap.add_argument('--server', default=DEFAULT_SERVER, help='PaperMeister server (env PAPERMEISTER_URL)')
    ap.add_argument('--user', default=os.environ.get('PAPERMEISTER_USER', ''),
                    help='your PaperMeister ID (env PAPERMEISTER_USER)')
    ap.add_argument('--eval', type=Path, help='a questions JSON file: run them all')
    ap.add_argument('--only', help='question ids, comma-separated')
    ap.add_argument('--out', type=Path, help='where answers and transcripts go (with --eval)')
    ap.add_argument('-v', '--verbose', action='store_true', help='show tool calls as they happen')
    args = ap.parse_args()
    if not args.user:
        ap.error('--user (or PAPERMEISTER_USER) is required')
    args.model = args.model or DEFAULT_MODEL[args.backend]
    lib = Library(args.server, args.user) if args.backend in ('api', 'qwen') else None

    if not args.eval:
        if not args.question:
            ap.error('a question, or --eval')
        out = run_one(args.question, args, lib, None)
        print(out['answer'])
        print(f"\n— {out['tool_calls']} tool calls, {out['seconds']} s"
              + (f", ${out['cost_usd']:.2f}" if out.get('cost_usd') else ''), file=sys.stderr)
        return

    questions = json.loads(args.eval.read_text(encoding='utf-8'))['questions']
    if args.only:
        keep = set(args.only.split(','))
        questions = [q for q in questions if q['id'] in keep]
    out_dir = args.out or Path('runs') / time.strftime('%Y%m%d-%H%M%S')
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = out_dir / 'summary.tsv'
    if not summary.exists():
        summary.write_text('id\tbackend\tmodel\tseconds\ttool_calls\tcost_usd\tchars\n', encoding='utf-8')
    for q in questions:
        print(f"[{q['id']}] {q['question']}", file=sys.stderr)
        out = run_one(q['question'], args, lib, out_dir / f"{q['id']}.jsonl")
        (out_dir / f"{q['id']}.md").write_text(
            f"# {q['id']} — {q['question']}\n\n"
            f"backend {args.backend} · model {args.model} · {out['seconds']} s · "
            f"{out['tool_calls']} tool calls"
            + (f" · ${out['cost_usd']:.2f}" if out.get('cost_usd') else '') + '\n\n'
            f"**보고 싶은 것:** {q.get('expect', '')}\n\n---\n\n{out['answer']}\n", encoding='utf-8')
        with summary.open('a', encoding='utf-8') as f:
            f.write(f"{q['id']}\t{args.backend}\t{args.model}\t{out['seconds']}\t{out['tool_calls']}\t"
                    f"{out.get('cost_usd') or ''}\t{len(out['answer'])}\n")
        print(f"   {out['seconds']} s, {out['tool_calls']} tool calls", file=sys.stderr)


if __name__ == '__main__':
    main()
