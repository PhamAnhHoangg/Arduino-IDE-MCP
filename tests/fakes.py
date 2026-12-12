"""Stand-ins for the real world, so the tools can run end to end without a board:

fake_cli(tmp)   an `arduino-cli` that answers like the real one (board list, core list,
                compile with size lines + .hex/.elf, upload, lib search/list/install, config).
FakeBoard()     a pseudo-terminal (Linux/macOS) that behaves like a board running the
                sketch that was last "uploaded": calibrator, serial_selftest, or a plotter
                sketch printing numbers.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

CLI = r'''
import json, os, re, sys
from pathlib import Path
a = sys.argv[1:]
state = Path(os.environ["FAKE_STATE"])
st = json.loads(state.read_text()) if state.exists() else {}
def save(): state.write_text(json.dumps(st))
def opt(name, d=""):
    return a[a.index(name) + 1] if name in a else d
LIBS = {"Servo": ("1.2.2", ["Servo.h"], "Allows Arduino boards to control a variety of servo motors."),
        "ArduinoMotorCarrier": ("2.0.3", ["ArduinoMotorCarrier.h"], "Allows to use the Arduino Motor Carrier"),
        "DHT sensor library": ("1.4.6", ["DHT.h", "DHT_U.h"], "Arduino library for DHT11, DHT22 temperature sensors"),
        "NewPing": ("1.9.7", ["NewPing.h"], "Ultrasonic sensor library"),
        "DHTlib": ("0.1.36", ["dht.h"], "AVR Optimized Library for DHT Temperature & Humidity Sensor")}
NO_INDEX_INCLUDES = {"DHT sensor library"}   # like the real index: this entry lists no headers
if a[:1] == ["version"]:
    print("arduino-cli  Version: 1.1.1 Commit: fake")
elif a[:2] == ["board", "list"]:
    port = os.environ.get("FAKE_PORT", "")
    print(json.dumps({"detected_ports": ([{"port": {"address": port, "protocol": "serial"},
        "matching_boards": [{"name": "Arduino Mega or Mega 2560", "fqbn": "arduino:avr:mega"}]}] if port else [])}))
elif a[:2] == ["board", "attach"]:
    print("ok")
elif a[:2] == ["core", "list"]:
    for c in st.get("cores", ["arduino:avr"]):
        print(f"{c}  1.8.6  1.8.6  Arduino AVR Boards")
elif a[:2] == ["core", "install"]:
    st.setdefault("cores", ["arduino:avr"]).append(a[2]); save(); print("installed")
elif a[:2] in (["core", "update-index"], ["lib", "update-index"]):
    print("ok")
elif a[:2] == ["config", "get"]:
    print(os.environ.get("FAKE_DATA", "/nowhere"))
elif a[:1] == ["compile"]:
    folder = Path(a[-1]); build = Path(opt("--build-path"))
    ino = folder / (folder.name + ".ino")
    src = ino.read_text()
    st["last_compiled"] = src; save()
    if "#error" in src or "syntax error here" in src:
        print(f"{ino}:3:1: error: expected ';' before '}}' token", file=sys.stderr); sys.exit(1)
    for h in re.findall(r"#include\s*<(\w+)\.h>", src):
        have = {i for n in st.get("installed", []) for i in LIBS[n][1]}
        if h not in ("Servo", "ArduinoMotorCarrier", "Wire", "SPI") and h + ".h" not in have:
            print(f"{ino}:1:10: fatal error: {h}.h: No such file or directory", file=sys.stderr); sys.exit(1)
    build.mkdir(parents=True, exist_ok=True)
    (build / (ino.name + ".hex")).write_text(":00000001FF\n")
    (build / (ino.name + ".elf")).write_bytes(b"ELF")
    big = 7600 if "BIG_BUFFER" in src else 1200
    print(f"Sketch uses {4000 + len(src)} bytes (1%) of program storage space. Maximum is 253952 bytes.")
    print(f"Global variables use {big} bytes ({big * 100 // 8192}%) of dynamic memory, leaving {8192 - big} bytes for local variables. Maximum is 8192 bytes.")
elif a[:1] == ["upload"]:
    Path(os.environ["FAKE_UPLOADED"]).write_text(st.get("last_compiled", "")); print("uploaded")
elif a[:2] == ["lib", "search"]:
    q = a[2].lower().replace(" ", "")
    hits = [{"name": n, "latest": {"version": v, "sentence": s, "provides_includes": [] if n in NO_INDEX_INCLUDES else inc},
             "releases": {v: {}, "1.0.0": {}}} for n, (v, inc, s) in LIBS.items()
            if q in n.lower().replace(" ", "") or any(q in i.lower() for i in inc) or q in s.lower()]
    print(json.dumps({"libraries": hits, "status": "success"}) if "--format" in a else "\n".join(f'Name: "{h["name"]}"' for h in hits))
elif a[:2] == ["lib", "list"] and "--updatable" in a:
    old = [] if "Servo" in st.get("upgraded", []) else [{"library": {"name": "Servo", "version": "1.2.1"}, "release": {"version": "1.2.2"}}]
    print(json.dumps({"installed_libraries": old}))
elif a[:2] == ["lib", "upgrade"]:
    st.setdefault("upgraded", []).extend(a[2:]); save(); print("upgraded " + " ".join(a[2:]))
elif a[:2] == ["lib", "list"]:
    have = ["Servo"] + st.get("installed", [])
    print(json.dumps({"installed_libraries": [{"library": {"name": n, "version": LIBS[n][0], "provides_includes": LIBS[n][1]}} for n in have if n in LIBS]}))
elif a[:2] == ["lib", "uninstall"]:
    st["installed"] = [n for n in st.get("installed", []) if n != a[2]]; save(); print(f"{a[2]} uninstalled")
elif a[:2] == ["lib", "install"]:
    names = [x.split("@")[0] for x in a[2:]]
    if any(n not in LIBS for n in names):
        print("Error installing: library not found", file=sys.stderr); sys.exit(1)
    st.setdefault("installed", []).extend(names); save(); print(" ".join(a[2:]) + " installed")
else:
    print("fake arduino-cli: unknown " + " ".join(a), file=sys.stderr); sys.exit(2)
'''


def fake_cli(tmp: Path) -> dict:
    """Write the fake CLI; return env vars that make the server use it."""
    tmp.mkdir(parents=True, exist_ok=True)
    py = tmp / "fake_cli.py"
    py.write_text(CLI)
    if os.name == "nt":
        exe = tmp / "arduino-cli.cmd"
        exe.write_text(f'@"{sys.executable}" "{py}" %*\n')
    else:
        exe = tmp / "arduino-cli"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py}" "$@"\n')
        exe.chmod(0o755)
    return {"ARDUINO_CLI": str(exe), "FAKE_STATE": str(tmp / "state.json"),
            "FAKE_UPLOADED": str(tmp / "uploaded.ino"), "FAKE_DATA": str(tmp / "data"),
            # CI has no Arduino IDE: don't wait 30 s for its window on every call
            "ARDUINO_MCP_IDE_WAIT": "0"}


class FakeBoard:
    """A pty that answers like a board. What it runs is read from the file the fake
    CLI writes on upload (or `program` given here: 'plot', 'selftest', 'calibrator', 'silent')."""

    def __init__(self, uploaded: Path | None = None, program: str = "", stall_below: int = 20, stall_above: int = 160):
        import pty
        self.master, slave = pty.openpty()
        import tty
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave
        self.uploaded, self.program = uploaded, program
        self.stall_below, self.stall_above = stall_below, stall_above
        self.angle, self.duty, self.enc = 90, 0, 0
        self.stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def running(self) -> str:
        if self.uploaded and self.uploaded.exists():
            src = self.uploaded.read_text()
            if "CAL READY" in src:
                return "calibrator"
            if '"pong"' in src:
                return "selftest"
        return self.program

    def _w(self, text):
        os.write(self.master, text.encode())

    def _reply(self, cmd):
        prog = self.running()
        if prog == "selftest":
            self._w("pong\r\n" if cmd == "ping" else f"unknown: {cmd}\r\n")
        elif prog == "calibrator":
            if cmd == "?":
                self._w("CAL READY\r\n")
            elif cmd[:1] == "S":
                self.angle = int(cmd[1:])
                self._w(f"OK S {self.angle}\r\n")
            elif cmd[:1] == "D":
                self.duty = int(cmd[1:])
                self._w(f"OK D {self.duty}\r\n")
            elif cmd == "R":
                stalled = self.angle < self.stall_below or self.angle > self.stall_above
                if self.duty >= 30:
                    self.enc += self.duty
                self._w(f"R {400 if stalled else 100} {self.enc}\r\n")

    def _run(self):
        import select
        buf, t, last = b"", 0.0, 0.0
        while not self.stop:
            r, _, _ = select.select([self.master], [], [], 0.02)
            if r:
                try:
                    buf += os.read(self.master, 1024)
                except OSError:
                    return
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self._reply(line.decode().strip())
            now = time.time()
            prog = self.running()
            if prog == "plot" and now - last > 0.05:
                last, t = now, t + 0.05
                self._w(f"temp:{20 + t:.2f} light:{(int(t * 100) % 50)}\r\n")
            elif prog == "selftest" and now - last > 0.5:
                last = now
                self._w("READY\r\n")

    def close(self):
        self.stop = True
        for fd in (self.master, self._slave):
            try:
                os.close(fd)
            except OSError:
                pass
