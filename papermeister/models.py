import datetime
from typing import TYPE_CHECKING

import peewee

db = peewee.DatabaseProxy()


class BaseModel(peewee.Model):
    # peewee creates an implicit `id` primary key and, for every ForeignKeyField
    # `x`, an `x_id` attribute holding the raw key without triggering a fetch.
    # Neither is in peewee 4's type annotations, so mypy rejects code that works
    # — and reaching for `x` instead of `x_id` to satisfy it would silently add
    # a query per row. Declaring them under TYPE_CHECKING documents what peewee
    # generates, with no runtime effect.
    if TYPE_CHECKING:
        id: peewee.AutoField

    class Meta:
        database = db


class Source(BaseModel):
    """A paper source — local directory or Zotero library."""
    name = peewee.TextField()
    source_type = peewee.TextField()  # 'directory', 'zotero'
    path = peewee.TextField(default='')  # root path for directory sources


class Folder(BaseModel):
    """A folder within a source — maps to filesystem dir or Zotero collection."""
    if TYPE_CHECKING:
        source_id: int

    source = peewee.ForeignKeyField(Source, backref='folders', on_delete='CASCADE')
    name = peewee.TextField()
    parent = peewee.ForeignKeyField(
        'self', null=True, backref='children', on_delete='CASCADE')
    path = peewee.TextField(default='')  # full path for directory folders
    zotero_key = peewee.TextField(default='')  # Zotero collection key


class Paper(BaseModel):
    if TYPE_CHECKING:
        folder_id: int

    title = peewee.TextField(default='')
    # date is the raw Zotero `data.date` string (e.g. '08/2017', '2022-12-16',
    # '1865'). Round-trip source of truth for writeback to Zotero.
    date = peewee.TextField(default='')
    # year is derived from `date` (int, indexed for fast filter/sort).
    # Prefer Zotero's `meta.parsedDate` when syncing; fall back to regex.
    year = peewee.IntegerField(null=True)
    journal = peewee.TextField(default='')
    doi = peewee.TextField(default='')
    folder = peewee.ForeignKeyField(Folder, null=True, backref='papers', on_delete='SET NULL')
    zotero_key = peewee.TextField(default='')  # Zotero parent item key
    created_at = peewee.DateTimeField(default=datetime.datetime.now)
    # Set when the corresponding Zotero item is in trash; cleared on restore.
    # Permanent deletion (empty-trash) is a separate concern, not handled yet.
    trashed_at = peewee.DateTimeField(null=True)
    # P11: True once references extraction has been attempted (whether or not a
    # references section was found). Lets batch re-runs skip papers that have no
    # bibliography instead of re-parsing them every time. Existence of Reference
    # rows distinguishes "has refs" from "checked, none found".
    references_checked = peewee.BooleanField(default=False)
    # How many times extraction came back PARTIAL or failed for this paper.
    # A partial result deliberately leaves `references_checked` False so a later
    # run can replace it, but `_refs_targets` orders by paper id descending, so
    # the same unparseable papers resurface at the head of every batch and are
    # retried forever (devlog 076). Counting the attempts lets a full-library
    # run skip the ones that have already proved hopeless while keeping them
    # reachable through an explicit retry. Reset to 0 whenever a paper does
    # come back complete, so a run of server trouble doesn't retire papers that
    # were only ever failing because the server was down.
    references_attempts = peewee.IntegerField(default=0)


class Author(BaseModel):
    if TYPE_CHECKING:
        paper_id: int

    paper = peewee.ForeignKeyField(Paper, backref='authors_list', on_delete='CASCADE')
    name = peewee.TextField()
    order = peewee.IntegerField(default=0)


class PaperFile(BaseModel):
    if TYPE_CHECKING:
        paper_id: int

    paper = peewee.ForeignKeyField(Paper, backref='files', on_delete='CASCADE')
    path = peewee.TextField()
    hash = peewee.TextField(default='')
    status = peewee.TextField(default='pending')  # pending, processed, failed
    failure_reason = peewee.TextField(default='')  # free-form, e.g. ocr_failed|download_failed|encrypted
    zotero_key = peewee.TextField(default='')  # Zotero attachment key
    # Set when the Zotero attachment is in trash; cleared on restore.
    # Independent of the parent Paper's trashed_at (a user can trash a single
    # attachment without trashing the parent item).
    trashed_at = peewee.DateTimeField(null=True)


