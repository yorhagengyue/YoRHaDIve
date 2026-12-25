"""The command language shared by the model and the no-model fast path.

One command per line, so each line can run the moment it finishes streaming.

A target is `[kind] "name" [#number] [in "window or group"]`. What is listed now is copied with its
number (`click "Save" #12`): the name lets us catch a wrong number. What is not on screen yet has no
number (`click item "UTF-8"`): the executor waits for exactly that name. That is what lets one reply
carry a whole errand, so the language also has what makes planning past the visible screen safe:

    turn on/off X      a switch nobody has seen yet may already be right; a click would undo it
    expect ...         what must be true now, where no later command would notice that it is not
    maybe click X      something that may or may not come up (a cookie bar, "save changes?")
    fail / ask         the two honest ways to stop short of `done`
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import system

CLICKS = ("click", "dclick", "rclick", "cclick", "sclick")     # cclick = with Ctrl held, sclick = with Shift held
OPS = {*CLICKS, "turn", "type", "replace", "key", "scroll", "open", "switch", "wait", "say",
       "confirm", "drag", "done", "look", "minimize", "maximize",
       # what must be true now, and the two ways to end without `done`
       "expect", "fail", "ask",
       # pixel commands, only valid right after a screenshot was shown
       "see", "tap", "dtap", "rtap", "swipe",
       # guide mode: show the user where something is instead of pressing it
       "point", "clear",
       # its own settings
       "set", "preset", "record", "self",
       # what they said, where the recogniser had a word wrong: only shown
       "heard",
       # whole errands done in one go
       "saveas", "uninstall"}
ENDS = ("done", "fail", "ask")         # nothing after one of these is run
KINDS = {"button", "checkbox", "radio", "combo", "edit", "link", "menu", "tab", "item", "list", "row", "tree", "cell", "slider",
         "spinner", "text"}            # words that may stand before a name; what each one fits is up to targets.py
_OPEN_Q = {'"': '"', "'": "'", "“": "”", "「": "」"}
_LEAD = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+|`+)?")


@dataclass
class Command:
    op: str
    target: int | None = None      # element number, None if only a name was given
    name: str = ""                 # element name as the model copied it
    target2: int | None = None     # drag destination
    name2: str = ""
    text: str = ""                 # for expect written by skills.py (mode "") a regex, otherwise literal
    amount: int = 0
    direction: str = ""
    xy: tuple[float, ...] = ()     # tap: (x, y); swipe: (x1, y1, x2, y2), in screenshot coordinates
    kind: str = ""                 # what the target must be ("button", "item"); "" = anything
    within: str = ""               # the window or group it must be in; "" = the window in front
    kind2: str = ""                # the same two for the drag destination
    within2: str = ""
    maybe: bool = False            # clicks only: do it if it shows up shortly, else carry on
    look: str = ""                 # say, ask, fail: where, how large and for how long, as it was written: "at top right large for 20"
    mode: str = ""                 # turn: on | off; expect: seen | gone | window | file; confirm: pay

    def __str__(self) -> str:
        if self.op in CLICKS:
            return ("maybe " if self.maybe else "") + f"{self.op} {self.ref}"
        if self.op == "turn":
            return f"turn {self.mode} {self.ref}"
        if self.op == "expect":
            how = f"{self.mode} " if self.mode not in ("", "seen") else ""
            return f"expect {how}{quote(self.text)}" + (f" {self.amount // 1000}" if self.mode and self.amount else "")
        if self.op in ("tap", "dtap", "rtap", "swipe"):
            return f"{self.op} " + " ".join(f"{v:g}" for v in self.xy)
        if self.op == "point":
            return f"point {self.ref}" + (f" {quote(self.text)}" if self.text else "")
        if self.op == "drag":
            return f"drag {self.ref} {_ref(self.kind2, self.name2, self.target2, self.within2)}"
        if self.op in _TEXT_OPS:
            return f"{self.op} {self.mode + ' ' if self.mode else ''}{quote(self.text)}" + (f" at {self.ref}" if self.op in _WORDS and self.ref else "") + (f" {self.look}" if self.look else "")
        if self.op == "replace":
            return f"replace {quote(self.name)} {quote(self.text)}"
        if self.op == "key":
            return f"key {self.text}"
        if self.op in ("keys", "await", "folders"):      # written by skills.py, never by the model
            return f"{self.op} {quote(self.text)}"
        if self.op == "set":
            return "set " + self.text.replace("=", " ", 1)
        if self.op in ("preset", "record", "self"):
            return f"{self.op} {self.text}"
        if self.op == "scroll":
            return f"scroll {self.direction} {self.amount}"
        if self.op == "wait":
            return f"wait {self.amount}"
        return self.op

    @property
    def ref(self) -> str:
        """The target as it is written, for messages about it."""
        return _ref(self.kind, self.name, self.target, self.within)


def _ref(kind: str, name: str, n: int | None, within: str) -> str:
    parts = [kind, quote(name) if name else "", "" if n is None else f"#{n}", f"in {quote(within)}" if within else ""]
    return " ".join(p for p in parts if p)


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
    # (but where every separator is doubled, a single one is an escape, and so is the last thing in the text: Enter)
    is_path = re.match(r"[A-Za-z]:\\|\\\\", s[1:]) is not None
    doubled = re.match(r"[A-Za-z]:\\\\|\\\\\\\\", s[1:]) is not None
    while i < len(s):
        ch = s[i]
        if ch == "\\" and is_path and not (s[i + 1:i + 2] in ("n", "t") and (doubled or s[i + 2:i + 3] == close)):
            out.append("\\")
            i += 2 if s[i + 1:i + 2] == "\\" and (i > 1 or doubled) else 1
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


def _take_ref(s: str) -> tuple[tuple[str, str, int | None, str] | None, str]:
    """Read `[kind] "name" [#N] [in "container"]`; a bare `#N` or `N` will do. Returns ((kind, name,
    number, container) or None, remainder). A qualifier that cannot be read makes the whole target
    unreadable: ignoring it would act on something wider than what was meant."""
    kind = ""
    m = re.match(r"\s*([A-Za-z]+)\s+(?=[\"'“「#])", s)
    if m:
        kind, s = m.group(1).lower(), s[m.end():]
        if kind not in KINDS:
            return None, s
    name, rest = _take_quoted(s)
    n = None
    m = re.match(r"\s*#?\s*(\d+)", rest)
    if m:
        n, rest = int(m.group(1)), rest[m.end():]
    if not name and n is None:
        return None, rest
    within = ""
    m = re.match(r"\s*in\b\s*", rest)
    if m:
        within, rest = _take_quoted(rest[m.end():])
        if not within:
            return None, rest
    return (kind, name or "", n, within), rest


def _take_text(s: str) -> str:
    """The one quoted argument of a command that takes nothing else. Text with quotation marks of its
    own that were not escaped (type "他说"好"就走了") is still taken whole: what somebody dictated
    must not be cut short at the first mark."""
    if len(s) > 1 and s[0] in _OPEN_Q and s[-1] == _OPEN_Q[s[0]]:
        inner = s[1:-1]
        if s[0] == '"' and _QUOTE.search(inner) and not re.search(r'"\s+"', inner):
            s = '"' + _QUOTE.sub(r'\\"', inner) + '"'
    val, _ = _take_quoted(s)
    return s if val is None else val


_QUOTE = re.compile(r'(?<!\\)"')
_PAY = re.compile(r"""(?:pay(?![a-z])|"pay"|'pay'|“pay”|「pay」)[\s:：]*""", re.I)        # confirm pay "…", however it is written
_OPENS = re.compile(r'^\s*(?:[-*•]\s+|\d+[.)]\s+|`+)?(?:(?:type|replace|say|confirm|ask|fail)\s+|confirm\s+pay[\s:：]*)"([A-Za-z]:\\|\\\\)?', re.I)
_SPELLINGS = {"del": "delete", "return": "enter", "control": "ctrl", "escape": "esc", "pgup": "pageup", "pgdn": "pagedown",
              "cmd": "win", "super": "win", "windows": "win", "menu": "apps"}
_HELD = ("ctrl", "shift", "alt", "win")


def one_spelling(combo: str) -> str:
    """Every key by one name, and what is held down in one order: what may not be pressed unasked is looked up by it."""
    combo = combo.lower().replace(" ", "")
    if combo.endswith("+"):                          # the last key is the plus itself
        combo = combo.rstrip("+") + "+plus" if combo.strip("+") else "+"
    parts = [_SPELLINGS.get(p, p) for p in combo.split("+")] if combo != "+" else ["+"]
    held = [k for k in _HELD if k in parts[:-1]]
    return "+".join([*held, *(p for p in parts[:-1] if p not in _HELD), parts[-1]])


_WORDS = ("say", "ask", "fail")
# What it can do with itself
SELF = ("mute", "hide", "type", "move", "aside", "again", "pin", "restart", "quit")
_ROWS, _COLUMNS = {"top": 0.0, "upper": 0.0, "bottom": 1.0, "lower": 1.0, "middle": 0.5, "center": 0.5, "centre": 0.5}, {"left": 0.0, "right": 1.0}
_PLACE = r"""(?:(?:the\s+)?(?:top|upper|bottom|lower|middle|center|centre|left|right)(?:[\s-]+(?:left|right|middle|center|centre))?|\d{1,3}\s*%\s*,?\s*\d{1,3}\s*%|orb|mouse)"""
_HOW = re.compile(r"""(?P<text>".*(?<!\\)")(?=\s)(?:\s+at\s+(?:(?P<ref>(?:[A-Za-z]+\s+)?"(?:\\.|[^"\\])+"(?:\s*\#?\s*\d+)?(?:\s+in\s+"[^"]+")?|\#\d+)|(?P<place>"""
                  + _PLACE + r""")))?(?P<rest>(?:\s+(?:small|large|huge|wide|narrow|pinned|for\s+\d+(?:\s*s(?:econds?)?)?))*)\s*$""", re.S | re.X | re.I)


