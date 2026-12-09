#!/usr/bin/env bash
# build.sh — PaperMeister Server image: test → build → image smoke → (push).
#
# Runs on paleoserver, from a clean checkout of this repository (decision 12-08: the
# production host builds; the shared web guide tolerates a same-host build for a
# tier-B internal tool). Needs only git and docker — the tests run inside a build
# stage, not on the host. It never touches the live deployment (/srv/pmserver): the
# smoke uses throwaway containers and temporary directories.
#
# The version is whatever server/backend/pmserver/version.py says at HEAD. Bump it
# on the development machine (server/deploy/bump_version.sh X.Y.Z), push, pull here.
#
# Usage: server/deploy/build.sh [--push] [--allow-dirty]
#
#   --push         also push $IMAGE:X.Y.Z and :latest (needs docker login)
#   --allow-dirty  build uncommitted changes, tagged X.Y.Z-dirty only (never pushed,
#                  never :latest) — for trying things out
#
# Environment:
#   IMAGE      image name   (default honestjung/papermeister-server)
#   DOCKER     docker CLI   (default docker; e.g. DOCKER="sudo docker")
#   CA_BUNDLE  CA bundle handed to pip inside the build, for TLS interception
#              (default /etc/ssl/certs/ca-certificates.crt when present)
set -euo pipefail

PUSH=0
ALLOW_DIRTY=0
for arg in "$@"; do
    case "$arg" in
        --push) PUSH=1 ;;
        --allow-dirty) ALLOW_DIRTY=1 ;;
        *) echo "usage: $0 [--push] [--allow-dirty]" >&2; exit 2 ;;
    esac
done

