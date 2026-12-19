"""Moving connections: pick links up by one end and drop them elsewhere.

Run with:  python3 -I tests/test_move_links.py   (needs a display; CI uses Xvfb)

No PipeWire is touched: pw-link calls are recorded, not run.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import cairo  # noqa: E402

import plumb  # noqa: E402
from test_core import node, port, sample_dump  # noqa: E402

failures: list[str] = []


def check(name, condition, detail=""):
    print(f"[{'ok' if condition else 'FAIL'}] {name}" + (f": {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def link(oid, out_port, in_port):
    return {"id": oid, "type": "PipeWire:Interface:Link",
            "info": {"output-port-id": out_port, "input-port-id": in_port, "state": "active"}}


def dump():
    """The core sample (Firefox -> Speaker, both channels) plus headphones,
    and a mono stream that is also playing on the speaker."""
    objs = sample_dump()
    for o in (
        node(90, "Audio/Sink", "alsa_output.headphones", **{"node.nick": "Headphones"}),
        port(91, 90, "input", "FL", port_id=0),
        port(92, 90, "input", "FR", port_id=1),
        node(100, "Stream/Output/Audio", "chime", **{"application.name": "Chime"}),
        port(101, 100, "output", "MONO", port_id=0),
        link(102, 101, 41),
        link(103, 101, 42),
    ):
        objs[o["id"]] = o
    return objs


class Recorder:
    """Stands in for pw-link: records each call and finishes it later."""

    def __init__(self, canvas, fail=()):
        self.calls, self.pending, self.fail = [], [], set(fail)
        canvas._run = self.run

    def run(self, argv, err_prefix, on_done=None):
        self.calls.append(argv[1:])
        self.pending.append((tuple(argv[1:]), on_done))

    def finish_all(self):
        while self.pending:
            argv, on_done = self.pending.pop(0)
            if on_done:
                on_done(argv not in self.fail)


def fresh():
    canvas = plumb.GraphCanvas()
    canvas.set_graph(*plumb.build_graph(dump()))
    canvas.auto_layout(force=True)
    return canvas


# --- picking up ---------------------------------------------------------
c = fresh()
check("an output port doesn't pick up (it starts a new link)", not c._begin_rewire_from_port(51))
check("an empty input port doesn't pick up", not c._begin_rewire_from_port(91))
check("a connected input port picks up everything plugged into it",
      c._begin_rewire_from_port(41) and sorted(c.drag["links"]) == [60, 102])

# --- dropping on a port moves just the picked links ---------------------
c = fresh()
c._begin_rewire_from_port(42)                # Firefox FR (61) and Chime (103)
c._track(*c.port_xy(92))
check("dropping on a port targets it", c.drag["target"] == 92)
pairs, old = c.drag["plan"]
check("port drop: picked links move to that port", sorted(pairs) == [(52, 92), (101, 92)] and sorted(old) == [61, 103])

c = fresh()
c._begin_rewire_from_port(41)
c._track(*c.port_xy(51))
check("can't drop an input end on an output port", c.drag["target"] is None)
c._track(*c.port_xy(41))
check("dropping back where it came from does nothing", c.drag["target"] is None and c.drag["plan"] is None)

# --- dropping on a card moves the whole connection, both channels -------
c = fresh()
c.drag = None
# Grab just Firefox's left-channel link by its speaker end.
c._begin_rewire([60], "input", 41)
hx, hy = c.pos[90]
c._track(hx + plumb.NODE_W / 2, hy + 10)
check("dropping on a card targets the node", c.drag["tnode"] == 90 and c.drag["target"] is None)
pairs, old = c.drag["plan"]
check("card drop: both channels move, matched by channel",
      sorted(pairs) == [(51, 91), (52, 92)] and sorted(old) == [60, 61], f"{pairs} {old}")

c = fresh()
c._begin_rewire([102], "input", 41)          # the mono stream's left link
c._track(hx + plumb.NODE_W / 2, hy + 10)
pairs, old = c.drag["plan"]
check("card drop: a mono stream keeps feeding both channels",
      sorted(pairs) == [(101, 91), (101, 92)] and sorted(old) == [102, 103], f"{pairs} {old}")

c = fresh()
c._begin_rewire([60], "input", 41)
sx, sy = c.pos[40]
c._track(sx + plumb.NODE_W / 2, sy + 10)
check("can't drop on the device it came from", c.drag["tnode"] is None and c.drag["plan"] is None)
fx, fy = c.pos[50]
c._track(fx + plumb.NODE_W / 2, fy + 10)
check("can't drop on the stream it belongs to", c.drag["tnode"] is None)
c._track(-5000, -5000)
check("dropping on empty space does nothing", c.drag["plan"] is None)

# --- grabbing a link curve ----------------------------------------------
c = fresh()
x1, y1, x2, y2 = c.link_xy(c.links[60])
c.drag = {"mode": "linkpress", "link": 60, "start": (x2 - 4, y2)}
c._track(x2 - 2, y2, moved=2)
check("a click on a link stays a click", c.drag["mode"] == "linkpress")
c._track(x2 + 30, y2, moved=30)
check("dragging a link near its input end picks up that end",
      c.drag["mode"] == "rewire" and c.drag["loose_dir"] == "input" and c.drag["links"] == [60])
c = fresh()
c.drag = {"mode": "linkpress", "link": 60, "start": (x1 + 4, y1)}
c._track(x1 - 30, y1, moved=30)
check("dragging a link near its output end picks up that end",
      c.drag["mode"] == "rewire" and c.drag["loose_dir"] == "output" and c.drag["fixed"] == {60: 41})

# --- doing it: new links first, old ones only once those exist ----------
c = fresh()
rec = Recorder(c)
c._begin_rewire([60], "input", 41)
c._track(hx + plumb.NODE_W / 2, hy + 10)
c._finish_drag()
check("nothing is removed before the new links exist",
      sorted(rec.calls) == [["51", "91"], ["52", "92"]], str(rec.calls))
rec.finish_all()
check("then the old links are removed",
      rec.calls[2:] == [["-d", "60"], ["-d", "61"]] or sorted(rec.calls[2:]) == [["-d", "60"], ["-d", "61"]],
      str(rec.calls))

c = fresh()
rec = Recorder(c, fail={("52", "92")})
c._begin_rewire([60], "input", 41)
c._track(hx + plumb.NODE_W / 2, hy + 10)
c._finish_drag()
rec.finish_all()
check("if a new link fails, the old connection stays", not any(a[0] == "-d" for a in rec.calls), str(rec.calls))

c = fresh()
rec = Recorder(c)
c.move_links([(51, 41), (52, 92)], [60, 61])
rec.finish_all()
check("a pair that already exists isn't recreated, and its link is kept",
      rec.calls == [["52", "92"], ["-d", "61"]], str(rec.calls))

# --- the graph changing under a drag ------------------------------------
c = fresh()
c._begin_rewire_from_port(41)
gone = dump()
del gone[60]
c.set_graph(*plumb.build_graph(gone))
check("a move whose link vanished is cancelled", c.drag is None)

c = fresh()
c._begin_rewire([60], "input", 41)
c._track(*c.port_xy(91))
no_phones = dump()
for oid in (90, 91, 92):
    del no_phones[oid]
c.set_graph(*plumb.build_graph(no_phones))
check("a drop target that vanished is cleared", c.drag and c.drag["target"] is None and c.drag["plan"] is None)

# --- drawing mid-move ---------------------------------------------------
surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1200, 800)
cr = cairo.Context(surface)
for where in ("cursor", "port", "card"):
    c = fresh()
    c.fit(1200, 800)
    c._begin_rewire([60], "input", 41)
    if where == "port":
        c._track(*c.port_xy(91))
    elif where == "card":
        c._track(hx + plumb.NODE_W / 2, hy + 10)
    else:
        c._track(200, 200)
    try:
        c.render(cr, 1200, 800)
        ok = True
    except Exception as e:  # noqa: BLE001
        ok, err = False, repr(e)
    check(f"draws a move in progress ({where})", ok, "" if ok else err)
    if where == "card":
        check("the ports the move would land on show as filled", {91, 92} <= c._filled_ports)
        check("ports still fed by another stream stay filled", {41, 42} <= c._filled_ports)

# Without the mono stream, moving Firefox away empties the speaker's ports.
solo = dump()
for oid in (100, 101, 102, 103):
    del solo[oid]
c = plumb.GraphCanvas()
c.set_graph(*plumb.build_graph(solo))
c.auto_layout(force=True)
c.fit(1200, 800)
c._begin_rewire([60], "input", 41)
hx, hy = c.pos[90]
c._track(hx + plumb.NODE_W / 2, hy + 10)
c.render(cr, 1200, 800)
check("the links being moved leave their old ports empty", not ({41, 42} & c._filled_ports))

c._track(-5000, -5000)                       # dangling, no drop target yet
c.render(cr, 1200, 800)
check("the end still held by a dangling link stays filled", 51 in c._filled_ports and 41 not in c._filled_ports)

if failures:
    print(f"\n{len(failures)} failed")
    sys.exit(1)
print("\nMOVE LINKS OK")
