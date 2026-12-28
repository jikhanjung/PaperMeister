"""The assistant's tools and their MCP endpoint (devlog 20261209_P01, stage 1)."""
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from assistant import tools
from library import blobs
from library.models import Document, Figure, FigureEntry, Reference
from pipeline import ocr_stage

from .conftest import make_pdf, sha256

PAGE_1 = ('<div data-bbox="10 10 900 40" data-label="Page-Header">J. Paleont. 99</div>'
          '<div data-bbox="10 50 900 90" data-label="Section-Header"><h1>Systematic palaeontology</h1></div>'
          '<div data-bbox="10 100 900 300" data-label="Text"><p>Genus <i>Redlichia</i> Cossmann, 1902 '
          'from the Shackleton Limestone, Holyoake Range.</p></div>'
          '<div data-bbox="100 300 900 900" data-label="Figure"><img alt="trilobites"/></div>')
PAGE_2 = '<div data-bbox="10 100 900 300" data-label="Text"><p>Second page &amp; more about pygidia.</p></div>'


def add_doc(api, user, tag, pages, title='', collection=''):
    data = make_pdf(len(pages), tag)
    api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf'),
                                       'collection': collection})
    doc = Document.objects.get(sha256=sha256(data))
    raw = {'pages': [{'page': i, 'markdown': t} for i, t in enumerate(pages)]}
    path = blobs.ocr_json_path(doc.sha256)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw), encoding='utf-8')
    ocr_stage.save_passages(doc, raw, source='test')
    Document.objects.filter(pk=doc.pk).update(title=title or tag, year='2019')
    return Document.objects.get(pk=doc.pk)


def add_figure(doc, caption, entries=(), page=0, name='Fig. 1'):
    fig = Figure.objects.create(document=doc, file_hash=doc.sha256, page=page, name=name,
                                bbox_page_1000=json.dumps([100, 300, 900, 900]), caption=caption)
    for i, (label, desc) in enumerate(entries):
        FigureEntry.objects.create(figure=fig, order=i, label=label, description=desc)
    return fig


@pytest.fixture
def ctx(users):
    return tools.Context(user=users[0], url=lambda path: 'http://testserver' + path)


def rpc(client, method, params=None, user='alice', rid=1):
    body = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
    if rid is not None:
        body['id'] = rid
    headers = {'X-PM-User': user} if user else {}
    return client.post('/mcp', json.dumps(body), content_type='application/json', headers=headers)


def call(client, name, **arguments):
    r = rpc(client, 'tools/call', {'name': name, 'arguments': arguments})
    assert r.status_code == 200, r.content
    result = r.json()['result']
    return result, (json.loads(result['content'][0]['text']) if not result['isError'] else None)


# ── text ────────────────────────────────────────────────────────────────────

def test_page_text_reads_the_layout():
    text = tools.page_text(PAGE_1)
    assert text.startswith('## Systematic palaeontology')
    assert 'Genus Redlichia Cossmann' in text and '[figure]' in text
    assert 'J. Paleont.' not in text                       # running head dropped
    assert tools.plain('<table><tr><td>a</td><td>b</td></tr></table>').startswith('a | b')


# ── the tools ───────────────────────────────────────────────────────────────

def test_search_reads_page_and_snippet(data_dir, users, api, ctx):
    doc = add_doc(api, 'alice', 'r', [PAGE_1, PAGE_2], title='Cambrian trilobites of Antarctica')
    out = tools.search(ctx, 'Redlichia')
    assert out['results'][0]['doc_id'] == doc.pk
    hit = out['results'][0]['hits'][0]
    assert hit['page'] == 1 and '<' not in hit['snippet'] and 'Redlichia' in hit['snippet']
    assert tools.search(ctx, 'Redlichia', year_from=2020)['count'] == 0
    assert tools.search(ctx, 'Redlichia', year_to=2019)['count'] == 1


