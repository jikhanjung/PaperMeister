"""i2m (Image2Model) 3-D models of figure panels, cached on the server (devlog 20261214_P01).

i2m, on ocrserver, made a 3-D model from every trilobite cranidium photographed in
dorsal view in the library's figures; it keeps them. The server keeps a copy of
each, found by its own key — the PDF (sha256), the page, the figure's box and the
panel's label and box — because ids are not shared: i2m's figure ids are the
desktop's, the server's are its own.

A model as i2m sends it (`recon/<key>.json`, `POST recon/make`) is one JSON of
~3 MB: the mesh and its two vertex colourings as base64 arrays, and the two
segmentation pictures as PNG data URIs. The cache keeps the same content in ~0.45 MB
(decision 12-14): the arrays as raw bytes, gzipped (`mesh.bin.gz`), the pictures as
WebP. `model_json` puts the i2m shape back together for the viewer.

This module holds what the import (`manage.py import_recon`) and the stage
(`pipeline.recon_stage`) share: the cache, the matching of i2m's keys to the
server's figures and panels, and which panels are worth asking i2m about.
"""
import base64
import gzip
import io
import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .models import Document, Figure, FigureEntry, FigurePanel, ReconModel

MESH_NAME, MASK_NAME, PARTS_NAME = 'mesh.bin.gz', 'mask.webp', 'parts.webp'
MESH_MAGIC = b'PMRECON1\n'
#: The arrays of a model, in file order, with the numpy dtype they hold (i2m: float32 x,y,z;
#: uint32 triangle corners; float32 r,g,b per vertex for parts and photo colours).
ARRAYS = (('V', '<f4'), ('F', '<u4'), ('Cp', '<f4'), ('Cr', '<f4'))
WEBP_QUALITY = 85
#: A figure (or a panel) found by its box only when the boxes overlap this much.
FIGURE_IOU = 0.8
PANEL_IOU = 0.5


# ── the cache ───────────────────────────────────────────────────────────────

def recon_dir() -> Path:
    return Path(settings.PMSERVER_RECON_DIR)


def model_dir(key: str, sha256: str) -> Path:
    return recon_dir() / sha256[:2] / key


def safe_key(key: str) -> bool:
    return bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', key or '')) and '..' not in key


def pack_mesh(data: dict) -> bytes:
    """The model's arrays (base64 in i2m's JSON) as one gzipped file: a header line
    naming each array, its dtype and byte length, then the bytes themselves."""
    parts, header = [], []
    for name, dtype in ARRAYS:
        raw = base64.b64decode(data[name])
        header.append({'name': name, 'dtype': dtype, 'bytes': len(raw)})
        parts.append(raw)
    body = MESH_MAGIC + json.dumps({'arrays': header}).encode() + b'\n' + b''.join(parts)
    return gzip.compress(body, compresslevel=6)


def unpack_mesh(blob: bytes) -> dict[str, bytes]:
    body = gzip.decompress(blob)
    if not body.startswith(MESH_MAGIC):
        raise ValueError('not a cached mesh')
    head_end = body.index(b'\n', len(MESH_MAGIC))
    header = json.loads(body[len(MESH_MAGIC):head_end])
    out, at = {}, head_end + 1
    for a in header['arrays']:
        out[a['name']] = body[at:at + a['bytes']]
        at += a['bytes']
    if at != len(body):
        raise ValueError('cached mesh has trailing bytes')
    return out


def webp_from_data_uri(uri: str) -> bytes:
    from PIL import Image
    _, _, b64 = uri.partition(',')
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        im.load()
        if im.mode not in ('RGB', 'RGBA'):
            im = im.convert('RGBA' if 'A' in im.getbands() else 'RGB')
        out = io.BytesIO()
        im.save(out, format='WEBP', quality=WEBP_QUALITY, method=4)
    return out.getvalue()


def write_files(key: str, sha256: str, data: dict) -> Path:
    """The cache files for one model, written whole or not at all."""
    target = model_dir(key, sha256)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=target.parent, prefix=f'.{key}.'))
    try:
        (tmp / MESH_NAME).write_bytes(pack_mesh(data))
        (tmp / MASK_NAME).write_bytes(webp_from_data_uri(data['mask_png']))
        (tmp / PARTS_NAME).write_bytes(webp_from_data_uri(data['parts_png']))
        if target.exists():
            shutil.rmtree(target)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return target


