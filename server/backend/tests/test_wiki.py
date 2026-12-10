"""The library wiki (devlog 20261210_P02): ingest with a scripted model, the pages it
writes, the git history, the web pages and the assistant's tools."""
import json

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command

from assistant import tools
from library.models import Collection, Document, Reference
from wiki import ingest, store
from wiki.models import WikiIngest

from .test_web import put_doc


@pytest.fixture
def wiki_dir(settings, tmp_path):
    settings.PMSERVER_WIKI_DIR = tmp_path / 'wiki'
    return settings.PMSERVER_WIKI_DIR


def _raw(*pages):
    return {'pages': [{'page': i, 'markdown': t} for i, t in enumerate(pages)]}


class Model:
    """A scripted model: the paper reading as given, and an overview citing what it was shown."""

    def __init__(self, reading):
        self.reading = reading
        self.prompts = []

    def __call__(self, prompt, max_tokens):
        self.prompts.append(prompt)
        if 'Write the new overview' in prompt:
            key = prompt.split('[[papers/')[1].split('|')[0].split(']')[0]
            return f'It is treated by these papers [[papers/{key}]] p.1.'
        return json.dumps(self.reading)


READING = {
    'summary': 'A paper on *Redlichia nobilis* from the Gurangri Formation.',
    'key_points': [{'text': 'The oldest trilobite in Korea.', 'page': 1}, {'text': 'Bad page.', 'page': 99}],
    'entities': [
        {'type': 'taxon', 'name': 'Redlichia nobilis Walcott, 1905'.split(' Walcott')[0], 'aliases': ['R. nobilis'],
         'facts': [{'text': 'Oldest trilobite in South Korea.', 'page': 1}]},
        {'type': 'formation', 'name': 'Gurangri Formation', 'aliases': [], 'facts': [{'text': 'Yields R. nobilis.', 'page': 2}]},
        {'type': 'nonsense', 'name': 'x', 'facts': []},
        {'type': 'locality', 'name': 'a/b:c', 'facts': []},
    ]}


def _doc(api, user, tag, title, authors='Yoon, Woon Sang; Lee, Dong-Chan; Hong, Paul', year='2021'):
    doc, _ = put_doc(api, user, tag, _raw('<p>Redlichia nobilis, the oldest trilobite in South Korea</p>',
                                         '<p>The Gurangri Formation yields Redlichia nobilis</p>'))
    Document.objects.filter(pk=doc.pk).update(title=title, authors=authors, year=year)
    return Document.objects.get(pk=doc.pk)


def test_ingest_writes_pages_links_and_one_commit(client, data_dir, wiki_dir, users, api):
    alice, bob = users
    doc = _doc(api, 'alice', 'y', 'Redlichia nobilis, the oldest trilobite in South Korea')
    rec = ingest.ingest(doc, ask=Model(READING))
    assert rec.state == WikiIngest.DONE, rec.error
    key = ingest.paper_key(doc)
    assert key == f'yoon-2021-{doc.sha256[:8]}' and rec.page == f'papers/{key}'
    paper = store.read(rec.page)
    assert f'sha256: {doc.sha256}' in paper and '## Summary' in paper and '(p. 1)' in paper
    assert 'Bad page.' in paper and '(p. 99)' not in paper                  # a page past the end is dropped
    assert '[[taxa/Redlichia nobilis]]' in paper and '[[formations/Gurangri Formation]]' in paper
    assert '[[localities/a b c]]' in paper                                    # path characters made safe
    taxon = store.read('taxa/Redlichia nobilis')
    assert f'- [[papers/{key}|Yoon et al. 2021]] p.1 — Oldest trilobite in South Korea.' in taxon
    assert f'It is treated by these papers [[papers/{key}]] p.1.' in taxon     # the overview, from the bullets
    assert 'aliases: [R. nobilis]' in taxon
    assert '[[taxa/Redlichia nobilis|Redlichia nobilis]]' in store.read('index')
    assert 'ingest | PaperMeister | [[papers/' in store.read('log')
    assert rec.commit and store.history()[0]['id'] == rec.commit and len(store.changed_pages(rec.commit)) >= 5

    # Again: this paper's bullets are replaced, not added twice; an alias finds the same page.
    again = dict(READING, entities=[{'type': 'taxon', 'name': 'R. nobilis', 'aliases': [],
                                     'facts': [{'text': 'Restored by strain analysis.', 'page': None}]}])
    ingest.ingest(doc, ask=Model(again))
    taxon = store.read('taxa/Redlichia nobilis')
    assert 'Restored by strain analysis.' in taxon and 'Oldest trilobite in South Korea.' not in taxon
    assert not store.exists('taxa/R. nobilis')


