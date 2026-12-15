"""Professional schematic + SPICE files from a project's wiring.json.

Gives three things for the same circuit:
- NAME.cir  SPICE netlist (LTspice, ngspice, Qucs-S, KiCad's simulator, PSpice).
- NAME.asc  LTspice schematic drawn as one connected circuit: the Arduino pins inside a U1 box,
            each module in a dashed box, real wires between them, GND symbols, ready to Run.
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
    items: list = field(default_factory=list)   # the Part list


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
    return Result(_cir(sh), _asc(sh, str(spec.get("board", ""))), _svg(sh, spec), notes, len(sh.parts), list(sh.parts))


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
    out += [_tran(sh), *_meas(sh), ".end"]
    return "\n".join(out) + "\n"


def _meas(sh: Sheet) -> list[str]:
    """Average voltage of every net and current out of every source: what Simulate reports."""
    nets = sorted({n for p in sh.parts for n in (p.a, p.b) if n != "GND"}, key=str)
    out = [f".meas TRAN V_{node(n)} AVG V({node(n)})" for n in nets]
    out += [f".meas TRAN I_{p.ref} AVG I({p.ref})" for p in sh.parts if p.kind == "V"]   # < 0 = delivering
    return out


# ------------------------------------------------------------------ run a simulator

def find_ltspice() -> str | None:
    """LTspice on this PC (env LTSPICE, the usual install folders), else None."""
    import os
    import shutil
    cands = [os.environ.get("LTSPICE", "")]
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", "")):
        if base:
            cands += [os.path.join(base, "Programs", "ADI", "LTspice", "LTspice.exe"),
                      os.path.join(base, "ADI", "LTspice", "LTspice.exe"),
                      os.path.join(base, "LTC", "LTspiceXVII", "XVIIx64.exe")]
    cands += ["/Applications/LTspice.app/Contents/MacOS/LTspice", shutil.which("ltspice") or ""]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def _num(x: str) -> float | None:
    try:
        return float(x)
    except ValueError:
        return None


def parse_ltspice_log(text: str) -> tuple[list[str], dict]:
    """LTspice .log -> (step values, {measure: [value per step]}). Works with and without .step."""
    steps = re.findall(r"\.step\s+\w+=(\S+)", text, re.I)
    res = {}
    for m in re.finditer(r"Measurement:\s*(\w+)\s*\n\s*step\s+[^\n]*\n((?:\s*\d+\s+\S+[^\n]*\n?)+)", text, re.I):
        res[m.group(1).lower()] = [_num(l.split()[1]) for l in m.group(2).strip().splitlines()]
    for m in re.finditer(r"^(\w+):\s*AVG\([^)]*\)\s*=\s*(\S+)", text, re.I | re.M):   # no .step
        res.setdefault(m.group(1).lower(), [_num(m.group(2))])
    return steps, res


def run(cir_path, timeout: float = 20) -> dict:
    """Simulate NAME.cir in the background (no window): LTspice if installed, else ngspice.
    Returns {simulator, steps: [..], param, values: {measure: [..]}} or {error}."""
    import os
    import shutil
    import subprocess
    from pathlib import Path
    cir = Path(cir_path)
    text = cir.read_text(encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    lt = find_ltspice()
    if lt:
        try:
            subprocess.run([lt, "-b", str(cir)], cwd=str(cir.parent), capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=flags)
        except subprocess.TimeoutExpired:
            return {"error": f"LTspice did not finish in {timeout:.0f} s (it normally takes under 1 s). "
                             "Open LTspice once by hand: a first-start or update dialog may be waiting.",
                    "simulator": "LTspice"}
        log = cir.with_suffix(".log")
        if not log.exists():
            return {"error": "LTspice wrote no .log", "simulator": "LTspice"}
        raw = log.read_bytes()
        txt = raw.decode("utf-16-le", "replace") if raw[1:2] == b"\x00" else raw.decode("utf-8", "replace")
        if re.search(r"^Error", txt, re.M):
            return {"error": txt.strip()[:500], "simulator": "LTspice"}
        steps, vals = parse_ltspice_log(txt)
        return {"simulator": "LTspice", "steps": steps, "param": _param(text), "values": vals}
    ng = shutil.which("ngspice")
    if not ng:
        return {"error": "no simulator found: install LTspice (free, analog.com/ltspice) or ngspice"}
    m = re.search(r"^\.step\s+param\s+(\w+)\s+list\s+(.+)$", text, re.M | re.I)
    steps = m.group(2).split() if m else [""]
    vals = {}
    for st in steps:
        t = text
        if m:
            t = t.replace(m.group(0), f"* {m.group(0)}")
            t = re.sub(rf"^\.param\s+{m.group(1)}=\S+", f".param {m.group(1)}={st}", t, flags=re.M | re.I)
        tmp = cir.with_name(cir.stem + "_ng.cir")
        tmp.write_text(t, encoding="utf-8")
        try:
            out = subprocess.run([ng, "-b", str(tmp)], capture_output=True, text=True, timeout=timeout,
                                 stdin=subprocess.DEVNULL, creationflags=flags).stdout
        finally:
            tmp.unlink(missing_ok=True)
        for k, v in re.findall(r"^(\w+)\s*=\s*([-+\d.eE]+)", out, re.M):
            if k.lower().startswith(("v_", "i_")):
                vals.setdefault(k.lower(), []).append(_num(v))
    return {"simulator": "ngspice", "steps": [s for s in steps if s], "param": _param(text), "values": vals}


def _param(text: str) -> str:
    m = re.search(r"^\.step\s+param\s+(\w+)", text, re.M | re.I)
    return m.group(1) if m else ""


def adc(volts: float, vref: float = 5.0) -> int:
    """What analogRead() returns for this voltage (10-bit, 5 V reference)."""
    return max(0, min(1023, round(volts / vref * 1023)))


# LTspice symbol pin offsets (rotation R0): (top / + / anode), (bottom / - / cathode)
ASC_SYM = {"R": ("res", (16, 16), (16, 96)), "D": ("diode", (16, 0), (16, 64)),
           "V": ("voltage", (0, 16), (0, 96)), "C": ("cap", (16, 0), (16, 64))}
COL, ROW, BUS = 176, 176, 48


def _group(p: Part) -> str:
    if p.board or p.caption.startswith("On the Arduino board"):
        return "Arduino"
    grp, _, what = p.caption.partition(": ")
    return grp if what else ""


def _chains(parts: list[Part], everything: list[Part]) -> list[list[Part]]:
    """Columns of parts: a part goes under the one above when the net between them joins only
    those two (e.g. LED resistor -> LED), so that wire is drawn straight down."""
    count = {}
    for p in everything:
        for n in (p.a, p.b):
            count[n] = count.get(n, 0) + 1
    left, out = list(parts), []
    while left:
        col = [left.pop(0)]
        while col[-1].b != "GND" and count[col[-1].b] == 2:
            nxt = next((q for q in left if q.a == col[-1].b and _group(q) == _group(col[-1])), None)
            if not nxt:
                break
            left.remove(nxt)
            col.append(nxt)
        out.append(col)
    return out


def _asc(sh: Sheet, board: str = "") -> str:
    """LTspice schematic drawn as one connected circuit: the Arduino pins (sources, ADC inputs,
    the board's own LED) inside a U1 box, each module in its own dashed box, every net a real wire
    (a bus above the parts for the upper pins, one below for the lower pins), GND symbols."""
    groups = []
    for p in sh.parts:
        g = _group(p)
        if g not in groups:
            groups.append(g)
    groups.sort(key=lambda g: (g != "Arduino", g == ""))
    cols, gcols = [], {}
    for g in groups:
        for ch in _chains([p for p in sh.parts if _group(p) == g], sh.parts):
            gcols.setdefault(g, []).append(len(cols))
            cols.append(ch)
    up, down = {}, {}                          # net -> [x of the pins that join it]
    x0 = 160
    xs, x = [], x0
    prev = None
    for i, ch in enumerate(cols):
        g = _group(ch[0])
        if prev is not None and g != prev:
            x += 96                            # gap between boxes
        xs.append(x)
        prev = g
        x += COL
    for i, ch in enumerate(cols):
        if ch[0].a != "GND":
            up.setdefault(ch[0].a, []).append(xs[i])
        if ch[-1].b != "GND":
            down.setdefault(ch[-1].b, []).append(xs[i])
    span = {"R": 80, "V": 80, "D": 64, "C": 64}
    unets = sorted(up, key=lambda n: min(up[n]))
    dnets = sorted(down, key=lambda n: min(down[n]))
    y0 = 160 + BUS * (len(unets) + 1)          # top pin of the first row of parts
    ylow = y0 + max(ROW * (len(ch) - 1) + span[ch[-1].kind] for ch in cols)
    yu = {n: y0 - 64 - BUS * k for k, n in enumerate(reversed(unets))}
    yd = {n: ylow + 112 + BUS * k for k, n in enumerate(dnets)}
    right = (xs[-1] if xs else x0) + COL
    links = [n for n in unets if n in down]
    xl = {n: right + 32 + BUS * k for k, n in enumerate(links)}
    lines = ["Version 4", f"SHEET 1 {right + BUS * (len(links) + 2)} {ylow + 112 + BUS * len(dnets) + 400}"]
    wires, flags = [], []
    for i, ch in enumerate(cols):
        X = xs[i]
        y = y0
        for k, p in enumerate(ch):
            sym, (dx, dy), _ = ASC_SYM[p.kind]
            lines += [f"SYMBOL {sym} {X - dx} {y - dy} R0", f"SYMATTR InstName {p.ref}",
                      f"SYMATTR Value {p.value}"]
            if k == 0 and p.a == "GND":
                wires.append((X, y, X, y - 32))
                flags.append((X, y - 32, "0"))
            if k + 1 < len(ch):
                wires.append((X, y + span[p.kind], X, y + ROW))
            y += ROW if k + 1 < len(ch) else span[p.kind]
        if ch[0].a != "GND":
            wires.append((X, y0, X, yu[ch[0].a]))
        if ch[-1].b == "GND":
            wires.append((X, y, X, y + 32))
            flags.append((X, y + 32, "0"))
        else:
            wires.append((X, y, X, yd[ch[-1].b]))
    for nets, ys in ((up, yu), (down, yd)):
        for n, px in nets.items():
            pts = sorted(set(px + ([xl[n]] if n in xl else [])))
            wires += [(a, ys[n], b, ys[n]) for a, b in zip(pts, pts[1:])]
            flags.append((pts[0], ys[n], node(n)))
    for n in links:
        wires.append((xl[n], yu[n], xl[n], yd[n]))
    lines += [f"WIRE {a} {b} {c} {d}" for a, b, c, d in wires]
    lines += [f"FLAG {a} {b} {n}" for a, b, n in flags]
    # boxes: U1 = the Arduino, a dashed box per module
    for g, idx in gcols.items():
        if not g:
            continue
        bx1, bx2 = xs[idx[0]] - 64, xs[idx[-1]] + 112
        lines.append(f"RECTANGLE Normal {bx1} {y0 - 40} {bx2} {ylow + 80} {1 if g == 'Arduino' else 2}")
        name = (f"U1 {BOARDS.get(board.lower(), board) if board else 'Arduino'}" if g == "Arduino" else g)
        lines.append(f"TEXT {bx1 + 8} {ylow + 64} Left 1 ;{name}")
    lines.append(f"TEXT {x0 - 64} 48 Left 3 ;{sh.title} (Arduino MCP): press Run, then click a wire to plot it")
    lines.append(f"TEXT {x0 - 64} 96 Left 1 ;Arduino pins: OUTPUT = 5 V source, INPUT = 100Meg (ADC input). "
                 "GND = the triangle symbol.")
    # one line per part below the drawing, so nothing overlaps
    y = ylow + 112 + BUS * len(dnets) + 32
    for p in sh.parts:
        if p.caption:
            lines.append(f"TEXT {x0 - 64} {y} Left 1 ;{p.ref}: {p.caption}")
            y += 32
    y += 16
    for d in [_tran(sh), *([".param Rsoil=10k", sh.steps] if sh.steps else []),
              *([LED_MODEL] if any(p.kind == "D" for p in sh.parts) else [])]:
        lines.append(f"TEXT {x0 - 64} {y} Left 2 !{d}")
        y += 40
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


# ------------------------------------------------------------------ results for people

def sketch_map(src: str):
    """The sketch's map(raw, A, B, C, D) with its constants, as a function raw -> value, or None."""
    clean = re.sub(r"//[^\n]*|/\*.*?\*/", "", src or "", flags=re.S)
    consts = {m.group(1): float(m.group(2)) for m in re.finditer(
        r"\b(?:const\s+)?(?:int|long|float|byte|unsigned\s+int)\s+(\w+)\s*=\s*(-?\d+(?:\.\d+)?)\s*;", clean)}
    m = re.search(r"(constrain\s*\(\s*)?map\s*\(\s*\w+\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*\)", clean)
    if not m:
        return None
    try:
        a, b, c, d = (consts[t] if t in consts else float(t) for t in m.group(2, 3, 4, 5))
    except ValueError:
        return None
    if a == b:
        return None

    def f(x):
        y = int((x - a) * (d - c) / (b - a) + c)   # Arduino map() is integer math
        return int(max(min(c, d), min(max(c, d), y))) if m.group(1) else y
    names = [t for t in m.group(2, 3) if t in consts]
    return f, names


def report(res: Result, sim: dict, src: str = "") -> dict:
    """Simulation -> rows a person reads: per step, each Arduino input's volts, analogRead() value and
    what the sketch's map() makes of it; each Arduino output's current (warn over 20 mA)."""
    if sim.get("error"):
        return {"error": sim["error"], "simulator": sim.get("simulator", "")}
    vals = sim.get("values", {})
    steps = sim.get("steps") or [""]
    inputs = [p.a for p in res.items if p.board and p.value == "100Meg"]
    outputs = [p for p in res.items if p.board and p.kind == "V"]
    mp = sketch_map(src)
    rows, warn = [], []
    for k, st in enumerate(steps):
        row = {"step": st}
        for n in inputs:
            v = (vals.get(f"v_{node(n).lower()}") or [None] * len(steps))[k]
            if v is None:
                continue
            row[f"{n} volts"] = round(v, 3)
            row[f"{n} analogRead"] = adc(v)
            if mp:
                row["sketch value"] = mp[0](adc(v))
        for p in outputs:
            i = (vals.get(f"i_{p.ref.lower()}") or [None] * len(steps))[k]
            if i is None:
                continue
            ma = round(-i * 1000, 2)
            row[f"pin {p.a} mA"] = ma
            if ma > 20 and p.a.upper() not in POWER:
                warn.append(f"Pin {p.a} supplies {ma} mA" + (f" at {sim.get('param')}={st}" if st else "")
                            + ": an Arduino pin should stay under 20 mA (40 mA destroys it).")
        rows.append(row)
    return {"simulator": sim.get("simulator", ""), "param": sim.get("param", ""), "rows": rows,
            "warnings": sorted(set(warn)), "map_constants": mp[1] if mp else []}


def chart(rep: dict) -> str:
    """SVG line chart: each input pin's volts over the steps."""
    rows = rep.get("rows") or []
    keys = [k for k in (rows[0] if rows else {}) if k.endswith(" volts")]
    if not rows or not keys:
        return ""
    W, H, L, B = 620, 300, 60, 50
    n = len(rows)
    xs = [L + (W - L - 30) * (k / max(1, n - 1)) for k in range(n)]
    def y(v): return H - B - (H - B - 30) * (v / 5.0)
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         f'style="background:#fff;font:13px system-ui,sans-serif">']
    for v in range(6):
        s.append(f'<line x1="{L}" x2="{W - 20}" y1="{y(v)}" y2="{y(v)}" stroke="#e5e7eb"/>'
                 f'<text x="{L - 8}" y="{y(v) + 4}" text-anchor="end" fill="#555">{v} V</text>')
    for k, r in enumerate(rows):
        s.append(f'<text x="{xs[k]}" y="{H - B + 20}" text-anchor="middle" fill="#555">{escape(str(r["step"]))}</text>')
    s.append(f'<text x="{(L + W) / 2}" y="{H - 8}" text-anchor="middle" fill="#333">'
             f'{escape(rep.get("param") or "")} (wet → dry)</text>')
    colors = ["#2563eb", "#dc2626", "#16a34a", "#9333ea"]
    for j, key in enumerate(keys):
        pts = " ".join(f"{xs[k]:.1f},{y(r[key]):.1f}" for k, r in enumerate(rows) if key in r)
        c = colors[j % 4]
        s.append(f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-width="3"/>')
        for k, r in enumerate(rows):
            if key in r:
                s.append(f'<circle cx="{xs[k]:.1f}" cy="{y(r[key]):.1f}" r="5" fill="{c}"/>'
                         f'<text x="{xs[k]:.1f}" y="{y(r[key]) - 10:.1f}" text-anchor="middle" fill="{c}">{r[key]:.2f}</text>')
        s.append(f'<text x="{L + 10 + j * 140}" y="20" fill="{c}" font-weight="600">V({escape(key.split()[0])})</text>')
    s.append("</svg>")
    return "".join(s)
