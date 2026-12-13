"""Code index + explainer for a sketch (or a library folder).

build_index(folder) -> {"files": [...], "items": [{kind, name, file, line, end, sig, ...}]}
  kinds: function, class, global, define, pin, include
explain(index, name)  -> the facts about one function: where, code, calls, called by,
                          pins and globals it uses (Claude turns these into plain words)
write_header(ino, index) puts a comment index at the top of the main .ino
"""
import re
from pathlib import Path

SRC_EXT = (".ino", ".h", ".hpp", ".c", ".cpp")
HEAD_START = "// ===== CODE INDEX (made by Arduino MCP, re-run `explain index` to update) ====="
HEAD_END = "// ===== END CODE INDEX ====="
_KEYWORDS = {"if", "for", "while", "switch", "return", "sizeof", "else", "do", "case", "catch", "defined"}


def _blank_comments_and_strings(src: str) -> str:
    """Same length and line breaks, but comments and string contents become spaces,
    so braces and names inside them are not counted."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i)); i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", src[i:j])); i = j
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(c + " " * max(j - i - 2, 0) + (c if j - i >= 2 else "")); i = j
        else:
            out.append(c); i += 1
    return "".join(out)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _match_brace(clean: str, open_pos: int) -> int:
    depth = 0
    for k in range(open_pos, len(clean)):
        if clean[k] == "{":
            depth += 1
        elif clean[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return len(clean) - 1


def _comment_above(lines: list[str], line: int) -> str:
    out, k = [], line - 2
    while k >= 0 and lines[k].strip().startswith("//") and not lines[k].strip().startswith("// ====="):
        out.insert(0, lines[k].strip().lstrip("/").strip())
        k -= 1
    if not out:  # trailing comment on the same line
        m = re.search(r"//\s*(.+)$", lines[line - 1]) if line - 1 < len(lines) else None
        if m:
            out = [m.group(1).strip()]
    return " ".join(out)


_FUNC = re.compile(r"(?P<sig>(?:[A-Za-z_][\w:<>,\*&\s]*?[\s\*&]+)?(?P<name>~?[A-Za-z_][\w:]*)\s*\((?P<args>[^;{}()]*)\)\s*(?:const\s*)?(?:override\s*)?)\{")


def _scan_file(path: Path, rel: str) -> list[dict]:
    src = path.read_text(encoding="utf-8", errors="replace")
    lines = src.splitlines()
    clean = _blank_comments_and_strings(src)
    items = []
    for m in re.finditer(r'^\s*#include\s*([<"][^>"]+[>"])', clean, re.M):
        items.append({"kind": "include", "name": src[m.start(1):m.end(1)], "file": rel, "line": _line_of(clean, m.start())})
    for m in re.finditer(r"^\s*#define\s+(\w+)(?:\s+(.+))?$", clean, re.M):
        items.append({"kind": "define", "name": m.group(1), "value": (m.group(2) or "").strip(),
                      "file": rel, "line": _line_of(clean, m.start())})
    # classes / structs
    class_spans = []
    for m in re.finditer(r"\b(class|struct)\s+(\w+)[^;{]*\{", clean):
        end = _match_brace(clean, m.end() - 1)
        class_spans.append((m.start(), end, m.group(2)))
        ln = _line_of(clean, m.start())
        items.append({"kind": "class", "name": m.group(2), "file": rel, "line": ln,
                      "end": _line_of(clean, end), "about": _comment_above(lines, ln)})
    # functions: top level, or methods inside a class body
    depth_at = []
    depth = 0
    for ch in clean:
        depth_at.append(depth)
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    for m in _FUNC.finditer(clean):
        name = m.group("name")
        if name.split("::")[-1] in _KEYWORDS:
            continue
        start = m.start("sig") + len(m.group("sig")) - len(m.group("sig").lstrip())
        # the match can begin on an #include line or run over blanked comment lines: skip those
        while "\n" in clean[start:m.start("name")]:
            nl = clean.index("\n", start)
            head_line = lines[_line_of(clean, start) - 1].strip() if _line_of(clean, start) <= len(lines) else ""
            if clean[start:nl].strip() and not head_line.startswith("#"):
                break
            start = nl + 1
            start += len(clean[start:]) - len(clean[start:].lstrip())
        cls = next((c for s, e, c in class_spans if s < start < e), "")
        if depth_at[start] > (1 if cls else 0):
            continue  # inside another function body
        open_pos = m.end() - 1
        end = _match_brace(clean, open_pos)
        ln = _line_of(clean, start)
        sig = re.sub(r"\s+", " ", src[start:open_pos]).strip()
        if re.match(r"^(else|return|new)\b", sig):
            continue
        items.append({"kind": "function", "name": name, "class": cls, "file": rel, "line": ln,
                      "end": _line_of(clean, end), "sig": sig, "about": _comment_above(lines, ln),
                      "body": src[open_pos:end + 1], "clean": clean[open_pos:end + 1]})
    # globals (depth 0 declarations ending in ;)
    for m in re.finditer(r"^(?P<decl>(?:const\s+|static\s+|volatile\s+|unsigned\s+)*[A-Za-z_][\w:<>]*\s*\*?\s+(?P<name>[A-Za-z_]\w*)(?:\s*\[[^\]]*\])?(?:\s*\([^;{}]*\))?\s*(?:=\s*[^;{}]+|=\s*\{[^;{}]*\})?);", clean, re.M):
        if depth_at[m.start()] != 0 or m.group("decl").split()[0] in ("return", "typedef", "using", "class", "struct"):
            continue
        ln = _line_of(clean, m.start())
        items.append({"kind": "global", "name": m.group("name"), "file": rel, "line": ln,
                      "decl": re.sub(r"\s+", " ", src[m.start():m.end()]).strip(), "about": _comment_above(lines, ln)})
    # pin setup
    pin_re = (r"\b(pinMode\s*\(\s*\w+\s*,\s*\w+\s*\)|\w+\.attach\s*\(\s*\w+[^)]*\)|"
              r"attachInterrupt\s*\([^;]*\)|analogWrite\s*\(\s*\w+|Serial\d?\.begin\s*\(\s*\w+\s*\)|Wire\.begin\s*\([^)]*\))")
    for m in re.finditer(pin_re, clean):
        items.append({"kind": "pin", "name": re.sub(r"\s+", "", src[m.start():m.end()]), "file": rel,
                      "line": _line_of(clean, m.start())})
    return items


def build_index(folder: str | Path) -> dict:
    folder = Path(folder)
    if folder.is_file():
        folder = folder.parent
    files = sorted(p for p in folder.rglob("*") if p.suffix in SRC_EXT and p.is_file()
                   and not any(part in ("build", "examples", ".git") for part in p.relative_to(folder).parts))[:200]
    items = []
    for p in files:
        items += _scan_file(p, str(p.relative_to(folder)).replace("\\", "/"))
    funcs = [i for i in items if i["kind"] == "function"]
    names = {f["name"].split("::")[-1] for f in funcs}
    globs = {g["name"] for g in items if g["kind"] in ("global", "define")}
    for f in funcs:  # who calls whom
        called = re.findall(r"\b([A-Za-z_]\w*)\s*\(", f["clean"])
        f["calls"] = sorted({c for c in called if c in names and c != f["name"].split("::")[-1]})
        f["lib_calls"] = sorted({c for c in re.findall(r"\b([A-Za-z_]\w*(?:\.\w+)?)\s*\(", f["clean"])
                                 if c not in names and c.split(".")[-1] not in _KEYWORDS})[:25]
        f["uses"] = sorted({g for g in re.findall(r"\b([A-Za-z_]\w*)\b", f["clean"]) if g in globs})
    for f in funcs:
        short = f["name"].split("::")[-1]
        f["called_by"] = sorted({g["name"] for g in funcs if short in g["calls"]})
        f["passed_by"] = sorted({g["name"] for g in funcs if g is not f
                                 and re.search(rf"\b{re.escape(short)}\b(?!\s*\()", g["clean"])})
    return {"root": str(folder), "files": [str(p.relative_to(folder)).replace("\\", "/") for p in files], "items": items}


def _loc(i: dict) -> str:
    return f"{i['file']}:{i['line']}" + (f"-{i['end']}" if i.get("end") and i["end"] != i["line"] else "")


def index_text(idx: dict, markdown: bool = False) -> str:
    items = idx["items"]
    out = []

    def section(title, rows):
        if rows:
            out.append(f"\n## {title}" if markdown else f"{title}:")
            out.extend(rows)

    b = "- " if markdown else "  "
    funcs = [i for i in items if i["kind"] == "function"]
    section("Functions", [f"{b}{(f['class'] + '::') if f['class'] and '::' not in f['name'] else ''}{f['name']}"
                         f"  {_loc(f)}" + (f"  ({f['about'][:70]})" if f["about"] else "")
                         + (f"  calls {', '.join(f['calls'])}" if f["calls"] else "") for f in funcs])
    section("Classes", [f"{b}{c['name']}  {_loc(c)}" for c in items if c["kind"] == "class"])
    section("Pin setup", [f"{b}{p['name']}  {_loc(p)}" for p in items if p["kind"] == "pin"])
    section("Globals and constants", [f"{b}{g.get('decl') or '#define ' + g['name'] + ' ' + g.get('value', '')}  {_loc(g)}"
                                     for g in items if g["kind"] in ("global", "define")])
    section("Libraries", [f"{b}{i['name']}  {_loc(i)}" for i in items if i["kind"] == "include"])
    head = f"CODE INDEX {idx['root']}: {len(idx['files'])} files, {len(funcs)} functions"
    return (f"# Code index\n\n{len(idx['files'])} files, {len(funcs)} functions." if markdown else head) + "\n" + "\n".join(out)


def find(idx: dict, name: str) -> list[dict]:
    want = name.strip().rstrip("()")
    items = [i for i in idx["items"] if i["kind"] in ("function", "class", "global", "define")]
    exact = [i for i in items if i["name"] == want or i["name"].split("::")[-1] == want
             or f"{i.get('class', '')}::{i['name']}" == want]
    return exact or [i for i in items if want.lower() in i["name"].lower()]


def explain(idx: dict, name: str, max_lines: int = 80) -> str:
    hits = find(idx, name)
    if not hits:
        funcs = ", ".join(i["name"] for i in idx["items"] if i["kind"] == "function")
        return f"'{name}' not found. Functions: {funcs or 'none'}"
    pins = [p for p in idx["items"] if p["kind"] == "pin"]
    out = []
    for h in hits[:3]:
        out.append(f"{h['kind'].upper()} {h['name']} at {_loc(h)}" + (f"  // {h['about']}" if h.get("about") else ""))
        if h["kind"] == "function":
            out.append(f"  signature: {h['sig']}")
            if h["name"].split("::")[-1] in ("setup", "loop"):
                out.append("  runs: " + ("once at power-on/reset" if h["name"].endswith("setup") else "over and over, forever, after setup()"))
            out.append(f"  calls (this sketch): {', '.join(h['calls']) or 'nothing'}")
            out.append(f"  calls (Arduino/libraries): {', '.join(h['lib_calls']) or 'nothing'}")
            if h.get("passed_by"):
                out.append(f"  handed over as a callback in: {', '.join(h['passed_by'])} (runs when that event happens)")
            out.append(f"  called by: {', '.join(h['called_by']) or ('Arduino itself' if h['name'] in ('setup', 'loop') else 'only as a callback' if h.get('passed_by') else 'nobody (unused, or called from a library/interrupt)')}")
            out.append(f"  globals/constants used: {', '.join(h['uses']) or 'none'}")
            mine = [p["name"] for p in pins if p["file"] == h["file"] and h["line"] <= p["line"] <= h["end"]]
            if mine:
                out.append(f"  pin setup inside: {', '.join(mine)}")
            body = h["body"].splitlines()
            code = [h["sig"] + " " + body[0]] + body[1:]
            out.append("  code:")
            out += [f"  {h['line'] + k:>4} | {l}" for k, l in enumerate(code[:max_lines])]
            if len(code) > max_lines:
                out.append(f"       ... {len(code) - max_lines} more lines")
        elif h["kind"] == "global":
            users = [f["name"] for f in idx["items"] if f["kind"] == "function" and h["name"] in f["uses"]]
            out.append(f"  {h['decl']}\n  used by: {', '.join(users) or 'nobody'}")
        elif h["kind"] == "define":
            users = [f["name"] for f in idx["items"] if f["kind"] == "function" and h["name"] in f["uses"]]
            out.append(f"  #define {h['name']} {h.get('value', '')}\n  used by: {', '.join(users) or 'nobody'}")
    if len(hits) > 3:
        out.append(f"(+{len(hits) - 3} more matches: {', '.join(i['name'] for i in hits[3:10])})")
    return "\n".join(out)


def strip_header(src: str) -> str:
    if HEAD_START in src and HEAD_END in src:
        a, b = src.index(HEAD_START), src.index(HEAD_END) + len(HEAD_END)
        src = src[:a] + src[b:].lstrip("\n")
    return src


def _libraries(idx: dict) -> list[str]:
    """One line per <library> the sketch includes: its Library Manager name, or 'built in'."""
    import libfinder
    out, seen = [], set()
    for i in idx["items"]:
        if i["kind"] != "include" or not i["name"].startswith("<"):
            continue
        base = i["name"].strip("<>").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if base in seen:
            continue
        seen.add(base)
        if base in libfinder.BUILTIN or i["name"].strip("<>").split(".")[0] in libfinder.BUILTIN:
            out.append(f"{i['name']:<28} built in (nothing to install)")
        else:
            out.append(f"{i['name']:<28} install \"{libfinder.KNOWN.get(base, base)}\" (Library Manager)")
    return out or ["none: only built-in Arduino functions"]


def write_header(ino: Path, folder: Path | None = None) -> int:
    """Put (or refresh) a comment index at the top of the main .ino. Line numbers
    in it are correct for the file after the header is added. Returns its length."""
    ino = Path(ino)
    body = strip_header(ino.read_text(encoding="utf-8", errors="replace"))
    ino.write_text(body, encoding="utf-8")
    idx = build_index(folder or ino.parent)
    groups = [(label, [i for i in idx["items"] if i["kind"] == kind])
              for kind, label in (("function", "functions"), ("class", "classes"), ("pin", "pin setup"))]
    groups = [(l, its) for l, its in groups if its]
    libs = _libraries(idx)
    abouts = sum(1 for _, its in groups for i in its if i.get("about"))
    n_head = 3 + (1 + len(libs)) + sum(1 + len(its) for _, its in groups) + abouts  # start, files, end + rows
    rows = ["//  libraries needed:"] + [f"//    {l}" for l in libs]
    for label, its in groups:
        rows.append(f"//  {label}:")
        for i in its:
            ln = i["line"] + (n_head if i["file"] == ino.name else 0)
            where = "line" if i["file"] == ino.name else f"{i['file']} line"
            nm = f"{i['class']}::{i['name']}" if i.get("class") and "::" not in i["name"] else i["name"]
            rows.append(f"//    {nm:<28} {where} {ln}")
            if i.get("about"):
                rows.append(f"//      {i['about'][:90]}")
    header = [HEAD_START, f"//  {len(idx['files'])} files. Ask Claude: explain <function name>", *rows, HEAD_END]
    ino.write_text("\n".join(header) + "\n" + body, encoding="utf-8")
    return n_head
