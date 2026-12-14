"""Professional schematic + SPICE files from a project's wiring.json.

Gives three things for the same circuit:
- NAME.cir  SPICE netlist (LTspice, ngspice, Qucs-S, KiCad's simulator, PSpice).
- NAME.asc  LTspice schematic: every part with its reference (R1, D1, V1) and value, joined by
            net labels (same name = same wire), ready to Run.
- an SVG    drawn in the usual EE style: Arduino as a chip box with pin numbers, parts with
            reference and value, 5V/3.3V power arrows, GND symbols, net labels.

Arduino pins are modelled as what they do: an OUTPUT pin is a voltage source (HIGH 5 V, PWM a
pulse train), an INPUT pin is a 100 Mohm load (an ADC input), supply pins are DC sources.
A soil/moisture probe (a sensor with an AO pin) is a resistance that changes with wetness,
stepped from wet to dry so the simulation shows the A0 voltage for each.
"""

import math
import re
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

import falstad as fz

BOARD_PIN = re.compile(r"^(?:D?\d{1,2}|A\d{1,2}|5V|3V3|VIN|GND|SDA|SCL|AREF)$", re.I)
POWER = {"5V": 5.0, "3V3": 3.3, "3.3V": 3.3, "VIN": 9.0}
LED_MODEL = ".model LED_RED D(Is=1e-19 N=1.7 Rs=5 BV=5 Ibv=10u Cjo=30p)"
SOIL_STEPS = "1k 5k 20k 100k 1Meg"   # wet .. dry


@dataclass
class Part:
    kind: str        # R, D, V, C
    ref: str
    a: str           # first end: top / + / anode
    b: str           # second end: bottom / - / cathode
    value: str
    caption: str = ""
    board: bool = False   # an Arduino pin source: drawn as the chip box, not as a source


@dataclass
class Result:
    cir: str
    asc: str
    svg: str
    notes: list = field(default_factory=list)
    parts: int = 0


def node(net: str) -> str:
    """SPICE node name: GND -> 0, '7' -> D7, spaces and odd characters -> _."""
    if net == "GND":
        return "0"
    if re.fullmatch(r"\d+", net):
        return "D" + net
    return re.sub(r"[^A-Za-z0-9_]", "_", net)


def _src_value(args: str) -> tuple[str, str]:
    """Falstad source args -> (SPICE value, short text)."""
    f = args.split()
    wave, hz, amp, bias, duty = int(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[5])
    if wave == 0:
        return f"{amp:g}", f"{amp:g} V"
    if wave == 1:
        return f"SINE(0 {amp:g} {hz:g})", f"{amp:g} V {hz:g} Hz"
    hi, lo, per = bias + amp, bias - amp, 1 / hz
    return (f"PULSE({lo:g} {hi:g} 0 1u 1u {per * duty:.6g} {per:.6g})",
            f"{hi:g} V PWM {round(duty * 100)}% {hz:g} Hz")


