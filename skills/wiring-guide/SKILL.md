---
name: wiring-guide
description: This skill should be used when the user wants to know how to wire their Arduino project, see its wiring dashboard or check the wiring, e.g. "how do I wire this", "show me the wiring", "make a wiring dashboard", "show my project", "show the schematic", "which pin goes where", "check my pins", "what parts do I need".
---

Show and check wiring with the `arduino` tools.

0. Find the project first: pass the name the user says ("moisture detector") as sketch_path; the tools find it in Documents\arduino-mcp-sketches (`project` list shows them all). Use its board, pins and wiring.json; `wiring_steps` with only sketch_path draws the project's saved steps. Never assume a board or pins: if no project matches, show the list and ask.

1. How to wire: `wiring_steps` with the sketch_path, as a 3D breadboard page with Back/Next. Small steps (2-6 wires each). Wire colours match real wires: red = power, black = GND, other colours for signals.
2. No text labels on or near wires or holes: the colour is enough. Say where each wire goes in the step's title and notes only.
3. Last step: the USB cable to the laptop (and the battery, if any).
4. Pin check before wiring or uploading: `pin_check` with the sketch_path. Fix every clash (a pin used twice, PWM on a non-PWM pin, Serial pins 0/1 in use) before going on.
5. Power check: `project` check. Servos and motors must not run from the board's 5V pin, and every power source must share GND.
6. Before the dashboard, name each wired part in the sketch with an end-of-line note on its pin line, e.g. `// PART: Soil moisture sensor, signal AO -> A0` and `// PART: Soil moisture sensor, power VCC -> D7` (the same name before the comma = one part on several pins). Wiring dashboard (one page with the schematic, board pins, parts checklist and where to buy): `check_sketch` with guide=True. Use it for "dashboard", "overview", "schematic", parts list or where to buy. List electronic components only, never tools, chargers or plugging steps.
7. End with the project dashboard in the chat: `show_page` with the project's name. It is one panel with tabs (overview with board, pins and checks; 3D wiring steps; schematic & parts; code), made fresh each time. Also give the dashboard's file path in one line. Pages never open in the browser by themselves.
8. The user wants the dashboard inside Arduino IDE (it also adds a live wiring check on save, a Projects list, Check wiring/Compile/Live plot/Simulate buttons and a Background picker): `ide` action `addon` installs a "Project dashboard" button there. It loads after the IDE restarts: ask the user before closing the IDE (`ide` close, then `ide` open).
9. The user wants a professional schematic or to simulate the circuit (LTspice, SPICE, ngspice, KiCad): `ltspice` with the project; it writes NAME.asc, NAME.cir and the same .asc drawn LTspice-style, also shown in the dashboard's Pro schematic tab. It also simulates it in LTspice in the background: explain the result table in plain words (e.g. wet soil reads about 93, dry about 1013, and whether the sketch's calibration numbers fit), and any pin over 20 mA.
