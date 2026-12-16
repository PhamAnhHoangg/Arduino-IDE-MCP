// Arduino MCP add-on for Arduino IDE 2 (a VS Code extension; Arduino IDE 2 runs them).
// 1. "Project dashboard" button (bottom bar): opens <sketch>_dashboard.html of the open sketch in a
//    panel beside the code, with buttons: Check wiring, Compile, Live plot, Simulate, 3D live (RViz2), Gazebo, Background.
//    (No Upload button: the IDE's own Upload arrow, top left, does that.)
// 2. Live wiring check: every save re-checks the sketch's pins against wiring.json, rebuilds the
//    dashboard and shows a green or red "Wiring" badge in the bottom bar.
// 3. "Projects" button (bottom bar): all projects in Documents/arduino-mcp-sketches; pick one to open
//    it in the IDE with its dashboard. (Not a sidebar: Arduino IDE 2.3 hung at start with one.)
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
<button data-a="rviz" title="Live 3D view of the project in ROS 2 RViz2">3D live (RViz2)</button>
<button data-a="gazebo" title="RViz2 plus a Gazebo world of the build with a camera">Gazebo + camera</button>
<button data-a="bg" title="Put your own picture behind the dashboard">🖼 Background</button>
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

if(a==="sim")vs.setState({tab:"Pro schematic + LTspice"});
bar.querySelectorAll("button").forEach(b=>b.disabled=true);document.getElementById("mcpmsg").textContent="working...";
vs.postMessage({a});});
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("a.dl");if(!d)return;
e.preventDefault();vs.postMessage({a:"open",file:d.getAttribute("download")});},true);
window.addEventListener("message",e=>{const m=e.data||{};if(m.type!=="done")return;
if(m.tab){vs.setState({tab:m.tab});const t=tabs().find(b=>b.textContent===m.tab);if(t)t.click();}
bar.querySelectorAll("button").forEach(b=>b.disabled=false);document.getElementById("mcpmsg").textContent=m.title||"";
const o=document.getElementById("mcpout");o.style.display=m.text?"block":"none";o.textContent=m.text||"";});})();</script>`;

// Your own picture behind the dashboard: background.jpg / .png / .webp / .gif in the
// projects folder (Documents/arduino-mcp-sketches), or config.json "background". A dark tint on top
// keeps the text readable. No picture = the built-in teal dot grid.
const BG_TYPES = { ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif" };
function backgroundFile() {
  const cands = [config.background].concat(Object.keys(BG_TYPES).map((e) => path.join(SKETCHES, "background" + e)));
  return cands.find((f) => f && BG_TYPES[path.extname(f).toLowerCase()] && fs.existsSync(f)) || null;
}
const BG_PRESETS = {
  plain: ["Plain dark", "#0b1116"],
  space: ["Deep space", "radial-gradient(1000px 600px at 80% 0%,rgba(124,58,237,.45),transparent 60%),radial-gradient(800px 600px at 0% 100%,rgba(14,165,233,.35),transparent 60%),#05060f"],
  sunset: ["Sunset", "linear-gradient(160deg,#2b1055 0%,#7a1f4a 55%,#c2410c 100%)"],
  forest: ["Forest", "linear-gradient(160deg,#071a12 0%,#0f3b2a 60%,#14532d 100%)"],
  pcb: ["Circuit board", "repeating-linear-gradient(90deg,rgba(250,204,21,.07) 0 2px,transparent 2px 46px),repeating-linear-gradient(0deg,rgba(250,204,21,.07) 0 2px,transparent 2px 46px),#0b3b24"],
};
const BG_PRESET_FILE = () => path.join(SKETCHES, "background-preset.txt");
const BG_TINT_FILE = () => path.join(SKETCHES, "background-darken.txt");
// Text over a picture stays readable whatever the picture: titles and tabs sit on a dark glass plate,
// every word gets a dark outline (shadow), and the gradient title text becomes solid.
const READABLE = `<style>
html body header,html body nav{background:rgba(5,14,19,.78);backdrop-filter:blur(8px);border-radius:12px;margin:8px 12px 0}
html body header{padding:12px 16px 8px}html body nav{padding:2px 10px;border-bottom:0}
html body h1{background:none !important;color:#f2fbf9 !important;-webkit-text-fill-color:#f2fbf9}
html body .sub,html body .mut,html body nav button{color:#cfe9e5 !important}html body nav button.on{color:#fff !important}
html body :is(h1,h2,h3,p,li,span,b,a,button,label,td,th,div){text-shadow:0 1px 2px #000,0 0 4px rgba(0,0,0,.9),0 0 10px rgba(0,0,0,.6)}
html body :is(section>p,section>ul,section>h3){background:rgba(5,14,19,.7);border-radius:8px;padding:4px 8px;display:block}
</style>`;
function backgroundCss() {
  const f = backgroundFile();
  if (!f) {
    let id = ""; try { id = fs.readFileSync(BG_PRESET_FILE(), "utf8").trim(); } catch (e) { }
    return BG_PRESETS[id] ? `<style>html body{background:${BG_PRESETS[id][1]} fixed !important}</style>` + READABLE : "";
  }
  try {
    if (fs.statSync(f).size > 15 * 1024 * 1024) return "";
    const uri = `data:${BG_TYPES[path.extname(f).toLowerCase()]};base64,` + fs.readFileSync(f).toString("base64");
    let t = 0.74; try { t = Math.min(0.95, Math.max(0, parseFloat(fs.readFileSync(BG_TINT_FILE(), "utf8")))) || 0; } catch (e) { }
    return `<style>html body{background:linear-gradient(rgba(7,19,26,${t.toFixed(2)}),rgba(7,19,26,${Math.min(0.95, t + 0.12).toFixed(2)})),url("${uri}") center/cover fixed no-repeat !important}</style>` + READABLE;
  } catch (e) { return ""; }
}

// The dashboard's Background button: pick a picture on this PC (or go back to the built-in look).
// The picture is copied to the projects folder as background.<ext>, so it stays when the original moves.
async function chooseBackground() {
  const cur = backgroundFile();
  const items = [{ label: "$(file-media) Choose a picture from this PC...", id: "pick" }]
    .concat(cur ? [{ label: "$(color-mode) Darken my picture more or less...", id: "tint" }] : [])
    .concat([
    { label: "$(paintcan) Teal dot grid", description: "built-in look", id: "reset" }])
    .concat(Object.entries(BG_PRESETS).map(([id, v]) => ({ label: "$(paintcan) " + v[0], id: "preset:" + id })));
  const pick = await vscode.window.showQuickPick(items, { placeHolder: "Background for the dashboard" + (cur ? ` (now: ${path.basename(cur)})` : "") });
  if (!pick) return "";
  const dropPicture = () => {    // only our own background.* copies in the projects folder
    for (const e of Object.keys(BG_TYPES)) { const o = path.join(SKETCHES, "background" + e); if (fs.existsSync(o)) fs.unlinkSync(o); }
    config.background = "";
  };
  const askTint = async () => {
    const lv = await vscode.window.showQuickPick([
      { label: "Light", description: "picture shows strongly (text may be harder to read)", v: "0.35" },
      { label: "Medium", v: "0.55" }, { label: "Strong", description: "recommended", v: "0.74" },
      { label: "Very strong", description: "picture barely shows", v: "0.88" }], { placeHolder: "How much to darken the picture, so the text stays readable" });
    if (lv) fs.writeFileSync(BG_TINT_FILE(), lv.v);
  };
  if (pick.id === "tint") { await askTint(); refreshBackground(); return "Background: darkness changed"; }
  if (pick.id.startsWith("preset:")) {
    dropPicture();
    fs.mkdirSync(SKETCHES, { recursive: true });
    fs.writeFileSync(BG_PRESET_FILE(), pick.id.slice(7));
    refreshBackground();
    return "Background: " + BG_PRESETS[pick.id.slice(7)][0];
  }
  if (pick.id === "pick") {
    const got = await vscode.window.showOpenDialog({ canSelectMany: false, openLabel: "Use as background",
      filters: { Pictures: Object.keys(BG_TYPES).map((e) => e.slice(1)) } });
    if (!got || !got.length) return "";
    const src = got[0].fsPath, ext = path.extname(src).toLowerCase();
    if (!BG_TYPES[ext]) { vscode.window.showWarningMessage("Pick a .jpg, .png, .webp or .gif picture."); return ""; }
    if (fs.statSync(src).size > 15 * 1024 * 1024) { vscode.window.showWarningMessage("That picture is over 15 MB: pick a smaller one."); return ""; }
    fs.mkdirSync(SKETCHES, { recursive: true });
    for (const e of Object.keys(BG_TYPES)) {    // only our own background.* copies are replaced
      const old = path.join(SKETCHES, "background" + e);
      if (old !== path.join(SKETCHES, "background" + ext) && fs.existsSync(old)) fs.unlinkSync(old);
    }
    fs.copyFileSync(src, path.join(SKETCHES, "background" + ext));
    try { fs.unlinkSync(BG_PRESET_FILE()); } catch (e) { }
    await askTint();
  } else {
    dropPicture();
    try { fs.unlinkSync(BG_PRESET_FILE()); } catch (e) { }
  }
  refreshBackground();
  return pick.id === "pick" ? "Background: your picture" : "Background: teal dot grid";
}

function refreshBackground() {
  if (panel && panelFolder) load(panelFolder);
  if (ideBackground()) {      // the code editor shows the new picture after a reload of the window
    vscode.window.setStatusBarMessage("Background: code editor updates after the IDE window reloads", 8000);
    vscode.commands.executeCommand("workbench.action.reloadWindow").then(undefined, () => { });
  }
}

// ---- the same picture behind the code editor ----
// An add-on can't style the editor itself, so the IDE's own page (resources/app/lib/frontend/index.html)
// gets one marked <link> to arduino-mcp-bg.css next to it (a backup of index.html is kept once). The CSS
// holds the picture, darkened more than the dashboard so code colours stay sharp, plus a dark outline on
// the code text. An IDE update replaces index.html; the add-on puts the link back on its next start.
const IDE_MARK = "<!-- arduino-mcp-bg -->";
function frontendDir() {
  const c = [process.env.ARDUINO_MCP_IDE_FRONTEND, config.ide_frontend, path.join(path.dirname(process.execPath), "resources", "app", "lib", "frontend"),
    vscode.env && vscode.env.appRoot && path.join(vscode.env.appRoot, "lib", "frontend")];
  return c.find((d) => d && fs.existsSync(path.join(d, "index.html"))) || "";
}
function ideCss() {
  const f = backgroundFile();
  let id = ""; try { id = fs.readFileSync(BG_PRESET_FILE(), "utf8").trim(); } catch (e) { }
  let bg = "";
  if (f && fs.statSync(f).size <= 15 * 1024 * 1024) {
    let t = 0.74; try { t = parseFloat(fs.readFileSync(BG_TINT_FILE(), "utf8")) || 0; } catch (e) { }
    const d = Math.min(0.93, Math.max(0.86, t + 0.35)).toFixed(2);    // code: picture shows ~7-14 %
    const uri = `data:${BG_TYPES[path.extname(f).toLowerCase()]};base64,` + fs.readFileSync(f).toString("base64");
    bg = `linear-gradient(rgba(13,20,24,${d}),rgba(13,20,24,${d})),url("${uri}") center/cover fixed no-repeat`;
  } else if (BG_PRESETS[id]) {
    bg = BG_PRESETS[id][1] + " fixed";
  }
  if (!bg) return "/* arduino-mcp: no background chosen */\n";
  return `/* arduino-mcp: your dashboard background behind the code editor */
body .monaco-editor .overflow-guard{background:${bg} !important}
body .monaco-editor,body .monaco-editor .monaco-editor-background,body .monaco-editor .inputarea.ime-input{background-color:transparent !important}
body .monaco-editor .margin{background-color:rgba(13,20,24,.94) !important}
body .monaco-editor .view-lines span{text-shadow:0 0 1px #000,0 0 2px #000,0 0 3px #000,0 0 8px rgba(0,0,0,.85)}
body .monaco-editor .line-numbers{color:#9fb6b2 !important}
`;
}
function ideBackground() {     // returns true when something changed (the window needs a reload)
  try {
    const dir = frontendDir();
    if (!dir) return false;
    let changed = false;
    const css = path.join(dir, "arduino-mcp-bg.css"), want = ideCss();
    let have = ""; try { have = fs.readFileSync(css, "utf8"); } catch (e) { }
    if (have !== want) { fs.writeFileSync(css, want); changed = true; }
    const idx = path.join(dir, "index.html"), html = fs.readFileSync(idx, "utf8");
    if (!html.includes(IDE_MARK) && html.includes("</head>")) {
      const bak = idx + ".arduino-mcp.bak";
      if (!fs.existsSync(bak)) fs.writeFileSync(bak, html);
      fs.writeFileSync(idx, html.replace("</head>", `<link rel="stylesheet" href="./arduino-mcp-bg.css">${IDE_MARK}</head>`));
      changed = true;
    }
    return changed;
  } catch (e) { return false; }     // read-only install: the dashboard still has the picture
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
  } else if (a === "bg") {
    title = await chooseBackground();
    if (!title) { if (panel) panel.webview.postMessage({ type: "done", title: "", text: "" }); return; }
  } else if (a === "openlt") {
    openFile(path.basename(folder) + ".asc");
    title = "Opening in LTspice";
  } else {
    const tool = { compile: ["check_sketch", { sketch_path: folder }],
      plot: ["plot", { action: "start", seconds: 20, name: path.basename(folder) }],
      sim: ["ltspice", { sketch_path: folder }],
      rviz: ["ros2", { action: "view", sketch_path: folder }],
      gazebo: ["ros2", { action: "view", sketch_path: folder, gazebo: true, gazebo_gui: true }] }[a];
    const r = await run(["--ide-run", tool[0], JSON.stringify(tool[1])], 300000);
    text = r.text || "";
    title = { compile: "Compile", plot: "Live plot", sim: "Simulation", rviz: "3D live view", gazebo: "Gazebo view" }[a] + (r.ok ? ": done" : ": see below");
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
  if (ideBackground()) vscode.window.setStatusBarMessage("Arduino MCP: your background shows behind the code after the IDE restarts", 10000);
  sub(vscode.commands.registerCommand("arduinoMcp.dashboard", () => open()));
  sub(vscode.commands.registerCommand("arduinoMcp.checkWiring", () => check(sketchFolder())));
  sub(vscode.commands.registerCommand("arduinoMcp.openProject", openProject));
  sub(vscode.commands.registerCommand("arduinoMcp.projects", pickProject));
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

module.exports = { activate, deactivate, _withBar: withBar, _backgroundCss: backgroundCss, _chooseBackground: chooseBackground,
  _ideCss: ideCss, _ideBackground: ideBackground };
