import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pins  # noqa: E402
import ros2_tools as rt  # noqa: E402
import scaffold  # noqa: E402
import serial_log as sl  # noqa: E402
import snippets as sn  # noqa: E402

EXAMPLE = ROOT / "examples" / "ros2_bridge"


# ---------------------------------------------------------------- snippets

def test_snippet_save_find_insert(tmp_path):
    st = sn.Store(tmp_path / "snips")
    code = "#include <Servo.h>\nlong readCm(int trig, int echo) {\n  return 0;\n}"
    assert st.save("Ultrasonic cm", code, ["Sensor", "hc-sr04"], "distance").startswith("SAVED")
    assert st.save("ultrasonic_cm", code, ["sensor"]).startswith("REPLACED")
    assert [s["name"] for s in st.find("readcm")] == ["ultrasonic_cm"]
    assert st.find(tags=["sensor"]) and not st.find(tags=["motor"])
    sketch = tmp_path / "bot" / "bot.ino"
    sketch.parent.mkdir()
    sketch.write_text("#include <Servo.h>\nServo s;\nvoid setup() {}\nvoid loop() {}\n")
    st.insert("ultrasonic_cm", sketch)
    out = sketch.read_text()
    assert out.count("#include <Servo.h>") == 1
    assert out.index("readCm") < out.index("void setup")


def test_snippet_as_own_file_and_refuses_setup(tmp_path):
    st = sn.Store(tmp_path)
    st.save("blink", "void blink() { digitalWrite(13, !digitalRead(13)); }")
    st.save("whole", "void setup() {}\nvoid loop() {}")
    sketch = tmp_path / "a" / "a.ino"
    sketch.parent.mkdir()
    sketch.write_text("void setup() {}\nvoid loop() {}\n")
    st.insert("blink", sketch, where="file")
    assert '#include "blink.h"' in sketch.read_text() and (sketch.parent / "blink.h").exists()
    with pytest.raises(ValueError):
        st.insert("whole", sketch)


def test_extract_function_keeps_comment():
    src = "int x;\n// toggles\nvoid blink(int p) {\n  if (p) { x++; }\n}\nvoid loop() {}"
    assert sn.extract_function(src, "blink") == "// toggles\nvoid blink(int p) {\n  if (p) { x++; }\n}"


# ---------------------------------------------------------------- pins + power

def test_pin_conflicts_on_uno():
    src = """#include <Servo.h>
    const int SERVO_PIN = 9; const int LED_PIN = 9; const int FAN_PIN = 4;
    Servo s;
    void setup(){ Serial.begin(115200); s.attach(SERVO_PIN); pinMode(1, OUTPUT);
      attachInterrupt(digitalPinToInterrupt(7), setup, RISING); }
    void loop(){ analogWrite(FAN_PIN, 100); analogWrite(10, 50); }"""
    notes = "\n".join(pins.check_pins(src, "arduino:avr:uno"))
    assert "2 names" in notes                       # two names on pin 9
    assert "pin 4, which has no PWM" in notes
    assert "pin 7, which can't do interrupts" in notes
    assert "Pin 1 is a Serial" in notes
    assert "turns off PWM on pin 10" in notes


def test_mega_pins_are_fine():
    src = "void setup(){ pinMode(44, OUTPUT); attachInterrupt(digitalPinToInterrupt(18), setup, RISING);} void loop(){ analogWrite(44, 9);}"
    assert pins.check_pins(src, "arduino:avr:mega") == []


def test_wiring_mismatch_and_power():
    spec = json.loads((EXAMPLE / "wiring.json").read_text())
    src = (EXAMPLE / "ros2_bridge.ino").read_text()
    notes = pins.check_wiring(src, "arduino:avr:mega", spec)
    assert not [n for n in notes if n.startswith("WIRING")]       # example matches its wiring
    assert any("SG90 gets power from the board's 5V" in n for n in notes)
    moved = src.replace("SERVO_PIN = 3", "SERVO_PIN = 5")
    notes = "\n".join(pins.check_wiring(moved, "arduino:avr:mega", spec))
    assert "uses pin 5 but nothing is wired" in notes and "pin 3 is wired but" in notes


def test_no_shared_ground_flagged():
    spec = {"parts": [{"id": "power", "type": "power"}, {"id": "m", "type": "motor"}],
            "steps": [{"wires": [["m.1", "j12"], ["pin:9", "j11"]]}]}
    assert any("share ground" in n for n in pins.check_power(spec))
    spec["steps"].append({"wires": [["pin:GND", "-bot:5"]]})
    assert not any("share ground" in n for n in pins.check_power(spec))


# ---------------------------------------------------------------- ROS 2 bridge

def _parts():
    return rt.expected_parts(json.loads((EXAMPLE / "wiring.json").read_text()) | {
        "parts": json.loads((EXAMPLE / "wiring.json").read_text())["parts"] + [
            {"id": "U1", "type": "dip", "label": "L293D"}, {"id": "dht", "type": "generic", "label": "DHT11"}]})


