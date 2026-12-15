#!/bin/bash
# review_backfill.sh — review the OCR of documents that have their text already, one at a
# time: send one, wait until its corrections are in, then the next (devlog 149).
# Installed as /srv/pmserver/bin/review_backfill.sh. New PDFs are not its business: the
# worker sends those by itself.
#
#   start   setsid nohup /srv/pmserver/bin/review_backfill.sh >> /data/pmserver/logs/review_backfill.log 2>&1 &
#   stop    touch /srv/pmserver/review_backfill.stop     (after the document in hand; remove it to start again)
#
# Short documents first: the wrapper screens one document at a time, so a new PDF waits
# for at most the one in hand. Where it stands is in the DB (a document with a review run
# is done with), so it can be stopped and started at any time. A document that fails 3
# times goes to review_backfill.skip and is left alone.
set -u
cd "$(dirname "$0")/.."
stop=review_backfill.stop skip=review_backfill.skip
max_pages="${MAX_PAGES:-100000}"
exec 9> review_backfill.lock; flock -n 9 || { echo "already running"; exit 1; }
touch "$skip"
manage() { docker exec -i -u app -w /app/backend pmserver-web-1 python manage.py "$@"; }
say() { echo "$(date '+%F %T') $*"; }

next() {   # "NEXT <id> <pages> <left>", "NONE", or nothing when the server is away
    manage shell -v0 -c "
from django.db.models import F
from library.models import Document
from pipeline.models import StageRun
S = StageRun.objects
busy = S.filter(stage__in=('info', 'refs', 'figs'), state__in=('pending', 'submitted')).values('document_id')
left = (Document.objects.filter(ocr_state='done', page_count__lte=$max_pages)
        .exclude(pk__in=S.filter(stage='review').values('document_id'))
        .exclude(pk__in=[$(paste -sd, "$skip")]))
doc = left.exclude(pk__in=busy).order_by('page_count', 'pk').first()
print(f'NEXT {doc.pk} {doc.page_count} {left.count()}' if doc else 'BUSY' if left.exists() else 'NONE')
" 2>/dev/null | grep -E '^(NEXT|NONE|BUSY)'
}

fails=0 last=
while [ ! -e "$stop" ]; do
    if [ -e maintenance-deploy.flag ]; then sleep 60; continue; fi
    read -r what id pages left <<< "$(next)"
    case "$what" in
        NONE) say "nothing left (skipped: $(paste -sd, "$skip"))"; exit 0 ;;
        NEXT) ;;
        *) sleep 120; continue ;;
    esac
    [ "$id" = "$last" ] || fails=0
    last=$id began=$SECONDS
    out=$(manage review_ocr --docs "$id" --priority backfill --execute --timeout 43200 2>&1)
    if grep -q '^  written:' <<< "$out"; then
        say "doc $id: $pages pages, $((SECONDS - began))s, $(sed -n "s/^doc $id ([0-9a-f]*): //p" <<< "$out") | $((left - 1)) left"
        # The list is in the document's JSON too; 12,000 files of it are no use.
        list=$(sed -n 's/^  list: //p' <<< "$out")
        case "$list" in */review_"$id"_*.tsv) docker exec -u app pmserver-web-1 rm -f -- "$list" ;; esac
        continue
    fi
    say "doc $id: NOT DONE: $(tail -n 1 <<< "$out" | cut -c1-300)"
    # Only an answer about this document counts against it, not a wrapper or a server that is away.
    if grep -qE '^CommandError: doc [0-9]+: ' <<< "$out" && ! grep -q ' is still ' <<< "$out"; then
        fails=$((fails + 1))
        if [ $fails -ge 3 ]; then echo "$id" >> "$skip"; say "doc $id: skipped"; fi
    fi
    sleep 120
done
say "stopped ($stop)"
