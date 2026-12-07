"""Pin and power checks, no compiler or board needed.

check_pins(src, fqbn)            -> warnings about the sketch's pin use
check_wiring(src, fqbn, spec)    -> warnings comparing the sketch with a wiring spec
                                     (the same spec `wiring_steps` draws), plus power
"""
import re

# Per board: digital pins, PWM pins, interrupt pins, pins taken by Serial / I2C,
# and PWM pins that stop working when the Servo library or tone() is used.
_AVR_UNO = {
    "name": "Uno/Nano", "digital": range(0, 20), "pwm": {3, 5, 6, 9, 10, 11},
    "irq": {2, 3}, "serial": {0, 1}, "i2c": {18, 19}, "servo_kills_pwm": {9, 10},
    "tone_kills_pwm": {3, 11},
}
_AVR_MEGA = {
    "name": "Mega 2560", "digital": range(0, 70), "pwm": set(range(2, 14)) | {44, 45, 46},
    "irq": {2, 3, 18, 19, 20, 21}, "serial": {0, 1}, "i2c": {20, 21},
    "servo_kills_pwm": {44, 45, 46}, "tone_kills_pwm": {9, 10},
}
_NANO33 = {  # Nano 33 IoT (SAMD21). Serial is native USB, so D0/D1 stay free.
    "name": "Nano 33 IoT", "digital": range(0, 22), "pwm": {2, 3, 5, 6, 9, 10, 11, 12, 16, 17, 19},
    "irq": {2, 3, 9, 10, 11, 13, 15, 19, 21}, "serial": set(), "i2c": {18, 19},
    "servo_kills_pwm": set(), "tone_kills_pwm": set(),
}


def board_info(fqbn: str) -> dict:
    f = (fqbn or "").lower()
    if "mega" in f:
        return _AVR_MEGA
    if "samd" in f or "nano_33" in f:
        return _NANO33
    return _AVR_UNO


def board_fqbn(board: str) -> str:
    """Board name as written in a wiring spec ('mega', 'elegoo mega', 'uno') -> FQBN, or ''."""
    b = (board or "").lower()
    if "mega" in b:
        return "arduino:avr:mega"
    if "33" in b or "iot" in b:
        return "arduino:samd:nano_33_iot"
    if "uno" in b:
        return "arduino:avr:uno"
    if "nano" in b:
        return "arduino:avr:nano"
    return ""


def _num(p: str, info: dict) -> int | None:
    """'9' -> 9, 'A0' -> 14 on Uno (54 on Mega), anything else -> None."""
    p = str(p).strip()
    if p.isdigit():
        return int(p)
    m = re.fullmatch(r"[Aa](\d+)", p)
    if m:
        first_analog = 54 if info is _AVR_MEGA else 14
        return first_analog + int(m.group(1))
    m = re.fullmatch(r"[Dd](\d+)", p)
    return int(m.group(1)) if m else None


def _label(n: int, info: dict) -> str:
    first_analog = 54 if info is _AVR_MEGA else 14
    return f"A{n - first_analog}" if first_analog <= n < max(info["digital"]) + 1 else str(n)


def _clean(src: str) -> str:
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//.*", "", code)


_PINNY = re.compile(r"pin|led|servo|motor|trig|echo|btn|button|relay|buzz|sensor|^en|_en|^in\d|_in\d", re.I)


