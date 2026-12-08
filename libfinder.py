"""Library finder: which libraries a sketch needs, which are missing, and pinning
their versions in sketch.yaml (an arduino-cli build profile) + libraries.lock.

Pure text functions; arduino_mcp.py runs arduino-cli and passes the JSON in.
"""
import json
import re
from pathlib import Path

BUILTIN = {"Wire", "SPI", "EEPROM", "SoftwareSerial", "HID", "Keyboard", "Mouse", "Arduino",
           "avr/pgmspace", "avr/interrupt", "avr/io", "util/delay", "math", "stdio", "stdlib", "string"}
PROFILE = "pinned"

# Headers whose Library Manager name doesn't match them (and whose index entry may not list
# the header). Checked first, so <DHT.h> gets "DHT sensor library", not DHTlib.
KNOWN = {
    "DHT": "DHT sensor library", "DHT_U": "DHT sensor library",
    "Adafruit_Sensor": "Adafruit Unified Sensor", "LiquidCrystal_I2C": "LiquidCrystal I2C",
    "Adafruit_NeoPixel": "Adafruit NeoPixel", "Adafruit_GFX": "Adafruit GFX Library",
    "Adafruit_SSD1306": "Adafruit SSD1306", "Adafruit_BMP280": "Adafruit BMP280 Library",
    "Adafruit_BME280": "Adafruit BME280 Library", "Adafruit_MPU6050": "Adafruit MPU6050",
    "Adafruit_PWMServoDriver": "Adafruit PWM Servo Driver Library",
    "DallasTemperature": "DallasTemperature", "OneWire": "OneWire", "IRremote": "IRremote",
    "MFRC522": "MFRC522", "RTClib": "RTClib", "Keypad": "Keypad", "AccelStepper": "AccelStepper",
    "TM1637Display": "TM1637", "U8g2lib": "U8g2", "U8x8lib": "U8g2", "FastLED": "FastLED",
    "ArduinoJson": "ArduinoJson", "PubSubClient": "PubSubClient", "HX711": "HX711 Arduino Library",
    "NewPing": "NewPing", "LedControl": "LedControl", "TinyGPSPlus": "TinyGPSPlus",
    "ArduinoMotorCarrier": "ArduinoMotorCarrier", "Arduino_LSM6DS3": "Arduino_LSM6DS3",
    "WiFiNINA": "WiFiNINA", "Stepper": "Stepper", "LiquidCrystal": "LiquidCrystal", "SD": "SD",
}


def _json(out: str):
    i = min([j for j in (out.find("{"), out.find("[")) if j >= 0], default=-1)
    return json.loads(out[i:]) if i >= 0 else {}


def headers(src: str) -> list[str]:
    """Library headers a sketch #includes with <...> (not its own "quoted" files)."""
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//.*", "", code)
    return sorted({h for h in re.findall(r"#include\s*<([\w./-]+?)\.h>", code) if h not in BUILTIN})


