// Drives the dashboard's Background button with a fake vscode API; prints what each choice gives.
const Module = require("module"), path = require("path"), fs = require("fs");
const answers = [];   // queued quick pick / open dialog answers
const vscode = {
  window: {
    showQuickPick: async (items) => { const want = answers.shift(); return items.find((i) => i.label.includes(want)); },
    showOpenDialog: async () => [{ fsPath: answers.shift() }],
    showWarningMessage: () => { }, setStatusBarMessage: () => { },
  },
  commands: { executeCommand: async (c) => { reloads.push(c); } },
};
const reloads = [];
const load = Module._load;
Module._load = function (r, ...a) { return r === "vscode" ? vscode : load.call(this, r, ...a); };
const ext = require(path.resolve(__dirname, "../../ide-extension/extension.js"));
(async () => {
  const pic = process.argv[2], out = {};
  answers.push("Choose a picture", pic, "Medium");
  out.pick = await ext._chooseBackground(); out.pickCss = ext._backgroundCss();
  const fe = process.env.ARDUINO_MCP_IDE_FRONTEND;
  if (fe) {
    out.ideCss = fs.readFileSync(path.join(fe, "arduino-mcp-bg.css"), "utf8");
    out.index = fs.readFileSync(path.join(fe, "index.html"), "utf8");
    out.again = ext._ideBackground();          // nothing new: no second change
    out.reloads = reloads.slice();
  }
  answers.push("Sunset");
  out.preset = await ext._chooseBackground(); out.presetCss = ext._backgroundCss();
  out.picLeft = fs.readdirSync(path.dirname(path.dirname(pic)) + "/Documents/arduino-mcp-sketches");
  answers.push("Teal dot grid");
  out.reset = await ext._chooseBackground(); out.resetCss = ext._backgroundCss();
  if (process.env.ARDUINO_MCP_IDE_FRONTEND) out.ideCssReset = fs.readFileSync(path.join(process.env.ARDUINO_MCP_IDE_FRONTEND, "arduino-mcp-bg.css"), "utf8");
  out.bar = ext._withBar("<body></body>").includes('data-a="bg"');
  console.log(JSON.stringify(out));
})();
