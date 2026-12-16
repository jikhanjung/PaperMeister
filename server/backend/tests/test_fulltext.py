"""library.fulltext: one query language over both databases (devlog 20261216_P01).
CI runs all of these on SQLite and on PostgreSQL."""
import threading

import pytest
from django.db import connection, transaction

from library import fulltext
from library.models import Document, Figure, FigureEntry, Passage, Reference

postgres = pytest.mark.skipif("connection.vendor != 'postgresql'", reason='PostgreSQL only')
TEXTS = {
    'syst': 'Systematic palaeontology. Redlichia chinensis Walcott is common here; Redlichiidae too.',
    'snaj': 'After Šnajdr and Cuen-Romero, the Burgess Shale and the Wheeler Shale hold agnostids.',
    'rus': 'Трилобиты кембрия Сибири: Ёлкин описал Novák.',
    'geo': 'Shale of the Burgess quarry, with no fossils at all in it, only site and core.',
    'num': 'USNM 57623, figured as Plate 12, fig. 3b; new species of Olenellus from Morocco.',
}


@pytest.fixture
def texts(db):
    out = {}
    for n, (name, text) in enumerate(TEXTS.items()):
        doc = Document.objects.create(sha256=f'{n:064x}', md5=f'{n:032x}', size=1, title=f'Paper {name}')
        Passage.objects.create(document=doc, page=0, text=text)
        out[doc.pk] = name
    return out


@pytest.mark.parametrize(('query', 'found'), [
    ('redlichia', 'syst'), ('REDLICHIA chinensis', 'syst'), ('Redlichi*', 'syst'), ('redlichi', ''),
    ('"Burgess Shale"', 'snaj'), ('Burgess Shale', 'snaj geo'), ('Burgess shale NOT quarry', 'snaj'),
    ('snajdr', 'snaj'), ('Šnajdr', 'snaj'), ('novak', 'rus'), ('трилобиты', 'rus'),
    ('Cuen-Romero', 'snaj'), ('"cuen romero"', 'snaj'), ("O'Neil", ''), ('57623', 'num'), ('3b', 'num'),
    ('Olenellus OR Redlichia', 'syst num'), ('agnostids (wheeler OR quarry)', 'snaj'),
    ('Morocco OR burgess quarry', 'num geo'), ('"new species" AND morocco', 'num'),
    ('"species new"', ''), ('"burgess sha*"', ''), ('"burgess sha"*', 'snaj'),
    ('NOT shale', ''), ('***', ''), ('( - )', ''), ('"', ''), ('shale OR', 'snaj geo'), ("shale'; DROP", ''),
])
def test_the_same_query_finds_the_same_everywhere(texts, query, found):
    reading = fulltext.read(query)
    rows = fulltext.passages(reading, 100) if reading else []
    assert {texts[r[0]] for r in rows} == set(found.split())
    assert all(r[3] < 0 for r in rows) and [r[3] for r in rows] == sorted(r[3] for r in rows)


def test_the_rank_counts_a_phrase_as_one_thing(db):
    def page(n, text):
        doc = Document.objects.create(sha256=f'{n:064x}', md5=f'{n:032x}', size=1)
        Passage.objects.create(document=doc, page=0, text=text + ' filler' * 20)
        return doc.pk
    apart = page(1, 'core here and there a core of some site, a core and a site')
    twice = page(2, 'core site and again core site, then nothing of the kind')
    once = page(3, 'one core site, then nothing of the kind, nothing at all of it')
    for n in range(4, 12):
        page(n, 'unrelated words')
    assert [r[0] for r in fulltext.passages(fulltext.read('"core site"'), 10)] == [twice, once]
    assert {r[0] for r in fulltext.passages(fulltext.read('core site'), 10)} == {apart, twice, once}


def test_changes_are_searched_at_once(texts):
    p = Passage.objects.get(document__title='Paper syst')
    p.text = 'Now about Paradoxides only'
    p.save()
    assert [r[0] for r in fulltext.passages(fulltext.read('paradoxides'), 9)] == [p.document_id]
    assert fulltext.read('redlichia') and fulltext.passages(fulltext.read('redlichia'), 9) == []
    Document.objects.filter(pk=p.document_id).update(title='Agnostida', authors='Öpik, A. A.')
    assert [r[0] for r in fulltext.documents(fulltext.read('opik'), 9)] == [p.document_id]
    assert fulltext.documents(fulltext.read('syst'), 9) == []


