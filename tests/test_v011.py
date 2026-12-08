"""v0.11 tools: plot, pin_check, simulate, library find/lock, calibrate, size, selftest.

Everything here runs without a real board: a fake arduino-cli and, on Linux/macOS, a
pseudo-terminal that answers like a board (tests/fakes.py)."""
import asyncio
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import calibrate as cal  # noqa: E402
import libfinder as lf  # noqa: E402
import pins  # noqa: E402
import plotter  # noqa: E402
import sizereport as sr  # noqa: E402
import wokwi  # noqa: E402
from fakes import FakeBoard, fake_cli  # noqa: E402

posix_only = pytest.mark.skipif(os.name == "nt", reason="fake board uses a pseudo-terminal")
EXAMPLE = ROOT / "examples" / "ros2_bridge"


# ---------------------------------------------------------------- plotter

def test_plotter_live_page_and_save(tmp_path):
    chunks = [b"boot ok\n", b"temp:20.5 light:3\n", b"temp:21", b".0 light:4\n", b"1,2\n"]
    p = plotter.Plotter(lambda: chunks.pop(0) if chunks else b"", "t", tmp_path).start()
    time.sleep(0.3)
    page = urllib.request.urlopen(p.url, timeout=5).read().decode()
    data = json.loads(urllib.request.urlopen(p.url + "data?since=1", timeout=5).read())
    assert "<canvas" in page and "prefers-color-scheme" in page
    assert data["cols"] == ["temp", "light", "c1", "c2"] and data["n"] == 3 and len(data["rows"]) == 2
    assert data["rows"][0]["temp"] == 21.0                     # line split across two reads
    res = p.stop()
    assert res["rows"] == 3 and res["skipped"] == 1 and res["csv"].exists() and res["page"].exists()
    assert "temp: n=2 min=20.5 max=21" in res["stats"][0]


# ---------------------------------------------------------------- pin conflicts

def test_wiring_conflicts_two_parts_one_pin_and_pwm():
    spec = json.loads((EXAMPLE / "wiring.json").read_text())
    assert pins.check_wiring_conflicts(spec, "arduino:avr:mega") == []
    spec["parts"].append({"id": "m", "type": "motor", "label": "TT motor"})
    spec["steps"][0]["wires"] += [["m.1", "pin:7"], ["m.2", "pin:22"], ["pin:80", "j3"]]
    notes = "\n".join(pins.check_wiring_conflicts(spec, "arduino:avr:mega"))
    assert "pin 7 is wired to 2 parts (TT motor, HC-SR04)" in notes
    assert "TT motor needs PWM" in notes and "pin 22" in notes
    assert "pin 80, which the Mega 2560 does not have" in notes


def test_pin_table_shows_code_names_and_wires():
    spec = json.loads((EXAMPLE / "wiring.json").read_text())
    rows = pins.pin_table((EXAMPLE / "ros2_bridge.ino").read_text(), "arduino:avr:mega", spec)
    assert rows[0].startswith("pin   3 [PWM,IRQ]") and "SERVO_PIN" in rows[0] and "servo.SIG" in rows[0]


# ---------------------------------------------------------------- wokwi

DIAGRAM = {"version": 1, "parts": [
    {"type": "wokwi-arduino-uno", "id": "uno"}, {"type": "wokwi-servo", "id": "sv"},
    {"type": "wokwi-led", "id": "led1"}, {"type": "wokwi-text", "id": "t"}],
    "connections": [["uno:9", "sv:PWM", "orange", []], ["uno:5V", "sv:V+", "red", []],
                    ["uno:GND.1", "sv:GND", "black", []], ["uno:9", "led1:A", "green", []]]}


def test_wokwi_diagram_to_spec_finds_conflicts():
    spec = wokwi.to_spec(DIAGRAM)
    assert wokwi.fqbn_for(DIAGRAM) == "arduino:avr:uno" and spec["board"] == "uno"
    assert {p["id"]: p["type"] for p in spec["parts"]} == {"sv": "servo", "led1": "led"}
    assert ["pin:GND", "sv.GND"] in spec["steps"][0]["wires"]
    assert any("pin 9 is wired to 2 parts" in n for n in pins.check_wiring_conflicts(spec))
    assert wokwi.can_simulate("arduino:avr:uno") and not wokwi.can_simulate("arduino:samd:nano_33_iot")