class Sheet:
    """Collects the parts that falstad.from_wiring finds (same two/source/rail calls)."""

    def __init__(self, title: str):
        self.title = title
        self.parts: list[Part] = []
        self.count = {}
        self.steps = ""
        self.inputs: set[str] = set()

    def _ref(self, k: str) -> str:
        self.count[k] = self.count.get(k, 0) + 1
        return f"{k}{self.count[k]}"

    def two(self, code: str, a: str, b: str, args: str = "", caption: str = ""):
        if code == "r":
            self.parts.append(Part("R", self._ref("R"), a, b, _ohms(args), caption))
        elif code == "162":
            self.parts.append(Part("D", self._ref("D"), a, b, "LED_RED", caption or "LED"))
        elif code == "415":
            self.parts.append(Part("R", self._ref("R"), a, b, "8", (caption or "DC motor") + " (winding)"))
        else:
            raise ValueError(f"no SPICE model for Falstad part {code}")

    def source(self, a: str, b: str, args: str, caption: str = ""):
        v, _ = _src_value(args)
        self.parts.append(Part("V", self._ref("V"), a, b, v, caption))

    def rail(self, net: str, args: str, caption: str = ""):
        v, _ = _src_value(args)
        if caption.endswith(" LOW") or caption.endswith("LOW"):
            v = "0"
        self.parts.append(Part("V", self._ref("V"), net, "GND", v, caption, board=True))

    def sensor(self, label: str, terms: dict) -> bool:
        """Soil/moisture probe module: VCC -[10k]- AO -[probe Rsoil]- GND. Wet soil conducts (low
        Rsoil), so AO is low when wet and high when dry, like the common YL-69/FC-28 boards."""
        up = {k.upper(): v for k, v in terms.items()}
        vcc = next((up[k] for k in ("VCC", "V+", "5V", "+") if k in up), None)
        g = next((up[k] for k in ("GND", "-") if k in up), "GND")
        ao = next((up[k] for k in ("AO", "A0", "SIG", "OUT", "S") if k in up), None)
        if not vcc:
            return False
        if ao:
            self.parts.append(Part("R", self._ref("R"), vcc, ao, "10k", f"{label}: module resistor"))
            self.parts.append(Part("R", self._ref("R"), ao, g, "{Rsoil}", f"{label}: probe, wet 1k..dry 1M"))
            self.steps = f".step param Rsoil list {SOIL_STEPS}"
        else:
            self.parts.append(Part("R", self._ref("R"), vcc, g, "333", f"{label}: supply (about 15 mA)"))
        return True

    def text(self) -> str:
        return ""


def _ohms(args: str) -> str:
    x = float(args.split()[0])
    for div, suf in ((1e6, "Meg"), (1e3, "k")):
        if x >= div:
            return f"{x / div:g}{suf}"
    return f"{x:g}"


# ------------------------------------------------------------------ build

def from_wiring(spec: dict, sketch_src: str = "", pins: dict | None = None, title: str = "") -> Result:
    title = title or spec.get("title", "Circuit")
    sh = Sheet(title)
    res = fz.from_wiring(spec, sketch_src, pins, title, sheet=sh)
    notes = [n.replace("Falstad", "SPICE") for n in res.notes
             if "INPUT in the sketch" not in n and "missing 'a'" not in n]
    states, inputs = fz.sketch_pins(sketch_src)
    for led in spec.get("parts", []):   # the board's own LED (pin 13 on Uno/Mega): 1k + LED on the board
        if led.get("type") == "led" and led.get("builtin") and led.get("pin"):
            pin = fz._board_pin(str(led["pin"]))
            mid = f"{node(pin)}_LED"
            if not any(p.board and p.a == pin for p in sh.parts):
                v, _ = _src_value(fz._src_args(*_kind(states.get(pin, "high"))))
                sh.parts.append(Part("V", sh._ref("V"), pin, "GND", v, f"pin {pin} {states.get(pin, 'high')}", board=True))
            sh.parts.append(Part("R", sh._ref("R"), pin, mid, "1k", "On the Arduino board: LED resistor"))
            sh.parts.append(Part("D", sh._ref("D"), mid, "GND", "LED_RED", "On the Arduino board: built-in LED"))
    nets = {n for p in sh.parts for n in (p.a, p.b)}
    for p in sorted(inputs):
        if p in nets:     # an ADC / digital input: a 100 Mohm load, so the node is defined
            sh.parts.append(Part("R", sh._ref("R"), p, "GND", "100Meg", f"pin {p} input", board=True))
    if not any(p.board for p in sh.parts) and not sh.parts:
        raise ValueError("nothing to draw: the wiring has no parts")
    return Result(_cir(sh), _asc(sh), _svg(sh, spec), notes, len(sh.parts))


def _kind(state) -> tuple:
    kind, hz, duty = fz.pin_state(state)
    return ("dc", 0) if kind == "low" else ("dc", 5) if kind == "dc" else (kind, 5, hz, duty)


