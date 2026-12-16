"""Apply a source's full snapshot (devlog 20261207_P01, "동기화").

The client sends the whole source every time — the collection tree and every
item with its files — and this works out the difference in one transaction:
new items and collections are made, changed ones updated, and those missing
from the snapshot get `removed_at` (never deleted; a later snapshot that has
them again revives them). A file is tied to a Document by sha256, or by md5
when that is all the client knows (Zotero gives md5 per attachment); files the
server has no bytes for come back in `missing`, for the client to PUT.

Guard: a snapshot that would remove more than half of the source's live items
is refused unless `allow_mass_removal` is set — a wrong ID, an unmounted
folder or a broken client must not empty someone's library in one call.

Partial (sync protocol 2): `"partial": true` applies only what it carries — its
collections and items are added, updated, revived or trashed, but nothing it
leaves out is removed, the source's version and last-snapshot time stay, and
`missing` is not worked out. It also names, in `keys`, the live items of the
whole snapshot it is a piece of, and the guard judges that whole: a snapshot
that would be refused is refused at its first piece, before anything lands.
A client sends a big change as partials and then the full snapshot, which
removes and lists missing files as always; by then it is mostly unchanged and
fast. One request each stays well inside the web worker's timeout (devlog 138).

Serialising: the database runs every transaction IMMEDIATE (settings), so the
write lock is taken at the start and two snapshots never interleave.
"""
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .display import refresh_display
from .locks import lock_documents, lock_source
from .models import Collection, Document, Item, ItemCollection, ItemFile, Source

log = logging.getLogger('library')

#: Below this many removals the half-of-the-source guard stays quiet: deleting 3
#: of 4 papers from a small folder is ordinary.
MASS_REMOVAL_MIN = 5

ITEM_FIELDS = ('item_type', 'title', 'year', 'date', 'journal', 'volume', 'issue', 'pages', 'doi')
#: What the owner may edit on the web for a folder's or an upload's item (library.items).
EDITABLE_FIELDS = ('title', 'creators_json', 'year', 'date', 'journal', 'volume', 'issue', 'pages', 'doi')


class SnapshotError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code, self.status, self.extra = code, status, extra


@dataclass
class Summary:
    collections: dict = field(default_factory=lambda: dict.fromkeys(('added', 'updated', 'removed', 'revived'), 0))
    items: dict = field(default_factory=lambda: dict.fromkeys(
        ('added', 'updated', 'removed', 'revived', 'unchanged'), 0))
    files: dict = field(default_factory=lambda: dict.fromkeys(('added', 'removed', 'linked', 'missing'), 0))
    missing: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {'collections': self.collections, 'items': self.items, 'files': self.files,
                'missing': self.missing}


# ── validation ───────────────────────────────────────────────────────────────

def _text(value, limit: int = 100_000) -> str:
    if value is None:
        return ''
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise SnapshotError('bad_snapshot', f'expected text, got {type(value).__name__}')
    return value.strip()[:limit]


def _hash(value, length: int) -> str:
    v = _text(value).lower()
    if v and (len(v) != length or any(c not in '0123456789abcdef' for c in v)):
        raise SnapshotError('bad_snapshot', f'not a {length}-digit hex hash: {v[:80]}')
    return v


def _unique(keys, what: str) -> None:
    seen = set()
    for k in keys:
        if k in seen:
            raise SnapshotError('bad_snapshot', f'duplicate {what} key: {k}')
        seen.add(k)