def live_file():
    """The files the pipeline works on: neither the file nor its paper is in
    the Zotero trash. Needs PaperFile and Paper in the query.

    Without it, `cli.py process` OCR'd trashed duplicates and put their OCR
    JSON on trashed Zotero items (2026-12-02: 6 of 19 "pending" files)."""
    return PaperFile.trashed_at.is_null() & Paper.trashed_at.is_null()


class PaperBiblio(BaseModel):
    """LLM-extracted bibliographic info. Non-destructive: separate from Paper."""
    if TYPE_CHECKING:
        paper_id: int

    paper = peewee.ForeignKeyField(Paper, backref='biblio_extractions', on_delete='CASCADE')
    file_hash = peewee.TextField(default='')   # PDF hash this extraction came from
    title = peewee.TextField(default='')
    authors_json = peewee.TextField(default='[]')
    year = peewee.IntegerField(null=True)
    journal = peewee.TextField(default='')
    volume = peewee.TextField(default='')      # journal volume
    issue = peewee.TextField(default='')       # journal issue/number
    pages = peewee.TextField(default='')       # page range, e.g. "123-145"
    doi = peewee.TextField(default='')
    abstract = peewee.TextField(default='')
    doc_type = peewee.TextField(default='unknown')
    language = peewee.TextField(default='')
    confidence = peewee.TextField(default='')
    needs_visual_review = peewee.BooleanField(default=False)
    notes = peewee.TextField(default='')
    source = peewee.TextField(default='')      # 'llm-haiku', 'llm-sonnet', etc.
    model_version = peewee.TextField(default='')
    extracted_at = peewee.DateTimeField(default=datetime.datetime.now)
    # P08 reflection policy status: extracted | needs_review | auto_committed | applied | rejected
    status = peewee.TextField(default='extracted')
    review_reason = peewee.TextField(default='')  # missing_title|low_confidence|... (see P08)


class PaperFolder(BaseModel):
    """Many-to-many: a Paper can belong to multiple Folders (Zotero collections)."""
    if TYPE_CHECKING:
        paper_id: int
        folder_id: int

    paper = peewee.ForeignKeyField(Paper, backref='paper_folders', on_delete='CASCADE')
    folder = peewee.ForeignKeyField(Folder, backref='paper_folders', on_delete='CASCADE')

    class Meta:
        indexes = (
            (('paper', 'folder'), True),  # unique together
        )


class Passage(BaseModel):
    if TYPE_CHECKING:
        paper_id: int

    paper = peewee.ForeignKeyField(Paper, backref='passages', on_delete='CASCADE')
    page = peewee.IntegerField()
    text = peewee.TextField()


class CitedWork(BaseModel):
    """P11 Phase 2 — a canonical external work: cited by ≥1 of our papers but
    NOT held in the library. Normalized/derived layer over Reference rows
    (rebuildable from them), so several references to the same external paper
    collapse into one node for the citation network.

    Held papers are never CitedWorks: a reference to a paper we own sets
    `Reference.resolved_paper` instead. `resolved_paper` and `resolved_work` are
    mutually exclusive — held wins (authoritative).
    """
    doi = peewee.TextField(default='')            # normalized; indexed
    title = peewee.TextField(default='')          # representative title
    title_key = peewee.TextField(default='')      # normalized fingerprint; indexed
    year = peewee.IntegerField(null=True)
    authors_json = peewee.TextField(default='[]')
    container = peewee.TextField(default='')
    first_surname = peewee.TextField(default='')  # blocking key for LLM merge pass
    cite_count = peewee.IntegerField(default=0)   # distinct citing held papers (denormalized)
    # Set once this work has been through the pass-2 LLM merge adjudication
    # (whether or not it was merged) so re-runs skip already-judged clusters.
    merge_checked = peewee.BooleanField(default=False)
    # Promotion: set when a held paper matching this work is later acquired —
    # its citations are repointed to that Paper and this row becomes a tombstone
    # (excluded from the active-node set, kept for traceability).
    merged_into_paper = peewee.ForeignKeyField(
        Paper, null=True, backref='absorbed_works', on_delete='SET NULL')
    created_at = peewee.DateTimeField(default=datetime.datetime.now)

    class Meta:
        indexes = (
            (('title_key',), False),
            (('doi',), False),
        )


