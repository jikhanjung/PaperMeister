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
