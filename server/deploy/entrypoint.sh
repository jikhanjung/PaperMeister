#!/bin/sh
# PaperMeister Server entrypoint.
#
#   web     migrate, then gunicorn on :8000
#   worker  wait until web has applied the migrations, then the pipeline worker
#   assistant  the same wait, then the web chat's turn runner (claude -p / codex exec)
#   other   run it as the service user (e.g. `python manage.py adduser kim`)
#
# Starts as root only to check the mounts and fix ownership, then drops to the
# owner of the DB mount (or APP_RUN_UID), so files written by the container and by
# the host stay with the same user. Nothing runs as root after that.
set -eu
umask 002

role="${1:-web}"

same_fs_as_image() { [ "$(stat -c %d "$1")" = "$(stat -c %d /app)" ]; }

# The empty-directory trap: without its mount, /app/hostdb is an empty directory in
# the image; Django would create a fresh database there and /healthz would still
# say ok. Refuse instead. (Paths elsewhere, e.g. the build smoke's /tmp, are not
# checked — that is a deliberate choice of the caller.)
require_mount() {   # $1 = configured path, $2 = the mount it must live in
    case "$1" in
        "$2"|"$2"/*)
            if [ ! -d "$2" ] || same_fs_as_image "$2"; then
                echo "entrypoint: $2 is not mounted — refusing to start on a throwaway copy inside the container" >&2
                exit 64
            fi ;;
    esac
}
require_mount "$DATABASE_PATH" /app/hostdb
require_mount "$PMSERVER_DATA_DIR" /app/data

db_dir=$(dirname "$DATABASE_PATH")
uid="${APP_RUN_UID:-}"
gid="${APP_RUN_GID:-}"
if [ -z "$uid" ]; then
    case "$DATABASE_PATH" in
        /app/hostdb/*) uid=$(stat -c %u /app/hostdb); gid=$(stat -c %g /app/hostdb) ;;
        *) uid=1000; gid=1000 ;;
    esac
fi
: "${gid:=$uid}"
if [ "$uid" = 0 ]; then
    echo "entrypoint: the DB mount is owned by root — chown it to the service user on the host, or set APP_RUN_UID" >&2
    exit 64
fi

# Directories the service writes, and self-healing ownership: files left by a
# root `docker exec` would otherwise break the first write as the service user.
mkdir -p "$db_dir" "$PMSERVER_DATA_DIR" "$PAPERMEISTER_DATA_DIR/logs"
find "$db_dir" "$PMSERVER_DATA_DIR" "$PAPERMEISTER_DATA_DIR" \! -uid "$uid" -exec chown "$uid:$gid" {} + 2>/dev/null || true

as_service() { gosu "$uid:$gid" env HOME=/tmp "$@"; }

case "$role" in
    web)
        as_service python manage.py migrate --noinput
        # The timeout covers a whole upload: nginx passes the bytes on as they come, and a sync
        # worker that is still reading them at the limit is killed. 1 GB in 900 s is 1.2 MB/s.
        exec gosu "$uid:$gid" env HOME=/tmp \
            gunicorn pmserver.wsgi:application --bind 0.0.0.0:8000 \
            --workers "${GUNICORN_WORKERS:-3}" --timeout "${GUNICORN_TIMEOUT:-900}" \
            --access-logfile - --no-control-socket
        ;;
    worker|assistant)
        # Only web migrates; two containers migrating one SQLite file at once is
        # how databases get corrupted.
        until as_service python manage.py migrate --check >/dev/null 2>&1; do
            echo "entrypoint: waiting for web to apply migrations"
            sleep 5
        done
        if [ "$role" = worker ]; then
            exec gosu "$uid:$gid" env HOME=/tmp python manage.py pipeline_worker
        fi
        # Codex keeps its ChatGPT login (auth.json, refreshed in place) on the data
        # mount, so it survives a new container. Claude Code reads its login from
        # CLAUDE_CODE_OAUTH_TOKEN (`claude setup-token`) and keeps nothing.
        : "${CODEX_HOME:=$PMSERVER_DATA_DIR/assistant/codex}"
        mkdir -p "$CODEX_HOME"
        chown "$uid:$gid" "$CODEX_HOME" "$(dirname "$CODEX_HOME")"
        exec gosu "$uid:$gid" env HOME=/tmp CODEX_HOME="$CODEX_HOME" python manage.py assistant_worker
        ;;
    *)
        exec gosu "$uid:$gid" env HOME=/tmp "$@"
        ;;
esac
