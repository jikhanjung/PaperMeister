"""API v1 — S1: who am I, blobs (lookup / PUT by hash), one-off uploads, documents.

Every path needs a user (library.auth); /healthz is outside the API.
"""
import gzip
import io
import json

from django.db.models import Prefetch
from django.http import FileResponse
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from pipeline.models import StageRun
from pipeline.ocr_stage import enqueue
from pmserver.version import __version__

from . import downloads, results
from .blobs import CHUNK, BlobError, is_sha256, store
from .display import format_creators
from .documents import add_upload, document_for
from .models import Collection, Document, Item, ItemFile, Source, Stage
from .queries import ALL, MINE, SCOPES, my_item_files, visible_documents
from .search import search
from .snapshot import SnapshotError, attach_waiting_files, missing_files
from .snapshot import apply as apply_snapshot

#: Refusals by kind; the body says which: {"error": code, "detail": ...}.
BLOB_STATUS = {'too_large': 413, 'not_pdf': 415, 'empty': 400, 'hash_mismatch': 400}

LOOKUP_MAX = 5000


def drain(stream) -> None:
    while stream is not None and stream.read(CHUNK):
        pass


def blob_refused(exc: BlobError) -> Response:
    return Response({'error': exc.code, 'detail': str(exc)}, status=BLOB_STATUS.get(exc.code, 400))


# ── serializers ──────────────────────────────────────────────────────────────

class MyItemSerializer(serializers.Serializer):
    def to_representation(self, f: ItemFile):
        item = f.item
        return {
            'source': {'id': item.source_id, 'kind': item.source.kind, 'name': item.source.name},
            'item_key': item.key, 'file_key': f.key, 'filename': f.filename,
            'title': item.title, 'authors': format_creators(item.creators_json),
            'year': item.year, 'journal': item.journal, 'doi': item.doi,
            'live': not item.trashed and item.removed_at is None,
        }


class DocumentSerializer(serializers.ModelSerializer):
    stages = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = ['sha256', 'md5', 'size', 'page_count', 'encrypted', 'created_at',
                  'title', 'authors', 'year', 'journal', 'doi', 'display_source', 'stages']

    def get_stages(self, doc):
        return {'ocr': doc.ocr_state, 'info': doc.info_state, 'refs': doc.refs_state, 'figs': doc.figs_state}

    def to_representation(self, doc):
        data = super().to_representation(doc)
        mine = getattr(doc, 'my_files', None)
        if mine is not None:
            data['my_items'] = MyItemSerializer(mine, many=True).data
        return data


# ── views ────────────────────────────────────────────────────────────────────

class MeView(APIView):
    def get(self, request):
        user = request.user
        return Response({
            'id': user.username, 'name': user.get_full_name(), 'is_admin': user.is_staff,
            'server_version': __version__,
            'sources': [{'id': s.id, 'kind': s.kind, 'name': s.name, 'external_id': s.external_id,
                         'last_snapshot_at': s.last_snapshot_at}
                        for s in user.sources.order_by('id')],
        })


class SyncClientView(APIView):
    """The newest PaperMeister Sync for Windows here: {"version", "name", "size", "sha256"},
    or {"version": null}. The client asks, and offers itself as an update."""

    def get(self, request):
        return Response(downloads.newest_installer() or {'version': None})


class SyncClientInstallerView(APIView):
    """Its installer's bytes. By version, so a newer one put here meanwhile is not what comes."""

    def get(self, request, version: str):
        name = f'PaperMeisterSync_v{version}_Setup.exe'
        path = downloads.downloads_dir() / name
        if not downloads.WINDOWS_FILES['installer'].fullmatch(name) or not path.is_file():
            return Response({'error': 'not_found', 'detail': 'no such version here'}, status=404)
        return FileResponse(path.open('rb'), as_attachment=True, filename=name)


class BlobLookupView(APIView):
    """{"sha256": [...], "md5": [...]} → which of them the server already has."""

    parser_classes = [JSONParser]

    def post(self, request):
        shas = request.data.get('sha256') or []
        md5s = request.data.get('md5') or []
        if not isinstance(shas, list) or not isinstance(md5s, list) or len(shas) + len(md5s) > LOOKUP_MAX:
            return Response({'error': 'bad_request', 'detail': f'lists of at most {LOOKUP_MAX} hashes'},
                            status=400)
        shas = [s.lower() for s in shas if isinstance(s, str)]
        md5s = [s.lower() for s in md5s if isinstance(s, str)]
        have_sha = set(Document.objects.filter(sha256__in=shas).values_list('sha256', flat=True))
        by_md5 = dict(Document.objects.filter(md5__in=md5s).values_list('md5', 'sha256'))
        return Response({'sha256': sorted(have_sha), 'md5': by_md5})


