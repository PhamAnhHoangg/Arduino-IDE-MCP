---
name: live-plot
description: This skill should be used when the user wants to see or record sensor values over time, e.g. "graph my sensor", "plot the distance", "show me the values live", "record the temperature for a minute", "save the readings to a file".
---

Graph or record sensor values with the `arduino` tools.

1. The sketch must print numbers each loop, Serial Plotter style: `Serial.print("dist:"); Serial.println(d);` or `23,512`. If it doesn't, add that, then `check_sketch` and `test_on_board`.
2. Watch live: `plot` with action `start`. Give the user the page link in one line. The page never opens by itself.
3. Stop when the user is done: `plot` with action `stop`. It saves a CSV and the graph; report min/max/mean in one line.
4. Record for a set time without watching: `log` with `seconds` (e.g. 60). It returns the CSV path and min/max/mean.
5. `PORT BUSY`: the IDE's Serial Monitor or Plotter has the port. Ask the user to close it; never close apps yourself.
6. Values that don't change or look wrong: check the wiring first (see the wiring-guide skill), then the sketch.
