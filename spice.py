"""Professional schematic + SPICE files from a project's wiring.json.

Gives three things for the same circuit:
- NAME.cir  SPICE netlist (LTspice, ngspice, Qucs-S, KiCad's simulator, PSpice).
- NAME.asc  LTspice schematic drawn as one connected circuit: real wires, GND symbols, ready to Run.
- an SVG    the same .asc drawn the way LTspice shows it, for the dashboard.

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
        self.pin_names: dict = {}    # (module label, net) -> the module's pin name (VCC, AO, GND)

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
        self.pin_names.update({(label, vcc): "VCC", (label, g): "GND"} | ({(label, ao): "AO"} if ao else {}))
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
    # the board's own LED (builtin: true) is on the Arduino, not a part of this circuit: left out
    nets = {n for p in sh.parts for n in (p.a, p.b)}
    for p in sorted(inputs):
        if p in nets:     # an ADC / digital input: a 100 Mohm load, so the node is defined
            sh.parts.append(Part("R", sh._ref("R"), p, "GND", "100Meg", f"pin {p} input", board=True))
    if not any(p.board for p in sh.parts) and not sh.parts:
        raise ValueError("nothing to draw: the wiring has no parts")
    asc = _asc(sh, str(spec.get("board", "")))
    return Result(_cir(sh), asc, asc_svg(asc), notes, len(sh.parts), list(sh.parts))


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
SPAN = {"R": 80, "V": 80, "D": 64, "C": 64}
COL, ROW, BUS, TAP = 192, 176, 48, 80
BOARDS = {"mega": "Arduino Mega 2560", "uno": "Arduino Uno", "nano": "Arduino Nano",
          "nano_33_iot": "Arduino Nano 33 IoT", "leonardo": "Arduino Leonardo"}


def _group(p: Part) -> str:
    """Which drawn block a part belongs to: the Arduino board, a module (caption 'Module: what'), or none."""
    if p.board:
        return "Arduino"
    grp, _, what = p.caption.partition(": ")
    return grp if what else ""


def _order(parts: list[Part]) -> list[Part]:
    """Left to right like a hand-drawn schematic: the Arduino block first (its output pins, then its
    inputs), then each module, then loose parts."""
    groups = []
    for p in parts:
        if _group(p) not in groups:
            groups.append(_group(p))
    groups.sort(key=lambda g: (g != "Arduino", g == ""))
    out = []
    for g in groups:
        ps = [p for p in parts if _group(p) == g]
        out += [p for p in ps if p.kind == "V"] + [p for p in ps if p.kind != "V"]
    return out


def _columns(parts: list[Part]) -> list[dict]:
    """Columns of parts, block by block. A part goes straight under the one above when it starts on
    the net the one above ends on (same block), e.g. a sensor's 10k over its probe. When that joint
    also goes elsewhere (the Arduino's A0), the column gets a tap: a wire from the joint, up to the
    block's edge."""
    count = {}
    for p in parts:
        for n in (p.a, p.b):
            count[n] = count.get(n, 0) + 1
    left, cols = list(parts), []
    while left:
        col = {"parts": [left.pop(0)], "taps": []}     # taps: (row, net)
        while True:
            n, g = col["parts"][-1].b, _group(col["parts"][-1])
            nxt = next((q for q in left if q.a == n and _group(q) == g), None) if n != "GND" else None
            if not nxt:
                break
            left.remove(nxt)
            col["parts"].append(nxt)
            if count[n] > 2:
                col["taps"].append((len(col["parts"]) - 1, n))
        cols.append(col)
    return cols


def _asc(sh: Sheet, board: str = "") -> str:
    """LTspice schematic of the whole circuit as ONE drawing joined only by wires: the Arduino board
    drawn as a block (plain drawing lines, they carry no current) with its pins on the top edge, each
    module as its own block, every net a wire, and one GND wire along the bottom to one ground.
    Part notes and SPICE directives go underneath, so no text overlaps."""
    cols = _columns(_order(sh.parts))
    x, xs, prev = 96, [], None
    for c in cols:
        g = _group(c["parts"][0])
        if g != prev:
            x += 256 if g else 96                     # a block's name goes in its left margin
        xs.append(x)
        x += COL
        prev = g
    up, down, gnd, gin = {}, {}, [], {}     # gin: block -> x of its parts that end on GND
    for c, X in zip(cols, xs):
        if c["parts"][0].a != "GND":
            up.setdefault(c["parts"][0].a, []).append(X)
        for r, n in c["taps"]:
            up.setdefault(n, []).append(X - TAP)
        if c["parts"][-1].b == "GND":
            g = _group(c["parts"][0])
            if g:
                gin.setdefault(g, []).append(X)
                if len(gin[g]) == 1:
                    gnd.append(X)                     # a block reaches GND through one pin
            else:
                gnd.append(X)
        else:
            down.setdefault(c["parts"][-1].b, []).append(X)
    lone = {n for n in up if len(set(up[n])) == 1 and n not in down}   # a pin nothing else joins
    for n in lone:
        del up[n]
    span = lambda n: max(up[n] + down.get(n, [])) - min(up[n] + down.get(n, []))
    unets = sorted(up, key=lambda n: (span(n), -min(up[n])))   # nested: the widest bus on top, no crossings
    dnets = sorted(down, key=lambda n: max(down[n] + up.get(n, [])))
    y0 = 288 + BUS * len(unets)                     # top pin of the first row of parts
    edge = y0 - 64                                  # top edge of the blocks: the pins sit on it
    yu = {n: edge - 48 - BUS * k for k, n in enumerate(unets)}
    ylow = max(y0 + ROW * (len(c["parts"]) - 1) + SPAN[c["parts"][-1].kind] for c in cols)
    bottom = ylow + 48                              # bottom edge of the blocks
    yg = bottom + 48                                # the GND wire
    yd = {n: yg + BUS * (k + 1) for k, n in enumerate(dnets)}
    right = x + 32
    links = [n for n in unets if n in down]
    xl = {n: right + BUS * k for k, n in enumerate(links)}
    W = right + BUS * (len(links) + 2)
    wires, flags, syms, art, notes = [], [], [], [], []

    def put(p, X, y):
        sym, (dx, dy), _ = ASC_SYM[p.kind]
        syms.extend([f"SYMBOL {sym} {X - dx} {y - dy} R0", f"SYMATTR InstName {p.ref}", f"SYMATTR Value {p.value}"])

    for c, X in zip(cols, xs):
        y = y0
        for k, p in enumerate(c["parts"]):
            put(p, X, y)
            if k == 0 and p.a == "GND":
                wires.append((X, y, X, y - 32))
                flags.append((X, y - 32, "0"))
            if k + 1 < len(c["parts"]):
                wires.append((X, y + SPAN[p.kind], X, y + ROW))
                y += ROW
            else:
                y += SPAN[p.kind]
        for r, n in c["taps"]:                      # joint -> right -> up to the block's pin
            jy = y0 + ROW * r
            wires += [(X, jy, X - TAP, jy), (X - TAP, jy, X - TAP, yu[n])]
        if c["parts"][0].a in lone:               # just up to its pin: nothing else is on that net
            wires.append((X, y0, X, edge if _group(c["parts"][0]) else y0 - 32))
        elif c["parts"][0].a != "GND":
            wires.append((X, y0, X, yu[c["parts"][0].a]))
        if c["parts"][-1].b == "GND":
            g = _group(c["parts"][0])
            if g and gin[g][0] != X:
                wires.append((X, y, X, ylow + 24))   # joins the block's own GND line
            elif g and len(gin[g]) > 1:
                wires += [(X, y, X, ylow + 24), (X, ylow + 24, X, yg)]
            else:
                wires.append((X, y, X, yg))
        else:
            wires.append((X, y, X, yd[c["parts"][-1].b]))
    for nets, ys in ((up, yu), (down, yd)):
        for n, px in nets.items():
            pts = sorted(set(px + ([xl[n]] if n in xl else [])))
            wires += [(a, ys[n], b, ys[n]) for a, b in zip(pts, pts[1:])]
            flags.append((pts[0], ys[n], node(n)))   # names the wire (V(a0) in plots); the wire joins it
    for n in links:
        wires.append((xl[n], yu[n], xl[n], yd[n]))
    for g, px in gin.items():                       # inside a block: all its GND ends on one line
        wires += [(a, ylow + 24, b, ylow + 24) for a, b in zip(px, px[1:])]
    if gnd:                                         # one GND wire, one ground symbol
        g0 = min(gnd) - 96
        pts = sorted(set(gnd + [g0]))
        wires += [(a, yg, b, yg) for a, b in zip(pts, pts[1:])]
        wires.append((g0, yg, g0, yg + 32))
        flags.append((g0, yg + 32, "0"))
        art.append(f"TEXT {g0 + 28} {yg + 40} Left 1 ;GND")
    # the blocks, drawn with plain lines: outline, pins on the top edge (and GND at the bottom), name
    bname = BOARDS.get(board.lower(), board) if board else "Arduino"
    blocks = {}
    for c, X in zip(cols, xs):
        g = _group(c["parts"][0])
        if g:
            blocks.setdefault(g, []).append((c, X))
    for g, members in blocks.items():
        x1 = members[0][1] - 224
        x2 = members[-1][1] + 128
        art.append(f"RECTANGLE Normal {x1} {edge} {x2} {bottom} {0 if g == 'Arduino' else 1}")   # LTspice: 0 solid, 1 dashed
        if g == "Arduino":   # a board look: the USB socket on the left edge
            art += [f"RECTANGLE Normal {x1 - 80} {edge + 32} {x1} {edge + 96} 0",
                    f"TEXT {x1 - 64} {edge + 64} Left 1 ;USB"]
        pins = []
        for c, X in members:
            if c["parts"][0].a != "GND":
                pins.append((X, c["parts"][0].a))
            pins += [(X - TAP, n) for _, n in c["taps"]]
        for px, n in pins:
            name = (("D" + n) if n.isdigit() else n) if g == "Arduino" else sh.pin_names.get((g, n), n)
            art += [f"RECTANGLE Normal {px - 8} {edge - 8} {px + 8} {edge + 8} 0",
                    f"TEXT {px + 14} {edge + 22} Left 1 ;{name}"]
        gx = next((X for c, X in members if c["parts"][-1].b == "GND"), None)
        if gx is not None:
            art += [f"RECTANGLE Normal {gx - 8} {bottom - 8} {gx + 8} {bottom + 8} 0",
                    f"TEXT {gx + 14} {bottom + 30} Left 1 ;GND"]
        words, rows = (f"{bname} board" if g == "Arduino" else f"{g} module").split(), [""]
        for w in words:                              # wrap the name to fit the margin
            rows[-1:] = [rows[-1] + " " + w] if len(rows[-1] + w) < 14 else [rows[-1], w]
        ty = max([y0 + ROW * r for c, _ in members for r, _ in c["taps"]], default=edge + 88) + 48
        for k, t in enumerate(r.strip() for r in rows if r.strip()):   # below any tap wire
            art.append(f"TEXT {x1 + 16} {ty + 30 * k} Left 2 ;{t}")
    lines = ["Version 4", f"SHEET 1 {W} {max(yd.values(), default=yg) + 520}"]
    lines += [f"WIRE {a} {b} {c} {d}" for a, b, c, d in wires]
    lines += [f"FLAG {a} {b} {n}" for a, b, n in flags]
    lines += syms + art
    lines.append(f"TEXT 96 48 Left 3 ;{sh.title}")
    lines.append(f"TEXT 96 96 Left 1 ;Inside the board: an OUTPUT pin is a 5 V source, an INPUT pin (ADC) is 100Meg to GND. "
                 "Press Run, then click a wire to see its voltage.")
    y = max(yd.values(), default=yg) + 96
    for p in sh.parts:
        if p.caption:
            cap = ("Arduino " + p.caption.replace(" high", " HIGH = 5 V").replace(" input", " input (ADC)")
                   if p.board and p.caption.startswith("pin ") else p.caption)
            lines.append(f"TEXT 96 {y} Left 1 ;{p.ref}  {p.value}  {cap}")
            y += 32
    y += 24
    for d in [_tran(sh), *([".param Rsoil=10k", sh.steps] if sh.steps else []),
              *([LED_MODEL] if any(p.kind == "D" for p in sh.parts) else [])]:
        lines.append(f"TEXT 96 {y} Left 2 !{d}")
        y += 40
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ SVG: the .asc drawn the LTspice way

LT_BG, LT_SYM, LT_WIRE, LT_TXT = "#c0c0c0", "#00007f", "#0000c8", "#0000ff"


def asc_svg(asc: str) -> str:
    """Draw an .asc file as LTspice shows it (grey sheet, navy symbols, blue wires and comments,
    black net labels and directives, ground triangles, junction dots): same geometry as the file."""
    wires, flags, syms, texts, art = [], [], [], [], []
    cur = None
    for l in asc.splitlines():
        f = l.split(" ")
        if f[0] == "WIRE":
            wires.append(tuple(map(int, f[1:5])))
        elif f[0] == "FLAG":
            flags.append((int(f[1]), int(f[2]), f[3]))
        elif f[0] == "SYMBOL":
            cur = {"sym": f[1], "x": int(f[2]), "y": int(f[3]), "name": "", "value": ""}
            syms.append(cur)
        elif f[0] == "SYMATTR" and cur is not None:
            cur["name" if f[1] == "InstName" else "value" if f[1] == "Value" else f[1]] = " ".join(f[2:])
        elif f[0] in ("RECTANGLE", "LINE"):     # plain drawing: no current, just the picture
            art.append((f[0], *map(int, f[2:6]), int(f[6]) if len(f) > 6 else 0))
        elif f[0] == "TEXT":
            texts.append((int(f[1]), int(f[2]), int(f[4]), " ".join(f[5:])))
    xs = [v for w in wires for v in (w[0], w[2])] + [s["x"] + 40 for s in syms] + [t[0] for t in texts] + [96] + [r[3] for r in art]
    ys = [v for w in wires for v in (w[1], w[3])] + [t[1] for t in texts] + [32]
    W = max(xs + [t[0] + 9 * len(t[3]) for t in texts]) + 60
    H = max(ys) + 50
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         f'style="background:{LT_BG};font-family:Arial,Helvetica,sans-serif">',
         f'<rect width="{W}" height="{H}" fill="{LT_BG}"/>']
    for kind, a, b, c, d, style in art:
        dash = {1: ' stroke-dasharray="12 8"', 2: ' stroke-dasharray="3 6"'}.get(style, "")
        if kind == "LINE":
            o.append(f'<line x1="{a}" y1="{b}" x2="{c}" y2="{d}" stroke="{LT_SYM}" stroke-width="2"{dash}/>')
        else:
            o.append(f'<rect x="{min(a, c)}" y="{min(b, d)}" width="{abs(c - a)}" height="{abs(d - b)}" fill="none" '
                     f'stroke="{LT_SYM}" stroke-width="2.5"{dash}/>')
    for a, b, c, d in wires:
        o.append(f'<line x1="{a}" y1="{b}" x2="{c}" y2="{d}" stroke="{LT_WIRE}" stroke-width="2.5"/>')
    ends = {}
    for a, b, c, d in wires:
        for p in ((a, b), (c, d)):
            ends[p] = ends.get(p, 0) + 1
    for s in syms:      # a part's pin counts as a wire end too
        kind = next((k for k, v in ASC_SYM.items() if v[0] == s["sym"]), None)
        if kind:
            for dx, dy in ASC_SYM[kind][1:]:
                p = (s["x"] + dx, s["y"] + dy)
                if p in ends:
                    ends[p] += 1
    for (a, b), n in ends.items():   # LTspice puts a dot where three or more wires meet
        on_mid = sum(1 for w in wires if (w[0] == w[2] == a and min(w[1], w[3]) < b < max(w[1], w[3]))
                     or (w[1] == w[3] == b and min(w[0], w[2]) < a < max(w[0], w[2])))
        if n + 2 * on_mid >= 3:
            o.append(f'<rect x="{a - 5}" y="{b - 5}" width="10" height="10" fill="{LT_WIRE}"/>')
    g = f'stroke="{LT_SYM}" stroke-width="2.5" fill="none"'
    for s in syms:
        x, y = s["x"], s["y"]
        if s["sym"] == "res":
            o.append(f'<path {g} d="M{x + 16} {y + 16}V{y + 32}L{x} {y + 40}L{x + 32} {y + 56}L{x} {y + 72}'
                     f'L{x + 32} {y + 88}L{x + 16} {y + 96}"/>')
            tx, ty = x + 40, y + 44
        elif s["sym"] == "voltage":
            o.append(f'<path {g} d="M{x} {y + 16}V{y + 24}M{x} {y + 88}V{y + 96}"/><circle {g} cx="{x}" cy="{y + 56}" r="32"/>'
                     f'<path {g} d="M{x - 8} {y + 44}h16M{x} {y + 36}v16M{x - 8} {y + 70}h16"/>')
            tx, ty = x + 40, y + 44
        elif s["sym"] == "diode":
            o.append(f'<path {g} d="M{x + 16} {y}V{y + 16}M{x} {y + 16}H{x + 32}L{x + 16} {y + 48}Z'
                     f'M{x} {y + 48}H{x + 32}M{x + 16} {y + 48}V{y + 64}"/>')
            tx, ty = x + 40, y + 28
        else:   # cap
            o.append(f'<path {g} d="M{x + 16} {y}V{y + 24}M{x} {y + 24}H{x + 32}M{x} {y + 36}H{x + 32}M{x + 16} {y + 36}V{y + 64}"/>')
            tx, ty = x + 40, y + 28
        o.append(f'<text x="{tx}" y="{ty}" font-size="17" font-weight="bold" fill="#000">{escape(s["name"])}</text>')
        o.append(f'<text x="{tx}" y="{ty + 24}" font-size="17" font-weight="bold" fill="#000">{escape(s["value"])}</text>')
    for x, y, n in flags:
        if n == "0":
            o.append(f'<path {g} d="M{x - 16} {y}H{x + 16}L{x} {y + 16}Z"/>')
        else:
            o.append(f'<text x="{x + 6}" y="{y - 8}" font-size="17" font-weight="bold" fill="#000">{escape(n)}</text>')
    for x, y, size, t in texts:
        fs = {1: 13, 2: 17, 3: 26}.get(size, 17)
        directive = t.startswith("!")
        o.append(f'<text x="{x}" y="{y + fs * 0.4:.0f}" font-size="{fs}" font-weight="bold" '
                 f'fill="{"#000" if directive else LT_TXT}">{escape(t[1:])}</text>')
    o.append("</svg>")
    return "".join(o)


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
