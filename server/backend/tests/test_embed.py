"""Embeddings: chunks, the embed stage, meaning search and the MCP tools (devlog 20261225_P01)."""
import zlib

import pytest
from django.core.management import call_command
from django.db import connection

from assistant import tools
from library import chunks, embeddings, search, vectors
from library.models import PassageChunk
from pipeline import embed_stage, ocr_stage
from pipeline.models import StageRun

from .test_search import doc_with

DIM = 16
# Words that mean the same go to the same dimension: what a real model does, in small.
CONCEPTS = {'trilobite': 0, 'trilobites': 0, 'arthropod': 0, 'arthropods': 0,
            'boring': 1, 'borings': 1, 'drill': 1, 'drilled': 1, 'holes': 1,
            'brachiopod': 2, 'brachiopods': 2, 'shells': 2, 'lamp': 2}


def fake_vector(text: str) -> list[float]:
    vec = [0.0] * DIM
    for word in text.lower().replace('.', ' ').split():
        dim = CONCEPTS.get(word, 3 + zlib.crc32(word.encode()) % (DIM - 3))
        vec[dim] += 3.0 if word in CONCEPTS else 0.2
    return vec if any(vec) else [1.0] + [0.0] * (DIM - 1)


class FakeService:
    """POST /v1/embeddings: records each call's inputs; `status`/`dims` make it misbehave."""

    def __init__(self):
        self.calls, self.status, self.dims, self.retry_after = [], 200, DIM, None

    def __call__(self, url, body, timeout):
        assert url.endswith('/v1/embeddings') and body['dimensions'] == DIM
        self.calls.append(list(body['input']))
        self.bodies = getattr(self, 'bodies', []) + [body]
        service = self

        class Resp:
            status_code = service.status
            headers = {'Retry-After': str(service.retry_after)} if service.retry_after else {}
            text = 'busy'

            @staticmethod
            def json():
                return {'data': [{'index': i, 'embedding': (fake_vector(t) + [0.0] * DIM)[:service.dims]}
                                 for i, t in enumerate(body['input'])],
                        'usage': {'prompt_tokens': 7 * len(body['input'])}}
        return Resp()


@pytest.fixture
def service(settings, monkeypatch):
    settings.PMSERVER_EMBED_URL = 'http://ocrserver:8001'
    settings.PMSERVER_EMBED = True
    settings.PMSERVER_EMBED_DIM = DIM
    settings.PMSERVER_EMBED_MODEL = 'test-embed'
    settings.PMSERVER_EMBED_QUERY_INSTRUCTION = ''
    settings.PMSERVER_EMBED_REST = 0.0
    monkeypatch.setattr(embed_stage, '_resume_at', 0.0)
    fake = FakeService()
    monkeypatch.setattr(embeddings, '_post', fake)
    if connection.vendor == 'postgresql':      # pgvector: what manage.py embed_schema makes
        from library.vectors import postgres
        postgres.ensure_schema(index=True)
    return fake


def run_all():
    total = {'embedded': 0, 'done': 0}
    for _ in range(10):
        counts = embed_stage.run_pass()
        if not counts or not any(counts.values()):
            break
        for k in total:
            total[k] += counts[k]
    return total


# ── chunks ──────────────────────────────────────────────────────────────────

def test_spans_cover_the_text_overlap_and_end_at_sentences():
    text = ' '.join(f'Sentence {i} is about the trilobites of Korea.' for i in range(400))
    spans = chunks.spans(text)
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    for (a0, a1), (b0, b1) in zip(spans, spans[1:], strict=False):
        assert b0 < a1 < b1                      # overlapping, moving on
        assert text[a0:a1].endswith('.')         # cut at a sentence's end
    assert chunks.spans('') == [] and chunks.spans('just a few words') == [(0, 16)]
    hangul = '삼엽충' * 500
    assert all(b - a <= chunks.TARGET for a, b in chunks.spans(hangul))   # a character a token


# ── the stage ───────────────────────────────────────────────────────────────

def test_the_stage_is_off_unless_asked(data_dir, users, api, settings):
    settings.PMSERVER_EMBED_URL = 'http://ocrserver:8001'
    settings.PMSERVER_EMBED = False
    doc_with(api, 'alice', 'off', ['trilobites everywhere'])
    assert not StageRun.objects.filter(stage=StageRun.EMBED).exists()
    assert embed_stage.run_pass() == {}