def pin_uses(src: str, fqbn: str = "") -> tuple[dict, dict]:
    """Return ({pin_number: set(roles)}, {pin_number: set(constant names)})."""
    info = board_info(fqbn)
    code = _clean(src)
    consts = {}
    for name, val in re.findall(r"(?:const\s+)?(?:int|byte|uint8_t|short|unsigned\s+int|pin_size_t)\s+(\w+)\s*=\s*(\w+)\s*;", code):
        consts[name] = val
    for name, val in re.findall(r"#define\s+(\w+)\s+(\w+)", code):
        consts[name] = val
    names: dict[int, set] = {}
    for name, val in consts.items():
        n = _num(val, info)
        if (n is not None and n in info["digital"] and _PINNY.search(name)
                and not re.search(r"angle|speed|delay|time|baud|max|min|thresh|count|step|duty|interval", name, re.I)):
            names.setdefault(n, set()).add(name)

    def resolve(tok):
        tok = tok.strip()
        return _num(consts.get(tok, tok), info)

    uses: dict[int, set] = {}

    def add(tok, role):
        n = resolve(tok)
        if n is not None:
            uses.setdefault(n, set()).add(role)

    for tok, mode in re.findall(r"pinMode\s*\(\s*(\w+)\s*,\s*(\w+)", code):
        add(tok, "output" if mode == "OUTPUT" else "input")
    for fn, tok in re.findall(r"\b(digitalWrite|digitalRead|analogWrite|analogRead|tone|noTone)\s*\(\s*(\w+)", code):
        add(tok, {"digitalWrite": "output", "digitalRead": "input", "analogWrite": "pwm",
                  "analogRead": "analog", "tone": "tone", "noTone": "tone"}[fn])
    for tok in re.findall(r"\.attach\s*\(\s*(\w+)", code):
        add(tok, "servo")
    for m in re.finditer(r"\bStepper\s+\w+\s*\(\s*\w+\s*((?:,\s*\w+\s*){2,4})\)", code):
        for tok in re.findall(r"\w+", m.group(1)):
            add(tok, "stepper")
    for tok in re.findall(r"attachInterrupt\s*\(\s*digitalPinToInterrupt\s*\(\s*(\w+)", code):
        add(tok, "interrupt")
    return uses, names


def check_pins(src: str, fqbn: str = "") -> list[str]:
    info = board_info(fqbn)
    code = _clean(src)
    uses, names = pin_uses(src, fqbn)
    notes = []
    uses_serial = bool(re.search(r"\bSerial\.(begin|print|println|write|read)", code))
    uses_servo = "Servo.h" in src and ".attach" in code
    uses_tone = bool(re.search(r"\btone\s*\(", code))
    uses_wire = bool(re.search(r"#include\s*<Wire\.h>|\bWire\.begin", code))
    for n, roles in sorted(uses.items()):
        lbl = _label(n, info)
        if n not in info["digital"]:
            notes.append(f"Pin {lbl} does not exist on the {info['name']}.")
            continue
        if len(names.get(n, ())) > 1:
            notes.append(f"Pin {lbl} is given to {len(names[n])} names ({', '.join(sorted(names[n]))}): two parts on one pin?")
        if "input" in roles and ({"output", "pwm", "servo"} & roles):
            notes.append(f"Pin {lbl} is used as an input AND an output.")
        if "servo" in roles and ({"pwm", "output"} & roles):
            notes.append(f"Pin {lbl} drives a servo and is also written with digitalWrite/analogWrite.")
        if "pwm" in roles and n not in info["pwm"]:
            ok = ", ".join(_label(p, info) for p in sorted(info["pwm"]))
            notes.append(f"analogWrite on pin {lbl}, which has no PWM on the {info['name']} (PWM pins: {ok}). It will only switch fully on/off.")
        if "interrupt" in roles and n not in info["irq"]:
            ok = ", ".join(_label(p, info) for p in sorted(info["irq"]))
            notes.append(f"attachInterrupt on pin {lbl}, which can't do interrupts on the {info['name']} (interrupt pins: {ok}).")
        if uses_serial and n in info["serial"]:
            notes.append(f"Pin {lbl} is a Serial (USB) pin: using it breaks uploads and Serial prints.")
        if uses_wire and n in info["i2c"]:
            notes.append(f"Pin {lbl} is an I2C pin and the sketch uses Wire: don't use it for anything else.")
        if uses_servo and "pwm" in roles and n in info["servo_kills_pwm"]:
            notes.append(f"The Servo library turns off PWM on pin {lbl}: analogWrite there won't work. Move it to another PWM pin.")
        if uses_tone and "pwm" in roles and n in info["tone_kills_pwm"]:
            notes.append(f"tone() turns off PWM on pin {lbl} while it plays.")
    return notes


