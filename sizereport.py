"""Flash / RAM report for a compiled sketch: totals from arduino-cli, plus the
biggest functions and variables read from the .elf with the toolchain's nm."""
import glob
import os
import re
import subprocess
from pathlib import Path


def parse_usage(out: str) -> dict:
    u = {}
    m = re.search(r"Sketch uses (\d+) bytes \((\d+)%\).*?Maximum is (\d+)", out, re.S)
    if m:
        u.update(flash=int(m.group(1)), flash_pct=int(m.group(2)), flash_max=int(m.group(3)))
    elif (m := re.search(r"Sketch uses (\d+) bytes.*?Maximum is (\d+)", out, re.S)):
        u.update(flash=int(m.group(1)), flash_max=int(m.group(2)), flash_pct=round(100 * int(m.group(1)) / int(m.group(2))))
    m = re.search(r"Global variables use (\d+) bytes \((\d+)%\).*?leaving (-?\d+).*?Maximum is (\d+)", out, re.S)
    if m:
        u.update(ram=int(m.group(1)), ram_pct=int(m.group(2)), ram_left=int(m.group(3)), ram_max=int(m.group(4)))
    elif (m := re.search(r"Global variables use (\d+) bytes", out)):  # SAMD: no maximum printed
        u.update(ram=int(m.group(1)))
    return u


def _bar(pct: int, width: int = 20) -> str:
    n = max(0, min(width, round(pct * width / 100)))
    return "#" * n + "." * (width - n)


def verdict(u: dict, warn_flash: int = 90, warn_ram: int = 75) -> list[str]:
    out = []
    if u.get("flash_pct", 0) >= 100 or u.get("ram_left", 1) < 0:
        out.append("TOO BIG: it will not fit on this board.")
    if u.get("flash_pct", 0) >= warn_flash:
        out.append(f"NEAR LIMIT: flash {u['flash_pct']}% full (warn at {warn_flash}%).")
    if u.get("ram_pct", 0) >= warn_ram:
        out.append(f"NEAR LIMIT: RAM {u['ram_pct']}% used, {u.get('ram_left', '?')} bytes left for local variables "
                   f"(warn at {warn_ram}%). Below ~300 bytes the board can crash or reset at random.")
    return out


def lines(name: str, fqbn: str, u: dict, warn_flash: int = 90, warn_ram: int = 75) -> list[str]:
    if not u:
        return [f"{name}: no size line in the compiler output."]
    res = [f"{name} ({fqbn})"]
    if "flash" in u:
        res.append(f"  flash {_bar(u.get('flash_pct', 0))} {u.get('flash_pct', '?')}%  {u['flash']} / {u.get('flash_max', '?')} bytes")
    if "ram" in u:
        res.append(f"  RAM   {_bar(u.get('ram_pct', 0))} {u.get('ram_pct', '?')}%  {u['ram']} / {u.get('ram_max', '?')} bytes"
                   + (f", {u['ram_left']} left" if "ram_left" in u else ""))
    return res + [f"  {v}" for v in verdict(u, warn_flash, warn_ram)]


def find_nm(fqbn: str, data_dirs: list[str]) -> str:
    """The nm that matches the board's compiler (avr-nm, arm-none-eabi-nm, ...)."""
    prefix = "avr-" if ":avr:" in fqbn or fqbn.startswith("arduino:avr") else (
        "arm-none-eabi-" if any(a in fqbn for a in (":samd:", ":mbed", ":renesas", ":sam:")) else "")
    if not prefix:
        return ""
    exe = ".exe" if os.name == "nt" else ""
    for d in data_dirs:
        hits = sorted(glob.glob(str(Path(d) / "packages" / "*" / "tools" / "*" / "*" / "bin" / f"{prefix}nm{exe}")))
        if hits:
            return hits[-1]
    import shutil
    return shutil.which(f"{prefix}nm") or ""  # a system toolchain (Linux packages)


def data_dirs(cli_dir_out: str = "") -> list[str]:
    dirs = [cli_dir_out.strip()] if cli_dir_out.strip() else []
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
    return dirs + [str(Path(local) / "Arduino15"), str(Path.home() / ".arduino15"),
                   str(Path.home() / "Library" / "Arduino15")]


def parse_nm(out: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """`nm -C -S --size-sort` -> (flash symbols, RAM symbols), biggest first."""
    flash, ram = [], []
    for ln in out.splitlines():
        m = re.match(r"^[0-9a-fA-F]+\s+([0-9a-fA-F]+)\s+(\w)\s+(.+)$", ln.strip())
        if not m:
            continue
        size, kind, name = int(m.group(1), 16), m.group(2), m.group(3)
        if kind in "tTwW":
            flash.append((size, name))
        elif kind in "dDbBvV":
            ram.append((size, name))
        elif kind in "rR":
            flash.append((size, name + " (const data)"))
    return sorted(flash, reverse=True), sorted(ram, reverse=True)


def top_symbols(nm: str, elf: Path, n: int = 6) -> list[str]:
    if not nm or not elf.exists():
        return []
    try:
        p = subprocess.run([nm, "-C", "-S", "--size-sort", str(elf)], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except Exception:
        return []
    flash, ram = parse_nm(p.stdout)
    out = []
    if flash:
        out.append("  biggest in flash: " + ", ".join(f"{nm_} {s} B" for s, nm_ in flash[:n]))
    if ram:
        out.append("  biggest in RAM: " + ", ".join(f"{nm_} {s} B" for s, nm_ in ram[:n]))
    return out


def sketches_in(folder: Path) -> list[Path]:
    """A sketch folder -> [it]; a folder of sketch folders -> each of them."""
    if list(folder.glob("*.ino")):
        return [folder]
    return sorted(p for p in folder.iterdir() if p.is_dir() and list(p.glob("*.ino")))
