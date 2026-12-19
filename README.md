# Plumb

By Brent Holden. A live PipeWire patchbay that looks like it belongs on GNOME. A nicer
replacement for qpwgraph: see what's playing where, and re-route audio
by dragging.

![Plumb showing apps, devices and links](docs/screenshot.png)

- **Live.** The graph updates as apps start, stop, and move between
  devices. No refresh button.
- **Readable.** Apps on the left, devices on the right, signal flowing
  left → right. Devices get short names ("Speaker", "Logi Dock") instead
  of "Core Ultra 200H/200V Series Processors HD Audio Speaker".
- **Status at a glance.** A lit dot means the node is running, a
  `DEFAULT` badge marks the default output and input, and dashed links
  are connected but not flowing (stuck or paused streams).
- **Native.** GTK4 + libadwaita, and it follows the system light/dark setting.

## Requirements

Fedora / any distro with PipeWire:

```bash
sudo dnf install python3-gobject gtk4 libadwaita pipewire-utils
```

(Not needed for the Flatpak, which brings its own.) No PipeWire Python
bindings are needed. Plumb reads the graph from
`pw-dump --monitor` and changes links with `pw-link`.

## Install

### Flatpak

```bash
flatpak install --user https://brent-holden.github.io/plumb/plumb.flatpakref
```

This installs from Plumb's own Flatpak repository (signed, on GitHub
Pages), so updates arrive with `flatpak update` and in GNOME Software.
It also adds Flathub, for the GNOME 51 runtime. Run it from the app grid,
or `flatpak run io.github.brent_holden.Plumb`.

To build it yourself instead:

```bash
git clone git@github.com:brent-holden/plumb.git
cd plumb
flatpak install --user flathub org.flatpak.Builder org.gnome.Sdk//51   # once
flatpak/build.sh            # build + install for your user
flatpak/build.sh --bundle   # also write plumb.flatpak, a single shareable file
flatpak/publish-repo.sh     # maintainers: publish to the Flatpak repository
                            # (site/index.html becomes its landing page)
```

A bundle installs on another machine with
`flatpak install --user plumb.flatpak`, but doesn't update itself.

The sandbox only gets the display and the PipeWire socket
(`xdg-run/pipewire-0`). `pw-dump` and `pw-link` ship in the GNOME
runtime, and PipeWire gives a sandboxed client the same full view and
linking rights, verified 2026-12-04 against PipeWire 1.6.

### RPM (Fedora)

Download `plumb-<version>-1.fc45.noarch.rpm` from the
[latest release](https://github.com/brent-holden/plumb/releases/latest),
then:

```bash
sudo dnf install ./plumb-*.rpm
```

### DEB (Debian/Ubuntu)

Download `plumb_<version>-<revision>_all.deb` from the
[latest release](https://github.com/brent-holden/plumb/releases/latest),
then:

```bash
sudo apt install ./plumb_*_all.deb
```

Both packages pull in GTK 4, libadwaita and the PipeWire tools they need.

### From the checkout (no Flatpak)

```bash
./install.sh            # adds `plumb` to ~/.local/bin + an app-menu launcher
./install.sh --uninstall
```

Or just run `./plumb.py`. Use one install method or the other: both
launchers share the app ID, and the `install.sh` one in `~/.local`
takes priority in the app menu over the Flatpak.

## Using it

| Do this | To |
|---------|----|
| Drag from a port to another port | Connect those two ports |
| Drag from a port onto a node's card | Connect all matching channels (Left→Left, Right→Right; mono fans out to both) |
| Drag a link, or a connected input port, onto another device's card | Move the connection there: both channels of the stream move, even if you grabbed one. The new links are made before the old ones are removed, so the sound doesn't drop |
| Drag a link, or a connected input port, onto a port | Move just that link (or everything plugged into that input) to the port |
| <kbd>Ctrl</kbd>+drag from a connected input port | Add another link into it instead of moving the existing ones |
| <kbd>Esc</kbd> while dragging a link | Cancel |
| Click a link, then <kbd>Delete</kbd> | Disconnect it |
| Right-click a link | Disconnect it |
| Right-click a node | Disconnect all its links |
| Drag a node | Move it. Its position is saved and survives restarts |
| Drag empty space | Pan |
| Scroll / pinch | Zoom around the cursor |
| Double-click empty space, <kbd>F</kbd>, or <kbd>Ctrl</kbd>+<kbd>0</kbd> | Fit everything in the window |
| <kbd>A</kbd> or the grid button | Auto-arrange (forgets all saved positions) |
| Hover a node | Highlight its links, dim the rest |
| Hover a port, node header, or link | Tooltip with the raw PipeWire name, format, and IDs |

The main menu toggles **monitor ports** (each output device's loopback
of what it's playing, which is useful for recording system audio) and
**MIDI & video** nodes. Both are hidden by default to keep the graph
about audio.

### Colors

| Color | Node kind |
|-------|-----------|
| Blue | App playback stream |
| Green | Output device (sink) |
| Orange | Input device (source) |
| Purple | App recording stream |

Links take the color of the node they come from.

## How it works

- `pw-dump --monitor` prints a JSON array of every PipeWire object, then
  more arrays as things change. Updates carry only the changed fields,
  so Plumb merges them into its object table; `{"id": N, "info": null}`
  means object N was removed. If PipeWire restarts, Plumb reconnects
  after 2 seconds.
- Links made with `pw-link` persist after it exits (linger), the same as
  links made in qpwgraph. WirePlumber may still re-route a stream later,
  e.g. when the default device changes.
- There are deliberately no saved patchbay profiles or "exclusive" mode.
  In qpwgraph those can silently cut links you didn't save, which is an
  easy way to lose call audio.

### Snapshots

Render the current graph to a PNG with no window (used for the
screenshot above):

```bash
./plumb.py --snapshot graph.png [--size 1600x1000] [--light] [--monitors] [--all]
```

### Saved layout

Nodes you drag stay where you put them, across restarts. Positions are
saved to `~/.config/plumb/layout.json` (Flatpak:
`~/.var/app/io.github.brent_holden.Plumb/config/plumb/layout.json`),
keyed by media class + PipeWire `node.name` rather than the node ID,
which changes whenever an app or device reappears. So Spotify returns to
its spot when you reopen it, and the Logi Dock does when you re-dock.
Nodes you never dragged are auto-arranged around them.

Auto-arrange clears the saved layout. To reset by hand, delete the file.

## Limits

- Two nodes with the same name (e.g. two Chrome recording streams) are
  told apart as `#2`, `#3` in PipeWire ID order, so their saved spots can
  swap if they reappear in a different order.
- Channel matching uses PipeWire's `audio.channel` (FL, FR, MONO, …).
  Nodes without channel info are connected in port order.

## License

Copyright © 2026 Brent Holden.

Plumb is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your
option) any later version. See [LICENSE](LICENSE).

Releases 0.1.0 and 0.2.0 were published under the MIT license; 0.2.1
and later are GPL-3.0-or-later.
