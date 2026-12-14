"""i2m 3-D models cached on the server (devlog 20261214_P01)."""
import base64
import gzip
import io
import json
import struct

import pytest
from django.core.management import call_command

from assistant import tools
from library import recon
from library.models import Document, Figure, FigureEntry, FigurePanel, ReconModel, Stage
from pipeline import figs_stage, recon_stage
from pipeline.models import StageRun

from .test_assistant import PAGE_1, add_doc


@pytest.fixture
def recon_dir(settings, data_dir):
    settings.PMSERVER_RECON_DIR = data_dir / 'recon'
    settings.PMSERVER_I2M_URL = 'http://i2m.test/i2m'
    return settings.PMSERVER_RECON_DIR


def png_uri(colour=(200, 50, 50)) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (8, 6), colour).save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def model_data(key='552_3a', relief=0.93) -> dict:
    b64 = lambda raw: base64.b64encode(raw).decode()  # noqa: E731
    return {'V': b64(struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 1, .5)), 'F': b64(struct.pack('<3I', 0, 1, 2)),
            'Cp': b64(struct.pack('<9f', *[.1] * 9)), 'Cr': b64(struct.pack('<9f', *[.9] * 9)),
            'mask_png': png_uri(), 'parts_png': png_uri((0, 90, 200)),
            'legend': [{'name': 'glabella', 'color': '#e69f00'}],
            'stats': {'width_px': 8, 'height_px': 6, 'relief_E': relief, 'symmetry': 0.92, 'vertices': 3, 'faces': 1},
            'source': {'key': key, 'specimen': 'IPUM 24407', 'desc': 'cranidium, dorsal view', 'version': 'ee15bc36f952',
                       'updated': '2026-11-21T00:58:21Z'},
            'gate': {'accepted': True, 'why': None}}


def plate(doc, entries, panels, box=(67, 67, 961, 938), page=0):
    """A figure with caption entries [(label, description)] and panels [(label, entry order, box)]."""
    fig = Figure.objects.create(document=doc, file_hash=doc.sha256, page=page, name='Plate 2',
                                bbox_page_1000=json.dumps(list(box)))
    for i, (label, desc) in enumerate(entries):
        FigureEntry.objects.create(figure=fig, order=i, label=label, description=desc)
    for i, (label, order, pbox) in enumerate(panels):
        FigurePanel.objects.create(figure=fig, order=i, label=label, bbox_figure_1000=json.dumps(list(pbox)),
                                   entry_orders_json=json.dumps([order]))
    return fig


# ── the cache ───────────────────────────────────────────────────────────────

def test_mesh_packs_and_unpacks_to_the_same_bytes():
    data = model_data()
    arrays = recon.unpack_mesh(recon.pack_mesh(data))
    assert {k: base64.b64encode(v).decode() for k, v in arrays.items()} == {k: data[k] for k in ('V', 'F', 'Cp', 'Cr')}
    with pytest.raises(ValueError):
        recon.unpack_mesh(gzip.compress(b'not a mesh'))


def test_saved_model_reads_back_in_i2ms_shape(recon_dir, users, api):
    doc = add_doc(api, 'alice', 'a', [PAGE_1])
    fig = plate(doc, [('3a', 'cranidium, dorsal view')], [('3a', 0, (8, 240, 346, 448))])
    data = model_data()
    m = recon.save_model(doc, fig, 0, [67, 67, 961, 938], '3a', [8, 240, 346, 448], data, key='552_3a',
                         origin=ReconModel.INDEX)
    d = recon.model_dir('552_3a', doc.sha256)
    assert {p.name for p in d.iterdir()} == {'mesh.bin.gz', 'mask.webp', 'parts.webp'}
    assert recon.has_files(m) and m.relief_e == 0.93 and m.version == 'ee15bc36f952' and m.made_at.year == 2026
    out = recon.model_json(m)
    assert out['V'] == data['V'] and out['F'] == data['F'] and out['Cr'] == data['Cr']
    assert out['mask_png'].startswith('data:image/webp;base64,') and out['legend'] == data['legend']
    assert out['source']['label'] == '3a' and out['source']['figure_name'] == 'Plate 2'
    with pytest.raises(ValueError):
        recon.save_model(doc, fig, 0, [0, 0, 1, 1], '', [], data, key='../x', origin=ReconModel.INDEX)


# ── which panels ────────────────────────────────────────────────────────────

