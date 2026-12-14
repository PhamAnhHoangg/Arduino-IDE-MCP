// Arduino MCP add-on for Arduino IDE 2 (a VS Code extension; Arduino IDE 2 runs them).
// 1. "Project dashboard" button (bottom bar): opens <sketch>_dashboard.html of the open sketch in a
//    panel beside the code, with buttons: Check wiring, Compile, Upload, Live plot.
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
  return `<!doctype html><html><body style="font:15px system-ui,sans-serif;background:#0f1730;color:#e8ecff;padding:24px">
<h2>No dashboard for ${name} yet</h2><p>Click <b>Check wiring</b> above, or ask Claude: <b>"show my ${name}"</b>.</p></body></html>`;
}

const BAR = `<div id="mcpbar" style="position:sticky;top:0;z-index:99;display:flex;gap:6px;align-items:center;flex-wrap:wrap;
padding:6px 10px;background:#0b1226;border-bottom:1px solid #2a3560;font:13px system-ui,sans-serif">
<button data-a="check">Check wiring</button><button data-a="compile">Compile</button>
<button data-a="upload">Upload</button><button data-a="plot">Live plot (20 s)</button>
<button data-a="sim">Simulate (LTspice)</button><button data-a="openlt">Open in LTspice</button>
<span id="mcpmsg" style="color:#9fb0e0;margin-left:6px"></span></div>
<pre id="mcpout" style="display:none;margin:0;padding:8px 12px;max-height:30vh;overflow:auto;background:#060b18;
color:#d8e0ff;font:12px ui-monospace,Consolas,monospace;white-space:pre-wrap;border-bottom:1px solid #2a3560"></pre>
<style>#mcpbar button{background:#1d2a55;color:#e8ecff;border:1px solid #3a4a85;border-radius:6px;padding:4px 10px;cursor:pointer}
#mcpbar button:hover{background:#2a3b75}#mcpbar button:disabled{opacity:.5;cursor:wait}</style>
<script>(function(){const vs=acquireVsCodeApi();const bar=document.getElementById("mcpbar");
bar.addEventListener("click",e=>{const a=e.target.dataset&&e.target.dataset.a;if(!a)return;
bar.querySelectorAll("button").forEach(b=>b.disabled=true);document.getElementById("mcpmsg").textContent="working...";
vs.postMessage({a});});
document.addEventListener("click",e=>{const d=e.target.closest&&e.target.closest("a.dl");if(!d)return;
e.preventDefault();vs.postMessage({a:"open",file:d.getAttribute("download")});},true);
window.addEventListener("message",e=>{const m=e.data||{};if(m.type!=="done")return;
bar.querySelectorAll("button").forEach(b=>b.disabled=false);document.getElementById("mcpmsg").textContent=m.title||"";
const o=document.getElementById("mcpout");o.style.display=m.text?"block":"none";o.textContent=m.text||"";});})();</script>`;

function withBar(html) {
  const i = html.search(/<body[^>]*>/i);
  if (i < 0) return BAR + html;
  const j = html.indexOf(">", i) + 1;
  return html.slice(0, j) + BAR + html.slice(j);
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
  } else if (a === "openlt") {
    openFile(path.basename(folder) + ".asc");
    title = "Opening in LTspice";
  } else {
    if (a === "upload") {  // the board may drive a motor or servo: ask first
      const yes = await vscode.window.showWarningMessage(
        `Upload ${path.basename(folder)} to the board now? Motors or servos on it may start moving.`,
        { modal: true }, "Upload");
      if (yes !== "Upload") { if (panel) panel.webview.postMessage({ type: "done", title: "Upload cancelled", text: "" }); return; }
    }
    const tool = { compile: ["check_sketch", { sketch_path: folder }],
      upload: ["test_on_board", { sketch_path: folder }],
      plot: ["plot", { action: "start", seconds: 20, name: path.basename(folder) }],
      sim: ["ltspice", { sketch_path: folder }] }[a];
    const r = await run(["--ide-run", tool[0], JSON.stringify(tool[1])], 300000);
    text = r.text || "";
    title = { compile: "Compile", upload: "Upload", plot: "Live plot", sim: "Simulation" }[a] + (r.ok ? ": done" : ": see below");
    const page = (text.match(/[A-Za-z]:[\\/][^\s"']+\.html|\/[^\s"']+\.html/) || [])[0];
    if (a === "plot" && page && fs.existsSync(page)) showPage(page, "Live plot");
  }
  if (panel) panel.webview.postMessage({ type: "done", title, text });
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

module.exports = { activate, deactivate };
