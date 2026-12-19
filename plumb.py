#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Plumb: a good-looking live PipeWire patchbay for GNOME.

Reads the live graph from `pw-dump --monitor`, draws it on a zoomable
canvas, and makes/breaks links with `pw-link`. No PipeWire bindings
needed, just GTK4 + libadwaita + pipewire-utils.
"""

import argparse
import codecs
import json
import math
import os
import signal
import subprocess
import sys
from dataclasses import dataclass, field

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

APP_ID = "io.github.brent_holden.Plumb"
VERSION = "0.3.0"
AUTHOR = "Brent Holden"
AUTHOR_EMAIL = "brent.holden@gmail.com"
HOMEPAGE = "https://github.com/brent-holden/plumb"

# ---------------------------------------------------------------- geometry
NODE_W = 250
HEADER_H = 54
ROW_H = 26
PAD_B = 10
PORT_R = 5.5
CORNER = 12
COL_GAP = 240
ROW_GAP = 26

CHANNEL_NAMES = {
    "MONO": "Mono", "FL": "Left", "FR": "Right", "FC": "Center", "LFE": "LFE",
    "RL": "Rear Left", "RR": "Rear Right", "SL": "Side Left", "SR": "Side Right",
    "RC": "Rear Center", "AUX0": "Aux 1", "AUX1": "Aux 2",
}

# Column + order within column, by node kind. Signal flows left → right.
KIND_COLUMN = {"playback": 0, "source": 0, "sink": 2, "record": 2}
KIND_RANK = {"playback": 0, "source": 1, "sink": 0, "record": 1}
GENERIC_MEDIA_NAMES = {"playback", "recordstream", "record", "playstream", "audio stream",
                       "alsa playback", "alsa capture", "output", "input"}
KIND_LABEL = {"sink": "Output device", "source": "Input device",
              "playback": "Playback", "record": "Recording", "duplex": "Duplex"}


def hexc(s, a=1.0):
    s = s.lstrip("#")
    return (int(s[0:2], 16) / 255, int(s[2:4], 16) / 255, int(s[4:6], 16) / 255, a)


PALETTES = {
    True: {  # dark
        "bg": hexc("#1e1e22"), "grid": (1, 1, 1, 0.055), "card": hexc("#2c2c31"),
        "card_hi": hexc("#34343a"), "border": (1, 1, 1, 0.08), "text": (1, 1, 1, 0.95),
        "dim": (1, 1, 1, 0.55), "faint": (1, 1, 1, 0.30), "shadow": (0, 0, 0, 0.45),
        "sep": (1, 1, 1, 0.06),
        "kind": {"playback": hexc("#62a0ea"), "sink": hexc("#57e389"),
                 "source": hexc("#ffa348"), "record": hexc("#c061cb"),
                 "duplex": hexc("#93ddc2"), "other": hexc("#99c1f1")},
        "error": hexc("#ff7b63"),
    },
    False: {  # light
        "bg": hexc("#f4f4f6"), "grid": (0, 0, 0, 0.07), "card": hexc("#ffffff"),
        "card_hi": hexc("#fafafa"), "border": (0, 0, 0, 0.09), "text": (0, 0, 0, 0.85),
        "dim": (0, 0, 0, 0.55), "faint": (0, 0, 0, 0.30), "shadow": (0, 0, 0, 0.14),
        "sep": (0, 0, 0, 0.06),
        "kind": {"playback": hexc("#1c71d8"), "sink": hexc("#26a269"),
                 "source": hexc("#e66100"), "record": hexc("#813d9c"),
                 "duplex": hexc("#2190a4"), "other": hexc("#62a0ea")},
        "error": hexc("#c01c28"),
    },
}


def with_alpha(c, a):
    return (c[0], c[1], c[2], a)


# ------------------------------------------------------------ data model
@dataclass
class Port:
    id: int
    node_id: int
    direction: str  # "input" | "output"
    label: str
    channel: str
    monitor: bool
    alias: str
    fmt: str
    row: int = 0


@dataclass
class Node:
    id: int
    name: str
    title: str
    subtitle: str
    kind: str
    media_class: str
    state: str
    ins: list = field(default_factory=list)
    outs: list = field(default_factory=list)

    @property
    def height(self):
        return HEADER_H + ROW_H * (len(self.ins) + len(self.outs)) + PAD_B


@dataclass
class Link:
    id: int
    out_port: int
    in_port: int
    state: str


def node_kind(mc):
    if mc.startswith("Stream/Output"):
        return "playback"
    if mc.startswith("Stream/Input"):
        return "record"
    if "Duplex" in mc:
        return "duplex"
    if "Sink" in mc:
        return "sink"
    if "Source" in mc:
        return "source"
    return "other"


def truthy(v):
    return v is True or str(v).lower() == "true"


def metadata_name(value):
    if isinstance(value, dict):
        return value.get("name")
    if isinstance(value, str):
        try:
            return json.loads(value).get("name")
        except (ValueError, AttributeError):
            return value
    return None


# Properties shown as text. pw-dump turns values that look like numbers or
# booleans into JSON numbers/booleans (a media.name of "1" arrives as 1), so
# they're made strings before any string handling.
TEXT_PROPS = ("device.description", "media.name", "media.class", "node.name", "node.description", "node.nick", "application.name",
              "port.name", "port.alias", "audio.channel", "format.dsp", "device.profile.description")


def text_props(props):
    out = dict(props)
    for k in TEXT_PROPS:
        v = out.get(k)
        if v is not None and not isinstance(v, str):
            out[k] = str(v).lower() if isinstance(v, bool) else str(v)
    return out


def build_graph(objects, show_monitors=False, show_all=False):
    """Turn raw pw-dump objects into visible nodes/ports/links."""
    nodes, ports, links = {}, {}, {}
    defaults = set()
    devices = {o["id"]: text_props((o.get("info") or {}).get("props") or {})
               for o in objects.values() if o.get("type", "").endswith(":Device")}

    for o in objects.values():
        t = o.get("type", "")
        if t.endswith(":Metadata") and (o.get("props") or {}).get("metadata.name") == "default":
            for e in o.get("metadata") or []:
                if e.get("key") in ("default.audio.sink", "default.audio.source"):
                    name = metadata_name(e.get("value"))
                    if name:
                        defaults.add(name)
        if not t.endswith(":Node"):
            continue
        info = o.get("info") or {}
        props = text_props(info.get("props") or {})
        mc = props.get("media.class", "")
        if not mc or (not show_all and "Audio" not in mc):
            continue
        kind = node_kind(mc)
        name = props.get("node.name", f"node {o['id']}")
        desc = props.get("node.description") or props.get("node.nick")
        app = props.get("application.name")
        if kind in ("playback", "record"):
            title = app or desc or name
            subtitle = props.get("media.name") or ""
            if not subtitle or subtitle == title or subtitle.lower() in GENERIC_MEDIA_NAMES:
                subtitle = KIND_LABEL[kind]
        else:
            # "Core Ultra … HD Audio Speaker" → title "Speaker", subtitle the card;
            # "Logi Dock Analog Stereo" → title "Logi Dock", subtitle the profile.
            nick = props.get("node.nick")
            card = devices.get(props.get("device.id"), {}).get("device.description")
            profile = props.get("device.profile.description")
            title = nick or desc or name
            if profile and profile != nick:
                subtitle = profile
            else:
                subtitle = card or KIND_LABEL.get(kind, mc)
        nodes[o["id"]] = Node(o["id"], name, title, subtitle, kind, mc, info.get("state") or "")

    for o in objects.values():
        if not o.get("type", "").endswith(":Port"):
            continue
        info = o.get("info") or {}
        props = info.get("props") or {}
        nid = props.get("node.id")
        props = text_props(props)
        if nid not in nodes:
            continue
        fmt = props.get("format.dsp", "")
        monitor = truthy(props.get("port.monitor"))
        if monitor and not show_monitors:
            continue
        if not show_all and "audio" not in fmt:
            continue
        direction = info.get("direction") or ("output" if props.get("port.direction") == "out" else "input")
        ch = props.get("audio.channel", "")
        label = CHANNEL_NAMES.get(ch) or props.get("port.name", f"port {o['id']}")
        if monitor:
            label = f"Monitor {label}"
        ports[o["id"]] = Port(o["id"], nid, direction, label, ch, monitor,
                              props.get("port.alias") or props.get("port.name", ""), fmt)
        ports[o["id"]]._sort = props.get("port.id", o["id"])

    for p in sorted(ports.values(), key=lambda p: (p.monitor, p._sort)):
        n = nodes[p.node_id]
        (n.ins if p.direction == "input" else n.outs).append(p.id)
    for n in nodes.values():
        for i, pid in enumerate(n.ins + n.outs):
            ports[pid].row = i
    # Hide nodes that have no visible ports (transient streams, video-only, …)
    nodes = {k: n for k, n in nodes.items() if n.ins or n.outs}
    ports = {k: p for k, p in ports.items() if p.node_id in nodes}

    for o in objects.values():
        if not o.get("type", "").endswith(":Link"):
            continue
        info = o.get("info") or {}
        op, ip = info.get("output-port-id"), info.get("input-port-id")
        if op in ports and ip in ports:
            links[o["id"]] = Link(o["id"], op, ip, info.get("state") or "")

    return nodes, ports, links, defaults


class PipeWireMonitor:
    """Streams `pw-dump --monitor` and keeps a merged object table."""

    def __init__(self, on_change, on_error):
        self.objects = {}
        self.on_change = on_change
        self.on_error = on_error
        self.proc = None
        self.watch = None
        self.restart = None
        self.decoder = json.JSONDecoder()

    def start(self):
        self.restart = None
        self.objects.clear()
        self.buf = ""
        self.utf8 = codecs.getincrementaldecoder("utf-8")()
        try:
            self.proc = subprocess.Popen(["pw-dump", "--monitor", "--no-colors"],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            self.on_error("pw-dump not found. Install pipewire-utils.")
            return False
        fd = self.proc.stdout.fileno()
        os.set_blocking(fd, False)
        self.watch = GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT,
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_io)
        return False

    def stop(self):
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = None
        # A pending restart (pw-dump had exited) mustn't start a new one.
        if self.restart:
            GLib.source_remove(self.restart)
            self.restart = None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _on_io(self, fd, cond):
        try:
            chunk = os.read(fd, 1 << 16)
        except BlockingIOError:
            return True
        if not chunk:  # pw-dump exited, e.g. PipeWire restarted
            self.watch = None
            self.proc.wait()
            self.objects.clear()
            self.on_change()
            self.restart = GLib.timeout_add_seconds(2, self.start)
            return False
        self.buf += self.utf8.decode(chunk)
        changed = False
        while True:
            s = self.buf.lstrip()
            if not s:
                self.buf = ""
                break
            try:
                batch, end = self.decoder.raw_decode(s)
            except json.JSONDecodeError:
                self.buf = s  # incomplete; wait for more
                break
            self.buf = s[end:]
            for obj in batch if isinstance(batch, list) else [batch]:
                apply_update(self.objects, obj)
            changed = True
        if changed:
            self.on_change()
        return True


def apply_update(objects, obj):
    """Merge one pw-dump object. Updates carry only the changed fields."""
    oid = obj.get("id")
    if oid is None:
        return
    if set(obj) <= {"id", "info"} and obj.get("info") is None:
        objects.pop(oid, None)
        return
    cur = objects.setdefault(oid, {"id": oid})
    for k, v in obj.items():
        if k == "info" and isinstance(v, dict) and isinstance(cur.get("info"), dict):
            cur["info"].update(v)
        elif k == "metadata" and isinstance(v, list) and isinstance(cur.get("metadata"), list):
            entries = {(e.get("subject"), e.get("key")): e for e in cur["metadata"]}
            for e in v:
                key = (e.get("subject"), e.get("key"))
                if e.get("value") is None:
                    entries.pop(key, None)
                else:
                    entries[key] = e
            cur["metadata"] = list(entries.values())
        else:
            cur[k] = v


def load_once():
    out = subprocess.run(["pw-dump", "--no-colors"], capture_output=True, text=True, check=True).stdout
    objects = {}
    for obj in json.loads(out):
        apply_update(objects, obj)
    return objects


# ---------------------------------------------------------------- drawing
def rrect(cr, x, y, w, h, r, top_only=False):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    if top_only:
        cr.line_to(x + w, y + h)
        cr.line_to(x, y + h)
    else:
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def bezier_ctrl(x1, y1, x2, y2):
    dx = max(60.0, abs(x2 - x1) * 0.5)
    return (x1 + dx, y1), (x2 - dx, y2)


def bezier_points(x1, y1, x2, y2, n=24):
    (cx1, cy1), (cx2, cy2) = bezier_ctrl(x1, y1, x2, y2)
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        pts.append((mt**3 * x1 + 3 * mt * mt * t * cx1 + 3 * mt * t * t * cx2 + t**3 * x2,
                    mt**3 * y1 + 3 * mt * mt * t * cy1 + 3 * mt * t * t * cy2 + t**3 * y2))
    return pts


def seg_dist2(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L))
    qx, qy = ax + t * dx, ay + t * dy
    return (px - qx) ** 2 + (py - qy) ** 2


class LayoutStore:
    """Node positions the user dragged, saved across restarts.

    Keyed by a stable node key (see node_keys), not the PipeWire ID, which
    changes every time an app or device reappears. Entries for nodes that
    are currently gone are kept, so a closed app returns to its spot.
    """

    def __init__(self, path=None):
        self.path = path
        self.positions = {}
        if path:
            try:
                with open(path) as f:
                    data = json.load(f)
                for k, v in data.get("positions", {}).items():
                    # One bad entry is skipped, not the whole layout.
                    try:
                        self.positions[str(k)] = (float(v[0]), float(v[1]))
                    except (ValueError, TypeError, KeyError, IndexError):
                        continue
            except (OSError, ValueError, TypeError, AttributeError):
                self.positions = {}

    @staticmethod
    def default_path():
        return os.path.join(GLib.get_user_config_dir(), "plumb", "layout.json")

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            data = {"version": 1, "positions": {k: [round(x, 1), round(y, 1)]
                                                for k, (x, y) in sorted(self.positions.items())}}
            GLib.file_set_contents(self.path, (json.dumps(data, indent=1) + "\n").encode())
        except (OSError, GLib.Error) as e:
            print(f"plumb: couldn't save layout: {e}", file=sys.stderr)


def media_type(port):
    """'audio', 'midi', 'video' or 'other', from the port's DSP format."""
    f = port.fmt.lower()
    for kind in ("audio", "midi", "video"):
        if kind in f:
            return kind
    return "other"


