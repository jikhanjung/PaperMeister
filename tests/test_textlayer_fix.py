from collections import Counter

import pytest

from papermeister import textlayer_fix as tf

PAD = ' '.join(['filler'] * 12)  # pages need a few words of layer text to count


def page(*blocks):
    return '\n'.join(f'<div data-bbox="0 0 1 1" data-label="{label}">{body}</div>' for label, body in blocks)


def test_misread_words_take_the_layer_spelling():
    html = page(('Section-Header', '<h2>Suborder REDLICHINA</h2>'),
                ('Text', f'<p>The cranium and the doubleure of <i>Redlichia</i>. {PAD}</p>'))
    layer = f'Suborder REDLICHIINA\r\nThe cranidium and the doub-\r\nlure of Redlichia. {PAD}'
    fixes = tf.plan_page(1, html, layer)
    assert [(f.old, f.new) for f in fixes] == [('REDLICHINA', 'REDLICHIINA'), ('cranium', 'cranidium'),
                                              ('doubleure', 'doublure')]
    out = tf.apply_page(html, fixes)
    assert 'REDLICHIINA' in out and 'cranidium' in out and 'doublure' in out
    assert '<i>Redlichia</i>' in out and 'data-bbox="0 0 1 1"' in out


def test_image_blocks_and_tags_are_left_alone():
    html = page(('Image', 'A cranium shown'), ('Text', f'<p>cranium {PAD}</p>'))
    layer = f'cranidium {PAD}'
    fixes = tf.plan_page(1, html, layer)
    assert len(fixes) == 1 and fixes[0].block == 'Text'
    assert tf.apply_page(html, fixes).startswith(page(('Image', 'A cranium shown')))


def test_accents_the_layer_cannot_hold_are_kept():
    # The layer draws the caron apart: ŠNAJDR comes out SNAJDR.
    html = page(('Text', f'<p>holotype ŠNAJD, 1958 Ústředního {PAD}</p>'))
    layer = f'holotype SNAJDR, 1958 Ústredního {PAD}'
    assert [(f.old, f.new) for f in tf.plan_page(1, html, layer)] == [('ŠNAJD', 'ŠNAJDR')]


def test_accents_the_layer_has_are_taken():
    html = page(('Text', f'<p>after HUPE and ØPIK {PAD}</p>'))
    layer = f'after HUPÉ and ÖPIK {PAD}'
    fixes = tf.plan_page(1, html, layer)
    assert [(f.new, f.category) for f in fixes] == [('HUPÉ', 'accent'), ('ÖPIK', 'spelling')]  # Ø has no base letter


def test_words_on_the_page_case_and_unlike_words_stay():
    stats = Counter()
    html = page(('Text', f'<p>Walch said Richter fig. three cranium {PAD} cranium</p>'))
    layer = f'WALCH said Moore fig. three cranium {PAD} cranidium'
    assert tf.plan_page(1, html, layer, stats) == []  # cranium is elsewhere on the layer page
    assert stats['rejected: case only'] == 1 and stats['rejected: unlike'] == 1


def test_page_without_text_layer_is_skipped():
    stats = Counter()
    assert tf.plan_page(1, page(('Text', 'cranium')), 'x', stats) == []
    assert stats['pages without text layer'] == 1


def test_apply_refuses_stale_offsets():
    html = page(('Text', f'<p>cranium {PAD}</p>'))
    fix = tf.plan_page(1, html, f'cranidium {PAD}')[0]
    with pytest.raises(ValueError):
        tf.apply_page(html.replace('cranium', 'granium'), [fix])


def test_raw_result_round_trip():
    raw = {'pages': [{'page': 0, 'markdown': page(('Text', f'<p>cranium {PAD}</p>'))},
                     {'page': 1, 'markdown': page(('Text', f'<p>pygidal {PAD}</p>'))}]}
    layer = {1: f'cranidium {PAD}', 2: f'pygidial {PAD}'}
    fixes = tf.plan_raw(raw, layer)
    out = tf.apply_raw(raw, fixes)
    assert 'cranidium' in out['pages'][0]['markdown'] and 'pygidial' in out['pages'][1]['markdown']
    assert 'cranium' in raw['pages'][0]['markdown']  # the input is not changed
    assert tf.plan_raw(out, layer) == []  # a second run finds nothing
    assert 'cranium' in next(tf.tsv_rows(raw, fixes))[-1]
