#!/usr/bin/env node
// Stands in for the Claude CLI in tests: auth status / auth login / -p (not signed in until login).
const fs = require("fs"), path = require("path");
const flag = path.join(process.env.FAKE_CLAUDE_DIR, "signed-in");
const a = process.argv.slice(2);
if (a[0] === "auth" && a[1] === "status") {
  console.log(JSON.stringify({ loggedIn: fs.existsSync(flag) }));
} else if (a[0] === "auth" && a[1] === "login") {
  process.stdout.write("Opening browser to sign in…\nIf the browser didn't open, visit:\nhttps://claude.ai/oauth/authorize?x=1\nPaste code here if prompted > ");
  process.stdin.on("data", (d) => { if (d.toString().trim() === "CODE123") { fs.writeFileSync(flag, "1"); console.log("Login successful."); process.exit(0); } });
} else if (a[0] === "-p") {
  if (!fs.existsSync(flag)) {
    console.log(JSON.stringify({ type: "result", is_error: true, result: "Not logged in · Please run /login", session_id: "s1" }));
    setTimeout(() => process.exit(1), 1500);   // the real CLI lingers a moment after the result
  } else {
    console.log(JSON.stringify({ type: "assistant", message: { content: [{ type: "text", text: "Hello from Claude" }] }, session_id: "s1" }));
    console.log(JSON.stringify({ type: "result", is_error: false, result: "ok" }));
  }
}
