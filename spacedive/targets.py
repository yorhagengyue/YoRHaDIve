"""Which thing on screen a name means, and what changed between two looks.

Nothing in this file talks to Windows: it works on the lists `perception` makes, so every rule can be
tested without a screen. The rule behind all of it: never act on a guess. An exact name wins; a number
only breaks a tie or confirms; a name that is merely similar counts when what is left over is harmless
(保存 is not 不保存, "Save" is not "Save As", 报告1 is not 报告10); and when several things fit equally
well, the answer is "ambiguous" with what tells them apart, never the first one.
"""
from __future__ import annotations

import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from typing import Any, Callable

DOCUMENT_TYPE = 50030
MAX_INTERACTIVE = 150       # how many controls of a window the model is shown; the rest can still be named
MAX_TEXT = 45
MAX_TASKBAR = 45
_CONTROLS = {"button", "checkbox", "menu", "tab", "combo", "slider", "radio", "spinner"}         # beside a document with text of its own these are the ribbon
MAX_CELLS = 6000            # characters for what stands in a spreadsheet
CELL = re.compile(r"[A-Z]{1,3}[1-9]\d{0,6}")
_EDGE = re.compile(r"[A-Z]{1,3}|\d{1,7}|Select All|全选")          # the letters and numbers along the edge of a sheet
DATA_TYPE = 50029
MAX_POPUP = 120             # an open menu or dropdown has its own allowance: it is what the next step is about


