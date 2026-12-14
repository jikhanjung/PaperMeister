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
from django.utils.translation import gettext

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


def fig_cite(fig: Figure) -> str:
    """Pocock 1964, Pl. 75 — or the page when the figure has no name."""
    return short_cite(fig.document.authors, fig.document.year) + ', ' + (fig.name or f'p. {fig.page + 1}')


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


CJK = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7a3]')


def _surname(name: str) -> str:
    name = name.strip()
    if CJK.search(name):                    # 張, 文堂 → 張文堂; 김, 덕성 → 김덕성
        return name.replace(',', '').replace(' ', '')
    last = name.split(',')[0].strip() if ',' in name else (name.split() or [''])[-1]
    return last.title() if last.isupper() and len(last) > 1 else last     # POCOCK → Pocock


def short_cite(authors: str, year: str) -> str:
    """An author-year citation: Pocock 1964, Dai & Zhang 2012, Myrow et al. 2002."""
    names = [_surname(n) for n in (authors or '').split(';') if n.strip()]
    names = [n for n in names if n]
    y = re.search(r'\d{4}', year or '')
    when = y.group() if y else 'n.d.'
    if not names:
        return when
    who = names[0] if len(names) == 1 else f'{names[0]} & {names[1]}' if len(names) == 2 else f'{names[0]} et al.'
    return f'{who} {when}'


def _cited(answer: str) -> tuple[dict[int, Document], dict[int, Figure]]:
    doc_ids = {int(p.group(1)) for m in DOC_CITE.finditer(answer) for p in DOC_PART.finditer(m.group(1))}
    fig_ids = {int(n) for m in FIG_CITE.finditer(answer) for n in NUMBER.findall(m.group(1))}
    docs = {d.pk: d for d in Document.objects.filter(pk__in=doc_ids).only('sha256', 'authors', 'year', 'title')}
    figs = {f.pk: f for f in Figure.objects.filter(pk__in=fig_ids).select_related('document')}
    return docs, figs


def figure_url(fig: Figure) -> str:
    return reverse('web-figure', args=[fig.document.sha256, fig.page, *json.loads(fig.bbox_page_1000)])


def _chips(markup: str, docs: dict[int, str], figs: dict[int, Figure],
           models: dict[int, int] | None = None) -> str:
    models = models or {}
    base = reverse('web-document', args=['SHA'])

    def one_doc(p: re.Match) -> str:
        raw = html.unescape(p.group(0)).strip(' ;,')
        doc = docs.get(int(p.group(1)))
        if doc is None:
            return html.escape(f'[{raw}]')
        page = PAGE.search(p.group(2) or '')
        # The Text tab shows the window of pages holding `at`; the anchor scrolls to the page itself.
        href = base.replace('SHA', doc.sha256) + '?embed=1' + (
            f'&tab=text&at={page.group(1)}#pm-page-{max(0, int(page.group(1)) - 1)}' if page else '')
        # Read as a citation (Pocock 1964, p. 5); the model's own words ("doc 4126 p.5") stay in the tooltip.
        where = (p.group(2) or '').strip(' ,;')
        label = short_cite(doc.authors, doc.year) + (f', {where}' if where else '')
        tip = f'{raw} · {doc.title or ""}'[:300]
        return (f'<a class="cite" href="{html.escape(href, quote=True)}" target="detail" '
                f'title="{html.escape(tip, quote=True)}">{html.escape(label)}</a>')

    def doc_chip(m: re.Match) -> str:     # one chip per document in the bracket
        found = list(DOC_PART.finditer(m.group(1)))
        if not any(int(p.group(1)) in docs for p in found):
            return m.group(0)
        if len(found) == 1 and (doc := docs.get(int(found[0].group(1)))) and not (found[0].group(2) or '').strip(' ,;'):
            # A reference-list entry ending in [doc N]: the reference is already written out, so just an arrow.
            before = html.unescape(m.string[max(0, m.start() - 400):m.start()])
            year = re.search(r'\d{4}', doc.year or '')
            first = next((n for n in (doc.authors or '').split(';') if n.strip()), '')
            surname = _surname(first) if first else ''
            if year and year.group() in before and surname and surname.lower() in before.lower():
                return (f'<a class="cite go" href="{html.escape(base.replace("SHA", doc.sha256) + "?embed=1", quote=True)}" '
                        f'target="detail" title="{html.escape(f"doc {doc.pk} · {doc.title or ''}"[:300], quote=True)}">↗</a>')
        return ' '.join(one_doc(p) for p in found)

    def fig_chip(m: re.Match) -> str:
        ids = [int(n) for n in NUMBER.findall(m.group(1))]
        if not any(i in figs for i in ids):
            return m.group(0)
        return ' '.join(
            f'<a class="cite fig" href="{html.escape(figure_view(figs[i]), quote=True)}" target="detail" '
            f'title="fig {i}" data-fig="{i}">{html.escape(fig_cite(figs[i]))}</a>'
            + (_model_chip(figs[i], models[i]) if models.get(i) else '') if i in figs else f'[fig {i}]'
            for i in ids)

    return _in_text(markup, lambda part: FIG_CITE.sub(fig_chip, DOC_CITE.sub(doc_chip, part)))