def clean(payload) -> dict:
    """Check the shape and normalise it. Raises SnapshotError(400) on anything off."""
    if not isinstance(payload, dict):
        raise SnapshotError('bad_snapshot', 'the snapshot is a JSON object')
    collections, items = payload.get('collections', []), payload.get('items', [])
    if not isinstance(collections, list) or not isinstance(items, list):
        raise SnapshotError('bad_snapshot', 'collections and items are lists')

    colls = []
    for c in collections:
        if not isinstance(c, dict) or not _text(c.get('key')):
            raise SnapshotError('bad_snapshot', 'every collection has a key')
        colls.append({'key': _text(c['key'], 255), 'parent': _text(c.get('parent'), 255),
                      'name': _text(c.get('name'), 255) or _text(c['key'], 255)})
    _unique((c['key'] for c in colls), 'collection')
    coll_keys = {c['key'] for c in colls}
    for c in colls:
        if c['parent'] and c['parent'] not in coll_keys:
            raise SnapshotError('bad_snapshot', f'collection {c["key"]} has an unknown parent {c["parent"]}')

    out_items = []
    for it in items:
        if not isinstance(it, dict) or not _text(it.get('key')):
            raise SnapshotError('bad_snapshot', 'every item has a key')
        files = it.get('files', [])
        creators = it.get('creators', [])
        member = it.get('collections', [])
        if not isinstance(files, list) or not isinstance(creators, list) or not isinstance(member, list):
            raise SnapshotError('bad_snapshot', f'item {it["key"]}: files, creators, collections are lists')
        unknown = [k for k in member if _text(k) not in coll_keys]
        if unknown:
            raise SnapshotError('bad_snapshot', f'item {it["key"]} is in unknown collections {unknown[:3]}')
        clean_files = []
        for f in files:
            if not isinstance(f, dict) or not _text(f.get('key')):
                raise SnapshotError('bad_snapshot', f'item {it["key"]}: every file has a key')
            size = f.get('size')
            if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0):
                raise SnapshotError('bad_snapshot', f'item {it["key"]}: size is a whole number')
            clean_files.append({'key': _text(f['key'], 255), 'filename': _text(f.get('filename'), 512),
                                'md5': _hash(f.get('md5'), 32), 'sha256': _hash(f.get('sha256'), 64),
                                'size': size})
        _unique((f['key'] for f in clean_files), f'file (item {it["key"]})')
        raw = it.get('raw', {})
        out_items.append({
            'key': _text(it['key'], 255),
            **{f: _text(it.get(f), 64 if f in ('year', 'date', 'volume', 'issue', 'pages') else 100_000)
               for f in ITEM_FIELDS},
            'creators': [c for c in creators if isinstance(c, dict)],
            'collections': sorted({_text(k) for k in member}),
            'trashed': bool(it.get('trashed', False)),
            'raw': raw if isinstance(raw, dict) else {},
            'files': clean_files,
        })
    _unique((i['key'] for i in out_items), 'item')
    partial = bool(payload.get('partial', False))
    keys = payload.get('keys')
    if partial and (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)):
        raise SnapshotError('bad_snapshot', 'a partial snapshot lists the live item keys of the whole in keys')
    return {'source_version': _text(payload.get('source_version'), 64), 'collections': colls,
            'items': out_items, 'allow_mass_removal': bool(payload.get('allow_mass_removal', False)),
            'partial': partial, 'keys': {_text(k, 255) for k in keys} if partial else set()}


# ── apply ────────────────────────────────────────────────────────────────────

def _find_document(sha256: str, md5: str) -> Document | None:
    if sha256:
        return Document.objects.filter(sha256=sha256).first()
    if md5:
        found = list(Document.objects.filter(md5=md5)[:2])
        return found[0] if len(found) == 1 else None    # an md5 shared by two PDFs: wait for sha256
    return None


#: The key of a folder source's own collection. A client's keys are paths relative to
#: the folder ("Trilobites/Agnostida"), never "/".
FOLDER_ROOT = '/'


def with_folder_root(snap: dict, name: str) -> dict:
    """A folder source's snapshot with the folder itself as its top collection (12-10):
    its loose PDFs go in it and its sub-folders under it. Then the folder can be opened,
    searched and made private as a whole like any collection. Done here, not in pmsync,
    so every client — and the folders already synced (migration 0009) — get it."""
    colls = [{'key': FOLDER_ROOT, 'parent': '', 'name': name or 'Folder'}]
    colls += [{**c, 'parent': c['parent'] or FOLDER_ROOT} for c in snap['collections'] if c['key'] != FOLDER_ROOT]
    items = [{**it, 'collections': it['collections'] or [FOLDER_ROOT]} for it in snap['items']]
    return {**snap, 'collections': colls, 'items': items}