# ---------------------------------------------------------------- wiring spec + power

_POWER_HUNGRY = {"servo": 700, "motor": 1000}  # rough stall/start current in mA
_PASSIVE = {"dip", "power", "resistor", "battery9v", "laptop"}


def _wires(spec: dict) -> list[tuple[str, str]]:
    out = []
    for st in spec.get("steps", []):
        for w in st.get("wires", []):
            if len(w) >= 2:
                out.append((str(w[0]), str(w[1])))
    return out


def _rail(end: str) -> str | None:
    m = re.fullmatch(r"([+-])(top|bot)(?::\d+)?", end)
    return m.group(1) + m.group(2) if m else None


def spec_pins(spec: dict, fqbn: str = "") -> set[int]:
    info = board_info(fqbn or spec.get("board", ""))
    pins = set()
    for a, b in _wires(spec):
        for e in (a, b):
            m = re.fullmatch(r"pin:(\w+)", e)
            if m and m.group(1).upper() not in ("GND", "5V", "3V3", "VIN", "AREF", "RST"):
                n = _num(m.group(1), info)
                if n is not None:
                    pins.add(n)
    return pins


def check_power(spec: dict) -> list[str]:
    """Servo/motor powered from the board's 5V pin, motor straight on a signal pin,
    or no shared ground between the board and a separate supply."""
    parts = {p.get("id"): p for p in spec.get("parts", [])}
    wires = _wires(spec)
    notes = []
    fed_by_board = set()   # rails fed from the board's 5V/3V3 pin
    fed_by_module = set()
    for a, b in wires:
        for x, y in ((a, b), (b, a)):
            r = _rail(y)
            if r and r.startswith("+") and x in ("pin:5V", "pin:3V3", "pin:VIN"):
                fed_by_board.add(r)
    if any(p.get("type") == "power" for p in parts.values()):
        fed_by_module = {"+top", "+bot"} - fed_by_board
    for pid, p in parts.items():
        kind = p.get("type")
        if kind not in _POWER_HUNGRY:
            continue
        label = p.get("label") or pid
        for a, b in wires:
            for x, y in ((a, b), (b, a)):
                if not x.startswith(f"{pid}."):
                    continue
                if y in ("pin:5V", "pin:3V3") or _rail(y) in fed_by_board:
                    notes.append(f"POWER: {label} gets power from the board's 5V pin. A {kind} can pull "
                                 f"~{_POWER_HUNGRY[kind]} mA, more than the board's 5V pin should give; it can reset "
                                 f"the board or get hot. Power it from the power module / battery instead.")
                elif kind == "motor" and re.fullmatch(r"pin:\d+", y):
                    notes.append(f"POWER: {label} is wired straight to board {y}. A pin gives ~20 mA; "
                                 f"a motor needs a driver chip (L293D) or transistor in between.")
    has_other_supply = bool(fed_by_module) or any(p.get("type") == "battery9v" for p in parts.values())
    if has_other_supply:
        board_gnd_rails = {_rail(y) for a, b in wires for x, y in ((a, b), (b, a)) if x == "pin:GND" and _rail(y)}
        if not board_gnd_rails:
            notes.append("POWER: no wire from a board GND pin to the breadboard - rail. With a separate "
                         "supply the board and the parts must share ground, or signals won't work.")
    seen, uniq = set(), []
    for n in notes:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def check_wiring(src: str, fqbn: str, spec: dict) -> list[str]:
    """Sketch pins vs wiring spec pins, plus power checks."""
    info = board_info(fqbn or spec.get("board", ""))
    code_pins = set(pin_uses(src, fqbn)[0])
    wired = spec_pins(spec, fqbn)
    notes = []
    builtin = {13}
    for n in sorted(code_pins - wired - builtin):
        notes.append(f"WIRING: the sketch uses pin {_label(n, info)} but nothing is wired to it in the wiring spec.")
    for n in sorted(wired - code_pins):
        notes.append(f"WIRING: pin {_label(n, info)} is wired but the sketch never uses it (wrong pin number?).")
    return notes + check_power(spec)


