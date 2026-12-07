"""Snippet manager: save code under a name with tags, find it again, and put it
into a sketch. Snippets are plain files you can open and edit yourself:

    <snippets folder>/<name>.ino
        // snippet: ultrasonic_cm
        // tags: sensor, hc-sr04
        // about: distance in cm from an HC-SR04
        <code>
"""
import re
from pathlib import Path

_HEAD = re.compile(r"^//\s*(snippet|tags|about):\s*(.*)$")


def _slug(name: str) -> str:
    s = re.sub(r"[^\w-]+", "_", name.strip()).strip("_").lower()
    if not s:
        raise ValueError("Give the snippet a name.")
    return s


def _read(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    meta = {"name": path.stem, "tags": [], "about": ""}
    i = 0
    while i < len(lines):
        m = _HEAD.match(lines[i].strip())
        if not m:
            break
        k, v = m.groups()
        if k == "tags":
            meta["tags"] = [t.strip().lower() for t in v.split(",") if t.strip()]
        elif k == "about":
            meta["about"] = v.strip()
        i += 1
    meta["code"] = "\n".join(lines[i:]).strip("\n")
    meta["path"] = path
    return meta


def extract_function(src: str, name: str) -> str:
    """Cut one function (with its comment block above) out of a sketch."""
    m = re.search(rf"^[ \t]*[\w:<>\*&\s]+?\b{re.escape(name)}\s*\([^;{{]*\)\s*\{{", src, re.M)
    if not m:
        raise ValueError(f"Function {name}() not found.")
    depth, i = 0, m.end() - 1
    while i < len(src):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    start = m.start()
    before = src[:start].rstrip("\n").splitlines()
    comments = []
    while before and before[-1].strip().startswith("//"):
        comments.insert(0, before.pop())
    return "\n".join(comments + [src[start:i + 1].strip("\n")])


class Store:
    def __init__(self, folder: Path):
        self.dir = Path(folder)

    def _path(self, name: str) -> Path:
        return self.dir / f"{_slug(name)}.ino"

    def save(self, name: str, code: str, tags: list[str] | None = None, about: str = "") -> str:
        if not code.strip():
            raise ValueError("No code to save.")
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(name)
        existed = p.exists()
        tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
        head = [f"// snippet: {_slug(name)}", f"// tags: {', '.join(tags)}"]
        if about:
            head.append(f"// about: {about.strip()}")
        p.write_text("\n".join(head) + "\n" + code.strip("\n") + "\n", encoding="utf-8")
        return f"{'REPLACED' if existed else 'SAVED'} snippet '{p.stem}' ({len(code.splitlines())} lines, tags: {', '.join(tags) or 'none'}) at {p}"

    def all(self) -> list[dict]:
        return [_read(p) for p in sorted(self.dir.glob("*.ino"))] if self.dir.exists() else []

    def get(self, name: str) -> dict:
        p = self._path(name)
        if not p.exists():
            near = [s["name"] for s in self.all() if _slug(name) in s["name"]]
            raise ValueError(f"No snippet '{name}'." + (f" Did you mean: {', '.join(near)}?" if near else ""))
        return _read(p)

    def find(self, query: str = "", tags: list[str] | None = None) -> list[dict]:
        q = query.lower().strip()
        want = {t.lower() for t in (tags or [])}
        out = []
        for s in self.all():
            if want and not want <= set(s["tags"]):
                continue
            if q:
                score = (3 * (q in s["name"]) + 2 * any(q in t for t in s["tags"])
                         + 2 * (q in s["about"].lower()) + (q in s["code"].lower()))
                if not score:
                    continue
                s["score"] = score
            out.append(s)
        return sorted(out, key=lambda s: -s.get("score", 0))

    def delete(self, name: str) -> str:
        p = self._path(name)
        if not p.exists():
            raise ValueError(f"No snippet '{name}'.")
        p.unlink()
        return f"DELETED snippet '{p.stem}'"

    def insert(self, name: str, ino: Path, where: str = "inline") -> str:
        """Put a snippet into a sketch. inline: #includes go to the top (no
        duplicates), the rest goes just above setup(). file: the snippet goes
        into <name>.h next to the sketch and the sketch gets #include "<name>.h"."""
        s = self.get(name)
        ino = Path(ino)
        src = ino.read_text(encoding="utf-8", errors="replace")
        code = s["code"]
        if re.search(r"\bvoid\s+(setup|loop)\s*\(", code):
            raise ValueError(f"Snippet '{s['name']}' has its own setup()/loop(); a sketch can only have one. "
                             f"Save it without them, or copy the lines in by hand.")
        incs = re.findall(r"^\s*#include\s*[<\"][^>\"]+[>\"]\s*$", code, re.M)
        body = re.sub(r"^\s*#include\s*[<\"][^>\"]+[>\"]\s*$\n?", "", code, flags=re.M).strip("\n")
        if where == "file":
            h = ino.parent / f"{s['name']}.h"
            h.write_text("#pragma once\n#include <Arduino.h>\n" + "\n".join(i.strip() for i in incs)
                         + ("\n" if incs else "") + "\n" + body + "\n", encoding="utf-8")
            incs, body = [f'#include "{h.name}"'], ""
        have = {re.sub(r"\s+", "", i) for i in re.findall(r"^\s*#include.*$", src, re.M)}
        new_incs = [i.strip() for i in incs if re.sub(r"\s+", "", i) not in have]
        lines = src.splitlines()
        last_inc = max((k for k, l in enumerate(lines) if l.strip().startswith("#include")), default=-1)
        if new_incs:
            lines[last_inc + 1:last_inc + 1] = new_incs
        if body:
            text = "\n".join(lines)
            m = re.search(r"^[ \t]*void\s+setup\s*\(", text, re.M)
            block = f"// --- snippet: {s['name']} ---\n{body}\n// --- end snippet ---\n\n"
            text = text[:m.start()] + block + text[m.start():] if m else text.rstrip("\n") + "\n\n" + block
            lines = text.splitlines()
        ino.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
        what = f"{s['name']}.h + #include" if where == "file" else f"{len(body.splitlines())} lines above setup()"
        return f"INSERTED '{s['name']}' into {ino.name}: {what}" + (f", added {', '.join(new_incs)}" if new_incs and where != "file" else "")


def fmt_list(items: list[dict], show_code: bool = False) -> str:
    if not items:
        return "No snippets found."
    out = []
    for s in items:
        line = f"- {s['name']}" + (f" [{', '.join(s['tags'])}]" if s["tags"] else "") + (f": {s['about']}" if s["about"] else "")
        out.append(line)
        if show_code:
            out.append(s["code"])
    return "\n".join(out)