def test_get_document_and_read_pages(data_dir, users, api, ctx):
    doc = add_doc(api, 'alice', 'd', [PAGE_1, PAGE_2], collection='Antarctic')
    out = tools.get_document(ctx, doc.pk)
    assert out['outline'] == [{'page': 1, 'heading': 'Systematic palaeontology'}]
    assert out['collections'] == ['Antarctic'] and out['url'].endswith(f'/d/{doc.sha256}')
    text = tools.read_pages(ctx, doc.pk, 1, 2)
    assert '--- p.1 ---' in text['text'] and '--- p.2 ---\nSecond page & more' in text['text']
    long = add_doc(api, 'alice', 'long', ['<p>' + 'word ' * 600 + '</p>', PAGE_2])
    short = tools.read_pages(ctx, long.pk, 1, 2, max_chars=2000)     # the floor
    assert '--- p.2 ---' not in short['text'] and short['continue_from'] == 2
    with pytest.raises(tools.ToolError):
        tools.read_pages(ctx, doc.pk, 3)
    with pytest.raises(tools.ToolError):
        tools.get_document(ctx, 999999)


def test_find_figures_by_caption_and_by_entry(data_dir, users, api, ctx):
    doc = add_doc(api, 'alice', 'f', [PAGE_1])
    by_caption = add_figure(doc, 'Redlichia nobilis from the Holyoake Range.')
    by_entry = add_figure(doc, 'Plate 3. Trilobites.', [('A', 'Redlichia sp., cephalon, ×3'), ('B', 'Estaingia')],
                          name='Plate 3')
    add_figure(doc, 'Archaeocyaths only.')
    gone = add_figure(doc, 'Redlichia, a folded duplicate.')
    Figure.objects.filter(pk=gone.pk).update(dismissed=True)

    assert tools.find_figures(ctx, '(Redlichia OR Olenellus) Redlichia')['results']      # AND left out by the parenthesis
    out = tools.find_figures(ctx, 'Redlichia')
    assert {r['figure_id'] for r in out['results']} == {by_caption.pk, by_entry.pk}
    plate = next(r for r in out['results'] if r['figure_id'] == by_entry.pk)
    assert plate['matching_entries'] == [{'label': 'A', 'specimen_number': '', 'description': 'Redlichia sp., cephalon, ×3'}]
    assert plate['page'] == 1 and '/fig/0/100/300/900/900' in plate['image_url']
    # the index follows edits (triggers)
    Figure.objects.filter(pk=by_caption.pk).update(caption='Olenellus')
    assert {r['figure_id'] for r in tools.find_figures(ctx, 'Redlichia')['results']} == {by_entry.pk}


def test_get_figure_carries_the_picture(data_dir, users, api, ctx, monkeypatch):
    doc = add_doc(api, 'alice', 'g', [PAGE_1])
    fig = add_figure(doc, 'Redlichia', [('A', 'Redlichia sp.')])
    monkeypatch.setattr(tools, 'figure_image', lambda f: ('AAAA', 'image/jpeg'))
    out = tools.get_figure(ctx, fig.pk)
    assert out['_image'] == ('AAAA', 'image/jpeg') and out['entries'][0]['description'] == 'Redlichia sp.'
    assert '_image' not in tools.get_figure(ctx, fig.pk, include_image=False)


def test_a_caption_the_paper_printed_under_the_wrong_figure(data_dir, users, api, ctx, monkeypatch):
    """Shiomi et al. 2013 printed the captions of figs 19 and 20 the other way round (devlog 181):
    the printed captions stay, each figure carries the other's as its correction."""
    from django.core.management import call_command

    from library import errata, figure_rows
    from library.models import FigureErratum
    doc = add_doc(api, 'alice', 'sw', [PAGE_1, PAGE_2])
    a = add_figure(doc, 'Fig. 19. Nitzschia littoralis.', [('a', 'Nitzschia littoralis.')], name='Fig. 19')
    b = add_figure(doc, 'Fig. 20. Thalassiosira sp.', [('a', 'Thalassiosira sp.')], page=1, name='Fig. 20')
    call_command('figure_errata', '--swap', str(a.pk), str(b.pk), '--evidence', 'PDF')      # a dry run
    assert not FigureErratum.objects.exists()
    errata.record_swap(a, b, evidence='PDF pp. 20-21', status=FigureErratum.CONFIRMED, recorded_by='t')
    a.refresh_from_db()
    assert a.caption == 'Fig. 19. Nitzschia littoralis.' and a.caption_locked     # the printed one stays

    monkeypatch.setattr(tools, 'figure_image', lambda f: ('AAAA', 'image/jpeg'))
    out = tools.get_figure(ctx, a.pk)
    assert out['caption'].startswith('Fig. 19. Nitzschia') and out['entries'][0]['description'] == 'Nitzschia littoralis.'
    [x] = out['printed_caption_errors']
    assert x['kind'] == 'swapped_caption' and x['status'] == 'confirmed' and x['counterpart_figure_id'] == b.pk
    assert x['corrected_caption'] == 'Fig. 20. Thalassiosira sp.'
    assert x['corrected_entries'] == [{'label': 'a', 'specimen_number': '', 'description': 'Thalassiosira sp.'}]
    # a search that finds the printed caption says the paper got it wrong, and where the image is
    [hit] = tools.find_figures(ctx, 'Thalassiosira')['results']
    assert hit['figure_id'] == b.pk and hit['printed_caption_errors'][0]['counterpart_figure_id'] == a.pk
    assert 'corrected_caption' not in hit['printed_caption_errors'][0]
    assert figure_rows.view(figure_rows.shown(doc)[0])['printed_errors'][0]['kind'] == 'swapped_caption'
    # recorded again: replaced, not doubled
    errata.record_swap(a, b, evidence='again')
    assert FigureErratum.objects.count() == 2
    with pytest.raises(ValueError):
        errata.record_swap(a, a, evidence='x')


