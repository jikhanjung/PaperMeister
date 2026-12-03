"""One paper through the stages with a fake server: what runs, what is
skipped, what a cancel and a server error leave behind."""
import json
import os
import tempfile

import pytest

HASH = 'ef' * 32


def block(label, bbox, text):
    return f'<div data-label="{label}" data-bbox="{bbox[0]} {bbox[1]} {bbox[2]} {bbox[3]}">{text}</div>'


PAGES = [
    block('Text', (100, 100, 900, 900), 'Introduction. ' * 30),
    block('Section-Header', (100, 100, 900, 130), 'Explanation of Plate 2')
    + block('Text', (100, 150, 900, 900), 'PLATE 2. Oistodus aff. breviconus. Fig. 1. Lateral view, YSUG 00287. Fig. 2. Posterior view, YSUG 00288. '
            + 'All specimens from the Dumugol Formation, Mungyeong; scale bars 100 micrometres unless stated. ' * 3),
    block('Page-Header', (300, 20, 700, 45), 'PLATE 2')
    + block('Image', (100, 100, 480, 480), '<img alt="a">') + block('Image', (520, 100, 900, 480), '<img alt="b">'),
]


@pytest.fixture
def paper(monkeypatch):
    work = tempfile.mkdtemp(prefix='pm-pipe-')
    monkeypatch.setenv('PAPERMEISTER_DATA_DIR', work)
    from papermeister.database import init_db
    database = init_db(os.path.join(work, 'test.db'))
    from papermeister.models import Paper, PaperFile
    from papermeister.paths import OCR_JSON_DIR
    from papermeister.text_extract import ocr_json_filename
    pf = PaperFile.create(paper=Paper.create(title='Lee 2004'), path='lee.pdf', hash=HASH, status='processed')
    os.makedirs(OCR_JSON_DIR, exist_ok=True)
    with open(os.path.join(OCR_JSON_DIR, ocr_json_filename(pf)), 'w', encoding='utf-8') as f:
        json.dump({'pages': [{'page': i, 'markdown': t} for i, t in enumerate(PAGES)]}, f)
    yield pf
    database.close()


class FakeClient:
    """Answers link with a caption for every figure sent, panels with two panels."""

    def __init__(self, fail_kind=None):
        self.client_id = 'papermeister-test'
        self.submitted = []
        self.fail_kind = fail_kind

    def has_pdf(self, h):
        return True

    def has_workspace(self, h, d):
        return True

    def submit(self, kind, body):
        from papermeister.figure_client import FigureServerError
        if kind == self.fail_kind:
            raise FigureServerError('boom')
        self.submitted.append((kind, body))
        return {'job_id': f'{kind}-1', 'total': len(body['items']), 'cached': 0, 'queued': len(body['items'])}

    # What a closed app left behind: the lanes' and the app's collect read these.
    def jobs(self, kind=None, status=None):
        return [{'job_id': f'{k}-{i}', 'kind': k, 'status': 'done', 'total': len(b['items'])}
                for i, (k, b) in enumerate(self.submitted) if kind in (None, k)]

    def job(self, kind, job_id):
        index = int(job_id.rsplit('-', 1)[1])
        return self._answer(kind, self.submitted[index][1])

    def wait(self, kind, job_id, poll_seconds=0, on_progress=None, should_stop=None):
        if should_stop:
            should_stop()
        body = next(b for k, b in self.submitted if k == kind)
        return self._answer(kind, body)

    def _answer(self, kind, body):
        items = []
        for it in body['items']:
            if kind == 'link':
                result = {'figures': [{'figure_id': f['figure_id'], 'name': 'Plate 2',
                                       'caption': 'PLATE 2. Oistodus aff. breviconus.', 'caption_source': 'explanation_page',
                                       'caption_pages': [1], 'continuation_of': None,
                                       'entries': [{'label': '1', 'printed_label': '1', 'description': 'Lateral view, YSUG 00287', 'specimen_number': 'YSUG 00287'},
                                                   {'label': '2', 'printed_label': '2', 'description': 'Posterior view, YSUG 00288', 'specimen_number': 'YSUG 00288'}]}
                                      for f in it['figures'] if not f['locked']],
                          'skipped': [], 'pages_consulted': [1, 2], 'notes': []}
            else:
                result = {'is_compound': True, 'figure_kind': 'fossil_plate', 'non_compound_reason': '',
                          'panels': [{'label': '1', 'bbox_figure_1000': [0, 0, 480, 1000], 'caption_indices': [0], 'confidence': 'high'},
                                     {'label': '2', 'bbox_figure_1000': [520, 0, 1000, 1000], 'caption_indices': [1], 'confidence': 'high'}],
                          'annotation_indices': [], 'notes': []}
            items.append({'key': it['key'], 'status': 'done', 'result': result, 'model': 'fake'})
        return {'status': 'done', 'items': items}


