from django.db import models


class WorkerHeartbeat(models.Model):
    """One row per long-running worker, rewritten every pass; /healthz reads its age."""

    PIPELINE = 'pipeline'

    RUNNING = 'running'
    PAUSED = 'paused'      # the pause file exists: alive, but not taking work
    STOPPED = 'stopped'    # exited on a signal

    name = models.CharField(max_length=32, unique=True)
    state = models.CharField(max_length=16)
    beat_at = models.DateTimeField()
    version = models.CharField(max_length=32)
    pid = models.IntegerField()
    host = models.CharField(max_length=128, blank=True)

    def __str__(self) -> str:
        return f'{self.name} {self.state} @ {self.beat_at:%Y-%m-%d %H:%M:%S}'


class StageRun(models.Model):
    """One stage of one document's processing — the worker's job table.

    pending → submitted (an external job, `external_id`, checked at `next_check_at`)
    → done | failed | gave_up. A service that is down is waited for, not counted;
    `attempts` counts wrong answers only, and three make it gave_up (so a document
    that can't be processed doesn't hold the head of the queue forever).
    """

    OCR = 'ocr'
    INFO = 'info'
    REFS = 'refs'
    FIGS = 'figs'
    REVIEW = 'review'    # ocrserver's look at doubtful OCR words (devlog 20261215_P03)
    RECON = 'recon'      # i2m 3-D models of cranidium panels (devlog 20261214_P01)
    EMBED = 'embed'      # vectors of the text, for meaning search (devlog 20261225_P01)
    STAGES = [(OCR, 'OCR'), (REVIEW, 'OCR review'), (INFO, 'Info'), (REFS, 'References'), (FIGS, 'Figures'),
              (RECON, '3-D models'), (EMBED, 'Embeddings')]

    PENDING = 'pending'
    SUBMITTED = 'submitted'
    DONE = 'done'
    FAILED = 'failed'        # will not succeed as it is (too large, encrypted, empty)
    GAVE_UP = 'gave_up'      # wrong answers MAX_ATTEMPTS times
    STATES = [(s, s) for s in (PENDING, SUBMITTED, DONE, FAILED, GAVE_UP)]

    # Lower runs first: what a person just uploaded, then what a sync brought, then imports.
    UPLOAD, SYNC, IMPORT = 0, 10, 20
    BACKFILL = 30            # an existing document's OCR review, and the references it parses again
    MAX_ATTEMPTS = 3

    document = models.ForeignKey('library.Document', on_delete=models.CASCADE, related_name='stage_runs')
    stage = models.CharField(max_length=16, choices=STAGES)
    state = models.CharField(max_length=16, choices=STATES, default=PENDING)
    priority = models.IntegerField(default=SYNC)
    attempts = models.IntegerField(default=0)
    external_id = models.CharField(max_length=128, blank=True)
    next_check_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    source = models.CharField(max_length=32, blank=True)    # 'wrapper', 'import', …: where the result came from
    data = models.JSONField(default=dict, blank=True)       # a stage's own cursor (figures: requests already answered)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['document', 'stage'], name='one_run_per_stage')]
        indexes = [models.Index(fields=['stage', 'state', 'priority', 'id'])]

    def __str__(self) -> str:
        return f'{self.stage} {self.state} doc {self.document_id}'
