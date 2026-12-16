"""The OCR review (pipeline/review_stage.py) against a fake wrapper that follows the contract."""
import copy
import json
from datetime import timedelta

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.utils import timezone

from library.models import Document, Figure, FigureEntry, OcrReviewItem, Passage, Reference
from papermeister import figure_panels, ocr
from papermeister.review_client import ReviewGone, ReviewRejected
from pipeline import figs_stage, ocr_stage, refs_stage, review_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256

TEXT = '<div data-label="Text" data-bbox="1 2 3 4"><p>Liostrocus from the Cambrian of Antarctica, with Redlichia.</p></div>'


class FakeReview:
    """Answers with its own corrected pages, as the wrapper does."""

    def __init__(self):
        self.jobs, self.sent, self.down, self.refuse = {}, [], False, False
        self.status, self.fixes = 'done', {'Liostrocus': 'Liostracus'}
        self.damage = lambda job: job
        self.waiting = {'paused_reason': None, 'progress': {'processing': 1}}

    def submit(self, path, raw, *, priority, profile, apply=True):
        if self.down:
            raise requests.ConnectionError('wrapper down')
        if self.refuse:
            raise ReviewRejected('HTTP 400 no')
        job = f'r{len(self.sent)}'
        self.sent.append({'priority': priority, 'profile': profile, 'raw': copy.deepcopy(raw), 'apply': apply})
        self.jobs[job] = self.answer(raw)
        return {'job_id': job, 'status': 'queued'}

    def answer(self, raw):
        out, items = copy.deepcopy(raw), []
        for page in out['pages']:
            shift = 0
            sent = page['markdown']
            for old, new in self.fixes.items():
                at = sent.find(old)
                if at < 0:
                    continue
                page['markdown'] = page['markdown'].replace(old, new, 1)
                items.append({'page': page['page'], 'offset': at, 'new_offset': at + shift, 'n': 1, 'bbox': [1, 2, 3, 4],
                              'old': old, 'cand': new, 'new': new, 'signal': 'consistency', 'italic': False,
                              'needs_opus': True, 'screen': 'B', 'screen_read': new, 'final': 'B', 'final_read': new,
                              'reread': False, 'label': 'cand', 'status': 'applied', 'cached': False})
                shift += len(new) - len(old)
        items.append({'page': 0, 'offset': sent.find('Redlichia'), 'old': 'Redlichia', 'cand': 'Redlichina',
                      'final': None, 'label': 'ocr', 'status': 'kept', 'new': None})
        review = {'review_version': 'j1/f1/default@1+paleo@1', 'items': items, 'cost_usd': 0.05, 'counts': {}}
        return {'status': 'done', 'review': review, 'ocr': {**out, 'review': review}}

    def poll(self, job_id):
        if self.down:
            raise requests.ConnectionError('wrapper down')
        if job_id not in self.jobs:
            raise ReviewGone(job_id)
        if self.status != 'done':
            return {'status': self.status, 'error': 'because', **self.waiting}
        return self.damage(copy.deepcopy(self.jobs[job_id]))


@pytest.fixture
def review(settings, monkeypatch):
    settings.PMSERVER_OCR_WRAPPER_URL = 'http://wrapper:8080'
    settings.PMSERVER_REVIEW = True
    fake = FakeReview()
    monkeypatch.setattr(review_stage, 'client', lambda: fake)
    monkeypatch.setattr(ocr, 'wrapper_submit', lambda path: ('ocr-job', 2, False))
    monkeypatch.setattr(ocr, 'wrapper_poll', lambda job: {
        'status': 'done', 'total_pages': 2,
        'pages': [{'page': i, 'status': 'ok', 'markdown': TEXT if i == 0 else '<p>' + 'page two. ' * 10 + '</p>'}
                  for i in range(2)]})
    yield fake
    ocr.reset_config()


def later(**kw):
    return timezone.now() + timedelta(**(kw or {'minutes': 1}))


