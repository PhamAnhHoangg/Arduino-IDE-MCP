// Arduino MCP add-on for Arduino IDE 2 (a VS Code extension; Arduino IDE 2 runs them).
// 1. "Project dashboard" button (bottom bar): opens <sketch>_dashboard.html of the open sketch in a
//    panel beside the code, with buttons: Check wiring, Compile, Live plot, Simulate, Ask Claude.
//    (No Upload button: the IDE's own Upload arrow, top left, does that.)
// 2. Live wiring check: every save re-checks the sketch's pins against wiring.json, rebuilds the
//    dashboard and shows a green or red "Wiring" badge in the bottom bar.
// 3. "Projects" button (bottom bar): all projects in Documents/arduino-mcp-sketches; pick one to open
//    it in the IDE with its dashboard. (Not a sidebar: Arduino IDE 2.3 hung at start with one.)
// 4. "Ask Claude" (bottom bar and dashboard): a chat beside the code. Claude (the Claude Code CLI on
//    this PC, run in the background in the sketch folder) answers questions about the code and edits
//    it directly; after an edit the sketch is compiled, and errors can go back to Claude in one click.
// Nothing opens by itself, and nothing takes the keyboard: work runs in a hidden background process
// (the plugin's own Python, from config.json written at install).
const vscode = require("vscode");
const fs = require("fs");
const os = require("os");
const path = require("path");
const cp = require("child_process");

let panel = null, panelFolder = null, watcher = null, badge = null, busy = false;
let config = {};
try { config = JSON.parse(fs.readFileSync(path.join(__dirname, "config.json"), "utf8")); } catch (e) { }
const SKETCHES = config.sketches || path.join(os.homedir(), "Documents", "arduino-mcp-sketches");

function isSketch(dir) {
  try { return fs.readdirSync(dir).some((f) => f.endsWith(".ino")); } catch (e) { return false; }
}

function sketchFolder() {
  const ed = vscode.window.activeTextEditor;
  if (ed && ed.document && ed.document.uri.scheme === "file") {
    const dir = path.dirname(ed.document.uri.fsPath);
    if (isSketch(dir)) return dir;
  }
  const ws = vscode.workspace.workspaceFolders;
  return ws && ws.length ? ws[0].uri.fsPath : null;
}

// ---- background runs of the plugin (hidden window, never focus) ----
function run(args, timeoutMs) {
  return new Promise((resolve) => {
    if (!config.python || !config.server || !fs.existsSync(config.server)) {
      resolve({ ok: false, text: "The Arduino MCP plugin moved (it was updated). Ask Claude: \"install the dashboard add-on again\"." });
      return;
    }
    cp.execFile(config.python, [config.server, ...args],
      { windowsHide: true, timeout: timeoutMs || 120000, maxBuffer: 8 * 1024 * 1024,
        env: Object.assign({}, process.env, { PYTHONIOENCODING: "utf-8" }) },
      (err, stdout) => {
        const line = (stdout || "").split(/\r?\n/).reverse().find((l) => l.startsWith("ARDUINO_MCP_RESULT "));
        if (!line) { resolve({ ok: false, text: (err && err.message) || "no answer from the plugin" }); return; }
        try { resolve(JSON.parse(line.slice(19))); } catch (e) { resolve({ ok: false, text: line }); }
      });
  });
}

// ---- live wiring check ----
async function check(folder, quiet) {
  if (!folder || !isSketch(folder) || busy) return null;
  busy = true;
  badge.text = "$(sync~spin) Wiring";
  badge.show();
  const r = await run(["--ide-check", folder], 120000);
  busy = false;
  const n = (r.problems || []).length;
  badge.text = r.ok ? "$(pass) Wiring OK" : `$(warning) Wiring: ${n || "?"} problem${n === 1 ? "" : "s"}`;
  badge.tooltip = r.ok ? "Pins and wiring match. Click for the dashboard."
    : (r.problems || [r.text || ""]).join("\n") + "\n\nClick for the dashboard.";
  badge.backgroundColor = r.ok ? undefined : new vscode.ThemeColor("statusBarItem.errorBackground");
  if (!quiet && !r.ok && n) vscode.window.setStatusBarMessage(`Wiring: ${r.problems[0]}`, 8000);
  return r;
}

