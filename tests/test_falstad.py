"""falstad tool: circuit text for the Falstad / CircuitJS simulator.

The real check (does falstad.com load it and run current through it) was done by hand in a
browser; here we check the text against the token layout CircuitJS's element constructors read,
and that the nets join up the way the wiring says."""
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import falstad as fz  # noqa: E402

# element code -> number of values CircuitJS reads after "x1 y1 x2 y2 flags"
ARGS = {"v": 6, "R": 6, "r": 1, "c": 2, "l": 2, "d": 0, "162": 4, "s": 2, "181": 5, "415": 8,
        "w": 0, "g": 1, "207": 1, "x": 2}
FAN = json.loads((ROOT / "examples" / "face_fan_wiring" / "spec.json").read_text())
FAN_SKETCH = """const int SERVO_PIN = 3;
const int FAN_EN  = 10;
const int FAN_IN1 = 9;
const int FAN_IN2 = 8;
void setup(){ head.attach(SERVO_PIN); pinMode(FAN_EN, OUTPUT);
  digitalWrite(FAN_IN1, HIGH); digitalWrite(FAN_IN2, LOW); analogWrite(FAN_EN, 0); }
void loop(){ analogWrite(FAN_EN, 255); analogWrite(FAN_EN, map(s, 1, 100, 130, 255)); }
"""


def parse(text):
    lines = text.strip().split("\n")
    assert lines[0].startswith("$ 1 ")          # options line, flag 1 = current dots on
    out = []
    for ln in lines[1:]:
        t = ln.split(" ")
        code = t[0]
        assert code in ARGS, ln
        assert all(v.lstrip("-").isdigit() for v in t[1:6]), ln   # coordinates + flags are ints
        assert all(int(v) % 8 == 0 for v in t[1:5]), ln          # on the grid
        assert len(t) - 6 >= ARGS[code], ln
        if code not in ("207", "x"):
            for v in t[6:6 + ARGS[code]]:
                if v not in ("true", "false"):
                    float(v)
        out.append(t)
    return out


def nets(text):
    """{label: set of points}, plus ground points, to check joins."""
    labels, grounds = {}, set()
    for t in parse(text):
        if t[0] == "207":
            labels.setdefault(" ".join(t[6:]), set()).add((t[1], t[2]))
        if t[0] == "g":
            grounds.add((t[1], t[2]))
    return labels, grounds


def test_values():
    assert fz.value("4.7k", 0) == 4700 and fz.value("10uF", 0) == pytest.approx(1e-5)
    assert fz.value("220R", 0) == 220 and fz.value(9, 0) == 9 and fz.value("", 3) == 3
    assert fz.value("2M", 0) == 2e6 and fz.value("100n", 0) == pytest.approx(1e-7)
    with pytest.raises(ValueError):
        fz.value("lots", 0)
    assert fz.pin_state("pwm:51") == ("square", 490, pytest.approx(0.2))
    assert fz.pin_state("high")[0] == "dc" and fz.pin_state("LOW")[0] == "low"
    assert fz.pin_state("servo") == ("square", 50, 0.075)


def test_parts_list_led():
    r = fz.from_list([{"type": "battery", "a": "VCC", "value": 9},
                      {"type": "resistor", "a": "VCC", "b": "L", "value": "470"},
                      {"type": "led", "a": "L", "b": "gnd", "color": "green"}], "LED")
    rows = parse(r.text)
    assert [t[0] for t in rows if t[0] not in ("207", "g", "x")] == ["v", "r", "162"]
    v = next(t for t in rows if t[0] == "v")
    assert int(v[2]) > int(v[4]) and v[8] == "9"      # + end (2nd point) on top, 9 V DC
    led = next(t for t in rows if t[0] == "162")
    assert led[6:9] == ["0", "1", "0"]                 # green
    labels, grounds = nets(r.text)
    assert len(labels["VCC"]) == 2 and len(labels["L"]) == 2 and len(grounds) == 2
    q = urllib.parse.urlparse(r.url)
    assert q.netloc == "www.falstad.com" and urllib.parse.parse_qs(q.query)["cct"][0] == r.text