@pytest.mark.unit
def test_a_paper_runs_through_all_stages_and_resumes_where_it_stopped(paper):
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure, FigureEntry, FigurePanel
    log = []
    client = FakeClient()
    report = fp.process_file(paper, client, lambda k, m: log.append((k, m)))
    assert report.error == ''
    s = report.stages
    assert s['assemble'].ran and s['assemble'].due == 1
    assert not s['detect'].ran                              # a plate with a printed number: no doubt
    assert s['link'].ran and s['link'].written == 1
    assert s['panels'].ran and s['panels'].written == 1
    assert [k for k, _ in client.submitted] == ['link', 'panels']
    row = Figure.get(Figure.paper_file == paper.id)
    assert row.caption.startswith('PLATE 2') and FigureEntry.select().where(FigureEntry.figure == row.id).count() == 2
    assert FigurePanel.select().where(FigurePanel.figure == row.id).count() == 2
    # the Text tab's list reads the counts back
    from desktop.services.paper_service import load_figures
    shown = load_figures(paper.paper_id)
    assert (shown[0].entries, shown[0].panels, shown[0].unmatched, shown[0].panel_state) == (2, 2, 0, 'split')
    # the cache JSON carries it
    from papermeister.figure_share import cache_path
    with open(cache_path(paper), encoding='utf-8') as f:
        assert len(json.load(f)['figures']['rows']) == 1
    # a second run submits nothing: every stage is done by its key
    client2 = FakeClient()
    report2 = fp.process_file(paper, client2, lambda k, m: None)
    assert client2.submitted == [] and report2.summary().startswith('assemble')
    assert not report2.stages['link'].ran and not report2.stages['panels'].ran


@pytest.mark.unit
def test_cancel_and_server_error_leave_the_paper_resumable(paper):
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure
    stop = {'now': False}

    def should_stop():
        return stop['now']

    class StoppingClient(FakeClient):
        def submit(self, kind, body):
            stop['now'] = True          # the user cancels while the first job is out
            return super().submit(kind, body)

    log = []
    report = fp.process_file(paper, StoppingClient(), lambda k, m: log.append((k, m)), should_stop=should_stop)
    assert report.error == 'cancelled' and any(k == 'warn' for k, _ in log)
    assert Figure.get(Figure.paper_file == paper.id).caption == ''       # nothing half-written

    report = fp.process_file(paper, FakeClient(fail_kind='link'), lambda k, m: log.append((k, m)))
    assert report.error.startswith('server:') and not report.stages['panels'].ran
    # and the normal run afterwards completes
    assert fp.process_file(paper, FakeClient(), lambda k, m: None).error == ''
    assert Figure.get(Figure.paper_file == paper.id).caption.startswith('PLATE 2')


@pytest.mark.unit
def test_no_cache_means_nothing_runs(paper, monkeypatch):
    from papermeister import figure_pipeline as fp
    from papermeister.figure_share import cache_path
    os.remove(cache_path(paper))
    report = fp.process_file(paper, FakeClient(), lambda k, m: None)
    assert 'OCR' in report.error and not report.stages['assemble'].ran


@pytest.mark.unit
def test_the_server_hint_names_the_missing_setting(monkeypatch):
    from papermeister import figure_pipeline as fp
    monkeypatch.setattr('papermeister.preferences.get_pref', lambda k, d=None: {'ocr_backend': 'serverless'}.get(k, d))
    assert 'wrapper' in fp.server_hint()
    monkeypatch.setattr('papermeister.preferences.get_pref',
                        lambda k, d=None: {'ocr_backend': 'wrapper', 'ocr_pod_url': 'http://x'}.get(k, d))
    assert fp.server_hint() == ''


