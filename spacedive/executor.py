"""Everything that touches the screen: one command in, one `Outcome` out.

`agent.py` decides what is to be done and `Executor.run` does it. The executor never asks a model anything,
and knows the conversation only through `Control`. It lives on the agent's thread, which owns the UI
Automation objects.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, replace
from typing import Callable, Sequence

from . import effects, folders, skills, system, targets
from . import perception as P
from .actions import DIRECT, Input, Launcher, parse_combo
from .commands import CLICKS, ENDS, Command
from .config import Config
from .fastpath import BROWSERS
from .phrases import describe
from .rollback import CHAT_APPS, MAIL_APPS, SHEETS, is_search_box, undoable
from .system import user32


RISKY = re.compile(
    r"发送|发布|发表|提交|删除|移除|清空|卸载|格式化|支付|付款|购买|下单|转账|确认订单|永久|"
    r"\b(send|post|publish|submit|delete|remove|erase|uninstall|format|pay|buy|purchase|order|transfer|"
    r"empty|discard|sign out|log out)\b" + (f"|{system.RISKS}" if system.RISKS else ""), re.I)
_SEND = re.compile(r"发送|发布|提交|确认回复|\b(?:send|submit|publish|post)\b",re.I)
_SEND_KEYS = ("enter", "ctrl+enter", "alt+s", *system.SENDS_ANYWHERE)
_ERASING = re.compile(r"删|清|移除|抹|扔|丢|倒|卸载|永久|格式化|delete|remove|erase|empty|discard|trash|uninstall|format", re.I)
_EMPTIES = ("清倒废纸篓", "倾倒废纸篓", "清空废纸篓", "empty trash", "empty bin")         # the same question by the key and by the button
_CARET = 60                                      # so much of the text before the caret tells where in a document one is
_PHOTO_APPS = {"photos.exe", "microsoft.photos.exe"}          # Delete there is for the picture that is shown, whatever has the keyboard
_ITEMS = (50007, 50024, 50029)            # a row, a tree item, a line of a table: Delete does away with what it stands for
_DECKS = {"powerpnt.exe", "wpp.exe"}
_TAKES_BACK = SHEETS | _DECKS             # there it is a part of editing, and Undo brings it back
# In a folder and on the desktop, only these bring up another program. (Enter also ends the writing of a name.)
_LAUNCHES = re.compile(r"(?:ctrl\+)?enter|alt\+(?:tab|esc)|(?:(?:ctrl|shift|alt)\+)*win(?:\+.+)?|ctrl\+(?:shift\+)?alt\+.+|ctrl\+shift\+esc|printscreen")
_FOLDERS = ("CabinetWClass", "Progman", "WorkerW")
_FONT = {name: (what, key) for what, key, *names in (("bold", "ctrl+b", "bold", "加粗", "粗体"), ("italic", "ctrl+i", "italic", "倾斜", "斜体"),
                                                     ("underline", "ctrl+u", "underline", "下划线")) for name in names}
_DIALOG = "#32770"                        # to open and to save with: its list is one of files, whatever program it belongs to
_PUSHES = (50000, 50031, 50005)           # a button, one in two parts, a link: Enter and Space press it
# sites on which Enter in the box sends what is in it to a person
_CHAT_SITE = re.compile(r"WhatsApp|Telegram|Discord|Slack|Messenger|Instagram|Microsoft Teams|LinkedIn|微信|企业微信|\bQQ\b|飞书|钉钉|私信|聊天|"
                        r"\bchats?\b|direct message", re.I)
_SAVING = re.compile(r"^key (?:ctrl\+(?:shift\+)?s|f12)$|^saveas\b|保存|另存|导出|\b(?:save|export)\b", re.I)
_CHOICE = re.compile(r"[是否好]|确定|取消|跳过|重试|替换.*|覆盖|不保存|ok|yes|no|cancel|skip|retry|replace.*|overwrite|dontsave")
_LIST_THINGS = (50007, 50024, 50019)      # a row, a tree item, a tab: Enter opens it
_BIN = re.compile(r"回收站|垃圾桶|废纸篓|recycle bin|trash", re.I)
# Keys that move about or edit where the keyboard is: after them it is still in the same box
_STAYS = re.compile(r"(?:(?:ctrl|shift|ctrl\+shift)\+)?(?:home|end|left|right|up|down|pageup|pagedown|backspace|delete)|ctrl\+[acsvxyz]")
_EXT = re.compile(r"\.\w{1,5}$")
# Keys that only move about or read: whether they worked shows in what comes after them
_QUIET_KEYS = re.compile(r"(?:(?:ctrl|shift)\+)*(?:up|down|left|right|home|end|pageup|pagedown)|(?:shift\+)?tab|ctrl\+[acx]|"
                         r"volumeup|volumedown|mute|playpause")
# Keys that are pressed for what opens, closes or goes away. When nothing at all changes they have not worked
_LOUD_KEYS = re.compile(r"enter|(?:shift\+)?delete|f12|win(?:\+[deirx])?|alt\+(?:f4|tab|left|right|up)|ctrl\+[noptw]|ctrl\+shift\+[nst]")
_BY_PLACE = ("tap", "dtap", "rtap", "swipe")       # on what is only in the picture, like the canvas in Paint
# An editor that keeps its text to itself until it is told that somebody uses a screen reader: VS Code
_SHUT = re.compile(r"editor is not accessible|(?:无法访问|不可访问|無法存取).{0,8}(?:编辑器|編輯器)|(?:编辑器|編輯器).{0,8}(?:无法访问|不可访问|無法存取)", re.I)
# A title that is only an address: "zh.wikipedia.org/wiki/... - Google Chrome"
_BARE_ADDRESS = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:/\S*)? - ")
# Keys whose whole point is that something opens: what comes up is what the plan is waiting for
_OPENERS = re.compile(r"win(?:\+(?:[aeiqrsvx]|shift\+s))?|ctrl\+(?:[fhnop]|shift\+[ns])|f12|apps|shift\+f10|alt(?:\+(?:tab|space|down))?")
_DESKTOP = ("Progman", "WorkerW", "Shell_TrayWnd")
_CONSOLES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "mintty")      # there ctrl+c stops what is running
# What is pressed for a window of its own: before that is there, nothing of the old one is meant any more
_PROMISES = re.compile(r"(?:\.\.\.|…)$|^(?:另存为|打开|导出|打印|页面设置|save (?:a copy )?as|open|export|print|page setup)", re.I)
_MORE = re.compile(r"^(?:更多|展开|显示|加载|more|show|expand|load)", re.I)
_PROMISING_KEYS = ("ctrl+o", "ctrl+p", "ctrl+shift+s", "f12")
# Programs that start others, and those that show a window on behalf of another one. Everywhere else, what comes to the
# front from another program did so by itself
_STARTERS = {"explorer.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "systemsettings.exe",
             "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe"}
_HELPERS = {"explorer.exe", "rundll32.exe", "dllhost.exe", "openwith.exe", "pickerhost.exe", "control.exe", "mmc.exe", "systemsettings.exe",
            "applicationframehost.exe", *(b + ".exe" for b in BROWSERS)}
_ADDRESS = re.compile(r"地址|搜索或输入|输入网址|address|search (?:with|or enter)" + (f"|{system.ADDRESS}" if system.ADDRESS else ""), re.I)
_URL = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?::\d+)?/\S*")
_is_address = lambda e: e.kind in ("edit", "combo") and bool(_ADDRESS.search(e.name)) or bool(_URL.fullmatch(e.name))  # noqa: E731    (a tab is called that while it loads)
_BLANKS = {"Excel": ("空白工作簿", "Blank workbook"), "Word": ("空白文档", "Blank document"),
           "PowerPoint": ("空白演示文稿", "Blank Presentation")}
_OFFICE = re.compile(r" - (?:Excel|Word|PowerPoint)(?:\s*[(（].*)?$")
UNNAMED = "the document still has no name, and nothing shows that it was saved"
_NEW_DOC = re.compile(r"(?:Book|Document|Presentation|工作簿|文档|演示文稿)\s?\d+\s+(?![\w.\s])", re.I)      # not "Book 2 Notes.docx - Word"
_CHANGES = {*CLICKS, "turn", "drag", "tap", "dtap", "rtap", "swipe", "type", "key", "keys", "scroll", "saveas", "folders", "minimize", "maximize"}
_SETTLES = {"open", "switch", "blank"}          # these wait for the window themselves
_WHY = {"gone": "stale", "renamed": "stale", "hidden": "stale", "covered": "stale", "silent": "unknown", "unreadable": "unknown",
        "cut": "failed"}                        # what stood in the way of an action (Effect.why), as a status
# keys a person might press; mouse buttons included, our own injections are filtered by time
_WATCH = [0x01, 0x02, 0x04] + list(range(0x08, 0x5E)) + list(range(0x60, 0x88)) + list(range(0xBA, 0xE0))

STATUSES = (
    "ok",
    "done", "fail", "ask",      # the planner ended the task; its text is in `note`
    "missing", "ambiguous",     # nothing, or more than one thing, fits the name
    "unproved",                 # sent, but nothing on screen shows that it worked: never repeat it blindly
    "stale",                    # look again: the world changed, or the command asked for a look
    "refused",                  # it needed the person's yes and did not get it, or this task forbids it
    "failed",
    "unknown",                  # cannot be read, or nobody carries it out
    "stopped", "preempted")


@dataclass(frozen=True)
class Outcome:
    status: str
    note: str = ""              # one sentence for the planner
    candidates: tuple = ()
    effect: object = None

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"no such status: {self.status}")

    @property
    def ok(self) -> bool:
        return self.status == "ok"


OK = Outcome("ok")
STOPPED = Outcome("stopped")


class Control:
    """The conversation as the executor sees it. Other threads raise the flags at any moment; the calls are
    the agent's. Without them nobody agrees to anything and nobody is speaking."""

    def __init__(self, emit: Callable[[dict], None],
                 ask: Callable[..., bool] = lambda text, rect=None: False,
                 settings: Callable[[Command], Outcome] = lambda c: Outcome("unknown"),
                 speaking_since: Callable[[], float | None] = lambda: None) -> None:
        self.emit = emit
        self.ask = ask                         # ask(text, rect=None): the person's yes, for something on screen at `rect`
        self.settings = settings               # carries out `set`, `preset`, `record`
        self.told = ""                         # the question that is open, as a model may hear of it where it names more than that
        self.speaking_since = speaking_since   # when the sentence began that is not understood yet, else None
        self.state = "starting"                # listening | working | paused | confirm
        self.stop = threading.Event()          # drop the task now
        self.quit = threading.Event()          # the app is closing
        self.hold = threading.Event()          # "等一下": pause where we are until told to go on
        self.resume = threading.Event()        # "继续"
        self.preempt = False                   # a correction came in: drop the commands in flight and listen to it
        self.in_pause = False                  # the executor is standing still, waiting for `resume`
        self._gate = threading.Lock()          # "wait" and "go on" come from other threads, sometimes in the same moment

    def set_state(self, s: str) -> None:
        if s != self.state:
            self.state = s
            self.emit({"type": "state", "state": s})

    def stand_still(self, asked: bool) -> bool:
        """The executor begins to wait. False when the "wait" it is about has been taken back by now."""
        with self._gate:
            if asked and not self.hold.is_set():
                return False
            self.in_pause = True
            self.hold.clear()
            self.resume.clear()
            return True

    def go_on(self) -> bool:
        """"Go on", from any thread. True when the executor stood still, and wakes up now."""
        with self._gate:
            self.hold.clear()
            self.resume.set()
            return self.in_pause


