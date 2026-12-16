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
