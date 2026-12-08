"""Click a menu item in Arduino IDE 2 (Windows) through UI Automation, the way a person would.

The MCP server runs this file as a child process and reads its output, so COM never runs
inside the server and nothing here can write into the MCP connection.

  python ide_menu.py SKETCH "Verify/Compile"          open Sketch, click Verify/Compile
  python ide_menu.py SKETCH Upload --find             only look the item up, never click

Each output line is one step. The last line is "RESULT clicked|found|stopped: ...".
Exit codes: 0 clicked or found, 1 stopped (nothing clicked), 3 comtypes is missing.
No keys, no mouse, no window focus: the menu is opened and clicked through UI Automation, so
the user's own window keeps the keyboard. Menu names are English; in another language it stops without clicking.
"""
import re
import sys

MENU = "Sketch"


def clean(name: str) -> str:
    """'Verify/Compile Ctrl+R' -> 'Verify/Compile' (the IDE puts the shortcut in the name)."""
    name = (name or "").split("\t")[0].replace("&", "").strip()
    return re.sub(r"\s+(?:(?:Ctrl|Alt|Shift|Cmd)\+)+\S+$", "", name)


def pick_window(wins, sketch: str):
    """wins: [(hwnd, title, pid)]. The IDE window of `sketch`, or any IDE window if no sketch."""
    ide = [w for w in wins if "Arduino IDE" in w[1]]
    if sketch:
        return next((w for w in ide if w[1].startswith(sketch + " |")), None)
    return ide[0] if ide else None


def say(text: str):
    print(text, flush=True)


def main(argv) -> int:
    if not sys.platform.startswith("win"):
        say("RESULT stopped: Windows only, nothing clicked")
        return 1
    args = [a for a in argv if a != "--find"]
    find = "--find" in argv
    sketch = args[0] if args else ""
    item = args[1] if len(args) > 1 else "Verify/Compile"

    sys.coinit_flags = 0  # multithreaded COM: set before comtypes is imported
    try:
        import comtypes
        import comtypes.client
    except ImportError:
        say("RESULT stopped: comtypes is not installed, nothing clicked")
        return 3
    import ctypes
    import threading
    import time
    from ctypes import wintypes

    comtypes.client.gen_dir = None  # no generated files on disk
    UIA = comtypes.client.GetModule("UIAutomationCore.dll")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def new_uia():
        return comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                            interface=UIA.IUIAutomation)

    def windows():
        found = []

        @ENUM
        def each(hwnd, _):
            if user32.IsWindowVisible(wintypes.HWND(hwnd)):
                buf, pid = ctypes.create_unicode_buffer(512), wintypes.DWORD()
                user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 512)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                found.append((hwnd, buf.value, pid.value))
            return True
        user32.EnumWindows(each, 0)
        return found

    def menu_items(uia, hwnd):
        cond = uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, UIA.UIA_MenuItemControlTypeId)
        try:
            arr = uia.ElementFromHandle(hwnd).FindAll(UIA.TreeScope_Descendants, cond)
            return [(arr.GetElement(i).CurrentName or "", arr.GetElement(i)) for i in range(arr.Length)]
        except comtypes.COMError:  # the window closed meanwhile
            return []

    def press(hwnd, name):
        """Expand or invoke a menu item in a thread: the call can block while a menu is open."""
        result = {}

        def work():
            comtypes.CoInitializeEx(0)
            try:
                el = next((e for n, e in menu_items(new_uia(), hwnd) if clean(n) == name), None)
                if el is None:
                    result["error"] = "element is gone"
                    return
                for pid, iface, call in ((UIA.UIA_ExpandCollapsePatternId, UIA.IUIAutomationExpandCollapsePattern, "Expand"),
                                         (UIA.UIA_InvokePatternId, UIA.IUIAutomationInvokePattern, "Invoke")):
                    pat = el.GetCurrentPattern(pid)
                    if pat:
                        getattr(pat.QueryInterface(iface), call)()
                        return
                result["error"] = "no Expand or Invoke pattern"
            except Exception as e:  # noqa: BLE001
                result["error"] = str(e)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(1.5)
        return result.get("error", "")

    def close_menu(pid):
        """Collapse the menu through UI Automation (no Escape key)."""
        def work():
            comtypes.CoInitializeEx(0)
            try:
                el = next((e for n, e in menu_items(new_uia(), hwnd) if clean(n) == MENU), None)
                pat = el.GetCurrentPattern(UIA.UIA_ExpandCollapsePatternId) if el else None
                if pat:
                    pat.QueryInterface(UIA.IUIAutomationExpandCollapsePattern).Collapse()
            except Exception:  # noqa: BLE001
                pass
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(1.5)
        say("closed the menu")

    uia = new_uia()
    ide = pick_window(windows(), sketch)
    if not ide:
        say(f"RESULT stopped: no Arduino IDE window for '{sketch or 'any sketch'}'")
        return 1
    hwnd, title, pid = ide
    # No SetForegroundWindow and no keys: UI Automation clicks the menu where it is, so the
    # user's own window keeps the keyboard and the mouse is never moved.
    if MENU not in [clean(n) for n, _ in menu_items(uia, hwnd)]:
        say(f"RESULT stopped: no '{MENU}' menu (IDE not in English?), nothing clicked")
        return 1
    err = press(hwnd, MENU)
    if err:
        say(f"RESULT stopped: could not open '{MENU}': {err}, nothing clicked")
        return 1
    say(f"opened the {MENU} menu")

    end, hit = time.time() + 3, None
    while not hit and time.time() < end:
        for h, _, p in windows():  # the popup may be a window of its own
            if p == pid:
                hit = next(((h, e) for n, e in menu_items(uia, h) if clean(n) == item), None) or hit
        time.sleep(0.1)
    if not hit:
        close_menu(pid)
        say(f"RESULT stopped: no '{item}' in the {MENU} menu, nothing clicked")
        return 1
    h, el = hit
    if find:
        enabled = bool(el.CurrentIsEnabled)  # read while the menu is still open
        close_menu(pid)
        say(f"RESULT found: '{MENU} > {item}' (enabled={enabled})")
        return 0
    if not el.CurrentIsEnabled:
        close_menu(pid)
        say(f"RESULT stopped: '{MENU} > {item}' is greyed out (the IDE is busy?), nothing clicked")
        return 1
    err = press(h, item)
    if err:
        say(f"RESULT stopped: clicking '{item}' failed: {err}")
        return 1
    say(f"RESULT clicked: {MENU} > {item} in '{title}'")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