IMAGE=${IMAGE:-honestjung/papermeister-server}
read -r -a DOCKER <<< "${DOCKER:-docker}"
CA_BUNDLE=${CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"

VERSION=$(sed -n "s/^__version__ = '\([0-9]*\.[0-9]*\.[0-9]*\)'$/\1/p" server/backend/pmserver/version.py)
if [[ -z $VERSION ]]; then
    echo "server/backend/pmserver/version.py has no X.Y.Z version" >&2
    exit 1
fi
REVISION=$(git rev-parse HEAD)
TAG=$VERSION
if [[ -n $(git status --porcelain) ]]; then
    if [[ $ALLOW_DIRTY = 0 ]]; then
        echo "The working tree has uncommitted changes, so the image would match no commit." >&2
        echo "Commit (or stash) first, or pass --allow-dirty to try something out." >&2
        exit 1
    fi
    TAG=$VERSION-dirty
    REVISION=$REVISION-dirty
    if [[ $PUSH = 1 ]]; then
        echo "Refusing to push an image built from uncommitted changes." >&2
        exit 1
    fi
fi
if ! "${DOCKER[@]}" info >/dev/null 2>&1; then
    echo "Docker is not reachable through '${DOCKER[*]}' (in the docker group? try DOCKER=\"sudo docker\")." >&2
    exit 1
fi
# One version, one commit: a second build of X.Y.Z from other code would make the
# number meaningless. Bump the version instead.
if [[ $TAG = "$VERSION" ]]; then
    built_from=$("${DOCKER[@]}" image inspect --format \
        '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE:$VERSION" 2>/dev/null || true)
    if [[ -n $built_from && $built_from != "$REVISION" ]]; then
        echo "$IMAGE:$VERSION was already built from $built_from; this is $REVISION." >&2
        echo "Bump the version on the development machine (server/deploy/bump_version.sh)." >&2
        exit 1
    fi
fi

BUILD=("${DOCKER[@]}" build -f server/deploy/Dockerfile --progress=plain)
if [[ -s $CA_BUNDLE ]]; then
    BUILD+=(--secret "id=cabundle,src=$CA_BUNDLE")
fi
export DOCKER_BUILDKIT=1

echo "=== [1/3] tests (build stage 'test') — $VERSION @ $REVISION ==="
"${BUILD[@]}" --target test -t "$IMAGE:test" .

echo
echo "=== [2/3] build $IMAGE:$TAG ==="
TAGS=(-t "$IMAGE:$TAG")
if [[ $TAG = "$VERSION" ]]; then
    TAGS+=(-t "$IMAGE:latest")
fi
"${BUILD[@]}" --build-arg VERSION="$VERSION" --build-arg REVISION="$REVISION" "${TAGS[@]}" .

echo
echo "=== [3/3] image smoke ==="
# A throwaway container with its DB and data under /tmp — no mounts, nothing kept.
# Checks run from inside it, so they don't depend on port publishing.
NAME="pmserver-smoke-$$"
MOUNTS=""
cleanup() {
    "${DOCKER[@]}" rm -f "$NAME" >/dev/null 2>&1 || true
    if [[ -n $MOUNTS ]]; then rm -rf "$MOUNTS" 2>/dev/null || true; fi
}
trap cleanup EXIT
"${DOCKER[@]}" run -d --name "$NAME" \
    -e DJANGO_SECRET_KEY="smoke-$(date +%s%N)-$RANDOM$RANDOM$RANDOM" \
    -e DATABASE_PATH=/tmp/smoke/pmserver.sqlite3 \
    -e PMSERVER_DATA_DIR=/tmp/smoke/data \
    "$IMAGE:$TAG" web >/dev/null
for i in $(seq 1 60); do
    if "${DOCKER[@]}" exec "$NAME" python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" \
        >/dev/null 2>&1; then
        break
    fi
    if [[ $i = 60 ]]; then
        "${DOCKER[@]}" logs "$NAME" 2>&1 | tail -40
        echo "web did not answer /healthz within 60 s" >&2
        exit 1
    fi
    sleep 1
done
# As the service user (uid 1000 without a DB mount) — a root exec would leave
# root-owned WAL files behind, which the real service could not write.
"${DOCKER[@]}" exec -u 1000 "$NAME" python manage.py pipeline_worker --once
"${DOCKER[@]}" exec -i -u 1000 "$NAME" python - "$VERSION" <<'PY'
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
# The assistant role's model CLIs start (no login needed for --version).
"${DOCKER[@]}" exec -u 1000 -e HOME=/tmp "$NAME" sh -c 'claude --version && codex --version'

# The entrypoint's two guards, as the deployment will meet them:
# without the DB mount it must refuse (64) rather than start on an empty DB …
set +e
"${DOCKER[@]}" run --rm -e DJANGO_SECRET_KEY=smoke "$IMAGE:$TAG" web >/dev/null 2>&1
refused=$?
set -e
if [[ $refused != 64 ]]; then
    echo "the entrypoint started without /app/hostdb mounted (exit $refused, want 64)" >&2
    exit 1
fi
# … and with the mounts it runs as their owner, so host and container agree on files.
MOUNTS=$(mktemp -d)
mkdir -p "$MOUNTS/db" "$MOUNTS/data"
want=$(id -u)
if [[ $want = 0 ]]; then
    # Building as root: the entrypoint refuses root-owned mounts, so hand these
    # to the image's default service uid.
    chown -R 1000:1000 "$MOUNTS"
    want=1000
fi
"${DOCKER[@]}" run --rm -e DJANGO_SECRET_KEY=smoke \
    -v "$MOUNTS/db:/app/hostdb" -v "$MOUNTS/data:/app/data" \
    "$IMAGE:$TAG" python manage.py migrate --noinput -v0
owner=$(stat -c %u "$MOUNTS/db/pmserver.sqlite3")
if [[ $owner != "$want" ]]; then
    echo "the DB was written as uid $owner, not as the mount owner $want" >&2
    exit 1
fi
echo "entrypoint guards ok (no mount → refused; mounted → uid $owner)"

if [[ $PUSH = 1 ]]; then
    echo
    echo "=== push ==="
    "${DOCKER[@]}" push "$IMAGE:$VERSION"
    "${DOCKER[@]}" push "$IMAGE:latest"
fi
IMAGE_ID=$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$IMAGE:$TAG")

echo
echo "=== Done: $IMAGE:$TAG ==="
echo "  revision  $REVISION"
echo "  image id  $IMAGE_ID"
if [[ $TAG = "$VERSION" ]]; then
    echo "  Deploy: /srv/pmserver/bin/deploy.sh $VERSION   (pre-deploy copy, IMAGE_TAG, smoke)"
fi