class Reference(BaseModel):
    """A single bibliography entry parsed from a citing paper's references
    section (P11). Non-destructive derived layer — the OCR JSON remains the
    source of truth, so a Reference set can always be regenerated.

    held vs cited-only is NOT a separate flag: a reference resolved to a paper
    we own has `resolved_paper` set; an external (cited-only) reference resolves
    to a canonical `resolved_work` (CitedWork) instead. The two are mutually
    exclusive; both null means junk/unparseable.
    """
    if TYPE_CHECKING:
        citing_paper_id: int
        resolved_paper_id: int
        resolved_work_id: int

    citing_paper = peewee.ForeignKeyField(
        Paper, backref='references', on_delete='CASCADE')
    order_index = peewee.IntegerField(default=0)   # position / [n] in the bibliography
    raw_text = peewee.TextField()                   # original entry string — source of truth

    # parsed fields (LLM)
    authors_json = peewee.TextField(default='[]')   # [{"family","given"}, ...]
    year = peewee.IntegerField(null=True)
    title = peewee.TextField(default='')
    container = peewee.TextField(default='')        # journal / book title
    volume = peewee.TextField(default='')
    issue = peewee.TextField(default='')
    pages = peewee.TextField(default='')
    doi = peewee.TextField(default='')
    ref_type = peewee.TextField(default='unknown')  # article|book|chapter|thesis|report|unknown

    # resolution (filled by the resolve pass)
    resolved_paper = peewee.ForeignKeyField(
        Paper, null=True, backref='cited_by', on_delete='SET NULL')
    # external canonical node (Phase 2). Mutually exclusive with resolved_paper.
    resolved_work = peewee.ForeignKeyField(
        CitedWork, null=True, backref='citations', on_delete='SET NULL')
    # doi|title (→ held Paper) | work-doi|work-title|work-new (pass-1 → CitedWork)
    # | work-llm (pass-2 LLM merge) | none (junk)
    match_method = peewee.TextField(default='')
    match_score = peewee.FloatField(null=True)

    # provenance
    source = peewee.TextField(default='')           # 'llm-qwen'
    model_version = peewee.TextField(default='')    # 'qwen3-32b'
    parse_confidence = peewee.TextField(default='') # high|medium|low
    extracted_at = peewee.DateTimeField(default=datetime.datetime.now)


