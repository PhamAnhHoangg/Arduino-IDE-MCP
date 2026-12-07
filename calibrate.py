"""Servo / DC motor calibrator.

1. calibrator_sketch(): a small sketch that obeys Serial commands
     S<angle>  move the servo        D<duty>  set motor duty
     R         reply "R <sense> <encoder>"   ?  reply "CAL READY"
2. sweep_servo() / sweep_motor(): step through angles or duties through a
   `ask(command) -> reply line` function and find where the part stalls
   (current sense rises) or starts turning (encoder moves).
3. write_limits(): put PREFIX_MIN / PREFIX_MAX constants into the user's sketch.

Without a sense pin or encoder there is no feedback: the sweep only moves, and
the person watching says where the servo stopped or buzzed.
"""
import re
from pathlib import Path
from statistics import median


def calibrator_sketch(kind: str = "servo", driver: str = "pin", pin: int = 9, sense_pin: str = "",
                      channel: int = 1) -> str:
    """kind: servo | motor. driver: pin (Servo lib / analogWrite) | carrier (Arduino Motor Carrier,
    channel 1-4 = servo1..4 or M1..M4; encoder1/2 read for M1/M2)."""
    carrier = driver == "carrier"
    head = ["// Calibrator made by arduino-mcp `calibrate`. Re-upload your own sketch when done.",
            "#include <ArduinoMotorCarrier.h>" if carrier else ("#include <Servo.h>" if kind == "servo" else "")]
    glob, setup, move, duty, enc = [], [], "", "", "0"
    if kind == "servo":
        if carrier:
            move = f"servo{channel}.setAngle(v);"
        else:
            glob.append("Servo s;")
            setup.append(f"s.attach({pin});")
            move = "s.write(v);"
    else:
        if carrier:
            duty = f"M{channel}.setDuty(v);"
            if channel in (1, 2):
                enc = f"encoder{channel}.getRawCount()"
        else:
            setup.append(f"pinMode({pin}, OUTPUT);")
            duty = f"analogWrite({pin}, constrain(v, 0, 255));"
    if carrier:
        setup.insert(0, "controller.begin();")
    sense = f"analogRead({sense_pin})" if sense_pin else "-1"
    return "\n".join([*[h for h in head if h], *glob, "",
                      "void setup() {", "  Serial.begin(115200);", *[f"  {s}" for s in setup],
                      '  Serial.println("CAL READY");', "}", "",
                      "void loop() {",
                      *(["  controller.ping();"] if carrier else []),
                      "  if (!Serial.available()) return;",
                      "  String c = Serial.readStringUntil('\\n');",
                      "  c.trim();",
                      "  if (c.length() == 0) return;",
                      "  long v = c.substring(1).toInt();",
                      f"  if (c[0] == 'S') {{ {move or 'v = -1;'} Serial.print(\"OK S \"); Serial.println(v); }}",
                      f"  else if (c[0] == 'D') {{ {duty or 'v = -1;'} Serial.print(\"OK D \"); Serial.println(v); }}",
                      f"  else if (c[0] == 'R') {{ Serial.print(\"R \"); Serial.print({sense}); Serial.print(\" \"); Serial.println((long){enc}); }}",
                      '  else if (c[0] == \'?\') Serial.println("CAL READY");',
                      "}", ""])


def parse_r(line: str) -> tuple[float, float] | None:
    m = re.search(r"\bR\s+(-?\d+(?:\.\d+)?)\s+(-?\d+)", line or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def _read(ask, settle_cmd: str, samples: int = 3) -> tuple[float, float] | None:
    ask(settle_cmd)
    vals = [parse_r(ask("R")) for _ in range(samples)]
    vals = [v for v in vals if v]
    if not vals:
        return None
    return median(v[0] for v in vals), vals[-1][1]


def sweep_servo(ask, lo: int = 0, hi: int = 180, step: int = 5, center: int = 90,
                rise: float = 0.0, margin: int = 3) -> dict:
    """Walk from the center down to lo and up to hi. With a sense pin, stop a
    direction when the reading rises `rise` above the resting value (stall),
    and back off `margin` degrees. Returns {min, max, feedback, log}."""
    log = []
    r0 = _read(ask, f"S{center}")
    feedback = bool(r0) and r0[0] >= 0
    base = r0[0] if feedback else 0
    if feedback and not rise:
        rise = max(base * 0.5, 40)  # analog counts: half again the resting value, at least 40
    limits = {}
    for direction, end in ((-1, lo), (1, hi)):
        found = end
        a = center
        while (a - end) * direction < 0:
            a = max(end, a - step) if direction < 0 else min(end, a + step)
            r = _read(ask, f"S{a}")
            log.append((a, r[0] if r else None))
            if feedback and r and r[0] - base >= rise:
                found = a - direction * (step + margin)
                break
        limits["min" if direction < 0 else "max"] = int(max(lo, min(hi, found)))
        ask(f"S{center}")
    return {**limits, "feedback": feedback, "base": base, "rise": rise, "log": log}


def sweep_motor(ask, top: int = 100, step: int = 5, moved: int = 3) -> dict:
    """Ramp duty from 0 up; the first duty where the encoder count moves by
    `moved` counts is the minimum duty that turns the motor (dead band)."""
    log, start = [], None
    first = _read(ask, "D0")
    feedback = bool(first)
    last_enc = first[1] if first else 0
    d = 0
    while d < top:
        d = min(top, d + step)
        r = _read(ask, f"D{d}")
        log.append((d, r[1] if r else None))
        if r and abs(r[1] - last_enc) >= moved:
            start = d
            break
        if r:
            last_enc = r[1]
    ask("D0")
    return {"min": start, "max": top, "feedback": feedback and start is not None, "log": log}


def write_limits(ino: Path, prefix: str, lo: int, hi: int) -> str:
    """Put `const int PREFIX_MIN = lo;` and `..._MAX` into the sketch (replaced if there)."""
    prefix = re.sub(r"\W+", "_", prefix).strip("_").upper() or "SERVO"
    src = ino.read_text(encoding="utf-8", errors="replace")
    changed = []
    for suffix, val in (("MIN", lo), ("MAX", hi)):
        name = f"{prefix}_{suffix}"
        pat = re.compile(rf"^(\s*(?:const\s+)?(?:int|long|byte|uint8_t|short)\s+{name}\s*=\s*)-?\d+(\s*;.*)$", re.M)
        if pat.search(src):
            src = pat.sub(rf"\g<1>{val}\g<2>", src, count=1)
        else:
            changed.append(f"const int {name} = {val};")
    if changed:
        block = "// calibrated by arduino-mcp `calibrate`\n" + "\n".join(changed) + "\n"
        incs = list(re.finditer(r"^#include.*$", src, re.M))
        at = incs[-1].end() + 1 if incs else 0
        src = src[:at] + ("\n" if incs else "") + block + ("" if incs else "\n") + src[at:]
    ino.write_text(src, encoding="utf-8")
    return f"{prefix}_MIN = {lo}, {prefix}_MAX = {hi}"
