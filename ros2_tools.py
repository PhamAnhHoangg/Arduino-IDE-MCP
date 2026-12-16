"""MCP side of the ROS 2 bridge: set a project up for ROS 2, and the
missing-part check (which parts a project needs vs which ones answer)."""
import importlib.util
import json
import re
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROS_DIR = HERE / "ros2"
DISTRO = os.environ.get("ROS_DISTRO", "jazzy")

# wiring-spec part type -> how it shows up in ROS 2
_KIND = {"servo": "actuator", "motor": "actuator", "led": "actuator", "generic": "sensor",
         "dip": "passive", "power": "passive", "resistor": "passive", "battery9v": "passive"}
_NOT_COMPONENTS = {"laptop"}  # the computer is not a project part


def core():
    """Load BridgeCore from the node file, so both use the same logic."""
    spec = importlib.util.spec_from_file_location("arduino_bridge_node", ROS_DIR / "arduino_bridge_node.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def expected_parts(spec: dict) -> dict:
    out = {}
    for p in spec.get("parts", []):
        t = p.get("type", "generic")
        if t in _NOT_COMPONENTS or not p.get("id"):
            continue
        out[p["id"]] = {"kind": p.get("kind") or _KIND.get(t, "sensor"),
                        "label": p.get("label") or p["id"], "type": t}
    return out


def sketch_parts(folder) -> dict:
    """bridge.sensor("x") / bridge.actuator("x", fn) calls in the folder's sketches."""
    out = {}
    for ino in sorted(Path(folder).glob("*.ino")):
        src = ino.read_text(encoding="utf-8", errors="replace")
        for kind, pid in re.findall(r'\bbridge\.(sensor|actuator)\(\s*"([^"]+)"', src):
            out.setdefault(pid, kind)
    return out


def load_spec(wiring: str | dict | list) -> dict:
    if isinstance(wiring, dict):
        return wiring
    if isinstance(wiring, list):
        return {"parts": wiring}
    p = Path(str(wiring)).expanduser()
    if p.is_dir():
        for name in ("wiring.json", "spec.json", "parts.json"):
            if (p / name).exists():
                p = p / name
                break
    if not p.is_file():
        raise FileNotFoundError(f"No wiring spec at {p}. Give wiring = a wiring.json path or a parts list.")
    data = json.loads(p.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"parts": data}


def setup(folder: Path, spec: dict, port: str = "") -> str:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROS_DIR / "RosBridge.h", folder / "RosBridge.h")
    ros = folder / "ros2"
    ros.mkdir(exist_ok=True)
    shutil.copy2(ROS_DIR / "arduino_bridge_node.py", ros / "arduino_bridge_node.py")
    for name in ("serial_pipe.py", "arduino_viz_node.py", "camera_pipe.py"):
        shutil.copy2(ROS_DIR / name, ros / name)
    parts = expected_parts(spec)
    for pid, kind in sketch_parts(folder).items():     # names the sketch itself declares, e.g. soil_raw
        parts.setdefault(pid, {"kind": kind, "label": pid, "type": "sketch"})
    (ros / "parts.json").write_text(json.dumps(
        [{"id": k, **v} for k, v in parts.items()], indent=1), encoding="utf-8")
    sensors = [k for k, v in parts.items() if v["kind"] == "sensor"]
    acts = [k for k, v in parts.items() if v["kind"] == "actuator"]
    lines = [
        f"ROS 2 SETUP in {folder}: RosBridge.h (sketch side), ros2/arduino_bridge_node.py, ros2/parts.json ({len(parts)} parts)",
        "In the sketch: #include \"RosBridge.h\", RosBridge bridge; bridge.begin(Serial) in setup(), bridge.update() in loop().",
    ]
    if sensors:
        lines.append("Sensors: " + ", ".join(f'bridge.sensor("{s}") then bridge.data("{s}", value) / bridge.error("{s}", "why")' for s in sensors))
    if acts:
        lines.append("Actuators: " + ", ".join(f'bridge.actuator("{a}", setFn) and bridge.ok("{a}") in setFn' for a in acts))
    lines.append(f"Run on the PC: python3 ros2/arduino_bridge_node.py --port {port or 'COM7 (or /dev/ttyACM0)'} --parts ros2/parts.json")
    lines.append("Then: ros2 topic list | ros2 topic echo /arduino/health | ros2 topic pub /arduino/<part>/cmd std_msgs/msg/Float32 \"{data: 90}\"")
    lines.append(install_hint())
    return "\n".join(lines)


