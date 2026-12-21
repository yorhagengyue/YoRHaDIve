"""The command language shared by the model and the no-model fast path.

One command per line, so a small local model can emit it reliably and each line can run
the moment it finishes streaming. Element targets are written as the element's name
followed by its number (`click "Save" #12`): copying both from the listing is something a
model does reliably, and the name lets us catch a wrong number.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CLICKS = ("click", "dclick", "rclick", "cclick", "sclick")     # cclick = with Ctrl held, sclick = with Shift held
OPS = {"click", "dclick", "rclick", "cclick", "sclick", "type", "key", "scroll", "open", "switch", "wait", "say",
       "confirm", "drag", "done", "look", "minimize", "maximize",
       # pixel commands, only valid right after a screenshot was shown
       "see", "tap", "dtap", "rtap", "swipe",
       # guide mode: show the user where something is instead of pressing it
       "point", "clear",
       # its own settings
       "set", "preset", "record",
       # whole errands done in one go
       "saveas"}
_OPEN_Q = {'"': '"', "'": "'", "“": "”", "「": "」"}
_LEAD = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+|`+)?")
_NUM = re.compile(r"#\s*(\d+)|\b(\d+)\b")


@dataclass
class Command:
    op: str
    target: int | None = None      # element number, None if only a name was given
    name: str = ""                 # element name as the model copied it
    target2: int | None = None     # drag destination
    name2: str = ""
    text: str = ""
    amount: int = 0
    direction: str = ""
    xy: tuple[float, ...] = ()     # tap: (x, y); swipe: (x1, y1, x2, y2), in screenshot coordinates

    def __str__(self) -> str:
        if self.op in CLICKS:
            return f"{self.op} {_ref(self.name, self.target)}"
        if self.op in ("tap", "dtap", "rtap", "swipe"):
            return f"{self.op} " + " ".join(f"{v:g}" for v in self.xy)
        if self.op == "point":
            return f"point {_ref(self.name, self.target)}" + (f" {quote(self.text)}" if self.text else "")
        if self.op == "drag":
            return f"drag {_ref(self.name, self.target)} {_ref(self.name2, self.target2)}"
        if self.op in ("type", "open", "switch", "say", "confirm", "saveas"):
            return f"{self.op} {quote(self.text)}"
        if self.op == "key":
            return f"key {self.text}"
        if self.op in ("keys", "await", "expect"):       # written by skills.py, never by the model
            return f"{self.op} {quote(self.text)}"
        if self.op == "set":
            return "set " + self.text.replace("=", " ", 1)
        if self.op in ("preset", "record"):
            return f"{self.op} {self.text}"
        if self.op == "scroll":
            return f"scroll {self.direction} {self.amount}"
        if self.op == "wait":
            return f"wait {self.amount}"
        return self.op


def _ref(name: str, n: int | None) -> str:
    parts = []
    if name:
        parts.append(quote(name))
    if n is not None:
        parts.append(f"#{n}")
    return " ".join(parts)


def quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _take_quoted(s: str) -> tuple[str | None, str]:
    """Read one leading quoted string. Returns (value or None, remainder)."""
    s = s.lstrip()
    if not s or s[0] not in _OPEN_Q:
        return None, s
    close = _OPEN_Q[s[0]]
    out, i = [], 1
    # a Windows path ("D:\new\table.txt"): its backslashes are separators, not escapes, so \n and
    # \t must not turn into a line break or a tab, and \l must not lose its backslash
    is_path = re.match(r"[A-Za-z]:\\|\\\\", s[1:]) is not None
    while i < len(s):
        ch = s[i]
        if ch == "\\" and is_path:
            out.append("\\")
            i += 2 if (s[i + 1:i + 2] == "\\" and i > 1) else 1
            continue
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            out.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
            i += 2
            continue
        if ch == close:
            return "".join(out), s[i + 1:]
        out.append(ch)
        i += 1
    return "".join(out), ""  # unterminated: take the rest


def _take_ref(s: str) -> tuple[str, int | None, str]:
    """Read `"name" #N`, `#N`, `N` or `"name"`."""
    name, rest = _take_quoted(s)
    rest = rest.lstrip()
    m = re.match(r"^#?\s*(\d+)", rest)
    if m:
        return name or "", int(m.group(1)), rest[m.end():]
    return name or "", None, rest


_QUOTE = re.compile(r'(?<!\\)"')
_OPENS = re.compile(r'^\s*(?:[-*•]\s+|\d+[.)]\s+|`+)?(?:type|say|confirm)\s+"', re.I)


def whole_commands(lines):
    """Lines as a model streams them -> commands. A model often writes the rows of a table as real
    lines inside one pair of quotes:
        type "name<TAB>age
        Ann<TAB>31"
    Cut at every line break, that is one command with half its text and a second line that is no
    command at all, so the rows were silently lost. Here the lines are put back together."""
    held = None
    for line in lines:
        if held is not None:
            held += "\n" + line
            if len(_QUOTE.findall(line)) % 2 == 1:
                yield held
                held = None
            continue
        if _OPENS.match(line) and len(_QUOTE.findall(line)) % 2 == 1:
            held = line
            continue
        yield line
    if held is not None:
        yield held


def parse(line: str) -> Command | None:
    line = _LEAD.sub("", line.strip()).rstrip("`").strip()
    if not line or line.startswith("#"):
        return None
    m = re.match(r"^([A-Za-z]+)\b\s*(.*)$", line, re.S)
    if not m:
        return None
    op, rest = m.group(1).lower(), m.group(2).strip()
    if op not in OPS:
        return None
    if op in ("done", "look", "minimize", "maximize", "see", "clear"):
        return Command(op)
    if op in ("tap", "dtap", "rtap", "swipe"):
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", rest)]
        need = 4 if op == "swipe" else 2
        return Command(op, xy=tuple(nums[:need])) if len(nums) >= need else None
    if op == "point":
        name, n, tail = _take_ref(rest)
        note, _ = _take_quoted(tail)
        return Command(op, target=n, name=name, text=note or "") if (name or n is not None) else None
    if op in CLICKS:
        name, n, _ = _take_ref(rest)
        return Command(op, target=n, name=name) if (name or n is not None) else None
    if op == "drag":
        name, n, rest2 = _take_ref(rest)
        rest2 = re.sub(r"^\s*(?:to|onto|->)\s*", "", rest2)
        name2, n2, _ = _take_ref(rest2)
        if (name or n is not None) and (name2 or n2 is not None):
            return Command(op, target=n, name=name, target2=n2, name2=name2)
        return None
    if op in ("type", "open", "switch", "say", "confirm", "saveas"):
        if not rest:
            return None
        val, _ = _take_quoted(rest)
        return Command(op, text=val if val is not None else rest)
    if op == "key":
        return Command(op, text=rest.lower().replace(" ", "")) if rest else None
    if op == "set":                                  # set KEY VALUE   (also KEY=VALUE)
        m2 = re.match(r"^([A-Za-z_]+)\s*(?:=|\s)\s*(.+)$", rest)
        return Command(op, text=f"{m2.group(1).lower()}={m2.group(2).strip().strip(chr(34))}") if m2 else None
    if op in ("preset", "record"):
        val, _ = _take_quoted(rest)
        return Command(op, text=(val if val is not None else rest).strip()) if rest else None
    if op == "scroll":
        n = re.match(r"^(up|down|left|right)\s*(\d+)?", rest.lower())
        return Command(op, direction=n.group(1), amount=min(int(n.group(2) or 5), 60)) if n else None
    if op == "wait":
        n = re.match(r"^(\d+)", rest)
        return Command(op, amount=min(int(n.group(1)), 5000)) if n else Command(op, amount=300)
    return None
