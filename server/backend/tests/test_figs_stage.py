"""The Figures stage (pipeline/figs_stage.py) with a fake figure server.

The judgements are the desktop's (papermeister.figure_*); these tests check that
the server walks a document through them, writes through its own rows, and stops.
"""
import json
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from library.models import Document, Figure, FigureEntry, FigurePanel, Passage
from papermeister import figure_link, figures
from papermeister.figure_client import FigureServerError
from pipeline import figs_stage, ocr_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256


def block(label, bbox, text):
    return f'<div data-label="{label}" data-bbox="{bbox[0]} {bbox[1]} {bbox[2]} {bbox[3]}">{text}</div>'


# The desktop pipeline test's paper: one plate, explained two pages before.
PAGES = [
    block('Text', (100, 100, 900, 900), 'Introduction. ' * 30),
    block('Section-Header', (100, 100, 900, 130), 'Explanation of Plate 2')
    + block('Text', (100, 150, 900, 900), 'PLATE 2. Oistodus aff. breviconus. Fig. 1. Lateral view, YSUG 00287. '
            'Fig. 2. Posterior view, YSUG 00288. '
            + 'All specimens from the Dumugol Formation, Mungyeong; scale bars 100 micrometres unless stated. ' * 3),
    block('Page-Header', (300, 20, 700, 45), 'PLATE 2')
    + block('Image', (100, 100, 480, 480), '<img alt="a">') + block('Image', (520, 100, 900, 480), '<img alt="b">'),
]

LINK_ENTRIES = [{'label': '1', 'printed_label': '1', 'description': 'Lateral view, YSUG 00287',
                 'specimen_number': 'YSUG 00287'},
                {'label': '2', 'printed_label': '2', 'description': 'Posterior view, YSUG 00288',
                 'specimen_number': 'YSUG 00288'}]


def link_answer(item):
    return {'figures': [{'figure_id': f['figure_id'], 'name': 'Plate 2', 'caption': 'PLATE 2. Oistodus aff. breviconus.',
                         'caption_source': 'explanation_page', 'caption_pages': [1], 'continuation_of': None,
                         'entries': LINK_ENTRIES} for f in item['figures'] if not f['locked']],
            'skipped': [], 'pages_consulted': [1, 2], 'notes': []}


def panels_answer(item):
    return {'is_compound': True, 'figure_kind': 'fossil_plate', 'non_compound_reason': '',
            'panels': [{'label': '1', 'bbox_figure_1000': [0, 0, 480, 1000], 'caption_indices': [0], 'confidence': 'high'},
                       {'label': '2', 'bbox_figure_1000': [520, 0, 1000, 1000], 'caption_indices': [1],
                        'confidence': 'high'}],
            'annotation_indices': [], 'notes': []}


class FakeServer:
    """Answers every item at once, unless told otherwise."""

    def __init__(self):
        self.client_id = 'pmserver-test'
        self.submitted: list[tuple[str, dict]] = []
        self.answers = {'link': link_answer, 'panels': panels_answer}
        self.status = 'done'              # the job's status when polled
        self.item_status = 'done'
        self.down = False
        self.uploads = []

    def has_pdf(self, h):
        return True

    def has_workspace(self, h, d):
        return False

    def upload_workspace(self, body):
        self.uploads.append(body)
        return {}

    def submit(self, kind, body):
        if self.down:
            raise FigureServerError('connection refused')
        self.submitted.append((kind, body))
        return {'job_id': str(len(self.submitted) - 1), 'total': len(body['items'])}

    def job(self, kind, job_id):
        if self.down:
            raise FigureServerError('connection refused')
        _, body = self.submitted[int(job_id)]
        if self.status not in ('done', 'done_with_errors', 'failed', 'cancelled'):
            return {'status': self.status, 'items': []}
        items = [{'key': it['key'], 'status': self.item_status, 'model': 'fake',
                  'result': self.answers[kind](it) if self.item_status == 'done' else None} for it in body['items']]
        return {'status': self.status, 'items': items}

    def kinds(self):
        return [k for k, _ in self.submitted]


