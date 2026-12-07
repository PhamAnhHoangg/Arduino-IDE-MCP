"""Live Serial plotter: reads numbers from the board in a background thread and
shows them in a browser page that updates while the sketch runs.

Same line formats as the Arduino Serial Plotter (see serial_log.parse_line):
  23.4,512   dist:23.4 pot:512   @D us 23.4

start: Plotter(read, ...).start() -> http://127.0.0.1:<port>/
stop:  .stop() -> CSV + a saved plot page (static SVG), plus min/max/mean.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import serial_log as sl

MAX_ROWS = 200_000


class Plotter:
    def __init__(self, read, name: str, out_dir: Path, close=None, port: str = ""):
        self.read, self.close_fn, self.name, self.out_dir, self.port = read, close, name, Path(out_dir), port
        self.timed: list[tuple[float, str]] = []
        self.cols: list[str] = []
        self.rows: list[dict] = []
        self.skipped = 0
        self.error = ""
        self.t0 = time.time()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._server = None
        self.url = ""

    # ---- reading
    def feed(self, raw: str, t: float | None = None):
        """Add one Serial line (used by the reader thread, and by tests)."""
        t = (time.time() - self.t0) if t is None else t
        d = sl.parse_line(raw)
        with self._lock:
            self.timed.append((t, raw))
            if d is None:
                self.skipped += bool(raw.strip())
                return
            for k in d:
                if k not in self.cols:
                    self.cols.append(k)
            if len(self.rows) < MAX_ROWS:
                self.rows.append({"t": round(t, 3), **d})

    def _loop(self):
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self.read()
            except Exception as e:  # board unplugged, port closed
                self.error = f"{type(e).__name__}: {e}"
                break
            if not chunk:
                time.sleep(0.01)
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                self.feed(raw.decode("utf-8", errors="replace").rstrip("\r"))

    # ---- web page
    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            return {"cols": list(self.cols), "rows": self.rows[since:], "n": len(self.rows),
                    "skipped": self.skipped, "error": self.error, "running": not self._stop.is_set(),
                    "last_text": [l for _, l in self.timed[-6:]]}

    def _handler(self):
        plot = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # stdout is the MCP channel: stay quiet
                pass

            def do_GET(self):
                if self.path.startswith("/data"):
                    since = 0
                    if "since=" in self.path:
                        try:
                            since = int(self.path.split("since=")[1].split("&")[0])
                        except ValueError:
                            since = 0
                    body, ctype = json.dumps(plot.snapshot(since)).encode(), "application/json"
                else:
                    body, ctype = live_page(plot.name, plot.port).encode(), "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        return H

    def start(self, serve: bool = True) -> "Plotter":
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        if serve:
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
            self.url = f"http://127.0.0.1:{self._server.server_address[1]}/"
        return self

    def stop(self) -> dict:
        """Stop reading, close the port, save CSV + plot page. Returns paths and stats."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self.close_fn:
            try:
                self.close_fn()
            except Exception:
                pass
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        return self.save()

    def save(self) -> dict:
        csv_path = self.out_dir / f"{self.name}.csv"
        sl.write_csv(csv_path, self.cols, self.rows)
        page = csv_path.with_suffix(".html")
        page.write_text(sl.plot_html(self.name, self.cols, self.rows), encoding="utf-8")
        secs = self.rows[-1]["t"] - self.rows[0]["t"] if len(self.rows) > 1 else 0
        return {"csv": csv_path, "page": page, "rows": len(self.rows), "cols": list(self.cols),
                "skipped": self.skipped, "seconds": secs, "stats": sl.stats(self.cols, self.rows),
                "error": self.error}