# ---------------------------------------------------------------------------- what is on screen
@dataclass
class Element:
    id: int
    kind: str
    name: str
    rect: tuple[int, int, int, int]
    value: str | None = None
    focused: bool = False
    state: str = ""
    raw: Any = field(default=None, repr=False)
    zone: str = ""          # "" = the window in front, "taskbar" = the Windows taskbar, "screen" = read off the pixels
    key: tuple = ()         # UI Automation's RuntimeId: the same as long as the control lives
    auto: str = ""          # AutomationId: often the same even after the control was made anew
    path: tuple[str, ...] = ()      # names of what it sits in, outermost first
    popup: bool = False     # in a menu, dropdown or dialog hanging off the window
    listed: bool = True     # shown to the model; an unlisted one can still be found by name
    ctype: int = 0          # UI Automation control type
    hwnd: int = 0           # the top-level window it belongs to
    frame: str = ""         # what drew it: Win32, XAML, Chrome, Qt, ...
    heading: bool = False

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.rect
        return ((left + right) // 2, (top + bottom) // 2)

    def line(self) -> str:
        name = self.name.replace('"', "'")
        s = f'{self.kind} "{name}" #{self.id}'
        if self.value:
            s += ' ="' + self.value.replace('"', "'") + '"'
        if self.state:
            s += f" {self.state}"
        if self.focused:
            s += " (focused)"
        return s


@dataclass
class Match:
    """What a name led to. `why`: ok | missing | ambiguous, and from wait_for also stopped.
    When it is ambiguous, `candidates` are the equals and `choices` says what tells each apart; when it
    is missing, `candidates` are the near misses (what was found but must not be taken for it)."""
    element: Element | None
    why: str
    candidates: list[Element] = field(default_factory=list)
    choices: list[str] = field(default_factory=list)
    note: str = ""                              # one sentence for the planner
    snapshot: "Snapshot | None" = field(default=None, repr=False)
    waited_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.why == "ok"


@dataclass
class Snapshot:
    hwnd: int
    title: str
    process: str
    rect: tuple[int, int, int, int]
    elements: list[Element]
    took_ms: float
    screen_read: bool = False       # whole-screen text has been added to `elements`
    stale: float = 0.0              # the window did not answer: this is what it showed so many seconds ago
    partial: bool = False           # only part of the window could be read in time
    screen_error: str = ""          # reading the text off the screen failed, and why
    disabled: list[Element] = field(default_factory=list, repr=False)    # greyed out: there, but not to be pressed
    more: Callable[[], list[Element]] | None = field(default=None, repr=False)    # reads the taskbar, when it is needed
    writing: tuple[str, str, str] | None = None     # of the document in it: what stands before the caret, what is selected, what stands behind
    view: tuple[str, str] | None = None             # and what of it can be seen, and what is selected
    box: tuple | None = None                        # of a box they write in, where there is no document: the same three (the first None: the caret is not known)
    last_match: Match | None = field(default=None, repr=False)
    strange: bool = False           # it is none of the task's windows, and what is in it was left out

    def by_id(self, n: int) -> Element | None:
        return self.elements[n] if 0 <= n < len(self.elements) else None

    def cells(self) -> list[Element]:
        """The cells, when this is a spreadsheet."""
        found = [e for e in self.elements if e.ctype == DATA_TYPE and CELL.fullmatch(e.name)]
        return found if len(found) >= 30 else []

    def _sheet(self, room: int = MAX_CELLS, each: int = 120) -> list[str]:
        """What stands in the cells that can be seen, a line for each row. Thousands of them are empty, and to pick the
        right row out of a picture goes wrong: the values are asked for, not read off."""
        cells = self.cells()
        if not cells:
            return []
        rows: dict[int, list[Element]] = {}
        for e in cells:
            if e.value:
                rows.setdefault(int(re.sub(r"\D", "", e.name)), []).append(e)
        lines, above = [], ""
        for n in sorted(rows):
            line = "  ".join(f'{e.name}="{e.value if len(e.value) <= each else e.value[:each - 1] + "…"}"' for e in sorted(rows[n], key=lambda e: e.rect[0])).replace("\n", " ")
            room -= len(line)
            if room < 0:
                above = f" above row {n}"
                lines.append(f"(and {len(rows) - len(lines)} more rows)")
                break
            lines.append(line)
        on = [e.name for e in cells if e.state == "[selected]"]
        return [f"Cells with something in them, on the part of the sheet that can be seen (every other cell there{above} is empty):", *(lines or ["(none)"]),
                "Selected: " + (on[0] + (f" to {on[-1]}" if len(on) > 1 else "") if on else "no cell that can be seen")]

    def _written(self) -> list[str]:
        """The text of the document in front, with the caret in it."""
        if self.box:
            before, chosen, after = self.box
            mark = "" if before is None else f"⟦{chosen}⟧" if chosen else "▮"
            return ["All of the text in the box that has the keyboard" + (":" if before is None else " (what is in ⟦⟧ is selected):" if chosen else " (▮ is the caret):"),
                    (before or "") + mark + after, ""]
        if self.writing is None:
            return []
        before, chosen, after = self.writing
        mark = f"⟦{chosen}⟧" if chosen else "▮"
        out = [f"Text of the document ({'what is in ⟦⟧ is selected' if chosen else '▮ is the caret'}):", (before + mark + after) if before or chosen or after else "▮ (it is empty)"]
        # The caret stays where it is while they scroll, and "this page" is the one they see
        bare = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
        seen = (self.view[0] if self.view else "").strip()
        if bare(seen) and bare(seen) != bare(before + chosen + after):
            if bare(seen) in bare(before + chosen + after):
                first, last = seen.split("\n")[0].strip()[:40], seen.split("\n")[-1].strip()[:40]
                out.append(f'(Of that, what can be seen on the screen now goes from "{first}" to the line that begins with "{last}".)')
            else:
                out.append(f"(That is around the caret. What can be seen on the screen now is this part:)\n{seen[:2000]}")
        return out

    def load_more(self) -> bool:
        """Read the taskbar now, if that has not been done. It is some 20 ms that most looks never need."""
        if self.more is None:
            return False
        more, self.more = self.more, None
        for e in more():
            e.id = len(self.elements)
            self.elements.append(e)
        return True

    def listing(self, taskbar: bool = True) -> str:
        """What the model is shown. Elements left out here keep their numbers and can still be
        resolved by name, so a fast-path "click Start" works whether or not the taskbar was listed."""
        if taskbar:
            self.load_more()
        headers = {"taskbar": "Taskbar:",
                   "screen": "Screen text (read from the pixels of the whole screen; click it like any element):",
                   "popup": "Open menu or popup, in front of the window:", "": "Window:"}
        lines: list[str] = []
        if self.stale:
            lines.append(f"(This window is not answering. This is what it showed {self.stale:.0f} s ago; look again before relying on it.)")
        elif self.partial:
            lines.append("(Only part of this window could be read in time.)" if self.elements else
                         "(This window is not answering: nothing of what is in it could be read. Look again before relying on that.)")
        zone = ""
        hidden = 0
        sheet = self._sheet()
        lines += [*self._written(), *sheet]
        for e in self.elements:
            if e.zone == "taskbar" and not taskbar:
                continue
            if not e.listed:
                hidden += e.kind != "text" and not (sheet and _of_the_sheet(e))
                continue
            z = e.zone or ("popup" if e.popup else "")
            if z != zone:
                zone = z
                lines.append(headers.get(zone, ""))
            lines.append(e.line())
        if hidden:
            lines.append(f"(and {hidden} more controls that are not listed; one can still be used by its exact name)")
        if self.screen_error:
            lines.append(f"(The text on the screen could not be read: {self.screen_error})")
        return "\n".join(lines)

    def words(self, room: int = 20000) -> str:
        """What is written in the window, to the letter, for a question about it: in a picture of a large screen a 5 looks like a 7."""
        if self.stale:                             # what it showed some time ago: the picture is newer
            return ""
        top = min((e.rect[1] for e in self.cells() or [e for e in self.elements if e.ctype == DOCUMENT_TYPE]), default=0)
        below = [e for e in self.elements if e.kind == "button" and e.zone != "taskbar" and e.rect[1] > top and re.search(r"\d", e.name)]       # "Sum 571", "Page 3 of 12"
        if sheet := self._sheet(20000, 200):
            return "\n".join([*sheet, *self._in_rows(below)])
        lines = []
        if self.view and any(self.view):
            lines = [self.view[0], *([f"(selected in it: {self.view[1]})"] if self.view[1] else [])]
        elif self.writing and any(self.writing):
            before, chosen, after = self.writing
            lines = ["(around the caret, which need not be in view: for what can be seen the picture counts)", before + (f"⟦{chosen}⟧" if chosen else "") + after]
        lines += self._in_rows([e for e in self.elements if e.zone != "taskbar" and not (lines and e.kind in _CONTROLS and e not in below)])
        out = []
        for line in lines:
            room -= len(line) + 1
            if room < 0:
                out.append(line[:max(0, room + len(line))] + " (…)")
                break
            out.append(line)
        return "\n".join(out)

    @staticmethod
    def _in_rows(elements: list[Element]) -> list[str]:
        """What stands side by side in one line, from left to right: that is what says which number belongs to which name."""
        said: dict[str, list[tuple]] = {}
        rows: list[list[tuple]] = []
        for e in sorted(elements, key=lambda e: (not e.popup, e.rect[1], e.rect[0])):
            text = " ".join(dict.fromkeys(" ".join(x.split()) for x in (e.name if e.name != e.auto else "", e.value or "") if x))
            if not text or any(_inside(e.rect, r) or _inside(r, e.rect) for r in said.get(text, ())):       # (a row and the text in it are listed both)
                continue
            said.setdefault(text, []).append(e.rect)
            top, bottom = e.rect[1], e.rect[3]
            for row in reversed(rows[-40:]):
                _, up, _, low = row[0][0]
                if row[0][2] == e.popup and 2 * (min(bottom, low) - max(top, up)) > max(bottom - top, low - up):
                    row.append((e.rect, text, e.popup))
                    break
            else:
                rows.append([(e.rect, text, e.popup)])
        return ["  |  ".join(text for _, text, _ in sorted(row, key=lambda x: x[0][0])) for row in rows]

    def resolve(self, name: str, n: int | None = None) -> Element | None:
        """The element a command means, or None. Why it is None is in `last_match`."""
        self.last_match = resolve(self, name, n)
        return self.last_match.element

    def find(self, query: str, kinds: set[str] | None = None) -> Element | None:
        """The one element a spoken name fits. None when nothing fits, or when several fit equally well."""
        self.last_match = resolve(self, query, kind=kinds)
        return self.last_match.element


# ---------------------------------------------------------------------------- comparing names
_CJK = "\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff"
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\ufe0f]")
_ACCELERATOR = re.compile(r"\(&?[a-z]\)(?=\s*(?:\.\.\.|:|$))")                         # 保存(S), 另存为(A)...
_SHORTCUT = re.compile(r"(?:\t.*|[\s,(]+(?:(?:ctrl|alt|shift|win)\s*\+\s*)+[^\s)]{1,9}\)?)$")
_DASH = re.compile("[\u2010-\u2015\u2212]")
_DROP = re.compile(r"[,.。、:;!?\"'“”‘’()\[\]【】「」]")
_EXT = re.compile(r"\.(?:[a-z][a-z0-9]{0,4}|7z|3gp)$")           # report.docx is a file, v1.2 is not


