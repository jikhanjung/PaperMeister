"""Search (library/search.py, GET /api/v1/search)."""
from django.core.files.uploadedfile import SimpleUploadedFile

from library.models import Document, Passage
from pipeline import ocr_stage

from .conftest import make_pdf, sha256


def doc_with(api, user, tag, pages, title='', collection=''):
    data = make_pdf(1, tag)
    api(user).post('/api/v1/uploads', {'file': SimpleUploadedFile(f'{tag}.pdf', data, 'application/pdf'),
                                       'collection': collection})
    doc = Document.objects.get(sha256=sha256(data))
    ocr_stage.save_passages(doc, {'pages': [{'page': i, 'markdown': t} for i, t in enumerate(pages)]},
                            source='test')
    if title:
        Document.objects.filter(pk=doc.pk).update(title=title)
    return doc


def hits(api, user, **params):
    r = api(user).get('/api/v1/search', params)
    assert r.status_code == 200, r.content
    return [x['document']['sha256'] for x in r.json()['results']]


def test_body_title_and_the_title_tier(data_dir, users, api):
    body = doc_with(api, 'alice', 'body', ['trilobite ' * 30 + 'everywhere in this body text'])
    titled = doc_with(api, 'alice', 'titled', ['one mention of trilobite here, among other words'],
                      title='Cambrian trilobite faunas')
    only_title = doc_with(api, 'alice', 'meta', ['nothing relevant in the text at all, really'],
                          title='Trilobite systematics')
    # Title matches (tier 0) first, whatever the body rank.
    assert hits(api, 'alice', q='trilobite')[2] == body.sha256
    assert set(hits(api, 'alice', q='trilobite')[:2]) == {titled.sha256, only_title.sha256}
    assert Passage.objects.filter(document=only_title).exists()


def test_scope_mine_and_collections(data_dir, users, api):
    a = doc_with(api, 'alice', 'a', ['brachiopod shells from the Ordovician of Korea'], collection='Brachs')
    b = doc_with(api, 'bob', 'b', ['brachiopod shells from the Silurian of China'])
    assert set(hits(api, 'alice', q='brachiopod')) == {a.sha256, b.sha256}
    assert hits(api, 'alice', q='brachiopod', scope='mine') == [a.sha256]
    upload_source = next(s for s in api('alice').get('/api/v1/sources').json() if s['kind'] == 'upload')
    colls = api('alice').get('/api/v1/collections', {'source': upload_source['id']}).json()
    cid = next(c['id'] for c in colls if c['name'] == 'Brachs')
    assert hits(api, 'alice', q='brachiopod', collection=cid) == [a.sha256]
    assert api('bob').get('/api/v1/search', {'q': 'x', 'collection': cid}).status_code == 404


def test_fts_syntax_falls_back_to_a_phrase_and_empty_is_empty(data_dir, users, api):
    d = doc_with(api, 'alice', 'syn', ['the "Burgess" shale AND more of it, quite a lot more'])
    assert hits(api, 'alice', q='Burgess"') == [d.sha256]
    assert hits(api, 'alice', q='   ') == []
    assert api('alice').get('/api/v1/search', {'q': 'x', 'scope': 'nope'}).status_code == 400


def test_words_with_marks_and_parentheses_are_still_words(data_dir, users, api):
    d = doc_with(api, 'alice', 'marks', ["Lichidae of an unusual kind, after Cuen-Romero and M'Coy, from St. Albans"])
    doc_with(api, 'alice', 'other', ['Lichidae and nothing else worth a word in this text'])
    for q in ('Lichidae (peculiar OR unusual)', 'Cuen-Romero Lichidae', "Lichidae M'Coy", 'Lichidae St. Albans'):
        assert hits(api, 'alice', q=q) == [d.sha256], q


def test_snippets_mark_the_match_and_are_capped(data_dir, users, api):
    doc_with(api, 'alice', 'many', [f'paragraph {i} about agnostids and their pygidia ' * 2 for i in range(8)])
    r = api('alice').get('/api/v1/search', {'q': 'agnostids'}).json()['results'][0]
    assert len(r['matches']) == 5 and '**agnostids**' in r['matches'][0]['snippet']   # 8 pages hit, 5 shown


def test_ranking_reads_no_page_and_excerpts_are_made_for_what_is_shown(data_dir, users, api, monkeypatch):
    """A common word matches tens of thousands of pages: reading each took seconds."""
    from django.db import connection

    from library import fulltext, search
    for i in range(4):
        doc_with(api, 'alice', f'd{i}', [f'trilobite number {i}, page {p}, in the Cambrian of somewhere' for p in range(7)])
    if connection.vendor == 'sqlite':
        with connection.cursor() as cur:
            cur.execute('EXPLAIN QUERY PLAN SELECT p.document_id, p.page, p.id FROM passage_fts JOIN library_passage p '
                        'INDEXED BY passage_id_doc_page_idx ON p.id = passage_fts.rowid WHERE passage_fts MATCH %s', ['x'])
            assert 'COVERING INDEX passage_id_doc_page_idx' in str(cur.fetchall())
    asked, real = [], fulltext.snippets
    monkeypatch.setattr(fulltext, 'snippets', lambda q, ids: asked.extend(ids) or real(q, ids))
    found = api('alice').get('/api/v1/search', {'q': 'trilobite', 'limit': 2}).json()['results']
    assert len(found) == 2 and len(asked) == 2 * search.SNIPPETS_PER_DOCUMENT
    for r in found:
        assert len(r['matches']) == search.SNIPPETS_PER_DOCUMENT
        for m in r['matches']:
            assert '**trilobite**' in m['snippet'] and f"page {m['page'] - 1}," in m['snippet'].replace('**', '')


def test_the_web_list_makes_excerpts_one_screen_at_a_time(data_dir, users, api, client, monkeypatch):
    """The whole ranked list (up to 1,000 documents) is kept; reading its pages took 2 to 5 s."""
    from django.contrib.auth import get_user_model

    from library import fulltext, pages
    for i in range(3):
        doc_with(api, 'alice', f'd{i}', ['a trilobite, once'])
    monkeypatch.setattr(pages, 'SEARCH_PER_PAGE', 2)
    asked, real = [], fulltext.snippets
    monkeypatch.setattr(fulltext, 'snippets', lambda q, ids: asked.append(len(ids)) or real(q, ids))
    client.force_login(get_user_model().objects.get(username='alice'))
    first = client.get('/search', {'q': 'trilobite', 'scope': 'all'}).content.decode()
    rest = client.get('/search', {'q': 'trilobite', 'scope': 'all', 'page': 2, 'part': 1}).content.decode()
    assert asked == [2, 1] and first.count('<mark>') == 2 and rest.count('<mark>') == 1


def test_more_excerpts_than_one_query_takes(data_dir, users, api):
    from library import fulltext
    doc = doc_with(api, 'alice', 'long', [f'trilobite page {p} of a long monograph' for p in range(620)])
    ids = list(Passage.objects.filter(document=doc).values_list('pk', flat=True))
    assert len(ids) == 620 and len(fulltext.snippets(fulltext.read('trilobite'), ids)) == 620
