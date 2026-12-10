"""The web chat's record (devlog 20261209_P01, stage 2): conversations, their turns, and
what each turn did while it ran.

A turn is one question and its answer. The web saves it `queued`; the assistant worker
(`manage.py assistant_worker`, its own container) runs it with a model CLI and writes
`TurnEvent`s as the model calls tools, then the answer. The page polls the events, so
no web worker waits on a model.
"""
from django.conf import settings
from django.db import models


class Backend(models.TextChoices):
    CLAUDE = 'claude', 'Claude'
    CODEX = 'codex', 'Codex'


class Conversation(models.Model):
    ASK = 'ask'
    WIKI = 'wiki'      # the wiki chat (devlog 20261210_P02): its turns may change the wiki
    KINDS = [(ASK, 'ask'), (WIKI, 'wiki')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='conversations')
    kind = models.CharField(max_length=8, choices=KINDS, default=ASK, db_index=True)
    title = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self) -> str:
        return self.title


class Turn(models.Model):
    QUEUED = 'queued'
    RUNNING = 'running'
    DONE = 'done'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
    STATUS = [(s, s) for s in (QUEUED, RUNNING, DONE, FAILED, CANCELLED)]
    FINISHED = (DONE, FAILED, CANCELLED)

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='turns')
    question = models.TextField()
    backend = models.CharField(max_length=16, choices=Backend.choices)
    status = models.CharField(max_length=16, choices=STATUS, default=QUEUED, db_index=True)
    answer = models.TextField(blank=True)          # markdown, as the model wrote it
    error = models.TextField(blank=True)
    tool_calls = models.IntegerField(default=0)
    seconds = models.FloatField(null=True, blank=True)
    cost_usd = models.FloatField(null=True, blank=True)   # what the CLI reports (claude); none for codex
    usage = models.JSONField(default=dict, blank=True)
    # A wiki chat turn: the wiki commits its tool calls made, oldest first, and the commit
    # that undid them (wiki.edit).
    wiki_commits = models.JSONField(default=list, blank=True)
    reverted_by = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self) -> str:
        return f'{self.pk} {self.backend} {self.status}'


class TurnEvent(models.Model):
    """One step of a running turn, for the page to show: a tool call, or a note."""

    TOOL = 'tool'
    NOTE = 'note'

    turn = models.ForeignKey(Turn, on_delete=models.CASCADE, related_name='events')
    seq = models.IntegerField()
    kind = models.CharField(max_length=8)
    name = models.CharField(max_length=64, blank=True)   # the tool
    detail = models.TextField(blank=True)                # its arguments (JSON), or the note
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['seq']
        constraints = [models.UniqueConstraint(fields=['turn', 'seq'], name='turn_event_seq')]
