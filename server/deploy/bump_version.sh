#!/usr/bin/env bash
# bump_version.sh — set the PaperMeister Server version and commit just that file.
#
# Run on the development machine, then push. paleoserver pulls and builds that
# version with server/deploy/build.sh. The server's version is separate from the
# desktop app's version.py and its vX.Y.Z release tags.
#
# Usage: server/deploy/bump_version.sh X.Y.Z
set -euo pipefail

VERSION=${1:-}
if [[ ! $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "usage: $0 X.Y.Z" >&2
    exit 2
fi
cd "$(dirname "$0")/../.."
FILE=server/backend/pmserver/version.py
printf "__version__ = '%s'\n" "$VERSION" > "$FILE"
if git diff --quiet -- "$FILE"; then
    echo "already $VERSION"
    exit 0
fi
# Only this file, whatever else is staged.
git commit -q -m "Bump server version to $VERSION" -- "$FILE"
echo "committed: Bump server version to $VERSION — push, then build on paleoserver"