class Executor:
    def __init__(self, cfg: Config, emit: Callable[[dict], None], per: P.Perception | None, inp: Input,
                 launcher: Launcher, control: Control) -> None:
        self.cfg = cfg
        self.emit = emit
        self.per = per                     # the agent sets it once its thread runs: that thread has to make it
        self.input = inp
        self.launcher = launcher
        self.control = control
        self.snap: P.Snapshot | None = None       # the latest look; the agent may put a lighter one in its place
        self._seen: P.Snapshot | None = None       # the latest one that was taken here, until something is done
        self.view: dict | None = None      # geometry of the last picture shown to the model
        self.pictured: tuple[int, tuple, dict] | None = None      # the window in front in it, where that was, and the same geometry
        self.last_at: list[int] | None = None      # the spot on screen it acted on last
        self._renaming = False             # F2 was pressed on a file: what is typed next is its new name
        self._all = 0                      # the window in which Ctrl+A was pressed, and nothing after it
        self.apply_speed()
        self._at_hold: tuple | None = None         # where the keyboard was when somebody said "wait" while a model was writing
        self.begin()

    def apply_speed(self) -> None:
        self.glide, self.pause, self.input.typing_delay, self.glide_next = self.cfg.speeds
        self.input.chunk = 1 if self.cfg.action_speed == "deliberate" else 24

    # ------------------------------------------------------------------ one task
    def begin(self, guide_only: bool = False, draft_only: bool = False, risk: str = "") -> None:
        """A new task. `risk` is the word in the request that makes a blind click or Enter worth a question."""
        self.guide_only, self.draft_only, self.risk = guide_only, draft_only, risk
        self._renaming, self._all = False, 0
        self.journal: list[tuple[str, str, str]] = []      # commands that changed something: (op, text or name, program)
        self.places: list[int] = []        # the windows in which Undo would find something of it
        self.caret: tuple[int, str | None] = (0, None)     # the document it wrote in first, and what stood before the caret then
        self._returned = 0                 # the window that was gone back to, and just looked at
        self.clock = {"model": 0.0, "exec": 0.0, "settle": 0.0, "snap": 0.0}   # where its time went; the planner adds its own
        self.first_action_ms: float | None = None
        self.progress = ""                 # "3/8" while a list of the same step is being worked through
        self.dirty = False                 # something was done since the look this reply was written on
        self.settled = False               # nothing has acted since the last wait for the screen
        self.want_see = False              # the next look has to include all text on the screen
        self.fg_mark = 0                   # window in front right after our last action
        self.nav: tuple[int, str] | None = None    # a browser window that was just sent somewhere, and its old title
        self._typed, self._typed_in = "", 0        # what this task typed last, and into which window
        self._t0, self._began = time.perf_counter(), time.time()
        self._acted_at, self._linger = 0.0, 0.0    # when it last did something, and how long after that a window may still come up
        self._unsure = False                       # nothing on screen proves that it worked
        self._opened = 0                           # the window that came up in answer to it
        self._due = ""                             # what was pressed to open a window that has not come up yet
        self._nameless = 0                         # a document without a name was told to save itself
        self._pressed: P.Element | None = None     # the last action was a click on this
        self._sent = False                         # the last action was a key that sends what stands in the box
        self.sent = False                          # something this task did has reached other people
        self._in_box = False                       # a text box was used last: what hangs off the window are its suggestions
        self._shown = (0, 0)
        self._used = ""
        self._granted = self._covered = None       # a yes just given, for the question that the program puts after it: (what its button may be called, that window)
        self._doing = ("", "", 0)                  # the command that is being carried out, and the window that was in front then
        self._mine: set[int] = set()               # the windows this task was in
        self.excused = 0.0                         # what the person pressed up to then was forgiven: they told us to go on
        self.invited = False                       # and that was said in the window that is in front
        self.new_batch()
        self.grace()

    def new_batch(self) -> None:
        """A new reply, written with the present screen in view: what the last one led up to is over."""
        self.approved = self.dirty = False
        self._agreed = ("", "")            # what they said yes to: the question, and the control it was about
        self._prev_op = ""                 # the command before this one in the same reply
        self.doubt = ""                    # a paste that showed nothing: `done` needs more than that
        self.base: P.Snapshot | None = None        # the look it was written on; see _planned_on
        self._known: set[int] = set()      # windows it knows about: that one, and those opened or named since
        self._menus: set[int] = set()      # the same for menus and other popups
        self._were: set[int] = set()       # all windows that were there when it began
        self._led = self._left = False     # it did something that may take the keyboard elsewhere; it pressed Escape or closed a window

    def look(self) -> P.Snapshot:
        t0 = time.perf_counter()
        self._saw(self.per.snapshot())
        self.clock["snap"] += time.perf_counter() - t0
        return self.snap

    def _saw(self, snap: P.Snapshot) -> None:
        self.snap = self._seen = snap

    @property
    def _before(self) -> P.Snapshot | None:
        """The latest look, when nothing was done since: what is different by now changes by itself."""
        return self._seen if self._seen is self.snap else None

    def changes_since(self, before: P.Snapshot) -> targets.Diff:
        return targets.diff(before, self.snap)

    # ------------------------------------------------------------------ taking a task back
    def listed(self) -> tuple[str, int, str]:
        """What the window lists now, to compare with when this task has to be taken back."""
        return self._blob(self.snap), self._items(self.snap), self.snap.process.lower() if self.snap else ""

    def return_to(self, hwnd: int) -> bool:
        """Back to the window an earlier task was done in. False when it is not to be had: then nothing may be pressed,
        because Undo would take back somebody's work in another one."""
        t0 = time.perf_counter()
        there = bool(hwnd) and bool(user32.IsWindow(hwnd)) and P.window_pid(hwnd) != self.per.self_pid and self._front(hwnd)
        if there:
            self.input.focus_document(hwnd)
            self.settle(0.6)
            if P.window_class(hwnd) in _FOLDERS and self.per.focused_type() == effects.EDIT and not is_search_box(self.per.focused_name()):
                self.input.combo("esc")            # a name box left open by a task that was stopped: it would take the Ctrl+Z for itself
                self.settle(0.6)
            self.look()
            self._returned = hwnd                  # `undo` need not look again
        self.emit({"type": "log", "text": f"rollback: window {P.process_name(P.window_pid(hwnd)) if there else 'gone'}, "
                                          f"ready in {time.perf_counter() - t0:.1f}s, {len(self.snap.elements) if self.snap else 0} elements"})
        return there

    @staticmethod
    def _blob(snap) -> str:
        """Everything a window lists, as one piece of text (for "is this still on the screen")."""
        return " ".join(f"{e.name} {e.value or ''}" for e in snap.elements if not e.zone) if snap else ""

    @staticmethod
    def _items(snap) -> int:
        return sum(1 for e in snap.elements if e.kind == "item" and not e.zone) if snap else 0

    def undo(self, h: dict, times: int | None) -> str:
        """Take a task back by pressing Undo in the window in front, and looking. `times` is how many changes it made;
        None when the commands do not tell, then it goes on until what was typed is gone from where it was typed (the same
        words may stand elsewhere, in a list of searches say) and the window lists no more items (slides, rows) than before.
        A document that lists no text is asked what stands before the caret instead: the same as before the task.
        "done", "unclear" (pressed, but nothing shows that it worked), "stopped", or "" when it takes a model to judge:
        nothing was pressed then. `h["pressed"]` is how often it was when somebody stopped it: next time that is not done again."""
        pre_blob, pre_items, pre_proc = h.get("pre") or ("", 0, "")
        # one character stands in many words: it has to be there by itself
        among = lambda t, s: t in s if len(t) > 1 else re.search(rf"(?<!\w){re.escape(t)}(?!\w)", s) is not None  # noqa: E731
        hwnd = self._front_window()
        first = self.snap if self.snap and self.snap.hwnd == hwnd and self._returned == hwnd else self.look()
        self._returned = 0
        sheet = (first.process or "").lower() in SHEETS         # there a formula shows its result, a number or a date the format of its cell
        tokens = [t for t in h.get("tokens") or [] if not among(t, pre_blob) and not (sheet and t.startswith("="))]
        there = lambda t, s: among(t, s[0]) or sheet and effects.shows(s[1], t)  # noqa: E731
        texts = lambda snap: {e.key or (e.kind, e.auto, e.path): (f"{e.name} {e.value or ''}", e.value or "") for e in snap.elements if not e.zone}  # noqa: E731
        holds = {k: s for k, s in texts(first).items() if any(there(t, s) for t in tokens)}
        pressed = h.get("pressed", 0)
        if h.get("held") and not holds and not (first.partial or first.stale) and (times is None or pressed >= times):
            return "done"                          # it could be seen, and is gone: they stopped it when it was through already
        if times is not None:
            times -= pressed
            if times <= 0:                         # as often as there were changes: once more would take back what was there before
                h["over"] = True
                return "unclear"
        if (times is None or tokens) and not holds:        # what it wrote is nowhere to be seen: Undo might take back something else
            return self._undo_writing(h, tokens, hwnd)
        rows = pre_items if first.process and first.process.lower() == pre_proc else 1 << 30

        def gone(snap: P.Snapshot) -> bool:
            if snap.partial or snap.stale:         # a window that does not answer shows nothing, and proves nothing
                return False
            now = texts(snap)
            return (all(any(there(t, s) and not there(t, now.get(k, ("", ""))) for k, s in holds.items())      # each from at least one place
                        for t in tokens if any(there(t, s) for s in holds.values())) and self._items(snap) <= rows)

        snap, idle, n, lost = first, 0, 0, 0
        folder = times is not None and P.window_class(hwnd) in _FOLDERS
        at = folders.place(hwnd) if folder else None
        # The disk is asked where it can be: the window may be late, and what looks lost then is pressed once more and takes
        # back something the person did before.
        names = lambda snap: folders.names(at) if at else sorted(e.name for e in snap.elements if e.kind == "item" and not e.zone)  # noqa: E731
        before = names(snap) if folder else None
        while n < (25 if times is None else times + lost) and idle < 2 and self._undo_once(n + 1, hwnd, still=not folder):
            n += 1
            if times is None:                      # else one look at the end is enough
                was, snap = snap, self.look()
                if gone(snap):
                    break
                idle = 0 if targets.diff(was, snap) else idle + 1       # it does nothing any more: what is left is not ours
            elif folder:
                # Explorer takes a file back in its own time, 0.1 to 0.4 s, and a Ctrl+Z that comes before that is lost: a
                # folder made at the moment of "stop" was left over. Another one only for what was lost, and is seen to be left.
                seen = self._until(lambda: names(snap if at else self.look()) != before, 2.0 if at else 1.2)
                self.settle(0.6)                   # (a name that is taken back goes, and then the old one comes)
                snap = self.look()
                now = names(snap)
                seen, before = seen or now != before, now      # (it may have come just now)
                lost += not seen and n <= times
                if n >= times and (gone(snap) or not seen and n > times):
                    break
        n = min(n, times) if times is not None else n
        if times is not None and n:
            snap = self.look()
            if snap.partial or snap.stale:
                self._sleep(0.4)
                snap = self.look()
        self.emit({"type": "log", "text": f"rollback: {n} undo"})
        if self._ended():
            h["pressed"], h["held"] = pressed + n, bool(holds)
            return "stopped"
        shown = not (snap.partial or snap.stale) and bool(targets.diff(first, snap))
        return "done" if (gone(snap) if holds else n == times and shown) else "unclear"

    def _undo_once(self, n: int, hwnd: int, still: bool = True) -> bool:
        out = self._interrupted()
        if out and out.status != "stale" or self._front_window() != hwnd:
            return False
        self.emit({"type": "action", "text": "key ctrl+z", "label": f"撤销 {n}", "progress": "", "at": self.window_top()})
        self._acting()
        self.input.combo("ctrl+z")
        self._acted()
        if still:
            self.settle(0.6)
        return True

    def _undo_writing(self, h: dict, tokens: list[str], hwnd: int) -> str:
        """The same in a document that tells what stands before the caret (Word lists its pages, but not what is on them).
        The caret has to be where the task left it, right behind what it typed last."""
        where, before = h.get("caret") or (0, None)
        writing = [(op, what) for op, what, _ in h["journal"] if op == "type" or op == "key" and what == "enter"]
        now = self.per.text_before_caret(_CARET) if where == hwnd and before is not None and tokens else None
        if now is not None and now == before and h.get("pressed"):
            return "done"                          # they stopped it when it was through already
        if not now or not now.rstrip().endswith(tokens[-1][-20:]) or now == before:
            return ""
        n = 0
        while now != before and n < len(writing) + 2 and self._undo_once(n + 1, hwnd):      # (a correction made by Word itself is a step too)
            n += 1
            now = self.per.text_before_caret(_CARET)
        self.emit({"type": "log", "text": f"rollback: {n} undo, by the caret"})
        self.dirty = True
        if self._ended():
            h["pressed"] = h.get("pressed", 0) + n
            return "stopped"
        return "done" if now == before else "unclear"

    # ------------------------------------------------------------------ finding things
    def windows(self) -> list[P.WindowInfo]:
        return P.list_windows(exclude_pid=self.per.self_pid)

    def find_element(self, name: str) -> int | None:
        if not self.snap:
            return None
        e = self.snap.find(name)
        if e is None and self.snap.last_match.why == "missing" and not self.snap.screen_read and thin(self.snap):
            self.per.add_screen_text(self.snap, region=self.snap.rect)       # words in other windows are not meant
            e = self.snap.find(name)
        return e.id if e else None

    def find_item(self, name: str) -> int | None:
        """A file or folder in the list in front, by the name a person would say: with or without
        its extension. Only an unambiguous match counts."""
        if not self.snap:
            return None
        q = name.strip().strip("\"'“”「」").casefold()
        if not q:
            return None
        rows = [e for e in self.snap.elements if not e.zone and e.kind in ("item", "row")]
        exact = [e for e in rows if e.name.casefold() == q]
        if len(exact) == 1:
            return exact[0].id
        stems = [e for e in rows if e.name.casefold().rsplit(".", 1)[0] == q]
        return stems[0].id if len(stems) == 1 and not exact else None

    def is_app(self, name: str) -> bool:
        L = self.launcher
        n = L.canonical(name)
        return bool(L.is_url(name) or L.site(name) or L.is_uri(name) or os.path.exists(name) or n in DIRECT or L.find_app(name)
                    or L.find_window(name, self.windows()))

    def is_window(self, name: str) -> bool:
        return self.launcher.find_window(name, self.windows()) is not None

    def closing(self, name: str) -> str:
        """The keys that close what is called this: a page has its tab, everything else its window. "" when nothing or more than
        one thing is called just that."""
        w = self.launcher.find_window(name, self.windows(), strict=True)
        if w is None:
            return ""
        program = w.process.lower().removesuffix(".exe") not in BROWSERS or self.launcher.find_window(name, [replace(w, title="")])
        return "alt+f4" if program else "ctrl+w"

    def _to_screen(self, x: float, y: float) -> tuple[int, int] | None:
        v = self.view
        if not v:
            return None
        fx, fy = x / v["w"], y / v["h"]
        if not (-0.02 <= fx <= 1.02 and -0.02 <= fy <= 1.02):
            return None
        fx, fy = min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)
        return int(v["left"] + fx * (v["win_w"] - 1)), int(v["top"] + fy * (v["win_h"] - 1))

    # ------------------------------------------------------------------ the person always wins
    def grace(self) -> None:
        """The person's hand may still be on the mouse for a moment: that is not taking over."""
        self._task_started = time.monotonic()
        self.pictured, self.touched_at = None, []
        self.baseline()

    def go_on(self) -> None:
        """They said "go on" before we had come to stand still: what they did until now was no taking over."""
        self.excused, self.invited = time.monotonic(), True
        self.baseline()

    def baseline(self) -> None:
        """Where the pointer is now is where it belongs."""
        self._cursor_ref, self._ref_at = self.input.cursor(), time.monotonic()

    def user_touched(self) -> bool:
        """Has the person the mouse in the hand, or a key pressed? Asked by the task between two commands, and by another
        thread while a model is waited for."""
        if not self.input.hand.acquire(blocking=False):
            return False                           # our own hand is in the middle of something
        try:
            return self._touched()
        finally:
            self.input.hand.release()

    def _touched(self) -> bool:
        now = time.monotonic()
        if now - self._task_started < 0.35:
            self.baseline()
            return False
        x, y = self.input.cursor()
        # Where we left it last is where it belongs. (It was read anew after every action. So a hand that came to the mouse
        # while something was typed or clicked was forgotten, and the work went on under it.)
        if self.input.left_at and self.input.last_mouse >= self._ref_at:
            self._cursor_ref = min(self.input.left_at or ((x, y),), key=lambda p: abs(x - p[0]) + abs(y - p[1]))
        if self._away_from(x, y):
            # Anywhere else it was moved by the person, and then it still is a moment later. Seen: 8 ms after our own click
            # it was read somewhere else, nobody had touched the mouse, and the whole task stood still for good.
            time.sleep(0.02)
            x, y = self.input.cursor()
            if self._away_from(x, y):
                self.touched_at = [*self._cursor_ref, x, y]
                return True
        if now - self.input.last_inject < 0.18:
            return system.pressed_since(max(self._task_started, self.excused) + 0.35)         # keys we pressed ourselves may still read as down
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in _WATCH)

    def _away_from(self, x: int, y: int) -> bool:
        return abs(x - self._cursor_ref[0]) + abs(y - self._cursor_ref[1]) > 16

    # ------------------------------------------------------------------ where things are on screen
    def _where(self) -> list[int] | None:
        """The spot a keyboard action applies to: the box with the keyboard, else the top of the window in front."""
        r = self.per.focus_rect()
        fg = user32.GetForegroundWindow() or 0
        if r and fg and 6 < r[2] - r[0] and r[3] - r[1] < 1200:
            l, t, rr, b = P.window_rect(fg)
            inside = l - 4 <= r[0] and r[2] <= rr + 4 and t - 4 <= r[1] and r[3] <= b + 4
            whole = (r[2] - r[0]) > 0.7 * (rr - l) and (r[3] - r[1]) > 0.5 * (b - t)
            if inside and not whole:               # a real box in the window in front, not the window itself
                return [r[0] + min(40, (r[2] - r[0]) // 2), (r[1] + r[3]) // 2]
        return self.window_top()

    def window_top(self) -> list[int] | None:
        """A spot on the window in front where words about that window can sit: by its title, towards
        the left, clear of the orb that lives at the top centre of the screen."""
        fg = user32.GetForegroundWindow() or 0
        if not fg or P.window_pid(fg) == self.per.self_pid:
            return None
        l, t, r, b = P.window_rect(fg)
        return [max(l, 0) + min(380, (r - l) // 4), max(t, 0) + 52] if r - l > 40 else None

    def _subject(self, text: str) -> dict:
        """What an answer is about: the control that shows the figure it quotes, else the window in front.
        The answer is then displayed next to it instead of somewhere unrelated."""
        tokens = set(re.findall(r"\d+[:：.]\d+|\d{3,}", re.sub(r"(?<=\d)[,\s](?=\d{3})", "", text)))
        best, score = None, 0
        if tokens and self.snap:
            for e in self.snap.elements:
                name = re.sub(r"(?<=\d)[,\u202f](?=\d{3})", "", e.name + " " + (e.value or ""))
                got = sum(len(t) for t in tokens if t in name)
                if got > score:
                    best, score = e, got
        if best is not None and score >= 3 and self.per.still_there(best):
            return {"rect": list(best.rect)}
        # no figure to point at: an answer about a window is most often about its list (files, results, rows)
        rows = [e for e in (self.snap.elements if self.snap else []) if not e.zone and e.kind in ("item", "row")]
        if len(rows) >= 2:
            body = [e for e in rows if e.rect[0] >= sorted(x.rect[0] for x in rows)[len(rows) // 2] - 4] or rows
            l, t = min(e.rect[0] for e in body), min(e.rect[1] for e in body)
            r, b = max(e.rect[2] for e in body), max(e.rect[3] for e in body)
            return {"rect": [l, t, min(r, l + 900), b]}
        top = self.window_top()
        return {"at": top} if top else {}

    def _alive(self) -> str:
        """'ok', 'stopped', 'preempted', or 'resumed' (the person took over for a while; look again)."""
        if self.control.stop.is_set():
            return "stopped"
        if self.control.preempt:
            return "preempted"
        # A new utterance may be a stop or a correction. Do not act while the
        # recognizer is still decoding it. Do not block the GUI or read-only answers.
        while (since := self.control.speaking_since()) is not None:
            if self.control.stop.wait(.02) or self.control.quit.is_set():
                return "stopped"
            if self.control.preempt:
                return "preempted"
            if time.monotonic() - since > 32:
                self.emit({"type": "say", "text": "语音还没有结束，已停止操作。"})
                return "stopped"
        if self.control.preempt:
            return "preempted"
        if self.control.stop.is_set():
            return "stopped"
        asked = self.control.hold.is_set()
        if not asked and not self.user_touched() or not self.control.stand_still(asked):
            return "ok"
        if self.control.state != "paused":         # (a spoken "wait" has already said so)
            self.emit({"type": "paused", "why": "asked" if asked else "user", "at": self.last_at, "moved": [] if asked else self.touched_at})
        was = asked and self._at_hold or self._here()      # as we leave it, or as it was when they said so: a model may have been writing
        self._at_hold = None
        self.control.set_state("paused")
        try:
            while not self.control.resume.wait(0.1):
                if self.control.stop.is_set() or self.control.quit.is_set():
                    return "stopped"
        finally:
            self.control.in_pause = False
        if self.control.stop.is_set():
            return "stopped"
        if self.control.preempt:
            return "preempted"
        self.grace()
        self.control.set_state("working")
        # The same window is in front, the same control has the keyboard and the caret is where it was when we
        # stopped (the person said "wait", or only moved the mouse): the next command is still the right one.
        # Anything else, and the screen has to be looked at again.
        return "ok" if self._here() == was and not self._in_our_bar() else "resumed"      # (from there it cannot be told where they have been)

    def mark_hold(self) -> None:
        """While a model is waited for, on the task's thread: from the moment somebody says "wait", what changes is their doing."""
        if not self.control.hold.is_set():
            self._at_hold = None
        elif self._at_hold is None:
            self._at_hold = self._here()

    def _here(self) -> tuple:
        """Where the next key would go: the window in front, what has the keyboard, and what stands before the caret."""
        return self.per.fingerprint(), self.per.text_before_caret(20) if self.per.focused_type() in (effects.EDIT, effects.DOCUMENT) else None

    # ------------------------------------------------------------------ waiting
    def _halted(self) -> bool:
        return self.control.stop.is_set() or self.control.preempt or self.control.hold.is_set()

    def _cut(self) -> bool:
        return self.control.stop.is_set() or self.control.preempt

    def _between(self) -> bool:
        """Before each piece of a long text: "wait" is heeded in the middle of a sentence, and after "go on" the rest
        follows, if the caret is still where it was."""
        if self.control.hold.is_set():
            at = self._caret()
            if self._alive() not in ("ok", "resumed") or self._caret() != at:
                return True
        return self._cut()

    def _caret(self) -> tuple:
        f = self.per.focus()
        return f.key if f is not None else None, self.per.text_before_caret(20)

    def _ended(self) -> Outcome | None:
        return STOPPED if self.control.stop.is_set() else Outcome("preempted") if self.control.preempt else None

    def _interrupted(self) -> Outcome | None:
        """Asked right before anything is done. None: go ahead."""
        alive = self._alive()
        if alive == "resumed":
            return Outcome("stale", "The user took over for a moment; the screen may have changed.")
        return None if alive == "ok" else Outcome(alive)

    def _until(self, met: Callable, secs: float, every: float = 0.1):
        """The first yes of `met()`, asked again whenever something changes on screen; its last answer when time is up.
        None when the task was stopped. The time somebody makes us stand still for does not count."""
        end = time.monotonic() + secs
        while True:
            seq = self.per.events.seq
            got = met()
            left = end - time.monotonic()
            if got or left <= 0:
                return got
            if self._halted():
                t = time.monotonic()
                if self._alive() not in ("ok", "resumed"):
                    return None
                end += time.monotonic() - t
            else:
                self.per.events.wait(seq, min(every, left), self._halted)

    def _sleep(self, secs: float) -> bool:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self.control.stop.is_set():
                return False
            time.sleep(min(0.03, max(0.0, end - time.monotonic())))
        return True

    def settle(self, limit: float = 1.4, still: float = 0.12, within: float = 0.0, enough: Callable | None = None) -> None:
        """Wait until what is in front has stopped changing; when it was sent to another page, until that is there, or until
        `enough()`: some pages answer in place and keep their name. `within`: no longer than that for the page."""
        t0 = time.perf_counter()
        if self.nav is not None:
            going, self.nav = self.nav, None
            hwnd, old = going
            address, since = "", 0.0

            def arrived() -> bool:
                nonlocal address, since
                now = P.window_title(hwnd)
                if not now or now == old or now.startswith(("新标签页", "New Tab", "无标题", "Untitled", "about:blank")):
                    return False
                if now != address and _BARE_ADDRESS.match(now):
                    address, since = now, time.monotonic()
                # an address: the page has not said yet what it is called, or it never will
                return now != address or time.monotonic() - since > 0.8

            most = 3.0 if self.cfg.action_speed == "fast" else 4.0
            got = self._until(lambda: arrived() or enough is not None and enough() and "enough", min(most, within or most))
            if got == "enough":
                self.nav = going                   # (it may still be on its way)
                self.clock["settle"] += time.perf_counter() - t0
                return
            if got:
                self._until(lambda: self.per.page_listed(hwnd), 2.5)          # it has its name well before anything of it is listed
        self.per.settle(still=still, cap=limit, stop=self._halted)
        self.settled = True
        self.clock["settle"] += time.perf_counter() - t0

    def _acting(self) -> None:
        """Right before something is sent."""
        self._acted_at, self._seen = time.monotonic(), None

    def _acted(self) -> None:
        if self.first_action_ms is None:
            self.first_action_ms = (time.perf_counter() - self._t0) * 1000

    def _glide_to(self, x: int, y: int, glide: float | None = None) -> bool:
        glide = self.glide if glide is None else glide
        self.emit({"type": "cursor", "x": x, "y": y, "ms": int(glide * 1000)})
        if self.cfg.pointer == "system":
            sx, sy = self.input.cursor()
            steps = max(1, int(glide / 0.012))
            for i in range(1, steps + 1):
                if self._halted():
                    return False
                t = i / steps
                t = t * t * (3 - 2 * t)
                self.input.move(int(sx + (x - sx) * t), int(sy + (y - sy) * t))
                time.sleep(0.012)
            return not self.control.stop.is_set()
        # our own pointer is only a picture: it may come a moment after the click it shows, unless they want to watch each step
        return self._sleep(glide) if self.cfg.action_speed == "deliberate" else True

    # ------------------------------------------------------------------ which windows the plan knows about
    def _planned_on(self, snap: P.Snapshot | None) -> None:
        """The look the commands that come now were written on."""
        self.base = snap
        hwnd = snap.hwnd if snap else self._front_window()
        if snap and snap.strange:                  # it was not shown: nothing in there can be meant
            hwnd = 0
        self._mine.add(hwnd)
        self._known = {hwnd, user32.GetWindow(hwnd, 4) or 0}      # 4: the window this dialog belongs to
        self._menus = set(self._shape()[1:])
        self._were = {w.hwnd for w in self.windows()}

    def _front_window(self) -> int:
        """The window in front; when that is our own panel, the one the plan was made on."""
        fg = user32.GetForegroundWindow() or 0
        return (self.base.hwnd if self.base else 0) if fg and P.window_pid(fg) == self.per.self_pid else fg

    def _in_our_bar(self) -> bool:
        """Requests, answers and a yes can be typed into it, and then it keeps the keyboard."""
        fg = user32.GetForegroundWindow() or 0
        return bool(fg) and P.window_pid(fg) == self.per.self_pid

    def _front(self, hwnd: int) -> bool:
        return bool(hwnd) and (user32.GetForegroundWindow() == hwnd or self.input.focus_window(hwnd))

    def _shape(self) -> tuple:
        """The window in front and the menus or popups hanging off it. A tooltip is no popup: it comes
        up over any button the pointer rests on and takes no keys (seen in Excel: the tip of the Bold
        button made the Ctrl+S after it look as if it were meant for a menu)."""
        fg = user32.GetForegroundWindow() or 0
        if not fg:
            return (0,)

        def menu_like(h: int) -> bool:
            if P.window_class(h) == "#32768":
                return True
            l, t, r, b = P.window_rect(h)
            return r - l >= 110 and b - t >= 80 and not self.per.is_tooltip(h)     # (smaller: a smart tag, a spin button)

        return (fg, *sorted(h for h in self.per.popups(fg) if menu_like(h)))

    def _reckon(self, hwnd: int = 0) -> None:
        """A command has named something in this window: it belongs to the plan from here on."""
        front, *menus = self._shape()
        self._known.add(hwnd or front)
        self._mine.add(hwnd or front)
        self._menus |= set(menus)
        self._linger, self._due = 0.0, ""

    def _belongs(self, hwnd: int, named: str | None = None) -> bool:
        """Is this window part of the plan: known to it, of the same program, called like what the command names or what
        was clicked, or brought up from another program by the last action? An updater that asks for a restart in just
        that moment is not."""
        owner = user32.GetWindow(hwnd, 4)
        if hwnd in self._known or owner and owner in self._known:
            return True
        program = lambda h: P.process_name(P.window_pid(h)).lower()  # noqa: E731
        ours, its = {program(h) for h in self._known if h}, program(hwnd)
        e, title = self._pressed, P.window_title(hwnd)
        if system.stranger and hwnd in self._mine:
            return True
        return (its in ours and not (system.stranger and self._apart(hwnd, its)) or any(n and targets.grade(n, title, cover=0.3) is not None for n in (named, e and e.name))
                or hwnd == self._opened and (bool(ours & _STARTERS) or its in _HELPERS or e is not None and e.zone == "taskbar"))

    def _apart(self, hwnd: int, program: str) -> bool:
        """Where windows are kept from the model one by one: is this another one of the program the task works in, which the task has not
        opened? One that was there before, the desktop, another page or conversation."""
        if hwnd == self._opened or P.window_class(hwnd) == "#32770":
            return False
        return hwnd in self._were or program.removesuffix(".exe") in BROWSERS or program in CHAT_APPS or P.window_class(hwnd) in _DESKTOP

    def _brought(self, hwnd: int) -> bool:
        """Can the command that is being carried out have opened this window?"""
        op, text, front = self._doing
        if P.window_pid(front) == self.per.self_pid and self.base:         # (the request was typed into our own bar)
            front = self.base.hwnd
        its, by = (P.process_name(P.window_pid(h)).lower() for h in (hwnd, front))
        return its == by or system.brought_up(op, text, self._pressed, by, its, its in CHAT_APPS)

    def uninvited(self, seen: P.Snapshot | None) -> bool:
        """Is what is in front none of the task's windows: it came up by itself, or the person went there without a word? `seen`: what
        the last reply was written on."""
        invited, self.invited = self.invited, False
        hwnd = self.snap.hwnd if self.snap else 0
        if not hwnd or invited or self.base is None and seen is None:
            return False
        if self.base is None:                      # nothing was done since: its first window may have given way to the next
            program = P.process_name(P.window_pid(hwnd)).lower()
            return seen.strange if seen.hwnd == hwnd else hwnd not in self._mine and (
                P.window_pid(hwnd) != P.window_pid(seen.hwnd) or program.removesuffix(".exe") in BROWSERS or program in CHAT_APPS)
        return not self._belongs(hwnd)

    def _akin(self, hwnd: int) -> bool:
        """Is it of a program the plan already works in, or of one through which Windows shows its own windows?"""
        program = lambda h: P.process_name(P.window_pid(h)).lower()  # noqa: E731
        return program(hwnd) in _HELPERS | {program(h) for h in self._known if h}

    def _stranger(self, wait: float = 0.0, over: bool = False) -> str:
        """What is in front that no command has reckoned with, or "". It may need a moment to come up: when the last
        action has shown nothing for certain, it is given `wait` seconds from that action on. `over`: the task is
        finished, and a window that only came to light because another one closed is no reason to go on."""
        def look() -> str:
            front, *menus = self._shape()
            if (front and front not in self._known and P.window_pid(front) != self.per.self_pid
                    and not (over and (front in self._were or P.window_class(front) in _DESKTOP))):
                return f'a window came up%s: "{system.named(front, P.window_title(front))[:60]}"'
            return "a menu or a list came up%s" if set(menus) - self._menus and not self._in_box else ""
        return self._until(look, self._acted_at + wait - time.monotonic()) or ""

    def may_finish(self) -> str:
        """Why `done` must be refused, or ""."""
        if self.base is None:                      # nothing was done in this reply
            self._planned_on(self.snap)
        if self._nameless:
            hwnd, self._nameless = self._nameless, 0
            named = lambda: not _NEW_DOC.match(P.window_title(hwnd)) or self.per.saved(hwnd)  # noqa: E731     (a file may be called Book1)
            self._until(lambda: named() or self._stranger(over=True), self._acted_at + self._linger - time.monotonic())
            if not named() and not self._stranger(over=True):
                self.doubt = UNNAMED
            self._linger = 0.0
        return self._stranger(0.6 if self._unsure and self._linger else self._linger, over=True).replace("%s", " that you had not reckoned with") or self.doubt

    def _astray(self) -> Outcome | None:
        """Keys go to whatever is in front. None when that is a window the plan knows about."""
        if not self.dirty and self.base and self.base.hwnd and not self._front(self.base.hwnd):
            return Outcome("failed", f'"{self.base.title[:40]}" does not come to the front. Nothing was typed.')
        who = self._stranger(self._linger)
        if not who:
            return None
        way = ("\nNothing was typed. If it only got in the way, close it, and go on in the same reply with the lines that were dropped."
               if who.startswith("a window") else "")
        return Outcome("stale", who.replace("%s", " that the keys were not meant for") + way)

    def _in_a_search_box(self) -> Outcome | None:
        """Text that is to go where the writing is, while a search box has the keyboard that this reply neither opened nor
        named. Seen for real: a reminder took the Escape that should have closed "Find", the new value went in there, was
        read back from there as proof, and the file was saved as it had been."""
        if self._led or self.base is None:
            return None
        f = self.per.focus()
        if f is None or not f.alive or f.ctype != effects.EDIT or not is_search_box(f.name):
            return None
        had = next((e for e in self.base.elements if e.focused), None)
        if not self._left and had is not None and is_search_box(had.name):
            return None                            # the plan was made with the keyboard in it
        return Outcome("stale", f'the keyboard is in the box "{f.name[:40]}". Nothing was typed. Click where the text belongs, or that box if it is meant')

    # ------------------------------------------------------------------ finding what a command means
    def _listed(self, c: Command, second: bool = False) -> targets.Match | None:
        """It on the look the plan was made on. None when it has to be looked for: the plan only had a name for it, or
        another window has come to the front since."""
        name, number, kind, within = _meant(c, second)
        if self.base is None or self.dirty and (number is None or self._front_window() != self.base.hwnd):
            return None
        return targets.resolve(self.base, name, number, kind, within)

    def _find(self, c: Command, listed: targets.Match | None, second: bool = False) -> tuple[P.Element | None, Outcome | None]:
        """The control a command means, on the screen as it is now, or why there is none."""
        name, number, kind, within = _meant(c, second)
        if listed is None and not name and self.base and (e := self.base.by_id(number)):
            name, kind = e.name, e.kind            # only a number, and it has to be looked for: by what it was called
        if listed is not None:
            e = listed.element
            if e is not None and self._stands(e):
                return e, None
            if e is not None:
                name, number = name or e.name, e.id
            if listed.why == "ambiguous" or not name:
                return None, _nowhere(listed, name)
        # nothing of ours is on its way when nothing was done yet: a short look is enough
        patience = ({"timeout": 1.0, "give_up": 0.5} if c.maybe else {"timeout": 1.5, "give_up": 0.35} if not self.dirty else
                    {"give_up": 0.5} if self.base and thin(self.base) and not self._due else {})
        while True:
            m = self.per.wait_for(name, kind, within, base=self.base, number=number, due=self._due, stop=self._halted, **patience)
            if m.why != "stopped":
                break
            if self._alive() not in ("ok", "resumed"):
                return None, self._ended() or STOPPED
        if m.snapshot is not None:
            self._saw(m.snapshot)
        if system.stranger and not m.ok and self.snap and not self._belongs(self.snap.hwnd, within):       # (nor is it said what stands in there instead)
            return None, self._came(self.snap)
        if m.why == "missing" and not c.maybe and thin(self.snap) and self.per.add_screen_text(self.snap, region=self.snap.rect):
            m = targets.resolve(self.snap, name, None, kind, within)
        if not m.ok:
            return None, _nowhere(m, name)
        hwnd = self.snap.hwnd
        if not self._belongs(hwnd, within):
            return None, self._came(self.snap)
        self._reckon(hwnd)
        return m.element, None

    @staticmethod
    def _came(snap: P.Snapshot) -> Outcome:
        return Outcome("stale", f'"{system.named(snap.hwnd, snap.title)[:40]}" ({snap.process}) came to the front by itself. Nothing was done in it.')

    def _stands(self, e: P.Element) -> bool:
        """Is it still there as the plan saw it? (When the program does not answer, or for words that were read off the
        screen, `effects.act` will say so.)"""
        p = self.per.probe(e) if e.raw is not None else None
        return p is None or p.alive and p.enabled and not p.offscreen and (not e.name or targets.same_name(e.name, p.name or p.auto))

    # ------------------------------------------------------------------ one command
    def run(self, c: Command, base: P.Snapshot | None = None, upcoming: Sequence[Command] | None = None) -> Outcome:
        """Carry out one command. `base` is the look the plan was made on; left out, it is what `snap` was at the first
        command of the reply. `upcoming` is what follows in the plan, as far as that is known."""
        if base is not None and base is not self.base:
            self._planned_on(base)
        return self._execute(c, upcoming or ())

    def _execute(self, c: Command, upcoming: Sequence[Command]) -> Outcome:
        t0 = time.perf_counter()
        was_settled, front = self.settled, user32.GetForegroundWindow() or 0
        self._used = c.text                        # what it was done to or with, for the journal
        self._doing = c.op, c.text, front
        if c.op in _CHANGES or c.op in _SETTLES:   # a yes is for one thing
            self._covered, self._granted = self._granted, None
        if not self.caret[0] and (c.op == "type" or c.op == "key" and c.text == "enter") and self.per.focused_type() == effects.DOCUMENT:
            self.caret = (front, self.per.text_before_caret(_CARET))
        res = self._execute_inner(c, upcoming)
        did = res.ok if res.effect is None else res.effect.sent
        if c.op in ("open", "switch", "maximize", "minimize") and res.ok:
            top = self.window_top()                # the words about a window go onto that window
            if top:
                self.last_at = top
                self.emit({"type": "at", "x": top[0], "y": top[1]})
        if c.op not in _SETTLES:
            self.settled = was_settled and not (did and c.op in _CHANGES)
        self.clock["exec"] += time.perf_counter() - t0
        self.fg_mark = (self.fg_mark if self.dirty and self.fg_mark else self._front_window()) if self._in_our_bar() else user32.GetForegroundWindow() or 0
        if did and c.op in _CHANGES and c.op not in ("keys", "scroll", "minimize", "maximize") and not self.guide_only and self._used is not None:
            self.journal.append((c.op, self._used, P.process_name(P.window_pid(self.fg_mark)) if self.fg_mark else ""))
            if undoable(*self.journal[-1]):
                self.places.append(self.fg_mark)
        if c.op in ("expect", "await") and res.ok:
            self.doubt = ""
        if front != self.fg_mark and P.window_pid(front) == self.per.self_pid:       # our own bar, which a request was typed into
            front = self.base.hwnd if self.base else 0
        back = front != self.fg_mark and self.fg_mark in self._were and c.op not in _SETTLES     # a window closed: the keyboard is where it was left
        if did and (back or c.op == "key" and c.text == "esc"):
            self._led, self._left = False, True
        elif did and c.op in _CHANGES | _SETTLES and c.op != "type" and not (c.op == "key" and _STAYS.fullmatch(c.text)):
            self._led = True
        self._prev_op = c.op
        return res

    def _execute_inner(self, c: Command, upcoming: Sequence[Command]) -> Outcome:
        if self.base is None:
            self._planned_on(self.snap)
        out = self._interrupted()
        if out:
            return out
        if self.guide_only:
            if c.op in (*CLICKS, "turn"):
                c = Command("point", name=c.name, target=c.target, kind=c.kind, within=c.within)
            elif c.op in ("tap", "dtap", "rtap"):
                pos = self._to_screen(*c.xy)
                if pos is None:
                    return Outcome("stale")
                x, y = pos
                self.emit({"type": "annotate", "rect": [x-22, y-18, x+22, y+18], "text": "这里"})
                self._acted()
                return OK
            elif c.op not in {"point", "say", "see", "look", "clear", "expect", *ENDS}:
                self.emit({"type": "say", "text": "没定位到目标，已保持画面不动。"})
                return Outcome("refused")
        # An explicit draft-only constraint outranks a proposed confirmation.
        if self.draft_only and (c.op == "confirm" and _SEND.search(c.text) or c.op == "key" and (self._on_send(c.text) or self._own_send_key(c.text))
                                or c.op == "key" and c.text in _SEND_KEYS and self._may_send(user32.GetForegroundWindow() or 0, c.text)
                                and not (c.text == "enter" and self.per.focused_type() in (*_LIST_THINGS, 50003))):      # it only picks something
            return self._drafted()
        listed = self._listed(c) if c.op in (*CLICKS, "turn", "drag", "point") else None
        e = listed.element if listed else None
        at = None
        if e:
            at = list(e.center)
        elif c.op == "keys" and c.name and self.snap:
            about = next((el for el in self.snap.elements if re.match(c.name, el.name)), None)
            at = [about.rect[0] + 60, about.rect[3] - 10] if about else self.window_top()
        elif c.op == "key" and re.fullmatch(r"alt\+f4|alt\+tab|win\+(?:up|down|left|right|d)|f11", c.text):
            at = self.window_top()                 # keys that act on the window: the words go onto the window
        elif c.op in ("type", "key", "keys", "scroll", "folders"):
            at = self._where()                     # the words about a keystroke go where the keystroke goes
        if at:
            self.last_at = at
        self.emit({"type": "action", "text": str(c), "label": describe(c, e.name if e else ""), "progress": self.progress, "at": at})
        if c.op in ENDS:
            return Outcome(c.op, c.text)
        if c.op in (*CLICKS, "turn"):
            return self._turn(c, listed) if c.op == "turn" else self._click(c, listed)
        if c.op == "drag":
            return self._drag(c, listed)
        if c.op == "point":
            e, out = self._find(c, listed)
            if e:
                self.emit({"type": "annotate", "rect": list(e.rect), "text": c.text or e.name})
                self._acted()
            return out or OK
        if c.op == "confirm":
            nxt = next((x for x in upcoming if x.op in (*CLICKS, "turn")), None)      # what the question is about
            m = self._listed(nxt) if nxt else None
            hwnd = self._front_window()
            self._at_yes = None if self._in_our_bar() else self._aimed()        # (what the window behind it would do cannot be asked)
            if not self.control.ask(c.text, m.element.rect if m and m.element else None):
                return self._refused("已取消")
            if self._in_our_bar():
                self._front(hwnd)                  # the yes was typed there: the keyboard goes back to what it is about
            self.approved, self._agreed = True, (c.text, m.element.name if m and m.element else "")
            return OK
        do = self._OTHERS.get(c.op)
        return do(self, c) if do else self._unknown(c)

    # ------------------------------------------------------------------ the mouse
    def _click(self, c: Command, listed: targets.Match | None) -> Outcome:
        """The clicks and `turn`. When it turns out at the last moment that the control has gone or become another
        one, it is looked for once more."""
        for last in (False, True):
            e, out = self._find(c, listed)
            if e is None:
                return Outcome("ok", "It did not come up.") if c.maybe and out.status == "missing" else out
            office = e.hwnd if (targets.norm(e.name) in ("save", "保存") and P.window_class(e.hwnd) in P.OFFICE
                                and not _NEW_DOC.match(P.window_title(e.hwnd))) else 0          # the title bar tells, nothing else does
            out = self._use(e, lambda: effects.act(self.per, self.input, "toggle" if c.op == "turn" else c.op, e,
                                                   want=c.mode == "on" if c.op == "turn" else None, stop=self._cut, base=self._before,
                                                   restore=self._own_pointer, show=self._show, **({"budget": 0.25} if office else {})), e.name)
            if office and out.status == "unproved" and self._until(lambda: self.per.saved(office), 1.5, 0.05):
                self._unsure, out = False, Outcome("ok", effect=out.effect)
            self._used = f"{c.mode} {e.name}".strip()
            self._in_box = e.kind in ("edit", "combo") and c.op != "rclick"        # what drops down from it takes the keys too
            if last or out.effect is None or out.effect.sent or out.effect.why not in ("gone", "renamed"):
                return out
            listed = None

    def _turn(self, c: Command, listed: targets.Match | None) -> Outcome:
        """Bold, italic and underlined in a sheet by their keys, and Excel itself says what came of it. One time in three its
        ribbon did not answer for three seconds when it was asked about the button."""
        name = listed.element.name if listed and listed.element else c.name
        what, key = _FONT.get(targets.norm(name), ("", ""))
        fg, want = user32.GetForegroundWindow() or 0, c.mode == "on"
        if not what or P.window_class(fg) != "XLMAIN" or self.per.focused_type() != targets.DATA_TYPE:
            return self._click(c, listed)
        now = (self.per.font(fg) or {}).get(what)
        if now is None:                            # it does not say, or it is so for some of the cells
            return self._click(c, listed)
        out = self._interrupted()
        if out:
            return out
        self._used, self._in_box = f"{c.mode} {name}", False
        if now is want:
            return self._did(effects.Effect(True, "", "value_matches", "it already was", False))
        self._acting()
        if not self.input.combo(key):
            return self._click(c, listed)
        self._acted()
        if not self._until(lambda: (self.per.font(fg) or {}).get(what) is want, 0.8, 0.02):
            return self._click(c, listed)          # (which looks first whether it is by now)
        return self._did(effects.Effect(True, "keys", "value_matches", f"{name} is {c.mode} now", True))

    def _drag(self, c: Command, listed: targets.Match | None) -> Outcome:
        e, out = self._find(c, listed)
        onto, out2 = self._find(c, self._listed(c, True), True) if e else (None, out)
        if onto is None:
            return out2
        self._used, self._in_box = e.name, False
        into = f"删除（拖到 {onto.name}）" if _BIN.search(onto.name) else onto.name
        return self._use(e, lambda: effects.drag(self.per, self.input, e, onto, stop=self._cut, base=self._before,
                                                 restore=self._own_pointer, show=lambda x, y: self._show(x, y, onto.center)), e.name, into)

    def _use(self, e: P.Element, act: Callable[[], effects.Effect], *names: str) -> Outcome:
        """Everything that is done to a control goes through here: the person's yes, the pointer, the action, its proof."""
        if self.draft_only and any(_SEND.search(n) for n in names):
            return self._drafted()
        # a picture without a name, in a task that speaks of paying or deleting, may be just the button for that
        names = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n) if re.search(r"\w", n) else self.risk for n in names]
        risk = next((n for n in names if RISKY.search(n)), "") or system.overwrites(e)
        covered = bool(risk and self._covered) and e.hwnd == self._covered[1] and _bare(risk) in self._covered[0]
        out = self._yes("" if covered else risk, "{}", e.rect)
        if out:
            return out
        self._menus &= set(self._shape()[1:])      # a menu that closed is over: the next one may get the same handle
        # the second and later clicks of a run in one window (a row of calculator keys, say) need no long glide
        self._glide_to(*e.center, self.glide_next if self._prev_op in CLICKS else self.glide)
        out = self._interrupted()                  # (asking and gliding take time)
        if out:
            return out
        self._shown = e.center
        out = self._did(act(), e)
        if risk and not covered:
            self._grant(risk)
        self.sent |= out.effect.sent and any(_SEND.search(n) for n in names)
        name = e.name.strip()
        self._linger = 0.6 if self._linger and (name.endswith(("...", "…")) or e.popup) else self._linger      # such a name promises a dialog
        if out.effect.sent and not self._opened and (e.popup or name.endswith(("...", "…"))) and _PROMISES.search(name) and not _MORE.match(name):
            self._due = name
        return out

    def _grant(self, *names: str) -> None:
        """They have said yes, and the program asks the same once more in a window of its own ("清倒废纸篓…" does): that needs no second yes."""
        if system.RISKS and self._opened and P.window_class(self._opened) == "#32770":
            self._granted = {_bare(n) for n in names}, self._opened

    def _show(self, x: int, y: int, to: tuple[int, int] | None = None) -> None:
        """Right before it happens. The control may have moved while the pointer was on its way."""
        if (x, y) != self._shown:
            self.emit({"type": "cursor", "x": x, "y": y, "ms": 60})
        self.emit({"type": "click", "x": x, "y": y})
        if to:
            self.emit({"type": "cursor", "x": to[0], "y": to[1], "ms": 200})
        self._acted()
        self._acting()

    def _did(self, eff: effects.Effect, e: P.Element | None = None, opens: bool = True) -> Outcome:
        """What came of an action, for the planner, and what it means for the keys that come after it. `opens`: can it have
        brought up another program? Else a window of one, a chat say, has come by itself just then."""
        if eff.sent:
            self._pressed, self._sent, self._all = e, False, 0
            self.dirty = True
            # a box that got the keyboard: that was all there was to come. Anything else may still open something
            self._linger = 0.0 if eff.evidence in ("focus_moved", "value_matches") and eff.clear else 0.22
            self._unsure = not eff.clear or eff.evidence == "none"
            self._opened, self._due = user32.GetForegroundWindow() if eff.evidence == "window_opened" else 0, ""
            if self._opened and not (self._brought(self._opened) and self._belongs(self._opened) and (opens or self._akin(self._opened))):
                self._opened = 0
            if self.cfg.action_speed == "deliberate":
                self._sleep(self._acted_at + self.pause - time.monotonic())      # who chose that wants to watch each step
        if eff.ok:
            return Outcome("ok", eff.note, effect=eff)
        ended = self._ended()
        status = ended.status if ended else _WHY.get(eff.why) or ("unproved" if eff.sent else "failed")
        return Outcome(status, eff.note, effect=eff)

    def _tap(self, c: Command) -> Outcome:
        if not self.view and self.pictured and self.base and self.base.hwnd != self.pictured[0]:
            # A popup came between the picture and this, and has been dealt with: the window is as it was in the picture
            hwnd, rect, view = self.pictured
            if self._front_window() == hwnd and P.window_rect(hwnd) == rect:
                self.view, self.base = view, self.look()
        pts = [self._to_screen(c.xy[i], c.xy[i + 1]) for i in range(0, len(c.xy), 2)]
        if not self.view or not self.base or any(p is None for p in pts):
            return Outcome("stale", "Those coordinates are outside the picture, or no picture was given. Use `see` first.")
        (x, y), rect = pts[0], (pts[0][0] - 22, pts[0][1] - 18, pts[0][0] + 22, pts[0][1] + 18)
        # A pixel click must not bypass review just because it didn't use an element ID.
        under = [e.name for e in self.base.elements if e.kind != "text" and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]]
        if self.draft_only and (not under or any(_SEND.search(n) for n in under)):
            return self._drafted()
        # several taps planned from one picture may run in a row, as long as the same window
        # is still in front; anything that opens another window ends the batch
        if not self.dirty:
            self._front(self.base.hwnd)
        if self.base.hwnd and self._front_window() != self.base.hwnd:
            return Outcome("stale", "A different window is in front now; look again before tapping.")
        out = self._yes(next((n for n in under if RISKY.search(n)), self.risk), "在这里执行「{}」", rect)
        if out:
            return out
        self._glide_to(x, y)
        out = self._interrupted()
        if out:
            return out
        if self.base.hwnd and self._front_window() != self.base.hwnd:
            return Outcome("stale", "The foreground window changed before clicking. Look again.")
        self._shown, self._in_box = (x, y), False
        return self._did(effects.press(self.per, self.input, c.op, pts, self.base.hwnd, stop=self._cut, base=self._before,
                                       restore=self._own_pointer, show=lambda x, y: self._show(x, y, *pts[1:])))

    @property
    def _own_pointer(self) -> bool:
        """We draw a pointer of our own, and the real one goes back to where the person left it."""
        return self.cfg.pointer != "system"

    # ------------------------------------------------------------------ the person's yes
    def _yes(self, risk: str, question: str, rect) -> Outcome | None:
        """None when nothing is at stake or the person agrees. A yes given before holds for one action."""
        fine = not risk or self.approved or self.control.ask(question.format(risk), rect)
        self.approved = False
        return None if fine else self._refused("已取消")

    def _aimed(self) -> tuple:
        """What Enter or Delete would act on: the box with the keyboard and what stands in it, or the item."""
        return self.per.focused_type(), self.per.focused_name(), self.per.focused_value()

    def _still_aimed(self, at: tuple) -> bool:
        """They may have been elsewhere while it asked. (A box they typed the yes into takes a moment to give the keyboard back.)"""
        return bool(self._until(lambda: self._aimed() == at, 0.3, 0.05))

    def _agreed_to(self, doomed: str) -> bool:
        """Did the yes before the last click name the very files that are selected now?"""
        (text, item), names = self._agreed, re.findall(r"「(.+?)」", doomed)
        return bool(names) and "」等" not in doomed and all(
            f"「{n}」" in text or len(n) > 3 and n in text or n == item[:24] and f"「{_EXT.sub('', n)}」" in text for n in names)

    def _refused(self, say: str = "") -> Outcome:
        """The yes that was needed did not come. A stop answers the question too, and is no refusal."""
        if say:
            self.emit({"type": "say", "text": say})
        return STOPPED if self.control.stop.is_set() else Outcome("refused")

    def _drafted(self) -> Outcome:
        self.emit({"type": "say", "text": "已按要求停在发送前。"})
        return Outcome("refused")

    # ------------------------------------------------------------------ the keyboard
    def _sends(self, fg: int, key: str = "enter") -> bool:
        """Would this key send something to a person? In a chat it does, in its own program or on its page in a browser,
        except in the search box; in a mail Enter begins a new line and Ctrl+Enter sends."""
        program = P.process_name(P.window_pid(fg)).lower()
        web = program.removesuffix(".exe") in BROWSERS
        if key == system.SEND_KEYS.get(program):
            return True
        if not (web or program in CHAT_APPS) or is_search_box(self.per.focused_name()) or self.per.focused_type() in _LIST_THINGS:
            return False
        return key != "enter" or (bool(_CHAT_SITE.search(P.window_title(fg))) if web else program not in MAIL_APPS)

    def _own_send_key(self, key: str) -> bool:
        """A key that sends in the program in front and nowhere else."""
        return key in system.SEND_KEYS.values() and system.SEND_KEYS.get(P.process_name(P.window_pid(user32.GetForegroundWindow() or 0)).lower()) == key

    def _writes(self, fg: int) -> bool:
        """Is Enter a part of writing here: a new line, the next cell, the name of a file, the start of a search?"""
        if self._sends(fg):
            return False
        program = P.process_name(P.window_pid(fg)).lower()
        if system.keys_only(program):              # what stands there is no text of theirs, and Enter runs what was typed
            return False
        return (self._naming(fg) or program in SHEETS or program in MAIL_APPS or is_search_box(self.per.focused_name())
                or self.per.focused_type() == effects.DOCUMENT)

    def _erases(self, fg: int) -> str:
        """What this key does away with where files are not concerned, in the person's words: more than a character of a text, or a line that
        is being typed."""
        if self.per.focused_type() in (effects.EDIT, effects.DOCUMENT) or system.keys_only(P.process_name(P.window_pid(fg)).lower()):
            return ""
        return self.risk if _ERASING.search(self.risk) else ""

    def _naming(self, fg: int) -> bool:
        """Is a name being written, of a file or of a new folder? Enter ends that, and opens nothing."""
        return P.window_class(fg) in _FOLDERS and self.per.focused_type() == effects.EDIT and not is_search_box(self.per.focused_name())

    def _on_send(self, key: str) -> str:
        """The name of the button that this key would press, if it is one that sends."""
        if key not in ("enter", "space") or self.per.focused_type() not in _PUSHES:
            return ""
        name = self.per.focused_name()
        return name if _SEND.search(name) else ""

    def _may_send(self, fg: int, key: str) -> bool:
        """The same where nothing may go out: a program that is not known counts as one that sends."""
        return self._sends(fg, key) or not self._writes(fg) and P.process_name(P.window_pid(fg)).lower() not in _DECKS

    def _discards(self, fg: int, key: str) -> bool:
        """Does this key do away with a whole thing: files in a folder, a mail, a photo, a row of a list? Not a letter in a text,
        and not what is edited in a sheet or on a slide."""
        program, folder = P.process_name(P.window_pid(fg)).lower(), P.window_class(fg) in _FOLDERS
        if key not in system.DELETE_KEYS and (folder or not system.EMPTIES or key not in system.ERASES) or system.keys_only(program):
            return False
        kind = self.per.focused_type()
        mail = program in MAIL_APPS
        if kind == effects.EDIT:
            return False
        if folder:
            return kind != effects.DOCUMENT
        if P.window_class(fg) != _DIALOG and (key == "ctrl+d" and not mail or program in _TAKES_BACK):
            return False
        if kind == effects.DOCUMENT:               # a mail that is read, not one that is written
            now = self.per.focus() if mail else None
            return now is not None and now.readonly
        return mail or program in _PHOTO_APPS or kind in _ITEMS or kind in system.WHOLE_LISTS

    def _doomed(self, fg: int, key: str) -> str:
        """What this key would do away with, by name, or ""."""
        if not self._discards(fg, key):
            return ""
        folder = P.window_class(fg) in _FOLDERS
        names, count = folder and folders.selected(fg) or ([], 0)          # (Explorer knows of those that are out of view, too)
        if not count and folder:
            names = system.selected(self, fg)
            count = len(names)
        if not count:
            things = [e for e in self.per.snapshot().elements if e.kind in ("item", "row", "tree") and not e.zone]
            chosen = [e for e in things if "selected" in e.state]
            kind = next((e.kind for e in things if e.focused), "")         # the list of folders beside the mails has a selected one of its own
            names = [e.name for e in chosen if e.kind == kind] or [e.name for e in chosen if e.kind != "tree"] or [e.name for e in chosen]
            names = names or [self.per.focused_name()]
            count = len(names)
        if not names[0]:
            return "选中的文件" if folder else "选中的内容"
        everything = self._all == fg and not folder        # Ctrl+A: only those that can be seen were counted
        more = "等，是这里全部的内容" if everything else f"等 {count} 个" if count > 3 else ""
        return "、".join(f"「{n[:24]}」" for n in names[:3]) + more

    def _leaves(self, fg: int, typed: str) -> bool:
        """Does Enter take the browser to another page after this was typed? That takes its time, and is waited for."""
        return bool(fg and P.process_name(P.window_pid(fg)).lower().removesuffix(".exe") in BROWSERS
                    and (is_search_box(self.per.focused_name()) or re.match(r"(?:https?://|www\.)", typed, re.I)))

    def _type(self, c: Command) -> Outcome:
        out = self._astray() or self._in_a_search_box()
        if out:
            return out
        fg, text = user32.GetForegroundWindow() or 0, c.text
        soft = self.draft_only and "\n" in text and self._may_send(fg, "enter") and self.per.focused_type() not in _LIST_THINGS
        if soft and text.endswith("\n"):           # Enter, whatever it is called
            return self._drafted()
        if "\n" in text and not soft and (self._sends(fg) or self.risk and text.endswith("\n") and not self._writes(fg)):
            out = self._yes(self.risk or text[:24], "输入「" + text.strip()[:24].replace("{", "").replace("}", "") + "」并按回车", None)
            if out:
                return out
        sends = text.endswith("\n") and self._sends(fg)
        there = (fg, P.window_title(fg)) if text.endswith("\n") and self._leaves(fg, text) else None
        if self._renaming and _EXT.search(text):
            # Renaming a file whose name is shown without its extension: Windows keeps the extension
            # itself, so one typed here would end up doubled (seen for real: 照片.jpg.jpg).
            shown = self.per.focused_value()
            if shown and not _EXT.search(shown):
                text = _EXT.sub("", text)
        # a box of several lines takes a line break for one: the Enter that sends has to be a key
        apart = sends and system.SENDS_APART and bool(text.strip()) and bool((self.per.native_edit() or (0, False))[1])
        box = self.per.focus() if apart else None
        self._acting()
        ends = text.endswith("\n") and self._naming(fg)
        self.input.soft = soft                     # a line that ends in the middle of what must not be sent
        try:
            eff = effects.act(self.per, self.input, "type", None, text[:-1] if apart else text, hwnd=fg, stop=self._cut, between=self._between)
        finally:
            self.input.soft = False
        if ends and eff.sent:
            self._renaming = False
        if eff.sent:
            self._acted()
            self._typed, self._typed_in, self._in_box = text, fg, True
            self.nav = there or self.nav           # the next look is for the page, not for the one before it
        self._used = eff.part if eff.why == "cut" else text
        out = self._did(eff, opens=P.window_class(fg) not in _FOLDERS or text.endswith("\n") and not ends)
        if apart and out.ok:
            stop = self._interrupted()
            if stop:
                return stop
            now = self.per.focus()
            if user32.GetForegroundWindow() != fg or box is not None and now is not None and now.key != box.key:
                return Outcome("stale", "The keyboard went elsewhere before Enter was pressed: the text stands in its box and was not sent.", effect=eff)
            left = (self.per.focused_value() or "").strip()
            self.input.combo("enter")
            if not left:
                eff.ok, eff.note = False, "Enter was pressed, but the program does not tell what stands in its box: it is not known whether this was sent."
                return self._did(eff)
            if not self._until(lambda: (self.per.focused_value() or "").strip() != left, 0.8):
                eff.ok, eff.note = False, "It still stands in the box it was typed into: nothing shows that it was sent."
                return self._did(eff)
        elif apart:
            return out
        self._sent = sends and eff.sent and eff.why != "cut"
        self.sent |= self._sent
        return out

    def _key(self, c: Command) -> Outcome:
        if parse_combo(c.text) is None:
            return Outcome("unknown", f"Unknown key '{c.text}'.")
        out = self._astray()
        if out:
            return out
        fg = user32.GetForegroundWindow() or 0
        there = system.folder_key(c.text)
        moves = system.EMPTIES and c.text == "ctrl+alt+v"        # (where the bin has keys, that takes files along)
        if (there != c.text or moves) and P.window_class(fg) in _FOLDERS and self.per.focused_type() != effects.EDIT:
            c = replace(c, text=there)
            if moves or there in system.DELETE_KEYS:             # under the name `rollback` knows it by
                self._used = "ctrl+v" if moves else there
        sends = (c.text in _SEND_KEYS or self._own_send_key(c.text)) and self._sends(fg, c.text)
        empties = c.text in system.EMPTIES and P.process_name(P.window_pid(fg)).lower() == "explorer.exe"
        button = self._on_send(c.text)
        other = Outcome("stale", "What has the keyboard or is selected now is not what the user said yes to. Nothing was pressed. Look again.")
        question = ""
        if self.approved:
            if self._prev_op == "confirm" and self._at_yes and not self._still_aimed(self._at_yes):
                return self._ended() or other
        else:
            doomed = self._doomed(fg, c.text)
            if sends:
                draft = (self.per.focused_value() or (self._typed if self._typed_in == fg else "")).strip()
                question = f"发送「{draft[:24]}」" if draft else f"按 {c.text}，把输入框里的内容发出去"
            elif empties:
                question = "清倒废纸篓，里面的东西都会永久删除"
            elif button:
                question = f"按下「{button[:24]}」"
            elif doomed:
                question = ("永久删除" if c.text == "shift+delete" else "删除") + doomed
            else:
                # (in a mail program everything counts as writing, but Delete may be for the mail itself)
                program, kind = P.process_name(P.window_pid(fg)).lower(), self.per.focused_type() if "delete" in c.text else 0
                file = P.window_class(fg) == _DIALOG and kind != effects.EDIT
                edits = not file and (program in _TAKES_BACK or kind == effects.EDIT or kind == effects.DOCUMENT and program not in MAIL_APPS)
                mail = program in MAIL_APPS and kind != effects.EDIT
                risk = ("" if edits else "永久删除") if c.text == "shift+delete" else self._erases(fg) if system.EMPTIES and c.text in system.ERASES else self.risk if (
                    c.text in _SEND_KEYS and not self._writes(fg)
                    or c.text == "delete" and (file or mail or not self._writes(fg) and program not in _DECKS)) else ""
                question = f"按 {c.text} 执行「{risk}」" if risk else ""
            if question and not (doomed and c.text != "shift+delete" and self._agreed_to(doomed)):
                aimed = self._aimed()
                self.control.told = ("删除选中的文件" if P.window_class(fg) in _FOLDERS else "删除选中的内容") if doomed and system.EMPTIES else ""
                yes = self.control.ask(question)
                self.control.told = ""
                if not yes:
                    return self._refused("没有发送，草稿还在输入框里" if sends else "")
                if self._in_our_bar():
                    self._front(fg)
                if not self._still_aimed(aimed) or doomed and self._doomed(fg, c.text) != doomed:
                    return self._ended() or other
        agreed = self.approved or bool(question)
        self.approved, self._agreed = False, ("", "")
        out = self._interrupted()
        if out:
            return out
        if fg and user32.GetForegroundWindow() != fg:
            return Outcome("stale", "The target changed before the key could be pressed. Look again.")
        leaving = c.text == "enter" and self._prev_op == "type" and self._leaves(fg, self._typed)
        if leaving:
            self.nav = (fg, P.window_title(fg))
        self._menus &= set(self._shape()[1:])
        base = self._before
        left = (self.per.focused_value() or "").strip() if sends else ""
        self._acting()
        opens = (P.window_class(fg) not in _FOLDERS or (bool(_LAUNCHES.fullmatch(c.text)) or c.text in system.LAUNCHES) and not (c.text == "enter" and self._naming(fg))
                 or bool(self._shape()[1:]))       # (a letter picks something from a menu)
        quiet, loud = _QUIET_KEYS.fullmatch(c.text), _LOUD_KEYS.fullmatch(c.text)
        placed = (self._prev_op in _BY_PLACE and c.text in ("enter", "delete") and not sends
                  and not (c.text == "delete" and P.window_class(fg) in _FOLDERS))
        if placed or c.text in ("enter", "delete") and self.per.focused_type() == effects.DOCUMENT:
            loud = None                            # a part of writing or drawing, and not every program lets that be read
        copies = c.text in ("ctrl+c", "ctrl+x") and P.window_class(fg) not in _CONSOLES
        held = user32.GetClipboardSequenceNumber() if copies else 0
        if quiet:
            pressed = self.input.combo(c.text)
            eff = effects.Effect(bool(pressed), "keys", sent=bool(pressed), note="" if pressed else f"{c.text} could not be pressed.")
        else:
            eff = effects.act(self.per, self.input, "key", text=c.text, hwnd=fg, stop=self._cut, base=base,
                              budget=5.0 if leaving else 1.5 if loud or empties else 0.25)
            # most keys have no sign of their own (saving what is saved, a format that shows in the picture only):
            # the planner is told, but nothing has gone wrong
            eff.ok = eff.ok or eff.sent and not loud and not self._cut()
        if sends and eff.sent and left and not self._until(lambda: (self.per.focused_value() or "").strip() != left, 0.6) and not self._cut():
            eff.ok, eff.note = False, "It still stands in the box it was typed into: nothing shows that it was sent."
        if eff.sent:
            self._acted()
            if c.text == "f2":
                self._renaming = P.window_class(fg) in _FOLDERS
            elif c.text not in ("ctrl+a", "home", "end"):
                self._renaming = False
            if c.text in ("apps", "shift+f10", "alt"):
                self._in_box = False               # that menu takes the keys, wherever it hangs
        out = self._did(eff, opens=opens)
        self._all = fg if c.text == "ctrl+a" and eff.sent else 0
        if agreed and (empties or c.text in system.DELETE_KEYS):
            self._grant(*(_EMPTIES if empties else ("删除", "delete")))
        self._sent = bool(sends or button) and eff.sent and eff.ok
        self.sent |= self._sent
        if copies and out.ok and not self._copied(held, c.text, fg):
            return self._interrupted() or Outcome("failed", "Nothing was copied: the clipboard still holds what was there before, so a paste would put "
                                                  "in something else. Look at what is selected, select it again and copy again.", effect=eff)
        if c.text == "ctrl+x" and system.EMPTIES:
            self.input.took()
        if c.text == "ctrl+v" and system.EMPTIES and out.ok and self.input.as_copy:
            return Outcome("unproved", "Something else was copied after the files were cut, so what was pasted is a copy: the originals are still in their folder.", effect=eff)
        if c.text == "ctrl+v" and out.ok and eff.evidence == "none":
            self.doubt = eff.note
        if c.text == "ctrl+s" and out.ok and not self._opened and not _NEW_DOC.match(P.window_title(fg)):
            self._see_saved(fg)
        if quiet:
            self._linger = 0.0
        elif eff.evidence == "focus_moved" and self.per.focused_type() == effects.EDIT:
            self._linger = 0.0                     # to the address bar, a search box: that was what it was for
        elif (eff.evidence == "window_opened" and (_OPENERS.fullmatch(c.text) or c.text in system.OPENERS) and (self._opened or c.text.startswith(("win", "alt")) and self._brought(user32.GetForegroundWindow() or 0))
              and not (c.text == "ctrl+n" and P.window_class(self._opened) == "#32770")):
            self._reckon()                         # (a small dialog after ctrl+n asks what to do with the unsaved text)
        elif eff.sent and not self._opened and c.text in _PROMISING_KEYS:
            self._due = c.text
        elif eff.sent and not self._opened and c.text == "ctrl+s" and _NEW_DOC.match(P.window_title(fg)):
            self._linger, self._nameless = 4.0, fg         # it has no name yet: it is going to ask for one
        if placed and out.ok and eff.evidence == "none":
            self._linger, self._unsure = 1.5, False        # what it brings up may take that long
            if self._prev_op != "swipe":           # (after a line was drawn it only sets that down)
                self.doubt = eff.note
        return out

    def _see_saved(self, fg: int) -> None:
        """Ctrl+S has been pressed: has it been heard? Excel, still busy with the click before, lost it in 2 of 15 runs, and the
        task was called done. Where the window says beside the name whether the file is saved, that is waited for, and the key is
        pressed once more. (A document without a name asks where to put it: `may_finish` sees to that.)"""
        for again in (False, True):
            if again and not self.input.combo("ctrl+s"):
                break
            says = self._until(lambda: user32.GetForegroundWindow() != fg or self.per.saved(fg) is not False, 1.5, 0.05)
            if says or says is None:
                return
        self.doubt = "ctrl+s was pressed twice, but the title bar still does not say that the file is saved. Look at what is in the way."

    def _copied(self, held: int, combo: str, fg: int) -> bool:
        """Has the clipboard changed since it had the number `held`? A program copies when it gets round to it, and one that has lost
        the keyboard by then copies nothing: so nothing else is done before it has. It puts there one form after another (Excel 32 of
        them, in up to 70 ms, with a pause in between): a paste too early put a picture of the table into Word instead of the
        table. So the number has to stand still as well. Only the number is read, never what is in it."""
        last, since = held, 0.0

        def changed() -> bool:
            nonlocal last, since
            now, t = user32.GetClipboardSequenceNumber(), time.monotonic()
            if now != last:
                last, since = now, t
            return now != held and t - since >= 0.06 and user32.CountClipboardFormats() > 0

        if self._until(changed, 0.8, 0.02):
            return True
        if combo == "ctrl+c" and not self._halted() and user32.GetForegroundWindow() == fg:
            self.input.combo(combo)                # it was busy (saving, say); copying the same thing twice does no harm
        return bool(self._until(changed, 1.2, 0.02))

    def _keys(self, c: Command) -> Outcome:
        out = self._astray()
        if out:
            return out
        self._acting()
        if not self.input.presses(c.text.split()):
            return Outcome("failed", "The keys could not be pressed.")
        self._acted()
        self.dirty = True
        return OK

    def _scroll(self, c: Command) -> Outcome:
        hwnd = self._front_window()
        n = c.amount if c.direction in ("up", "left") else -c.amount
        self._acting()
        self.input.wheel(n, at=self.per.scroll_point(hwnd), restore=self._own_pointer)
        self._acted()
        self.dirty = True
        return OK

    # ------------------------------------------------------------------ waiting for something, and checking it
    def _await(self, c: Command) -> Outcome:
        """Steps of the app's own shortcuts: something whose name matches is there, soon (await) or by now (expect)."""
        pat = re.compile(c.text, re.I)
        named = lambda s: Counter(e.name for e in s.elements if pat.search(e.name) and not e.zone)  # noqa: E731
        old = self.base if self.dirty and P.window_class(self.base.hwnd) in _FOLDERS else None       # a file that was there before is no proof

        def there() -> bool:
            snap = self.look()
            return bool(named(snap) - (named(old) if old and (old.hwnd, old.title) == (snap.hwnd, snap.title) else Counter()))

        seen = self._until(there, (c.amount or 2000) / 1000)
        if seen and c.op == "await":
            self._reckon()
        if seen and not self._stranger(self._linger):
            self._linger = 0.0
            return OK
        return self._ended() or Outcome("stale", "The shortcut the app tried did not produce the expected result; do the task step by step.")

    def _await_edit(self, c: Command) -> Outcome:
        if self._until(lambda: self.per.focused_type() in (effects.EDIT, effects.DOCUMENT), (c.amount or 1500) / 1000, 0.03):
            self._linger = 0.0                     # that is what the key before it was for
            return OK
        return self._ended() or Outcome("stale", "No text box took the keyboard; do the task step by step.")

    def _folders(self, c: Command) -> Outcome:
        """New folders in the folder in front: by Windows itself, all in one step, or with the keyboard."""
        out = self._astray()
        if out:
            return out
        fg, names = user32.GetForegroundWindow() or 0, c.text.split("\n")
        made = folders.new(fg, names) if P.window_class(fg) == "CabinetWClass" else None
        if made is None:
            for i, name in enumerate(names, 1):
                self.progress = f"{i}/{len(names)}" if len(names) >= 3 else ""
                for step in skills.by_hand(name):
                    out = self._execute(step, ())
                    if not out.ok:
                        break
                if not out.ok:
                    break
            self.progress, self._used = "", None   # (each step is in the journal by itself)
            if out.ok or out.status in ("stopped", "preempted"):
                return out
            made = f"These folders are there now: {', '.join(names[:i - 1])}. " if i > 1 else ""
            rest = f" Not tried: {', '.join(names[i:])}." if i < len(names) else ""
            return replace(out, note=f'{made}It went wrong at "{name}".{rest} {out.note}'.strip())
        self._acted()
        self.dirty, self._pressed, self._sent, self._opened, self._due, self._linger, self._unsure = True, None, False, 0, "", 0.0, False
        eff = effects.Effect(made, "shell", "tree_changed" if made else "none", "they are on the disk" if made else "", True,
                             "" if made else "Windows was asked to make these folders, and not all of them are there yet. Look at which ones are.")
        return Outcome("ok" if made else "unproved", eff.note, effect=eff)

    def _expect(self, c: Command) -> Outcome:
        if not c.mode:
            return self._await(c)
        secs = c.amount / 1000 or 3.0
        went = self.nav is not None and c.mode == "seen"
        if went:                                   # what it was sent to look for stands in the address box at once, whatever becomes of the page
            self.settle(within=c.amount / 1000, enough=self._new_on_the_page(c.text))
        if c.mode == "file":
            return self._expect_file(os.path.expandvars(os.path.expanduser(c.text.strip().strip('"'))), secs)
        if c.mode == "window":
            if self._until(lambda: targets.says(c.text, P.window_title(self._front_window())), secs):
                self._reckon()
                return OK
            return self._ended() or Outcome("missing", f'the window in front is "{system.named(self._front_window(), P.window_title(self._front_window()))[:60]}"')

        # Once it has been sent, what stands in the box it was typed into only shows that it was typed
        sent = self._sent or self._pressed is not None and bool(_SEND.search(self._pressed.name))

        def boxed(e: P.Element) -> bool:
            if not sent or c.mode != "seen":
                return False
            if e.kind in ("edit", "combo"):
                return True
            x, y = e.center                        # and the same words as they were read off the picture
            return e.kind == "text" and any(b.kind in ("edit", "combo") and targets.says(c.text, b.value or "") and
                                            b.rect[0] <= x < b.rect[2] and b.rect[1] <= y < b.rect[3] for b in self.snap.elements)

        cell = _IN_CELL.fullmatch(c.text)          # C2="95", the way the listing writes it

        def there() -> bool:
            if cell and self.snap.cells():
                return any(e.name == cell[1] and targets.says(cell[2], e.value or "") for e in self.snap.cells())
            return any((targets.says(c.text, e.name) and not (e.kind == "text" and boxed(e)) or targets.says(c.text, e.value or "") and not boxed(e))
                       for e in self.snap.elements if e.zone != "taskbar" and not (went and _is_address(e))) or not sent and targets.says(c.text, "".join(self.snap.writing or ()))

        if c.mode == "seen":
            if self._until(lambda: self.look() and there(), secs):
                # "报告二 is there already. Replace it?" names what was typed or used, and shows that it has not been done
                if self._asks() and any(targets.says(c.text, name) for _, name, _ in self.journal):
                    return Outcome("stale", f'"{system.named(self.snap.hwnd, self.snap.title)[:40]}" came up and wants an answer.')
                if system.stranger and not self._belongs(self.snap.hwnd):
                    return self._came(self.snap)
                self._reckon()
                return OK
            if not (cell and self.snap.cells()) and not self._ended() and self.per.add_screen_text(self.snap, region=self.snap.rect) and there():     # drawn, not listed
                if self._only_pictured(c.text):
                    return Outcome("missing", "it can be seen in the document but is not in its text: it stands there as a picture or an embedded object. "
                                              "Undo that and put it in as text")
                return OK
            only = any(boxed(e) and targets.says(c.text, e.value or "") for e in self.snap.elements)
            return self._ended() or Outcome("missing", "it still stands in the box it was typed into, and nowhere else: nothing shows yet that it was sent"
                                            if only else "that is not on the screen")
        # what the window did not say in time, or what another window lies over, is not gone
        gone = self._until(lambda: not (self.look().partial or self.snap.stale) and not there(), secs)
        who = self._stranger(self._linger, over=True)
        if gone and not who:
            return OK
        return self._ended() or Outcome("failed", who.replace("%s", " in front") if who else
                                        "the window does not answer, so there is no telling" if self.snap.partial or self.snap.stale else "it is still on the screen")

    def _new_on_the_page(self, text: str) -> Callable | None:
        """Tells whether `text` has come up in the page itself. None when that would say nothing: it was there before, or is what was typed."""
        says = lambda e: targets.says(text, e.name) and e.kind not in ("edit", "combo") and not (e.popup or e.zone or _is_address(e))  # noqa: E731
        if self.base is None or targets.says(text, self._typed) or any(map(says, self.base.elements)):
            return None
        at = 0.0

        def there() -> bool:
            nonlocal at
            if time.monotonic() - at < 0.3:        # a look at a big page takes its time
                return False
            found = any(map(says, self.look().elements))
            at = time.monotonic()
            return found
        return there

    def _only_pictured(self, text: str) -> bool:
        """Is it in the document only as a picture of itself? (A table that was pasted into Word before Excel had it ready.)"""
        near = self.snap.writing
        if not near or max(len(near[0]), len(near[2])) >= P.AROUND:           # there is none, or only a part of it is known
            return False
        pages = [e.rect for e in self.snap.elements if e.ctype == effects.DOCUMENT and e.zone != "screen"]
        spots = [e.center for e in self.snap.elements if e.zone == "screen" and targets.says(text, e.name)]
        return bool(spots) and all(any(l <= x < r and t <= y < b for l, t, r, b in pages) for x, y in spots)

    def _asks(self) -> bool:
        """Is what is in front a question or a notice that no command has reckoned with?"""
        controls = [e for e in self.snap.elements if e.kind != "text" and not e.zone]
        return (self.snap.hwnd not in self._known and len(controls) <= 6 and all(e.kind != "edit" for e in controls)
                and any(_CHOICE.fullmatch(targets.norm(e.name)) for e in controls))

    def _expect_file(self, path: str, secs: float) -> Outcome:
        """Is it there, and is that this task's doing? A file of that name may have been there before."""
        if not os.path.isabs(path):
            return Outcome("unknown", f"A file can only be checked by its whole path, like {system.PATH_EXAMPLE}.")

        # moving and renaming leave the time of the file as it was, not that of the folder. A program that saves changes
        # the folder with a lock file, before it has saved anything
        saved = any(_SAVING.search(f"{op} {what}") for op, what, _ in self.journal)

        def fresh() -> bool:
            try:
                file, folder = os.stat(path), os.stat(os.path.dirname(path))
                return max(file.st_mtime, 0 if saved else folder.st_mtime) >= self._began - 2
            except OSError:
                return False

        if not self.journal and os.path.exists(path) or self._until(fresh, secs):
            return OK
        return self._ended() or (Outcome("unproved", "it is there, but it was there before this task began and has not changed since")
                                 if os.path.exists(path) else Outcome("missing", "there is no such file"))

    # ------------------------------------------------------------------ windows and programs
    def _size(self, c: Command) -> Outcome:
        hwnd = self._front_window()
        if not hwnd or P.window_class(hwnd) in _DESKTOP:
            return Outcome("failed", "There is no window in front.")
        user32.ShowWindow(hwnd, 6 if c.op == "minimize" else 3)
        self._acted()
        self.dirty = True
        if self._until(lambda: (user32.IsIconic if c.op == "minimize" else user32.IsZoomed)(hwnd), 0.7):
            return OK
        return self._ended() or Outcome("unproved", f'"{system.named(hwnd, P.window_title(hwnd))[:40]}" does not take that size.')

    def _switch(self, c: Command) -> Outcome:
        w = self.launcher.find_window(c.text, self.windows())
        return self._bring(w.hwnd) if w else Outcome("missing", f'No open window matches "{c.text}".')

    def _bring(self, hwnd: int, limit: float = 0.6) -> Outcome:
        """This window to the front, and wait until it stands still. From here on the plan knows it."""
        there = self._front(hwnd)
        self._acted()
        self.dirty = True
        self.settle(limit)
        if not there:
            return self._ended() or Outcome("failed", f'"{system.named(hwnd, P.window_title(hwnd))[:40]}" does not come to the front.')
        self._in_box = False
        self._reckon()
        return self._ended() or OK

    def _open(self, c: Command) -> Outcome:
        L = self.launcher
        name = L.site(c.text) or c.text            # "B站" is an address, and goes into the browser in front
        wins = self.windows()
        if L.is_url(name):
            browser = next((w for w in wins if w.process.lower().removesuffix(".exe") in BROWSERS), None)
            out = self._browse(browser.hwnd, name) if browser else None
            if out:
                return out
        elif not L.is_uri(name):
            w = L.find_window(name, wins)
            if w:
                return self._bring(w.hwnd)
        front = user32.GetForegroundWindow() or 0
        before, title = {w.hwnd: w.process.lower() for w in wins}, P.window_title(front)
        if not L.launch(name):
            L.load(force=True)                     # installed since the list was read?
            if not L.launch(name):
                return Outcome("failed", f'There is no app, window, folder or site called "{name}" on this PC.')
        self._acted()
        self.dirty = True
        url, uri, path = L.is_url(name), L.is_uri(name), os.path.exists(name)
        page, since = url or uri or path, {}

        def fits(w: P.WindowInfo) -> bool:
            if url:
                return w.process.lower().removesuffix(".exe") in BROWSERS
            if uri:
                return (w.title in ("设置", "Settings") if system.SETTINGS is None else w.process == "systemsettings.exe") if name.lower().startswith(
                    system.SETTINGS_PAGE.rstrip(":")) else w.hwnd not in before
            if path:
                return targets.grade(os.path.basename(os.path.normpath(name)) or name, w.title, cover=0.0) is not None or system.same_folder(w.hwnd, name)
            return L.find_window(name, [w]) is not None

        def up() -> int:
            """The window that was asked for, wherever it stands. One that only may be it (a player that shows the song
            in its title) has to wait for a better one; whatever else comes to the front meanwhile is none of ours."""
            cur, now, got = user32.GetForegroundWindow() or 0, time.monotonic(), []
            for w in self.windows():
                new, here = w.hwnd not in before, w.hwnd == cur
                came = new or here and (cur != front or w.title != title)
                if _splash(w.hwnd) or not (came or here):
                    continue
                if fits(w):                        # behind others: on its way to the front. As it was: it shows that already
                    secs = 0.0 if came and here else 0.8
                elif came and P.window_class(w.hwnd) != "#32770" and w.process.lower() not in CHAT_APPS and (
                        new and w.process.lower() not in before.values() or page and (new or cur == front)):
                    secs = 1.5
                else:
                    continue
                if now - since.setdefault((w.hwnd, secs), now) >= secs:
                    got.append((secs, w.hwnd))
            return min(got)[1] if got else 0

        hwnd = self._until(up, 12.0)
        if not hwnd:
            cur = self._front_window()
            return self._ended() or Outcome("failed", f'"{name}" did not open a window.' + (
                f' What came to the front is "{system.named(cur, P.window_title(cur))[:40]}"; nothing was done in it.' if cur not in (0, front) else ""))
        out = self._bring(hwnd, 1.5 if page else 1.2)
        if not page and out.ok:
            system.opened(self, name)
        # what is typed next needs something in there that has the keyboard, not only the window (50032) or a pane (50033)
        self._until(lambda: self.per.focused_type() not in (0, 50032, 50033), 0.4, 0.03)
        return out

    def _browse(self, hwnd: int, url: str) -> Outcome | None:
        """Type an address into a new tab of the browser that is open. None: the tab did not come up, and nothing was typed."""
        if not self._front(hwnd):
            return None
        self.input.combo("ctrl+t")

        def ready() -> bool:
            f = self.per.focus()
            return f is not None and f.ctype == effects.EDIT and not f.value and bool(_ADDRESS.search(f.name))

        if not self._until(ready, 1.0):
            return self._ended()
        self._acting()
        out = self._did(effects.act(self.per, self.input, "type", None, url, hwnd=hwnd, stop=self._cut))
        self._acted()
        if not out.ok:
            return out
        self.nav = (hwnd, P.window_title(hwnd))
        self.input.combo("enter")
        return self._bring(hwnd, 1.5)

    def _blank(self, c: Command) -> Outcome:
        """Office was started, or asked for a new document: get to it. It is taken for one only when its title says that it
        is new and has no name yet. Nothing on the start page is ever used by its place: what stands first there can be
        the file somebody worked on yesterday (seen for real: it was opened, written into and saved under another name)."""
        def now() -> tuple[str, str]:
            """What is in front ("" while that is not clear), and the title, for a start page the program's name."""
            hwnd = user32.GetForegroundWindow() or 0
            title = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", P.window_title(hwnd)).strip()
            if title in _BLANKS:
                self._were.discard(hwnd)           # the document comes up in this same window
                return "start", title
            if not _OFFICE.search(title) or hwnd in self._were or _splash(hwnd):
                return "", title
            return "new" if _NEW_DOC.match(title) else "old", title

        for way in ("esc", "esc", "name", ""):
            self._until(lambda: now()[0], 8.0)
            what, title = now()
            if self._ended():
                return self._ended()
            if what == "new":
                self.dirty = True
                return self._bring(user32.GetForegroundWindow() or 0, 1.0)
            if what != "start":
                return Outcome("failed", f'What is in front is "{title[:60]}" and not a new, empty document. Nothing was typed into it.')
            if not way:
                break
            self.settle(3.0, 0.3)                  # a start page that is still being drawn swallows the key
            self._acted()
            self.dirty = True
            if way == "esc":                       # gives an empty document in all three
                self.input.combo("esc")
            else:
                snap = self.look()
                e = next((m.element for name in _BLANKS[title] if (m := targets.resolve(snap, name)).ok), None)
                if e:
                    effects.act(self.per, self.input, "click", e, stop=self._cut, restore=self._own_pointer, show=self._show)
            self._until(lambda: now()[0] != "start", 2.0)
        return Outcome("failed", "The program's start page is still showing. Pick the blank document there by its name.")

    def _save_as(self, c: Command) -> Outcome:
        """Save the document in front under this path: open the Save As dialog with the key the program
        uses for it, put the whole path into the file name box, confirm, and wait for the file."""
        path = os.path.normpath(os.path.expanduser(c.text.strip().strip('"')) if system.save_as else c.text.strip().strip('"'))
        out = self._astray()
        if out:
            return out
        fg = user32.GetForegroundWindow() or 0
        if not re.match(system.PATH, path) or not fg or P.window_pid(fg) == self.per.self_pid:
            return Outcome("failed", f"saveas needs a full path like {system.PATH_EXAMPLE} and a document window in front.")
        old = os.path.getmtime(path) if os.path.exists(path) else 0.0
        out = self._yes(os.path.basename(path) if old else "", "覆盖已有的 {}", None)
        if out:
            return out
        if not self._front(fg):                    # (the question may have taken the keyboard)
            return Outcome("failed", f'"{system.named(fg, P.window_title(fg))[:40]}" does not come to the front. Nothing was saved.')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if system.save_as:
            self._acted()
            self.dirty = True
            return system.save_as(self, path, fg)
        proc = P.process_name(P.window_pid(fg)).lower()
        f12 = proc in ("excel.exe", "winword.exe", "powerpnt.exe", "mspaint.exe", "wps.exe", "et.exe", "wpp.exe", "visio.exe")
        if f12:
            self.input.focus_document(fg)          # a side pane may hold the keyboard
        if proc in ("excel.exe", "et.exe") and self.per.focused_type() == effects.EDIT:
            self.input.combo("enter")              # a cell still being edited swallows F12: finish the cell first
            self._until(lambda: self.per.focused_type() != effects.EDIT, 0.5)
        self._acted()
        self.dirty = True

        def another() -> int:
            """A window that came to the front over the document, once it has its title."""
            cur = user32.GetForegroundWindow() or 0
            return cur if cur not in (0, fg) and P.window_title(cur) and P.window_pid(cur) != self.per.self_pid else 0

        # the first Save As of a session can take many seconds; when nothing at all has come after four, the key was swallowed
        for secs in (4.0, 11.0):
            self.input.combo("f12" if f12 else "ctrl+shift+s")
            dlg = self._until(another, secs)
            if dlg or self._ended():
                break
            self.input.combo("esc")
        if not dlg:
            return self._ended() or Outcome("failed", "No Save As dialog came up. What is on the screen is listed now.")
        title = P.window_title(dlg)
        if P.window_class(dlg) != "#32770" or not re.search(r"另存|保存|save", title, re.I):
            return Outcome("failed", f'Instead of the Save As dialog "{title[:60]}" came up. It is waiting for an answer; nothing was saved.')
        if not self._until(lambda: self.per.focused_type() in (effects.EDIT, 50003), 6.0):
            return self._ended() or Outcome("failed", f'"{title}" is open, but its file name box does not take the keyboard.')
        self.settle(0.8)
        self.input.combo("alt+n")                  # the file name box, whatever had the focus
        self._until(lambda: self.per.focused_type() == effects.EDIT, 0.5, 0.03)
        self.input.combo("ctrl+a")
        eff = effects.act(self.per, self.input, "type", None, path, hwnd=dlg, stop=self._cut)
        if not eff.ok or (self.per.focused_value() or path).strip() != path:
            return self._ended() or Outcome("failed", f'The file name box of "{title}" does not hold the path. Nothing was saved. {eff.note}')
        self.input.combo("enter")

        def end() -> str:
            cur = user32.GetForegroundWindow() or 0
            if cur != dlg and os.path.exists(path) and os.path.getmtime(path) > old:
                return "saved"
            return P.window_title(cur) if cur not in (0, dlg, fg) else ""

        came = self._until(end, 15.0)
        if came and old and re.search(r"确认|confirm", came, re.I):
            self.input.combo("alt+y")              # "replace the existing file?": the person already said yes
            came = self._until(lambda: (got := end()) != came and got, 15.0)
        if came == "saved":
            return OK
        return self._ended() or Outcome("failed", f'{path} was not written. "{came}" is waiting for an answer.' if came else
                                        f"{path} was not written, and no message says why.")

    # ------------------------------------------------------------------ the rest
    def _say(self, c: Command) -> Outcome:
        self._acted()
        self.emit({"type": "say", "text": c.text, **self._subject(c.text)})
        return OK

    def _see(self, c: Command) -> Outcome:
        self.want_see |= c.op == "see"             # the next listing includes all text on the screen
        return Outcome("stale")

    def _clear(self, c: Command) -> Outcome:
        self.emit({"type": "clear_annotations"})
        return OK

    def _wait(self, c: Command) -> Outcome:
        return OK if self._sleep(c.amount / 1000) else STOPPED

    def _set(self, c: Command) -> Outcome:
        return self.control.settings(c)

    def _unknown(self, c: Command) -> Outcome:
        """Never "ok": the model would go on, and report as done what nobody did."""
        return Outcome("unknown", f"The app cannot carry out `{c}`. It was not run, and nothing after it was.")

    _OTHERS = {**dict.fromkeys(("tap", "dtap", "rtap", "swipe"), _tap), **dict.fromkeys(("set", "preset", "record"), _set),
               **dict.fromkeys(("minimize", "maximize"), _size), **dict.fromkeys(("look", "see"), _see),
               "type": _type, "key": _key, "keys": _keys, "scroll": _scroll, "await": _await, "await_edit": _await_edit, "folders": _folders,
               "expect": _expect, "switch": _switch, "open": _open, "blank": _blank, "saveas": _save_as, "say": _say,
               "clear": _clear, "wait": _wait}


def thin(snap: P.Snapshot) -> bool:
    """A program that draws everything itself lists next to nothing: its words have to be read off the screen."""
    return sum(e.kind != "text" and not e.zone for e in snap.elements) < 4


def unnamed(snap: P.Snapshot) -> bool:
    """Is it a new document of Office, and not a window that asks somebody to sign in?"""
    return P.window_class(snap.hwnd) in P.OFFICE and bool(_NEW_DOC.match(snap.title))


def shut(snap: P.Snapshot) -> bool:
    """There is an editor in it that says that it does not tell what stands in it: that has to be seen in the picture."""
    return any(e.kind == "edit" and not e.zone and _SHUT.search(e.name) for e in snap.elements)


_IN_CELL = re.compile(r"""([A-Z]{1,3}[1-9]\d{0,6})\s*(?:=|:|是|为)\s*["'“]?(.+?)["'”]?""")


def _splash(hwnd: int) -> bool:
    """The picture Office shows while it starts. It has a title like that of a document."""
    return P.window_class(hwnd) == "MsoSplash"


def _meant(c: Command, second: bool) -> tuple[str, int | None, str | None, str | None]:
    """The target of a command, or with `second` where it is dragged to: name, number, kind, window or group."""
    return (c.name2, c.target2, c.kind2 or None, c.within2 or None) if second else (c.name, c.target, c.kind or None, c.within or None)


def _bare(name: str) -> str:
    return targets.norm(name.rstrip(".… "))


def _nowhere(m: targets.Match, name: str) -> Outcome:
    """Why there is nothing to act on, with what comes closest or what the name could mean."""
    if m.why == "ambiguous":
        return Outcome(m.why, f'"{name}" is on screen {len(m.candidates)} times.', tuple(m.choices))
    if m.why in ("gone", "early"):
        return Outcome("stale", m.note)
    return Outcome("missing", m.note or f'"{name}" is no longer on screen.', tuple(e.line() for e in m.candidates))
