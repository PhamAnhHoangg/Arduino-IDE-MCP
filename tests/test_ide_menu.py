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


def test_type_goes_word_by_word(monkeypatch, tmp_path):
    import arduino_mcp as m
    d = tmp_path / "demo"
    d.mkdir()
    ino = d / "demo.ino"
    ino.write_text("")
    pasted, clip = [], {"v": None}
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_find_ide", lambda hint="", wait=0: (7, "demo | Arduino IDE 2.3.11"))
    monkeypatch.setattr(m, "_focus", lambda h: True)
    monkeypatch.setattr(m, "_click_editor", lambda h: None)
    monkeypatch.setattr(m, "_get_clipboard", lambda: "mine")
    monkeypatch.setattr(m, "_set_clipboard", lambda t: clip.__setitem__("v", t) or True)
    monkeypatch.setattr(m, "_win", lambda: (None, None, types.SimpleNamespace(GetForegroundWindow=lambda: 7)))
    monkeypatch.setattr(m.time, "sleep", lambda s: None)

    def chord(*vk):
        if vk == (0x11, ord("V")):
            pasted.append(clip["v"])
        elif vk == (0x11, ord("S")):
            import os
            ino.write_text("".join(pasted))
            os.utime(ino, (1e9 + 5, 1e9 + 5))
    monkeypatch.setattr(m, "_chord", chord)
    import os
    os.utime(ino, (1e9, 1e9))
    code = "void setup() {\n  Serial.begin(9600);\n}\n"
    out = m.type_in_ide(code, sketch_path=str(ino), how="keys")
    assert out.startswith("TYPED OK"), out
    assert "".join(pasted) == code
    assert pasted[:3] == ["void ", "setup() ", "{\n"] and "  Serial.begin(9600);\n" in pasted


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
    monkeypatch.setattr(m, "_menu_in_ide", lambda a, hint: order.append("click " + hint) or "Clicked")
    monkeypatch.setitem(m._IDE_VIEW, "hint", "demo")
    monkeypatch.setitem(m._IDE_VIEW, "clicked", "")
    m._compile(m.Sketch(str(ino)), "arduino:avr:mega")
    assert order == ["compile", "install", "click demo", "compile"]
    assert m._IDE_VIEW["clicked"] == "Clicked"


def test_type_by_file_never_touches_keys_or_focus(monkeypatch, tmp_path):
    import arduino_mcp as m
    d = tmp_path / "demo"
    d.mkdir()
    ino = d / "demo.ino"
    ino.write_text("")
    seen, keys = [], []
    monkeypatch.setattr(m, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(m, "_find_ide", lambda hint="", wait=0: (7, "demo | Arduino IDE 2.3.11"))
    monkeypatch.setattr(m, "_focus", lambda h: keys.append("focus"))
    monkeypatch.setattr(m, "_chord", lambda *vk: keys.append(vk))
    monkeypatch.setattr(m, "_set_clipboard", lambda t: keys.append("clip"))
    monkeypatch.setattr(m.time, "sleep", lambda s: seen.append(ino.read_text()))
    code = "void setup() {\n  Serial.begin(9600);\n}\n"
    out = m.type_in_ide(code, sketch_path=str(ino))
    assert out.startswith("WRITTEN OK"), out
    assert keys == [] and ino.read_text() == code
    assert seen[:3] == ["void ", "void setup() ", "void setup() {\n  "]    # grows word by word
