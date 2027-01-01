"""The web screens (library/pages.py)."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from library.models import Collection, Document
from pipeline import ocr_stage
from pipeline.models import StageRun

from .conftest import make_pdf, sha256, unlock_admin

STRUCTURED = ('<div data-bbox="100 80 900 120" data-label="Section-Header"><h1>Systematic palaeontology</h1></div>'
              '<div data-bbox="100 150 900 400" data-label="Text"><p>Agnostus pisiformis is common.</p>'
              '<script>alert(1)</script><img src="http://evil/x.png" onerror="x()"></div>'
              '<div data-bbox="100 450 900 800" data-label="Figure"><img alt="Plate 1"/></div>'
              '<div data-bbox="100 810 900 850" data-label="Caption"><p>Figure 1. Agnostids.</p></div>')


@pytest.fixture
def web(client, users):
    alice, bob = users

    def as_(user):
        client.force_login(user)
        return client
    return as_, alice, bob


def put_doc(api, user, tag, raw=None, title='', collection=''):
    data = make_pdf(1, tag)
    api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf'),
                                       'collection': collection})
    doc = Document.objects.get(sha256=sha256(data))
    if raw is not None:
        ocr_stage.write_json(doc, raw)
        ocr_stage.save_passages(doc, raw, source='test')
    if title:
        Document.objects.filter(pk=doc.pk).update(title=title)
    return Document.objects.get(pk=doc.pk), data


def test_every_screen_needs_sign_in(data_dir, client, db):
    for path in ('/library', '/search?q=x', '/upload', '/d/' + 'a' * 64, '/status'):
        r = client.get(path)
        assert r.status_code == 302 and '/sign-in' in r['Location'], path


def test_my_library_lists_my_items_and_narrows_by_collection(data_dir, web, api):
    as_, alice, bob = web
    a, _ = put_doc(api, 'alice', 'a', collection='Trilobites')
    put_doc(api, 'alice', 'b')
    c, _ = put_doc(api, 'bob', 'c')
    page = as_(alice).get('/library').content.decode()
    assert 'Trilobites' in page and page.count('href="/d/') == 2 and c.sha256 not in page
    coll = Collection.objects.get(name='Trilobites').pk
    narrowed = as_(alice).get(f'/library?scope=mine&collection={coll}').content.decode()
    assert narrowed.count('href="/d/') == 1 and a.sha256 in narrowed
    everyone = as_(alice).get('/library?scope=all').content.decode()
    assert c.sha256 in everyone and everyone.count('href="/d/') == 3
    # Bob shares a group with Alice: her collection lists its documents for him — until she makes it private.
    shared = as_(bob).get(f'/library?scope=mine&collection={coll}').content.decode()
    assert shared.count('href="/d/') == 1 and a.sha256 in shared
    Collection.objects.filter(pk=coll).update(private=True)
    assert as_(bob).get(f'/library?scope=all&collection={coll}').status_code == 404


def test_search_shows_clean_marked_snippets(data_dir, web, api):
    as_, alice, _ = web
    doc, _ = put_doc(api, 'alice', 's', {'pages': [{'page': 0, 'markdown': STRUCTURED}]})
    page = as_(alice).get('/search', {'q': 'agnostus'}).content.decode()
    assert doc.sha256 in page and '<mark>Agnostus</mark>' in page
    hits = page[page.index('<section class="list">'):page.index('<section class="detail">')]
    assert 'data-bbox' not in hits and '<script' not in hits and 'alert(1)' not in page
    assert '?embed=1&tab=text&at=1#pm-page-0"' in hits and 'data-own="1"' in hits   # a hit's page opens in the right pane
    assert 'class="tree"' in page


def test_search_results_scroll_on(data_dir, web, api, monkeypatch):
    from library import pages
    monkeypatch.setattr(pages, 'SEARCH_PER_PAGE', 2)
    as_, alice, _ = web
    docs = [put_doc(api, 'alice', f'p{i}', {'pages': [{'page': 0, 'markdown': f'Trilobita number {i}'}]})[0]
            for i in range(5)]
    c = as_(alice)
    page = c.get('/search', {'q': 'trilobita'}).content.decode()
    assert '5건' in page and 'class="pager"' not in page and 'class="more" data-next="2"' in page
    calls = []
    real = pages.search
    monkeypatch.setattr(pages, 'search', lambda *a, **k: calls.append(1) or real(*a, **k))
    seen, nxt, body = [], 2, page
    while True:
        seen += [d.sha256 for d in docs if f'data-sha="{d.sha256}"' in body and d.sha256 not in seen]
        if not nxt:
            break
        body = c.get('/search', {'q': 'trilobita', 'page': nxt, 'part': 1}).content.decode()
        assert '<html' not in body and 'class="snip"' in body                        # hits only, with snippets
        nxt = body.split('data-next="')[1].split('"')[0] if 'data-next="' in body else None
    assert sorted(seen) == sorted(d.sha256 for d in docs)                           # every hit once
    assert calls == []                                                               # the ranked list was kept


def test_the_text_tab_is_sanitised_and_crops_figures(data_dir, web, api):
    as_, alice, _ = web
    doc, _ = put_doc(api, 'alice', 't', {'pages': [{'page': 0, 'markdown': STRUCTURED}]})
    page = as_(alice).get(f'/d/{doc.sha256}?tab=text').content.decode()
    assert '<h2 class="pm-section">Systematic palaeontology</h2>' in page
    assert 'alert(1)' not in page and '<script' not in page
    assert 'http://evil' not in page and 'onerror' not in page
    fig = f'/d/{doc.sha256}/fig/0/100/450/900/800'
    assert f'<img loading="lazy" src="{fig}"' in page
    r = as_(alice).get(fig)
    assert r.status_code == 200 and r['Content-Type'] == 'image/png'
    assert r['X-Frame-Options'] == 'SAMEORIGIN'      # the chat opens a figure in its source pane
    png = b''.join(r.streaming_content)
    assert png.startswith(b'\x89PNG')
    assert as_(alice).get(f'/d/{doc.sha256}/fig/0/900/450/100/800').status_code == 404   # bad box


def test_the_text_tab_renders_older_markdown_ocr(data_dir, web, api):
    as_, alice, _ = web
    doc, _ = put_doc(api, 'alice', 'm', {'pages': [{'page': 0, 'markdown': '# Title\n\nSome *older* OCR text here.'}]})
    page = as_(alice).get(f'/d/{doc.sha256}?tab=text').content.decode()
    assert '<em>older</em>' in page and '예전 형식' in page


def test_metadata_pdf_and_who_may_see_what(data_dir, web, api):
    as_, alice, bob = web
    doc, data = put_doc(api, 'bob', 'p', title='A Cambrian paper')
    meta = as_(alice).get(f'/d/{doc.sha256}').content.decode()      # bob's, in "all": visible
    assert 'A Cambrian paper' in meta and '내 항목' not in meta
    assert '내 항목' in as_(bob).get(f'/d/{doc.sha256}').content.decode()
    r = as_(alice).get(f'/d/{doc.sha256}/pdf')
    assert r.status_code == 200 and b''.join(r.streaming_content) == data
    assert r['Content-Disposition'].startswith('inline; filename="A Cambrian paper.pdf"')
    assert r['X-Frame-Options'] == 'SAMEORIGIN'                         # the PDF tab's iframe
    assert as_(alice).get(f'/d/{doc.sha256}')['X-Frame-Options'] == 'SAMEORIGIN'      # the library's right panel
    assert as_(alice).get('/library')['X-Frame-Options'] == 'DENY'
    orphan = make_pdf(1, 'orphan')
    api('alice').put(f'/api/v1/blobs/{sha256(orphan)}', orphan)             # no item points at it
    assert as_(alice).get(f'/d/{sha256(orphan)}').status_code == 404
    alice.is_staff = True
    alice.save()
    # The admin's wider reach is behind the admin password, and never over the API (an ID alone).
    assert as_(alice).get(f'/d/{sha256(orphan)}').status_code == 404
    unlock_admin(as_(alice))
    assert as_(alice).get(f'/d/{sha256(orphan)}').status_code == 200
    assert api('alice').get(f'/api/v1/documents/{sha256(orphan)}').status_code == 404


def test_upload_page(data_dir, web):
    as_, alice, _ = web
    data = make_pdf(1, 'web-up')
    r = as_(alice).post('/upload', {'file': SimpleUploadedFile('Kim 2020.pdf', data, 'application/pdf'),
                                    'collection': 'New'})
    assert r.status_code == 302 and r['Location'].endswith(sha256(data))
    run = StageRun.objects.get(document__sha256=sha256(data))
    assert run.priority == StageRun.UPLOAD
    bad = as_(alice).post('/upload', {'file': SimpleUploadedFile('x.pdf', b'hello', 'application/pdf')})
    assert bad.status_code == 400 and 'PDF가 아닙니다' in bad.content.decode()


def test_the_status_page_is_for_admins_and_pauses_and_retries(data_dir, web, api, settings):
    as_, alice, bob = web
    doc, _ = put_doc(api, 'alice', 'st')
    StageRun.objects.filter(document=doc).update(state='gave_up', attempts=3, error='boom')
    assert as_(bob).get('/status').status_code == 302
    alice.is_staff = True
    alice.save()
    assert as_(alice).get('/status')['Location'].startswith('/admin-unlock?next=/status')   # the password first
    unlock_admin(as_(alice))
    page = as_(alice).get('/status').content.decode()
    assert 'boom' in page and 'heartbeat 없음' in page
    as_(alice).post('/status/pause', {'pause': '1'})
    assert (settings.PMSERVER_DATA_DIR / 'pipeline.stop').exists()
    as_(alice).post('/status/pause', {'pause': '0'})
    assert not (settings.PMSERVER_DATA_DIR / 'pipeline.stop').exists()
    run = StageRun.objects.get(document=doc)
    assert '실패 · 포기 (1)' in page                                          # the count is on its tab
    assert as_(alice).post(f'/status/retry/{run.pk}')['Location'] == '/status#failed'
    run.refresh_from_db()
    assert (run.state, run.attempts, run.error) == ('pending', 0, '')
    assert as_(bob).post(f'/status/retry/{run.pk}').status_code == 302      # not an admin: sent to sign in


def test_the_status_page_counts_by_user_and_scrolls_the_ocr_queue_in_order(data_dir, web, api, monkeypatch):
    from library import pages
    monkeypatch.setattr(pages, 'QUEUE_PAGE', 2)
    as_, alice, bob = web
    docs = [put_doc(api, 'alice' if i < 4 else 'bob', f'q{i}', title=f'Paper {i}')[0] for i in range(6)]
    runs = [StageRun.objects.get(document=d, stage=StageRun.OCR) for d in docs]
    for run, priority in zip(runs, (10, 10, 20, 10, 0, 10), strict=True):       # bob's first was uploaded: ahead
        StageRun.objects.filter(pk=run.pk).update(priority=priority)
    StageRun.objects.filter(pk=runs[3].pk).update(state=StageRun.SUBMITTED)     # being read: not waiting any more
    assert as_(bob).get('/status/queue?after=0:0:0').status_code == 302
    alice.is_staff = True
    alice.save()
    c = as_(alice)
    unlock_admin(c)
    r = c.get('/status')
    rows = {u['name']: u for u in r.context['users']}
    assert [(rows[n]['documents'], rows[n]['ocr_wait'], rows[n]['ocr_done']) for n in ('alice', 'bob')] == [(4, 4, 0), (2, 2, 0)]
    assert [x.pk for x in r.context['reading']] == [runs[3].pk] and r.context['queue_total'] == 5
    seen, nxt = [(x.place, x.pk) for x in r.context['queue']], r.context['queue_next']
    assert f'data-next="{nxt}"' in r.content.decode()
    StageRun.objects.filter(pk=runs[4].pk).update(state=StageRun.SUBMITTED)     # the head leaves while it is read: nothing is skipped
    while nxt:
        r = c.get('/status/queue', {'after': nxt})
        assert '<html' not in r.content.decode()
        seen += [(x.place, x.pk) for x in r.context['queue']]
        nxt = r.context['queue_next']
    assert seen == [(n, runs[i].pk) for n, i in enumerate((4, 0, 1, 5, 2), 1)]
    assert c.get('/status/queue?after=x').status_code == 404


def test_robots(client, db):
    assert 'Disallow: /' in client.get('/robots.txt').content.decode()


def test_a_long_document_is_shown_a_hundred_pages_at_a_time(data_dir, web, api):
    as_, alice, _ = web
    raw = {'pages': [{'page': i, 'markdown': f'<div data-bbox="1 1 999 999" data-label="Text"><p>page body {i}</p></div>'}
                     for i in range(250)]}
    doc, _ = put_doc(api, 'alice', 'long', raw)
    first = as_(alice).get(f'/d/{doc.sha256}?tab=text').content.decode()
    assert 'page body 0<' in first and 'page body 99<' in first and 'page body 100<' not in first
    assert '?tab=text&at=201">201–250</a>' in first
    third = as_(alice).get(f'/d/{doc.sha256}?tab=text&at=230').content.decode()
    assert 'page body 229<' in third and 'page body 199<' not in third
    assert 'name="pm-page-229"' in third                  # anchors are the whole document's


def test_collections_with_sub_collections_fold(data_dir, web, api):
    as_, alice, _ = web
    put_doc(api, 'alice', 'f1', collection='Trilobites')
    trilo = Collection.objects.get(name='Trilobites')
    Collection.objects.create(source=trilo.source, parent=trilo, key='agn', name='Agnostida')
    page = as_(alice).get('/library').content.decode()
    assert f'<details data-k="c{trilo.pk}"><summary style="--d: 0em">' in page and page.count('<summary style="--d:') == 1
    # Every fold has a key, so the browser can keep it folded across pages.
    assert f'data-k="s{trilo.source.pk}"' in page and 'data-k="mine"' in page and "'pm.tree'" in page
    # Sources hang under "My library", each with its kind; collections under their source.
    tree = page.split('class="tree"')[1].split('</aside>')[0]
    mine = tree.index('?scope=mine"')
    assert mine < tree.index(f'?scope=mine&source={trilo.source.pk}') < tree.index(f'collection={trilo.pk}')
    assert '<span class="kind">' in tree
    agn = Collection.objects.get(name='Agnostida')
    opened = as_(alice).get(f'/library?collection={agn.pk}').content.decode()
    assert f'<details open data-k="c{trilo.pk}">' in opened   # the way to the chosen one stays open


def test_the_library_is_three_panes_and_the_document_embeds(data_dir, users, api, client):
    alice, _ = users
    data = make_pdf(1, 'three')
    api('alice').post('/api/v1/uploads', {'file': SimpleUploadedFile('Three panes.pdf', data, 'application/pdf')})
    sha = sha256(data)
    client.force_login(alice)
    page = client.get(f'/library?scope=mine&d={sha}').content.decode()
    assert 'class="tree"' in page and 'class="list"' in page
    assert f'<iframe name="detail" title="문서" src="/d/{sha}?embed=1">' in page     # the selection comes back
    assert f'data-sha="{sha}"' in page and 'class="row sel"' in page
    assert 'href="/library?scope=all"' in page                                     # every scope from the tree
    assert 'name="detail" title="문서" hidden' in client.get('/library?d=not-a-hash').content.decode()
    embedded = client.get(f'/d/{sha}?embed=1&tab=text').content.decode()
    assert '<header>' not in embedded and 'class="embed"' in embedded
    assert '<a href="?embed=1&amp;tab=refs" class="">References</a>' in embedded      # tabs stay embedded
    assert '<header>' in client.get(f'/d/{sha}').content.decode()


def test_each_tab_shows_only_itself(data_dir, web, api):
    """The text branch once caught every other tab: Figures and References ended in 'no OCR yet (done)'."""
    as_, alice, _ = web
    doc, _ = put_doc(api, 'alice', 'tabs', {'pages': [{'page': 0, 'markdown': STRUCTURED}]})
    for tab in ('metadata', 'pdf', 'refs', 'figs'):
        page = as_(alice).get(f'/d/{doc.sha256}?tab={tab}').content.decode()
        assert '아직 OCR 결과가 없습니다' not in page and 'Systematic palaeontology' not in page, tab
    assert 'Systematic palaeontology' in as_(alice).get(f'/d/{doc.sha256}?tab=text').content.decode()


def test_the_list_sorts_by_column_and_scrolls_on(data_dir, web, api, monkeypatch):
    from library import pages
    monkeypatch.setattr(pages, 'PAGE_SIZE', 2)
    as_, alice, _ = web
    docs = {}
    for tag, title, year in (('a', 'beta', '1990'), ('b', 'Alpha', '2001'), ('c', 'gamma', ''), ('d', 'delta', '1850')):
        doc, _ = put_doc(api, 'alice', tag, title=title)
        Document.objects.filter(pk=doc.pk).update(year=year)
        docs[title] = doc.sha256
    c = as_(alice)

    def order(**q):
        """Every row, following the endless-scroll rows as the page does."""
        html = c.get('/library', {'scope': 'all', **q}).content.decode()
        assert 'class="pager"' not in html
        shas, nxt = [], 'first'
        while nxt:
            body = html if nxt == 'first' else c.get('/library', {'scope': 'all', 'page': nxt, 'part': 1, **q}).content.decode()
            if nxt != 'first':
                assert '<html' not in body                                  # rows only
            found = [(body.index(f'data-sha="{s}"'), t) for t, s in docs.items() if f'data-sha="{s}"' in body]
            shas += [t for _, t in sorted(found) if t not in shas]
            nxt = body.split('class="more" data-next="')[1].split('"')[0] if 'class="more"' in body else None
        return shas

    assert order() == ['Alpha', 'beta', 'delta', 'gamma']                        # case-blind
    assert order(sort='title', dir='desc') == ['gamma', 'delta', 'beta', 'Alpha']
    assert order(sort='year') == ['delta', 'beta', 'Alpha', 'gamma']             # blank year last
    assert order(sort='year', dir='desc') == ['Alpha', 'beta', 'delta', 'gamma']  # … either way
    page = c.get('/library', {'scope': 'all', 'sort': 'year'}).content.decode()
    assert 'sort=year&dir=desc">연도 ▲' in page and 'sort=title&dir=asc">제목<' in page


def test_the_version_shows_and_an_embedded_document_keeps_its_head(data_dir, web, api):
    from pmserver.version import __version__
    as_, alice, _bob = web
    page = as_(alice).get('/library').content.decode()
    assert f'<span class="ver">v{__version__}</span>' in page
    doc, _ = put_doc(api, 'alice', 'head')
    page = as_(alice).get(f'/d/{doc.sha256}?embed=1&tab=text').content.decode()
    assert '<div class="dochead">' in page and "setProperty('--head-h'" in page
    assert "setProperty('--head-h'" not in as_(alice).get(f'/d/{doc.sha256}').content.decode()   # a whole page has its own header


def test_the_phone_layout_is_wired(data_dir, web, api):
    """What the narrow layout (devlog 187) hangs on: the menu, the drawer, the way back from a document."""
    as_, alice, _ = web
    doc, _ = put_doc(api, 'alice', 'phone')
    page = as_(alice).get('/library').content.decode()
    assert 'class="menu"' in page and 'class="tree-open phone"' in page and 'class="panes reader"' in page
    assert 'pmReader(panes' in page and '<button class="back" type="button">← 목록으로</button>' in page
    pdf = as_(alice).get(f'/d/{doc.sha256}?embed=1&tab=pdf').content.decode()
    # A touch screen gets a button; the frame loads only where it is shown (a PDF can be hundreds of MB).
    # Not by width: a desktop's document pane is as narrow as a phone.
    assert 'class="pdf-open"' in pdf and f'<iframe class="pdf" data-src="/d/{doc.sha256}/pdf"' in pdf
    assert '@media (pointer: coarse) { iframe.pdf' in pdf
    chat = as_(alice).get('/ask').content.decode()
    assert 'id="convs"' in chat and 'class="chat reader"' in chat and '← 대화로' in chat
