---
name: wiring-guide
description: This skill should be used when the user wants to know how to wire their Arduino project or check the wiring, e.g. "how do I wire this", "show me the wiring", "which pin goes where", "check my pins", "what parts do I need".
---

Show and check wiring with the `arduino` tools.

1. How to wire: `wiring_steps` with the sketch_path, as a 3D breadboard page with Back/Next. Small steps (2-6 wires each). Wire colours match real wires: red = power, black = GND, other colours for signals.
2. No text labels on or near wires or holes: the colour is enough. Say where each wire goes in the step's title and notes only.
3. Last step: the USB cable to the laptop (and the battery, if any).
4. Pin check before wiring or uploading: `pin_check` with the sketch_path. Fix every clash (a pin used twice, PWM on a non-PWM pin, Serial pins 0/1 in use) before going on.
5. Power check: `project` check. Servos and motors must not run from the board's 5V pin, and every power source must share GND.
6. Parts list or where to buy: `check_sketch` with guide=True. List electronic components only, never tools, chargers or plugging steps.
7. The page never opens by itself: give the user the file link in one line. After a change, tell them to reload the tab they already have.