def test_wokwi_command_and_verdict(tmp_path):
    cmd = wokwi.command("wokwi-cli", tmp_path, 5, "READY", "PANIC")
    assert cmd[:3] == ["wokwi-cli", "--timeout", "5000"] and "--expect-text" in cmd and cmd[-1] == str(tmp_path)
    assert wokwi.verdict(0, "", "READY\n", ["READY"], []) == "PASS"
    assert wokwi.verdict(42, "", "boot\n", ["READY"], []).startswith("FAIL: never saw")
    assert wokwi.verdict(0, "", "PANIC\n", [], ["PANIC"]).startswith("FAIL: saw")
    assert "token" in wokwi.verdict(1, "Error: Unauthorized token", "", [], [])


# ---------------------------------------------------------------- library finder

SEARCH = json.dumps({"libraries": [
    {"name": "DHT sensor library", "latest": {"version": "1.4.6", "sentence": "DHT11/22", "provides_includes": ["DHT.h", "DHT_U.h"]}},
    {"name": "DHTlib", "releases": {"0.1.9": {"sentence": "old"}, "0.1.35": {"sentence": "DHT lib", "provides_includes": ["dht.h"]}}}]})


def test_library_headers_and_matching():
    src = '#include <Servo.h>\n#include <Wire.h>\n#include "mine.h"\n// #include <Nope.h>\n#include <DHT.h>'
    assert lf.headers(src) == ["DHT", "Servo"]
    res = lf.parse_search(SEARCH)
    assert res[1]["version"] == "0.1.35"                       # newest release, numeric order
    assert lf.best_match("DHT", res)["name"] == "DHT sensor library"
    inst = lf.parse_installed(json.dumps({"installed_libraries": [{"library": {"name": "Servo", "version": "1.2.2", "provides_includes": ["Servo.h"]}}]}))
    assert lf.installed_for("Servo", inst) == "Servo" and lf.installed_for("DHT", inst) == ""
    assert "DHT sensor library 1.4.6 <DHT.h, DHT_U.h>" in lf.fmt_search(res)


def test_profile_written_into_sketch_yaml_keeps_other_lines(tmp_path):
    (tmp_path / "sketch.yaml").write_text("default_fqbn: arduino:avr:mega\ndefault_port: COM5\n")
    lf.write_profile(tmp_path, "arduino:avr:mega", "arduino:avr", "1.8.6", [("Servo", "1.2.2")])
    lf.write_profile(tmp_path, "arduino:avr:mega", "arduino:avr", "1.8.6", [("Servo", "1.2.2"), ("DHT sensor library", "1.4.6")])
    txt = (tmp_path / "sketch.yaml").read_text()
    assert txt.startswith("default_fqbn: arduino:avr:mega\ndefault_port: COM5\n")
    assert txt.count("pinned:") == 1 and "      - platform: arduino:avr (1.8.6)" in txt
    assert lf.read_profile(tmp_path) == ["Servo@1.2.2", "DHT sensor library@1.4.6"]


# ---------------------------------------------------------------- calibrator

class SimServo:
    """A servo whose end stops are at 12 and 168 degrees; current rises when it pushes on them."""
    def __init__(self):
        self.a, self.d, self.enc = 90, 0, 0

    def __call__(self, cmd):
        if cmd[0] == "S":
            self.a = int(cmd[1:])
        if cmd[0] == "D":
            self.d = int(cmd[1:])
        if cmd == "R":
            self.enc += self.d if self.d >= 35 else 0
            return f"R {500 if not 12 <= self.a <= 168 else 120} {self.enc}"
        return "OK"


def test_servo_sweep_finds_stops_and_backs_off():
    res = cal.sweep_servo(SimServo(), step=5)
    assert res["feedback"] and res["min"] == 18 and res["max"] == 162   # stall at 10/170, back off step + 3


def test_sweep_without_feedback_returns_full_range():
    res = cal.sweep_servo(lambda c: "R -1 0" if c == "R" else "OK", lo=10, hi=170)
    assert not res["feedback"] and (res["min"], res["max"]) == (10, 170)


def test_motor_start_duty():
    res = cal.sweep_motor(SimServo(), top=100, step=5)
    assert res["feedback"] and res["min"] == 35


def test_calibrator_sketches():
    s = cal.calibrator_sketch("servo", "pin", 9, "A0")
    assert "s.attach(9);" in s and "analogRead(A0)" in s and "CAL READY" in s
    c = cal.calibrator_sketch("motor", "carrier", channel=2)
    assert "controller.begin();" in c and "M2.setDuty(v);" in c and "encoder2.getRawCount()" in c and "controller.ping();" in c