@pytest.mark.unit
def test_a_job_left_on_the_server_by_a_closed_app_is_collected_later(paper):
    """Closing the app mid-run leaves the submitted job finishing on the
    server. The next start (or the next Process Figures) lands it."""
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure, FigurePanel

    class ClosingClient(FakeClient):
        def wait(self, kind, job_id, poll_seconds=0, on_progress=None, should_stop=None):
            raise fp.Cancelled()                 # the app closed while the job was out

    client = ClosingClient()
    report = fp.process_file(paper, client, lambda k, m: None)
    assert report.error == 'cancelled' and [k for k, _ in client.submitted] == ['link']
    assert Figure.get(Figure.paper_file == paper.id).caption == ''
    # next start: the finished link job lands; nothing is re-asked
    log = []
    collected = fp.collect_finished(client, lambda k, m: log.append(m))
    assert collected.jobs == 1 and collected.link_written == 1 and collected.papers == {paper.paper_id}
    assert Figure.get(Figure.paper_file == paper.id).caption.startswith('PLATE 2')
    assert any('collected captions' in m for m in log)
    # collecting again finds nothing new; then a full run only needs panels
    again = fp.collect_finished(client)
    assert again.jobs == 0 and again.settled                 # read, wrote nothing: settled
    assert fp.collect_finished(client, skip_jobs=again.settled).settled == set()   # and not read again
    reopened = FakeClient()                      # the app open again, waiting normally
    reopened.submitted = client.submitted
    report = fp.process_file(paper, reopened, lambda k, m: None)
    assert report.error == '' and [k for k, _ in reopened.submitted] == ['link', 'panels']
    assert FigurePanel.select().where(FigurePanel.figure == Figure.get(Figure.paper_file == paper.id).id).count() == 2
    assert fp.collect_finished(reopened).jobs == 0


@pytest.mark.unit
def test_the_queue_runner_never_submits_what_is_already_waiting(paper):
    """2026-09-24/25: a figure whose split was queued stayed 'due' in the DB,
    and every five-minute pass submitted it again — fifty jobs for two
    figures, a full queue, and nothing else got in."""
    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from scripts import figure_queue as fq

    client = FakeClient()
    fp.process_file(paper, client, lambda k, m: None, stages=('assemble', 'link'))
    fp.collect_finished(client)
    prompt = figure_prompts.load('panels')
    outstanding: set[str] = set()
    assert fq.submit_panels(client, paper, prompt, outstanding) == 1
    assert fq.submit_panels(client, paper, prompt, outstanding) == 0       # same pass: already out
    fresh_view = {it['key'] for k, b in client.submitted if k == 'panels' for it in b['items']}
    assert fq.submit_panels(client, paper, prompt, set(fresh_view)) == 0    # next pass, read off the server
    assert [k for k, _ in client.submitted].count('panels') == 1


@pytest.mark.unit
def test_a_finished_figure_of_a_running_job_is_still_outstanding():
    """2026-10-09: the finished figures of a big panels job still running were
    asked again in small jobs — its reply had not landed, only been made."""
    from scripts import figure_queue as fq

    class Server:
        def jobs(self):
            return [{'job_id': 'p-1', 'kind': 'panels', 'status': 'processing'},
                    {'job_id': 'p-2', 'kind': 'panels', 'status': 'done'}]

        def job(self, kind, job_id):
            if job_id == 'p-2':
                return {'items': [{'key': 'collectable', 'status': 'done'}]}
            return {'items': [{'key': 'answered', 'status': 'done'},
                              {'key': 'running', 'status': 'processing'},
                              {'key': 'waiting', 'status': 'queued'}]}

    assert fq.outstanding_keys(Server()) == {'answered', 'running', 'waiting'}


@pytest.mark.unit
def test_a_batch_finishes_its_splits_before_the_next_batch_links(paper, monkeypatch):
    """The server is first in, first out. A batch's splits submitted after the
    next batch's captions would wait behind a day of captions — so while a
    batch has splits (or captions) still to ask for, the next batch's link
    waits."""
    from collections import Counter
    from types import SimpleNamespace

    from papermeister import figure_prompts
    from papermeister.models import Paper, PaperFile
    from scripts import figure_queue as fq

    other = PaperFile.create(paper=Paper.create(title='Kim 1999'), path='kim.pdf', hash='cd' * 32, status='processed')
    a = fq.Batch('A', 'first', [paper.id])
    b = fq.Batch('B', 'second', [other.id])
    # A's captions are in and its splits did not all fit this pass
    sweep = {'sweep_done': True, 'sweep_round': 0, 'sweep_walking': False}
    monkeypatch.setattr(fq, 'batch_state', lambda batch, *rest: (
        {'link_left': 0, 'link_out': 0, 'panels_due': 1, **sweep} if batch.key == 'A'
        else {'link_left': 1, 'link_out': 0, 'panels_due': 0, **sweep}))
    monkeypatch.setattr(fq, 'submit_batch_panels', lambda *a, **k: 0)
    linked = []
    monkeypatch.setattr(fq, 'submit_batch_link', lambda client, batch, *rest: linked.append(batch.key) or 1)
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')
    done: set = set()
    fq.fill_queue(FakeClient(), [a, b], {}, done, set(), 100, link, panels,
                  SimpleNamespace(per_item=80), Counter())
    assert linked == [] and done == set()


