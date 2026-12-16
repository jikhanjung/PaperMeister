"""Running the web chat's turns (stage 2): claim a queued turn, run it with its model
CLI (runner.py), record its tool calls as they happen and its answer at the end.

`manage.py assistant_worker` loops over `run_pending`; the tests call `run_turn`
directly with a fake runner.
"""
from __future__ import annotations

import json
import logging
import threading

from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.utils.translation import gettext_noop

from . import runner
from .models import Conversation, Turn, TurnEvent

log = logging.getLogger('pmserver.assistant')


def claim_next() -> Turn | None:
    """The oldest queued turn, now running — or None. Safe against a second claimer."""
    for turn in Turn.objects.filter(status=Turn.QUEUED).order_by('created_at', 'id')[:5]:
        if Turn.objects.filter(pk=turn.pk, status=Turn.QUEUED).update(status=Turn.RUNNING, started_at=timezone.now()):
            turn.refresh_from_db()
            return turn
    return None


def history_for(turn: Turn) -> list[tuple[str, str]]:
    earlier = (Turn.objects.filter(conversation=turn.conversation, status=Turn.DONE, created_at__lt=turn.created_at)
               .order_by('created_at', 'id').values_list('question', 'answer'))
    return list(earlier)


def run_turn(turn: Turn, run=runner.run) -> None:
    """Run one claimed turn to its end; never raises."""
    seq = [0]

    def on_tool(name: str, args: dict) -> None:
        seq[0] += 1
        TurnEvent.objects.create(turn=turn, seq=seq[0], kind=TurnEvent.TOOL, name=name[:64],
                                 detail=json.dumps(args, ensure_ascii=False)[:2000])

    def stop() -> bool:     # cancelled, or its conversation deleted
        return not Turn.objects.filter(pk=turn.pk, status=Turn.RUNNING).exists()

    model = {'claude': settings.ASSISTANT_CLAUDE_MODEL, 'codex': settings.ASSISTANT_CODEX_MODEL}.get(turn.backend, '')
    # Not turn.conversation: it may be gone already (deleted mid-turn).
    wiki = Conversation.objects.filter(pk=turn.conversation_id, kind=Conversation.WIKI).exists()
    fields: dict = {'finished_at': timezone.now()}
    try:
        out = run(turn.backend, turn.question, history_for(turn), user=turn.conversation.user.username,
                  turn_id=turn.pk, mcp_url=settings.ASSISTANT_MCP_URL, model=model,
                  timeout=settings.ASSISTANT_WIKI_TIMEOUT if wiki else settings.ASSISTANT_TIMEOUT,
                  on_tool=on_tool, stop=stop, scoda_url=settings.SCODA_URL,
                  **({'system': wiki_system()} if wiki else {}))
        fields.update(status=Turn.DONE, answer=out.answer, seconds=round(out.seconds, 1),
                      cost_usd=out.cost_usd, usage=out.usage or {})
    except runner.RunError as exc:
        fields.update(status=Turn.FAILED, error=str(exc))
    except Exception as exc:  # noqa: BLE001 — a turn's failure is the person's to see, not the worker's end
        log.exception('turn %s', turn.pk)
        fields.update(status=Turn.FAILED, error=gettext_noop('Internal error.') + f'\n{exc}')
    fields['finished_at'] = timezone.now()
    if fields['status'] != Turn.DONE and 'seconds' not in fields and turn.started_at:
        fields['seconds'] = round((fields['finished_at'] - turn.started_at).total_seconds(), 1)
    if wiki:          # what it changed is kept whatever the end: the log says so
        try:
            from wiki import edit
            turn.refresh_from_db(fields=['wiki_commits'])
            user = Conversation.objects.filter(pk=turn.conversation_id).values_list('user__username', flat=True).first()
            edit.finish_turn(turn, user or '?', turn.question)
        except Exception:  # noqa: BLE001
            log.exception('wiki log for turn %s', turn.pk)
    # A cancelled turn stays cancelled, whatever the CLI managed.
    Turn.objects.filter(pk=turn.pk).exclude(status=Turn.CANCELLED).update(**fields)
    Turn.objects.filter(pk=turn.pk, status=Turn.CANCELLED).update(finished_at=fields['finished_at'])
    Conversation.objects.filter(pk=turn.conversation_id).update(updated_at=timezone.now())
    log.info('turn %s %s %s %s calls', turn.pk, turn.backend, fields['status'],
             Turn.objects.filter(pk=turn.pk).values_list('tool_calls', flat=True).first())


def wiki_system() -> str:
    """The wiki chat's instructions: how to work, then the wiki's own schema as it stands."""
    from pathlib import Path

    from wiki import store
    store.ensure()
    head = (Path(__file__).resolve().parent.parent / 'wiki' / 'chat_prompt.md').read_text(encoding='utf-8')
    schema = (store.root() / store.SCHEMA_FILE).read_text(encoding='utf-8')
    return head + '\n\n# The wiki\'s schema (AGENTS.md)\n\n' + schema


def fail_orphans(reason: str) -> int:
    """Turns left running by a worker that died: the person sees why."""
    return Turn.objects.filter(status=Turn.RUNNING).update(status=Turn.FAILED, error=reason, finished_at=timezone.now())


class Pool:
    """Up to `size` turns at once, each in its own thread with its own DB connection."""

    def __init__(self, size: int):
        self.size = size
        self.threads: list[threading.Thread] = []

    def busy(self) -> int:
        self.threads = [t for t in self.threads if t.is_alive()]
        return len(self.threads)

    def fill(self) -> int:
        started = 0
        while self.busy() < self.size:
            turn = claim_next()
            if turn is None:
                break
            t = threading.Thread(target=self._run, args=(turn,), daemon=True, name=f'turn-{turn.pk}')
            t.start()
            self.threads.append(t)
            started += 1
        return started

    @staticmethod
    def _run(turn: Turn) -> None:
        try:
            run_turn(turn)
        finally:
            connection.close()               # this thread's own, and the thread ends here