def test_an_overview_citing_what_it_was_not_given_is_refused(data_dir, wiki_dir, users, api):
    doc = _doc(api, 'alice', 'z', 'Z')
    model = Model(READING)
    model_bad = lambda prompt, n: ('Made up [[papers/other-1999-deadbeef]] p.3.' if 'Write the new overview' in prompt  # noqa: E731
                                   else model(prompt, n))
    ingest.ingest(doc, ask=model_bad)
    assert '_Not written yet._' in store.read('taxa/Redlichia nobilis')


def test_bad_json_fails_the_paper_and_leaves_the_wiki_as_it_was(data_dir, wiki_dir, users, api):
    doc = _doc(api, 'alice', 'b', 'B')
    rec = ingest.ingest(doc, ask=lambda p, n: 'no json here')
    assert rec.state == WikiIngest.FAILED and 'JSON' in rec.error
    assert store.pages() == [] and not [p for p in store.root().rglob('*.md') if 'papers' in str(p)]


def test_private_papers_stay_out_and_long_papers_are_read_in_windows(data_dir, wiki_dir, users, api, monkeypatch):
    alice, _ = users
    call_command('adduser', 'carol', verbosity=0)                       # in no group
    lone = _doc(api, 'carol', 'c', 'Lone')
    assert ingest.ingest(lone, ask=Model(READING)).state == WikiIngest.SKIPPED
    doc, _ = put_doc(api, 'alice', 'p', _raw('<p>Some private trilobite text</p>'), collection='Secret')
    Collection.objects.filter(name='Secret').update(private=True)
    assert ingest.ingest(Document.objects.get(pk=doc.pk), ask=Model(READING)).state == WikiIngest.SKIPPED

    monkeypatch.setattr(ingest, 'WINDOW', 10)
    model = Model(READING)
    rec = ingest.ingest(_doc(api, 'alice', 'l', 'Long'), ask=model)
    assert rec.state == WikiIngest.DONE
    assert sum('part 1 of 2' in p or 'part 2 of 2' in p for p in model.prompts) == 2
    assert any('summary of ONE long paper' in p for p in model.prompts)


def test_cites_and_cited_by_come_from_the_references(data_dir, wiki_dir, users, api):
    old = _doc(api, 'alice', 'o', 'Old', authors='Walcott, Charles', year='1905')
    new = _doc(api, 'alice', 'n', 'New')
    Reference.objects.create(citing=new, order_index=1, raw_text='Walcott 1905', resolved=old)
    ingest.ingest(old, ask=Model(dict(READING, entities=[])))
    ingest.ingest(new, ask=Model(dict(READING, entities=[])))
    assert f'[[papers/{ingest.paper_key(old)}|Walcott 1905]]' in store.read(f'papers/{ingest.paper_key(new)}')
    assert f'[[papers/{ingest.paper_key(new)}|Yoon et al. 2021]]' in store.read(f'papers/{ingest.paper_key(old)}')


