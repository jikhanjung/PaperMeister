"""The Info stage (pipeline/info_stage.py) against a fake Qwen."""
import json

import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile

from library.models import Document, InfoExtraction
from papermeister import biblio
from pipeline import info_stage, ocr_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256

TEXT = ('<div data-bbox="1 1 999 100" data-label="Title"><h1>Cambrian agnostids of Antarctica</h1></div>'
        '<div data-bbox="1 1 999 999" data-label="Text"><p>doi: 10.1234/agn.5 ' + 'Body text. ' * 200 + '</p></div>')
ANSWER = {'title': 'Cambrian agnostids of Antarctica', 'authors': ['Ann Lee', 'Bo Kim'], 'year': '1999',
          'journal': 'Polar Research', 'volume': 12, 'issue': '', 'pages': '1-20', 'doi': '10.1234/agn.5',
          'abstract': '', 'doc_type': 'article', 'language': 'en', 'confidence': 'high',
          'needs_visual_review': False, 'notes': ''}


class FakeQwen:
    def __init__(self):
        self.calls, self.reply, self.alive = [], json.dumps(ANSWER), True

    def __call__(self, prompt, base_url, read_timeout=180, **kw):
        self.calls.append(prompt)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def qwen(settings, monkeypatch):
    settings.PMSERVER_LLM_URL = 'http://ocrserver:8080'
    fake = FakeQwen()
    monkeypatch.setattr(biblio, '_call_qwen', fake)
    monkeypatch.setattr(biblio, 'references_server_alive', lambda *a, **k: fake.alive)
    return fake


def ocr_done(api, tag, text=TEXT, priority=None):
    data = make_pdf(1, tag)
    api('alice').post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf')})
    doc = Document.objects.get(sha256=sha256(data))
    if priority is not None:
        StageRun.objects.filter(document=doc, stage='ocr').update(priority=priority)
    raw = {'pages': [{'page': 0, 'markdown': text}]}
    ocr_stage.write_json(doc, raw)
    ocr_stage.save_passages(doc, raw, source='test')
    return Document.objects.get(pk=doc.pk)


def test_an_answer_for_a_run_a_desktop_finished_meanwhile_is_dropped(data_dir, users, api, qwen, monkeypatch):
    doc = ocr_done(api, 'Lee1999')

    def desktop_meanwhile(prompt, base_url, read_timeout=180, **kw):
        # While Qwen reads, the desktop's Info arrives (library.results) and closes the run.
        info_stage.save_extraction(doc, {'title': 'From the desktop'}, source='llm-haiku', model_version='h',
                                   origin=InfoExtraction.IMPORT, run_source='desktop')
        return json.dumps(ANSWER)

    monkeypatch.setattr(biblio, '_call_qwen', desktop_meanwhile)
    assert info_stage.run_pass() == {'done': 0, 'wrong': 0, 'failed': 0, 'stale': 1}
    assert list(InfoExtraction.objects.filter(document=doc).values_list('title', flat=True)) == ['From the desktop']


def test_finished_ocr_queues_info_at_its_own_priority(data_dir, users, api):
    doc = ocr_done(api, 'q', priority=StageRun.IMPORT)
    run = StageRun.objects.get(document=doc, stage='info')
    assert (run.state, run.priority) == ('pending', StageRun.IMPORT)


def test_an_answer_becomes_an_extraction_and_the_display(data_dir, users, api, qwen):
    doc = ocr_done(api, 'Lee1999')
    assert doc.display_source == 'filename'
    beats = []
    assert info_stage.run_pass(beat=lambda: beats.append(1)) == {'done': 1, 'wrong': 0, 'failed': 0}
    assert beats == [1] and 'Lee1999.pdf' in qwen.calls[0] and 'agnostids' in qwen.calls[0]
    info = InfoExtraction.objects.get(document=doc)
    assert (info.year, info.volume, info.authors_json, info.origin, info.model_version) == \
        (1999, '12', ['Ann Lee', 'Bo Kim'], 'server', 'qwen3-14b')
    doc.refresh_from_db()
    assert (doc.title, doc.authors, doc.doi, doc.display_source, doc.info_state) == \
        ('Cambrian agnostids of Antarctica', 'Ann Lee; Bo Kim', '10.1234/agn.5', 'info', 'done')


