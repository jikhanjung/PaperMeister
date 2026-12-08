#!/bin/sh
# Hourly verified DB copy, taken inside a throwaway web container (the DB is only
# opened from inside — .guides/web/data-safety.md §14). Installed as
# /srv/pmserver/bin/backup_hourly.sh; cron: crontab.PaperMeister.
# Extra arguments go to `manage.py backup_db` (e.g. --kind manual --note before-x).
set -eu
cd "$(dirname "$0")/.."
exec docker compose run --rm -T web python manage.py backup_db "$@"