def parse_search(out: str) -> list[dict]:
    """`arduino-cli lib search --format json` -> [{name, version, sentence, includes}]."""
    data = _json(out)
    libs = data.get("libraries", []) if isinstance(data, dict) else data
    found = []
    for lib in libs or []:
        rel = lib.get("latest") or {}
        releases = lib.get("releases") or {}
        if not rel and releases:  # newest release
            ver = sorted(releases, key=lambda v: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", v)])[-1]
            rel = releases[ver] | {"version": ver}
        found.append({"name": lib.get("name", ""), "version": rel.get("version", ""),
                      "sentence": (rel.get("sentence") or "").strip(),
                      "includes": rel.get("provides_includes") or [],
                      "versions": len(releases) or (1 if rel else 0)})
    return found


def parse_installed(out: str) -> dict[str, dict]:
    """`arduino-cli lib list --format json` -> {name: {version, includes}}."""
    data = _json(out)
    libs = data.get("installed_libraries", []) if isinstance(data, dict) else data
    res = {}
    for e in libs or []:
        lib = e.get("library", e)
        res[lib.get("name", "")] = {"version": lib.get("version", ""),
                                    "includes": lib.get("provides_includes") or []}
    return res


def _key(s: str) -> str:
    return re.sub(r"[\s_.-]", "", s).lower()


def installed_for(header: str, installed: dict) -> str:
    """Name of the installed library that provides <header.h>, or ''."""
    for name, info in installed.items():
        if f"{header}.h" in info["includes"]:
            return name
    norm = {_key(n): n for n in installed}
    return norm.get(_key(header.split("/")[-1]), "")


def best_match(header: str, results: list[dict]) -> dict | None:
    """Pick the Library Manager entry for <header.h>: a known name first, then one that lists
    the header, preferring a name that equals the header; then a name whose first word is the
    header (case as written: 'DHT sensor library' for DHT, not 'DHTlib')."""
    base = header.split("/")[-1]
    h = f"{base}.h"
    if base in KNOWN:
        want = KNOWN[base]
        return next((r for r in results if r["name"] == want), {"name": want, "version": "", "includes": []})
    providing = [r for r in results if h in r["includes"]]
    for pool in (providing, results):
        for r in pool:
            if _key(r["name"]) == _key(base):
                return r
    if len(providing) == 1:
        return providing[0]
    first = [r for r in results if re.split(r"[\s_-]+", r["name"].strip())[0] == base]
    return first[0] if len(first) == 1 else None


def rank(header: str, results: list[dict]) -> list[dict]:
    """Search results most likely to be the library for <header.h> first (for asking the user)."""
    k = _key(header)
    return sorted(results, key=lambda r: (k not in _key(r["name"]), f"{header}.h" not in r["includes"],
                                          len(r["name"])))


def fmt_search(results: list[dict], limit: int = 8) -> str:
    if not results:
        return "No library found."
    lines = []
    for r in results[:limit]:
        inc = f" <{', '.join(r['includes'][:3])}>" if r["includes"] else ""
        lines.append(f"- {r['name']} {r['version']}{inc}: {r['sentence'][:90]}")
    more = len(results) - limit
    return "\n".join(lines) + (f"\n(+{more} more, search with more words)" if more > 0 else "")


def write_profile(sketch_dir: Path, fqbn: str, platform: str, platform_ver: str,
                  libs: list[tuple[str, str]], profile: str = PROFILE) -> Path:
    """Put a build profile with exact versions into sketch.yaml, keeping every
    other line (default_fqbn, default_port, other profiles). Build with it:
    arduino-cli compile --profile pinned"""
    yml = sketch_dir / "sketch.yaml"
    lines = yml.read_text(encoding="utf-8").splitlines() if yml.exists() else []
    block = [f"  {profile}:", f"    fqbn: {fqbn}"]
    if platform:
        block += ["    platforms:", f"      - platform: {platform}" + (f" ({platform_ver})" if platform_ver else "")]
    if libs:
        block += ["    libraries:"] + [f"      - {n} ({v})" for n, v in libs]
    # drop the old copy of this profile (its indented block)
    out, skip, in_profiles = [], False, False
    for ln in lines:
        if re.match(r"^\S", ln):
            in_profiles = ln.startswith("profiles:")
            skip = False
        if in_profiles and re.match(rf"^  {re.escape(profile)}:\s*$", ln):
            skip = True
            continue
        if skip and (ln.startswith("    ") or not ln.strip()):
            continue
        skip = False
        out.append(ln)
    if any(l.startswith("profiles:") for l in out):
        i = next(i for i, l in enumerate(out) if l.startswith("profiles:"))
        out[i + 1:i + 1] = block
    else:
        if out and out[-1].strip():
            out.append("")
        out += ["profiles:"] + block
    yml.write_text("\n".join(out) + "\n", encoding="utf-8")
    return yml


def read_profile(sketch_dir: Path, profile: str = PROFILE) -> list[str]:
    """Library pins in sketch.yaml's profile, as Name@version."""
    yml = sketch_dir / "sketch.yaml"
    if not yml.exists():
        return []
    txt = yml.read_text(encoding="utf-8")
    m = re.search(rf"^  {re.escape(profile)}:\s*\n((?:    .*\n?|\s*\n)*)", txt, re.M)
    if not m:
        return []
    libs = re.search(r"^    libraries:\s*\n((?:      - .*\n?)*)", m.group(1), re.M)
    return [f"{n.strip()}@{v}" for n, v in re.findall(r"- (.+?) \(([^)]+)\)", libs.group(1))] if libs else []
