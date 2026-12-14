"""papermeister/logos.py: a picture matches the logo library however it is turned (devlog 145)."""
import random

import pytest
from PIL import Image, ImageDraw

from papermeister import logos


def stamp(seed=1, size=120):
    """A round stamp with an irregular pattern, white ground."""
    rnd = random.Random(seed)
    im = Image.new('L', (size, size), 255)
    d = ImageDraw.Draw(im)
    d.ellipse((4, 4, size - 5, size - 5), outline=0, width=5)
    for _ in range(14):
        x, y = rnd.randint(25, size - 45), rnd.randint(25, size - 45)
        d.rectangle((x, y, x + rnd.randint(6, 20), y + rnd.randint(6, 20)), fill=rnd.choice((0, 60, 120)))
    return im


def wordmark(seed=3):
    rnd = random.Random(seed)
    im = Image.new('L', (200, 60), 255)
    d = ImageDraw.Draw(im)
    for i in range(12):
        x = 8 + i * 15
        d.rectangle((x, 10 + rnd.randint(0, 12), x + 9, 50), fill=0)
    return im


def library_of(*images):
    out = []
    for i, im in enumerate(images):
        g = logos.prepare(im)
        h, c = logos.canonical(g)
        out.append(logos.Entry(i, f'logo {i}', h, c, g.size[0] / g.size[1]))
    return tuple(out)


@pytest.mark.unit
def test_the_same_picture_matches():
    lib = library_of(stamp(), wordmark())
    assert logos.match(stamp(), lib).group == 0
    assert logos.match(wordmark(), lib).group == 1


@pytest.mark.unit
@pytest.mark.parametrize('angle', [90, 180, 33, 127, 251])
def test_a_stamp_turned_any_way_matches(angle):
    lib = library_of(stamp())
    turned = stamp().rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    m = logos.match(turned, lib)
    assert m is not None and m.group == 0


@pytest.mark.unit
def test_a_wordmark_mirrored_or_turned_matches_and_others_do_not():
    lib = library_of(wordmark())
    assert logos.match(wordmark().rotate(90, expand=True), lib).group == 0
    assert logos.match(wordmark().transpose(Image.FLIP_LEFT_RIGHT), lib).group == 0
    assert logos.match(stamp(9), lib) is None          # another shape altogether
    assert logos.match(wordmark(seed=11), library_of(stamp())) is None


@pytest.mark.unit
def test_blank_boxes_and_slivers_never_match():
    lib = library_of(Image.new('L', (100, 100), 250), stamp())
    assert logos.match(Image.new('L', (100, 100), 250), lib) is None
    assert logos.match(Image.new('L', (100, 2), 0), lib) is None


@pytest.mark.unit
def test_the_shipped_library_loads():
    lib = logos.load()
    assert len(lib) > 1000
    assert {e.label for e in lib} >= {'JSTOR · STOR'} or any('JSTOR' in e.label for e in lib)


class Row:
    def __init__(self, id, page, bbox, name='', dismissed=False, user_confirmed=False):
        self.id, self.page, self.bbox_page_1000, self.name = id, page, str(list(bbox)), name
        self.dismissed, self.dismissed_by, self.user_confirmed = dismissed, '', user_confirmed
        self.bbox_locked = self.caption_locked = self.panels_locked = False


@pytest.mark.unit
def test_find_logos_checks_small_unnamed_untouched_rows_and_renders_each_page_once():
    page = Image.new('L', (1000, 1000), 255)
    page.paste(stamp().resize((200, 200)), (100, 100))  # the stamp, printed bigger, at 100..300 permille
    lib = library_of(stamp())
    rendered = []

    def render(n):
        rendered.append(n)
        return page
    rows = [Row(1, 0, (100, 100, 300, 300)),                       # the stamp
            Row(2, 0, (100, 100, 300, 300), name='Fig. 1'),        # named: a real figure
            Row(3, 0, (100, 100, 300, 300), user_confirmed=True),  # a person's
            Row(4, 0, (0, 0, 900, 900)),                           # too big to be a logo
            Row(5, 0, (500, 500, 700, 700)),                       # blank
            Row(6, 1, (100, 100, 300, 300))]                       # same stamp, next page
    found = logos.find_logos(rows, render, lib)
    assert sorted(r.id for r, _ in found) == [1, 6]
    assert rendered == [0, 1]
