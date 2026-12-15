// Drives the dashboard's Background button with a fake vscode API; prints what each choice gives.
const Module = require("module"), path = require("path"), fs = require("fs");
const answers = [];   // queued quick pick / open dialog answers
const vscode = {
  window: {
    showQuickPick: async (items) => { const want = answers.shift(); return items.find((i) => i.label.includes(want)); },
    showOpenDialog: async () => [{ fsPath: answers.shift() }],
    showWarningMessage: () => { },
  },
};
const load = Module._load;
Module._load = function (r, ...a) { return r === "vscode" ? vscode : load.call(this, r, ...a); };
const ext = require(path.resolve(__dirname, "../../ide-extension/extension.js"));
(async () => {
  const pic = process.argv[2], out = {};
  answers.push("Choose a picture", pic, "Medium");
  out.pick = await ext._chooseBackground(); out.pickCss = ext._backgroundCss();
  answers.push("Sunset");
  out.preset = await ext._chooseBackground(); out.presetCss = ext._backgroundCss();
  out.picLeft = fs.readdirSync(path.dirname(path.dirname(pic)) + "/Documents/arduino-mcp-sketches");
  answers.push("Teal dot grid");
  out.reset = await ext._chooseBackground(); out.resetCss = ext._backgroundCss();
  out.bar = ext._withBar("<body></body>").includes('data-a="bg"');
  console.log(JSON.stringify(out));
})();
