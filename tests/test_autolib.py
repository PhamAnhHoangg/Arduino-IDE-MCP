"""check_sketch installs the libraries a pasted sketch needs, then compiles again."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fakes import fake_cli  # noqa: E402
from test_v011 import _call  # noqa: E402

CODE = ("#include <DHT.h>\n#include <NewPing.h>\n#include \"mine.h\"\n"
        "void setup(){} void loop(){}\n")


def test_missing_libraries_install_themselves(tmp_path):
    env = fake_cli(tmp_path / "cli")
    d = tmp_path / "weather"
    d.mkdir()
    (d / "weather.ino").write_text(CODE.replace('#include "mine.h"\n', ""))
    out = _call(tmp_path, [("check_sketch", {"sketch_path": str(d), "fqbn": "arduino:avr:uno"}),
                           ("check_sketch", {"sketch_path": str(d), "fqbn": "arduino:avr:uno"})], env)
    first, again = out
    assert "INSTALLED MISSING LIBRARIES: DHT sensor library (for DHT.h), NewPing (for NewPing.h)" in first
    assert "COMPILE OK weather.ino" in first and "MISSING LIBRARY" not in first
    did = first[first.index("[did:"):]
    # both installed in one go: no Library Manager search, one install, two compiles (not three)
    assert "lib search" not in did and did.count("lib install") == 1 and did.count("compile") == 2
    assert "COMPILE OK" in again and "INSTALLED" not in again


def test_unknown_library_still_asks(tmp_path):
    env = fake_cli(tmp_path / "cli")
    out = _call(tmp_path, [("check_sketch", {"code": "#include <NoSuchLib.h>\nvoid setup(){} void loop(){}",
                                             "fqbn": "arduino:avr:uno"})], env)[0]
    assert "COMPILE FAILED" in out and "MISSING LIBRARY for NoSuchLib.h" in out and "INSTALLED" not in out


def test_best_match_like_the_real_index():
    import libfinder as lf
    real = [{"name": "DHTlib", "includes": ["dht.h"]}, {"name": "DHT sensor library", "includes": []},
            {"name": "AM2302-Sensor", "includes": []}]
    assert lf.best_match("DHT", real)["name"] == "DHT sensor library"
    assert lf.best_match("NewPing", [{"name": "NewPing", "includes": ["NewPing.h"]}])["name"] == "NewPing"
    assert lf.best_match("Foo", [{"name": "Foo Bar", "includes": []}])["name"] == "Foo Bar"     # first word
    assert lf.best_match("Foo", [{"name": "Foobar", "includes": []}]) is None
    assert [r["name"] for r in lf.rank("DHT", real)][:2] == ["DHTlib", "DHT sensor library"] or \
        lf.rank("DHT", real)[0]["name"] in ("DHTlib", "DHT sensor library")


def test_out_of_memory_is_not_a_code_error():
    import arduino_mcp as m
    msg = m._oom_reply("x\nfatal error: runtime: out of memory")
    assert msg.startswith("PC OUT OF MEMORY") and "not a problem in the code" in msg
    assert m._OOM.search("[WinError 1455] The paging file is too small for this operation to complete")


def _win_ide(monkeypatch, tmp_path, windows):
    """Pretend to be Windows; windows = what _find_ide returns on each call."""
    import os
    import types
    import arduino_mcp as m
    calls = {"start": 0}
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_start_ide", lambda p: calls.__setitem__("start", calls["start"] + 1))
    seq = list(windows)
    monkeypatch.setattr(m, "_find_ide", lambda hint="", wait=0: seq.pop(0) if seq else None)
    monkeypatch.setattr(m, "_free_ram_gb", lambda: 0.4)
    monkeypatch.setattr(m, "_ide_windows", lambda: [])  # no real windows of this PC
    monkeypatch.setattr(m, "_user_fullscreen", lambda: False)  # nor its full-screen app
    m._OPENED.clear()
    d = tmp_path / "blink"
    d.mkdir()
    (d / "blink.ino").write_text("void setup(){} void loop(){}")
    return m, d / "blink.ino", calls


def test_ide_open_waits_for_the_window(monkeypatch, tmp_path):
    m, ino, calls = _win_ide(monkeypatch, tmp_path, [None, (1, "blink | Arduino IDE 2.3.11")])
    assert m._open_in_ide(ino).startswith("Opened in Arduino IDE") and calls["start"] == 1


def test_ide_open_reuses_the_open_window(monkeypatch, tmp_path):
    m, ino, calls = _win_ide(monkeypatch, tmp_path, [(1, "blink | Arduino IDE 2.3.11")])
    assert m._open_in_ide(ino).startswith("Already open") and calls["start"] == 0


def test_ide_open_says_when_it_did_not_open_and_retries(monkeypatch, tmp_path):
    m, ino, calls = _win_ide(monkeypatch, tmp_path, [None, None, None, (1, "blink | Arduino IDE 2.3.11")])
    out = m._open_in_ide(ino)
    assert out.startswith("ARDUINO IDE DID NOT OPEN") and "0.4 GB RAM free" in out and "low on memory" in out
    assert m._open_in_ide(ino).startswith("Opened in Arduino IDE") and calls["start"] == 2   # tried again


def test_ide_open_says_still_starting_when_a_blank_ide_window_is_up(monkeypatch, tmp_path):
    m, ino, calls = _win_ide(monkeypatch, tmp_path, [None])
    monkeypatch.setattr(m, "_ide_windows", lambda: [(5, "Arduino IDE 2.3.11")])
    assert m._open_in_ide(ino).startswith("ARDUINO IDE STILL STARTING")


def test_live_window_opens_once_on_windows(monkeypatch):
    import types
    import arduino_mcp as m
    started = []
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    monkeypatch.setitem(m._LIVE, "started", False)
    monkeypatch.setenv("ARDUINO_MCP_LIVE_WINDOW", "1")
    m._live_window()
    m._live_window()
    assert len(started) == 1
    cmd, kw = started[0]
    assert "Get-Content" in cmd[-1] and "-Wait" in cmd[-1] and "Select-Object -Skip" in cmd[-1]
    # any std handle argument would hand the window the MCP server's own pipes (blank window,
    # stray lines in the MCP channel): there must be none
    assert not {"stdin", "stdout", "stderr"} & set(kw)


def test_ide_never_inherits_the_mcp_pipe(monkeypatch, tmp_path):
    """The IDE crashed with EPIPE: it had inherited the server's stdout (the MCP channel)."""
    import arduino_mcp as m
    got = []
    monkeypatch.setattr(m.subprocess, "Popen", lambda cmd, **kw: got.append((cmd, kw)))
    monkeypatch.setattr(m, "_ide_exe", lambda: None)       # exe not found: cmd /c start fallback
    m._start_ide(tmp_path / "a b" / "x.ino")
    cmd, kw = got[0]
    assert cmd[:4] == ["cmd", "/c", "start", ""] and cmd[4].endswith("x.ino")
    assert all(kw[k] is m.subprocess.DEVNULL for k in ("stdin", "stdout", "stderr")) and kw["close_fds"]
    # found: the exe itself, its output into a log file (never our pipes), detached
    exe = tmp_path / "Arduino IDE.exe"
    exe.write_text("")
    monkeypatch.setattr(m, "_ide_exe", lambda: str(exe))
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    m._start_ide(tmp_path / "x" / "x.ino")
    cmd, kw = got[1]
    assert cmd == [str(exe), *m.IDE_FLAGS, str(tmp_path / "x" / "x.ino")] and kw["stdin"] is m.subprocess.DEVNULL
    assert "--disable-renderer-backgrounding" in cmd   # else the IDE kept behind stalls on a blank window
    assert kw["stdout"] is not m.subprocess.PIPE and kw["stdout"] is not None and kw["close_fds"]
    assert kw["creationflags"] & 0x8 and (tmp_path / ".arduinoIDE" / "logs" / "arduino-mcp-ide.log").exists()


def test_no_new_ide_window_over_a_full_screen_app(monkeypatch, tmp_path):
    m, ino, calls = _win_ide(monkeypatch, tmp_path, [None, (1, "blink | Arduino IDE 2.3.11")])
    monkeypatch.setattr(m, "_user_fullscreen", lambda: True)
    out = m._open_in_ide(ino)
    assert out.startswith("Not opened in Arduino IDE: you're in a full-screen window") and calls["start"] == 0


def test_library_update(tmp_path):
    env = fake_cli(tmp_path / "cli")
    first, again = _call(tmp_path, [("library", {"update": True}), ("library", {"update": True})], env)
    assert first.startswith("UPDATED: Servo 1.2.1 -> 1.2.2"), first
    assert again.startswith("All libraries are up to date")


def test_ide_exe_from_unquoted_open_command():
    import arduino_mcp as m
    assert m._exe_from_cmd(r'E:\Arduino\Arduino IDE\Arduino IDE.exe "%1"') == r"E:\Arduino\Arduino IDE\Arduino IDE.exe"
    assert m._exe_from_cmd(r'"C:\P F\Arduino IDE\Arduino IDE.exe" "%1"') == r"C:\P F\Arduino IDE\Arduino IDE.exe"