@lru_cache(8192)
def fold(s: str) -> str:
    """Same letters, one way of writing them: full-width and half-width, upper and lower case, all sorts of dashes."""
    return _DASH.sub("-", _INVISIBLE.sub("", unicodedata.normalize("NFKC", s or ""))).casefold().strip()


@lru_cache(8192)
def _canon(s: str) -> str:
    """Folded, without punctuation, spaces only where they part two Latin words. A point, comma or colon
    inside a number stays: 1.5 is not 15."""
    s = _ACCELERATOR.sub("", _SHORTCUT.sub("", s))
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)                 # 8,760 is 8760
    out = []
    for i, ch in enumerate(s):
        if _DROP.match(ch):
            nxt, prev = s[i + 1:i + 2], s[i - 1:i]
            if nxt.isdigit() and (prev.isdigit() and ch in ".,:" or ch == "." and prev.isalnum()):
                out.append(ch)
            elif ch not in "'’":
                out.append(" ")
            continue
        out.append(ch)
    s = re.sub(r"\s+", " ", "".join(out)).strip()
    return re.sub(rf"(?<=[{_CJK}]) | (?=[{_CJK}])", "", s)


def norm(s: str) -> str:
    """The form in which two names are the same name."""
    return _canon(fold(s)).replace(" ", "")


@lru_cache(8192)
def _segments(name: str) -> list[tuple[str, bool]]:
    """A long name in its parts: ("张三", False), ("晚上见", True), ("12:30", True). A list row, a tab or a
    settings entry often carries its description in its name, and the first part is what people call it.
    The flag says the part hangs on the one before by nothing more than a space."""
    s = _ACCELERATOR.sub("", _SHORTCUT.sub("", fold(name)))
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)
    out: list[tuple[str, bool]] = []
    for part in re.split(r"[\t\r\n|·•;!?()\[\]【】]|(?<!\d)[,:]|[,:](?!\d)|\s-\s|\.{3}|。", s):
        words = part.split()
        first = True
        for w in words:
            if out and not first:
                prev = out[-1][0]
                latin = prev[-1:].isascii() and w[0].isascii()
                spaced = (len(w) == 1 or len(prev) == 1) and not prev[-1:].isascii() and not w[0].isascii()     # 保 存
                if latin or spaced:
                    out[-1] = (prev + (" " if latin else "") + w, out[-1][1])
                    continue
            out.append((w, not first))
            first = False
    return [(c, weak) for c, weak in ((_canon(p), weak) for p, weak in out) if c]


# What may not be left over when one name is found inside another: it turns the meaning around, or
# makes it more than what was asked for.
_BLOCK_CJK = re.compile(
    "已|自动|不|未|非|无|勿|没|否|禁止|禁用|停止|停用|取消|关闭|退出|解除|移除|删除|拒绝|忽略|放弃|撤销|撤回|断开|卸载|隐藏|免打扰|反选"
    "|全部|全|所有|批量|一键|其他|其它|另|重新|再次|定时|永久|彻底|并|和|及|或|与|后|副本")
_BLOCK_LATIN = {
    "not", "no", "never", "dont", "doesnt", "cant", "cannot", "wont", "without", "non", "cancel", "stop", "disable", "off", "remove",
    "delete", "exit", "quit", "close", "leave", "reject", "deny", "decline", "ignore", "discard", "undo", "disconnect", "uninstall",
    "hide", "all", "every", "each", "and", "or", "&", "as", "with", "then", "again", "other", "another", "others", "copy",
    "permanently", "forever", "always", "later", "already", "auto", "automatic", "automatically"}
# Words that only say what sort of control it is. The value is the kind they point to.
_SORT = {
    "按钮": "button", "按键": "button", "复选框": "checkbox", "勾选框": "checkbox", "单选框": "radio", "下拉框": "combo",
    "下拉菜单": "combo", "输入框": "edit", "文本框": "edit", "编辑框": "edit", "框": "edit", "链接": "link", "菜单项": "menu",
    "菜单": "menu", "标签页": "tab", "选项卡": "tab", "标签": "tab", "图标": "", "选项": "", "窗口": "",
    "button": "button", "checkbox": "checkbox", "box": "edit", "field": "edit", "link": "link", "menu": "menu", "tab": "tab",
    "icon": "", "option": "", "window": ""}
_SORT_END = re.compile("(?:" + "|".join(rf"\s{k}" if k.isascii() else k for k in _SORT) + ")$")
_THING_END = re.compile(r"(?:文件夹|文件|目录|\sfolder|\sfile)$")        # only when it is a row in a list: 新建文件夹 is not 新建
_LEAD = re.compile(r"^(?:这个|那个|the\s)")
KINDS = {"button": {"button"}, "checkbox": {"checkbox"}, "radio": {"radio"}, "combo": {"combo"}, "edit": {"edit", "combo"},
         "link": {"link"}, "menu": {"menu", "item", "button"}, "tab": {"tab"}, "item": {"item", "row", "tree"}, "list": {"item", "row", "tree"},
         "row": {"row", "item"}, "tree": {"tree"}, "slider": {"slider"}, "spinner": {"spinner", "edit"}, "text": {"text"}}


def _bare(canon: str) -> tuple[str, str]:
    """A name without the word for what sort of control it is, and the kind that word points to."""
    s = _LEAD.sub("", canon)
    m = _SORT_END.search(s)
    if m and m.start() > 0:
        return s[:m.start()].strip(), _SORT[m.group(0).strip()]
    return s, ""


