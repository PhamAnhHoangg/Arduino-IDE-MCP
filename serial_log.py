"""Serial logger: turn Serial output into a CSV file and a quick plot page.

Understands the same lines as the Arduino Serial Plotter:
  23.4,512          -> columns c1, c2
  dist:23.4 pot:512 -> columns dist, pot
"""
import csv
import html
import re
from pathlib import Path

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def parse_line(line: str) -> dict | None:
    line = line.strip()
    if not line or line.startswith("@PARTS"):
        return None
    m = re.match(rf"^@D\s+(\w+)\s+({_NUM})$", line)  # RosBridge data lines
    if m:
        return {m.group(1): float(m.group(2))}
    pairs = re.findall(rf"([A-Za-z_][\w.-]*)\s*[:=]\s*({_NUM})", line)
    if pairs:
        return {k: float(v) for k, v in pairs}
    toks = [t for t in re.split(r"[,\s;\t]+", line) if t]
    if toks and all(re.fullmatch(_NUM, t) for t in toks):
        return {f"c{i + 1}": float(t) for i, t in enumerate(toks)}
    return None


def to_rows(timed_lines: list[tuple[float, str]]) -> tuple[list[str], list[dict], int]:
    cols, rows, skipped = [], [], 0
    for t, line in timed_lines:
        d = parse_line(line)
        if d is None:
            skipped += bool(line.strip())
            continue
        for k in d:
            if k not in cols:
                cols.append(k)
        rows.append({"t": round(t, 3), **d})
    return cols, rows, skipped


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t", *cols])
        w.writeheader()
        for r in rows:
            w.writerow(r)


def stats(cols: list[str], rows: list[dict]) -> list[str]:
    out = []
    for c in cols:
        v = [r[c] for r in rows if c in r]
        if v:
            out.append(f"{c}: n={len(v)} min={min(v):g} max={max(v):g} mean={sum(v) / len(v):.4g} last={v[-1]:g}")
    return out


_COLORS = ["#2a78d6", "#e8743b", "#1fa187", "#c94fb6", "#d6b82a", "#6b6bd6", "#d64a4a", "#5aa02c"]


def plot_html(title: str, cols: list[str], rows: list[dict]) -> str:
    W, H, P = 900, 360, 44
    ts = [r["t"] for r in rows] or [0, 1]
    t0, t1 = min(ts), max(ts) if max(ts) > min(ts) else min(ts) + 1
    panels = []
    for i, c in enumerate(cols):
        pts = [(r["t"], r[c]) for r in rows if c in r]
        if not pts:
            continue
        lo, hi = min(v for _, v in pts), max(v for _, v in pts)
        if hi == lo:
            lo, hi = lo - 1, hi + 1
        xy = " ".join(f"{P + (t - t0) / (t1 - t0) * (W - 2 * P):.1f},{H - P - (v - lo) / (hi - lo) * (H - 2 * P):.1f}" for t, v in pts)
        col = _COLORS[i % len(_COLORS)]
        panels.append(f"""<section><h2><span style="background:{col}"></span>{html.escape(c)}</h2>
<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(c)} over time">
<line x1="{P}" y1="{H - P}" x2="{W - P}" y2="{H - P}" class="ax"/><line x1="{P}" y1="{P}" x2="{P}" y2="{H - P}" class="ax"/>
<text x="{P - 6}" y="{P + 4}" text-anchor="end">{hi:g}</text><text x="{P - 6}" y="{H - P}" text-anchor="end">{lo:g}</text>
<text x="{P}" y="{H - P + 18}">{t0:g} s</text><text x="{W - P}" y="{H - P + 18}" text-anchor="end">{t1:g} s</text>
<polyline fill="none" stroke="{col}" stroke-width="2" points="{xy}"/></svg></section>""")
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
:root{{--bg:#fbfbfa;--fg:#1d1d1b;--mute:#77756f;--line:#d9d7d0}}
@media (prefers-color-scheme:dark){{:root{{--bg:#161615;--fg:#ecebe6;--mute:#9a988f;--line:#3a3935}}}}
body{{background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif;margin:0 auto;max-width:960px;padding:16px}}
h1{{font-size:20px}}h2{{font-size:15px;display:flex;gap:8px;align-items:center}}h2 span{{width:12px;height:12px;border-radius:3px;display:inline-block}}
svg{{width:100%;height:auto}}text{{fill:var(--mute);font-size:12px}}.ax{{stroke:var(--line)}}p{{color:var(--mute)}}
</style></head><body><h1>{html.escape(title)}</h1><p>{len(rows)} samples over {t1 - t0:.1f} s</p>{''.join(panels) or '<p>No numbers found.</p>'}</body></html>"""