def upload(api, tag):
    data = make_pdf(2, tag)
    api('alice').post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf')})
    return Document.objects.get(sha256=sha256(data))


def read(api, tag):
    """A document whose OCR has just come back."""
    doc = upload(api, tag)
    ocr_stage.run_pass()
    ocr_stage.run_pass(later())
    doc.refresh_from_db()
    return doc


def finished(api, settings, tag):
    """A document from before the review existed."""
    settings.PMSERVER_REVIEW = False
    doc = read(api, tag)
    settings.PMSERVER_REVIEW = True
    assert doc.ocr_state == 'done'
    StageRun.objects.filter(document=doc, stage__in=('info', 'refs', 'figs')).update(state='done')
    return doc


def run_of(doc, stage='review'):
    return StageRun.objects.get(document=doc, stage=stage)


def stages(doc):
    return set(StageRun.objects.filter(document=doc).values_list('stage', flat=True))


def test_a_new_document_becomes_searchable_with_its_corrected_text(data_dir, users, api, review):
    doc = read(api, 'new')
    assert doc.ocr_state == 'running' and stages(doc) == {'ocr', 'review'}
    assert not Passage.objects.exists() and run_of(doc, 'ocr').state == 'done'
    assert review_stage.run_pass()['submitted'] == 1
    assert (review.sent[0]['priority'], review.sent[0]['profile']) == ('high', 'paleo')
    assert review_stage.run_pass(later())['reviewed'] == 1
    doc.refresh_from_db()
    assert doc.ocr_state == 'done' and run_of(doc).data == {'version': 'j1/f1/default@1+paleo@1'}
    assert 'Liostracus' in Passage.objects.filter(document=doc).first().text
    assert stages(doc) == {'ocr', 'review', 'info', 'refs', 'figs'}
    assert 'held' not in run_of(doc, 'figs').data                    # the figures will read the corrected text
    raw = ocr_stage.load_json(doc)
    assert raw['review']['items'][0]['new'] == 'Liostracus' and len(figs_stage._backups(doc)) == 1
    rows = OcrReviewItem.objects.filter(document=doc).order_by('id')
    assert [(r.old, r.new, r.status, r.page) for r in rows] == [('Liostrocus', 'Liostracus', 'applied', 0),
                                                                ('Redlichia', '', 'kept', 0)]
    assert run_of(doc).state == 'done' and 'held_since' not in run_of(doc).data
    assert review_stage.run_pass(later(days=1)) == {'released': 0, 'reviewed': 0, 'submitted': 0}


def test_waiting_reviews_do_not_take_the_ocr_places(data_dir, users, api, review, settings):
    settings.PMSERVER_OCR_MAX_JOBS = 1
    read(api, 'a')
    upload(api, 'b')
    assert ocr_stage.run_pass(later())['submitted'] == 1


def test_off_is_as_before(data_dir, users, api, review, settings):
    settings.PMSERVER_REVIEW = False
    doc = read(api, 'off')
    assert doc.ocr_state == 'done' and 'review' not in stages(doc)


def test_turned_off_midway_lets_everything_go_on(data_dir, users, api, review, settings):
    doc = read(api, 'mid')
    settings.PMSERVER_REVIEW = False
    assert review_stage.run_pass()['released'] == 1
    doc.refresh_from_db()
    assert doc.ocr_state == 'done' and not review.sent


@pytest.mark.parametrize('state', ['queued', 'processing'])
def test_a_late_review_lets_the_document_go_and_comes_as_a_backfill(data_dir, users, api, review, state):
    doc = read(api, 'late')
    review.status = state
    review_stage.run_pass()
    review_stage.run_pass(later(hours=5))
    assert Document.objects.get(pk=doc.pk).ocr_state == 'running'
    assert review_stage.run_pass(later(hours=7))['released'] == 1
    doc.refresh_from_db()
    assert doc.ocr_state == 'done'
    assert 'Liostrocus' in Passage.objects.first().text
    run = run_of(doc)
    assert (run.state, run.priority) == ('submitted', StageRun.BACKFILL)       # the job out there is still good
    review.status = 'done'
    review_stage.run_pass(later(hours=8))
    assert 'Liostracus' in Passage.objects.first().text and len(review.sent) == 1


