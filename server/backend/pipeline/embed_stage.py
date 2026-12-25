"""The embedding stage: a document's text → chunks → vectors (devlog 20261225_P01).

Off unless `PMSERVER_EMBED` is on, the service is configured and the vector column exists
(library.vectors.ready). Unlike OCR there is no external job: a pass embeds chunks itself, for
at most `PMSERVER_EMBED_PASS_SECONDS`, so the other stages are not kept waiting, and a long
document carries on next pass — each batch of chunks is kept as it comes, and a chunk already
embedded with the current model (same page, same text) is not sent again. That is also what
makes a corrected text cheap: only the chunks whose words changed go back to the GPU.

- The GPU is shared (Qwen review runs on it), so after each request the stage rests for
  `PMSERVER_EMBED_REST` × the time the request took before sending the next: 1.0 leaves the GPU
  about half the time to the others. Resting is kept within the pass; a rest that runs past it is
  waited out in the next passes (they return at once), so the worker never sleeps longer.
- The service busy (429/503) or down is waited for, not counted.
- An answer that cannot be used counts; three make gave_up.
"""
import logging
import time
from datetime import datetime, timedelta
from itertools import groupby

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from library import chunks, embeddings, vectors
from library.models import Document, Passage, PassageChunk

from .models import StageRun

log = logging.getLogger('pmserver.embed')

# A hung service costs the worker the request's timeout (60 s) each try, so try seldom.
DOWN_WAIT = timedelta(minutes=10)
BUSY_WAIT = timedelta(seconds=60)

# When the next request may go (time.monotonic): the rest after the last one. One worker process.
_resume_at = 0.0
_clock = time.monotonic
_sleep = time.sleep


def _rest_left() -> float:
    return max(0.0, _resume_at - _clock())


def _rested(elapsed: float) -> None:
    global _resume_at
    _resume_at = _clock() + max(0.0, elapsed) * max(0.0, settings.PMSERVER_EMBED_REST)


def enabled() -> bool:
    return settings.PMSERVER_EMBED and embeddings.configured()


# ── queueing ────────────────────────────────────────────────────────────────

def enqueue(doc: Document, priority: int = StageRun.SYNC, *, force: bool = False) -> StageRun | None:
    """Embed the document (again): its text is new or changed. Nothing while the stage is
    off, unless `force` (the backfill queues for when it is turned on)."""
    if not (force or settings.PMSERVER_EMBED):
        return None
    run, created = StageRun.objects.get_or_create(document=doc, stage=StageRun.EMBED,
                                                  defaults={'priority': priority})
    if created:
        return run
    if run.state != StageRun.PENDING:
        run.state, run.attempts, run.error, run.next_check_at = StageRun.PENDING, 0, '', None
        run.priority = priority
        run.save(update_fields=['state', 'attempts', 'error', 'next_check_at', 'priority', 'updated_at'])
    elif priority < run.priority:
        run.priority = priority
        run.save(update_fields=['priority', 'updated_at'])
    return run


# ── the chunks of a document ────────────────────────────────────────────────

def plan(doc_id: int) -> list[dict]:
    """The chunks the document's text makes now: page, ord, start, end, text, hash."""
    rows = Passage.objects.filter(document_id=doc_id).order_by('page', 'id').values_list('page', 'text')
    out = []
    for page, group in groupby(rows, key=lambda r: r[0]):
        text = chunks.page_text([t for _, t in group])
        for ord_, (start, end) in enumerate(chunks.spans(text)):
            piece = text[start:end]
            out.append({'page': page, 'ord': ord_, 'start': start, 'end': end,
                        'text': piece, 'hash': chunks.text_hash(piece)})
    return out


