"""The References stage (pipeline/refs_stage.py) and resolution (library/refs.py)."""
from concurrent.futures import Future

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile

from library import refs
from library.models import Document, Reference
from papermeister import biblio
from pipeline import ocr_stage, refs_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256

ENTRY = {'authors': [{'family': 'Lee', 'given': 'Ann'}], 'year': 1999, 'title': 'Cambrian agnostids of Antarctica',
         'container': 'Polar Research', 'volume': '12', 'pages': '1-20', 'type': 'article',
         'raw': 'Lee, A. 1999. Cambrian agnostids of Antarctica. Polar Research 12: 1-20.'}
OTHER = {'authors': ['Nobody'], 'year': 1900, 'title': 'A paper nobody holds', 'raw': 'Nobody 1900.'}


class InlineExecutor:
    """Runs the parse at once, so a pass starts and collects in one go."""

    def submit(self, fn, *args):
        fut = Future()
        try:
            fut.set_result(fn(*args))
        except Exception as exc:  # noqa: BLE001
            fut.set_exception(exc)
        return fut


class FakeParse:
    def __init__(self):
        self.result = ([ENTRY, OTHER], 'llm-qwen', 'qwen3-32b', True, biblio._no_skips())
        self.calls, self.alive = [], True

    def __call__(self, pages, **kw):
        self.calls.append(pages)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def parse(settings, monkeypatch):
    settings.PMSERVER_LLM_URL = 'http://ocrserver:8080'
    fake = FakeParse()
    monkeypatch.setattr(biblio, 'extract_references_from_pages', fake)
    monkeypatch.setattr(biblio, 'references_server_alive', lambda *a, **k: fake.alive)
    monkeypatch.setattr(refs_stage, 'EXECUTOR', InlineExecutor())
    monkeypatch.setattr(refs, 'SWEEP_EVERY', 0)
    settings.PMSERVER_REFS_MAX_JOBS = 1
    refs_stage._jobs.clear()
    refs.reset_cache()
    yield fake
    refs_stage._jobs.clear()


def put(api, user, tag, title='', text='Some body text of the paper. ' * 10):
    data = make_pdf(1, tag)
    api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf')})
    doc = Document.objects.get(sha256=sha256(data))
    raw = {'pages': [{'page': 0, 'markdown': text}]}
    ocr_stage.write_json(doc, raw)
    ocr_stage.save_passages(doc, raw, source='test')
    if title:
        Document.objects.filter(pk=doc.pk).update(title=title, year='1999', authors='Lee, Ann')
    StageRun.objects.filter(stage='info').delete()            # not under test here
    return Document.objects.get(pk=doc.pk)


def test_references_resolve_to_someone_elses_document(data_dir, users, api, parse):
    held = put(api, 'bob', 'held', title='Cambrian agnostids of Antarctica')   # bob's copy
    StageRun.objects.filter(document=held, stage='refs').update(state='done')
    citing = put(api, 'alice', 'citing')
    counts = refs_stage.run_pass()
    assert counts['done'] == 1 and counts['started'] == 1
    rows = list(Reference.objects.filter(citing=citing).order_by('order_index'))
    assert [r.title for r in rows] == [ENTRY['title'], OTHER['title']]
    assert (rows[0].resolved_id, rows[0].match_method) == (held.pk, 'title') and rows[1].resolved_id is None
    run = StageRun.objects.get(document=citing, stage='refs')
    assert (run.state, run.source) == ('done', 'qwen') and Document.objects.get(pk=citing.pk).refs_state == 'done'


def test_a_paper_never_cites_itself(data_dir, users, api, parse):
    doc = put(api, 'alice', 'self', title='Cambrian agnostids of Antarctica')
    refs_stage.run_pass()
    assert Reference.objects.get(citing=doc, order_index=0).resolved_id is None


def test_a_later_document_is_found_by_the_sweep(data_dir, users, api, parse):
    citing = put(api, 'alice', 'early')
    refs_stage.run_pass()
    assert Reference.objects.get(citing=citing, order_index=0).resolved_id is None
    held = put(api, 'bob', 'late', title='Cambrian agnostids of Antarctica')
    StageRun.objects.filter(document=held, stage='refs').update(state='done')
    assert refs_stage.run_pass()['swept'] == 1
    assert Reference.objects.get(citing=citing, order_index=0).resolved_id == held.pk
    assert refs_stage.run_pass()['swept'] == 0                   # nothing new: no sweep


def test_partial_is_saved_counted_and_retried_later(data_dir, users, api, parse):
    doc = put(api, 'alice', 'part')
    parse.result = ([OTHER], 'llm-qwen', 'qwen3-32b', False, {**biblio._no_skips(), 'timeout': 1, 'entries_lost': 4})
    assert refs_stage.run_pass()['partial'] == 1
    run = StageRun.objects.get(document=doc, stage='refs')
    assert (run.state, run.attempts) == ('pending', 1) and run.next_check_at and 'timeout x1' in run.error
    assert Reference.objects.filter(citing=doc).count() == 1          # shown meanwhile
    for _ in range(2):
        StageRun.objects.filter(pk=run.pk).update(next_check_at=None)
        refs_stage.run_pass()
    run.refresh_from_db()
    assert (run.state, run.attempts) == ('gave_up', 3) and Document.objects.get(pk=doc.pk).refs_state == 'done'