# ---------------------------------------------------------------- pin conflict checker (v0.11)

_SUPPLY = ("GND", "5V", "3V3", "3.3V", "VIN", "AREF", "RST", "RESET", "IOREF")


def board_pin_ends(spec: dict, fqbn: str = "") -> dict[int, list[str]]:
    """{board pin number: [what each wire on it goes to]} from a wiring spec."""
    info = board_info(fqbn or spec.get("board", ""))
    out: dict[int, list[str]] = {}
    for a, b in _wires(spec):
        for x, y in ((a, b), (b, a)):
            m = re.fullmatch(r"pin:(\w+)", x)
            if not m or m.group(1).upper().split(".")[0] in _SUPPLY:
                continue
            n = _num(m.group(1), info)
            if n is not None:
                out.setdefault(n, []).append(y)
    return out


def _owner(end: str) -> str:
    """'servo.SIG' -> 'servo'; holes, rails and other board pins stay as they are."""
    if end.startswith("pin:"):
        return end
    return end.split(".")[0] if "." in end else end


def check_wiring_conflicts(spec: dict, fqbn: str = "") -> list[str]:
    """Board pins wired to two different parts, pins the board doesn't have,
    and parts marked as needing PWM on a pin without PWM."""
    info = board_info(fqbn or spec.get("board", ""))
    parts = {p.get("id"): p for p in spec.get("parts", [])}
    notes = []
    for n, ends in sorted(board_pin_ends(spec, fqbn).items()):
        lbl = _label(n, info)
        if n not in info["digital"]:
            notes.append(f"CONFLICT: the wiring uses pin {lbl}, which the {info['name']} does not have.")
            continue
        owners = sorted({_owner(e) for e in ends if "." in e and not e.startswith("pin:")})
        if len(owners) > 1:
            names = ", ".join(parts.get(o, {}).get("label") or o for o in owners)
            notes.append(f"CONFLICT: pin {lbl} is wired to {len(owners)} parts ({names}). One signal pin can only drive one part.")
        for o in owners:
            p = parts.get(o, {})
            if (p.get("pwm") or p.get("type") == "motor") and n not in info["pwm"]:
                ok = ", ".join(_label(q, info) for q in sorted(info["pwm"]))
                notes.append(f"CONFLICT: {p.get('label') or o} needs PWM (speed/brightness) but is on pin {lbl}, "
                             f"which has no PWM on the {info['name']}. PWM pins: {ok}.")
    return notes


def pin_table(src: str, fqbn: str, spec: dict | None = None) -> list[str]:
    """One line per pin: what the sketch does with it, its names, what it is wired to."""
    info = board_info(fqbn or (spec or {}).get("board", ""))
    uses, names = pin_uses(src, fqbn) if src else ({}, {})
    wired = board_pin_ends(spec, fqbn) if spec else {}
    rows = []
    for n in sorted(set(uses) | set(wired) | set(names)):
        caps = [c for c, s in (("PWM", info["pwm"]), ("IRQ", info["irq"])) if n in s]
        bits = [f"pin {_label(n, info):>3}" + (f" [{','.join(caps)}]" if caps else "")]
        if n in uses:
            bits.append("code: " + "+".join(sorted(uses[n])))
        if n in names:
            bits.append("name: " + ", ".join(sorted(names[n])))
        if n in wired:
            bits.append("wired to: " + ", ".join(wired[n]))
        rows.append("  ".join(bits))
    return rows