def advance(doc_id: int, deadline: float) -> tuple[bool, int]:
    """Embed what the document still lacks, until `deadline` (time.monotonic) once something
    is done. Returns (finished, chunks embedded)."""
    tag = embeddings.model_tag()
    wanted = plan(doc_id)
    have = {(r.page, r.text_hash): r for r in PassageChunk.objects.filter(document_id=doc_id, model=tag)}
    need, seen = [], set(have)
    for c in wanted:
        key = (c['page'], c['hash'])
        if key not in seen:          # the same words twice on a page are one chunk
            seen.add(key)
            need.append(c)
    done = 0
    for i in range(0, len(need), settings.PMSERVER_EMBED_BATCH):
        if done and _clock() > deadline:
            return False, done
        rest = _rest_left()
        if rest:
            if _clock() + rest > deadline:
                return False, done
            _sleep(rest)
        batch = need[i:i + settings.PMSERVER_EMBED_BATCH]
        sent = _clock()
        try:
            vecs = embeddings.embed([c['text'] for c in batch])
        finally:
            _rested(_clock() - sent)
        if embeddings.last_tokens:
            _count_tokens(doc_id, len(batch), embeddings.last_tokens)
        with transaction.atomic():
            made = PassageChunk.objects.bulk_create([
                PassageChunk(document_id=doc_id, page=c['page'], ord=c['ord'], start=c['start'], end=c['end'],
                             text_hash=c['hash'], model=tag) for c in batch])
            vectors.store([(m.pk, v) for m, v in zip(made, vecs, strict=True)])
        done += len(batch)
    # Everything is embedded: drop what the text no longer has, and put the rest in place.
    keys = {(c['page'], c['hash']): c for c in wanted}
    with transaction.atomic():
        stale = PassageChunk.objects.filter(document_id=doc_id).filter(~Q(model=tag))
        stale.delete()
        kept, gone = [], []
        for row in PassageChunk.objects.filter(document_id=doc_id):
            c = keys.pop((row.page, row.text_hash), None)
            if c is None:
                gone.append(row.pk)
                continue
            if (row.ord, row.start, row.end) != (c['ord'], c['start'], c['end']):
                row.ord, row.start, row.end = c['ord'], c['start'], c['end']
                kept.append(row)
        PassageChunk.objects.filter(pk__in=gone).delete()
        PassageChunk.objects.bulk_update(kept, ['ord', 'start', 'end'], batch_size=500)
    return True, done


def _count_tokens(doc_id: int, n_chunks: int, tokens: int) -> None:
    """Real tokens a chunk, kept on the run (embed_backfill reports the mean): TARGET is an estimate."""
    run = StageRun.objects.filter(document_id=doc_id, stage=StageRun.EMBED).first()
    if run is not None:
        data = dict(run.data or {})
        data['chunks'] = data.get('chunks', 0) + n_chunks
        data['tokens'] = data.get('tokens', 0) + tokens
        StageRun.objects.filter(pk=run.pk).update(data=data)


# ── the worker's pass ───────────────────────────────────────────────────────

def run_pass(now: datetime | None = None) -> dict:
    if not enabled() or not vectors.ready():
        return {}
    deadline = _clock() + settings.PMSERVER_EMBED_PASS_SECONDS
    if _clock() + _rest_left() > deadline:      # still resting after the last request
        return {}
    now = now or timezone.now()
    counts = {'embedded': 0, 'done': 0}
    due = (StageRun.objects.filter(Q(next_check_at__isnull=True) | Q(next_check_at__lte=now),
                                   stage=StageRun.EMBED, state=StageRun.PENDING)
           .order_by('priority', 'id'))
    for run in due[:200]:
        try:
            finished, n = advance(run.document_id, deadline)
        except embeddings.Busy as exc:
            wait = timedelta(seconds=exc.retry_after) if exc.retry_after else BUSY_WAIT
            _later(run, now, wait, str(exc))
            break
        except embeddings.Down as exc:
            _later(run, now, DOWN_WAIT, str(exc))
            log.info('embed: the service is away: %s', str(exc)[:200])
            break
        except embeddings.Wrong as exc:
            _wrong(run, str(exc))
            continue
        counts['embedded'] += n
        if finished:
            run.state, run.error, run.attempts, run.next_check_at = StageRun.DONE, '', 0, None
            run.save(update_fields=['state', 'error', 'attempts', 'next_check_at', 'updated_at'])
            counts['done'] += 1
        if _clock() > deadline or (not finished and _rest_left()):
            break
    return counts


def _later(run: StageRun, now: datetime, wait: timedelta, error: str) -> None:
    run.next_check_at, run.error = now + wait, error[:2000]
    run.save(update_fields=['next_check_at', 'error', 'updated_at'])


def _wrong(run: StageRun, error: str) -> None:
    run.attempts += 1
    run.error = error[:2000]
    run.next_check_at = None
    run.state = StageRun.GAVE_UP if run.attempts >= StageRun.MAX_ATTEMPTS else StageRun.PENDING
    run.save(update_fields=['attempts', 'error', 'next_check_at', 'state', 'updated_at'])
    log.warning('embed doc %s: %s', run.document_id, error[:300])
