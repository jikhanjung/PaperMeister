"""/healthz — version, role, DB, and the pipeline worker's heartbeat.

Three states, per the shared web guide: `ok` (200), `degraded` (200 — serving, but
something needs a look), `unhealthy` (503 — the database is unreachable). Kept
light: one indexed query, no integrity check, nothing that scans a table. It is
unauthenticated, so errors report a class name, not a message.
"""
from django.conf import settings
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from pipeline.models import WorkerHeartbeat

from .version import __version__


@require_GET
def healthz(request):
    body: dict = {'status': 'ok', 'version': __version__, 'role': settings.PMSERVER_ROLE}
    try:
        beat = WorkerHeartbeat.objects.filter(name=WorkerHeartbeat.PIPELINE).first()
    except DatabaseError as exc:
        body.update(status='unhealthy', db=f'error: {exc.__class__.__name__}')
        return JsonResponse(body, status=503)
    body['db'] = 'ok'

    if beat is None:
        body['worker'] = {'state': 'absent'}
        body['status'] = 'degraded'
        return JsonResponse(body)

    age = (timezone.now() - beat.beat_at).total_seconds()
    body['worker'] = {'state': beat.state, 'age_s': round(age), 'version': beat.version}
    # A stopped or silent worker means nothing gets processed; a worker on another
    # version means the two containers were not swapped together.
    if beat.state == WorkerHeartbeat.STOPPED or age > settings.WORKER_STALE_SECONDS \
            or beat.version != __version__:
        body['status'] = 'degraded'
    return JsonResponse(body)