def install_hint() -> str:
    if find_ros2():
        return f"ROS 2 found ({' '.join(find_ros2())})."
    return (f"ROS 2 NOT FOUND on this computer. Install ROS 2 {DISTRO.capitalize()}: Windows = WSL2 Ubuntu 24.04 + "
            f"'sudo apt install ros-{DISTRO}-ros-base python3-serial' and usbipd-win to pass the Arduino's USB to WSL "
            f"(or the native Windows ROS 2 install); Ubuntu = the same apt packages. "
            f"Until then the check reads the board over Serial instead.")


_WSL = {}


def wsl_distro() -> str | None:
    """The WSL distro that has ROS 2 (/opt/ros/<distro>), any of them, not only the default."""
    if "d" in _WSL:
        return _WSL["d"]
    _WSL["d"] = None
    if sys.platform != "win32" or not shutil.which("wsl"):
        return None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        raw = subprocess.run(["wsl", "-l", "-q"], capture_output=True, timeout=20,
                             stdin=subprocess.DEVNULL, creationflags=flags).stdout
        names = [n.strip() for n in raw.decode("utf-16-le", "ignore").replace("\x00", "").splitlines() if n.strip()]
        for name in names:
            r = subprocess.run(["wsl", "-d", name, "-e", "test", "-f", f"/opt/ros/{DISTRO}/setup.bash"],
                               capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=flags)
            if r.returncode == 0:
                _WSL["d"] = name
                break
    except Exception:
        pass
    return _WSL["d"]


def find_ros2() -> list[str] | None:
    exe = shutil.which("ros2")
    if exe:
        return [exe]
    d = wsl_distro()
    return ["wsl", "-d", d, "-e", "bash", "-lc"] if d else None


def wsl_path(p) -> str:
    """C:\\x\\y -> /mnt/c/x/y (the same file seen from WSL)."""
    p = str(p)
    if len(p) > 1 and p[1] == ":":
        return "/mnt/" + p[0].lower() + p[2:].replace("\\", "/")
    return p


def _pidfile() -> Path:
    return Path.home() / ".arduino-mcp-ros2-bridge.json"


def start_bridge(folder: Path, port: str = "", sim: bool = False) -> str:
    """Start the bridge node in the background (no window): in WSL when ROS 2 lives there, reaching a
    Windows COM port through serial_pipe.py and this Python. Log: <folder>/ros2/bridge.log."""
    folder = Path(folder)
    ros = folder / "ros2"
    if not (ros / "arduino_bridge_node.py").exists() or not (ros / "serial_pipe.py").exists():
        return "Run ros2 setup for this project first (it copies the bridge files)."
    base = find_ros2()
    if not base:
        return install_hint()
    stop_bridge()
    src = ["--sim"] if sim else ["--port", port]
    if not sim and not port:
        return "Give the board's port (e.g. COM5), or sim=True to try it with a pretend board."
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log = open(ros / "bridge.log", "w", encoding="utf-8")
    if base[0] == "wsl":
        args = " ".join(f"'{a}'" for a in src + ["--parts", "parts.json", "--win-python", wsl_path(sys.executable)])
        cmd = base + [f"source /opt/ros/{DISTRO}/setup.bash && cd '{wsl_path(ros)}' && "
                      f"exec python3 -u arduino_bridge_node.py {args}"]
    else:
        cmd = [sys.executable, "-u", str(ros / "arduino_bridge_node.py"), *src, "--parts", str(ros / "parts.json")]
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                         cwd=str(ros))
    _pidfile().write_text(json.dumps({"pid": p.pid, "folder": str(folder), "wsl": base[0] == "wsl"}))
    import time
    time.sleep(4)
    out = (ros / "bridge.log").read_text(encoding="utf-8", errors="replace")
    if p.poll() is not None:
        return f"The bridge stopped right away. Its log:\n{out[-1500:]}"
    where = "a pretend board" if sim else port
    return (f"ROS 2 BRIDGE RUNNING (pid {p.pid}) on {where}" + (f", in WSL ({base[3]})" if base[0] == "wsl" else "")
            + f". Log: {ros / 'bridge.log'}\n" + out[-600:])


def stop_bridge() -> str:
    f = _pidfile()
    if not f.exists():
        return "No bridge was running."
    info = json.loads(f.read_text())
    f.unlink()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"], capture_output=True, timeout=20,
                           stdin=subprocess.DEVNULL, creationflags=flags)
            if info.get("wsl") and wsl_distro():   # the node itself lives in WSL
                subprocess.run(["wsl", "-d", wsl_distro(), "-e", "pkill", "-f", "arduino_bridge_node.py"],
                               capture_output=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=flags)
        else:
            os.kill(info["pid"], 15)
    except Exception as e:
        return f"Stopping the bridge: {e}"
    return "ROS 2 bridge stopped."


def _view_pidfile() -> Path:
    return Path.home() / ".arduino-mcp-ros2-view.json"


