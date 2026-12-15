"""Correct a document's OCR words against its PDF's own text layer
(`papermeister.textlayer_fix`). For publisher PDFs whose text layer is the printed
text: Treatise Part O (docs 8766, 10809) was the first. Dry run by default.

Writes `textlayer_<doc>_<ts>.tsv` (every change, with context) under the data dir.
Fixes are planned again on their own result, up to three passes. --from-original
starts from the oldest `.pre-textlayer-*` backup, so a better planner replaces an
earlier run rather than adding to it; pages are reported against the current text.
With --execute it also keeps the old OCR JSON beside the new one
(`<sha>.json.pre-textlayer-<ts>`), writes the corrected JSON, and rebuilds the
document's passages from it, split the same way the OCR stage does. No stage is
re-run: figures, info and references keep what they have, and the Figures stage is held
to the old text, so a later reopening does not assemble and ask again (also done when
there is nothing left to correct, for documents corrected before the hold existed).
The search index follows the passages by trigger.

Hand corrections in `papermeister/textlayer_manual.json` (per PDF hash) are made after
the planner, on both sides.

The desktop does the same with `scripts/fix_ocr_textlayer.py` (and pushes the JSON to
Zotero); the two use one planner, so they make the same changes to the same OCR.

Run it as the app user (`docker exec -u app …`). Run as root on 12-15, it left the
two JSON files root-owned 0600 and every MCP read of those documents failed with 500
until they were chowned back."""
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from library import blobs
from library.models import Document
from papermeister import textlayer_fix
from pipeline import figs_stage, ocr_stage


class Command(BaseCommand):
    help = "Correct OCR words against the PDF's own text layer."

    def add_arguments(self, parser):
        parser.add_argument('--docs', required=True, help='comma-separated document ids')
        parser.add_argument('--execute', action='store_true')
        parser.add_argument('--from-original', action='store_true',
                            help='start from the OCR as it was before the first fix (.pre-textlayer-*), '
                                 'so a better planner replaces the earlier run instead of adding to it')

    def handle(self, *args, docs='', execute=False, from_original=False, **opts):
        if execute and hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise CommandError('run as the app user (docker exec -u app …): '
                               'files written as root are unreadable to the server')
        stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
        for doc_id in [int(d) for d in docs.split(',') if d.strip()]:
            doc = Document.objects.filter(pk=doc_id).first()
            if doc is None:
                raise CommandError(f'no document {doc_id}')
            json_path = blobs.ocr_json_path(doc.sha256)
            if not json_path.exists():
                raise CommandError(f'doc {doc_id}: no OCR JSON')
            source = json_path
            if from_original:
                found = textlayer_fix.original_backup(str(json_path))
                if found is None:
                    raise CommandError(f'doc {doc_id}: no .pre-textlayer-* backup to start from')
                source = Path(found)
            current = json.loads(json_path.read_text(encoding='utf-8'))
            raw = json.loads(source.read_text(encoding='utf-8'))
            stats: Counter = Counter()
            layer = textlayer_fix.layer_pages(str(blobs.blob_path(doc.sha256)))
            fixed, fixes, tsv = textlayer_fix.fix_raw(raw, layer, stats)
            fixed, manual, rows = textlayer_fix.apply_manual(fixed, textlayer_fix.manual_edits(doc.sha256), stats)
            fixes, tsv = fixes + manual, tsv + rows
            pages = sorted({p['page'] + 1 for p, q in zip(current['pages'], fixed['pages'], strict=True) if p != q})

            out = settings.PMSERVER_DATA_DIR / f'textlayer_{doc_id}_{stamp}.tsv'
            with open(out, 'w', encoding='utf-8') as f:
                f.write('\t'.join(textlayer_fix.TSV_HEADER) + '\n')
                for row in tsv:
                    f.write('\t'.join(map(str, row)) + '\n')
            pairs = Counter((f.old, f.new) for f in fixes)
            self.stdout.write(f'doc {doc_id} ({doc.sha256[:12]}): {len(fixes)} words from {source.name[-40:]}; '
                              f'{len(pages)} pages differ from the current text '
                              f'{dict(stats)}')
            self.stdout.write('  ' + ', '.join(f'{o}→{n} {k}' for (o, n), k in pairs.most_common(12)))
            self.stdout.write(f'  list: {out}')
            if not execute:
                continue
            if not pages:
                if figs_stage.hold_text(doc, current):
                    self.stdout.write('  figures held to the text they were made from')
                continue
            n = ocr_stage.correct_text(doc, fixed, backup=f'pre-textlayer-{stamp}')
            self.stdout.write(f'  written: {n} passages; pages changed: {pages}')
        if not execute:
            self.stdout.write('dry run (--execute to write)')
