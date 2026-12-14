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


def test_asc_joins_parts_by_net_labels_on_symbol_pins():
    r = spice.from_wiring(SPEC, _src())
    asc = r.asc.splitlines()
    assert asc[0] == "Version 4"
    syms = [l for l in asc if l.startswith("SYMBOL ")]
    assert len(syms) == r.parts
    # every symbol pin gets a wire ending in a FLAG (net label); GND is LTspice's 0
    assert sum(l.startswith("FLAG") for l in asc) == 2 * r.parts
    assert "FLAG" in r.asc and " 0\n" in r.asc and "!.step param Rsoil" in r.asc
    # resistor pins sit at (16,16)/(16,96) of the symbol origin
    i = next(k for k, l in enumerate(asc) if l.startswith("SYMBOL res"))
    x, y = map(int, asc[i].split()[2:4])
    assert f"WIRE {x + 16} {y + 16} {x + 16} {y - 16}" in asc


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
