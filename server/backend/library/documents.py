"""Documents from stored blobs, and who owns them."""
import logging

from django.db import transaction
from django.utils import timezone

from papermeister import pdfdoc

from .blobs import Stored
from .display import refresh_display
from .models import Collection, Document, Item, ItemCollection, ItemFile, Source
from .snapshot import attach_waiting_files

log = logging.getLogger(__name__)


def inspect_pdf(path) -> tuple[int | None, bool]:
    """Page count and whether it is password-protected. A PDF PDFium can't open
    still becomes a Document — the OCR stage will report it."""
    try:
        if pdfdoc.is_encrypted(str(path)):
            return None, True
        return pdfdoc.page_count(str(path)), False
    except Exception as exc:  # noqa: BLE001 — any PDFium failure is "unknown", not a refusal
        log.warning('could not read %s: %s', path, exc)
        return None, False


def document_for(stored: Stored, user, priority: int | None = None) -> tuple[Document, bool]:
    """The Document for these bytes, made on first sight (and queued for OCR at
    `priority`, a StageRun priority; sync's by default), with any synced files that
    were waiting for them attached. Returns (document, created)."""
    doc = Document.objects.filter(sha256=stored.sha256).first()
    created = False
    if doc is None:
        pages, encrypted = inspect_pdf(stored.path)
        with transaction.atomic():
            doc, created = Document.objects.get_or_create(
                sha256=stored.sha256,
                defaults={'md5': stored.md5, 'size': stored.size, 'page_count': pages,
                          'encrypted': encrypted, 'first_uploader': user})
            if created:
                from pipeline.models import StageRun
                from pipeline.ocr_stage import enqueue
                enqueue(doc, StageRun.SYNC if priority is None else priority)
    attach_waiting_files(doc)
    return doc, created


def upload_source(user) -> Source:
    """The user's own upload source, made on first use."""
    source, _ = Source.objects.get_or_create(
        user=user, kind=Source.UPLOAD, defaults={'name': 'Uploads', 'external_id': ''})
    return source


def add_upload(user, doc: Document, filename: str, collection_name: str = '') -> Item:
    """Record a one-off upload: an item in the user's upload source, keyed by the
    document, so the same PDF uploaded twice is one item (renamed, if the name changed)."""
    source = upload_source(user)
    title = filename.rsplit('/', 1)[-1]
    if title.lower().endswith('.pdf'):
        title = title[:-4]
    with transaction.atomic():
        item, created = Item.objects.get_or_create(
            source=source, key=doc.sha256,
            defaults={'item_type': 'document', 'title': title})
        if not created and (item.trashed or item.removed_at):
            item.trashed, item.removed_at = False, None
            item.save(update_fields=['trashed', 'removed_at'])
        ItemFile.objects.update_or_create(
            item=item, key=doc.sha256,
            defaults={'filename': filename, 'md5': doc.md5, 'sha256': doc.sha256,
                      'size': doc.size, 'document': doc})
        if collection_name:
            coll, _ = Collection.objects.get_or_create(
                source=source, key=collection_name, defaults={'name': collection_name})
            ItemCollection.objects.get_or_create(item=item, collection=coll)
        source.last_snapshot_at = timezone.now()
        source.save(update_fields=['last_snapshot_at'])
        refresh_display(doc)
    return item
