"""papermeister.ocr_review — the desktop's side of the OCR review (P03 step 5, devlog 150):
a new result is reviewed before the paper is processed; an older one is corrected in
place with its passages and figures in step; an undo restores all of it."""
import copy
import json
import os
import tempfile

import pytest

from papermeister import review_client as rc

HASH = 'cd' * 32
P0 = ('<div data-bbox="0 0 1000 80" data-label="Text"><p>The trilobite <i>Liostrocus</i> is common; '
      'see <i>Liostracus</i>.</p></div>'
      '<div data-bbox="100 100 900 600" data-label="Image"><img alt="a fossil"/></div>'
      '<div data-bbox="100 620 900 700" data-label="Caption"><p>Fig. 1. Liostrocus sp., cranidium.</p></div>')
P1 = '<div data-bbox="0 0 1000 80" data-label="Text"><p>Redlichinidae and more text here.</p></div>'
RAW = {'pdf': 'a.pdf', 'total_pages': 2, 'papermeister_meta': {'biblio_state': 'applied'},
       'pages': [{'page': 0, 'markdown': P0}, {'page': 1, 'markdown': P1}]}


def item(old, new, page=0, text=P0, status='applied', nth=0, **kw):
    at = -1
    for _ in range(nth + 1):
        at = text.index(old, at + 1)
    return {'page': page, 'offset': at, 'old': old, 'cand': new, 'new': new, 'status': status, **kw}


def job_for(sent, items):
    """The wrapper's answer: its own corrected pages, `new_offset`s filled in."""
    ocr = copy.deepcopy(rc.without_review(sent))
    for page in ocr['pages']:
        mine = sorted((i for i in items if i['page'] == page['page'] and i['status'] == 'applied'),
                      key=lambda i: i['offset'])
        text, shift = page['markdown'], 0
        for it in mine:
            at = it['offset'] + shift
            text = text[:at] + it['new'] + text[at + len(it['old']):]
            it['new_offset'] = at
            shift += len(it['new']) - len(it['old'])
        page['markdown'] = text
    review = {'review_version': 'j1/f2/default@1+paleo@1/scoda-20261215', 'items': items}
    return {'status': 'done', 'review': review, 'ocr': {**ocr, 'review': review}}


