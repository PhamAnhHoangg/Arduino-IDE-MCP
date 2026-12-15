<div align="center">

<img src="docs/logo.png" width="128" alt="Arduino IDE MCP logo">

# Arduino IDE MCP

**Let Claude write, compile, upload, test and debug Arduino code on your real board.**

[![CI](https://github.com/PhamAnhHoangg/Arduino-IDE-MCP/actions/workflows/ci.yml/badge.svg)](https://github.com/PhamAnhHoangg/Arduino-IDE-MCP/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/PhamAnhHoangg/Arduino-IDE-MCP?include_prereleases)](https://github.com/PhamAnhHoangg/Arduino-IDE-MCP/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Quick start](#quick-start) ·
[Proof](#proof-a-real-project) ·
[Features](#features) ·
[Tools](#tools) ·
[Install](#install) ·
[Troubleshooting](#troubleshooting) ·
[Development](#development)

</div>

An [MCP](https://modelcontextprotocol.io) server and Claude plugin built on the
official [`arduino-cli`](https://arduino.github.io/arduino-cli/). Plug in your
Arduino and ask:

> Write a sketch that blinks the LED and prints "TEST ok" every second, then
> test it on my board.

Claude compiles it, reads the errors, fixes them, uploads it, reads the Serial
output and tells you **PASS** or **FAIL**, looping until it works. It runs on
**your own computer**, because it needs the USB port.

## Quick start

You need **Python 3.10+** and **arduino-cli** ([how to install](#1-install-arduino-cli)).
The plugin installs its Python packages by itself on first start.

**Claude Code**

```
/plugin marketplace add PhamAnhHoangg/Arduino-IDE-MCP
/plugin install arduino@arduino-ide-mcp
```

Restart Claude Code and check `/mcp`: `plugin:arduino:arduino` should be connected.

**Claude desktop app:** download `arduino.plugin` from the
[latest Release](https://github.com/PhamAnhHoangg/Arduino-IDE-MCP/releases/latest)
(or [`dist/arduino.plugin`](dist/arduino.plugin)) and upload it in the app's
plugin settings, or drag it into a chat.

On macOS/Linux, if `python` isn't found, edit `.mcp.json` to use `python3`.

## Proof: a real project

**[ELEGOO-2560-fan-OpenCV](https://github.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV)**
is a face-following fan on an ELEGOO Mega 2560 (OpenCV webcam, SG90 servo,
L293D). With this plugin, Claude compiled and checked the sketch on the real
toolchain, opened it in Arduino IDE, found the COM port and generated the 3D
wiring steps used to build it. It works on real hardware.

| Camera finds the face | Servo + fan on the real board |
|:---:|:---:|
| [![camera demo](https://raw.githubusercontent.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV/main/media/demo_camera.gif)](https://github.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV) | [![fan demo](https://raw.githubusercontent.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV/main/media/demo_fan.gif)](https://github.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV) |

---

## Features

### The test and debug loop

1. **`check_sketch`** compiles with no board needed and returns each error with
   the file, line, code and a plain-English hint. It also catches what the
   compiler doesn't: a missing `Serial.begin`, long blocking `delay()`s,
   `while(!Serial)` freezing on battery, and a missing `controller.begin()` /
   `controller.ping()` for the Arduino Motor Carrier.
2. **`library`** reads the real function names and parameters from the
   installed library's `.h` files, so Claude doesn't invent functions.
3. **`test_on_board`** compiles, uploads, opens Serial, sends test lines, reads
   the output and answers **PASS** / **FAIL** in one call (`expect`,
   `fail_on`, `send`).

Paste code straight in (`code`) or point at a `.ino` file or sketch folder.
Re-compiles are faster because each sketch keeps its build folder. The plugin
also adds the `arduino-dev` skill, which teaches Claude this check, fix, test loop. A `library-update` skill updates your libraries when you ask ("update my libraries", or when the IDE says updates are available). A `forced-close-ide` skill closes a stuck Arduino IDE when you ask ("close the IDE"): only the IDE, never other apps. A `board-serial` skill finds your board and reads or sends serial ("what is my board printing"). A `wiring-guide` skill shows the 3D wiring steps and checks your pins ("how do I wire this"). A `live-plot` skill graphs or records sensor values ("graph my sensor"). A `ros2-live-view` skill shows the project live in ROS 2 RViz2, and in Gazebo with a camera ("show my project in RViz").

Pages show up **inside the Claude chat**: say "show my moisture detector" and the project dashboard (overview, 3D wiring steps, schematic and parts, code) appears as a panel in the conversation, and saved plots too (`show_page`, using [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview)). The .html file is still written, for apps that can't show panels. The dashboard has two schematics: a simple one and a **pro one drawn like LTspice, with the LTspice files** (`.asc` to open and Run in LTspice, `.cir` for any SPICE program). If LTspice is installed, the plugin also runs the simulation itself in the background and shows a chart of the sensor voltage, the analogRead() value and what your code makes of it. The panel can pop out full screen, and the same dashboard can sit **inside Arduino IDE 2**: ask Claude to install the dashboard add-on (`ide` action `addon`), restart the IDE, and click **Project dashboard** in its bottom bar. The add-on also checks your wiring every time you save (green or red **Wiring** badge), lists all your projects under a **Projects** button in the bottom bar, and puts **Check wiring / Compile / Live plot / Simulate** buttons on the dashboard (Upload is the IDE's own arrow). A **Background** button on the dashboard lets you put your own picture (or a ready-made look) behind the dashboard. The LTspice file (`.asc`) is one connected circuit (pin 7 → 10k → A0 → soil probe → GND, with the A0 input), drawn with the Arduino board and the sensor module as blocks joined by wires, and the dashboard shows that same file drawn the way LTspice shows it. The board's own LED is not part of it.

Every sketch Claude writes explains itself: a header with the libraries it needs, the wiring, what it does and an index of which lines do what, plus a comment on each line. See [`examples/moisture_detector`](examples/moisture_detector/moisture_detector.ino).

### 3D wiring, one step at a time

When a new sketch with wired parts first compiles, Claude opens a step-by-step
3D breadboard page **by itself** (or ask "show me how to wire it step by step"):

- a **tilted 3D breadboard** with the board, chips, power module, servo and motor,
- **one step per screen**: new wires bright, earlier wires faded, used board pins light up yellow,
- **Back / Next** (or arrow keys), **Show all**, and a **tilt** slider,
- **no text on the wires**, so nothing hides the hole a wire goes into.

![3D wiring steps](docs/wiring_steps.png)

<details>
<summary><b>How Claude describes a build</b></summary>

Parts plus steps. Wire ends are a breadboard hole (`j10`), a rail (`+top`,
`-bot`, `-bot:13`), a board pin (`pin:10`, `pin:GND`), a part terminal
(`servo.SIG`, `motor.1`), a chip pin (`U1.3`, which picks a free hole in that
pin's column), the board's USB port (`usb`, to a `laptop` part's `pc.USB`) or a
power module's battery socket (`power.jack+`, `power.jack-`). Boards: Mega and
Uno (others are drawn as an Uno-size board). The page is saved as
`<title>_wiring_steps.html`. Example:
[`examples/face_fan_wiring/spec.json`](examples/face_fan_wiring/spec.json).
</details>

### Parts page: what you need and where to buy it

Ask "show me what I need for this sketch". `check_sketch` with `guide=True`
writes `<sketch>_parts.html` and opens it: a blueprint-style wiring drawing
(also saved as `<sketch>_schematic.svg`), parts, tools and software
checklists, shop search links, similar projects and CAD / 3D-print models.

<details>
<summary><b>More about the parts page</b></summary>

- The **wiring drawing** shows the board from above with its real header pins
  (Nano-size boards), the Motor Carrier's SERVO 1-4 / M1-M4 / battery ports,
  and each wire from the exact pin or port to the part. Carrier port positions
  are approximate (Arduino doesn't publish them); other boards are drawn as a
  simple pin list.
- **Checklists:** parts, tools (only the ones the sketch needs) and software
  (board package, libraries).
- **Where to buy:** search links for Amazon (pick your country), AliExpress,
  eBay, the Arduino Store, price comparison and shops near you. They are
  searches, not checked prices or stock.
- **Similar projects** (Arduino Project Hub, Hackster, Instructables) and
  **CAD / 3D-print models** (Printables, Thingiverse, GrabCAD).
- It is worked out from the code, so it knows the pins and ports, not the exact
  part you plugged in. Name a part with a comment like `// PART: SG90 servo -> SERVO1`.

![face fan schematic](docs/face_fan_schematic.png)
</details>

### It fills in the details itself

You don't need to tell Claude the board or port. The tools detect the plugged-in
board and port, remember them in the sketch's `sketch.yaml`, install a missing
board package, name a missing library, and tell you what to close when the port
is busy. With several boards (or none), Claude asks one short question instead
of failing.

The default board is the **Arduino Nano 33 IoT** (`arduino:samd:nano_33_iot`).
For any other board, tell Claude ("use an Uno") or change the default in
[Settings](#settings).

### See what Claude is doing

- **Arduino IDE shows the code.** The first check opens the sketch in Arduino
  IDE, and Claude keeps writing to that file, so you see each change.
- **Every reply says what ran:** a short `[did: ...]` line lists each
  arduino-cli command, port and time. The full log is in
  `Documents/arduino-mcp-sketches/arduino-mcp.log`.
- **Missing libraries (Windows):** a check installs them through arduino-cli (into the same
  library folder the IDE uses), then presses Verify in the Arduino IDE window so you watch the
  IDE compile with them (`ARDUINO_MCP_IDE_VERIFY=0` stops that). Showing the install in the
  IDE's Library Manager is not done yet: it needs a safe way to click inside the IDE.

<details>
<summary><b>Typing into the IDE, Verify/Upload buttons, and why not computer use</b></summary>

- **Board setting.** The server saves the board (and, after the first upload,
  the port) in `sketch.yaml` with `arduino-cli board attach` for its own tools.
  **Arduino IDE 2.3 does not read that file** (tested), so for the IDE's own
  buttons pick the board once in the IDE's dropdown; it remembers it.
- **`ide type`** writes the code into the sketch file word by word, and the
  open Arduino IDE reloads it each time, so you watch the code appear. Only the
  changed part is rewritten. It never presses keys or uses the mouse or clipboard,
  so you can keep working in another window. If you edit that same sketch
  meanwhile, it stops instead of writing over your text.
- **`ide verify`** (also used after `check_sketch` installs missing libraries)
  sends a click only to the IDE window's Verify button. Your cursor doesn't move
  and the window you are in stays in front. The IDE's build files show whether it
  started compiling; the result itself can't be read, so Claude confirms with a
  normal check.
- **`ide upload`** isn't pressed in the IDE (its menu took the keyboard). Use
  `test_on_board`: it uploads in the background and checks the board answers.
- **Nothing takes your keyboard, mouse or window focus.** No skill presses keys,
  moves the mouse or brings a window to the front; a test checks the code for it.
- **`ide close`** force-closes every Arduino IDE window (only the IDE, nothing
  else), for when it's stuck. Sketch files on disk are kept. Tested on Windows
  with Arduino IDE 2.3.11. Just say "close the IDE".
- **Pages** (wiring steps, parts guide, plots, Falstad) don't open by
  themselves: Claude gives the link and you open it when you want. Later runs
  update the same file, so reload its tab. `ARDUINO_MCP_BROWSER=1` opens each
  page once.
- **Opening a sketch** that isn't open yet starts a new IDE window. If it takes
  the focus, the focus goes back to your window right away.
- **Why not computer use?** Each screenshot step costs roughly 1,000 to 1,500
  tokens and a few seconds, so a compile, fix and upload loop would take minutes
  and tens of thousands of tokens. Arduino IDE 2 has no official API. So the real
  work goes through arduino-cli (the same engine, boards and libraries as the
  IDE), and the IDE is used to *show* you the code.
- **Token use:** the tool definitions are short and Claude Code usually loads
  them only when needed. Replies are compact: errors only, repeated Serial lines
  collapsed (`READY (x12)`), long paths shortened.
</details>

### Before the board: self-test, pins, simulation, size

- **`selftest`** checks, in order: arduino-cli works, a board is detected (and which), its
  board package is installed (`fix=True` installs it), and the Serial port opens. With
  `upload=True` it loads a small ping sketch and checks the board answers `pong`.
- **`pin_check`** prints every pin with what the code does with it, its name in the code and
  what it is wired to, then lists problems: a pin wired to two parts, a motor on a pin without
  PWM, a pin the board doesn't have, plus everything `project check` finds. It reads the
  sketch folder's `wiring.json`, or a Wokwi `diagram.json`.
- **`simulate`** runs the sketch in [Wokwi](https://wokwi.com) before you upload: it compiles for
  the board in `diagram.json`, runs it for `seconds`, and gives PASS / FAIL on the Serial text
  (`expect`, `fail_on`). It needs `wokwi-cli` and a free `WOKWI_CLI_TOKEN`
  ([get one](https://wokwi.com/dashboard/ci)). Without them it tells you and still checks the
  diagram's wiring against the sketch. Wokwi has no Nano 33 IoT, so a Nano 33 IoT sketch is
  simulated on the diagram's Uno / Nano / Mega stand-in.
- **`size`** compiles and shows flash and RAM as bars, the biggest functions and variables
  (read from the `.elf`), and `NEAR LIMIT` when flash is over 90% or RAM over 75%. Give it a
  folder of sketches to get one report per sketch.

### Live plot and calibration

- **`plot`** opens a chart in your browser that updates while the board runs (the same
  `23,512` or `dist:23 pot:512` lines the Arduino Serial Plotter reads). Pause it, pick a time
  window, hide a line. `plot stop` saves a CSV and a plot page and gives min/max/mean. It holds
  the port while it runs; uploads and `serial` stop it for you. `seconds=10` records for 10
  seconds and saves straight away.
- **`calibrate`** finds the safe range of a servo or motor. `sweep` uploads a small calibrator
  sketch and steps the servo out from 90 degrees. With a current sensor on an analog pin
  (`sense_pin="A0"`) it stops where the current jumps (the servo is pushing on its end stop) and
  backs off a few degrees; with the Motor Carrier's encoder it finds the lowest duty that turns
  a motor. Without feedback it sweeps and asks you where it buzzed. `save` writes
  `NAME_MIN` / `NAME_MAX` into your sketch. Re-upload your own sketch afterwards.
- **`library find=<sketch>`** lists every library the sketch includes: installed (with
  version), missing (with the Library Manager name to install, or `install=True`), or unknown.
  **`library lock=<sketch>`** pins the versions in `libraries.lock` and as a `pinned` profile in
  `sketch.yaml`, so `arduino-cli compile --profile pinned` builds with exactly those versions.

### Watch the current flow (Falstad)

- **`falstad`** turns your project into a circuit for the [Falstad circuit simulator](https://www.falstad.com/circuit/)
  and opens it, so you can watch the current move as yellow dots, see which wires are at 5 V,
  and click any part to change its value. It reads the project's `wiring.json` (or a Wokwi
  `diagram.json`) and the sketch: a pin set `HIGH` becomes a 5 V source, `analogWrite` becomes a
  490 Hz PWM wave, a `Servo` pin becomes 50 Hz pulses. `pins={"10": "pwm:180", "8": "low"}`
  overrides them. The L293D is drawn as outputs that follow their enable and input pins, a servo
  as the current it pulls, and a chip Falstad can't model is listed as left out.
- For electrical engineering circuits without a board, give a parts list instead:
  `circuit=[{"type": "battery", "a": "VCC", "value": 9}, {"type": "resistor", "a": "VCC", "b": "L", "value": "470"}, {"type": "led", "a": "L", "b": "GND"}]`.
  Ends with the same name are joined, `GND` is ground. Types: resistor, capacitor, inductor,
  led, diode, switch, button, lamp, motor, battery, ac, square, pin, wire.
- It writes `NAME_falstad.txt` (Falstad: File > Import From Text) and `NAME_falstad.html` with
  an "Open in the Falstad simulator" button.

### Projects, ROS 2, code index and snippets

`project` starts a project folder and checks pins, power and ground; `ros2` bridges the board to ROS 2 over USB and finds parts that aren't answering; `explain` indexes and explains the code; `snippets` saves code to reuse; `log` records Serial to CSV.

<details>
<summary><b>Project checks: pins, power and wiring</b></summary>

`project check` (and `check_sketch`, automatically) reads the sketch and finds:

- two names on one pin (`SERVO_PIN = 9` and `LED_PIN = 9`), a pin used as input and output
- `analogWrite` on a pin with no PWM, `attachInterrupt` on a pin that can't do interrupts
- pins 0/1 used while Serial is on, I2C pins used while `Wire` is on
- PWM pins the Servo library or `tone()` switch off (9/10 on the Uno, 44-46 on the Mega)
- flash or RAM nearly full after compiling, with a tip to wrap texts in `F("...")`

When the sketch folder has a `wiring.json` (the same spec `wiring_steps` draws), it also finds
pins that are wired but not used in the code (or the other way round), a servo or motor powered
from the board's 5V pin, a motor wired straight to a signal pin, and a missing shared ground
between the board and a separate power supply.
</details>

<details>
<summary><b>ROS 2 bridge and missing-part check</b></summary>

The board talks to ROS 2 over the USB cable you already use. A small header,
[`RosBridge.h`](ros2/RosBridge.h), sends short text lines; the bridge node
[`arduino_bridge_node.py`](ros2/arduino_bridge_node.py) on the computer turns them into topics:

| Board | ROS 2 topic |
|---|---|
| `bridge.data("us", cm)` | `/arduino/us` (`std_msgs/Float32`) |
| `bridge.actuator("servo", setServo)` | `/arduino/servo/cmd` (`std_msgs/Float32`) |
| `bridge.ok(..)` / `bridge.error("us", "no echo")` | `/arduino/health` (JSON) and `/diagnostics` |

Why not micro-ROS: it doesn't run on the Mega 2560 (8 KB RAM) and needs its own agent and
library build. The serial bridge works on the Mega, Uno and Nano 33 IoT with no extra library.

`ros2 check` compares the parts in `wiring.json` with what the board reports and explains the gap:

```
MISSING-PART CHECK 'Face fan': 1 of 3 parts that can report are answering
  NOT_IN_SKETCH servo (SG90, actuator)  in the wiring but the sketch never reports it
  ERROR         us (HC-SR04, sensor)  board says: no echo (check VCC, GND, TRIG, ECHO)
  OK            led (led, actuator)
  BY_EYE        U1 (L293D, passive)  can't report itself: check it is on the breadboard and wired
```

It reads `/arduino/health` when ROS 2 and the bridge node run, and reads Serial directly when
they don't, so the check works before ROS 2 is installed. Passive parts (chips, resistors, the
power module) can't report themselves, so they are listed to check by eye. A servo or plain DC
motor can't tell the board if it moved either: watch it, or use a motor with an encoder.

**What you install for ROS 2** (on Windows): WSL2 with Ubuntu 24.04, then
`sudo apt install ros-jazzy-ros-base python3-serial`, and
[usbipd-win](https://github.com/dorssel/usbipd-win) to pass the Arduino's USB port into WSL.
Then:

```
python3 ros2/arduino_bridge_node.py --port /dev/ttyACM0 --parts ros2/parts.json
ros2 topic echo /arduino/health
ros2 topic pub -w 1 --once /arduino/servo/cmd std_msgs/msg/Float32 "{data: 90}"
```

Try it without ROS 2: `python ros2/arduino_bridge_node.py --mock < board_output.txt`.
Without the board: `--sim` pretends to be one (a soil value that rises and falls). `--echo 5` prints the values for 5 seconds without ROS.

**Windows with ROS 2 in WSL:** the `ros2` tool's `start` action finds the WSL distro with ROS 2 Jazzy and starts the bridge there. The COM port stays on Windows: `ros2/serial_pipe.py` runs with Windows Python and passes the serial bytes over stdin/stdout, so no usbipd or admin rights are needed. By hand, inside WSL:

```bash
python3 ros2/arduino_bridge_node.py --port COM5 --parts ros2/parts.json --win-python python.exe
```

**Live 3D view (RViz2 / Gazebo):** `ros2` action `view` opens RViz2 with the board and every part drawn from `parts.json`: parts coloured by health, a live bar and number for each sensor value (the soil probe turns from brown to blue as it gets wetter), an LED that glows when on, and a status line. `camera=0` adds the laptop webcam picture (captured on Windows with OpenCV, passed into WSL); `gazebo=True` adds a Gazebo world of the build with a camera looking at it, shown in RViz2 (`gazebo_gui=True` also opens Gazebo). The IDE dashboard has **3D live (RViz2)** and **Gazebo + camera** buttons. Without a board, the view runs on a pretend board. By hand: `python3 ros2/arduino_viz_node.py --parts ros2/parts.json --rviz`.

The moisture detector ([`examples/moisture_detector`](examples/moisture_detector/moisture_detector.ino)) publishes /arduino/soil, /arduino/soil_raw and /arduino/soil_dry; send `-1` (auto), `0` or `1` to /arduino/led/cmd.
Example sketch: [`examples/ros2_bridge`](examples/ros2_bridge/ros2_bridge.ino).
</details>

<details>
<summary><b>Code index and explainer</b></summary>

`explain index` scans the sketch folder (or a library folder) and lists every function,
class, pin setup (`pinMode`, `servo.attach`, `attachInterrupt`, `Serial.begin`) and global,
with its file and line. It writes `CODE_INDEX.md` and puts a short comment index at the top
of the main `.ino`, so you see where everything lives when you open the sketch:

```
// ===== CODE INDEX (made by Arduino MCP, re-run `explain index` to update) =====
//  2 files. Ask Claude: explain <function name>
//  functions:
//    setServo                     line 44
//    readCm                       line 54
//    RosBridge::update            RosBridge.h line 48
//  pin setup:
//    servo.attach(SERVO_PIN)      line 69
// ===== END CODE INDEX =====
```

Running it again refreshes that block instead of adding another one. `explain function`
with a name gives Claude the facts about that function: where it is, its code, what it
calls, who calls it (or which `attachInterrupt` / callback hands it over), and the pins and
globals it uses. Claude then explains it in plain words.
</details>

<details>
<summary><b>Snippets, libraries and logs</b></summary>

- `snippets save` stores code as a plain `.ino` file with a name, tags and a one-line note in
  `Documents/arduino-mcp-sketches/snippets` (change with `ARDUINO_SNIPPETS`). `insert` puts it
  above `setup()` with its `#include`s moved to the top, or into its own `.h` file.
- `library lock=<sketch>` writes `libraries.lock` with the version of every library the
  sketch uses; `install` with that file (or `Servo@1.2.1`) installs exactly those versions.
- `log` records Serial for a few seconds into a CSV file and opens a plot. It reads
  `23,512` and Serial Plotter style `dist:23 pot:512` lines.
</details>

### You stay the author

When Claude publishes a project for you (commit, push, a GitHub repo or a
README), the skill makes **you the only author**: your git name and email, no
"Co-Authored-By: Claude" or "Generated with Claude" lines. Claude is credited
only as an assist tool in the README's Credits.

## Tools

| Tool | What it does |
|---|---|
| `check_sketch` | Compile + clear errors + extra checks. Installs missing libraries by itself. No board needed. `guide=True` also opens a parts page (see below). |
| `test_on_board` | Write, compile, upload, Serial test, PASS/FAIL in one call. Board and port auto-detected. |
| `serial` | Send a line and/or read Serial output. |
| `library` | Real functions of an installed library, search the Library Manager (versions, headers), `find` what a sketch needs, `lock` exact versions in `sketch.yaml`. |
| `install` | Install a board core (`arduino:samd`) or a library (`Servo`). |
| `boards` | arduino-cli status and connected boards, or search a board's FQBN. |
| `ide` | Arduino IDE window (Windows), all in the background: `open`, `type` the code in, press `verify`, `close`. |
| `wiring_steps` | Opens a 3D step-by-step breadboard wiring page in your browser (see below). |
| `project` | `new`: a project folder with sketch, `sketch.yaml`, `wiring.json`, `libraries.lock`, README. `check`: pin conflicts, power and ground problems, sketch vs wiring. |
| `snippets` | Save code under a name with tags, find it again, put it into a sketch. |
| `ros2` | ROS 2 serial bridge for your board, and the missing-part check (see below). |
| `log` | Record Serial to a CSV file and open a plot of it. |
| `explain` | Code index (every function, class, pin setup and global with file and line) and a plain-words explanation of any function. |
| `plot` | Live Serial plotter in your browser; `stop` saves a CSV and a plot page. |
| `pin_check` | Pins used twice, PWM on a non-PWM pin, pin clashes, sketch vs `wiring.json` / Wokwi `diagram.json`, and a pin table. |
| `simulate` | Run the sketch in a Wokwi simulation before uploading (PASS / FAIL on Serial text). |
| `calibrate` | Find a servo's safe min/max angle (or a motor's start duty) and write them into the sketch. |
| `size` | Flash and RAM per sketch, biggest functions and variables, warning near the limit. |
| `selftest` | Board detected? Core installed? Does it answer over Serial? |
| `falstad` | Open the circuit in the Falstad simulator and watch the current flow (from `wiring.json` or a parts list). |

## Example prompts

- "List my connected Arduino boards."
- "Check `blink/blink.ino` and fix any errors."
- "Write a sketch that reads A0 and prints the value. Test it on COM5, expecting a number."
- "Run `examples/serial_selftest` on my board, send `ping`, expect `READY` and `pong`."
- "What functions does the ArduinoMotorCarrier library have for servos?"
- "Show me how to wire it step by step."
- "Run a self-test on my board."
- "Plot the sensor values live while I move my hand."
- "Check my pins before I upload."

> **Tip:** have the sketch print clear markers like `READY` or `TEST ok`,
> repeatedly or in reply to a command. Output in the first second after reset
> can be missed while USB reconnects. See
> [`examples/serial_selftest`](examples/serial_selftest/serial_selftest.ino).

---

## Install

The [Quick start](#quick-start) plugin install is the easiest. To add the server by hand:

### 1. Install arduino-cli

| System | Command |
|---|---|
| Windows | `winget install ArduinoSA.CLI` |
| macOS | `brew install arduino-cli` |
| Linux | `curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh \| sh` (puts it in `./bin`; move it onto your PATH) |

Already have **Arduino IDE 2** on Windows or macOS? You can skip this: the
server looks for the arduino-cli inside the IDE. No Python yet? Get it from
[python.org](https://www.python.org/downloads/) and on Windows tick **"Add
python.exe to PATH"**.

### 2. Download this repo and install the Python packages

**Code > Download ZIP** (or `git clone`), then inside the folder:

```
python -m pip install -r requirements.txt
```

### 3. Add it to Claude

**Claude Code** (terminal, VS Code / JetBrains extension):

```
# Windows
claude mcp add arduino --scope user -- python "C:\path\to\arduino-mcp\arduino_mcp.py"

# macOS / Linux
claude mcp add arduino --scope user -- python3 /path/to/arduino-mcp/arduino_mcp.py
```

Restart `claude` and type `/mcp`: **arduino** should be connected.

<details>
<summary><b>Claude Desktop</b></summary>

Settings > Developer > Edit Config, then add:
```json
{
  "mcpServers": {
    "arduino": {
      "command": "python",
      "args": ["C:\\path\\to\\arduino-mcp\\arduino_mcp.py"]
    }
  }
}
```
On Windows, write paths with double backslashes. On macOS/Linux use `python3`
and a normal path. Restart the app.
</details>

<details>
<summary><b>VS Code (Copilot agent mode)</b></summary>

Copy `vscode-mcp.example.json` to `.vscode/mcp.json` in your project, fix the
path inside, and click **Start** above the server entry.
</details>

### 4. Install your board's core

Ask Claude "install the core for my board", or run:

```
arduino-cli core update-index
arduino-cli core install arduino:avr      # Uno, Mega, classic Nano
arduino-cli core install arduino:samd     # Nano 33 IoT, MKR boards
```

### Settings

Optional environment variables, added with `-e` in `claude mcp add`
(e.g. `-e ARDUINO_FQBN=arduino:avr:uno`):

| Variable | Meaning | Default |
|---|---|---|
| `ARDUINO_CLI` | Full path to `arduino-cli` if it isn't found automatically | PATH, `Program Files\Arduino CLI`, WinGet, Arduino IDE 2 |
| `ARDUINO_FQBN` | Default board | `arduino:samd:nano_33_iot` |
| `ARDUINO_SNIPPETS` | Folder for saved snippets | `Documents/arduino-mcp-sketches/snippets` |
| `WOKWI_CLI_TOKEN` | Token for `simulate` (free, from wokwi.com/dashboard/ci) | not set: only the offline diagram check runs |
| `ROS_DISTRO` | ROS 2 version the `ros2` tool looks for (also inside WSL) | `jazzy` |

## Troubleshooting

| Problem | Fix |
|---|---|
| "arduino-cli was not found" | Set `ARDUINO_CLI` to its full path (`where arduino-cli` / `which arduino-cli`). |
| Upload: "access denied" / "port busy" | Only one program can use a port. Close the Serial Monitor and any script using it. |
| No board found | Try another USB cable; some only charge. |
| Linux: permission denied on `/dev/ttyACM0` | `sudo usermod -aG dialout $USER`, then log out and in. |
| Nano 33 IoT / MKR / Leonardo won't upload | Double-tap reset (LED pulses) and retry. The port name can change. |
| First compile is slow | Normal. Later ones are faster. |

## Limits and status

- `test_on_board` only sees what the board prints over Serial, not a motor
  turning or an LED lighting. Make the sketch print what it did, or check the
  hardware yourself.
- Claude can make mistakes. Read the code before running it on hardware that
  can move, heat up, or draw a lot of current.

<details>
<summary><b>What is tested (early version)</b></summary>

**Tested** (Linux, Python `mcp` 1.x, through a real MCP client):
- The server starts and all 21 tools load (plus one the in-chat page view uses).
- `falstad`: the face fan wiring and an LED circuit loaded on falstad.com in a real browser; the
  simulator ran them (LED 15 mA from 9 V through 470 ohm, fan motor spinning from the L293D's PWM output).
- v0.11 tools with a **real arduino-cli 1.1.1 and a real AVR compiler** (Linux): `size`
  (real flash/RAM and biggest symbols for the face fan and face tracker sketches),
  `pin_check` and `simulate`'s diagram check on real project diagrams, `library find`/`lock`,
  `selftest` with no board plugged in, and the calibrator sketches compile.
- The live `plot` page, rendered in Chromium while data streams in.
- `plot`, `selftest`, `calibrate` against a **simulated** board (a pseudo-terminal that answers
  like the calibrator / ping sketch), through a real MCP client.
- The `wiring_steps` page, rendered in Chromium (steps, Show all, tilt), with the face fan example.
- The plugin passes `claude plugin validate`, installs in Claude Code from the
  marketplace, shows as connected in `claude mcp list`, and auto-installs its
  Python packages into a fresh Python environment.
- Compile-error parsing, hints and extra checks, using real `g++` compiler errors.
- `library` against the real ArduinoMotorCarrier library source.
- `test_on_board` and `serial` against a **simulated** serial board
  (PASS, FAIL, compile failure, send and reply).
- Pin, power and wiring checks, snippets, project scaffolding, CSV logging, and the
  missing-part check, with unit tests and through a real MCP client.
- The ROS 2 bridge logic and its `--mock` mode. The ROS 2 side itself (rclpy) is **not tested
  yet**: ROS 2 wasn't available where this was built.

**Tested on a real Windows PC** (Claude desktop app, Arduino IDE 2.3.11, arduino-cli 1.6.0):
- Real compiles for the Nano 33 IoT and the Mega 2560, board and port auto-detection.
- The `examples/ros2_bridge` sketch with `RosBridge.h` compiles for the Mega 2560 and the Nano 33 IoT.
- A real upload to a Nano 33 IoT, and the face fan running on a Mega 2560
  ([see the project](https://github.com/PhamAnhHoangg/ELEGOO-2560-fan-OpenCV)).
- `ide open` and `ide type` (the code is typed into the Arduino IDE editor and saved).

**Not tested yet:**
- macOS.
- Finding the arduino-cli bundled in Arduino IDE 2 (tested only with a separate arduino-cli).
- Reading the result of `ide verify` (the IDE button is pressed, the result isn't read).
- v0.11 on a real board: `selftest upload=True`, `calibrate` sweeps on a real servo or motor
  (and the Motor Carrier calibrator), `plot` on a real port.
- A real Wokwi simulation run (needs wokwi-cli and a token; only the "not installed" path and the
  command it builds are tested).
- Library Manager search and install for real (the build machine couldn't reach the library index).

If you try it, please [open an issue](https://github.com/PhamAnhHoangg/Arduino-IDE-MCP/issues/new/choose) with what worked or broke.
</details>

## Development

```
pip install -r requirements.txt pytest
python -m pytest -q
python scripts/build_plugin.py
```

GitHub Actions runs the tests on Windows, macOS and Linux, compiles the example
sketches and builds the plugin on every push. Changing the version in
`.claude-plugin/plugin.json` publishes a Release with `arduino.plugin` attached.
See [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md) and
[SECURITY.md](SECURITY.md).

## Credits

Built by **PhamAnhHoangg** with help from Claude, an AI assistant tool by Anthropic.

## License

[MIT](LICENSE)
