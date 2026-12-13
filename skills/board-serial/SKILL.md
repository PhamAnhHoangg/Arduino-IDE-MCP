---
name: board-serial
description: This skill should be used when the user wants to find their Arduino board or talk to it over serial, e.g. "is my Arduino connected", "which port is my board on", "read the serial monitor", "send 90 to my board", "what is my board printing".
---

Find the board and read or send serial with the `arduino` tools.

1. Which board / port: `boards` with no arguments. Name the board and port in one line, e.g. "Arduino Mega on COM5."
2. Nothing found: ask the user to plug the USB cable in (a data cable, not charge-only), then run `boards` again. A board listed as "Unknown" is often a clone: say so.
3. Read what the board prints: `serial` (leave port empty, auto). Longer read: `seconds`. Baud must match `Serial.begin(...)` in the sketch; check the sketch if the output is garbled.
4. Send something: `serial` with `text`, e.g. `serial(text="90")`, then report the answer.
5. `PORT BUSY`: another program has the port open, usually the IDE's Serial Monitor or Plotter. Ask the user to close that one. Never close the IDE or another app for this.
6. Finding a board's FQBN by name: `boards` with `search`, e.g. "nano 33".
7. Reply with what the board said, not the whole log. Never open the IDE's Serial Monitor; everything runs in the background.
