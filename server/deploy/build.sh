#!/usr/bin/env bash
# build.sh — PaperMeister Server image: test → bump version → build → image smoke → push.
#
# Runs on the build host (kopridesktop, WSL). The production host (paleoserver) only
# pulls the pushed image; nothing here touches it (devlog 20261207_P01, 12-08 decision).
#
# Usage: server/deploy/build.sh X.Y.Z [--no-push] [--allow-dirty]
#
#   --no-push      stop after the image smoke (local image only)
#   --allow-dirty  build from a working tree with uncommitted changes
#                  (the image then matches no commit — for trying things out only)
#
# Environment:
#   IMAGE      image name               (default honestjung/papermeister-server)
#   DOCKER     docker CLI               (default docker — Docker Desktop with WSL integration)
#   PYTHON     python with server/requirements-dev.lock installed (default python3)
#   CA_BUNDLE  CA bundle handed to pip inside the build, for TLS interception
#              (default /etc/ssl/certs/ca-certificates.crt when present)
set -euo pipefail

VERSION=""
PUSH=1
ALLOW_DIRTY=0
for arg in "$@"; do
    case "$arg" in
        --no-push) PUSH=0 ;;
        --allow-dirty) ALLOW_DIRTY=1 ;;
        -*) echo "unknown option: $arg" >&2; exit 2 ;;
        *) VERSION="$arg" ;;
    esac
