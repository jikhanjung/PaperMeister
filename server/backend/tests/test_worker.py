import fcntl

import pytest
from django.core.management import CommandError, call_command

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
    monkeypatch.setattr(pipeline_worker.Command, 'run_pass', lambda self: calls.append(1))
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