def test_embeds_a_document_and_sends_only_changed_words_again(data_dir, users, api, service):
    pages = ['Trilobite borings in a Cambrian shale. ' * 5, 'Brachiopod shells on page two. ' * 5]
    doc = doc_with(api, 'alice', 'emb', pages)
    run = StageRun.objects.get(document=doc, stage=StageRun.EMBED)
    assert run.state == StageRun.PENDING
    assert run_all() == {'embedded': 2, 'done': 1}
    run.refresh_from_db()
    assert run.state == StageRun.DONE
    rows = list(PassageChunk.objects.filter(document=doc).order_by('page'))
    assert [r.page for r in rows] == [1, 2] and {r.model for r in rows} == {embeddings.model_tag()}
    assert len(vectors.of_document(doc.pk)) == 2 and len(vectors.of_document(doc.pk, 2)) == 1
    # The second page is corrected: only it goes back to the service; the first keeps its vector.
    first = rows[0].pk
    service.calls.clear()
    ocr_stage.rebuild_passages(doc, {'pages': [{'page': 0, 'markdown': pages[0]},
                                               {'page': 1, 'markdown': 'Brachiopod valves, corrected. ' * 5}]})
    run.refresh_from_db()
    assert run.state == StageRun.PENDING
    assert run_all() == {'embedded': 1, 'done': 1}
    assert service.calls == [['Brachiopod valves, corrected. ' * 4 + 'Brachiopod valves, corrected.']]
    assert PassageChunk.objects.filter(document=doc).count() == 2
    assert PassageChunk.objects.filter(pk=first).exists()


def test_a_new_model_embeds_everything_again(data_dir, users, api, service, settings):
    doc = doc_with(api, 'alice', 'model', ['Trilobite borings. ' * 5])
    run_all()
    settings.PMSERVER_EMBED_MODEL = 'test-embed-2'
    call_command('embed_backfill', '--execute', stdout=open('/dev/null', 'w'))
    assert run_all()['done'] == 1
    assert set(PassageChunk.objects.filter(document=doc).values_list('model', flat=True)) == {embeddings.model_tag()}


def test_busy_is_waited_for_and_a_wrong_answer_counts(data_dir, users, api, service):
    doc = doc_with(api, 'alice', 'busy', ['Trilobite borings. ' * 5])
    run = StageRun.objects.get(document=doc, stage=StageRun.EMBED)
    service.status, service.retry_after = 503, 30
    assert embed_stage.run_pass() == {'embedded': 0, 'done': 0}
    run.refresh_from_db()
    assert run.state == StageRun.PENDING and run.attempts == 0 and run.next_check_at is not None
    assert embed_stage.run_pass() == {'embedded': 0, 'done': 0}    # not due yet: nothing sent
    assert len(service.calls) == 1
    StageRun.objects.filter(pk=run.pk).update(next_check_at=None)
    service.status, service.dims = 200, DIM - 1
    embed_stage.run_pass()
    run.refresh_from_db()
    assert run.attempts == 1 and 'dimensions' in run.error and not PassageChunk.objects.filter(document=doc).exists()


def test_backfill_queues_what_has_no_vectors(data_dir, users, api, settings, service):
    settings.PMSERVER_EMBED = False
    a = doc_with(api, 'alice', 'bf1', ['Trilobite borings. ' * 5])
    doc_with(api, 'alice', 'bf2', ['Brachiopod shells. ' * 5])
    assert not StageRun.objects.filter(stage=StageRun.EMBED).exists()
    call_command('embed_backfill', stdout=open('/dev/null', 'w'))             # a dry run queues nothing
    assert not StageRun.objects.filter(stage=StageRun.EMBED).exists()
    call_command('embed_backfill', '--execute', '--limit', '1', stdout=open('/dev/null', 'w'))
    assert list(StageRun.objects.filter(stage=StageRun.EMBED).values_list('document_id', 'priority')) == [(a.pk, StageRun.BACKFILL)]


# ── search ──────────────────────────────────────────────────────────────────

@pytest.fixture
def library(data_dir, users, api, service):
    bored = doc_with(api, 'alice', 'bored', ['Trilobite borings: round holes made by a predator. ' * 3],
                     title='Predation on Cambrian faunas')
    shells = doc_with(api, 'bob', 'shells', ['Brachiopod shells from the Ordovician of Korea. ' * 3])
    run_all()
    return bored, shells


def found(user, q, **kw):
    return [r['document'].pk for r in search.search(user, q, **kw)]


