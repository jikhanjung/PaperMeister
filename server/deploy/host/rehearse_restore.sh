#!/bin/sh
# Weekly: restore the newest hourly copy for real, into a scratch database that is checked
# and dropped again (manage.py restore_db; PostgreSQL only). Installed as
# /srv/pmserver/bin/rehearse_restore.sh; cron: crontab.PaperMeister. /healthz watches its age.
set -eu
cd "$(dirname "$0")/.."
exec docker compose run --rm -T web python manage.py restore_db "$@"