@pytest.fixture
def lib(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-ocr-review-')
    cache = os.path.join(work, 'ocr_json')
    os.makedirs(cache)
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister import figure_share, paths, text_extract
    for module in (paths, text_extract, figure_share):
        monkeypatch.setattr(module, 'OCR_JSON_DIR', cache)
    prefs = {'ocr_backend': 'wrapper', 'ocr_pod_url': 'http://wrapper', 'client_id': 'papermeister-test'}
    monkeypatch.setattr('papermeister.preferences.get_pref', lambda k, d=None: prefs.get(k, d))
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    yield {'dir': cache, 'prefs': prefs}
    database.close()


def make_file(raw=RAW, path='a.pdf'):
    from papermeister import ocr_review
    from papermeister.models import Paper, PaperFile
    pf = PaperFile.create(paper=Paper.create(title='A'), path=path, hash=HASH, status='processed')
    with open(ocr_review.cache_path(pf), 'w', encoding='utf-8') as f:
        json.dump(raw, f)
    return pf


def figures_for(pf, raw=RAW):
    """A captioned figure on page 0 linked and detected against `raw`, with an entry and
    panels in step; and a second one whose caption a person locked."""
    from papermeister import figure_link, figure_panels
    from papermeister.models import Figure, FigureEntry
    digest = figure_link.ocr_digest(figure_link.pages_from_ocr(raw))
    rows = []
    for n, locked in enumerate((False, True)):
        fig = Figure.create(paper=pf.paper_id, paper_file=pf.id, file_hash=HASH, page=0, bbox_page_1000=json.dumps([100, 100 + n, 900, 600]),
                            caption='Fig. 1. Liostrocus sp., cranidium.', caption_page=0, caption_locked=locked,
                            link_key=f'{HASH}|0|[100, {100 + n}, 900, 600]|{digest}|link-v3',
                            detect_key=f'{HASH[:12]}|0|{digest[:12]}|detect-v2', linked_at='2026-12-01 10:00:00')
        FigureEntry.create(figure=fig.id, order=0, label='1', description='Liostrocus sp., cranidium')
        fig.panel_entries_digest = figure_panels.entries_digest(fig.ordered_entries())
        fig.save()
        rows.append(fig)
    return rows, digest


def load(pf):
    from papermeister import ocr_review
    with open(ocr_review.cache_path(pf), encoding='utf-8') as f:
        return json.load(f)


# ── an older result, corrected in place ─────────────────────────────────────

@pytest.mark.unit
def test_a_correction_lands_in_cache_passages_and_figures(lib):
    from papermeister import figure_link, figure_panels, ocr_review
    from papermeister.models import Figure, Passage
    pf = make_file()
    (fig, locked), old_digest = figures_for(pf)
    Passage.create(paper=pf.paper_id, page=1, text='stale passage')
    items = [item('Liostrocus', 'Liostracus'), item('Liostrocus', 'Liostracus', nth=1, same_as=0),
             item('Redlichinidae', 'Redlichiinidae', page=1, text=P1), item('trilobite', 'trilobita', status='kept')]
    job = job_for(RAW, items)

    landed = ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)

    assert (landed.candidates, landed.applied, landed.captions) == (4, 3, 1)
    data = load(pf)
    assert 'Liostrocus' not in json.dumps(data['pages']) and 'Redlichiinidae' in data['pages'][1]['markdown']
    assert data['review']['review_version'].startswith('j1/') and data['papermeister_meta'] == RAW['papermeister_meta']
    backups = [n for n in os.listdir(lib['dir']) if '.pre-ocr-review-' in n]
    assert len(backups) == 1
    with open(os.path.join(lib['dir'], backups[0]), encoding='utf-8') as f:
        assert json.load(f)['pages'] == RAW['pages']
    texts = [p.text for p in Passage.select().where(Passage.paper == pf.paper_id)]
    assert 'stale passage' not in texts and any('Redlichiinidae' in t for t in texts)
    assert not any('Liostrocus' in t for t in texts)
    # the figures: keys name the corrected text, so nothing is due again
    new_digest = figure_link.ocr_digest(figure_link.pages_from_ocr(data))
    fig, locked = Figure.get_by_id(fig.id), Figure.get_by_id(locked.id)
    for row in (fig, locked):
        assert row.link_key.split('|')[3] == new_digest and row.detect_key.split('|')[2] == new_digest[:12]
        assert figure_link.is_linked(row, new_digest, 'link-v3')
    assert landed.rekeyed == 2 and old_digest not in fig.link_key
    # the caption and its entry took the correction; the panels did not fall out of step
    assert fig.caption == 'Fig. 1. Liostracus sp., cranidium.'
    assert fig.ordered_entries()[0].description == 'Liostracus sp., cranidium'
    assert fig.panel_entries_digest == figure_panels.entries_digest(fig.ordered_entries())
    # a person's caption is theirs
    assert locked.caption == 'Fig. 1. Liostrocus sp., cranidium.'
    # the figures riding in the JSON name the new text too; the caption change is recorded for an undo
    assert data['figures']['ocr_digest'] == new_digest
    assert data['ocr_review_figures'] == [{'figure': [0, [100, 100, 900, 600], 'single'],
                                           'caption': ['Fig. 1. Liostrocus sp., cranidium.',
                                                       'Fig. 1. Liostracus sp., cranidium.'],
                                           'entries': [[0, 'Liostrocus sp., cranidium', 'Liostracus sp., cranidium']]}]


@pytest.mark.unit
def test_a_caption_takes_only_the_correction_made_at_the_place_it_copies(lib):
    """The caption block's `Liostrocus` corrected, the body's left as printed: the
    caption holds the words around the corrected place, so it follows (12-15, live:
    `Lichakephalinae` in a caption corrected, in the body not)."""
    from papermeister import ocr_review
    from papermeister.models import Figure
    pf = make_file()
    (fig, _), _ = figures_for(pf)
    job = job_for(RAW, [item('Liostrocus', 'Liostracus', nth=1)])
    landed = ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    fig = Figure.get_by_id(fig.id)
    assert landed.captions == 1 and fig.caption == 'Fig. 1. Liostracus sp., cranidium.'
    assert 'The trilobite <i>Liostrocus</i>' in load(pf)['pages'][0]['markdown']