def test_meaning_finds_what_the_words_do_not(library, users):
    bored, shells = library
    alice = users[0]
    assert found(alice, 'arthropod drill', mode='text') == []
    assert found(alice, 'arthropod drill', mode='semantic')[0] == bored.pk
    assert found(alice, 'arthropod drill', mode='hybrid')[0] == bored.pk
    hit = search.search(alice, 'arthropod drill', mode='hybrid')[0]
    assert hit['matches'][0]['via'] == 'meaning' and 'Trilobite borings' in hit['matches'][0]['snippet']
    # By words and by meaning, the word match is shown first.
    both = search.search(alice, 'brachiopod', mode='hybrid')[0]
    assert both['document'].pk == shells.pk and both['matches'][0]['via'] == 'words'


def test_without_a_question_vector_every_mode_is_text(library, users, service, settings):
    alice = users[0]
    service.status = 503
    assert found(alice, 'brachiopod', mode='semantic') == [library[1].pk]
    settings.PMSERVER_EMBED_URL = ''
    assert found(alice, 'arthropod drill', mode='hybrid') == []
    assert search.semantic_ready() is False


def test_the_default_mode_is_the_setting(library, users, settings):
    settings.PMSERVER_SEARCH_MODE = 'text'
    assert found(users[0], 'arthropod drill') == []
    settings.PMSERVER_SEARCH_MODE = 'hybrid'
    assert found(users[0], 'arthropod drill')[0] == library[0].pk


def test_similar_papers(library, users):
    bored, shells = library
    near = search.similar(users[0], shells)
    assert [r['document'].pk for r in near][:1] == [bored.pk] and near[0]['matches'][0]['via'] == 'meaning'
    assert search.similar(users[0], shells, page=9) is None


# ── MCP ─────────────────────────────────────────────────────────────────────

def test_mcp_search_mode_and_similar(library, users):
    bored, shells = library
    ctx = tools.Context(user=users[0], url=lambda path: 'http://testserver' + path)
    out = tools.call(ctx, 'search', {'query': 'arthropod drill', 'mode': 'semantic'})
    assert out['results'][0]['doc_id'] == bored.pk and out['results'][0]['hits'][0]['via'] == 'meaning'
    with pytest.raises(tools.ToolError):
        tools.call(ctx, 'search', {'query': 'x', 'mode': 'vibes'})
    assert 'similar' in [t['name'] for t in tools.catalogue()]
    near = tools.call(ctx, 'similar', {'doc_id': shells.pk})
    assert near['results'][0]['doc_id'] == bored.pk


def test_mcp_has_no_similar_without_embeddings(data_dir, users, settings):
    settings.PMSERVER_EMBED_URL = ''
    assert 'similar' not in [t['name'] for t in tools.catalogue()]


def test_passages_wait_behind_questions_and_tokens_are_counted(library, users, service):
    bored, _ = library
    assert all(b.get('priority') == embeddings.BACKFILL_PRIORITY for b in service.bodies)   # the backfill
    search.search(users[0], 'arthropod drill', mode='semantic')
    assert 'priority' not in service.bodies[-1]                                              # a question
    run = StageRun.objects.get(document=bored, stage=StageRun.EMBED)
    assert run.data == {'chunks': 1, 'tokens': 7}


def test_the_key_goes_as_a_bearer_token(settings, monkeypatch):
    seen = {}

    def post(url, json, timeout, headers):
        seen['headers'] = headers
        raise embeddings.requests.ConnectionError('no')
    monkeypatch.setattr(embeddings.requests, 'post', post)
    settings.PMSERVER_EMBED_URL, settings.PMSERVER_EMBED_API_KEY = 'http://x', 'k3y'
    with pytest.raises(embeddings.Down):
        embeddings.embed(['a'])
    assert seen['headers'] == {'Authorization': 'Bearer k3y'}


