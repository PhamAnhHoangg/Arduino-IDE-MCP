"""
Falstad circuit export: turn a project's wiring.json (or a simple parts list) into a
circuit for the Falstad / CircuitJS simulator (falstad.com/circuit), where you can watch
the current flow as moving dots.

build(circuit=[...]) or build(spec=wiring_json_dict, sketch_src="...") -> Result with
  .text   the circuit in Falstad's text format (File > Import From Text)
  .url    a falstad.com link that opens the circuit directly
  .notes  what was simplified or left out

Simple parts list (circuit=):
  {"type": "battery", "a": "VCC", "b": "GND", "value": 9}
  {"type": "resistor", "a": "VCC", "b": "LED1", "value": "220"}
  {"type": "led", "a": "LED1", "b": "GND", "color": "red"}
a/b are net names: ends with the same name are joined. "GND" is ground.
a is the + side (anode, + of a source). Types: resistor, capacitor, inductor, led, diode,
switch (closed=True/False), button, lamp, motor, battery/dc, ac (value V, hz), square (value V,
hz, duty), pin (an Arduino output: a only, value "high" | "low" | "pwm:128" | "blink"), wire.

How the drawing works: every part stands upright in its own cell, and each end carries a
labelled node with its net name; Falstad joins nodes with the same label. GND ends get a
ground symbol.
"""

import re
import urllib.parse
from dataclasses import dataclass, field

SITE = "https://www.falstad.com/circuit/circuitjs.html"
HEADER = "$ 1 0.000005 10.20027730826997 50 5 43 5e-11"   # flag 1 = show current dots

LED_RGB = {"red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0),
           "white": (1, 1, 1), "orange": (1, 0.5, 0), "purple": (0.6, 0, 1), "pink": (1, 0.4, 0.7)}
SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
PWM_HZ = 490
CELL_W, CELL_H, PER_ROW = 176, 224, 6

# L293D pin roles: (enable, input, output) for each of the 4 half bridges
L293D = [(1, 2, 3), (1, 7, 6), (9, 10, 11), (9, 15, 14)]
L293D_VS, L293D_GND = 8, (4, 5, 12, 13)
TERM_ALIAS = {"BROWN": "GND", "-": "GND", "RED": "V+", "+": "V+", "VCC": "V+", "ORANGE": "SIG",
              "YELLOW": "SIG", "S": "SIG"}


@dataclass
class Result:
    text: str
    url: str
    notes: list = field(default_factory=list)
    parts: int = 0


def value(v, default: float) -> float:
    """'4.7k' -> 4700, '10uF' -> 1e-05, '220R' -> 220, 9 -> 9."""
    if v is None or v == "":
        return default
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*([-+]?\d*\.?\d+(?:e[-+]?\d+)?)\s*([pnuµmkKMG]?)\s*(ohm|Ω|R|F|H|V|A|Hz)?\s*", str(v), re.I)
    if not m:
        raise ValueError(f"can't read the value '{v}' (try 220, 4.7k, 10uF, 9V)")
    num, pre = float(m.group(1)), m.group(2)
    return num * SI.get(pre, 1)


def _fmt(x: float) -> str:
    return f"{x:.6g}"


def _src_args(kind: str, volts: float, hz: float = 0, duty: float = 0.5) -> str:
    """waveform frequency maxVoltage bias phase duty, as Falstad's v/R elements read them."""
    if kind == "dc":
        return f"0 40 {_fmt(volts)} 0 0 0.5"
    if kind == "ac":
        return f"1 {_fmt(hz or 50)} {_fmt(volts)} 0 0 0.5"
    # square between 0 and volts: bias = volts/2, swing = volts/2
    return f"2 {_fmt(hz or 1)} {_fmt(volts / 2)} {_fmt(volts / 2)} 0 {_fmt(duty)}"


def pin_state(state) -> tuple[str, float, float]:
    """'high' -> ('dc', 5); 'pwm:64' -> ('square', 490 Hz, 25 %); 'blink' -> 1 Hz square."""
    s = str(state).strip().lower()
    if s in ("high", "1", "on", "true"):
        return "dc", 0, 0.5
    if s in ("low", "0", "off", "false"):
        return "low", 0, 0
    if s.startswith("pwm"):
        n = float(re.sub(r"[^\d.]", "", s.split(":", 1)[-1]) or 128)
        return "square", PWM_HZ, max(0.0, min(1.0, n / 255))
    if s == "servo":
        return "square", 50, 0.075
    if s.startswith("blink"):
        hz = float(re.sub(r"[^\d.]", "", s.split(":", 1)[-1]) or 1) if ":" in s else 1
        return "square", hz, 0.5
    raise ValueError(f"pin state '{state}' must be high, low, pwm:0-255 or blink")


