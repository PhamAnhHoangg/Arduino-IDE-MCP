"""Wokwi simulation as a test step before uploading.

The online part needs wokwi-cli plus a free WOKWI_CLI_TOKEN. Without them, the
offline part still runs: it reads diagram.json and compares its wiring with the
pins the sketch uses (same checks as `pin_check`).
"""
import json
import os
import re
import shutil
from pathlib import Path

# Wokwi board part -> FQBN to compile for. The Nano 33 IoT (SAMD21) has no Wokwi part.
BOARDS = {
    "wokwi-arduino-uno": "arduino:avr:uno",
    "wokwi-arduino-mega": "arduino:avr:mega",
    "wokwi-arduino-nano": "arduino:avr:nano",
    "wokwi-attiny85": "ATTinyCore:avr:attinyx5",
    "wokwi-pi-pico": "rp2040:rp2040:rpipico",
    "board-esp32-devkit-c-v4": "esp32:esp32:esp32",
}
_KIND = {"wokwi-servo": "servo", "wokwi-led": "led", "wokwi-resistor": "resistor"}
_SIMULATABLE_ARCH = ("arduino:avr:", "esp32:", "rp2040:", "ATTinyCore:")


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def board_part(diagram: dict) -> tuple[str, str]:
    for p in diagram.get("parts", []):
        if p.get("type") in BOARDS or re.match(r"(wokwi-arduino|board-)", p.get("type", "")):
            return p["id"], p["type"]
    return "", ""


def fqbn_for(diagram: dict) -> str:
    return BOARDS.get(board_part(diagram)[1], "")


def to_spec(diagram: dict) -> dict:
    """diagram.json -> the wiring spec format pins.py understands."""
    bid, btype = board_part(diagram)
    board = {"wokwi-arduino-mega": "mega", "wokwi-arduino-uno": "uno", "wokwi-arduino-nano": "nano"}.get(btype, btype)
    parts = []
    for p in diagram.get("parts", []):
        if p["id"] == bid or p.get("type") == "wokwi-text":
            continue
        kind = p.get("type", "").replace("wokwi-", "")
        parts.append({"id": p["id"], "type": _KIND.get(p.get("type"), "generic"), "label": f"{p['id']} ({kind})"})
    wires = []
    for c in diagram.get("connections", []):
        ends = []
        for e in c[:2]:
            part, _, pin = str(e).partition(":")
            ends.append(f"pin:{pin.split('.')[0]}" if part == bid else f"{part}.{pin}")
        wires.append(ends)
    return {"board": board, "parts": parts, "steps": [{"wires": wires}]}


def can_simulate(fqbn: str) -> bool:
    return fqbn.startswith(_SIMULATABLE_ARCH)


def find_cli() -> str:
    found = shutil.which("wokwi-cli")
    if found:
        return found
    for c in (Path.home() / ".wokwi" / "bin" / "wokwi-cli", Path.home() / ".wokwi" / "bin" / "wokwi-cli.exe"):
        if c.exists():
            return str(c)
    return ""


INSTALL_HINT = ("Install wokwi-cli (Windows PowerShell: iwr https://wokwi.com/ci/install.ps1 -useb | iex ; "
                "macOS/Linux: curl -L https://wokwi.com/ci/install.sh | sh), get a free token at "
                "https://wokwi.com/dashboard/ci and set it as WOKWI_CLI_TOKEN, then restart Claude.")


def has_token() -> bool:
    return bool(os.environ.get("WOKWI_CLI_TOKEN"))


def prepare(sim_dir: Path, diagram_path: Path, hex_file: Path, elf_file: Path | None) -> Path:
    """Folder wokwi-cli runs in: diagram.json, firmware and wokwi.toml."""
    sim_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(diagram_path, sim_dir / "diagram.json")
    shutil.copy2(hex_file, sim_dir / "firmware.hex")
    toml = "[wokwi]\nversion = 1\nfirmware = 'firmware.hex'\n"
    if elf_file and elf_file.exists():
        shutil.copy2(elf_file, sim_dir / "firmware.elf")
        toml += "elf = 'firmware.elf'\n"
    (sim_dir / "wokwi.toml").write_text(toml, encoding="utf-8")
    return sim_dir


def command(cli: str, sim_dir: Path, seconds: float, expect: str = "", fail: str = "") -> list[str]:
    cmd = [cli, "--timeout", str(int(seconds * 1000)), "--serial-log-file", str(sim_dir / "serial.log")]
    if expect:
        cmd += ["--expect-text", expect]
    if fail:
        cmd += ["--fail-text", fail]
    return cmd + [str(sim_dir)]


def verdict(code: int, out: str, serial: str, expect: list[str], fail: list[str]) -> str:
    text = serial or out
    bad = [f for f in fail if f in text]
    missing = [e for e in expect if e not in text]
    if re.search(r"(?i)token|unauthori[sz]ed|401", out) and code != 0 and not serial:
        return "FAIL: Wokwi refused the token. Check WOKWI_CLI_TOKEN."
    if bad:
        return f"FAIL: saw {bad}"
    if missing:
        return f"FAIL: never saw {missing}"
    if code not in (0, 42):  # 42 = wokwi-cli's 'timeout reached' exit code
        return f"FAIL: wokwi-cli exit {code}"
    return "PASS" if expect else "RAN (no expect given)"


def find_hex(build: Path) -> tuple[Path | None, Path | None]:
    hexes = sorted(p for p in build.glob("*.hex") if "with_bootloader" not in p.name)
    elfs = sorted(build.glob("*.elf"))
    bins = sorted(p for p in build.glob("*.bin") if "bootloader" not in p.name)
    return (hexes[0] if hexes else (bins[0] if bins else None)), (elfs[0] if elfs else None)