def test_the_backfill_rests_between_requests(data_dir, users, api, service, settings, monkeypatch):
    """Each request is followed by a rest of REST × its time; a rest past the pass ends the pass."""
    clock = {'t': 1000.0}
    slept = []
    monkeypatch.setattr(embed_stage, '_clock', lambda: clock['t'])
    monkeypatch.setattr(embed_stage, '_sleep', lambda s: (slept.append(s), clock.__setitem__('t', clock['t'] + s)))
    real = embeddings._post

    def slow(url, body, timeout):          # every request takes 4 s of GPU
        clock['t'] += 4.0
        return real(url, body, timeout)
    monkeypatch.setattr(embeddings, '_post', slow)
    settings.PMSERVER_EMBED_BATCH = 1
    settings.PMSERVER_EMBED_REST = 1.5
    settings.PMSERVER_EMBED_PASS_SECONDS = 18
    doc = doc_with(api, 'alice', 'rest', [f'Trilobite page {i}. ' * 5 for i in range(6)])
    counts = embed_stage.run_pass()
    # 4 s request, 6 s rest, 4 s request; the next rest would end past the 18 s pass.
    assert counts == {'embedded': 2, 'done': 0} and slept == [6.0]
    # The next pass waits out the rest left, then goes on the same way.
    assert embed_stage.run_pass() == {'embedded': 2, 'done': 0} and slept == [6.0, 6.0, 6.0]
    # A rest longer than a pass: the pass returns at once, without sleeping.
    settings.PMSERVER_EMBED_REST = 10.0
    embed_stage._rested(4.0)
    assert embed_stage.run_pass() == {} and len(slept) == 3
    settings.PMSERVER_EMBED_REST = 0.0
    clock['t'] += 100
    while StageRun.objects.get(document=doc, stage=StageRun.EMBED).state != StageRun.DONE:
        embed_stage.run_pass()
    assert len(service.calls) == 6


def test_a_run_without_spaces_is_cut_into_chunks():
    """A table squashed into one 'word' (12,000 characters) once made an 8,193-token chunk."""
    text = 'Intro words. ' + 'x1|' * 4000 + ' end.'
    spans = chunks.spans(text)
    assert len(spans) > 5 and spans[-1][1] == len(text)
    assert all(b - a <= chunks.TARGET * 4 + chunks.MAX_WORD for a, b in spans)


def test_passages_ask_vllm_to_truncate(data_dir, users, api, service, settings):
    settings.PMSERVER_EMBED_MAX_TOKENS = 2000
    embeddings.embed(['one'])
    assert service.bodies[-1]['truncate_prompt_tokens'] == 2000
    settings.PMSERVER_EMBED_MAX_TOKENS = 0
    embeddings.embed(['two'])
    assert 'truncate_prompt_tokens' not in service.bodies[-1]


# ── the reading text (devlog 180) ───────────────────────────────────────────

LAYOUT_PAGE = '\n'.join([
    '<div data-bbox="110 141 137 152" data-label="Page-Header">580</div>',
    '<div data-bbox="331 141 653 152" data-label="Page-Header">C. R. Palevol 2 (2003) 577&ndash;585</div>',
    '<div data-bbox="110 167 469 182" data-label="Section-Header"><h2>2. The visual complex</h2></div>',
    '<div data-bbox="110 196 491 400" data-label="Text"><p>Each <i>calcite</i> lens is separate &amp; large.</p></div>',
    '<div data-bbox="100 400 900 700" data-label="Figure"><img alt="Figure 4: Possible predatory holes in Cloudina."/>'
    '<div style="border:1px">pastiche</div></div>',
    '<div data-bbox="110 700 469 720" data-label="Section-Header"><h2>References</h2></div>',
    '<div data-bbox="110 720 491 900" data-label="List-Group"><p>Clarkson, E. N. K., 1975. The evolution of the eye.</p>'
    '<p>Fortey, R. A., 1985: Pelagic trilobites.</p></div>',
    '<div data-bbox="110 900 491 940" data-label="Bibliography"><p>Zhao, Y. 2001. Borings.</p></div>',
])


def test_the_reading_text_has_no_layout_running_heads_or_references():
    text = chunks.page_text([LAYOUT_PAGE])
    assert text == ('2. The visual complex\n\nEach calcite lens is separate & large.\n\n'
                    'Figure 4: Possible predatory holes in Cloudina.')
    # a core log the OCR calls a figure keeps its sentences, not its cells
    log = ('<div data-bbox="1 1 9 9" data-label="Figure"><table><tr><td>1.0</td><td>SY 4/1</td></tr></table>'
           '<p>NANNOFOSSIL CHALK, very light gray, with thin green laminae.</p></div>')
    assert chunks.page_text([log]) == 'NANNOFOSSIL CHALK, very light gray, with thin green laminae.'