def _harmless(rest: str) -> bool:
    return not _BLOCK_CJK.search(rest) and not (_BLOCK_LATIN & set(re.findall(r"[a-z]+|&", rest)))


def _whole(text: str, a: int, b: int) -> bool:
    """Is text[a:b] a run of whole words and whole numbers? "send" in "resend" is not, "1" in "1.5" is not."""
    first, last, before, after = text[a], text[b - 1], text[a - 1:a], text[b:b + 1]
    word = "+#"
    if first.isdigit():
        if before.isdigit() or (before in ("." , ",", ":") and text[a - 2:a - 1].isdigit()):
            return False
        if before == "-" and not text[a - 2:a - 1].isalnum():
            return False                         # -5 is not 5
    elif first.isascii() and first.isalpha() and before.isascii() and (before.isalpha() or before in word) and before:
        return False
    if last.isdigit():
        if after.isdigit() or (after in (".", ",", ":", "-", "/") and text[b + 1:b + 2].isdigit()):
            return False
    elif last.isascii() and (last.isalpha() or last in word) and after:
        if after in word or (after.isascii() and after.isalpha() and not re.match(r"e?s(?![a-z])", text[b:])):
            return False                         # (one "s" more is the same word)
    return True


LOOSE = 3       # a grade above this is a likeness, not the name


def grade(query: str, name: str, cover: float = 0.5) -> int | None:
    """How well a spoken or copied name fits an element's name.

    0  the same
    1  the same but for punctuation and shortcut letters: 保存 / 保存(S)
    2  the same without the extension or the word "button": report / report.docx, 保存按钮 / 保存
    3  its first part: 张三 / 张三 晚上见 12:30
    4  found inside it with something harmless left over, at the start; 5 further in
    None  no match, and that includes 保存 / 不保存 and "photo 1" / "photo 10"

    `cover` is how much of the part it was found in a likeness must make up."""
    fq, fn = fold(query), fold(name)
    if not fq or not fn:
        return None
    if re.sub(r"\s+", " ", fq) == re.sub(r"\s+", " ", fn):
        return 0
    cq, cn = _canon(fq), _canon(fn)
    if not cq or not cn:
        return None
    q = cq.replace(" ", "")
    if q == cn.replace(" ", ""):
        return 1
    file = bool(_EXT.search(fn))
    if file:
        cn = _canon(_EXT.sub("", fn))
        if cn.replace(" ", "") == q:
            return 2
    if q in (cn.replace(" ", ""), _bare(cn)[0].replace(" ", "")) or _bare(cq)[0].replace(" ", "") == cn.replace(" ", ""):
        return 2
    segs = [(cn, False)] if file else _segments(name) or [(cn, False)]      # the parts of a file name are all of the name
    text = " ".join(s for s, _ in segs)
    starts, at = [], 0
    for s, _ in segs:
        starts.append((at, at + len(s)))
        at += len(s) + 1
    best: int | None = None
    for needle in {cq, " ".join(s for s, _ in _segments(query))}:
        i = text.find(needle) if needle else -1
        while i >= 0:
            j = i + len(needle)
            k0 = max(k for k, (a, _) in enumerate(starts) if a <= i)
            k1 = min((k for k, (_, b) in enumerate(starts) if b >= j), default=len(starts) - 1)
            sb = starts[k1][1]
            left, right = text[starts[k0][0]:i], text[j:sb]
            fits = _whole(text, i, j) and not (file and re.match(r"\s*\d", right))     # "photo 1 (2).jpg" is another file
            if k0 and segs[k0][1]:
                # "取消 订阅", "带 BOM 的 UTF-8": what stands before it belongs to it although there is a space between
                while k0 and segs[k0][1]:
                    k0 -= 1
                left = text[starts[k0][0]:i]
            if k1 + 1 < len(segs) and segs[k1 + 1][1] and _BLOCK_CJK.fullmatch(segs[k1 + 1][0]):
                fits = False                     # "保存 全部"
            sa = starts[k0][0]
            if fits:
                got = None
                if not left and not right:
                    got = 3 if i == 0 else 5
                elif _harmless(left) and _harmless(right) and len(needle) >= cover * (sb - sa):
                    got = 4 if i == 0 else 5
                if got is not None and (best is None or got < best):
                    best = got
            i = text.find(needle, i + 1)
    return best


_TURNED = re.compile(r"(?:[不未没无非否]|没有|不能|无法|(?<![a-z])(?:not|no|never|isnt|arent|wasnt|hasnt|cannot|cant|couldnt|without|(?:failed|unable) to)"
                     r"(?: (?:yet|been|be|fully))? ?)$")


def says(text: str, seen: str) -> bool:
    """Does it say this there: in whole words and whole numbers, and not the opposite? "未完成" does not say "完成"."""
    q, s = _canon(fold(text)), _canon(fold(seen))
    if not q:
        return fold(text) in fold(seen)          # nothing but signs
    i = s.find(q)
    while i >= 0:
        if _whole(s, i, i + len(q)) and not _TURNED.search(s[:i]):
            return True
        i = s.find(q, i + 1)
    return False


def same_name(old: str, now: str) -> bool:
    """Is a control that was called `old` still that thing, now that it is called `now`? Rows change their
    description (a new message, a time) and long names are cut off; "photo 1" that now reads "photo 10" or
    "photo 1 (2)" is another row, and "Play" that now reads "Pause" is another button."""
    if norm(old) == norm(now):
        return True
    if old.endswith("…") or now.endswith("…"):
        x, y = norm(old.rstrip("…")), norm(now.rstrip("…"))
        if min(len(x), len(y)) >= 20 and (x.startswith(y) or y.startswith(x)):
            return True
    a, b = [s for s, _ in _segments(old)], [s for s, _ in _segments(now)]
    if not a or not b or a[0] != b[0] or _EXT.search(fold(old)) or _EXT.search(fold(now)):
        return False
    return [s for s in a[1:] if s.isdigit()] == [s for s in b[1:] if s.isdigit()]