@pytest.mark.unit
def test_a_batch_waiting_only_on_its_captions_lets_the_next_batch_link(paper, monkeypatch):
    """2026-10-09: holding the next batch's link while a batch only waited on
    its captions drained the server queue to nothing at every small batch —
    four workers idle. With nothing of its own to put in, the batch lets the
    next one go; when its captions land, its splits still go in ahead of the
    next batch's (the walk is in batch order)."""
    from collections import Counter
    from types import SimpleNamespace

    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from papermeister.models import Paper, PaperFile
    from scripts import figure_queue as fq

    other = PaperFile.create(paper=Paper.create(title='Kim 1999'), path='kim.pdf', hash='cd' * 32, status='processed')
    monkeypatch.setattr(fq, 'pages_of', lambda pf: PAGES)
    a = fq.Batch('A', 'first', [paper.id])
    b = fq.Batch('B', 'second', [other.id])
    client = FakeClient()
    state, done = {}, set()
    args = SimpleNamespace(per_item=80)
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')

    # pass 1: A's link goes out, and — A having nothing more to ask — B's too
    fq.fill_queue(client, [a, b], state, done, set(), 100, link, panels, args, Counter())
    assert [(k, body['file_hash']) for k, body in client.submitted] == [('link', paper.hash), ('link', other.hash)]
    # the captions land; pass 2: A's splits before B's
    fp.collect_finished(client)
    fq.fill_queue(client, [a, b], state, done, set(), 100, link, panels, args, Counter())
    splits = [body['file_hash'] for k, body in client.submitted[2:] if k == 'panels']
    assert splits and splits[0] == paper.hash and 'A' in done


@pytest.mark.unit
def test_replies_that_gave_no_caption_still_show_in_the_log():
    """2026-10-09: 86 link replies skipped 161 figures and the log said
    nothing — it looked like the replies never landed."""
    from papermeister.figure_pipeline import CollectReport

    assert CollectReport().summary() == 'nothing to collect'
    report = CollectReport(link_missed=5)
    assert '5 figure(s) the reply gave no caption for' in report.summary()


@pytest.mark.unit
def test_captions_copied_to_twin_entries_show_in_the_log(paper):
    """2026-10-20: the log said 45 captions on 9 papers while 89 rows landed
    on 17 — the copies onto other library entries of the same PDF went
    uncounted, and the log and the DB looked out of step."""
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure, Paper, PaperFile

    class ClosingClient(FakeClient):
        def wait(self, kind, job_id, poll_seconds=0, on_progress=None, should_stop=None):
            raise fp.Cancelled()

    client = ClosingClient()
    assert fp.process_file(paper, client, lambda k, m: None).error == 'cancelled'
    twin = PaperFile.create(paper=Paper.create(title='Lee 2004 (again)'), path='lee2.pdf', hash=HASH, status='processed')
    for row in Figure.select().where(Figure.paper_file == paper.id):
        data = {k: v for k, v in row.__data__.items() if k != 'id'}
        Figure.create(**{**data, 'paper': twin.paper_id, 'paper_file': twin.id})

    collected = fp.collect_finished(client)
    assert collected.link_written == 1 and collected.link_copied == 1
    assert '1 caption(s) copied to other library entries of the same PDF' in collected.summary()
    assert Figure.get(Figure.paper_file == twin.id).caption.startswith('PLATE 2')
    assert fp.CollectReport(link_copied=3).summary() != 'nothing to collect'


@pytest.mark.unit
def test_status_shows_the_batch_under_way_however_many_are_done(paper):
    """2026-10-08: `--status` listed the first twelve batches; a hundred
    batches in, all twelve read `done` and the batch being worked on never
    showed. Done batches fold into one line; the one under way is in full."""
    from papermeister import figure_prompts
    from scripts import figure_queue as fq

    done_batches = [fq.Batch(f'd{i}', f'done {i}', [paper.id]) for i in range(20)]
    now = fq.Batch('N', 'Invertebrate', [paper.id, paper.id])
    following = [fq.Batch(f'n{i}', f'later {i}', [paper.id] * (i + 1)) for i in range(5)]
    state = {'cursor': {'N': 1}}
    lines = fq.status_lines(done_batches + [now] + following, state, {b.key for b in done_batches},
                            set(), figure_prompts.load('panels')['version'])

    assert lines[0].startswith('done   20 batch(es), 20 file(s)')
    assert lines[1].startswith('now') and 'Invertebrate' in lines[1] and 'link asked 1/2' in lines[1]
    assert [ln.split()[1] for ln in lines[2:5]] == ['n0', 'n1', 'n2']
    assert lines[5] == 'then   2 batch(es), 9 file(s)'