@pytest.fixture
def server(settings, monkeypatch):
    settings.PMSERVER_FIGURE_URL = 'http://ocrserver:8080'
    settings.PMSERVER_FIGS_MAX_JOBS = 2
    fake = FakeServer()
    monkeypatch.setattr(figs_stage, 'client', lambda: fake)
    monkeypatch.setattr(figs_stage, 'POLL', timedelta(0))      # a submitted job is looked at on the next pass
    return fake


def put(api, user, tag, pages=PAGES):
    data = make_pdf(len(pages), tag)
    api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf')})
    doc = Document.objects.get(sha256=sha256(data))
    raw = {'pages': [{'page': i, 'markdown': t} for i, t in enumerate(pages)]}
    ocr_stage.write_json(doc, raw)
    ocr_stage.save_passages(doc, raw, source='test')
    StageRun.objects.filter(stage__in=['info', 'refs']).delete()      # not under test here
    return Document.objects.get(pk=doc.pk)


def passes(n):
    return [figs_stage.run_pass() for _ in range(n)]


@pytest.mark.django_db
def test_a_document_goes_assemble_link_panels_and_finishes(data_dir, users, api, server):
    doc = put(api, 'alice', 'plate')
    run = StageRun.objects.get(document=doc, stage='figs')
    assert run.state == 'pending'

    first = figs_stage.run_pass()
    assert first['submitted'] == 1 and server.kinds() == ['link']      # a printed plate number: no doubt, no detect
    # the paper's workspace went up first, under the digest the request names
    assert server.uploads[0]['ocr_digest'] == server.submitted[0][1]['ocr_digest']
    fig = Figure.objects.get(document=doc, dismissed=False)
    assert (fig.page, fig.assembly, fig.page_kind) == (2, 'plate_page_union', figures.PLATE_KIND)
    assert Document.objects.get(pk=doc.pk).figs_state == 'running'

    second = figs_stage.run_pass()                 # link lands, panels go out in the same pass
    assert second['collected'] == 1 and server.kinds() == ['link', 'panels']
    fig.refresh_from_db()
    assert fig.caption.startswith('PLATE 2') and fig.name == 'Plate 2' and fig.linked_at is not None
    assert [e.specimen_number for e in fig.ordered_entries()] == ['YSUG 00287', 'YSUG 00288']

    figs_stage.run_pass()                          # panels land; nothing is due: done
    fig.refresh_from_db()
    assert fig.is_compound and fig.kind == 'fossil_plate'
    assert [(p.label, json.loads(p.entry_orders_json)) for p in fig.ordered_panels()] == [('1', [0]), ('2', [1])]
    run.refresh_from_db()
    assert run.state == 'done' and Document.objects.get(pk=doc.pk).figs_state == 'done'
    assert server.kinds() == ['link', 'panels']

    # The keys say it is done: a re-OCR with the same text asks nothing.
    figs_stage.enqueue(doc, reopen=True)
    passes(2)
    assert server.kinds() == ['link', 'panels'] and StageRun.objects.get(pk=run.pk).state == 'done'


@pytest.mark.django_db
def test_waits_on_a_running_job_and_a_down_server(data_dir, users, api, server):
    doc = put(api, 'alice', 'wait')
    server.status = 'processing'
    figs_stage.run_pass()
    run = StageRun.objects.get(document=doc, stage='figs')
    assert run.state == 'submitted' and run.external_id == 'link:0'
    run.next_check_at = None
    run.save()
    figs_stage.run_pass()
    run.refresh_from_db()
    assert run.state == 'submitted' and run.next_check_at is not None      # polled, still running

    server.down = True
    run.next_check_at = None
    run.save()
    assert figs_stage.run_pass()['down'] == 1
    run.refresh_from_db()
    assert run.state == 'submitted' and run.attempts == 0 and 'figure_server_down' in run.error


