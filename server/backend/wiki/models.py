"""The library wiki's record (devlog 20261210_P02): which documents went into the wiki.

The wiki itself is markdown files in a git repository (wiki.store); this only says
which documents were ingested, when, by which commit, and what failed.
"""
from django.db import models

from library.models import Document


class WikiIngest(models.Model):
    PENDING = 'pending'
    RUNNING = 'running'
    DONE = 'done'
    FAILED = 'failed'
    SKIPPED = 'skipped'          # not shared with any group: kept out of the wiki
    STATES = [(s, s) for s in (PENDING, RUNNING, DONE, FAILED, SKIPPED)]

    document = models.OneToOneField(Document, on_delete=models.CASCADE, related_name='wiki_ingest')
    state = models.CharField(max_length=16, choices=STATES, default=PENDING, db_index=True)
    page = models.CharField(max_length=300, blank=True)          # papers/<key>
    commit = models.CharField(max_length=64, blank=True)
    touched = models.JSONField(default=list, blank=True)         # pages written
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True)
    seconds = models.FloatField(null=True, blank=True)
    llm_calls = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f'{self.document_id} {self.state} {self.page}'
