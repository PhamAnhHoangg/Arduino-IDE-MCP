#!/usr/bin/env python3
"""Arduino <-> ROS 2 serial bridge.

The Arduino sketch (with RosBridge.h) talks over the normal USB cable using
short text lines. This node turns them into ROS 2 topics:

  board -> PC                         ROS 2
  @PARTS us:s,servo:a,led:a           which parts the sketch drives (sent every 2 s)
  @D us 23.4                          /arduino/us            std_msgs/Float32
  @OK servo                           part answered / did its self-test
  @ERR us no echo                     part failed, with the reason
                                      /arduino/health        std_msgs/String (JSON, 1 Hz)
                                      /diagnostics           diagnostic_msgs/DiagnosticArray
  PC -> board
  @C servo 90                    <-   /arduino/servo/cmd     std_msgs/Float32
                                      /arduino/servo/state   last command (latched, for the live view)

Run (ROS 2 sourced):   python3 arduino_bridge_node.py --port /dev/ttyACM0 --parts parts.json
ROS 2 in WSL, board on Windows COM5 (no usbipd needed):
                       python3 arduino_bridge_node.py --port COM5 --parts parts.json
                       (starts serial_pipe.py with the Windows Python and talks through it)
No board yet:          python3 arduino_bridge_node.py --sim --parts parts.json
Try without ROS 2:     python3 arduino_bridge_node.py --mock < board_output.txt

Why a serial bridge and not micro-ROS: micro-ROS does not run on the Mega 2560
(8 KB RAM, AVR) and needs a special agent and library build; this bridge works
with any board and the USB cable you already use.
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

KINDS = {"s": "sensor", "a": "actuator", "sensor": "sensor", "actuator": "actuator"}


class BridgeCore:
    """Everything except ROS: parse lines, remember when each part last spoke.
    Pure Python so it can be tested and used without ROS 2 installed."""

    def __init__(self, expected: dict | None = None, timeout: float = 3.0):
        # expected: {part_id: {"kind": sensor|actuator|passive, "label": str}}
        self.expected = dict(expected or {})
        self.timeout = timeout
        self.declared: dict[str, str] = {}   # what the board says it drives
        self.last: dict[str, dict] = {}      # part -> {"t", "value", "error", "ok"}
        self.board_seen = None
        self.other_lines = 0

    def feed(self, line: str, now: float | None = None) -> tuple | None:
        """Returns ("data", part, value) for sensor values, else None."""
        now = time.time() if now is None else now
        line = line.strip()
        if not line.startswith("@"):
            if line:
                self.other_lines += 1
            return None
        self.board_seen = now
        head, _, rest = line[1:].partition(" ")
        head = head.upper()
        if head == "PARTS":
            for item in rest.replace(" ", "").split(","):
                if item:
                    pid, _, k = item.partition(":")
                    self.declared[pid] = KINDS.get(k.lower(), "sensor")
            return None
        pid, _, arg = rest.partition(" ")
        if not pid:
            return None
        st = self.last.setdefault(pid, {})
        st["t"] = now
        if head == "D":
            try:
                st["value"] = float(arg)
            except ValueError:
                st["error"] = f"bad value {arg!r}"
                return None
            st.pop("error", None)
            return ("data", pid, st["value"])
        if head == "OK":
            st["ok"] = True
            st.pop("error", None)
        elif head == "ERR":
            st["error"] = arg.strip() or "error"
        return None

    def health(self, now: float | None = None) -> dict:
        """{part: {"state": OK|ERROR|SILENT|NEVER|NOT_IN_SKETCH|BY_EYE, "why": str, ...}}"""
        now = time.time() if now is None else now
        out = {}
        ids = list(self.expected) + [p for p in list(self.declared) + list(self.last) if p not in self.expected]
        for pid in dict.fromkeys(ids):
            exp = self.expected.get(pid, {})
            kind = exp.get("kind") or self.declared.get(pid, "sensor")
            st = self.last.get(pid)
            row = {"kind": kind, "label": exp.get("label", pid)}
            if kind == "passive":
                row.update(state="BY_EYE", why="can't report itself: check it is on the breadboard and wired")
            elif st and st.get("error"):
                row.update(state="ERROR", why=f"board says: {st['error']}")
            elif (kind == "actuator" and st and st.get("ok") and pid in self.declared
                  and self.board_seen is not None and now - self.board_seen <= self.timeout):
                # an actuator answers only when commanded: it stays OK while the board is alive and lists it
                row.update(state="OK", why="")
            elif st and now - st["t"] <= self.timeout:
                row.update(state="OK", why="")
                if "value" in st:
                    row["value"] = st["value"]
            elif st:
                row.update(state="SILENT", why=f"spoke before, silent for {now - st['t']:.0f} s: loose wire or part stopped")
            elif self.board_seen is None:
                row.update(state="NO_BOARD", why="board sent nothing: wrong port, sketch without RosBridge, or not uploaded")
            elif pid not in self.declared:
                row.update(state="NOT_IN_SKETCH", why="in the wiring but the sketch never reports it (no bridge.sensor/bridge.actuator for it)")
            elif kind == "actuator" and self.board_seen is not None and now - self.board_seen <= self.timeout:
                row.update(state="IDLE", why="ready, no command yet (send one to /arduino/%s/cmd)" % pid)
            else:
                row.update(state="NEVER", why="sketch lists it but it never answered: not connected, wrong pin, or dead")
            if pid not in self.expected and self.expected and pid.split("_")[0] not in self.expected:
                row["why"] = (row["why"] + "; " if row["why"] else "") + "not in the wiring spec"
            out[pid] = row
        return out


def load_parts(path: str | None) -> dict:
    """parts.json from the MCP `ros2 setup` (or any wiring spec)."""
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "parts" in data and isinstance(data["parts"], list):
        data = data["parts"]
    if isinstance(data, list):
        return {p["id"]: {"kind": p.get("kind", "sensor"), "label": p.get("label", p["id"])} for p in data}
    return data


def run_mock(core: BridgeCore, stream) -> int:
    for line in stream:
        ev = core.feed(line)
        if ev:
            print(f"publish /arduino/{ev[1]} {ev[2]}")
    print(json.dumps(core.health(), indent=1))
    return 0


class PipeLink:
    """A board reached through another program's stdin/stdout (serial_pipe.py on Windows, or a
    test board). Same read/write as pyserial."""

    def __init__(self, cmd: list[str]):
        import subprocess
        import queue
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        self.q = queue.Queue()

        def pump():
            while True:
                b = self.p.stdout.read1(256) if hasattr(self.p.stdout, "read1") else self.p.stdout.read(1)
                if not b:
                    self.q.put(None)
                    return
                self.q.put(b)
        threading.Thread(target=pump, daemon=True).start()

    def read(self, n: int = 256) -> bytes:
        import queue
        try:
            b = self.q.get(timeout=0.1)
        except queue.Empty:
            return b""
        if b is None:
            raise EOFError("the board link closed")
        return b

    def write(self, b: bytes):
        self.p.stdin.write(b)
        self.p.stdin.flush()

    def close(self):
        self.p.kill()


class SimBoard:
    """A pretend board for trying ROS 2 before the real one is plugged in: says the parts from
    parts.json exist, sends a slowly changing value for each sensor every second, answers
    commands with @OK."""

    def __init__(self, parts: dict):
        self.parts = parts or {"sensor": {"kind": "sensor"}}
        self.out, self.t0, self.next = b"", time.time(), 0.0

    def read(self, n: int = 256) -> bytes:
        import math
        now = time.time()
        if now >= self.next:
            self.next = now + 1.0
            k = now - self.t0
            decl = ",".join(f"{p}:{'a' if v.get('kind') == 'actuator' else 's'}"
                            for p, v in self.parts.items() if v.get("kind") != "passive")
            self.out += f"@PARTS {decl}\n".encode()
            pct = 50 + 45 * math.sin(k / 10)
            for p, v in self.parts.items():
                if v.get("kind") == "sensor":       # a %, a raw 0-1023 reading, or a 0/1 flag, by name
                    val = (1023 * (1 - pct / 100) if p.endswith("raw") else
                           float(pct < 30) if p.endswith(("dry", "alarm", "flag")) else pct)
                    self.out += f"@D {p} {val:.1f}\n".encode()
        else:
            time.sleep(0.05)
        b, self.out = self.out[:n], self.out[n:]
        return b

    def write(self, b: bytes):
        for line in b.decode(errors="replace").splitlines():
            f = line.split()
            if len(f) >= 2 and f[0] == "@C":
                self.out += f"@OK {f[1]}\n".encode()

    def close(self):
        pass


def in_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def open_link(args, parts: dict):
    """The board link: --sim, --cmd, a Windows COM port from inside WSL (through serial_pipe.py
    and the Windows Python), or a normal serial port."""
    import re
    import shlex
    import subprocess
    if args.sim:
        return SimBoard(parts)
    if args.cmd:
        return PipeLink(shlex.split(args.cmd))
    if re.fullmatch(r"COM\d+", args.port, re.I) and in_wsl():
        pipe = Path(__file__).with_name("serial_pipe.py")
        win = subprocess.run(["wslpath", "-w", str(pipe)], capture_output=True, text=True).stdout.strip()
        return PipeLink([args.win_python, "-u", win, args.port, str(args.baud)])
    import serial
    return serial.Serial(args.port, args.baud, timeout=0.1)


def run_ros(args, core: BridgeCore) -> int:
    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import Float32, String
    from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue

    class ArduinoBridge(Node):
        def __init__(self):
            super().__init__("arduino_bridge")
            self.ser = open_link(args, core.expected)
            self.lock = threading.Lock()
            self.pubs, self.subs, self.state_pubs = {}, {}, {}
            self.health_pub = self.create_publisher(String, "/arduino/health", 10)
            self.diag_pub = self.create_publisher(DiagnosticArray, "/diagnostics", 10)
            self.create_timer(1.0, self.tick)
            threading.Thread(target=self.reader, daemon=True).start()
            for pid, info in core.expected.items():
                if info.get("kind") == "actuator":
                    self.add_cmd(pid)
            where = "a pretend board (--sim)" if args.sim else args.cmd or f"{args.port} @ {args.baud}"
            self.get_logger().info(f"bridge on {where}")

        def add_cmd(self, pid):
            if pid in self.subs:
                return
            self.subs[pid] = self.create_subscription(
                Float32, f"/arduino/{pid}/cmd", lambda m, p=pid: self.send(p, m.data), 10)

        def send(self, pid, value):
            with self.lock:
                self.ser.write(f"@C {pid} {value:g}\n".encode())
            # the last command, kept for late joiners (the live view): /arduino/<id>/state
            if pid not in self.state_pubs:
                from rclpy.qos import QoSProfile, DurabilityPolicy
                self.state_pubs[pid] = self.create_publisher(
                    Float32, f"/arduino/{pid}/state", QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
            self.state_pubs[pid].publish(Float32(data=float(value)))

        def reader(self):
            buf = b""
            while rclpy.ok():
                try:
                    buf += self.ser.read(256)
                except EOFError as e:
                    self.get_logger().error(str(e))
                    return
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    text = raw.decode("utf-8", "replace")
                    if text.startswith("@PIPE_ERROR"):
                        self.get_logger().error("Windows side: " + text[12:])
                        continue
                    ev = core.feed(text)
                    if ev:
                        pid = ev[1]
                        if pid not in self.pubs:
                            self.pubs[pid] = self.create_publisher(Float32, f"/arduino/{pid}", 10)
                        self.pubs[pid].publish(Float32(data=float(ev[2])))
                for pid, kind in list(core.declared.items()):
                    if kind == "actuator":
                        self.add_cmd(pid)

        def tick(self):
            h = core.health()
            self.health_pub.publish(String(data=json.dumps(h)))
            try:
                self.diagnostics(h)
            except Exception as e:      # never let /diagnostics stop /arduino/health
                self.get_logger().warning(f"diagnostics: {e}", throttle_duration_sec=60)

        def diagnostics(self, h):
            arr = DiagnosticArray()
            arr.header.stamp = self.get_clock().now().to_msg()
            lvl = {"OK": DiagnosticStatus.OK, "BY_EYE": DiagnosticStatus.OK, "IDLE": DiagnosticStatus.OK, "SILENT": DiagnosticStatus.WARN}
            for pid, row in h.items():
                arr.status.append(DiagnosticStatus(
                    level=lvl.get(row["state"], DiagnosticStatus.ERROR), name=f"arduino/{pid}",
                    message=f"{row['state']} {row['why']}".strip(), hardware_id=str(args.port or ("sim" if args.sim else args.cmd or "")),
                    values=[KeyValue(key="kind", value=row["kind"])]))
            self.diag_pub.publish(arr)

    rclpy.init()
    node = ArduinoBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0", help="COM7 on Windows, /dev/ttyACM0 or /dev/ttyUSB0 on Linux")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--parts", help="parts.json written by the Arduino MCP `ros2 setup`")
    ap.add_argument("--timeout", type=float, default=3.0, help="seconds of silence before a part counts as SILENT")
    ap.add_argument("--mock", action="store_true", help="no ROS 2, no board: read board lines from stdin, print health")
    ap.add_argument("--sim", action="store_true", help="no board yet: a pretend board sends values for the parts")
    ap.add_argument("--cmd", help="talk to the board through this program's stdin/stdout")
    ap.add_argument("--win-python", default="python.exe",
                    help="Windows Python with pyserial, used for a COMx port from inside WSL")
    ap.add_argument("--echo", type=float, default=0,
                    help="no ROS 2: print what would be published for this many seconds (with --sim/--cmd/--port)")
    args = ap.parse_args(argv)
    core = BridgeCore(load_parts(args.parts), args.timeout)
    if args.mock:
        return run_mock(core, sys.stdin)
    if args.echo:
        return run_echo(args, core)
    return run_ros(args, core)


def run_echo(args, core: BridgeCore) -> int:
    """Without ROS 2: read the board link for a while and print what the node would publish."""
    link = open_link(args, core.expected)
    end, buf = time.time() + args.echo, b""
    try:
        while time.time() < end:
            try:
                buf += link.read(256)
            except EOFError:
                break
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                ev = core.feed(raw.decode("utf-8", "replace"))
                if ev:
                    print(f"publish /arduino/{ev[1]} {ev[2]:g}", flush=True)
    finally:
        link.close()
    print(json.dumps(core.health(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