def node_keys(nodes):
    """Stable key per node: media class + node.name, with #2, #3… for
    duplicates (e.g. two Chrome recording streams), numbered by ID."""
    keys, seen = {}, {}
    for nid in sorted(nodes):
        base = f"{nodes[nid].media_class}|{nodes[nid].name}"
        seen[base] = seen.get(base, 0) + 1
        keys[nid] = base if seen[base] == 1 else f"{base}#{seen[base]}"
    return keys


class GraphCanvas(Gtk.DrawingArea):
    def __init__(self, window=None, layout=None):
        super().__init__()
        self.window = window
        self.layout = layout or LayoutStore()
        self.keys = {}
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_draw_func(self._draw)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._on_tooltip)

        self.nodes, self.ports, self.links, self.defaults = {}, {}, {}, set()
        self.linked_ports = set()
        self.pos, self.pinned, self.order = {}, set(), []
        self.zoom, self.pan = 1.0, [40.0, 40.0]
        self.needs_fit = True
        self.hover_port = self.hover_link = self.hover_node = None
        self.selected_link = None
        self.drag = None
        self.mouse = (0.0, 0.0)
        self.status_text = "Waiting for PipeWire…"
        self._fonts = {}

        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

        dbl = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        dbl.connect("pressed", self._on_click)
        self.add_controller(dbl)

        ctx = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        ctx.connect("pressed", self._on_context)
        self.add_controller(ctx)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", lambda *_: self._set_hover(None, None, None))
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        pinch = Gtk.GestureZoom()
        pinch.connect("begin", lambda *_: setattr(self, "_pinch_zoom", self.zoom))
        pinch.connect("scale-changed", self._on_pinch)
        self.add_controller(pinch)

        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())

    # ---------------------------------------------------------- state
    @property
    def P(self):
        return PALETTES[Adw.StyleManager.get_default().get_dark()]

    def set_graph(self, nodes, ports, links, defaults):
        old_keys = getattr(self, "keys", {})
        new_keys = node_keys(nodes)
        # PipeWire reuses IDs at once: an ID now naming a different node
        # mustn't keep the old one's position, stacking or selection.
        reused = {i for i in nodes if i in old_keys and old_keys[i] != new_keys[i]}
        self.nodes, self.ports, self.links, self.defaults = nodes, ports, links, defaults
        self.linked_ports = {p for l in links.values() for p in (l.out_port, l.in_port)}
        self.order = [i for i in self.order if i in nodes and i not in reused] + \
                     [i for i in nodes if i not in self.order or i in reused]
        self.pinned = {i for i in self.pinned if i in nodes and i not in reused}
        self.pos = {k: v for k, v in self.pos.items() if k in nodes and k not in reused}
        self.keys = new_keys
        self._drop_stale_drag()
        for nid, key in self.keys.items():
            if nid not in self.pinned and key in self.layout.positions:
                self.pos[nid] = self.layout.positions[key]
                self.pinned.add(nid)
        if self.selected_link not in links:
            self.selected_link = None
        if self.hover_link not in links:
            self.hover_link = None
        if self.hover_port not in ports:
            self.hover_port = None
        if self.hover_node not in nodes:
            self.hover_node = None
        self.auto_layout()
        self.queue_draw()

    def _drop_stale_drag(self):
        """A drag whose port or node just vanished (an app closed its
        stream mid-drag) is cancelled; a vanished drop target is cleared."""
        d = self.drag
        if not d:
            return
        if d.get("mode") == "link":
            if d["port"] not in self.ports:
                self.drag = None
                return
            if d.get("target") is not None and d["target"] not in self.ports:
                d["target"] = None
            if d.get("tnode") is not None and d["tnode"] not in self.nodes:
                d["tnode"] = None
        elif d.get("mode") == "move" and d["node"] not in self.nodes:
            self.drag = None
        elif d.get("mode") == "linkpress" and d["link"] not in self.links:
            self.drag = None
        elif d.get("mode") == "rewire":
            # A picked-up link that vanished (WirePlumber, or the app closed
            # its stream) can't be moved any more: cancel the whole move.
            if any(lid not in self.links for lid in d["links"]) or d["from_port"] not in self.ports:
                self.drag = None
                return
            if d.get("target") is not None and d["target"] not in self.ports:
                d["target"] = None
            if d.get("tnode") is not None and d["tnode"] not in self.nodes:
                d["tnode"] = None
            d["plan"] = self._rewire_plan(d)

    def auto_layout(self, force=False):
        if force:
            self.pinned.clear()
            self.layout.positions.clear()
            self.layout.save()
        cols = {0: [], 1: [], 2: []}
        for n in sorted(self.nodes.values(), key=lambda n: (KIND_RANK.get(n.kind, 0), n.title.lower(), n.id)):
            cols[KIND_COLUMN.get(n.kind, 1)].append(n)
        step = NODE_W + COL_GAP
        xs = {0: 0, 1: step, 2: step * (2 if cols[1] else 1)}
        heights = {c: sum(n.height + ROW_GAP for n in lst) - ROW_GAP for c, lst in cols.items() if lst}
        tallest = max(heights.values(), default=0)
        for c, lst in cols.items():
            y = (tallest - heights.get(c, 0)) / 2
            for n in lst:
                if n.id not in self.pinned:
                    self.pos[n.id] = (xs[c], y)
                y += n.height + ROW_GAP
        self.queue_draw()

    def fit(self, w=None, h=None):
        w = w or self.get_width()
        h = h or self.get_height()
        if not self.nodes or w <= 1 or h <= 1:
            self.needs_fit = True
            return
        x0 = min(self.pos[i][0] for i in self.nodes)
        y0 = min(self.pos[i][1] for i in self.nodes)
        x1 = max(self.pos[i][0] + NODE_W for i in self.nodes)
        y1 = max(self.pos[i][1] + self.nodes[i].height for i in self.nodes)
        m = 56
        z = min((w - 2 * m) / max(1, x1 - x0), (h - 2 * m) / max(1, y1 - y0), 1.25)
        self.zoom = max(0.25, z)
        self.pan = [(w - (x1 - x0) * self.zoom) / 2 - x0 * self.zoom,
                    (h - (y1 - y0) * self.zoom) / 2 - y0 * self.zoom]
        self.needs_fit = False
        self.queue_draw()

    def to_world(self, x, y):
        return (x - self.pan[0]) / self.zoom, (y - self.pan[1]) / self.zoom

    def port_xy(self, pid):
        p = self.ports[pid]
        x, y = self.pos[p.node_id]
        py = y + HEADER_H + ROW_H * p.row + ROW_H / 2
        return (x if p.direction == "input" else x + NODE_W), py

    def link_xy(self, l):
        return (*self.port_xy(l.out_port), *self.port_xy(l.in_port))

    # ---------------------------------------------------------- hit tests
    def hit_port(self, wx, wy):
        best, bd = None, (12 / min(self.zoom, 1.0)) ** 2
        top = self.hit_node(wx, wy)
        rank = {nid: i for i, nid in enumerate(self.order)}
        for pid in self.ports:
            # A port under a card stacked above its own isn't clickable.
            owner = self.ports[pid].node_id
            if top is not None and top != owner and rank.get(top, -1) > rank.get(owner, -1):
                continue
            px, py = self.port_xy(pid)
            d = (px - wx) ** 2 + (py - wy) ** 2
            if d < bd:
                best, bd = pid, d
        return best

    def hit_node(self, wx, wy):
        for nid in reversed(self.order):
            x, y = self.pos[nid]
            if x <= wx <= x + NODE_W and y <= wy <= y + self.nodes[nid].height:
                return nid
        return None

    def hit_link(self, wx, wy):
        best, bd = None, (7 / self.zoom) ** 2
        for lid, l in self.links.items():
            pts = bezier_points(*self.link_xy(l))
            for a, b in zip(pts, pts[1:]):
                d = seg_dist2(wx, wy, *a, *b)
                if d < bd:
                    best, bd = lid, d
        return best

    def compatible(self, src_pid, dst_pid):
        a, b = self.ports[src_pid], self.ports[dst_pid]
        return a.direction != b.direction and a.node_id != b.node_id and media_type(a) == media_type(b)

    # ---------------------------------------------------------- input
    def _set_hover(self, port, link, node):
        if (port, link, node) != (self.hover_port, self.hover_link, self.hover_node):
            self.hover_port, self.hover_link, self.hover_node = port, link, node
            self.queue_draw()

    def _on_motion(self, _ctl, x, y):
        self.mouse = (x, y)
        if self.drag:
            return
        wx, wy = self.to_world(x, y)
        port = self.hit_port(wx, wy)
        node = None if port else self.hit_node(wx, wy)
        link = None if (port or node) else self.hit_link(wx, wy)
        self._set_hover(port, link, node or (self.ports[port].node_id if port else None))
        # A connected input port picks its links up, so it shows a grab hand.
        pickup = port is not None and self.ports[port].direction == "input" and self._incoming(port)
        self.set_cursor_from_name("grab" if pickup or node else "crosshair" if port else
                                  "pointer" if link else "default")

    def _drag_begin(self, gesture, sx, sy):
        self.grab_focus()
        wx, wy = self.to_world(sx, sy)
        port = self.hit_port(wx, wy)
        if port is not None:
            # Grabbing a connected input picks its links up to move them;
            # with Ctrl held it starts a new link instead, as on any port.
            ctrl = gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK
            if not ctrl and self._begin_rewire_from_port(port):
                return
            self.drag = {"mode": "link", "port": port, "cursor": (wx, wy), "target": None, "tnode": None}
            return
        node = self.hit_node(wx, wy)
        if node is not None:
            self.order.remove(node)
            self.order.append(node)
            self.drag = {"mode": "move", "node": node, "origin": self.pos[node], "moved": False}
            self.set_cursor_from_name("grabbing")
            return
        link = self.hit_link(wx, wy)
        if link is not None:
            # A click selects the link; dragging it a little picks it up.
            self.selected_link = link
            self.drag = {"mode": "linkpress", "link": link, "start": (wx, wy)}
            self.queue_draw()
            return
        self.selected_link = None
        self.drag = {"mode": "pan", "origin": tuple(self.pan), "start": (sx, sy)}
        self.set_cursor_from_name("grabbing")
        self.queue_draw()

    def _drag_update(self, gesture, ox, oy):
        d = self.drag
        if not d:
            return
        if d["mode"] == "move":
            x0, y0 = d["origin"]
            self.pos[d["node"]] = (x0 + ox / self.zoom, y0 + oy / self.zoom)
            if abs(ox) + abs(oy) > 2:
                d["moved"] = True
                self.pinned.add(d["node"])
        elif d["mode"] == "pan":
            self.pan = [d["origin"][0] + ox, d["origin"][1] + oy]
        elif d["mode"] in ("link", "linkpress", "rewire"):
            ok, sx, sy = gesture.get_start_point()
            self._track(*self.to_world(sx + ox, sy + oy), math.hypot(ox, oy))
        self.queue_draw()

    def _track(self, wx, wy, moved=0.0):
        """The pointer moved to (wx, wy) during a link, link-press or
        rewire drag; `moved` is how far it has come, in screen pixels."""
        d = self.drag
        if d["mode"] == "linkpress":
            if moved < 6:
                return
            # Dragged off a link: pick up the end nearer to where it was grabbed.
            l = self.links[d["link"]]
            gx, gy = d["start"]
            ax, ay, bx, by = self.link_xy(l)
            if (bx - gx) ** 2 + (by - gy) ** 2 <= (ax - gx) ** 2 + (ay - gy) ** 2:
                self._begin_rewire([l.id], "input", l.in_port)
            else:
                self._begin_rewire([l.id], "output", l.out_port)
            d = self.drag
        d["cursor"] = (wx, wy)
        if d["mode"] == "link":
            t = self.hit_port(wx, wy)
            d["target"] = t if t is not None and self.compatible(d["port"], t) else None
            n = None if d["target"] else self.hit_node(wx, wy)
            d["tnode"] = n if n is not None and n != self.ports[d["port"]].node_id else None
        else:
            t = self.hit_port(wx, wy)
            d["target"] = t if t is not None and self._rewire_target_ok(d, t) else None
            n = None if d["target"] is not None else self.hit_node(wx, wy)
            d["tnode"] = n if n is not None and n not in self._rewire_ends(d) else None
            d["plan"] = self._rewire_plan(d)

    def _drag_end(self, gesture, ox, oy):
        self._finish_drag()

    def _finish_drag(self):
        d, self.drag = self.drag, None
        self.set_cursor_from_name("default")
        if d and d["mode"] == "move" and d["moved"] and d["node"] in self.keys:
            self.layout.positions[self.keys[d["node"]]] = self.pos[d["node"]]
            self.layout.save()
        if d and d["mode"] == "link":
            if d["target"] is not None:
                self._connect_pairs([self._ordered(d["port"], d["target"])])
            elif d["tnode"] is not None:
                self._connect_nodes(d["port"], d["tnode"])
        if d and d["mode"] == "linkpress" and self.window:
            self.window.hint_once("Press Delete or right-click to disconnect, or drag the link to move it")
        if d and d["mode"] == "rewire":
            # Recomputed now: the graph may have changed since the last motion.
            plan = self._rewire_plan(d)
            if plan:
                self.move_links(*plan)
        self.queue_draw()

    # ---------------------------------------------------------- moving links
    def _incoming(self, pid):
        return [lid for lid, l in self.links.items() if l.in_port == pid]

    def _begin_rewire_from_port(self, pid):
        """Grabbed an input port: pick up every link plugged into it. False
        when it's an output or has nothing plugged in (that starts a link)."""
        if self.ports[pid].direction != "input":
            return False
        lids = self._incoming(pid)
        if not lids:
            return False
        self._begin_rewire(lids, "input", pid)
        return True

    def _begin_rewire(self, lids, loose_dir, from_port):
        """Pick up links by one end. `loose_dir` is the direction of the end
        being moved; the other end ("fixed") stays where it is."""
        fixed = {lid: self.links[lid].out_port if loose_dir == "input" else self.links[lid].in_port
                 for lid in lids}
        self.selected_link = None
        self.drag = {"mode": "rewire", "links": list(lids), "fixed": fixed, "loose_dir": loose_dir,
                     "from_port": from_port, "cursor": self.port_xy(from_port),
                     "target": None, "tnode": None, "plan": None}
        self.set_cursor_from_name("grabbing")
        if self.window:
            self.window.hint_once("Drop on another device to move the connection. "
                                  "Ctrl-drag adds a link instead")

    def _rewire_ends(self, d):
        """Nodes a rewire can't be dropped on: where the links came from and
        where their fixed ends are."""
        return {self.ports[d["from_port"]].node_id} | {self.ports[f].node_id for f in d["fixed"].values()}

    def _rewire_target_ok(self, d, pid):
        p = self.ports[pid]
        return (p.direction == d["loose_dir"] and pid != d["from_port"]
                and all(self.compatible(f, pid) for f in d["fixed"].values()))

    def _rewire_plan(self, d):
        """What dropping now would do, as (new port pairs, links to remove),
        or None when it would do nothing.

        On a port, the picked-up links move to that port. On a node's card,
        the whole connection between the two devices moves (both channels
        of a stereo stream, even if only one was grabbed), matched by
        channel, so dragging Spotify's left channel onto the speakers moves
        Spotify there, not half of it."""
        loose = d["loose_dir"]

        def loose_end(l):
            return l.in_port if loose == "input" else l.out_port

        def fixed_end(l):
            return l.out_port if loose == "input" else l.in_port

        if d.get("target") is not None:
            pairs = [self._ordered(d["fixed"][lid], d["target"]) for lid in d["links"]]
            return list(dict.fromkeys(pairs)), list(d["links"])
        n = d.get("tnode")
        if n is None or n not in self.nodes:
            return None
        from_node = self.ports[d["from_port"]].node_id
        fixed_nodes = {self.ports[f].node_id for f in d["fixed"].values()}
        moving = [lid for lid, l in self.links.items()
                  if self.ports[loose_end(l)].node_id == from_node
                  and self.ports[fixed_end(l)].node_id in fixed_nodes]
        dest = self.nodes[n].ins if loose == "input" else self.nodes[n].outs
        dest = [p for p in dest if not self.ports[p].monitor] or dest
        old_side = self.nodes[from_node].ins if loose == "input" else self.nodes[from_node].outs
        pairs, old = [], []
        for lid in moving:
            l = self.links[lid]
            fixed, was = fixed_end(l), self.ports[loose_end(l)]
            cands = [p for p in dest if self.compatible(fixed, p)]
            same = [p for p in cands if was.channel and self.ports[p].channel == was.channel]
            if same:
                t = same[0]
            elif len(cands) == 1:
                t = cands[0]
            else:
                # No channel names to match: keep the same position.
                i = old_side.index(was.id) if was.id in old_side else -1
                t = cands[i] if 0 <= i < len(cands) else None
            if t is not None:
                pairs.append(self._ordered(fixed, t))
                old.append(lid)
        return (list(dict.fromkeys(pairs)), old) if pairs else None

    def move_links(self, pairs, old_lids):
        """Make the new links first and remove the old ones only once they
        all exist. There's never a moment with neither, so the sound doesn't
        drop and WirePlumber doesn't send the stream back to the default
        device. If a new link fails, the old ones stay."""
        existing = {(l.out_port, l.in_port): lid for lid, l in self.links.items()}
        keep = {existing[p] for p in pairs if p in existing}
        todo = [p for p in pairs if p not in existing]
        old = [lid for lid in old_lids if lid not in keep]
        if not todo:
            if old:
                self.disconnect(old)
            return
        state = {"left": len(todo), "ok": True}

        def one_done(ok):
            state["ok"] = state["ok"] and ok
            state["left"] -= 1
            if state["left"] == 0 and state["ok"] and old:
                self.disconnect(old)
        for o, i in todo:
            self._run(["pw-link", str(o), str(i)], "Couldn't connect", one_done)

    def _on_click(self, gesture, n_press, x, y):
        if n_press == 2:
            wx, wy = self.to_world(x, y)
            if self.hit_node(wx, wy) is None and self.hit_link(wx, wy) is None:
                self.fit()

    def _on_scroll(self, _ctl, dx, dy):
        mx, my = self.mouse
        wx, wy = self.to_world(mx, my)
        self.zoom = max(0.25, min(3.0, self.zoom * (1.12 ** -dy)))
        self.pan = [mx - wx * self.zoom, my - wy * self.zoom]
        self.queue_draw()
        return True

    def _on_pinch(self, gesture, scale):
        ok, cx, cy = gesture.get_bounding_box_center()
        wx, wy = self.to_world(cx, cy)
        self.zoom = max(0.25, min(3.0, self._pinch_zoom * scale))
        self.pan = [cx - wx * self.zoom, cy - wy * self.zoom]
        self.queue_draw()

    def _on_context(self, gesture, n_press, x, y):
        wx, wy = self.to_world(x, y)
        items = []
        link = self.hit_link(wx, wy) if self.hit_node(wx, wy) is None else None
        if link is not None:
            self.selected_link = link
            items.append(("Disconnect", lambda: self.disconnect([link])))
        else:
            node = self.hit_node(wx, wy)
            if node is not None:
                mine = [lid for lid, l in self.links.items()
                        if node in (self.ports[l.out_port].node_id, self.ports[l.in_port].node_id)]
                if mine:
                    items.append((f"Disconnect all ({len(mine)})", lambda: self.disconnect(mine)))
        if not items:
            return
        self.queue_draw()
        pop = Gtk.Popover()
        pop.set_parent(self)
        pop.set_has_arrow(False)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for label, fn in items:
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            b.add_css_class("destructive-action")

            def on_clicked(_b, fn=fn):
                pop.popdown()
                fn()
            b.connect("clicked", on_clicked)
            box.append(b)
        pop.set_child(box)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def _on_tooltip(self, _w, x, y, _kb, tooltip):
        wx, wy = self.to_world(x, y)
        pid = self.hit_port(wx, wy)
        if pid is not None:
            p = self.ports[pid]
            tooltip.set_text(f"{p.alias}\n{p.fmt}  ·  port {p.id}")
            return True
        nid = self.hit_node(wx, wy)
        if nid is not None and wy - self.pos[nid][1] <= HEADER_H:
            n = self.nodes[nid]
            tooltip.set_text(f"{n.name}\n{n.media_class}  ·  {n.state or 'unknown'}  ·  node {n.id}")
            return True
        lid = self.hit_link(wx, wy)
        if lid is not None:
            l = self.links[lid]
            tooltip.set_text(f"{self.ports[l.out_port].alias} → {self.ports[l.in_port].alias}\n"
                             f"{l.state}  ·  link {l.id}")
            return True
        return False

    # ---------------------------------------------------------- actions
    def _ordered(self, a, b):
        return (a, b) if self.ports[a].direction == "output" else (b, a)

    def _connect_nodes(self, src_pid, dst_nid):
        """Dropped a port on a node card: wire up matching channels."""
        src = self.ports[src_pid]
        sn, dn = self.nodes[src.node_id], self.nodes[dst_nid]
        outs, ins = (sn.outs, dn.ins) if src.direction == "output" else (dn.outs, sn.ins)
        outs = [p for p in outs if not self.ports[p].monitor] or outs
        # Only ports of the dragged port's kind (audio to audio, MIDI to MIDI).
        kind = media_type(src)
        outs = [p for p in outs if media_type(self.ports[p]) == kind]
        ins = [p for p in ins if media_type(self.ports[p]) == kind]
        if not outs or not ins:
            return
        pairs = [(o, i) for o in outs for i in ins
                 if self.ports[o].channel and self.ports[o].channel == self.ports[i].channel]
        if not pairs:
            if len(outs) == 1:
                pairs = [(outs[0], i) for i in ins]
            elif len(ins) == 1:
                pairs = [(o, ins[0]) for o in outs]
            else:
                pairs = list(zip(outs, ins))
        self._connect_pairs(pairs)

    def _connect_pairs(self, pairs):
        existing = {(l.out_port, l.in_port) for l in self.links.values()}
        for o, i in pairs:
            if (o, i) not in existing:
                self._run(["pw-link", str(o), str(i)], "Couldn't connect")

    def disconnect(self, link_ids):
        for lid in link_ids:
            self._run(["pw-link", "-d", str(lid)], "Couldn't disconnect")
        self.selected_link = None

    def _run(self, argv, err_prefix, on_done=None):
        """Run pw-link without blocking; on_done(ok) is called when it ends."""
        try:
            proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDERR_PIPE | Gio.SubprocessFlags.STDOUT_SILENCE)
        except GLib.Error as e:
            if self.window:
                self.window.toast(f"{err_prefix}: {e.message}")
            if on_done:
                on_done(False)
            return

        def done(p, res):
            try:
                _ok, _out, err = p.communicate_utf8_finish(res)
                ok = p.get_if_exited() and p.get_exit_status() == 0
            except GLib.Error as e:
                ok, err = False, e.message
            if not ok and self.window:
                self.window.toast(f"{err_prefix}: {(err or '').strip() or 'pw-link failed'}")
            if on_done:
                on_done(ok)
        proc.communicate_utf8_async(None, None, done)

    # ---------------------------------------------------------- render
    def font(self, size, bold=False):
        key = (size, bold)
        if key not in self._fonts:
            fd = self.get_pango_context().get_font_description().copy()
            fd.set_size(int(size * Pango.SCALE))
            fd.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
            self._fonts[key] = fd
        return self._fonts[key]

    def text(self, cr, s, x, y, size, color, bold=False, width=None, align="left"):
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(self.font(size, bold))
        layout.set_text(s, -1)
        if width:
            layout.set_width(int(width * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            layout.set_alignment(Pango.Alignment.RIGHT if align == "right" else Pango.Alignment.LEFT)
        _w, h = layout.get_pixel_size()
        cr.set_source_rgba(*color)
        cr.move_to(x, y - h / 2)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()  # don't let the next arc() draw a line from the text
        return _w

    def _draw(self, _area, cr, w, h):
        if self.needs_fit and self.nodes:
            self.fit(w, h)
        self.render(cr, w, h)

    def render(self, cr, w, h):
        P = self.P
        cr.set_source_rgba(*P["bg"])
        cr.paint()

        step = 24 * self.zoom
        if step >= 9:
            cr.set_source_rgba(*P["grid"])
            s = max(1.2, 1.6 * self.zoom)
            x = self.pan[0] % step
            while x < w:
                y = self.pan[1] % step
                while y < h:
                    cr.rectangle(x - s / 2, y - s / 2, s, s)
                    y += step
                x += step
            cr.fill()

        if not self.nodes:
            self.text(cr, self.status_text, w / 2 - 90, h / 2, 13, P["dim"])
            return

        cr.save()
        cr.translate(*self.pan)
        cr.scale(self.zoom, self.zoom)

        d = self.drag
        focus = d["node"] if d and d["mode"] == "move" else self.hover_node
        # While links are being moved they're drawn from their fixed ends
        # instead, and the ports they'd leave show as empty.
        hidden = set()
        if d and d["mode"] == "rewire":
            hidden = set(d["links"]) | set(d["plan"][1] if d.get("plan") else ())
        shown = [l for lid, l in self.links.items() if lid not in hidden]
        self._filled_ports = {p for l in shown for p in (l.out_port, l.in_port)}
        if d and d["mode"] == "rewire":
            # The ends that stay put are still held by the dragged links.
            self._filled_ports |= set(d["fixed"].values())
            if d.get("plan"):
                self._filled_ports |= {p for pair in d["plan"][0] for p in pair}
        for l in shown:
            self._draw_link(cr, l, P, focus)
        if d and d["mode"] == "link":
            self._draw_pending(cr, P)
        elif d and d["mode"] == "rewire":
            self._draw_rewire(cr, P)
        for nid in self.order:
            self._draw_node(cr, self.nodes[nid], P)
        cr.restore()

    def _draw_link(self, cr, l, P, focus):
        x1, y1, x2, y2 = self.link_xy(l)
        on, inn = self.ports[l.out_port].node_id, self.ports[l.in_port].node_id
        color = P["error"] if l.state == "error" else P["kind"][self.nodes[on].kind]
        hot = l.id in (self.selected_link, self.hover_link)
        dim = focus is not None and focus not in (on, inn) and not hot
        active = l.state == "active"
        a = 0.18 if dim else (0.95 if active else 0.55)
        (cx1, cy1), (cx2, cy2) = bezier_ctrl(x1, y1, x2, y2)

        def path():
            cr.move_to(x1, y1)
            cr.curve_to(cx1, cy1, cx2, cy2, x2, y2)
        if hot or (focus in (on, inn) and focus is not None):
            path()
            cr.set_source_rgba(*with_alpha(color, 0.22))
            cr.set_line_width(10 if hot else 7)
            cr.set_line_cap(1)
            cr.stroke()
        path()
        cr.set_source_rgba(*with_alpha(color, a))
        cr.set_line_width(3.5 if hot else 2.4)
        if not active and l.state != "error":
            cr.set_dash([7, 5])
        cr.stroke()
        cr.set_dash([])

    def _draw_pending(self, cr, P):
        d = self.drag
        p = self.ports[d["port"]]
        color = P["kind"][self.nodes[p.node_id].kind]
        px, py = self.port_xy(p.id)
        tx, ty = self.port_xy(d["target"]) if d["target"] is not None else d["cursor"]
        x1, y1, x2, y2 = (px, py, tx, ty) if p.direction == "output" else (tx, ty, px, py)
        (cx1, cy1), (cx2, cy2) = bezier_ctrl(x1, y1, x2, y2)
        cr.move_to(x1, y1)
        cr.curve_to(cx1, cy1, cx2, cy2, x2, y2)
        cr.set_source_rgba(*with_alpha(color, 0.9))
        cr.set_line_width(2.6)
        if d["target"] is None:
            cr.set_dash([6, 5])
        cr.stroke()
        cr.set_dash([])

    def _draw_rewire(self, cr, P):
        """Links being moved: where they'd land, or dangling to the cursor."""
        d = self.drag
        if d.get("plan"):
            curves = [(*self.port_xy(o), *self.port_xy(i), o, False) for o, i in d["plan"][0]]
        else:
            curves = []
            for f in dict.fromkeys(d["fixed"].values()):
                fx, fy = self.port_xy(f)
                cx, cy = d["cursor"]
                if self.ports[f].direction == "output":
                    curves.append((fx, fy, cx, cy, f, True))
                else:
                    curves.append((cx, cy, fx, fy, None, True))
        for x1, y1, x2, y2, out_pid, dashed in curves:
            src = out_pid if out_pid is not None else next(iter(d["fixed"].values()))
            color = P["kind"][self.nodes[self.ports[src].node_id].kind]
            (cx1, cy1), (cx2, cy2) = bezier_ctrl(x1, y1, x2, y2)
            cr.move_to(x1, y1)
            cr.curve_to(cx1, cy1, cx2, cy2, x2, y2)
            cr.set_source_rgba(*with_alpha(color, 0.9))
            cr.set_line_width(2.6)
            if dashed:
                cr.set_dash([6, 5])
            cr.stroke()
            cr.set_dash([])

    def _draw_node(self, cr, n, P):
        x, y = self.pos[n.id]
        H = n.height
        accent = P["kind"].get(n.kind, P["kind"]["other"])
        d = self.drag
        is_target = d and d["mode"] in ("link", "rewire") and d.get("tnode") == n.id
        hovered = self.hover_node == n.id or (d and d.get("node") == n.id)

        # shadow
        for grow, a in ((6, 0.25), (3, 0.5), (1, 1.0)):
            rrect(cr, x - grow / 2, y - grow / 2 + 4, NODE_W + grow, H + grow, CORNER + grow / 2)
            cr.set_source_rgba(*with_alpha(P["shadow"], P["shadow"][3] * a * 0.5))
            cr.fill()

        # card
        rrect(cr, x, y, NODE_W, H, CORNER)
        cr.set_source_rgba(*(P["card_hi"] if hovered else P["card"]))
        cr.fill_preserve()
        if is_target:
            cr.set_source_rgba(*accent)
            cr.set_line_width(2)
        else:
            cr.set_source_rgba(*P["border"])
            cr.set_line_width(1)
        cr.stroke()

        # header tint + separator
        rrect(cr, x + 0.5, y + 0.5, NODE_W - 1, HEADER_H - 0.5, CORNER - 0.5, top_only=True)
        cr.set_source_rgba(*with_alpha(accent, 0.13))
        cr.fill()
        cr.rectangle(x, y + HEADER_H, NODE_W, 1)
        cr.set_source_rgba(*P["sep"])
        cr.fill()

        # status dot (lit when the node is running)
        running = n.state == "running"
        dx, dy = x + 18, y + HEADER_H / 2
        if running:
            cr.arc(dx, dy, 8, 0, 2 * math.pi)
            cr.set_source_rgba(*with_alpha(accent, 0.25))
            cr.fill()
        cr.arc(dx, dy, 4.5, 0, 2 * math.pi)
        cr.set_source_rgba(*(accent if running else P["faint"]))
        cr.fill()

        # default badge
        title_w = NODE_W - 34 - 12
        if n.name in self.defaults:
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(self.font(7.5, True))
            layout.set_text("DEFAULT", -1)
            bw, bh = layout.get_pixel_size()
            bx, by = x + NODE_W - 12 - bw - 12, y + 12
            rrect(cr, bx, by, bw + 12, bh + 6, (bh + 6) / 2)
            cr.set_source_rgba(*with_alpha(accent, 0.22))
            cr.fill()
            cr.set_source_rgba(*accent)
            cr.move_to(bx + 6, by + 3)
            PangoCairo.show_layout(cr, layout)
            cr.new_path()
            title_w -= bw + 18

        self.text(cr, n.title, x + 34, y + 19, 10.5, P["text"], bold=True, width=title_w)
        self.text(cr, n.subtitle, x + 34, y + 37, 8.5, P["dim"], width=NODE_W - 34 - 12)

        # ports
        for pid in n.ins + n.outs:
            p = self.ports[pid]
            px, py = self.port_xy(pid)
            inp = p.direction == "input"
            if inp:
                self.text(cr, p.label, x + 16, py, 9, P["dim"], width=NODE_W - 32)
            else:
                self.text(cr, p.label, x + 16, py, 9, P["dim"], width=NODE_W - 32, align="right")
            self._draw_port(cr, p, px, py, accent, P)

    def _draw_port(self, cr, p, px, py, accent, P):
        d = self.drag
        linking = d and d["mode"] == "link"
        rewiring = d and d["mode"] == "rewire"
        candidate = (linking and d["port"] != p.id and self.compatible(d["port"], p.id)) or \
                    (rewiring and self._rewire_target_ok(d, p.id))
        is_target = (linking or rewiring) and d["target"] == p.id
        hot = self.hover_port == p.id or (linking and d["port"] == p.id) or is_target
        r = PORT_R + (1.5 if hot else 0)
        if candidate or hot:
            cr.arc(px, py, r + 5, 0, 2 * math.pi)
            cr.set_source_rgba(*with_alpha(accent, 0.45 if is_target else 0.22))
            cr.fill()
        cr.arc(px, py, r, 0, 2 * math.pi)
        filled = p.id in getattr(self, "_filled_ports", self.linked_ports) or hot
        cr.set_source_rgba(*(accent if filled else P["card"]))
        cr.fill_preserve()
        cr.set_source_rgba(*with_alpha(accent, 0.6 if p.monitor else 1.0))
        cr.set_line_width(2)
        cr.stroke()


# ------------------------------------------------------------------ window
class PlumbWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Plumb", default_width=1280, default_height=820)
        self.show_monitors = False
        self.show_all = False
        self._hinted = set()

        self.canvas = GraphCanvas(self, LayoutStore(LayoutStore.default_path()))
        self.toasts = Adw.ToastOverlay(child=self.canvas)

        header = Adw.HeaderBar()
        self.wtitle = Adw.WindowTitle(title="Plumb", subtitle="Connecting…")
        header.set_title_widget(self.wtitle)

        arrange = Gtk.Button(icon_name="view-grid-symbolic", tooltip_text="Auto-arrange (A)")
        arrange.connect("clicked", lambda *_: self.arrange())
        fit = Gtk.Button(icon_name="zoom-fit-best-symbolic", tooltip_text="Fit to window (F)")
        fit.connect("clicked", lambda *_: self.canvas.fit())
        header.pack_start(arrange)
        header.pack_start(fit)

        menu = Gio.Menu()
        view = Gio.Menu()
        view.append("Show Monitor Ports", "win.show-monitors")
        view.append("Show MIDI & Video", "win.show-all")
        menu.append_section(None, view)
        about = Gio.Menu()
        about.append("About Plumb", "win.about")
        menu.append_section(None, about)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Main Menu"))

        for name, attr in (("show-monitors", "show_monitors"), ("show-all", "show_all")):
            act = Gio.SimpleAction.new_stateful(name, None, GLib.Variant.new_boolean(False))
            act.connect("change-state", self._on_toggle, attr)
            self.add_action(act)
        act = Gio.SimpleAction.new("about", None)
        act.connect("activate", self._on_about)
        self.add_action(act)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self.toasts)
        self.set_content(toolbar)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.monitor = PipeWireMonitor(self._schedule_refresh, self._on_error)
        self._refresh_pending = False
        self.monitor.start()
        self.connect("close-request", lambda *_: self.monitor.stop() or False)

    def _schedule_refresh(self):
        # pw-dump emits bursts; coalesce them into one redraw.
        if not self._refresh_pending:
            self._refresh_pending = True
            GLib.timeout_add(30, self.refresh)

    def refresh(self):
        self._refresh_pending = False
        nodes, ports, links, defaults = build_graph(self.monitor.objects, self.show_monitors, self.show_all)
        self.canvas.set_graph(nodes, ports, links, defaults)
        self.wtitle.set_subtitle(f"{len(nodes)} nodes · {len(links)} links" if nodes else "Waiting for PipeWire…")
        return False

    def arrange(self):
        self.canvas.auto_layout(force=True)
        self.canvas.fit()

    def _on_toggle(self, action, value, attr):
        action.set_state(value)
        setattr(self, attr, value.get_boolean())
        self.refresh()  # keeps dragged positions; only unpinned nodes re-stack
        self.canvas.fit()

    def _on_key(self, _ctl, keyval, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            if keyval == Gdk.KEY_0 and state & Gdk.ModifierType.CONTROL_MASK:
                self.canvas.fit()
                return True
            return False
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_KP_Delete) and self.canvas.selected_link:
            self.canvas.disconnect([self.canvas.selected_link])
            return True
        if keyval == Gdk.KEY_Escape:
            # Cancels a link or a move in progress; the gesture's remaining
            # events then find no drag and do nothing.
            d = self.canvas.drag
            if d and d.get("mode") in ("link", "linkpress", "rewire"):
                self.canvas.drag = None
                self.canvas.set_cursor_from_name("default")
            self.canvas.selected_link = None
            self.canvas.queue_draw()
            return True
        if keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self.canvas.fit()
            return True
        if keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self.arrange()
            return True
        return False

    def _on_error(self, msg):
        self.canvas.status_text = msg
        self.wtitle.set_subtitle("Not connected")
        self.canvas.queue_draw()

    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(msg), timeout=4))

    def hint_once(self, msg):
        if msg not in self._hinted:
            self._hinted.add(msg)
            self.toast(msg)

    def _on_about(self, *_):
        Adw.AboutDialog(application_name="Plumb", application_icon=APP_ID, version=VERSION,
                        developers=[f"{AUTHOR} <{AUTHOR_EMAIL}>"],
                        copyright=f"© 2026 {AUTHOR}",
                        comments="A live PipeWire patchbay.",
                        website=HOMEPAGE, issue_url=f"{HOMEPAGE}/issues",
                        license_type=Gtk.License.GPL_3_0).present(self)


class PlumbApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.get_active_window() or PlumbWindow(self)
        win.present()

    def do_shutdown(self):
        # Ctrl+C quits without close-request: stop pw-dump here too.
        for win in self.get_windows():
            if getattr(win, "monitor", None):
                win.monitor.stop()
        Adw.Application.do_shutdown(self)


def snapshot(path, width, height, dark, show_monitors, show_all):
    """Render the current graph to a PNG, with no window."""
    import cairo
    Adw.init()
    Adw.StyleManager.get_default().set_color_scheme(
        Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
    canvas = GraphCanvas()
    canvas.set_graph(*build_graph(load_once(), show_monitors, show_all))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * 2, height * 2)
    cr = cairo.Context(surf)
    cr.scale(2, 2)
    canvas.fit(width, height)
    canvas.render(cr, width, height)
    surf.write_to_png(path)
    print(f"wrote {path} ({len(canvas.nodes)} nodes, {len(canvas.links)} links)")


def main():
    ap = argparse.ArgumentParser(description="A live PipeWire patchbay.")
    ap.add_argument("--snapshot", metavar="PNG", help="render the current graph to a PNG and exit")
    ap.add_argument("--size", default="1600x1000", help="snapshot size in logical px (default 1600x1000)")
    ap.add_argument("--light", action="store_true", help="snapshot in light mode")
    ap.add_argument("--monitors", action="store_true", help="snapshot with monitor ports")
    ap.add_argument("--all", action="store_true", help="snapshot with MIDI and video nodes")
    ap.add_argument("--version", action="version", version=f"plumb {VERSION}")
    args = ap.parse_args()
    if args.snapshot:
        w, h = (int(v) for v in args.size.lower().split("x"))
        snapshot(args.snapshot, w, h, not args.light, args.monitors, args.all)
        return 0
    app = PlumbApp()
    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: app.quit() or False)
    except (ImportError, ValueError):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: app.quit() or False)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
