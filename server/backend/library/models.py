"""Documents (content, shared by everyone) and the users' own structure over them.

Two layers (devlog 20261207_P01, "데이터 모델"):

- Global: a `Document` is one PDF, by sha256. Whoever brings the same bytes gets
  the same Document; OCR, Info, references and figures hang off it once.
- Per user: a `Source` (a Zotero library, a directory, or the user's uploads) holds
  `Collection`s and `Item`s — the user's own bibliography — and an `ItemFile` ties
  an item's attachment to a Document once its bytes are on the server.

A Document nobody's live item points at any more is kept (OCR is expensive to
redo) and hidden from the lists; the same PDF arriving again brings it back.
"""
from django.conf import settings
from django.db import models
from django.db.models import Q


class Stage(models.TextChoices):
    """A pipeline stage's state on a Document. S3 onward moves these."""

    PENDING = 'pending'
    RUNNING = 'running'
    DONE = 'done'
    FAILED = 'failed'
    SKIPPED = 'skipped'


class Document(models.Model):
    sha256 = models.CharField(max_length=64, unique=True)
    md5 = models.CharField(max_length=32, db_index=True)
    size = models.BigIntegerField()
    page_count = models.IntegerField(null=True, blank=True)
    encrypted = models.BooleanField(default=False)
    first_uploader = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                       on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    # Stage summary — the stage tables (S3+) are the truth; these are for listing.
    ocr_state = models.CharField(max_length=16, choices=Stage, default=Stage.PENDING)
    info_state = models.CharField(max_length=16, choices=Stage, default=Stage.PENDING)
    refs_state = models.CharField(max_length=16, choices=Stage, default=Stage.PENDING)
    figs_state = models.CharField(max_length=16, choices=Stage, default=Stage.PENDING)

    # Display bibliography for the "all" view — see library.display.refresh_display.
    title = models.TextField(blank=True)
    authors = models.TextField(blank=True)          # "Last, First; Last, First"
    year = models.CharField(max_length=16, blank=True)
    journal = models.TextField(blank=True)
    doi = models.CharField(max_length=255, blank=True)
    display_source = models.CharField(max_length=16, blank=True)   # item | info | filename

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self) -> str:
        return f'{self.title or self.sha256[:12]}'


class Source(models.Model):
    ZOTERO = 'zotero'
    DIRECTORY = 'directory'
    UPLOAD = 'upload'
    KINDS = [(ZOTERO, 'Zotero'), (DIRECTORY, 'Directory'), (UPLOAD, 'Upload')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sources')
    kind = models.CharField(max_length=16, choices=KINDS)
    name = models.CharField(max_length=255)
    external_id = models.CharField(max_length=255, blank=True)   # Zotero library id, a directory's id
    source_version = models.CharField(max_length=64, blank=True)
    last_snapshot_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'kind', 'external_id'], name='source_unique_per_user'),
            # One upload source per user — library.ownership.upload_source makes it.
            models.UniqueConstraint(fields=['user'], condition=Q(kind='upload'), name='one_upload_source'),
        ]

    def __str__(self) -> str:
        return f'{self.user} · {self.kind} · {self.name}'


class Collection(models.Model):
    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name='collections')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    key = models.CharField(max_length=255)      # Zotero collection key, or a relative path
    name = models.CharField(max_length=255)
    # Set when a snapshot no longer has it (gone from Zotero, folder deleted);
    # cleared if it comes back. Rows are not deleted, like items.
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'key'], name='collection_key_per_source')]

    def __str__(self) -> str:
        return self.name


class LiveItems(models.QuerySet):
    def live(self):
        return self.filter(trashed=False, removed_at__isnull=True)


class Item(models.Model):
    """The user's bibliographic record — as it stands in their Zotero (or as uploaded)."""

    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name='items')
    key = models.CharField(max_length=255)
    item_type = models.CharField(max_length=64, blank=True)
    title = models.TextField(blank=True)
    creators_json = models.JSONField(default=list, blank=True)   # [{"lastName", "firstName"} | {"name"}]
    year = models.CharField(max_length=16, blank=True)
    date = models.CharField(max_length=64, blank=True)
    journal = models.TextField(blank=True)
    volume = models.CharField(max_length=64, blank=True)
    issue = models.CharField(max_length=64, blank=True)
    pages = models.CharField(max_length=64, blank=True)
    doi = models.CharField(max_length=255, blank=True)
    raw_json = models.JSONField(default=dict, blank=True)
    trashed = models.BooleanField(default=False)
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    collections = models.ManyToManyField(Collection, through='ItemCollection', related_name='items')

    objects = LiveItems.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'key'], name='item_key_per_source')]

    def __str__(self) -> str:
        return self.title or self.key


class ItemFile(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='files')
    key = models.CharField(max_length=255)
    filename = models.CharField(max_length=512, blank=True)
    md5 = models.CharField(max_length=32, blank=True, db_index=True)
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    size = models.BigIntegerField(null=True, blank=True)
    # Null until the bytes are on the server.
    document = models.ForeignKey(Document, null=True, blank=True, on_delete=models.PROTECT, related_name='item_files')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['item', 'key'], name='file_key_per_item')]

    def __str__(self) -> str:
        return self.filename or self.key


class ItemCollection(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    collection = models.ForeignKey(Collection, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['item', 'collection'], name='item_in_collection_once')]


class Passage(models.Model):
    """A paragraph-level piece of a document's OCR text (papermeister.ocr_text).

    passage_fts (FTS5, external content over this table) and document_fts (title,
    authors) are made by migration 0003 and kept in step by triggers — never
    write to the FTS tables directly.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='passages')
    page = models.IntegerField()
    text = models.TextField()

    class Meta:
        indexes = [models.Index(fields=['document', 'page'])]

    def __str__(self) -> str:
        return f'{self.document_id} p{self.page}'
