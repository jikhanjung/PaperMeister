"""OCR results for the browser: the Text tab's HTML, figure crops, search snippets.

- Chandra2's structured output (layout HTML) goes through papermeister.ocr_layout,
  as on the desktop; older results are markdown and go through Python-Markdown.
- Either way the HTML is **model output** — text from a PDF can be anything — so it
  is cleaned with an allow-list (nh3) before it reaches a page: no scripts, no
  styles, no event handlers, and images only from our own figure-crop URLs.
- Figures are cut from the PDF at the OCR's bbox and cached under
  `<data>/crops/<sha256>/` (safe to delete; made again on demand).
"""
import html
import os
import re
import tempfile
from pathlib import Path

import markdown
import nh3

from papermeister import ocr_layout, pdfdoc

from . import blobs

#: Width the Text column lays figures out for, in CSS pixels.
TEXT_WIDTH = 760
#: Pages shown at once: a 3,000-page encyclopedia is 15 MB of HTML in one piece.
PAGES_PER_VIEW = 100
CROP_DPI = 150

TAGS = {'a', 'b', 'blockquote', 'br', 'caption', 'code', 'div', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
        'hr', 'i', 'img', 'li', 'ol', 'p', 'pre', 'span', 'strong', 'sub', 'sup', 'table', 'tbody', 'td',
        'tfoot', 'th', 'thead', 'tr', 'u', 'ul'}
ATTRIBUTES = {'*': {'class'}, 'a': {'name'}, 'img': {'src', 'alt', 'width', 'height'},
              'td': {'colspan', 'rowspan'}, 'th': {'colspan', 'rowspan'}}
_FIG_URI = re.compile(r'pmfig:(\d+)/(\d+)/(\d+)/(\d+)/(\d+)')


def page_texts(raw: dict) -> list[str]:
    """The OCR text of each page, by 0-based index (gaps are empty)."""
    pages = raw.get('pages') or []
    out = [''] * (max((p.get('page', 0) for p in pages), default=-1) + 1)
    for p in pages:
        out[p.get('page', 0)] = p.get('markdown') or p.get('text') or ''
    return out


def sanitize(markup: str, figure_prefix: str) -> str:
    def keep(element, attribute, value):
        if element == 'img' and attribute == 'src':
            return value if value.startswith(figure_prefix) else None
        if attribute == 'class':
            return ' '.join(c for c in value.split() if c.startswith('pm-')) or None
        return value
    return nh3.clean(markup, tags=TAGS, attributes=ATTRIBUTES, attribute_filter=keep,
                     url_schemes=set(), link_rel=None)


def view_start(total_pages: int, at_page: int) -> int:
    """0-based first page of the PAGES_PER_VIEW window holding 1-based `at_page`."""
    at = min(max(at_page, 1), max(total_pages, 1))
    return (at - 1) // PAGES_PER_VIEW * PAGES_PER_VIEW


def document_html(doc, raw: dict, figure_prefix: str, start: int = 0) -> tuple[str, bool]:
    """(clean HTML of pages start … start+PAGES_PER_VIEW, whether it is the structured
    kind). `figure_prefix` + 'page/x0/y0/x1/y1' is the crop URL of a figure.
    Page numbers and anchors stay those of the whole document."""
    all_pages = page_texts(raw)
    structured = any(ocr_layout.is_structured(t) for t in all_pages if t)
    # Pages outside the window are blanked, not dropped, so indices (anchors, crops) hold.
    pages = [t if start <= i < start + PAGES_PER_VIEW else '' for i, t in enumerate(all_pages)]
    if structured:
        pdf = blobs.blob_path(doc.sha256)
        sizes: dict[int, tuple[float, float]] = {}
        wanted = ocr_layout.picture_pages(pages)
        if wanted and pdf.exists():
            try:
                sizes = dict(zip(wanted, pdfdoc.page_sizes(str(pdf), wanted), strict=True))
            except Exception:  # noqa: BLE001 — a PDF PDFium can't read: text without figures
                sizes = {}

        def sizer(page, bbox):
            if page not in sizes:
                return None
            return ocr_layout.display_size(bbox, *sizes[page], available=TEXT_WIDTH)

        body = ocr_layout.document_html(pages, sizer)
        body = _FIG_URI.sub(lambda m: figure_prefix + '/'.join(m.groups()), body)
    else:
        parts = []
        for index, text in enumerate(pages):
            if text.strip():
                parts.append(f'<a name="{ocr_layout.page_anchor(index)}"></a>'
                             f'<div class="pm-page-mark">page {index + 1}</div>\n'
                             + markdown.markdown(text, extensions=['tables']))
        body = '\n'.join(parts)
    # Figures load as they scroll into view, not all at once.
    return sanitize(body, figure_prefix).replace('<img ', '<img loading="lazy" '), structured


def crop_path(sha256: str, page: int, bbox: tuple[int, int, int, int]) -> Path:
    return blobs.data_dir() / 'crops' / sha256[:2] / sha256 / f'{page}-{"-".join(map(str, bbox))}.png'


def figure_crop(sha256: str, page: int, bbox: tuple[int, int, int, int]) -> Path:
    """The figure cut from the PDF, made once and cached."""
    target = crop_path(sha256, page, bbox)
    if target.exists():
        return target
    if not all(0 <= v <= ocr_layout.BBOX_SCALE for v in bbox) or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise ValueError('bad bbox')
    image = pdfdoc.render_page(str(blobs.blob_path(sha256)), page, dpi=CROP_DPI)
    image = image.crop(ocr_layout.crop_box(bbox, *image.size))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix='.part')
    try:
        with os.fdopen(fd, 'wb') as f:
            image.save(f, format='PNG', optimize=True)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target


_TAG = re.compile(r'<[^<>]*>')


def snippet_html(snippet: str) -> str:
    """A search snippet as safe HTML: layout tags (and the halves of tags the
    snippet cut through) dropped, the match marked."""
    s = _TAG.sub(' ', snippet or '')
    head, gt, rest = s.partition('>')
    if gt and '<' not in head:            # cut through a tag at the start
        s = rest
    lt = s.rfind('<')
    if lt != -1 and '>' not in s[lt:]:     # … and at the end
        s = s[:lt]
    s = html.escape(html.unescape(' '.join(s.split())))
    parts = s.split('**')
    return ''.join(f'<mark>{p}</mark>' if i % 2 else p for i, p in enumerate(parts))
