"""MCP side of the ROS 2 bridge: set a project up for ROS 2, and the
missing-part check (which parts a project needs vs which ones answer)."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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
    parts = expected_parts(spec)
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


def find_ros2() -> list[str] | None:
    exe = shutil.which("ros2")
    if exe:
        return [exe]
    if sys.platform == "win32" and shutil.which("wsl"):
        try:
            r = subprocess.run(["wsl", "-e", "bash", "-lc", f"test -f /opt/ros/{DISTRO}/setup.bash && echo yes"],
                               capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            if "yes" in r.stdout:
                return ["wsl", "-e", "bash", "-lc"]
        except Exception:
            pass
    return None


def ros2(args: list[str], timeout: float = 10) -> tuple[int, str]:
    base = find_ros2()
    if not base:
        return -1, "ros2 not found"
    if base[0] == "wsl":
        cmd = base + [f"source /opt/ros/{DISTRO}/setup.bash && ros2 " + " ".join(args)]
    else:
        cmd = base + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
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


ORDER = ["NO_BOARD", "NOT_IN_SKETCH", "NEVER", "ERROR", "SILENT", "BY_EYE", "OK"]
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
    ok = [p for p in n_active if health[p]["state"] == "OK"]
    lines = [f"MISSING-PART CHECK {title}: {len(ok)} of {len(n_active)} parts that can report are answering ({note})"]
    for pid in sorted(health, key=lambda p: (ORDER.index(health[p]["state"]) if health[p]["state"] in ORDER else 0, p)):
        row = health[pid]
        val = f" = {row['value']:g}" if "value" in row else ""
        lines.append(f"  {row['state']:<13} {pid} ({row['label']}, {row['kind']}){val}  {row['why']}".rstrip())
    bad = {row["state"] for row in health.values() if row["state"] not in ("OK",)}
    fixes = [f"- {s}: {FIX[s]}" for s in ORDER if s in bad and s in FIX]
    if fixes:
        lines.append("FIX:")
        lines += fixes
    return "\n".join(lines)