class BlobView(APIView):
    """PUT the PDF's bytes as the body. The server hashes them again and keeps them
    only if they hash to the sha256 in the path: 201 new, 200 already here.
    It records no ownership — that comes from a snapshot (S2) or an upload."""

    parser_classes = []

    def put(self, request, sha256: str):
        sha256 = sha256.lower()
        if not is_sha256(sha256):
            return Response({'error': 'bad_hash', 'detail': 'not a sha256 hex digest'}, status=400)
        if Document.objects.filter(sha256=sha256).exists():
            # Already here. Drain what was sent, a chunk at a time (a merged volume
            # is hundreds of MB); a client that looked it up first sends nothing.
            drain(request.stream)
            # A snapshot may have named these bytes by md5 only, after they arrived.
            attach_waiting_files(Document.objects.get(sha256=sha256))
            return Response({'sha256': sha256, 'created': False}, status=200)
        stream = request.stream
        if stream is None:
            return Response({'error': 'empty', 'detail': 'no bytes received'}, status=400)
        try:
            stored = store(stream, expect_sha256=sha256)
        except BlobError as exc:
            return blob_refused(exc)
        doc, created = document_for(stored, request.user)
        return Response({'sha256': doc.sha256, 'created': created,
                         'document': DocumentSerializer(doc).data},
                        status=201 if created else 200)


class UploadView(APIView):
    """A one-off upload (multipart: `file`, optional `collection`). The PDF becomes an
    item in the uploader's upload source."""

    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        upload = request.FILES.get('file')
        if upload is None:
            return Response({'error': 'no_file', 'detail': 'send the PDF as the "file" field'}, status=400)
        collection = (request.data.get('collection') or '').strip()[:255]
        try:
            stored = store(upload)
        except BlobError as exc:
            return blob_refused(exc)
        doc, created = document_for(stored, request.user, priority=StageRun.UPLOAD)
        if doc.ocr_state != Stage.DONE:
            enqueue(doc, StageRun.UPLOAD)     # an old document a person wants now: to the front
        item = add_upload(request.user, doc, upload.name or 'upload.pdf', collection)
        doc.refresh_from_db()
        return Response({'sha256': doc.sha256, 'created': created, 'item_key': item.key,
                         'document': DocumentSerializer(doc).data},
                        status=201 if created else 200)


class DocumentPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 500


def _with_my_files(qs, user):
    mine = (ItemFile.objects.filter(item__source__user=user, item__trashed=False, item__removed_at__isnull=True)
            .select_related('item', 'item__source').order_by('item__created_at', 'id'))
    return qs.prefetch_related(Prefetch('item_files', queryset=mine, to_attr='my_files'))


class DocumentListView(APIView):
    def get(self, request):
        scope = request.query_params.get('scope', ALL)
        if scope not in SCOPES:
            return Response({'error': 'bad_scope', 'detail': f'scope is one of {", ".join(SCOPES)}'}, status=400)
        qs = visible_documents(request.user, scope)
        if scope == MINE:
            qs = _with_my_files(qs, request.user)
        paginator = DocumentPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(DocumentSerializer(page, many=True).data)


class DocumentDetailView(APIView):
    def get(self, request, sha256: str):
        # Same reach as the "all" list, for the admin too: the API takes an ID alone,
        # so the admin's wider reach (documents no list holds) is the web's, behind its password.
        base = visible_documents(request.user, ALL)
        doc = base.filter(sha256=sha256.lower()).first()
        if doc is None:
            return Response({'error': 'not_found'}, status=404)
        doc.my_files = list(my_item_files(request.user, doc))
        data = DocumentSerializer(doc).data
        info = doc.info_extractions.order_by('-extracted_at', '-id').first()
        data['info'] = None if info is None else {   # the newest Info extraction, as read (DOI unguarded)
            f: getattr(info, f) for f in ('title', 'authors_json', 'year', 'journal', 'volume', 'issue', 'pages',
                                          'doi', 'abstract', 'doc_type', 'language', 'confidence', 'source',
                                          'model_version', 'origin', 'extracted_at')}
        return Response(data)