def has_files(model: ReconModel) -> bool:
    d = model_dir(model.key, model.document.sha256)
    return all((d / n).exists() for n in (MESH_NAME, MASK_NAME, PARTS_NAME))


def model_json(model: ReconModel) -> dict:
    """The model in i2m's own shape (`recon/<key>.json`), from the cache."""
    d = model_dir(model.key, model.document.sha256)
    arrays = unpack_mesh((d / MESH_NAME).read_bytes())

    def uri(name):
        return 'data:image/webp;base64,' + base64.b64encode((d / name).read_bytes()).decode('ascii')
    out = {name: base64.b64encode(arrays[name]).decode('ascii') for name, _ in ARRAYS}
    out.update({'mask_png': uri(MASK_NAME), 'parts_png': uri(PARTS_NAME),
                'legend': json.loads(model.legend_json or '[]'), 'stats': json.loads(model.stats_json or '{}'),
                'gate': json.loads(model.gate_json or '{}'),
                'source': {'key': model.key, 'file_hash': model.document.sha256, 'page': model.page,
                           'bbox': json.loads(model.figure_bbox), 'label': model.label,
                           'figure_name': model.figure.name if model.figure_id else '',
                           'specimen': model.specimen, 'desc': model.description,
                           'relief_E': model.relief_e, 'version': model.version}})
    return out


def ply(model: ReconModel, colours: str = 'parts') -> bytes:
    """The mesh as a binary PLY (x, y, z in units of the half-width E, as i2m's viewer
    exports it), coloured by the parts (`parts`) or by the photograph (`photo`)."""
    import struct
    d = model_dir(model.key, model.document.sha256)
    arrays = unpack_mesh((d / MESH_NAME).read_bytes())
    v, f = arrays['V'], arrays['F']
    c = arrays['Cr' if colours == 'photo' else 'Cp']
    n, m = len(v) // 12, len(f) // 12
    xyz = struct.unpack(f'<{n * 3}f', v)
    rgb = [max(0, min(255, round(x * 255))) for x in struct.unpack(f'<{n * 3}f', c)]
    tri = struct.unpack(f'<{m * 3}I', f)
    head = (f'ply\nformat binary_little_endian 1.0\ncomment Image2Model reconstruction {model.key}, '
            f'units = half-width E, colours = {colours}\nelement vertex {n}\nproperty float x\nproperty float y\n'
            f'property float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\n'
            f'element face {m}\nproperty list uchar int vertex_indices\nend_header\n').encode('ascii')
    out = bytearray(head)
    vert = struct.Struct('<3f3B')
    for i in range(n):
        out += vert.pack(*xyz[3 * i:3 * i + 3], *rgb[3 * i:3 * i + 3])
    face = struct.Struct('<B3i')
    for j in range(m):
        out += face.pack(3, *tri[3 * j:3 * j + 3])
    return bytes(out)


def place_seg(model: ReconModel, panel=None) -> bool:
    """Find and keep where the model's segmentation pictures sit (`locate_seg`)."""
    try:
        found = locate_seg(model, panel)
    except Exception:  # noqa: BLE001 — a page PDFium refuses, a missing picture: note it
        found = None
    if found is None or found[1] > SEG_FIT_MAX:
        model.seg_box, model.seg_fit = '', -1.0
    else:
        model.seg_box, model.seg_fit = json.dumps(found[0]), found[1]
    ReconModel.objects.filter(pk=model.pk).update(seg_box=model.seg_box, seg_fit=model.seg_fit)
    return bool(model.seg_box)


def seg_unplaced():
    return ReconModel.objects.filter(accepted=True, seg_fit__isnull=True).exclude(key='')


def picture_path(model: ReconModel, which: str) -> Path:
    """One of the two segmentation pictures (WebP): `mask` (the outline over the
    photograph) or `parts` (the parts, coloured as the legend)."""
    return model_dir(model.key, model.document.sha256) / (PARTS_NAME if which == 'parts' else MASK_NAME)


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return t if timezone.is_aware(t) else timezone.make_aware(t, timezone.utc)


