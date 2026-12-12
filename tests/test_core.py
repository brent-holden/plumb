"""Tests for Plumb's graph logic (no PipeWire or display needed).

Run with:  python3 -I tests/test_core.py
"""

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import plumb  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"[{'ok' if condition else 'FAIL'}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


def node(oid, media_class, name, **props):
    return {"id": oid, "type": "PipeWire:Interface:Node",
            "info": {"state": "running", "props": {"media.class": media_class, "node.name": name, **props}}}


def port(oid, node_id, direction, channel, monitor=False, fmt="32 bit float mono audio", port_id=0):
    return {"id": oid, "type": "PipeWire:Interface:Port",
            "info": {"direction": direction,
                     "props": {"node.id": node_id, "audio.channel": channel, "format.dsp": fmt,
                               "port.monitor": monitor, "port.id": port_id,
                               "port.name": f"{direction}_{channel}"}}}


def sample_dump():
    objs = [
        {"id": 30, "type": "PipeWire:Interface:Device", "info": {"props": {"device.description": "Built-in Audio"}}},
        node(40, "Audio/Sink", "alsa_output.speaker", **{"node.nick": "Speaker", "device.id": 30}),
        port(41, 40, "input", "FL", port_id=0),
        port(42, 40, "input", "FR", port_id=1),
        port(43, 40, "output", "FL", monitor=True, port_id=2),
        node(50, "Stream/Output/Audio", "firefox", **{"application.name": "Firefox", "media.name": "Playback"}),
        port(51, 50, "output", "FL", port_id=0),
        port(52, 50, "output", "FR", port_id=1),
        {"id": 60, "type": "PipeWire:Interface:Link", "info": {"output-port-id": 51, "input-port-id": 41, "state": "active"}},
        {"id": 61, "type": "PipeWire:Interface:Link", "info": {"output-port-id": 52, "input-port-id": 42, "state": "active"}},
        node(70, "Video/Source", "camera"),
        {"id": 80, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
         "metadata": [{"subject": 0, "key": "default.audio.sink", "value": {"name": "alsa_output.speaker"}}]},
    ]
    return {o["id"]: o for o in objs}