@pytest.mark.parametrize('text, dorsal, views', [
    ('Leiocoryphe halei Winston & Nicholls, n. sp. Holotype cranidium, dorsal and side views, ×4, UT 12572',
     True, ['dorsal', 'side']),
    ('Cranidium, holotype, SUI 99234, dorsal, anterior, ventral, right lateral, and oblique views, x5',
     True, ['dorsal', 'anterior', 'ventral', 'right lateral', 'oblique']),
    ('Cranidium, dorsal and oblique frontal views', True, ['dorsal', 'oblique frontal']),
    ('cranidium, anterior and lateral views, × 5, dorsal view', True, ['anterior', 'lateral', 'dorsal']),
    ('Hypagnostus correctus; cranidium; × 10; dorsal views; internal moulds', True, ['dorsal']),
    ('pygidium, dorsal view', False, ['dorsal']),
    ('cranidium and pygidium, dorsal views', False, ['dorsal']),       # the last sclerite before "dorsal"
    ('cranidium, lateral view', False, []),
])
def test_dorsal_cranidium_and_its_views(text, dorsal, views):
    assert recon.is_dorsal_cranidium(text) is dorsal
    assert recon.views(text) == views


def test_dorsal_panels_follow_the_entrys_views(db, users, api, data_dir):
    doc = add_doc(api, 'alice', 'p', [PAGE_1])
    fig = plate(doc, [('1', 'Olenellus sp., cranidium, dorsal, lateral and anterior views'),
                      ('2', 'Olenellus sp., pygidium, dorsal view'),
                      ('3', 'Olenellus sp., cranidium, dorsal and lateral views')],
                [('1a', 0, (0, 0, 100, 100)), ('1b', 0, (100, 0, 200, 100)), ('1c', 0, (200, 0, 300, 100)),
                 ('2', 1, (300, 0, 400, 100)), ('3a', 2, (0, 200, 100, 300))])
    # entry 3 lists two views but shows one panel: unclear, left out
    assert [p.label for p in recon.dorsal_cranidium_panels(fig)] == ['1a']


# ── matching ────────────────────────────────────────────────────────────────

def test_matching_by_box_then_overlap_and_label_then_box(db, users, api, data_dir):
    doc = add_doc(api, 'alice', 'm', [PAGE_1])
    a = plate(doc, [], [('3a', 0, (8, 240, 346, 448)), ('3a', 0, (400, 240, 700, 448)), ('4', 0, (0, 500, 300, 700))])
    folded = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, bbox_page_1000='[67, 67, 961, 938]',
                                   dismissed=True)
    figs = list(Figure.objects.filter(document=doc))
    assert recon.match_figure(figs, 0, [67, 67, 961, 938]) == (a, 'exact')      # shown before folded
    assert recon.match_figure(figs, 0, [70, 70, 960, 940]) == (a, 'iou')
    assert recon.match_figure(figs, 0, [0, 0, 100, 100]) == (None, 'none')
    assert recon.match_figure(figs, 1, [67, 67, 961, 938]) == (None, 'none')
    panels = list(a.panels.all())
    assert recon.match_panel(panels, '3a', [410, 250, 690, 440]).order == 1          # label repeats: by box
    assert recon.match_panel(panels, '4', None).order == 2
    assert recon.match_panel(panels, 'x', [5, 505, 300, 700]).order == 2            # no label: by box
    assert recon.match_panel(panels, 'x', [900, 900, 950, 950]) is None
    assert folded.pk


def test_import_caches_matched_models_and_reports_the_rest(recon_dir, users, api, tmp_path, monkeypatch):
    doc = add_doc(api, 'alice', 'i', [PAGE_1])
    fig = plate(doc, [('3a', 'cranidium, dorsal')], [('3A', 0, (8, 240, 346, 448))])
    rows = [{'key': '552_3a', 'file_hash': doc.sha256, 'page': 0, 'bbox': [67, 67, 961, 938], 'label': '3a',
             'panel_bbox_figure_1000': [8.0, 240.0, 346.0, 448.0], 'specimen': 'IPUM 24407', 'desc': 'cranidium',
             'version': 'ee15bc36f952', 'updated': '2026-11-21T00:58:21Z'},
            {'key': '9_1', 'file_hash': 'f' * 64, 'page': 3, 'bbox': [0, 0, 10, 10], 'label': '1', 'version': 'v'}]
    index = tmp_path / 'index.jsonl'
    index.write_text('\n'.join(json.dumps(r) for r in rows + rows[:1]))
    fetched = []

    class Resp:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    monkeypatch.setattr('requests.Session.get', lambda self, url, timeout: fetched.append(url) or Resp(model_data()))
    out = io.StringIO()
    call_command('import_recon', index=str(index), stdout=out)
    assert 'to fetch: 1' in out.getvalue() and not ReconModel.objects.exists()       # dry run
    call_command('import_recon', index=str(index), execute=True, report=str(tmp_path / 'r.tsv'), stdout=out)
    m = ReconModel.objects.get()
    assert (m.key, m.figure, m.label, m.origin) == ('552_3a', fig, '3A', 'index')    # the server's panel label
    assert fetched == ['http://i2m.test/i2m/recon/552_3a.json']
    assert '9_1\t' + 'f' * 64 in (tmp_path / 'r.tsv').read_text()
    out = io.StringIO()
    call_command('import_recon', index=str(index), execute=True, stdout=out)         # again: nothing to fetch
    assert 'cached already: 1' in out.getvalue() and len(fetched) == 1