def save_model(doc: Document, figure: Figure | None, page: int, figure_bbox, label: str, panel_bbox,
               data: dict, *, key: str, origin: str, written: bool = False,
               specimen: str | None = None, description: str | None = None) -> ReconModel:
    """Cache one model i2m sent (`recon/<key>.json` or a `recon/make` reply that passed
    the gate) and keep its row. Files first: a row always has its files (`written`:
    the caller wrote them already, off this thread)."""
    if not safe_key(key):
        raise ValueError(f'unusable key {key!r}')
    if not written:
        write_files(key, doc.sha256, data)
    stats, source = data.get('stats') or {}, data.get('source') or {}
    fields = {
        'document': doc, 'figure': figure, 'page': page, 'figure_bbox': json.dumps(list(figure_bbox)),
        'label': label or '', 'panel_bbox': json.dumps(list(panel_bbox)) if panel_bbox else '',
        'origin': origin, 'accepted': True, 'gate_json': json.dumps(data.get('gate') or {}),
        'specimen': specimen if specimen is not None else source.get('specimen') or '',
        'description': description if description is not None else source.get('desc') or '',
        'relief_e': stats.get('relief_E', source.get('relief_E')), 'symmetry': stats.get('symmetry'),
        'legend_json': json.dumps(data.get('legend') or []), 'stats_json': json.dumps(stats),
        'version': source.get('version') or '', 'made_at': _parse_time(source.get('updated')) or timezone.now(),
    }
    row, _ = ReconModel.objects.update_or_create(key=key, defaults=fields)
    return row


def save_refusal(doc: Document, figure: Figure, panel: FigurePanel, gate: dict, version: str = '') -> ReconModel:
    """A panel i2m turned down (or could not take): kept so it is not sent again."""
    row, _ = ReconModel.objects.update_or_create(
        document=doc, figure=figure, label=panel.label, panel_bbox=panel.bbox_figure_1000, key='',
        defaults={'page': figure.page, 'figure_bbox': figure.bbox_page_1000, 'origin': ReconModel.GENERATED,
                  'accepted': False, 'gate_json': json.dumps(gate), 'version': version})
    return row


# ── matching i2m's keys to the server's figures ─────────────────────────────

def iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    w, h = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


def match_figure(figures: list[Figure], page: int, bbox) -> tuple[Figure | None, str]:
    """The server figure at (page, bbox): the same box, else the most overlapping one
    on that page (IoU ≥ FIGURE_IOU). Shown figures win over folded ones."""
    on_page = [f for f in figures if f.page == page]
    bbox = [int(round(v)) for v in bbox]
    same = [f for f in on_page if json.loads(f.bbox_page_1000) == bbox]
    if same:
        same.sort(key=lambda f: (f.dismissed, f.pk))
        return same[0], 'exact'
    scored = sorted(((iou(json.loads(f.bbox_page_1000), bbox), not f.dismissed, -f.pk, f) for f in on_page),
                    key=lambda t: t[:3], reverse=True)
    if scored and scored[0][0] >= FIGURE_IOU:
        return scored[0][3], 'iou'
    return None, 'none'


def match_panel(panels: list[FigurePanel], label: str, bbox) -> FigurePanel | None:
    """The figure's panel for i2m's (label, box): the one with that label; if several
    share it, or none has it, the one whose box overlaps most."""
    named = [p for p in panels if p.label == label]
    if len(named) == 1:
        return named[0]
    pool = named or panels
    if not bbox or not pool:
        return named[0] if named else None
    best = max(pool, key=lambda p: iou(json.loads(p.bbox_figure_1000), bbox))
    return best if iou(json.loads(best.bbox_figure_1000), bbox) >= (0 if named else PANEL_IOU) else None


def models_by_panel(figures: list[Figure]) -> dict[tuple[int, str, str], ReconModel]:
    """The accepted models of these figures, by (figure id, panel label, panel box)."""
    out = {}
    for m in ReconModel.objects.filter(figure__in=figures, accepted=True).exclude(key=''):
        out[(m.figure_id, m.label, m.panel_bbox)] = m
    return out


