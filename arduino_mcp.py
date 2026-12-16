"""
Arduino MCP server
------------------
Lets Claude (Claude Code, Claude Desktop, VS Code) write, compile, upload,
test and debug Arduino sketches on a real board, by wrapping the official
`arduino-cli` tool.

Run it on the computer the Arduino is plugged into (it needs the USB port).

Settings (all optional, set as environment variables in the MCP config):
  ARDUINO_CLI    full path to arduino-cli(.exe). If not set, the server looks
                 on PATH and inside a normal Arduino IDE 2 install.
  ARDUINO_FQBN   default board. Defaults to arduino:samd:nano_33_iot
                 (the Nano 33 IoT from the Engineering Kit R2).
"""

import functools
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def _ensure_packages():
    """First run as a plugin: install the two Python packages if missing.
    pip output goes to stderr, because stdout is the MCP channel."""
    try:
        import mcp.server.fastmcp  # noqa: F401
        import serial  # noqa: F401
        return
    except ImportError:
        pass
    req = Path(__file__).with_name("requirements.txt")
    print("arduino-mcp: installing Python packages (first run only)...", file=sys.stderr)
    for extra in ([], ["--user"]):
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", *extra, "-r", str(req)],
                           stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr)
        if r.returncode == 0:
            import importlib, site
            importlib.invalidate_caches()
            if extra:
                sys.path.append(site.getusersitepackages())
            return
    print(f"arduino-mcp: could not install packages. Run this yourself:\n"
          f'  "{sys.executable}" -m pip install -r "{req}"', file=sys.stderr)
    sys.exit(1)


_ensure_packages()

from mcp.server.fastmcp import FastMCP  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pins  # noqa: E402

DEFAULT_FQBN = os.environ.get("ARDUINO_FQBN", "arduino:samd:nano_33_iot")
WORK = Path(tempfile.gettempdir()) / "arduino_mcp"
SCRATCH = Path.home() / "Documents" / "arduino-mcp-sketches"

mcp = FastMCP(
    "arduino",
    instructions="check_sketch until it compiles, then test_on_board; on FAIL fix and retry.",
)


# ================================================================ helpers

_CLI = None


def _find_cli() -> str:
    """Find arduino-cli: env var, PATH, standard installs, Arduino IDE 2."""
    global _CLI
    if _CLI:
        return _CLI
    env = os.environ.get("ARDUINO_CLI")
    if env and Path(env).exists():
        _CLI = env
        return env
    found = shutil.which("arduino-cli")
    candidates = [Path(found)] if found else []
    pf = [os.environ.get("ProgramFiles") or "C:/Program Files",
          os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)"]
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
    for base in pf:
        candidates.append(Path(base) / "Arduino CLI/arduino-cli.exe")  # winget / installer
    candidates.append(Path(local) / "Microsoft/WinGet/Links/arduino-cli.exe")
    candidates += [Path(x) for x in glob.glob(str(Path(local) / "Microsoft/WinGet/Packages/ArduinoSA.CLI*/arduino-cli.exe"))]
    drives = [f"{d}:/" for d in "CDEFG"] + [f"{d}:/arduino" for d in "CDEFG"]
    for base in pf + [local, str(Path(local) / "Programs")] + drives:
        for ide in ("Arduino IDE", "arduino-ide"):
            candidates.append(Path(base) / ide / "resources/app/lib/backend/resources/arduino-cli.exe")
    candidates += [Path("/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"),
                   Path("/opt/homebrew/bin/arduino-cli"), Path("/usr/local/bin/arduino-cli"),
                   Path.home() / "bin/arduino-cli", Path.home() / ".local/bin/arduino-cli"]
    for c in candidates:
        if c.exists():
            _CLI = str(c)
            return _CLI
    raise RuntimeError(
        "arduino-cli was not found. Install it (see README) or set ARDUINO_CLI "
        "to the full path of arduino-cli.exe in your MCP config. "
        "If you installed it while Claude was open, restart Claude."
    )


# ---- transparency: every tool reply ends with a list of exactly what was done,
# and the same lines go to a log file you can open any time.
LOG_FILE = SCRATCH / "arduino-mcp.log"
_STEPS: list[str] = []


def _short(text: str) -> str:
    """Shorten absolute paths to their last part, to keep replies small."""
    return re.sub(r"(?:[A-Za-z]:)?(?:[\\/][^\s'\"\\/]+){3,}[\\/]([^\\/\s'\"]+)", r"\1", text)


_LIVE = {"started": False}


def _live_window():
    """Windows, opt-in (ARDUINO_MCP_LIVE_WINDOW=1): a console window that shows every step live
    (the same lines as arduino-mcp.log). Off by default: the Arduino IDE itself is the view."""
    if _LIVE["started"] or not sys.platform.startswith("win") or os.environ.get("ARDUINO_MCP_LIVE_WINDOW", "0") != "1":
        return
    _LIVE["started"] = True
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOG_FILE.touch()
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            skip = sum(1 for _ in f)   # show only what happens from now on, the first call included
        ps = ("$Host.UI.RawUI.WindowTitle = 'Arduino MCP - what Claude is doing'; "
              "Write-Host 'Live log of the Arduino MCP. You can close this window any time.' -ForegroundColor Cyan; "
              f"Get-Content -LiteralPath '{LOG_FILE}' -Wait | Select-Object -Skip {skip}")
        # No stdin/stdout/stderr arguments: giving any of them makes Windows hand the child the MCP
        # server's own pipes, so the window stays blank and its text corrupts the MCP connection.
        subprocess.Popen(["powershell", "-NoProfile", "-NoExit", "-Command", ps],
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
    except Exception:
        pass


def _step(text: str):
    line = f"[{time.strftime('%H:%M:%S')}] {text}"
    _STEPS.append(_short(text))
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _find_sketch(name: str) -> str:
    """A sketch named the way a person says it ("moisture detector", "moisture_detector",
    "weather") -> its folder in Documents/arduino-mcp-sketches (or the Arduino sketchbook).
    Paths that exist are returned unchanged; unknown names too (the tool then says so)."""
    if not name or Path(name).expanduser().exists():
        return name
    want = re.sub(r"[\s\-]+", "_", Path(name).stem.strip().lower())
    roots = [SCRATCH, Path.home() / "Documents" / "Arduino"]
    dirs = [d for r in roots if r.is_dir() for d in r.iterdir() if d.is_dir() and any(d.glob("*.ino"))]
    for test in (lambda d: d.name.lower() == want,
                 lambda d: d.name.lower().startswith(want),
                 lambda d: want in d.name.lower()):
        hits = [d for d in dirs if test(d)]
        if len(hits) == 1:
            _step(f"found sketch '{name}' at {hits[0]}")
            return str(hits[0])
        if len(hits) > 1:
            break
    return name


def _sketch_list() -> str:
    names = sorted(d.name for d in SCRATCH.iterdir() if d.is_dir() and any(d.glob("*.ino"))) if SCRATCH.is_dir() else []
    return ", ".join(names) or "none"


def tool(fn):
    """Register an MCP tool whose reply ends with a 'What I did' step list."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        _STEPS.clear()
        if kwargs.get("sketch_path"):
            kwargs["sketch_path"] = _find_sketch(kwargs["sketch_path"])
        _live_window()
        with open(LOG_FILE, "a", encoding="utf-8") if LOG_FILE.parent.exists() else open(os.devnull, "w") as f:
            f.write(f"\n[{time.strftime('%H:%M:%S')}] TOOL {fn.__name__} "
                    f"{ {k: (f'<{len(v)} chars>' if k == 'code' and v else v) for k, v in kwargs.items()} }\n")
        t0 = time.time()
        try:
            out = fn(*args, **kwargs)
        except Exception as e:
            _step(f"ERROR {type(e).__name__}: {e}")
            out = f"ERROR: {e}"
        steps = "; ".join(_STEPS)
        return f"{out}\n[did: {steps}{'; ' if steps else ''}{time.time() - t0:.1f}s total]"
    return mcp.tool()(wrapper)


OOM_TAG = "OUT OF MEMORY:"
_OOM = re.compile(r"paging file is too small|out of memory|cannot allocate memory|std::bad_alloc|"
                  r"virtual memory exhausted|WinError 1455|OUT OF MEMORY:", re.I)


def _oom_reply(out: str) -> str:
    return ("PC OUT OF MEMORY: the computer ran out of memory, so arduino-cli could not run. This is not a "
            "problem in the code. Close big programs (games, VR, Docker), free some disk space on C:, then retry.\n"
            + out.strip().splitlines()[-1][:300])


def _exec(args: list[str], timeout: int = 600) -> tuple[int, str]:
    cmd = [_find_cli(), *args]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        _step(f"RAN arduino-cli {' '.join(args)}  -> TIMED OUT after {timeout}s")
        return -1, f"Timed out after {timeout}s"
    except (OSError, MemoryError) as e:   # e.g. WinError 1455: the paging file is too small
        _step(f"arduino-cli {args[0] if args else ''} could not start: {e}")
        return -2, f"{OOM_TAG} {e}"
    _step(f"arduino-cli {' '.join(a for a in args if not a.startswith('--build-path') and a != '--warnings' and a != 'all')} -> {'ok' if p.returncode == 0 else 'exit ' + str(p.returncode)} {time.time() - t0:.1f}s")
    return p.returncode, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()


def _run(args: list[str], timeout: int = 600) -> str:
    code, out = _exec(args, timeout)
    status = "OK" if code == 0 else f"FAILED (exit code {code})"
    return f"{status}: arduino-cli {' '.join(args)}\n\n{out}"


class Sketch:
    """A sketch ready to build: handles pasted code, and .ino files whose
    folder name doesn't match (arduino-cli needs Blink/Blink.ino)."""

    def __init__(self, sketch_path: str = "", code: str = ""):
        self.tmp = None
        if code:
            if sketch_path:
                p = Path(sketch_path).expanduser().resolve()
                if p.suffix != ".ino":
                    p = p / f"{p.name}.ino"
            else:
                p = SCRATCH / "mcp_sketch" / "mcp_sketch.ino"
            p.parent.mkdir(parents=True, exist_ok=True)
            old = p.read_text(encoding="utf-8", errors="replace") if p.exists() else None
            if old != code:
                _write_live(p, code)
            sketch_path = str(p)
        if not sketch_path:
            raise ValueError("Give sketch_path (a .ino file or folder) or code.")
        p = Path(sketch_path).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(f"Sketch not found: {p}. Sketches in {SCRATCH}: {_sketch_list()}. "
                                    f"Pass one of these names as sketch_path; don't guess the pins.")
        if p.is_dir():
            inos = sorted(p.glob("*.ino"))
            if not inos:
                raise ValueError(f"No .ino file in {p}")
            main = p / f"{p.name}.ino"
            if main.exists():
                p = main
            elif len(inos) == 1:
                p = inos[0]
            else:
                raise ValueError(f"{p} has several .ino files; pass the main one.")
        if p.suffix != ".ino":
            raise ValueError("sketch_path must be a .ino file or a sketch folder.")
        self.ino = p
        self.src_dir = p.parent
        if p.parent.name == p.stem:
            self.dir = p.parent
        else:
            self.tmp = Path(tempfile.mkdtemp(prefix="arduino_mcp_"))
            self.dir = self.tmp / p.stem
            self.dir.mkdir()
            for f in p.parent.iterdir():
                if f.is_file() and f.suffix in (".h", ".hpp", ".c", ".cpp", ".S"):
                    shutil.copy2(f, self.dir / f.name)
            shutil.copy2(p, self.dir / p.name)
        # persistent build folder per sketch = much faster re-compiles
        key = hashlib.md5(str(self.ino).encode()).hexdigest()[:10]
        self.build = WORK / "build" / f"{p.stem}_{key}"

    def fix_paths(self, text: str) -> str:
        """Show the user's real file path in messages, not the temp copy."""
        if self.tmp:
            text = text.replace(str(self.dir), str(self.src_dir))
        return text

    def cleanup(self):
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)


DIAG = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)?\s*"
                  r"(?P<kind>fatal error|error|warning|note):\s*(?P<msg>.*)$")

HINTS = [
    (r"No such file or directory", "Library missing: search_libraries, then install_library."),
    (r"was not declared in this scope", "Unknown name: typo, missing #include, or declared in another function."),
    (r"has no member named", "No such function: check library_api."),
    (r"no matching function for call", "Wrong arguments: check library_api."),
    (r"expected .;.", "Missing semicolon, usually at the end of the line before."),
    (r"expected .\}.|expected declaration", "Braces { } don't match up."),
    (r"redefinition of", "Same name defined twice (maybe two .ino files in the folder)."),
    (r"invalid conversion|cannot convert", "Wrong type passed (e.g. String vs char*, int vs pointer)."),
    (r"overflow|text.* will not fit|region .* overflowed", "Sketch is too big for the board's memory."),
    (r"unused variable", "Declared but never used: harmless, but maybe a bug."),
    (r"comparison of integer expressions of different signedness", "int vs unsigned comparison: usually harmless with millis()."),
]


def _hint(msg: str) -> str:
    for pat, h in HINTS:
        if re.search(pat, msg):
            return h
    return ""


def _parse_compile(out: str, sk: "Sketch") -> tuple[list[dict], list[dict], str]:
    errors, warnings = [], []
    seen = set()
    for line in out.splitlines():
        m = DIAG.match(line.strip())
        if not m or m["kind"] == "note":
            continue
        f = sk.fix_paths(m["file"])
        k = (f, m["line"], m["msg"])
        if k in seen:
            continue
        seen.add(k)
        item = {"file": f, "line": int(m["line"]), "msg": m["msg"]}
        # show the actual code line when it's in the user's sketch
        try:
            src = Path(f)
            if src.exists() and src.parent == sk.src_dir:
                item["code"] = src.read_text(encoding="utf-8", errors="replace").splitlines()[item["line"] - 1].strip()
        except Exception:
            pass
        item["hint"] = _hint(m["msg"])
        in_sketch = Path(f).parent == sk.src_dir
        if "error" in m["kind"]:
            errors.append(item)
        elif in_sketch:  # skip warnings from inside libraries/core
            warnings.append(item)
    usage = "\n".join(l for l in out.splitlines()
                      if l.startswith(("Sketch uses", "Global variables use")))
    return errors, warnings, usage


def _fmt(items: list[dict], label: str) -> str:
    lines = []
    for i, it in enumerate(items, 1):
        lines.append(f"{label} {i}: {Path(it['file']).name} line {it['line']}: {it['msg']}")
        if it.get("code"):
            lines.append(f"    code: {it['code']}")
        if it.get("hint"):
            lines.append(f"    hint: {it['hint']}")
    return "\n".join(lines)


_DETECT = {"t": 0.0, "boards": []}


def _detect_boards(max_age: float = 20.0) -> list[tuple[str, str, str]]:
    """Recognised boards plugged in now: [(port, fqbn, name)]. Cached briefly."""
    if time.time() - _DETECT["t"] < max_age:
        return _DETECT["boards"]
    _, out = _exec(["board", "list", "--format", "json"], 60)
    found = []
    try:
        data = json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
        ports = data.get("detected_ports", []) if isinstance(data, dict) else data
        for item in ports or []:
            port = item.get("port", {})
            for b in item.get("matching_boards") or []:
                if port.get("protocol") == "serial" and b.get("fqbn"):
                    found.append((port.get("address"), b["fqbn"], b.get("name", "")))
                    break
    except Exception:
        pass
    _DETECT.update(t=time.time(), boards=found)
    return found


def _sketch_yaml(sketch_dir: Path) -> dict:
    yml = sketch_dir / "sketch.yaml"
    if not yml.exists():
        return {}
    txt = yml.read_text(encoding="utf-8", errors="replace")
    return {k: v.strip() for k, v in re.findall(r"^(default_fqbn|default_port):\s*(\S+)", txt, re.M)}


class NeedInput(Exception):
    """Auto-detect couldn't decide: Claude should ask the user one question."""


def _resolve(port: str, fqbn: str, sketch_dir: Path | None, need_port: bool) -> tuple[str, str]:
    """Fill in port/board automatically: given value > connected board >
    sketch.yaml > default. Raises NeedInput when it can't decide."""
    saved = _sketch_yaml(sketch_dir) if sketch_dir else {}
    if fqbn and (port or not need_port):
        return port, fqbn
    boards = _detect_boards() if (need_port and not port) or not fqbn else []
    if port and not fqbn:
        match = [b for b in boards if b[0] == port]
        return port, (match[0][1] if match else saved.get("default_fqbn", DEFAULT_FQBN))
    if need_port and not port:
        if fqbn:
            boards = [b for b in boards if b[1] == fqbn] or boards
        if len(boards) == 1:
            _step(f"auto-picked {boards[0][2]} on {boards[0][0]}")
            return boards[0][0], fqbn or boards[0][1]
        if not boards:
            raise NeedInput("NEED INPUT: no Arduino detected. Ask the user to plug it in with a "
                            "data USB cable (or double-tap reset), then retry.")
        raise NeedInput("NEED INPUT: several boards connected, ask the user which one: "
                        + "; ".join(f"{n} on {p} ({f})" for p, f, n in boards))
    # board only (no port needed): sketch.yaml, else a single connected board, else default
    if saved.get("default_fqbn"):
        return port, saved["default_fqbn"]
    fq = {b[1] for b in boards}
    return port, (fq.pop() if len(fq) == 1 else DEFAULT_FQBN)


def _port_hint(out: str, port: str) -> str:
    if re.search(r"cannot find the file|No such file or directory|FileNotFoundError", out):
        return f"PORT NOT FOUND: {port} doesn't exist now. Unplugged? Run list_connected_boards."
    if re.search(r"Access is denied|PermissionError|[Bb]usy|Resource busy", out):
        return (f"PORT BUSY: something else has {port} open. Ask the user to close the Arduino IDE "
                f"Serial Monitor/Plotter and any script (e.g. Python) using {port}, then retry.")
    if "No device found" in out:
        return (f"Board not found on {port} during upload. If another program has the port open, "
                f"close it; else double-tap the board's reset button and retry.")
    return "hint: check the port, close other programs using it, or double-tap reset."


def _compile(sk: "Sketch", fqbn: str, _auto: int = 6, _got: tuple = ()) -> tuple[bool, str]:
    sk.build.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cmd = ["compile", "--fqbn", fqbn, "--warnings", "all", "--build-path", str(sk.build), str(sk.dir)]
    code, out = _exec(cmd, 900)
    if code != 0 and re.search(r"[Pp]latform '?[\w-]+:[\w-]+'? (is )?not (found|installed)", out):
        core = ":".join(fqbn.split(":")[:2])
        _step(f"board package {core} missing, installing it")
        _update_index()
        if _exec(["core", "install", core], 900)[0] == 0:
            code, out = _exec(cmd, 900)
    secs = time.time() - t0
    if code != 0 and _OOM.search(out):
        return False, _oom_reply(out)
    errors, warnings, usage = _parse_compile(out, sk)
    ok = code == 0
    mem = " ".join(re.findall(r"\((\d+%)\)", usage))
    parts = [f"{'COMPILE OK' if ok else 'COMPILE FAILED'} {sk.ino.name} for {fqbn} in {secs:.0f}s"
             + (f" (flash/RAM {mem})" if mem else "")]
    parts += _memory_warnings(usage, sk)
    if errors:
        parts.append(_fmt(errors[:8], "ERROR"))
    if warnings:
        parts.append(_fmt(warnings[:5], "WARNING"))
    missing = sorted(set(re.findall(r"([\w.-]+)\.h: No such file or directory", out)))
    if missing and _auto and os.environ.get("ARDUINO_MCP_AUTO_LIBS", "1") != "0":
        # Code from elsewhere: install the libraries it needs by itself, then compile again.
        import libfinder as lf
        own = {f.stem for f in sk.src_dir.iterdir() if f.suffix in (".h", ".hpp")}
        got = list(_got)
        # The compiler stops at the first missing header, so also take every other #include the
        # known-libraries table covers: one install for all of them instead of a round each.
        try:
            src = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in sk.src_dir.iterdir()
                            if f.suffix in (".ino", ".h", ".hpp", ".cpp", ".c"))
        except Exception:
            src = ""
        wanted = list(dict.fromkeys(missing[:5] + [h for h in lf.headers(src) if h in lf.KNOWN]))
        have = _installed_libs()
        todo = {}   # library name -> header
        for h in wanted:
            if h in own:
                continue
            m = {"name": lf.KNOWN[h]} if h in lf.KNOWN else lf.best_match(h, _lib_search(h))
            if m and m["name"] not in have and m["name"] not in todo:
                todo[m["name"]] = h
        if todo:
            for name, h in todo.items():
                _step(f"{h}.h missing, installing library {name}")
            names = list(todo)
            if _exec(["lib", "install", *names], 600)[0] != 0 and len(names) > 1:
                for n in names:   # one bad name fails the whole call: try them one by one
                    _exec(["lib", "install", n], 600)
            _, listed = _exec(["lib", "list", "--format", "json"], 60)
            inst = lf.parse_installed(listed)
            for name, h in todo.items():
                if lf.installed_for(h, inst):   # it really brings <h.h>
                    got.append(f"{name} (for {h}.h)")
                elif name in inst:
                    _step(f"{name} doesn't contain {h}.h, removing it again")
                    _exec(["lib", "uninstall", name], 120)
        if len(got) > len(_got):   # the compiler stops at the first missing header: go round again
            _ide_verify_now()   # before our own compile, so the user doesn't wait for it
            return _compile(sk, fqbn, _auto - 1, tuple(got))
    if _got:
        parts.insert(0, f"INSTALLED MISSING LIBRARIES: {', '.join(_got)}")
    for h in missing[:2]:
        import libfinder as lf
        cands = [r["name"] for r in lf.rank(h, _lib_search(h))][:5]
        exact = [c for c in cands if c.replace(" ", "").lower() == h.lower()]
        parts.append(f"MISSING LIBRARY for {h}.h: " + (f"install_library('{exact[0]}')" if exact
                     else ("NEED INPUT: ask the user which to install: " + ", ".join(cands)) if cands
                     else "no match in Library Manager; ask the user where this library comes from."))
    if not ok and not errors:  # a failure we couldn't parse: show raw tail
        parts.append(sk.fix_paths(out[-1200:]))
    return ok, "\n".join(parts)


