"""Pro schematic + LTspice / SPICE files from wiring.json."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import spice

ROOT = Path(__file__).resolve().parents[1]
SPEC = {"board": "mega", "title": "moisture_detector", "parts": [
    {"id": "soil", "type": "sensor", "label": "Soil moisture sensor", "terms": ["AO", "VCC", "GND"]},
    {"id": "led", "type": "led", "label": "Built-in LED", "pin": "13", "builtin": True}],
    "steps": [{"title": "VCC", "place": ["soil"], "wires": [["soil.VCC", "pin:7", "red"]]},
              {"title": "AO", "wires": [["soil.AO", "pin:A0", "yellow"]]},
              {"title": "GND", "wires": [["soil.GND", "pin:GND", "black"]]}]}


def _src():
    return (ROOT / "examples" / "moisture_detector" / "moisture_detector.ino").read_text()


def test_moisture_netlist_models_pins_and_probe_without_the_boards_own_led():
    r = spice.from_wiring(SPEC, _src())
    lines = r.cir.splitlines()
    assert any(l.startswith("V") and " D7 0 5" in l for l in lines)        # pin 7 powers the sensor
    assert any(" A0 0 {Rsoil}" in l for l in lines)                          # probe to GND
    assert any(" D7 A0 10k" in l for l in lines)
    assert any(" A0 0 100Meg" in l for l in lines)                           # A0 is an input, not a source
    assert not any(l.startswith("V") and " A0 " in l for l in lines)
    assert "D13" not in r.cir and "LED" not in r.cir      # the board's own LED is not part of the circuit
    assert ".step param Rsoil list" in r.cir and r.cir.rstrip().endswith(".end")
    assert r.notes == []


def _asc_nets(asc: str, labels: bool = True) -> dict:
    """What LTspice would join: wire ends that touch, a wire end on another wire, same FLAG
    name. Returns {(ref, 0 or 1): net id} for every symbol pin."""
    wires, flags, pins, ref = [], [], {}, None
    for l in asc.splitlines():
        f = l.split()
        if f[0] == "WIRE":
            wires.append(tuple(map(int, f[1:5])))
        elif f[0] == "FLAG":
            flags.append((int(f[1]), int(f[2]), f[3]))
        elif f[0] == "SYMBOL":
            sym, x, y = f[1], int(f[2]), int(f[3])
            kind = next(k for k, v in spice.ASC_SYM.items() if v[0] == sym)
            _, pa, pb = spice.ASC_SYM[kind]
        elif l.startswith("SYMATTR InstName"):
            ref = f[2]
            pins[(ref, 0)] = (x + pa[0], y + pa[1])
            pins[(ref, 1)] = (x + pb[0], y + pb[1])
    parent = {}

    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            p = parent[p]
        return p

    def union(a, b):
        parent[find(a)] = find(b)

    def on(pt, w):
        x1, y1, x2, y2 = w
        return (min(x1, x2) <= pt[0] <= max(x1, x2) and min(y1, y2) <= pt[1] <= max(y1, y2)
                and (x1 == x2 == pt[0] or y1 == y2 == pt[1]))
    ends = [(w[0], w[1]) for w in wires] + [(w[2], w[3]) for w in wires]
    pts = ends + [(x, y) for x, y, _ in flags] + list(pins.values())
    for w in wires:
        union((w[0], w[1]), (w[2], w[3]))
        for p in pts:          # an end, flag or pin lying on a wire joins it (LTspice draws a dot)
            if on(p, w):
                union(p, (w[0], w[1]))
    for x, y, n in flags:      # labels=False: only GND symbols join, every other net needs a wire
        if labels or n == "0":
            union((x, y), ("net", n))
    return {k: find(v) for k, v in pins.items()}


def test_asc_is_one_connected_circuit_matching_the_netlist():
    r = spice.from_wiring(SPEC, _src())
    asc = r.asc.splitlines()
    assert asc[0] == "Version 4"
    assert sum(l.startswith("SYMBOL ") for l in asc) == r.parts
    got = _asc_nets(r.asc, labels=False)
    want = {(p.ref, 0): spice.node(p.a) for p in r.items} | {(p.ref, 1): spice.node(p.b) for p in r.items}
    for k1 in want:            # two pins share a wire in the drawing exactly when they share a net
        for k2 in want:
            assert (got[k1] == got[k2]) == (want[k1] == want[k2]), (k1, k2)
    tap = next(l for l in asc if l.startswith("WIRE") and l.split()[2] == l.split()[4])   # a horizontal wire
    broken = _asc_nets(r.asc.replace(tap + "\n", ""), labels=False)
    assert any(broken[k1] != broken[k2] for k1 in want for k2 in want if want[k1] == want[k2])   # checker sees it
    # the board and the sensor are drawn as blocks (plain lines, no current) with their pins
    assert "RECTANGLE Normal" in r.asc and ";Arduino Mega" in r.asc and ";sensor module" in r.asc
    for pin in (";D7", ";A0", ";VCC", ";AO", ";GND"):
        assert pin in r.asc, pin
    # joined by wires (checked above with labels ignored); names only on wires, one ground symbol
    flags = [l for l in asc if l.startswith("FLAG")]
    assert sum(l.endswith(" 0") for l in flags) == 1 and {"A0", "D7"} <= {l.split()[3] for l in flags}
    assert "!.step param Rsoil" in r.asc
    # the divider is one column: R1 straight above R2
    pos = {asc[i + 1].split()[2]: tuple(map(int, asc[i].split()[2:4])) for i, l in enumerate(asc) if l.startswith("SYMBOL")}
    assert pos["R1"][0] == pos["R2"][0] and pos["R2"][1] > pos["R1"][1] and pos["R3"][0] < pos["R1"][0]
    # no two text lines on the same spot
    texts = [tuple(l.split()[1:3]) for l in asc if l.startswith("TEXT")]
    assert len(texts) == len(set(texts))


def test_asc_layout_works_for_the_face_fan():
    spec = json.loads((ROOT / "examples" / "face_fan_wiring" / "spec.json").read_text())
    r = spice.from_wiring(spec, "")
    got = _asc_nets(r.asc, labels=False)
    want = {(p.ref, 0): spice.node(p.a) for p in r.items} | {(p.ref, 1): spice.node(p.b) for p in r.items}
    for k1 in want:
        for k2 in want:
            assert (got[k1] == got[k2]) == (want[k1] == want[k2]), (k1, k2)


def test_svg_is_the_asc_drawn_like_ltspice():
    r = spice.from_wiring(SPEC, _src())
    svg = r.svg
    assert "background:#c0c0c0" in svg and "#00007f" in svg and "#0000c8" in svg   # LTspice grey, navy, blue
    for want in (">R1<", ">10k<", ">{Rsoil}<", ">100Meg<", ">A0<", ">D7<", ">VCC<", ">AO<", ".step param Rsoil", "<rect x="):
        assert want in svg, want
    # every wire of the .asc is drawn at the same place
    for l in r.asc.splitlines():
        if l.startswith("WIRE"):
            a, b, c, d = l.split()[1:5]
            assert f'x1="{a}" y1="{b}" x2="{c}" y2="{d}"' in svg
    assert svg.count('width="10" height="10"') >= 1                                 # junction dot at A0


@pytest.mark.skipif(not shutil.which("ngspice"), reason="ngspice not installed")
def test_netlist_runs_in_ngspice(tmp_path):
    cir = spice.from_wiring(SPEC, _src()).cir
    out = {}
    for rs in ("1k", "1Meg"):
        t = cir.replace(".step param Rsoil list", "* step").replace(".param Rsoil=10k", f".param Rsoil={rs}")
        t = t.replace(".end", ".control\nop\nprint v(a0)\n.endc\n.end")
        (tmp_path / "t.cir").write_text(t)
        r = subprocess.run(["ngspice", "-b", str(tmp_path / "t.cir")], capture_output=True, text=True, timeout=60)
        out[rs] = float(next(l for l in r.stdout.splitlines() if l.startswith("v(a0)")).split("=")[1])
    assert out["1k"] < 1 and out["1Meg"] > 4.5   # wet = low, dry = high, like the sketch expects


LT_LOG = """Circuit: * moisture_detector
.step rsoil=1000
.step rsoil=1e+06