def place_on_screen(text: str) -> tuple[float, float] | None:
    """"top right", "80% 20%" -> parts of the screen's width and height."""
    if m := re.fullmatch(r"(\d{1,3})\s*%\s*,?\s*(\d{1,3})\s*%", text.strip()):
        return min(int(m[1]), 100) / 100, min(int(m[2]), 100) / 100
    words = re.split(r"[\s-]+", text.lower().removeprefix("the ").strip())
    if not words or len(words) > 2 or not all(w in _ROWS or w in _COLUMNS for w in words):
        return None
    x = next((_COLUMNS[w] for w in words if w in _COLUMNS), 0.5)
    return x, next((_ROWS[w] for w in words if w in _ROWS), 0.5)


def shown(look: str) -> dict:
    """What is written behind the words of a `say` -> how the box is to be."""
    out: dict = {}
    if m := re.match(r"at (.+?)(?= (?:small|large|huge|wide|narrow|pinned|for)\b|$)", look):
        out["at"] = m[1] if m[1] in ("orb", "mouse") else place_on_screen(m[1])
    for w in look.split():
        out.update({"small": {"size": 0.8}, "large": {"size": 1.4}, "huge": {"size": 2.0}, "wide": {"shape": "wide"}, "narrow": {"shape": "narrow"}, "pinned": {"seconds": -1}}.get(w, {}))
    if m := re.search(r"\bfor (\d+)", look):
        out["seconds"] = min(max(int(m[1]), 1), 600)
    return out


