"""The owner edits the bibliography of a folder's or an upload's item (12-10).

A Zotero item's record is its Zotero record — edited in Zotero and synced. A PDF from a
synced folder or a web upload has no record of its own, so until edited it shows its
document's display bibliography (Info). An edit is stored on the item with `edited_at`,
which snapshots then leave alone (library.snapshot), and it feeds the display
bibliography of the document like any item record (library.display). [Reset] drops it.
"""
import re

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .display import refresh_display
from .models import Item, Source
from .snapshot import EDITABLE_FIELDS

EDITABLE_KINDS = (Source.DIRECTORY, Source.UPLOAD)
LIMITS = {'year': 16, 'date': 64, 'volume': 64, 'issue': 64, 'pages': 64, 'doi': 255}


def editable(user, item: Item) -> bool:
    return item.source.user_id == user.id and item.source.kind in EDITABLE_KINDS


def parse_authors(text: str) -> list[dict]:
    """One author a line; "Last, First" → lastName/firstName, anything else → name.
    Semicolons also separate, so a pasted "A, B; C, D" works."""
    out = []
    for raw in re.split(r'[\n;]+', text or ''):
        name = ' '.join(raw.split())
        if not name:
            continue
        if ',' in name:
            last, first = (p.strip() for p in name.split(',', 1))
            out.append({'creatorType': 'author', 'lastName': last, 'firstName': first})
        else:
            out.append({'creatorType': 'author', 'name': name})
    return out


def author_lines(creators) -> str:
    lines = []
    for c in creators or []:
        if isinstance(c, dict):
            if c.get('name'):
                lines.append(c['name'])
            elif c.get('lastName') or c.get('firstName'):
                lines.append(', '.join(p for p in (c.get('lastName', ''), c.get('firstName', '')) if p))
    return '\n'.join(lines)


@login_required
@require_POST
def bibliography(request, pk: int):
    item = get_object_or_404(Item.objects.select_related('source'), pk=pk)
    if not editable(request.user, item):
        raise Http404('not an item you can edit')
    if request.POST.get('reset'):
        for f in EDITABLE_FIELDS:
            setattr(item, f, [] if f == 'creators_json' else '')
        if item.source.kind == Source.UPLOAD:            # an upload's record was its file name
            first = item.files.order_by('id').first()
            name = (first.filename if first else '').rsplit('/', 1)[-1]
            item.title = name[:-4] if name.lower().endswith('.pdf') else name
        item.edited_at = None
    else:
        for f in EDITABLE_FIELDS:
            if f == 'creators_json':
                item.creators_json = parse_authors(request.POST.get('authors', ''))
            elif f in request.POST:
                value = ' '.join(request.POST.get(f, '').split())
                setattr(item, f, value[:LIMITS[f]] if f in LIMITS else value)
        item.edited_at = timezone.now()
    item.save()
    for f in item.files.exclude(document=None).select_related('document'):
        refresh_display(f.document)
    doc = item.files.exclude(document=None).select_related('document').first()
    if doc is None:
        return redirect('web-library')
    embed = '&embed=1' if request.POST.get('embed') == '1' else ''
    return redirect(reverse('web-document', args=[doc.document.sha256]) + f'?tab=metadata{embed}')
