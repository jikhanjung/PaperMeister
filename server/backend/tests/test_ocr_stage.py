"""The OCR stage (pipeline/ocr_stage.py) against a fake wrapper."""
from datetime import timedelta

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from library import blobs
from library.models import Document, Passage
from papermeister import ocr
from pipeline import ocr_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256

TEXT = 'Trilobites from the Cambrian of Antarctica ' * 3


class FakeWrapper:
    """Jobs by id; `answer` decides each finished job; `down` makes every call fail."""

    def __init__(self):
        self.jobs, self.submitted, self.down = {}, [], False
        self.answer = lambda n: {'status': 'done', 'total_pages': 2, 'done_pages': 2,
                                 'pages': [{'page': 0, 'status': 'ok', 'markdown': TEXT},
                                           {'page': 1, 'status': 'ok', 'markdown': TEXT + 'page two'}]}

    def submit(self, path, force=False):
        if self.down:
            raise requests.ConnectionError('wrapper down')
        job = f'job{len(self.submitted)}'
        self.submitted.append(path)
        self.jobs[job] = {'status': 'processing'}
        return job, 2, False

    def poll(self, job_id):
        if self.down:
            raise requests.ConnectionError('wrapper down')
        if job_id not in self.jobs:
            resp = requests.Response()
            resp.status_code = 404
            raise requests.HTTPError('404', response=resp)
        return self.jobs[job_id]

    def finish(self):
        for n, job in enumerate(self.jobs):
            if self.jobs[job]['status'] == 'processing':
                self.jobs[job] = self.answer(n)


@pytest.fixture
def wrapper(settings, monkeypatch):
    settings.PMSERVER_OCR_WRAPPER_URL = 'http://wrapper:8080'
    settings.PMSERVER_OCR_MAX_JOBS = 2
    fake = FakeWrapper()
    monkeypatch.setattr(ocr, 'wrapper_submit', fake.submit)
    monkeypatch.setattr(ocr, 'wrapper_poll', fake.poll)
    yield fake
    ocr.reset_config()


def upload(api, user, data, name='a.pdf'):
    r = api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(name, data, 'application/pdf')})
    assert r.status_code in (200, 201), r.content
    return Document.objects.get(sha256=sha256(data))


def later(minutes=1):
    return timezone.now() + timedelta(minutes=minutes)


def test_a_new_document_is_queued_by_how_it_came(data_dir, users, api):
    up = upload(api, 'alice', make_pdf(1, 'up'))
    assert StageRun.objects.get(document=up).priority == StageRun.UPLOAD
    data = make_pdf(1, 'put')
    api('alice').put(f'/api/v1/blobs/{sha256(data)}', data)
    assert StageRun.objects.get(document__sha256=sha256(data)).priority == StageRun.SYNC


def test_submit_poll_collect_makes_json_passages_and_a_searchable_document(data_dir, users, api, wrapper):
    docs = [upload(api, 'alice', make_pdf(2, f'd{i}')) for i in range(3)]
    assert ocr_stage.run_pass() == {'collected': 0, 'submitted': 2}      # the share: two out at once
    assert len(wrapper.submitted) == 2
    assert ocr_stage.run_pass(later()) == {'collected': 0, 'submitted': 0}  # still processing
    wrapper.finish()
    counts = ocr_stage.run_pass(later(2))
    assert counts == {'collected': 2, 'submitted': 1}

    d = Document.objects.get(pk=docs[0].pk)
    assert d.ocr_state == 'done'
    raw = ocr_stage.load_json(d)
    assert raw['total_pages'] == 2 and [p['page'] for p in raw['pages']] == [0, 1]
    assert list(Passage.objects.filter(document=d).values_list('page', flat=True)) == [1, 2]
    hits = api('alice').get('/api/v1/search', {'q': 'antarctica'}).json()
    assert {r['document']['sha256'] for r in hits['results']} == {docs[0].sha256, docs[1].sha256}
    assert '**Antarctica**' in hits['results'][0]['matches'][0]['snippet']


