"""Clicking Sketch > Verify/Compile / Upload through the IDE menu (ide_menu.py), with fakes."""
import subprocess
import types

import ide_menu


def test_clean_strips_the_shortcut():
    assert ide_menu.clean("Verify/Compile Ctrl+R") == "Verify/Compile"
    assert ide_menu.clean("Upload Ctrl+U") == "Upload"
    assert ide_menu.clean("Upload Using Programmer Ctrl+Shift+U") == "Upload Using Programmer"
    assert ide_menu.clean("&Sketch") == "Sketch"


def test_pick_window_needs_the_right_sketch():
    wins = [(1, "Claude", 5), (2, "blink | Arduino IDE 2.3.11", 9), (3, "weather | Arduino IDE 2.3.11", 9)]
    assert ide_menu.pick_window(wins, "weather")[0] == 3
    assert ide_menu.pick_window(wins, "weath") is None          # no prefix match on another sketch
    assert ide_menu.pick_window(wins, "")[0] == 2
    assert ide_menu.pick_window([(1, "Claude", 5)], "") is None


def test_not_windows_stops(capsys):
    if not ide_menu.sys.platform.startswith("win"):
        assert ide_menu.main(["weather"]) == 1
        assert "RESULT stopped" in capsys.readouterr().out


def _fake(monkeypatch, results):
    import arduino_mcp as m
    calls, keys = [], []
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32", executable="python"))
    seq = list(results)

    def run(args):
        calls.append(args)
        rc, out = seq.pop(0)
        return subprocess.CompletedProcess(args, rc, out, "")
    monkeypatch.setattr(m, "_run_menu", run)
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: calls.append(("pip", a[0])))
    monkeypatch.setattr(m, "_press_in_ide", lambda k, hint: keys.append(k) or f"Pressed Ctrl+{k.upper()}.")
    monkeypatch.setitem(m._COMTYPES_TRIED, "pip", False)
    m._STEPS.clear()
    return m, calls, keys


def test_verify_clicks_the_menu(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(0, "brought 'weather | Arduino IDE' to the front\nopened the Sketch menu\n"
                                             "RESULT clicked: Sketch > Verify/Compile in 'weather | Arduino IDE'\n")])
    out = m._menu_in_ide("verify", "weather")
    assert out.startswith("Clicked Sketch > Verify/Compile") and keys == []
    assert calls == [["weather", "Verify/Compile"]]
    assert any("opened the Sketch menu" in s for s in m._STEPS)


def test_upload_uses_the_exact_item(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(0, "RESULT clicked: Sketch > Upload in 'x'\n")])
    assert m.ide_button("upload", "weather").startswith("Clicked Sketch > Upload")
    assert calls == [["weather", "Upload"]]


def test_missing_comtypes_is_installed_once(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(3, "RESULT stopped: comtypes is not installed, nothing clicked\n"),
                                         (0, "RESULT clicked: Sketch > Verify/Compile in 'x'\n")])
    assert m._menu_in_ide("verify", "weather").startswith("Clicked")
    assert calls[1][0] == "pip" and "comtypes>=1.4" in calls[1][1]


def test_falls_back_to_the_shortcut_when_the_menu_cannot_be_used(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(1, "RESULT stopped: no 'Sketch' menu (IDE not in English?), nothing clicked\n")])
    assert m._menu_in_ide("verify", "weather").startswith("Couldn't click the IDE menu") and keys == []
    monkeypatch.setenv("ARDUINO_MCP_IDE_KEYS", "1")       # old way only when asked for
    m2, calls2, keys2 = _fake(monkeypatch, [(1, "RESULT stopped: no 'Sketch' menu, nothing clicked\n")])
    assert m2._menu_in_ide("verify", "weather") == "Pressed Ctrl+R." and keys2 == ["r"]


def test_no_window_no_keys(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(1, "RESULT stopped: no Arduino IDE window for 'weather'\n")])
    assert m._menu_in_ide("verify", "weather").startswith("No Arduino IDE window") and keys == []


def test_unclear_click_never_presses_the_shortcut_too(monkeypatch):
    m, calls, keys = _fake(monkeypatch, [(1, "opened the Sketch menu\nRESULT stopped: clicking 'Upload' failed: timeout\n")])
    out = m._menu_in_ide("upload", "weather")
    assert out.startswith("Not sure the IDE menu click happened") and keys == []   # no double upload


def _live(monkeypatch, tmp_path, text=""):
    """A sketch that is open in the IDE; returns every version of the file the IDE would show."""
    import arduino_mcp as m
    ino = tmp_path / "demo" / "demo.ino"
    ino.parent.mkdir()
    ino.write_text(text)
    seen = []
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_find_ide", lambda hint="", wait=0: (7, "demo | Arduino IDE 2.3.11"))
    monkeypatch.setattr(m.time, "sleep", lambda s: seen.append(ino.read_text()))

    def never(*a, **k):
        raise AssertionError("typing must not use focus or keys")
    monkeypatch.setattr(m, "_focus", never)
    monkeypatch.setattr(m, "_chord", never)
    return m, ino, seen


CODE = "void setup() {\n  Serial.begin(9600);\n}\nvoid loop() {\n  delay(500);\n}\n"


def test_type_goes_word_by_word_without_keys_or_focus(monkeypatch, tmp_path):
    m, ino, seen = _live(monkeypatch, tmp_path)
    out = m.type_in_ide(CODE, sketch_path=str(ino))
    assert out.startswith("TYPED OK"), out
    assert ino.read_text() == CODE
    assert seen[:3] == ["void", "void setup()", "void setup() {"]