def test_parts_list_all_types_and_errors():
    types = ["resistor", "capacitor", "inductor", "led", "diode", "switch", "button", "lamp", "motor",
             "battery", "ac", "square", "wire"]
    r = fz.from_list([{"type": t, "a": "N1", "b": "GND"} for t in types] + [{"type": "pin", "a": "N1", "value": "pwm:128"}])
    parse(r.text)
    assert r.parts == len(types) + 1
    with pytest.raises(ValueError, match="unknown type"):
        fz.from_list([{"type": "flux capacitor", "a": "A"}])
    with pytest.raises(ValueError, match="needs 'a'"):
        fz.from_list([{"type": "resistor"}])


def test_sketch_pin_states():
    states, inputs = fz.sketch_pins(FAN_SKETCH + "\nvoid x(){ pinMode(A0, INPUT); }")
    assert states == {"D3": "servo", "D9": "high", "D8": "low", "D10": "high"}   # strongest analogWrite wins
    assert inputs == {"A0"}


def test_face_fan_wiring():
    r = fz.from_wiring(FAN, FAN_SKETCH, {"10": "pwm:180"})
    rows = parse(r.text)
    labels, grounds = nets(r.text)
    kinds = [t[0] for t in rows]
    assert kinds.count("415") == 1 and kinds.count("R") == 4          # motor; pins 3, 8, 9, 10
    # the motor sits between the two L293D outputs (pins 3 and 6)
    assert "motor.1" in labels and "motor.2" in labels
    # L293D out 3 is fed from the bottom + rail (its pin 8) with the PWM duty of pin 10
    src = [t for t in rows if t[0] == "v" and t[7] == "490"]
    assert len(src) == 1 and float(src[0][11]) == pytest.approx(1 - 180 / 255, abs=1e-4)
    assert "5V_rail_bottom" in labels and "5V_rail_top" in labels
    assert any("L293D" in n for n in r.notes) and any("servo" in n.lower() for n in r.notes)


def test_unknown_chip_is_left_out():
    spec = {"parts": [{"id": "U1", "type": "dip", "pins": 8, "col": 5, "label": "NE555"},
                      {"id": "R1", "type": "resistor", "a": "a5", "b": "+top"}],
            "steps": [{"wires": [["pin:5V", "+top"], ["pin:GND", "-top"]]}]}
    r = fz.from_wiring(spec)
    assert any("NE555" in n and "no model" in n for n in r.notes)
    labels, _ = nets(r.text)
    assert "5V" in labels                                            # board 5V pin feeds the resistor
    with pytest.raises(ValueError, match="nothing to simulate"):
        fz.from_wiring({"parts": [{"id": "pc", "type": "laptop"}], "steps": []})


def test_tool_through_mcp(tmp_path):
    from test_v011 import _call
    d = tmp_path / "fan"
    d.mkdir()
    (d / "fan.ino").write_text(FAN_SKETCH)
    (d / "wiring.json").write_text(json.dumps(FAN))
    out = _call(tmp_path, [
        ("falstad", {"sketch_path": str(d), "open_page": False}),
        ("falstad", {"circuit": [{"type": "battery", "a": "V", "value": 5}, {"type": "lamp", "a": "V"}],
                     "title": "Lamp", "sketch_path": str(d), "open_page": False}),
        ("falstad", {}),
    ])
    fan, lamp, bad = out
    assert fan.startswith("FALSTAD: ") and "face_fan_on_the_mega_falstad.txt" in fan and "Simplified:" in fan
    assert (d / "face_fan_on_the_mega_falstad.html").read_text().count("falstad.com/circuit") >= 1
    assert "lamp_falstad.txt" in lamp and "Link (" in lamp and "cct=" in lamp
    assert bad.startswith("ERROR: Give sketch_path")
