"""Run one chat turn with a model CLI over the library's MCP tools (stage 2).

Two backends, both a subprocess in an empty working directory, so no project file is
read into the conversation:

- `claude -p` (Claude Code, the lab account's login: CLAUDE_CODE_OAUTH_TOKEN), and
- `codex exec` (ChatGPT login: auth.json under CODEX_HOME).

Each reaches the tools at settings.ASSISTANT_MCP_URL as the asking user, with the
turn's id in `X-PM-Turn`: the MCP endpoint counts the turn's calls and refuses past
the budget, so a runaway model is stopped the same way under either CLI.

With `scoda_url` (settings.ASSISTANT_SCODA_URL) the CLI also gets SCODA's read-only MCP
server (trilobase's systematics: Jell & Adrain 2002 + Adrain 2011, the Treatises). Its
calls are not counted against the budget (another server); the turn's time limit still
stops a runaway. A SCODA tool reaches `on_tool` as `scoda.<tool>`.

`run()` streams what the CLI prints: `on_tool(name, arguments)` for each tool call as
it starts, and returns the answer. A timeout or `stop()` returning true kills the CLI.
The same flags as server/askpapers (the stage 1 runner), where they were tested.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from django.utils.translation import gettext_noop

SYSTEM = (Path(__file__).parent / 'system_prompt.md').read_text(encoding='utf-8')
WEB_NOTE = ('\nYou answer in a web chat that renders Markdown. Earlier turns of the conversation, if any, come '
            'before the question; use them for context, but search again rather than trust an earlier answer '
            'for a new fact. Use only the MCP tools you are given; do not run shell commands.\n')
TOOL_PREFIX = 'mcp__papermeister__'
SCODA_PREFIX = 'mcp__scoda__'
SCODA_NOTE = (Path(__file__).parent / 'scoda_prompt.md').read_text(encoding='utf-8')


def tool_name(name: str) -> str:
    """A Claude tool name as the page knows it: ours bare, SCODA's as `scoda.<tool>`."""
    if name.startswith(SCODA_PREFIX):
        return 'scoda.' + name.removeprefix(SCODA_PREFIX)
    return name.removeprefix(TOOL_PREFIX)

# Earlier turns given back to the model: the last few, each answer clipped.
HISTORY_TURNS = 4
HISTORY_ANSWER_CHARS = 6000


class RunError(Exception):
    """The CLI gave no answer. The message's first line is an English message id (translated
    when the page shows it, chat.error_text); any further lines are detail, shown as is."""


@dataclass
class Result:
    answer: str
    seconds: float
    cost_usd: float | None = None
    usage: dict = field(default_factory=dict)


def prompt_for(question: str, history: list[tuple[str, str]]) -> str:
    """The question, after the conversation so far (oldest first, answers clipped)."""
    parts = []
    if history:
        parts.append('# Earlier in this conversation\n')
        for q, a in history[-HISTORY_TURNS:]:
            if len(a) > HISTORY_ANSWER_CHARS:
                a = a[:HISTORY_ANSWER_CHARS] + '\n[…answer clipped…]'
            parts.append(f'## Question\n\n{q}\n\n## Your answer\n\n{a}\n')
        parts.append('# New question\n')
    parts.append(question)
    return '\n'.join(parts)


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault('DISABLE_AUTOUPDATER', '1')
    env.setdefault('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', '1')
    return env


def _watch(proc: subprocess.Popen, timeout: float, stop: Callable[[], bool], why: list) -> threading.Thread:
    """Kill the CLI on timeout or when the turn is cancelled; `why` gets the reason."""
    def loop():
        t0 = time.monotonic()
        while proc.poll() is None:
            if time.monotonic() - t0 > timeout:
                why.append('timeout')
            elif stop():
                why.append('cancelled')
            if why:
                proc.kill()
                return
            time.sleep(1.0)
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


def _killed(why: list, timeout: float) -> RunError | None:
    if 'timeout' in why:
        return RunError(gettext_noop('Stopped: it did not finish within the time limit.') + f'\n{int(timeout)} s')
    if 'cancelled' in why:
        return RunError(gettext_noop('Cancelled.'))
    return None


def run(backend: str, question: str, history: list[tuple[str, str]], *, user: str, turn_id: int,
        mcp_url: str, model: str = '', timeout: float = 900.0,
        on_tool: Callable[[str, dict], None] = lambda n, a: None,
        stop: Callable[[], bool] = lambda: False, system: str = '', scoda_url: str = '') -> Result:
    """`system`: the instructions (default: the question-answering assistant's)."""
    prompt = prompt_for(question, history)
    headers = {'X-PM-User': user, 'X-PM-Turn': str(turn_id)}
    system = system or SYSTEM + WEB_NOTE
    if scoda_url:
        system += '\n' + SCODA_NOTE
    started = time.monotonic()
    if backend == 'claude':
        out = _claude(prompt, mcp_url, headers, model, timeout, on_tool, stop, system, scoda_url)
    elif backend == 'codex':
        out = _codex(prompt, mcp_url, headers, model, timeout, on_tool, stop, system, scoda_url)
    else:
        raise RunError(gettext_noop('That model is not available.') + f'\n{backend}')
    out.seconds = time.monotonic() - started
    return out


