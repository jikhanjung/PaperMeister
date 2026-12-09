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
from django.views.decorators.http import require_GET, require_POST

from .models import Backend, Conversation, Turn, TurnEvent
from .render import answer_html

MAX_QUESTION = 4000
LIST_CONVERSATIONS = 100

# How a tool call reads on the page: a verb and the argument that says what it was for.
TOOL_LABELS = {
    'search': ('검색', 'query'), 'find_figures': ('도판 찾기', 'query'), 'get_document': ('문서 보기', 'doc_id'),
    'read_pages': ('쪽 읽기', 'doc_id'), 'get_figure': ('도판 열기', 'figure_id'),
    'references': ('참고문헌', 'doc_id'), 'cited_by': ('인용한 논문', 'doc_id'),
    'list_collections': ('컬렉션 목록', 'under'),
}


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
        out['error'] = turn.error or ('취소했습니다.' if turn.status == Turn.CANCELLED else '실패했습니다.')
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
        'backends': backends(), 'backend': last or (backends()[0][0] if backends() else '')})


@login_required
@require_POST
def send(request):
    question = (request.POST.get('question') or '').strip()
    backend = request.POST.get('backend', '')
    if not question:
        return JsonResponse({'error': '질문을 적어 주세요.'}, status=400)
    if len(question) > MAX_QUESTION:
        return JsonResponse({'error': f'질문은 {MAX_QUESTION}자까지입니다.'}, status=400)
    if backend not in dict(backends()):
        return JsonResponse({'error': f'쓸 수 없는 모델입니다: {backend}'}, status=400)
    conv_id = request.POST.get('conversation', '')
    if conv_id.isdigit():
        conv = _mine(request, Conversation, int(conv_id))
        if conv.turns.filter(status__in=(Turn.QUEUED, Turn.RUNNING)).exists():
            return JsonResponse({'error': '앞 질문의 답을 기다리는 중입니다.'}, status=409)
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
    Turn.objects.filter(pk=turn.pk, status=Turn.QUEUED).update(status=Turn.CANCELLED, error='취소했습니다.')
    Turn.objects.filter(pk=turn.pk, status=Turn.RUNNING).update(status=Turn.CANCELLED, error='취소했습니다.')
    turn.refresh_from_db()
    return JsonResponse(turn_json(turn))


@login_required
@require_POST
def delete(request, pk: int):
    conv = _mine(request, Conversation, pk)
    conv.turns.filter(status__in=(Turn.QUEUED, Turn.RUNNING)).update(status=Turn.CANCELLED, error='대화를 지웠습니다.')
    conv.delete()
    return redirect('ask')