def test_references_and_cited_by(data_dir, users, api, ctx):
    cited = add_doc(api, 'alice', 'cited', [PAGE_2], title='Old monograph')
    citing = add_doc(api, 'alice', 'citing', [PAGE_1], title='New paper')
    Reference.objects.create(citing=citing, order_index=0, raw_text='Walcott 1910', year=1910, source='t')
    Reference.objects.create(citing=citing, order_index=1, raw_text='Old monograph', resolved=cited, source='t')
    refs = tools.references(ctx, citing.pk)
    assert refs['total'] == 2 and refs['references'][1]['in_library'] == cited.pk
    assert [d['doc_id'] for d in tools.cited_by(ctx, cited.pk)['cited_by']] == [citing.pk]
    assert tools.get_document(ctx, cited.pk)['cited_by_in_library'] == 1


def test_list_collections(data_dir, users, api, ctx):
    add_doc(api, 'alice', 'c', [PAGE_1], collection='Trilobites')
    tree = tools.list_collections(ctx)['tree']
    assert 'Trilobites  (1)' in tree and '# alice' in tree


# ── MCP ─────────────────────────────────────────────────────────────────────

def test_mcp_needs_a_user_and_post(client, users):
    assert rpc(client, 'initialize', user=None).status_code == 401
    assert rpc(client, 'initialize', user='nobody').status_code == 401
    assert client.get('/mcp', headers={'X-PM-User': 'alice'}).status_code == 405


def test_mcp_handshake_and_catalogue(client, users):
    init = rpc(client, 'initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                      'clientInfo': {'name': 't', 'version': '0'}}).json()['result']
    assert init['protocolVersion'] == '2025-03-26' and 'tools' in init['capabilities']
    assert rpc(client, 'notifications/initialized', rid=None).status_code == 202
    names = {t['name'] for t in rpc(client, 'tools/list').json()['result']['tools']}
    assert {'search', 'read_pages', 'find_figures', 'get_figure', 'references', 'cited_by'} <= names
    assert rpc(client, 'nope').json()['error']['code'] == -32601


def test_mcp_tool_calls_and_errors(client, data_dir, users, api, monkeypatch):
    doc = add_doc(api, 'alice', 'm', [PAGE_1])
    fig = add_figure(doc, 'Redlichia')
    result, out = call(client, 'search', query='Redlichia')
    assert out['results'][0]['doc_id'] == doc.pk
    monkeypatch.setattr(tools, 'figure_image', lambda f: ('AAAA', 'image/jpeg'))
    result, out = call(client, 'get_figure', figure_id=fig.pk)
    assert result['content'][1] == {'type': 'image', 'data': 'AAAA', 'mimeType': 'image/jpeg'}
    for bad in ({'name': 'read_pages', 'arguments': {'doc_id': doc.pk}},          # missing start
                {'name': 'search', 'arguments': {'query': 'x', 'colour': 1}},     # unknown argument
                {'name': 'get_document', 'arguments': {'doc_id': 'abc'}},
                {'name': 'drop_tables', 'arguments': {}}):
        r = rpc(client, 'tools/call', bad).json()['result']
        assert r['isError'] is True, bad