def test_a_doi_not_in_the_text_stays_out_of_the_display(data_dir, users, api, qwen):
    doc = ocr_done(api, 'nodoi', TEXT.replace('10.1234/agn.5', ''))
    info_stage.run_pass()
    doc.refresh_from_db()
    assert doc.doi == '' and InfoExtraction.objects.get(document=doc).doi == '10.1234/agn.5'   # kept, not shown


def test_wrong_answers_count_and_give_up(data_dir, users, api, qwen):
    doc = ocr_done(api, 'bad')
    qwen.reply = 'I cannot help with that.'
    for _ in range(3):
        assert info_stage.run_pass()['wrong'] == 1
    run = StageRun.objects.get(document=doc, stage='info')
    assert (run.state, run.attempts) == ('gave_up', 3) and 'bad_answer' in run.error
    assert Document.objects.get(pk=doc.pk).info_state == 'failed'


def test_qwen_down_is_waited_for_not_counted(data_dir, users, api, qwen):
    ocr_done(api, 'd1')
    ocr_done(api, 'd2')
    qwen.reply = requests.ConnectionError('refused')
    assert info_stage.run_pass() == {'done': 0, 'wrong': 0, 'failed': 0}
    assert len(qwen.calls) == 1                                   # stopped at the first
    run = StageRun.objects.filter(stage='info').order_by('id').first()
    assert run.attempts == 0 and run.next_check_at is not None and 'llm_down' in run.error


def test_a_timeout_counts_only_while_qwen_answers(data_dir, users, api, qwen):
    doc = ocr_done(api, 't')
    qwen.reply = requests.ReadTimeout('slow')
    qwen.alive = False
    info_stage.run_pass()
    assert StageRun.objects.get(document=doc, stage='info').attempts == 0
    StageRun.objects.filter(document=doc, stage='info').update(next_check_at=None)
    qwen.alive = True
    info_stage.run_pass()
    assert StageRun.objects.get(document=doc, stage='info').attempts == 1


def test_no_text_on_the_first_pages_fails(data_dir, users, api, qwen):
    doc = ocr_done(api, 'blank')
    (blob := ocr_stage.load_json(doc))['pages'][0]['markdown'] = ''
    ocr_stage.write_json(doc, blob)
    assert info_stage.run_pass()['failed'] == 1 and qwen.calls == []
    assert StageRun.objects.get(document=doc, stage='info').state == 'failed'


def test_a_pass_keeps_to_its_budget(data_dir, users, api, qwen):
    for i in range(3):
        ocr_done(api, f'b{i}')
    assert info_stage.run_pass(budget=0)['done'] == 1               # one started, then out of time
    assert info_stage.run_pass()['done'] == 2


def test_the_web_and_the_api_show_the_extraction(data_dir, users, api, qwen, client):
    doc = ocr_done(api, 'shown', TEXT.replace('10.1234/agn.5', ''))
    info_stage.run_pass()
    detail = api('alice').get(f'/api/v1/documents/{doc.sha256}').json()
    assert detail['info']['doi'] == '10.1234/agn.5' and detail['doi'] == '' and detail['stages']['info'] == 'done'
    client.force_login(users[0])
    page = client.get(f'/d/{doc.sha256}').content.decode()
    assert 'Info · llm-qwen qwen3-14b · 서버' in page and '본문에 없어 표시 서지에 쓰지 않음' in page
    assert '<td>Info</td><td><span class="badge done">done</span>' in page                     # the Metadata tab's stage table
