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

from library import backup
from pipeline.models import WorkerHeartbeat

from .version import __version__


def report() -> tuple[dict, int]:
    """The health body and its HTTP status. The front page shows the same."""
    body: dict = {'status': 'ok', 'version': __version__, 'role': settings.PMSERVER_ROLE}
    try:
        beat = WorkerHeartbeat.objects.filter(name=WorkerHeartbeat.PIPELINE).first()
    except DatabaseError as exc:
        body.update(status='unhealthy', db=f'error: {exc.__class__.__name__}')
        return body, 503
    body['db'] = 'ok'

    # Backups (data-safety §16): a stopped or failing backup is a degraded server.
    if settings.PMSERVER_EXPECT_BACKUPS:
        body['backup'], problems = backup.health()
        if problems:
            body['backup']['problems'] = problems
            body['status'] = 'degraded'

    if beat is None:
        body['worker'] = {'state': 'absent'}
        body['status'] = 'degraded'
        return body, 200

    age = (timezone.now() - beat.beat_at).total_seconds()
    body['worker'] = {'state': beat.state, 'age_s': round(age), 'version': beat.version}
    # A stopped or silent worker means nothing gets processed; a worker on another
    # version means the two containers were not swapped together.
    if beat.state == WorkerHeartbeat.STOPPED or age > settings.WORKER_STALE_SECONDS \
            or beat.version != __version__:
        body['status'] = 'degraded'
    return body, 200


@require_GET
def healthz(request):
    body, status = report()
    return JsonResponse(body, status=status)
