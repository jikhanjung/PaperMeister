"""Logos, seals, stamps and icons people have already seen — match a picture against them.

The library (`logo_library.json`, built from the server's logo review, devlog 144/145)
holds, for each group a person kept (JSTOR, Elsevier, a library's stamp, …), the
difference hashes of a few representative crops. A candidate picture is hashed the
same way in all eight 90°/mirror orientations and — when it is roughly square, as
seals and stamps are — turned through a full circle in 10° steps, and matches a
group when one of those hashes is close to one of the group's.

Only Pillow. The crop handed in is the picture as rendered from the PDF; how it was
rendered matters little, since every hash is taken at 17×16.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageOps

LIBRARY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logo_library.json')

THUMB = 160           # the long side every crop is reduced to before hashing
ROUND = (0.75, 1.33)  # width / height of a crop that may be a seal turned at any angle
ROT_STEP = 10         # degrees between the turns tried for a round crop
MIN_DETAIL = 1.5      # mean grey step between neighbours at 64×64: below it a blank box or a bar
MAX_DISTANCE = 30     # of 256 bits; above it graphs and photos start to match (devlog 145)
MIN_STRIPES = 4.0     # a barcode entry matches only a crop this much more striped one way
ASPECT_SLACK = 1.3    # a match must have about the same shape (or the 90°-turned one)


def dhash(gray: Image.Image, n: int = 16) -> int:
    """Difference hash: n*n bits, each 'is this pixel brighter than its right neighbour'."""
    small = gray.resize((n + 1, n), Image.LANCZOS).tobytes()
    h = 0
    for y in range(n):
        row = y * (n + 1)
        for x in range(n):
            h = (h << 1) | (small[row + x] > small[row + x + 1])
    return h


def prepare(img: Image.Image) -> Image.Image:
    g = img.convert('L')
    g.thumbnail((THUMB, THUMB))
    return g


def _steps(gray: Image.Image) -> tuple[int, int]:
    p = gray.resize((64, 64)).tobytes()
    dx = sum(abs(p[y * 64 + x] - p[y * 64 + x + 1]) for y in range(64) for x in range(63))
    dy = sum(abs(p[y * 64 + x] - p[(y + 1) * 64 + x]) for y in range(63) for x in range(64))
    return dx, dy


def detail(gray: Image.Image) -> float:
    """Mean grey step between neighbouring pixels. A blank box's hash is noise that
    matches other blank boxes, so neither a crop nor a library entry this plain counts."""
    dx, dy = _steps(gray)
    return (dx + dy) / (2 * 63 * 64)


def stripes(gray: Image.Image) -> float:
    """How much more the crop changes along one axis than the other — a barcode's stripes.

    A barcode's hash is a row of near-identical bits that many plain boxes share, so a
    barcode entry also asks for this."""
    dx, dy = _steps(gray)
    r = (dx + 1) / (dy + 1)
    return max(r, 1 / r)


def is_round(aspect: float) -> bool:
    return ROUND[0] <= aspect <= ROUND[1]


def orientation_hashes(gray: Image.Image) -> list[int]:
    """The hash of the crop turned 0/90/180/270° and of each mirrored."""
    turns = [gray.rotate(a, expand=True) for a in (0, 90, 180, 270)]
    return [dhash(t) for t in turns + [ImageOps.mirror(t) for t in turns]]


def rotation_hashes(gray: Image.Image, step: int = ROT_STEP) -> list[int]:
    """The hash of the crop's inscribed circle turned through 360° — a stamp at any angle."""
    n = 96
    g = gray.resize((n, n), Image.LANCZOS)
    mask = Image.new('L', (n, n), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, n - 1, n - 1), fill=255)
    white = Image.new('L', (n, n), 255)
    return [dhash(Image.composite(g.rotate(a, resample=Image.BICUBIC, fillcolor=255), white, mask))
            for a in range(0, 360, step)]


