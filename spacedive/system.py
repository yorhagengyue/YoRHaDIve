"""What differs from one system to the next, apart from seeing and acting: names, keys, paths. This is the table for Windows;
the Mac's is mac/system.py. The rest of the app thinks in the words of this one. On a Mac programs, keys and controls are
translated where they come in and where they go out, so the names below are what a rule may ask for on both."""
from __future__ import annotations

import ctypes
import re
import struct
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32, ntdll = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

PATH = r"[A-Za-z]:\\"                            # how a whole path begins
PATH_EXAMPLE = r"C:\folder\name.ext"
SAME_MOMENT = 0.0                                # seconds: two things that far apart happened together (the clock here moves in steps of 16 ms)
COPY_NAME = r" - (?:副本|Copy).*"                # what the system adds to the name of a copy
SETTINGS_PAGE = "ms-settings:"
SETTINGS: dict[str, str] | None = None           # pages by their spoken names, where they are not those of Windows
SPOKEN_KEYS: dict[str, str] = {}                 # what a key is called here, where that differs
KEYS: dict[str, str] = {}                        # how a key is called on screen, likewise
SHORTCUTS: dict[str, str] = {}
APPS: dict[str, str] = {}
CODEX: tuple[str, ...] = ()                      # where the Codex program may lie besides PATH
REWRITES = True                                  # can it select given words in a text? See Perception.choose
UNINSTALLS = True                                # does it know the uninstaller of every program? See programs.py
PROMPT: tuple[tuple[str, str], ...] = ()         # pieces of the planner's prompt that read differently


ONE_NAME = False                                 # does `heard` give every key its one name already?


def heard(line: str) -> str:
    """A command as the planner wrote it, in the app's own words."""
    return line


def told(text: str) -> str:
    """The other way: a command, or a sentence with one in it, as the planner would write it."""
    return text


def app_name(process: str) -> str:
    """What the planner is told a program is called."""
    return process


def keys_shown(combo: str, title: bool = True) -> str:
    """A combination as it is shown to the person."""
    return combo.title() if title else combo


def folder_key(combo: str) -> str:
    """What a key means among files, where it is another one than elsewhere."""
    return combo


def untouched() -> float:
    """For how many seconds has nobody used mouse or keyboard?"""
    last = (ctypes.c_uint * 2)(8, 0)
    if not user32.GetLastInputInfo(ctypes.byref(last)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - last[1]) & 0xFFFFFFFF) / 1000


STILL_ASKING = 0.35                              # for so long after a task began what they press is still how they asked for it


def pressed_since(when: float, hwnds=None) -> bool:
    """Has the person clicked or pressed a key since then, where the system tells that from what we do ourselves? Or do they hold a
    button of the mouse down, whenever they pressed it? With `hwnds` only what may be found by an Undo in these windows counts; what is not
    known (0: a window that is not) does as well."""
    from .actions import person
    if hwnds is not None:
        if not person.works or person.holds():
            return True
        from .person import undo_of
        these, at = {undo_of(h) for h in hwnds}, dict(person.pressed)
        if 0 not in these and person.last <= max(at.values(), default=0.0):         # (else it was in nobody knows which)
            return any(t > when for where, t in at.items() if where == 0 or where in these)
    return person.last > when or person.holds()


def dragging() -> bool:
    """Do they hold a button of the mouse down, to drag something or to select? A click of ours would end that where we click."""
    from .actions import person
    return person.holds()


def scrolled_since(when: float, hwnd: int) -> bool:
    """Have they turned the wheel over that window since then? What was seen in it lies somewhere else now."""
    from .actions import person
    return person.turned.get(hwnd, 0.0) > when


def saw_click(x: int, y: int) -> bool:
    """Has the program there dealt with a click of ours, up to the button going up? Some look only when they get to it whether the pointer is on
    the control. Yes, too, where that cannot be told."""
    from . import perception as P
    hwnd = user32.WindowFromPoint(wintypes.POINT(x, y)) or 0
    thread = kernel32.OpenThread(0x800, False, user32.GetWindowThreadProcessId(hwnd, None))          # may be asked what it does, and nothing else
    if not thread:
        return True
    try:
        # That it answers does not say so: what is sent comes before what was posted, and that before mouse and keys. A program at work on a
        # hundred posted messages answered every time. But when its thread sleeps right after that, nothing was left for it to do.
        if not P.Perception.answers(hwnd, 0.005):
            return False
        about = ctypes.create_string_buffer(80)    # SYSTEM_THREAD_INFORMATION. It waits (5), and that in MsgWaitForMultipleObjects (6) or GetMessage (13)
        for _ in range(3):
            if ntdll.NtQueryInformationThread(thread, 40, about, 80, None) or struct.unpack_from("<II", about, 68) in ((5, 6), (5, 13)):
                return True
            time.sleep(0.001)
        return False                               # (nor does one that never rests, like a game)
    finally:
        kernel32.CloseHandle(thread)