def test_write_limits_insert_then_replace(tmp_path):
    ino = tmp_path / "arm.ino"
    ino.write_text("#include <Servo.h>\nServo s;\nvoid setup(){}\nvoid loop(){}\n")
    cal.write_limits(ino, "arm", 15, 160)
    txt = ino.read_text()
    assert txt.index("const int ARM_MIN = 15;") > txt.index("#include") and "ARM_MAX = 160;" in txt
    cal.write_limits(ino, "arm", 20, 150)
    txt = ino.read_text()
    assert txt.count("ARM_MIN") == 1 and "ARM_MIN = 20;" in txt and "ARM_MAX = 150;" in txt


# ---------------------------------------------------------------- size report

def test_size_parsing_and_warnings():
    u = sr.parse_usage("Sketch uses 240000 bytes (94%) of program storage space. Maximum is 253952 bytes.\n"
                       "Global variables use 7600 bytes (92%) of dynamic memory, leaving 592 bytes for local variables. Maximum is 8192 bytes.")
    assert u["flash_pct"] == 94 and u["ram_left"] == 592
    text = "\n".join(sr.lines("x.ino", "arduino:avr:mega", u))
    assert "NEAR LIMIT: flash 94%" in text and "NEAR LIMIT: RAM 92%" in text
    samd = sr.parse_usage("Sketch uses 14000 bytes (5%) of program storage space. Maximum is 262144 bytes.\nGlobal variables use 3000 bytes of dynamic memory.")
    assert samd["ram"] == 3000 and "ram_pct" not in samd


def test_size_nm_symbols():
    flash, ram = sr.parse_nm("00000100 00000400 T loop\n00800100 00000200 B buffer\n00000010 00000020 t setup\nbad line")
    assert flash[0] == (1024, "loop") and ram == [(512, "buffer")]


# ---------------------------------------------------------------- through the MCP server

def _call(tmp_path, calls, extra_env=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), **(extra_env or {})}
    env.pop("WOKWI_CLI_TOKEN", None)
    env["PATH"] = str(tmp_path / "nobin") + os.pathsep + os.path.dirname(sys.executable)  # no real wokwi-cli
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "arduino_mcp.py")], env=env)

    async def run():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return [(await s.call_tool(n, a)).content[0].text for n, a in calls]
    return asyncio.run(run())


def _project(tmp_path, name="bot", code=None, diagram=None):
    d = tmp_path / name
    d.mkdir()
    (d / f"{name}.ino").write_text(code or "#include <Servo.h>\n#include <DHT.h>\nServo s;\nconst int LED_PIN = 9;\n"
                                   "void setup(){ Serial.begin(115200); s.attach(9); pinMode(LED_PIN, OUTPUT); }\n"
                                   "void loop(){ analogWrite(4, 100); }\n")
    (d / "sketch.yaml").write_text("default_fqbn: arduino:avr:uno\n")
    if diagram:
        (d / "diagram.json").write_text(json.dumps(diagram))
    return d


def test_offline_tools_through_mcp(tmp_path):
    env = fake_cli(tmp_path / "cli")
    d = _project(tmp_path, diagram=DIAGRAM)
    out = _call(tmp_path, [
        ("pin_check", {"sketch_path": str(d)}),
        ("simulate", {"sketch_path": str(d), "expect": ["READY"]}),
        ("library", {"find": str(d)}),
        ("library", {"find": str(d), "install": True}),
        ("library", {"lock": str(d)}),
        ("library", {"search": "dht"}),
        ("size", {"sketch_path": str(d)}),
        ("plot", {"lines": ["dist:10 pot:500", "hello", "dist:12 pot:480"], "name": "given"}),
        ("calibrate", {"action": "save", "sketch_path": str(d), "name": "arm", "min": 15, "max": 165}),
    ], env)
    pc, sim, find, inst, lock, search, size_, plot_, save = out
    assert pc.startswith("PIN CHECK bot.ino (Uno/Nano, wiring from diagram.json): ")
    assert "pin 9 is wired to 2 parts" in pc and "pin 4, which has no PWM" in pc and "PINS:" in pc
    assert sim.startswith("RESULT: NOT SIMULATED (wokwi-cli is not installed)") and "DIAGRAM CHECK" in sim and "WOKWI_CLI_TOKEN" in sim
    assert "MISSING DHT.h -> DHT sensor library 1.4.6" in find and "ok   Servo.h -> Servo 1.2.2" in find
    assert "NEW  DHT.h -> DHT sensor library@1.4.6 installed" in inst
    assert "LOCKED 2 libraries" in lock and "profile 'pinned'" in lock
    assert lf.read_profile(d) == ["DHT sensor library@1.4.6", "Servo@1.2.2"]
    assert (d / "sketch.yaml").read_text().startswith("default_fqbn: arduino:avr:uno")
    assert search.startswith("- DHT sensor library 1.4.6: ") and "DHTlib" in search   # real index lists no headers for it
    assert "flash" in size_ and "RAM" in size_ and "bot.ino (arduino:avr:uno)" in size_
    assert plot_.startswith("PLOT: 2 samples") and "(1 text lines skipped)" in plot_
    assert (tmp_path / "Documents" / "arduino-mcp-sketches" / "logs" / "given.html").exists()
    assert save.startswith("SAVED in bot.ino: ARM_MIN = 15, ARM_MAX = 165") and "ARM_MIN = 15;" in (d / "bot.ino").read_text()


