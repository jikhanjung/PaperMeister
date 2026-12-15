"""The pipeline worker — the only process that runs pipeline stages.

S0 (devlog 20261207_P01): the loop, the single-instance lock, pausing, clean exit
on SIGTERM, and the heartbeat /healthz reads. The stages (OCR, Info, References,
figures) plug into `run_pass` from S3 on.

- One instance per data directory: an OS file lock on `<data>/pipeline_worker.lock`.
- Pause: create `<data>/pipeline.stop`; delete it to resume. A paused worker keeps
  beating, so /healthz can tell "paused" from "dead".
"""
import fcntl
import logging
import os
import signal
import socket
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from pipeline.models import WorkerHeartbeat
from pmserver.version import __version__

log = logging.getLogger('pmserver.worker')

LOCK_NAME = 'pipeline_worker.lock'
PAUSE_NAME = 'pipeline.stop'


class Command(BaseCommand):
    help = 'Run the pipeline worker (one instance per data directory).'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true',
                            help='Run a single pass and exit (smoke checks, debugging).')
        parser.add_argument('--interval', type=float, default=10.0,
                            help='Seconds between passes (default 10).')

    def handle(self, *args, once: bool = False, interval: float = 10.0, **options):
        data_dir = settings.PMSERVER_DATA_DIR
        data_dir.mkdir(parents=True, exist_ok=True)
        lock_path = data_dir / LOCK_NAME
        with open(lock_path, 'a') as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise CommandError(f'another pipeline worker holds {lock_path}') from None
            if once:
                self.one_pass(data_dir)
            else:
                self.loop(data_dir, interval)

    def loop(self, data_dir, interval: float) -> None:
        stopping = False

        def request_stop(signum, frame):
            nonlocal stopping
            stopping = True
            log.info('signal %d: finishing the current pass, then exiting', signum)

        previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
        log.info('pipeline worker %s started (data %s)', __version__, data_dir)
        try:
            while not stopping:
                self.one_pass(data_dir)
                deadline = time.monotonic() + interval
                while not stopping and time.monotonic() < deadline:
                    time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
            self.beat(WorkerHeartbeat.STOPPED)
            log.info('pipeline worker stopped')
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    def one_pass(self, data_dir) -> None:
        paused = (data_dir / PAUSE_NAME).exists()
        self.beat(WorkerHeartbeat.PAUSED if paused else WorkerHeartbeat.RUNNING)
        if not paused:
            self.run_pass()

    def run_pass(self) -> None:
        """Collect finished external jobs, then submit due ones, stage by stage."""
        from pipeline import (
            figs_stage,
            info_stage,
            ocr_stage,
            recon_stage,
            refs_stage,
            review_stage,
        )
        counts = ocr_stage.run_pass()
        if any(counts.values()):
            log.info('ocr: %s', counts)
        counts = review_stage.run_pass()
        if any(counts.values()):
            log.info('review: %s', counts)
        counts = info_stage.run_pass(beat=lambda: self.beat(WorkerHeartbeat.RUNNING))
        if any(counts.values()):
            log.info('info: %s', counts)
        counts = refs_stage.run_pass()
        if any(counts.values()):
            log.info('refs: %s', counts)
        counts = figs_stage.run_pass()
        if any(counts.values()):
            log.info('figs: %s', counts)
        counts = recon_stage.run_pass()
        if any(counts.values()):
            log.info('recon: %s', counts)

    def beat(self, state: str) -> None:
        WorkerHeartbeat.objects.update_or_create(
            name=WorkerHeartbeat.PIPELINE,
            defaults={
                'state': state,
                'beat_at': timezone.now(),
                'version': __version__,
                'pid': os.getpid(),
                'host': socket.gethostname(),
            },
        )