def test_a_reference_list_without_a_heading_is_left_out_but_prose_stays():
    refs = '\n'.join(f'<p>Author{i}, A. B., 19{50 + i}. A paper about trilobites. J. Pal. {i}: 1-10.</p>' for i in range(6))
    page = (f'<div data-bbox="1 1 9 9" data-label="Text">{refs}</div>'
            '<div data-bbox="1 1 9 9" data-label="Text"><p>The trilobites of the Taebaek Group are described here.</p></div>')
    assert chunks.page_text([page]) == 'The trilobites of the Taebaek Group are described here.'
    # plain markdown (older OCR): the heading starts the references, the next heading ends them
    md = ('## Results\n\nCalcite lenses were found.\n\n## References\n\n'
          'Smith, J., 2001. Eyes. Nature 1: 2.\n\n## Appendix\n\nThe specimens are kept in Seoul.')
    assert chunks.page_text([md]) == 'Results\n\nCalcite lenses were found.\n\nAppendix\n\nThe specimens are kept in Seoul.'
    # a page carried over from the list, one reference a paragraph and no heading
    carried = '\n\n'.join(f'Author{i}, A., 19{60 + i}. Title {i}. Journal {i}: 1-2.' for i in range(8))
    assert chunks.page_text([carried]) == ''
    # names cited with their author and year are not a list of works (devlog 189): a synonymy …
    synonymy = '\n'.join(['1860. Bellerophon contortus Eichwald, p. 1072, pl. 41, fig. 3.',
                          '1897. Megalomphala contorta; Ulrich in Ulrich & Scofield, p. 850.',
                          '1925. Megalomphala contorta; Koken & Perner, p. 67, pl. 25, figs 4, 5.'])
    assert chunks.page_text([synonymy]) == synonymy
    # … and the Treatise's diagnoses
    genera = '\n'.join(f'{g} BODE, 1953, p. {n} [*E. latus; OD]. Little-known genus.'
                       for n, g in enumerate(['Elatogomphus', 'Lithogomphus', 'Necrogomphus'], 58))
    assert chunks.page_text([genera]) == genera
    # nor are paragraphs that open with a citation
    prose = '\n\n'.join(f'{who} (19{n}) also made an attempt to show that stromatoporoids are algae.'
                        for n, who in enumerate(['Hickson', 'Parks', 'Dehorne', 'Steiner'], 31))
    assert chunks.page_text([prose]) == prose
    # an author's own list, the year first, still is one
    works = '\n'.join(f'19{20 + i}. Some Ordovician trilobites. Bulletin of the Museum {i}: 1-50.' for i in range(4))
    assert chunks.page_text([works]) == ''
    # numbered sections are not references
    assert chunks.page_text(['1. Introduction\n2. Methods\n3. Results']) == '1. Introduction\n2. Methods\n3. Results'


def test_a_new_text_version_embeds_everything_again(data_dir, users, api, service, monkeypatch):
    doc = doc_with(api, 'alice', 'tv', ['Trilobite borings. ' * 5])
    run_all()
    old = embeddings.model_tag()
    monkeypatch.setattr(chunks, 'TEXT_VERSION', chunks.TEXT_VERSION + 1)
    out = open('/dev/null', 'w')
    call_command('embed_backfill', '--drop-stale', stdout=out)                 # a dry run drops nothing
    assert PassageChunk.objects.filter(document=doc, model=old).exists()
    call_command('embed_backfill', '--drop-stale', '--execute', stdout=out)
    assert not PassageChunk.objects.filter(document=doc).exists()
    assert StageRun.objects.get(document=doc, stage=StageRun.EMBED).state == StageRun.PENDING
    run_all()
    assert {r.model for r in PassageChunk.objects.filter(document=doc)} == {embeddings.model_tag()} != {old}


def test_documents_cut_otherwise_are_queued_and_only_the_new_chunks_sent(data_dir, users, api, service, monkeypatch):
    same = doc_with(api, 'alice', 'same', ['Trilobite borings are round. ' * 3])
    other = doc_with(api, 'alice', 'other', ['Brachiopod shells. ' * 3, 'LEFT OUT before.'])
    read = chunks.page_text
    with monkeypatch.context() as m:
        m.setattr(chunks, 'page_text', lambda p: '' if 'LEFT OUT' in p[0] else read(p))
        run_all()
    sent = len(service.calls)
    call_command('embed_backfill', '--changed', stdout=open('/dev/null', 'w'))          # a dry run queues nothing
    assert not StageRun.objects.filter(stage=StageRun.EMBED, state=StageRun.PENDING).exists()
    call_command('embed_backfill', '--changed', '--execute', stdout=open('/dev/null', 'w'))
    assert [r.document_id for r in StageRun.objects.filter(stage=StageRun.EMBED, state=StageRun.PENDING)] == [other.pk]
    run_all()
    assert service.calls[sent:] == [['LEFT OUT before.']]
    assert PassageChunk.objects.filter(document=same).count() == 1
