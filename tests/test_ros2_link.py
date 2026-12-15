"""ROS 2 bridge links: a pretend board (--sim), a board behind another program (--cmd, how a
Windows COM port is reached from WSL through serial_pipe.py), and the moisture sketch's topics."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = ROOT / "ros2" / "arduino_bridge_node.py"
FAKE_BOARD = r'''
import sys, time
for k in range(3):
    print("@PARTS soil:s,soil_raw:s,soil_dry:s,led:a", flush=True)
    print("@D soil 42.000", flush=True)
    print("@D soil_raw 720.000", flush=True)
    print("@D soil_dry 0.000", flush=True)
    print("raw:720 moisture:42 OK", flush=True)
    time.sleep(0.2)
line = sys.stdin.readline()            # a command from ROS 2
if line.startswith("@C led"):
    print("@OK led", flush=True)
time.sleep(0.5)
'''


def _parts(tmp_path):
    p = tmp_path / "parts.json"
    p.write_text(json.dumps([{"id": "soil", "kind": "sensor"}, {"id": "led", "kind": "actuator"}]))
    return p


def test_sim_board_publishes_every_sensor(tmp_path):
    out = subprocess.run([sys.executable, str(NODE), "--sim", "--echo", "2.2", "--parts", str(_parts(tmp_path))],
                         capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    assert out.count("publish /arduino/soil ") >= 2
    health = json.loads(out[out.index("{"):])
    assert health["soil"]["state"] == "OK"


def test_board_behind_a_program_like_serial_pipe(tmp_path):
    fake = tmp_path / "board.py"
    fake.write_text(FAKE_BOARD)
    out = subprocess.run([sys.executable, str(NODE), "--cmd", f'"{sys.executable}" "{fake}"', "--echo", "1.5",
                          "--parts", str(_parts(tmp_path))], capture_output=True, text=True, timeout=30,
                         stdin=subprocess.DEVNULL).stdout
    assert "publish /arduino/soil 42" in out and "publish /arduino/soil_raw 720" in out
    health = json.loads(out[out.index("{"):])
    assert health["soil"]["state"] == "OK" and health["soil_raw"]["state"] == "OK"
    assert "not in the wiring spec" not in health["soil_raw"]["why"]     # soil_* belongs to the soil part


def test_pipe_link_passes_commands_to_the_board(tmp_path):
    sys.path.insert(0, str(NODE.parent))
    import arduino_bridge_node as n
    fake = tmp_path / "board.py"
    fake.write_text(FAKE_BOARD)
    link = n.PipeLink([sys.executable, str(fake)])
    link.write(b"@C led 1\n")
    got, buf = "", b""
    import time
    end = time.time() + 5
    while time.time() < end and "@OK led" not in got:
        try:
            buf += link.read()
        except EOFError:
            break
        got = buf.decode()
    link.close()
    assert "@OK led" in got


def test_serial_pipe_reports_a_missing_port():
    out = subprocess.run([sys.executable, str(ROOT / "ros2" / "serial_pipe.py"), "COM_DOES_NOT_EXIST"],
                         capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout
    assert out.startswith("@PIPE_ERROR COM_DOES_NOT_EXIST")


def test_moisture_sketch_publishes_soil_topics_and_takes_led_commands():
    src = (ROOT / "examples" / "moisture_detector" / "moisture_detector.ino").read_text()
    for want in ('#include "RosBridge.h"', 'bridge.sensor("soil")', 'bridge.data("soil", percent)',
                 'bridge.data("soil_raw", raw)', 'bridge.actuator("led", setLed)', "bridge.update()"):
        assert want in src, want
    assert (ROOT / "examples" / "moisture_detector" / "RosBridge.h").exists()
    # the header's line index matches the [n] markers
    lines = src.splitlines()
    import re
    for a, b, n in re.findall(r"Lines (\d+)-(\d+)\s+\[(\d)\]", src):
        assert f"[{n}]" in lines[int(a) - 1], (n, lines[int(a) - 1])


def test_setup_copies_the_windows_pipe(tmp_path):
    import ros2_tools as rt
    rt.setup(tmp_path, {"parts": [{"id": "soil", "type": "sensor"}]})
    assert (tmp_path / "ros2" / "serial_pipe.py").exists()


def test_wsl_path():
    import ros2_tools as rt
    assert rt.wsl_path(r"E:\AI tutor\moisture\ros2") == "/mnt/e/AI tutor/moisture/ros2"


def test_setup_adds_the_topics_the_sketch_declares(tmp_path):
    import ros2_tools as rt
    import shutil
    shutil.copy(ROOT / "examples" / "moisture_detector" / "moisture_detector.ino", tmp_path / "moisture_detector.ino")
    rt.setup(tmp_path, {"parts": [{"id": "soil", "type": "sensor"}]})
    parts = {p["id"]: p["kind"] for p in json.loads((tmp_path / "ros2" / "parts.json").read_text())}
    assert parts == {"soil": "sensor", "soil_raw": "sensor", "soil_dry": "sensor", "led": "actuator"}
    out = subprocess.run([sys.executable, str(NODE), "--sim", "--echo", "1.5", "--parts", str(tmp_path / "ros2" / "parts.json")],
                         capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    for t in ("soil", "soil_raw", "soil_dry"):
        assert f"publish /arduino/{t} " in out


def test_diagnostics_never_stop_health():
    src = NODE.read_text()
    assert "never let /diagnostics stop /arduino/health" in src and "hardware_id=str(" in src


def test_actuator_stays_ok_between_commands():
    sys.path.insert(0, str(NODE.parent))
    import arduino_bridge_node as n
    c = n.BridgeCore({"led": {"kind": "actuator"}}, timeout=3)
    c.feed("@PARTS led:a", now=0)
    assert c.health(now=1)["led"]["state"] == "IDLE"
    c.feed("@OK led", now=2)
    for t in (4, 6, 8):
        c.feed("@PARTS led:a", now=t)          # the board lists its parts every 2 s
    assert c.health(now=9)["led"]["state"] == "OK"
    assert c.health(now=20)["led"]["state"] == "SILENT"   # board went quiet