// ---- dashboard panel ----
function hint(name) {
  return `<!doctype html><html><body style="font:15px system-ui,sans-serif;background:radial-gradient(circle at 1px 1px,rgba(120,220,205,.13) 1.2px,transparent 1.6px) 0 0/22px 22px,radial-gradient(900px 520px at 88% -8%,rgba(28,120,128,.45),transparent 62%),radial-gradient(700px 480px at -10% 110%,rgba(90,60,180,.28),transparent 60%),linear-gradient(160deg,#07131a,#0c1d27 55%,#09151e);background-attachment:fixed;color:#e6f4f1;padding:24px;min-height:100vh;margin:0">
<h2>No dashboard for ${name} yet</h2><p>Click <b>Check wiring</b> above, or ask Claude: <b>"show my ${name}"</b>.</p></body></html>`;
}

const BAR = `<div id="mcpbar" style="position:relative;z-index:99;display:flex;gap:6px;align-items:center;flex-wrap:wrap;
padding:7px 10px;background:rgba(7,19,26,.86);backdrop-filter:blur(8px);border-bottom:1px solid rgba(110,210,195,.25);font:13px system-ui,sans-serif">
<button data-a="check">Check wiring</button><button data-a="compile">Compile</button>
<button data-a="plot">Live plot (20 s)</button>
<button data-a="sim">Simulate (LTspice)</button><button data-a="openlt">Open in LTspice</button>
<button data-a="claude" class="ai">✦ Ask Claude</button>
<span id="mcpmsg" style="color:#8fbcb8;margin-left:6px"></span></div>
<pre id="mcpout" style="display:none;margin:0;padding:8px 12px;max-height:30vh;overflow:auto;background:#050e13;
color:#d6efe9;font:12px ui-monospace,Consolas,monospace;white-space:pre-wrap;border-bottom:1px solid rgba(110,210,195,.25)"></pre>
<style>#mcpbar button{background:rgba(26,64,74,.85);color:#e6f4f1;border:1px solid rgba(110,210,195,.35);border-radius:8px;padding:5px 11px;cursor:pointer;transition:background .15s,box-shadow .15s}
#mcpbar button:hover{background:rgba(52,209,191,.25);box-shadow:0 0 10px rgba(52,209,191,.35)}#mcpbar button.ai{background:linear-gradient(90deg,#14b8a6,#7c3aed);border-color:#a78bfa;font-weight:600}#mcpbar button:disabled{opacity:.5;cursor:wait}</style>
<script>(function(){const vs=acquireVsCodeApi();const bar=document.getElementById("mcpbar");
const tabs=()=>[...document.querySelectorAll("nav button")];
window.addEventListener("load",()=>{tabs().forEach(b=>{if(b.textContent==="Code")b.style.display="none";
b.addEventListener("click",()=>vs.setState({tab:b.textContent}));});
const st=vs.getState();const t=st&&tabs().find(b=>b.textContent===st.tab);if(t)t.click();});
bar.addEventListener("click",e=>{const a=e.target.dataset&&e.target.dataset.a;if(!a)return;
if(a==="claude"){vs.postMessage({a});return;}
if(a==="sim")vs.setState({tab:"Pro schematic + LTspice"});
bar.querySelectorAll("button").forEach(b=>b.disabled=true);document.getElementById("mcpmsg").textContent="working...";
vs.postMessage({a});});
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("a.dl");if(!d)return;
e.preventDefault();vs.postMessage({a:"open",file:d.getAttribute("download")});},true);
window.addEventListener("message",e=>{const m=e.data||{};if(m.type!=="done")return;
if(m.tab){vs.setState({tab:m.tab});const t=tabs().find(b=>b.textContent===m.tab);if(t)t.click();}
bar.querySelectorAll("button").forEach(b=>b.disabled=false);document.getElementById("mcpmsg").textContent=m.title||"";
const o=document.getElementById("mcpout");o.style.display=m.text?"block":"none";o.textContent=m.text||"";});})();</script>`;