@pytest.mark.unit
def test_a_failed_reattach_left_for_a_person_does_not_hold_the_batch_open(paper):
    """2026-09-30: 29 rows whose panels could not be re-attached to their
    new entries were flagged for a person — and counted as the batch's
    pending work, so the pilot never finished and the queue ran dry."""
    import json

    from papermeister import figure_panels
    from scripts import figure_queue as fq

    class Row:
        def __init__(self, reasons):
            self.uncertain_reasons_json = json.dumps(reasons)
    flagged = Row([figure_panels.ENTRIES_CHANGED_UNMAPPED])
    fresh = Row([])
    assert fq._pending_rematch([flagged, fresh]) == [fresh]
    assert fq._pending_rematch([flagged]) == []


@pytest.mark.unit
def test_process_figures_waits_for_what_the_runner_already_submitted(paper):
    """The app's Process Figures used to resubmit a paper the queue runner
    had already asked for. Now items already waiting on the server are
    waited for, not submitted again."""
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure, FigurePanel

    runner = FakeClient()                                  # the runner's view: link done, panels queued
    fp.process_file(paper, runner, lambda k, m: None, stages=('assemble', 'link'))
    fp.collect_finished(runner)
    from papermeister import figure_panels, figure_prompts
    v = figure_prompts.load('panels')['version']
    rows = figure_panels.split_targets(paper, v).due
    queued_body = {'items': [figure_panels.panel_item(r, v) for r in rows]}

    class AppClient(FakeClient):
        """The server holds the runner's queued panels job."""
        def jobs(self, kind=None, status=None):
            own = super().jobs(kind, status)
            return own + ([{'job_id': 'runner-panels', 'kind': 'panels', 'status': 'queued',
                            'total': len(queued_body['items']), 'done': 0}] if kind in (None, 'panels') else [])

        def job(self, kind, job_id):
            if job_id == 'runner-panels':
                return {'items': [{'key': it['key'], 'status': 'queued'} for it in queued_body['items']]}
            return super().job(kind, job_id)

        def wait(self, kind, job_id, poll_seconds=0, on_progress=None, should_stop=None):
            if job_id == 'runner-panels':
                return self._answer('panels', queued_body)
            return super().wait(kind, job_id, poll_seconds, on_progress, should_stop)

    app = AppClient()
    log = []
    report = fp.process_file(paper, app, lambda k, m: log.append(m))
    assert report.error == ''
    assert [k for k, _ in app.submitted] == []                          # nothing submitted twice
    assert any('already on the server' in m for m in log)
    row = Figure.get(Figure.paper_file == paper.id)
    assert FigurePanel.select().where(FigurePanel.figure == row.id).count() == 2   # and the reply landed


@pytest.mark.unit
def test_a_job_that_fell_out_of_the_servers_list_is_still_seen_and_collected(paper):
    """2026-10-06: the server lists at most 1000 jobs (100 by default). The
    runner's earlier link jobs left the list before they finished, their
    replies never landed and the batch closed — 2,502 figures unlinked."""
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure
    from scripts import figure_queue as fq

    class ShortList(FakeClient):
        def jobs(self, kind=None, status=None):
            return []                       # everything has scrolled out of the list

        def submit(self, kind, body):
            super().submit(kind, body)
            return {'job_id': f'{kind}-{len(self.submitted) - 1}'}   # an id `job()` can read back

    inner = ShortList()
    fp.process_file(paper, FakeClient(), lambda k, m: None, stages=('assemble',))
    state: dict = {}
    client = fq.TrackedClient(inner, state)
    from papermeister import figure_link, figure_prompts
    pages = fp._pages_of(paper)
    prompt = figure_prompts.load('link')
    assert fq.submit_link(client, paper, pages, prompt, figure_link.MAX_ITEM_WEIGHT, set()) >= 1
    assert list(state['open_jobs'].values()) == ['link']
    assert [j['kind'] for j in client.jobs(kind='link')] == ['link']       # fetched by id
    assert fp.collect_finished(inner).jobs == 0                            # the bare list sees nothing
    report = fp.collect_finished(client)
    assert report.link_written >= 1
    assert Figure.select().where((Figure.paper_file == paper.id) & (Figure.link_key != '')).count() >= 1
    report = fp.collect_finished(client)                                   # read again: unchanged → settled
    client.forget(report.settled)
    assert state['open_jobs'] == {}