_TEXT_OPS = ("heard", "type", "open", "switch", "say", "confirm", "saveas", "uninstall", "ask", "fail")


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
        m = _OPENS.match(line)
        # in a path every backslash is a separator: type "D:\\demo\\" is finished, and holding it back
        # would type all the commands after it into the document
        if m and (line.count('"') if m.group(1) else len(_QUOTE.findall(line))) % 2 == 1:
            held = line
            continue
        yield line
    if held is not None:
        yield held


def malformed(line: str) -> bool:
    """A line that was meant as a command and cannot be read. Prose can be skipped; skipping one of
    these would run the rest of a plan with a step missing."""
    m = re.match(r"([A-Za-z]+)\b", _LEAD.sub("", line.strip()))
    return bool(m) and m.group(1).lower() in OPS | {"maybe"} and parse(line) is None


def parse(line: str) -> Command | None:
    line = _LEAD.sub("", line.strip()).rstrip("`").strip()
    if not line or line.startswith("#"):
        return None
    m = re.match(r"^([A-Za-z]+)\b\s*(.*)$", line, re.S)
    if not m:
        return None
    op, rest = m.group(1).lower(), m.group(2).strip()
    if op == "maybe":
        c = parse(rest)
        if c is None or c.op not in CLICKS:
            return None
        c.maybe = True
        return c
    if op not in OPS:
        return None
    if op in ("done", "look", "minimize", "maximize", "see", "clear"):
        return Command(op)
    if op in ("tap", "dtap", "rtap", "swipe"):
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", rest)]
        need = 4 if op == "swipe" else 2
        return Command(op, xy=tuple(nums[:need])) if len(nums) >= need else None
    if op in (*CLICKS, "point", "drag", "turn"):
        mode = ""
        if op == "turn":
            m = re.match(r"(on|off)\b\s*", rest, re.I)
            if not m:
                return None
            mode, rest = m.group(1).lower(), rest[m.end():]
        ref, tail = _take_ref(rest)
        if ref is None:
            return None
        c = Command(op, kind=ref[0], name=ref[1], target=ref[2], within=ref[3], mode=mode)
        if op == "point":
            c.text = _take_quoted(tail)[0] or ""
        if op == "drag":
            ref, _ = _take_ref(re.sub(r"^\s*(?:to|onto|->)\s*", "", tail))
            if ref is None:
                return None
            c.kind2, c.name2, c.target2, c.within2 = ref
        return c
    if op == "expect":                               # expect ["gone" | "window" | "file"] "text" [seconds at most]
        m = re.match(r"(gone|window|file)\b\s*", rest, re.I)
        val, tail = _take_quoted(rest[m.end():] if m else rest)
        if not val:
            return None
        secs = re.match(r"\s*(\d+)", tail)
        n = int(secs.group(1)) if secs else 0      # (`wait` counts in milliseconds: nobody means 500 seconds here)
        return Command(op, text=val, mode=m.group(1).lower() if m else "seen", amount=min(n if n >= 200 else n * 1000, 60000))
    if op == "replace":                              # replace "words that stand there" "words in their place"
        old, tail = _take_quoted(rest)
        new, _ = _take_quoted(re.sub(r"^\s*(?:with|by|to|->)\s*", "", tail))
        return Command(op, name=old, text=new) if old and new is not None else None
    if op in _TEXT_OPS:
        pay = _PAY.match(rest) if op == "confirm" else None        # what costs money, by whatever name
        rest = rest[pay.end():] if pay else rest
        if op in _WORDS and (m := _HOW.match(rest)):               # say "text" at TARGET large for 20
            ref = (_take_ref(m["ref"])[0] if m["ref"] else None) or ("", "", None, "")
            look = " ".join(" ".join(filter(None, (m["place"] and "at " + m["place"], m["rest"]))).lower().split())
            return Command(op, text=_take_text(m["text"]), kind=ref[0], name=ref[1], target=ref[2], within=ref[3], look=look)
        return Command(op, text=_take_text(rest), mode="pay" if pay else "") if rest else None
    if op == "key":
        return Command(op, text=rest.lower().replace(" ", "") if system.ONE_NAME else one_spelling(rest)) if rest else None
    if op == "set":                                  # set KEY VALUE   (also KEY=VALUE)
        m2 = re.match(r"^([A-Za-z_]+)\s*(?:=|\s)\s*(.+)$", rest)
        return Command(op, text=f"{m2.group(1).lower()}={m2.group(2).strip().strip(chr(34))}") if m2 else None
    if op == "self":                                 # self hide | self move top right | ...
        what = rest.lower().strip("\"'` .")
        word, _, where = what.partition(" ")
        return Command(op, text=what) if word in SELF and (place_on_screen(where.removeprefix("to ")) if word == "move" else not where) else None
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
