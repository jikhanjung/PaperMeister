import fcntl
import signal

import pytest
from django.core.management import CommandError, call_command
from django.db import OperationalError

from pipeline.management.commands import pipeline_worker
from pipeline.models import WorkerHeartbeat
from pmserver.version import __version__

pytestmark = pytest.mark.django_db


@pytest.fixture
def data_dir(settings, tmp_path):
    settings.PMSERVER_DATA_DIR = tmp_path
    return tmp_path


@pytest.fixture
def passes(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline_worker.Command, 'run_pass', lambda self, once=False: calls.append(1))
    return calls


def heartbeat():
    return WorkerHeartbeat.objects.get(name=WorkerHeartbeat.PIPELINE)


def test_one_pass_beats_and_runs(data_dir, passes):
    call_command('pipeline_worker', '--once')
    beat = heartbeat()
    assert (beat.state, beat.version) == ('running', __version__)
    assert passes == [1]


def test_the_pause_file_keeps_it_beating_but_idle(data_dir, passes):
    (data_dir / pipeline_worker.PAUSE_NAME).touch()
    call_command('pipeline_worker', '--once')
    assert heartbeat().state == 'paused'
    assert passes == []


def test_a_second_worker_refuses_to_start(data_dir, passes):
    with open(data_dir / pipeline_worker.LOCK_NAME, 'a') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(CommandError, match='another pipeline worker'):
            call_command('pipeline_worker', '--once')
    assert passes == []


def test_a_stage_that_fails_does_not_stop_the_others_or_the_worker(data_dir, monkeypatch):
    from pipeline import figs_stage, info_stage, ocr_stage, recon_stage, refs_stage, review_stage
    ran = []

    def locked():
        raise OperationalError('database is locked')

    monkeypatch.setattr(ocr_stage, 'run_pass', locked)
    for stage in (review_stage, info_stage, refs_stage, figs_stage, recon_stage):
        monkeypatch.setattr(stage, 'run_pass', lambda name=stage.__name__, **kw: ran.append(name) or {'n': 1})
    command = pipeline_worker.Command()
    command.one_pass(data_dir)
    assert len(ran) == 5
    with pytest.raises(OperationalError):               # by hand, the error is the answer
        command.one_pass(data_dir, once=True)


def test_a_heartbeat_that_finds_the_database_locked_is_tried_again(data_dir, monkeypatch):
    beats = []

    def beat(self, state):
        beats.append(state)
        if len(beats) == 1:
            raise OperationalError('database is locked')

    def run_pass(self, once=False):
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr(pipeline_worker.Command, 'beat', beat)
    monkeypatch.setattr(pipeline_worker.Command, 'run_pass', run_pass)
    pipeline_worker.Command().loop(data_dir, 0)
    assert beats == ['running', 'running', 'stopped']
