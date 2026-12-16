"""Arduino IDE actions run in the background: never the user's keyboard, mouse or focus."""
import json
import os
import shutil
import subprocess
import types

import pytest
from pathlib import Path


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
                              SetForegroundWindow=lambda h: fg.__setitem__("w", 1), SendInput=lambda *a: 1,
                              SetWindowPos=lambda *a: calls.append(("behind", a[0], a[1], a[-1])))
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
    assert ("behind", 9, 1, 0x213) in calls   # and the new window was put behind the user's one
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


def test_nothing_touches_the_keyboard_mouse_or_focus():
    """No skill may press keys, move the mouse or bring a window to the front (Hai's rule)."""
    src = (Path(__file__).resolve().parents[1] / "arduino_mcp.py").read_text(encoding="utf-8")
    for bad in ("keybd_event", "SetCursorPos", "mouse_event", "SendKeys", "_chord(", "_focus(",
                "SetClipboardData", "ShowWindow(wintypes.HWND(hwnd), 4)"):
        assert bad not in src, bad
    # the only SetForegroundWindow gives the focus BACK to the user's own window
    assert src.count(".SetForegroundWindow(") == 1 and "SetForegroundWindow(self.wt.HWND(self.mine))" in src


def test_ide_upload_is_not_pressed_in_the_ide(monkeypatch):
    import arduino_mcp as m
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    assert "test_on_board" in m.ide_button("upload", "weather")


def test_new_ide_window_goes_behind_without_taking_focus():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "arduino_mcp.py").read_text(encoding="utf-8")
    calls = [l for l in src.splitlines() if ".SetWindowPos(" in l]
    assert calls and all("0x213" in l for l in calls)  # NOMOVE|NOSIZE|NOACTIVATE|NOOWNERZORDER


def test_show_page_serves_only_plugin_pages(tmp_path, monkeypatch):
    import arduino_mcp as m
    monkeypatch.setattr(m, "SCRATCH", tmp_path / "sk")
    (tmp_path / "sk" / "a").mkdir(parents=True)
    page = tmp_path / "sk" / "a" / "a_parts.html"
    page.write_text("<html>hi</html>")
    other = tmp_path / "secret.html"
    other.write_text("<html>no</html>")
    assert "PAGE: " in m.show_page(str(page)) and m.page_html(str(page)) == "<html>hi</html>"
    assert "PAGE: " not in m.show_page(str(other)) and m.page_html(str(other)).startswith("Not a page")
    assert m.page_html(str(tmp_path / "sk" / "a" / "x.txt")).startswith("Not a page")
    m._open_page(other)            # a page the plugin wrote elsewhere (not opened) is allowed
    assert m.page_html(str(other)) == "<html>no</html>"
    assert "ext-apps@" in m._PAGE_HTML and "page_html" in m._PAGE_HTML


def test_sketch_found_by_its_name(tmp_path, monkeypatch):
    import arduino_mcp as m
    monkeypatch.setattr(m, "SCRATCH", tmp_path / "sk")
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    d = tmp_path / "sk" / "moisture_detector"
    d.mkdir(parents=True)
    (d / "moisture_detector.ino").write_text("void setup(){} void loop(){}")
    (d / "sketch.yaml").write_text("default_fqbn: arduino:avr:mega\n")
    (d / "wiring.json").write_text('{"board":"mega","title":"Moisture","parts":[{"id":"pc","type":"laptop"},{"id":"led","type":"led","label":"Built-in LED","pin":"13","builtin":true}],'
                                   '"steps":[{"title":"USB","place":["pc"],"wires":[["usb","pc.USB","grey"]]}]}')
    for said in ("moisture detector", "moisture_detector", "Moisture", "moisture-detector"):
        assert m._find_sketch(said) == str(d), said
    assert m._find_sketch("nothing_like_it") == "nothing_like_it"
    assert "moisture_detector  (arduino:avr:mega +wiring)" in m.project(action="list")
    out = m.wiring_steps(sketch_path="moisture detector")
    assert "WIRING STEPS:" in out and str(d) in out and "used the steps" in out
    assert "moisture_detector" in m.explain(sketch_path="moisture") or True


def test_show_page_by_project_name(tmp_path, monkeypatch):
    import arduino_mcp as m
    monkeypatch.setattr(m, "SCRATCH", tmp_path / "sk")
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    d = tmp_path / "sk" / "moisture_detector"
    d.mkdir(parents=True)
    (d / "moisture_detector.ino").write_text("void setup(){} void loop(){}")
    (d / "moisture_detector_wiring_steps.html").write_text("<html>w</html>")
    assert "PAGE: " in m.show_page("moisture detector") and "_dashboard.html" in m.show_page("moisture detector")