def reads_like(name: str, seen: str) -> bool:
    """Is text recognised on the pixels a second time the same text? The recogniser may read a letter
    differently when it sees another cut-out; digits have to agree."""
    a, b = norm(name.rstrip("…")), norm(seen)
    if not a or not b or re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return False
    if (a in b or b in a) and min(len(a), len(b)) * 2 > max(len(a), len(b)):
        return _harmless(a.replace(b, "", 1) if b in a else b.replace(a, "", 1))
    return SequenceMatcher(None, a, b).ratio() >= 0.8


# ---------------------------------------------------------------------------- finding the one that is meant
def _inside(a: tuple, b: tuple) -> bool:
    return a[0] >= b[0] - 2 and a[1] >= b[1] - 2 and a[2] <= b[2] + 2 and a[3] <= b[3] + 2


def _distinct(cands: list[Element]) -> list[Element]:
    """Without those that are only the wrapping of another one: a row and the link that fills it are one thing."""
    out = []
    for i, e in enumerate(cands):
        wrapped = any(o is not e and norm(o.name) == norm(e.name) and _inside(o.rect, e.rect)
                      and (not _inside(e.rect, o.rect) or k < i) for k, o in enumerate(cands))
        if not wrapped:
            out.append(e)
    return out


def _about(snap: Snapshot, e: Element) -> dict[str, str]:
    """Where an element is, in words: what it sits in, what is on its row, which heading is above it."""
    l, t, r, b = e.rect
    row = heading = ""
    row_gap = head_gap = 1 << 30
    for o in snap.elements:
        if o is e or not o.name or o.zone != e.zone or norm(o.name) == norm(e.name):
            continue
        ol, ot, or_, ob = o.rect
        cy = (ot + ob) // 2
        if t <= cy <= b and ob - ot <= 3 * max(1, b - t) and not _inside(e.rect, o.rect):
            gap = (l - or_ if or_ <= l + 4 else ol - r + 4000) if o.kind in ("text", "item", "row", "link", "tree", "edit") else 1 << 30
            if 0 <= gap < row_gap:
                row, row_gap = o.name, gap
        elif (o.heading or o.kind == "text") and ob <= t + 2 and ol < r + 40:
            gap = (t - ob) + (0 if o.heading else 400) + max(0, l - or_)
            if gap < head_gap:
                heading, head_gap = o.name, gap
    return {"in": e.path[-1] if e.path else "", "row": row, "under": heading, "kind": e.kind}