class Figure(BaseModel):
    """P16 — one printed figure or plate, assembled from OCR picture blocks.

    Coordinates are named for what they are relative to: `bbox_page_1000` is the
    page (each axis 0..1000, as in the OCR); a panel's `bbox_figure_1000` is this
    figure's own image. Mixing the two crops the wrong place without an error.

    Automatic paths fold rows (`dismissed`) and never delete them: a re-assembly
    that stops producing a figure may be a rule regression, and by then the row
    may carry a caption or panels someone has checked (fsis lost 95 that way).
    """
    if TYPE_CHECKING:
        paper_id: int
        paper_file_id: int

    paper = peewee.ForeignKeyField(Paper, backref='figures', on_delete='CASCADE')
    paper_file = peewee.ForeignKeyField(PaperFile, backref='figures', on_delete='CASCADE')
    file_hash = peewee.TextField()                   # which PDF edition — the server's PDF key too
    page = peewee.IntegerField()                     # 0-based, as OCR JSON pages[].page
    bbox_page_1000 = peewee.TextField()              # JSON [x0,y0,x1,y1], page-relative 0..1000
    blocks_json = peewee.TextField(default='[]')     # the OCR picture blocks merged into it
    assembly = peewee.TextField(default='single')    # single | plate_page_union | caption_group_union
    plate = peewee.IntegerField(null=True)           # plate number, printed or inferred
    plate_inferred = peewee.BooleanField(default=False)  # not printed on this page (previous/next page, bare PLATE)
    page_kind = peewee.TextField(default='body')     # body | plate | captioned_plate (own captions: not linked)
    name = peewee.TextField(default='')              # printed name, 'Fig. 3' / 'Plate II'
    kind = peewee.TextField(default='')              # ③: fossil_plate|map|chart|diagram|photo|mixed|other
    caption_hint = peewee.TextField(default='')      # ①: caption block found under it — a hint only
    label_hints_json = peewee.TextField(default='[]')  # ①: panel labels printed among the pieces
    uncertain_reasons_json = peewee.TextField(default='[]')  # ①: why the rule doubts this row (099) — the detect stage's input
    bbox_source = peewee.TextField(default='assembly')  # who set the box: assembly | detect | user
    assembled_at = peewee.DateTimeField(default=datetime.datetime.now)

    # ①′ re-judgement (a model shown the paper; client plan §2)
    detect_key = peewee.TextField(default='')        # file_hash|page|hint bbox|ocr_digest|prompt_version
    detect_attempts = peewee.IntegerField(default=0)
    detected_at = peewee.DateTimeField(null=True)
    detect_caption_json = peewee.TextField(default='{}')  # what detect read as the caption — a hint for ②, never `caption`

    # ② caption — printed text only. A description written from the picture never goes here.
    caption = peewee.TextField(default='')
    caption_source = peewee.TextField(default='')    # '' (not run) | same_page | explanation_page | none | user
    caption_page = peewee.IntegerField(null=True)
    caption_pages_json = peewee.TextField(default='[]')  # every page the caption was read from — one plate's explanation can span two
    continuation_of = peewee.ForeignKeyField('self', null=True, backref='continuations')  # one figure over several pages (fsis EC §4-3)
    link_key = peewee.TextField(default='')
    link_result_digest = peewee.TextField(default='')
    link_model = peewee.TextField(default='')
    link_prompt_version = peewee.TextField(default='')
    link_attempts = peewee.IntegerField(default=0)
    linked_at = peewee.DateTimeField(null=True)

    # ③ panel split
    panel_key = peewee.TextField(default='')         # the image's identity only: file_hash|page|bbox|dpi|prompt_version
    panel_entries_digest = peewee.TextField(default='')  # the entries the panels were matched to; differs from now → re-match, not re-split
    panel_result_digest = peewee.TextField(default='')
    panel_model = peewee.TextField(default='')
    panel_prompt_version = peewee.TextField(default='')
    is_compound = peewee.BooleanField(null=True)
    panel_notes_json = peewee.TextField(default='[]')
    panel_attempts = peewee.IntegerField(default=0)
    paneled_at = peewee.DateTimeField(null=True)

    # Protection. `user_confirmed` shields the whole row; the locks shield one
    # aspect, so a person can fix the box and still let captions and panels run.
    # Every automatic path asks `figure_store.protection()` — one judgement.
    user_confirmed = peewee.BooleanField(default=False)  # touched by a person: automatic paths leave it
    bbox_locked = peewee.BooleanField(default=False)     # re-assembly and detect keep their hands off the box
    caption_locked = peewee.BooleanField(default=False)  # the caption stage does not overwrite caption/entries
    panels_locked = peewee.BooleanField(default=False)   # the panel stage does not overwrite panels
    dismissed = peewee.BooleanField(default=False)
    dismissed_by = peewee.TextField(default='')      # '' | 'reassembly' | 'user' | 'detect'

    class Meta:
        indexes = (
            (('paper_file', 'page'), False),
            (('file_hash',), False),
        )

    # The core stages read a figure's entries and panels through these, so the
    # same judgement runs on the server's Django rows (which define them too).
    def ordered_entries(self) -> list['FigureEntry']:
        return list(FigureEntry.select().where(FigureEntry.figure == self.id).order_by(FigureEntry.order))

    def ordered_panels(self) -> list['FigurePanel']:
        return list(FigurePanel.select().where(FigurePanel.figure == self.id).order_by(FigurePanel.order))


class FigureEntry(BaseModel):
    """P16 ② — one item of a figure's caption, split per panel."""
    if TYPE_CHECKING:
        figure_id: int

    figure = peewee.ForeignKeyField(Figure, backref='entries', on_delete='CASCADE')
    order = peewee.IntegerField()
    label = peewee.TextField(default='')             # '1', '2a', 'A' — normalised
    printed_label = peewee.TextField(default='')     # as printed; differs from `label` only after a person's correction
    label_status = peewee.TextField(default='')      # '' | printed | inferred | user_editorial_correction (fsis DG §4-6)
    specimen_number = peewee.TextField(default='')   # 'YSUG 00287' when the caption names one — a seed for entity linking
    description = peewee.TextField(default='')

    class Meta:
        indexes = ((('figure', 'order'), True),)


class FigurePanel(BaseModel):
    """P16 ③ — one panel cut from a figure image."""
    if TYPE_CHECKING:
        figure_id: int

    figure = peewee.ForeignKeyField(Figure, backref='panels', on_delete='CASCADE')
    order = peewee.IntegerField()
    label = peewee.TextField(default='')             # printed label, '' when unlabelled
    bbox_figure_1000 = peewee.TextField()            # JSON [x0,y0,x1,y1], figure-image-relative 0..1000
    entry_orders_json = peewee.TextField(default='[]')
    confidence = peewee.TextField(default='')        # the model's own judgement; never an approval
    annotation = peewee.BooleanField(default=False)  # a legend/key mark, not a panel — kept, but not counted (fsis DG §4-5)

    class Meta:
        indexes = ((('figure', 'order'), True),)
