from datetime import timedelta

import pytest
from django.utils import timezone

from pipeline.models import WorkerHeartbeat
from pmserver.version import __version__

pytestmark = pytest.mark.django_db


def beat(*, age_s: float = 0, state: str = WorkerHeartbeat.RUNNING, version: str = __version__):
    WorkerHeartbeat.objects.update_or_create(
        name=WorkerHeartbeat.PIPELINE,
        defaults={'state': state, 'beat_at': timezone.now() - timedelta(seconds=age_s),
                  'version': version, 'pid': 1, 'host': 'test'})


def get(client):
    resp = client.get('/healthz')
    return resp.status_code, resp.json()


def test_without_a_worker_it_serves_but_is_degraded(client):
    code, body = get(client)
    assert code == 200
    assert body['status'] == 'degraded'
    assert body['worker'] == {'state': 'absent'}
    assert body['version'] == __version__
    assert body['db'] == 'ok'
    assert body['role'] == 'web'


def test_a_fresh_worker_on_the_same_version_is_ok(client):
    beat()
    code, body = get(client)
    assert (code, body['status']) == (200, 'ok')
    assert body['worker']['state'] == 'running'


def test_a_paused_worker_is_still_ok(client):
    beat(state=WorkerHeartbeat.PAUSED)
    assert get(client)[1]['status'] == 'ok'


@pytest.mark.parametrize('kwargs', [
    {'age_s': 600},                              # silent
    {'state': WorkerHeartbeat.STOPPED},          # exited
    {'version': '0.0.0-other'},                  # containers not swapped together
])
def test_degraded_worker(client, kwargs):
    beat(**kwargs)
    code, body = get(client)
    assert (code, body['status']) == (200, 'degraded')


def test_only_get(client):
    assert client.post('/healthz').status_code == 405
