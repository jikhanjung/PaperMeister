"""The library's tools as an MCP server (streamable HTTP, JSON responses only).

    claude mcp add --transport http papermeister http://<server>/PaperMeister/mcp \
        --header "X-PM-User: <ID>"

The same endpoint serves `claude -p --mcp-config …` and the API runner
(server/askpapers). It answers each JSON-RPC request with one JSON body — the
transport allows that, and none of these tools streams — so there are no
sessions and no SSE: GET is refused with 405, as the spec asks of a server that
offers no stream. Sign-in is the API's: `X-PM-User: <ID>` (library.auth). A
custom header is one another site's page cannot make a browser send, so no CSRF.

A web chat turn (stage 2) also sends `X-PM-Turn: <id>`: its calls are counted on the
turn, and past settings.ASSISTANT_TOOL_BUDGET each is refused with a message telling
the model to answer with what it has — one stop that works under any CLI.
"""
import json
import logging
import time

from django.conf import settings
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from library.auth import HEADER, find_user
from pmserver.version import __version__

from . import tools
from .models import Turn

log = logging.getLogger('pmserver.assistant')

PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')

INSTRUCTIONS = (
    'PaperMeister: a palaeontology research group\'s paper library — about 11,000 papers with their '
    'OCR text, figures and plates (caption and figured specimens), and reference lists. '
    'Search before you answer; read the pages that matter rather than trusting snippets. '
    'Cite every statement from the library as [doc N p.M] (and [fig N] for a figure), '
    'and say plainly when the library does not have what was asked.')


def _result(rid, result) -> JsonResponse:
    return JsonResponse({'jsonrpc': '2.0', 'id': rid, 'result': result})


def _error(rid, code: int, message: str, status: int = 200) -> JsonResponse:
    return JsonResponse({'jsonrpc': '2.0', 'id': rid, 'error': {'code': code, 'message': message}}, status=status)


TURN_HEADER = 'HTTP_X_PM_TURN'


def _turn(request, user) -> Turn | None:
    """The running web chat turn this call is for, if any (its own user's)."""
    raw = request.META.get(TURN_HEADER, '')
    if not raw.isdigit():
        return None
    return (Turn.objects.filter(pk=int(raw), conversation__user=user, status=Turn.RUNNING)
            .select_related('conversation').first())


def budget(turn: Turn) -> int:
    """A wiki chat turn may touch many pages; a question gets the usual budget."""
    return settings.ASSISTANT_WIKI_TOOL_BUDGET if turn.conversation.kind == 'wiki' else settings.ASSISTANT_TOOL_BUDGET


def _over_budget(turn: Turn | None) -> str:
    """Count this call on the asking turn; the refusal text once its budget is spent."""
    if turn is None:
        return ''
    rows = Turn.objects.filter(pk=turn.pk, status=Turn.RUNNING)
    if not rows.update(tool_calls=F('tool_calls') + 1):
        return ''
    used = rows.values_list('tool_calls', flat=True).first() or 0
    if used > budget(turn):
        return (f'Tool budget for this question used up ({budget(turn)} calls). '
                'Do not call any more tools: answer now with what you have found, and say what is left unchecked.')
    return ''


def tool_content(out: dict) -> list[dict]:
    """A tool's dict as MCP content: the JSON as text, an image (`_image`) as an image block."""
    image = out.pop('_image', None)
    content = [{'type': 'text', 'text': json.dumps(out, ensure_ascii=False)}]
    if image:
        data, mime = image
        content.append({'type': 'image', 'data': data, 'mimeType': mime})
    return content


@csrf_exempt
def endpoint(request):
    if request.method != 'POST':
        return HttpResponse(status=405, headers={'Allow': 'POST'})
    user = find_user(request.META.get(HEADER, ''))
    if user is None:
        return _error(None, -32001, 'sign in with the X-PM-User header (a registered user ID)', status=401)
    try:
        msg = json.loads(request.body)
    except ValueError:
        return _error(None, -32700, 'parse error', status=400)
    if not isinstance(msg, dict):
        return _error(None, -32600, 'one JSON-RPC message per request', status=400)
    method, rid, params = msg.get('method'), msg.get('id'), msg.get('params') or {}
    if rid is None:                     # a notification (initialized, cancelled): nothing to answer
        return HttpResponse(status=202)

    if method == 'initialize':
        asked = params.get('protocolVersion')
        return _result(rid, {
            'protocolVersion': asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'papermeister', 'version': __version__},
            'instructions': INSTRUCTIONS})
    if method == 'ping':
        return _result(rid, {})
    turn = _turn(request, user)
    if method == 'tools/list':
        return _result(rid, {'tools': tools.catalogue(writes=turn is not None and turn.conversation.kind == 'wiki')})
    if method == 'tools/call':
        name, args = params.get('name', ''), params.get('arguments') or {}
        refused = _over_budget(turn)
        if refused:
            return _result(rid, {'content': [{'type': 'text', 'text': refused}], 'isError': True})
        ctx = tools.Context(user=user, url=request.build_absolute_uri, turn=turn)
        started = time.monotonic()
        try:
            out = tools.call(ctx, name, args)
        except tools.ToolError as exc:
            log.info('mcp %s %s %s → error %s', user, name, json.dumps(args, ensure_ascii=False)[:300], exc)
            return _result(rid, {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True})
        log.info('mcp %s %s %s (%.1fs)', user, name, json.dumps(args, ensure_ascii=False)[:300],
                 time.monotonic() - started)
        return _result(rid, {'content': tool_content(out), 'isError': False})
    return _error(rid, -32601, f'method not found: {method}')