# ------------------------------------------------------------------ drawing

class Sheet:
    def __init__(self, title: str):
        self.lines = [HEADER]
        self.cell = 0
        self.title = title
        if title:
            self.lines.append(f"x 32 40 400 40 0 20 {self._label(title)}")

    @staticmethod
    def _label(s: str) -> str:
        return re.sub(r"\s+", " ", str(s)).strip() or "?"

    def _xy(self):
        r, c = divmod(self.cell, PER_ROW)
        self.cell += 1
        return 96 + c * CELL_W, 128 + r * CELL_H

    def _end(self, x, y, net, down: bool):
        """Label or ground symbol on a part's end at (x, y), pointing up or down."""
        dy = 32 if down else -32
        if net == "GND":
            if down:
                self.lines.append(f"g {x} {y} {x} {y + 32} 0 0")
            else:   # ground on the top end: short wire down-left, then the symbol
                self.lines.append(f"w {x} {y} {x - 32} {y} 0")
                self.lines.append(f"g {x - 32} {y} {x - 32} {y + 32} 0 0")
        else:
            self.lines.append(f"207 {x} {y} {x} {y + dy} 0 {self._label(net)}")

    def two(self, code: str, a: str, b: str, args: str = "", caption: str = ""):
        """Two-ended part, a on top (anode / + side), b at the bottom."""
        x, y = self._xy()
        y2 = y + 96
        self.lines.append(f"{code} {x} {y} {x} {y2} 0 {args}".rstrip())
        self._end(x, y, a, down=False)
        self._end(x, y2, b, down=True)
        if caption:
            self.lines.append(f"x {x - 56} {y2 + 64} {x + 56} {y2 + 64} 0 12 {self._label(caption)}")

    def source(self, a: str, b: str, args: str, caption: str = ""):
        """Voltage source: + on net a (top). Falstad's second point is the + end."""
        x, y = self._xy()
        y2 = y + 96
        self.lines.append(f"v {x} {y2} {x} {y} 0 {args}")
        self._end(x, y, a, down=False)
        self._end(x, y2, b, down=True)
        if caption:
            self.lines.append(f"x {x - 56} {y2 + 64} {x + 56} {y2 + 64} 0 12 {self._label(caption)}")

    def rail(self, net: str, args: str, caption: str = ""):
        """One-ended source (an Arduino pin or supply pin) feeding net."""
        x, y = self._xy()
        y2 = y + 96
        self.lines.append(f"R {x} {y2} {x} {y + 32} 0 {args}")
        self._end(x, y2, net, down=True)
        if caption:
            self.lines.append(f"x {x - 56} {y2 + 64} {x + 56} {y2 + 64} 0 12 {self._label(caption)}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def link(text: str) -> str:
    return SITE + "?cct=" + urllib.parse.quote(text, safe="")


# ------------------------------------------------------------------ simple parts list

def from_list(circuit: list, title: str = "") -> Result:
    sh = Sheet(title)
    notes = []
    for i, p in enumerate(circuit):
        t = str(p.get("type", "")).lower()
        a, b = str(p.get("a", "")).strip(), str(p.get("b", "GND")).strip() or "GND"
        a = "GND" if a.upper() == "GND" else a
        b = "GND" if b.upper() == "GND" else b
        cap = p.get("label", "")
        if not a:
            raise ValueError(f"part {i + 1} ({t or '?'}) needs 'a' (the net its first end goes to)")
        if t in ("resistor", "r"):
            sh.two("r", a, b, _fmt(value(p.get("value"), 1000)), cap or f"{p.get('value', '1k')} ohm")
        elif t in ("capacitor", "c"):
            sh.two("c", a, b, f"{_fmt(value(p.get('value'), 1e-5))} 0", cap)
        elif t in ("inductor", "l"):
            sh.two("l", a, b, f"{_fmt(value(p.get('value'), 1e-3))} 0", cap)
        elif t == "led":
            rgb = LED_RGB.get(str(p.get("color", "red")).lower(), (1, 0, 0))
            sh.two("162", a, b, " ".join(_fmt(c) for c in rgb) + " 0.01", cap or f"{p.get('color', 'red')} LED")
        elif t == "diode":
            sh.two("d", a, b, "", cap)
        elif t in ("switch", "button"):
            closed = bool(p.get("closed", t == "switch"))
            sh.two("s", a, b, f"{0 if closed else 1} {'true' if t == 'button' else 'false'}", cap or t)
        elif t == "lamp":
            sh.two("181", a, b, f"300 {_fmt(value(p.get('watts'), 1))} {_fmt(value(p.get('value'), 5))} 0.4 0.4", cap or "lamp")
        elif t == "motor":
            ohm = _fmt(value(p.get("value"), 8))
            sh.two("415", a, b, f"0.05 {ohm} 0.05 0.05 0.0005 0.0005 1 0", cap or "DC motor")
        elif t == "wire":
            sh.two("w", a, b, "", cap)
        elif t in ("battery", "dc", "source"):
            v = value(p.get("value"), 9)
            sh.source(a, b, _src_args("dc", v), cap or f"{_fmt(v)} V")
        elif t == "ac":
            v = value(p.get("value"), 5)
            sh.source(a, b, _src_args("ac", v, value(p.get("hz"), 50)), cap or f"{_fmt(v)} V AC")
        elif t == "square":
            v = value(p.get("value"), 5)
            sh.source(a, b, _src_args("square", v, value(p.get("hz"), 1), float(p.get("duty", 0.5))), cap)
        elif t == "pin":
            kind, hz, duty = pin_state(p.get("value", "high"))
            volts = value(p.get("volts"), 5)
            if kind == "low":
                sh.rail(a, _src_args("dc", 0), cap or "pin LOW")
            else:
                sh.rail(a, _src_args(kind, volts, hz, duty), cap or f"pin {p.get('value', 'high')}")
        else:
            raise ValueError(f"part {i + 1}: unknown type '{t}'. Use resistor, capacitor, inductor, led, diode, "
                             "switch, button, lamp, motor, battery, ac, square, pin or wire.")
    text = sh.text()
    return Result(text, link(text), notes, len(circuit))


# ------------------------------------------------------------------ wiring.json

class _Nets:
    def __init__(self):
        self.up = {}

    def find(self, a):
        self.up.setdefault(a, a)
        while self.up[a] != a:
            self.up[a] = self.up[self.up[a]]
            a = self.up[a]
        return a

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.up[rb] = ra


def _board_pin(p: str) -> str:
    u = p.strip().upper()
    if u.startswith("GND"):
        return "GND"
    if u in ("5V", "+5V"):
        return "5V"
    if u in ("3V3", "3.3V"):
        return "3V3"
    if u in ("VIN",):
        return "VIN"
    if re.fullmatch(r"A\d+", u):
        return u
    return "D" + u.lstrip("D")


def sketch_pins(src: str) -> tuple[dict, set]:
    """Guess each pin's state from the sketch: HIGH if it is ever written HIGH, PWM at its strongest.
    Returns ({'D10': 'pwm:128', 'D9': 'high'}, {input pins})."""
    if not src:
        return {}, set()
    src = re.sub(r"//[^\n]*|/\*.*?\*/", "", src, flags=re.S)
    names = {m.group(1): m.group(2) for m in re.finditer(
        r"(?:#define\s+(\w+)\s+(A?\d+)\b)", src)}
    names.update({m.group(1): m.group(2) for m in re.finditer(
        r"\b(?:const\s+)?(?:int|byte|uint8_t|short|long|unsigned\s+int)\s+(\w+)\s*=\s*(A?\d+)\s*;", src)})

    def pin(tok):
        tok = tok.strip()
        tok = names.get(tok, tok)
        return _board_pin(tok) if re.fullmatch(r"A?\d+", tok) else None

    states, inputs, pwm = {}, set(), {}
    for m in re.finditer(r"pinMode\s*\(\s*(\w+)\s*,\s*(INPUT\w*)\s*\)", src):
        if pin(m.group(1)):
            inputs.add(pin(m.group(1)))
    for m in re.finditer(r"(?:analogRead|digitalRead)\s*\(\s*(\w+)\s*\)", src):   # read = input
        if pin(m.group(1)):
            inputs.add(pin(m.group(1)))
    for m in re.finditer(r"\.attach\s*\(\s*(\w+)", src):     # Servo: 50 Hz pulses, ~1.5 ms
        if pin(m.group(1)):
            states.setdefault(pin(m.group(1)), "servo")
    for m in re.finditer(r"(digitalWrite|analogWrite)\s*\(\s*(\w+)\s*,\s*([^;]+?)\s*\)\s*;", src):
        p = pin(m.group(2))
        if not p:
            continue
        val = m.group(3).strip()
        if m.group(1) == "analogWrite":   # the strongest speed/brightness the sketch uses
            n = int(names.get(val, val)) if str(names.get(val, val)).isdigit() else 200
            pwm[p] = max(pwm.get(p, 0), n)
        elif states.get(p) != "high":   # written HIGH anywhere: show the switched-on state
            states[p] = "low" if val in ("LOW", "0", "false") else "high"
    for p, n in pwm.items():
        states[p] = "high" if n >= 255 else f"pwm:{n}"
    return states, inputs


def from_wiring(spec: dict, sketch_src: str = "", pins: dict | None = None, title: str = "",
                sheet=None) -> Result:
    """sheet: another drawing with the same two/source/rail methods (spice.Sheet uses this)."""
    parts = {p.get("id"): p for p in spec.get("parts", [])}
    nets = _Nets()
    notes = []

    def node(end: str) -> str | None:
        s = str(end).strip()
        m = re.fullmatch(r"([a-jA-J])(\d+)", s)
        if m:
            return f"col{int(m.group(2))}{'top' if m.group(1).lower() <= 'e' else 'bot'}"
        m = re.fullmatch(r"([+-])\s*(top|bot|bottom)(?::\d+)?", s, re.I)
        if m:
            return m.group(1) + ("top" if m.group(2).lower() == "top" else "bot")
        m = re.fullmatch(r"(?:pin|board):(.+)", s, re.I)
        if m:
            return "pin:" + _board_pin(m.group(1))
        if s.lower() == "usb" or s.lower().endswith(".usb"):
            return None
        if "." in s:
            pid, t = s.split(".", 1)
            part = parts.get(pid, {})
            if part.get("type") == "dip" and t.isdigit():
                n, c, k = int(part.get("pins", 8)), int(part.get("col", 10)), int(t)
                return f"col{c + k - 1}bot" if k <= n // 2 else f"col{c + n - k}top"
            if part.get("type") == "power" and t.lower().startswith("jack"):
                return None
            return f"{pid}.{TERM_ALIAS.get(t.upper(), t)}" if part.get("type") == "servo" else f"{pid}.{t}"
        return s

    for p in parts.values():          # parts that sit in holes
        if p.get("type") in ("dip",):
            n, c = int(p.get("pins", 8)), int(p.get("col", 10))
            for k in range(1, n + 1):
                nets.find(node(f"{p['id']}.{k}"))
    for st in spec.get("steps", []):
        for w in st.get("wires", []):
            if len(w) >= 2:
                a, b = node(w[0]), node(w[1])
                if a and b:
                    nets.join(a, b)
    for p in parts.values():
        for k in ("a", "b", "k"):
            if p.get(k):
                nets.find(node(p[k]))

    # supplies: power module drives the + rails at 5 V over the - rails (tied to GND)
    has_module = any(p.get("type") == "power" for p in parts.values())
    if has_module:
        nets.join("-top", "pin:GND")
        nets.join("-bot", "pin:GND")
    nets.find("pin:GND")
    gnd = nets.find("pin:GND")

    # readable names
    def score(e):
        if e.startswith("pin:"):
            return 0
        if re.fullmatch(r"[+-](top|bot)", e):
            return 0.5
        if e.startswith("col"):
            return 4
        return 1
    groups = {}
    for e in list(nets.up):
        groups.setdefault(nets.find(e), []).append(e)
    name = {}
    used = set()
    for root, ends in groups.items():
        if root == gnd:
            nm = "GND"
        else:
            best = sorted(ends, key=lambda e: (score(e), e))[0]
            nm = best[4:] if best.startswith("pin:") else best.replace("+top", "5V_rail_top").replace("+bot", "5V_rail_bottom")
            if best.startswith("col"):
                nm = "row" + best[3:]
            for p in parts.values():
                if p.get("type") == "dip":
                    lab = re.sub(r"\W+", "", p.get("label", p["id"]))
                    for k in range(1, int(p.get("pins", 8)) + 1):
                        if nets.find(node(f"{p['id']}.{k}")) == root and score(best) >= 4:
                            nm = f"{lab}_pin{k}"
                            break
            base, i = nm, 2
            while nm in used:
                nm, i = f"{base}_{i}", i + 1
        used.add(nm)
        name[root] = nm

    def net(end) -> str:
        n = node(end)
        return name[nets.find(n)] if n else "GND"

    def net_of(key) -> str:
        return name[nets.find(key)]

    sh = sheet or Sheet(title or spec.get("title", "Circuit"))
    count = 0
    supply_v = {}

    if has_module:
        for rail, lab in (("+top", "top"), ("+bot", "bottom")):
            if rail in nets.up:
                sh.source(net_of(rail), "GND", _src_args("dc", 5), f"power module 5V ({lab} rail)")
                supply_v[nets.find(rail)] = 5
                count += 1

    # board pins that are wired: supply pins and outputs
    states, inputs = sketch_pins(sketch_src)
    states.update({_board_pin(k): v for k, v in (pins or {}).items()})
    board_pins = sorted({e[4:] for e in nets.up if e.startswith("pin:")} - {"GND"})
    for p in board_pins:
        root = nets.find("pin:" + p)
        if p in ("5V", "3V3"):
            v = 5 if p == "5V" else 3.3
            if root in supply_v:
                notes.append(f"Board {p} is tied to a rail that the power module also drives; shown as one supply.")
                continue
            sh.rail(net_of("pin:" + p), _src_args("dc", v), f"board {p} pin")
            supply_v[root] = v
            count += 1
            continue
        if p == "VIN" or p in inputs:
            if p in inputs:
                notes.append(f"Pin {p} is an INPUT in the sketch, so it is not drawn as a source.")
            continue
        kind, hz, duty = pin_state(states.get(p, "high"))
        if kind == "low":
            sh.rail(net_of("pin:" + p), _src_args("dc", 0), f"pin {p} LOW")
        else:
            sh.rail(net_of("pin:" + p), _src_args(kind, 5, hz, duty), f"pin {p} {states.get(p, 'high')}")
        count += 1
        if p not in states:
            notes.append(f"Pin {p}: the sketch doesn't set it, so it is shown HIGH. Pass pins={{'{p}': 'low'}} to change it.")

    def level(root) -> tuple[str, float, float]:
        """What drives this net: a board pin state, or ('dc', 0) if nothing."""
        for e, r in nets.up.items():
            if e.startswith("pin:") and nets.find(e) == root:
                p = e[4:]
                if p in ("5V", "3V3"):
                    return "dc", 0, 0.5
                if p == "GND":
                    return "low", 0, 0
                return pin_state(states.get(p, "high"))
        if root in supply_v:
            return "dc", 0, 0.5
        return "low", 0, 0

    for p in parts.values():
        t, pid = p.get("type", "generic"), p.get("id")
        lab = p.get("label", "")
        try:
            if t == "resistor":
                sh.two("r", net(p["a"]), net(p["b"]), _fmt(value(p.get("ohms", p.get("value")), 220)),
                       lab or f"{p.get('ohms', p.get('value', 220))} ohm")
            elif t == "led":
                rgb = LED_RGB.get(str(p.get("color", "red")).lower(), (1, 0, 0))
                sh.two("162", net(p["a"]), net(p.get("k") or p.get("b")), " ".join(_fmt(c) for c in rgb) + " 0.01",
                       lab or f"{p.get('color', 'red')} LED")
            elif t == "motor":
                if f"{pid}.1" not in nets.up and f"{pid}.2" not in nets.up:
                    continue
                sh.two("415", net(f"{pid}.1"), net(f"{pid}.2"), "0.05 8 0.05 0.05 0.0005 0.0005 1 0", lab or "DC motor")
            elif t == "servo":
                if f"{pid}.V+" in nets.up:
                    sh.two("r", net(f"{pid}.V+"), net(f"{pid}.GND"), "50", (lab or "servo") + " motor load")
                    count += 1
                if f"{pid}.SIG" in nets.up:
                    sh.two("r", net(f"{pid}.SIG"), net(f"{pid}.GND"), "10000", (lab or "servo") + " signal in")
                notes.append(f"{lab or pid}: a servo has its own control chip; shown as a 50 ohm motor load "
                             "plus a 10k signal input, so you see the current it pulls, not the horn moving.")
            elif t == "battery9v":
                plus, minus = f"{pid}.+", f"{pid}.-"
                if plus in nets.up or minus in nets.up:
                    if nets.find(plus) not in supply_v:
                        sh.source(net(plus), net(minus), _src_args("dc", 9), "9V battery")
                        supply_v[nets.find(plus)] = 9
                    else:
                        continue
                else:
                    if has_module:
                        notes.append("The 9V battery feeds the power module; the module is shown as a 5V source.")
                    continue
            elif t == "dip" and "293" in (lab or ""):
                n = _l293d(p, nets, node, net, level, supply_v, sh, notes)
                count += n
                continue
            elif t == "dip":
                notes.append(f"{lab or pid}: Falstad has no model of this chip, so it is left out; "
                             "its pins still show as labels on the parts wired to them.")
                continue
            elif t in ("generic", "sensor"):
                terms = [str(x) for x in p.get("terms", [])]
                if hasattr(sh, "sensor"):   # spice: a real model with its signal pins
                    tn = {x: net(f"{pid}.{x}") for x in terms if f"{pid}.{x}" in nets.up}
                    if tn and sh.sensor(lab or pid, tn):
                        count += 1
                    continue
                vcc = next((x for x in terms if x.upper() in ("VCC", "V+", "5V", "VIN", "+")), None)
                g = next((x for x in terms if x.upper() in ("GND", "-")), None)
                if not (vcc and g and f"{pid}.{vcc}" in nets.up and f"{pid}.{g}" in nets.up):
                    continue
                sh.two("r", net(f"{pid}.{vcc}"), net(f"{pid}.{g}"), "333", (lab or pid) + " supply (15 mA)")
                notes.append(f"{lab or pid}: shown as the current it draws from its supply (about 15 mA).")
            elif t in ("power", "laptop"):
                continue
            else:
                notes.append(f"{lab or pid}: part type '{t}' has no Falstad model, left out.")
                continue
            count += 1
        except KeyError as e:
            notes.append(f"{lab or pid}: missing {e} in wiring.json, left out.")
    if not count:
        raise ValueError("nothing to simulate: the wiring has no parts Falstad can draw")
    text = sh.text()
    return Result(text, link(text) if sheet is None else "", notes, count)


def _l293d(p, nets, node, net, level, supply_v, sh, notes) -> int:
    """Behavioural L293D: each used output is a source that follows enable AND input."""
    pid = p["id"]
    vs_root = nets.find(node(f"{pid}.{L293D_VS}"))
    vs = supply_v.get(vs_root, 0)
    if not vs:
        notes.append(f"{p.get('label', pid)}: pin 8 (motor power) has no supply, so its outputs stay off.")
    drawn = 0
    for en, inp, out in L293D:
        out_root = nets.find(node(f"{pid}.{out}"))
        # skip outputs nothing else is wired to
        if sum(1 for e in nets.up if nets.find(e) == out_root and not e.startswith("col")) == 0:
            continue
        ek, ehz, eduty = level(nets.find(node(f"{pid}.{en}")))
        ik, ihz, iduty = level(nets.find(node(f"{pid}.{inp}")))
        if ek == "low" or not vs:
            notes.append(f"{p.get('label', pid)} output pin {out}: enable pin {en} is LOW, so it is off (open).")
            continue
        o = net(f"{pid}.{out}")
        vsn = net(f"{pid}.{L293D_VS}")
        if ik == "low":     # output pulled to ground: the motor current returns here
            sh.source(o, "GND", _src_args("dc", 0), f"L293D out {out} LOW")
        elif ek == "square" or ik == "square":
            # output follows pin 8 while on, drops to 0 V while off: source from pin 8 to the output
            hz = ehz if ek == "square" else ihz
            duty = (eduty if ek == "square" else 1) * (iduty if ik == "square" else 1)
            sh.source(vsn, o, _src_args("square", vs, hz, 1 - duty), f"L293D out {out} PWM {round(duty * 100)}%")
        else:               # fully on: the output is joined to pin 8 (motor power)
            sh.source(vsn, o, _src_args("dc", 0), f"L293D out {out} HIGH")
        drawn += 1
    notes.append(f"{p.get('label', pid)}: Falstad has no L293D, so each output is drawn as a switch-like source fed from its pin 8 that follows "
                 "its enable and input pins as the sketch sets them. Change pins= and run again to see other states.")
    return drawn