def live_page(title: str, port: str = "") -> str:
    import html
    t = html.escape(title)
    return """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Live plot</title><style>
:root{--bg:#fbfbfa;--fg:#1d1d1b;--mute:#77756f;--line:#e4e2db;--card:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--mute:#9a988f;--line:#34332f;--card:#1f1f1d}}
*{box-sizing:border-box}body{background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif;margin:0 auto;max-width:1100px;padding:16px}
header{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:baseline}h1{font-size:20px;margin:0}
.mute{color:var(--mute)}#legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin:10px 0}
#legend label{display:flex;gap:6px;align-items:center;cursor:pointer}#legend i{width:12px;height:12px;border-radius:3px;display:inline-block}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px}
canvas{width:100%;height:420px;display:block}
.row{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}button,select{font:inherit;padding:4px 10px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--fg)}
pre{font:12px ui-monospace,monospace;color:var(--mute);white-space:pre-wrap;margin:8px 0 0}
</style></head><body>
<header><h1>""" + t + """</h1><span class="mute" id="status">connecting…</span></header>
<div class="row"><button id="pause">Pause</button>
<select id="win"><option value="10">last 10 s</option><option value="30" selected>last 30 s</option><option value="120">last 2 min</option><option value="0">everything</option></select></div>
<div id="legend"></div><div class="card"><canvas id="c"></canvas></div><pre id="raw"></pre>
<script>
const COLORS=["#2a78d6","#e8743b","#1fa187","#c94fb6","#d6b82a","#6b6bd6","#d64a4a","#5aa02c"];
let rows=[],cols=[],hidden=new Set(),paused=false,n=0,running=true;
const cv=document.getElementById('c'),ctx=cv.getContext('2d');
document.getElementById('pause').onclick=e=>{paused=!paused;e.target.textContent=paused?'Resume':'Pause'};
function css(v){return getComputedStyle(document.documentElement).getPropertyValue(v).trim()}
function legend(){const L=document.getElementById('legend');L.innerHTML='';cols.forEach((c,i)=>{const last=[...rows].reverse().find(r=>c in r);
 const l=document.createElement('label');l.innerHTML=`<input type=checkbox ${hidden.has(c)?'':'checked'}><i style="background:${COLORS[i%8]}"></i>${c} <span class=mute>${last?last[c]:''}</span>`;
 l.querySelector('input').onchange=e=>{e.target.checked?hidden.delete(c):hidden.add(c);draw()};L.appendChild(l)})}
function draw(){const dpr=devicePixelRatio||1,W=cv.clientWidth,H=cv.clientHeight;cv.width=W*dpr;cv.height=H*dpr;ctx.setTransform(dpr,0,0,dpr,0,0);
 ctx.clearRect(0,0,W,H);if(!rows.length)return;const win=+document.getElementById('win').value,tEnd=rows[rows.length-1].t,tStart=win?Math.max(rows[0].t,tEnd-win):rows[0].t;
 const vis=rows.filter(r=>r.t>=tStart),show=cols.filter(c=>!hidden.has(c));let lo=Infinity,hi=-Infinity;
 vis.forEach(r=>show.forEach(c=>{if(c in r){lo=Math.min(lo,r[c]);hi=Math.max(hi,r[c])}}));if(lo===Infinity)return;if(hi===lo){lo-=1;hi+=1}
 const pad=(hi-lo)*0.08;lo-=pad;hi+=pad;const P=48,x=t=>P+(t-tStart)/Math.max(tEnd-tStart,1e-6)*(W-P-12),y=v=>H-28-(v-lo)/(hi-lo)*(H-40);
 ctx.strokeStyle=css('--line');ctx.fillStyle=css('--mute');ctx.font='12px system-ui';ctx.lineWidth=1;
 for(let k=0;k<=4;k++){const v=lo+(hi-lo)*k/4,yy=y(v);ctx.beginPath();ctx.moveTo(P,yy);ctx.lineTo(W-12,yy);ctx.stroke();ctx.textAlign='right';ctx.fillText(+v.toPrecision(4),P-6,yy+4)}
 ctx.textAlign='left';ctx.fillText(tStart.toFixed(1)+' s',P,H-8);ctx.textAlign='right';ctx.fillText(tEnd.toFixed(1)+' s',W-12,H-8);
 ctx.lineWidth=2;cols.forEach((c,i)=>{if(hidden.has(c))return;ctx.strokeStyle=COLORS[i%8];ctx.beginPath();let first=true;
  vis.forEach(r=>{if(!(c in r))return;const X=x(r.t),Y=y(r[c]);first?ctx.moveTo(X,Y):ctx.lineTo(X,Y);first=false});ctx.stroke()})}
async function poll(){try{const d=await (await fetch('/data?since='+n,{cache:'no-store'})).json();
 if(!paused){rows=rows.concat(d.rows);n=d.n;if(rows.length>60000)rows=rows.slice(-60000);cols=d.cols;legend();draw()}
 document.getElementById('raw').textContent=d.last_text.join('\\n');
 document.getElementById('status').textContent=d.error?('stopped: '+d.error):(d.running?`live · ${d.n} samples""" + (f" · {html.escape(port)}" if port else "") + """`:`stopped · ${d.n} samples (saved)`);
 running=d.running&&!d.error}catch(e){document.getElementById('status').textContent='plotter stopped (the saved plot is next to the CSV)';running=false}
 if(running)setTimeout(poll,250)}
addEventListener('resize',draw);poll();
</script></body></html>"""
