"""The web chat (devlog 20261209_P01, stage 2): the page, and the calls its script makes.

A question becomes a queued `Turn`; the assistant worker runs it. The page polls
`turn_status` for the tool calls made so far and, once it is done, the answer as
HTML. No request waits on a model, so the web's few gunicorn workers stay free.
"""
import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, gettext_noop
from django.views.decorators.http import require_GET, require_POST

from .models import Backend, Conversation, Turn, TurnEvent
from .render import answer_html

MAX_QUESTION = 4000
LIST_CONVERSATIONS = 100

# How a tool call reads on the page: a verb and the argument that says what it was for.
TOOL_LABELS = {
    'search': (gettext_lazy('Search'), 'query'), 'find_figures': (gettext_lazy('Find figures'), 'query'),
    'get_document': (gettext_lazy('Open document'), 'doc_id'), 'read_pages': (gettext_lazy('Read pages'), 'doc_id'),
    'get_figure': (gettext_lazy('Open figure'), 'figure_id'), 'references': (gettext_lazy('References'), 'doc_id'),
    'cited_by': (gettext_lazy('Cited by'), 'doc_id'), 'list_collections': (gettext_lazy('List collections'), 'under'),
    'wiki_search': (gettext_lazy('Search the wiki'), 'query'), 'wiki_read': (gettext_lazy('Read wiki page'), 'page'),
}

# The page script's words, handed over as JSON ({n}-style slots, filled in the script).
JS_TEXT = {
    'queued': gettext_lazy('Waiting…'), 'queued_ahead': gettext_lazy('Waiting — {n} ahead…'),
    'searching': gettext_lazy('Searching the library — tool {n}: {last}'), 'thinking': gettext_lazy('Thinking…'),
    'used_tools': gettext_lazy('Used tools {n} times'), 'tools_n': gettext_lazy('{n} tool calls'),
    'cancel': gettext_lazy('Cancel'), 'failed': gettext_lazy('Failed.'),
    'wait_previous': gettext_lazy('Waiting for the answer to the previous question.'),
    'sending': gettext_lazy('Sending…'), 'just_now': gettext_lazy('just now'),
    'send_failed': gettext_lazy('Could not send ({err}).'),
    'sec': gettext_lazy('{s} s'), 'min_sec': gettext_lazy('{m} min {s} s'),
}


def error_text(error: str) -> str:
    """A stored error in the reader's language: its first line is a message id (runner.py), the rest detail."""
    head, _sep, rest = (error or '').partition('\n')
    return _(head) + (('\n' + rest) if rest else '') if head else ''


def backends() -> list[tuple[str, str]]:
    return [(b.value, b.label) for b in Backend if b.value in settings.ASSISTANT_BACKENDS]


def event_text(ev: TurnEvent) -> str:
    if ev.kind != TurnEvent.TOOL:
        return ev.detail
    verb, key = TOOL_LABELS.get(ev.name, (ev.name, ''))
    try:
        args = json.loads(ev.detail or '{}')
    except ValueError:
        args = {}
    what = args.get(key, '') if key else ''
    if ev.name == 'read_pages' and what != '':
        what = f"doc {what} p.{args.get('start', '?')}" + (f"–{args['end']}" if args.get('end') else '')
    elif key in ('doc_id', 'figure_id') and what != '':
        what = f"{'fig' if key == 'figure_id' else 'doc'} {what}"
    return f'{verb}: {what}' if what != '' else verb


def turn_json(turn: Turn, after: int = 0) -> dict:
    events = list(turn.events.filter(seq__gt=after))
    out = {'id': turn.pk, 'status': turn.status, 'backend': turn.backend, 'tool_calls': turn.tool_calls,
           'seconds': turn.seconds, 'events': [{'seq': e.seq, 'text': event_text(e)} for e in events]}
    if turn.status == Turn.QUEUED:
        out['ahead'] = Turn.objects.filter(status=Turn.QUEUED, created_at__lt=turn.created_at).count()
    if turn.status == Turn.DONE:
        out['html'] = answer_html(turn.answer)
    if turn.status in (Turn.FAILED, Turn.CANCELLED):
        out['error'] = error_text(turn.error) or (_('Cancelled.') if turn.status == Turn.CANCELLED else _('Failed.'))
    return out


def _mine(request, model, pk):
    obj = get_object_or_404(model, pk=pk)
    owner = obj.user_id if isinstance(obj, Conversation) else obj.conversation.user_id
    if owner != request.user.pk:
        raise Http404
    return obj


@login_required
@require_GET
def page(request):
    conversations = list(Conversation.objects.filter(user=request.user)[:LIST_CONVERSATIONS])
    current = None
    if request.GET.get('c', '').isdigit():
        current = _mine(request, Conversation, int(request.GET['c']))
    turns = []
    if current:
        for t in current.turns.all():
            turns.append({'turn': t, 'state': json.dumps(turn_json(t))})
    last = current.turns.order_by('-created_at').values_list('backend', flat=True).first() if current else None
    return render(request, 'assistant/chat.html', {
        'section': 'ask', 'conversations': conversations, 'current': current, 'turns': turns,
        'backends': backends(), 'backend': last or (backends()[0][0] if backends() else ''),
        'js_text': {k: str(v) for k, v in JS_TEXT.items()}})


@login_required
@require_POST
def send(request):
    question = (request.POST.get('question') or '').strip()
    backend = request.POST.get('backend', '')
    if not question:
        return JsonResponse({'error': _('Write a question.')}, status=400)
    if len(question) > MAX_QUESTION:
        return JsonResponse({'error': _('A question can be at most %(n)d characters.') % {'n': MAX_QUESTION}}, status=400)
    if backend not in dict(backends()):
        return JsonResponse({'error': _('That model is not available: %(name)s') % {'name': backend}}, status=400)
    conv_id = request.POST.get('conversation', '')
    if conv_id.isdigit():
        conv = _mine(request, Conversation, int(conv_id))
        if conv.turns.filter(status__in=(Turn.QUEUED, Turn.RUNNING)).exists():
            return JsonResponse({'error': _('Waiting for the answer to the previous question.')}, status=409)
    else:
        conv = Conversation.objects.create(user=request.user, title=question[:120])
    turn = Turn.objects.create(conversation=conv, question=question, backend=backend)
    conv.save(update_fields=['updated_at'])
    return JsonResponse({'conversation': conv.pk, 'url': reverse('ask') + f'?c={conv.pk}', 'turn': turn_json(turn)})


@login_required
@require_GET
def turn_status(request, pk: int):
    turn = _mine(request, Turn, pk)
    after = request.GET.get('after', '0')
    return JsonResponse(turn_json(turn, int(after) if after.isdigit() else 0))


@login_required
@require_POST
def cancel(request, pk: int):
    turn = _mine(request, Turn, pk)
    Turn.objects.filter(pk=turn.pk, status__in=(Turn.QUEUED, Turn.RUNNING)).update(
        status=Turn.CANCELLED, error=gettext_noop('Cancelled.'))
    turn.refresh_from_db()
    return JsonResponse(turn_json(turn))


@login_required
@require_POST
def delete(request, pk: int):
    conv = _mine(request, Conversation, pk)
    conv.turns.filter(status__in=(Turn.QUEUED, Turn.RUNNING)).update(status=Turn.CANCELLED, error=gettext_noop('Conversation deleted.'))
    conv.delete()
    return redirect('ask')
