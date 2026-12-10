"""The library wiki on the web (devlog 20261210_P02): read pages, the index, the log,
a page's history and what each change did.

Readers are the members of a group (and staff): the wiki holds only papers shared with
groups (wiki.ingest.shareable), so someone in no group has nothing to read here.
"""
from __future__ import annotations

import re

import markdown
import nh3
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import escape
from django.views.decorators.http import require_GET

from library.models import Document

from . import store
from .models import WikiIngest

TAGS = {'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em', 'b', 'i', 'code', 'pre', 'blockquote',
        'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'a', 'sup', 'sub', 'del', 'span'}
ATTRIBUTES = {'a': {'href', 'title', 'class'}, 'span': {'class'}, 'th': {'align'}, 'td': {'align'}}
#: A citation: a paper link with a page after it.
CITED = re.compile(r'(\[\[papers/[^\]\|#\n]+(?:\|[^\]\n]+)?\]\])\s*p\.\s?(\d+)')
SEARCH_LIMIT = 80


def can_read(user) -> bool:
    return user.is_authenticated and (user.is_staff or user.groups.exists())


def _reader(request):
    if not can_read(request.user):
        raise Http404('the wiki is for group members')


def _page_url(page: str) -> str:
    return reverse('wiki-page', args=[page])


def _paper_documents(links: list[str]) -> dict[str, str]:
    """papers/<key> links with no page → the sha256 of the document the key names (its 8 hex)."""
    want = {}
    for raw in links:
        m = re.fullmatch(r'papers/[^/]*-([0-9a-f]{8})', raw)
        if m and not store.exists(raw):
            want[m.group(1)] = raw
    if not want:
        return {}
    q = Q()
    for prefix in want:
        q |= Q(sha256__startswith=prefix)
    return {want[sha[:8]]: sha for sha in Document.objects.filter(q).values_list('sha256', flat=True)}


def render_markdown(text: str) -> tuple[str, dict]:
    """A page as HTML: wiki links to pages (missing ones marked), a cited page number to that
    page of the PDF; the front matter is returned apart."""
    meta, body = store.front_matter(text)
    keys = {m.group(1).split('|')[0].split('/', 1)[1] for m in store.LINK.finditer(body)
            if m.group(1).startswith('papers/')}
    sha = dict(WikiIngest.objects.filter(page__in=[f'papers/{k}' for k in keys])
               .values_list('page', 'document__sha256'))

    def cited(m: re.Match) -> str:
        link, page = m.group(1), int(m.group(2))
        target = store.LINK.match(link).group(1).strip()
        s = sha.get(target)
        if not s:
            return f'{link} p.{page}'
        href = reverse('web-document', args=[s]) + f'?tab=text&at={page}#pm-page-{page - 1}'
        return f'{link} [p.{page}]({href} "PDF p.{page}")'

    body = CITED.sub(cited, body)

    def link(m: re.Match) -> str:
        raw, anchor, label = m.group(1).strip(), m.group(2) or '', m.group(3)
        try:
            page = store.normal(raw)
        except store.WikiError:
            return escape(m.group(0))
        text_ = (label or page.split('/', 1)[-1]).replace(']', ')').replace('[', '(')
        if store.exists(page):
            return f'[{text_}](<{_page_url(page)}{anchor}>)'
        doc = unwritten_papers.get(page)
        if doc:          # a library paper with no wiki page yet: its document
            return f'[{text_}](<{reverse("web-document", args=[doc])}> "in the library; no wiki page yet")'
        return f'[{text_}](<{_page_url(page)}{anchor}> "missing")'

    unwritten_papers = _paper_documents([m.group(1).strip() for m in store.LINK.finditer(body)])

    body = store.LINK.sub(link, body)
    html = markdown.markdown(body, extensions=['tables', 'sane_lists'])
    html = html.replace('title="missing"', 'class="missing" title="not written yet"')
    return nh3.clean(html, tags=TAGS, attributes=ATTRIBUTES, url_schemes={'http', 'https'}, link_rel=None), meta


def _sidebar() -> dict:
    return {'kinds': [(store.DIRS[k], label, len(store.pages(k))) for k, label in
                      (('topic', 'Topics'), ('taxon', 'Taxa'), ('formation', 'Formations'),
                       ('locality', 'Localities'), ('paper', 'Papers'))]}


def _show(request, page: str, title: str | None = None):
    try:
        text = store.read(page)
    except store.WikiError:
        raise Http404('no such page') from None
    html, meta = render_markdown(text)
    doc = None
    if meta.get('sha256'):
        doc = meta['sha256']
    ctx = {'section': 'wiki', 'page': page, 'html': html, 'meta': meta, 'doc_sha': doc,
           'title': title or meta.get('name') or meta.get('title') or page.split('/', 1)[-1],
           'backlinks': store.backlinks(page) if page not in (store.INDEX, store.LOG) else [],
           'edits': store.history(page, 1), **_sidebar()}
    return render(request, 'wiki/page.html', ctx)


@login_required
@require_GET
def index(request):
    _reader(request)
    store.ensure()
    return _show(request, store.INDEX, 'Wiki')


@login_required
@require_GET
def page(request, page: str):
    _reader(request)
    try:
        page = store.normal(page)
    except store.WikiError:
        raise Http404('no such page') from None
    return _show(request, page)


@login_required
@require_GET
def kind(request, directory: str):
    _reader(request)
    k = store.KIND_OF_DIR.get(directory)
    if k is None:
        raise Http404('no such kind')
    rows = [{'page': p, 'name': p.split('/', 1)[1]} for p in store.pages(k)]
    return render(request, 'wiki/list.html', {'section': 'wiki', 'title': directory.title(), 'rows': rows,
                                              'directory': directory, **_sidebar()})


@login_required
@require_GET
def search(request):
    _reader(request)
    q = ' '.join(request.GET.get('q', '').split())
    rows = []
    if q:
        words = [w.casefold() for w in q.split()]
        for p in store.pages():
            name = p.split('/', 1)[1]
            text = store.read(p)
            hay = text.casefold()
            if all(w in hay or w in name.casefold() for w in words):
                in_name = all(w in name.casefold() for w in words)
                at = hay.find(words[0])
                snip = ' '.join(text[max(0, at - 80):at + 160].split()) if at >= 0 else ''
                rows.append({'page': p, 'name': name, 'snippet': snip, 'rank': (not in_name, len(name))})
        rows.sort(key=lambda r: r['rank'])
    return render(request, 'wiki/list.html', {'section': 'wiki', 'title': q, 'rows': rows[:SEARCH_LIMIT],
                                              'q': q, 'more': len(rows) > SEARCH_LIMIT, **_sidebar()})


@login_required
@require_GET
def history(request, page: str):
    _reader(request)
    try:
        page = store.normal(page)
    except store.WikiError:
        raise Http404('no such page') from None
    return render(request, 'wiki/history.html', {'section': 'wiki', 'page': page, 'edits': store.history(page, 50),
                                                 **_sidebar()})


@login_required
@require_GET
def change(request, commit: str):
    _reader(request)
    try:
        diff = store.diff(commit)
    except store.WikiError:
        raise Http404('no such change') from None
    edit = store.commit_info(commit)
    files = []
    for part in re.split(r'^diff --git ', diff, flags=re.M)[1:]:
        head, _sep, rest = part.partition('\n')
        name = head.split(' b/', 1)[-1]
        lines = [line for line in rest.splitlines() if not line.startswith(('index ', '--- ', '+++ ', 'new file', 'deleted file'))]
        files.append({'name': name[:-3] if name.endswith('.md') else name,
                      'lines': [{'cls': 'add' if line.startswith('+') else 'del' if line.startswith('-')
                                 else 'hunk' if line.startswith('@@') else '', 'text': line} for line in lines]})
    return render(request, 'wiki/change.html', {'section': 'wiki', 'commit': commit, 'files': files, 'edit': edit,
                                                **_sidebar()})
