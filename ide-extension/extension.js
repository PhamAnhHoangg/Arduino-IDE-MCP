// Arduino MCP project dashboard inside Arduino IDE 2 (a VS Code extension; Arduino IDE 2 runs them).
// A "Project dashboard" button in the status bar opens <sketch>_dashboard.html of the open sketch
// in a panel beside the code. Nothing opens by itself: only when the button is clicked.
// The page is made by the Arduino MCP plugin (ask Claude "show my <project>"); the panel reloads
// when the file changes.
const vscode = require("vscode");
const fs = require("fs");
const path = require("path");

let panel = null;
let watcher = null;

function sketchFolder() {
  const ed = vscode.window.activeTextEditor;
  if (ed && ed.document && ed.document.uri.scheme === "file") {
    const dir = path.dirname(ed.document.uri.fsPath);
    if (fs.readdirSync(dir).some((f) => f.endsWith(".ino"))) return dir;
  }
  const ws = vscode.workspace.workspaceFolders;
  return ws && ws.length ? ws[0].uri.fsPath : null;
}

function hint(name) {
  return `<!doctype html><html><body style="font:15px system-ui,sans-serif;background:#0f1730;color:#e8ecff;padding:24px">
<h2>No dashboard for ${name} yet</h2><p>Ask Claude: <b>"show my ${name}"</b>. The dashboard appears in the chat and here.</p></body></html>`;
}

function load(folder) {
  const name = path.basename(folder);
  const file = path.join(folder, `${name}_dashboard.html`);
  panel.title = `${name} dashboard`;
  panel.webview.html = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : hint(name);
  if (watcher) watcher.close();
  try {
    let t = null;
    watcher = fs.watch(folder, (ev, f) => {
      if (f && f.endsWith("_dashboard.html")) {
        clearTimeout(t);
        t = setTimeout(() => panel && load(folder), 400);
      }
    });
  } catch (e) { watcher = null; }
}

function open() {
  const folder = sketchFolder();
  if (!folder) {
    vscode.window.showInformationMessage("Open a sketch first, then click Project dashboard.");
    return;
  }
  if (!panel) {
    panel = vscode.window.createWebviewPanel("arduinoMcpDashboard", "Project dashboard",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus: true },
      { enableScripts: true, retainContextWhenHidden: true });
    panel.onDidDispose(() => { panel = null; if (watcher) watcher.close(); watcher = null; });
  } else {
    panel.reveal(vscode.ViewColumn.Beside, true);
  }
  load(folder);
}

function activate(context) {
  context.subscriptions.push(vscode.commands.registerCommand("arduinoMcp.dashboard", open));
  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  item.text = "$(dashboard) Project dashboard";
  item.tooltip = "Arduino MCP: dashboard for the open sketch (wiring, schematic, parts, code)";
  item.command = "arduinoMcp.dashboard";
  item.show();
  context.subscriptions.push(item);
}

function deactivate() { if (watcher) watcher.close(); }

module.exports = { activate, deactivate };
