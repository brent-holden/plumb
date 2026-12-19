#!/usr/bin/env bash
# Build the Plumb .rpm (noarch) into dist/.
#
#   packaging/build-rpm.sh          needs: rpm-build, desktop-file-utils,
#                                   libappstream-glib, python3-gobject,
#                                   gobject-introspection, gtk4, libadwaita
#                                   (for %check)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$here/plumb.py" | head -1)"
[ -n "$version" ] || { echo "could not read VERSION from plumb.py" >&2; exit 1; }

top="$(mktemp -d)"
trap 'rm -rf "$top"' EXIT
rpmbuild -bb --quiet \
    --define "_topdir $top" \
    --define "plumb_version $version" \
    --define "plumb_src $here" \
    --define "plumb_date $(LC_ALL=C date '+%a %b %d %Y')" \
    "$here/packaging/plumb.spec"
mkdir -p "$here/dist"
find "$top/RPMS" -name '*.rpm' -exec cp {} "$here/dist/" \;
ls "$here"/dist/plumb-"$version"-*.rpm