def tell_apart(snap: Snapshot, cands: list[Element]) -> list[str]:
    """For things with the same name: one line each with what is different about it."""
    facts = [_about(snap, e) for e in cands]
    for e, f in zip(cands, facts):              # a container they all share says nothing; the innermost that differs does
        for name in reversed(e.path):
            if sum(name in o.path for o in cands) < len(cands):
                f["in"] = name
                break
        else:
            f["in"] = ""
    words = {"row": 'on the row of "{}"', "in": 'in "{}"', "under": 'under "{}"', "kind": "the {}"}
    pick: list[str] = []
    for attr in ("row", "in", "under", "kind"):
        vals = [f[attr] for f in facts]
        if len(set(vals)) > 1:
            pick.append(attr)
            if len(set(vals)) == len(vals) and all(vals):
                pick = [attr]
                break
    out = []
    order = sorted(range(len(cands)), key=lambda i: (cands[i].rect[1] // 14, cands[i].rect[0]))
    clear = len({tuple(f[a] for a in pick) for f in facts}) == len(facts) if pick else False
    for i, (e, f) in enumerate(zip(cands, facts)):
        said = [words[a].format(f[a][:40]) for a in pick if f[a]]
        if not clear:
            said.append(f"number {order.index(i) + 1} of {len(cands)} from the top left")
        out.append(f"{e.line()} " + ", ".join(said))
    return out


def _within(snap: Snapshot, e: Element, where: str) -> bool:
    f = _about(snap, e)
    names = [*e.path, f["row"], f["under"], "" if e.zone else snap.title]
    return any(x and grade(where, x, cover=0.3) is not None for x in names)


def _is_called(name: str, e: Element) -> bool:
    g = grade(name, e.name)
    return g is not None and g <= LOOSE


def _layer(e: Element) -> int:
    return 3 if e.zone == "screen" else 2 if e.zone else 0 if e.popup else 1


# What the menus of a program call the same thing in the other language: Office speaks its own, whatever Windows is set to
_BOTH = """加粗=粗体=bold 倾斜=斜体=italic 下划线=underline 居中=center 左对齐=align_left 右对齐=align_right 字体=font 字号=font_size 字体颜色=font_color
填充颜色=fill_color 合并后居中=merge_&_center 自动求和=autosum 格式刷=format_painter 名称框=name_box 编辑栏=formula_bar 标题_1=heading_1 标题_2=heading_2
保存=save 另存为=save_as 不保存=don't_save 撤消=撤销=undo 重做=redo 复制=copy 剪切=cut 粘贴=paste 查找=find 替换=replace 插入=insert 新建幻灯片=new_slide
空白工作簿=blank_workbook 空白文档=blank_document 空白演示文稿=blank_presentation 关闭=close 取消=cancel 确定=ok"""


@lru_cache(1)
def _translations() -> dict[str, list[str]]:
    groups = [[x.replace("_", " ") for x in g.split("=")] for g in _BOTH.split()]
    return {norm(x): [y for y in g if y != x] for g in groups for x in g}


def resolve(snapshot: Snapshot, name: str, number: int | None = None, kind: str | set[str] | None = None,
            within: str | None = None) -> Match:
    """The element a command means. The name decides; the number breaks a tie between equals, or confirms a
    name that was copied only in part."""
    m = _resolve(snapshot, name, number, kind, within)
    if snapshot.more is not None and name and (m.element is None or (grade(name, m.element.name) or 0) > LOOSE):
        snapshot.load_more()                     # not in the window under that very name: the taskbar may have it
        m = _resolve(snapshot, name, number, kind, within)
    if m.why == "missing" and not m.candidates:
        for other in _translations().get(norm(name or ""), ()):
            also = _resolve(snapshot, other, None, kind, within)
            found = [also.element] if also.element else also.candidates
            if found and all((grade(other, e.name) or 0) <= LOOSE for e in found) and (also.why != "missing" or found[0] in snapshot.disabled):
                m = also
                break
    m.snapshot = snapshot
    return m


def _resolve(snap: Snapshot, name: str, number: int | None, kind: str | set[str] | None, within: str | None) -> Match:
    chosen = snap.by_id(number) if number is not None else None
    if not (name or "").strip():
        return Match(chosen, "ok" if chosen else "missing", note="" if chosen else f"There is no element #{number}.")
    kinds = KINDS.get(kind, {kind}) if isinstance(kind, str) and kind else set(kind or ())

    def usable(e: Element) -> bool:
        if kinds:
            return e.kind in kinds or "checkbox" in kinds and e.state in ("[on]", "[off]")       # a switch is a button to Windows
        return e.kind != "text" or e.zone == "screen"

    pool = [e for e in snap.elements if usable(e)]
    if within:
        pool = [e for e in pool if _within(snap, e, within)]

    def fitting(wanted: str, among: list[Element]) -> tuple[bool, list[Element]]:
        best: tuple | None = None
        out: list[Element] = []
        for e in among:
            g = grade(wanted, e.name)
            if g is None or g > LOOSE and e.kind in KINDS["item"]:
                continue                         # files, people and rows go by their own names: 张三 is not 张三丰
            rank = (g > LOOSE, _layer(e), g)
            if best is None or rank < best:
                best, out = rank, [e]
            elif rank == best:
                out.append(e)
        return best is None or best[0], out

    loose, cands = fitting(name, pool)
    if chosen is not None and chosen in pool:
        g = grade(name, chosen.name, cover=0.0 if loose else 0.5)
        if g is not None and (loose or g <= min(grade(name, e.name) for e in cands)):
            return Match(chosen, "ok")           # name and number agree, and nothing has a better claim to the name
    if not cands and _THING_END.search(_canon(fold(name))):      # "下载文件夹": the row called 下载
        cands = fitting(_THING_END.sub("", _canon(fold(name))), [e for e in pool if e.kind in KINDS["item"]])[1]
    if not cands and kinds & {"edit", "combo"}:    # "搜索应用" is what stands in the box; it is called 搜索
        said = _canon(fold(name)).replace(" ", "")
        cands = [e for e in pool if len(b := _canon(fold(e.name)).replace(" ", "")) > 1 and b in said and not e.zone]
        cands = cands if len(cands) == 1 else []
    if not cands:
        q = norm(name)
        near = [e for e in [*pool, *snap.disabled] if q and norm(e.name) and (q in norm(e.name) or norm(e.name) in q)]
        off = [e for e in snap.disabled if _is_called(name, e)]
        so = [e.name for e in near if norm(e.name) == "已" + q]
        note = (f'"{name}" is there but greyed out.' if off else f'There is no "{name}" on screen. It says "{so[0]}": that is already done.' if so else
                f'There is no "{name}"' + (f' in "{within}"' if within else "") + " on screen"
                + (", only " + ", ".join(f'"{e.name}"' for e in near[:4]) if near else "") + ".")
        return Match(None, "missing", off or near[:6], note=note)
    if len(cands) > 1:
        cands = _distinct(cands)
    if len(cands) > 1:
        hint = _bare(_canon(fold(name)))[1]
        said = [e for e in cands if e.kind in KINDS.get(hint, ())]
        cands = said or cands
    if len(cands) == 1:
        return Match(cands[0], "ok")
    lines = tell_apart(snap, cands[:8])
    return Match(None, "ambiguous", cands, lines, f'"{name}" is on screen {len(cands)} times: ' + "; ".join(lines))


# ---------------------------------------------------------------------------- the same thing in a later look
def same(a: Element, b: Element) -> bool:
    """Is it the same control in two looks? A list hands its rows out again for other things, so for a row
    the name has to be the same too."""
    if a.kind != b.kind and not (a.kind in ("text", "edit") and b.kind in ("text", "edit")):
        return False
    if a.key and b.key:
        return a.key == b.key and (a.kind not in ("item", "row", "tree") or same_name(a.name, b.name))
    if a.auto and b.auto:
        return a.auto == b.auto and a.path == b.path and same_name(a.name, b.name)
    return a.path == b.path and norm(a.name) == norm(b.name) and a.zone == b.zone


@dataclass
class Diff:
    added: list[Element] = field(default_factory=list)
    removed: list[Element] = field(default_factory=list)
    changed: list[tuple[Element, str]] = field(default_factory=list)
    window: str = ""                            # another window is in front, or its title changed
    writing: str = ""                           # the text of the document changed

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.changed or self.window or self.writing)

    def lines(self, limit: int = 12) -> list[str]:
        """Compact enough to put into a prompt: what is new first, in as few lines as asked for."""
        out = [s for s in (self.window, self.writing) if s]
        out += [f"changed: {e.line()} ({what})" for e, what in self.changed]
        out += [f"new: {e.line()}" for e in sorted(self.added, key=lambda e: (not e.popup, e.kind == "text"))]
        gone = [e.name for e in self.removed if e.name]
        if gone:
            out.append("gone: " + ", ".join(f'"{n[:30]}"' for n in gone[:8]) + (f" and {len(gone) - 8} more" if len(gone) > 8 else ""))
        if len(out) > limit:
            rest = len(out) - limit + 1
            out = out[:limit - 1] + [f"(and {rest} more changes)"]
        return out


def spot(e: Element) -> tuple:
    """A place in the window, for telling what keeps changing by itself."""
    return e.kind, e.rect[0] // 16, e.rect[1] // 16


def place(cell: str) -> tuple[int, int]:
    """Row and column of a cell from its name, counted from 1."""
    letters = cell.rstrip("0123456789")
    column = 0
    for ch in letters:
        column = column * 26 + ord(ch) - 64
    return int(cell[len(letters):]), column


def cell_at(row: int, column: int) -> str:
    letters = ""
    while column:
        column, n = divmod(column - 1, 26)
        letters = chr(65 + n) + letters
    return f"{letters}{row}"


def _of_the_sheet(e: Element) -> bool:
    return e.ctype == DATA_TYPE and bool(CELL.fullmatch(e.name) or _EDGE.fullmatch(e.name)) or e.ctype in (50034, 50035) and bool(_EDGE.fullmatch(e.name))


def _rewritten(a: str, b: str) -> str:
    """Where two states of a text differ, in a line. Both are cut out around the caret, so the ends may differ for that alone."""
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    j = next((j for j, (x, y) in enumerate(zip(reversed(a), reversed(b))) if x != y), min(len(a), len(b)))
    j = min(j, len(a) - i, len(b) - i)
    was, now = a[i:len(a) - j], b[i:len(b) - j]
    short = lambda s: s if len(s) <= 160 else s[:80] + " … " + s[-80:]  # noqa: E731
    return f'the text of the document changed behind "{b[max(0, i - 12):i]}": "{short(was)}" -> "{short(now)}"'


def diff(a: Snapshot, b: Snapshot) -> Diff:
    """What is different in look `b` from look `a`. Things that only moved do not count."""
    d = Diff()
    if a.hwnd == b.hwnd and a.writing and b.writing and "".join(a.writing) != "".join(b.writing):
        d.writing = _rewritten("".join(a.writing), "".join(b.writing))
    if a.hwnd != b.hwnd:
        d.window = f'window in front: "{b.title[:60]}" (was "{a.title[:60]}")'
    elif a.title != b.title:
        d.window = f'title: "{b.title[:60]}" (was "{a.title[:60]}")'

    def ident(e: Element) -> tuple:
        row = norm(e.name) if e.kind in ("item", "row", "tree") else ""
        return (e.key, row) if e.key else ("", e.kind, e.auto, e.path, norm(e.name), e.zone)

    left: dict[tuple, list[Element]] = {}
    for e in a.elements:
        left.setdefault(ident(e), []).append(e)
    for e in b.elements:
        if e.zone == "taskbar" or e.zone == "screen" and not a.screen_read:
            continue                             # not read in the look before: nothing to compare with
        olds = left.get(ident(e))
        if not olds:
            d.added.append(e)
            continue
        old = olds.pop(0)
        what = [f'{k} "{x or ""}" -> "{y or ""}"' for k, x, y in (("name", old.name, e.name), ("value", old.value, e.value),
                                                                ("state", old.state, e.state)) if (x or "") != (y or "")]
        if e.focused and not old.focused:
            what.append("has the keyboard now")
        if what:
            d.changed.append((e, ", ".join(what)))
    d.removed = [e for olds in left.values() for e in olds if e.zone != "taskbar" and not (e.zone == "screen" and not b.screen_read)]
    return d


def _twin(meant: Element, name: str, base: Snapshot, snap: Snapshot, e: Element) -> bool:
    """The plan was made on look `base` and chose `meant`. Is `e` another one of the things that had this name there?
    A page that was drawn again has new handles for everything, so what stands on the row decides then."""
    others = [b for b in base.elements if b is not meant and _is_called(name, b)]
    if not others:
        return False
    mine, theirs = same(meant, e), any(same(b, e) for b in others)
    if mine != theirs:
        return theirs
    was, now = _about(base, meant), _about(snap, e)
    for where in ("row", "under"):
        if was[where] and was[where] not in [_about(base, b)[where] for b in others]:
            return not same_name(was[where], now[where])
    far = lambda b: abs(b.center[0] - e.center[0]) + abs(b.center[1] - e.center[1])  # noqa: E731
    return far(meant) > min(map(far, others))


# ---------------------------------------------------------------------------- waiting for something that is not there yet
def wait_for(look: Callable[[], Snapshot], name: str, *, number: int | None = None, kind: str | set[str] | None = None,
             within: str | None = None, timeout: float = 6.0, stop: Callable[[], bool] | None = None,
             base: Snapshot | None = None, live: Callable[[Element], tuple | None] = lambda e: e.rect,
             pause: Callable[[float], bool] = lambda s: bool(time.sleep(s)), idle: Callable[[], float] | None = None,
             hidden: Callable[[str], list[Element]] | None = None, give_up: float = 2.5, now: Callable[[], float] = time.monotonic,
             poll: float = 0.25, due: str = "") -> Match:
    """Look until exactly one thing that can be pressed has this name, and stands still.

    `look()` takes a snapshot of whatever is in front now. `pause(s)` waits for the next change on screen, at
    most `s` seconds, and says whether there was one. `idle()` is how long ago the last change was reported.
    `live(e)` is where the element is at this moment (None: gone). `hidden(name)` lists things scrolled out
    of view. `base` is the look the command was planned on, and `number` a number in that look.

    With `base`: something that was there before the last action and is still there may only be what is left
    of the old screen (the toolbar's 保存 while the "Save as" window is still opening), so it is taken once the
    window has stood still for a moment; something new is taken at once. `due` is what was pressed just now to open a
    window: until that is there, nothing of the old screen is taken at all."""
    t0 = now()
    changed = t0
    prev: Snapshot | None = None
    m = Match(None, "missing", note=f'There is no "{name}" on screen.')
    meant = base.by_id(number) if base is not None and number is not None else None
    if meant is not None and grade(name, meant.name) is None:
        meant = None                             # the name decides, and that number belongs to something else
    last: set = set()                            # where the change before this one was
    restless: set = set()                        # what changes again and again (a clock, a counter) is not what is waited for
    peeked = -1.0                                # the change after which we last looked beyond the edge of the view

    def done(why: str = "") -> Match:
        m.waited_ms = (now() - t0) * 1000
        if why:
            m.element, m.why, m.note = None, why, "Stopped while waiting."
        return m

    while True:
        if stop is not None and stop():
            return done("stopped")
        snap = look()
        d = diff(prev, snap) if prev is not None else None
        if d:
            at = {spot(e) for e in (*d.added, *d.removed, *(e for e, _ in d.changed))} | ({snap.hwnd} if d.window else set())
            restless |= at & last
            last = at
            if at - restless:
                changed = now()
        prev = snap
        m = resolve(snap, name, None, kind, within)
        if m.why in ("ok", "ambiguous") and base is not None:
            found = m.candidates if m.element is None else [m.element]
            fresh = [e for e in found if not any(same(e, b) for b in base.elements)]
            if due and not fresh:
                m = Match(None, "early", note=f'"{due}" was pressed, but no window came up. The "{name}" on screen was there before; nothing was done with it.',
                          snapshot=snap)
            elif m.why == "ambiguous":
                old = [e for e in found if meant is not None and same(meant, e)]
                pick = old if len(old) == 1 else fresh if len(fresh) == 1 else []
                if pick:
                    m = Match(pick[0], "ok", snapshot=snap)
            if m.element is not None and meant is not None and _twin(meant, name, base, snap, m.element):
                m = Match(None, "gone", note=f'The "{name}" that was meant is gone. Another one of that name was left alone.', snapshot=snap)
        still = now() - changed
        if idle is not None and not restless:    # (its events cannot be told from those of anything else)
            still = min(still, idle())
        if m.ok and m.element is not None:
            e = m.element
            was_there = base is not None and any(same(e, b) for b in base.elements)
            if not was_there or still >= 0.25 or now() - t0 >= 0.8:
                a = live(e)
                if a is not None:
                    pause(0.04)
                    if live(e) == a:             # two looks a moment apart find it in the same place: it has arrived
                        e.rect = a
                        return done()
                changed = now()
                m = Match(None, "missing", [e], note=f'"{name}" is on screen but keeps moving.')
                if now() - t0 < timeout:
                    continue
        elif still >= 0.5 and m.why == "ambiguous":
            return done()                        # nothing is on its way that would settle it
        elif still >= 0.3 and hidden is not None and peeked != changed:
            peeked = changed                     # not in view; a long list or page may hold it further down
            off = [e for e in hidden(name) if _is_called(name, e) and not (meant is not None and _twin(meant, name, base, snap, e))]
            if len(off) == 1:
                m = Match(off[0], "ok", note="It is out of view and has to be scrolled to.", snapshot=snap)
                return done()
        left = timeout - (now() - t0)
        if left <= 0 or m.why in ("missing", "gone", "early") and still >= give_up:
            return done()
        if stop is not None and stop():
            return done("stopped")
        pause(min(poll if not m.ok else 0.08, left))


# ---------------------------------------------------------------------------- making a list out of what was read
_SPECIFIC = {"link", "button", "checkbox", "radio", "edit", "combo", "tab", "menu"}


def prune(rows: list[Element]) -> list[Element]:
    """Drop wrappers that only repeat what is inside them.

    A web page arrives as one big "document" around all its controls, and a link inside a list arrives
    twice (the list item and the link). Listing both wastes the model's attention and makes names
    ambiguous."""
    by_name: dict[str, list[Element]] = {}
    for e in rows:
        if e.kind != "text":
            by_name.setdefault(norm(e.name), []).append(e)
    keep = []
    for e in rows:
        if e.ctype == DOCUMENT_TYPE and sum(1 for o in rows if o is not e and o.kind != "text" and _inside(o.rect, e.rect)) >= 2:
            continue                             # a page, not a text box
        if e.kind in ("item", "row", "tree") and any(o is not e and o.kind in _SPECIFIC and _inside(o.rect, e.rect)
                                                     for o in by_name[norm(e.name)]):
            continue                             # the control inside it is the thing to press
        keep.append(e)
    return keep


def arrange(rows: list[Element], all_text: bool = False) -> list[Element]:
    """Order, thin out and number what was read. An open menu comes first, then the window in reading order,
    then the taskbar. What goes beyond the allowance is kept but not listed: the model does not see it, a
    command that names it still finds it."""
    rows = prune(rows)
    rows.sort(key=lambda e: (e.zone != "", not e.popup, e.rect[1] // 14, e.rect[0]))
    seen = {norm(e.name) for e in rows if e.kind != "text"}
    count: Counter = Counter()
    limit = {"text": MAX_TEXT, "popup": MAX_POPUP, "taskbar": MAX_TASKBAR, "": MAX_INTERACTIVE}
    doubles: set[tuple] = set()
    out: list[Element] = []
    sheet = sum(e.ctype == DATA_TYPE and bool(CELL.fullmatch(e.name)) for e in rows) >= 30
    for e in rows:
        if sheet and _of_the_sheet(e):           # (these are told in lines of their own, see Snapshot._sheet)
            e.listed, e.id = False, len(out)
            out.append(e)
            continue
        if e.kind == "text":
            if norm(e.name) in seen and not all_text:
                continue                         # text that only repeats a control's label (or a 2 in a table, where there is a page 2 to go to: a question needs it)
            bucket = "text"
        else:
            spot = (e.kind, e.name, e.rect[0] // 8, e.rect[1] // 8)
            if spot in doubles:
                continue
            doubles.add(spot)
            bucket = e.zone or ("popup" if e.popup else "")
        count[bucket] += 1
        e.listed = count[bucket] <= limit[bucket]
        e.id = len(out)
        out.append(e)
    return out


_QUOTED = re.compile(r"[「『“\"《']([^「」『』“”\"《》'\n]{2,60})[」』”\"》']")


def about(text: str, elements) -> Element | None:
    """The control that words are about, by what they quote: a figure it shows, or its name or what stands in it."""
    tokens = set(re.findall(r"\d+[:：.]\d+|\d{3,}", re.sub(r"(?<=\d)[,\s](?=\d{3})", "", text)))
    best, score = None, 0
    for e in elements if tokens else ():
        name = re.sub(r"(?<=\d)[,\u202f](?=\d{3})", "", e.name + " " + (e.value or ""))
        got = sum(len(t) for t in tokens if t in name)
        if got > score:
            best, score = e, got
    if score >= 3:
        return best
    for words in _QUOTED.findall(text):
        there = [e for e in elements if words in (e.value or "")] or [e for e in elements if e.name.strip() == words]
        there.sort(key=lambda e: (not e.focused, bool(e.zone)))
        if there and (len(there) == 1 or there[0].focused):
            return there[0]
    return None