@pytest.mark.django_db
def test_a_reply_that_changes_nothing_is_not_asked_again(data_dir, users, api, server):
    """The same request gets the server's cached reply; asking again would loop forever."""
    doc = put(api, 'alice', 'empty')
    server.answers['link'] = lambda item: {'figures': [], 'skipped': [], 'pages_consulted': [], 'notes': []}
    passes(4)
    assert server.kinds() == ['link']
    run = StageRun.objects.get(document=doc, stage='figs')
    assert run.state == 'done' and len(run.data['asked']['link']) == 1
    assert Figure.objects.get(document=doc, dismissed=False).caption == ''


@pytest.mark.django_db
def test_a_job_with_no_reply_counts_and_gives_up_after_three(data_dir, users, api, server):
    doc = put(api, 'alice', 'fail')
    server.status, server.item_status = 'done_with_errors', 'failed'
    run = StageRun.objects.get(document=doc, stage='figs')
    for _ in range(3):
        figs_stage.run_pass()          # submit
        run.refresh_from_db()
        run.next_check_at = None
        run.save()
        figs_stage.run_pass()          # collect: nothing came back
        run.refresh_from_db()
        if run.state != 'gave_up':
            run.next_check_at = None
            run.save()
    assert run.state == 'gave_up' and run.attempts == 3
    assert server.kinds() == ['link', 'link', 'link']
    assert Document.objects.get(pk=doc.pk).figs_state == 'failed'


@pytest.mark.django_db
def test_the_server_keeps_its_own_cap_of_documents_out(data_dir, users, api, server, settings):
    settings.PMSERVER_FIGS_MAX_JOBS = 1
    server.status = 'processing'
    put(api, 'alice', 'one')
    put(api, 'alice', 'two')
    passes(2)
    assert server.kinds() == ['link']
    assert StageRun.objects.filter(stage='figs', state='submitted').count() == 1


@pytest.mark.django_db
def test_long_documents_are_assembled_only_and_legacy_text_is_skipped(data_dir, users, api, server, monkeypatch):
    monkeypatch.setattr(figs_stage, 'MAX_PAGES', 2)
    long_doc = put(api, 'alice', 'long')
    legacy = put(api, 'alice', 'legacy', pages=['# A heading\n\nPlain markdown, no layout.'])
    passes(2)
    assert server.kinds() == []
    assert Figure.objects.filter(document=long_doc).exists()
    assert StageRun.objects.get(document=long_doc, stage='figs').error.startswith('long:')
    assert Document.objects.get(pk=legacy.pk).figs_state == 'skipped'


@pytest.mark.django_db
def test_detect_merges_rows_through_the_server_store(data_dir, users, api, server):
    """A re-judgement that merges two rows makes a new one — the store's `new` on a Document."""
    doc = put(api, 'alice', 'detect')
    pages = figs_stage.pages_of(doc)
    run = StageRun.objects.get(document=doc, stage='figs')
    run.data = {'digest': figure_link.ocr_digest(pages), 'asked': {}}      # skip assembly: the rows below are the test's
    run.save()
    a, b = (Figure.objects.create(document=doc, file_hash=doc.sha256, page=2, bbox_page_1000=json.dumps(box),
                                  blocks_json=json.dumps([box]), uncertain_reasons_json=json.dumps([figures.FRAGMENTED]))
            for box in ([100, 100, 480, 480], [520, 100, 900, 480]))
    server.answers['detect'] = lambda item: {
        'figures': [{'bbox_page_1000': [100, 100, 900, 480], 'from': [str(a.pk), str(b.pk)], 'name': 'Plate 2',
                     'name_inferred': False, 'kind': 'plate', 'caption': '', 'caption_pages': [], 'caption_kind': '',
                     'confidence': 'high'}],
        'dismiss': [], 'pages_consulted': [2], 'notes': []}
    figs_stage.run_pass()
    assert server.kinds() == ['detect']
    figs_stage.run_pass()
    merged = Figure.objects.get(document=doc, dismissed=False)
    assert merged.assembly == 'detect' and merged.bbox_locked and merged.file_hash == doc.sha256
    assert sorted(json.loads(merged.blocks_json)) == [[100, 100, 480, 480], [520, 100, 900, 480]]
    assert set(Figure.objects.filter(dismissed=True).values_list('dismissed_by', flat=True)) == {'detect'}
    assert server.kinds() == ['detect', 'link']          # the merged row is asked for its caption next


