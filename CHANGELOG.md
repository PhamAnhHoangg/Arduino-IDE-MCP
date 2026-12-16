# Changelog

## 0.24.1
- Code over the picture easier to read: the editor is darkened more (picture about 7-14 % visible), the line-number strip is solid dark, and code text has a stronger dark outline, so grey comments and blue keywords stay clear on light parts of the picture.

## 0.24.0
- **Your background picture behind the code too** (IDE add-on 0.8.0): the picture you chose for the dashboard now also shows behind the code editor, darker there (about 10-20 % visible) so the code colours stay sharp, and code text gets a thin dark outline. The add-on adds one marked line to the Arduino IDE's own page (`resources/app/lib/frontend/index.html`, a backup is kept as `index.html.arduino-mcp.bak`) that loads `arduino-mcp-bg.css` next to it. After an IDE update it puts that line back on its next start. Choosing a new background reloads the IDE window.
- **Text always readable over a picture:** the dashboard title and tabs sit on a dark glass panel, the title is solid white, every word gets a dark outline, and plain text blocks get a dark backing.

## 0.23.7
- Gazebo camera a little closer with a wider lens, so the build fills the picture.

## 0.23.6
- RViz2 labels read cleanly: each label is a short column of words (top to bottom, same spot), so words never run diagonally or mix with the next label. Bars of a part sit further apart with their name and value above them; parts further apart; the status list sits left of the board; front camera view.
- Gazebo: no extra block (sub-topics like soil_raw are not drawn as parts).

## 0.23.5
- Fixed: the live view with Gazebo did not start (the ROS 2 setup ran inside the background Gazebo job, so the view node had no ROS). Found and fixed on the PC.

## 0.23.4
- RViz2 text fix: on some PCs (WSLg) RViz drew only one word of each label. Every word is now its own marker, so labels like "ARDUINO MEGA 2560", "soil 28.4 %" and the status list show in full.

## 0.23.3
- Gazebo camera aims at the middle of the whole build (board, module and LED all in the picture).

## 0.23.2
- RViz2 view easier to read: labels and values about twice as big, values stacked so they don't overlap, the status list above the build (one line per value), camera closer. The "arduino" frame is published, so RViz shows no "Global Status: Warn". The RViz2 window comes to the front when it opens (WSLg), so the skill says so first.

## 0.23.1
- Live view: an LED command sent before or while the view starts is no longer lost: the bridge keeps the last command on /arduino/<id>/state (latched) and the view reads it. No traceback when the view is stopped.
- Gazebo: the camera sits closer so the build fills the picture; the sensor module is green like the real one.
- Docs: `ros2 topic pub -w 1 --once` (waits for the bridge; plain --once can be lost). `ros2` topics skips the live-view topics.