def _claude(prompt, mcp_url, headers, model, timeout, on_tool, stop, system, scoda_url='') -> Result:
    exe = shutil.which('claude')
    if not exe:
        raise RunError(gettext_noop('Claude Code is not installed on this server.'))
    with tempfile.TemporaryDirectory(prefix='pm-turn-') as tmp:
        cfg = Path(tmp) / 'mcp.json'
        servers = {'papermeister': {'type': 'http', 'url': mcp_url, 'headers': headers}}
        allowed = 'mcp__papermeister'
        if scoda_url:
            servers['scoda'] = {'type': 'http', 'url': scoda_url}
            allowed += ',mcp__scoda'
        cfg.write_text(json.dumps({'mcpServers': servers}))
        cmd = [exe, '-p', '--mcp-config', str(cfg), '--strict-mcp-config',
               '--tools', '', '--allowedTools', allowed,
               '--append-system-prompt', system,
               '--output-format', 'stream-json', '--verbose', '--no-session-persistence']
        if model:
            cmd += ['--model', model]
        proc = subprocess.Popen(cmd, cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=_env())
        proc.stdin.write(prompt)      # stdin, not argv: a long history would pass ARG_MAX
        proc.stdin.close()
        why: list = []
        _watch(proc, timeout, stop, why)
        result: dict = {}
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('type') == 'assistant':
                for b in ev.get('message', {}).get('content', []):
                    if b.get('type') == 'tool_use':
                        on_tool(tool_name(b.get('name', '')), b.get('input') or {})
            elif ev.get('type') == 'result':
                result = ev
        err = proc.stderr.read()
        proc.wait()
    killed = _killed(why, timeout)
    if killed:
        raise killed
    if not result or (result.get('is_error') and not result.get('result')):
        raise RunError(gettext_noop('Claude gave no answer.') + f'\nexit {proc.returncode}: {(err or "")[-600:]}'.rstrip())
    if result.get('is_error'):
        raise RunError(gettext_noop('Claude gave no answer.') + f"\n{result.get('result', '')[:600]}")
    return Result(answer=result.get('result', ''), seconds=0.0, cost_usd=result.get('total_cost_usd'),
                  usage=result.get('usage') or {})


def _toml(v: str) -> str:
    return json.dumps(v)          # a JSON string is a valid TOML basic string


def _codex(prompt, mcp_url, headers, model, timeout, on_tool, stop, system, scoda_url='') -> Result:
    exe = shutil.which('codex')
    if not exe:
        raise RunError(gettext_noop('Codex is not installed on this server.'))
    hdrs = ', '.join(f'{_toml(k)} = {_toml(v)}' for k, v in headers.items())
    with tempfile.TemporaryDirectory(prefix='pm-turn-') as tmp:
        last = Path(tmp) / 'answer.md'
        cmd = [exe, 'exec', '--json', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config',
               '--sandbox', 'read-only', '-C', tmp, '-o', str(last),
               '-c', 'approval_policy="never"',
               '-c', f'mcp_servers.papermeister.url={_toml(mcp_url)}',
               '-c', f'mcp_servers.papermeister.http_headers={{ {hdrs} }}',
               # Tools on our own server (read-only, or the wiki's own checked writes): run them
               # without asking (approval_policy=never alone makes exec decline every MCP call).
               '-c', 'mcp_servers.papermeister.default_tools_approval_mode="approve"']
        if scoda_url:     # SCODA's server is read-only
            cmd += ['-c', f'mcp_servers.scoda.url={_toml(scoda_url)}',
                    '-c', 'mcp_servers.scoda.default_tools_approval_mode="approve"']
        if model:
            cmd += ['-m', model]
        proc = subprocess.Popen(cmd + ['-'], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=_env())
        # Codex has no flag for extra system text: the instructions lead the prompt.
        proc.stdin.write(system + '\n' + prompt)
        proc.stdin.close()
        why: list = []
        _watch(proc, timeout, stop, why)
        usage: dict = {}
        errors: list[str] = []
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            item = ev.get('item') or {}
            if ev.get('type') == 'item.started' and item.get('type') == 'mcp_tool_call':
                tool = item.get('tool', '')
                on_tool(f'scoda.{tool}' if item.get('server') == 'scoda' else tool, item.get('arguments') or {})
            elif ev.get('type') == 'turn.completed':
                usage = ev.get('usage') or usage
            elif ev.get('type') in ('error', 'turn.failed'):
                errors.append(str(ev.get('message') or ev.get('error') or ev)[:300])
        err = proc.stderr.read()
        proc.wait()
        answer = last.read_text(encoding='utf-8') if last.exists() else ''
    killed = _killed(why, timeout)
    if killed:
        raise killed
    if not answer.strip():
        detail = '; '.join(errors) or (err or '')[-600:]
        raise RunError(gettext_noop('Codex gave no answer.') + f'\nexit {proc.returncode}: {detail}'.rstrip())
    return Result(answer=answer, seconds=0.0, usage=usage)