def apply(source: Source, payload) -> dict:
    snap = clean(payload)
    partial = snap['partial']
    if source.kind == Source.DIRECTORY:
        snap = with_folder_root(snap, source.name)
    now = timezone.now()
    summary = Summary()
    touched_docs: set[int] = set()
    started = time.monotonic()

    with transaction.atomic():
        source = lock_source(source.pk)      # as it is now: one sync of it at a time

        # Guard first, before anything changes: what the whole snapshot takes away (left
        # out or trashed). A partial reads only the items it carries, and the whole's keys.
        incoming = {i['key']: i for i in snap['items']}
        items = Item.objects.filter(source=source)
        if partial:
            existing = {i.key: i for i in items.filter(key__in=list(incoming))}
            live_keys = set(items.filter(trashed=False, removed_at__isnull=True).values_list('key', flat=True))
            leaving = live_keys - snap['keys']
        else:
            existing = {i.key: i for i in items}
            live_keys = {k for k, i in existing.items() if not i.trashed and i.removed_at is None}
            leaving = {k for k in live_keys if k not in incoming or incoming[k]['trashed']}
        if (len(leaving) >= MASS_REMOVAL_MIN and len(leaving) * 2 > len(live_keys)
                and not snap['allow_mass_removal']):
            raise SnapshotError('mass_removal',
                                f'this snapshot would remove {len(leaving)} of {len(live_keys)} live items; '
                                'send allow_mass_removal to do it anyway', status=409,
                                removing=len(leaving), live=len(live_keys))

        # Their files and memberships in two queries, not two per item: a library of
        # 11,000 items is sent whole on every sync, almost all of it unchanged.
        scope = {'item__source': source, **({'item__key__in': list(incoming)} if partial else {})}
        files_of: dict[int, dict[str, ItemFile]] = defaultdict(dict)
        for row in ItemFile.objects.filter(**scope):
            files_of[row.item_id][row.key] = row
        member_of: dict[int, set[int]] = defaultdict(set)
        for item_id, coll_id in ItemCollection.objects.filter(**scope).values_list('item_id', 'collection_id'):
            member_of[item_id].add(coll_id)

        # Collections: upsert, then parents (a parent may come after its child), then removals.
        colls = {c.key: c for c in Collection.objects.filter(source=source)}
        for c in snap['collections']:
            row = colls.get(c['key'])
            if row is None:
                colls[c['key']] = Collection.objects.create(source=source, key=c['key'], name=c['name'])
                summary.collections['added'] += 1
            else:
                changed = []
                if row.name != c['name']:
                    row.name = c['name']
                    changed.append('name')
                if row.removed_at is not None:
                    row.removed_at = None
                    changed.append('removed_at')
                    summary.collections['revived'] += 1
                if changed:
                    row.save(update_fields=changed)
                    if 'name' in changed:
                        summary.collections['updated'] += 1
        for c in snap['collections']:
            row = colls[c['key']]
            parent_id = colls[c['parent']].pk if c['parent'] else None
            if row.parent_id != parent_id:
                row.parent_id = parent_id
                row.save(update_fields=['parent'])
        wanted_colls = {c['key'] for c in snap['collections']}
        for key, row in colls.items():
            if not partial and key not in wanted_colls and row.removed_at is None:
                row.removed_at = now
                row.save(update_fields=['removed_at'])
                summary.collections['removed'] += 1

        # Items.
        for key, data in incoming.items():
            item = existing.get(key)
            values = {f: data[f] for f in ITEM_FIELDS}
            values.update(creators_json=data['creators'], raw_json=data['raw'], trashed=data['trashed'])
            if item is not None and item.edited_at is not None and source.kind != Source.ZOTERO:
                # Its owner wrote this record on the web; a folder has none to send.
                for f in EDITABLE_FIELDS:
                    values.pop(f, None)
            if item is None:
                item = Item.objects.create(source=source, key=key, **values)
                existing[key] = item
                summary.items['added'] += 1
            else:
                changed = [f for f, v in values.items() if getattr(item, f) != v]
                if item.removed_at is not None:
                    item.removed_at = None
                    changed.append('removed_at')
                    summary.items['revived'] += 1
                if changed:
                    for f, v in values.items():
                        setattr(item, f, v)
                    item.save(update_fields=changed)
                    if changed != ['removed_at']:
                        summary.items['updated'] += 1
                    # Title/creators feed the display bibliography of its documents.
                    touched_docs.update(r.document_id for r in files_of[item.pk].values() if r.document_id)
                else:
                    summary.items['unchanged'] += 1
            _set_memberships(item, data['collections'], colls, member_of[item.pk])
            _apply_files(item, data['files'], summary, touched_docs, files_of[item.pk])

        for key in (set() if partial else live_keys - incoming.keys()):
            item = existing[key]
            item.removed_at = now
            item.save(update_fields=['removed_at'])
            summary.items['removed'] += 1
            touched_docs.update(item.files.exclude(document=None).values_list('document_id', flat=True))
        summary.items['removed'] += sum(1 for k in live_keys if k in incoming and incoming[k]['trashed'])

        if not partial:
            source.source_version = snap['source_version']
            source.last_snapshot_at = now
            source.save(update_fields=['source_version', 'last_snapshot_at'])

        lock_documents(touched_docs)
        for doc in Document.objects.filter(pk__in=touched_docs).order_by('pk'):
            refresh_display(doc)

    took = time.monotonic() - started
    if took > 5:        # on SQLite nobody else wrote meanwhile
        log.warning('sync of source %s held the database for %.1f s (%d items)', source.pk, took, len(incoming))

    # A PDF that arrived while this ran could not see these files, nor this the PDF.
    _attach_arrived(source)

    if not partial:
        summary.missing = missing_files(source)
        summary.files['missing'] = len(summary.missing)
    return summary.as_dict()


