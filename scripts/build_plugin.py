"""Build dist/arduino.plugin (the zip you upload in the Claude app's plugin settings).

    python scripts/build_plugin.py
"""
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ["arduino_mcp.py", "wiring3d.py", "pins.py", "snippets.py", "ros2_tools.py",
         "serial_log.py", "scaffold.py", "codeindex.py", "plotter.py", "wokwi.py", "libfinder.py",
         "calibrate.py", "sizereport.py", "falstad.py", "spice.py", "requirements.txt", "README.md", "LICENSE",
         ".mcp.json", ".gitignore", "vscode-mcp.example.json"]
DIRS = [".claude-plugin", "skills", "examples", "ros2", "ide-extension"]


def main() -> int:
    version = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    out = ROOT / "dist" / "arduino.plugin"
    out.parent.mkdir(exist_ok=True)
    paths = [ROOT / f for f in FILES]
    for d in DIRS:
        paths += sorted(p for p in (ROOT / d).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:  # same bytes on every PC: fixed date, mode and line endings
            data = p.read_bytes()
            if p.suffix.lower() not in (".png", ".jpg", ".gif", ".ico", ".zip", ".plugin"):
                data = data.replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo(p.relative_to(ROOT).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr = zipfile.ZIP_STORED, 0o644 << 16  # no zlib: same bytes everywhere
            z.writestr(info, data)
    print(f"built {out.relative_to(ROOT)} v{version} ({len(paths)} files, {out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
