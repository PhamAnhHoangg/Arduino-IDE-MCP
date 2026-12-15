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


def test_moisture_netlist_models_pins_probe_and_builtin_led():
    r = spice.from_wiring(SPEC, _src())
    lines = r.cir.splitlines()
    assert any(l.startswith("V") and " D7 0 5" in l for l in lines)        # pin 7 powers the sensor
    assert any(" A0 0 {Rsoil}" in l for l in lines)                          # probe to GND
    assert any(" D7 A0 10k" in l for l in lines)
    assert any(" A0 0 100Meg" in l for l in lines)                           # A0 is an input, not a source
    assert not any(l.startswith("V") and " A0 " in l for l in lines)
    assert any(l.startswith("D1 D13_LED 0 LED_RED") for l in lines) and ".model LED_RED" in r.cir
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
    broken = _asc_nets(r.asc.replace(next(l for l in asc if l.startswith("WIRE 688 ")) + "\n", ""), labels=False)
    assert broken[("R4", 0)] != broken[("R2", 0)]     # the checker does see a missing wire
    assert "U1 Arduino Mega 2560" in r.asc and ";Soil moisture sensor" in r.asc
    assert sum(l.startswith("RECTANGLE") for l in asc) == 2
    assert "!.step param Rsoil" in r.asc and "!.model LED_RED" in r.asc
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


def test_svg_is_ee_style():
    svg = spice.from_wiring(SPEC, _src()).svg
    for want in ("U1  Arduino Mega 2560", "A0 (in)", "D7 (out)", "GND", "R soil", "Soil moisture sensor"):
        assert want in svg, want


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
