# Plumb

A live PipeWire patchbay that looks like it belongs on GNOME. A nicer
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

No PipeWire Python bindings are needed. Plumb reads the graph from
`pw-dump --monitor` and changes links with `pw-link`.

## Install

```bash
git clone git@github.com:brent-holden/plumb.git
cd plumb
./install.sh            # adds `plumb` to ~/.local/bin + an app-menu launcher
./install.sh --uninstall
```

Or just run `./plumb.py` from the checkout.

## Using it

| Do this | To |
|---------|----|
| Drag from a port to another port | Connect those two ports |
| Drag from a port onto a node's card | Connect all matching channels (Left→Left, Right→Right; mono fans out to both) |
| Click a link, then <kbd>Delete</kbd> | Disconnect it |
| Right-click a link | Disconnect it |
| Right-click a node | Disconnect all its links |
| Drag a node | Move it (stays put until you auto-arrange) |
| Drag empty space | Pan |
| Scroll / pinch | Zoom around the cursor |
| Double-click empty space, <kbd>F</kbd>, or <kbd>Ctrl</kbd>+<kbd>0</kbd> | Fit everything in the window |
| <kbd>A</kbd> or the grid button | Auto-arrange |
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

## Limits

- Node positions you drag are remembered for the session only.
- Channel matching uses PipeWire's `audio.channel` (FL, FR, MONO, …).
  Nodes without channel info are connected in port order.
