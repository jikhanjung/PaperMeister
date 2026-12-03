"""How a display name becomes Zotero's firstName / lastName.

Until 2026-12-02 a CJK name with spaces went through the Western "First Last"
rule: '小林 貞一' was written to Zotero as lastName 貞一, firstName 小林, and
'이 상 현' (a thesis cover, one syllable per token) as lastName 현,
firstName '이 상' — 209 names on 137 live items by then."""
import pytest

from papermeister.zotero_writeback import _split_first_last, _split_name_for_zotero


@pytest.mark.unit
@pytest.mark.parametrize('name, first, last', [
    # what already worked
    ('Kobayashi, Teiichi', 'Teiichi', 'Kobayashi'),
    ('Teiichi Kobayashi', 'Teiichi', 'Kobayashi'),
    ('Seon-Hwa Jeong', 'Seon-Hwa', 'Jeong'),
    ('이병섭', '병섭', '이'),          # unspaced Korean, 3 → 1/2
    ('小林貞一', '貞一', '小林'),      # unspaced Japanese, 4 → 2/2
    # a space in a CJK name marks surname | given name, surname first
    ('小林 貞一', '貞一', '小林'),
    ('小泉 斉', '斉', '小泉'),
    ('이 상현', '상현', '이'),
    ('남궁 민수', '민수', '남궁'),
    ('이 현', '현', '이'),
    # one syllable per token says nothing about the split: read it unspaced
    ('이 상 현', '상현', '이'),
    ('元 鍾 寬', '鍾寬', '元'),
    ('卢 衍 豪', '衍豪', '卢'),
    # katakana only is a foreign name, mostly given name first
    ('ロバート ジェンキンス', 'ロバート', 'ジェンキンス'),
    ('ジェンキンス', '', 'ジェンキンス'),
    ('小泉 さくら', 'さくら', '小泉'),
])
def test_split_first_last(name, first, last):
    assert _split_first_last(name) == (first, last)


@pytest.mark.unit
def test_names_that_do_not_split_stay_one_field():
    assert _split_name_for_zotero('이현') == {'creatorType': 'author', 'name': '이현'}
    assert _split_name_for_zotero('Smith') == {'creatorType': 'author', 'name': 'Smith'}


@pytest.mark.unit
def test_the_desktop_comparison_splits_the_way_zotero_is_written():
    from desktop.services.biblio_service import format_author_display, split_author_name
    for name in ('小林 貞一', '이 상 현', 'Teiichi Kobayashi', 'Go, In Hee'):
        assert split_author_name(name) == _split_first_last(name)
    assert format_author_display('이 상 현') == '이, 상현'