def at_work(on: bool) -> None:
    """A task begins or has ended. From the first one on it is noted when the person uses mouse and keyboard, and after it too: what they
    change by hand before they say "回退" is not to go with what we did."""
    from .actions import person
    if on:
        person.listen()


WHOLE_SCREEN = True                              # may the model be shown all of the screen, when it asks for it or no window is in front?


WORK: str | None = None                          # where Codex works, which it tells along with every conversation. None: beside our own data


def outgoing(text: str, pictures=(), mime: str = "") -> str:
    """Every text and picture for the model passes here last. What is returned is sent."""
    return text


def may_tell(executor, names: list[str]) -> list[str]:
    """Of these names of files those that the model may hear, to say whether what goes is what was ordered. When one of those that
    go is not among them, the person is asked instead."""
    return names


# What asks for the person's yes, and what keys do, where that is more or other than on Windows
RISKS = ""                                       # names of controls that cannot be taken back, as a regular expression
STAKES = ""                                      # and the same in what the person asks for
DELETE_KEYS = ("delete", "shift+delete", "ctrl+d")          # in a list of files
ERASES = ("delete",)                             # keys that take away what is selected, in any program
EMPTIES: tuple[str, ...] = ()                    # keys that empty the bin
WHOLE_LISTS: tuple[int, ...] = ()                # kinds of control that have the keyboard for the row that is selected in them
MOVES = re.compile(r"(?!)")                      # more names in the menus of a folder that move files or make new ones (see rollback._moves)
LAUNCHES: tuple[str, ...] = ()                   # more keys that open what is selected in a folder, so that another program may come up
SEND_KEYS: dict[str, str] = {}                   # program -> a key of its own that sends
CHATS: frozenset[str] = frozenset()              # more programs through which words reach other people
MAILS: frozenset[str] = frozenset()              # those of them in which Enter is a new line
BROWSERS: tuple[str, ...] = ()
ADDRESS = ""                                     # how another browser calls its address box
OPENERS: tuple[str, ...] = ()                    # keys that bring up a window of its own
SENDS_ANYWHERE: tuple[str, ...] = ()             # more keys that send, in whatever program lets one write to people
SENDS_APART = False                              # the Enter that sends does not go into a box with the text before it
QUIT = ""                                        # what ends a program, where that is another key than what closes its window


def brought_up(op: str, text: str, element, by: str, program: str, chat: bool) -> bool:
    """Can a window of another `program` be what this action in the program `by` has opened, or did it come by itself?"""
    return True


ORDERS = ""                                      # and more ways to order that something goes
BUNDLES = False                                  # is a program one file, that is uninstalled by deleting it?
_ASKS_IN = ("#32770", "OperationStatusWindow", "NUIDialog")   # boxes that ask something; the last is that of Office
_ACCEL = r"(?:\s*\(?&?[a-z]\)?)?"                 # "是(Y)"
_YES = re.compile(rf"(?:是|确[定认]|好的?|继续|仍然?继续|yes|ok|continue|confirm){_ACCEL}", re.I)
_NO = re.compile(rf"(?:否|不|no){_ACCEL}", re.I)
_DECLINES = re.compile(rf"(?:取消|返回|cancel|back){_ACCEL}", re.I)            # (关闭 is on the title bar of every box)
_LEAVE = re.compile(rf"(?:仍[要然]?|直接)?(?:退出|离开)|(?:exit|quit|leave)(?: anyway)?{_ACCEL}", re.I)
_FOR_GOOD = re.compile(r"(?=.*(?:删除|delete|remove))(?=.*(?:永久|彻底|(?:不能|无法|不可)(?:恢复|撤[销消]|还原)|permanent|cannot be (?:undone|recovered)))", re.I | re.S)
# "是否保存对 a.txt 的更改？": No loses them. "有未保存的更改，确定要退出吗？": there it is Yes
_SAVE_IT = re.compile(r"(?:是否|要不要|需要|想要?|要|先|吗)[^，,。？?]{0,30}(?<![未不已])(?<!没有)(?<!没)(?:保存|存储)(?!密码|[^，,。？?]{0,6}(?:密码|登录))|(?<![未不已])(?<!没有)(?<!没)(?:保存|存储)(?:对|更改|修改|改动)[^。]{0,60}[吗?？]|"
                      r"\bsave\b(?!.{0,12}password).{0,60}(?:changes|\?)", re.I | re.S)