def test_expected_parts_skip_the_laptop():
    p = _parts()
    assert "pc" not in p and p["servo"]["kind"] == "actuator" and p["U1"]["kind"] == "passive"


def test_bridge_core_states():
    c = rt.core().BridgeCore(_parts(), timeout=3)
    c.feed("@PARTS us:s,servo:a,dht:s", now=100)
    assert c.feed("@D us 23.5", now=100) == ("data", "us", 23.5)
    c.feed("@OK servo", now=100)
    c.feed("hello debug line", now=100)
    c.feed("@ERR dht no reply", now=100)
    h = c.health(now=101)
    assert h["us"]["state"] == "OK" and h["us"]["value"] == 23.5
    assert h["servo"]["state"] == "OK"
    assert h["dht"]["state"] == "ERROR" and "no reply" in h["dht"]["why"]
    assert h["U1"]["state"] == "BY_EYE"
    assert c.health(now=110)["us"]["state"] == "SILENT"


def test_part_in_wiring_but_not_in_sketch():
    h = rt.health_from_lines(_parts(), ["@PARTS us:s,servo:a", "@D us 10"])
    assert h["dht"]["state"] == "NOT_IN_SKETCH"
    h = rt.health_from_lines(_parts(), ["@PARTS us:s,servo:a,dht:s", "@D us 10"])
    assert h["dht"]["state"] == "NEVER"
    assert rt.health_from_lines(_parts(), [])["us"]["state"] == "NO_BOARD"


def test_report_lists_problems_first():
    parts = _parts()
    rep = rt.report("'x'", parts, rt.health_from_lines(parts, ["@PARTS us:s,servo:a", "@D us 10", "@OK servo"]), "test")
    lines = rep.splitlines()
    assert "2 of 3 parts that can report" in lines[0]
    assert lines[1].split()[0] == "NOT_IN_SKETCH" and "FIX:" in rep


def test_node_mock_mode_runs_without_ros():
    parts = ROOT / "tests" / "_parts.json"
    parts.write_text(json.dumps([{"id": k, **v} for k, v in _parts().items()]))
    try:
        r = subprocess.run([sys.executable, str(ROOT / "ros2" / "arduino_bridge_node.py"), "--mock", "--parts", str(parts)],
                           input="@PARTS us:s\n@D us 42\n", capture_output=True, text=True, timeout=30)
    finally:
        parts.unlink()
    assert r.returncode == 0, r.stderr
    assert "publish /arduino/us 42.0" in r.stdout
    assert json.loads(r.stdout[r.stdout.index("{"):])["us"]["state"] == "OK"


def test_ros2_setup_copies_files(tmp_path):
    out = rt.setup(tmp_path, json.loads((EXAMPLE / "wiring.json").read_text()))
    assert (tmp_path / "RosBridge.h").exists() and (tmp_path / "ros2" / "arduino_bridge_node.py").exists()
    assert {p["id"] for p in json.loads((tmp_path / "ros2" / "parts.json").read_text())} == {"us", "servo"}
    assert "bridge.sensor(\"us\")" in out


def test_example_header_is_the_same_as_the_shipped_one():
    assert (EXAMPLE / "RosBridge.h").read_text() == (ROOT / "ros2" / "RosBridge.h").read_text()


# ---------------------------------------------------------------- serial log

def test_serial_log_parses_plotter_styles(tmp_path):
    cols, rows, skipped = sl.to_rows([(0.0, "dist:10 pot:512"), (0.1, "boot ok"), (0.2, "dist:12,pot:500"),
                                      (0.3, "@D us 7"), (0.4, "1.5,2,3")])
    assert cols == ["dist", "pot", "us", "c1", "c2", "c3"] and len(rows) == 4 and skipped == 1
    sl.write_csv(tmp_path / "a.csv", cols, rows)
    assert (tmp_path / "a.csv").read_text().splitlines()[0] == "t,dist,pot,us,c1,c2,c3"
    page = sl.plot_html("t", cols, rows)
    assert page.count("<polyline") == 6 and "prefers-color-scheme" in page
    assert sl.stats(["dist"], rows) == ["dist: n=2 min=10 max=12 mean=11 last=12"]


# ---------------------------------------------------------------- scaffold + memory

def test_scaffold_makes_a_project(tmp_path):
    folder, made = scaffold.new_project(tmp_path, "Line Bot", "nano33iot",
                                        [{"id": "servo", "type": "servo", "label": "SG90", "pin": "D3"}, "HC-SR04"], ros2=True)
    assert set(made) >= {"Line_Bot.ino", "sketch.yaml", "wiring.json", "README.md", "libraries.lock"}
    assert "arduino:samd:nano_33_iot" in (folder / "sketch.yaml").read_text()
    readme = (folder / "README.md").read_text()
    assert "## Credits" in readme and "Co-Authored" not in readme
    ino = (folder / "Line_Bot.ino").read_text()
    assert 'bridge.actuator("servo", set_servo)' in ino and 'bridge.sensor("hc_sr04")' in ino
    with pytest.raises(FileExistsError):
        scaffold.new_project(tmp_path, "Line Bot")


