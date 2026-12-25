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
from django.db import InterfaceError, OperationalError, close_old_connections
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
                self.one_pass(data_dir, once=True)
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
                try:
                    close_old_connections()      # one the database dropped is made anew
                    self.one_pass(data_dir)
                except (InterfaceError, OperationalError):
                    log.exception('the database did not answer: next pass')
                deadline = time.monotonic() + interval
                while not stopping and time.monotonic() < deadline:
                    time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
            self.beat(WorkerHeartbeat.STOPPED)
            log.info('pipeline worker stopped')
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    def one_pass(self, data_dir, once: bool = False) -> None:
        paused = (data_dir / PAUSE_NAME).exists()
        self.beat(WorkerHeartbeat.PAUSED if paused else WorkerHeartbeat.RUNNING)
        if not paused:
            self.run_pass(once)

    def run_pass(self, once: bool = False) -> None:
        """Collect finished external jobs, then submit due ones, stage by stage."""
        from pipeline import (
            embed_stage,
            figs_stage,
            info_stage,
            ocr_stage,
            recon_stage,
            refs_stage,
            review_stage,
        )
        for name, stage_pass in (
            ('ocr', ocr_stage.run_pass),
            ('review', review_stage.run_pass),
            ('info', lambda: info_stage.run_pass(beat=lambda: self.beat(WorkerHeartbeat.RUNNING))),
            ('refs', refs_stage.run_pass),
            ('figs', figs_stage.run_pass),
            ('recon', recon_stage.run_pass),
            ('embed', embed_stage.run_pass),
        ):
            try:
                counts = stage_pass()
            except Exception:
                # A locked database, an answer nobody expected: the others go on, and
                # this one is tried again next pass, as after the restart it used to cost.
                if once:
                    raise
                log.exception('%s: this pass failed', name)
                continue
            if any(counts.values()):
                log.info('%s: %s', name, counts)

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