def test_partial_with_qwen_gone_is_not_counted_or_saved(data_dir, users, api, parse):
    doc = put(api, 'alice', 'gone')
    parse.result = ([OTHER], 'llm-qwen', 'qwen3-32b', False, {**biblio._no_skips(), 'timeout': 3})
    parse.alive = False
    refs_stage.run_pass()
    run = StageRun.objects.get(document=doc, stage='refs')
    assert (run.state, run.attempts) == ('pending', 0) and 'llm_down' in run.error
    assert not Reference.objects.filter(citing=doc).exists()


def test_a_connection_error_waits(data_dir, users, api, parse):
    doc = put(api, 'alice', 'conn')
    parse.result = requests.ConnectionError('refused')
    refs_stage.run_pass()
    run = StageRun.objects.get(document=doc, stage='refs')
    assert run.attempts == 0 and run.next_check_at is not None


def test_no_references_section_is_done_with_none(data_dir, users, api, parse):
    doc = put(api, 'alice', 'none')
    parse.result = ([], 'llm-qwen', 'qwen3-32b', True, biblio._no_skips())
    refs_stage.run_pass()
    assert StageRun.objects.get(document=doc, stage='refs').state == 'done'
    assert not Reference.objects.filter(citing=doc).exists()


def test_the_tab_and_the_api(data_dir, users, api, parse, client):
    held = put(api, 'bob', 'tabheld', title='Cambrian agnostids of Antarctica')
    StageRun.objects.filter(document=held, stage='refs').update(state='done')
    citing = put(api, 'alice', 'tabciting', title='A citing paper')
    refs_stage.run_pass()
    client.force_login(users[0])
    page = client.get(f'/d/{citing.sha256}?tab=refs').content.decode()
    assert '<a href="?tab=metadata" class="">Metadata</a>' in page      # the tab bar is intact
    assert '<a href="?tab=refs" class="on">References</a>' in page
    assert '인용한 것 · 2' in page and 'Lee, Ann (1999)' in page and f'/d/{held.sha256}?tab=refs' in page
    back = client.get(f'/d/{held.sha256}?tab=refs').content.decode()
    assert '인용된 곳 · 서버의 문서 1' in back and 'A citing paper' in back
    data = api('alice').get(f'/api/v1/documents/{citing.sha256}/references').json()
    assert data['cites'][0]['document']['sha256'] == held.sha256 and data['cites'][1]['document'] is None
    assert api('bob').get(f'/api/v1/documents/{held.sha256}/references').json()['cited_by'][0]['title'] == \
        'A citing paper'


def test_sweeps_are_spaced(data_dir, users, api, parse, monkeypatch):
    monkeypatch.setattr(refs, 'SWEEP_EVERY', 3600)
    citing = put(api, 'alice', 'sp1')
    refs_stage.run_pass()                                       # the first sweep runs
    held = put(api, 'bob', 'sp2', title='Cambrian agnostids of Antarctica')
    StageRun.objects.filter(document=held, stage='refs').update(state='done')
    assert refs_stage.run_pass()['swept'] == 0                  # too soon for another
    assert Reference.objects.get(citing=citing, order_index=0).resolved_id is None


class HeldExecutor:
    """Parses that finish only when the test says so — as Qwen does, minutes later."""

    def __init__(self):
        self.futures = []

    def submit(self, fn, *args):
        fut = Future()
        fut.set_running_or_notify_cancel()
        self.futures.append((fut, fn, args))
        return fut

    def finish_all(self):
        for fut, fn, args in self.futures:
            if not fut.done():
                fut.set_result(fn(*args))


def test_several_papers_are_parsed_at_once(data_dir, users, api, parse, settings, monkeypatch):
    settings.PMSERVER_REFS_MAX_JOBS = 3
    held = HeldExecutor()
    monkeypatch.setattr(refs_stage, 'EXECUTOR', held)
    docs = [put(api, 'alice', f'm{i}') for i in range(4)]
    assert refs_stage.run_pass()['started'] == 3 and refs_stage.busy()
    assert refs_stage.run_pass()['started'] == 0                            # full: none twice, none more
    started = {fut_args[2][1] for fut_args in held.futures}
    assert len(started) == 3
    held.finish_all()
    counts = refs_stage.run_pass()
    assert counts['done'] == 3 and counts['started'] == 1                    # the fourth takes a freed place
    held.finish_all()
    assert refs_stage.run_pass()['done'] == 1 and not refs_stage.busy()
    assert {r.state for r in StageRun.objects.filter(stage='refs', document__in=docs)} == {'done'}