def _board_of(folder: Path) -> str:
    y = folder / "sketch.yaml"
    t = y.read_text(encoding="utf-8", errors="replace").lower() if y.exists() else ""
    return next((b for b in ("mega", "nano", "uno") if b in t), "mega")


def start_view(folder: Path, camera: int | None = None, gazebo: bool = False, gazebo_gui: bool = False) -> str:
    """Open the live 3D view: RViz2 with the board and parts drawn from parts.json, live from the bridge's
    topics. camera=0 adds the laptop webcam picture; gazebo=True also runs a Gazebo world of the build with a
    camera looking at it (no Gazebo window unless gazebo_gui=True). Runs in WSL when ROS 2 is there."""
    folder = Path(folder)
    ros = folder / "ros2"
    for name in ("arduino_viz_node.py", "camera_pipe.py"):       # older setups: add the new files
        if ros.is_dir() and not (ros / name).exists():
            shutil.copy2(ROS_DIR / name, ros / name)
    if not (ros / "parts.json").exists():
        return "Run ros2 setup for this project first (it writes ros2/parts.json)."
    base = find_ros2()
    if not base:
        return install_hint()
    stop_view()
    board = _board_of(folder)
    viz = ["python3", "-u", "arduino_viz_node.py", "--parts", "parts.json", "--board", board, "--rviz"]
    if camera is not None:
        viz += ["--camera", str(int(camera)), "--win-python", wsl_path(sys.executable) if base[0] == "wsl" else sys.executable]
    steps = []
    if gazebo or gazebo_gui:
        spec = importlib.util.spec_from_file_location("arduino_viz_node", ROS_DIR / "arduino_viz_node.py")
        vz = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vz)
        parts = {p["id"]: p for p in json.loads((ros / "parts.json").read_text(encoding="utf-8"))}
        (ros / "world.sdf").write_text(vz.world_sdf(parts, board), encoding="utf-8")
        viz.append("--gazebo")
        steps += ["gz sim -s -r --headless-rendering world.sdf &",
                  "ros2 run ros_gz_bridge parameter_bridge '/arduino/gazebo/image@sensor_msgs/msg/Image[gz.msgs.Image' &"]
        if gazebo_gui:
            steps.append("gz sim -g &")
    q = " ".join(f"'{a}'" for a in viz)
    script = " ".join(steps) + f" {q}; kill $(jobs -p) 2>/dev/null; pkill -f 'gz sim' 2>/dev/null; true"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log = open(ros / "view.log", "w", encoding="utf-8")
    if base[0] == "wsl":
        cmd = base + [f"source /opt/ros/{DISTRO}/setup.bash && cd '{wsl_path(ros)}' || exit 1; {script}"]
    else:
        cmd = ["bash", "-lc", f"cd '{ros}' || exit 1; {script}"]
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=flags, cwd=str(ros))
    _view_pidfile().write_text(json.dumps({"pid": p.pid, "wsl": base[0] == "wsl", "folder": str(folder)}))
    time.sleep(6)
    if p.poll() is not None:
        tail = (ros / "view.log").read_text(encoding="utf-8", errors="replace")[-800:]
        return f"LIVE VIEW DID NOT START (exit {p.returncode}). Log {ros / 'view.log'}:\n{tail}"
    extra = (", the webcam picture" if camera is not None else "") + \
            (", a Gazebo world with a camera looking at the build" if gazebo or gazebo_gui else "")
    return (f"LIVE VIEW RUNNING: RViz2 shows the {board} and {len(json.loads((ros / 'parts.json').read_text()))} parts, "
            f"coloured by health, with live value bars{extra}. It follows the bridge (ros2 start). "
            f"Closing the RViz2 window ends it; or ros2 action view_stop. Log: {ros / 'view.log'}")


def stop_view() -> str:
    f = _view_pidfile()
    if not f.exists():
        return "No live view running."
    info = json.loads(f.read_text())
    f.unlink()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"], capture_output=True, timeout=20,
                           stdin=subprocess.DEVNULL, creationflags=flags)
        else:
            os.kill(info["pid"], 15)
        if info.get("wsl") and wsl_distro():
            for pat in ("arduino_viz_node.py", "rviz2 -d", "gz sim", "parameter_bridge /arduino/gazebo"):
                subprocess.run(["wsl", "-d", wsl_distro(), "-e", "pkill", "-f", pat], capture_output=True, timeout=20,
                               stdin=subprocess.DEVNULL, creationflags=flags)
    except Exception as e:
        return f"Stopping the live view: {e}"
    return "Live view closed."


