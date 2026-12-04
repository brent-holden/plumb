#!/usr/bin/env bash
# Install Plumb for the current user: a `plumb` command, an app-menu
# launcher, and the icon. Re-run any time; --uninstall removes them.
set -euo pipefail

APP_ID="io.github.brent_holden.Plumb"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$HOME/.local/bin/plumb"
DESKTOP="$HOME/.local/share/applications/$APP_ID.desktop"
ICON="$HOME/.local/share/icons/hicolor/scalable/apps/$APP_ID.svg"

if [[ "${1:-}" == "--uninstall" ]]; then
  rm -f "$BIN" "$DESKTOP" "$ICON"
  echo "Removed $BIN, $DESKTOP, $ICON"
  exit 0
fi

for cmd in pw-dump pw-link; do
  command -v "$cmd" >/dev/null || { echo "error: $cmd not found (sudo dnf install pipewire-utils)" >&2; exit 1; }
done
python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" 2>/dev/null \
  || { echo "error: GTK4/libadwaita Python bindings missing (sudo dnf install python3-gobject libadwaita)" >&2; exit 1; }

install -d "$(dirname "$BIN")" "$(dirname "$DESKTOP")" "$(dirname "$ICON")"
ln -sfn "$REPO_DIR/plumb.py" "$BIN"
install -m 0644 "$REPO_DIR/data/icons/$APP_ID.svg" "$ICON"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Plumb
Comment=Live PipeWire patchbay
Exec=$REPO_DIR/plumb.py
Icon=$APP_ID
Terminal=false
Categories=AudioVideo;Audio;Mixer;
Keywords=pipewire;audio;patchbay;graph;routing;
StartupWMClass=$APP_ID
EOF
update-desktop-database -q "$(dirname "$DESKTOP")" 2>/dev/null || true
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "Installed: $BIN -> $REPO_DIR/plumb.py"
echo "           $DESKTOP"
echo "Launch 'Plumb' from the app menu, or run: plumb"