# ── the stage ───────────────────────────────────────────────────────────────

def test_stage_sends_dorsal_cranidia_once_and_keeps_refusals(recon_dir, users, api, monkeypatch):
    doc = add_doc(api, 'alice', 's', [PAGE_1])
    Document.objects.filter(pk=doc.pk).update(figs_state=Stage.DONE)
    fig = plate(doc, [('1', 'Redlichia sp., cranidium, dorsal view'), ('2', 'Redlichia sp., cranidium, dorsal view')],
                [('1', 0, (0, 0, 400, 400)), ('2', 1, (500, 0, 900, 400))])
    sent = []

    def fake_make(image, sha, page, box, label):
        sent.append(label)
        if label == '2':
            return {'gate': {'accepted': False, 'why': 'asymmetric'}, 'source': {'version': 'v1'}}
        return model_data(key='x')
    monkeypatch.setattr(recon, 'panel_image', lambda f, p: b'png')
    monkeypatch.setattr(recon_stage, 'make', fake_make)

    run = recon_stage.enqueue(doc)
    assert recon_stage.run_pass()['made'] == 1 and sent == ['1', '2']
    run.refresh_from_db()
    assert run.state == StageRun.DONE
    made = ReconModel.objects.get(accepted=True)
    assert made.key == f'pm{fig.pk}_0' and made.origin == 'generated' and recon.has_files(made)
    assert made.description == 'Redlichia sp., cranidium, dorsal view'    # from the entry: i2m names none
    assert json.loads(ReconModel.objects.get(accepted=False).gate_json)['why'] == 'asymmetric'
    recon_stage.enqueue(doc)
    assert recon_stage.run_pass() == {'documents': 1, 'made': 0, 'refused': 0, 'down': 0} and len(sent) == 2


def test_stage_waits_when_i2m_is_down(recon_dir, users, api, monkeypatch):
    doc = add_doc(api, 'alice', 'd', [PAGE_1])
    Document.objects.filter(pk=doc.pk).update(figs_state=Stage.DONE)
    plate(doc, [('1', 'cranidium, dorsal view')], [('1', 0, (0, 0, 400, 400))])
    monkeypatch.setattr(recon, 'panel_image', lambda f, p: b'png')

    def down(*a):
        raise recon_stage.Down('ConnectionError')
    monkeypatch.setattr(recon_stage, 'make', down)
    run = recon_stage.enqueue(doc)
    assert recon_stage.run_pass()['down'] == 1
    run.refresh_from_db()
    assert run.state == StageRun.PENDING and run.next_check_at and not ReconModel.objects.exists()


def test_finished_figures_queue_the_stage(recon_dir, users, api):
    doc = add_doc(api, 'alice', 'f', [PAGE_1])
    run = StageRun.objects.get_or_create(document=doc, stage=StageRun.FIGS)[0]
    run.priority = StageRun.UPLOAD
    figs_stage._finish(run, Stage.DONE, '')
    assert StageRun.objects.get(document=doc, stage=StageRun.RECON).priority == StageRun.UPLOAD


# ── showing it ──────────────────────────────────────────────────────────────

