#!/usr/bin/env bash
# Install Plumb's files into a root tree, as a system package lays them out.
# Shared by the .rpm and .deb builds.
#
#   packaging/stage.sh DESTDIR
#
#   /usr/bin/plumb                         launcher
#   /usr/share/plumb/plumb.py              the application
#   /usr/share/applications, icons, metainfo, license, README
set -euo pipefail

dest="${1:?usage: stage.sh DESTDIR}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
id=io.github.brent_holden.Plumb

install -Dm755 "$here/plumb.py" "$dest/usr/share/plumb/plumb.py"
install -Dm755 "$here/packaging/plumb-launcher" "$dest/usr/bin/plumb"
install -Dm644 "$here/data/icons/$id.svg" \
    "$dest/usr/share/icons/hicolor/scalable/apps/$id.svg"
install -Dm644 "$here/data/$id.metainfo.xml" \
    "$dest/usr/share/metainfo/$id.metainfo.xml"
install -Dm644 "$here/LICENSE" "$dest/usr/share/licenses/plumb/LICENSE"
install -Dm644 "$here/README.md" "$dest/usr/share/doc/plumb/README.md"
install -d "$dest/usr/share/applications"
sed 's|@EXEC@|plumb|' "$here/data/$id.desktop" \
    > "$dest/usr/share/applications/$id.desktop"
chmod 0644 "$dest/usr/share/applications/$id.desktop"