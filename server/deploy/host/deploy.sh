#!/bin/sh
# deploy.sh X.Y.Z — put an image that build.sh made into service.
# Installed as /srv/pmserver/bin/deploy.sh. (.guides/web/deployment.md §5, §9)
#
#   1. preflight   the image exists here; the server answers now
#   2. backup      a verified pre-deploy copy, with the running version (keeps 20).
#                  The worker is stopped first: SQLite's online backup starts over
#                  whenever another connection writes, and a busy worker (figure
#                  results about once a minute) kept a 3.4 GB copy looping for 10+
#                  minutes (0.22.2). up -d starts it again; if the backup fails it
#                  is started again here.
#   3. deploy      maintenance-deploy.flag up (nginx → 503 page; removed on exit),
#                  IMAGE_TAG in .env only (nothing else in .env is rewritten), up -d
#   4. smoke       /healthz: the new version on both roles, the DB answers, no
#                  integrity flag — up to 90 s
#
# Rollback: deploy.sh <previous version>. A version whose migrations changed the
# schema needs its pre-deploy copy put back instead (server/README.md).
set -eu
cd "$(dirname "$0")/.."
v="${1:?usage: deploy.sh X.Y.Z}"
image="honestjung/papermeister-server:$v"
port=$(sed -n 's/^PORT=//p' .env); port="${port:-8010}"
prev=$(sed -n 's/^IMAGE_TAG=//p' .env)
health() { curl -fsS --max-time 10 "http://127.0.0.1:$port/healthz" 2>/dev/null || true; }

docker image inspect "$image" >/dev/null 2>&1 || { echo "deploy: no image $image here — run build.sh first" >&2; exit 1; }
[ "$v" != "$prev" ] || echo "deploy: $v is already the configured version — restarting it"
echo "deploy: $prev -> $v  (now: $(health | cut -c1-120))"

docker compose stop worker    # finishes its current pass (stop_grace_period 30s)
if ! bin/backup_hourly.sh --kind pre_deploy --note "before-$v"; then
    echo "deploy: pre-deploy backup FAILED — not deploying" >&2
    docker compose start worker
    exit 1
fi

# While the containers change, nginx shows the maintenance page (503) instead of a bare 502.
# Only this short flag is ours; maintenance.flag (planned, by hand) is left alone.
flag=maintenance-deploy.flag
touch "$flag"; trap 'rm -f "$flag"' EXIT INT TERM

sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$v/" .env
docker compose up -d

i=0
while [ $i -lt 45 ]; do
    body=$(health)
    if printf '%s' "$body" | python3 -c '
import json, sys
b = json.load(sys.stdin); v = sys.argv[1]
ok = b.get("version") == v and b.get("db") == "ok" and b.get("worker", {}).get("version") == v \
     and "integrity_fail_flag" not in b.get("backup", {}).get("problems", [])
sys.exit(0 if ok else 1)' "$v" 2>/dev/null; then
        echo "deploy: $v is up — $body"
        exit 0
    fi
    i=$((i + 1)); sleep 2
done
echo "deploy: SMOKE FAILED for $v — last /healthz: ${body:-no answer}" >&2
echo "deploy: roll back with: bin/deploy.sh $prev" >&2
exit 1
