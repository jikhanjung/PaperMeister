"""A turn's answer as HTML for the chat page.

The model writes Markdown; it becomes HTML through python-markdown and an nh3
allow-list (no scripts, no styles, no event handlers — the answer quotes text from
papers and tool results, which nobody vetted). Then, on the cleaned HTML:

- links to this site lose their scheme and host — the CLI reached the tools at
  the compose address (http://web:8000/…), which a browser can't open;
- links to a document open in the right-hand pane (`target=detail`, `embed=1`);
- `[doc N p.M]` becomes a chip that opens that page of the text, `[fig N]` one that
  opens the figure — the document's Figures tab with that figure alone, so its panel
  boxes, caption and entries come with it; a link to a figure's bare crop opens the
  same; the figures cited are also listed as a strip of thumbnails.
"""
from __future__ import annotations

import html
import json
import re

import markdown
import nh3
from django.conf import settings
from django.urls import reverse

from library.models import Document, Figure

TAGS = {'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em', 'b', 'i', 'code', 'pre',
        'blockquote', 'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'a', 'sup', 'sub', 'del'}
ATTRIBUTES = {'a': {'href', 'title'}, 'th': {'align'}, 'td': {'align'}}

# A bracket may hold several sources: [doc 1777 p.9; doc 1600 p.3], [fig 12, fig 15], [fig 12, 15].
DOC_CITE = re.compile(r'\[(doc\s+\d+[^\[\]<]{0,300}?)\]')
DOC_PART = re.compile(r'doc\s+(\d+)(.*?)(?=[;,]?\s*\bdoc\s+\d|$)', re.S)
FIG_CITE = re.compile(r'\[(figs?\.?\s+\d+(?:\s*[,;]\s*(?:figs?\.?\s+)?\d+)*)\]', re.IGNORECASE)
NUMBER = re.compile(r'\d+')
PAGE = re.compile(r'p\.?\s*(\d+)')
HREF = re.compile(r'href="([^"]*)"')
CROP = re.compile(r'/d/([0-9a-f]{64})/fig/(\d+)/(\d+)/(\d+)/(\d+)/(\d+)$')
MAX_FIGURE_STRIP = 60


def _prefix() -> str:
    return settings.FORCE_SCRIPT_NAME or ''


def _local(href: str) -> str:
    """An absolute link to one of our own pages, as a path; anything else unchanged."""
    m = re.match(r'https?://[^/]+(/.*)$', href)
    if not m:
        return href
    path = m.group(1)
    p = _prefix()
    if p and not path.startswith(p + '/'):
        return href
    rest = path[len(p):]
    return path if rest.startswith('/d/') else href


def figure_view(fig: Figure) -> str:
    """The figure alone in its document's Figures tab: picture, panel boxes, caption, entries."""
    return reverse('web-document', args=[fig.document.sha256]) + f'?embed=1&tab=figs&fig={fig.pk}'


def _crop_figures(markup: str) -> dict[tuple, Figure]:
    """The figures behind the crop links in the answer, by (sha256, page, box)."""
    wanted = set()
    for m in HREF.finditer(markup):
        c = CROP.search(_local(html.unescape(m.group(1))))
        if c:
            wanted.add((c.group(1), int(c.group(2)), tuple(int(v) for v in c.groups()[2:])))
    if not wanted:
        return {}
    found = {}
    for fig in Figure.objects.filter(document__sha256__in={w[0] for w in wanted}).select_related('document'):
        key = (fig.document.sha256, fig.page, tuple(json.loads(fig.bbox_page_1000 or '[]')))
        if key in wanted:
            found[key] = fig
    return found


def _rewrite_links(markup: str) -> str:
    crops = _crop_figures(markup)

    def one(m: re.Match) -> str:
        href = _local(html.unescape(m.group(1)))
        path = href[len(_prefix()):] if href.startswith(_prefix() + '/') else ''
        c = CROP.search(path)
        fig = crops.get((c.group(1), int(c.group(2)), tuple(int(v) for v in c.groups()[2:]))) if c else None
        if fig is not None:
            return f'href="{html.escape(figure_view(fig), quote=True)}" target="detail"'
        attrs = f'href="{html.escape(href, quote=True)}"'
        if re.match(r'^/d/[0-9a-f]{64}$', path):
            attrs = f'href="{html.escape(href + "?embed=1", quote=True)}" target="detail"'
        elif path.startswith('/d/'):
            attrs += ' target="detail"'
        else:
            attrs += ' target="_blank" rel="noopener"'
        return attrs
    return HREF.sub(one, markup)


def _cited(answer: str) -> tuple[dict[int, str], dict[int, Figure]]:
    doc_ids = {int(p.group(1)) for m in DOC_CITE.finditer(answer) for p in DOC_PART.finditer(m.group(1))}
    fig_ids = {int(n) for m in FIG_CITE.finditer(answer) for n in NUMBER.findall(m.group(1))}
    docs = dict(Document.objects.filter(pk__in=doc_ids).values_list('pk', 'sha256'))
    figs = {f.pk: f for f in Figure.objects.filter(pk__in=fig_ids).select_related('document')}
    return docs, figs


def figure_url(fig: Figure) -> str:
    return reverse('web-figure', args=[fig.document.sha256, fig.page, *json.loads(fig.bbox_page_1000)])


def _chips(markup: str, docs: dict[int, str], figs: dict[int, Figure]) -> str:
    base = reverse('web-document', args=['SHA'])

    def one_doc(p: re.Match) -> str:
        label = html.unescape(p.group(0)).strip(' ;,')
        sha = docs.get(int(p.group(1)))
        if not sha:
            return html.escape(f'[{label}]')
        page = PAGE.search(p.group(2) or '')
        # The Text tab shows the window of pages holding `at`; the anchor scrolls to the page itself.
        href = base.replace('SHA', sha) + '?embed=1' + (
            f'&tab=text&at={page.group(1)}#pm-page-{max(0, int(page.group(1)) - 1)}' if page else '')
        return f'<a class="cite" href="{html.escape(href, quote=True)}" target="detail">{html.escape(label)}</a>'

    def doc_chip(m: re.Match) -> str:     # one chip per document in the bracket
        if not any(int(p.group(1)) in docs for p in DOC_PART.finditer(m.group(1))):
            return m.group(0)
        return ' '.join(one_doc(p) for p in DOC_PART.finditer(m.group(1)))

    def fig_chip(m: re.Match) -> str:
        ids = [int(n) for n in NUMBER.findall(m.group(1))]
        if not any(i in figs for i in ids):
            return m.group(0)
        return ' '.join(
            f'<a class="cite fig" href="{html.escape(figure_view(figs[i]), quote=True)}" target="detail" '
            f'data-fig="{i}">fig {i}</a>' if i in figs else f'[fig {i}]' for i in ids)

    # Only in text, never inside a tag: split on tags and touch the text between them.
    # Not inside a link, and not inside code.
    parts = re.split(r'(<[^>]+>)', markup)
    depth = 0
    for i, part in enumerate(parts):
        if part.startswith('<'):
            if re.match(r'<(a|code|pre)\b', part):
                depth += 1
            elif re.match(r'</(a|code|pre)>', part):
                depth = max(0, depth - 1)
            continue
        if not depth:
            parts[i] = FIG_CITE.sub(fig_chip, DOC_CITE.sub(doc_chip, part))
    return ''.join(parts)


def _strip(figs: dict[int, Figure], order: list[int]) -> str:
    shown = [figs[i] for i in order if i in figs][:MAX_FIGURE_STRIP]
    if not shown:
        return ''
    cells = []
    for fig in shown:
        img = html.escape(figure_url(fig), quote=True)
        view = html.escape(figure_view(fig), quote=True)
        who = html.escape(f'fig {fig.pk} · {(fig.document.title or "")[:60]} p.{fig.page + 1}')
        cells.append(f'<a class="thumb" href="{view}" target="detail" title="{who}" data-fig="{fig.pk}">'
                     f'<img loading="lazy" src="{img}" alt="{who}"><span>fig {fig.pk}</span></a>')
    return '<div class="figstrip">' + ''.join(cells) + '</div>'


def answer_html(answer: str) -> str:
    markup = nh3.clean(markdown.markdown(answer or '', extensions=['tables', 'sane_lists']),
                       tags=TAGS, attributes=ATTRIBUTES, url_schemes={'http', 'https'},
                       link_rel=None)
    markup = _rewrite_links(markup)
    docs, figs = _cited(answer or '')
    order = list(dict.fromkeys(int(n) for m in FIG_CITE.finditer(answer or '') for n in NUMBER.findall(m.group(1))))
    return _chips(markup, docs, figs) + _strip(figs, order)