def test_a_restarted_worker_collects_what_was_submitted(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(1, 'r'))
    ocr_stage.run_pass()
    ocr.reset_config()                       # "the worker restarted": only the DB remembers
    wrapper.finish()
    ocr_stage.run_pass(later())
    assert len(wrapper.submitted) == 1 and Document.objects.get(pk=doc.pk).ocr_state == 'done'


def test_a_wrapper_that_is_down_is_waited_for_not_counted(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(1, 'w'))
    wrapper.down = True
    assert ocr_stage.run_pass() == {'collected': 0, 'submitted': 0}
    run = StageRun.objects.get(document=doc)
    assert (run.state, run.attempts) == ('pending', 0) and 'unreachable' in run.error
    assert ocr_stage.run_pass(later(1)) == {'collected': 0, 'submitted': 0}   # waits DOWN_WAIT
    wrapper.down = False
    ocr_stage.run_pass(later(3))
    wrapper.down = True
    ocr_stage.run_pass(later(4))             # poll fails: still submitted, no attempt
    run.refresh_from_db()
    assert (run.state, run.attempts) == ('submitted', 0)


def test_the_restart_page_of_the_wrapper_is_waited_for(data_dir, users, api, wrapper, monkeypatch):
    """HTTP 200 and an HTML page, while ocrserver restarts (2026-12-16): the worker died of it."""
    def page(*args, **kw):
        raise ocr.WrapperReplyNotJSON('not JSON')

    doc = upload(api, 'alice', make_pdf(1, 'r'))
    with monkeypatch.context() as m:
        m.setattr(ocr, 'wrapper_submit', page)
        assert ocr_stage.run_pass() == {'collected': 0, 'submitted': 0}
    ocr_stage.run_pass(later(3))
    with monkeypatch.context() as m:
        m.setattr(ocr, 'wrapper_poll', page)
        assert ocr_stage.run_pass(later(4)) == {'collected': 0, 'submitted': 0}
    run = StageRun.objects.get(document=doc)
    assert (run.state, run.attempts) == ('submitted', 0)


def test_wrong_answers_count_and_three_give_up(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(1, 'f'))
    wrapper.answer = lambda n: {'status': 'done_with_errors', 'total_pages': 10, 'done_pages': 2,
                                'pages': [{'page': 0, 'status': 'ok', 'markdown': TEXT}]}
    t = timezone.now()
    for i in range(3):
        ocr_stage.run_pass(t + timedelta(minutes=10 * i))
        wrapper.finish()
        ocr_stage.run_pass(t + timedelta(minutes=10 * i + 1))
    run = StageRun.objects.get(document=doc)
    assert (run.state, run.attempts) == ('gave_up', 3) and '1 of 10 pages' in run.error     # only the pages that came back ok count
    assert Document.objects.get(pk=doc.pk).ocr_state == 'failed'
    assert not blobs.ocr_json_path(doc.sha256).exists() and not Passage.objects.exists()
    ocr_stage.run_pass(t + timedelta(hours=1))
    assert len(wrapper.submitted) == 3


def pages_ok(*ok, total=4):
    """A job that ended with only the 0-based pages `ok` read."""
    return {'status': 'done' if len(ok) == total else 'done_with_errors', 'total_pages': total, 'done_pages': len(ok),
            'pages': [{'page': n, 'status': 'ok', 'markdown': f'{TEXT} {n}'} if n in ok
                      else {'page': n, 'status': 'error', 'error': 'HTTP 502'} for n in range(total)]}


def answers(wrapper, *jobs):
    wrapper.answer = lambda n: jobs[n]


def rounds(wrapper, n, start=0):
    """Submit and collect `n` times, each far enough on that nothing is still waiting."""
    for i in range(start, start + n):
        ocr_stage.run_pass(later(20 * i))
        wrapper.finish()
        ocr_stage.run_pass(later(20 * i + 1))