def test_figure_page_viewer_json_and_mcp(recon_dir, users, api, client, monkeypatch):
    alice, bob = users
    doc = add_doc(api, 'alice', 'v', [PAGE_1])
    fig = plate(doc, [('3a', 'cranidium, dorsal')], [('3a', 0, (8, 240, 346, 448)), ('4', 0, (400, 240, 700, 448))])
    recon.save_model(doc, fig, 0, [67, 67, 961, 938], '3a', [8, 240, 346, 448], model_data(), key='552_3a',
                     origin=ReconModel.INDEX)
    client.force_login(alice)
    page = client.get(f'/d/{doc.sha256}?tab=figs').content.decode()
    assert page.count('<a class="r3d"') == 1 and f'/d/{doc.sha256}/recon/552_3a' in page
    assert 'class="segctl"' in page and '<dialog class="r3d"' in page                 # overlay and 3-D viewer
    assert page.count('class="chip3d"') == 2                  # the Figures tab and the figure's heading
    assert client.get(f'/d/{doc.sha256}').content.decode().count('class="chip3d"') == 1   # any tab: on Figures
    assert f'data-parts="/d/{doc.sha256}/recon/552_3a/parts.webp"' in page and 'class="seg fitted"' in page
    assert client.get(f'/d/{doc.sha256}/recon/552_3a')['X-Frame-Options'] == 'SAMEORIGIN'
    viewer = client.get(f'/d/{doc.sha256}/recon/552_3a')
    assert viewer.status_code == 200 and f'/d/{doc.sha256}/recon/552_3a.json' in viewer.content.decode()
    data = client.get(f'/d/{doc.sha256}/recon/552_3a.json').json()
    assert data['F'] == model_data()['F'] and data['source']['key'] == '552_3a'
    assert client.get(f'/d/{doc.sha256}/recon/nope').status_code == 404

    ctx = tools.Context(user=alice, url=lambda path: 'http://testserver' + path)
    out = tools.get_figure(ctx, fig.pk, include_image=False)
    assert out['panels'][0]['model_3d']['viewer_url'].endswith(f'/d/{doc.sha256}/recon/552_3a')
    assert 'model_3d' not in out['panels'][1]


def test_mcp_marks_models_and_hands_them_out(recon_dir, users, api, client):
    alice, _ = users
    doc = add_doc(api, 'alice', 'w', [PAGE_1])
    fig = plate(doc, [('3a', 'Redlichia sp., cranidium, dorsal')], [('3a', 0, (8, 240, 346, 448))])
    plain = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, name='Fig. 9', bbox_page_1000='[0, 0, 50, 50]')
    FigureEntry.objects.create(figure=plain, order=0, label='1', description='Redlichia sp., pygidium')
    recon.save_model(doc, fig, 0, [67, 67, 961, 938], '3a', [8, 240, 346, 448], model_data(), key='552_3a',
                     origin=ReconModel.INDEX)
    ctx = tools.Context(user=alice, url=lambda path: 'http://testserver' + path)

    found = tools.find_figures(ctx, 'Redlichia')
    marks = {r['figure_id']: r.get('panels_with_3d_model') for r in found['results']}
    assert marks == {fig.pk: ['3a'], plain.pk: None}
    assert [r['figure_id'] for r in tools.find_figures(ctx, 'Redlichia', with_3d_models=True)['results']] == [fig.pk]

    m3d = tools.get_figure(ctx, fig.pk, include_image=False)['panels'][0]['model_3d']
    assert m3d['model_key'] == '552_3a' and m3d['ply_url'].endswith('/recon/552_3a.ply')
    out = tools.get_model_3d(ctx, '552_3a', image='parts')
    assert out['figure_id'] == fig.pk and out['parts_legend'] == ['glabella'] and out['_image'][1] == 'image/webp'
    assert '_image' not in tools.get_model_3d(ctx, '552_3a', image='none')
    with pytest.raises(tools.ToolError):
        tools.get_model_3d(ctx, 'nope')

    client.force_login(alice)
    ply = client.get(f'/d/{doc.sha256}/recon/552_3a.ply?colours=photo')
    assert ply.status_code == 200 and ply.content.startswith(b'ply\nformat binary_little_endian 1.0')
    assert b'element vertex 3' in ply.content and b'element face 1' in ply.content
    body = ply.content.split(b'end_header\n', 1)[1]
    assert len(body) == 3 * 15 + 1 * 13 and body[12:15] == bytes([229, 229, 229])    # photo colour .9 (float32)
    assert client.get(f'/d/{doc.sha256}/recon/552_3a/mask.webp')['Content-Type'] == 'image/webp'
    assert client.get(f'/d/{doc.sha256}/recon/552_3a/other.webp').status_code == 404


