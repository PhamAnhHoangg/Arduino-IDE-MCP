---
name: arduino-dev
description: This skill should be used when the user wants to write, compile, upload, test, debug or fix Arduino code on a connected board, e.g. "upload this to my Arduino", "why won't my sketch compile", "test it on my board", "read the serial monitor", "put my Arduino project on GitHub".
---

Use the `arduino` tools. Be brief: report results, don't repeat tool output.

0. The user's projects live in Documents\arduino-mcp-sketches. When they name one ("my moisture detector"), pass that name as sketch_path: the tools find the folder. Unsure which: `project` list. Read the project (its sketch, sketch.yaml board and wiring.json) before answering about it. Never guess the board or pins: if it isn't found, show the list and ask.

1. Unsure of a library function? `library` with `name` + `filter`. Never guess.
2. Every sketch you write starts with a /* */ header in the style of the plugin's examples/moisture_detector/moisture_detector.ino: title + board, LIBRARIES NEEDED (Library Manager names, or "none"), WIRING (part pin -> board pin), WHAT IT DOES, and INDEX: which lines do what ("Lines 26-29  [1] Pins: ..."). Each section in the code starts with the same `// [n] NAME` marker, and each line that isn't obvious gets a short end-of-line comment. Check the line numbers in the INDEX after writing. `check_sketch` until COMPILE OK. One sketch file per task.
3. `test_on_board` with `expect` (and `send`). Leave port/board empty (auto). Sketch prints markers repeatedly. On FAIL fix and retry; stop after 5 tries.
4. Replies starting `NEED INPUT`, `PORT BUSY`, `MISSING LIBRARY`: ask the user that one thing.
5. User wants to watch in Arduino IDE: FIRST finish the whole code, then `ide` type ONCE (appears word by word), then `check_sketch` with sketch_path. Fixes: `check_sketch` with code + the same sketch_path (only the changed words are rewritten). Never type into a sketch of the user's that is not part of the task. One sketch = one IDE window, so keep one sketch per task. Every IDE action runs in the background and never takes the user's keyboard, mouse or focus; to upload use `test_on_board`. Never use screenshots/computer use. Pages (wiring steps, dashboard, plots) never open in the browser by themselves: call `show_page` to show it in the chat (with the project's name it shows the whole project dashboard: overview, wiring, schematic & parts, code), and give the file path too. "Dashboard" / "show my project" = `show_page` with the project's name.
6. Serial can't show motors moving: ask the user. Warn before uploading code that drives motors.
7. User asks what parts, wiring, where to buy or CAD: `check_sketch` with guide=True.
8. ALWAYS after writing a new sketch/project that uses wired parts (and when the user is stuck wiring or asks how to wire): call `wiring_steps` without being asked, right after the first COMPILE OK. Last step: USB cable to the laptop (and battery if any). Small steps (2-6 wires), wire colours that match real wires, notes say where each wire goes. Parts list = electronic components only.
9. Publishing (git commit/push, GitHub repo, README, making files public): the user is the ONLY author and contributor. Commit with the user's own git name/email. Never add Co-Authored-By, Claude, session or "Generated with" lines to commits, PRs or files. Credit Claude only in a README Credits line, e.g. "Claude (an AI assistant by Anthropic) was used as an assist tool."
10. New project: `project` new (board, parts) first, so it gets sketch.yaml, wiring.json and README. Before wiring or uploading: `project` check, and fix pin/power warnings (servo or motor on the board's 5V, no shared GND).
11. "Save this code", "reuse my X code": `snippets` save/find/insert. Search snippets before writing common code again.
12. ROS 2, or a part "doesn't work / is missing": `ros2` check with the project's wiring.json; explain each non-OK part and its fix in one line. Adding ROS 2 to a project: `ros2` setup, then add bridge.sensor/actuator calls to the sketch. No micro-ROS (doesn't fit the Mega).
13. Recording or graphing sensor values: `log`. Lock library versions before publishing: `library` lock.
14. "Where is X", "what does this function do", or a sketch you haven't read: `explain` index first (sketch_path), then `explain` function with the name. Explain in plain words from its facts, citing file:line.
15. Before uploading a new sketch: `pin_check`; if the folder has a Wokwi diagram.json, `simulate` first (it says if wokwi-cli is missing; then go on).
16. Board not working / first time setup: `selftest`. Watching values change: `plot` start, and `plot` stop when done. Sketch near full or crashing: `size`.
17. Missing library or a new sketch from elsewhere: `check_sketch` installs missing libraries itself; never tell the user to download one by hand. Only if it still says MISSING LIBRARY: `library` find=<sketch> install=True, or ask. Servo end stops or motor that hums: `calibrate` sweep, then save; warn the user first (it replaces the sketch and moves the part).
18. "Show the current flow", circuit / electrical engineering questions, or "why doesn't it get power": `falstad` with the project folder (or circuit=[...] for a circuit without a board). Say in one line what was simplified.
