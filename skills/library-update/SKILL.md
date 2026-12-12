---
name: library-update
description: This skill should be used when the user wants their Arduino libraries updated, e.g. "update my libraries", "the IDE says updates are available", "update the DHT library", "are my libraries up to date".
---

Update Arduino libraries with the `arduino` tools: `library` with `update=True`.

1. All libraries: `library(update=True)`. One library: `library(name="<library name>", update=True)`.
2. Reply in one line with what changed, e.g. "Updated DHT sensor library 1.4.6 -> 1.4.7." or "All libraries are up to date."
3. If the user has a sketch open or was just working on one, run `check_sketch` on it afterwards and say whether it still compiles. A newer library can change its functions; if the compile fails because of the update, say so and offer to go back to the old version (`arduino-cli lib install "<name>@<old version>"`).
4. Board packages ("cores") are separate: this only updates libraries.
5. Don't update when the user only asked whether updates exist: list them and ask.