STOPPED = 'Claude login required'


@pytest.mark.parametrize('status, waiting, goes_on', [
    ('deferred', {'paused_reason': STOPPED, 'progress': {'queued': 1}}, True),
    ('processing', {'paused_reason': STOPPED, 'progress': {'done': 1, 'queued': 2}}, True),
    # Still to be screened, or being screened: it may come out needing no Claude.
    ('queued', {'paused_reason': STOPPED, 'progress': {'queued': 1}}, False),
    ('processing', {'paused_reason': STOPPED, 'progress': {'processing': 1}}, False),
    ('processing', {'paused_reason': None, 'progress': {'done': 1, 'queued': 2}}, False),
])
def test_a_stopped_claude_does_not_hold_new_documents(data_dir, users, api, review, status, waiting, goes_on):
    doc = read(api, 'stopped')
    review.status, review.waiting = status, waiting
    review_stage.run_pass()
    assert review_stage.run_pass(later())['released'] == int(goes_on)
    doc.refresh_from_db()
    assert doc.ocr_state == ('done' if goes_on else 'running')
    if goes_on:
        run = run_of(doc)
        assert (run.state, run.priority) == ('submitted', StageRun.BACKFILL) and STOPPED in run.error
        review.status = 'done'
        review_stage.run_pass(later(hours=1))                    # signed in again: the same job is taken
        assert 'Liostracus' in Passage.objects.first().text and len(review.sent) == 1


def test_a_wrapper_that_is_away_is_waited_for(data_dir, users, api, review):
    doc = read(api, 'away')
    review.down = True
    review_stage.run_pass()
    assert (run_of(doc).state, run_of(doc).attempts) == ('pending', 0)
    assert review_stage.run_pass(later(hours=7))['released'] == 1
    assert Document.objects.get(pk=doc.pk).ocr_state == 'done'


@pytest.mark.parametrize('status, state', [('failed', 'pending'), ('expired', 'pending'), ('cancelled', 'failed')])
def test_a_job_that_ends_without_a_review(data_dir, users, api, review, status, state):
    doc = read(api, status)
    review.status = status
    review_stage.run_pass()
    review_stage.run_pass(later())
    doc.refresh_from_db()
    assert doc.ocr_state == 'done'
    assert run_of(doc).state == state and 'because' in run_of(doc).error or status == 'cancelled'
    if state == 'pending':
        for hour in range(2, 20):
            review_stage.run_pass(later(hours=hour))
        assert (run_of(doc).state, run_of(doc).attempts) == ('gave_up', 3) and len(review.sent) == 3


def test_a_refused_request_is_final(data_dir, users, api, review):
    doc = read(api, 'refused')
    review.refuse = True
    review_stage.run_pass()
    assert run_of(doc).state == 'failed' and Document.objects.get(pk=doc.pk).ocr_state == 'done'


def test_a_reply_that_does_not_add_up_changes_nothing(data_dir, users, api, review):
    doc = read(api, 'odd')

    def damage(job):
        job['ocr']['pages'][1]['markdown'] += ' and more'
        return job
    review.damage = damage
    review_stage.run_pass()
    review_stage.run_pass(later())
    doc.refresh_from_db()
    assert doc.ocr_state == 'done' and 'not taken' in run_of(doc).error
    assert 'Liostrocus' in Passage.objects.first().text and 'review' not in ocr_stage.load_json(doc)