def test_the_store_refuses_paths_outside_and_the_schema(wiki_dir):
    store.ensure()
    for bad in ('../x', 'notes/x', 'taxa/', 'taxa/a/b'):
        with pytest.raises(store.WikiError):
            store.write_page(bad, 'x')
    with pytest.raises(store.WikiError):
        store.write_page('AGENTS', 'x')
    assert store.normal('taxa/Redlichia nobilis.md') == 'taxa/Redlichia nobilis'


def test_web_pages_and_the_assistant_tools(client, data_dir, wiki_dir, users, api):
    alice, _ = users
    doc = _doc(api, 'alice', 'w', 'Web')
    rec = ingest.ingest(doc, ask=Model(READING))
    client.force_login(alice)
    page = client.get('/wiki/p/taxa/Redlichia nobilis').content.decode()
    assert 'Oldest trilobite in South Korea.' in page
    assert f'/d/{doc.sha256}?tab=text&amp;at=1#pm-page-0' in page               # a cited page opens that PDF page
    assert '/wiki/p/papers/' in page
    assert client.get('/wiki/').status_code == 200 and 'Redlichia nobilis' in client.get('/wiki/').content.decode()
    assert 'Redlichia' in client.get('/wiki/search?q=oldest trilobite').content.decode()
    assert client.get('/wiki/kind/taxa').status_code == 200
    assert client.get(f'/wiki/history/{rec.page}').status_code == 200
    assert 'Oldest trilobite' in client.get(f'/wiki/change/{rec.commit}').content.decode()
    assert client.get('/wiki/p/taxa/Nothing').status_code == 404
    assert f'/wiki/p/{rec.page}' in client.get(f'/d/{doc.sha256}?tab=metadata').content.decode()

    call_command('adduser', 'carol', verbosity=0)
    client.force_login(get_user_model().objects.get(username='carol'))   # in no group: no wiki
    assert client.get('/wiki/').status_code == 404

    ctx = tools.Context(user=alice, url=lambda p: 'http://x' + p)
    hits = tools.call(ctx, 'wiki_search', {'query': 'oldest trilobite'})
    assert 'taxa/Redlichia nobilis' in [h['page'] for h in hits['pages']]
    read = tools.call(ctx, 'wiki_read', {'page': 'taxa/Redlichia nobilis'})
    assert read['doc_ids'] == {rec.page: doc.pk}


def test_json_after_json_and_a_bad_window_are_survived(data_dir, wiki_dir, users, api, monkeypatch):
    assert ingest.parse_json('```json\n{"a": 1}\n{"b": 2}\n```') == {'a': 1}
    monkeypatch.setattr(ingest, 'WINDOW', 10)
    model = Model(READING)
    seen = []

    def flaky(prompt, n):
        seen.append(prompt)
        return 'oops' if 'part 1 of' in prompt and len(seen) == 1 else model(prompt, n)
    doc = put_doc(api, 'alice', 'f', _raw('<p>one page of text</p>', '<p>two pages of text</p>',
                                          '<p>three pages of text</p>'))[0]
    assert ingest.ingest(doc, ask=flaky).state == WikiIngest.DONE


def test_adopt_records_paper_pages_copied_in(data_dir, wiki_dir, users, api):
    doc = _doc(api, 'alice', 'a', 'Adopted')
    rec = ingest.ingest(doc, ask=Model(READING))
    WikiIngest.objects.all().delete()
    call_command('wiki_ingest', '--adopt', stdout=open('/dev/null', 'w'))
    assert WikiIngest.objects.get(document=doc).page == rec.page


def test_debris_of_a_killed_writer_is_dropped(wiki_dir):
    store.ensure()
    store.write_page('taxa/Half done', '---\ntype: taxon\n---\n# Half done\n')    # never committed
    with store.lock():
        assert not store.exists('taxa/Half done')