def test_figures_and_their_entries(texts):
    fig = Figure.objects.create(document_id=min(texts), page=0, bbox_page_1000='[0, 0, 9, 9]', name='Plate 12',
                                caption='Olenellid trilobites')
    entry = FigureEntry.objects.create(figure=fig, order=0, label='3', specimen_number='NIGPAS 57623',
                                       description='cranidium')
    assert [r[0] for r in fulltext.figures(fulltext.read('"plate 12" olenellid'), 9)] == [fig.pk]
    assert [r[:2] for r in fulltext.entries(fulltext.read('57623 cranidium'), 9)] == [(fig.pk, entry.pk)]


def test_an_excerpt_marks_what_was_asked_for(texts):
    reading = fulltext.read('snajdr "wheeler shale"')
    doc, page, pk, _ = fulltext.passages(reading, 9)[0]
    text = fulltext.snippets(reading, [pk])[pk]
    assert '**Šnajdr**' in text and '**Wheeler Shale**' in text


def test_no_nul_is_stored(texts):
    doc = Document.objects.get(pk=min(texts))
    Passage.objects.bulk_create([Passage(document=doc, page=1, text='tri\x00lobite')])
    ref = Reference.objects.create(citing=doc, order_index=0, raw_text='a\x00b', authors_json=['Li\x00n', 'Wu'])
    ref.refresh_from_db()
    assert Passage.objects.get(document=doc, page=1).text == 'trilobite'
    assert ref.raw_text == 'ab'
    if connection.vendor == 'postgresql':       # SQLite keeps JSON as text, the NUL written out in it
        assert ref.authors_json == ['Lin', 'Wu']
    assert fulltext.read('tri\x00lobite')


@postgres
def test_han_kana_and_hangul_are_found_inside_a_run(db):
    doc = Document.objects.create(sha256='a' * 64, md5='b' * 32, size=1)
    Passage.objects.create(document=doc, page=0, text='캄브리아기의 삼엽충에서 나온 寒武紀三葉虫化石と、Redlichia属')
    for q in ('삼엽충', '三葉虫', '化石', 'redlichia', '캄브리아기 三葉虫'):
        reading = fulltext.read(q)
        rows = fulltext.passages(reading, 9)
        assert len(rows) == 1, q
        assert '**' in fulltext.snippets(reading, [rows[0][2]])[rows[0][2]], q
    assert fulltext.passages(fulltext.read('葉三虫'), 9) == []


@postgres
def test_a_page_too_long_for_an_index_entry_is_still_saved(db):
    doc = Document.objects.create(sha256='a' * 64, md5='b' * 32, size=1)
    Passage.objects.create(document=doc, page=0, text='first ' + ' '.join(f'w{n:07d}x' for n in range(150_000)))
    assert len(fulltext.passages(fulltext.read('first'), 9)) == 1


@postgres
def test_pages_replaced_twice_at_once_are_there_once(transactional_db):
    from pipeline import ocr_stage
    doc = Document.objects.create(sha256='a' * 64, md5='b' * 32, size=1)
    barrier, errors = threading.Barrier(2), []

    def replace(tag):
        try:
            with transaction.atomic():
                barrier.wait(10)
                ocr_stage._replace_passages(doc, [Passage(document=doc, page=n, text=f'{tag} {n}') for n in range(50)])
        except Exception as exc:  # noqa: BLE001 — reported below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=replace, args=(t,)) for t in ('one', 'two')]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors
    texts = list(Passage.objects.filter(document=doc).values_list('text', flat=True))
    assert len(texts) == 50 and len({t.split()[0] for t in texts}) == 1


def test_a_pdf_that_arrives_during_a_sync_finds_its_file(db, users, monkeypatch):
    """Neither sees the other's rows until both have committed; the sync looks once more."""
    from library import snapshot
    from library.models import ItemFile, Source
    alice, _ = users
    source = Source.objects.create(user=alice, kind=Source.DIRECTORY, name='Papers', external_id='x')
    real = snapshot._find_document

    def not_yet(sha, md5):      # as the sync saw it: no such document
        return None if sha else real(sha, md5)

    monkeypatch.setattr(snapshot, '_find_document', not_yet)
    doc = Document.objects.create(sha256='c' * 64, md5='d' * 32, size=3)
    out = snapshot.apply(source, {'source_version': '1', 'collections': [], 'items': [
        {'key': 'a.pdf', 'item_type': 'document', 'title': 'A', 'files': [
            {'key': 'a.pdf', 'filename': 'a.pdf', 'sha256': doc.sha256, 'md5': doc.md5, 'size': 3}]}]})
    assert ItemFile.objects.get().document_id == doc.pk and out['files']['missing'] == 0


@postgres
def test_russian_yo_is_found_written_either_way(texts):
    assert [texts[r[0]] for r in fulltext.passages(fulltext.read('елкин'), 9)] == ['rus']