def model_for_panel(models: dict, fig: Figure, label: str, panel_bbox: str) -> ReconModel | None:
    found = models.get((fig.pk, label, panel_bbox))
    if found is not None:
        return found
    same_label = [m for (f, lab, _), m in models.items() if f == fig.pk and lab == label]
    return same_label[0] if len(same_label) == 1 else None


# ── which panels to ask i2m about ───────────────────────────────────────────
#
# i2m's own rule for its batch (i2m 037 mseg_candidates.py, 039 recon_batch.py),
# as i2m described it: the entry speaks of a cranidium seen dorsally — "cranidi"
# and "dorsal" both in it, and the last sclerite named before "dorsal" a crani-
# word — and the panel is the dorsal one of the views the entry lists. i2m's gate
# only looks at the mask's shape (a lateral view passes it), so this choice is ours.

_SCLERITE = re.compile(r'\b(crani\w*|cephal\w*|pygidi\w*|librigen\w*|hypostom\w*|thora\w*|shields?|'
                       r'exoskeleton\w*|protaspi\w*|carapace\w*|valves?)\b')
_BASE_VIEW = r'(?:dorsal|lateral|anterior|posterior|ventral|frontal|side|profile|front|end)'
#: One view as captions write it: 'dorsal', 'right lateral', 'oblique frontal', 'oblique'.
_VIEW = rf'(?:(?:right|left)\s+)?(?:oblique\s+)?{_BASE_VIEW}|oblique'
_SEP = r'\s*(?:,\s*(?:and\s+)?|\band\s+|&\s*|/\s*)'
_VIEWS = re.compile(rf'\b((?:{_VIEW})(?:{_SEP}(?:{_VIEW}))*)\s+views?\b')


def is_dorsal_cranidium(text: str) -> bool:
    t = (text or '').lower()
    at = t.find('dorsal')
    if at < 0 or 'cranidi' not in t:
        return False
    before = _SCLERITE.findall(t[:at])
    return bool(before) and before[-1].startswith('crani')


def _items(phrase: str) -> list[str]:
    return [re.sub(r'\s+', ' ', v) for v in re.findall(_VIEW, phrase)]


def views(text: str) -> list[str]:
    """The views an entry lists for its panels, in order: 'dorsal, right lateral and
    anterior views' → [dorsal, right lateral, anterior]. Several lists ('anterior and
    lateral views, × 5, dorsal view') run on in order. A lone 'dorsal' with no other
    view named → [dorsal]. [] when it is unclear."""
    t = (text or '').lower()
    found = [v for m in _VIEWS.finditer(t) for v in _items(m.group(1))]
    if 'dorsal' in found:
        return found
    named = set(_items(t))
    return ['dorsal'] if named == {'dorsal'} else []


def dorsal_cranidium_panels(fig: Figure) -> list[FigurePanel]:
    """The figure's panels that show a cranidium in dorsal view, by its entries."""
    entries = {e.order: e for e in fig.entries.all()}
    panels = [p for p in sorted(fig.panels.all(), key=lambda p: p.order) if not p.annotation]
    by_entry: dict[int, list[FigurePanel]] = {}
    for p in panels:
        orders = json.loads(p.entry_orders_json or '[]')
        if len(orders) == 1 and orders[0] in entries:
            by_entry.setdefault(orders[0], []).append(p)
    out = []
    for order, ps in by_entry.items():
        text = entries[order].description
        if not is_dorsal_cranidium(text):
            continue
        vs = views(text)
        if len(vs) == 1:
            out.extend(ps if vs[0] == 'dorsal' else [])
        elif len(vs) == len(ps):
            out.extend(p for p, v in zip(ps, vs, strict=True) if v == 'dorsal')
    return sorted(out, key=lambda p: p.order)


def panel_entry(fig: Figure, panel: FigurePanel) -> FigureEntry | None:
    """The entry a panel shows (the one it is linked to), or None."""
    orders = json.loads(panel.entry_orders_json or '[]')
    if len(orders) != 1:
        return None
    return next((e for e in fig.entries.all() if e.order == orders[0]), None)