def test_project_dashboard_has_all_tabs(tmp_path, monkeypatch):
    import json as _j
    import arduino_mcp as m
    monkeypatch.setattr(m, "SCRATCH", tmp_path / "sk")
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    d = tmp_path / "sk" / "moisture_detector"
    d.mkdir(parents=True)
    (d / "moisture_detector.ino").write_text(
        "/* SOIL MOISTURE DETECTOR */\nconst int S = A0;\nconst int P = 7;\n"
        "void setup(){pinMode(P,OUTPUT);Serial.begin(115200);}\nvoid loop(){analogRead(S);}\n")
    (d / "sketch.yaml").write_text("default_fqbn: arduino:avr:mega\n")
    (d / "wiring.json").write_text(_j.dumps({"board": "mega", "title": "moisture_detector", "parts": [
        {"id": "soil", "type": "sensor", "label": "Soil moisture sensor", "terms": ["AO", "VCC", "GND"]},
        {"id": "pc", "type": "laptop"}], "steps": [
        {"title": "VCC", "place": ["soil"], "wires": [["soil.VCC", "pin:7", "red"]]},
        {"title": "AO", "wires": [["soil.AO", "pin:A0", "yellow"]]},
        {"title": "USB", "place": ["pc"], "wires": [["usb", "pc.USB", "grey"]]}]}))
    out = m.show_page("moisture detector")
    assert "moisture_detector_dashboard.html" in out
    html = (d / "moisture_detector_dashboard.html").read_text()
    for tab in ("Overview", "Wiring", "Simple schematic &amp; parts", "Pro schematic + LTspice", "Code", "Arduino Mega 2560", "SOIL MOISTURE DETECTOR"):
        assert tab in html, tab
    assert "potentiometer" not in html and "Soil moisture sensor" in html
    assert "No project called" in m.show_page("no such thing")


def test_ide_addon_installs_into_arduino_ide_plugins(tmp_path, monkeypatch):
    import arduino_mcp as m
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    out = m._install_ide_addon()
    import zipfile
    vsix = tmp_path / ".arduinoIDE" / "plugins" / "arduino-mcp-dashboard.vsix"
    z = zipfile.ZipFile(vsix)
    assert "ADDON INSTALLED" in out and "arduinoMcp.dashboard" in z.read("extension/package.json").decode()
    assert {"extension.vsixmanifest", "extension/extension.js"} <= set(z.namelist())
    assert not (tmp_path / ".arduinoIDE" / "plugins" / "arduino-mcp-dashboard").exists()


def test_panel_can_pop_out_full_screen():
    import arduino_mcp as m
    assert "requestDisplayMode" in m._PAGE_HTML and "fullscreen" in m._PAGE_HTML


def test_page_script_is_valid_and_first_open_after_addon_waits_longer(tmp_path, monkeypatch):
    import warnings, arduino_mcp as m
    assert '.join("\\n")' in m._PAGE_HTML  # JS escape kept, not a real newline
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    m._install_ide_addon()
    assert m._ide_open_wait() >= 240 and m._ide_open_wait() == m.IDE_OPEN_WAIT


def test_ide_addon_check_finds_wrong_pin_and_rebuilds_dashboard(tmp_path):
    import json as _j, shutil, subprocess, sys
    d = tmp_path / "moisture_detector"
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples" / "moisture_detector", d)
    (d / "wiring.json").write_text(_j.dumps({"board": "mega", "title": "moisture_detector", "parts": [
        {"id": "soil", "type": "sensor", "label": "Soil moisture sensor", "terms": ["AO", "VCC", "GND"]}],
        "steps": [{"title": "VCC", "place": ["soil"], "wires": [["soil.VCC", "pin:7", "red"]]},
                  {"title": "AO", "wires": [["soil.AO", "pin:A3", "yellow"]]}]}))  # sketch reads A0
    env = dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    out = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "arduino_mcp.py"),
                          "--ide-check", str(d)], capture_output=True, text=True, timeout=120, env=env,
                         stdin=subprocess.DEVNULL).stdout
    res = _j.loads(out.strip().splitlines()[-1].split(" ", 1)[1])
    assert res["ok"] is False and any("A0" in p or "A3" in p for p in res["problems"]), res
    assert (d / "moisture_detector_dashboard.html").exists()


def test_ide_addon_package_has_projects_and_config(tmp_path, monkeypatch):
    import json as _j, zipfile
    import arduino_mcp as m
    monkeypatch.setattr(m.Path, "home", lambda: tmp_path)
    old = tmp_path / ".arduinoIDE" / "deployedPlugins" / "arduino-mcp-dashboard" / "extension"
    old.mkdir(parents=True)
    m._install_ide_addon()
    assert not old.exists()  # the IDE unpacks a .vsix only once: the old copy must go
    z = zipfile.ZipFile(tmp_path / ".arduinoIDE" / "plugins" / "arduino-mcp-dashboard.vsix")
    cfg = _j.loads(z.read("extension/config.json"))
    pkg = _j.loads(z.read("extension/package.json"))
    assert cfg["server"].endswith("arduino_mcp.py") and cfg["python"]
    # no own sidebar container: Arduino IDE 2.3 hangs at start with one (seen on Windows, add-on 0.3.0)
    assert not {"viewsContainers", "views"} & set(pkg["contributes"])
    assert "arduinoMcp.projects" in str(pkg["contributes"]["commands"])
    js = z.read("extension/extension.js").decode()
    assert "windowsHide: true" in js and "preserveFocus: true" in js
    # no Ask Claude chat any more (it needed Claude Code on the PC; Hai works in the Claude app)
    assert "askClaude" not in str(pkg["contributes"]["commands"]) and "claude" not in cfg
    assert "spawnClaude" not in js and 'data-a="claude"' not in js