def _tran(sh: Sheet) -> str:
    per = [float(m.group(1)) for p in sh.parts if p.kind == "V"
           for m in [re.search(r"PULSE\([^)]*\s([\d.e+-]+)\)$", p.value)] if m]
    stop = 3 * max(per) if per else 10e-3
    return f".tran {stop / 500:.3g} {stop:.4g}"   # TSTEP TSTOP: reads the same in LTspice and ngspice


def _cir(sh: Sheet) -> str:
    out = [f"* {sh.title} - made by Arduino MCP from wiring.json",
           "* Open in LTspice (File > Open, then Run) or run: ngspice -b this.cir",
           "* Arduino pins: OUTPUT = voltage source, INPUT = 100Meg load."]
    for p in sh.parts:
        out.append(f"{p.ref} {node(p.a)} {node(p.b)} {p.value}" + (f"  ; {p.caption}" if p.caption else ""))
    if any(p.kind == "D" for p in sh.parts):
        out.append(LED_MODEL)
    if sh.steps:
        out += [".param Rsoil=10k", sh.steps]
    out += [_tran(sh), ".end"]
    return "\n".join(out) + "\n"


# LTspice symbol pin offsets (rotation R0): (top / + / anode), (bottom / - / cathode)
ASC_SYM = {"R": ("res", (16, 16), (16, 96)), "D": ("diode", (16, 0), (16, 64)),
           "V": ("voltage", (0, 16), (0, 96)), "C": ("cap", (16, 0), (16, 64))}


def _asc(sh: Sheet) -> str:
    lines = ["Version 4", "SHEET 1 1600 900"]
    per_row, cw, ch = 6, 224, 288
    for i, p in enumerate(sh.parts):
        r, c = divmod(i, per_row)
        x, y = 96 + c * cw, 96 + r * ch
        sym, pa, pb = ASC_SYM[p.kind]
        for (dx, dy), net, up in ((pa, p.a, True), (pb, p.b, False)):
            px, py = x + dx, y + dy
            ly = py - 32 if up else py + 32
            lines.append(f"WIRE {px} {py} {px} {ly}")
            lines.append(f"FLAG {px} {ly} {node(net)}")
        lines += [f"SYMBOL {sym} {x} {y} R0", f"SYMATTR InstName {p.ref}", f"SYMATTR Value {p.value}"]
        if p.caption:
            lines.append(f"TEXT {x - 32} {y + 176} Left 1 ;{p.caption}")
    y0 = 96 + (math.ceil(len(sh.parts) / per_row)) * ch
    lines.append(f"TEXT 64 {y0} Left 2 !{_tran(sh)}")
    if sh.steps:
        lines.append(f"TEXT 64 {y0 + 40} Left 2 !.param Rsoil=10k")
        lines.append(f"TEXT 64 {y0 + 80} Left 2 !{sh.steps}")
    if any(p.kind == "D" for p in sh.parts):
        lines.append(f"TEXT 64 {y0 + 120} Left 2 !{LED_MODEL}")
    lines.append(f"TEXT 64 32 Left 3 ;{sh.title} (Arduino MCP). Same net name = same wire.")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ SVG (EE style)

BOARDS = {"mega": "Arduino Mega 2560", "uno": "Arduino Uno", "nano": "Arduino Nano",
          "nano_33_iot": "Arduino Nano 33 IoT", "leonardo": "Arduino Leonardo"}
WIRE, SYM, TXT, PWR, GNDC, NETC = "#1f8a1f", "#7a0000", "#5a5a5a", "#f08a9a", "#a78bfa", "#6fd3d0"


