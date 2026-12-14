import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"check_sketch", "wiring_steps", "test_on_board", "serial", "boards", "install", "library", "ide",
         "snippets", "ros2", "log", "project", "explain",
         "plot", "pin_check", "simulate", "size", "selftest", "calibrate", "falstad", "ltspice", "show_page", "page_html"}


async def _session(fn):
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "arduino_mcp.py")])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await fn(s)


def test_server_lists_all_tools():
    async def fn(s):
        return {t.name for t in (await s.list_tools()).tools}
    assert asyncio.run(_session(fn)) == TOOLS


def test_wiring_steps_tool_writes_page():
    spec = json.loads((ROOT / "examples" / "face_fan_wiring" / "spec.json").read_text(encoding="utf-8"))

    async def fn(s):
        return (await s.call_tool("wiring_steps", spec)).content[0].text
    out = asyncio.run(_session(fn))
    assert out.startswith("WIRING STEPS:") and f"{len(spec['steps'])} steps" in out


def test_wiring_nudge_only_for_wired_sketches():
    sys.path.insert(0, str(ROOT))
    import arduino_mcp as m
    wired = (ROOT / "examples" / "serial_selftest" / "serial_selftest.ino").read_text(encoding="utf-8")
    assert m._wiring_nudge("COMPILE OK", "void setup(){Serial.begin(9600);} void loop(){}", "", "arduino:avr:uno") == ""
    servo = "#include <Servo.h>\nServo s; void setup(){s.attach(3);} void loop(){}"
    assert "wiring_steps" in m._wiring_nudge("COMPILE OK", servo, "", "arduino:avr:uno")
    assert m._wiring_nudge("COMPILE OK", servo, "", "arduino:avr:uno") == ""  # only once
    assert m._wiring_nudge("COMPILE FAILED", wired + " ", "", "arduino:avr:uno") == ""


def _call(tmp_path, calls):
    import os
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "arduino_mcp.py")], env=env)

    async def run():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return [(await s.call_tool(n, a)).content[0].text for n, a in calls]
    return asyncio.run(run())


def test_new_tools_through_mcp(tmp_path):
    wiring = str(ROOT / "examples" / "ros2_bridge" / "wiring.json")
    out = _call(tmp_path, [
        ("snippets", {"action": "save", "name": "blink", "code": "void blink(){}", "tags": ["led"]}),
        ("snippets", {"action": "find", "query": "blink"}),
        ("ros2", {"action": "check", "wiring": wiring, "board_lines": ["@PARTS us:s", "@ERR us no echo"]}),
        ("project", {"action": "new", "name": "bot", "board": "mega", "folder": str(tmp_path),
                     "parts": [{"id": "servo", "type": "servo", "label": "SG90", "pin": "D3"}]}),
        ("project", {"action": "check", "sketch_path": str(tmp_path / "bot")}),
        ("explain", {"action": "index", "sketch_path": str(tmp_path / "bot")}),
        ("explain", {"action": "function", "name": "loop", "sketch_path": str(tmp_path / "bot")}),
    ])
    assert out[5].startswith("CODE INDEX") and (tmp_path / "bot" / "CODE_INDEX.md").exists()
    assert (tmp_path / "bot" / "bot.ino").read_text().startswith("// ===== CODE INDEX")
    assert out[6].startswith("FUNCTION loop at bot.ino:") and "called by: Arduino itself" in out[6]
    assert out[0].startswith("SAVED") and (tmp_path / "Documents" / "arduino-mcp-sketches" / "snippets" / "blink.ino").exists()
    assert out[1].startswith("- blink [led]")
    assert "ERROR" in out[2] and "no echo" in out[2] and "NOT_IN_SKETCH" in out[2]
    assert out[3].startswith("PROJECT") and (tmp_path / "bot" / "wiring.json").exists()
    assert out[4].startswith("PROJECT CHECK bot.ino (arduino:avr:mega)")