def _memory_warnings(usage: str, sk: "Sketch") -> list[str]:
    """Flash/RAM report: warn when the sketch is close to full."""
    m_flash = re.search(r"Sketch uses (\d+) bytes \((\d+)%\)", usage)
    m_ram = re.search(r"Global variables use (\d+) bytes \((\d+)%\).*?leaving (-?\d+) bytes", usage)
    out = []
    if m_flash and int(m_flash.group(2)) >= 90:
        out.append(f"MEMORY WARNING: flash {m_flash.group(2)}% full. Remove unused libraries or debug prints.")
    if m_ram:
        pct, left = int(m_ram.group(2)), int(m_ram.group(3))
        if pct >= 75:
            try:
                src = sk.ino.read_text(encoding="utf-8", errors="replace")
                plain = len(re.findall(r'Serial\.print(?:ln)?\s*\(\s*"', src))
            except Exception:
                plain = 0
            tip = (f" {plain} Serial.print(\"...\") texts sit in RAM: wrap them as F(\"...\")." if plain else "")
            out.append(f"MEMORY WARNING: RAM {pct}% used, {left} bytes left for local variables. Below ~"
                       f"300 bytes the board can crash or reset at random.{tip}")
    return out


# ---- static checks (no board, no compiler): things the compiler won't catch

def _static_checks(src: str, fqbn: str) -> list[str]:
    notes = []
    code = re.sub(r"//.*", "", src)
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    begins = re.findall(r"Serial\.begin\s*\(\s*(\d+)", code)
    if re.search(r"Serial\.(print|println|write|read|available|parseInt)", code) and not begins:
        notes.append("Serial is used but Serial.begin(...) is never called in setup().")
    if begins and begins[0] != "115200":
        notes.append(f"Serial baud is {begins[0]}: pass baud={begins[0]} to test_on_board/serial.")
    if re.search(r"while\s*\(\s*!\s*Serial\s*\)", code):
        notes.append("while(!Serial) waits for the computer: fine on USB, but the sketch freezes "
                     "on battery power with no USB connected.")
    if "ArduinoMotorCarrier" in code:
        if "controller.begin" not in code:
            notes.append("ArduinoMotorCarrier: controller.begin() is never called, so motors/servos won't work.")
        loop = re.search(r"void\s+loop\s*\([^)]*\)\s*\{(.*)", code, re.S)
        if loop and "controller.ping" not in loop.group(1):
            notes.append("ArduinoMotorCarrier: controller.ping() is not called in loop(). The carrier firmware "
                         "resets if it isn't pinged at least every ~3 s (per the library examples).")
    if re.search(r"\bdelay\s*\(\s*\d{4,}\s*\)", code):
        notes.append("A delay of 1 second or more blocks everything (Serial reading, motors) while it waits.")
    for m in re.finditer(r"analogWrite\s*\(\s*\w+\s*,\s*(\d+)", code):
        if int(m.group(1)) > 255:
            notes.append(f"analogWrite value {m.group(1)} is above 255 (default 8-bit range).")
    if "setup" not in code or not re.search(r"void\s+loop\s*\(", code):
        notes.append("Sketch needs both void setup() and void loop().")
    return notes


def _find_port(port: str, wait: float = 6.0) -> str:
    """After an upload the Nano 33 IoT resets and its USB port disappears
    for a moment (and on Windows can come back as a different COM number).
    Wait for it to come back."""
    from serial.tools import list_ports
    end = time.time() + wait
    while time.time() < end:
        if os.name != "nt" and os.path.exists(port):  # Linux/macOS: the device file is back
            return port
        names = [p.device for p in list_ports.comports()]
        if port in names:
            return port
        arduinos = [p.device for p in list_ports.comports() if (p.vid or 0) == 0x2341]
        if len(arduinos) == 1:
            return arduinos[0]
        time.sleep(0.3)
    return port


def _open_serial(port: str, baud: int, retries: float = 0):
    import serial  # pyserial
    end = time.time() + retries
    while True:
        try:
            s = serial.Serial(port, baud, timeout=0.1)
            time.sleep(0.2)
            return s
        except Exception:
            if time.time() >= end:
                raise
            time.sleep(0.3)


def _read_until(s, seconds: float, expect: list[str], fail_on: list[str], max_chars: int = 12000) -> str:
    """Read Serial for up to `seconds`; stop early once every expected string
    has appeared, or as soon as a fail_on string appears."""
    end = time.time() + seconds
    buf = b""
    while time.time() < end and len(buf) < max_chars:
        buf += s.read(512)
        text = buf.decode("utf-8", errors="replace")
        if fail_on and any(f in text for f in fail_on):
            time.sleep(0.3)
            buf += s.read(2048)
            break
        if expect and all(e in text for e in expect):
            break
    return buf.decode("utf-8", errors="replace")


_OPENED: set[str] = set()


def _attach(sketch_dir: Path, fqbn: str = "", port: str = "") -> None:
    """Save board (and port) in the sketch's sketch.yaml via `arduino-cli board
    attach`, so Arduino IDE and arduino-cli know the board without the user
    picking it. Only writes when something is missing or changed."""
    yml = sketch_dir / "sketch.yaml"
    cur = yml.read_text(encoding="utf-8", errors="replace") if yml.exists() else ""
    args = []
    if fqbn and f"default_fqbn: {fqbn}" not in cur:
        args += ["-b", fqbn]
    if port and f"default_port: {port}" not in cur:
        args += ["-p", port]
    if args:
        _exec(["board", "attach", *args, str(sketch_dir)], 60)


_IDE_VIEW = {"hint": "", "clicked": ""}   # set while check_sketch has the sketch open in the IDE (Windows)


def _ide_verify_now():
    """Right after a library install: click Verify in the IDE, so it compiles in view."""
    if (_IDE_VIEW["hint"] and sys.platform.startswith("win")
            and os.environ.get("ARDUINO_MCP_IDE_VERIFY", "1") != "0"):
        try:
            _IDE_VIEW["clicked"] = _verify_in_background(_IDE_VIEW["hint"])
        except Exception as e:
            _step(f"could not press Verify in Arduino IDE: {e}")


IDE_OPEN_WAIT = float(os.environ.get("ARDUINO_MCP_IDE_WAIT", "30"))


def _free_ram_gb() -> float | None:
    """Free physical memory in GB (Windows), or None."""
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tpage", ctypes.c_ulonglong), ("apage", ctypes.c_ulonglong),
                        ("tvirt", ctypes.c_ulonglong), ("avirt", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]
        s = MS()
        s.len = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return s.avail / 2**30
    except Exception:
        return None


class _KeepFocus:
    """Windows: while this is active, Arduino IDE can't pull the keyboard away from the window the
    user is in. Locks the front window (Windows lifts the lock itself when the user clicks or presses
    Alt, so they can always switch) and hands the focus back if a new IDE window gets it anyway.
    Sends no key, click or mouse movement."""

    def __enter__(self):
        self.on, self.until = False, float("inf")
        try:
            self.ctypes, self.wt, self.u = _win()
            self.u.GetForegroundWindow.restype = self.wt.HWND
            self.mine, self.before = self.u.GetForegroundWindow(), {h for h, _ in _ide_windows()}
            if self.mine:
                self._allow()
                self.u.LockSetForegroundWindow(1)
                self.on = True
                import threading
                threading.Thread(target=self._watch, daemon=True).start()
        except Exception:
            pass
        return self

    def _allow(self):
        """An empty input event: moves and presses nothing, but lets this process set the front window."""
        c = self.ctypes

        class Mouse(c.Structure):
            _fields_ = [("dx", c.c_long), ("dy", c.c_long), ("data", c.c_ulong), ("flags", c.c_ulong),
                        ("time", c.c_ulong), ("extra", c.c_size_t)]

        class Input(c.Structure):
            _fields_ = [("type", c.c_ulong), ("mi", Mouse)]
        i = Input(0, Mouse())
        self.u.SendInput(1, c.byref(i), c.sizeof(Input))

    def _watch(self):
        try:
            self._loop()
        finally:
            try:
                self.u.LockSetForegroundWindow(2)
            except Exception:
                pass

    def _loop(self):
        first = 0.0
        # keeps going a few seconds after the block ends: a new IDE window grabs the focus about 1 s
        # after it appears, once its page has loaded
        while self.on and time.time() < self.until and (not first or time.time() < first + 3):
            now = self.u.GetForegroundWindow()
            new = [h for h, _ in _ide_windows() if h not in self.before]
            if new and now == self.mine:
                # a new IDE window goes behind the user's window, not on top of it: it shows on the
                # taskbar until they click it. SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE|SWP_NOOWNERZORDER: no focus change.
                first = first or time.time()
                for h in new:
                    self.u.SetWindowPos(self.wt.HWND(h), self.wt.HWND(self.mine), 0, 0, 0, 0, 0x213)
            if now and now != self.mine and now in new:
                first = first or time.time()
                self.u.LockSetForegroundWindow(2)
                self._allow()
                self.u.SetForegroundWindow(self.wt.HWND(self.mine))
                self.u.LockSetForegroundWindow(1)
            time.sleep(0.05)

    def __exit__(self, *_):
        if self.on:
            self.until = time.time() + 6   # the watch thread unlocks when it ends


def _user_fullscreen() -> bool:
    """Windows: is the window the user is in covering its whole monitor (full screen: game, video,
    F11 browser, VR app)? A maximized window leaves the taskbar free, so it doesn't count."""
    try:
        ctypes, wintypes, user32 = _win()
        user32.GetForegroundWindow.restype = wintypes.HWND
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(fg, cls, 64)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd"):   # desktop / taskbar
            return False
        r = wintypes.RECT()
        user32.GetWindowRect(fg, ctypes.byref(r))

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        mi = MonitorInfo()
        mi.cbSize = ctypes.sizeof(MonitorInfo)
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        if not user32.GetMonitorInfoW(user32.MonitorFromWindow(fg, 2), ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
    except Exception:
        return False


_EXE_RE = re.compile(r'^\s*"?(.+?\.exe)', re.I)


def _exe_from_cmd(cmd: str) -> str | None:
    m = _EXE_RE.match(cmd or "")
    return m.group(1).strip() if m else None


def _ide_exe_registry() -> list[str]:
    """Open commands of .ino (its ProgId, e.g. "ino" or "Arduino.ino"), Uninstall InstallLocation."""
    out = []
    try:
        import winreg
    except ImportError:
        return out
    H = winreg.HKEY_CLASSES_ROOT
    progs = ["Arduino.ino", r"Applications\Arduino IDE.exe"]
    try:
        progs.insert(0, winreg.QueryValue(H, ".ino"))
    except OSError:
        pass
    for root, sub in ((H, r".ino\OpenWithProgids"),
                      (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.ino\OpenWithProgids")):
        try:
            with winreg.OpenKey(root, sub) as k:
                i = 0
                while True:
                    progs.append(winreg.EnumValue(k, i)[0])
                    i += 1
        except OSError:
            pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.ino\UserChoice") as k:
            progs.insert(0, winreg.QueryValueEx(k, "ProgId")[0])
    except OSError:
        pass
    for prog in dict.fromkeys(p for p in progs if p):
        try:
            exe = _exe_from_cmd(winreg.QueryValue(H, prog + r"\shell\open\command"))
            if exe:
                out.append(exe)
        except OSError:
            pass
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for base in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                     r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            try:
                with winreg.OpenKey(root, base) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            with winreg.OpenKey(k, winreg.EnumKey(k, i)) as app:
                                if "arduino ide" not in str(winreg.QueryValueEx(app, "DisplayName")[0]).lower():
                                    continue
                                loc = winreg.QueryValueEx(app, "InstallLocation")[0]
                                out.append(os.path.join(loc, "Arduino IDE.exe"))
                        except OSError:
                            pass
            except OSError:
                pass
    return out


def _ide_exe_running() -> str | None:
    """Path of a running Arduino IDE (from one of its windows)."""
    try:
        wins = _ide_windows()
        if not wins:
            return None
        ctypes, wintypes, user32 = _win()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wins[0][0], ctypes.byref(pid))
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
        finally:
            k32.CloseHandle(h)
    except Exception:
        return None


def _ide_exe() -> str | None:
    """Arduino IDE.exe: env ARDUINO_IDE, the remembered path, the .ino file link, Uninstall entry,
    a running IDE, the usual install folders. Remembered in ~/.arduinoIDE/arduino-mcp.json."""
    import json as _json
    memo = Path.home() / ".arduinoIDE" / "arduino-mcp.json"
    try:
        saved = _json.loads(memo.read_text(encoding="utf-8")).get("ide_exe", "")
    except Exception:
        saved = ""
    cands = [os.environ.get("ARDUINO_IDE", ""), saved]
    cands += _ide_exe_registry()
    cands.append(_ide_exe_running() or "")
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""),
                 os.environ.get("ProgramFiles(x86)", "")):
        if base:
            cands += [os.path.join(base, "Programs", "Arduino IDE", "Arduino IDE.exe"),
                      os.path.join(base, "Arduino IDE", "Arduino IDE.exe")]
    hit = next((c for c in cands if c and c.lower().endswith(".exe") and os.path.isfile(c)
                and "arduino" in c.lower()), None)
    if hit and hit != saved:
        try:
            memo.parent.mkdir(parents=True, exist_ok=True)
            data = _json.loads(memo.read_text(encoding="utf-8")) if memo.exists() else {}
            data["ide_exe"] = hit
            memo.write_text(_json.dumps(data, indent=1), encoding="utf-8")
        except Exception:
            pass
    return hit


# The IDE is Chromium: a window kept behind the user's (see _KeepFocus) counts as hidden, its timers
# get throttled and Theia's frontend stalls at "Sync of N plugins" (blank window for minutes; seen on
# Windows, IDE 2.3.11). These switches keep it loading in the background (9.6 s on Hai's PC).
IDE_FLAGS = ["--disable-features=CalculateNativeWinOcclusion", "--disable-background-timer-throttling",
             "--disable-renderer-backgrounding"]