class SearchView(APIView):
    """GET ?q=…[&scope=all|mine][&collection=<id>][&limit=50] — documents, best first,
    with up to five snippets each (matches between ** **)."""

    def get(self, request):
        p = request.query_params
        scope = p.get('scope', ALL)
        if scope not in SCOPES:
            return Response({'error': 'bad_scope', 'detail': f'scope is one of {", ".join(SCOPES)}'}, status=400)
        try:
            limit = max(1, min(int(p.get('limit', 50)), 500))
        except ValueError:
            return Response({'error': 'bad_limit'}, status=400)
        collection = None
        if p.get('collection'):
            collection = Collection.objects.filter(pk=p.get('collection') if p.get('collection').isdigit() else 0,
                                                   source__user=request.user).first()
            if collection is None:
                return Response({'error': 'not_found', 'detail': 'no such collection of yours'}, status=404)
        results = search(request.user, p.get('q', ''), scope=scope, collection=collection, limit=limit)
        return Response({'query': p.get('q', ''), 'count': len(results), 'results': [
            {'document': DocumentSerializer(r['document']).data, 'matches': r['matches']} for r in results]})


# ── sources and sync (S2) ────────────────────────────────────────────────────

#: Sync protocol versions this server takes; the client sends X-PMSync-Version.
#: 2: a snapshot may be partial (library.snapshot). A version-1 client never sends one.
SYNC_PROTOCOLS = (1, 2)
#: A whole library's snapshot is a few MB gzipped (11k items); these bound a bad one.
SNAPSHOT_MAX_BYTES = 64 * 1024 * 1024
SNAPSHOT_MAX_JSON = 512 * 1024 * 1024


def source_json(s: Source) -> dict:
    return {'id': s.id, 'kind': s.kind, 'name': s.name, 'external_id': s.external_id,
            'source_version': s.source_version, 'last_snapshot_at': s.last_snapshot_at}


def my_source(request, source_id: int) -> Source | None:
    return Source.objects.filter(pk=source_id, user=request.user).first()


class SourceListView(APIView):
    """GET my sources; POST {"kind": "zotero"|"directory", "name", "external_id"} to
    register one. Registering the same (kind, external_id) again returns it (200)."""

    parser_classes = [JSONParser]

    def get(self, request):
        return Response([source_json(s) for s in request.user.sources.order_by('id')])

    def post(self, request):
        kind = request.data.get('kind')
        name = (request.data.get('name') or '').strip()[:255]
        external_id = (request.data.get('external_id') or '').strip()[:255]
        if kind not in (Source.ZOTERO, Source.DIRECTORY):
            return Response({'error': 'bad_kind', 'detail': 'kind is zotero or directory'}, status=400)
        if not name or not external_id:
            return Response({'error': 'bad_request', 'detail': 'name and external_id are required'}, status=400)
        source, created = Source.objects.get_or_create(
            user=request.user, kind=kind, external_id=external_id, defaults={'name': name})
        if not created and source.name != name:
            source.name = name
            source.save(update_fields=['name'])
        return Response(source_json(source), status=201 if created else 200)


class SnapshotView(APIView):
    """PUT the source's whole snapshot (JSON, gzip allowed). One transaction; the
    answer is a summary plus the files whose bytes the server still lacks."""

    parser_classes = []

    def put(self, request, source_id: int):
        version = request.headers.get('X-PMSync-Version', '')
        if not version.isdigit() or int(version) not in SYNC_PROTOCOLS:
            return Response({'error': 'sync_version',
                             'detail': f'this server takes sync protocol {", ".join(map(str, SYNC_PROTOCOLS))}; '
                                       'update PaperMeister Sync',
                             'accepted': list(SYNC_PROTOCOLS)}, status=426)
        source = my_source(request, source_id)
        if source is None:
            return Response({'error': 'not_found'}, status=404)
        if source.kind in (Source.UPLOAD, Source.SERVER):
            return Response({'error': 'bad_source', 'detail': 'uploads and server collections are not synced'},
                            status=400)
        try:
            payload = read_json_body(request)
            summary = apply_snapshot(source, payload)
        except SnapshotError as exc:
            return Response({'error': exc.code, 'detail': str(exc), **exc.extra}, status=exc.status)
        return Response(summary)


class ResultsWantedView(APIView):
    """{"sha256": [...]} (at most 5000) → {"wanted": {sha256: [stage, …]}}: the stages
    of the caller's own documents this server would take a desktop's results for
    (library.results)."""

    parser_classes = [JSONParser]

    def post(self, request):
        hashes = request.data.get('sha256') if isinstance(request.data, dict) else None
        if (not isinstance(hashes, list) or len(hashes) > results.WANTED_MAX
                or not all(isinstance(h, str) for h in hashes)):
            return Response({'error': 'bad_request', 'detail': f'sha256: a list of at most {results.WANTED_MAX} '
                                                               'hashes'}, status=400)
        return Response({'wanted': results.wanted(request.user, [h.lower() for h in hashes])})


