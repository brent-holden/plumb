#!/usr/bin/env bash
# Publishes Plumb to its own Flatpak repository on GitHub Pages
# (https://brent-holden.github.io/plumb/), so installs update with
# `flatpak update` and GNOME Software.
#
#   flatpak/publish-repo.sh     build, sign, add to the repository, push gh-pages
#
# The repository is an OSTree repo on the orphan branch gh-pages, replaced
# (force-pushed) as a single commit each time so old builds don't pile up
# in git; the last three builds stay in the repo itself.
#
# Signing key: a dedicated, passphrase-less GPG key in
# ~/.local/share/plumb-release/gnupg (override with PLUMB_GNUPGHOME). Installs
# only accept updates signed with it: back that directory up.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here/.."

APP=io.github.brent_holden.Plumb
URL=https://brent-holden.github.io/plumb
export GNUPGHOME="${PLUMB_GNUPGHOME:-$HOME/.local/share/plumb-release/gnupg}"
KEY=$(gpg --list-secret-keys --with-colons 2>/dev/null | awk -F: '/^fpr/{print $10; exit}')
[ -n "$KEY" ] || { echo "no signing key in $GNUPGHOME" >&2; exit 1; }
state=.flatpak-builder

echo "==> Building"
flatpak run org.flatpak.Builder --user --force-clean --state-dir="$state" --repo="$state/repo" \
    "$state/build" "flatpak/$APP.yml"
VERSION=$(grep -o '<release version="[^"]*"' "$state/build/files/share/metainfo/$APP.metainfo.xml" | head -1 | cut -d'"' -f2)

PAGES=$state/pages
if [ ! -d "$PAGES/.git" ]; then
    rm -rf "$PAGES"
    if git ls-remote --exit-code origin gh-pages >/dev/null 2>&1; then
        git clone --quiet --branch gh-pages --single-branch --depth 1 "$(git remote get-url origin)" "$PAGES"
    else
        mkdir -p "$PAGES" && git -C "$PAGES" init --quiet -b gh-pages
        git -C "$PAGES" remote add origin "$(git remote get-url origin)"
    fi
fi
git -C "$PAGES" config user.name "$(git config user.name)"
git -C "$PAGES" config user.email "$(git config user.email)"
[ -d "$PAGES/repo" ] || ostree init --mode=archive-z2 --repo="$PAGES/repo"

echo "==> Adding $APP ${VERSION:-?} to the repository"
flatpak build-commit-from --gpg-sign="$KEY" --src-repo="$state/repo" \
    --subject="Plumb ${VERSION:-build}" "$PAGES/repo" "app/$APP/x86_64/master"
flatpak build-update-repo --gpg-sign="$KEY" --generate-static-deltas --prune --prune-depth=3 \
    --title="Plumb" --homepage=https://github.com/brent-holden/plumb --default-branch=master "$PAGES/repo"

KEYDATA=$(gpg --export "$KEY" | base64 -w0)
cat > "$PAGES/plumb.flatpakrepo" <<REPO
[Flatpak Repo]
Title=Plumb
Url=$URL/repo/
Homepage=https://github.com/brent-holden/plumb
Comment=Live PipeWire patchbay
DefaultBranch=master
GPGKey=$KEYDATA
REPO
cat > "$PAGES/plumb.flatpakref" <<REF
[Flatpak Ref]
Name=$APP
Branch=master
Title=Plumb
Url=$URL/repo/
SuggestRemoteName=plumb
Homepage=https://github.com/brent-holden/plumb
RuntimeRepo=https://dl.flathub.org/repo/flathub.flatpakrepo
IsRuntime=false
GPGKey=$KEYDATA
REF
cat > "$PAGES/index.html" <<HTML
<!doctype html>
<meta charset="utf-8">
<title>Plumb Flatpak repository</title>
<h1>Plumb Flatpak repository</h1>
<p>Install Plumb ${VERSION} and get updates through <code>flatpak update</code> or GNOME Software:</p>
<pre>flatpak install --user $URL/plumb.flatpakref</pre>
<p>See the <a href="https://github.com/brent-holden/plumb">README</a>.</p>
HTML
touch "$PAGES/.nojekyll"

echo "==> Pushing gh-pages"
git -C "$PAGES" checkout --quiet --orphan gh-pages-new
git -C "$PAGES" add -A
git -C "$PAGES" commit --quiet -m "Flatpak repository: Plumb ${VERSION:-build}"
git -C "$PAGES" branch --quiet -M gh-pages
git -C "$PAGES" push --quiet --force origin gh-pages
echo "Published ${VERSION:-build} to $URL/repo/"
