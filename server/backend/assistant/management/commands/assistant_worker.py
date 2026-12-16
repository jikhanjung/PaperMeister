"""The assistant worker — runs the web chat's turns (devlog 20261209_P01, stage 2).

Its own container (role `assistant`), because the model CLIs live there and a turn
takes minutes: the web only queues a turn and the page polls. One instance per data
directory (an OS file lock); SIGTERM stops taking turns, and turns still running
when it exits are marked failed (a restart can't resume a CLI).
"""
import fcntl
import logging
import os
import signal
import socket
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone
from django.utils.translation import gettext_noop

from assistant.worker import Pool, fail_orphans
from pipeline.models import WorkerHeartbeat
from pmserver.version import __version__

log = logging.getLogger('pmserver.assistant')

LOCK_NAME = 'assistant_worker.lock'
HEARTBEAT = 'assistant'
RESTARTED = gettext_noop('Stopped because the server restarted. Please ask again.')


class Command(BaseCommand):
    help = 'Run the web chat turns with the model CLIs (one instance per data directory).'

    def add_arguments(self, parser):
        parser.add_argument('--interval', type=float, default=1.0, help='Seconds between looks at the queue.')

    def handle(self, *args, interval: float = 1.0, **options):
        data_dir = settings.PMSERVER_DATA_DIR
        data_dir.mkdir(parents=True, exist_ok=True)
        with open(data_dir / LOCK_NAME, 'a') as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise CommandError(f'another assistant worker holds {data_dir / LOCK_NAME}') from None
            self.loop(interval)

    def loop(self, interval: float) -> None:
        n = fail_orphans(RESTARTED)
        if n:
            log.info('marked %d orphaned turns failed', n)
        stopping = False

        def request_stop(signum, frame):
            nonlocal stopping
            stopping = True
            log.info('signal %d: no new turns; exiting', signum)

        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, request_stop)
        pool = Pool(settings.ASSISTANT_CONCURRENCY)
        log.info('assistant worker %s started: %s, %d at once, budget %d calls',
                 __version__, ','.join(settings.ASSISTANT_BACKENDS), pool.size, settings.ASSISTANT_TOOL_BUDGET)
        last_beat = 0.0
        while not stopping:
            close_old_connections()      # one the database dropped is made anew
            pool.fill()
            if time.monotonic() - last_beat > 30:
                self.beat(WorkerHeartbeat.RUNNING)
                last_beat = time.monotonic()
            time.sleep(interval)
        if pool.busy():
            fail_orphans(RESTARTED)
        self.beat(WorkerHeartbeat.STOPPED)

    def beat(self, state: str) -> None:
        WorkerHeartbeat.objects.update_or_create(
            name=HEARTBEAT,
            defaults={'state': state, 'beat_at': timezone.now(), 'version': __version__,
                      'pid': os.getpid(), 'host': socket.gethostname()})