class DocumentResultsView(APIView):
    """PUT one document's results a desktop made (JSON, gzip allowed):
    {"ocr": {OCR JSON}, "info": [rows], "refs": {"checked", "attempts", "rows"},
    "figs": {"figures", "entries", "panels"}} — any of them. The answer says per stage
    'saved', 'kept' (this server has or is making its own) or 'rejected: …'."""

    parser_classes = []

    def put(self, request, sha256: str):
        doc = visible_documents(request.user, MINE).filter(sha256=sha256.lower()).first()
        if doc is None:
            return Response({'error': 'not_found'}, status=404)
        try:
            return Response(results.apply(doc, read_json_body(request)))
        except SnapshotError as exc:
            return Response({'error': exc.code, 'detail': str(exc)}, status=exc.status)
        except results.ResultsError as exc:
            return Response({'error': 'bad_results', 'detail': str(exc)}, status=400)


def read_json_body(request):
    stream = request.stream
    raw = stream.read(SNAPSHOT_MAX_BYTES + 1) if stream is not None else b''
    if len(raw) > SNAPSHOT_MAX_BYTES:
        raise SnapshotError('too_large', f'snapshot over {SNAPSHOT_MAX_BYTES} bytes', status=413)
    if request.headers.get('Content-Encoding', '').lower() == 'gzip':
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                raw = gz.read(SNAPSHOT_MAX_JSON + 1)
        except OSError as exc:
            raise SnapshotError('bad_snapshot', f'not gzip: {exc}') from exc
        if len(raw) > SNAPSHOT_MAX_JSON:
            raise SnapshotError('too_large', 'snapshot too large once unpacked', status=413)
    try:
        return json.loads(raw or b'null')
    except ValueError as exc:
        raise SnapshotError('bad_snapshot', f'not JSON: {exc}') from exc


class SourceStatusView(APIView):
    """Counts for one of my sources. Stage progress joins in S3."""

    def get(self, request, source_id: int):
        source = my_source(request, source_id)
        if source is None:
            return Response({'error': 'not_found'}, status=404)
        items = Item.objects.filter(source=source).live()
        files = ItemFile.objects.filter(item__in=items)
        return Response({**source_json(source),
                         'items': items.count(),
                         'collections': Collection.objects.filter(source=source, removed_at=None).count(),
                         'files': files.count(), 'files_on_server': files.exclude(document=None).count(),
                         'missing': missing_files(source)})


class CollectionListView(APIView):
    """GET ?source=<id>: my collection tree, flat (each with its parent's key)."""

    def get(self, request):
        source_id = request.query_params.get('source', '')
        if not source_id.isdigit() or (source := my_source(request, int(source_id))) is None:
            return Response({'error': 'not_found', 'detail': 'source=<one of my source ids>'}, status=404)
        rows = (Collection.objects.filter(source=source, removed_at=None)
                .select_related('parent').order_by('name'))
        return Response([{'id': c.pk, 'key': c.key, 'name': c.name, 'parent': c.parent.key if c.parent else None,
                          'items': c.items.live().count()} for c in rows])


class DocumentReferencesView(APIView):
    """GET /documents/{sha256}/references — what it cites (resolved to a document on
    the server where found) and which documents on the server cite it."""

    def get(self, request, sha256: str):
        base = visible_documents(request.user, ALL)
        doc = base.filter(sha256=sha256.lower()).first()
        if doc is None:
            return Response({'error': 'not_found'}, status=404)
        from .pages import refs_page
        page = refs_page(request, doc)

        def ref(d, linked):
            return {'sha256': d.sha256, 'title': d.title, 'year': d.year} if d is not None and linked else None
        return Response({
            'state': doc.refs_state,
            'cites': [{k: c[k] for k in ('n', 'authors', 'year', 'title', 'where', 'doi', 'raw', 'method', 'score')}
                      | {'document': ref(c['document'], c['linked'])} for c in page['cites']],
            'cited_by': [ref(c['document'], True) for c in page['cited_by'] if c['linked']],
        })


class DocumentFiguresView(APIView):
    """GET /documents/{sha256}/figures — the figures (S8): page, box, name, caption,
    entries, and panels (figure-image boxes, with the entry orders each shows)."""

    def get(self, request, sha256: str):
        base = visible_documents(request.user, ALL)
        doc = base.filter(sha256=sha256.lower()).first()
        if doc is None:
            return Response({'error': 'not_found'}, status=404)
        from . import figure_rows
        figures = []
        for fig in figure_rows.shown(doc):
            v = figure_rows.view(fig)
            for p in v['panels']:
                del p['style'], p['entries_attr']
            figures.append(v)
        return Response({'state': doc.figs_state, 'figures': figures})
