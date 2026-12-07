"""Project scaffolder: a new project folder with the same layout every time.

<name>/
  <name>.ino        setup/loop, Serial at 115200, READY marker, // PART: lines
  sketch.yaml       the board, so Arduino IDE and arduino-cli pick it
  wiring.json       parts + steps for `wiring_steps` and the missing-part check
  libraries.lock    pinned library versions (filled by `library lock=...`)
  README.md         what it is, parts (electronic components only), how to run
  .gitignore
"""
import json
import re
from pathlib import Path

BOARDS = {"mega": "arduino:avr:mega", "mega2560": "arduino:avr:mega", "uno": "arduino:avr:uno",
          "nano": "arduino:avr:nano", "nano33iot": "arduino:samd:nano_33_iot",
          "nano 33 iot": "arduino:samd:nano_33_iot", "nano_33_iot": "arduino:samd:nano_33_iot"}
_NAMES = {"arduino:avr:mega": "Arduino Mega 2560", "arduino:avr:uno": "Arduino Uno",
          "arduino:avr:nano": "Arduino Nano", "arduino:samd:nano_33_iot": "Arduino Nano 33 IoT"}
_WIRING_BOARD = {"arduino:avr:mega": "mega", "arduino:avr:uno": "uno", "arduino:avr:nano": "uno",
                 "arduino:samd:nano_33_iot": "nano33iot"}


def fqbn_for(board: str) -> str:
    b = (board or "mega").strip().lower()
    return b if ":" in b else BOARDS.get(b, BOARDS.get(b.replace("-", " "), "arduino:avr:mega"))


def _slug(name: str) -> str:
    s = re.sub(r"[^\w-]+", "_", name.strip()).strip("_")
    if not s:
        raise ValueError("Give the project a name.")
    return s


def new_project(root: Path, name: str, board: str = "mega", parts: list | None = None,
                about: str = "", ros2: bool = False) -> tuple[Path, list[str]]:
    slug = _slug(name)
    folder = Path(root) / slug
    if (folder / f"{slug}.ino").exists():
        raise FileExistsError(f"{folder / (slug + '.ino')} already exists; pick another name.")
    folder.mkdir(parents=True, exist_ok=True)
    fqbn = fqbn_for(board)
    parts = [p if isinstance(p, dict) else {"id": re.sub(r"\W+", "_", str(p)).lower(), "type": "generic",
                                            "label": str(p)} for p in (parts or [])]
    made = []

    def put(rel: str, text: str):
        p = folder / rel
        if not p.exists():
            p.write_text(text, encoding="utf-8")
            made.append(rel)

    part_lines = "\n".join(f"// PART: {p.get('label', p['id'])} -> {p['pin']}" for p in parts if p.get("pin"))
    acts = [p for p in parts if p.get("type") in ("servo", "motor", "led")]
    bridge_inc = ('#include "RosBridge.h"\nRosBridge bridge;\n\n' + "".join(
        f'void set_{p["id"]}(float v) {{\n  // TODO: drive {p.get("label", p["id"])} with v\n  bridge.ok("{p["id"]}");\n}}\n\n'
        for p in acts)) if ros2 else ""
    bridge_setup = ("  bridge.begin(Serial);\n" + "".join(
        f'  bridge.actuator("{p["id"]}", set_{p["id"]});\n' if p in acts else f'  bridge.sensor("{p["id"]}");\n'
        for p in parts)) if ros2 else ""
    put(f"{slug}.ino", f"""// {name}
{part_lines + chr(10) if part_lines else ''}{bridge_inc}
void setup() {{
  Serial.begin(115200);
{bridge_setup}}}

unsigned long lastReady = 0;

void loop() {{
{'  bridge.update();' + chr(10) if ros2 else ''}  if (millis() - lastReady > 1000) {{  // test marker for test_on_board
    lastReady = millis();
    Serial.println("READY");
  }}
}}
""")
    put("sketch.yaml", f"default_fqbn: {fqbn}\n")
    spec = {"title": name, "board": _WIRING_BOARD.get(fqbn, "mega"),
            "parts": parts + [{"id": "pc", "type": "laptop"}],
            "steps": [{"title": "USB to the laptop", "place": ["pc"],
                       "notes": ["USB cable from the board to the laptop"], "wires": [["usb", "pc.USB", "grey"]]}]}
    put("wiring.json", json.dumps(spec, indent=1) + "\n")
    put("libraries.lock", "# one library per line: Name@version (install with: install name=<this file>)\n")
    comp = "\n".join(f"- {p.get('label', p['id'])}" for p in parts) or "- (add parts to wiring.json)"
    put("README.md", f"""# {name}

{about or 'An Arduino project.'}

## Components

- {_NAMES.get(fqbn, fqbn)}
{comp}

## Wiring

See `wiring.json` (open it as 3D steps with the Arduino MCP `wiring_steps` tool).

## Build and upload

```
arduino-cli compile --fqbn {fqbn} .
arduino-cli upload --fqbn {fqbn} -p <port> .
```

## Credits

Claude (an AI assistant by Anthropic) was used as an assist tool.
""")
    put(".gitignore", "build/\n__pycache__/\n*.pyc\n")
    return folder, made
