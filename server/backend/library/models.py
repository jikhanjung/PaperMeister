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
from django.utils import timezone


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

    @property
    def hash(self) -> str:
        """The core's name for a PDF's sha256 (`PaperFile.hash`): the figure stages
        take a Document where the desktop passes a PaperFile."""
        return self.sha256


class Source(models.Model):
    ZOTERO = 'zotero'
    DIRECTORY = 'directory'
    UPLOAD = 'upload'
    # The user's server collections (P01 2026-12-10): made and changed on the web only, no
    # snapshot; they hold documents (CollectionDocument), not items.
    SERVER = 'server'
    KINDS = [(ZOTERO, 'Zotero'), (DIRECTORY, 'Directory'), (UPLOAD, 'Upload'), (SERVER, 'Server')]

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
            # One server source per user — library.server_collections.server_source makes it.
            models.UniqueConstraint(fields=['user'], condition=Q(kind='server'), name='one_server_source'),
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
    # Set by its owner on the web: the items in it, and in every collection under it,
    # are not shown to the owner's groups (library.queries). The server's own flag:
    # a snapshot never touches it.
    private = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'key'], name='collection_key_per_source')]

    def __str__(self) -> str:
        return self.name


class CollectionDocument(models.Model):
    """A document in a server collection (Source.SERVER): put there, and taken out, on the
    web. It shows a reader only what they may already see (library.queries)."""

    collection = models.ForeignKey(Collection, on_delete=models.CASCADE, related_name='document_links')
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='collection_links')
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['collection', 'document'], name='document_once_per_collection')]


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
    # Set when the owner edits the bibliography on the web (a folder's or an upload's item
    # — Zotero items are edited in Zotero). A snapshot then leaves the record alone.
    edited_at = models.DateTimeField(null=True, blank=True)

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


class PassageChunk(models.Model):
    """A span of one page's text (library.chunks) and its embedding (devlog 20261225_P01).

    The vector is not a Django field: `embedding` is a halfvec column on PostgreSQL (made by
    `manage.py embed_schema`, which needs pgvector) and a float16 BLOB on SQLite (migration
    0018), read and written through library.vectors only. `model` names what made it
    (embeddings.model_tag); a row whose model is not the current one is embedded again.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='chunks')
    page = models.IntegerField()
    ord = models.IntegerField()                  # order on the page
    start = models.IntegerField()                # span of chunks.page_text(the page's passages)
    end = models.IntegerField()
    text_hash = models.CharField(max_length=40)
    model = models.CharField(max_length=128)

    class Meta:
        indexes = [models.Index(fields=['document', 'page'])]


class Passage(models.Model):
    """A paragraph-level piece of a document's OCR text (papermeister.ocr_text).

    Searched through library.fulltext only. On SQLite passage_fts (FTS5, external content over
    this table) and document_fts (title, authors) are kept in step by the triggers of migration
    0003; on PostgreSQL by generated columns (0017). Never write to either directly.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='passages')
    page = models.IntegerField()
    text = models.TextField()

    class Meta:
        indexes = [models.Index(fields=['document', 'page']),
                   # Search names it (library/search.py): which document and page a hit is, without
                   # reading the row — its document_id lies behind the text.
                   models.Index(fields=['id', 'document', 'page'], name='passage_id_doc_page_idx')]

    def __str__(self) -> str:
        return f'{self.document_id} p{self.page}'


