"""Titles with Zotero's rich-text markup: `<i>Cruziana</i> traces …`.

Zotero lets a title carry <i>, <b>, <sub>, <sup> and two spans
(`<span class="nocase">` keeps case for citation styles, small caps). Shown as
text, the tags read as noise; trusted as HTML, a title could carry anything. So
`rich` escapes everything, puts back only those four tags (balanced, without
attributes) and drops other tags keeping their text; `plain` drops all of them,
for places that take text only (<title>, title attributes).
"""
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.text import Truncator

register = template.Library()

ALLOWED = frozenset({'i', 'b', 'sub', 'sup'})
#: A tag: `<` right before a name, so "a < b" and "<2 mm" stay text.
TAG = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9]*)(?:\s[^<>]*)?/?>')


@register.filter
def rich(value, length=None):
    text = str(value or '')
    out: list[str] = []
    open_tags: list[str] = []
    pos = 0
    for m in TAG.finditer(text):
        out.append(escape(text[pos:m.start()]))
        pos = m.end()
        closing, name = m.group(1), m.group(2).lower()
        if name not in ALLOWED:
            continue
        if not closing:
            open_tags.append(name)
            out.append(f'<{name}>')
        elif name in open_tags:
            # Close back to it, so the markup stays nested whatever the title did.
            while open_tags:
                top = open_tags.pop()
                out.append(f'</{top}>')
                if top == name:
                    break
    out.append(escape(text[pos:]))
    out.extend(f'</{name}>' for name in reversed(open_tags))
    html = ''.join(out)
    if length:
        html = Truncator(html).chars(int(length), html=True)
    return mark_safe(html)   # noqa: S308 — escaped above; only bare allowed tags put back


@register.filter
def plain(value):
    return TAG.sub('', str(value or ''))
