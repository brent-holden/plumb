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
print("GUI SMOKE OK")