class OcrReviewItem(models.Model):
    """One word ocrserver's OCR review looked at (pipeline/review_stage.py), as its
    contract names it (docs/WRAPPER_API.md). For lists and counts: the `review` in the
    document's OCR JSON is the original, and what a revert reads."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='review_items')
    review_version = models.CharField(max_length=64)
    page = models.IntegerField()                                  # 0-based
    offset = models.IntegerField(null=True, blank=True)           # in the page's markdown as it was sent
    new_offset = models.IntegerField(null=True, blank=True)       # … and as it is corrected
    n = models.IntegerField(null=True, blank=True)                # which occurrence of `old` on the page
    bbox = models.JSONField(null=True, blank=True)
    old = models.TextField()
    cand = models.TextField(blank=True, default='')
    new = models.TextField(blank=True, default='')
    signal = models.CharField(max_length=32, blank=True, default='')
    italic = models.BooleanField(default=False)
    needs_opus = models.BooleanField(default=False)
    screen = models.CharField(max_length=16, blank=True, default='')
    screen_read = models.TextField(blank=True, default='')
    final = models.CharField(max_length=16, blank=True, default='')
    final_read = models.TextField(blank=True, default='')
    reread = models.BooleanField(default=False)
    label = models.CharField(max_length=16, blank=True, default='')
    cached = models.BooleanField(default=False)
    status = models.CharField(max_length=16)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['document', 'page']), models.Index(fields=['status'])]

    def __str__(self) -> str:
        return f'doc {self.document_id} p{self.page} {self.old} → {self.new or self.status}'


class InfoExtraction(models.Model):
    """Bibliographic information an LLM read off a document's first pages (Info).

    Kept, never overwritten: each run adds a row, as the desktop's PaperBiblio does
    (`source`/`model_version` say what made it; `origin` whether this server did or
    it came from a desktop import). The newest feeds the display bibliography.
    """

    SERVER, IMPORT = 'server', 'import'

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='info_extractions')
    title = models.TextField(blank=True)
    authors_json = models.JSONField(default=list)     # ["First Last", …] in document order
    year = models.IntegerField(null=True, blank=True)
    journal = models.TextField(blank=True)
    volume = models.CharField(max_length=64, blank=True)
    issue = models.CharField(max_length=64, blank=True)
    pages = models.CharField(max_length=64, blank=True)
    doi = models.CharField(max_length=255, blank=True)
    abstract = models.TextField(blank=True)
    doc_type = models.CharField(max_length=16, blank=True)
    language = models.CharField(max_length=16, blank=True)
    confidence = models.CharField(max_length=8, blank=True)
    needs_visual_review = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    source = models.CharField(max_length=32)           # llm-qwen, …
    model_version = models.CharField(max_length=64, blank=True)
    origin = models.CharField(max_length=8, default=SERVER)
    extracted_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=['document', '-extracted_at'])]

    def __str__(self) -> str:
        return f'{self.source} {self.title[:40]}'


class Reference(models.Model):
    """One entry of a document's references section, as parsed (References, S7).

    Resolution points it at a Document on the server — anyone's: a citation
    crosses user boundaries (P01). `match_method` doi | title | none.
    """

    SERVER, IMPORT = 'server', 'import'

    citing = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='references')
    order_index = models.IntegerField()
    raw_text = models.TextField(blank=True)
    authors_json = models.JSONField(default=list)      # [{"family", "given"}] or ["name"], as parsed
    year = models.IntegerField(null=True, blank=True)
    title = models.TextField(blank=True)
    container = models.TextField(blank=True)           # journal / book
    volume = models.CharField(max_length=64, blank=True)
    issue = models.CharField(max_length=64, blank=True)
    pages = models.CharField(max_length=64, blank=True)
    doi = models.CharField(max_length=255, blank=True)
    ref_type = models.CharField(max_length=16, blank=True)
    parse_confidence = models.CharField(max_length=8, blank=True)
    source = models.CharField(max_length=32)
    model_version = models.CharField(max_length=64, blank=True)
    origin = models.CharField(max_length=8, default=SERVER)
    resolved = models.ForeignKey(Document, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='cited_by')
    match_method = models.CharField(max_length=8, blank=True)
    match_score = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['citing', 'order_index'])]

    def __str__(self) -> str:
        return f'{self.citing_id}#{self.order_index} {self.title[:40]}'


class Figure(models.Model):
    """One printed figure or plate on a Document (S8) — the desktop's `Figure`,
    owned by the Document instead of a PaperFile.

    Field names and value forms are the desktop's: the core stages
    (papermeister.figure_link / figure_panels / figure_detect / figure_store)
    read these rows by name, and the keys they compare (`link_key`, `panel_key`,
    `detect_key`) include `bbox_page_1000` as stored text — so the JSON fields
    stay text, written as the desktop writes them. Rows are folded, never
    deleted, by the automatic paths.
    """

    SERVER, IMPORT = 'server', 'import'

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='figures')
    file_hash = models.CharField(max_length=64)
    page = models.IntegerField()                                  # 0-based
    bbox_page_1000 = models.TextField()                           # JSON [x0,y0,x1,y1], page 0..1000
    blocks_json = models.TextField(default='[]')
    assembly = models.CharField(max_length=32, default='single')
    plate = models.IntegerField(null=True, blank=True)
    plate_inferred = models.BooleanField(default=False)
    page_kind = models.CharField(max_length=32, default='body')
    name = models.TextField(blank=True, default='')
    kind = models.CharField(max_length=32, blank=True, default='')
    caption_hint = models.TextField(blank=True, default='')
    label_hints_json = models.TextField(default='[]')
    uncertain_reasons_json = models.TextField(default='[]')
    bbox_source = models.CharField(max_length=16, default='assembly')
    assembled_at = models.DateTimeField(null=True, blank=True)

    detect_key = models.TextField(blank=True, default='')
    detect_attempts = models.IntegerField(default=0)
    detected_at = models.DateTimeField(null=True, blank=True)
    detect_caption_json = models.TextField(default='{}')

    caption = models.TextField(blank=True, default='')
    caption_source = models.CharField(max_length=32, blank=True, default='')
    caption_page = models.IntegerField(null=True, blank=True)
    caption_pages_json = models.TextField(default='[]')
    continuation_of = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name='continuations')
    link_key = models.TextField(blank=True, default='')
    link_result_digest = models.CharField(max_length=64, blank=True, default='')
    link_model = models.CharField(max_length=64, blank=True, default='')
    link_prompt_version = models.CharField(max_length=64, blank=True, default='')
    link_attempts = models.IntegerField(default=0)
    linked_at = models.DateTimeField(null=True, blank=True)

    panel_key = models.TextField(blank=True, default='')
    panel_entries_digest = models.CharField(max_length=64, blank=True, default='')
    panel_result_digest = models.CharField(max_length=64, blank=True, default='')
    panel_model = models.CharField(max_length=64, blank=True, default='')
    panel_prompt_version = models.CharField(max_length=64, blank=True, default='')
    is_compound = models.BooleanField(null=True, blank=True)
    panel_notes_json = models.TextField(default='[]')
    panel_attempts = models.IntegerField(default=0)
    paneled_at = models.DateTimeField(null=True, blank=True)

    user_confirmed = models.BooleanField(default=False)
    bbox_locked = models.BooleanField(default=False)
    caption_locked = models.BooleanField(default=False)
    panels_locked = models.BooleanField(default=False)
    dismissed = models.BooleanField(default=False)
    dismissed_by = models.CharField(max_length=16, blank=True, default='')

    origin = models.CharField(max_length=8, default=SERVER)

    class Meta:
        indexes = [models.Index(fields=['document', 'page'])]

    def __str__(self) -> str:
        return f'doc {self.document_id} p{self.page} {self.name}'

    def save(self, *args, **kwargs):
        # The core stamps times with datetime.now(), as the desktop's naive local time.
        for name in ('assembled_at', 'detected_at', 'linked_at', 'paneled_at'):
            value = getattr(self, name)
            if value is not None and timezone.is_naive(value):
                setattr(self, name, timezone.make_aware(value))
        super().save(*args, **kwargs)

    # What the core reads instead of the desktop's peewee backrefs.
    def ordered_entries(self) -> list['FigureEntry']:
        return list(self.entries.order_by('order'))

    def ordered_panels(self) -> list['FigurePanel']:
        return list(self.panels.order_by('order'))


class FigureEntry(models.Model):
    """One item of a figure's caption (the desktop's `FigureEntry`)."""

    figure = models.ForeignKey(Figure, on_delete=models.CASCADE, related_name='entries')
    order = models.IntegerField()
    label = models.TextField(blank=True, default='')
    printed_label = models.TextField(blank=True, default='')
    label_status = models.CharField(max_length=32, blank=True, default='')
    specimen_number = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, default='')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['figure', 'order'], name='one_entry_per_order')]


class FigurePanel(models.Model):
    """One panel cut from a figure image (the desktop's `FigurePanel`)."""

    figure = models.ForeignKey(Figure, on_delete=models.CASCADE, related_name='panels')
    order = models.IntegerField()
    label = models.TextField(blank=True, default='')
    bbox_figure_1000 = models.TextField()                         # JSON, figure-image 0..1000
    entry_orders_json = models.TextField(default='[]')
    confidence = models.CharField(max_length=8, blank=True, default='')
    annotation = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['figure', 'order'], name='one_panel_per_order')]