## 0.23.0
- **New skill `ros2-live-view`: the project live in RViz2, and in Gazebo with a camera.** `ros2` action `view` draws the board and every part (from parts.json) in RViz2: coloured by health, a live bar and number per sensor value, the soil probe brown when dry and blue when wet, the LED glowing when on (also in auto mode), and a status line with all values. If no bridge runs, it starts one (on the pretend board when no port is given, and says so).
- `camera=0`: the laptop webcam picture in RViz2 (`ros2/camera_pipe.py` captures it on Windows, since WSL can't see the webcam). `gazebo=True`: a Gazebo Harmonic world of the build on a table with a camera looking at it, bridged to ROS 2 and shown in RViz2; `gazebo_gui=True` also opens Gazebo. `view_stop` closes it; `stop` ends bridge and view.
- IDE add-on 0.7.0: dashboard buttons **3D live (RViz2)** and **Gazebo + camera**.

## 0.22.2
- ROS 2 health: an actuator (the LED) answers only when commanded, so it stays OK while the board is alive and lists it, instead of turning SILENT a few seconds after a command. Before its first command it shows IDLE ("ready, no command yet").

## 0.22.1
- ROS 2: `ros2` setup also adds the topics the sketch itself declares (bridge.sensor/actuator), so the moisture detector gets /arduino/soil_raw and /arduino/soil_dry; the pretend board sends a raw 0-1023 value and a 0/1 dry flag for them. /arduino/health keeps publishing even if /diagnostics fails (it failed without a port in sim mode). `ros2` topics also shows /arduino/health.

## 0.22.0
- **ROS 2 for the moisture detector.** The example sketch now uses RosBridge: it publishes /arduino/soil (moisture %), /arduino/soil_raw and /arduino/soil_dry, and the LED listens on /arduino/led/cmd (-1 auto, 0 off, 1 on). Header index updated.
- `ros2` tool: new actions **start** (runs the bridge in the background, no window), **topics** (live values of every /arduino topic) and **stop**. `sim=True` runs it with a pretend board, so ROS 2 can be tried without the Arduino plugged in.
- ROS 2 in WSL on Windows: the bridge finds the WSL distro that has ROS 2 Jazzy and reaches the Windows COM port through `ros2/serial_pipe.py` (runs with Windows Python, talks over stdin/stdout; no usbipd, admin rights or firewall prompt).
- Bridge node: `--sim`, `--cmd`, `--echo` (prints values without ROS, for testing); health no longer flags soil_raw / soil_dry as unknown parts.

## 0.21.0
- IDE add-on 0.6.0: the Ask Claude chat is removed (it needed Claude Code signed in on the PC; you work with Claude in the Claude app anyway). Dashboard buttons: Check wiring, Compile, Live plot, Simulate, Open in LTspice, Background.

## 0.20.5
- LTspice drawing: the D7 and A0 wires carry their names again (plots read V(a0), V(d7), like the netlist); board outline solid and module outline dashed, the same in LTspice and the dashboard.

## 0.20.4
- LTspice drawing with the board: the Arduino is drawn as a board block (plain drawing lines, no current: outline, USB socket, its pins D7 / A0 / GND on the edge) with its pin models inside, the sensor as a module block with VCC / AO / GND pins, and only wires between them. No net-name labels; one GND wire along the bottom to one ground symbol; buses nested so wires don't cross. The dashboard draws the same file.

## 0.20.3
- The simulation numbers table on the Pro tab is easier to read (solid dark background, bright text and borders).
- The A0 net label in the LTspice drawing sits on the wire, clear of R2.

## 0.20.2
- LTspice, take two: the .asc is one wired circuit laid out like a hand-drawn schematic (pin D7 source → 10k module resistor → A0 → soil probe → GND, the A0 input hanging off the A0 joint), no boxes, no net-name-only joins, notes and directives below.
- The dashboard's Pro schematic is now that same .asc drawn the way LTspice shows it (grey sheet, navy symbols, blue wires, ground triangles, junction dots), so it matches LTspice exactly.
- The board's own LED (pin 13, `builtin: true`) is left out of the SPICE model and schematic: it's on the Arduino, not a part you wire.

## 0.20.1
- **Background button on the dashboard** (IDE add-on 0.5.1): choose a picture from your PC, or a ready-made look (teal dot grid, plain dark, deep space, sunset, forest, circuit board). For a picture you pick how much it is darkened so the text stays readable. The choice is remembered (a copy of the picture is kept in the projects folder as background.<ext>) and used by the dashboard and the Ask Claude chat.

## 0.20.0
- **Ask Claude without a terminal** (IDE add-on 0.5.0): when Claude isn't signed in, the chat panel shows a **Sign in** button. It runs the sign-in hidden and opens claude.ai in the browser (a link is shown too); if claude.ai shows a code, paste it in the chat box. Fixed: after a "not signed in" answer the next Send was refused with "Claude is still answering".
- **LTspice model complete**: the `.asc` is now one connected circuit: the Arduino's pins (sources, ADC inputs, built-in LED) inside a U1 Arduino box, the sensor module in a dashed box, real wires between them, GND symbols, and the part notes and directives listed below the drawing, so no text overlaps. A test checks that every wire in the drawing joins exactly the pins the netlist joins.
- Dashboard bar: no Upload button any more (the IDE's own Upload arrow does it).
- New look: dashboard, IDE bar and Ask Claude panel share a dark teal "breadboard" background (dot grid, soft glow) and teal/violet buttons.

## 0.19.3
- Fix for the blank Arduino IDE window: the IDE is Chromium, and a window kept behind the user's own is treated as hidden and stops loading. `ide open` now starts it with `--disable-features=CalculateNativeWinOcclusion --disable-background-timer-throttling --disable-renderer-backgrounding`: on Hai's PC it opened in 9.6 s, behind the user's window, without taking focus.

## 0.19.2
- Finds Arduino IDE.exe on more PCs: the .ino file link with any ProgId and an unquoted path with spaces, the Uninstall entry, or a running IDE; the path is remembered in ~/.arduinoIDE/arduino-mcp.json. (0.19.1 missed it on Hai's PC and fell back to the slow start.)

## 0.19.1
- `ide open` starts Arduino IDE.exe directly (found from the .ino file link or the usual folders),
  its output into ~/.arduinoIDE/logs/arduino-mcp-ide.log. Through `cmd /c start` the IDE sometimes
  sat on a blank window for minutes; started directly it loads in seconds (tested on Hai's PC).
- Ask Claude says plainly how to sign in when Claude Code isn't logged in yet.

## 0.19.0
- **Ask Claude inside Arduino IDE** (add-on 0.4.0). An "Ask Claude" button (bottom bar and dashboard)
  opens a chat beside the code. It runs the Claude Code CLI on your PC in the background, in the
  sketch folder, allowed only to read and edit that sketch. Ask about the code (or the lines you
  selected) and it answers; ask for a change and it edits the file directly, keeps the explaining
  header up to date, then the sketch is compiled. Quick buttons: Explain the code, Explain
  selection, Fix compile errors (sends the compiler output back), Find bugs, New chat, Stop.
  Needs Claude Code installed and signed in once.
- Dashboard in the IDE: Simulate jumps to the Pro schematic tab with the chart; the tab you were
  on stays after a reload; the Code tab is hidden there (the code is right next to it).

## 0.18.3
- The simulation cache moved to a hidden `.arduino-mcp/` folder, so Arduino IDE no longer opens it as a tab.
- IDE add-on 0.3.2: the button row no longer covers the dashboard title.
- Confirmed on Hai's PC: add-on 0.3.1 loads (Projects, Project dashboard, Wiring OK in the bottom bar, all dashboard buttons).

## 0.18.2
- Fix: IDE add-on 0.3.0 made Arduino IDE 2.3 hang at start on a blank window (its own "Arduino
  projects" sidebar). Add-on 0.3.1 has no sidebar; a **Projects** button in the bottom bar (and
  Ctrl+Shift+P "Arduino MCP: Open project") lists your projects instead.

## 0.18.1
- LTspice run gives up after 20 s with a hint (a first-start dialog can block it); tests never run the real LTspice and don't depend on a full-screen window on the PC.
- Checked on Windows with LTspice 24.1.2: the whole run takes about 2 s and matches LTspice's own results.

## 0.18.0
- **LTspice built in.** `ltspice` (and every dashboard build) now simulates the circuit in LTspice
  in the background, with no window (or ngspice when LTspice isn't installed). The Pro schematic
  tab shows a chart and a table: for each soil wetness, the A0 volts, the analogRead() value and
  what the sketch's own map() (DRY_VALUE/WET_VALUE) turns it into, plus the current each Arduino
  pin supplies, with a warning above 20 mA. Results are cached until the circuit or code changes.
- IDE add-on 0.3.0: **Simulate (LTspice)** and **Open in LTspice** buttons on the dashboard.

## 0.17.1
- In the Arduino IDE panel, the .asc/.cir/.svg buttons open the file in its program (LTspice for .asc) instead of downloading.
- Checked in the real LTspice 24.1.2 on Windows: the .cir runs (5 steps, A0 0.455 V wet .. 4.95 V dry) and the .asc netlists to the same circuit.

## 0.17.0
- **Pro schematic + LTspice.** New dashboard tab next to the simple schematic: an EE-style drawing
  (Arduino as chip U1 with pin numbers, parts with references and values R1 10k, GND symbols,
  power arrows, net labels, dashed boxes for modules) plus downloadable `NAME.asc` (LTspice
  schematic, press Run) and `NAME.cir` (SPICE netlist for LTspice, ngspice, KiCad, Qucs-S, PSpice).
  New tool `ltspice` writes them (spice.py). Arduino OUTPUT pins are voltage sources, INPUT pins
  100 Mohm loads; a soil probe is stepped from wet (1k) to dry (1M), so you see A0 for each.
  Checked in ngspice: wet 0.45 V, dry 4.95 V on A0.
- The simple schematic tab is now called "Simple schematic & parts".
- Pin states from the sketch: `analogRead`/`digitalRead` pins count as inputs; a pin written HIGH
  anywhere is shown HIGH (also in `falstad`).

## 0.16.2
- Add-on updates now load: the installer removes the IDE's old unpacked copy (deployedPlugins), which the IDE otherwise keeps using; if the IDE is running, `ide close` removes it.

## 0.16.1
- The dashboard's Upload button asks first (motors or servos on the board may start moving).
- `ide open` says "still starting" only for a blank, loading IDE window; a test no longer depends on the PC's open windows.

## 0.16.0
Arduino IDE add-on 0.2.0 (install with `ide` action `addon`, then restart the IDE once):
- **Live wiring check.** Every save of the sketch or its wiring.json re-checks the pins against the
  wiring, rebuilds the dashboard and shows a green "Wiring OK" or red "Wiring: N problems" badge in
  the IDE's bottom bar (hover it for the problems).
- **Projects sidebar.** New "Arduino projects" icon on the IDE's left bar lists every project in
  Documents/arduino-mcp-sketches; click one to open it with its dashboard.
- **Buttons in the dashboard:** Check wiring, Compile, Upload, Live plot (20 s). They run the
  plugin in a hidden background process; results show at the top of the panel.
- `arduino_mcp.py --ide-check FOLDER` / `--ide-run TOOL JSON` for the add-on.

## 0.15.3
- `ide open`: when the IDE window is up but still loading after the wait, say "still starting" instead of "did not open".

## 0.15.2
- Fix: Arduino IDE skipped the add-on (0.15.0 copied an unpacked folder). It now installs as a real `.vsix` file in `~/.arduinoIDE/plugins/`, the place Arduino IDE 2 loads add-ons from, and removes the old folder. The command is also in Ctrl+Shift+P as "Arduino MCP: Project dashboard".

## 0.15.1
- Fix: the in-chat panel's script had a broken line (0.15.0), so the pop-out panel could stay blank.
- The first Arduino IDE start after installing the add-on waits up to 4 minutes (it unpacks the add-on).

## 0.15.0
- **Pop out.** The in-chat panel has a "Pop out full screen" button (and "Picture in picture"
  where the Claude app offers it). The dashboard opens on the 3D wiring steps.
- **Dashboard inside Arduino IDE 2.** New add-on (`ide-extension/`, a small VS Code extension):
  a "Project dashboard" button in the IDE's bottom bar opens the open sketch's dashboard in a
  panel beside the code (drag it out to make it its own window). It reloads when Claude updates
  the dashboard. Install with `ide` action `addon`; it loads after the IDE restarts. It only opens
  when you click it.

## 0.14.1
- Soil moisture sensors are drawn as a probe (board with two prongs), not a dial.
- Parts page says it is worked out from the sketch and its saved wiring.

## 0.14.0
- **Project dashboard in the chat.** `show_page` with a project's name builds one page with tabs:
  Overview (what it does, board, pin + wiring check, pin table), Wiring (3D steps), Schematic &
  parts, and Code. It is made fresh each time and saved as NAME_dashboard.html.
- The parts page and schematic now take the real parts from the project's wiring.json, instead of
  guessing from the code ("analog sensor", "LED / output device").

## 0.13.2
- Fix: `wiring_steps` crashed on a project whose wiring.json lists the board's built-in LED
  (no breadboard ends). Built-in parts are on the board, so nothing is drawn for them.

## 0.13.1
- Projects are found by name: "my moisture detector", "moisture_detector" or "moisture" all find
  Documents\arduino-mcp-sketches\moisture_detector, in every tool that takes sketch_path.
  `project` action `list` shows your projects with their board. A name that isn't found lists them.
- `wiring_steps` with only a project name draws that project's saved wiring (wiring.json).
- Skills: read the project before answering; never guess the board or pins.

## 0.13.0
- **Pages inside the chat.** New tool `show_page`: the 3D wiring steps, the wiring dashboard and
  saved plots show as an interactive panel right in the Claude conversation (MCP Apps), instead of
  a file you have to find. The skills call it after making a page. Only pages this plugin made can
  be shown; the .html file is still written for apps that can't show panels.

## 0.12.30
- Wiring schematic: one part on several pins is drawn once, with every wire to it labelled by
  its pin name (e.g. AO, VCC in red) and one GND.

## 0.12.29
- A new Arduino IDE window now opens **behind** the window you're using (it shows on the
  taskbar until you click it). Before, it didn't take your keyboard but was still drawn on top.

## 0.12.28
- Wiring dashboard: one part on several pins (`// PART: Soil moisture sensor, signal AO -> A0` and
  `..., power VCC -> D7`) is listed once, not as two parts to buy.
- Wiring dashboard: "Tools you need" is now "Also needed" and lists only electronic extras
  (breadboard, jumper wires, resistors); no screwdrivers, strippers, chargers or meters.

## 0.12.27
- New example `examples/moisture_detector` (Mega, soil moisture sensor): the model for how every
  sketch explains itself. A header with LIBRARIES NEEDED, WIRING, WHAT IT DOES and an INDEX of
  which lines do what, `[n]` section markers, and a comment on each line. CI compiles it.
- `arduino-dev` rule 2 now asks for exactly this header.

## 0.12.26
- Fix: the code index gave a function the wrong line (and no description) when it came right
  after an `#include` and a comment.

## 0.12.25
- The code index at the top of a sketch (`explain` index) now lists the libraries it needs
  (with the Library Manager name to install, or "built in", or "none") and a one-line
  description of each function from the comment above it.
- `arduino-dev`: every sketch Claude writes explains itself: a plain-words header (what it
  does, wiring), a comment on each block and on each line that isn't obvious, then the code index.

## 0.12.24
- Plugin description lists the 6 skills.
- `wiring-guide` also covers the wiring dashboard (schematic, pins, parts, where to buy).
- `live-plot`: with no board plugged in, it offers a Wokwi simulation (or a labelled demo) instead.

## 0.12.23
- New skills `board-serial` (find the board, read and send serial), `wiring-guide` (3D wiring
  steps, pin and power check, parts list) and `live-plot` (live graph or recording of sensor
  values). The tools were there before; these skills make Claude use them when you ask in plain words.

## 0.12.22
- **Fix:** reopening the IDE (`ide open`) took your keyboard and cursor: it had no focus guard,
  and for a sketch that was already open it brought the window to the front with an Alt key press.
  Now every IDE action runs in the background.
- Removed everything that could press keys, move the mouse or pull a window forward: the
  Ctrl+R / Ctrl+U shortcuts, the Sketch-menu clicks (`ide_menu.py`, `comtypes`), and the old
  Library Manager typing. `ide upload` now points to `test_on_board`, which uploads without the IDE.
- A test reads the code and fails if any of these come back.

## 0.12.21
- New skill `library-update` and `library(update=True)`: updates installed libraries to their
  newest version (all, or one by name) in the background, like the IDE's "Updates are available
  for some of your libraries" notice, then says what changed. Claude recompiles your sketch
  afterwards to check nothing broke. It always refreshes the library list first, so a release
  from today is found. Tested on a real PC: Adafruit Unified Sensor 1.1.15 -> 1.2.0 in 5 s, and
  the weather sketch still compiled.

## 0.12.20
- `ide open` starts Arduino IDE straight away; looking for a plugged-in board (a few seconds) now
  runs afterwards in the background.

## 0.12.19
- New skill `forced-close-ide` and `ide` action `close`: force-closes a stuck Arduino IDE (every
  IDE window and its helper processes, nothing else) when you ask, e.g. "close the IDE". Sketch
  files on disk are kept.
- Tested on a real PC: it closed all 8 Arduino IDE processes and nothing else, and Hai confirmed
  "close the IDE" works from Claude. (If it does nothing, check that the arduino plugin is
  installed in Claude: without it Claude has no Arduino tools.)
- Tested on a real PC (0.12.18): library auto-install, then Verify pressed in the background,
  31 s in all, and the IDE never came to the front.

## 0.12.18
- New IDE windows are no longer asked to start minimized: Arduino IDE ignores it, and a minimized
  IDE would hide the code as it appears and skip Verify. Tested on a real PC (0.12.17): a
  full-screen window stays full screen, and a new IDE window opens beside a normal window without
  taking the focus.

## 0.12.17
- Fix: the plugin could knock you out of a full-screen window (game, video, F11 browser, VR app).
  A newly opened Arduino IDE window grabbed the focus about 1 s after it appeared, just after the
  focus guard had stopped. Now:
  - No new IDE window is opened while you're in a full-screen window (the check still runs).
  - The focus guard keeps working for 6 s after the window opens.
  - Verify is not pressed in a minimized IDE, so it is never restored over your work.
- Tested on a real PC (0.12.16): libraries installed by themselves (DHT + NewPing in one go),
  Verify pressed in the background, the IDE compiled, 42 s in all.

## 0.12.16
- Faster: code appears in the IDE about 2.5 times quicker (50 words in about 3 s instead of 11;
  long code at most about 8 s), and writing starts 1 s after a new IDE window shows instead of 3.
- Tested on a real PC (0.12.15): code appeared word by word, the IDE never came to the front, and
  the "EPIPE" error loop is gone.

## 0.12.15
- **Fix (important):** Arduino IDE could crash in a loop of "A JavaScript error occurred in the
  main process: EPIPE: broken pipe" dialogs that couldn't be closed. The plugin opened the IDE with
  `os.startfile`, so the IDE inherited the plugin's connection to Claude as its console; when
  Claude restarted the plugin, every IDE log line failed. The IDE is now started through
  `cmd /c start` with its console on NUL.
- `ide type`: if the IDE window doesn't appear in time (low memory), the code is still written
  to the file, so the following check doesn't compile an empty sketch.

## 0.12.14
- Pages don't open by themselves at all (0.12.13 still opened each one once). See below.

### Issue being fixed: Claude took over the screen while you worked elsewhere
Reported 2026-12-08 while watching the plugin work in Arduino IDE:
- Browser tabs kept popping up (many "Face Fan" wiring tabs), even while working in another tab.
  Cause: one of the plugin's own tests opened the page in the real browser on every test run, and
  the tools opened a new tab on every run. Fixed in 0.12.13 / 0.12.14.
- The code was select-all, deleted and typed again 4 to 5 times, and new Arduino IDE windows
  opened. Cause: repeated test runs, the retry when words went missing, and each new test sketch
  getting its own IDE window. Fixed: the code is written into the file (only the changed words)
  and the IDE shows it; one sketch per task.
- The IDE and the Sketch menu took the keyboard focus, so words typed elsewhere could end up in
  the code. Fixed: no keys, clipboard or focus are used for typing and Verify; a new IDE window
  hands the focus straight back.
- The setup took about 10 minutes for the weather and servo sketches, mostly test runs and fixes
  in between. A full run now takes about 20 s plus any library download.

Still open, to test next on a real PC:
- 0.12.14 itself hasn't run in Arduino IDE yet (the parts were tried there before merging).
- The background Verify click uses a fixed spot on the toolbar; only tested at 100% scaling.
- Stopping when you edit the same sketch while Claude writes it has only an automatic test.
- `ide upload` still uses the Sketch menu and brings the IDE to the front (use `test_on_board`).
- A brand-new sketch still opens its own IDE window on screen.

## 0.12.13
- Pages (wiring steps, parts guide, plots, Falstad) no longer open in the browser by themselves:
  the reply gives the link and you open it when you want. Later runs update the same file, so
  reload the tab. `ARDUINO_MCP_BROWSER=1` opens each page once. The tests can no longer open your
  browser or write into your Documents folder (they had opened many "Face Fan" tabs).
- Verify is pressed in the background: a click sent only to the IDE window's Verify button, so the
  IDE doesn't come to the front and your cursor doesn't move. Not pressed when the IDE is zoomed out
  (the click could hit Upload).
- `ide type` and `check_sketch(code=...)` on an open sketch rewrite only the changed words, and stop
  if you edit that sketch meanwhile. A new IDE window that grabs the focus hands it straight back.
- `ide upload` still uses the Sketch menu and brings the IDE to the front; use `test_on_board`.

## 0.12.12
- Nothing takes your keyboard or window focus any more, so you can keep working in other windows
  while Claude works in the Arduino IDE:
  - `ide type` writes the code into the sketch file word by word and the IDE shows it as it grows
    (no select-all, no pasting, no clipboard). `how="keys"` is the old way.
  - The Sketch menu is clicked without calling the IDE to the front and closed without the Escape
    key. (Correction: in a real test the menu click still brought the IDE to the front; 0.12.13
    presses Verify in the background instead.)
  - An IDE window that is already open is left where it is.
  - No Ctrl+R / Ctrl+U fallback unless `ARDUINO_MCP_IDE_KEYS=1`.

## 0.12.11
- The IDE's Verify is clicked as soon as the missing libraries are installed, before Claude's own
  check compile, so the click comes after about 10 s instead of about 20 s (tested on a real PC).
- `ide type`: waits 5 s for a newly opened IDE window to be ready (early words were lost), types
  a little slower so you can follow it (long code takes about a minute at most), and types once
  more if the saved file doesn't match.

## 0.12.10
- Faster library auto-install: every #include the known-libraries table covers is installed in
  one go, without a Library Manager search, so the IDE's Verify click comes sooner (2 compiles
  instead of 3 for a sketch with two missing libraries).
- `ide type` puts the code in the editor word by word (was line by line), so you see it being
  written. `by="line"` keeps the old way.

## 0.12.9
- Tested on a real PC: libraries installed by themselves, then Sketch > Verify/Compile was clicked
  in the IDE and it compiled.
- Safety: the Ctrl+R / Ctrl+U fallback is used only when it's certain nothing was clicked, so
  Upload can't run twice.
- `ide_menu.py --find` reports the item's real enabled state. Outdated sketch.yaml note removed.

## 0.12.8
- Verify and Upload are real clicks in the Arduino IDE menu: the Sketch menu opens and
  Verify/Compile or Upload is clicked, so you see it happen in the IDE (Windows, UI Automation via
  `comtypes`, installed on first use; no typing). Used by `ide verify`, `ide upload`, and by
  `check_sketch` after it installs missing libraries. If the menu can't be used (IDE not in
  English) it falls back to the Ctrl+R / Ctrl+U shortcut.

## 0.12.7
- **Fix (important):** 0.12.6 could erase the open sketch. It opened the IDE's Library Manager
  with Ctrl+Shift+I, but that key toggles the panel, so the second search was typed into the
  code editor and saved. The Library Manager typing is removed. Libraries are still installed
  automatically, and Verify is still pressed in the IDE afterwards. Don't use 0.12.6.

## 0.12.6
- Missing libraries are shown in the Arduino IDE itself: its Library Manager opens and searches
  for each library while it is installed, then Verify is pressed in the IDE.
- The live console window from 0.12.5 is off by default (`ARDUINO_MCP_LIVE_WINDOW=1` turns it on)
  and fixed: it no longer opened blank or wrote into the MCP connection.

## 0.12.5
- Transparency: on Windows the first tool call opens a live "Arduino MCP - what Claude is doing"
  window that shows every step (compile, library install, upload) as it happens.
- After installing missing libraries, `check_sketch` presses Verify in the Arduino IDE window, so
  you see the IDE compile with the new libraries too.

## 0.12.4
- Opening a sketch in Arduino IDE (Windows) now waits up to 30 s for its window and says
  `Opened` only when it really shows. If it never shows, it says `ARDUINO IDE DID NOT OPEN` with
  the free memory and what to do, and tries again next time instead of giving up.
- If the sketch is already open in Arduino IDE, that window is brought to the front instead of
  opening a second copy.

## 0.12.3
- When the PC runs out of memory (Windows "paging file is too small"), the tools now say
  `PC OUT OF MEMORY` and what to close, instead of `COMPILE FAILED`, which looked like a code bug.
- Opening a sketch in Arduino IDE now says it was sent to the IDE, not that it opened, because
  the tool can't see whether the IDE window really loaded it.

## 0.12.2
- Fix: the automatic library install skipped `DHT.h` on a real PC. The Library Manager entry
  "DHT sensor library" doesn't list its headers, so it never matched. Now a table of common
  headers whose library name differs is checked first (DHT, LiquidCrystal_I2C, Adafruit_NeoPixel,
  U8g2lib, ...), then a name whose first word is the header. After installing, it checks the
  library really has the header and removes it again if not. "Which one?" lists the likeliest
  libraries first instead of alphabetical ones.

## 0.12.1
- `check_sketch` and `test_on_board` now install missing libraries by themselves: paste a sketch
  from anywhere, and every `#include` the Library Manager knows is installed and the sketch is
  compiled again. Only a library it can't identify for sure still asks you. Turn it off with
  `ARDUINO_MCP_AUTO_LIBS=0`.

## 0.12.0
- New tool `falstad`: builds your circuit for the Falstad simulator (falstad.com/circuit) and
  opens it, so you watch the current flow. From the project's `wiring.json` / Wokwi
  `diagram.json` plus the sketch's pin states (HIGH, LOW, PWM, servo pulses), or from a simple
  parts list for circuits without a board. Writes a `.txt` to import and a page with the link.

## 0.11.1
- Fix: on Windows, tools that run arduino-cli (`library find`, `size`, ...) could hang forever,
  because the child process inherited the MCP server's input pipe. They now get no stdin.
- CI: compile the `ros2_bridge` example (with the Servo library) and stop a stuck test after 2 minutes.

## 0.11.0
- **Not tested on a real board yet:** `simulate` with a real Wokwi run, `selftest upload=True`,
  `calibrate` sweeps on a real servo or motor (and the Motor Carrier calibrator), and `plot` on a
  real port. They pass the unit tests against a simulated board; please report what you find.
- New tool `plot`: a live Serial plotter in the browser (updates while the sketch runs, pause,
  hide a line, time window). `stop` saves a CSV and a plot page with min/max/mean per value.
  Upload, `serial` and `log` stop it for you, so the port is never left busy.
- New tool `pin_check`: pins used twice in the sketch or wired to two parts, PWM on non-PWM pins,
  interrupt / Serial / I2C clashes, sketch vs wiring, and a pin table. Reads `wiring.json` or a
  Wokwi `diagram.json`. Also understands `Stepper` constructor pins now.
- New tool `simulate`: runs the sketch in Wokwi (wokwi-cli + `WOKWI_CLI_TOKEN`) as a test step
  before uploading, with `expect` / `fail_on` like `test_on_board`. Without wokwi-cli it says so
  and still checks `diagram.json` against the sketch.
- `library`: `find=<sketch>` lists the libraries a sketch needs, which are installed and which
  are missing (`install=True` installs them); `search` shows versions and headers; `lock` also
  writes a `pinned` build profile with exact versions into `sketch.yaml`.
- New tool `calibrate`: uploads a small calibrator, sweeps a servo (or ramps a motor) and finds
  the safe min/max angle (or start duty) from a current-sense pin or carrier encoder; without
  feedback it asks you where it buzzed. `save` writes `NAME_MIN` / `NAME_MAX` into the sketch.
- New tool `size`: flash and RAM per sketch (or for every sketch in a folder) with the biggest
  functions and variables, and a warning near the limit.
- New tool `selftest`: arduino-cli works, board detected, its core installed, and it answers
  over Serial (`upload=True` proves two-way Serial with a ping sketch).

## 0.10.0
- New tool `explain`: a code index (functions, classes, pin setup, globals with file:line),
  written to `CODE_INDEX.md` and as a comment block at the top of the sketch, and a
  per-function explainer (code, calls, called by, callbacks, pins and globals used).
- New tool `snippets`: save code under a name with tags, find it, put it into a sketch
  (above `setup()`, or as its own `.h` file). Plain files in `Documents/arduino-mcp-sketches/snippets`.
- New tool `ros2`: a serial ROS 2 bridge for any board (Mega, Uno, Nano 33 IoT), no micro-ROS.
  `setup` adds `RosBridge.h` and the bridge node; `check` lists every part in the wiring spec
  and says which are answering, silent, erroring, missing from the sketch, or only checkable by eye.
- New tool `project`: `new` makes a project folder (sketch, sketch.yaml, wiring.json,
  libraries.lock, README); `check` finds pin conflicts, PWM/interrupt pin mistakes, power and
  shared-ground problems, and pins that differ between the sketch and the wiring.
- New tool `log`: Serial to CSV plus a plot page, with min/max/mean per column.
- `check_sketch` now also runs the pin checks, compares with `wiring.json` when the sketch has
  one, and warns when flash or RAM is nearly full.
- `library lock=<sketch>` pins library versions in `libraries.lock`; `install` takes
  `Name@version` or a lock file.

## 0.9.5
- GitHub Actions: tests on Windows, macOS and Linux, example sketch compiles,
  plugin build, and automatic Releases with `arduino.plugin` attached.
- Tests, contributing guide, issue and PR templates.

## 0.9.4
- Publishing rule in the skill: when Claude commits, pushes or publishes a project
  for you, you are the only author. Claude is credited only as an assist tool.

## 0.9.3
- Wiring steps: USB cable from the board to a laptop (with webcam), and a 9V
  battery into the power module socket. Every project ends with this step.

## 0.9.2
- `ide open` saves the board that is actually plugged in, never a guessed default.

## 0.9.1
- The 3D wiring steps open automatically after the first clean compile of a new
  sketch that uses wired parts.

## 0.9.0
- New tool `wiring_steps`: a 3D step-by-step breadboard wiring page (Back / Next,
  Show all, tilt slider). Colours only, no text on the wires.

## 0.8.0
- Detailed wiring drawing: real Nano header pins and Motor Carrier ports.

## 0.7.x
- Blueprint-style schematic in the parts page, PNG for chat.

## 0.6.x
- `check_sketch guide=True`: parts page with wiring, parts and software
  checklists, where-to-buy search links, similar projects and CAD links.

## 0.5.0
- Fewer, smaller tools (7) to save tokens.

## 0.4.0
- `ide type`: types the code into the Arduino IDE editor so you can watch.

## 0.3.0
- Board and port auto-detection, NEED INPUT / PORT BUSY / MISSING LIBRARY replies.

## 0.2.x
- Opens sketches in Arduino IDE, presses Verify / Upload, log of every step.

## 0.1.0
- First version: compile, upload, Serial test, library fact-check.