def render_panel(sha256: str, page_no: int, figure_bbox, panel_bbox, long_side: int = 1024):
    """A panel cut from the PDF (PIL image), rendered so its long side is at least
    `long_side` pixels (i2m scales to 1024; its batch cut figures at 600 dpi)."""
    from papermeister import pdfdoc

    from . import blobs
    path = str(blobs.blob_path(sha256))
    fx0, fy0, fx1, fy1 = figure_bbox
    px0, py0, px1, py1 = panel_bbox
    width_pt, height_pt = pdfdoc.page_sizes(path, [page_no])[0]
    # The panel's box on the page, 0..1 of the page.
    left = (fx0 + (fx1 - fx0) * px0 / 1000) / 1000
    right = (fx0 + (fx1 - fx0) * px1 / 1000) / 1000
    top = (fy0 + (fy1 - fy0) * py0 / 1000) / 1000
    bottom = (fy0 + (fy1 - fy0) * py1 / 1000) / 1000
    longest_pt = max((right - left) * width_pt, (bottom - top) * height_pt, 1.0)
    dpi = min(1200, max(300, int(long_side * 72 / longest_pt) + 1))
    page = pdfdoc.render_page(path, page_no, dpi=dpi)
    w, h = page.size
    return page.crop((round(left * w), round(top * h), round(right * w), round(bottom * h)))


def panel_image(fig: Figure, panel: FigurePanel, long_side: int = 1024) -> bytes:
    """The panel cut from the PDF as PNG (what `recon/make` is sent)."""
    crop = render_panel(fig.document.sha256, fig.page, json.loads(fig.bbox_page_1000),
                        json.loads(panel.bbox_figure_1000), long_side)
    out = io.BytesIO()
    crop.save(out, format='PNG')
    return out.getvalue()


#: How unlike the panel the segmentation picture may be where it is placed (mean
#: absolute grey difference, 0..255) — its outline and tint change some pixels.
SEG_FIT_MAX = 40.0


def locate_seg(model: ReconModel, panel=None) -> tuple[list[float], float] | None:
    """Where the segmentation pictures sit in the panel: i2m works on the panel scaled
    to `stats` width×height and cuts its pictures around the specimen, without saying
    where. Found by sliding the outline picture over the panel (coarse, then to the
    pixel). Returns ([x0, y0, x1, y1] 0..1000 of the panel, mean difference), or None."""
    from PIL import Image, ImageChops, ImageStat
    stats = json.loads(model.stats_json or '{}')
    big_w, big_h = int(stats.get('width_px') or 0), int(stats.get('height_px') or 0)
    seg = Image.open(picture_path(model, 'mask')).convert('L')
    w, h = seg.size
    if not big_w or not big_h or w > big_w or h > big_h:
        return None
    if model.panel_bbox == '':
        return None
    if panel is None:
        panel = render_panel(model.document.sha256, model.page, json.loads(model.figure_bbox),
                             json.loads(model.panel_bbox), max(big_w, big_h))
    big = panel.convert('L').resize((big_w, big_h), Image.Resampling.LANCZOS)

    def diff(a, b) -> float:
        return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]

    step = 4
    small = big.resize((max(1, big_w // step), max(1, big_h // step)), Image.Resampling.BOX)
    seg_small = seg.resize((max(1, w // step), max(1, h // step)), Image.Resampling.BOX)
    sw, sh = seg_small.size
    best = (float('inf'), 0, 0)
    for y in range(small.height - sh + 1):
        for x in range(small.width - sw + 1):
            d = diff(small.crop((x, y, x + sw, y + sh)), seg_small)
            if d < best[0]:
                best = (d, x, y)
    cx, cy = best[1] * step, best[2] * step
    best = (float('inf'), 0, 0)
    for y in range(max(0, cy - step), min(big_h - h, cy + step) + 1):
        for x in range(max(0, cx - step), min(big_w - w, cx + step) + 1):
            d = diff(big.crop((x, y, x + w, y + h)), seg)
            if d < best[0]:
                best = (d, x, y)
    score, x, y = best
    return [round(x * 1000 / big_w, 1), round(y * 1000 / big_h, 1),
            round((x + w) * 1000 / big_w, 1), round((y + h) * 1000 / big_h, 1)], round(score, 2)