class FigureErratum(models.Model):
    """An error printed in the paper itself about one figure, as a person found it
    (devlog 20261228_181): the caption, the entries and the panels stay as printed —
    they are what the paper says, and what a citation quotes — and this row says
    what is wrong with them and what is right.

    `swapped_caption`: the paper printed this figure's caption under another figure
    (`counterpart`) and the other's under this one, so `corrected_caption` and
    `corrected_entries_json` are the counterpart's printed ones. `caption_error`:
    the printed caption is wrong in some other way, said in `summary`.
    `confirmed` rows were checked against the PDF by a person; `suspected` ones
    were found by reading the figure and are waiting for that.
    """

    SWAPPED, ERROR = 'swapped_caption', 'caption_error'
    KINDS = [(SWAPPED, 'caption printed under another figure'), (ERROR, 'printed caption is wrong')]
    CONFIRMED, SUSPECTED = 'confirmed', 'suspected'
    STATUSES = [(CONFIRMED, 'checked against the PDF'), (SUSPECTED, 'found by reading the figure')]

    figure = models.ForeignKey(Figure, on_delete=models.CASCADE, related_name='errata')
    kind = models.CharField(max_length=24, choices=KINDS)
    status = models.CharField(max_length=12, choices=STATUSES, default=SUSPECTED)
    summary = models.TextField()                                  # what is wrong, in a sentence or two
    counterpart = models.ForeignKey(Figure, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    corrected_caption = models.TextField(blank=True, default='')  # the caption that describes this image
    corrected_entries_json = models.TextField(default='[]')       # [{label, specimen_number, description}]
    evidence = models.TextField(blank=True, default='')           # how it is known
    recorded_by = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f'{self.figure} {self.kind} ({self.status})'


class ReconModel(models.Model):
    """One i2m (Image2Model) 3-D reconstruction of a figure panel — a trilobite
    cranidium in dorsal view — cached on the server (devlog 20261214_P01).

    i2m keeps the originals; the server finds them by its own key (the PDF, the
    page, the figure's box, the panel's label and box), never by figure id: the
    server's ids are not the desktop's, and i2m's are the desktop's. `figure` is
    the server figure the key landed on, when it did. The cache files live under
    `library.recon.model_dir(key)`; a row without `accepted` is a panel i2m's gate
    turned down (or that failed), kept so it is not sent again.
    """

    INDEX, GENERATED = 'index', 'generated'

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='recon_models')
    figure = models.ForeignKey(Figure, null=True, blank=True, on_delete=models.SET_NULL, related_name='recon_models')
    page = models.IntegerField()                                  # 0-based, as Figure.page
    figure_bbox = models.TextField()                              # JSON [x0,y0,x1,y1], page 0..1000
    label = models.TextField(blank=True, default='')              # the panel's label
    panel_bbox = models.TextField(blank=True, default='')         # JSON, figure-image 0..1000
    key = models.CharField(max_length=128, blank=True, default='')  # i2m's key; '' when there is no model
    origin = models.CharField(max_length=16, default=INDEX)
    accepted = models.BooleanField(default=True)
    gate_json = models.TextField(default='{}')
    specimen = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, default='')
    relief_e = models.FloatField(null=True, blank=True)
    symmetry = models.FloatField(null=True, blank=True)
    legend_json = models.TextField(default='[]')
    stats_json = models.TextField(default='{}')
    version = models.CharField(max_length=32, blank=True, default='')   # i2m's recon/version digest
    made_at = models.DateTimeField(null=True, blank=True)          # when i2m made it
    fetched_at = models.DateTimeField(auto_now=True)
    # Where the segmentation pictures sit in the panel ([x0, y0, x1, y1] 0..1000; i2m cuts them
    # around the specimen without saying where), and how well they fit there (mean grey
    # difference; -1: could not be placed). Null until looked for (`recon.locate_seg`).
    seg_box = models.TextField(blank=True, default='')
    seg_fit = models.FloatField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['key'], condition=~Q(key=''), name='one_recon_per_key')]
        indexes = [models.Index(fields=['figure', 'label'])]

    def __str__(self) -> str:
        return self.key or f'doc {self.document_id} p{self.page} {self.label} (none)'