@pytest.mark.django_db
def test_figures_tab_and_api_show_boxes_and_entries(data_dir, users, api, server, client):
    doc = put(api, 'alice', 'tab')
    passes(3)
    fig = Figure.objects.get(document=doc, dismissed=False)
    assert FigureEntry.objects.filter(figure=fig).count() == 2 and FigurePanel.objects.filter(figure=fig).count() == 2
    client.force_login(users[0])
    page = client.get(f'/d/{doc.sha256}?tab=figs').content.decode()
    assert '<a href="?tab=figs" class="on">Figures</a>' in page
    assert 'PLATE 2. Oistodus aff. breviconus.' in page and 'YSUG 00288' in page
    assert f'/d/{doc.sha256}/fig/2/' in page and 'left:52.0%' in page
    assert 'data-tip="2 Posterior view, YSUG 00288"' in page      # a panel's tooltip: what the caption says of it
    data = api('alice').get(f'/api/v1/documents/{doc.sha256}/figures').json()
    assert data['state'] == 'done'
    [f] = data['figures']
    assert [p['entries'] for p in f['panels']] == [[0], [1]] and f['entries'][1]['label'] == '2'


# ── corrected text (devlog 20261215_P03) ────────────────────────────────────

def corrected(doc, old='Introduction.', new='Introductory.'):
    raw = ocr_stage.load_json(doc)
    for page in raw['pages']:
        page['markdown'] = page['markdown'].replace(old, new)
    return raw


def settle(api, server, tag, imported=False):
    doc = put(api, 'alice', tag)
    passes(3)
    run = StageRun.objects.get(document=doc, stage='figs')
    assert run.state == 'done'
    if imported:                      # an imported run has no digest
        run.data = {}
        run.save()
    server.submitted.clear()
    return doc, run


@pytest.mark.django_db
@pytest.mark.parametrize('imported', [False, True])
def test_corrected_text_leaves_the_figures_alone(data_dir, users, api, server, monkeypatch, imported):
    doc, run = settle(api, server, 'held', imported)
    before = list(Figure.objects.filter(document=doc).values_list('pk', 'link_key'))
    monkeypatch.setattr(figs_stage, 'assemble', lambda *a: pytest.fail('assembled again'))
    for word, stamp in (('Introductory.', '20261215_100000'), ('Introduced.', '20261216_100000')):
        raw = ocr_stage.load_json(doc)
        raw['pages'][0]['markdown'] = block('Text', (100, 100, 900, 900), f'{word} ' * 30)
        ocr_stage.correct_text(doc, raw, backup=f'pre-review-{stamp}')
        assert word in Passage.objects.filter(document=doc).first().text
        assert not StageRun.objects.filter(document=doc, stage__in=['info', 'refs']).exists()
        run.refresh_from_db()
        assert run.state == 'done'                              # nothing is queued by a correction
        assert run.data['held']['file'].endswith('20261215_100000')   # still the first text
        figs_stage.enqueue(doc, reopen=True)                    # opened for some other reason
        passes(2)
        run.refresh_from_db()
        assert run.state == 'done' and server.kinds() == []
    assert list(Figure.objects.filter(document=doc).values_list('pk', 'link_key')) == before


@pytest.mark.django_db
def test_a_new_ocr_after_a_correction_is_assembled_again(data_dir, users, api, server):
    doc, run = settle(api, server, 'reocr')
    ocr_stage.correct_text(doc, corrected(doc), backup='pre-review-20261215_100000')
    raw = corrected(doc, 'Introductory.', 'Another reading.')
    ocr_stage.write_json(doc, raw)
    ocr_stage.save_passages(doc, raw, source='test')
    passes(1)
    run.refresh_from_db()
    assert 'held' not in run.data and run.data['digest'] == figure_link.ocr_digest(figs_stage.pages_of(doc))


