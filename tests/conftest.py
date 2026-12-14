"""Tests never touch the real browser or the user's Documents folder."""
import os
import tempfile
import webbrowser

_HOME = tempfile.mkdtemp(prefix="arduino-mcp-test-home-")
os.environ["HOME"] = os.environ["USERPROFILE"] = _HOME
os.environ.pop("ARDUINO_MCP_BROWSER", None)
os.environ["ARDUINO_MCP_SIM"] = "0"   # no LTspice runs in tests (test_spice turns it on, with a stub)


def _no_browser(*a, **k):
    raise AssertionError("a test tried to open the browser")


webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = _no_browser