def topics(seconds: float = 4) -> str:
    """What ROS 2 sees: the /arduino topics and one value of each."""
    code, out = ros2(["topic", "list"])
    if code != 0:
        return f"ros2 topic list failed: {out.strip()[:300]}"
    names = [t for t in out.split() if t.startswith("/arduino/") and t.count("/") == 2
             and t not in ("/arduino/health", "/arduino/markers")]
    lines = [f"ROS 2 TOPICS: {', '.join(names) or 'no /arduino topics (is the bridge running?)'}"]
    for t in names:
        c, v = ros2(["topic", "echo", "--once", t, "std_msgs/msg/Float32"], seconds + 6)
        val = next((l.split(":", 1)[1].strip() for l in v.splitlines() if l.strip().startswith("data:")), "no value")
        lines.append(f"  {t} = {val}")
    if "/arduino/health" in out.split():
        c, v = ros2(["topic", "echo", "--once", "--full-length", "/arduino/health", "std_msgs/msg/String"], seconds + 6)
        val = next((l.split(":", 1)[1].strip() for l in v.splitlines() if l.strip().startswith("data:")), "no value")
        lines.append(f"  /arduino/health = {val[:600]}")
    return "\n".join(lines)


def ros2(args: list[str], timeout: float = 10) -> tuple[int, str]:
    base = find_ros2()
    if not base:
        return -1, "ros2 not found"
    if base[0] == "wsl":
        cmd = base + [f"source /opt/ros/{DISTRO}/setup.bash && ros2 " + " ".join(args)]
    else:
        cmd = base + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout}s"


def health_from_ros(parts: dict) -> tuple[dict | None, str]:
    """Ask the running bridge node. Returns (health, note)."""
    code, topics = ros2(["topic", "list"])
    if code != 0:
        return None, f"ros2 topic list failed: {topics.strip()[:200]}"
    names = set(topics.split())
    if "/arduino/health" not in names:
        return None, ("ROS 2 is running but the bridge node is not (no /arduino/health topic). "
                      "Start: python3 ros2/arduino_bridge_node.py --port <port> --parts ros2/parts.json")
    code, out = ros2(["topic", "echo", "--once", "--full-length", "/arduino/health", "std_msgs/msg/String"], 8)
    try:
        h = json.loads(out[out.index("{"):out.rindex("}") + 1])
    except Exception:
        return None, f"could not read /arduino/health: {out[:200]}"
    missing_topics = [f"/arduino/{p}" for p, v in parts.items()
                      if v["kind"] == "sensor" and f"/arduino/{p}" not in names]
    note = "via ROS 2 (/arduino/health)"
    if missing_topics:
        note += "; no topic yet for " + ", ".join(missing_topics)
    return h, note


def health_from_lines(parts: dict, lines: list[str], timeout: float = 3.0) -> dict:
    c = core().BridgeCore(parts, timeout)
    for ln in lines:
        c.feed(ln)
    return c.health()


ORDER = ["NO_BOARD", "NOT_IN_SKETCH", "NEVER", "ERROR", "SILENT", "BY_EYE", "IDLE", "OK"]
FIX = {
    "NO_BOARD": "Is the board on this port, with a RosBridge sketch uploaded? Nothing came from it.",
    "NOT_IN_SKETCH": "Add it in the sketch: bridge.sensor()/bridge.actuator() + bridge.data()/ok()/error().",
    "NEVER": "Check it is plugged in, on the right pin (see the wiring steps), and has power + GND.",
    "ERROR": "Read the board's reason above; usually a loose wire, no power, or wrong pin.",
    "SILENT": "It worked and stopped: wiggle its wires, check the GND and power rail.",
    "BY_EYE": "Can't report electrically: look that it is on the breadboard as in the wiring steps.",
}


def report(title: str, parts: dict, health: dict, note: str) -> str:
    n_active = [p for p, v in health.items() if v["state"] != "BY_EYE"]
    ok = [p for p in n_active if health[p]["state"] in ("OK", "IDLE")]
    lines = [f"MISSING-PART CHECK {title}: {len(ok)} of {len(n_active)} parts that can report are answering ({note})"]
    for pid in sorted(health, key=lambda p: (ORDER.index(health[p]["state"]) if health[p]["state"] in ORDER else 0, p)):
        row = health[pid]
        val = f" = {row['value']:g}" if "value" in row else ""
        lines.append(f"  {row['state']:<13} {pid} ({row['label']}, {row['kind']}){val}  {row['why']}".rstrip())
    bad = {row["state"] for row in health.values() if row["state"] not in ("OK", "IDLE")}
    fixes = [f"- {s}: {FIX[s]}" for s in ORDER if s in bad and s in FIX]
    if fixes:
        lines.append("FIX:")
        lines += fixes
    return "\n".join(lines)
