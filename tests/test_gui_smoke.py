"""GUI smoke test: lay out and draw a sample graph off-screen.

Run with:  python3 -I tests/test_gui_smoke.py   (needs a display; CI uses Xvfb)
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import cairo  # noqa: E402

import plumb  # noqa: E402

# The sample graph from the core tests.
from test_core import sample_dump  # noqa: E402

nodes, ports, links, defaults = plumb.build_graph(sample_dump())
canvas = plumb.GraphCanvas()
canvas.set_graph(nodes, ports, links, defaults)
canvas.auto_layout(force=True)
canvas.fit(1200, 800)

surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1200, 800)
cr = cairo.Context(surface)
canvas.render(cr, 1200, 800)
surface.flush()

data = bytes(surface.get_data())
# Distinct colours drawn: nodes, ports, links and text, not a blank fill.
colours = {data[i:i + 4] for i in range(0, len(data), 4 * 97)}
ok = len(colours) > 20
print(f"[{'ok' if ok else 'FAIL'}] drew the graph ({len(colours)} distinct colours sampled)")
if not ok:
    sys.exit(1)
# Regressions.
failed = []
# A link drag whose port vanishes (the app closed its stream) is cancelled.
canvas.drag = {"mode": "link", "port": 51, "cursor": (0, 0), "target": None, "tnode": None}
gone = sample_dump()
for oid in (50, 51, 52, 60, 61):
    gone.pop(oid)
canvas.set_graph(*plumb.build_graph(gone))
canvas.render(cr, 1200, 800)
if canvas.drag is not None:
    failed.append("stale link drag kept")
# Audio can't be wired to MIDI.
canvas.ports[999] = plumb.Port(999, 40, "input", "MIDI", "", False, "", "8 bit raw midi")
canvas.ports[998] = plumb.Port(998, 50, "output", "Left", "FL", False, "", "32 bit float mono audio")
if canvas.compatible(998, 999):
    failed.append("audio to MIDI allowed")
# A reused PipeWire ID doesn't inherit the old node's position.
canvas.set_graph(*plumb.build_graph(sample_dump()))
canvas.pos[50] = (900.0, 900.0)
canvas.pinned.add(50)
reused = sample_dump()
reused[50]["info"]["props"]["node.name"] = "spotify"
reused[50]["info"]["props"]["application.name"] = "Spotify"
canvas.set_graph(*plumb.build_graph(reused))
if canvas.pos.get(50) == (900.0, 900.0):
    failed.append("reused ID kept the old position")
for f in failed:
    print(f"[FAIL] {f}")
if failed:
    sys.exit(1)
print("[ok] regressions: stale drags, audio/MIDI, reused IDs")
print("GUI SMOKE OK")
