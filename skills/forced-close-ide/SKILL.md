---
name: forced-close-ide
description: This skill should be used when the user wants the Arduino IDE closed or force-closed, e.g. "close the IDE", "force close Arduino", "the IDE is stuck", "the error box keeps popping up", "I can't close Arduino".
---

Force-close Arduino IDE with the `arduino` tools: `ide` with action `close`.

1. Only Arduino IDE is closed (every IDE window and its helper processes). Never close any other app or window.
2. Sketch files on disk are kept. Edits the IDE hadn't saved yet are lost; Arduino IDE 2 auto-saves by default, so say this only if the user was editing.
3. Reply in one line with the result, e.g. "Closed Arduino IDE (2 windows). Your sketches are safe."
4. If it says it could not close the IDE, give the user this to paste into PowerShell:
   `Stop-Process -Name "Arduino IDE" -Force`
   or: Task Manager (Ctrl+Shift+Esc), right-click Arduino IDE, End task.
5. Don't reopen the IDE afterwards unless the user asks. A later `check_sketch` or `ide open` opens a fresh window.