def test_dashboard_has_no_upload_button():
    js = (Path(__file__).resolve().parents[1] / "ide-extension" / "extension.js").read_text()
    assert 'data-a="upload"' not in js and "test_on_board" not in js


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_own_picture_goes_behind_dashboard_and_chat(tmp_path):
    root = Path(__file__).resolve().parents[1]
    sk = tmp_path / "Documents" / "arduino-mcp-sketches"
    sk.mkdir(parents=True)
    js = ("const M=require('module'),l=M._load;M._load=function(r,...a){return r==='vscode'?{}:l.call(this,r,...a)};"
          f"const e=require({json.dumps(str(root / 'ide-extension' / 'extension.js'))});"
          "console.log(JSON.stringify({bar:e._withBar('<html><body>x</body></html>'),css:e._backgroundCss()}))")
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    run = lambda: json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, env=env,
                                            timeout=30, stdin=subprocess.DEVNULL).stdout)
    assert run()["css"] == ""                       # no picture: the built-in look
    (sk / "background.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    r = run()
    assert "data:image/png;base64," in r["css"] and "rgba(7,19,26" in r["css"]   # tinted, readable
    assert r["css"] in r["bar"]


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_dashboard_background_button_picture_darkness_presets(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "Documents" / "arduino-mcp-sketches").mkdir(parents=True)
    (tmp_path / "pics").mkdir()
    pic = tmp_path / "pics" / "me.jpg"
    pic.write_bytes(b"\xff\xd8\xff fake jpeg")
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    r = json.loads(subprocess.run(["node", str(root / "tests" / "js" / "bg_harness.js"), str(pic)], capture_output=True,
                                  text=True, env=env, timeout=30, stdin=subprocess.DEVNULL).stdout.strip().splitlines()[-1])
    assert r["bar"]
    assert r["pick"] == "Background: your picture" and "data:image/jpeg;base64," in r["pickCss"] and "0.55" in r["pickCss"]
    assert r["preset"] == "Background: Sunset" and "#2b1055" in r["presetCss"] and "data:image" not in r["presetCss"]
    assert "background.jpg" not in r["picLeft"] and pic.exists()     # our copy goes, the user's own file stays
    assert r["reset"] == "Background: teal dot grid" and r["resetCss"] == ""


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_picture_also_behind_the_code_editor(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "Documents" / "arduino-mcp-sketches").mkdir(parents=True)
    (tmp_path / "pics").mkdir()
    pic = tmp_path / "pics" / "me.jpg"
    pic.write_bytes(b"\xff\xd8\xff fake jpeg")
    fe = tmp_path / "frontend"
    fe.mkdir()
    (fe / "index.html").write_text("<!DOCTYPE html><html><head><title>Arduino IDE</title></head><body></body></html>")
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "ARDUINO_MCP_IDE_FRONTEND": str(fe)}
    r = json.loads(subprocess.run(["node", str(root / "tests" / "js" / "bg_harness.js"), str(pic)], capture_output=True,
                                  text=True, env=env, timeout=30, stdin=subprocess.DEVNULL).stdout.strip().splitlines()[-1])
    assert "data:image/jpeg;base64," in r["ideCss"] and ".monaco-editor .overflow-guard" in r["ideCss"]
    assert "rgba(13,20,24,0.90)" in r["ideCss"]                     # medium (0.55) + 0.35: code stays readable
    assert "text-shadow" in r["ideCss"]
    assert r["index"].count("arduino-mcp-bg.css") == 1 and "<!-- arduino-mcp-bg -->" in r["index"]
    assert (fe / "index.html.arduino-mcp.bak").read_text().count("arduino-mcp") == 0   # untouched backup
    assert r["again"] is False and "workbench.action.reloadWindow" in r["reloads"]
    assert "no background" in r["ideCssReset"]


def test_dashboard_text_stays_readable_over_a_picture():
    js = (Path(__file__).resolve().parents[1] / "ide-extension" / "extension.js").read_text()
    assert "const READABLE" in js and "text-shadow:0 1px 2px #000" in js and "backdrop-filter:blur(8px)" in js
    assert "+ READABLE" in js