def test_memory_warning():
    import arduino_mcp as m

    class Sk:
        ino = ROOT / "examples" / "serial_selftest" / "serial_selftest.ino"
    usage = ("Sketch uses 7000 bytes (2%) of program storage space. Maximum is 253952 bytes.\n"
             "Global variables use 7000 bytes (85%) of dynamic memory, leaving 1192 bytes for local variables. Maximum is 8192 bytes.")
    out = m._memory_warnings(usage, Sk)
    assert len(out) == 1 and "RAM 85%" in out[0] and "1192 bytes" in out[0]
    assert m._memory_warnings(usage.replace("(85%)", "(40%)"), Sk) == []


# ---------------------------------------------------------------- code index + explainer

import codeindex as ci  # noqa: E402

SRC = """#include <Servo.h>
// how far the arm may turn
const int MAX_ANGLE = 170;
volatile long ticks = 0;
Servo arm;
/* not a function: void fake() { } */
void onTick() { ticks++; }
// move the arm, clamped
void moveArm(int a) {
  if (a > MAX_ANGLE) { a = MAX_ANGLE; }
  arm.write(a);
}
class Blinker { public: void blink() const { digitalWrite(13, HIGH); } };
void setup() {
  arm.attach(9);
  attachInterrupt(digitalPinToInterrupt(2), onTick, RISING);
  moveArm(90);
}
void loop() { Serial.println("void nope() {"); moveArm(ticks % 180); }
"""


def _idx(tmp_path):
    d = tmp_path / "arm"
    d.mkdir()
    (d / "arm.ino").write_text(SRC)
    return d, ci.build_index(d)


def test_index_finds_functions_classes_pins_globals(tmp_path):
    _, idx = _idx(tmp_path)
    funcs = {i["name"]: i for i in idx["items"] if i["kind"] == "function"}
    assert set(funcs) == {"onTick", "moveArm", "blink", "setup", "loop"}   # no 'fake'/'nope' from comments/strings
    assert funcs["moveArm"]["line"] == 9 and funcs["moveArm"]["end"] == 12
    assert funcs["moveArm"]["about"] == "move the arm, clamped"
    assert funcs["blink"]["class"] == "Blinker"
    assert {g["name"] for g in idx["items"] if g["kind"] == "global"} == {"MAX_ANGLE", "ticks", "arm"}
    pins = [p["name"] for p in idx["items"] if p["kind"] == "pin"]
    assert "arm.attach(9)" in pins and any(p.startswith("attachInterrupt") for p in pins)


def test_explain_function(tmp_path):
    _, idx = _idx(tmp_path)
    out = ci.explain(idx, "moveArm")
    assert out.startswith("FUNCTION moveArm at arm.ino:9-12")
    assert "called by: loop, setup" in out and "MAX_ANGLE" in out and "arm" in out
    assert "handed over as a callback in: setup" in ci.explain(idx, "onTick")
    assert "not found" in ci.explain(idx, "nothing_here")


def test_header_line_numbers_point_at_the_code(tmp_path):
    d, _ = _idx(tmp_path)
    ino = d / "arm.ino"
    n = ci.write_header(ino)
    lines = ino.read_text().splitlines()
    for row in lines[:n]:
        m = __import__("re").search(r"(\w+)\s+line (\d+)$", row)
        if m and "attach" not in row:
            assert m.group(1) in lines[int(m.group(2)) - 1], row
    ci.write_header(ino)  # running again replaces the header, doesn't stack
    assert ino.read_text().count(ci.HEAD_START) == 1 and len(ino.read_text().splitlines()) == len(lines)


def test_header_lists_libraries_needed(tmp_path):
    d = tmp_path / "lib_sk"
    d.mkdir()
    ino = d / "lib_sk.ino"
    ino.write_text("#include <DHT.h>\n#include <Wire.h>\n// reads it\nvoid setup() {}\nvoid loop() {}\n")
    ci.write_header(ino)
    head = ino.read_text().split(ci.HEAD_END)[0]
    assert 'install "DHT sensor library"' in head and "built in" in head and "reads it" in head
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "bare.ino").write_text("void setup() {}\nvoid loop() {}\n")
    ci.write_header(bare / "bare.ino")
    assert "none: only built-in Arduino functions" in (bare / "bare.ino").read_text()


def test_one_part_on_two_pins_is_listed_once():
    import arduino_mcp as m
    src = ("const int S = A0;  // PART: Soil moisture sensor, signal AO -> A0\n"
           "const int P = 7;   // PART: Soil moisture sensor, power VCC -> D7\n"
           "void setup(){pinMode(P,OUTPUT);} void loop(){analogRead(S);}\n")
    plan = m._plan(src, "arduino:avr:mega")
    names = [n for n, _ in plan["parts"]]
    assert names.count("Soil moisture sensor") == 1 and not any("potentiometer" in n for n in names)
    assert not any(w in str(plan["tools"]).lower() for w in ("screwdriver", "stripper", "charger", "multimeter"))