@pytest.mark.unit
def test_a_panels_reply_that_failed_counts_one_attempt_not_one_per_pass(paper):
    """2026-10-13/14: a panels job finished with one figure timed out. Its
    row had no digest to say the reply was read, so every five-minute pass
    landed the job again — 475 attempts and as many Zotero pushes."""
    from papermeister import figure_pipeline as fp
    from papermeister.models import Figure

    class TimedOut(FakeClient):
        def _answer(self, kind, body):
            answer = super()._answer(kind, body)
            if kind == 'panels':
                answer['status'] = 'done_with_errors'
                for item in answer['items']:
                    item.update(status='budget_exhausted', result=None, error='session exceeded 600s')
            return answer

    client = TimedOut()
    fp.process_file(paper, client, lambda k, m: None, stages=('assemble', 'link'))
    fp.collect_finished(client)
    from papermeister import figure_panels, figure_prompts
    v = figure_prompts.load('panels')['version']
    row = Figure.get(Figure.paper_file == paper.id)
    client.submitted.append(('panels', {'items': [figure_panels.panel_item(row, v)]}))
    settled: set = set()
    for _ in range(3):                                # three passes of the runner
        report = fp.collect_finished(client, skip_jobs=settled)
        settled |= report.settled
    assert 'panels-1' in settled
    assert Figure.get_by_id(row.id).panel_attempts == 1


@pytest.mark.unit
def test_one_runner_at_a_time(tmp_path):
    """Two passes at once would each submit what the other just put on the
    server. The second runner — a tick finding the last one still busy —
    is turned away, and the lock goes when the holder lets go."""
    from scripts import figure_queue as fq

    path = str(tmp_path / 'figure_queue.lock')
    first, second = fq.RunLock(path), fq.RunLock(path)
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


@pytest.mark.unit
def test_a_paused_tick_does_nothing_and_leaves_the_stop_file(paper, tmp_path):
    """The stop file pauses ticks. A tick must not remove it — the next one
    five minutes later would run again — and must not touch the server."""
    from types import SimpleNamespace

    from scripts import figure_queue as fq

    stop = tmp_path / 'figure_queue.stop'
    stop.write_text('')
    client = FakeClient()
    args = SimpleNamespace(stop_file=str(stop))
    assert fq.tick(args, client, [fq.Batch('A', 'first', [paper.id])], {}, set(), None, None) == 0
    assert stop.exists()
    assert client.submitted == []


@pytest.mark.unit
def test_a_tick_past_its_budget_submits_nothing_more(paper, monkeypatch):
    """A tick that spent its time stops starting new work, so it ends before
    the next one is due; the walk resumes there next tick."""
    from collections import Counter
    from types import SimpleNamespace

    from papermeister import figure_prompts
    from scripts import figure_queue as fq

    monkeypatch.setattr(fq, 'pages_of', lambda pf: PAGES)
    monkeypatch.setattr(fq, 'save_state', lambda state: None)
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')
    batch = fq.Batch('A', 'first', [paper.id])
    client = FakeClient()
    spent = SimpleNamespace(per_item=80, max_queue=100, deadline=0.0)
    state: dict = {}
    assert fq.one_pass(client, [batch], state, set(), link, panels, spent, Counter()) is True
    assert client.submitted == []
    assert state.get('cursor', {}).get('A', 0) == 0          # nothing walked past

    fresh = SimpleNamespace(per_item=80, max_queue=100, deadline=None)
    fq.one_pass(client, [batch], state, set(), link, panels, fresh, Counter())
    assert [k for k, _ in client.submitted] == ['link']


class DetectingClient(FakeClient):
    """FakeClient that also answers detect (no figures on the page) and can
    answer link by skipping every figure, the way a model that finds no
    explanation does — the same answer every time, as the server's cache gives."""

    def __init__(self, skip_link=False):
        super().__init__()
        self.skip_link = skip_link

    def _answer(self, kind, body):
        if kind == 'detect':
            return {'status': 'done', 'items': [
                {'key': it['key'], 'status': 'done', 'model': 'fake',
                 'result': {'figures': [], 'dismiss': [], 'pages_consulted': [it['page']], 'notes': []}}
                for it in body['items']]}
        if kind == 'link' and self.skip_link:
            return {'status': 'done', 'items': [
                {'key': it['key'], 'status': 'done', 'model': 'fake',
                 'result': {'figures': [], 'pages_consulted': [1, 2], 'notes': [],
                            'skipped': [{'figure_id': f['figure_id'], 'reason': 'explanation_not_found'}
                                        for f in it['figures'] if not f['locked']]}}
                for it in body['items']]}
        return super()._answer(kind, body)