_LOSES = re.compile(r"(?:未|没有?|不会?|无法)(?:被)?(?:保存|存储)(?![^，,。]{0,6}密码)|(?:更改|修改|改动|编辑|内容|草稿|进度)[^，,。]{0,12}(?:丢失|丢弃|放弃)|(?:放弃|丢弃|丢失)[^，,。]{0,8}(?:更改|修改|改动|编辑|内容|草稿|进度)|"
                    r"\bunsaved\b|\bnot (?:been |be )?saved\b|\bwithout saving\b|\b(?:changes|edits|work|progress|draft)\b.{0,40}\blost\b|\bdiscard\b", re.I | re.S)
_GOES_ON = re.compile(r"退出|关闭|离开|继续|放弃|丢弃|重新(?:加载|打开)|\b(?:exit|quit|close|leave|continue|discard|reload|sure)\b", re.I)
_REPLACES = re.compile(r"(?:已经?存在|已有同名|已包含同名|already (?:exists|contains)).*(?:替换|覆盖|replace|overwrite)|(?:替换|覆盖|replace|overwrite).*(?:已经?存在|已有的|already exists|existing)", re.I | re.S)
_UNINSTALL = re.compile(r"卸载|uninstall", re.I)
_CHANGES = re.compile(r"更改|修改|改动|\bchanges\b", re.I)


def box_in_front() -> tuple[int, int, int, int] | None:
    """Where the box is that asks something and is in front, in pixels: our own question must not lie over its words."""
    from . import perception as P
    hwnd = user32.GetForegroundWindow() or 0
    return P.window_rect(hwnd) if hwnd and P.window_class(hwnd) in _ASKS_IN else None


def _words_of(ex, hwnd: int) -> str:
    """What stands in a box that asks something, or "" when it is no such box."""
    from . import perception as P
    if P.window_class(hwnd) not in _ASKS_IN:
        return ""
    snap = ex.snap if ex.snap is not None and any(e.hwnd == hwnd for e in ex.snap.elements) else ex.per.snapshot()
    return " ".join([P.window_title(hwnd), *(e.name for e in snap.elements if e.hwnd == hwnd and e.kind in ("text", "item", "group", "edit", "document"))])[:1500]


def _pays(ex, hwnd: int, asks: str) -> bool:
    """Does one pay by going on in this box? `asks`: whether it asks about saving something. (A sheet of settings, with pages, has a sum or a word for paying in it by chance; so has a list.)"""
    from . import limits, perception as P
    from .hant import plain
    snap = ex.snap if ex.snap is not None and any(e.hwnd == hwnd for e in ex.snap.elements) else ex.per.snapshot()
    there = [e for e in snap.elements if e.hwnd == hwnd]
    says = " ".join([P.window_title(hwnd), *(e.name for e in there if e.kind in ("text", "group", "edit", "document"))])[:1500]
    declines = any(e.kind == "button" and (_NO.fullmatch(plain(e.name.strip())) or _DECLINES.fullmatch(plain(e.name.strip()))) for e in there)
    return not any(e.kind == "tab" for e in there) and (not asks or limits.priced(says)) and limits.takes_money(says, declines)


def really(ex, hwnd: int, name: str, risk: str) -> str:
    """What comes of pressing this, where its name alone does not say it: "是" in a box that says the file is gone for good or will be
    replaced, or that one pays, "否" in one that asks whether to save, "是" in one that warns of what is not saved. `risk`: what its name says."""
    from . import limits
    from .hant import plain
    yes, no, leaves = (r.fullmatch(plain(name.strip())) for r in (_YES, _NO, _LEAVE))
    if limits.for_good(name, "永久删除"):              # it is called "删除", which says less than the box: "此操作无法撤销"
        return "永久删除" if limits.for_good(name, _words_of(ex, hwnd)) else risk
    if risk or not (yes or no or leaves):
        return risk
    says = plain(_words_of(ex, hwnd))
    offers = _SAVE_IT.search(says)
    if no:
        # (whether to replace an old file, under the title "Confirm Save As": who says No there loses nothing)
        return "不保存" if offers and (not _REPLACES.search(says) or _CHANGES.search(says)) else ""
    if not offers and _LOSES.search(says) and _GOES_ON.search(says):
        return "不保存"
    if yes and _FOR_GOOD.search(says) and not _UNINSTALL.search(says):
        return "永久删除"
    if yes and _REPLACES.search(says):
        return "覆盖已有的文件"
    return "付款" if yes and says and _pays(ex, hwnd, offers) else ""


def belongs_to(hwnd: int) -> int:
    """The window that a box was brought up by, or the window itself."""
    return user32.GetAncestor(hwnd, 3) or hwnd


