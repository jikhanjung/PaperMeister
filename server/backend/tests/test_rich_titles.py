"""Zotero's rich-text titles (library/templatetags/rich.py)."""
from library.templatetags.rich import plain, rich


def test_the_four_zotero_tags_are_kept_and_everything_else_is_text():
    assert rich('<i>Cruziana</i> traces') == '<i>Cruziana</i> traces'
    assert rich('H<sub>2</sub>O and 10<sup>3</sup>, <b>bold</b>') == 'H<sub>2</sub>O and 10<sup>3</sup>, <b>bold</b>'
    assert rich('<span class="nocase">iPhone</span> & <span style="font-variant:small-caps;">Lee</span>') == \
        'iPhone &amp; Lee'
    assert rich('<i onclick="x()">A</i><script>alert(1)</script>') == '<i>A</i>alert(1)'
    assert rich('size < 2 mm, 5<6') == 'size &lt; 2 mm, 5&lt;6'


def test_markup_stays_balanced_and_truncation_keeps_it_closed():
    assert rich('<i>open to the end') == '<i>open to the end</i>'
    assert rich('stray</i> close') == 'stray close'
    assert rich('<i><b>x</i> y') == '<i><b>x</b></i> y'
    assert rich('<i>Agnostus pisiformis</i> from Sweden', 12) == '<i>Agnostus pi…</i>'


def test_plain_drops_the_markup():
    assert plain('<i>Cruziana</i> traces of <span class="nocase">Saaremaa</span>') == 'Cruziana traces of Saaremaa'