def _start_ide(ino: Path) -> None:
    """Windows: start Arduino IDE.exe directly with the sketch, its output going to a log file
    (~/.arduinoIDE/logs/arduino-mcp-ide.log). Never this server's pipes: os.startfile let the IDE
    inherit the MCP channel and it crashed with "EPIPE". Starting it through `cmd /c start` with NUL
    handles sometimes left a blank IDE window for minutes (seen on Windows, IDE 2.3.11); the direct
    start loads in seconds. `cmd /c start` is only the fallback when the exe isn't found."""
    # no /min: the IDE ignores it; _KeepFocus is what keeps the user's window in front
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    exe = _ide_exe()
    if exe:
        log = Path.home() / ".arduinoIDE" / "logs" / "arduino-mcp-ide.log"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            out = open(log, "ab")
        except OSError:
            out = subprocess.DEVNULL
        try:
            subprocess.Popen([exe, *IDE_FLAGS, str(ino)], stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True,
                             cwd=str(Path(exe).parent),
                             creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | NEW_PROCESS_GROUP
            return
        finally:
            if out is not subprocess.DEVNULL:
                out.close()   # the IDE has its own handle now
    subprocess.Popen(["cmd", "/c", "start", "", str(ino)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)


def _open_in_ide(ino: Path, force: bool = False, fqbn: str = "") -> str:
    """Show the sketch in the Arduino IDE, once per sketch (later changes are
    written to the same file, and the IDE reloads it). Returns a status line."""
    if ino.parent.name != ino.stem:
        msg = (f"Not opened in Arduino IDE: the IDE would ask to MOVE {ino.name} into a new "
               f"folder named '{ino.stem}'. Open it yourself if you want that, or use a "
               f"sketch whose folder name matches the .ino name.")
        _step("SKIPPED opening in Arduino IDE (folder name doesn't match .ino name)")
        return msg
    if str(ino) in _OPENED and not force:
        return ""
    try:
        if fqbn:  # never save a guessed default: it would override the real board later
            _attach(ino.parent, fqbn)  # for arduino-cli; Arduino IDE 2.3 ignores it
    except Exception:
        pass
    win = sys.platform.startswith("win")
    if win:
        try:
            have = _find_ide(ino.stem)
        except Exception:
            have = None
        if have:   # already open: don't start a second window (each one costs ~300 MB)
            _OPENED.add(str(ino))
            # never brought to the front: the user may be typing somewhere else
            _step(f"{ino.name} already open in Arduino IDE (left where it is)")
            return f"Already open in Arduino IDE: {ino}"
    if win and not force and _user_fullscreen():
        # a new window would steal the focus for a moment, and a full-screen app (game, video,
        # F11 browser, VR) drops out of full screen when that happens
        _step("NOT opened in Arduino IDE: the user is in a full-screen window")
        return (f"Not opened in Arduino IDE: you're in a full-screen window, so nothing was opened over it. "
                f"Open {ino} yourself when you want to look; the check still runs.")
    try:
        if win:
            _start_ide(ino)  # opens with the app .ino files are linked to (Arduino IDE)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Arduino IDE", str(ino)], stdin=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(ino)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        if not win:
            _OPENED.add(str(ino))  # no IDE on this machine: don't retry on every call
        _step(f"FAILED to open in Arduino IDE: {e}")
        return f"Could not open Arduino IDE automatically ({e}). Open this file yourself: {ino}"
    if not win:
        _OPENED.add(str(ino))
        _step(f"asked the OS to open {ino} in Arduino IDE")
        return f"Sent to Arduino IDE (it can take a few seconds to show): {ino}"
    try:
        shown = _find_ide(ino.stem, wait=_ide_open_wait())
    except Exception:
        shown = None
    if shown:
        _OPENED.add(str(ino))
        _step(f"opened {ino.name} in Arduino IDE")
        return f"Opened in Arduino IDE: {ino}"
    try:
        starting = any(" | " not in t for _, t in _ide_windows())  # blank "Arduino IDE 2.x" = loading
    except Exception:
        starting = False
    if starting:  # an Arduino IDE window is up but still loading (slow first start, index download)
        _step(f"Arduino IDE is still starting; {ino.name} will appear in it")
        return (f"ARDUINO IDE STILL STARTING: its window is up but still loading; {ino.name} will appear "
                f"in it by itself (first starts and index downloads can take minutes). Don't open it again. "
                f"File: {ino}")
    ram = _free_ram_gb()
    _step(f"Arduino IDE showed no '{ino.stem}' window in time")
    return (f"ARDUINO IDE DID NOT OPEN (yet): no '{ino.stem}' window in time"
            + (f" (only {ram:.1f} GB RAM free)" if ram is not None else "") + ". "
            + ("The PC is low on memory: close big programs (games, VR, Docker) and try again. "
               if ram is not None and ram < 1.5 else
               "If an empty Arduino IDE window is stuck, close it and try again. ")
            + f"The compile/upload still works without the IDE. File: {ino}")


# ================================================================ tools
# Kept few and with short descriptions: every tool description costs tokens.

def check_setup() -> str:
    """arduino-cli path/version and installed cores. Run first if anything fails."""
    try:
        cli = _find_cli()
    except RuntimeError as e:
        return str(e)
    _, ver = _exec(["version"], 30)
    _, cores = _exec(["core", "list"], 60)
    return f"{cli}\n{ver}\nDefault board: {DEFAULT_FQBN}\n{cores}"


def list_connected_boards() -> str:
    """Plugged-in boards: port (COM5...) and FQBN."""
    code, out = _exec(["board", "list", "--format", "json"], 60)
    lines = []
    try:
        data = json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
        ports = data.get("detected_ports", []) if isinstance(data, dict) else data
        for item in ports or []:
            port = item.get("port", {})
            if port.get("protocol") != "serial":
                continue
            boards = item.get("matching_boards") or []
            name = ", ".join(f"{b.get('name')} ({b.get('fqbn')})" for b in boards) or "unknown board"
            lines.append(f"{port.get('address')}  {name}")
    except Exception:
        pass
    if not lines:  # fall back to every serial port
        from serial.tools import list_ports
        lines = [f"{p.device}  {p.description}" for p in list_ports.comports()]
    return "\n".join(lines) or "No ports. Is it plugged in with a data USB cable?"


def search_boards(query: str) -> str:
    """Find a board's FQBN by name, e.g. 'mega'."""
    _, out = _exec(["board", "listall", query], 60)
    return out[:2000]


def _update_index():
    """Refresh board/library lists at most once a day (it's slow)."""
    stamp = WORK / "index-updated"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < 86400:
        _step("skipped index update (done in last 24 h)")
        return
    _exec(["core", "update-index"], 300)
    _exec(["lib", "update-index"], 300)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()


def install_core(core: str = "arduino:samd") -> str:
    """Install board support. arduino:samd = Nano 33 IoT/MKR, arduino:avr = Uno/Mega."""
    _, out = _exec(["core", "list"], 60)
    if re.search(rf"^{re.escape(core)}\s", out, re.M):
        return f"{core} already installed."
    _update_index()
    c, out = _exec(["core", "install", core], 900)
    return f"{core} installed." if c == 0 else "FAILED:\n" + out[-1500:]


def search_libraries(query: str) -> str:
    """Search Library Manager: name, newest version, headers, one-line summary."""
    import libfinder as lf
    res = _lib_search(query)
    if not res:
        c, out = _exec(["lib", "search", query, "--names"], 120)
        if c != 0 and "index" in out:
            return ("Library Manager list could not be downloaded (no internet, or downloads.arduino.cc is "
                    "blocked). Installed libraries still work: library with no args lists them.")
        return out[:1500]
    q = query.lower().replace(" ", "")
    res.sort(key=lambda r: (r["name"].lower().replace(" ", "") != q, q not in r["name"].lower().replace(" ", "")))
    return lf.fmt_search(res)


def _installed_libs() -> dict:
    """{library name: version} of installed libraries."""
    _, out = _exec(["lib", "list", "--format", "json"], 60)
    try:
        data = json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
    except Exception:
        return {}
    libs = data.get("installed_libraries", []) if isinstance(data, dict) else data
    return {e.get("library", e).get("name", ""): e.get("library", e).get("version", "") for e in libs or []}


def install_library(name: str) -> str:
    """Install a library by exact name, e.g. 'ArduinoMotorCarrier', or a pinned
    version 'Servo@1.2.1'."""
    lib, _, ver = name.partition("@")
    have = _installed_libs().get(lib)
    if have and (not ver or have == ver):
        return f"{lib} {have} already installed."
    c, out = _exec(["lib", "install", name], 600)
    return (f"{name} installed" + (f" (was {have})" if have else "") + ".") if c == 0 else "FAILED:\n" + out[-1500:]


def lock_libraries(sketch_path: str) -> str:
    """Write libraries.lock next to the sketch: every library it #includes,
    with the version installed now. `install` with that file installs them again."""
    sk = Sketch(sketch_path)
    try:
        src = "\n".join(f.read_text(encoding="utf-8", errors="replace")
                        for f in sk.src_dir.iterdir() if f.suffix in (".ino", ".h", ".cpp"))
    finally:
        sk.cleanup()
    import libfinder as lf
    _, out = _exec(["lib", "list", "--format", "json"], 60)
    installed = lf.parse_installed(out)  # {name: {version, includes}}
    own = {f.stem for f in sk.src_dir.iterdir() if f.suffix in (".h", ".hpp")}
    pinned, unknown = [], []
    for h in lf.headers(src):
        if h in BUILTIN_LIBS or h in own:
            continue
        n = lf.installed_for(h, installed)
        pin = f"{n}@{installed[n]['version']}" if n else ""
        if pin and pin not in pinned:
            pinned.append(pin)
        elif not n:
            unknown.append(h)
    pinned.sort()
    lock = sk.src_dir / "libraries.lock"
    lock.write_text("# one library per line: Name@version (install with: install name=<this file>)\n"
                    + "\n".join(pinned) + "\n", encoding="utf-8")
    _step(f"wrote {lock}")
    fqbn = _sketch_yaml(sk.src_dir).get("default_fqbn") or _resolve("", "", None, need_port=False)[1]
    core = ":".join(fqbn.split(":")[:2])
    _, cores = _exec(["core", "list"], 60)
    m = re.search(rf"^{re.escape(core)}\s+(\S+)", cores, re.M)
    yml = lf.write_profile(sk.src_dir, fqbn, core, m.group(1) if m else "",
                           [tuple(p.split("@", 1)) for p in pinned])
    _step(f"wrote profile '{lf.PROFILE}' in {yml}")
    msg = (f"LOCKED {len(pinned)} libraries in {lock} and sketch.yaml profile '{lf.PROFILE}'"
           + (f" (core {core} {m.group(1)})" if m else "") + ": " + (", ".join(pinned) or "none")
           + f"\nBuild with exactly these: arduino-cli compile --profile {lf.PROFILE}")
    if unknown:
        msg += f"\nNot matched to an installed library (bundled with the board, or name differs): {', '.join(unknown)}"
    return msg


def install_from_lock(path: str) -> str:
    p = Path(path).expanduser()
    if p.is_dir():
        if not (p / "libraries.lock").exists() and (p / "sketch.yaml").exists():
            import libfinder as lf
            wanted = lf.read_profile(p)
            return "\n".join(install_library(w) for w in wanted) if wanted else f"{p} has no pinned libraries."
        p = p / "libraries.lock"
    wanted = [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    if not wanted:
        return f"{p} lists no libraries."
    return "\n".join(install_library(w) for w in wanted)


def library_api(library: str = "", filter: str = "") -> str:
    """Real function names/params from an installed library's .h files.
    Use before calling unfamiliar library functions. filter narrows output
    (e.g. 'setDuty'). library='' lists installed libraries."""
    code, out = _exec(["lib", "list", "--format", "json"], 60)
    try:
        data = json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
    except Exception:
        return "Could not read the library list:\n" + out[-2000:]
    libs = data.get("installed_libraries", []) if isinstance(data, dict) else data
    if not library:
        return "Installed: " + ", ".join(sorted(f"{e.get('library', e).get('name', '')} {e.get('library', e).get('version', '')}" for e in libs))
    want = library.lower().replace(" ", "")
    match = None
    for entry in libs:
        lib = entry.get("library", entry)
        if lib.get("name", "").lower().replace(" ", "") == want:
            match = lib
            break
    if not match:
        names = sorted(e.get("library", e).get("name", "") for e in libs)
        return f"'{library}' is not installed. Installed: {', '.join(names) or 'none'}"
    root = Path(match.get("install_dir") or match.get("source_dir", ""))
    src = root / "src" if (root / "src").exists() else root
    lines = [f"{match.get('name')} {match.get('version', '')} at {root}"]
    decl = re.compile(r"^\s*(?!//|\*|/\*|#|return\b)[\w:<>,\s\*&~]+\(.*\)\s*(const)?\s*(override)?\s*(=\s*0)?\s*[;{]?\s*$")
    for h in sorted(src.rglob("*.h"))[:40]:
        found, cls = [], ""
        for ln in h.read_text(encoding="utf-8", errors="replace").splitlines():
            s = ln.strip()
            m = re.match(r"^(class|struct)\s+(\w+)", s)
            if m and not s.endswith(";"):
                cls = m.group(2)
            keep = m or re.match(r"^extern\s+\w+\s+\w+", s) or decl.match(ln)
            if keep and (not filter or filter.lower() in s.lower()):
                where = f"[{cls}] " if cls and not m else ""
                found.append("  " + where + s.rstrip("{").strip())
        if found:
            lines.append(f"\n{h.relative_to(root)}:")
            lines.extend(found[:60])
    text = "\n".join(lines)
    return text[:5000] + ("\n...(cut, use filter)" if len(text) > 5000 else "")


def _check_sketch(sketch_path: str = "", code: str = "", fqbn: str = "",
                 show_in_ide: bool = True) -> str:
    """Compile + fact-check, no board needed. Errors come with line, code and
    hint. Pass sketch_path (.ino/folder) or code (full sketch; saved to
    sketch_path, else Documents/arduino-mcp-sketches/mcp_sketch). Opens it in
    Arduino IDE the first time so the user sees the code."""
    sk = Sketch(sketch_path, code)
    try:
        _, fqbn = _resolve("", fqbn, sk.dir if not sk.tmp else None, need_port=False)
        with _KeepFocus():
            ide = _open_in_ide(sk.ino, fqbn=fqbn) if show_in_ide else ""
        _IDE_VIEW["hint"] = sk.ino.stem if (show_in_ide and ide and "DID NOT OPEN" not in ide
                                            and "Could not" not in ide and "Not opened" not in ide) or \
            (show_in_ide and str(sk.ino) in _OPENED) else ""
        _IDE_VIEW["clicked"] = ""
        try:
            ok, report = _compile(sk, fqbn)
        finally:
            _IDE_VIEW["hint"] = ""
        if _IDE_VIEW["clicked"]:
            report += "\nIN ARDUINO IDE: " + _IDE_VIEW["clicked"]
        src = sk.ino.read_text(encoding="utf-8", errors="replace")
        notes = _static_checks(src, fqbn) + pins.check_pins(src, fqbn)
        spec_file = sk.src_dir / "wiring.json"
        if spec_file.exists():  # project made with `project new`: compare the code with the wiring
            try:
                notes += pins.check_wiring(src, fqbn, json.loads(spec_file.read_text(encoding="utf-8")))
            except Exception as e:
                notes.append(f"wiring.json could not be read: {e}")
        if notes:
            report += "\nLIKELY PROBLEMS:\n" + "\n".join(f"- {n}" for n in notes)
        return (ide + "\n" if ide else "") + report
    finally:
        sk.cleanup()


def _dedupe(log: str, limit: int = 1500) -> str:
    """Collapse repeated lines ("READY x12") and keep the end, to save tokens."""
    out, prev, n = [], None, 0
    for line in log.strip().splitlines() + [None]:
        if line == prev:
            n += 1
            continue
        if prev is not None:
            out.append(prev + (f"  (x{n})" if n > 1 else ""))
        prev, n = line, 1
    text = "\n".join(out)
    return ("...\n" + text[-limit:]) if len(text) > limit else text


def _test_on_board(port: str = "", sketch_path: str = "", code: str = "", fqbn: str = "",
                  expect: list[str] | None = None, fail_on: list[str] | None = None,
                  send: list[str] | None = None, baud: int = 115200,
                  seconds: float = 8, upload: bool = True, show_in_ide: bool = True) -> str:
    """One call: write code -> compile -> upload -> Serial (send lines) ->
    PASS/FAIL. expect: text that must appear; fail_on: text meaning failure;
    send: lines to send; stops early once all expect seen. upload=False tests
    what's on the board. port/fqbn: leave empty to auto-detect. Sketch should
    print markers (e.g. READY) repeatedly."""
    expect, fail_on, send = expect or [], fail_on or [], send or []
    head = []
    sk = Sketch(sketch_path, code) if upload else None
    try:
        port, board = _resolve(port, fqbn, sk.dir if sk and not sk.tmp else None, need_port=True)
    except NeedInput as e:
        if sk:
            sk.cleanup()
        return str(e)
    note = _release_port(port)
    if note:
        head.append(note)
    if upload:
        try:
            if show_in_ide:
                with _KeepFocus():
                    ide = _open_in_ide(sk.ino, fqbn=board)
                if ide:
                    head.append(ide)
            ok, rep = _compile(sk, board)
            if not ok:
                return "RESULT: FAIL at compile\n" + rep
            c, out = _exec(["upload", "-p", port, "--fqbn", board,
                            "--input-dir", str(sk.build), str(sk.dir)], 300)
            if c != 0:
                return "RESULT: FAIL at upload\n" + _port_hint(out, port) + "\n" + out[-400:]
            head.append(rep.splitlines()[0])
            if not sk.tmp:
                _attach(sk.dir, board, port)  # IDE's Upload button then uses this port
        finally:
            sk.cleanup()
        time.sleep(1.0)
        new_port = _find_port(port)
        if new_port != port:
            head.append(f"Board came back on {new_port} (was {port}).")
            _step(f"port changed {port} -> {new_port}")
            port = new_port
    try:
        s = _open_serial(port, baud, retries=8 if upload else 0)
    except Exception as e:
        return f"RESULT: FAIL at serial\n{_port_hint(str(e), port)}"
    _step(f"serial {port} @ {baud} opened")
    t0 = time.time()
    with s:
        for line in send:
            s.write((line + "\n").encode())
            s.flush()
            _step(f"sent {line!r}")
            time.sleep(0.3)
        log = _read_until(s, min(max(seconds, 0.5), 120), expect, fail_on)
    _step(f"read {len(log)} chars in {time.time() - t0:.1f}s, serial closed")
    missing = [e for e in expect if e not in log]
    bad = [f for f in fail_on if f in log]
    if bad:
        verdict = f"FAIL: saw {bad}"
    elif missing:
        verdict = f"FAIL: never saw {missing}"
    elif not log.strip():
        verdict = "FAIL: board printed nothing" if expect else "UNKNOWN: board printed nothing"
    else:
        verdict = "PASS" if expect else "RAN (no expect given)"
    head.insert(0, f"RESULT: {verdict}")
    return "\n".join(head) + "\nSERIAL:\n" + (_dedupe(log) or "(nothing)")


def _serial(port: str = "", text: str = "", baud: int = 115200, seconds: float = 3) -> str:
    """Send a line (optional) and read Serial for a few seconds. port: auto if empty."""
    try:
        port, _ = _resolve(port, "x", None, need_port=True)
    except NeedInput as e:
        return str(e)
    _release_port(port)
    try:
        with _open_serial(port, baud) as s:
            _step(f"serial {port} @ {baud} opened")
            if text:
                s.write((text + "\n").encode())
                s.flush()
                _step(f"sent {text!r}")
            out = _read_until(s, min(max(seconds, 0.5), 60), [], [])
            _step(f"read {len(out)} chars, serial closed")
            return _dedupe(out) or "(nothing received)"
    except Exception as e:
        return _port_hint(str(e), port)


def open_in_ide(sketch_path: str = "", code: str = "", fqbn: str = "") -> str:
    """Show a sketch in the Arduino IDE window so the user can watch. Saves the
    board in sketch.yaml first so the IDE has it selected (if the sketch was
    already open, the user must close and reopen that window)."""
    sk = Sketch(sketch_path, code)
    try:
        with _KeepFocus():   # a new IDE window must not take the user's keyboard
            return _open_in_ide(sk.ino, force=True, fqbn=fqbn)
    finally:
        sk.cleanup()


def _win():
    import ctypes
    from ctypes import wintypes
    return ctypes, wintypes, ctypes.windll.user32


def _ide_windows() -> list[tuple[int, str]]:
    ctypes, wintypes, user32 = _win()
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if "Arduino IDE" in buf.value:
                found.append((hwnd, buf.value))
        return True
    user32.EnumWindows(each, 0)
    return found


def _find_ide(title_hint: str = "", wait: float = 0) -> tuple[int, str] | None:
    end = time.time() + wait
    while True:
        wins = _ide_windows()
        if title_hint:  # IDE 2 titles look like "face_fan | Arduino IDE 2.3.11"
            wins = [w for w in wins if w[1].lower().startswith(title_hint.lower() + " |")]
        if wins or time.time() >= end:
            return wins[0] if wins else None
        time.sleep(0.5)


def _norm(t: str) -> str:
    return "\n".join(l.rstrip() for l in t.replace("\r\n", "\n").strip().split("\n"))


LIVE_MAX_SECONDS = 8   # long code appears several words at a time, so it never takes longer


def _write_live(ino: Path, code: str, gap: float = 0.06) -> None:
    """Write `code` to the sketch file. If the sketch is open in Arduino IDE (Windows), write it a few
    words at a time: the IDE reloads the file, so the user sees the code appear. No keys, mouse,
    clipboard or focus, so the user can keep working elsewhere. Only the changed part is rewritten."""
    old = ino.read_text(encoding="utf-8", errors="replace") if ino.exists() else ""
    code = code.replace("\r\n", "\n")
    try:
        live = sys.platform.startswith("win") and bool(_find_ide(ino.stem))
    except Exception:
        live = False
    if live:
        short = min(len(old), len(code))
        a = next((i for i in range(short) if old[i] != code[i]), short)          # same start
        z = next((i for i in range(short - a) if old[-1 - i] != code[-1 - i]), short - a)   # same end
        tail = code[len(code) - z:]
        words = re.findall(r"\s*\S+|\s+$", code[a:len(code) - z])
        n = max(1, -(-len(words) * gap // LIVE_MAX_SECONDS))   # words per step
        n, shown, last = int(n), code[:a], old
        for i in range(0, len(words), n):
            now = ino.read_text(encoding="utf-8", errors="replace") if ino.exists() else ""
            if _norm(now) != _norm(last):   # never write over what the user types in this sketch
                _step(f"STOPPED writing {ino.name}: it was edited meanwhile")
                raise RuntimeError(f"STOPPED: {ino.name} was edited by someone else while the code was being "
                                   f"written, so the rest was not written. Read the file and ask the user "
                                   f"before writing it again.")
            shown += "".join(words[i:i + n])
            last = shown + tail
            ino.write_text(last, encoding="utf-8")
            time.sleep(gap)
        if last == code:
            _step(f"wrote {len(words)} changed words to {ino.name}, shown live in Arduino IDE")
            return
    ino.write_text(code, encoding="utf-8")
    _step(f"wrote {len(code.splitlines())} lines to {ino}")


def type_in_ide(code: str, sketch_path: str = "") -> str:
    """Windows: show `code` appearing word by word in the sketch's Arduino IDE window (opened if
    needed), through the file, so the user's cursor and keyboard are never used.
    sketch_path: the sketch (default: the mcp_sketch scratch)."""
    if not sys.platform.startswith("win"):
        return "type_in_ide only works on Windows. Use check_sketch(code=...) instead."
    if not code.strip():
        return "Nothing to type: pass the complete code."
    p = Path(sketch_path).expanduser().resolve() if sketch_path else SCRATCH / "mcp_sketch" / "mcp_sketch.ino"
    if p.suffix != ".ino":
        p = p / f"{p.name}.ino"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("", encoding="utf-8")
    if not _find_ide(p.stem):
        with _KeepFocus():
            msg = _open_in_ide(p)
            if _find_ide(p.stem):
                time.sleep(1)   # the window shows just before the editor does
        if not _find_ide(p.stem):
            # don't leave an empty sketch behind: a later check would compile nothing
            p.write_text(code.replace("\r\n", "\n"), encoding="utf-8")
            _step(f"IDE window didn't appear; wrote {p.name} directly")
            return msg + f"\nThe code was written to {p} directly, so the next check uses it."
    try:
        _write_live(p, code)
    except RuntimeError as e:
        return str(e)
    if _norm(p.read_text(encoding="utf-8", errors="replace")) != _norm(code):
        return f"MISMATCH: {p.name} changed right after it was written. Read the file and ask the user."
    return f"TYPED OK: {len(code.splitlines())} lines in {p.name}, file matches."


def _ide_build_time(name: str) -> float:
    """When Arduino IDE last wrote build files for the sketch `name` (0: never)."""
    root = Path(os.environ.get("LOCALAPPDATA", "")) / "arduino" / "sketches"
    times = [0.0]
    for pat in (f"*/{name}.ino.*", f"*/sketch/{name}.ino.*"):
        for f in root.glob(pat):
            try:
                times.append(f.stat().st_mtime)
            except OSError:   # being replaced right now
                pass
    return max(times)


def _ide_zoom() -> float:
    """Arduino IDE 2 zoom level from its settings file (0 = normal, below 0 = zoomed out)."""
    try:
        data = json.loads((Path.home() / ".arduinoIDE" / "settings.json").read_text(encoding="utf-8"))
    except Exception:
        return 0.0
    vals = [data.get(k) for k in ("arduino.window.zoomLevel", "window.zoomLevel")]
    try:
        return min([float(v) for v in vals if isinstance(v, (int, float))] or [0.0])
    except Exception:
        return 0.0


def _verify_in_background(title_hint: str = "") -> str:
    """Windows: press the round Verify button of the sketch's Arduino IDE window with a click message
    sent only to that window. The real cursor, the keyboard and the front window are not touched.
    The IDE's build files tell whether it started; if not, nothing else is pressed."""
    # first button of the toolbar, at a fixed spot. Upload is 36 px further right: when the IDE is
    # zoomed out the spot could land on Upload, so refuse then.
    zoom = _ide_zoom()
    if zoom < 0:
        _step(f"Verify not pressed: Arduino IDE is zoomed out (zoom level {zoom})")
        return ("Verify was not pressed: the Arduino IDE is zoomed out, and the click could hit Upload. "
                "Set File > Preferences > Interface scale back to 100% and try again.")
    w = _find_ide(title_hint)
    if not w:
        return "No Arduino IDE window found. Open the sketch first (ide open)."
    ctypes, wintypes, user32 = _win()
    hwnd, title = w
    page = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(wintypes.HWND(h), buf, 64)
        if buf.value == "Chrome_RenderWidgetHostHWND":
            page.append(h)
        return True
    user32.EnumChildWindows(wintypes.HWND(hwnd), each, 0)
    if not page:
        return "Verify was not pressed: the Arduino IDE window has no page yet. Try again in a few seconds."
    if user32.IsIconic(wintypes.HWND(hwnd)):
        # restoring it would pop it up over the user's work: leave it on the taskbar
        _step("Verify not pressed: the IDE is minimized (left there)")
        return ("Verify was not pressed in the IDE because its window is minimized, and restoring it would "
                "pop it up over your work. The compile result above is the real check.")
    scale = (user32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96) / 96
    pos = (int(20 * scale) << 16) | int(26 * scale)
    name, start = title.split(" |")[0], time.time()
    with _KeepFocus():   # a click makes the IDE ask for the focus
        for msg, keys in ((0x200, 0), (0x201, 1), (0x202, 0)):   # move, left down, left up
            user32.PostMessageW(wintypes.HWND(page[0]), msg, keys, pos)
            time.sleep(0.1)
        time.sleep(0.4)
    while time.time() < start + 8:
        if _ide_build_time(name) > start:
            _step(f"pressed Verify in '{title}' in the background; the IDE is compiling")
            return f"Pressed Verify in '{title}' in the background; the IDE started compiling."
        time.sleep(0.2)
    _step(f"pressed Verify in '{title}', but saw no compile start")
    return (f"Sent a click to Verify in '{title}', but the IDE didn't start compiling within 8 s "
            f"(busy, or a message is open in it?). Nothing else was pressed.")


def ide_button(action: str = "verify", sketch_name: str = "") -> str:
    """Windows: press Verify in the open Arduino IDE in the background so the user sees it compile.
    Upload is not pressed in the IDE (that needed its menu, which takes the keyboard): use
    test_on_board, which uploads without touching the IDE. Can't read the IDE result."""
    a = action.lower().strip()
    if a not in ("verify", "upload"):
        return "action must be 'verify' or 'upload'."
    if a == "upload":
        return ("Upload isn't pressed in the Arduino IDE: that would take your keyboard and mouse. "
                "Use test_on_board: it uploads in the background and checks the board answers.")
    return _verify_in_background(sketch_name) + (
        "\nIt can't read the IDE's result: confirm with check_sketch or serial. If the IDE fails with "
        "'No board selected', pick the board once in the IDE's board dropdown (it remembers it).")


# ---------------------------------------------------------------- parts + wiring page

BOARD_NAMES = {"arduino:samd:nano_33_iot": "Arduino Nano 33 IoT", "arduino:avr:uno": "Arduino Uno",
               "arduino:avr:mega": "Arduino Mega 2560", "arduino:avr:nano": "Arduino Nano"}
BUILTIN_LIBS = {"Wire", "SPI", "EEPROM", "SoftwareSerial", "HID", "Keyboard", "Mouse", "Arduino"}


def _plan(src: str, fqbn: str) -> dict:
    """Work out parts, libraries and connections from the code. Lines like
    `// PART: SG90 servo -> SERVO1` in the sketch add or rename parts."""
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    nocomment = re.sub(r"//.*", "", code)
    consts = dict(re.findall(r"(?:const\s+)?(?:int|byte|uint8_t|short)\s+(\w+)\s*=\s*(\w+)\s*;", nocomment))
    consts.update(re.findall(r"#define\s+(\w+)\s+(\w+)", nocomment))
    pin = lambda x: consts.get(x, x)
    board = BOARD_NAMES.get(fqbn, fqbn)
    libs = sorted(set(re.findall(r'#include\s*[<"]([\w.-]+?)\.h[>"]', nocomment)))
    parts, links = [(board, "the main board")], []
    carrier = "ArduinoMotorCarrier" in libs
    if carrier:
        parts += [("Nano Motor Carrier", "board sits on top of it"),
                  ("18650 Li-ion battery (charged)", "in the carrier's holder, carrier switch ON")]
        links.append(("BATTERY", "18650 battery"))
        for n in sorted(set(re.findall(r"\bservo([1-4])\.", nocomment))):
            parts.append((f"Servo motor", f"SERVO {n} header (brown/black = GND side)"))
            links.append((f"SERVO {n}", "Servo motor"))
        for n in sorted(set(re.findall(r"\bM([1-4])\.", nocomment))):
            parts.append((f"DC motor", f"screw terminal M{n}"))
            links.append((f"M{n}", "DC motor"))
        for n in sorted(set(re.findall(r"\bencoder([12])\.", nocomment))):
            parts.append(("Motor encoder cable", f"ENCODER {n} header"))
            links.append((f"ENC {n}", "Encoder"))
    for obj, p in re.findall(r"(\w+)\.attach\(\s*(\w+)", nocomment):
        parts.append(("Servo motor", f"signal to pin {pin(p)}, red to 5V, brown to GND"))
        links.append((f"D{pin(p)}".replace("DA", "A"), "Servo"))
    used = set()
    for fn, p in re.findall(r"\b(pinMode|digitalWrite|analogWrite|digitalRead|analogRead)\s*\(\s*(\w+)", nocomment):
        p = pin(p)
        if p in ("LED_BUILTIN", "13") or p in used:
            continue
        used.add(p)
        kind = {"analogRead": "analog sensor (e.g. potentiometer)", "digitalRead": "button / digital sensor",
                "analogWrite": "LED or motor driver (PWM)"}.get(fn, "LED / output device")
        label = p if str(p).startswith("A") else f"D{p}"
        parts.append((kind[0].upper() + kind[1:], f"on pin {label} (check what you connected)"))
        links.append((label, kind.split(" (")[0]))
    if "LED_BUILTIN" in nocomment:
        parts.append(("Built-in LED", "on the board, nothing to wire"))
    if re.search(r"Serial\.begin", nocomment):
        baud = (re.findall(r"Serial\.begin\s*\(\s*(\d+)", nocomment) or ["?"])[0]
        parts.append(("USB data cable to the computer", f"Serial at {baud} baud"))
        links.append(("USB", "Computer"))
    for name, where in re.findall(r"//\s*PART:\s*(.+?)\s*->\s*(.+)", src):  # user-declared parts win
        name, where = name.strip(), where.strip()
        key = where.upper().replace(" ", "")
        links = [l for l in links if l[0].upper().replace(" ", "") != key]
        parts = [pt for pt in parts if not re.search(rf"\b{re.escape(where)}\b|pin {re.escape(where.lstrip('Dd'))}\b", pt[1])]
        base, _, role = name.partition(",")  # "Soil moisture sensor, signal AO -> A0": one part, two pins
        base = base.strip()
        parts.append((base, f"{role.strip()} -> {where}" if role.strip() else where))
        links.append((where, base))
    declared = {n.partition(",")[0].strip() for n, _ in re.findall(r"//\s*PART:\s*(.+?)\s*->\s*(.+)", src)}
    merged: dict[str, str] = {}
    for n, w in parts:  # a declared part on several pins is one part to buy
        if n in declared and n in merged:
            merged[n] += f"; {w}"
        else:
            merged[n if n in declared else f"{n}\0{len(merged)}"] = w
    parts = [(n.split("\0")[0], w) for n, w in merged.items()]
    core = ":".join(fqbn.split(":")[:2])
    software = [f"Board package {core}", "Arduino IDE 2 or arduino-cli"] + \
               [f"Library: {l}" for l in libs if l not in BUILTIN_LIBS]
    names = " ".join(n for n, _ in parts)
    tools = []  # electronic extras only (no screwdrivers, strippers, chargers or meters)
    if any(l[0][:1] in "DA" and l[0][1:2].isdigit() for l in links):
        tools += [("Breadboard", "holds the parts while testing"),
                  ("Jumper wires (male-male)", "board pin to part, and GND to GND")]
    if "LED / output" in names or "LED or motor" in names:
        tools.append(("220 ohm resistor per LED", "stops the LED burning out"))
    return {"board": board, "parts": parts, "links": links, "software": software, "libs": libs, "tools": tools}


ICONS = {  # tiny line drawings, 24x24, drawn with currentColor
    "board": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M4 7H2M4 11H2M4 15H2M20 7h2M20 11h2M20 15h2"/><rect x="9" y="8" width="6" height="6"/>',
    "carrier": '<rect x="2" y="5" width="20" height="14" rx="2"/><rect x="7" y="8" width="10" height="5"/><path d="M5 19v2M9 19v2M15 19v2M19 19v2"/>',
    "battery": '<rect x="2" y="8" width="18" height="8" rx="2"/><path d="M20 11h2v2h-2M6 12h4M8 10v4"/>',
    "servo": '<rect x="3" y="9" width="14" height="10" rx="1"/><circle cx="8" cy="9" r="2.5"/><path d="M8 9l9-5M17 14h4"/>',
    "motor": '<circle cx="11" cy="12" r="7"/><path d="M8 15V9l3 3 3-3v6M18 12h4"/>',
    "led": '<path d="M7 14V9a5 5 0 0 1 10 0v5zM5 14h14M10 14v6M14 14v4"/>',
    "sensor": '<circle cx="12" cy="11" r="7"/><path d="M12 11l4-4M8 18v3M12 18v3M16 18v3"/>',
    "probe": '<rect x="6" y="2" width="12" height="6" rx="1"/><path d="M9 8v13l1 1M15 8v13l-1 1"/>',
    "button": '<rect x="4" y="6" width="16" height="12" rx="2"/><circle cx="12" cy="12" r="3"/>',
    "usb": '<rect x="7" y="2" width="10" height="9" rx="1"/><path d="M10 5h1M13 5h1M12 11v5M9 16h6v5H9z"/>',
    "pc": '<rect x="3" y="4" width="18" height="12" rx="1"/><path d="M8 20h8M12 16v4"/>',
    "encoder": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2"/><path d="M12 4v3M12 17v3M4 12h3M17 12h3"/>',
    "screwdriver": '<path d="M14 3l7 7-3 3-7-7zM11 6l-8 8 2 2 3 3 8-8"/>',
    "strip": '<path d="M4 4l8 8M4 20l8-8M12 12l8-4M12 12l8 4"/>',
    "breadboard": '<rect x="2" y="5" width="20" height="14" rx="1"/><path d="M2 12h20M5 8h.1M8 8h.1M11 8h.1M14 8h.1M5 16h.1M8 16h.1M11 16h.1M14 16h.1" stroke-width="2.5"/>',
    "wire": '<path d="M3 18c6 0 4-12 10-12s5 6 8 6"/><rect x="1" y="16" width="4" height="4"/><rect x="19" y="10" width="4" height="4"/>',
    "resistor": '<path d="M2 12h4l2-4 3 8 3-8 3 8 2-4h3"/>',
    "meter": '<rect x="5" y="2" width="14" height="20" rx="2"/><rect x="8" y="5" width="8" height="5"/><circle cx="12" cy="16" r="3"/>',
    "charger": '<rect x="3" y="7" width="18" height="12" rx="2"/><path d="M13 9l-3 4h4l-3 4"/>',
    "part": '<rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3"/>',
}
ICON_WORDS = [("charger", "charger"), ("resistor", "resistor"), ("carrier", "carrier"), ("battery", "battery"), ("18650", "battery"),
              ("servo", "servo"), ("motor", "motor"), ("led", "led"), ("moisture", "probe"), ("soil", "probe"), ("sensor", "sensor"), ("potentiometer", "sensor"),
              ("button", "button"), ("usb", "usb"), ("computer", "pc"), ("encoder", "encoder"),
              ("screwdriver", "screwdriver"), ("stripper", "strip"), ("breadboard", "breadboard"),
              ("jumper", "wire"), ("multimeter", "meter"), ("arduino", "board")]


def _icon(name: str, size: int = 28) -> str:
    n = name.lower()
    key = next((v for k, v in ICON_WORDS if k in n), "part")
    return (f'<svg class="ic" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[key]}</svg>')


def _wire_hint(port: str) -> tuple:
    """(wire class, short how-to) for a connection label."""
    p = port.upper().replace(" ", "")
    if p == "BATTERY":
        return "pw", "+ end to the + mark"
    if p == "USB":
        return "us", "data cable, not charge-only"
    if p.startswith("SERVO"):
        return "sg", "3-pin plug, brown wire = GND"
    if re.match(r"M\d", p):
        return "pw", "2 wires, swap them to reverse"
    if p.startswith("ENC"):
        return "sg", "encoder cable plug"
    return "sg", "signal wire; also GND to GND"


SKIP_BUY = ("Built-in LED", "USB data cable to the computer")


def _shop_html(plan: dict) -> str:
    """Search links only (no scraping): where to buy, example projects, CAD models."""
    import html
    from urllib.parse import quote_plus as q
    e = html.escape
    a = lambda url, t: f'<a href="{e(url)}" target="_blank" rel="noopener">{t}</a>'
    buy = []
    for name, _ in dict.fromkeys((n, 0) for n, _ in plan["parts"]):
        if name in SKIP_BUY:
            continue
        k = q(name.split(" (")[0] + ("" if "arduino" in name.lower() else " arduino"))
        buy.append(f'<li><b>{e(name)}</b> <span>'
                   + " · ".join([a(f"https://www.amazon.com/s?k={k}", "Amazon").replace('href="', 'class="amz" href="'),
                                 a(f"https://www.aliexpress.com/wholesale?SearchText={k}", "AliExpress"),
                                 a(f"https://www.ebay.com/sch/i.html?_nkw={k}", "eBay"),
                                 a(f"https://www.google.com/search?q={k}+site%3Astore.arduino.cc", "Arduino Store"),
                                 a(f"https://www.google.com/search?tbm=shop&q={k}", "compare prices")])
                   + "</span></li>")
    topic = " ".join(dict.fromkeys([plan["board"]] + [n.split(" (")[0] for n, _ in plan["parts"][1:4]
                                                     if n not in SKIP_BUY]))
    t = q(topic)
    proj = " · ".join([a(f"https://projecthub.arduino.cc/search?q={t}", "Arduino Project Hub"),
                       a(f"https://www.hackster.io/search?q={t}", "Hackster"),
                       a(f"https://www.instructables.com/search/?q={t}", "Instructables")])
    cad = " · ".join([a(f"https://www.printables.com/search/models?q={t}", "Printables"),
                      a(f"https://www.thingiverse.com/search?q={t}", "Thingiverse"),
                      a(f"https://grabcad.com/library?query={q(plan['board'])}", "GrabCAD (board 3D model)")])
    regions = "".join(f'<option value="{d}">{d}</option>' for d in
                      ("amazon.com", "amazon.de", "amazon.co.uk", "amazon.fr", "amazon.it", "amazon.es",
                       "amazon.nl", "amazon.ca", "amazon.com.au", "amazon.co.jp", "amazon.in", "amazon.sg"))
    return f"""<section><h2>Where to buy</h2><p class="sub">Amazon site: <select id="amz">{regions}</select>
 · {a("https://www.google.com/maps/search/electronics+components+store", "electronics shops near me")}</p>
<ul>{"".join(buy)}</ul></section>
<section><h2>Ideas and 3D models</h2><ul><li><b>Similar projects</b> <span>{proj}</span></li>
<li><b>CAD / 3D-print models</b> <span>{cad}</span></li></ul></section>
<script>(function(){{var s=document.getElementById('amz'),k='arduino-mcp-amz';
function set(d){{document.querySelectorAll('a.amz').forEach(function(x){{x.href=x.href.replace(/amazon\\.[a-z.]+/,d)}})}}
try{{var v=localStorage.getItem(k);if(v){{s.value=v;set(v)}}}}catch(_){{}}
s.onchange=function(){{set(s.value);try{{localStorage.setItem(k,s.value)}}catch(_){{}}}}}})()</script>"""


def _dots(pts, r: float = 4.5, cls: str = "dot") -> str:
    return "".join(f'<circle cx="{x}" cy="{y}" r="{r}" class="{cls}"/>' for x, y in pts)


NANO_LEFT = ["D13", "3V3", "AREF", "A0", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "5V", "RST", "GND", "VIN"]
NANO_RIGHT = ["D12", "D11", "D10", "D9", "D8", "D7", "D6", "D5", "D4", "D3", "D2", "GND", "RST", "RX0", "TX1"]
SERVO_WIRES = [("signal", "#ffa53a"), ("+5V", "#ff5a5a"), ("GND", "#b07a50")]


def _footprint(kind: str, x: int, y: int) -> str:
    """Top-down outline of a part; its wire pins sit at x, offsets -12/0/+12 around y."""
    b = x + 40
    if kind == "servo":
        return (f'<rect x="{b+12}" y="{y-28}" width="120" height="56" rx="4"/><rect x="{b}" y="{y-8}" width="12" height="16"/>'
                f'<rect x="{b+132}" y="{y-8}" width="12" height="16"/><circle cx="{b+47}" cy="{y}" r="18"/>'
                f'<path d="M{b+47} {y}h60"/><circle cx="{b+47}" cy="{y}" r="5"/>')
    if kind == "motor":
        return (f'<rect x="{b}" y="{y-20}" width="16" height="40" rx="3"/><circle cx="{b+60}" cy="{y}" r="44"/>'
                f'<circle cx="{b+60}" cy="{y}" r="10"/><path d="M{b+104} {y}h26"/>'
                f'<text x="{b+4}" y="{y-24}" class="pin">+</text><text x="{b+4}" y="{y+38}" class="pin">-</text>')
    if kind == "led":
        return f'<path d="M{b} {y-22}h10a22 22 0 1 1 0 44h-10z"/>'
    if kind == "probe":  # soil moisture probe: small board on top, two long prongs
        return (f'<rect x="{b}" y="{y-34}" width="60" height="22" rx="3"/>'
                f'<path d="M{b+16} {y-12}v44l4 6M{b+44} {y-12}v44l-4 6"/>')
    if kind == "sensor":
        return f'<circle cx="{b+34}" cy="{y}" r="32"/><path d="M{b+34} {y}l18 -18"/>'
    if kind == "button":
        return f'<rect x="{b}" y="{y-28}" width="56" height="56" rx="4"/><circle cx="{b+28}" cy="{y}" r="16"/>'
    if kind in ("pc", "usb"):
        return (f'<rect x="{b}" y="{y-44}" width="150" height="88" rx="6"/><rect x="{b+10}" y="{y-34}" width="130" height="62"/>'
                f'<path d="M{b-15} {y+54}h180"/>')
    return f'<rect x="{b}" y="{y-30}" width="100" height="60" rx="3"/>'


def _board_geometry(plan: dict, T: int) -> dict:
    """Outline SVG + {port: [(x, y, edge, wire_label, colour)]} for the board seen from above.
    Nano pin order is the standard Nano header. Motor Carrier port positions are approximate."""
    nano = "nano" in plan["board"].lower()
    carrier = "Nano Motor Carrier" in " ".join(p for p, _ in plan["parts"])
    ports, svg, notes = {}, [], []
    used = {l[0].upper().replace(" ", "") for l in plan["links"]}
    if nano:
        nx = 260 if carrier else 150
        ny = T + (90 if carrier else 50)
        rx = nx + 180
        svg.append(f'<g class="o"><rect x="{nx-22}" y="{ny-40}" width="224" height="{14*30+70}" rx="8"/>'
                   f'<rect x="{nx+68}" y="{ny-56}" width="44" height="30" rx="4"/></g>'
                   f'<text x="{nx+90}" y="{ny+14*30/2+5}" text-anchor="middle" class="hint" '
                   f'transform="rotate(-90 {nx+90} {ny+14*30/2})">{plan["board"]}</text>')
        for col, names, edge, tx, anchor in ((nx, NANO_LEFT, "l", nx + 14, "start"),
                                              (rx, NANO_RIGHT, "r", rx - 14, "end")):
            for i, nm in enumerate(names):
                y = ny + i * 30
                key = {"RX0": "D0", "TX1": "D1"}.get(nm, nm)
                hot = key in used
                svg.append(_dots([(col, y)], 6.5 if hot else 3.5, "dot hot" if hot else "dot"))
                svg.append(f'<text x="{tx}" y="{y+5}" text-anchor="{anchor}" class="{"pinhot" if hot else "pinsm"}">{nm}</text>')
                ports.setdefault(key, [(col, y, edge, "signal", "#ffffff")])
        ports["GND_"] = [(rx, ny + 11 * 30, "r", "GND", "#9fb3d9")]
        ports["5V_"] = [(nx, ny + 11 * 30, "l", "+5V", "#ff5a5a")]
        ports["USB"] = [(nx + 90, ny - 56, "t", "USB cable", "#ffffff")]
        if carrier:
            cx0, cy0, cw, ch = 80, T, 540, 14 * 30 + 200
            svg.append(f'<g class="o"><rect x="{cx0}" y="{cy0}" width="{cw}" height="{ch}" rx="12" class="ap"/>'
                       f'<rect x="{cx0+22}" y="{cy0+120}" width="70" height="300" rx="30"/>'
                       f'<rect x="{cx0+30}" y="{cy0+440}" width="54" height="26" rx="4"/></g>'
                       f'<text x="{cx0+57}" y="{cy0+145}" text-anchor="middle" class="pin">+</text>'
                       f'<text x="{cx0+57}" y="{cy0+410}" text-anchor="middle" class="pin">-</text>'
                       f'<text x="{cx0+57}" y="{cy0+275}" text-anchor="middle" class="hint" '
                       f'transform="rotate(-90 {cx0+57} {cy0+270})">18650 battery</text>'
                       f'<text x="{cx0+57}" y="{cy0+485}" text-anchor="middle" class="pinsm">ON/OFF</text>'
                       f'<text x="{cx0+cw-14}" y="{cy0+26}" text-anchor="end" class="hint">Nano Motor Carrier</text>')
            ex = cx0 + cw
            for n in range(1, 5):
                y = cy0 + 70 + (n - 1) * 80
                key, hot = f"SERVO{n}", f"SERVO{n}" in used
                svg.append(f'<rect x="{ex-30}" y="{y-20}" width="18" height="40" class="o"/>'
                           + _dots([(ex - 21, y - 12 + 12 * k) for k in range(3)], 5 if hot else 3.5, "dot hot" if hot else "dot")
                           + f'<text x="{ex-38}" y="{y+5}" text-anchor="end" class="{"pinhot" if hot else "pinsm"}">SERVO {n}</text>')
                ports[key] = [(ex - 21, y - 12 + 12 * k, "r", w, c) for k, (w, c) in enumerate(SERVO_WIRES)]
            by = cy0 + ch
            for n in range(1, 5):
                x = cx0 + 150 + (n - 1) * 95
                key, hot = f"M{n}", f"M{n}" in used
                svg.append(f'<rect x="{x-24}" y="{by-34}" width="48" height="22" class="o"/>'
                           + _dots([(x - 12, by - 23), (x + 12, by - 23)], 5 if hot else 3.5, "dot hot" if hot else "dot")
                           + f'<text x="{x}" y="{by-42}" text-anchor="middle" class="{"pinhot" if hot else "pinsm"}">M{n} + -</text>')
                ports[key] = [(x - 12, by - 23, "b", f"M{n}+", "#ff5a5a"), (x + 12, by - 23, "b", f"M{n}-", "#9fb3d9")]
            notes.append("Motor Carrier port positions are approximate (Arduino's docs don't give them). "
                         "Match the labels printed on your board.")
            notes.append("Servo plug: brown/black = GND (-), red = +5V (middle), orange/yellow = signal. "
                         "Line brown up with the - or GND mark on the header.")
        top, bottom, right = (T, T + 14 * 30 + 200, 620) if carrier else (ny - 60, ny + 14 * 30 + 40, rx + 30)
    else:  # generic board: used ports in a column, not to scale
        hs = [l[0] for l in plan["links"]]
        h = 60 * (len(hs) + 2) + 50
        svg.append(f'<g class="o"><rect x="80" y="{T}" width="300" height="{h}" rx="10"/></g>'
                   f'<text x="100" y="{T+30}" class="hint">{plan["board"]}</text>')
        for i, p in enumerate(hs + ["5V", "GND"]):
            y = T + 70 + i * 60
            hot = i < len(hs)
            svg.append(_dots([(380, y)], 6.5 if hot else 4.5, "dot hot" if hot else "dot")
                       + f'<text x="364" y="{y+5}" text-anchor="end" class="{"pinhot" if hot else "pin"}">{p}</text>')
            key = p.upper().replace(" ", "")
            ports[{"5V": "5V_", "GND": "GND_"}.get(key, key) if not hot else key] = [
                (380, y, "r", {"USB": "USB cable", "5V": "+5V", "GND": "GND"}.get(key, "signal"),
                 {"5V": "#ff5a5a", "GND": "#9fb3d9"}.get(key, "#ffffff"))]
        notes.append(f"Pin positions for {plan['board']} are not drawn to scale: use the labels on your board.")
        top, bottom, right = T, T + h, 400
    return {"svg": "".join(svg), "ports": ports, "notes": notes, "top": top, "bottom": bottom, "right": right}


def _schematic_svg(sketch: str, plan: dict) -> str:
    """Wiring drawing, blueprint style: the board from above with its real header pins, each wire from
    the exact pin/port to the part. Approximate positions are said so on the drawing."""
    import html
    e = html.escape
    T = 170
    g = _board_geometry(plan, T)
    P = g["ports"]
    items = []  # (part, kind, [(x, y, edge, label, colour)])
    roles = {}  # (part, pin) -> its pin name on the part, from `// PART: name, role -> pin` notes
    for name, where in plan["parts"]:
        for seg in where.split(";"):
            if "->" in seg and seg.split("->")[0].strip():
                roles[(name, seg.split("->")[1].strip().upper().replace(" ", ""))] = seg.split("->")[0].split()[-1]
    for port, part in plan["links"]:
        key = port.upper().replace(" ", "")
        kind = next((v for k, v in ICON_WORDS if k in part.lower()), "part")
        if key == "BATTERY" and "SERVO1" in P:
            continue  # sits in the carrier's own holder, drawn on the board
        src = list(P.get(key, []))
        if not src:
            continue
        if len(src) == 1 and key != "USB":  # a single board pin: add the power/ground wires it needs
            if kind == "servo":
                src = [src[0]] + P["5V_"] + P["GND_"]
                src = [(x, y, ed, w, c) for (x, y, ed, _, _), (w, c) in zip(src, SERVO_WIRES)]
            else:
                src = src + P["GND_"]
        role = roles.get((part, key))
        if role and src:  # a named pin of a declared part: label the wire with it (VCC in red)
            x, y, ed, _, _ = src[0]
            src[0] = (x, y, ed, role, "#ff5a5a" if role.upper() in ("VCC", "V+", "5V", "+") else "#ffffff")
        same = next((it for it in items if it[0] == part and role), None)
        if same:  # one part on several pins: one drawing, every wire to it, one GND
            gnd = [w for w in same[3] + src if w[3] == "GND"][:1]
            same[3][:] = [w for w in same[3] if w[3] != "GND"] + [w for w in src if w[3] != "GND"] + gnd
            continue
        items.append((part, kind, port, src))
        if kind == "servo" and "33 IoT" in plan["board"] and src[1][3] == "+5V" and "SERVO1" not in P:
            g["notes"].append("Nano 33 IoT: its 5V pin stays off until the VUSB jumper is soldered. "
                              "Power the servo from a separate 5V supply (GND shared) if it doesn't move.")
    order = {"t": 0, "r": 1, "l": 2, "b": 3}
    items.sort(key=lambda it: (order[it[3][0][2]], it[3][0][1], it[3][0][0]))
    W, PX = 1320, 980
    step = 200
    rows_top = T + 20
    n = max(1, len(items))
    span = max(g["bottom"] - T, step * n)
    ys = [rows_top + int(span * (i + 0.5) / n) for i in range(n)]
    lane_b = g["bottom"] + 30
    o, labels = [], []
    ch, bl, tl = g["right"] + 40, 0, 0
    for (part, kind, port, src), yr in zip(items, ys):
        offs = [-20, 0, 20] if len(src) == 3 else ([-14, 14] if len(src) == 2 else
                                                   [int(20 * (k - (len(src) - 1) / 2)) for k in range(len(src))])
        for (x, y, edge, wl, col), off in zip(src, offs):
            ty = yr + off
            if edge == "r":
                pts = [(x, y), (ch, y), (ch, ty)]
            elif edge == "t":
                ly = g["top"] - 40 - 14 * tl; tl += 1
                pts = [(x, y), (x, ly), (ch, ly), (ch, ty)]
            else:  # left or bottom: run under the board
                ly = lane_b + 14 * bl; bl += 1
                pts = [(x, y), ((x - 30) if edge == "l" else x, y), ((x - 30) if edge == "l" else x, ly), (ch, ly), (ch, ty)]
            pts.append((PX, ty))
            d = "M" + " L".join(f"{a} {b}" for a, b in pts)
            dash = ' stroke-dasharray="7 5"' if wl in ("GND",) or wl.endswith("-") else ""
            o.append(f'<path d="{d}" class="w" stroke="{col}"{dash}/>')
            labels.append(f'<text x="{PX-12}" y="{ty-5}" text-anchor="end" class="wl" fill="{col}">{e(wl)}</text>')
            ch += 14
        o.append(f'<g class="o">{_footprint(kind, PX, yr)}</g>' + _dots([(PX, yr + k) for k in offs]))
        hint = _wire_hint(port)[1]
        o.append(f'<text x="{PX+44}" y="{yr-62}" class="lbl">{e(part)}</text>'
                 f'<text x="{PX+44}" y="{yr+72}" class="hint">{e(hint)}</text>')
    H = max(lane_b + 14 * bl, ys[-1] + 90 if items else 0) + 40 + 26 * len(g["notes"])
    W = max(W, PX + 330)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
           f'font-family="Segoe UI,Arial,sans-serif" role="img" aria-label="wiring drawing of {e(sketch)}">',
           '<style>.o{fill:none;stroke:#fff;stroke-width:2}.ap{stroke-dasharray:10 6}'
           '.dot{fill:#fff;stroke:none;filter:url(#gl)}.hot{fill:#ffe066}text{fill:#fff;stroke:none}'
           '.ttl{font-size:30px;font-weight:700}.lbl{font-size:22px;font-weight:700}.hint{font-size:16px;fill:#cfe0ff}'
           '.pin{font-size:18px;font-weight:700}.pinsm{font-size:12px;fill:#b9c6e6}'
           '.pinhot{font-size:16px;font-weight:700;fill:#ffe066}.wl{font-size:14px;font-weight:700}'
           '.w{fill:none;stroke-width:3;stroke-linejoin:round}</style>',
           '<defs><filter id="gl" x="-2" y="-2" width="5" height="5"><feGaussianBlur stdDeviation="3" result="b"/>'
           '<feFlood flood-color="#7fd0ff"/><feComposite in2="b" operator="in"/>'
           '<feMerge><feMergeNode/><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>',
           f'<rect width="{W}" height="{H}" fill="#3d4b78"/>',
           f'<text x="40" y="52" class="ttl">{e(sketch)}: how to wire it</text>',
           '<text x="40" y="80" class="hint">Yellow = pins/ports this sketch uses. Dashed = GND or minus.</text>',
           g["svg"], "".join(o), "".join(labels)]
    for i, nt in enumerate(g["notes"]):
        out.append(f'<text x="40" y="{H-24-26*(len(g["notes"])-1-i)}" class="hint">{e(nt)}</text>')
    out.append("</svg>")
    return "".join(out)


def _guide_html(sketch: str, plan: dict) -> str:
    import html
    e = html.escape
    svg = _schematic_svg(sketch, plan)
    li = lambda items: "".join(f'<li><label><input type="checkbox"> {_icon(a)} <span class="t"><b>{e(a)}</b> '
                               f'<span>{e(b)}</span></span></label></li>' for a, b in items)
    sw = "".join(f'<li><label><input type="checkbox"> {e(x)}</label></li>' for x in plan["software"])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(sketch)} parts</title><style>
:root{{--bg:#fff;--fg:#1b1f24;--mut:#5b6470;--card:#f3f5f7;--acc:#00878f;--line:#9aa4ae}}
@media (prefers-color-scheme:dark){{:root{{--bg:#16191d;--fg:#e8eaed;--mut:#a0a8b2;--card:#22272d;--acc:#2bb7bf;--line:#5d6670}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}}
main{{max-width:820px;margin:auto;padding:24px 16px}} h1{{font-size:22px;margin:0 0 4px}}
.sub{{color:var(--mut);margin:0 0 20px}} section{{background:var(--card);border-radius:12px;padding:16px;margin:14px 0}}
h2{{font-size:16px;margin:0 0 8px}} ul{{list-style:none;padding:0;margin:0}} li{{padding:4px 0}}
li span span{{color:var(--mut)}} li label{{display:flex;gap:10px;align-items:center}}
.ic{{flex:none;color:var(--acc)}} .pi .ic{{color:var(--acc)}} .bi .ic{{color:#fff}} .h{{fill:var(--mut);font-size:11px}}
.pw{{stroke:#d9534f}} .sg{{stroke:var(--acc)}} .us{{stroke:var(--line)}} .lg{{color:var(--mut);font-size:13px;margin:6px 0 0}}
.k{{display:inline-block;width:18px;height:3px;margin:0 6px 3px 12px;background:var(--line)}} .k.pw{{background:#d9534f}}
.k.sg{{background:var(--acc)}} .sc svg{{width:100%;height:auto;border-radius:8px}} .w{{stroke-width:3}}
.b{{fill:var(--acc)}} .bt{{fill:#fff;font-weight:600;font-size:15px}} .p{{fill:var(--bg);stroke:var(--line)}}
text{{fill:var(--fg);font-size:13px}} .l{{fill:var(--acc);font-weight:600;font-size:12px}}
.d{{fill:var(--acc)}} a{{color:var(--acc)}} select{{font:inherit}} .note{{color:var(--mut);font-size:13px}}</style></head><body><main>
<h1>{e(sketch)}: what you need</h1><p class="sub">Worked out from the sketch and its saved wiring. Tick things off as you go.</p>
<section><h2>Wiring schematic</h2><div class="sc">{svg}</div></section>
<section><h2>Parts</h2><ul>{li(plan["parts"])}</ul></section>
<section><h2>Also needed</h2><ul>{li(plan["tools"])}</ul></section>
<section><h2>Software</h2><ul>{sw}</ul></section>
{_shop_html(plan)}
<p class="note">Worked out from the code, so it knows which pins and ports are used, not which exact part you
plugged in. Add a line like <code>// PART: SG90 servo -> SERVO1</code> to the sketch to name a part.
Shop, project and CAD links are searches, not checked prices or stock.</p>
</main></body></html>"""



_PAGES_SEEN = SCRATCH / "opened_pages.json"


def _open_page(target, suffix: str = "") -> bool:
    """Pages are NOT opened by default: the reply gives the link and the user opens it when they
    want, so no tab pops up over their work. Later runs rewrite the same file (reload the tab).
    ARDUINO_MCP_BROWSER=1: open each page in the browser, but only the first time for that file."""
    key = str(target)
    if "://" not in key and not suffix:
        try:
            _UI_PAGES.add(str(Path(key).resolve()))
        except Exception:
            pass
    if os.environ.get("ARDUINO_MCP_BROWSER") != "1":
        _step(f"page ready, not opened (open it when you want): {key}")
        return False
    try:
        seen = set(json.loads(_PAGES_SEEN.read_text(encoding="utf-8")))
    except Exception:
        seen = set()
    if key in seen:
        _step(f"page updated, not opened again (reload its tab): {key}")
        return False
    try:
        import webbrowser
        url = target.as_uri() if isinstance(target, Path) else key
        webbrowser.open(url + suffix)
        seen.add(key)
        _PAGES_SEEN.parent.mkdir(parents=True, exist_ok=True)
        _PAGES_SEEN.write_text(json.dumps(sorted(seen)[-500:]), encoding="utf-8")
        _step(f"opened {key} in the browser (only this first time)")
        return True
    except Exception:
        return False


def _wiring_part_notes(folder: Path) -> str:
    """`// PART:` lines worked out from the project's wiring.json wires (part.TERM <-> pin:N), so the
    parts page and schematic show the real parts instead of guessing from the code."""
    try:
        spec = json.loads((folder / "wiring.json").read_text(encoding="utf-8"))
    except Exception:
        return ""
    label = {p.get("id"): p.get("label") or p.get("id") for p in spec.get("parts", [])}
    lines = []
    for st in spec.get("steps", []):
        for w in st.get("wires", []):
            ends = [str(x) for x in w[:2]]
            pin = next((x[4:] for x in ends if x.startswith("pin:")), None)
            term = next((x for x in ends if "." in x and not x.startswith(("pin:", "pc.", "usb"))), None)
            if not pin or not term or pin.upper().startswith("GND") or pin.upper() in ("5V", "3V3", "3.3V", "VIN"):
                continue
            pid, t = term.split(".", 1)
            if pid not in label:
                continue
            pin = pin if pin.upper().startswith("A") else f"D{pin}"
            lines.append(f"// PART: {label[pid]}, {t} -> {pin}")
    return "\n".join(lines)


def _write_guide(sk: "Sketch", fqbn: str) -> str:
    src = sk.ino.read_text(encoding="utf-8", errors="replace")
    if "// PART:" not in src:
        src += "\n" + _wiring_part_notes(sk.src_dir)
    plan = _plan(src, fqbn)
    out = sk.src_dir / f"{sk.ino.stem}_parts.html"
    out.write_text(_guide_html(sk.ino.stem, plan), encoding="utf-8")
    (sk.src_dir / f"{sk.ino.stem}_schematic.svg").write_text(_schematic_svg(sk.ino.stem, plan), encoding="utf-8")
    _step(f"wrote {out}")
    try:
        _open_page(out)
    except Exception:
        pass
    return f"PARTS PAGE: {out} + {sk.ino.stem}_schematic.svg ({len(plan['parts'])} parts, {len(plan['tools'])} tools, {len(plan['links'])} connections)"


# ---------------------------------------------------------------- public tools
# 8 small tools. Descriptions are kept short on purpose: they cost tokens.

_WIRING_SHOWN: set = set()


def _wiring_nudge(out: str, code: str, sketch_path: str, fqbn: str) -> str:
    """After the first clean compile of a sketch that uses wired parts, tell Claude to
    show the 3D step-by-step wiring page (the user wants it for every new project)."""
    if "COMPILE OK" not in out:
        return ""
    try:
        src = code or Path(sketch_path).read_text(encoding="utf-8", errors="replace")
        if not [l for l in _plan(src, fqbn or DEFAULT_FQBN)["links"] if l[0] != "USB"]:
            return ""
    except Exception:
        return ""
    key = hashlib.md5(re.sub(r"\s+", "", src).encode()).hexdigest()
    if key in _WIRING_SHOWN:
        return ""
    _WIRING_SHOWN.add(key)
    return "\nNEXT: call wiring_steps now so the user sees how to wire this project (3D, step by step)."


@tool
def check_sketch(code: str = "", sketch_path: str = "", fqbn: str = "", guide: bool = False) -> str:
    """Compile + check (no board). Pass code or sketch_path. Errors come with line, code, hint.
    guide=True: also open a parts + wiring page for the user."""
    out = _check_sketch(sketch_path=sketch_path, code=code, fqbn=fqbn)
    out += _wiring_nudge(out, code, sketch_path, fqbn)
    if guide:
        sk = Sketch(sketch_path) if sketch_path else Sketch(str(SCRATCH / "mcp_sketch" / "mcp_sketch.ino"))
        try:
            _, board = _resolve("", fqbn, sk.dir if not sk.tmp else None, need_port=False)
            out += "\n" + _write_guide(sk, board)
        finally:
            sk.cleanup()
    return out


@tool
def wiring_steps(steps: list[dict] = [], parts: list[dict] = [], board: str = "mega",
                 title: str = "Wiring", sketch_path: str = "") -> str:
    """Open a 3D step-by-step breadboard wiring page (Back/Next). steps: [{title, notes[],
    place[part ids], wires[[from,to,color]]}]. Ends: hole 'j10', rail '+top' '-bot' ('-bot:13'),
    board 'pin:10' 'pin:GND', part 'servo.SIG' 'motor.1', chip 'U1.3', 'usb' to 'pc.USB',
    'bat.+' to 'power.jack+'. parts: [{id,type: dip(pins,col)|power|resistor(a,b)|led(a,k,color)|
    servo|motor|battery9v|laptop|generic(terms,label)}]. Always end with USB-to-laptop (+battery) step.
    sketch_path alone (a path or the sketch's name): use that project's saved wiring.json."""
    import wiring3d
    sp = Path(sketch_path).expanduser() if sketch_path else None
    folder = (sp if sp.is_dir() else sp.parent) if sp else SCRATCH
    saved = folder / "wiring.json"
    if not steps and sp and saved.exists():  # no steps given: use the project's own wiring.json
        spec = json.loads(saved.read_text(encoding="utf-8"))
        steps, parts = spec.get("steps", []), parts or spec.get("parts", [])
        board = spec.get("board", board)
        if title == "Wiring":
            title = spec.get("title", folder.name)
        _step(f"used the steps in {saved}")
    if not steps:
        return "Give steps, or a sketch_path whose folder has a wiring.json with steps."
    page = wiring3d.build_html(title, board, list(parts), list(steps))
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / (re.sub(r"\W+", "_", title).strip("_").lower() + "_wiring_steps.html")
    out.write_text(page, encoding="utf-8")
    _step(f"wrote {out}")
    if sketch_path:
        try:
            _WIRING_SHOWN.add(hashlib.md5(re.sub(r"\s+", "", Path(sketch_path).read_text(encoding="utf-8", errors="replace")).encode()).hexdigest())
        except Exception:
            pass
    try:
        _open_page(out)
    except Exception:
        pass
    return f"WIRING STEPS: {out} ({len(steps)} steps, {sum(len(s.get('wires', [])) for s in steps)} wires)"


@tool
def test_on_board(code: str = "", sketch_path: str = "", expect: list[str] = [],
                  send: list[str] = [], fail_on: list[str] = [], upload: bool = True,
                  port: str = "", fqbn: str = "", baud: int = 115200, seconds: float = 8) -> str:
    """Compile, upload, send lines, read Serial -> PASS if all `expect` text seen.
    Port/board auto-detected. Sketch should print markers (e.g. READY) repeatedly."""
    return _test_on_board(port=port, sketch_path=sketch_path, code=code, fqbn=fqbn,
                          expect=list(expect), fail_on=list(fail_on), send=list(send),
                          baud=baud, seconds=seconds, upload=upload)


@tool
def serial(text: str = "", port: str = "", baud: int = 115200, seconds: float = 3) -> str:
    """Send a line (optional) and read Serial output."""
    return _serial(port=port, text=text, baud=baud, seconds=seconds)


@tool
def boards(search: str = "") -> str:
    """No args: arduino-cli status + connected boards. search: find a board's FQBN."""
    if search:
        return search_boards(search)
    return check_setup() + "\nConnected:\n" + list_connected_boards()


@tool
def install(name: str) -> str:
    """Install a board core ('arduino:samd'), a library ('Servo', pinned 'Servo@1.2.1'),
    or every library in a libraries.lock file / project folder."""
    if name.endswith(".lock") or Path(name).expanduser().is_dir():
        return install_from_lock(name)
    return install_core(name) if re.fullmatch(r"[\w.-]+:[\w.-]+", name) else install_library(name)



def _updatable() -> list[tuple[str, str, str]]:
    """[(library, installed, newest)] for installed libraries that have a newer version."""
    _, out = _exec(["lib", "list", "--updatable", "--format", "json"], 120)
    try:
        data = json.loads(out[out.index("{") if out.lstrip().startswith("{") else out.index("["):])
    except Exception:
        return []
    libs = data.get("installed_libraries", []) if isinstance(data, dict) else data
    res = []
    for e in libs or []:
        lib = e.get("library", e)
        rel = e.get("release") or {}
        res.append((lib.get("name", ""), lib.get("version", ""), rel.get("version", "")))
    return [r for r in res if r[0]]


def update_libraries(name: str = "") -> str:
    """Update installed libraries (all, or only `name`) to their newest version, like the IDE's
    "Updates are available" notice, then report what changed."""
    _exec(["lib", "update-index"], 300)   # always fresh here: a release from today must show up
    todo = [u for u in _updatable() if not name or u[0].lower() == name.lower()]
    if not todo:
        _step("no library updates")
        return f"Library {name} is already the newest version." if name else "All libraries are up to date."
    code, out = _exec(["lib", "upgrade", *[u[0] for u in todo]], 900)
    left = {u[0] for u in _updatable()}
    done = [f"{n} {a} -> {b}" for n, a, b in todo if n not in left]
    failed = [n for n, _, _ in todo if n in left]
    _step(f"updated {len(done)} librar{'y' if len(done) == 1 else 'ies'}")
    lines = [f"UPDATED: {', '.join(done)}"] if done else []
    if failed:
        lines.append(f"NOT UPDATED: {', '.join(failed)}\n{out[-400:]}")
    lines.append("Sketches pinned with library lock keep their pinned versions. Recompile to check nothing broke.")
    return "\n".join(lines)

@tool
def library(name: str = "", filter: str = "", search: str = "", lock: str = "", find: str = "",
            install: bool = False, update: bool = False) -> str:
    """Real functions of installed library `name` (filter narrows). search: find libraries (version,
    headers). No args: list installed. find=sketch path: which libraries it needs, installed or
    missing (install=True installs them). lock=sketch path: pin versions in sketch.yaml + libraries.lock.
    update=True: update installed libraries to their newest version (all, or only `name`)."""
    if update:
        return update_libraries(name)
    if find:
        return find_libraries(find, install)
    if lock:
        return lock_libraries(lock)
    return search_libraries(search) if search else library_api(name, filter)



def _ide_open_wait() -> float:
    """The first IDE start after the add-on was (re)installed unpacks it and can take ~2-3 min."""
    mark = Path.home() / ".arduinoIDE" / "plugins" / ".arduino-mcp-fresh"
    if mark.exists():
        try:
            mark.unlink()
        except OSError:
            pass
        return max(IDE_OPEN_WAIT, 240.0)
    return IDE_OPEN_WAIT


def _drop_deployed_addon() -> None:
    """The IDE unpacks a .vsix only once (into deployedPlugins) and keeps using that copy: remove our
    old copy so the next start unpacks the new version. Files in use (IDE running) may stay;
    `ide close` tries again."""
    import shutil
    deployed = Path.home() / ".arduinoIDE" / "deployedPlugins" / "arduino-mcp-dashboard"
    if deployed.is_dir():
        shutil.rmtree(deployed, ignore_errors=True)
    mark = Path.home() / ".arduinoIDE" / "plugins" / ".arduino-mcp-redeploy"
    if not deployed.exists() and mark.exists():
        try:
            mark.unlink()
        except OSError:
            pass


def _install_ide_addon() -> str:
    """Install the Project dashboard add-on (ide-extension/, a VS Code extension) into Arduino IDE 2:
    a .vsix file in ~/.arduinoIDE/plugins (the place the IDE loads .vsix add-ons from, like the
    LittleFS uploader). It loads the next time the IDE starts; this never restarts the IDE."""
    import json, shutil, zipfile
    src = Path(__file__).resolve().parent / "ide-extension"
    plugins = Path.home() / ".arduinoIDE" / "plugins"
    if not (src / "package.json").exists():
        return f"Add-on files not found in {src}."
    plugins.mkdir(parents=True, exist_ok=True)
    old = plugins / "arduino-mcp-dashboard"  # 0.15.0 copied an unpacked folder, which the IDE ignores
    if (old / "extension" / "package.json").exists() and "arduinoMcp.dashboard" in (
            old / "extension" / "package.json").read_text(encoding="utf-8", errors="replace"):
        shutil.rmtree(old, ignore_errors=True)
    pkg = json.loads((src / "package.json").read_text(encoding="utf-8"))
    # the IDE unpacks a .vsix only once, into deployedPlugins: drop our old unpacked copy so the
    # next start unpacks the new version
    _drop_deployed_addon()
    if (Path.home() / ".arduinoIDE" / "deployedPlugins" / "arduino-mcp-dashboard").is_dir():
        (plugins / ".arduino-mcp-redeploy").write_text("drop the old unpacked add-on when the IDE closes")
    dst = plugins / "arduino-mcp-dashboard.vsix"
    manifest = (f'<?xml version="1.0" encoding="utf-8"?><PackageManifest Version="2.0.0" '
                f'xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011"><Metadata>'
                f'<Identity Language="en-US" Id="{pkg["name"]}" Version="{pkg["version"]}" '
                f'Publisher="{pkg["publisher"]}"/><DisplayName>{pkg["displayName"]}</DisplayName>'
                f'</Metadata><Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/>'
                f'</Installation><Dependencies/><Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" '
                f'Path="extension/package.json" Addressable="true"/></Assets></PackageManifest>')
    types = ('<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/'
             'package/2006/content-types"><Default Extension=".json" ContentType="application/json"/>'
             '<Default Extension=".js" ContentType="application/javascript"/><Default Extension=".vsixmanifest" '
             'ContentType="text/xml"/></Types>')
    import sys as _sys
    exe = _ide_exe() if _sys.platform == "win32" else None
    front = os.path.join(os.path.dirname(exe), "resources", "app", "lib", "frontend") if exe else ""
    config = json.dumps({"python": _sys.executable, "server": str(Path(__file__).resolve()),
                         "sketches": str(SCRATCH), "ide_frontend": front})
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("extension/config.json", config)
        z.writestr("extension.vsixmanifest", manifest)
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, "extension/" + f.relative_to(src).as_posix())
    (plugins / ".arduino-mcp-fresh").write_text("first IDE start after install is slow")
    _step(f"installed the dashboard add-on as {dst}")
    running = bool(_ide_windows()) if os.name == "nt" else False
    return (f"ADDON INSTALLED: {dst}. Arduino IDE shows a 'Project dashboard' button in its bottom bar "
            f"after it restarts" + (" (it is running now: ask the user before closing it; unsaved "
            "edits would be lost)" if running else "") + ".")


@tool
def ide(action: str, code: str = "", sketch_path: str = "") -> str:
    """Arduino IDE window (Windows), for the user to watch. action: open | type (the
    code appears word by word; call it ONCE, with the finished code) | verify | upload (can't read
    result) | close (force-close a stuck Arduino IDE, only the IDE) | addon (install the "Project
    dashboard" button into Arduino IDE 2; loads after an IDE restart). Everything runs in the
    background: never the user's keyboard, mouse or window focus. upload: use test_on_board."""
    a = action.lower().strip()
    if a in ("addon", "install_addon", "dashboard_addon"):
        return _install_ide_addon()
    if a == "open":
        # open first: looking for a plugged-in board takes a few seconds and the IDE doesn't read
        # the saved board anyway, so that runs in the background afterwards
        out = open_in_ide(sketch_path=sketch_path, code=code)
        if sketch_path:
            import threading

            def attach():
                try:  # save the board that is plugged in (if exactly one kind), never a guess
                    fq = {b[1] for b in _detect_boards()}
                    if len(fq) == 1:
                        p = Path(sketch_path)
                        _attach(p.parent if p.suffix == ".ino" else p, fq.pop())
                except Exception:
                    pass
            threading.Thread(target=attach, daemon=True).start()
        return out
    if a == "type":
        return type_in_ide(code=code, sketch_path=sketch_path)
    if a in ("verify", "upload"):
        name = Path(sketch_path).stem if sketch_path else ""
        return ide_button(action=a, sketch_name=name)
    if a in ("close", "force_close", "force-close"):
        return close_ide()
    return "action must be open, type, verify, upload or close."


def close_ide() -> str:
    """Force-close every Arduino IDE window and its helper processes (only the IDE: no other app).
    For a stuck IDE, e.g. error boxes that keep coming back. Sketch files on disk are kept; edits
    the IDE hadn't saved yet are lost (Arduino IDE 2 auto-saves by default)."""
    if not sys.platform.startswith("win"):
        return "close only works on Windows for now. Quit Arduino IDE yourself."
    try:
        n = len(_ide_windows())
    except Exception:
        n = 0
    r = subprocess.run(["taskkill", "/IM", "Arduino IDE.exe", "/T", "/F"], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    _OPENED.clear()   # opening a sketch later starts a fresh window
    if (Path.home() / ".arduinoIDE" / "plugins" / ".arduino-mcp-redeploy").exists():
        time.sleep(1.5)  # let Windows release the IDE's files
        _drop_deployed_addon()
    if r.returncode == 0:
        _step(f"force-closed Arduino IDE ({n} window(s))")
        return (f"CLOSED Arduino IDE ({n} window(s)). Sketch files on disk are kept. "
                f"Nothing else was closed.")
    if "not found" in (r.stdout + r.stderr).lower():
        _step("Arduino IDE was not running")
        return "Arduino IDE was not running: nothing to close."
    _step(f"taskkill failed: {(r.stderr or r.stdout).strip()[:200]}")
    return ("Could not close Arduino IDE: " + (r.stderr or r.stdout).strip()[:300] +
            '\nClose it yourself in PowerShell: Stop-Process -Name "Arduino IDE" -Force')


# ================================================================ v0.10 tools

SNIPPETS = Path(os.environ.get("ARDUINO_SNIPPETS", str(SCRATCH / "snippets")))


@tool
def snippets(action: str = "list", name: str = "", code: str = "", tags: list[str] = [], about: str = "",
             query: str = "", sketch_path: str = "", function: str = "", where: str = "inline") -> str:
    """Saved code snippets (plain .ino files in Documents/arduino-mcp-sketches/snippets).
    action: save (name + code, or sketch_path + function to cut one out; tags, about) | list (tags
    filter) | find (query) | get (name) | insert (name into sketch_path; where=inline puts it above
    setup(), where=file makes <name>.h + #include) | delete (name)."""
    import snippets as sn
    st = sn.Store(SNIPPETS)
    a = action.lower().strip()
    if a == "save":
        if not code and sketch_path:
            src = Sketch(sketch_path).ino.read_text(encoding="utf-8", errors="replace")
            code = sn.extract_function(src, function) if function else src
            name = name or function
        out = st.save(name, code, list(tags), about)
    elif a == "list":
        out = sn.fmt_list(st.find(tags=list(tags)))
    elif a == "find":
        out = sn.fmt_list(st.find(query or name, list(tags)))
    elif a == "get":
        s = st.get(name)
        out = sn.fmt_list([s]) + "\n" + s["code"]
    elif a == "insert":
        if not sketch_path:
            return "Give sketch_path (the sketch to put the snippet in)."
        out = st.insert(name, Sketch(sketch_path).ino, where)
    elif a == "delete":
        out = st.delete(name)
    else:
        return "action must be save, list, find, get, insert or delete."
    _step(f"snippets {a} in {SNIPPETS}")
    return out


def _spec_for(wiring: str, sketch_path: str) -> tuple[dict, Path | None]:
    import ros2_tools as rt
    folder = None
    if sketch_path:
        p = Path(sketch_path).expanduser()
        folder = p if p.is_dir() else p.parent
    if wiring:
        return rt.load_spec(wiring), folder
    if folder and (folder / "wiring.json").exists():
        return rt.load_spec(folder / "wiring.json"), folder
    raise ValueError("Give wiring (a wiring.json path, or the parts list) or a sketch_path whose folder has wiring.json.")


@tool
def ros2(action: str = "check", wiring: str = "", sketch_path: str = "", port: str = "",
         seconds: float = 5, board_lines: list[str] = [], sim: bool = False, camera: int = -1,
         gazebo: bool = False, gazebo_gui: bool = False) -> str:
    """ROS 2 serial bridge (any board, no micro-ROS). setup: copy RosBridge.h + bridge node +
    parts.json into the sketch folder. start: run the bridge node in the background (in WSL if ROS 2
    is there; a Windows COM port works without usbipd), port=COM5 or sim=True for a pretend board.
    topics: list the /arduino topics with one value each. stop: stop the bridge (and the live view).
    view: live 3D view in RViz2 (board + parts coloured by health, live value bars, LED glow); camera=0 adds
    the laptop webcam; gazebo=True adds a Gazebo world of the build with a camera (gazebo_gui=True also opens
    the Gazebo window). view_stop: close it. Opens windows: only when the user asked for the view.
    check: every part the wiring spec needs vs what answers (ROS 2 /arduino/health if the node
    runs, else reads Serial): MISSING / SILENT / ERROR / BY_EYE.
    wiring: wiring.json path (default: sketch folder). board_lines: test with given board output."""
    import ros2_tools as rt
    a = action.lower().strip()
    if a == "stop":
        return rt.stop_bridge() + ("\n" + rt.stop_view() if rt._view_pidfile().exists() else "")
    if a == "view_stop":
        return rt.stop_view()
    if a == "topics":
        return rt.topics(seconds)
    spec, folder = _spec_for(wiring, sketch_path)
    parts = rt.expected_parts(spec)
    if a == "start":
        if not folder:
            return "Which project? Give sketch_path (the project name works)."
        _step("starting the ROS 2 bridge")
        return rt.start_bridge(folder, port, sim)
    if a == "view":
        if not folder:
            return "Which project? Give sketch_path (the project name works)."
        pre = ""
        if not (Path(folder) / "ros2" / "parts.json").exists():
            pre += rt.setup(Path(folder), spec, port).split("\n", 1)[0] + "\n"
        if not rt._pidfile().exists():     # nothing feeds the view yet: start the bridge (pretend board without a port)
            _step("starting the ROS 2 bridge" + ("" if port else " with a pretend board"))
            pre += rt.start_bridge(Path(folder), port, not port).split("\n", 1)[0] + \
                ("" if port else " (PRETEND BOARD: no port given; ros2 start port=COMx for the real one)") + "\n"
        _step("opening the live ROS 2 view (RViz2)")
        return pre + rt.start_view(folder, None if camera < 0 else camera, gazebo, gazebo_gui)
    if a == "setup":
        target = folder or (Path(wiring).expanduser().parent if wiring else SCRATCH / "ros2_project")
        out = rt.setup(target, spec, port)
        _step(f"ros2 setup in {target}")
        return out
    if a != "check":
        return "action must be setup, start, topics, view, view_stop, stop or check."
    title = f"'{spec.get('title', '')}'" if spec.get("title") else ""
    if board_lines:
        return rt.report(title, parts, rt.health_from_lines(parts, list(board_lines)), "from the given board lines")
    note = ""
    if rt.find_ros2():
        h, note = rt.health_from_ros(parts)
        _step("asked ROS 2 for /arduino/health")
        if h is not None:
            return rt.report(title, parts, h, note)
    else:
        note = "ROS 2 not installed here"
    try:
        port, _ = _resolve(port, "x", None, need_port=True)
    except NeedInput as e:
        return f"{note}. {e}"
    try:
        with _open_serial(port, 115200, retries=2) as s:
            text = _read_until(s, min(max(seconds, 2.5), 30), [], [], max_chars=40000)
        _step(f"read {len(text)} chars from {port}")
    except Exception as e:
        return f"{note}. " + _port_hint(str(e), port)
    rep = rt.report(title, parts, rt.health_from_lines(parts, text.splitlines(), timeout=seconds + 1),
                    f"{note}; read Serial on {port} for {seconds:g} s")
    return rep + ("\n" + rt.install_hint() if not rt.find_ros2() else "")


@tool
def log(seconds: float = 10, port: str = "", baud: int = 115200, send: str = "", name: str = "",
        plot: bool = True) -> str:
    """Record Serial to a CSV file (+ a plot page in the browser). Reads lines like '23,512' or
    'dist:23 pot:512' (Serial Plotter style). Returns min/max/mean per column."""
    import serial_log as sl
    try:
        port, _ = _resolve(port, "x", None, need_port=True)
    except NeedInput as e:
        return str(e)
    timed, buf = [], b""
    _release_port(port)
    try:
        with _open_serial(port, baud, retries=2) as s:
            if send:
                s.write((send + "\n").encode())
            t0 = time.time()
            end = t0 + min(max(seconds, 1), 600)
            while time.time() < end and len(timed) < 200000:
                buf += s.read(1024)
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    timed.append((time.time() - t0, raw.decode("utf-8", errors="replace")))
    except Exception as e:
        return _port_hint(str(e), port)
    cols, rows, skipped = sl.to_rows(timed)
    stem = re.sub(r"\W+", "_", name).strip("_") or time.strftime("log_%Y%m%d_%H%M%S")
    csv_path = SCRATCH / "logs" / f"{stem}.csv"
    sl.write_csv(csv_path, cols, rows)
    _step(f"logged {len(rows)} rows from {port} to {csv_path}")
    out = [f"LOG: {len(rows)} rows, columns {', '.join(cols) or 'none'} -> {csv_path}"
           + (f" ({skipped} text lines skipped)" if skipped else "")] + sl.stats(cols, rows)
    if plot and rows:
        page = csv_path.with_suffix(".html")
        page.write_text(sl.plot_html(stem, cols, rows), encoding="utf-8")
        out.append(f"PLOT: {page}")
        _open_page(page)
    return "\n".join(out)


@tool
def project(action: str = "new", name: str = "", board: str = "mega", parts: list = [], about: str = "",
            ros2: bool = False, sketch_path: str = "", folder: str = "") -> str:
    """new: make a project folder (name.ino, sketch.yaml, wiring.json, libraries.lock, README).
    parts: [{id,type,label,pin}] (types as in wiring_steps) or plain names; ros2=True adds the bridge.
    check (sketch_path): pin conflicts, PWM/interrupt pins, power + shared GND, sketch vs wiring.json.
    list: the user's projects (name, board, folder). Any sketch_path can be just the project's name."""
    import scaffold
    a = action.lower().strip()
    if a == "list":
        rows = []
        for root in (SCRATCH, Path.home() / "Documents" / "Arduino"):
            for d in sorted(root.iterdir()) if root.is_dir() else []:
                if d.is_dir() and any(d.glob("*.ino")):
                    fq = _sketch_yaml(d).get("default_fqbn", "") or "board not set"
                    extra = " +wiring" if (d / "wiring.json").exists() else ""
                    rows.append(f"  {d.name}  ({fq}{extra})  {d}")
        return "PROJECTS:\n" + ("\n".join(rows) or "  none yet")
    if a == "new":
        root = Path(folder).expanduser() if folder else SCRATCH
        path, made = scaffold.new_project(root, name, board, list(parts), about, ros2)
        if ros2:
            import ros2_tools as rt
            rt.setup(path, json.loads((path / "wiring.json").read_text(encoding="utf-8")))
            made += ["RosBridge.h", "ros2/"]
        _step(f"made project {path}")
        return (f"PROJECT {path}: " + ", ".join(made)
                + "\nNEXT: write the sketch, fill wiring.json steps, then check_sketch and wiring_steps.")
    if a == "check":
        sk = Sketch(sketch_path)
        try:
            src = sk.ino.read_text(encoding="utf-8", errors="replace")
            fqbn = _sketch_yaml(sk.src_dir).get("default_fqbn", "")
            spec = sk.src_dir / "wiring.json"
            if not fqbn and spec.exists():  # no sketch.yaml: trust the board named in the wiring
                fqbn = pins.board_fqbn(json.loads(spec.read_text(encoding="utf-8")).get("board", ""))
            if not fqbn:
                try:
                    _, fqbn = _resolve("", "", None, need_port=False)
                except Exception:
                    fqbn = DEFAULT_FQBN
        finally:
            sk.cleanup()
        notes = pins.check_pins(src, fqbn)
        if spec.exists():
            notes += pins.check_wiring(src, fqbn, json.loads(spec.read_text(encoding="utf-8")))
        else:
            notes.append("No wiring.json next to the sketch, so wiring and power were not checked.")
        return f"PROJECT CHECK {sk.ino.name} ({fqbn}): " + ("no problems found." if not notes else
                                                         f"{len(notes)} thing{'s' if len(notes) > 1 else ''} to look at\n" + "\n".join(f"- {n}" for n in notes))
    return "action must be new or check."


@tool
def explain(action: str = "index", name: str = "", sketch_path: str = "", header: bool = True) -> str:
    """Code index + explainer for a sketch folder (or a library folder). action: index = list every
    function, class, pin setup and global with file:line, write CODE_INDEX.md, and (header=True) a
    comment index at the top of the main .ino | function = facts about `name`: where, code, what it
    calls, who calls it, pins + globals it uses. Explain it to the user in plain words from these facts."""
    import codeindex as ci
    p = Path(sketch_path).expanduser()
    if not sketch_path or not p.exists():
        return "Give sketch_path (a .ino file or a sketch/library folder)."
    folder = p if p.is_dir() else p.parent
    a = action.lower().strip()
    if a == "index":
        ino = None
        if header:
            try:
                ino = Sketch(str(p)).ino
            except Exception:
                ino = None  # a library folder: no main .ino, no header
        if ino:
            ci.write_header(ino, folder)
            _step(f"wrote the code index at the top of {ino.name}")
        idx = ci.build_index(folder)
        (folder / "CODE_INDEX.md").write_text(ci.index_text(idx, markdown=True) + "\n", encoding="utf-8")
        _step(f"wrote {folder / 'CODE_INDEX.md'}")
        text = ci.index_text(idx)
        return text[:6000] + ("\n...(cut; full list in CODE_INDEX.md)" if len(text) > 6000 else "")
    if a in ("function", "explain"):
        if not name:
            return "Give name (the function, class or variable to explain)."
        return ci.explain(ci.build_index(folder), name)
    return "action must be index or function."


# ================================================================ v0.11 tools

_PLOTTERS: dict = {}


def _release_port(port: str) -> str:
    """Stop a live plotter that holds `port`, so upload/serial can use it."""
    p = _PLOTTERS.pop(port, None)
    if not p:
        return ""
    res = p.stop()
    _step(f"stopped the live plot on {port} (saved {res['csv']})")
    return f"(Stopped the live plot on {port} first; saved {res['csv'].name}.)"


def _plot_summary(res: dict, title: str) -> str:
    out = [f"{title}: {res['rows']} samples over {res['seconds']:.1f} s, columns {', '.join(res['cols']) or 'none'}"
           + (f" ({res['skipped']} text lines skipped)" if res["skipped"] else ""),
           f"SAVED: {res['csv']} and {res['page']}"] + res["stats"]
    if res.get("error"):
        out.append(f"Stopped early: {res['error']}")
    if not res["rows"]:
        out.append("No numbers seen. Print lines like `23,512` or `dist:23 pot:512` with Serial.println.")
    return "\n".join(out)


@tool
def plot(action: str = "start", port: str = "", baud: int = 115200, seconds: float = 0, name: str = "",
         lines: list[str] = []) -> str:
    """Live Serial plotter in the browser (numbers like '23,512' or 'dist:23 pot:512').
    start: chart updates live until stop (seconds>0: record that long, then save). stop: save CSV
    + plot page, give min/max/mean. status. lines: plot given text instead of a board."""
    import plotter
    a = action.lower().strip()
    stem = re.sub(r"\W+", "_", name).strip("_") or time.strftime("plot_%Y%m%d_%H%M%S")
    out_dir = SCRATCH / "logs"
    if lines:
        p = plotter.Plotter(lambda: b"", stem, out_dir)
        for i, ln in enumerate(lines):
            p.feed(ln, t=i * 0.1)
        res = p.save()
        _step(f"plotted {len(lines)} given lines")
        return _plot_summary(res, "PLOT")
    if a == "status":
        if not _PLOTTERS:
            return "No live plot running."
        return "\n".join(f"LIVE on {pt}: {p.url} ({len(p.rows)} samples)" for pt, p in _PLOTTERS.items())
    if a == "stop":
        if not _PLOTTERS:
            return "No live plot running."
        keys = [port] if port in _PLOTTERS else list(_PLOTTERS)
        return "\n".join(_plot_summary(_PLOTTERS.pop(k).stop(), f"PLOT {k}") for k in keys)
    if a != "start":
        return "action must be start, stop or status."
    try:
        port, _ = _resolve(port, "x", None, need_port=True)
    except NeedInput as e:
        return str(e)
    _release_port(port)
    try:
        s = _open_serial(port, baud, retries=2)
    except Exception as e:
        return _port_hint(str(e), port)
    p = plotter.Plotter(lambda: s.read(1024), stem, out_dir, close=s.close, port=port).start(serve=seconds <= 0)
    _step(f"serial {port} @ {baud} opened for plotting")
    if seconds > 0:
        time.sleep(min(seconds, 600))
        return _plot_summary(p.stop(), f"PLOT {port}")
    _PLOTTERS[port] = p
    _open_page(p.url)
    return (f"LIVE PLOT: {p.url} (reading {port} @ {baud}). It holds the port: call plot action=stop to "
            f"save it (upload/test_on_board stop it for you).")


def _wiring_for(sk: "Sketch", wiring: str) -> tuple[dict | None, str]:
    """Wiring spec from a path (wiring.json or Wokwi diagram.json) or the sketch folder."""
    import wokwi
    cands = [Path(wiring).expanduser()] if wiring else [sk.src_dir / "wiring.json", sk.src_dir / "diagram.json"]
    for c in cands:
        if c.is_dir():
            c = next((c / f for f in ("wiring.json", "diagram.json") if (c / f).exists()), c / "wiring.json")
        if c.exists():
            data = json.loads(c.read_text(encoding="utf-8"))
            return (wokwi.to_spec(data) if "connections" in data else data), c.name
    if wiring:
        raise FileNotFoundError(f"Wiring file not found: {wiring}")
    return None, ""


@tool
def pin_check(sketch_path: str = "", code: str = "", wiring: str = "", fqbn: str = "") -> str:
    """Pin conflict check (no board): pins used twice in the sketch or wired to two parts, PWM on
    non-PWM pins, interrupt/Serial/I2C pin clashes, sketch vs wiring. wiring: wiring.json or Wokwi
    diagram.json (default: the sketch folder's). Gives a pin table."""
    sk = Sketch(sketch_path, code)
    try:
        src = sk.ino.read_text(encoding="utf-8", errors="replace")
        spec, spec_name = _wiring_for(sk, wiring)
        if not fqbn:
            fqbn = _sketch_yaml(sk.src_dir).get("default_fqbn", "") or (
                pins.board_fqbn(spec.get("board", "")) if spec else "") or DEFAULT_FQBN
    finally:
        sk.cleanup()
    notes = pins.check_pins(src, fqbn)
    if spec:
        notes = pins.check_wiring_conflicts(spec, fqbn) + notes + pins.check_wiring(src, fqbn, spec)
    table = pins.pin_table(src, fqbn, spec)
    head = (f"PIN CHECK {sk.ino.name} ({pins.board_info(fqbn)['name']}"
            + (f", wiring from {spec_name}" if spec else ", no wiring file") + "): "
            + ("no problems found." if not notes else f"{len(notes)} problem{'s' if len(notes) > 1 else ''}"))
    return "\n".join([head, *[f"- {n}" for n in notes], "PINS:", *(table or ["(no pins used)"])])


@tool
def ltspice(sketch_path: str) -> str:
    """Professional schematic + circuit simulation files from the project's wiring.json: NAME.asc
    (LTspice schematic, press Run), NAME.cir (SPICE netlist: LTspice, ngspice, KiCad, Qucs-S) and
    NAME_schematic.svg (the .asc drawn the way LTspice shows it). Arduino OUTPUT pins = sources, INPUT pins = 100M loads;
    soil probes are stepped wet..dry. Then simulates it in LTspice/ngspice in the background (no
    window): volts, analogRead value and the sketch's map() result per step, pin currents.
    Also shown in the dashboard's Pro schematic tab."""
    sk = Sketch(sketch_path)
    try:
        src = sk.ino.read_text(encoding="utf-8", errors="replace")
        pro = _spice_files(sk, src)
    finally:
        sk.cleanup()
    if not pro:
        return f"NO WIRING: {sk.src_dir} has no wiring.json (make one with wiring_steps first)."
    f, res = pro["files"], pro["res"]
    notes = "".join(f"\n- {n}" for n in res.notes)
    if (sk.src_dir / f"{sk.ino.stem}_dashboard.html").exists():
        _dashboard(sk.src_dir)   # refresh its Pro schematic tab
    return (f"LTSPICE: {res.parts} parts\nLTspice schematic: {f['asc']}\nSPICE netlist: {f['cir']}\n"
            f"Drawing: {f['svg']}\n{_sim_text(pro.get('sim'))}\nNETLIST:\n{res.cir}"
            + (f"NOTES:{notes}" if notes else ""))


@tool
def falstad(sketch_path: str = "", wiring: str = "", circuit: list[dict] = [], pins: dict = {},
            title: str = "", open_page: bool = True) -> str:
    """Electronics view: build the circuit for the Falstad simulator (falstad.com/circuit) and open
    it, so you watch current flow as moving dots. From the project's wiring.json / Wokwi diagram.json
    (sketch_path or wiring; pin states read from the sketch, pins={'10':'pwm:180','8':'low'} overrides),
    or a parts list circuit=[{type,a,b,value}] where a/b are net names ('GND' = ground), types
    resistor capacitor inductor led diode switch button lamp motor battery ac square pin wire.
    Writes NAME_falstad.txt (File > Import From Text) and NAME_falstad.html with the link."""
    import falstad as fz
    if circuit:
        res = fz.from_list(list(circuit), title or "Circuit")
        folder, stem = (Path(sketch_path).expanduser() if sketch_path else SCRATCH), (title or "circuit")
        if folder.suffix == ".ino":
            folder = folder.parent
    else:
        if not sketch_path and not wiring:
            raise ValueError("Give sketch_path (project folder with wiring.json) or wiring, or a circuit list.")
        src, folder = "", None
        if sketch_path:
            sk = Sketch(sketch_path)
            try:
                src = sk.ino.read_text(encoding="utf-8", errors="replace")
                spec, spec_name = _wiring_for(sk, wiring)
                folder = sk.src_dir
            finally:
                sk.cleanup()
        else:
            wp = Path(wiring).expanduser()
            wp = wp / "wiring.json" if wp.is_dir() else wp
            data = json.loads(wp.read_text(encoding="utf-8"))
            import wokwi
            spec, spec_name, folder = (wokwi.to_spec(data) if "connections" in data else data), wp.name, wp.parent
        if not spec:
            raise FileNotFoundError("No wiring.json or diagram.json found. Make one with `project` new, "
                                    "or pass circuit=[...] instead.")
        res = fz.from_wiring(spec, src, dict(pins), title)
        stem = title or spec.get("title") or folder.name
        _step(f"read {spec_name}")
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"\W+", "_", stem).strip("_").lower() or "circuit"
    txt = folder / f"{stem}_falstad.txt"
    txt.write_text(res.text, encoding="utf-8")
    page = folder / f"{stem}_falstad.html"
    page.write_text(_falstad_page(stem, res), encoding="utf-8")
    _step(f"wrote {txt.name} + {page.name}")
    if open_page:
        _open_page(page, "#open")   # page jumps to falstad.com (long links break on Windows)
    notes = "".join(f"\n- {n}" for n in res.notes)
    return (f"FALSTAD: {res.parts} parts -> {txt}\nPage with the link: {page}\n"
            f"Link ({len(res.url)} chars): {res.url if len(res.url) < 600 else 'in the page above'}"
            + (f"\nSimplified:{notes}" if notes else ""))


def _falstad_page(stem: str, res) -> str:
    import html as h
    notes = "".join(f"<li>{h.escape(n)}</li>" for n in res.notes)
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{h.escape(stem)} in Falstad</title>
<style>body{{font:16px system-ui,sans-serif;max-width:860px;margin:30px auto;padding:0 16px;background:#10161d;color:#e8eef3}}
a.b{{display:inline-block;background:#00acc1;color:#fff;padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:700}}
pre{{background:#0b0f14;padding:12px;border-radius:8px;overflow:auto;font-size:13px}}li{{margin:4px 0}}</style></head><body>
<h1>{h.escape(stem)}: current flow</h1>
<p><a class="b" href="{h.escape(res.url)}" target="_blank">Open in the Falstad simulator</a></p>
<p>The yellow dots are the current. Green = higher voltage, grey = 0 V. Click a part to change its value;
drag the <b>Current Speed</b> slider if the dots are too slow.</p>
{f"<h3>What was simplified</h3><ul>{notes}</ul>" if notes else ""}
<h3>Circuit text</h3><p>Or in Falstad: File &gt; Import From Text, then paste this.</p>
<pre>{h.escape(res.text)}</pre>
<script>if (location.hash === "#open") {{ history.replaceState(null, "", location.pathname); location.href = {json.dumps(res.url)}; }}</script>
</body></html>"""


@tool
def simulate(sketch_path: str = "", code: str = "", diagram: str = "", expect: list[str] = [],
             fail_on: list[str] = [], seconds: float = 10, fqbn: str = "") -> str:
    """Run the sketch in a Wokwi simulation before uploading (needs wokwi-cli + WOKWI_CLI_TOKEN;
    without them only the offline diagram check runs). diagram: diagram.json (default: sketch
    folder). expect/fail_on: Serial text -> PASS/FAIL, like test_on_board."""
    import wokwi
    sk = Sketch(sketch_path, code)
    try:
        dpath = Path(diagram).expanduser() if diagram else sk.src_dir / "diagram.json"
        if dpath.is_dir():
            dpath = dpath / "diagram.json"
        if not dpath.exists():
            return (f"NO DIAGRAM: {dpath} not found. Make one at https://wokwi.com (or ask me to write "
                    f"diagram.json), then run simulate again.")
        dia = wokwi.load(dpath)
        sim_fqbn = fqbn or wokwi.fqbn_for(dia)
        src = sk.ino.read_text(encoding="utf-8", errors="replace")
        out = []
        real = _sketch_yaml(sk.src_dir).get("default_fqbn", "")
        if real and real != sim_fqbn and not wokwi.can_simulate(real):
            out.append(f"Your board ({real}) has no Wokwi model; simulating on the diagram's "
                       f"{wokwi.board_part(dia)[1] or 'board'} ({sim_fqbn}) as a stand-in.")
        if not sim_fqbn:
            return f"NO BOARD in {dpath.name}: add a wokwi-arduino-uno, -mega or -nano part."
        spec = wokwi.to_spec(dia)
        notes = pins.check_wiring_conflicts(spec, sim_fqbn) + pins.check_wiring(src, sim_fqbn, spec)
        out.append(f"DIAGRAM CHECK ({dpath.name}, {len(spec['parts'])} parts): "
                   + ("matches the sketch." if not notes else "\n" + "\n".join(f"- {n}" for n in notes)))
        cli = wokwi.find_cli()
        if not cli or not wokwi.has_token():
            missing = "wokwi-cli is not installed" if not cli else "WOKWI_CLI_TOKEN is not set"
            return "\n".join([f"RESULT: NOT SIMULATED ({missing}). Only the offline diagram check ran.", *out,
                              wokwi.INSTALL_HINT])
        ok, rep = _compile(sk, sim_fqbn)
        if not ok:
            return "RESULT: FAIL at compile (for the simulator board)\n" + "\n".join(out) + "\n" + rep
        hexf, elf = wokwi.find_hex(sk.build)
        if not hexf:
            return "RESULT: FAIL: compiled, but no .hex/.bin firmware was found in the build folder."
        sim = wokwi.prepare(WORK / "sim" / sk.ino.stem, dpath, hexf, elf)
        cmd = wokwi.command(cli, sim, min(max(seconds, 1), 300), expect[0] if len(expect) == 1 else "",
                            fail_on[0] if len(fail_on) == 1 else "")
        t0 = time.time()
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=min(max(seconds, 1), 300) + 120, stdin=subprocess.DEVNULL,
                               encoding="utf-8", errors="replace", cwd=str(sim))
            code_, text = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            code_, text = -1, "wokwi-cli did not finish"
        _step(f"wokwi-cli -> exit {code_} {time.time() - t0:.1f}s")
        log_f = sim / "serial.log"
        serial_text = log_f.read_text(encoding="utf-8", errors="replace") if log_f.exists() else ""
        v = wokwi.verdict(code_, text, serial_text, list(expect), list(fail_on))
        return "\n".join([f"RESULT: {v} (simulated {sim_fqbn})", rep.splitlines()[0], *out, "SERIAL:",
                          _dedupe(serial_text) or "(nothing)"]
                         + ([text[-600:]] if v.startswith("FAIL") and not serial_text else []))
    finally:
        sk.cleanup()


def _lib_search(query: str) -> list[dict]:
    import libfinder as lf
    _, out = _exec(["lib", "search", query, "--format", "json"], 120)
    try:
        return lf.parse_search(out)
    except Exception:
        return []


def find_libraries(sketch_path: str, install_missing: bool = False) -> str:
    import libfinder as lf
    sk = Sketch(sketch_path)
    try:
        src = "\n".join(f.read_text(encoding="utf-8", errors="replace")
                        for f in sk.src_dir.iterdir() if f.suffix in (".ino", ".h", ".cpp"))
    finally:
        sk.cleanup()
    _, out = _exec(["lib", "list", "--format", "json"], 60)
    installed = lf.parse_installed(out)
    own = {f.stem for f in sk.src_dir.iterdir() if f.suffix in (".h", ".hpp")}
    have, missing, unsure = [], [], []
    for h in lf.headers(src):
        if h in own:
            continue
        name = lf.installed_for(h, installed)
        if name:
            have.append(f"{h}.h -> {name} {installed[name]['version']}")
            continue
        best = lf.best_match(h, _lib_search(h))
        (missing.append((h, best)) if best else unsure.append(h))
    lines = [f"LIBRARIES for {sk.ino.name}: {len(have)} installed, {len(missing)} to install"
             + (f", {len(unsure)} unknown" if unsure else "")]
    lines += [f"  ok   {x}" for x in have]
    for h, b in missing:
        if install_missing:
            lines.append(f"  NEW  {h}.h -> " + install_library(f"{b['name']}@{b['version']}"))
        else:
            lines.append(f"  MISSING {h}.h -> {b['name']} {b['version']}  (install name='{b['name']}')")
    for h in unsure:
        lines.append(f"  ??   {h}.h: not in Library Manager under that name (bundled with the board core, "
                     f"or a zip library). Ask the user where it comes from.")
    if have or (install_missing and missing):
        lines.append("Pin these versions with library lock=<sketch>.")
    return "\n".join(lines)


@tool
def size(sketch_path: str = "", code: str = "", fqbn: str = "", warn_flash: int = 90, warn_ram: int = 75) -> str:
    """Flash + RAM report per sketch (a folder of sketches: each one), with the biggest functions and
    variables and a warning near the limit. No board needed."""
    import sizereport as sr
    targets = [None]
    if sketch_path and not code:
        p = Path(sketch_path).expanduser()
        if p.is_dir():
            targets = sr.sketches_in(p) or [p]
    _, ddir = _exec(["config", "get", "directories.data"], 30)
    dirs = sr.data_dirs(ddir if ddir and "\n" not in ddir.strip() and not ddir.lower().startswith("error") else "")
    out = []
    for t in targets:
        sk = Sketch(str(t) if t else sketch_path, code)
        try:
            _, board = _resolve("", fqbn, sk.src_dir, need_port=False)  # sketch.yaml sits next to the .ino
            label = sk.ino.name if sk.src_dir.name == sk.ino.stem else f"{sk.src_dir.name}/{sk.ino.name}"
            sk.build.mkdir(parents=True, exist_ok=True)
            c, text = _exec(["compile", "--fqbn", board, "--build-path", str(sk.build), str(sk.dir)], 900)
            if c != 0:
                errs, _, _ = _parse_compile(text, sk)
                tail = [l for l in text.splitlines() if l.strip() and not l.startswith(("Error initializing", "Downloading index"))]
                out.append(f"{label} ({board}): COMPILE FAILED, no size. "
                           + (_fmt(errs[:2], "ERROR") if errs else "\n".join(tail[-3:])))
                continue
            u = sr.parse_usage(text)
            out += sr.lines(label, board, u, warn_flash, warn_ram)
            elf = next(iter(sorted(sk.build.glob("*.elf"))), None)
            if elf:
                out += sr.top_symbols(sr.find_nm(board, dirs), elf)
        finally:
            sk.cleanup()
    return "SIZE REPORT\n" + "\n".join(out)


@tool
def selftest(port: str = "", fqbn: str = "", upload: bool = False, fix: bool = False) -> str:
    """Board self-test: arduino-cli works, board detected, its core installed, it answers over Serial.
    upload=True loads a ping sketch to prove two-way Serial (replaces the sketch on the board).
    fix=True installs a missing core."""
    rows = []

    def row(state, what, detail=""):
        rows.append(f"{state:<5} {what}" + (f": {detail}" if detail else ""))

    try:
        cli = _find_cli()
        _, ver = _exec(["version"], 30)
        row("PASS", "arduino-cli", (re.search(r"Version:\s*(\S+)", ver) or re.search(r"(\d+\.\d+\.\d+)", ver) or [None, ver[:40]])[1])
    except RuntimeError as e:
        row("FAIL", "arduino-cli", str(e))
        return "SELFTEST: FAIL\n" + "\n".join(rows)
    _DETECT["t"] = 0  # fresh look
    found = _detect_boards()
    if port:
        found = [b for b in found if b[0] == port] or ([(port, fqbn, "")] if fqbn else [])
    if not found:
        try:
            from serial.tools import list_ports
            other = [f"{p.device} ({p.description})" for p in list_ports.comports()]
        except Exception:
            other = []
        row("FAIL", "board detected", "no Arduino found"
            + (f"; unrecognised ports: {', '.join(other)} (clone board? give fqbn=)" if other else
               ". Plug it in with a data USB cable, or double-tap reset."))
        return "SELFTEST: FAIL\n" + "\n".join(rows)
    if len(found) > 1 and not port:
        row("WARN", "board detected", "several: " + "; ".join(f"{n} on {p}" for p, f, n in found) + ". Testing the first.")
    port, board, bname = found[0][0], fqbn or found[0][1], found[0][2]
    row("PASS", "board detected", f"{bname or board} on {port}")
    core = ":".join(board.split(":")[:2])
    _, cores = _exec(["core", "list"], 60)
    m = re.search(rf"^{re.escape(core)}\s+(\S+)", cores, re.M)
    if m:
        row("PASS", "core installed", f"{core} {m.group(1)}")
    elif fix:
        r = install_core(core)
        row("PASS" if "installed" in r and "FAILED" not in r else "FAIL", "core installed", r.splitlines()[0])
    else:
        row("FAIL", "core installed", f"{core} missing. Run selftest fix=True or install name='{core}'.")
    note = _release_port(port)
    if upload:
        res = _test_on_board(port=port, sketch_path=str(Path(__file__).resolve().parent / "examples" / "serial_selftest"),
                             fqbn=board, expect=["READY", "pong"], send=["ping"], seconds=8, show_in_ide=False)
        first = res.splitlines()[0]
        row("PASS" if "PASS" in first else "FAIL", "answers over Serial",
            "uploaded ping sketch, got READY + pong" if "PASS" in first else res[:400])
    else:
        try:
            with _open_serial(port, 115200, retries=2) as s:
                text = _read_until(s, 3, [], [])
            row("PASS", "serial port opens", f"{port}; board printed {len(text.strip())} chars"
                + (f", e.g. {text.strip().splitlines()[-1][:60]!r}" if text.strip() else
                   " (silent; selftest upload=True proves it answers)"))
        except Exception as e:
            row("FAIL", "serial port opens", _port_hint(str(e), port))
    verdict = "FAIL" if any(r.startswith("FAIL") for r in rows) else "PASS"
    return f"SELFTEST: {verdict}" + (f" {note}" if note else "") + "\n" + "\n".join(rows)


_CAL = {"port": "", "fqbn": ""}


def _cal_ask(s):
    def ask(cmd: str) -> str:
        s.reset_input_buffer()
        s.write((cmd + "\n").encode())
        s.flush()
        want = "R " if cmd == "R" else ("CAL READY" if cmd == "?" else "OK ")
        end, buf = time.time() + (0.6 if cmd != "R" else 0.4), ""
        while time.time() < end:
            buf += s.read(256).decode("utf-8", errors="replace")
            hit = [l for l in buf.splitlines() if l.startswith(want)]
            if hit and buf.endswith("\n"):
                return hit[-1]
        return ""
    return ask


@tool
def calibrate(action: str = "sweep", kind: str = "servo", pin: int = 9, driver: str = "pin", channel: int = 1,
              sense_pin: str = "", angle: int = -1, lo: int = 0, hi: int = 180, step: int = 5,
              min: int = -1, max: int = -1, sketch_path: str = "", name: str = "", port: str = "",
              upload: bool = True) -> str:
    """Find a servo's safe min/max angle (or a motor's start duty) and write them into the sketch.
    sweep: upload a calibrator, step lo..hi; with sense_pin (current sensor, e.g. 'A0') or a carrier
    encoder it finds the limit itself, else ask the user where it buzzed. move: go to angle.
    save: write NAME_MIN/NAME_MAX (min, max) into sketch_path. driver: pin | carrier (channel 1-4)."""
    import calibrate as cal
    a = action.lower().strip()
    if a == "save":
        if not sketch_path or min < 0 or max < 0:
            return "Give sketch_path, min and max."
        if min >= max:
            return f"min ({min}) must be below max ({max})."
        ino = Sketch(sketch_path).ino
        res = cal.write_limits(ino, name or ("SERVO" if kind == "servo" else "MOTOR"), min, max)
        _step(f"wrote {res} into {ino.name}")
        use = "constrain(angle, {0}_MIN, {0}_MAX)" if kind == "servo" else "a duty between {0}_MIN and {0}_MAX"
        return f"SAVED in {ino.name}: {res}. Use " + use.format(res.split('_MIN')[0]) + " where it moves."
    if a not in ("sweep", "move"):
        return "action must be sweep, move or save."
    try:
        port, board = _resolve(port, "", None, need_port=True)
    except NeedInput as e:
        return str(e)
    head = []
    note = _release_port(port)
    if note:
        head.append(note)
    if upload and (_CAL["port"] != port or a == "sweep"):
        src = cal.calibrator_sketch(kind, driver, pin, sense_pin, channel)
        res = _test_on_board(port=port, code=src, sketch_path=str(SCRATCH / "calibrator" / "calibrator.ino"),
                             fqbn=board, expect=["CAL READY"], send=["?"], seconds=6, show_in_ide=False)
        if "PASS" not in res.splitlines()[0]:
            return "CALIBRATOR did not start:\n" + res
        _CAL.update(port=port, fqbn=board)
        head.append("Calibrator sketch uploaded (re-upload your own sketch when done).")
    try:
        s = _open_serial(port, 115200, retries=6)
    except Exception as e:
        return _port_hint(str(e), port)
    with s:
        time.sleep(1.5)
        ask = _cal_ask(s)
        if not ask("?"):
            return "\n".join(head + ["The board did not answer CAL READY. Run calibrate with upload=True."])
        if a == "move":
            if angle < 0:
                return "Give angle (servo degrees, or motor duty)."
            r = ask(f"{'S' if kind == 'servo' else 'D'}{angle}")
            return "\n".join(head + [f"MOVED to {angle}: {r or 'no reply'}. Ask the user if it moved freely, buzzed or hit the end."])
        if kind == "servo":
            res = cal.sweep_servo(ask, lo, hi, step)
            path = " ".join(f"{x}" + (f"({v:g})" if v is not None and res["feedback"] else "") for x, v in res["log"])
            if res["feedback"]:
                return "\n".join(head + [f"FOUND servo limits: min {res['min']}, max {res['max']} (rest reading {res['base']:g}, "
                                         f"stall = +{res['rise']:g}). Swept: {path}",
                                         f"NEXT: calibrate action=save min={res['min']} max={res['max']} sketch_path=..."])
            return "\n".join(head + [f"SWEPT {lo}..{hi} in {step} deg steps (no sense_pin, so no feedback): {path}",
                                     "NEED INPUT: ask the user at which angles the servo stopped moving, buzzed or hit the end. "
                                     "Check a guess with action=move angle=..., then action=save min=.. max=.."])
        res = cal.sweep_motor(ask, top=100 if driver == "carrier" else 255, step=step)
        if res["feedback"]:
            return "\n".join(head + [f"FOUND motor start duty: {res['min']} (encoder moved). Max: {res['max']}.",
                                     f"NEXT: calibrate kind=motor action=save min={res['min']} max={res['max']} sketch_path=..."])
        return "\n".join(head + ["RAMPED duty " + " ".join(str(d) for d, _ in res["log"]) + " (no encoder feedback).",
                                 "NEED INPUT: ask the user at which duty the motor started turning; save that as min."])


def _strip_titles(o):
    if isinstance(o, dict):
        o.pop("title", None)
        for v in o.values():
            _strip_titles(v)
    elif isinstance(o, list):
        for v in o:
            _strip_titles(v)


for _t in mcp._tool_manager.list_tools():  # drop auto "title" fields: pure token waste
    _strip_titles(_t.parameters)



# ================================================================ pages inside the Claude chat (MCP Apps)

PAGE_UI = "ui://arduino/page"
_UI_PAGES: set[str] = set()   # pages this server wrote: the only files show_page will serve
_PAGE_HTML = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="color-scheme" content="light dark">
<style>html,body{margin:0;padding:0;height:100%}#bar{display:none;gap:6px;justify-content:flex-end;padding:6px 8px;
background:#07131a}#bar button{font:600 13px system-ui,sans-serif;color:#04201d;background:#34d1bf;border:0;
border-radius:8px;padding:6px 12px;cursor:pointer}#f{width:100%;height:760px;border:0;display:block}
body.full #f{height:calc(100vh - 42px)}#m{font:14px system-ui,sans-serif;padding:12px;color:#888}</style></head><body>
<div id="bar"><button id="pip" hidden>Picture in picture</button><button id="full" hidden>Pop out full screen</button></div>
<div id="m">Loading the page...</div><iframe id="f" sandbox="allow-scripts" hidden></iframe>
<script type="module">
import { App } from "https://unpkg.com/@modelcontextprotocol/ext-apps@1.7.5/dist/src/app-with-deps.js";
const app = new App({ name: "Arduino page", version: "1.0.0" });
const $ = (id) => document.getElementById(id), m = $("m"), f = $("f");
const modes = () => (app.getHostContext() || {}).availableDisplayModes || [];
const mode = () => (app.getHostContext() || {}).displayMode || "inline";
function bar() {
  const full = mode() === "fullscreen";
  document.body.classList.toggle("full", full);
  $("full").hidden = !modes().includes("fullscreen");
  $("full").textContent = full ? "Back to the chat" : "Pop out full screen";
  $("pip").hidden = !modes().includes("pip") || mode() === "pip";
  $("bar").style.display = ($("full").hidden && $("pip").hidden) ? "none" : "flex";
}
const go = async (want) => { try { await app.requestDisplayMode({ mode: want }); } catch (e) {} bar(); };
$("full").onclick = () => go(mode() === "fullscreen" ? "inline" : "fullscreen");
$("pip").onclick = () => go("pip");
app.onhostcontextchanged = bar;
app.ontoolresult = async (r) => {
  const text = (r.content || []).map(c => c.text || "").join("\n");
  const hit = text.match(/^PAGE: (.+\.html)\s*$/m);
  if (!hit) { m.textContent = "No page to show."; return; }
  try {
    const got = await app.callServerTool({ name: "page_html", arguments: { path: hit[1] } });
    const html = (got.content || []).map(c => c.text || "").join("");
    if (!html.startsWith("<")) { m.textContent = html; return; }
    f.srcdoc = html; f.hidden = false; m.remove(); bar();
  } catch (e) { m.textContent = "Couldn't load the page: " + e; }
};
await app.connect();
bar();
</script></body></html>"""


@mcp.resource(PAGE_UI, name="Arduino page", mime_type="text/html;profile=mcp-app",
              meta={"ui": {"csp": {"resourceDomains": ["https://unpkg.com"]}}})
def _page_ui() -> str:
    return _PAGE_HTML


def _page_ok(path: str) -> Path | None:
    p = Path(path).expanduser()
    try:
        p = p.resolve()
    except Exception:
        return None
    if p.suffix.lower() != ".html" or not p.is_file():
        return None
    if str(p) in _UI_PAGES or SCRATCH.resolve() in p.parents:
        return p
    return None




def _spice_files(sk: "Sketch", src: str) -> dict | None:
    """Pro schematic (SVG) + LTspice .asc + SPICE .cir from the folder's wiring, or None."""
    import spice
    spec, _ = _wiring_for(sk, "")
    if not spec:
        return None
    res = spice.from_wiring(spec, src, title=sk.ino.stem)
    stem = sk.ino.stem
    files = {"asc": sk.src_dir / f"{stem}.asc", "cir": sk.src_dir / f"{stem}.cir",
             "svg": sk.src_dir / f"{stem}_schematic.svg"}
    files["asc"].write_text(res.asc, encoding="utf-8")
    files["cir"].write_text(res.cir, encoding="utf-8")
    files["svg"].write_text(res.svg, encoding="utf-8")
    _step(f"wrote {files['asc'].name}, {files['cir'].name}, {files['svg'].name}")
    return {"res": res, "files": files, "stem": stem, "sim": _simulate(files["cir"], res, src)}


def _simulate(cir: Path, res, src: str) -> dict | None:
    """Run the circuit in LTspice (or ngspice) in the background, no window; cached per netlist.
    None if no simulator is installed or ARDUINO_MCP_SIM=0."""
    import hashlib
    import json as _json
    import spice
    if os.environ.get("ARDUINO_MCP_SIM", "1") == "0":
        return None
    cache = cir.parent / ".arduino-mcp" / (cir.stem + "_sim.json")   # hidden: the IDE opens root .json as tabs
    cache.parent.mkdir(exist_ok=True)
    old_cache = cir.with_name(cir.stem + "_sim.json")   # 0.18.0-0.18.2 kept it next to the sketch
    if old_cache.exists():
        old_cache.unlink()
    h = hashlib.sha1(res.cir.encode() + src.encode()).hexdigest()
    try:
        old = _json.loads(cache.read_text(encoding="utf-8"))
        if old.get("hash") == h:
            return old["report"]
    except Exception:
        pass
    if not (spice.find_ltspice() or shutil.which("ngspice")):
        return None
    rep = spice.report(res, spice.run(cir), src)
    cache.write_text(_json.dumps({"hash": h, "report": rep}, indent=1), encoding="utf-8")
    _step(f"simulated {cir.name} in {rep.get('simulator') or 'SPICE'}")
    return rep


def _sim_text(rep: dict | None) -> str:
    if not rep:
        return "SIMULATION: no simulator on this PC (install LTspice, free: analog.com/ltspice)."
    if rep.get("error"):
        return f"SIMULATION FAILED ({rep.get('simulator', '')}): {rep['error']}"
    rows = rep.get("rows") or []
    keys = list(rows[0]) if rows else []
    out = [f"SIMULATION ({rep['simulator']}), one row per {rep.get('param') or 'run'}:",
           " | ".join(keys)] + [" | ".join(str(r.get(k, "")) for k in keys) for r in rows]
    if rep.get("map_constants"):
        out.append(f"'sketch value' = what the sketch's map() with {', '.join(rep['map_constants'])} gives.")
    out += [f"WARNING: {w}" for w in rep.get("warnings", [])]
    return "\n".join(out)


def _pro_pane(pro: dict, e) -> str:
    import base64
    res, files, stem = pro["res"], pro["files"], pro["stem"]

    def dl(kind, label):
        b64 = base64.b64encode(files[kind].read_bytes()).decode()
        return (f'<a class="dl" download="{e(files[kind].name)}" href="data:text/plain;base64,{b64}">'
                f'{label}</a>')
    stepped = ".step param Rsoil" in res.cir
    notes = "".join(f"<li>{e(n)}</li>" for n in res.notes)
    return (f'<div class="svgbox">{res.svg}</div>' + _sim_html(pro.get("sim"), e) +
            f'<div class="dls">{dl("asc", "Download LTspice schematic (.asc)")}'
            f'{dl("cir", "Download SPICE netlist (.cir)")}{dl("svg", "Download drawing (.svg)")}</div>'
            f'<h3>Test it in LTspice</h3><pre>1. Open {e(files["asc"].name)} in LTspice (free, analog.com/ltspice).\n'
            f'2. Press Run (the running man).\n3. Click a wire (for example A0) to plot its voltage.'
            + ("\n   You get one curve per soil wetness: wet 1k ohm (low A0) .. dry 1M ohm (high A0)."
               if stepped else "")
            + f'\nThe .cir also runs in ngspice, Qucs-S, KiCad and PSpice (ngspice has no .step: '
            f'set Rsoil by hand).\nArduino pins: OUTPUT = voltage source, INPUT = 100 Mohm load.\n'
            f'Files: {e(str(files["asc"].parent))}</pre>'
            + (f"<h3>Notes</h3><ul>{notes}</ul>" if notes else "")
            + f'<h3>Netlist</h3><pre>{e(res.cir)}</pre>')


def _sim_html(rep: dict | None, e) -> str:
    import spice
    if not rep:
        return ('<h3>Simulation</h3><pre>Install LTspice (free, analog.com/ltspice) and the dashboard '
                'simulates this circuit by itself.</pre>')
    if rep.get("error"):
        return f'<h3>Simulation ({e(rep.get("simulator", ""))})</h3><pre class="badtxt">{e(rep["error"])}</pre>'
    rows = rep.get("rows") or []
    keys = list(rows[0]) if rows else []
    head = "".join(f"<th>{e('Soil ' + rep['param'] if k == 'step' and rep.get('param') else k)}</th>" for k in keys)
    body = "".join("<tr>" + "".join(f"<td>{e(str(r.get(k, '')))}</td>" for k in keys) + "</tr>" for r in rows)
    expl = (f"<p class='mut'>'sketch value' is what your code's map() with {e(', '.join(rep['map_constants']))} "
            f"turns the reading into.</p>" if rep.get("map_constants") else "")
    warn = "".join(f"<li class='badtxt'>{e(w)}</li>" for w in rep.get("warnings", []))
    return (f'<h3>Simulation ({e(rep["simulator"])}, run in the background)</h3>'
            f'<div class="svgbox">{spice.chart(rep)}</div><table class="sim"><tr>{head}</tr>{body}</table>{expl}'
            + (f"<ul>{warn}</ul>" if warn else ""))


def _dashboard(folder: Path) -> Path:
    """One page for a whole project, with tabs: Overview (what it does, board, libraries, pin table,
    checks), Wiring (3D steps), Simple schematic & parts, Pro schematic + LTspice, Code. Written
    next to the sketch."""
    import html as _h
    e = _h.escape
    sk = Sketch(str(folder))
    try:
        src = sk.ino.read_text(encoding="utf-8", errors="replace")
        fqbn = _sketch_yaml(sk.src_dir).get("default_fqbn", "") or DEFAULT_FQBN
        board = BOARD_NAMES.get(fqbn, fqbn)
        name = sk.ino.stem
        about = re.search(r"/\*(.*?)\*/", src, re.S)
        about = about.group(1).strip("\n") if about else "\n".join(
            l.lstrip("/ ") for l in src.splitlines()[:6] if l.strip().startswith("//"))
        checks = pin_check.__wrapped__(sketch_path=str(sk.ino))
        tabs = [("Overview", None)]
        frames = {}
        if (sk.src_dir / "wiring.json").exists():
            try:
                wiring_steps.__wrapped__(sketch_path=str(sk.ino))
            except Exception as ex:
                _step(f"wiring steps skipped: {ex}")
        for label, pat in (("Wiring", "*_wiring_steps.html"), ("Simple schematic & parts", "*_parts.html")):
            if label == "Simple schematic & parts":
                _write_guide(sk, fqbn)
            pages = sorted(sk.src_dir.glob(pat))
            if pages:
                tabs.append((label, pages[0]))
                frames[label] = pages[0].read_text(encoding="utf-8", errors="replace")
        try:
            pro = _spice_files(sk, src)
        except Exception as ex:
            pro = None
            _step(f"pro schematic skipped: {ex}")
        if pro:
            tabs.append(("Pro schematic + LTspice", None))
        tabs.append(("Code", None))
        ok = "no problems" in checks.splitlines()[0]
        head_line, rest = checks.splitlines()[0], checks.splitlines()[1:]
        code_rows = "".join(f"<tr><td>{i}</td><td>{e(l) or '&nbsp;'}</td></tr>"
                            for i, l in enumerate(src.splitlines(), 1))
        first = next((k for k, (t, _) in enumerate(tabs) if t == "Wiring"), 0)  # the 3D steps open first
        btns = "".join(f'<button data-t="{k}"{" class=on" if k == first else ""}>{e(t)}</button>'
                       for k, (t, _) in enumerate(tabs))
        panes = []
        for k, (t, _) in enumerate(tabs):
            if t == "Overview":
                body = (f'<div class="cards"><div class="card"><b>Board</b><span>{e(board)}</span></div>'
                        f'<div class="card {"good" if ok else "bad"}"><b>Pin + wiring check</b>'
                        f'<span>{"No problems" if ok else e(head_line.split(": ", 1)[-1])}</span></div>'
                        f'<div class="card"><b>Folder</b><span class="sm">{e(str(sk.src_dir))}</span></div></div>'
                        f'<h3>What it does</h3><pre>{e(about)}</pre><h3>Pins and checks</h3><pre>{e(chr(10).join(rest))}</pre>')
            elif t == "Code":
                body = f'<table class="code">{code_rows}</table>'
            elif t.startswith("Pro schematic"):
                body = _pro_pane(pro, e)
            else:
                body = f'<iframe sandbox="allow-scripts" srcdoc="{e(frames[t], quote=True)}"></iframe>'
            panes.append(f'<section data-p="{k}"{"" if k == first else " hidden"}>{body}</section>')
        page = f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(name)} dashboard</title><style>
:root{{--bg:#0a1820;--card:rgba(18,44,54,.78);--fg:#e6f4f1;--mut:#8fbcb8;--acc:#34d1bf;--line:rgba(110,210,195,.22)}}
*{{box-sizing:border-box}}html{{background:#07131a;min-height:100%}}body{{margin:0;font:14px system-ui,Segoe UI,sans-serif;background:radial-gradient(circle at 1px 1px,rgba(120,220,205,.13) 1.2px,transparent 1.6px) 0 0/22px 22px,radial-gradient(900px 520px at 88% -8%,rgba(28,120,128,.45),transparent 62%),radial-gradient(700px 480px at -10% 110%,rgba(90,60,180,.28),transparent 60%),linear-gradient(160deg,#07131a,#0c1d27 55%,#09151e);background-attachment:fixed;color:var(--fg);min-height:100vh}}
header{{padding:16px 18px 2px}}h1{{margin:0;font-size:22px;letter-spacing:.3px;background:linear-gradient(90deg,#e6f4f1,#7ee8da);-webkit-background-clip:text;background-clip:text;color:transparent}}.sub{{color:var(--mut);margin:2px 0 10px}}
nav{{display:flex;gap:6px;padding:0 18px;border-bottom:1px solid var(--line)}}
nav button{{background:none;border:0;color:var(--mut);font:inherit;font-weight:600;padding:9px 12px;cursor:pointer;border-bottom:3px solid transparent}}
nav button.on{{color:var(--fg);border-color:var(--acc);text-shadow:0 0 12px rgba(52,209,191,.55)}}section{{padding:14px 18px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}}
.card{{background:var(--card);border:1px solid var(--line);backdrop-filter:blur(6px);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:4px}}
.card b{{color:var(--mut);font-size:12px;text-transform:uppercase}}.card span{{font-size:16px;font-weight:600}}
.card .sm{{font-size:12px;word-break:break-all}}.good{{border-left:4px solid #3ecf8e}}.bad{{border-left:4px solid #ff6b6b}}
h3{{margin:16px 0 6px;font-size:14px;color:var(--mut)}}pre{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px;white-space:pre-wrap;margin:0}}
iframe{{width:100%;height:max(640px,calc(100vh - 130px));border:0;border-radius:10px;background:#fff}}
.svgbox{{background:#fff;border-radius:10px;padding:8px;overflow:auto}}.svgbox svg{{max-width:100%;height:auto}}
.dls{{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}}.dl{{background:var(--card);color:var(--fg);padding:7px 12px;border-radius:8px;text-decoration:none;border:1px solid var(--line)}}
.dl:hover{{background:rgba(52,209,191,.18)}}.sim{{border-collapse:collapse;margin-top:10px;background:rgba(5,14,19,.92);border-radius:8px;overflow:hidden}}.sim td,.sim th{{border:1px solid rgba(110,210,195,.45);padding:6px 12px;text-align:right;color:#f2fbf9;font-weight:500}}
.sim th{{color:#7ee8da;font-weight:700;background:rgba(52,209,191,.14)}}.mut{{color:var(--mut)}}.badtxt{{color:#ff8a8a}}ul{{margin:0;padding-left:20px;color:var(--mut)}}
.code{{border-collapse:collapse;font:12px ui-monospace,Consolas,monospace;width:100%}}
.code td{{padding:0 8px;white-space:pre;vertical-align:top}}.code td:first-child{{color:var(--mut);text-align:right;user-select:none;width:1%}}
</style></head><body><header><h1>{e(name)}</h1><div class="sub">{e(board)} · project dashboard</div></header>
<nav>{btns}</nav>{"".join(panes)}
<script>document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>{{
document.querySelectorAll("nav button").forEach(x=>x.classList.toggle("on",x===b));
document.querySelectorAll("section").forEach(s=>s.hidden=s.dataset.p!==b.dataset.t);}});</script></body></html>"""
        out = sk.src_dir / f"{name}_dashboard.html"
        out.write_text(page, encoding="utf-8")
        _UI_PAGES.add(str(out.resolve()))
        _step(f"wrote {out}")
        return out
    finally:
        sk.cleanup()


@mcp.tool(meta={"ui": {"resourceUri": PAGE_UI}})
def show_page(path: str) -> str:
    """Show a page inside the chat. path: a project name or folder -> its dashboard (tabs:
    overview, 3D wiring steps, schematic & parts, code), made fresh; or an .html path this plugin
    wrote (a plot, one page)."""
    if not path.lower().endswith(".html"):
        d = Path(_find_sketch(path)).expanduser()
        if d.suffix == ".ino":
            d = d.parent
        if not d.is_dir():
            return f"No project called '{path}'. Projects: {_sketch_list()}. Pass one of these names."
        try:
            path = str(_dashboard(d))
        except Exception as ex:
            return f"Couldn't build the dashboard for {d.name}: {ex}"
    p = _page_ok(path)
    if not p:
        return f"Can't show {path}: only .html pages this plugin made can be shown."
    return f"Showing {p.name} in the chat (if this app can't show it, open the file).\nPAGE: {p}"


@mcp.tool(meta={"ui": {"visibility": ["app"]}})
def page_html(path: str) -> str:
    """For the in-chat page view only: the page's HTML."""
    p = _page_ok(path)
    return p.read_text(encoding="utf-8", errors="replace") if p else "Not a page this plugin made."


def _ide_check(folder: str) -> dict:
    """For the Arduino IDE add-on: re-check pins and wiring and rebuild the project dashboard
    (run on every save). Returns {ok, problems, dashboard}."""
    sk = Sketch(folder)
    ino = str(sk.ino)
    sk.cleanup()
    lines = pin_check.__wrapped__(sketch_path=ino).splitlines()
    problems = [l[2:] for l in lines[1:] if l.startswith("- ")]
    page = _dashboard(Path(folder))
    return {"ok": not problems, "problems": problems, "dashboard": str(page)}


_IDE_RUN = {"check_sketch": "check_sketch", "test_on_board": "test_on_board", "plot": "plot", "ltspice": "ltspice",
            "ros2": "ros2"}


def _ide_run(name: str, args: dict) -> dict:
    """For the add-on's dashboard buttons: run one tool in the background and return its text."""
    fn = globals()[_IDE_RUN[name]]
    text = getattr(fn, "__wrapped__", fn)(**args)
    head = text.lstrip().split("\n", 1)[0].upper()
    ok = any(w in head for w in ("OK", "PASS", "PLOT ", "LIVE", "LTSPICE", "ROS 2", "BRIDGE")) or "LIVE VIEW RUNNING" in text and "SIMULATION FAILED" not in text and "NO LIVE" not in head and not any(w in head for w in ("FAIL", "ERROR", "NEED"))
    return {"ok": ok, "text": text}


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] in ("--ide-check", "--ide-run"):
    import json as _json
    try:
        out = (_ide_check(sys.argv[2]) if sys.argv[1] == "--ide-check"
               else _ide_run(sys.argv[2], _json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}))
    except Exception as ex:
        out = {"ok": False, "problems": [f"check failed: {ex}"], "text": f"Could not run it: {ex}", "error": True}
    print("ARDUINO_MCP_RESULT " + _json.dumps(out))
    sys.exit(0)

if __name__ == "__main__":
    print("Arduino MCP server running (stdio). Claude starts this for you; "
          "you don't need to keep this window open.", file=sys.stderr)
    mcp.run()
