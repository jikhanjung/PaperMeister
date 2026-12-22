#!/bin/sh
# Put a PaperMeister Sync Windows build on the server's download page.
#
#   server/deploy/fetch_pmsync.sh 0.1.0
#
# Downloads the installer, the portable zip and SHA256SUMS-pmsync.txt from the GitHub
# release `pmsync-v<version>` (built by .github/workflows/pmsync.yml for 0.5 and before,
# pmsync-rs-release.yml for 0.6 and after — the same file names), checks the sums,
# and moves them into ${PMSERVER_STORAGE}/data/downloads/, where the web's /download
# page offers the newest. No deploy or restart needed. Older builds stay until removed.
set -eu
v="${1:?usage: fetch_pmsync.sh X.Y.Z}"
repo="${PMSYNC_REPO:-jikhanjung/PaperMeister}"
storage="${PMSERVER_STORAGE:-$(sed -n 's/^PMSERVER_STORAGE=//p' /srv/pmserver/.env)}"
dest="$storage/data/downloads"
base="https://github.com/$repo/releases/download/pmsync-v$v"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

for f in "PaperMeisterSync_v${v}_Setup.exe" "PaperMeisterSync-Windows-Portable-v$v.zip" SHA256SUMS-pmsync.txt; do
    echo "fetch $f"
    curl -fsSL --retry 3 -o "$tmp/$f" "$base/$f"
done
(cd "$tmp" && sha256sum -c SHA256SUMS-pmsync.txt)
mkdir -p "$dest"
for f in "PaperMeisterSync_v${v}_Setup.exe" "PaperMeisterSync-Windows-Portable-v$v.zip"; do
    install -m 0644 "$tmp/$f" "$dest/$f.part" && mv -f "$dest/$f.part" "$dest/$f"
done
ls -l "$dest"