def main() -> None:
    # ---------------------------------------------------------------- basics
    check("node kinds", [plumb.node_kind(m) for m in
                         ("Stream/Output/Audio", "Stream/Input/Audio", "Audio/Sink", "Audio/Source", "Audio/Duplex", "Midi/Bridge")]
          == ["playback", "record", "sink", "source", "duplex", "other"])
    check("truthy", plumb.truthy(True) and plumb.truthy("true") and not plumb.truthy("false") and not plumb.truthy(None))
    check("metadata names", plumb.metadata_name({"name": "a"}) == "a"
          and plumb.metadata_name('{"name": "b"}') == "b"
          and plumb.metadata_name("plain") == "plain"
          and plumb.metadata_name(3) is None)

    # ---------------------------------------------------------------- build_graph
    nodes, ports, links, defaults = plumb.build_graph(sample_dump())
    check("audio nodes kept, video hidden", sorted(nodes) == [40, 50], f"got {sorted(nodes)}")
    check("device titled by nick, card as subtitle", nodes[40].title == "Speaker" and nodes[40].subtitle == "Built-in Audio",
          f"{nodes[40].title!r} / {nodes[40].subtitle!r}")
    check("stream titled by app, generic media name replaced", nodes[50].title == "Firefox" and nodes[50].subtitle == "Playback")
    check("monitor ports hidden by default", 43 not in ports)
    check("channel names", ports[41].label == "Left" and ports[42].label == "Right")
    check("ports ordered into rows", nodes[40].ins == [41, 42] and ports[42].row == 1)
    check("links between visible ports", sorted(links) == [60, 61])
    check("default sink found", defaults == {"alsa_output.speaker"})
    _, mports, _, _ = plumb.build_graph(sample_dump(), show_monitors=True)
    check("monitor ports when asked", 43 in mports and mports[43].label.startswith("Monitor"))
    nodes_all, _, _, _ = plumb.build_graph(sample_dump(), show_all=True)
    check("show_all still hides nodes without visible ports", 70 not in nodes_all)

    # ---------------------------------------------------------------- apply_update
    objs = {}
    for o in sample_dump().values():
        plumb.apply_update(objs, json.loads(json.dumps(o)))
    plumb.apply_update(objs, {"id": 40, "info": {"state": "suspended"}})
    check("partial update merges info", objs[40]["info"]["state"] == "suspended" and "props" in objs[40]["info"])
    plumb.apply_update(objs, {"id": 60, "info": None})
    check("removal drops the object", 60 not in objs)
    plumb.apply_update(objs, {"id": 80, "metadata": [{"subject": 0, "key": "default.audio.sink", "value": None}]})
    check("metadata entry removed", objs[80]["metadata"] == [])
    plumb.apply_update(objs, {"no": "id"})
    check("objects without an id are ignored", "no" not in json.dumps(list(objs)))

    # ---------------------------------------------------------------- layout
    two = {1: plumb.Node(1, "chrome", "Chrome", "", "record", "Stream/Input/Audio", ""),
           2: plumb.Node(2, "chrome", "Chrome", "", "record", "Stream/Input/Audio", ""),
           3: plumb.Node(3, "spk", "Speaker", "", "sink", "Audio/Sink", "")}
    keys = plumb.node_keys(two)
    check("stable node keys, duplicates numbered", keys == {1: "Stream/Input/Audio|chrome", 2: "Stream/Input/Audio|chrome#2",
                                                           3: "Audio/Sink|spk"}, str(keys))
    with tempfile.TemporaryDirectory() as d:
        path = str(Path(d) / "plumb" / "layout.json")
        store = plumb.LayoutStore(path)
        store.positions = {"Audio/Sink|spk": (120.04, 40.5)}
        store.save()
        again = plumb.LayoutStore(path)
        check("layout saved and loaded", again.positions == {"Audio/Sink|spk": (120.0, 40.5)}, str(again.positions))
        Path(path).write_text("not json")
        check("a broken layout file is ignored", plumb.LayoutStore(path).positions == {})
    check("no path, no saving", plumb.LayoutStore(None).positions == {})

    # ---------------------------------------------------------------- regressions
    # pw-dump turns number-like values into numbers: a media.name of "1"
    # used to stop every graph update.
    odd = sample_dump()
    odd[50]["info"]["props"]["media.name"] = 1
    odd[40]["info"]["props"]["node.nick"] = 2024
    try:
        n2, _, _, _ = plumb.build_graph(odd)
        check("number-like names don't break the graph", n2[40].title == "2024" and n2[50].subtitle == "1",
              f"{n2[40].title!r} {n2[50].subtitle!r}")
    except Exception as exc:  # noqa: BLE001
        check("number-like names don't break the graph", False, repr(exc))
    with tempfile.TemporaryDirectory() as d:
        bad = Path(d) / "layout.json"
        bad.write_text(json.dumps({"positions": {"bad": {"x": 1}, "short": [1], "good": [3, 4]}}))
        check("a bad layout entry is skipped, the rest kept", plumb.LayoutStore(str(bad)).positions == {"good": (3.0, 4.0)})
    audio = plumb.Port(1, 1, "output", "Left", "FL", False, "", "32 bit float mono audio")
    midi = plumb.Port(2, 2, "input", "MIDI", "", False, "", "8 bit raw midi")
    check("media types", plumb.media_type(audio) == "audio" and plumb.media_type(midi) == "midi")

    # ---------------------------------------------------------------- geometry
    pts = plumb.bezier_points(0, 0, 300, 100)
    check("bezier ends at its endpoints", pts[0] == (0, 0) and pts[-1] == (300, 100))
    check("distance to a segment", plumb.seg_dist2(5, 3, 0, 0, 10, 0) == 9 and plumb.seg_dist2(-3, 4, 0, 0, 10, 0) == 25)

    print()
    if failures:
        print(f"{len(failures)} FAILED")
        sys.exit(1)
    print("all tests passed")


if __name__ == "__main__":
    main()
