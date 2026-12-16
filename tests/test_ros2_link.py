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


def _viz():
    sys.path.insert(0, str(NODE.parent))
    import arduino_viz_node as v
    return v


MOIST = {"soil": {"id": "soil", "kind": "sensor", "label": "Soil moisture sensor"}, "led": {"id": "led", "kind": "actuator"},
         "soil_raw": {"id": "soil_raw", "kind": "sensor"}, "soil_dry": {"id": "soil_dry", "kind": "sensor"}}


def test_live_view_scene_has_board_parts_bars_and_status():
    v = _viz()
    sc = v.build_scene(MOIST, {"soil": 80, "soil_raw": 200, "soil_dry": 0}, {"soil": {"state": "OK"}}, {"led": 1}, "mega")
    texts = [d.get("text", "") for d in sc]
    assert "ARDUINO MEGA 2560" in texts
    assert any("80.0%" in t for t in texts) and any("raw\n200" in t for t in texts)
    assert sum(1 for d in sc if d["ns"] == "bars") == 3                     # soil, soil_dry, soil_raw under the soil part
    assert sum(1 for d in sc if d["ns"] == "parts") == 2                    # soil module + LED (sub-topics are not parts)
    led = next(d for d in sc if d["type"] == "sphere")
    assert led["rgba"][0] == 1.0                                            # lit
    soil = next(d for d in sc if d["ns"] == "parts" and d["type"] == "cube")
    assert soil["rgba"][2] > soil["rgba"][0]                                # wet = blue
    assert next(d for d in sc if d["ns"] == "status")["text"].split("\n")[0] == "soil:80.0%"


def test_led_auto_follows_dry_flag():
    v = _viz()
    sc = v.build_scene(MOIST, {"soil_dry": 1}, {}, {"led": -1})
    assert any(d.get("text", "").startswith("led: ON (auto)") for d in sc)
    sc = v.build_scene(MOIST, {"soil_dry": 0}, {}, {"led": -1})
    assert any(d.get("text", "").startswith("led: off (auto)") for d in sc)


def test_rviz_config_and_gazebo_world():
    v = _viz()
    cfg = v.rviz_config(camera=True, gazebo=True)
    assert "/arduino/markers" in cfg and "/arduino/camera/image_raw" in cfg and "/arduino/gazebo/image" in cfg
    assert "Fixed Frame: arduino" in cfg
    import xml.dom.minidom
    sdf = v.world_sdf(MOIST, "mega")
    xml.dom.minidom.parseString(sdf)                                        # valid XML
    assert "<topic>arduino/gazebo/image</topic>" in sdf and "gz-sim-sensors-system" in sdf


def test_camera_pipe_frames(tmp_path):
    v = _viz()
    fake = tmp_path / "cam.py"
    fake.write_text("import struct,sys\nd=bytes(2*2*3)\nfor _ in range(2): sys.stdout.buffer.write(struct.pack('<4sHHI',b'FRM0',2,2,len(d))+d)\nsys.stdout.flush()\n")
    cam = v.CameraPipe([sys.executable, str(fake)])
    it = cam.frames()
    assert next(it)[:2] == (2, 2) and next(it)[:2] == (2, 2)
    import pytest
    with pytest.raises(EOFError):
        next(it)


def test_viz_print_runs_without_ros(tmp_path):
    p = tmp_path / "parts.json"
    p.write_text(json.dumps(list(MOIST.values())))
    out = subprocess.run([sys.executable, str(NODE.parent / "arduino_viz_node.py"), "--print", "--parts", str(p),
                          "--values", '{"soil": 40}'], capture_output=True, text=True, timeout=30).stdout
    assert "ARDUINO MEGA 2560" in out and "40.0%" in out


def test_view_action_in_tool_and_dashboard():
    src = (ROOT / "arduino_mcp.py").read_text()
    assert 'if a == "view":' in src and "view_stop" in src
    js = (ROOT / "ide-extension" / "extension.js").read_text()
    assert 'data-a="rviz"' in js and 'action: "view"' in js
    assert (ROOT / "skills" / "ros2-live-view" / "SKILL.md").exists()


def test_text_is_split_into_words_for_rviz():
    v = _viz()
    sc = v.split_words([dict(ns="t", id=1, type="text", pos=(0.1, 0, 0.05), scale=(0, 0, 0.01), rgba=(1, 1, 1, 1),
                             text="ARDUINO MEGA 2560\nsoil:40%")])
    assert [d["text"] for d in sc] == ["ARDUINO", "MEGA", "2560", "soil:40%"]
    assert len({d["id"] for d in sc}) == 4
    assert all(d["pos"][0] == 0.1 for d in sc)                       # one column, never diagonal
    zs = [d["pos"][2] for d in sc]
    assert zs == sorted(zs, reverse=True)                            # read top to bottom


def test_gazebo_world_only_real_parts():
    v = _viz()
    sdf = v.world_sdf(MOIST, "mega")
    assert sdf.count('name="parts_') == 2                            # soil module + LED, nothing extra


def test_view_command_keeps_ros_env_in_foreground(tmp_path, monkeypatch):
    """`source x && cd y && gz sim &` would put the source in the background job: the viz node then runs
    without ROS 2. The setup must end with `;` before the background jobs start."""
    import ros2_tools as rt
    ros = tmp_path / "ros2"
    ros.mkdir()
    (ros / "parts.json").write_text(json.dumps([{"id": "soil", "kind": "sensor"}]))
    seen = {}

    class P:
        pid, returncode = 1, None
        def __init__(self, cmd, **kw): seen["cmd"] = cmd
        def poll(self): return None
    monkeypatch.setattr(rt, "find_ros2", lambda: ["wsl", "-d", "X", "-e", "bash", "-lc"])
    monkeypatch.setattr(rt.subprocess, "Popen", P)
    monkeypatch.setattr(rt.time, "sleep", lambda s: None)
    monkeypatch.setattr(rt, "_view_pidfile", lambda: tmp_path / "view.json")
    rt.start_view(tmp_path, gazebo=True)
    script = seen["cmd"][-1]
    assert "|| exit 1;" in script and "gz sim -s" in script
    assert script.index("|| exit 1;") < script.index("gz sim")
