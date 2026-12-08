"""The display bibliography of a Document — what the "all" list shows.

A Document can hang off several users' items whose Zotero records differ. In
order (devlog 20261207_P01, "표시 서지"):

  1. the earliest live item's record, skipping items whose title is just the
     file name;
  2. the newest Info extraction — its DOI only if it is printed in the text, as
     on the desktop (papermeister.doi_guard, devlog 120);
  3. the file name.

Blanks are filled from the next rank down. Called explicitly whenever an item or
an extraction changes — not from a signal.
"""
from papermeister.doi_guard import doi_is_printed

from .models import Document, InfoExtraction, ItemFile, Passage

FIELDS = ('title', 'authors', 'year', 'journal', 'doi')


def format_creators(creators) -> str:
    names = []
    for c in creators or []:
        if not isinstance(c, dict):
            continue
        if c.get('name'):
            names.append(c['name'].strip())
        elif c.get('lastName') or c.get('firstName'):
            last, first = (c.get('lastName') or '').strip(), (c.get('firstName') or '').strip()
            names.append(f'{last}, {first}' if last and first else last or first)
    return '; '.join(n for n in names if n)


def _stem(filename: str) -> str:
    name = filename.rsplit('/', 1)[-1]
    return name[:-4] if name.lower().endswith('.pdf') else name


def _is_filename_title(title: str, filename: str) -> bool:
    t = title.strip().lower()
    return not t or t in {filename.strip().lower(), _stem(filename).strip().lower()}


def refresh_display(doc: Document) -> None:
    files = (ItemFile.objects.filter(document=doc, item__trashed=False, item__removed_at__isnull=True)
             .select_related('item').order_by('item__created_at', 'item_id', 'id'))
    ranks: list[tuple[str, dict]] = []
    for f in files:
        item = f.item
        if _is_filename_title(item.title, f.filename):
            continue
        ranks.append(('item', {'title': item.title, 'authors': format_creators(item.creators_json),
                               'year': item.year, 'journal': item.journal, 'doi': item.doi}))
        break
    info = InfoExtraction.objects.filter(document=doc).order_by('-extracted_at', '-id').first()
    if info is not None:
        doi = info.doi
        if doi and not doi_is_printed(doi, Passage.objects.filter(document=doc)
                                      .values_list('text', flat=True).iterator()):
            doi = ''
        ranks.append(('info', {'title': info.title, 'authors': '; '.join(info.authors_json),
                               'year': str(info.year or ''), 'journal': info.journal, 'doi': doi}))
    first_file = files.first() or ItemFile.objects.filter(document=doc).order_by('id').first()
    if first_file is not None and first_file.filename:
        ranks.append(('filename', {'title': _stem(first_file.filename)}))

    values = dict.fromkeys(FIELDS, '')
    source = ''
    for name, rank in ranks:
        for field in FIELDS:
            if not values[field] and rank.get(field):
                values[field] = rank[field]
                if field == 'title':
                    source = name
    changed = [f for f in FIELDS if getattr(doc, f) != values[f]]
    if doc.display_source != source:
        changed.append('display_source')
    if changed:
        for f in FIELDS:
            setattr(doc, f, values[f])
        doc.display_source = source
        doc.save(update_fields=changed)
