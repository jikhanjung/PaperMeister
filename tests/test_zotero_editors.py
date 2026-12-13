"""Edited volumes: editors and chapter writers are not authors, and stay that way.

A whole edited volume in Zotero has editors (creatorType "editor") and, where a
chapter matters, its writers as "contributor" — no authors (2026-12-13: the
Redlichiida scan missed original descriptions because volumes listed only their
editors, as authors). The desktop lists editors and contributors in the authors'
place so the volume can be found by them; writeback must never turn them into
authors or drop them.
"""
from types import SimpleNamespace

import pytest

from papermeister.zotero_client import ZoteroClient

EDITED = [
    {'creatorType': 'editor', 'lastName': 'Zhuravleva', 'firstName': 'I.T.'},
    {'creatorType': 'editor', 'lastName': 'Meshkova', 'firstName': 'N.P.'},
    {'creatorType': 'contributor', 'lastName': 'Repina', 'firstName': 'L.N.'},
]


def _meta(creators):
    client = ZoteroClient.__new__(ZoteroClient)
    return client._parse_item_metadata({'key': 'K', 'creators': creators, 'date': '1979'})


def _biblio(*authors):
    import json
    return SimpleNamespace(title='', year=None, journal='', doi='', volume='', issue='', pages='',
                           abstract='', language='', authors_json=json.dumps(list(authors)), paper_id=0)


@pytest.mark.unit
def test_an_edited_volume_lists_its_editors_then_contributors():
    assert _meta(EDITED)['authors'] == ['Zhuravleva, I.T.', 'Meshkova, N.P.', 'Repina, L.N.']


@pytest.mark.unit
def test_authors_win_over_editors():
    creators = [{'creatorType': 'editor', 'name': 'Xi\'an Institute of Geology and Mineral Resources'},
                {'creatorType': 'author', 'lastName': 'Zhou', 'firstName': 'Zhiqiang'}]
    assert _meta(creators)['authors'] == ['Zhou, Zhiqiang']


@pytest.mark.unit
def test_an_automatic_fill_leaves_an_edited_volume_alone():
    from papermeister.zotero_writeback import _compute_patch
    data = {'itemType': 'book', 'title': 'T', 'date': '1979', 'creators': EDITED}
    assert 'creators' not in _compute_patch(_biblio('Zhuravleva, I.T.'), data, force_override=False)


@pytest.mark.unit
def test_a_forced_fill_keeps_editors_and_does_not_repeat_them():
    from papermeister.zotero_writeback import _compute_patch
    data = {'itemType': 'book', 'title': 'T', 'date': '1979', 'creators': EDITED}
    patch = _compute_patch(_biblio('I.T. Zhuravleva', 'A.Yu. Rozanov'), data, force_override=True)
    assert patch['creators'][:3] == EDITED
    assert [c['creatorType'] for c in patch['creators']] == ['editor', 'editor', 'contributor', 'author']
    assert patch['creators'][3]['lastName'] == 'Rozanov'


@pytest.mark.unit
def test_keeping_the_listed_names_on_the_comparison_screen_writes_nothing():
    from papermeister.zotero_writeback import _compute_override_patch
    data = {'itemType': 'book', 'creators': EDITED}
    lines = 'Zhuravleva, I.T.\nMeshkova, N.P.\nRepina, L.N.'
    assert 'creators' not in _compute_override_patch({'authors': lines}, data)


@pytest.mark.unit
def test_a_new_name_on_the_comparison_screen_is_added_as_an_author_beside_the_editors():
    from papermeister.zotero_writeback import _compute_override_patch
    data = {'itemType': 'book', 'creators': EDITED}
    patch = _compute_override_patch({'authors': 'Zhuravleva, I.T.\nRozanov, A.Yu.'}, data)
    assert patch['creators'] == EDITED + [{'creatorType': 'author', 'firstName': 'A.Yu.', 'lastName': 'Rozanov'}]


@pytest.mark.unit
def test_an_empty_item_still_gets_its_authors():
    from papermeister.zotero_writeback import _compute_patch
    data = {'itemType': 'journalArticle', 'title': 'T', 'date': '1979', 'creators': []}
    patch = _compute_patch(_biblio('L.N. Repina'), data, force_override=False)
    assert patch['creators'] == [{'creatorType': 'author', 'firstName': 'L.N.', 'lastName': 'Repina'}]


@pytest.mark.unit
def test_a_type_upgrade_keeps_editors():
    from papermeister.zotero_writeback import _build_type_upgrade_payload
    client = SimpleNamespace(_zot=SimpleNamespace(item_template=lambda t: {'itemType': t, 'title': '', 'creators': []}))
    data = {'key': 'K', 'version': 1, 'title': 'x.pdf', 'creators': EDITED[:2]}
    payload = _build_type_upgrade_payload(client, data, _biblio('I.T. Zhuravleva', 'L.N. Repina'), 'book')
    assert payload['creators'][:2] == EDITED[:2]
    assert [c.get('lastName') for c in payload['creators'][2:]] == ['Repina']