def test_size_for_a_folder_of_sketches_warns_near_limit(tmp_path):
    env = fake_cli(tmp_path / "cli")
    root = tmp_path / "all"
    root.mkdir()
    _project(root, "small", "void setup(){}\nvoid loop(){}\n")
    _project(root, "big", "char BIG_BUFFER[7000];\nvoid setup(){}\nvoid loop(){}\n")
    _project(root, "broken", "void setup(){ syntax error here }\nvoid loop(){}\n")
    out = _call(tmp_path, [("size", {"sketch_path": str(root)})], env)[0]
    assert "small.ino (arduino:avr:uno)" in out and "big.ino (arduino:avr:uno)" in out
    assert "NEAR LIMIT: RAM 92%" in out and out.count("NEAR LIMIT") == 1
    assert "broken.ino (arduino:avr:uno): COMPILE FAILED" in out


@posix_only
def test_board_tools_with_a_fake_board(tmp_path):
    env = fake_cli(tmp_path / "cli")
    board = FakeBoard(uploaded=Path(env["FAKE_UPLOADED"]), program="plot")
    env["FAKE_PORT"] = board.port
    try:
        out = _call(tmp_path, [
            ("selftest", {}),
            ("plot", {"action": "start", "name": "live"}),
            ("plot", {"action": "status"}),
            ("plot", {"action": "stop"}),
            ("plot", {"seconds": 1, "name": "timed"}),
            ("selftest", {"upload": True}),
            ("calibrate", {"action": "sweep", "pin": 9, "sense_pin": "A0", "step": 10}),
            ("calibrate", {"action": "move", "angle": 45}),
            ("calibrate", {"action": "sweep", "kind": "motor", "driver": "carrier", "channel": 1, "step": 10}),
        ], env)
    finally:
        board.close()
    st1, start, status, stop, timed, st2, sweep, move, motor = out
    assert st1.startswith("SELFTEST: PASS") and "PASS  board detected: Arduino Mega or Mega 2560" in st1
    assert "PASS  core installed: arduino:avr 1.8.6" in st1 and "PASS  serial port opens" in st1
    assert start.startswith("LIVE PLOT: http://127.0.0.1:") and "LIVE on" in status
    assert stop.startswith("PLOT ") and "temp: n=" in stop and "light: n=" in stop
    assert timed.startswith("PLOT ") and "temp" in timed
    assert st2.startswith("SELFTEST: PASS") and "got READY + pong" in st2
    assert "FOUND servo limits: min 23, max 157" in sweep and "Calibrator sketch uploaded" in sweep
    assert move.startswith("MOVED to 45: OK S 45") and "uploaded" not in move
    assert "FOUND motor start duty: 30" in motor


def test_selftest_without_board(tmp_path):
    env = fake_cli(tmp_path / "cli")
    env["FAKE_PORT"] = ""
    out = _call(tmp_path, [("selftest", {})], env)[0]
    assert out.startswith("SELFTEST: FAIL") and "PASS  arduino-cli: 1.1.1" in out and "FAIL  board detected" in out


def test_stepper_constructor_pins_count_as_used():
    src = "#include <Stepper.h>\nStepper m(2048, 8, 10, 9, 11);\nvoid setup(){}\nvoid loop(){}"
    uses, _ = pins.pin_uses(src, "arduino:avr:uno")
    assert all(uses[n] == {"stepper"} for n in (8, 9, 10, 11))