def answer_to(ex, hwnd: int, key: str):
    """The button of a box that asks something which this key presses, as `by_key` has it, or None where it cannot be told."""
    from . import perception as P
    letter = re.fullmatch(r"(?:alt\+)?([a-z])", key)
    if not letter and key not in ("enter", "space") or P.window_class(hwnd) not in _ASKS_IN or ex.snap is None:
        return None
    there = [e for e in ex.snap.elements if e.hwnd == hwnd and e.kind == "button"]
    if letter:
        mark, says = re.compile(rf"\(&?{letter[1]}\)", re.I), {"y": _YES, "n": _NO}.get(letter[1])
        return next((e for e in there if mark.search(e.name)), None) or next((e for e in there if says and says.fullmatch(e.name.strip())), None)
    if ex.per.focused_type() == 50000:
        return next((e for e in there if e.name == ex.per.focused_name()), None)
    return next((e for e in there if _YES.fullmatch(e.name.strip())), None)


def by_key(ex, hwnd: int, key: str) -> str:
    """What this key does in a box that asks something, where that is worth a question. Enter and Space press the button that has the
    keyboard, a letter (with Alt or without) the one that has it in brackets: "不保存(N)"."""
    from . import limits, perception as P
    letter = re.fullmatch(r"(?:alt\+)?([a-z])", key)
    if not letter and key not in ("enter", "space") or P.window_class(hwnd) not in _ASKS_IN:
        return ""
    if letter:
        if ex.per.focused_type() == 50004 and "+" not in key:
            return ""                              # it is written into a box
        snap = ex.snap if ex.snap is not None and any(e.hwnd == hwnd for e in ex.snap.elements) else ex.per.snapshot()
        mark = re.compile(rf"\(&?{letter[1]}\)", re.I)
        name = next((e.name for e in snap.elements if e.hwnd == hwnd and e.kind == "button" and mark.search(e.name)), {"y": "是", "n": "否"}.get(letter[1], ""))
    else:
        name = ex.per.focused_name() if ex.per.focused_type() == 50000 else "是"
    return really(ex, hwnd, name or "", name if name and limits.serious(name) else "")


def is_console(process: str) -> bool:
    """A command line that cannot be told by the kind of its window."""
    return False


def pointed(hwnd: int, title: str) -> str:
    """What the model is told of another window that the person points at, or ""."""
    return named(hwnd, title)


def overwrites(element) -> str:
    """What this button does away with, where its name alone does not say so, or ""."""
    return ""


def there_now() -> set[int]:
    """Every window there is at this moment, also those that belong to another one (boxes, panels) and those out of sight. For Executor._theirs."""
    return set()


def given_up(ex, what: str) -> None:
    """The person has said no to `what`, and nothing was pressed (not after a "stop", nor when they said something else instead). The box that led to
    the question may be closed again, and one under it, but only what this task has opened: nothing that is in ex._theirs."""


def shown(text: str) -> str:
    """A sentence for the person that speaks of the system, in the words of this one."""
    return text


def not_allowed() -> str:
    """What the person has to allow before anything can be done, as they are told, or ""."""
    return ""


def no_look(snapshot) -> bool:
    """Was the program too busy to be looked at? Then what is not in it has not gone."""
    return False


def untold(hwnd: int) -> bool:
    """Has this window never yet said what it is called? Then its first title is no news."""
    return False


def keys_only(process: str) -> bool:
    """A command line, whose text is no document that somebody writes."""
    return False


def said_keys(combo: str, process: str) -> str:
    """Keys as somebody said them, in the app's words."""
    return combo


def same_folder(hwnd: int, path: str) -> bool:
    """Does this window show that folder, whatever it is called on screen?"""
    return False


def opened(executor, name: str) -> None:
    """A program was started and is in front."""


def selected(executor, hwnd: int) -> list[str]:
    """What is selected in a list of files, where a look does not tell."""
    return []


def listed(executor, hwnd: int) -> list[str]:
    """What lies in a list of files, also what the model is not told of: to know whether they are asked, and only for that."""
    return [e.name for e in executor.snap.elements if e.hwnd == hwnd and e.kind in ("item", "row") and not e.zone] if executor.snap else []


# What the model hears of windows
def showing(hwnd: int) -> None:
    """It is about to be shown this one."""


def named(hwnd: int, title: str) -> str:
    """What a window is called in a report."""
    return title


def again(text: str) -> str:
    """An earlier message, before it goes out once more as a part of another one."""
    return text


def for_good(op: str, text: str, program: str) -> bool:
    """A command whose work no Undo gets back: a file that did not go to the bin. (Undo then takes back what was done before that.)"""
    return op == "key" and text == "shift+delete" and program.lower() == "explorer.exe"


undo_reach = None                                # undo_reach(last request, began, over, window in front) -> how far a bare "撤销" goes, where Undo knows smaller steps


stranger = None                                  # stranger(snapshot) -> what is shown of a window that is none of the task's


save_as = None                                   # save_as(executor, path, window) -> Outcome, where the dialog works differently