def test_segmentation_is_placed_where_i2m_cut_it(recon_dir, users, api, client):
    from PIL import Image, ImageDraw
    alice, _ = users
    doc = add_doc(api, 'alice', 'p', [PAGE_1])
    fig = plate(doc, [('3a', 'cranidium, dorsal')], [('3a', 0, (8, 240, 346, 448))])
    model = recon.save_model(doc, fig, 0, [67, 67, 961, 938], '3a', [8, 240, 346, 448], model_data(), key='552_3a',
                             origin=ReconModel.INDEX)
    # A panel with some texture, as i2m works on it (stats size); its pictures are cut around
    # the specimen — here at (37, 21), 50×40 — with an outline drawn over the photograph.
    panel = Image.new('L', (120, 90), 30)
    draw = ImageDraw.Draw(panel)
    for i in range(0, 120, 7):
        draw.line([(i, 0), ((i * 3) % 120, 89)], fill=80 + i)
    draw.ellipse((45, 28, 80, 55), fill=220)
    cut = panel.crop((37, 21, 87, 61)).convert('RGB')
    ImageDraw.Draw(cut).ellipse((8, 7, 43, 34), outline=(255, 0, 0))
    cut.save(recon.picture_path(model, 'mask'), format='WEBP')
    ReconModel.objects.filter(pk=model.pk).update(stats_json=json.dumps({'width_px': 120, 'height_px': 90}))
    model.refresh_from_db()
    box, fit = recon.locate_seg(model, panel)
    assert box == [round(37 * 1000 / 120, 1), round(21 * 1000 / 90, 1), round(87 * 1000 / 120, 1), round(61 * 1000 / 90, 1)]
    assert fit < recon.SEG_FIT_MAX
    assert recon.seg_unplaced().count() == 1
    from unittest import mock
    with mock.patch.object(recon, 'render_panel', return_value=panel):
        assert recon.place_seg(model)
    assert not recon.seg_unplaced().exists() and json.loads(ReconModel.objects.get(pk=model.pk).seg_box) == box
    client.force_login(alice)
    page = client.get(f'/d/{doc.sha256}?tab=figs').content.decode()
    assert 'class="seg"' in page and f'left:{box[0] / 10:.2f}%' in page
    # The command: dry run, then places what is left.
    from django.core.management import call_command
    ReconModel.objects.filter(pk=model.pk).update(seg_fit=None, seg_box='')
    out = io.StringIO()
    call_command('recon_place', stdout=out)
    assert 'not placed yet: 1' in out.getvalue() and recon.seg_unplaced().count() == 1
    with mock.patch.object(recon, 'render_panel', return_value=panel):
        call_command('recon_place', '--execute', stdout=out)
    assert 'placed 1, could not place 0' in out.getvalue() and not recon.seg_unplaced().exists()
    # Nothing to match against: noted, not tried again.
    with mock.patch.object(recon, 'render_panel', side_effect=RuntimeError('no page')):
        ReconModel.objects.filter(pk=model.pk).update(seg_fit=None, seg_box='')
        assert not recon.place_seg(ReconModel.objects.get(pk=model.pk))
    assert ReconModel.objects.get(pk=model.pk).seg_fit == -1 and not recon.seg_unplaced().exists()


def test_answers_mark_figures_with_a_model(recon_dir, users, api):
    from assistant.render import answer_html
    doc = add_doc(api, 'alice', 'q', [PAGE_1])
    fig = plate(doc, [('3a', 'cranidium, dorsal')], [('3a', 0, (8, 240, 346, 448))])
    plain = Figure.objects.create(document=doc, file_hash=doc.sha256, page=0, name='Fig. 9', bbox_page_1000='[0, 0, 50, 50]')
    recon.save_model(doc, fig, 0, [67, 67, 961, 938], '3a', [8, 240, 346, 448], model_data(), key='552_3a',
                     origin=ReconModel.INDEX)
    out = answer_html(f'Two figures [fig {fig.pk}] and [fig {plain.pk}].')
    assert out.count('<a class="r3d"') == 1 and f'fig={fig.pk}&amp;seg=parts' in out
    assert out.count('<b class="r3d">3D</b>') == 1                                     # the strip, too


def test_figure_windows_say_where_the_models_are(recon_dir, users, api, client, monkeypatch):
    from library import pages
    alice, _ = users
    monkeypatch.setattr(pages, 'FIGURES_PER_VIEW', 1)
    doc = add_doc(api, 'alice', 'w', [PAGE_1])
    plate(doc, [('1', 'cranidium')], [('1', 0, (0, 0, 400, 400))], box=(67, 67, 961, 500))
    fig = plate(doc, [('2', 'pygidium')], [('2', 0, (0, 0, 400, 400))], box=(67, 600, 961, 938))
    recon.save_model(doc, fig, 0, [0, 0, 1000, 1000], '2', [0, 0, 400, 400], model_data(), key='w_2',
                     origin=ReconModel.INDEX)
    client.force_login(alice)
    page = client.get(f'/d/{doc.sha256}?tab=figs').content.decode()      # the first window: no model on it
    assert '<a class="r3d"' not in page and '>3D 1</span>' in page        # but the next window says it has one