done
if [[ ! $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "usage: $0 X.Y.Z [--no-push] [--allow-dirty]" >&2
    exit 2
fi

IMAGE=${IMAGE:-honestjung/papermeister-server}
DOCKER=${DOCKER:-docker}
PYTHON=${PYTHON:-python3}
CA_BUNDLE=${CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
VERSION_FILE=server/backend/pmserver/version.py
cd "$ROOT"

if [[ $ALLOW_DIRTY = 0 && -n $(git status --porcelain) ]]; then
    echo "The working tree has uncommitted changes, so the image would match no commit." >&2
    echo "Commit first, or pass --allow-dirty to try something out (then don't push it)." >&2
    exit 1
fi
if ! "$DOCKER" info >/dev/null 2>&1; then
    echo "Docker is not reachable through '$DOCKER'. Start Docker Desktop and turn on" >&2
    echo "Settings → Resources → WSL integration for this distro." >&2
    exit 1
fi

echo "=== [1/5] tests ==="
(cd server/backend && "$PYTHON" -m pytest -q)

echo
echo "=== [2/5] version $VERSION ==="
printf "__version__ = '%s'\n" "$VERSION" > "$VERSION_FILE"
if git diff --quiet -- "$VERSION_FILE"; then
    echo "(already $VERSION)"
elif [[ $PUSH = 1 ]]; then
    # Commit only the version file, whatever else is staged.
    git commit -q -m "Bump server version to $VERSION" -- "$VERSION_FILE"
    echo "committed: Bump server version to $VERSION"
else
    # A local try-out: the image gets the number, the repository does not.
    trap 'git checkout -q -- "$VERSION_FILE"' EXIT
    echo "(not committed — --no-push)"
fi
REVISION=$(git rev-parse HEAD)

echo
echo "=== [3/5] build $IMAGE:$VERSION ($REVISION) ==="
SECRET=()
if [[ -s $CA_BUNDLE ]]; then
    SECRET=(--secret "id=cabundle,src=$CA_BUNDLE")
fi
DOCKER_BUILDKIT=1 "$DOCKER" build -f server/deploy/Dockerfile "${SECRET[@]}" \
    --build-arg VERSION="$VERSION" --build-arg REVISION="$REVISION" \
    -t "$IMAGE:$VERSION" -t "$IMAGE:latest" .

echo
echo "=== [4/5] image smoke ==="
# A throwaway container with its DB and data under /tmp — no mounts, nothing kept.
# Checks are run from inside it, so they don't depend on WSL ↔ Docker Desktop
# port forwarding.
NAME="pmserver-smoke-$$"
cleanup() {
    "$DOCKER" rm -f "$NAME" >/dev/null 2>&1 || true
    if [[ $PUSH = 0 ]]; then git checkout -q -- "$VERSION_FILE"; fi
}
trap cleanup EXIT
"$DOCKER" run -d --name "$NAME" \
    -e DJANGO_SECRET_KEY="smoke-$(date +%s%N)-$RANDOM$RANDOM$RANDOM" \
    -e DATABASE_PATH=/tmp/smoke/pmserver.sqlite3 \
    -e PMSERVER_DATA_DIR=/tmp/smoke/data \
    "$IMAGE:$VERSION" web >/dev/null
for i in $(seq 1 60); do
    if "$DOCKER" exec "$NAME" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" \
        >/dev/null 2>&1; then
        break
    fi
    if [[ $i = 60 ]]; then
        "$DOCKER" logs "$NAME" 2>&1 | tail -40
        echo "web did not answer /healthz within 60 s" >&2
        exit 1
    fi
    sleep 1
done
# As the service user (uid 1000 without a DB mount) — a root exec would leave
# root-owned WAL files behind, which the real service could not write.
"$DOCKER" exec -u 1000 "$NAME" python manage.py pipeline_worker --once
"$DOCKER" exec -i -u 1000 "$NAME" python - "$VERSION" <<'PY'
import importlib
import json
import sys
import urllib.request

want = sys.argv[1]
body = json.load(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5))
assert body['status'] == 'ok', body
assert body['version'] == want, body
assert body['worker']['version'] == want, body
# The shared core imports without Qt or peewee (server/backend/tests/test_core_imports.py).
for name in ('papermeister.ocr_layout', 'papermeister.figures', 'papermeister.pdfdoc',
             'papermeister.figure_client', 'papermeister.ocr', 'papermeister.biblio'):
    importlib.import_module(name)
assert not {'PyQt6', 'peewee'} & set(sys.modules), 'Qt or peewee pulled in'
print('smoke ok:', json.dumps(body))
PY

# The entrypoint's two guards, as paleoserver will meet them:
# without the DB mount it must refuse (64) rather than start on an empty DB …
set +e
"$DOCKER" run --rm -e DJANGO_SECRET_KEY=smoke "$IMAGE:$VERSION" web >/dev/null 2>&1
refused=$?
set -e
if [[ $refused != 64 ]]; then
    echo "entrypoint started without /app/hostdb mounted (exit $refused, want 64)" >&2
    exit 1
fi
# … and with the mounts it runs as their owner, so host and container agree on files.
MOUNTS=$(mktemp -d)
mkdir -p "$MOUNTS/db" "$MOUNTS/data"
"$DOCKER" run --rm -e DJANGO_SECRET_KEY=smoke \
    -v "$MOUNTS/db:/app/hostdb" -v "$MOUNTS/data:/app/data" \
    "$IMAGE:$VERSION" python manage.py migrate --noinput -v0
owner=$(stat -c %u "$MOUNTS/db/pmserver.sqlite3")
rm -rf "$MOUNTS" || true
if [[ $owner != $(id -u) ]]; then
    echo "the DB was written as uid $owner, not as the mount owner $(id -u)" >&2
    exit 1
fi
echo "entrypoint guards ok (no mount → refused; mounted → uid $owner)"

if [[ $PUSH = 0 ]]; then
    echo
    echo "=== Done (not pushed): $IMAGE:$VERSION ==="
    exit 0
fi
if [[ $ALLOW_DIRTY = 1 && -n $(git status --porcelain) ]]; then
    echo "Refusing to push an image built from uncommitted changes." >&2
    exit 1
fi

echo
echo "=== [5/5] push ==="
"$DOCKER" push "$IMAGE:$VERSION"
"$DOCKER" push "$IMAGE:latest"
DIGEST=$("$DOCKER" image inspect --format '{{join .RepoDigests "\n"}}' "$IMAGE:$VERSION" | head -1)

echo
echo "=== Done: $IMAGE:$VERSION ==="
echo "  revision  $REVISION"
echo "  digest    ${DIGEST:-?}"
echo "  On paleoserver: set IMAGE_TAG=$VERSION in .env, then docker compose pull && docker compose up -d"