// Your own picture behind the dashboard and the chat: background.jpg / .png / .webp / .gif in the
// projects folder (Documents/arduino-mcp-sketches), or config.json "background". A dark tint on top
// keeps the text readable. No picture = the built-in teal dot grid.
const BG_TYPES = { ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif" };
function backgroundFile() {
  const cands = [config.background].concat(Object.keys(BG_TYPES).map((e) => path.join(SKETCHES, "background" + e)));
  return cands.find((f) => f && BG_TYPES[path.extname(f).toLowerCase()] && fs.existsSync(f)) || null;
}
function backgroundCss() {
  const f = backgroundFile();
  if (!f) return "";
  try {
    if (fs.statSync(f).size > 15 * 1024 * 1024) return "";
    const uri = `data:${BG_TYPES[path.extname(f).toLowerCase()]};base64,` + fs.readFileSync(f).toString("base64");
    return `<style>html body{background:linear-gradient(rgba(7,19,26,.66),rgba(7,19,26,.82)),url("${uri}") center/cover fixed no-repeat !important}</style>`;
  } catch (e) { return ""; }
}

function withBar(html) {
  const top = BAR + backgroundCss();
  const i = html.search(/<body[^>]*>/i);
  if (i < 0) return top + html;
  const j = html.indexOf(">", i) + 1;
  return html.slice(0, j) + top + html.slice(j);
}

function load(folder) {
  const name = path.basename(folder);
  const file = path.join(folder, `${name}_dashboard.html`);
  panelFolder = folder;
  panel.title = `${name} dashboard`;
  panel.webview.html = withBar(fs.existsSync(file) ? fs.readFileSync(file, "utf8") : hint(name));
  if (watcher) watcher.close();
  try {
    let t = null;
    watcher = fs.watch(folder, (ev, f) => {
      if (f && f.endsWith("_dashboard.html")) {
        clearTimeout(t);
        t = setTimeout(() => panel && panelFolder === folder && load(folder), 400);
      }
    });
  } catch (e) { watcher = null; }
}

async function action(a) {
  const folder = panelFolder;
  let title = "", text = "";
  if (a === "check") {
    const r = await check(folder);
    title = r && r.ok ? "Wiring OK" : "Wiring problems";
    text = r ? (r.problems || []).map((p) => "- " + p).join("\n") || "Pins and wiring match." : "";
  } else if (a === "claude") {
    return chat(folder);
  } else if (a === "openlt") {
    openFile(path.basename(folder) + ".asc");
    title = "Opening in LTspice";
  } else {
    const tool = { compile: ["check_sketch", { sketch_path: folder }],
      plot: ["plot", { action: "start", seconds: 20, name: path.basename(folder) }],
      sim: ["ltspice", { sketch_path: folder }] }[a];
    const r = await run(["--ide-run", tool[0], JSON.stringify(tool[1])], 300000);
    text = r.text || "";
    title = { compile: "Compile", plot: "Live plot", sim: "Simulation" }[a] + (r.ok ? ": done" : ": see below");
    const page = (text.match(/[A-Za-z]:[\\/][^\s"']+\.html|\/[^\s"']+\.html/) || [])[0];
    if (a === "plot" && page && fs.existsSync(page)) showPage(page, "Live plot");
  }
  if (panel) panel.webview.postMessage({ type: "done", title, text, tab: a === "sim" ? "Pro schematic + LTspice" : undefined });
}

// "Download" links in the dashboard (LTspice .asc, .cir, .svg): inside the IDE, open the file
// with its program instead (LTspice for .asc). Only on click, only files of the open project.
function openFile(name) {
  const f = panelFolder && name && path.join(panelFolder, path.basename(name));
  if (f && fs.existsSync(f)) vscode.env.openExternal(vscode.Uri.file(f));
  else vscode.window.setStatusBarMessage(`Not found: ${name}`, 5000);
}

function showPage(file, title) {
  const p = vscode.window.createWebviewPanel("arduinoMcpPage", title,
    { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true }, { enableScripts: true });
  p.webview.html = fs.readFileSync(file, "utf8");
}

function open(folder) {
  folder = folder || sketchFolder();
  if (!folder) {
    vscode.window.showInformationMessage("Open a sketch first, then click Project dashboard.");
    return;
  }
  if (!panel) {
    panel = vscode.window.createWebviewPanel("arduinoMcpDashboard", "Project dashboard",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
      { enableScripts: true, retainContextWhenHidden: true });
    panel.onDidDispose(() => { panel = null; if (watcher) watcher.close(); watcher = null; });
    panel.webview.onDidReceiveMessage((m) => {
      if (m && m.a === "open") return openFile(m.file);
      if (m && m.a) action(m.a);
    });
  } else {
    panel.reveal(vscode.ViewColumn.Beside, true);
  }
  load(folder);
}

// ---- Ask Claude: a chat beside the code (Claude Code CLI, headless, in the sketch folder) ----
let chatPanel = null, chatFolder = null, chatSession = null, chatProc = null, lastErrors = "";

function findClaude() {
  const cands = [config.claude, process.env.CLAUDE_CLI,
    path.join(os.homedir(), ".local", "bin", process.platform === "win32" ? "claude.exe" : "claude"),
    process.env.APPDATA && path.join(process.env.APPDATA, "npm", "claude.cmd"),
    "/usr/local/bin/claude", "/opt/homebrew/bin/claude"];
  const hit = cands.find((c) => c && fs.existsSync(c));
  if (hit) return hit;
  try {
    const out = cp.execFileSync(process.platform === "win32" ? "where" : "which", ["claude"],
      { windowsHide: true, encoding: "utf8", timeout: 5000 });
    return out.split(/\r?\n/).map((l) => l.trim()).find((l) => l && fs.existsSync(l)) || null;
  } catch (e) { return null; }
}

const SYSTEM = [
  "You are inside Arduino IDE 2, helping a beginner with the Arduino sketch in the current folder.",
  "Answer short and plain. When asked to change or fix code, edit the files directly (Edit tool), keep",
  "the explaining header at the top of the .ino up to date (libraries needed, wiring, what it does,",
  "line index with [n] markers), and say in one or two lines what you changed and why.",
  "The board is in sketch.yaml (default_fqbn) and the wiring in wiring.json, when present.",
  "Never guess pins: read them from the code and wiring.json. Don't touch other folders."].join(" ");

function chatHtml() {
  return `<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;font:13px system-ui,Segoe UI,sans-serif;background:radial-gradient(circle at 1px 1px,rgba(120,220,205,.13) 1.2px,transparent 1.6px) 0 0/22px 22px,radial-gradient(900px 520px at 88% -8%,rgba(28,120,128,.45),transparent 62%),radial-gradient(700px 480px at -10% 110%,rgba(90,60,180,.28),transparent 60%),linear-gradient(160deg,#07131a,#0c1d27 55%,#09151e);background-attachment:fixed;color:#e6f4f1;display:flex;flex-direction:column;height:100vh}
#log{flex:1;overflow:auto;padding:10px 12px}.m{margin:0 0 10px;white-space:pre-wrap;line-height:1.45}
.you{background:rgba(52,209,191,.16);border:1px solid rgba(110,210,195,.3);border-radius:12px;padding:8px 10px;margin-left:24px}.cl{padding:2px 2px}.step{color:#8fbcb8;font-size:12px}
.err{color:#ff8a8a}.ok{color:#6ee7a8}code,pre{font-family:ui-monospace,Consolas,monospace;font-size:12px}
pre{background:#050e13;border-radius:8px;padding:8px;overflow:auto}
#quick{display:flex;gap:6px;flex-wrap:wrap;padding:6px 12px;border-top:1px solid rgba(110,210,195,.25);background:rgba(7,19,26,.6)}
button{background:rgba(26,64,74,.85);color:#e6f4f1;border:1px solid rgba(110,210,195,.35);border-radius:8px;padding:4px 10px;cursor:pointer;font:inherit}
button:hover{background:rgba(52,209,191,.25)}button.go{background:linear-gradient(90deg,#14b8a6,#7c3aed);border-color:#a78bfa;font-weight:600}
#in{display:flex;gap:6px;padding:8px 12px 12px;background:rgba(7,19,26,.6)}textarea{flex:1;resize:vertical;min-height:44px;background:rgba(5,14,19,.85);color:#e6f4f1;
border:1px solid rgba(110,210,195,.35);border-radius:8px;padding:8px;font:inherit}</style></head><body>
<div id="signin" style="display:none;padding:10px 12px;background:linear-gradient(90deg,rgba(20,184,166,.25),rgba(124,58,237,.3));border-bottom:1px solid #a78bfa">
<b>Sign in to Claude once</b> to use the chat here. It opens claude.ai in your browser; no terminal needed.
<div style="margin-top:8px"><button class="go" id="login">Sign in</button></div></div>
<div id="log"><div class="m step">Ask about your code, or tell Claude what to change. It edits the sketch directly,
then the sketch is compiled. Tip: select lines in the editor first to ask about just those.</div></div>
<div id="quick"><button data-q="Explain what this sketch does, section by section, for a beginner.">Explain the code</button>
<button data-q="Explain the lines I selected.">Explain selection</button>
<button data-q="fix">Fix compile errors</button><button data-q="Review this sketch for bugs and wiring mistakes, and fix what is clearly wrong.">Find bugs</button>
<button data-q="new">New chat</button><button data-q="stop">Stop</button></div>
<div id="in"><textarea id="t" placeholder="Ask Claude about this sketch... (Enter = send, Shift+Enter = new line)"></textarea>
<button class="go" id="send">Send</button></div>
<script>const vs=acquireVsCodeApi();const log=document.getElementById("log"),t=document.getElementById("t");
function add(cls,txt){const d=document.createElement("div");d.className="m "+cls;d.textContent=txt;log.appendChild(d);log.scrollTop=1e9;return d}
let cur=null;
function send(q){if(!q.trim())return;add("you",q);cur=null;vs.postMessage({q});}
document.getElementById("login").onclick=()=>vs.postMessage({cmd:"login"});
log.addEventListener("click",e=>{const a=e.target.closest("a");if(a){e.preventDefault();vs.postMessage({cmd:"url",url:a.dataset.u});}});
document.getElementById("send").onclick=()=>{send(t.value);t.value="";};
t.addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send(t.value);t.value="";}});
document.getElementById("quick").onclick=e=>{const q=e.target.dataset&&e.target.dataset.q;if(!q)return;
if(q==="new"||q==="stop"||q==="fix"){vs.postMessage({cmd:q});if(q==="new")log.innerHTML="";return;}send(q);};
window.addEventListener("message",e=>{const m=e.data||{};
if(m.text){if(!cur)cur=add("cl","");cur.textContent+=m.text;log.scrollTop=1e9;}
if(m.step){add("step",m.step);cur=null;}
if(m.done){cur=null;if(m.note)add(m.ok?"ok":"err",m.note);}
if(m.you)add("you",m.you);
if(m.login)document.getElementById("signin").style.display="block";
if(m.signedIn)document.getElementById("signin").style.display="none";
if(m.link){const d=add("step","");const a=document.createElement("a");a.href="#";a.dataset.u=m.link;a.textContent=m.label||m.link;
a.style.color="#c4b5fd";d.appendChild(a);}});</script></body></html>`;
}

function chatPost(m) { if (chatPanel) chatPanel.webview.postMessage(m); }

// The Claude CLI, started hidden (a .cmd from npm needs a shell; the .exe doesn't).
function spawnClaude(claude, args, opts) {
  const shell = /\.cmd$/i.test(claude);
  return cp.spawn(shell ? `"${claude}"` : claude, shell ? args.map((a) => `"${a.replace(/"/g, '\\"')}"`) : args,
    Object.assign({ windowsHide: true, shell, env: process.env }, opts || {}));
}

// Is Claude signed in on this PC? true / false / null (couldn't tell).
function signedIn(claude) {
  return new Promise((res) => {
    let out = "";
    const p = spawnClaude(claude, ["auth", "status", "--json"], { cwd: os.homedir() });
    const t = setTimeout(() => { try { p.kill(); } catch (e) { } res(null); }, 15000);
    p.stdout.on("data", (d) => { out += d.toString("utf8"); });
    p.on("error", () => { clearTimeout(t); res(null); });
    p.on("close", () => {
      clearTimeout(t);
      try { res(!!JSON.parse(out.slice(out.indexOf("{"))).loggedIn); } catch (e) { res(null); }
    });
  });
}

// Sign in from the panel: runs "claude auth login" hidden. It opens claude.ai in the browser; the
// link is shown in the panel too, and a code pasted in the panel goes to the login.
let loginProc = null;
function login() {
  const claude = findClaude();
  if (!claude || loginProc) return;
  chatPost({ step: "Signing in: your browser opens claude.ai. Sign in there and press Authorize." });
  const p = spawnClaude(claude, ["auth", "login", "--claudeai"], { cwd: os.homedir() });
  loginProc = p;
  let out = "", shown = false, asked = false;
  const seen = (d) => {
    out += d.toString("utf8");
    const url = (out.match(/https:\/\/\S+/) || [])[0];
    if (url && !shown && /\s/.test(out.slice(out.indexOf(url) + url.length, out.indexOf(url) + url.length + 1))) {
      shown = true;
      chatPost({ link: url, label: "Browser didn't open? Click here to sign in" });
    }
    if (!asked && /paste code/i.test(out)) {
      asked = true;
      chatPost({ step: "If claude.ai shows a code after signing in, paste it in the box below and press Send." });
    }
  };
  p.stdout.on("data", seen);
  p.stderr.on("data", seen);
  p.on("error", (e) => { loginProc = null; chatPost({ done: true, ok: false, note: "Sign-in didn't start: " + e.message }); });
  p.on("close", async () => {
    loginProc = null;
    const ok = await signedIn(claude);
    chatPost(ok ? { signedIn: true, done: true, ok: true, note: "✓ Signed in. Ask away." }
      : { login: true, done: true, ok: false, note: "Not signed in yet. Press Sign in to try again." });
  });
}

function context() {
  const ed = vscode.window.activeTextEditor;
  if (!ed || ed.document.uri.scheme !== "file") return "";
  const f = path.basename(ed.document.uri.fsPath);
  const sel = ed.selection;
  if (sel && !sel.isEmpty) {
    return `\n\n(The user selected lines ${sel.start.line + 1}-${sel.end.line + 1} of ${f}:\n` +
      ed.document.getText(sel) + "\n)";
  }
  return `\n\n(The user has ${f} open, cursor on line ${ed.selection.active.line + 1}.)`;
}

function ask(q) {
  const folder = chatFolder;
  const claude = findClaude();
  if (!claude) {
    chatPost({ done: true, ok: false, note: "Claude Code isn't installed on this PC, so Claude can't run here. " +
      "Install it (claude.ai/download or: npm install -g @anthropic-ai/claude-code), sign in once, then click Send again." });
    return;
  }
  if (loginProc) { loginProc.stdin.write(q.trim() + "\n"); chatPost({ step: "code sent to the sign-in" }); return; }
  if (chatProc) { chatPost({ done: true, ok: false, note: "Claude is still answering. Wait, or press Stop." }); return; }
  const args = ["-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
    "--allowedTools", "Read,Edit,Write,Glob,Grep", "--append-system-prompt", SYSTEM];
  if (chatSession) args.push("--resume", chatSession);
  const proc = spawnClaude(claude, args, { cwd: folder });
  chatProc = proc;
  let buf = "", edited = false, gotText = false, loginNeeded = false;
  proc.stdout.on("data", (d) => {
    buf += d.toString("utf8");
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (!line) continue;
      let ev; try { ev = JSON.parse(line); } catch (e) { continue; }
      if (ev.session_id) chatSession = ev.session_id;
      if (ev.type === "assistant" && ev.message && ev.message.content) {
        for (const c of ev.message.content) {
          if (c.type === "text" && c.text) { chatPost({ text: (gotText ? "\n" : "") + c.text }); gotText = true; }
          if (c.type === "tool_use") {
            const fp = c.input && (c.input.file_path || c.input.path || c.input.pattern) || "";
            const name = path.basename(String(fp));
            if (/^(Edit|Write|MultiEdit)$/.test(c.name)) { edited = true; chatPost({ step: `✎ changed ${name}` }); }
            else chatPost({ step: `… ${c.name === "Read" ? "reading" : "looking at"} ${name}` });
            gotText = false;
          }
        }
      }
      if (ev.type === "result" && ev.is_error) {
        const r = String(ev.result || "Claude stopped with an error.");
        loginNeeded = /not logged in|\/login|log ?in/i.test(r);
        chatPost({ done: true, ok: false, note: loginNeeded
          ? "Claude isn't signed in on this PC yet. Press Sign in above (one time), then Send again."
          : r, login: loginNeeded || undefined });
        if (chatProc === proc) chatProc = null;   // the answer is over: a next Send may start
      }
    }
  });
  let errTxt = "";
  proc.stderr.on("data", (d) => { errTxt += d.toString("utf8"); });
  proc.on("error", (e) => {
    if (chatProc === proc) chatProc = null;
    chatPost({ done: true, ok: false, note: "Claude didn't start: " + e.message });
  });
  proc.on("close", async (code) => {
    if (chatProc === proc) chatProc = null;
    if (loginNeeded) return;
    if (code && !gotText) {
      chatPost({ done: true, ok: false, note: (errTxt.trim().split("\n").slice(-3).join("\n")) ||
        `Claude stopped (code ${code}).` });
      return;
    }
    if (!edited) { chatPost({ done: true }); return; }
    chatPost({ step: "compiling the changed sketch..." });
    const r = await run(["--ide-run", "check_sketch", JSON.stringify({ sketch_path: folder })], 300000);
    lastErrors = r.ok ? "" : (r.text || "");
    if (!r.ok && /^Could not run it/.test(r.text || "")) {
      chatPost({ done: true, ok: false, note: "Changed. Compiling didn't run here: " + r.text }); return;
    }
    chatPost({ done: true, ok: r.ok, note: r.ok ? "✓ Compiles. Saved; press the IDE's Upload arrow (top left) to try it on the board."
      : "✗ It doesn't compile yet:\n" + (r.text || "").split("\n").slice(0, 12).join("\n") + "\nPress \"Fix compile errors\"." });
  });
  proc.stdin.write(q + context());
  proc.stdin.end();
}

function chat(folder) {
  folder = folder || panelFolder || sketchFolder();
  if (!folder) { vscode.window.showInformationMessage("Open a sketch first, then ask Claude."); return; }
  if (chatFolder !== folder) { chatSession = null; }
  chatFolder = folder;
  if (!chatPanel) {
    chatPanel = vscode.window.createWebviewPanel("arduinoMcpClaude", "Ask Claude",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: false },
      { enableScripts: true, retainContextWhenHidden: true });
    chatPanel.webview.html = chatHtml().replace("</head>", backgroundCss() + "</head>");
    const cl = findClaude();     // not signed in yet: show the Sign in button right away
    if (cl) signedIn(cl).then((ok) => { if (ok === false) chatPost({ login: true }); });
    chatPanel.onDidDispose(() => { chatPanel = null; if (chatProc) chatProc.kill(); chatProc = null; });
    chatPanel.webview.onDidReceiveMessage(async (m) => {
      if (!m) return;
      if (m.cmd === "stop") { if (chatProc) { chatProc.kill(); chatProc = null; } if (loginProc) { loginProc.kill(); loginProc = null; } chatPost({ done: true, ok: false, note: "Stopped." }); return; }
      if (m.cmd === "new") { chatSession = null; return; }
      if (m.cmd === "login") return login();
      if (m.cmd === "url" && /^https:\/\/(claude\.ai|console\.anthropic\.com|platform\.claude\.com)\//.test(m.url || "")) {
        return vscode.env.openExternal(vscode.Uri.parse(m.url));
      }
      if (m.cmd === "fix") {
        let errs = lastErrors;
        if (!errs) {
          chatPost({ step: "compiling to find the errors..." });
          const r = await run(["--ide-run", "check_sketch", JSON.stringify({ sketch_path: chatFolder })], 300000);
          if (r.ok) { chatPost({ done: true, ok: true, note: "✓ It already compiles: nothing to fix." }); return; }
          errs = r.text || "";
        }
        const q = "The sketch doesn't compile. Fix it. Compiler output:\n" + errs;
        chatPost({ you: "Fix compile errors" });
        return ask(q);
      }
      if (m.q) ask(m.q);
    });
  } else {
    chatPanel.reveal(vscode.ViewColumn.Beside, false);
  }
  chatPanel.title = `Ask Claude: ${path.basename(folder)}`;
}

// ---- projects list (a quick pick; Arduino IDE 2 hung at start with an own sidebar container) ----
function projectDirs() {
  try { return fs.readdirSync(SKETCHES).map((d) => path.join(SKETCHES, d)).filter(isSketch).sort(); } catch (e) { return []; }
}

async function pickProject() {
  const dirs = projectDirs();
  if (!dirs.length) { vscode.window.showInformationMessage("No projects yet: ask Claude to make one."); return; }
  const items = dirs.map((d) => {
    const name = path.basename(d);
    const dash = fs.existsSync(path.join(d, `${name}_dashboard.html`));
    return { label: (dash ? "$(dashboard) " : "$(file-code) ") + name, description: dash ? "dashboard" : "", detail: d, dir: d };
  });
  const pick = await vscode.window.showQuickPick(items, { placeHolder: "Open an Arduino MCP project and its dashboard" });
  if (pick) openProject(pick.dir);
}

async function openProject(dir) {
  const ino = fs.readdirSync(dir).find((f) => f === path.basename(dir) + ".ino") ||
    fs.readdirSync(dir).find((f) => f.endsWith(".ino"));
  if (ino) {
    try { await vscode.window.showTextDocument(vscode.Uri.file(path.join(dir, ino)), { preview: false }); } catch (e) { }
  }
  open(dir);
}

function activate(context) {
  const sub = (x) => context.subscriptions.push(x);
  sub(vscode.commands.registerCommand("arduinoMcp.dashboard", () => open()));
  sub(vscode.commands.registerCommand("arduinoMcp.checkWiring", () => check(sketchFolder())));
  sub(vscode.commands.registerCommand("arduinoMcp.openProject", openProject));
  sub(vscode.commands.registerCommand("arduinoMcp.projects", pickProject));
  sub(vscode.commands.registerCommand("arduinoMcp.askClaude", () => chat()));
  const ai = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 102);
  ai.text = "$(comment-discussion) Ask Claude";
  ai.tooltip = "Ask Claude about this sketch; it can fix the code directly";
  ai.command = "arduinoMcp.askClaude";
  ai.show();
  sub(ai);
  const proj = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 101);
  proj.text = "$(folder-library) Projects";
  proj.tooltip = "Arduino MCP: all your projects";
  proj.command = "arduinoMcp.projects";
  proj.show();
  sub(proj);

  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  item.text = "$(dashboard) Project dashboard";
  item.tooltip = "Arduino MCP: dashboard for the open sketch (wiring, schematic, parts, code)";
  item.command = "arduinoMcp.dashboard";
  item.show();
  sub(item);
  badge = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 99);
  badge.command = "arduinoMcp.dashboard";
  sub(badge);

  // live wiring check: on save of the sketch or its wiring.json
  let timer = null;
  sub(vscode.workspace.onDidSaveTextDocument((doc) => {
    const f = doc.uri.fsPath, dir = path.dirname(f);
    if (!/\.(ino|h|cpp|c)$/i.test(f) && path.basename(f) !== "wiring.json") return;
    if (!isSketch(dir)) return;
    clearTimeout(timer);
    timer = setTimeout(() => check(dir), 600);
  }));
  // first check for the open sketch, quietly, once the IDE has settled
  setTimeout(() => { const d = sketchFolder(); if (d && fs.existsSync(path.join(d, "wiring.json"))) check(d, true); }, 8000);
}

function deactivate() { if (watcher) watcher.close(); }

module.exports = { activate, deactivate, _chat: chat, _withBar: withBar, _chatHtml: chatHtml, _backgroundCss: backgroundCss };