@pytest.mark.unit
def test_caption_text_with_angle_brackets_is_not_taken_for_tags():
    from papermeister.ocr_review import _context, _flat
    caption = 'Values in > 50% of trees; < 50% is poor, e.g. Acanthargos (46%) &amp; clade C.'
    assert 'Acanthargos(46%)' in _flat(caption)
    page = '<div data-label="Caption"><p>e.g. <i>Acanthargos</i> (46%) &amp; clade C.</p></div>'
    context = _context(page, {'offset': page.index('Acanthargos'), 'old': 'Acanthargos'})
    assert context == 'e.g.Acanthargos(46%)&cladeC.' and _flat(caption).count(context) == 1


@pytest.mark.unit
def test_a_correction_made_elsewhere_on_the_page_leaves_the_caption(lib):
    """Only the body's `Liostrocus` was corrected; the caption copies the other place,
    which the review left as printed — so the caption is not touched."""
    from papermeister import figure_link, ocr_review
    from papermeister.models import Figure
    pf = make_file()
    (fig, _), _ = figures_for(pf)
    job = job_for(RAW, [item('Liostrocus', 'Liostracus')])
    landed = ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    fig = Figure.get_by_id(fig.id)
    assert landed.captions == 0 and fig.caption == 'Fig. 1. Liostrocus sp., cranidium.'
    data = load(pf)
    assert 'ocr_review_figures' not in data
    assert fig.link_key.split('|')[3] == figure_link.ocr_digest(figure_link.pages_from_ocr(data))


@pytest.mark.unit
def test_no_correction_writes_only_the_record(lib):
    from papermeister import ocr_review
    pf = make_file()
    job = job_for(RAW, [item('Liostrocus', 'Liostracus', status='kept')])
    landed = ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    assert landed.applied == 0
    assert load(pf)['pages'] == RAW['pages'] and ocr_review.reviewed(load(pf)).startswith('j1/')
    assert not [n for n in os.listdir(lib['dir']) if '.pre-ocr-review-' in n]


@pytest.mark.unit
def test_a_changed_text_or_a_second_pdf_takes_nothing(lib):
    from papermeister import ocr_review
    from papermeister.models import PaperFile
    pf = make_file()
    job = job_for(RAW, [item('Liostrocus', 'Liostracus')])
    with pytest.raises(ocr_review.TextChanged):
        ocr_review.correct_existing(pf, job, 'some other digest', push=False)
    PaperFile.create(paper=pf.paper_id, path='b.pdf', hash='ef' * 32, status='processed')
    with pytest.raises(ocr_review.NotHere):
        ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    assert load(pf) == RAW


@pytest.mark.unit
def test_a_reply_that_does_not_add_up_writes_nothing(lib):
    from papermeister import ocr_review
    pf = make_file()
    job = job_for(RAW, [item('Liostrocus', 'Liostracus')])
    job['ocr']['pages'][1]['markdown'] = 'something else'
    with pytest.raises(rc.ReviewMismatch):
        ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    assert load(pf) == RAW


@pytest.mark.unit
def test_an_undo_restores_text_passages_and_figures_and_is_not_asked_again(lib):
    from papermeister import figure_link, ocr_review
    from papermeister.models import Figure, Passage
    pf = make_file()
    (fig, _), old_digest = figures_for(pf)
    job = job_for(RAW, [item('Liostrocus', 'Liostracus'), item('Liostrocus', 'Liostracus', nth=1),
                        item('Redlichinidae', 'Redlichiinidae', page=1, text=P1)])
    ocr_review.correct_existing(pf, job, rc.text_digest(RAW), push=False)
    assert Figure.get_by_id(fig.id).caption == 'Fig. 1. Liostracus sp., cranidium.'

    landed = ocr_review.revert_existing(pf, push=False)

    data = load(pf)
    assert landed.applied == 3 and data['pages'] == RAW['pages'] and 'review' not in data
    assert ocr_review.reviewed(data) == 'reverted' and 'ocr_review_figures' not in data
    fig = Figure.get_by_id(fig.id)
    # put back from the record — the page itself still has `Liostracus`, so no word rule could
    assert fig.caption == 'Fig. 1. Liostrocus sp., cranidium.' and landed.captions == 1
    assert fig.ordered_entries()[0].description == 'Liostrocus sp., cranidium'
    assert fig.link_key.split('|')[3] == old_digest
    assert figure_link.ocr_digest(figure_link.pages_from_ocr(data)) == old_digest
    assert any('Redlichinidae' in p.text for p in Passage.select().where(Passage.paper == pf.paper_id))
    assert [n for n in os.listdir(lib['dir']) if '.pre-ocr-review-revert-' in n]
    # asked again after the undo (--again), the marker goes
    job = job_for(data, [item('Liostrocus', 'Liostracus')])
    ocr_review.correct_existing(pf, job, rc.text_digest(data), push=False)
    assert ocr_review.reviewed(load(pf)).startswith('j1/')