def _with_pages(paper, pages):
    from papermeister.paths import OCR_JSON_DIR
    from papermeister.text_extract import ocr_json_filename
    with open(os.path.join(OCR_JSON_DIR, ocr_json_filename(paper)), 'w', encoding='utf-8') as f:
        json.dump({'pages': [{'page': i, 'markdown': t} for i, t in enumerate(pages)]}, f)


@pytest.mark.unit
def test_the_queue_detects_a_doubted_page_before_asking_its_captions(paper):
    """The queue never ran detect: a plate the OCR broke into 37 pieces was
    captioned piece by piece, or not at all (2026-11-29, Reed 1917). Now the
    walk asks detect first and leaves the paper's captions to the sweep,
    which runs once the new boxes are in; the batch ends with a sweep that
    finds nothing more to ask."""
    from collections import Counter
    from types import SimpleNamespace

    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from scripts import figure_queue as fq

    pages = PAGES + [block('Caption', (100, 100, 900, 160), 'Fig. 5. Section of the Dumugol Formation at Mungyeong.')]
    _with_pages(paper, pages)
    client = DetectingClient()
    batch = fq.Batch('A', 'first', [paper.id])
    state, done = {}, set()
    args = SimpleNamespace(per_item=80)
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')

    def run_pass():
        fq.fill_queue(client, [batch], state, done, set(), 100, link, panels, args, Counter())
        return fp.collect_finished(client)

    run_pass()
    assert [k for k, _ in client.submitted] == ['detect']            # captions wait for the boxes
    assert 'A' not in done
    run_pass()
    assert [k for k, _ in client.submitted] == ['detect', 'link']    # the sweep asks for them
    run_pass()
    assert [k for k, _ in client.submitted] == ['detect', 'link', 'panels']
    assert 'A' in done and 'A' not in state.get('sweep', {})


@pytest.mark.unit
def test_a_figure_that_gets_the_same_answer_again_is_not_asked_forever(paper):
    """A skipped figure that gets the very same reply again counts no attempt
    (a collect reading an old job must not), so a queue that re-asked every
    figure still due would ask it forever: the request the server already
    answered the same way is not sent again, and the batch ends."""
    from collections import Counter
    from types import SimpleNamespace

    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from papermeister.models import Figure
    from scripts import figure_queue as fq

    client = DetectingClient(skip_link=True)
    batch = fq.Batch('A', 'first', [paper.id])
    state, done = {}, set()
    args = SimpleNamespace(per_item=80)
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')
    for _ in range(fq.MAX_SWEEPS + 3):
        if 'A' in done:
            break
        fq.fill_queue(client, [batch], state, done, set(), 100, link, panels, args, Counter())
        fp.collect_finished(client)
    kinds = [k for k, _ in client.submitted]
    # asked at attempt 0, again at attempt 1 (a wider reading set, here the
    # same whole text), then the same request would only get the same answer
    assert kinds == ['link', 'link'] and 'A' in done
    plate = Figure.get(Figure.paper_file == paper.id, Figure.page == 2)
    assert plate.caption == '' and plate.link_attempts == 1


def _collections(*names):
    """Zotero folders: the first a root, each next one a child of the one before."""
    from papermeister.models import Folder, Source
    source = Source.create(name='Zotero', source_type='zotero')
    folders, parent = [], None
    for name in names:
        parent = Folder.create(source=source, name=name, parent=parent)
        folders.append(parent)
    return folders


def _file_in(folder, title, digit, status='processed'):
    from papermeister.models import Paper, PaperFile, PaperFolder
    pf = PaperFile.create(paper=Paper.create(title=title), path=f'{title}.pdf', hash=digit * 64, status=status)
    PaperFolder.create(paper=pf.paper_id, folder=folder)
    _with_pages(pf, PAGES)
    return pf


def _queue_args():
    from types import SimpleNamespace
    return SimpleNamespace(pilot='', collections=None, max_pages=200, per_item=80)