def _in_text(markup: str, change) -> str:
    """Apply `change` to the text between tags — not inside a link, and not inside code."""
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
            parts[i] = change(part)
    return ''.join(parts)


def _first_pages(answer: str) -> dict[int, int]:
    """The first page the answer cites for each document."""
    pages: dict[int, int] = {}
    for m in DOC_CITE.finditer(answer):
        for p in DOC_PART.finditer(m.group(1)):
            page = PAGE.search(p.group(2) or '')
            if page:
                pages.setdefault(int(p.group(1)), int(page.group(1)))
    return pages


def _mentions(markup: str, docs: dict[int, Document], pages: dict[int, int]) -> str:
    """Author-year mentions in the prose — "Öpik (1975)", "Dai & Zhang, 2012", "Myrow et al. 2002" —
    become links to a document the answer cites by that first author and year."""
    base = reverse('web-document', args=['SHA'])
    targets = []
    for doc in docs.values():
        names = [n for n in (doc.authors or '').split(';') if n.strip()]
        y = re.search(r'\d{4}', doc.year or '')
        surname = _surname(names[0]) if names else ''
        if not y or len(surname) < 2:
            continue
        page = pages.get(doc.pk)
        href = base.replace('SHA', doc.sha256) + '?embed=1' + (
            f'&tab=text&at={page}#pm-page-{page - 1}' if page else '')
        # The surname, up to a few words (co-authors, "et al."), then the year, bare or in brackets.
        pattern = re.compile(r'(?<![\w])(' + re.escape(surname) + r'(?:[^()\[\]<>\d.;]|\bet al\.){0,40}?[(,\s]*'
                             + y.group() + r'[a-z]?\)?)', re.IGNORECASE)
        targets.append((pattern, href, short_cite(doc.authors, doc.year) + (f', p.{page}' if page else '')))
    if not targets:
        return markup

    def change(part: str) -> str:
        for pattern, href, tip in targets:
            part = pattern.sub(lambda m, h=href, t=tip: f'<a class="ref" href="{html.escape(h, quote=True)}" '
                               f'target="detail" title="{html.escape(t, quote=True)}">{m.group(1)}</a>', part)
        return part
    return _in_text(markup, change)


def _model_counts(fig_ids) -> dict[int, int]:
    """How many of each figure's panels have a 3-D model (and so a segmentation)."""
    from django.db.models import Count

    from library.models import ReconModel
    if not fig_ids:
        return {}
    return dict(ReconModel.objects.filter(figure_id__in=list(fig_ids), accepted=True).exclude(key='')
                .values_list('figure_id').annotate(n=Count('id')).order_by())


def _model_chip(fig: Figure, n: int) -> str:
    title = html.escape(gettext('Panels with a 3-D model and segmentation: %(n)d') % {'n': n}, quote=True)
    href = html.escape(figure_view(fig) + '&seg=parts', quote=True)
    return f'<a class="r3d" href="{href}" target="detail" title="{title}">3D</a>'


def _strip(figs: dict[int, Figure], order: list[int], models: dict[int, int]) -> str:
    shown = [figs[i] for i in order if i in figs][:MAX_FIGURE_STRIP]
    if not shown:
        return ''
    cells = []
    for fig in shown:
        img = html.escape(figure_url(fig), quote=True)
        view = html.escape(figure_view(fig), quote=True)
        who = html.escape(f'{fig_cite(fig)} · {(fig.document.title or "")[:80]} p.{fig.page + 1} · fig {fig.pk}')
        cells.append(f'<a class="thumb" href="{view}" target="detail" title="{who}" data-fig="{fig.pk}">'
                     f'<img loading="lazy" src="{img}" alt="{who}"><span>{html.escape(fig_cite(fig))}</span>'
                     + ('<b class="r3d">3D</b>' if models.get(fig.pk) else '') + '</a>')
    return '<div class="figstrip">' + ''.join(cells) + '</div>'


def answer_html(answer: str) -> str:
    markup = nh3.clean(markdown.markdown(answer or '', extensions=['tables', 'sane_lists']),
                       tags=TAGS, attributes=ATTRIBUTES, url_schemes={'http', 'https'},
                       link_rel=None)
    markup = _rewrite_links(markup)
    docs, figs = _cited(answer or '')
    order = list(dict.fromkeys(int(n) for m in FIG_CITE.finditer(answer or '') for n in NUMBER.findall(m.group(1))))
    models = _model_counts(figs)
    markup = _chips(markup, docs, figs, models)
    return _mentions(markup, docs, _first_pages(answer or '')) + _strip(figs, order, models)