@pytest.mark.unit
def test_keys_on_some_other_text_stay_due():
    from papermeister.ocr_review import _moved
    old, new = 'a' * 64, 'b' * 64
    assert _moved(f'h|0|[1, 2]|{old}|v', old, new) == f'h|0|[1, 2]|{new}|v'
    assert _moved(f'h12|3|{old[:12]}|v', old, new) == f'h12|3|{new[:12]}|v'
    assert _moved(f'h|0|[1, 2]|{"c" * 64}|v', old, new) == f'h|0|[1, 2]|{"c" * 64}|v'
    assert _moved('', old, new) == ''


# ── a new result ────────────────────────────────────────────────────────────

class FakeWrapper:
    def __init__(self, answers):
        self.answers, self.sent = list(answers), []

    def submit(self, pdf_path, raw, **kw):
        self.sent.append((pdf_path, kw))
        return {'job_id': 'r1', 'status': 'queued'}

    def poll(self, job_id):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.mark.unit
def test_a_new_result_is_reviewed_before_it_is_used(lib, monkeypatch):
    from papermeister import ocr_review
    fake = FakeWrapper([{'status': 'queued'}, {'status': 'processing'}, job_for(RAW, [item('Liostrocus', 'Liostracus')])])
    monkeypatch.setattr(ocr_review, 'client', lambda: fake)
    fixed, note = ocr_review.review_new('a.pdf', RAW, wait_s=60, sleep=lambda s: None)
    assert fixed is not RAW and 'Liostracus' in fixed['pages'][0]['markdown'] and '1 corrected' in note
    assert fake.sent[0][1] == {'priority': 'high', 'profile': 'paleo', 'apply': True}


@pytest.mark.unit
def test_a_new_result_goes_on_without_a_review_that_fails_or_is_late(lib, monkeypatch):
    from papermeister import ocr_review
    monkeypatch.setattr(ocr_review, 'client', lambda: FakeWrapper([{'status': 'failed', 'error': 'x'}]))
    fixed, note = ocr_review.review_new('a.pdf', RAW, wait_s=60, sleep=lambda s: None)
    assert fixed is RAW and 'failed' in note
    ticks = iter(range(0, 10_000, 30))
    monkeypatch.setattr(ocr_review, 'client', lambda: FakeWrapper([{'status': 'deferred'}]))
    fixed, note = ocr_review.review_new('a.pdf', RAW, wait_s=100, sleep=lambda s: None, clock=lambda: next(ticks))
    assert fixed is RAW and 'not back in time' in note
    bad = job_for(RAW, [item('Liostrocus', 'Liostracus')])
    bad['ocr']['pages'][0]['markdown'] = 'other'
    monkeypatch.setattr(ocr_review, 'client', lambda: FakeWrapper([bad]))
    fixed, note = ocr_review.review_new('a.pdf', RAW, wait_s=60, sleep=lambda s: None)
    assert fixed is RAW and 'not taken' in note


@pytest.mark.unit
def test_keep_new_backs_up_the_unreviewed_ocr_and_refuses_a_changed_cache(lib):
    from papermeister import ocr_review
    pf = make_file()
    fixed = rc.corrected(RAW, job_for(RAW, [item('Liostrocus', 'Liostracus')]))
    assert ocr_review.keep_new(pf, RAW, fixed)
    assert load(pf)['review'] and [n for n in os.listdir(lib['dir']) if '.pre-ocr-review-' in n]
    assert not ocr_review.keep_new(pf, RAW, fixed)          # the cache is not what was reviewed now


@pytest.mark.unit
def test_the_pref_turns_it_off_and_only_the_wrapper_has_it(lib):
    from papermeister import ocr_review
    assert ocr_review.enabled()
    lib['prefs']['ocr_review'] = False
    assert not ocr_review.enabled() and ocr_review.available()
    lib['prefs'].update(ocr_review=True, ocr_backend='serverless')
    assert not ocr_review.available() and not ocr_review.enabled()


