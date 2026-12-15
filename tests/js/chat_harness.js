// Drives the add-on's Ask Claude panel with a fake vscode API and the fake CLI; prints a JSON log.
const Module = require("module"), path = require("path");
const posted = [], opened = [];
let onMsg = null;
const vscode = {
  window: {
    activeTextEditor: null,
    createWebviewPanel: () => ({ webview: { html: "", postMessage: (m) => posted.push(m), onDidReceiveMessage: (f) => { onMsg = f; } },
      onDidDispose: () => { }, reveal: () => { }, title: "" }),
    createStatusBarItem: () => ({ show() { }, dispose() { } }),
    showInformationMessage: () => { },
    onDidChangeActiveTextEditor: () => ({ dispose() { } }),
  },
  workspace: { onDidSaveTextDocument: () => ({ dispose() { } }) },
  commands: { registerCommand: () => ({ dispose() { } }) },
  env: { openExternal: (u) => opened.push(String(u)) },
  Uri: { parse: (u) => u, file: (f) => ({ fsPath: f }) },
  ViewColumn: { Beside: 2 }, StatusBarAlignment: { Left: 1 },
};
const load = Module._load;
Module._load = function (req, ...rest) { return req === "vscode" ? vscode : load.call(this, req, ...rest); };
const ext = require(path.resolve(__dirname, "../../ide-extension/extension.js"));
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(f, ms = 8000) { const t = Date.now(); while (!f() && Date.now() - t < ms) await wait(50); return f(); }
(async () => {
  ext._chat(process.argv[2]);
  const r = {};
  r.bannerOnOpen = await until(() => posted.some((m) => m.login));
  onMsg({ q: "hi" });
  await until(() => posted.some((m) => m.done && /Sign in above/.test(m.note || "")));
  r.notSignedNote = posted.find((m) => m.done && m.note && /Sign in/.test(m.note)).note;
  onMsg({ q: "hi again" });   // right after the error: must not say "still answering"
  await wait(200);
  r.stillAnswering = posted.some((m) => /still answering/.test(m.note || ""));
  onMsg({ cmd: "login" });
  r.link = await until(() => posted.some((m) => m.link)) && posted.find((m) => m.link).link;
  onMsg({ cmd: "url", url: r.link });
  onMsg({ cmd: "url", url: "https://evil.example/x" });
  r.opened = opened.slice();
  await until(() => posted.some((m) => /paste it in the box/.test(m.step || "")));
  onMsg({ q: "CODE123" });
  r.signedIn = await until(() => posted.some((m) => m.signedIn));
  await wait(1700);
  posted.length = 0;
  onMsg({ q: "hello" });
  r.answer = await until(() => posted.some((m) => m.text)) && posted.filter((m) => m.text).map((m) => m.text).join("");
  console.log(JSON.stringify(r));
  process.exit(0);
})();