def canonical(gray: Image.Image) -> tuple[int, int | None]:
    """What the library stores for a crop: its upright hash and, if round, its upright circle hash."""
    w, h = gray.size
    return dhash(gray), (rotation_hashes(gray, 360)[0] if is_round(w / h) else None)


@dataclass(frozen=True)
class Entry:
    group: int
    label: str
    hash: int
    circle: int | None
    aspect: float
    barcode: bool = False


@dataclass(frozen=True)
class Match:
    group: int
    label: str
    distance: int


@lru_cache(maxsize=4)
def load(path: str = LIBRARY_PATH) -> tuple[Entry, ...]:
    if not os.path.exists(path):
        return ()
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    out = []
    for g in data['groups']:
        for r in g['reps']:
            out.append(Entry(g['g'], g['label'], int(r['h'], 16),
                             int(r['c'], 16) if r.get('c') else None, r['ar'], g.get('kind') == 'barcode'))
    return tuple(out)


def match(img: Image.Image, library: tuple[Entry, ...] | None = None,
          max_distance: int = MAX_DISTANCE) -> Match | None:
    """The library group this picture is, if any."""
    library = load() if library is None else library
    if not library:
        return None
    gray = prepare(img)
    w, h = gray.size
    if w < 4 or h < 4 or detail(gray) < MIN_DETAIL:
        return None
    aspect = w / h
    turned = orientation_hashes(gray)
    circle = rotation_hashes(gray) if is_round(aspect) else None
    striped = None
    best: Match | None = None
    for e in library:
        if e.barcode:
            if striped is None:
                striped = stripes(gray) >= MIN_STRIPES
            if not striped:
                continue
        shape = min(max(aspect, e.aspect) / min(aspect, e.aspect),
                    max(1 / aspect, e.aspect) / min(1 / aspect, e.aspect))
        d = min((e.hash ^ t).bit_count() for t in turned) if shape <= ASPECT_SLACK else 256
        if circle is not None and e.circle is not None:
            d = min(d, min((e.circle ^ c).bit_count() for c in circle))
        if d <= max_distance and (best is None or d < best.distance):
            best = Match(e.group, e.label, d)
            if d == 0:
                break
    return best


# ---- folding stored rows ----------------------------------------------------------

LOGO = 'logo'                 # dismissed_by of a row folded as a logo (by rule, by a person or here)
MAX_AREA = 250_000            # permille²: a quarter of the page; logos are small, plates are not
RENDER_DPI = 72               # what the library's crops were cut at


def candidates(rows) -> list:
    """Rows worth checking: shown, unnamed (no own figure number), nobody's, not big."""
    from papermeister.figure_store import protection
    out = []
    for row in rows:
        if row.dismissed or row.name or protection(row).assembly:
            continue
        x0, y0, x1, y1 = json.loads(row.bbox_page_1000)
        if (x1 - x0) * (y1 - y0) <= MAX_AREA:
            out.append(row)
    return out


def crop(page: Image.Image, bbox) -> Image.Image:
    x0, y0, x1, y1 = bbox
    w, h = page.size
    a, b = int(x0 * w / 1000), int(y0 * h / 1000)
    return page.crop((a, b, max(int(x1 * w / 1000), a + 2), max(int(y1 * h / 1000), b + 2)))


def find_logos(rows, render_page, library: tuple[Entry, ...] | None = None) -> list[tuple]:
    """(row, Match) for each candidate row whose picture is in the library.

    `render_page(page_no)` gives the page as a PIL image at RENDER_DPI, or None; each
    page is rendered once however many rows it holds."""
    library = load() if library is None else library
    if not library:
        return []
    found, pages = [], {}
    for row in sorted(candidates(rows), key=lambda r: r.page):
        if row.page not in pages:
            pages = {row.page: render_page(row.page)}       # one page at a time
        page = pages[row.page]
        if page is None:
            continue
        m = match(crop(page, json.loads(row.bbox_page_1000)), library)
        if m is not None:
            found.append((row, m))
    return found