def _set_memberships(item: Item, keys: list[str], colls: dict, have: set[int]) -> None:
    want = {colls[k].pk for k in keys}
    if want != have:
        ItemCollection.objects.filter(item=item).exclude(collection_id__in=want).delete()
        ItemCollection.objects.bulk_create([ItemCollection(item=item, collection_id=c) for c in want - have])


def _apply_files(item: Item, files: list[dict], summary: Summary, touched_docs: set[int],
                 rows: dict[str, ItemFile]) -> None:
    """`rows`: the item's stored files by key (taken from as they are matched)."""
    for f in files:
        row = rows.pop(f['key'], None)
        if row is None:
            row = ItemFile(item=item, key=f['key'])
            summary.files['added'] += 1
        same_bytes = row.pk and (
            (f['sha256'] and f['sha256'] == row.sha256) or
            (not f['sha256'] and f['md5'] and f['md5'] == row.md5))
        if same_bytes and row.filename == f['filename'] and row.size == f['size']:
            continue            # unchanged: no write, and its document's display stands
        if row.document_id and row.filename != f['filename']:
            touched_docs.add(row.document_id)       # the file name is the display's last resort
        row.filename, row.size = f['filename'], f['size']
        if not same_bytes:
            # New file, or its content changed: (re)resolve the document.
            if row.document_id:
                touched_docs.add(row.document_id)
            row.md5, row.sha256 = f['md5'], f['sha256']
            doc = _find_document(f['sha256'], f['md5'])
            row.document = doc
            if doc is not None:
                row.sha256 = row.sha256 or doc.sha256
                row.md5 = row.md5 or doc.md5
                summary.files['linked'] += 1
            if row.document_id:
                touched_docs.add(row.document_id)
        row.save()
    for row in rows.values():           # files gone from the item
        if row.document_id:
            touched_docs.add(row.document_id)
        row.delete()
        summary.files['removed'] += 1


def _attach_arrived(source: Source) -> None:
    waiting = ItemFile.objects.filter(item__source=source, document__isnull=True)
    shas = waiting.exclude(sha256='').values('sha256')
    md5s = waiting.filter(sha256='').exclude(md5='').values('md5')
    for doc in Document.objects.filter(Q(sha256__in=shas) | Q(md5__in=md5s)).order_by('pk'):
        if _find_document('', doc.md5) or waiting.filter(sha256=doc.sha256).exists():
            attach_waiting_files(doc)


def missing_files(source: Source) -> list[dict]:
    """Files of the source's live items whose bytes the server doesn't have yet."""
    rows = (ItemFile.objects.filter(item__source=source, item__trashed=False, item__removed_at__isnull=True,
                                    document__isnull=True)
            .select_related('item').order_by('item__key', 'key'))
    return [{'item': r.item.key, 'key': r.key, 'filename': r.filename, 'md5': r.md5,
             'sha256': r.sha256, 'size': r.size} for r in rows]


def attach_waiting_files(doc: Document) -> int:
    """Tie files that were waiting for these bytes to the Document — called when a
    blob arrives. A file named by md5 alone is taken only when that md5 is this
    document's. Returns how many were attached."""
    waiting = ItemFile.objects.filter(document__isnull=True).filter(
        Q(sha256=doc.sha256) | (Q(sha256='') & Q(md5=doc.md5)))
    n = 0
    for f in waiting:
        f.document = doc
        f.sha256 = f.sha256 or doc.sha256
        f.save(update_fields=['document', 'sha256'])
        n += 1
    if n:
        refresh_display(doc)
    return n