@pytest.mark.unit
def test_a_pdf_that_finishes_ocr_after_its_collection_was_planned_is_picked_up(paper):
    """2026-12-02: the new collection 한지 was planned while its 12 PDFs were
    in OCR — an empty list, done at once, and nothing looked again. Now a
    pass adds the file once it is processed, reopens the finished batches it
    belongs to (the collection and its parent), and walks only the new file."""
    from collections import Counter

    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from papermeister.models import Figure, PaperFolder
    from scripts import figure_queue as fq

    root, child = _collections('Other Topics', 'Hanji')
    PaperFolder.create(paper=paper.paper_id, folder=child)
    new = _file_in(child, 'kim', 'c', status='pending')
    state, done = {}, set()
    args = _queue_args()
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')
    batches = fq.plan_batches(args, state)
    assert [(b.name, b.file_ids) for b in batches] == [('Other Topics', [paper.id]), ('Hanji', [paper.id])]
    client = FakeClient()

    def run_until_done():
        for _ in range(8):
            fq.refresh_batches(batches, state, done, args.max_pages)
            fq.fill_queue(client, batches, state, done, set(), 100, link, panels, args, Counter())
            fp.collect_finished(client)
            if done == {b.key for b in batches}:
                return
        raise AssertionError(f'not done: {done}')

    run_until_done()
    before = len(client.submitted)
    assert fq.refresh_batches(batches, state, done, args.max_pages) == 0      # still in OCR

    new.status = 'processed'
    new.save()
    assert fq.refresh_batches(batches, state, done, args.max_pages) == 2
    assert done == set() and all(b.file_ids == [paper.id, new.id] for b in batches)
    assert all(state['cursor'][b.key] == 1 for b in batches)
    run_until_done()
    asked = {body['file_hash'] for _, body in client.submitted[before:]}
    assert asked == {new.hash}                                 # the walked file is not asked again
    assert Figure.get(Figure.paper_file == new.id).caption.startswith('PLATE 2')
    assert not state.get('sweep')


@pytest.mark.unit
def test_a_pdf_already_on_a_list_is_not_added_to_another(paper):
    """Figures are per file: a PDF filed in a second collection after its
    first was walked has nothing more to ask, and walking it again would
    re-send what the server already answered (2026-12-03: 361 trilobite OA
    PDFs, walked as their own collection, are also in the year collections)."""
    from papermeister.models import PaperFolder
    from scripts import figure_queue as fq

    (oa,), (years,) = _collections('OA'), _collections('1990s')
    PaperFolder.create(paper=paper.paper_id, folder=oa)
    state, done = {}, set()
    batches = fq.plan_batches(_queue_args(), state)
    done.update(b.key for b in batches)
    PaperFolder.create(paper=paper.paper_id, folder=years)
    new = _file_in(years, 'kim', 'c')
    assert fq.refresh_batches(batches, state, done, 200) == 1
    assert [(b.name, b.file_ids) for b in batches] == [('OA', [paper.id]), ('1990s', [new.id])]
    assert done == {str(oa.id)}


@pytest.mark.unit
def test_a_pdf_over_the_page_cap_is_read_once(paper, monkeypatch):
    """The look for new files runs every pass; a 300-page cache read every
    five minutes would be most of a tick. Its page count is remembered."""
    from papermeister.models import PaperFolder
    from scripts import figure_queue as fq

    (folder,) = _collections('Abstracts')
    PaperFolder.create(paper=paper.paper_id, folder=folder)
    reads = []
    monkeypatch.setattr(fq, '_page_count', lambda pf: reads.append(pf.id) or 300)
    state, done = {}, set()
    batches = fq.plan_batches(_queue_args(), state)
    assert batches[0].file_ids == [] and state['long_files'] == {str(paper.id): 300}
    for _ in range(3):
        assert fq.refresh_batches(batches, state, done, 200) == 0
    assert reads == [paper.id]
    assert fq.refresh_batches(batches, state, done, 400) == 1        # a higher cap takes it in


@pytest.mark.unit
def test_a_reopened_batch_sweeps_only_its_new_files(paper):
    """A finished batch forgets what it asked. Swept again from the top, its
    old files' figures the replies skipped would be asked once more — so a
    reopened batch's sweep starts at its first new file."""
    from collections import Counter

    from papermeister import figure_pipeline as fp
    from papermeister import figure_prompts
    from papermeister.models import PaperFolder
    from scripts import figure_queue as fq

    (folder,) = _collections('Hanji')
    PaperFolder.create(paper=paper.paper_id, folder=folder)
    state, done = {}, set()
    args = _queue_args()
    link, panels = figure_prompts.load('link'), figure_prompts.load('panels')
    batches = fq.plan_batches(args, state)
    client = DetectingClient(skip_link=True)

    def run_until_done():
        for _ in range(fq.MAX_SWEEPS + 4):
            fq.refresh_batches(batches, state, done, args.max_pages)
            fq.fill_queue(client, batches, state, done, set(), 100, link, panels, args, Counter())
            fp.collect_finished(client)
            if done:
                return
        raise AssertionError('not done')

    run_until_done()
    before = len(client.submitted)
    new = _file_in(folder, 'kim', 'c')
    run_until_done()
    assert [(k, body['file_hash']) for k, body in client.submitted[before:]] == [('link', new.hash)] * 2
