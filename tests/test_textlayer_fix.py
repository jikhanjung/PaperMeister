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


def test_discretionary_hyphens_do_not_split_words():
    html = page(('Text', f'<p>incomplete Xystiduridae are {PAD}</p>'))
    layer = f'incom￾plete Xystriduridae are {PAD}'
    assert [(f.old, f.new) for f in tf.plan_page(1, html, layer)] == [('Xystiduridae', 'Xystriduridae')]


def test_words_split_or_joined_by_ocr_are_respaced():
    html = page(('Text', f'<p>section ab axial to [RedlichinidaeZHANG &amp; LIN] {PAD}</p>'))
    layer = f'section abaxial to [Redlichinidae ZHANG & LIN] {PAD}'
    fixes = tf.plan_page(1, html, layer)
    assert [(f.old, f.new, f.category) for f in fixes] == [
        ('ab axial', 'abaxial', 'spacing'), ('RedlichinidaeZHANG', 'Redlichinidae ZHANG', 'spacing')]
    assert 'section abaxial to [Redlichinidae ZHANG &amp; LIN]' in tf.apply_page(html, fixes)


def test_respacing_does_not_cross_tags():
    html = page(('Text', f'<p>ab <i>axial</i> {PAD}</p>'))
    assert tf.plan_page(1, html, f'abaxial {PAD}') == []


def test_blocks_are_placed_in_a_layer_with_other_column_order():
    left = 'the cranium is wide and the glabella tapers forward to the front'
    right = 'pygidium small with three axial rings and a narrow pygidal border'
    html = page(('Text', f'<p>{left}</p>'), ('Text', f'<p>{right}</p>'))
    layer = right.replace('pygidal', 'pygidial') + '\r\n' + left.replace('cranium', 'cranidium')
    assert sorted((f.old, f.new) for f in tf.plan_page(1, html, layer)) == [
        ('cranium', 'cranidium'), ('pygidal', 'pygidial')]


def test_compound_hyphen_is_not_joined():
    html = page(('Text', f'<p>a lower-rank taxon {PAD}</p>'))
    assert tf.plan_page(1, html, f'a lower-\r\nrank taxon {PAD}') == []


def test_block_edge_word_is_fixed():
    body = 'the line between the facial sutures is the cranium'
    html = page(('Text', f'<p>{body}</p>'), ('Text', f'<p>{PAD}</p>'))
    layer = body.replace('cranium', 'cranidium') + ' GLABELLA A small knob ' + PAD
    assert [(f.old, f.new) for f in tf.plan_page(1, html, layer)] == [('cranium', 'cranidium')]


def test_ufffe_as_a_real_hyphen_is_not_joined():
    html = page(('Text', f'<p>affect only lower rank categories {PAD}</p>'))
    assert tf.plan_page(1, html, f'affect only lower￾ank categories {PAD}'.replace('eank', 'erank')) == []


def test_fix_raw_and_original_backup(tmp_path):
    raw = {'pages': [{'page': 0, 'markdown': page(('Text', f'<p>cranium {PAD}</p>'))}]}
    fixed, fixes, rows = tf.fix_raw(raw, {1: f'cranidium {PAD}'})
    assert [f.new for f in fixes] == ['cranidium'] and len(rows) == 1
    assert 'cranidium' in fixed['pages'][0]['markdown']
    path = tmp_path / 'a.json'
    assert tf.original_backup(str(path)) is None
    for ts in ('20261215_2', '20261215_1'):
        (tmp_path / f'a.json.pre-textlayer-{ts}').write_text('{}')
    assert tf.original_backup(str(path)).endswith('pre-textlayer-20261215_1')


def test_manual_edits(tmp_path):
    html = page(('Section-Header', '<h2>Family REDLICINIDAE</h2>'), ('Text', '<p>[RedlichinidaeZHANG &amp; LIN]</p>'))
    raw = {'pages': [{'page': 489, 'markdown': html}]}
    edits = [{'page': 490, 'old': 'REDLICINIDAE', 'new': 'REDLICHINIDAE'},
             {'page': 490, 'old': 'RedlichinidaeZHANG', 'new': 'Redlichinidae ZHANG'},
             {'page': 490, 'old': 'data-label', 'new': 'zzz'},  # only in tags: never
             {'page': 12, 'old': 'gone', 'new': 'here'}]
    stats = Counter()
    out, fixes, rows = tf.apply_manual(raw, edits, stats)
    assert [f.category for f in fixes] == ['manual', 'manual'] and len(rows) == 2
    assert 'Family REDLICHINIDAE' in out['pages'][0]['markdown']
    assert '[Redlichinidae ZHANG &amp; LIN]' in out['pages'][0]['markdown']
    assert stats['manual'] == 2 and len([k for k in stats if 'matches' in k]) == 2
    again = Counter()
    tf.apply_manual(out, edits[:2], again)
    assert again['manual: already made'] == 2


def test_shipped_manual_edits_load():
    sha = '6da83e8d1c92802f80c236a40d0ae4d93adc34ba1c71fff67bd5a1f610615aae'
    assert len(tf.manual_edits(sha)) == 4 and tf.manual_edits('0' * 64) == []