def test_a_fix_only_rewrites_the_changed_part(monkeypatch, tmp_path):
    m, ino, seen = _live(monkeypatch, tmp_path, CODE)
    new = CODE.replace("delay(500)", "delay(250)")
    m.Sketch(str(ino), new)
    assert ino.read_text() == new and seen == [new]   # one step, nothing was cleared


def test_delete_and_repeat_and_long_code(monkeypatch, tmp_path):
    m, ino, seen = _live(monkeypatch, tmp_path, "a a a b\n")
    for new in ("a a b\n", "a a a a b\n", "b\n", "x " * 5000 + "\n"):
        m._write_live(ino, new)
        assert ino.read_text() == new
    assert len(seen) < 160   # 5000 words still take about 20 s


def test_typing_stops_when_the_user_edits_the_sketch(monkeypatch, tmp_path):
    m, ino, seen = _live(monkeypatch, tmp_path)

    def user_types(s):
        seen.append(1)
        if len(seen) == 3:
            ino.write_text(ino.read_text() + " my own words")
    monkeypatch.setattr(m.time, "sleep", user_types)
    out = m.type_in_ide(CODE, sketch_path=str(ino))
    assert out.startswith("STOPPED") and ino.read_text().endswith(" my own words")


def test_verify_is_clicked_before_our_own_compile(monkeypatch, tmp_path):
    import arduino_mcp as m
    d = tmp_path / "demo"
    d.mkdir()
    ino = d / "demo.ino"
    ino.write_text("#include <DHT.h>\nvoid setup() {}\nvoid loop() {}\n")
    order, installed = [], []

    def fake_exec(args, timeout=0, **kw):
        if args[0] == "compile":
            order.append("compile")
            return (0, "") if installed else (1, f"{ino}:1:10: fatal error: DHT.h: No such file or directory")
        if args[:2] == ["lib", "install"]:
            order.append("install")
            installed.append(args[2])
        return 0, "{}"
    monkeypatch.setattr(m, "_exec", fake_exec)
    monkeypatch.setattr(m, "_installed_libs", lambda: {})
    import libfinder
    monkeypatch.setattr(libfinder, "installed_for", lambda h, inst: bool(installed))
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_verify_in_background", lambda hint: order.append("click " + hint) or "Clicked")
    monkeypatch.setitem(m._IDE_VIEW, "hint", "demo")
    monkeypatch.setitem(m._IDE_VIEW, "clicked", "")
    m._compile(m.Sketch(str(ino)), "arduino:avr:mega")
    assert order == ["compile", "install", "click demo", "compile"]
    assert m._IDE_VIEW["clicked"] == "Clicked"


def test_no_background_click_when_the_ide_is_zoomed_out(monkeypatch, tmp_path):
    import json
    import arduino_mcp as m
    (tmp_path / ".arduinoIDE").mkdir()
    (tmp_path / ".arduinoIDE" / "settings.json").write_text(json.dumps({"arduino.window.zoomLevel": -2}))
    monkeypatch.setattr(m.Path, "home", classmethod(lambda cls: tmp_path))
    assert m._ide_zoom() == -2
    monkeypatch.setattr(m, "_win", lambda: (_ for _ in ()).throw(AssertionError("must not touch the window")))
    out = m._verify_in_background("demo")
    assert "not pressed" in out and "zoomed out" in out


def test_pages_open_only_the_first_time(monkeypatch, tmp_path):
    import webbrowser
    import arduino_mcp as m
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda u: opened.append(u))
    monkeypatch.setattr(m, "_PAGES_SEEN", tmp_path / "seen.json")
    page0 = tmp_path / "x.html"
    assert m._open_page(page0) is False and opened == []          # default: never opened
    monkeypatch.setenv("ARDUINO_MCP_BROWSER", "1")
    page = tmp_path / "face_fan_wiring_steps.html"
    page.write_text("x")
    assert m._open_page(page) is True
    assert m._open_page(page) is False and m._open_page(page) is False
    assert len(opened) == 1                      # one tab, not one per call


def test_keep_focus_outlives_the_block(monkeypatch):
    """A new IDE window grabs the focus ~1 s after it shows: the guard must still be on then."""
    import time as _t
    import arduino_mcp as m
    fg = {"w": 1}
    calls = []
    u = types.SimpleNamespace(GetForegroundWindow=lambda: fg["w"], LockSetForegroundWindow=lambda x: calls.append(("lock", x)),
                              SetForegroundWindow=lambda h: fg.__setitem__("w", 1), SendInput=lambda *a: 1)
    u.GetForegroundWindow.restype = None
    import ctypes
    wt = types.SimpleNamespace(HWND=lambda h: h)
    monkeypatch.setattr(m, "_win", lambda: (ctypes, wt, u))
    monkeypatch.setattr(m, "_ide_windows", lambda: [(9, "x | Arduino IDE")] if fg["w"] == 9 or calls else [])
    k = m._KeepFocus()
    monkeypatch.setattr(m._KeepFocus, "_allow", lambda self: None)
    with k:
        pass                      # block ends before the IDE window shows
    _t.sleep(0.3)
    fg["w"] = 9                   # the new IDE window takes the focus now
    _t.sleep(0.3)
    assert fg["w"] == 1           # handed back to the user's window
    k.on = False


def test_close_kills_only_arduino_ide(monkeypatch):
    import arduino_mcp as m
    ran = []
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_ide_windows", lambda: [(1, "a | Arduino IDE"), (2, "b | Arduino IDE")])
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "SUCCESS", ""))
    m._OPENED.add("x")
    out = m.ide("close")
    assert out.startswith("CLOSED Arduino IDE (2 window(s))")
    assert ran == [["taskkill", "/IM", "Arduino IDE.exe", "/T", "/F"]] and not m._OPENED
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 128, "", "ERROR: The process \"Arduino IDE.exe\" not found."))
    assert m.ide("close").startswith("Arduino IDE was not running")