def _label(x, y, net, up: bool) -> str:
    """Power arrow / ground symbol / net label at the end of a short wire from (x, y)."""
    s = []
    if net == "GND":
        y2 = y + 30
        s.append(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{y2}" stroke="{WIRE}" stroke-width="2"/>')
        s.append(f'<path d="M{x - 18} {y2}H{x + 18}" stroke="{SYM}" stroke-width="3"/>')
        s.append(f'<rect x="{x - 30}" y="{y2 - 6}" width="60" height="38" fill="none" stroke="{GNDC}" stroke-width="2.5"/>')
        s.append(f'<text x="{x}" y="{y2 + 25}" text-anchor="middle" class="t">GND</text>')
        return "".join(s)
    pw = net.upper().replace("3V3", "3.3V") if net.upper() in ("5V", "3V3", "VIN") else None
    y2 = y - 30 if up else y + 30
    s.append(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{y2}" stroke="{WIRE}" stroke-width="2"/>')
    if pw:
        s.append(f'<path d="M{x} {y2}V{y2 - 22}M{x - 7} {y2 - 12}L{x} {y2 - 22}L{x + 7} {y2 - 12}" '
                 f'stroke="{SYM}" stroke-width="2.5" fill="none"/>')
        s.append(f'<rect x="{x - 32}" y="{y2 - 62}" width="64" height="66" fill="none" stroke="{PWR}" stroke-width="2.5"/>')
        s.append(f'<text x="{x}" y="{y2 - 34}" text-anchor="middle" class="t">{escape(pw)}</text>')
    else:
        ty = y2 - 6 if up else y2 + 18
        name = ("D" + net) if re.fullmatch(r"\d+", net) else net
        s.append(f'<text x="{x + 6}" y="{ty}" class="n">{escape(name)}</text>')
    return "".join(s)


def _sym(p: Part, x: int, y: int) -> str:
    """Upright symbol between (x, y) and (x, y + 100)."""
    s = [f'<g stroke="{SYM}" stroke-width="2.5" fill="none">']
    if p.kind == "R":
        zz = " ".join(f"L{x + (10 if k % 2 else -10)} {y + 25 + k * 6}" for k in range(1, 9))
        s.append(f'<path d="M{x} {y}V{y + 25}{zz}L{x} {y + 75}V{y + 100}"/>')
    elif p.kind == "D":
        s.append(f'<path d="M{x} {y}V{y + 35}M{x - 14} {y + 35}H{x + 14}L{x} {y + 62}Z M{x - 14} {y + 62}H{x + 14}'
                 f'M{x} {y + 62}V{y + 100}M{x + 18} {y + 42}l12 -8m-5 0h5v5M{x + 18} {y + 54}l12 -8m-5 0h5v5"/>')
    elif p.kind == "C":
        s.append(f'<path d="M{x} {y}V{y + 44}M{x - 18} {y + 44}H{x + 18}M{x - 18} {y + 56}H{x + 18}M{x} {y + 56}V{y + 100}"/>')
    else:  # V source
        s.append(f'<path d="M{x} {y}V{y + 30}M{x} {y + 70}V{y + 100}"/><circle cx="{x}" cy="{y + 50}" r="20"/>')
        s.append(f'<path d="M{x - 5} {y + 41}h10M{x} {y + 36}v10M{x - 5} {y + 60}h10" stroke-width="2"/>')
    s.append("</g>")
    val = p.value.replace("{Rsoil}", "R soil").replace("LED_RED", "LED")
    tx = x + (36 if p.kind == "D" else 22)
    s.append(f'<text x="{tx}" y="{y + 45}" class="r">{escape(p.ref)}</text>')
    s.append(f'<text x="{tx}" y="{y + 68}" class="r">{escape(val)}</text>')
    return "".join(s)


def _svg(sh: Sheet, spec: dict) -> str:
    board_pins = sorted({n for p in sh.parts if p.board for n in (p.a,) if n != "GND"}
                        | {n for p in sh.parts for n in (p.a, p.b) if BOARD_PIN.match(n) and n != "GND"},
                        key=lambda n: (not n[0].isdigit(), n.rjust(4)))
    others = [p for p in sh.parts if not p.board]
    roles = {}
    for p in sh.parts:
        if p.board:
            roles[p.a] = "in" if p.value == "100Meg" else ("pwr" if p.a.upper() in POWER else "out")
    bw, ph = 190, 34
    bh = max(120, 60 + ph * len(board_pins))
    cols = max(1, min(4, len(others)))
    cell_w, cell_h = 230, 280
    rows = math.ceil(len(others) / cols) if others else 0
    W = 60 + bw + 150 + cols * cell_w + 40
    H = max(bh + 200, 170 + rows * cell_h)
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         f'style="background:#fff;font-family:Consolas,ui-monospace,monospace">',
         f'<style>.t{{font-size:20px;fill:{TXT}}}.r{{font-size:18px;fill:{TXT}}}.n{{font-size:17px;fill:{TXT}}}'
         f'.p{{font-size:15px;fill:{TXT}}}</style>',
         f'<text x="30" y="40" style="font-size:24px;fill:{TXT}">{escape(sh.title)}</text>']
    # the Arduino as a chip box: pins on its right side, each with a wire and its net name
    bx, by = 60, 90
    board = spec.get("board", "Arduino")
    s.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="none" stroke="{SYM}" stroke-width="3"/>')
    bname = BOARDS.get(str(board).lower(), str(board) if "arduino" in str(board).lower() else f"Arduino {board}")
    s.append(f'<text x="{bx}" y="{by - 12}" class="r">U1  {escape(bname)}</text>')
    for k, n in enumerate(board_pins):
        y = by + 40 + k * ph
        pin = ("D" + n) if n.isdigit() else n
        s.append(f'<text x="{bx + bw - 10}" y="{y + 6}" text-anchor="end" class="p">{escape(pin)}'
                 f'{" (out)" if roles.get(n) == "out" else " (in)" if roles.get(n) == "in" else ""}</text>')
        s.append(f'<line x1="{bx + bw}" y1="{y}" x2="{bx + bw + 60}" y2="{y}" stroke="{WIRE}" stroke-width="2"/>')
        s.append(f'<circle cx="{bx + bw + 60}" cy="{y}" r="4" fill="{WIRE}"/>')
        s.append(f'<text x="{bx + bw + 68}" y="{y + 6}" class="n">{escape(pin)}</text>')
    gy = by + bh
    s.append(f'<line x1="{bx + 30}" y1="{gy}" x2="{bx + 30}" y2="{gy + 40}" stroke="{WIRE}" stroke-width="2"/>')
    s.append(_label(bx + 30, gy + 40, "GND", False))
    # the other parts, upright, labels on both ends
    x0 = bx + bw + 230
    groups = {}
    for i, p in enumerate(others):
        r, c = divmod(i, cols)
        x, y = x0 + c * cell_w, 150 + r * cell_h
        s.append(_label(x, y, p.a, True))
        s.append(_sym(p, x, y))
        s.append(_label(x, y + 100, p.b, False))
        grp, _, what = p.caption.partition(": ")
        if what:   # parts of one module (e.g. the sensor board) get a dashed box with its name
            groups.setdefault((grp, r), []).append(x)
        if what or p.caption:
            s.append(f'<text x="{x}" y="{y + 190}" text-anchor="middle" class="p">{escape((what or p.caption)[:26])}</text>')
    for (grp, r), xs in groups.items():
        y = 150 + r * cell_h
        x1, x2 = min(xs) - cell_w / 2 + 12, max(xs) + cell_w / 2 - 12
        s.append(f'<rect x="{x1}" y="{y - 62}" width="{x2 - x1}" height="270" fill="none" stroke="{TXT}" '
                 f'stroke-dasharray="7 5" stroke-width="1.5"/>')
        s.append(f'<text x="{x1 + 8}" y="{y + 228}" class="p">{escape(grp)}</text>')
    s.append(f'<text x="30" y="{H - 14}" class="p">Same net name = same wire. '
             f'Simulate: open the .asc in LTspice and press Run.</text>')
    s.append("</svg>")
    return "".join(s)