def test_missing_pages_are_asked_for_again(data_dir, users, api, wrapper):
    """ocrserver restarted under a job and six pages were lost for good (2026-12-30)."""
    doc = upload(api, 'alice', make_pdf(4, 'm'))
    answers(wrapper, pages_ok(0, 1, 3), pages_ok(0, 1, 2, 3))
    rounds(wrapper, 1)
    run = StageRun.objects.get(document=doc, stage='ocr')
    assert (run.state, run.attempts, run.external_id) == ('pending', 0, '') and '1 of 4 pages missing ([3])' in run.error
    doc.refresh_from_db()
    assert doc.ocr_state == 'pending' and ocr_stage.load_json(doc) is None
    ocr_stage.run_pass(later(5))
    assert len(wrapper.submitted) == 1                       # not before SHORT_WAIT
    rounds(wrapper, 1, start=1)
    run.refresh_from_db()
    assert (run.state, run.error, run.data) == ('done', '', {})
    assert len(ocr_stage.load_json(doc)['pages']) == 4


def test_pages_that_never_load_do_not_hold_the_document(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(4, 'n'))
    answers(wrapper, *[pages_ok(0, 1, 3)] * 3)
    rounds(wrapper, 3)
    run = StageRun.objects.get(document=doc, stage='ocr')
    assert (run.state, run.attempts, run.data) == ('done', 0, {'missing_pages': [3]})
    assert len(wrapper.submitted) == 3 and len(ocr_stage.load_json(doc)['pages']) == 3


def test_an_answer_worse_than_an_earlier_one_is_not_taken(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(4, 'o'))
    answers(wrapper, pages_ok(0, 1, 3), pages_ok(0, 1), pages_ok(0, 1), pages_ok(0, 1, 3))
    rounds(wrapper, 3)
    run = StageRun.objects.get(document=doc, stage='ocr')
    assert (run.state, run.attempts) == ('submitted', 1)      # a wrong answer: counted, and sent again at once
    assert ocr_stage.load_json(doc) is None
    rounds(wrapper, 1, start=3)
    run.refresh_from_db()
    assert run.state == 'done' and run.data == {'missing_pages': [3]}


def test_a_forgotten_job_is_submitted_again_without_an_attempt(data_dir, users, api, wrapper):
    doc = upload(api, 'alice', make_pdf(1, 'g'))
    ocr_stage.run_pass()
    wrapper.jobs.clear()
    ocr_stage.run_pass(later())              # 404 on poll: back to pending, and out again in the same pass
    run = StageRun.objects.get(document=doc)
    assert (run.state, run.attempts, run.external_id) == ('submitted', 0, 'job1')
    assert len(wrapper.submitted) == 2


def test_what_cannot_succeed_fails_at_once(data_dir, users, api, wrapper, monkeypatch, settings):
    doc = upload(api, 'alice', make_pdf(1, 'big'))
    Document.objects.filter(pk=doc.pk).update(size=settings.PMSERVER_OCR_MAX_BYTES + 1)
    ocr_stage.run_pass()
    run = StageRun.objects.get(document=doc)
    assert run.state == 'failed' and run.error.startswith('too_large') and not wrapper.submitted


def test_an_upload_jumps_ahead_of_imports(data_dir, users, api, wrapper):
    old = [upload(api, 'alice', make_pdf(1, f'i{i}')) for i in range(3)]
    StageRun.objects.update(priority=StageRun.IMPORT)
    new = upload(api, 'bob', make_pdf(1, 'now'))
    ocr_stage.run_pass()
    assert wrapper.submitted[0].endswith(f'{new.sha256}.pdf')
    assert wrapper.submitted[1].endswith(f'{old[0].sha256}.pdf')


def test_the_stage_is_off_without_a_wrapper(data_dir, users, api, settings):
    settings.PMSERVER_OCR_WRAPPER_URL = ''
    upload(api, 'alice', make_pdf(1, 'off'))
    assert ocr_stage.run_pass() == {}