Measurement: v_a0
  step\tAVG(v(a0))\tFROM\tTO
     1\t0.454545\t0\t0.01
     2\t4.95005\t0\t0.01

Measurement: i_v1
  step\tAVG(i(v1))\tFROM\tTO
     1\t-0.000454545\t0\t0.01
     2\t-4.995e-06\t0\t0.01
"""


def test_reads_ltspice_log_and_reports_adc_and_sketch_value():
    steps, vals = spice.parse_ltspice_log(LT_LOG)
    assert steps == ["1000", "1e+06"] and vals["v_a0"] == [0.454545, 4.95005]
    res = spice.from_wiring(SPEC, _src())
    rep = spice.report(res, {"simulator": "LTspice", "steps": ["1k", "1Meg"], "param": "Rsoil", "values": vals}, _src())
    wet, dry = rep["rows"]
    assert wet["A0 analogRead"] == 93 and dry["A0 analogRead"] == 1013
    assert wet["sketch value"] == 100 and dry["sketch value"] == 1      # map(raw, DRY_VALUE, WET_VALUE, 0, 100)
    assert wet["pin D7 mA"] == 0.45 and rep["map_constants"] == ["DRY_VALUE", "WET_VALUE"]
    assert "<polyline" in spice.chart(rep)


def test_pin_overcurrent_is_warned():
    spec = {"board": "uno", "parts": [{"id": "r", "type": "resistor", "ohms": 100, "a": "pin:9", "b": "pin:GND"}],
            "steps": []}
    res = spice.from_wiring(spec, "void setup(){pinMode(9,OUTPUT);digitalWrite(9,HIGH);} void loop(){}")
    ref = next(p.ref for p in res.items if p.board)
    rep = spice.report(res, {"simulator": "x", "steps": [], "values": {f"i_{ref.lower()}": [-0.05]}})
    assert rep["warnings"] and "50.0 mA" in rep["warnings"][0]


def test_ltspice_tool_simulates_when_ngspice_is_there(tmp_path, monkeypatch):
    import arduino_mcp as m
    d = tmp_path / "moisture_detector"
    shutil.copytree(ROOT / "examples" / "moisture_detector", d)
    (d / "wiring.json").write_text(json.dumps(SPEC))
    monkeypatch.setattr(spice, "find_ltspice", lambda: None)   # never the real LTspice in tests
    monkeypatch.setenv("ARDUINO_MCP_SIM", "1")
    out = m.ltspice(str(d))
    assert "LTspice schematic:" in out and (d / "moisture_detector.asc").exists()
    if shutil.which("ngspice"):
        assert "SIMULATION (ngspice)" in out and "1013" in out
    else:
        assert "no simulator" in out