def test_a_forgotten_job_and_a_changed_text_are_asked_again(data_dir, users, api, review, settings):
    doc = finished(api, settings, 'again')
    review_stage.enqueue_backfill(doc)
    review_stage.run_pass()
    raw = ocr_stage.load_json(doc)
    raw['pages'][1]['markdown'] = '<p>' + 'corrected by hand. ' * 5 + '</p>'
    ocr_stage.write_json(doc, raw)
    review_stage.run_pass(later(hours=1))          # about the old text: not taken, and asked again at once
    assert len(review.sent) == 2 and 'review' not in ocr_stage.load_json(doc)
    review.jobs.clear()
    review_stage.run_pass(later(hours=2))
    assert len(review.sent) == 3
    review_stage.run_pass(later(hours=3))
    raw = ocr_stage.load_json(doc)
    assert 'corrected by hand' in raw['pages'][1]['markdown'] and 'Liostracus' in raw['pages'][0]['markdown']


def figure(doc, **kw):
    fig = Figure.objects.create(document=doc, file_hash=doc.sha256, page=1, bbox_page_1000='[0, 0, 500, 500]',
                                caption='Fig. 1. Liostrocus sp.', caption_page=0, caption_pages_json='[0]', **kw)
    for i, text in enumerate(('Liostrocus sp., cranidium', 'Redlichia')):
        FigureEntry.objects.create(figure=fig, order=i, label=str(i + 1), description=text)
    fig.panel_entries_digest = figure_panels.entries_digest(fig.ordered_entries())
    fig.save()
    return fig


def test_a_backfill_corrects_text_and_captions_and_parses_references_again(data_dir, users, api, review, settings,
                                                                           monkeypatch):
    from library.management.commands import review_revert
    monkeypatch.setattr(review_revert.os, 'geteuid', lambda: 1000)
    doc = finished(api, settings, 'back')
    fig, locked = figure(doc), figure(doc, caption_locked=True)
    call_command('review_backfill', limit=10)
    assert 'review' not in stages(doc)
    call_command('review_backfill', limit=10, execute=True)
    review_stage.run_pass()
    assert review.sent[0]['priority'] == 'backfill'
    review_stage.run_pass(later(minutes=6))
    doc.refresh_from_db()
    assert run_of(doc).data['version'].startswith('j1/') and 'Liostracus' in Passage.objects.first().text
    fig.refresh_from_db()
    locked.refresh_from_db()
    assert fig.caption == 'Fig. 1. Liostracus sp.' and locked.caption == 'Fig. 1. Liostrocus sp.'
    assert fig.ordered_entries()[0].description == 'Liostracus sp., cranidium'
    assert fig.panel_entries_digest == figure_panels.entries_digest(fig.ordered_entries())    # nothing to re-match
    assert (run_of(doc, 'refs').state, run_of(doc, 'refs').priority) == ('pending', StageRun.BACKFILL)
    assert run_of(doc, 'info').state == run_of(doc, 'figs').state == 'done' and 'held' in run_of(doc, 'figs').data

    call_command('review_revert', docs=str(doc.pk), execute=True)
    doc.refresh_from_db()
    fig.refresh_from_db()
    assert 'reverted' in run_of(doc).data and 'Liostrocus' in Passage.objects.first().text
    assert fig.caption == 'Fig. 1. Liostrocus sp.' and 'review' not in ocr_stage.load_json(doc)
    assert figs_stage.text_for(run_of(doc, 'figs')) == figs_stage.pages_of(doc)
    assert not OcrReviewItem.objects.exists()


def test_a_review_with_nothing_to_correct_only_leaves_its_record(data_dir, users, api, review, settings):
    doc = finished(api, settings, 'clean')
    review.fixes = {}
    review_stage.enqueue_backfill(doc)
    review_stage.run_pass()
    review_stage.run_pass(later(minutes=6))
    assert run_of(doc, 'refs').state == 'done' and figs_stage._backups(doc) == []
    assert ocr_stage.load_json(doc)['review']['items'] and OcrReviewItem.objects.count() == 1