@pytest.mark.django_db
def test_a_reply_under_way_lands_on_the_text_it_was_asked_about(data_dir, users, api, server):
    doc = put(api, 'alice', 'midway')
    passes(1)                                                   # the caption job is out
    ocr_stage.correct_text(doc, corrected(doc), backup='pre-review-20261215_100000')
    passes(2)
    fig = Figure.objects.get(document=doc, dismissed=False)
    assert fig.caption.startswith('PLATE 2') and server.kinds() == ['link', 'panels']


@pytest.mark.django_db
def test_held_figures_stay_when_the_backup_is_gone(data_dir, users, api, server):
    doc, run = settle(api, server, 'gone')
    ocr_stage.correct_text(doc, corrected(doc), backup='pre-review-20261215_100000')
    [backup] = figs_stage._backups(doc)
    backup.unlink()
    figs_stage.enqueue(doc, reopen=True)
    passes(1)
    run.refresh_from_db()
    assert run.state == 'done' and run.error.startswith('held:') and server.kinds() == []
    assert Figure.objects.filter(document=doc, dismissed=False).count() == 1


@pytest.mark.django_db
def test_figures_not_yet_assembled_read_the_corrected_text(data_dir, users, api, server):
    doc = put(api, 'alice', 'early')
    ocr_stage.correct_text(doc, corrected(doc), backup='pre-review-20261215_100000')
    run = StageRun.objects.get(document=doc, stage='figs')
    assert 'held' not in run.data
    passes(1)
    run.refresh_from_db()
    assert run.data['digest'] == figure_link.ocr_digest(figs_stage.pages_of(doc))


@pytest.mark.django_db
def test_an_empty_correction_writes_nothing(data_dir, users, api, server):
    doc, _ = settle(api, server, 'blank')
    old = ocr_stage.load_json(doc)
    with pytest.raises(ocr_stage.OCRRejected):
        ocr_stage.correct_text(doc, {'pages': []}, backup='pre-review-20261215_100000')
    assert ocr_stage.load_json(doc) == old and figs_stage._backups(doc) == []
    assert Passage.objects.filter(document=doc).exists()


def test_relink_figures_sends_a_figure_back_to_the_caption_stage(data_dir, users, api):
    """devlog 181: a reply the checks let through but that is wrong is asked again by name."""
    from django.core.management import call_command

    from .test_assistant import PAGE_1, add_doc, add_figure
    doc = add_doc(api, 'alice', 'relink', [PAGE_1])
    fig = add_figure(doc, 'Plate 61. Pseudostygina lepida. Stenopareia aff. bowmanni.', [('21', 'carried')])
    mine = add_figure(doc, 'A caption a person fixed.', [('1', 'kept')], name='Fig. 2')
    Figure.objects.filter(pk=fig.pk).update(link_key='k', link_result_digest='d', link_attempts=2,
                                            uncertain_reasons_json=json.dumps(['caption_shared', 'other']))
    Figure.objects.filter(pk=mine.pk).update(caption_locked=True)
    StageRun.objects.filter(document=doc, stage=StageRun.FIGS).delete()
    StageRun.objects.create(document=doc, stage=StageRun.FIGS, state=StageRun.DONE, priority=StageRun.SYNC)

    call_command('relink_figures', str(fig.pk), str(mine.pk))                    # a dry run
    assert Figure.objects.get(pk=fig.pk).link_key == 'k'
    call_command('relink_figures', str(fig.pk), str(mine.pk), '--execute')
    fig.refresh_from_db()
    assert (fig.link_key, fig.caption, fig.link_attempts) == ('', '', 0)
    assert json.loads(fig.uncertain_reasons_json) == ['other']
    assert not FigureEntry.objects.filter(figure=fig).exists()
    assert Figure.objects.get(pk=mine.pk).caption == 'A caption a person fixed.'    # a person's stays
    run = StageRun.objects.get(document=doc, stage=StageRun.FIGS)
    assert run.state == StageRun.PENDING and run.priority == StageRun.UPLOAD
