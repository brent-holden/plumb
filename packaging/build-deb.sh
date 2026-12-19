#!/usr/bin/env bash
# Build the Plumb .deb (all architectures) into dist/.
#
#   packaging/build-deb.sh                  needs: dpkg-deb, desktop-file-utils
#   DEB_REVISION=2 packaging/build-deb.sh   rebuild a version already released
#                                           (plumb_<version>-2_all.deb, a new
#                                           asset URL so caches can't serve the old)
#
# On a host without dpkg-deb (e.g. Fedora), it re-runs itself in a clean
# Ubuntu 26.04 container with podman or docker.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$here/plumb.py" | head -1)"
[ -n "$version" ] || { echo "could not read VERSION from plumb.py" >&2; exit 1; }
# Debian revision. Bump with DEB_REVISION=2 when replacing an already
# published package so the release asset gets a fresh URL.
revision="${DEB_REVISION:-1}"

if ! command -v dpkg-deb >/dev/null 2>&1; then
    runner="$(command -v podman || command -v docker || true)"
    [ -n "$runner" ] || {
        echo "need dpkg-deb, or podman/docker to build in Ubuntu" >&2
        exit 1
    }
    echo "==> dpkg-deb not found; building in Ubuntu 26.04"
    exec "$runner" run --rm -v "$here":/src:Z -w /src \
        -e DEB_REVISION="$revision" \
        docker.io/library/ubuntu:26.04 bash -euo pipefail -c '
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    dpkg-dev desktop-file-utils appstream >/dev/null
exec packaging/build-deb.sh'
fi

root="$(mktemp -d)"
trap 'rm -rf "$root"' EXIT
"$here/packaging/stage.sh" "$root"

# Debian keeps the license and changelog under /usr/share/doc/<package>.
rm -rf "$root/usr/share/licenses"
install -d "$root/usr/share/doc/plumb"
cat > "$root/usr/share/doc/plumb/copyright" <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Plumb
Source: https://github.com/brent-holden/plumb

Files: *
Copyright: 2026 Brent Holden
License: GPL-3.0-or-later
 On Debian systems, the full text of the GNU General Public License
 version 3 can be found in /usr/share/common-licenses/GPL-3.
COPYRIGHT
printf 'plumb (%s) unstable; urgency=medium\n\n  * Plumb %s; see https://github.com/brent-holden/plumb/releases\n\n -- Brent Holden <334436+brent-holden@users.noreply.github.com>  %s\n' \
    "$version-$revision" "$version" "$(LC_ALL=C date -R)" \
    | gzip -9n > "$root/usr/share/doc/plumb/changelog.Debian.gz"
chmod 0644 "$root/usr/share/doc/plumb/"*

install -d "$root/DEBIAN"
size="$(du -sk --exclude=DEBIAN "$root" | cut -f1)"
sed -e "s/@VERSION@/$version-$revision/" -e "s/@SIZE@/$size/" \
    "$here/packaging/deb/control.in" > "$root/DEBIAN/control"

mkdir -p "$here/dist"
out="$here/dist/plumb_${version}-${revision}_all.deb"
dpkg-deb --build --root-owner-group -Zxz "$root" "$out" >/dev/null
echo "$out"