def test_new_documents_go_past_a_full_backfill(data_dir, users, api, review, settings):
    settings.PMSERVER_REVIEW_MAX_JOBS = 1
    for tag in ('b1', 'b2'):
        review_stage.enqueue_backfill(finished(api, settings, tag))
    review.status = 'processing'
    review_stage.run_pass()
    read(api, 'fresh')
    review_stage.run_pass()
    assert [s['priority'] for s in review.sent] == ['backfill', 'high']


def test_the_command_previews_then_writes(data_dir, users, api, review, settings, monkeypatch, capsys):
    from library.management.commands import review_ocr
    monkeypatch.setattr(review_ocr.os, 'geteuid', lambda: 1000)
    doc = finished(api, settings, 'cmd')
    call_command('review_ocr', docs=str(doc.pk))
    assert review.sent[0]['apply'] is False and 'review' not in ocr_stage.load_json(doc)
    [tsv] = settings.PMSERVER_DATA_DIR.glob('review_*.tsv')
    assert 'applied\tLiostrocus\tLiostracus\tLiostracus\t1\t' in tsv.read_text(encoding='utf-8')
    call_command('review_ocr', docs=str(doc.pk), execute=True)
    assert 'Liostracus' in Passage.objects.first().text and run_of(doc).state == 'done'
    monkeypatch.setattr(review_ocr.os, 'geteuid', lambda: 0)
    with pytest.raises(CommandError):
        call_command('review_ocr', docs=str(doc.pk))


@pytest.mark.parametrize('complete', [True, False])
def test_parsing_again_never_costs_the_references_there_were(data_dir, users, api, review, settings, monkeypatch,
                                                            complete):
    doc = finished(api, settings, 'refs')
    Reference.objects.create(citing=doc, order_index=0, raw_text='kept')
    run = refs_stage.enqueue(doc, StageRun.BACKFILL, reopen=True)
    monkeypatch.setattr(refs_stage.biblio, 'references_server_alive', lambda url: True)
    fut = refs_stage.Future()
    fut.set_result(([] if complete else [{'raw': 'half'}], 'qwen', 'v', complete, {}))
    refs_stage.collect(run, fut, timezone.now())
    assert [r.raw_text for r in Reference.objects.filter(citing=doc)] == ['kept']
    run.refresh_from_db()
    assert run.state == ('done' if complete else 'pending')


def test_items_survive_odd_fields(data_dir, users, api, review, settings):
    doc = finished(api, settings, 'fields')
    review_stage.record(doc, {'review_version': 'v', 'items': [
        {'page': 0, 'old': 'x', 'status': 'unjudged', 'signal': 's' * 99, 'bbox': None, 'final': None}]})
    row = OcrReviewItem.objects.get()
    assert (row.signal, row.final, row.bbox, row.offset) == ('s' * 32, '', None, None) and json.dumps(row.bbox)


def test_how_each_page_was_read_stays_with_the_document(data_dir, users, api, review, monkeypatch):
    """The wrapper says which pages stopped at the limit and which Chandra read them; older ones say nothing."""
    pages = [{'page': 0, 'status': 'ok', 'markdown': TEXT, 'truncated': True, 'temperature': 1.0,
              'backend': 'paleoserver', 'model': 'chandra-ocr-2-Q8_0'},
             {'page': 1, 'status': 'ok', 'markdown': '<p>' + 'page two. ' * 10 + '</p>', 'truncated': None}]
    monkeypatch.setattr(ocr, 'wrapper_poll', lambda job: {'status': 'done', 'total_pages': 2, 'pages': pages})
    doc = read(api, 'cut')
    review_stage.run_pass()
    assert review_stage.run_pass(later())['reviewed'] == 1
    first, second = ocr_stage.load_json(doc)['pages']
    assert (first['truncated'], first['temperature']) == (True, 1.0) and 'Liostracus' in first['markdown']
    assert (first['backend'], first['model']) == ('paleoserver', 'chandra-ocr-2-Q8_0')
    assert second['truncated'] is None and 'temperature' not in second and 'backend' not in second