# ── the process window's queue ──────────────────────────────────────────────

def run_pipeline(monkeypatch, outcomes, *, wait=600.0, cancel_after_polls=None):
    """One file through `_run_wrapper_pipeline` against a faked wrapper; returns
    (the worker's log, processed, failed, the file)."""
    import time

    from papermeister import ocr, ocr_review, text_extract
    from papermeister.models import Paper, PaperFile
    from papermeister.ui import process_window
    pf = PaperFile.create(paper=Paper.create(title='A'), path='a.pdf', hash=HASH, status='pending')
    job = {'status': 'done', 'total_pages': 2, 'done_pages': 2,
           'pages': [{'page': p['page'], 'markdown': p['markdown'], 'status': 'ok'} for p in RAW['pages']]}
    monkeypatch.setattr(ocr, 'wrapper_submit', lambda path, force=False: ('j1', 2, False))
    monkeypatch.setattr(ocr, 'wrapper_poll', lambda job_id: job)
    monkeypatch.setattr(ocr, 'wrapper_list_jobs', lambda: [])
    monkeypatch.setattr(text_extract, 'extract_metadata_from_pdf', lambda path: None)
    monkeypatch.setattr(ocr_review, 'enabled', lambda: True)
    monkeypatch.setattr(ocr_review, 'wait_seconds', lambda: wait)
    monkeypatch.setattr(ocr_review, 'POLL_SECONDS', 0)
    monkeypatch.setattr(ocr_review, 'start', lambda path, raw: 'r1')
    answers = list(outcomes)
    worker = process_window.ProcessWorker([pf.id])
    polls = []

    def outcome(job_id, sent):
        polls.append(job_id)
        if cancel_after_polls is not None and len(polls) >= cancel_after_polls:
            worker.cancel()
        kind, fixed = answers.pop(0) if len(answers) > 1 else answers[0]
        return kind, (rc.corrected(sent, fixed) if fixed else None), kind
    monkeypatch.setattr(ocr_review, 'outcome', outcome)
    clock = iter(range(0, 10_000_000, 60))
    monkeypatch.setattr(time, 'sleep', lambda s: None)
    monkeypatch.setattr(time, 'monotonic', lambda: next(clock))
    worker._pause_if_server_down = lambda: None
    lines = []
    worker.progress.connect(lines.append)
    processed, failed = worker._run_wrapper_pipeline(min_queued_pages=6, follow_share=False)
    return lines, processed, failed, PaperFile.get_by_id(pf.id)


@pytest.mark.unit
def test_the_queue_processes_a_file_once_its_review_is_back(lib, monkeypatch, qapp):
    from papermeister.models import Passage
    reply = job_for(RAW, [item('Liostrocus', 'Liostracus')])
    lines, processed, failed, pf = run_pipeline(monkeypatch, [('waiting', None), ('waiting', None), ('done', reply)])
    assert (processed, failed, pf.status) == (1, 0, 'processed')
    assert any('OCR review…' in line for line in lines) and any('done, OCR review' in line for line in lines)
    assert 'Liostracus' in load(pf)['pages'][0]['markdown'] and load(pf)['review']
    texts = [p.text for p in Passage.select().where(Passage.paper == pf.paper_id)]
    assert any('<i>Liostracus</i> is common' in t for t in texts)
    assert not any('<i>Liostrocus</i> is common' in t for t in texts)


@pytest.mark.unit
def test_the_queue_lets_a_file_go_when_its_review_is_late(lib, monkeypatch, qapp):
    lines, processed, failed, pf = run_pipeline(monkeypatch, [('waiting', None)], wait=600)
    assert (processed, failed, pf.status) == (1, 0, 'processed')
    assert any('without OCR review (not back in' in line for line in lines)
    assert load(pf)['pages'][0]['markdown'] == P0 and 'review' not in load(pf)


@pytest.mark.unit
def test_a_cancel_lets_the_reviewed_files_go_with_their_ocr(lib, monkeypatch, qapp):
    lines, processed, failed, pf = run_pipeline(monkeypatch, [('waiting', None)], wait=10**9, cancel_after_polls=1)
    assert (processed, failed, pf.status) == (1, 0, 'processed')
    assert any('without OCR review (cancelled here)' in line for line in lines)