def test_pages_of_facts_are_checked_against_the_text():
    pages = {1: '=== p.1 ===\nIntroduction to the Machari Formation.',
             2: '=== p.2 ===\nThe Machari Formation is about 200 m thick and consists of dark grey limestone.',
             3: '=== p.3 ===\nSystematic palaeontology.'}
    # Cited one page off: moved to where it is said.
    assert ingest.check_page('The Machari Formation is 200 m thick, of dark grey limestone.', 3, pages) == (2, True)
    # Not said anywhere near: not found.
    assert ingest.check_page('Ostracods dominate the Hwajeol assemblage near Seokgaejae.', 2, pages)[1] is False
    # Never onto a reference list.
    refs = '\n'.join(f'Choi, D. K., 19{50 + i}: The Machari Formation 200 m thick dark grey limestone. J. Geol.' for i in range(6))
    assert ingest.check_page('The Machari Formation is 200 m thick, of dark grey limestone.', 1,
                             {1: '=== p.1 ===\nIntro.', 2: '=== p.2 ===\n' + refs})[0] == 1
    # A synonymy list is not a reference list.
    assert not ingest._references('=== p.4 ===\n' + '\n'.join(
        f'19{30 + i} Asioptychaspis subglobosa Sun; Kobayashi, p. 118, pl. 12, fig. {i}, not 1-6.' for i in range(6)))
    # A Korean page: an English fact is not judged by its words.
    assert ingest.check_page('Ostracods dominate the Hwajeol assemblage near Seokgaejae.', 1,
                             {1: '=== p.1 ===\n화절층의 패충류 군집은 석개재 부근에서 우세하다.'})[1] is True


def test_keys_names_and_caps():
    class D:
        authors, year, sha256 = '손, 장원; 최, 덕근', '2005', 'ab12cd34' * 8
    assert ingest.paper_key(D) == 'sohn-2005-ab12cd34'
    D.authors = '정직한'
    assert ingest.paper_key(D) == 'jung-2005-ab12cd34'
    assert ingest.romanize('화절') == 'hwajeol'
    assert ingest.entity_cap(10) == 12 and ingest.entity_cap(349) == 40
    out = ingest._entities([{'type': 'taxon', 'name': 'Megagraulos (?) semicircularis', 'facts': []}], 10)
    assert out[0]['name'] == 'Megagraulos semicircularis' and out[0]['aliases'] == ['Megagraulos (?) semicircularis']
    many = [[{'type': 'topic', 'name': f't{i}', 'aliases': [], 'facts': []} for i in range(6)]]
    assert len(ingest._merge_entities(many)) == ingest.MAX_TOPICS
    assert ingest.clean_prose('Based on the provided statements, it is a genus.') == 'It is a genus.'


def test_a_library_paper_without_a_page_links_to_its_document(data_dir, wiki_dir, users, api):
    from wiki.views import render_markdown
    doc = _doc(api, 'alice', 'z', 'A paper not yet in the wiki')
    html, _ = render_markdown(f'---\ntype: topic\n---\n# T\n\n- [[papers/x-2000-{doc.sha256[:8]}|X 2000]]\n'
                              '- [[papers/y-2001-00000000|Y 2001]]\n')
    assert f'/d/{doc.sha256}' in html and 'no wiki page yet' in html
    assert 'class="missing"' in html                       # a key that names no document


def test_a_second_copy_of_a_paper_is_skipped_while_the_first_has_its_page(data_dir, wiki_dir, users, api):
    title = 'Redlichia nobilis, the oldest trilobite in South Korea'
    first, second = _doc(api, 'alice', 'c1', title), _doc(api, 'alice', 'c2', title)
    assert ingest.ingest(first, ask=Model(READING)).state == WikiIngest.DONE
    rec = ingest.ingest(second, ask=Model(READING))
    assert rec.state == WikiIngest.SKIPPED and 'another copy' in rec.error
    # The first copy's page set aside (a fresh wiki): its old record is no copy, the second is read.
    with store.lock():
        store.delete_page(WikiIngest.objects.get(document=first).page)
    assert ingest.ingest(second, ask=Model(READING)).state == WikiIngest.DONE
