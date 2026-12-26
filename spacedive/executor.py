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
from collections import Counter, deque
from dataclasses import dataclass, replace
from typing import Callable, Sequence

from . import effects, folders, hant, launching, limits, programs, savebox, second, seeing, skills, system, targets
from . import perception as P
from .actions import DIRECT, Input, Launcher, parse_combo, person
from .commands import CLICKS, ENDS, Command, quote, shown
from .config import Config
from .fastpath import BROWSERS
from .logbook import GONE, named
from .phrases import describe
from .pointing import Pointed, bare, lies, rival
from .rollback import CHAT_APPS, MAIL_APPS, SHEETS, cuts_first, is_search_box, more_than_names, undoable
from .system import user32


RISKY = re.compile(
    r"发送|发布|发表|提交|删除|移除|清空|卸载|格式化|支付|付款|购买|下单|转账|确认订单|永久|"
    r"\b(send|post|publish|submit|delete|remove|erase|uninstall|format|pay|buy|purchase|order|transfer|"
    r"empty|discard|sign out|log out)\b" + (f"|{system.RISKS}" if system.RISKS else ""), re.I)
_SEND = re.compile(r"发送|发布|提交|确认回复|\b(?:send|submit|publish|post)\b",re.I)
_UNSENT = re.compile(r"(?:不|别|未|无需|没有?)(?:要|会|再|用|急着|直接|点[击开]?)*(?:发送|发布|提交)|\b(?:not|never|without|don.t|won.t)\s+(?:be\s+)?(?:send|submit|publish|post)\w*", re.I)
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
_PRESSABLE = (*_PUSHES, 50011, 50002, 50013)          # and a line of a menu, a box to tick, one of several
_A_NUMBER = re.compile(r"\D{0,5}\d[\d.,' ]*\D{0,5}")
_PRESSES = re.compile(r"(?:(?:ctrl|shift)\+)*(enter|space)")
_CALCULATORS = {"calculatorapp.exe", "calculator.exe", "calc.exe", "win32calc.exe"}
_A_CALCULATOR = re.compile(r"calculator|计算[器机]|小算盘", re.I)             # (the one from the store is in a window of another program)
_CLEARS = re.compile(r"clear(?: entry)?|清除(?:条目|输入|项)?", re.I)        # what its keys C and CE are called
# sites on which Enter in the box sends what is in it to a person
_CHAT_SITE = re.compile(r"WhatsApp|Telegram|Discord|Slack|Messenger|Instagram|Microsoft Teams|LinkedIn|微信|企业微信|\bQQ\b|飞书|钉钉|私信|聊天|"
                        r"\bchats?\b|direct message", re.I)
_SAVING = re.compile(r"^key (?:ctrl\+(?:shift\+)?s|f12)$|^saveas\b|保存|另存|导出|\b(?:save|export)\b", re.I)
_BUSY = re.compile(r"^(?:正在)?(?:发布|导出|保存|另存)\S{0,4}(?:\.\.\.|…)|正在(?:发布|导出|保存|另存)|\b(?:publishing|exporting|saving)\b", re.I)
_CHOICE = re.compile(r"[是否好]|确定|取消|跳过|重试|替换.*|覆盖|不保存|ok|yes|no|cancel|skip|retry|replace.*|overwrite|dontsave")
_LIST_THINGS = (50007, 50024, 50019)      # a row, a tree item, a tab: Enter opens it
_SLIDE = re.compile(r"Slide|幻灯片|投影片")
_DELETES = re.compile(r"(?:删除|delete)(?:\s*\(?&?[a-z]\)?)?", re.I)
# Typed into a console, where there is no bin: at the start of the line or after another command. ("git rm" and "docker rm" are none)
_AWAY = r"(?:rm|del|erase|rmdir|rd|remove-item|ri|clear-content|clear-recyclebin)"
_ERASES_LINE = re.compile(rf"(?:^|&|\|\|?|;|\bcmd(?:\.exe)?\s*/c|\bxargs(?:\s+-\S+)*|[({{]|\bdo|\belse|^\s*@?if\s.*?\s)\s*@?(?:sudo\s+)?(?:(?:{_AWAY}|shred|truncate|dd|mkfs\S*)(?:\s+\S|/|\s*$)|format\s+[a-z]:|"
                          r"find\s[^|;]*\s-delete\b|git\s+(?:clean\b|reset\s+--hard\b|checkout\s+(?:\S+\s+)?--\s|restore\b(?!\s+--staged\b)))", re.I | re.M)
# The same where a line is given to Windows to be carried out: the Run box, the address bar of a folder, the search of the Start menu. What is looked
# for, and where a folder lies, may hold any word. So the whole line has to be a command: such a word first and then what it is done to, or a program
# that takes commands and one behind it; and a line that hides what it says counts too
_THINGS = r"(?=[^\n]*(?:[\\*?]|\s/[a-z]\b|\s-[a-z]))"
_ERASES_HERE = re.compile(rf"""\s*["']?(?:[^"'\n]*\\)?(?:(?:(?:forfiles|start|runas|wt)(?:\.exe)?["']?\s(?:.*?[\s"'])?)?(?:cmd|command)(?:\.exe)?["']?\s*/.*?[\s"'&|(/@]{_AWAY}(?=[\s"'/]|$)|"""
                          rf"""(?:powershell|pwsh|wsl|bash|sh|wscript|cscript|mshta|start|wt)(?:\.exe)?["']?\s(?:.*?[\s"'&|;({{])?(?:{_AWAY}(?=[\s"']|$){_THINGS}|(?:remove-item|clear-recyclebin)\s|-e(?:nc\w*)?\s+[a-z0-9+/=]{{16,}})|"""
                          r"""(?:powershell|pwsh)(?:\.exe)?["']?\s.*[:.]delete\w*\s*\(|py(?:thonw?)?(?:\.exe)?["']?\s.*\b(?:rmtree|unlink|remove|removedirs|rmdir)\s*\(|"""
                          rf"""(?:reg|wmic|vssadmin|sc|wbadmin)(?:\.exe)?["']?(?=\s).*\sdelete\s|(?:schtasks|net)(?:\.exe)?["']?(?=\s).*/delete\b|diskpart(?:\.exe)?["']?\s+/s\b|robocopy(?:\.exe)?["']?\s.*\s/(?:mir|purge|move)\b|cipher(?:\.exe)?["']?\s+/w|format(?:\.com)?["']?\s+[a-z]:)|"""
                          rf"""\s*{_AWAY}(?=[\s/]){_THINGS}""", re.I)
# and what does it in a script, besides the words of a console
_ERASES_SCRIPT = {".ps1": re.compile(_ERASES_LINE.pattern + r"|\bremove-item\b|::delete\w*\s*\(|\.delete\s*\(", re.I), ".bat": _ERASES_LINE, ".cmd": _ERASES_LINE,
                  "": re.compile(rf"\.delete(?:file|folder)\b|\bcmd(?:\.exe)?\s*/c.*?[\s\"'&|(@]{_AWAY}(?=[\s\"'/])|\bremove-item\b", re.I)}
_REMARK = re.compile(r"\s*(?:@?rem\b|::|#|'|//)", re.I)
_SCRIPTS = (".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf")
_START = ("searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe")
_PRESSED = ("button", "link", "item", "menu", "tab", "check", "radio", "checkbox", "switch", "combo")
_NAMES_ONLY = ("item", "row", "tree", "tab", "link", "text")
_A_FILE = re.compile(r"^[^\\/:*?\"<>|\n]{1,120}\.(?:docx?|xlsx?|pptx?|csv|pdf|txt|md|rtf|png|jpe?g|gif|bmp|heic|webp|zip|rar|7z|mp[34]|mov|m4a|wav|flac|mkv|html?|py|js|ts|json|psd|ai|exe|msi|dmg|lnk|epub)$", re.I)
_BIN = re.compile(r"回收站|垃圾桶|废纸篓|recycle bin|trash", re.I)
# Keys that move about or edit where the keyboard is: after them it is still in the same box
_STAYS = re.compile(r"(?:(?:ctrl|shift|ctrl\+shift)\+)?(?:home|end|left|right|up|down|pageup|pagedown|backspace|delete)|ctrl\+[acsvxyz]")
_EXT = re.compile(r"\.\w{1,5}$")
# Keys that only move about or read: whether they worked shows in what comes after them
_QUIET_KEYS = re.compile(r"(?:(?:ctrl|shift)\+)*(?:up|down|left|right|home|end|pageup|pagedown)|(?:shift\+)?tab|ctrl\+[acx]|"
                         r"volumeup|volumedown|mute|playpause")
# Keys that are pressed for what opens, closes or goes away. When nothing at all changes they have not worked
# Keys that put something into the box they are pressed in
_FILLS = re.compile(r"(?:ctrl\+(?:shift\+)?v|shift\+insert)|(?:shift\+)?(?:[^\W_]|space|plus|minus|comma|period|slash|num\d|multiply|add|subtract|decimal|divide|[=,./;'\[\]\\`-])")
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
_BLANK_NAMES = {targets.norm(way + n) for names in _BLANKS.values() for n in names for way in ("", "New ", "新建")}
_OFFICE = re.compile(r" - (?:Excel|Word|PowerPoint)(?:\s*[(（].*)?$")
UNNAMED = "the document still has no name, and nothing shows that it was saved"
_NEW_DOC = re.compile(r"(?:Book|Document|Presentation|工作簿|文档|演示文稿)\s?\d+\s+(?![\w.\s])", re.I)      # not "Book 2 Notes.docx - Word"
_MOUSE = {*CLICKS, "turn", "drag", *_BY_PLACE, "scroll"}
_CHANGES = {*CLICKS, "turn", "drag", "tap", "dtap", "rtap", "swipe", "type", "replace", "key", "keys", "scroll", "saveas", "uninstall", "folders", "minimize", "maximize"}
_MOVES = {"scroll", "minimize", "maximize"}     # and of those, what changes nothing but the view
_SETTLES = {"open", "switch", "blank"}          # these wait for the window themselves
_LET_GO_OF_IT = re.compile(r"\besc|(?:取消|放弃|退出)(?:当前|这个|这次)?(?:输入|编辑|填写|修改)|^(?:取消|放弃)(?:吧|掉|了)?$|别写|不写了|(?:写|输入?|填)的(?:这个|内容|字)?不要了|\bcancel (?:it|this|typing|(?:the )?(?:edit|input|entry))", re.I)
_AS_TYPED = str.maketrans("“”„‘’‚\u00a0", "\"\"\"''' ")       # Word puts its own quotes for what was typed
_UNHEARD = ("The user has said something more since you planned this; it stands in this message. This step was not carried out. If what they said changes it "
            "or belongs before it, do that first, then this step; what they want done afterwards comes after it.")
_WHY = {"gone": "stale", "renamed": "stale", "hidden": "stale", "covered": "stale", "theirs": "stale", "silent": "unknown", "unreadable": "unknown",
        "cut": "failed", "barred": "failed"}                        # what stood in the way of an action (Effect.why), as a status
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
ABSENT = "It did not come up."                   # of a "maybe click"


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
        self.about: tuple[int, str, str] = (0, "", "")         # and for whoever asks elsewhere than beside it: the window, the control, and what is written around that
        self.mine: Callable[[], bool] = lambda: True           # may mouse and keyboard be used now? See turns.py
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


def _called(names: list[str], count: int) -> str:
    """Files, for a question about them. (Their number is there before their names: of three there may be one name only.)"""
    return "、".join(f"「{n[:24]}」" for n in names[:3]) + (f"等 {count} 个" if count > len(names[:3]) else "") if names else f"选中的 {count} 个文件" if count else ""


_THEIR_KEYS = re.compile(r"\balt\b|\balt(?=\s*\+|[a-z]\b)|截.{0,3}[图屏]|快捷键|热键|录屏|screenshot|screen shot|shortcut|hotkey", re.I)


class Executor:
    def __init__(self, cfg: Config, emit: Callable[[dict], None], per: P.Perception | None, inp: Input,
                 launcher: Launcher, control: Control) -> None:
        self.cfg = cfg
        self.emit = emit
        self.per = per                     # the agent sets it once its thread runs: that thread has to make it
        self.input = inp
        self.launcher = launcher
        self.control = control
        self.pointing: list[Pointed] = []         # what the mouse was on at each "this" of the task
        self.ours: deque[str] = deque(maxlen=60)  # the names of what the last request made or used: when one of them is selected, it was not the person
        self.lay: tuple[int, int] | None = None   # where their mouse was when we had last done something
        self.snap: P.Snapshot | None = None       # the latest look; the agent may put a lighter one in its place
        self._seen: P.Snapshot | None = None       # the latest one that was taken here, until something is done
        self.view: dict | None = None      # geometry of the last picture shown to the model
        self.pictured: tuple[int, tuple, dict] | None = None      # the window in front in it, where that was, and the same geometry
        self.last_at: list[int] | None = None      # the spot on screen it acted on last
        self._last_on: tuple = (0, None)           # in this task: the window it last wrote or clicked in, and what there: a control, or "field", what has the keyboard
        self._renaming = False             # F2 was pressed on a file: what is typed next is its new name
        self._carried: list[str] = []      # the files that were cut in a folder, and are to go where the paste comes
        self._all = 0                      # the window in which Ctrl+A was pressed, and nothing after it
        self.unheard: Callable[[], bool] = lambda: False       # have they said something that the plan being carried out does not know of?
        self.second: Callable | None = None        # looks at what is about to go where the rules are not sure of the words, see second.py
        self.once = False                          # mcp.py: a yes to money, a secret or something without a name is for one thing that is done (see _agreed_for)
        self.unsaid = lambda text: None            # mcp.py: told of what is about to go into a box for a secret, before anything is said about it
        self.apply_speed()
        self._at_hold: tuple | None = None         # where the keyboard was when somebody said "wait" while a model was writing
        self.begin()

    def apply_speed(self) -> None:
        self.glide, self.pause, self.input.typing_delay, self.glide_next = self.cfg.speeds
        self.input.chunk = 1 if self.cfg.action_speed == "deliberate" else 24

    # ------------------------------------------------------------------ one task
    def begin(self, guide_only: bool = False, draft_only: bool = False, risk: str = "", words: str = "") -> None:
        """A new task. `risk` is the word in the request that tells what a blind click or Enter does; `words` is all they asked for."""
        self.guide_only, self.draft_only, self.risk, self.words = guide_only, draft_only, risk, words
        self.input.meant = bool(_THEIR_KEYS.search(words))
        self._first = True                 # nothing was changed yet
        self._last_on = 0, None
        self.yeses: list[str] = []         # what they were asked in this task and said yes to
        self._paid: list[str] = []         # what stood there each time they said yes to a payment: the sum, and to whom
        self._now: list[str] = []          # and of those, what they said yes to in the command that is being carried out
        self._then: set[int] = set()       # the windows there were when they did
        self._after = self._led_to = None    # the last thing that was done for good on a yes: (what they were asked, its window, all windows there were then); and while a command runs, what it was before
        self._ready: tuple[str, str] | None = None         # the payment they have agreed to, and nothing was pressed since
        self._for_now: list[str] = []      # and of those, the payments that are not known for one by their words: these hold for one reply
        self.talk: list[str] = []          # what was said for this task and what they were asked, for that look
        self._looks: dict[tuple, bool] = {}        # what came of it, for the same thing once more
        self.doubted = ""                  # the last thing that look did not find to be what they ordered
        self._row = (0, "")                # the window and the thing in a list that was used last: what a menu's "Uninstall" is about
        self.filled = ""                   # what goes into the box for a secret that is being asked about
        self.pressed, self.renamed = "", False             # what stands on the button that is asked about, at the moment it is used; and is that another name than in the last look?
        self._renaming, self._all, self.hidden, self.part = False, 0, False, ""       # (part: what of a text was typed before it led into a box for a secret)
        # a text that led to a place where it has to be asked: all of it, how much of that was typed before, whether they have clicked somewhere since,
        # that place, and whether some of it went into a box for a secret
        self.half: tuple[str, int, bool, tuple, bool] | None = None
        self.shown: dict[str, str] = {}    # the lines that write something, as they may be shown and written down
        self._let: tuple | None = None     # a line, and the box for a secret into which they let it go: only Enter behind it is still asked about
        self.journal: list[tuple[str, str, str]] = []      # commands that changed something: (op, text or name, program)
        self.again = 0                            # steps that Undo knows of beside those
        self.places: list[int] = []        # the windows in which Undo would find something of it
        self.was: dict[tuple[int, str, str], str] = {}     # what stood in the cells of Excel it wrote in: by window, sheet and cell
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
        self._theirs: set[int] = system.there_now()          # all that was open when it began, and what they opened in between: never written anew (`_were` is, at each look)
        self.excused = 0.0                         # what the person pressed up to then was forgiven: they told us to go on
        self.invited = False                       # and that was said in the window that is in front
        self.new_batch()
        self.grace()

    def new_batch(self) -> None:
        """A new reply, written with the present screen in view: what the last one led up to is over."""
        self.approved = self.dirty = self.scrolled = False       # (scrolled: a tap was refused because they have)
        self._agreed = ("", "")            # what they said yes to: the question, and the control it was about
        self.yeses = [y for y in self.yeses if y not in self._for_now]
        self._for_now = []
        self._prev_op = ""                 # the command before this one in the same reply
        self.doubt = ""                    # a paste that showed nothing: `done` needs more than that
        self.base: P.Snapshot | None = None        # the look it was written on; see _planned_on
        self._known: set[int] = set()      # windows it knows about: that one, and those opened or named since
        self._menus: set[int] = set()      # the same for menus and other popups
        self._were: set[int] = set()       # all windows that were there when it began
        self._led = self._left = False     # it did something that may take the keyboard elsewhere; it pressed Escape or closed a window
        self._filling: tuple | None = None         # the box for a secret that is being filled key by key, on a yes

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

    def return_to(self, hwnd: int, theirs: bool = False) -> bool:
        """Back to the window an earlier task was done in. False when it is not to be had: then nothing may be pressed,
        because Undo would take back somebody's work in another one. `theirs`: they have been at work there themselves since."""
        t0 = time.perf_counter()
        there = bool(hwnd) and bool(user32.IsWindow(hwnd)) and P.window_pid(hwnd) != self.per.self_pid and self._front(hwnd)
        if there:
            self.input.focus_document(hwnd)
            self.settle(0.6)
            if not theirs and P.window_class(hwnd) in _FOLDERS and self.per.focused_type() == effects.EDIT and not is_search_box(self.per.focused_name()):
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
        "done", "unclear" (pressed, but nothing shows that it worked), "stopped", or "" when it takes a model to judge: when nothing
        was pressed, or they did something themselves meanwhile (`h["mixed"]`). `h["pressed"]` is how often it was then: that is not done again."""
        since, went = time.monotonic(), True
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
        if times is None and more_than_names(h.get("journal") or []):
            return ""                              # one was deleted, one renamed: the old name was back after one Undo, and it said that all was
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
        before = had = names(snap) if folder else None
        while n < (25 if times is None else times + lost) and idle < 2 and (went := self._undo_once(n + 1, hwnd, since, still=not folder)):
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
        if self._ended() or went is None:
            h["pressed"], h["held"], h["mixed"] = pressed + n, bool(holds), went is None
            return "stopped" if self._ended() else ""
        if at and n:                               # (all of the eight folders were gone, the window still showed them, and they were asked to look for themselves)
            mine = [t for t in tokens if any(among(t, name) for name in had or ())]
            back = (lambda now: not any(among(t, name) for t in mine for name in now)) if mine else (lambda now: n == times and now != had)
            if self._until(lambda: (now := names(snap)) is not None and back(now), 1.5):
                return "done"
        shown = not (snap.partial or snap.stale) and bool(targets.diff(first, snap))
        return "done" if (gone(snap) if holds else n == times and shown) else "unclear"

    def _undo_once(self, n: int, hwnd: int, since: float, still: bool = True) -> bool | None:
        """None: `since` this began they have clicked or typed there themselves, and the next Undo would be of that. ("Wait" and "go on" are nothing.)"""
        out = self._interrupted()
        if not self._ended() and system.pressed_since(since) and system.pressed_since(since, [hwnd]):
            return None
        if out and out.status != "stale" or not (self._front(hwnd) if out else self._front_window() == hwnd):       # (they said "go on" from a chat)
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
        if cuts_first(h["journal"]):
            return ""                              # the words were gone after one Undo, and what they had replaced was not back
        writing = [(op, what) for op, what, _ in h["journal"] if op == "type" or op == "key" and what == "enter"]
        written = "".join(what if op == "type" else "\n" for op, what in writing)
        plain = lambda s: re.sub(r"\r\n?", "\n", s).translate(_AS_TYPED).replace("...", "…")  # noqa: E731
        written = plain(written)
        near = lambda: self.per.text_before_caret(2 * (_CARET + len(written)))  # noqa: E731  (twice: a line may end in two characters)
        now = near() if where == hwnd and before is not None and tokens else None
        # Where the task went to another place before it wrote (the end of the document), the caret does not come back to where it was before: then
        # it is over when what stands before what was written is all there is. Once more would take back what they have written there themselves
        rest = plain(now)[:-len(written)] if now and written and plain(now).endswith(written) else None
        back = lambda s: s is not None and (s[-_CARET:] == before or rest is not None and plain(s)[-_CARET:] == rest[-_CARET:])  # noqa: E731
        if back(now) and h.get("pressed"):
            return "done"                          # they stopped it when it was through already
        if not now or not now.rstrip().endswith(tokens[-1][-20:]) or back(now):
            return ""
        n, since, went = 0, time.monotonic(), True
        # (Word had corrected something in it, and what stood there before was not seen: it is over when its first words are gone, for the next step would be theirs)
        seen = rest is not None or bool(before and before.strip()) and plain(before)[-20:] in plain(now or "")
        there = lambda s: seen or s is None or plain(tokens[0])[:12].casefold() in plain(s)[-len(written) - 30:].casefold()  # noqa: E731
        known = there(now)
        while not back(now) and n < len(writing) + 2 * known and (not n or there(now) or not known) and (went := self._undo_once(n + 1, hwnd, since)):      # (a correction made by Word itself is a step too)
            n += 1
            now = near()
        self.emit({"type": "log", "text": f"rollback: {n} undo, by the caret"})
        self.dirty = True
        if self._ended() or went is None:
            h["pressed"], h["mixed"] = h.get("pressed", 0) + n, went is None
            return "stopped" if self._ended() else ""
        return "done" if back(now) else "unclear"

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
        if q in skills.POINTED:
            p, e = self._pointed(q)
            sure = e in rows and "[selected]" not in e.state and rival(p, e, self.snap, self.ours) is None
            return e.id if sure else None          # (what is selected: a key does it)
        exact = [e for e in rows if e.name.casefold() == q]
        if len(exact) == 1:
            return exact[0].id
        stems = [e for e in rows if e.name.casefold().rsplit(".", 1)[0] == q]
        return stems[0].id if len(stems) == 1 and not exact else None

    def _pointed(self, word: str) -> tuple[Pointed | None, P.Element | None]:
        """What they pointed at when they said that."""
        points = [p for p in self.pointing if p.word == word] or (self.pointing if len({p.at for p in self.pointing}) == 1 else [])
        one = points[0] if points and len({p.at for p in points}) == 1 else None
        return one, one.find(self.snap) if one else None

    def torn(self, clause: str) -> bool:
        """The mouse is on one file and another is selected: "this" can be either."""
        for p in self.pointing if self.snap else ():
            e = p.find(self.snap) if p.word in clause else None
            other = rival(p, e, self.snap, self.ours) if e is not None else None
            if other is not None and not lies(p, other, self.ours):
                return True
            if e is None and p.word in clause and p.name and p.anew is not False:
                return True                        # it is in another window, or not listed any more: not what happens to be selected here
        return False

    def item_name(self, item: int) -> str:
        return next((e.name for e in self.snap.elements if e.id == item), "") if self.snap else ""

    def is_app(self, name: str) -> bool:
        L = self.launcher
        n = L.canonical(name)
        return bool(L.is_url(name) or L.site(name) or L.is_uri(name) or os.path.exists(name) or n in DIRECT or L.find_app(name)
                    or L.find_window(name, self.windows()))

    def is_window(self, name: str) -> bool:
        return self.launcher.find_window(name, self.windows()) is not None

    def program(self, name: str) -> str:
        """The full name of the one installed program that is called this, or ""."""
        one, _ = programs.find(name, self.launcher.installed())
        return one.name if one else ""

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

    def _scrolled(self, *pts: tuple[int, int]) -> Outcome | None:
        """Scrolling stops nothing, but what a picture showed at a place may lie somewhere else once they have scrolled in that window: then it
        is looked whether it does. (They may be reading in another part of it.)"""
        v = self.view
        over = [hwnd for p in pts if system.scrolled_since(v.get("at", float("inf")), hwnd := self.per.window_at(*p))]
        if not over:
            return None
        if any(system.scrolled_since(time.monotonic() - 0.25, hwnd) for hwnd in over):
            self._sleep(0.25)                      # it may still be on its way there
        now = self.per.screenshot(v["of"], self.cfg.vision_max_edge, jpeg=True) if "of" in v else None
        if now and not seeing.has_moved(v["b64"], now["b64"], [((x - v["left"]) * v["w"] / v["win_w"], (y - v["top"]) * v["h"] / v["win_h"]) for x, y in pts]):
            return None
        self.scrolled = True
        return Outcome("stale", "The user has scrolled there since the picture was taken; look again before tapping.")

    # ------------------------------------------------------------------ the person always wins
    def grace(self) -> None:
        """The person's hand may still be on the mouse for a moment: that is not taking over."""
        self._task_started = time.monotonic()
        self.pictured, self.touched_at = None, []

    def go_on(self) -> None:
        """They said "go on" before we had come to stand still: what they did until now was no taking over."""
        self.excused, self.invited = time.monotonic(), True

    def user_touched(self) -> bool:
        """Has the person clicked somewhere, or pressed a key? Then it is their turn. To move the mouse is no such sign: they may
        look around with it while we work. Asked by the task between two commands, and by another thread while a model is
        waited for."""
        if not self.input.hand.acquire(blocking=False):
            return False                           # our own hand is in the middle of something
        try:
            return self._touched()
        finally:
            self.input.hand.release()

    def _touched(self) -> bool:
        now, since = time.monotonic(), max(self._task_started, self.excused) + system.STILL_ASKING      # (a key may still be on its way up)
        if person.last > since:
            self.touched_at = list(self.input.cursor())
            return True
        if now < since or person.works or now - self.input.last_inject < 0.18:           # (keys we pressed ourselves may still read as down)
            return False
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in _WATCH)

    # ------------------------------------------------------------------ where things are on screen
    def _field(self) -> list[int] | None:
        """The box that has the keyboard, if it is a real one in the window in front and not the window itself."""
        r = self.per.focus_rect()
        fg = user32.GetForegroundWindow() or 0
        if r and fg and 6 < r[2] - r[0] and r[3] - r[1] < 1200:
            l, t, rr, b = P.window_rect(fg)
            inside = l - 4 <= r[0] and r[2] <= rr + 4 and t - 4 <= r[1] and r[3] <= b + 4
            whole = (r[2] - r[0]) > 0.7 * (rr - l) and (r[3] - r[1]) > 0.5 * (b - t)
            if inside and not whole:
                return list(r)
        return None

    def _where(self) -> list[int] | None:
        """The spot a keyboard action applies to: the box with the keyboard, else the top of the window in front."""
        r = self._field()
        return [r[0] + min(40, (r[2] - r[0]) // 2), (r[1] + r[3]) // 2] if r else self.window_top()

    def window_top(self) -> list[int] | None:
        """A spot on the window in front where words about that window can sit: by its title, towards
        the left, clear of the orb that lives at the top centre of the screen."""
        fg = user32.GetForegroundWindow() or 0
        if not fg or P.window_pid(fg) == self.per.self_pid:
            return None
        l, t, r, b = P.window_rect(fg)
        return [max(l, 0) + min(380, (r - l) // 4), max(t, 0) + 52] if r - l > 40 else None

    def front(self) -> list[int] | None:
        """Where the window in front is, unless it is one of ours or the desktop."""
        fg = user32.GetForegroundWindow() or 0
        if not fg or P.window_pid(fg) == self.per.self_pid or P.window_class(fg) in ("Progman", "WorkerW"):
            return None
        r = list(P.window_rect(fg))
        return r if r[2] - r[0] > 40 else None

    def place(self, text: str = "", said: Command | None = None) -> dict:
        """See _place. Where words stand is never a reason for them not to come up: a question that was lost here was not asked."""
        try:
            return self._place(text, said)
        except Exception as e:  # noqa: BLE001
            self.emit({"type": "log", "text": f"no place found for the words: {e!r}"})
            return {}

    def _place(self, text: str, said: Command | None) -> dict:
        """What words are about, for them to appear beside it: the thing the model named with them, else the control that shows the
        figure or the name they quote, else what was just written in or clicked. When it is none of these, only which window is in front:
        a guess (the list in it, its middle) put them on top of what was being read."""
        fg, window = user32.GetForegroundWindow() or 0, self.front()
        front = {"win": window} if window else {}
        named = self._listed(said) if said and (said.name or said.target is not None) else None
        e = named.element if named else None
        if (e is None or not self.per.still_there(e)) and self.snap:
            e = targets.about(text, self.snap.elements)
            e = e if e is not None and self.per.still_there(e) else None
        if e is not None:
            return {"rect": list(e.rect), **front}
        hwnd, thing = self._last_on
        if thing is None or hwnd != fg or self.per.draws_itself(fg):
            return front
        rect = self._field() if thing == "field" else list(thing.rect) if self.per.still_there(thing) else None
        return {"rect": rect, **front} if rect else front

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
        # A button they held down before they asked is in the way of our mouse, and of nothing else. That is over when they let go of it.
        held = not asked and not (touched := self.user_touched()) and self._doing[0] in _MOUSE and system.dragging()
        if not (asked or held or touched) or not self.control.stand_still(asked):
            return "ok"
        if self.control.state != "paused":         # (a spoken "wait" has already said so)
            self.emit({"type": "paused", "why": "asked" if asked else "user", "at": self.last_at, "moved": [] if asked else self.touched_at})
        was = asked and self._at_hold or self._here()      # as we leave it, or as it was when they said so: a model may have been writing
        self._at_hold = None
        # When a click or a key of theirs is what stopped us, all this is already as they have made it, and what they drop may lie at a place in a picture
        theirs, since = not asked and (not held or self._doing[0] in _BY_PLACE) or person.last > max(self._task_started, self.excused), time.monotonic()
        self.control.set_state("paused")
        try:
            while not self.control.resume.wait(0.1):
                if self.control.stop.is_set() or self.control.quit.is_set():
                    return "stopped"
                if held and not self.control.hold.is_set() and not system.pressed_since(since):
                    break
        finally:
            self.control.in_pause = False
        if self.control.stop.is_set():
            return "stopped"
        if self.control.preempt:
            return "preempted"
        theirs = theirs or system.pressed_since(since)
        if theirs:
            self._theirs |= system.there_now() - self._mine
        self.grace()
        self.control.set_state("working")
        # They have done nothing, the same window is in front, the same control has the keyboard and the caret is where it was
        # when they said "wait": the next command is still the right one. Anything else, and the screen has to be looked at again.
        return "ok" if not theirs and self._here() == was and not self._in_our_bar() else "resumed"      # (from there it cannot be told where they have been)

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
        follows, if the caret is still where it was. When they clicked or typed in between it may not be."""
        touched = self.user_touched()
        if touched or self.control.hold.is_set():
            at, since = self._caret(), time.monotonic()
            if self._alive() not in ("ok", "resumed") or touched or system.pressed_since(since) or self._caret() != at:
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
            return Outcome("stale", "The user took over for a moment; the screen may have changed. What they did has to stay: Undo would take that back first.")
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
        what = self._until(look, self._acted_at + wait - time.monotonic()) or ""
        if what.endswith('""'):                    # without a name: mostly one that is just going or coming, as after an uninstaller
            self._until(lambda: look() != what, 0.8)
            what = look()
            if what.endswith('""') and not any(e.kind in ("button", "edit", "link") for e in self.per.snapshot(self._shape()[0]).elements):
                return ""
        return what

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
        # (it said "Nothing was typed" here, of the Ctrl+S that was held back, and the number that did stand in the file was typed once more: "2020")
        way = ("\nThe next line was held back. What the lines before it did stands: do not type that again. If the window only got in the way, close it, "
               "and go on in the same reply with the lines that were dropped."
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
        """The control a command means, on the screen as it is now, or why there is none. (It may have been waited for, and what has come up
        with it be a window in which nothing is pressed.)"""
        e, out = self._found(c, listed, second)
        no = effects.refused(self.per, self.input, e.hwnd) if e is not None else None
        return (None, Outcome("failed", no.note)) if no else (e, out)

    def _found(self, c: Command, listed: targets.Match | None, second: bool) -> tuple[P.Element | None, Outcome | None]:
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
        if c.op in _CHANGES and not (c.op == "key" and _FILLS.fullmatch(c.text)):
            self._filling = None
        if self.half and c.op in _CHANGES and not (c.op == "type" and c.text == self.half[0]):
            self.half = (*self.half[:2], True, *self.half[3:]) if c.op == "click" else None
        if self._let and c.op in _CHANGES and not (c.op == "type" and c.text == self._let[0]):
            self._let = None
        self._now, self._led_to = [], self._after
        if not self.caret[0] and (c.op == "type" or c.op == "key" and c.text == "enter") and self.per.focused_type() == effects.DOCUMENT:
            self.caret = (front, self.per.text_before_caret(_CARET))
        res = self._execute_inner(c, upcoming)
        did = res.ok if res.effect is None else res.effect.sent
        if c.op in _CHANGES and (did or res.status not in ("missing", "stale")):
            self._ready = None
            self._after = (self._now[-1], self.control.about[0], self._then) if did and self._now and self.once else None
        if did and c.op in _CHANGES and not self.guide_only:
            if self._first:                        # what an earlier request made is no longer "just now"
                self._first = False
                self.ours.clear()
            self.ours.extend(bare(n) for n in (*c.text.split("\n"), c.name, c.name2, self._used or "") if n.strip())
            self.lay = self.input.cursor()
        if c.op in ("open", "switch", "maximize", "minimize") and res.ok:
            top = self.window_top()                # the words about a window go onto that window
            if top:
                self.last_at = top
                self.emit({"type": "at", "x": top[0], "y": top[1]})
        if self.once and did and self.alters(c):
            self.approved = False                  # (what was agreed to is as it was only until something is changed)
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
        if not self.guide_only and c.op in _CHANGES | _SETTLES and not self.control.mine():
            return STOPPED
        if self.guide_only:
            if c.op in (*CLICKS, "turn"):
                c = Command("point", name=c.name, target=c.target, kind=c.kind, within=c.within)
            elif c.op in ("tap", "dtap", "rtap"):
                pos = self._to_screen(*c.xy)
                if pos is None:
                    return Outcome("stale")
                if out := self._scrolled(pos):
                    return out
                x, y = pos
                self.emit({"type": "annotate", "rect": [x-22, y-18, x+22, y+18], "text": "这里"})
                self._acted()
                return OK
            elif c.op not in {"point", "say", "see", "look", "clear", "expect", *ENDS}:
                self.emit({"type": "say", "text": "没定位到目标，已保持画面不动。"})
                return Outcome("refused")
        # An explicit draft-only constraint outranks a proposed confirmation.
        # ("填写银行卡号 6222…，不提交" says what it leaves alone.)
        if self.draft_only and (c.op == "confirm" and _SEND.search(_UNSENT.sub("", c.text)) or c.op == "key" and (self._on_send(c.text) or self._own_send_key(c.text))
                                or c.op == "key" and c.text in _SEND_KEYS and self._may_send(user32.GetForegroundWindow() or 0, c.text)
                                and not (c.text == "enter" and self.per.focused_type() in (*_LIST_THINGS, 50003))):      # it only picks something
            return self._drafted()
        if c.op in ("type", "replace") and (out := self._astray() or (self._in_a_search_box() if c.op == "type" else None)):
            return out                             # (before a word of it is shown: nobody knows what it was meant for)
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
        elif c.op in ("type", "replace", "key", "keys", "scroll", "folders"):
            at = self._where()                     # the words about a keystroke go where the keystroke goes
        if at:
            self.last_at = at
        if c.op in ("type", "replace") or e and c.op in (*CLICKS, "turn", "point"):
            self._last_on = user32.GetForegroundWindow() or 0, "field" if e is None else e
        told = self._as_told(c)
        self.emit({"type": "action", "text": str(told), "label": describe(told, e.name if e else ""), "progress": self.progress, "at": at})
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
            if c.mode == "pay" and self.unheard():
                return Outcome("stale", _UNHEARD)
            nxt = next((x for x in upcoming if x.op in (*CLICKS, "turn") and not x.maybe), None)      # what the question is about
            m = self._listed(nxt) if nxt else None
            if self.once and not self.dirty and self.base and self.base.hwnd and not self._front(self.base.hwnd):         # (they said yes in a chat, and that is in front now)
                return Outcome("failed", f'"{self.base.title[:40]}" does not come to the front.')
            hwnd = self._front_window()
            ask = c.mode == "pay" or self.once and not limits.serious(c.text) or self._must_ask(c.text)       # (names that cost money are more than a list can hold: of 60 it knew 39.
            #                                                                                                    An agent writes it where a button does not tell, in whatever language)
            if ask is not True:
                return ask or OK                   # (the command it is about is looked at by itself)
            known = c.mode != "pay" or limits.costs(c.text)
            if m and m.element:
                m = replace(m, element=self._afresh(m.element))
            if c.mode == "pay":
                if m and m.element:
                    c = replace(c, text=limits.with_price(c.text, m.element.name))
                self.doubted = c.text              # (silence is no yes to it: Agent._ask knows no more names than the rules do)
            self._at_yes = None if self._in_our_bar() else self._aimed()        # (what the window behind it would do cannot be asked)
            # (when nothing was pressed since they agreed to the very same, the button had only been missed)
            if not (c.mode == "pay" and self._ready == (c.text, self.words)) and not self._asked(
                    c.text, m.element.rect if m and m.element else None, on=self._on(m.element) if m and m.element else (hwnd, "", "")):
                return self._refused("已取消")
            self._ready = (c.text, self.words) if c.mode == "pay" else None
            if self._in_our_bar():
                self._front(hwnd)                  # the yes was typed there: the keyboard goes back to what it is about
            if not known:
                self._for_now += [c.text, "付款：" + c.text]        # (so that the button after it, which may say 立即支付, is known for what they agreed to,
                c = replace(c, text=self._for_now[-1])             # and not what is paid to somebody else later on)
                self.yeses.append(c.text)
            self.approved, self._agreed = True, (c.text, m.element.name if m and m.element else "")
            return OK
        do = self._OTHERS.get(c.op)
        return do(self, c) if do else self._unknown(c)

    # ------------------------------------------------------------------ the mouse
    def _click(self, c: Command, listed: targets.Match | None) -> Outcome:
        """The clicks and `turn`. When it turns out at the last moment that the control has gone or become another
        one, it is looked for once more."""
        if c.op != "turn" and targets.norm(c.name or (listed.element.name if listed and listed.element else "")) in _BLANK_NAMES and self._start_page():
            return self._blank(c)                  # whatever language the program speaks, and without waiting until it is drawn
        for last in (False, True):
            e, out = self._find(c, listed)
            if e is None:
                return Outcome("ok", ABSENT) if c.maybe and out.status == "missing" else out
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
        # (a file called 提交版本.docx is not taken for what is done with it)
        names = ("删除" + self._along(e),) if _BIN.search(hant.plain(onto.name)) else (e.name, onto.name)
        return self._use(e, lambda: effects.drag(self.per, self.input, e, onto, stop=self._cut, base=self._before,
                                                 restore=self._own_pointer, show=lambda x, y: self._show(x, y, onto.center)), *names)

    @staticmethod
    def _along(e: P.Element) -> str:
        """A file that is dragged takes all those along that are selected with it."""
        names, count = folders.selected(e.hwnd) or ([], 0) if "selected" in e.state and P.window_class(e.hwnd) in _FOLDERS else ([], 0)
        return _called([e.name, *(n for n in names if n != e.name)], count) if count > 1 else f"「{e.name}」"

    def _use(self, e: P.Element, act: Callable[[], effects.Effect], *names: str) -> Outcome:
        """Everything that is done to a control goes through here: the person's yes, the pointer, the action, its proof."""
        if self.draft_only and any(_SEND.search(hant.plain(n)) for n in names):
            return self._drafted()
        risk = self._risk_of(e, *names)
        if risk:
            e, was = self._afresh(e), e
            names = tuple(e.name if n == was.name else n for n in names)
            risk = self._risk_of(e, *names) or risk
            self.pressed, self.renamed = e.name, e.name != was.name
        covered = bool(risk and self._covered) and e.hwnd == self._covered[1] and _bare(risk) in self._covered[0]
        whose = self._whose(risk, e)
        goes = lambda: (self._risk_of(e, *names), self._along(e) if self._a_file(e) else "") if limits.takes_away(risk) else ()  # noqa: E731
        going = goes()
        out = self._yes("" if covered else risk, "{}" + whose, e.rect, self._on(e) if risk else None)
        if out:
            return out
        if whose and self._whose(risk, e) != whose or goes() != going:
            return Outcome("stale", "What is selected now is not what the user was asked about. Nothing was pressed. Look again.")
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

    def _risk_of(self, e: P.Element, *names: str) -> str:
        """What there is to be asked about when this is pressed, or ""."""
        if self._a_file(e):                        # 购买清单.xlsx is no order to pay
            names = tuple(n for n in names if n != e.name)
        if e.kind in ("edit", "combo", "tab"):     # to go to a field or a page does nothing yet
            names = ()
        names = tuple(n for n in names if not limits.only_shows(n, e.kind in ("button", "menu")) and not (_CLEARS.fullmatch(hant.plain(n).strip()) and self._calculates(e.hwnd)))
        if e.kind in ("link", "item", "row", "tree", "text", "image", "group"):
            names = tuple(n for n in names if not limits.only_a_price(n) and (e.kind in ("link", "image") or not limits.only_told(n)))
        # a picture without a name, in a task that speaks of paying or deleting, may be just the button for that
        named = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n) if re.search(r"\w", n) else self.risk for n in names]
        risk = next((n for n in named if RISKY.search(hant.plain(n)) or limits.serious(n)), "") or system.overwrites(e)
        known = system.really(self, e.hwnd, e.name, risk)
        if known == risk and e.kind in ("button", "link", "menu") and limits.for_good(e.name, self._over(e)):
            known = "永久删除"
        if known == "付款" != risk and not self.once:           # (an agent is told the sum anyway)
            told = self._beside(e)
            if not any(limits.same_payment(told, was, "") for was in self._paid):
                known = limits.with_price(known, told)          # it is not the sum or not the payee that they saw when they agreed
        return self._named_risk(known, e.hwnd)

    @staticmethod
    def _calculates(hwnd: int) -> bool:
        program = P.process_name(P.window_pid(hwnd)).lower()
        return program in _CALCULATORS or program == "applicationframehost.exe" and bool(_A_CALCULATOR.fullmatch(hant.plain(P.window_title(hwnd)).strip()))

    def _over(self, e: P.Element) -> str:
        """What is written over this button, near enough to be its question: a page asks in no window of its own."""
        l, t, r, b = e.rect
        far = 12 * (b - t)
        return "\n".join(x.name for x in (self.snap.elements if self.snap else ()) if x.hwnd == e.hwnd and x.kind in ("text", "group")
                        and t - far < x.rect[1] and x.rect[3] <= t + 4 and x.rect[0] < r + far / 3 and x.rect[2] > l - far)

    @staticmethod
    def _a_file(e: P.Element) -> bool:
        """A line in a list of files, whose name says nothing of what is done with it."""
        return e.kind in ("item", "row", "tree") and P.window_class(e.hwnd) in (*_FOLDERS, _DIALOG) or e.kind in _NAMES_ONLY and bool(_A_FILE.search(e.name.strip()))

    def _named_risk(self, risk: str, hwnd: int) -> str:
        """What is lost says which: "不保存「周报 - Word」", "永久删除「a.txt」". A yes is then for that one and not for the next."""
        if risk not in ("永久删除", "不保存") and not limits.loses_unsaved(risk) or "「" in risk:
            return risk
        home = system.belongs_to(hwnd)
        if risk == "永久删除":
            names, count = folders.selected(home) or ([], 0) if P.window_class(home) in _FOLDERS else ([], 0)
            return risk + _called(names, count)
        return f"不保存「{document(P.window_title(home))}」" if P.window_title(home) else risk

    def unsaved(self, question: str) -> list[str]:
        """The documents that a question about saving was about: the one in front, and those of the programs it names."""
        front, out = system.belongs_to(self._front_window()), []
        for hwnd, title in ((front, P.window_title(front) if front else ""), *((w.hwnd, w.title) for w in self.windows())):
            name = document(title)
            parts = [x for x in re.split(r"\s+[-–—]\s+", name) if len(x) > 1]
            if name and (hwnd == front or any(x.casefold() in question.casefold() for x in parts)) and name not in out:
                out.append(name)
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
            self._linger = 0.0 if eff.evidence in ("focus_moved", "value_matches") and eff.clear else 0.03 if effects.drawn(self.per, user32.GetForegroundWindow() or 0) else 0.22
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
        there = [e for e in self.base.elements if e.kind != "text" and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]]
        under = [e.name for e in there]
        if self.draft_only and (not under or any(_SEND.search(hant.plain(n)) for n in under)):
            return self._drafted()
        # several taps planned from one picture may run in a row, as long as the same window
        # is still in front; anything that opens another window ends the batch
        if not self.dirty:
            self._front(self.base.hwnd)
        if self.base.hwnd and self._front_window() != self.base.hwnd:
            return Outcome("stale", "A different window is in front now; look again before tapping.")
        if out := self._scrolled(*pts):
            return out
        # (what lies around it, a page called 付款方式 say, is not what is pressed)
        size = lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1])  # noqa: E731
        small = min(there, key=size, default=None)
        pressed = [e for e in there if e is small or e.kind in _PRESSED]
        risk = next((r for e in pressed if (r := self._risk_of(e, e.name))), "" if pressed and pressed[0].kind in _PRESSED else self.risk)
        if risk and small and self.once:
            small, now = self._afresh(small), {e.key: e for e in self.snap.elements if e.key}
            risk = next((r for e in pressed if (r := self._risk_of(now.get(e.key, e), now.get(e.key, e).name))), risk)
        out = self._yes(risk, "{}", rect, self._on(small) if small else (self.base.hwnd, "", ""))
        if out:
            return out
        self._glide_to(x, y)
        out = self._interrupted() or self._scrolled(*pts)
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
    def _on(self, e: P.Element) -> tuple[int, str, str]:
        """What a question is about, for `Control.about`. (A menu gets another handle each time it is opened: it goes by the window it hangs off.)"""
        return self.base.hwnd if e.popup and self.base else e.hwnd or self._front_window(), e.name, self._beside(e)

    def _afresh(self, e: P.Element) -> P.Element:
        """The same thing as it stands at this moment, and with it the look on what is around it. An agent lets a minute pass before it asks, and they let one pass
        before they agree: by then there may be another sum on the button, or beside it."""
        if not self.once:
            return e
        if not self.dirty and self.base and self.base.hwnd:
            self._front(self.base.hwnd)            # (they agreed in the chat, and that is in front now)
        return next((x for x in self.look().elements if x.key and x.key == e.key), e)

    def _beside(self, e: P.Element) -> str:
        """What is written around a button, in the order in which one reads it: the sum and the payee stand there, or what the box says that asks. Where there
        is more than one can read, sums come first, then what was filled in, and small print last."""
        (l, t, r, b), near = e.rect, []
        for x in self.snap.elements if self.snap else ():
            told = self._filled_in(x) if x.kind in ("edit", "combo") else x.name if x.kind in ("text", "group", "item", "row") else ""
            if x.hwnd == e.hwnd and told.strip() and told != e.name:
                up, side = max(t - x.rect[3], x.rect[1] - b, 0), max(x.rect[0] - r, l - x.rect[2], 0)
                if up < 12 * (b - t) and side < max(400, r - l):
                    told = re.sub(r"\s+", " ", told).strip()[:80]
                    box, sum_ = x.kind in ("edit", "combo") and ": " in told, limits.priced(told) or _A_NUMBER.fullmatch(told.rsplit(": ", 1)[-1])
                    near.append((0 if sum_ else 4 if len(told) > 40 else 1 if box else 2 if re.search(r"\d", told) else 3, up + side / 3, x.rect[1], x.rect[0], told))
        kept, room = [], 160
        for one in sorted(near):
            called = one[4].rstrip(":： ")
            if len(one[4]) <= room and not any(k[4].rstrip(":： ") == called or k[4].startswith(called + ": ") for k in kept):           # (the label of a box stands beside it once more)
                kept.append(one)
                room -= len(one[4])
        return "，".join(k[4] for k in sorted(kept, key=lambda k: k[2:4]))

    def _around(self, box: P.Probe, fg: int, paid: bool = False) -> tuple[str, str]:
        """What stands around a box for a secret in which Enter follows, and what tells that this is about paying or deleting: their order, the window, or a button in it. Else ("", "").
        `paid`: only what is written there counts, and only when it speaks of money."""
        e = self._afresh(P.Element(0, "edit", box.name, box.rect, raw=box.raw, key=box.key, ctype=box.ctype, hwnd=fg))
        told = self._beside(e)
        buttons = (x.name for x in (self.snap.elements if self.snap else ()) if x.kind == "button" and x.hwnd == e.hwnd)
        deed = next((x for x in ("" if paid else self.risk, P.window_title(fg), told, *buttons) if x and (limits.costs(x) if paid else limits.pays_or_deletes(x))), "")
        return told if deed else "", deed

    @staticmethod
    def _filled_in(x: P.Element) -> str:
        """A box and what stands in it, as a question may show it. Not what is looked for or gone to; and where it may be for a secret, or cannot be told, the name alone."""
        name, value = x.name.strip(), str(x.value or "").strip()
        if not value or is_search_box(name) or _is_address(x):
            return ""
        if "•" in value or not limits.to_be_seen(name, value):
            return name[:30]
        return f"{name[:30]}: {value}" if name and name != value else value

    def _agreed_for(self, what: str) -> list[str]:
        """What they have said yes to, as far as it holds for this. In the app they see each question beside the thing itself, and one yes is for the
        errand. An agent passes it on from a chat: there a yes to money, a secret or something without a name is for one thing that is done, and
        for the box in which the program itself asks once more whether it is to be gone for good."""
        if not (self.once and limits.each_time(what)):
            return self.yeses
        hwnd, there = self.control.about[0], self._led_to
        again = there and limits.gone_for_good(what) and hwnd != there[1] and hwnd not in there[2] and (hwnd == self._opened or system.belongs_to(hwnd) == system.belongs_to(there[1]))
        return self._now + ([there[0]] if again else [])

    def _yes(self, risk: str, question: str, rect, on: tuple[int, str, str] | None = None) -> Outcome | None:
        """None when nothing is at stake or the person agrees. A yes given before holds for one action. `on`: see Control.about."""
        what = question.replace("{}", risk, 1)     # (a file may be called {draft}.docx)
        self.control.about = on or (self._front_window(), "", "")
        ask = self._must_ask(what) if risk and not self._given(what) else False
        self.approved = False
        if isinstance(ask, Outcome):
            return ask
        if not ask or self._asked(what, rect, on=on):
            return None
        out = self._refused("已取消")
        if out.status == "refused" and not self.control.preempt:
            system.given_up(self, what)
        return out

    def _must_ask(self, what: str) -> bool | Outcome:
        """Has this to be asked first? A second look takes two seconds: what they say in those counts as well, and an Outcome tells
        that they said stop or took over, or that the plan was made before the last thing they said ("账户信息也不要保留", with the
        uninstaller's button about to be pressed)."""
        while True:
            if self.unheard():
                return Outcome("stale", _UNHEARD)
            said, t0 = len(self.talk), time.perf_counter()
            if self._worth_asking(what):
                return True
            out = self._interrupted() if time.perf_counter() - t0 > 0.1 else None
            if out or len(self.talk) == said:
                return out or False

    def _whose(self, risk: str, e: P.Element) -> str:
        """「微信」, for an "Uninstall" that does not say of what: in the list of programs every row has the same button, and its menu
        names none. Which row it was decides whether that is what they ordered. And the files, for the "Delete" of a folder's menu."""
        if risk and _DELETES.fullmatch(risk.strip()) and P.window_class(self.base.hwnd) in _FOLDERS:
            names, count = folders.selected(self.base.hwnd) or ([], 0)
            return _called(names, count)
        row = self._row_of(e)
        if row:
            self._row = (self.base.hwnd, row)
        home, row = self._row
        return f"「{row}」" if row and risk and limits.unnamed(risk) and home == self.base.hwnd else ""

    def _row_of(self, e: P.Element) -> str:
        """The name of the row of a list this is, or is in; "" for all else."""
        if e.kind not in ("item", "button", "text"):
            return ""
        rows = {r.name for r in self.snap.elements if r.kind == "item" and r.hwnd == e.hwnd} if self.snap else ()
        row = e.name if e.kind == "item" and not limits.unnamed(e.name) else next((n for n in reversed(e.path) if n in rows), "")
        return re.sub(r"[「」“”\"]", "", re.split(r"[,，\n]", row)[0]).strip()[:40]

    def _worth_asking(self, what: str) -> bool:
        """What they ordered needs no second yes, unless it is about secrets, money, or what is gone for good. Where the rules do not
        understand all of what they said, the model is asked whether this is what they ordered. See limits.verdict."""
        everything = self.cfg.review_all is True
        if everything and self.cfg.review != "timed":
            return True                            # (else it is looked whether silence may be a yes)
        files = self.files_of(what)
        agreed = self._agreed_for(what)
        told = limits.verdict(what, self.words, agreed, files)
        if told != "look":
            return everything or told == "ask"
        ordered = self._second_look(what, files)
        self.doubted = "" if ordered or self.second is None else what          # (silence is no yes to it either: see Agent._ask)
        if ordered is None and self._cut():
            return False                           # they have said stop, or something else: whoever asks here looks for that next
        if ordered is None and self.second is None:
            return everything or limits.weighty(what, self.words, agreed, files)
        return everything or not ordered          # (no answer in time: of what the rules call ordered then, one in three was not)

    def _second_look(self, what: str, files: tuple[list[str], list[str]] | None) -> bool | None:
        """Is it what they ordered? None: nobody could say."""
        if self.second is None:
            return None
        told = system.may_tell(self, list(dict.fromkeys([*files[0], *files[1]]))) if files else []
        if files and any(n not in told for n in files[0]):
            return False
        kept_back = len({*files[1]}.difference(told)) if files else 0       # (of those that stay it is enough to say how many they are)
        if kept_back:
            files = files[0], [n for n in files[1] if n in told]
        fg = self._front_window()
        about = system.named(fg, P.window_title(system.belongs_to(fg) if limits.loses_unsaved(what) else fg))
        count = (folders.selected(fg) or ([], 0))[1] if files else 0         # (of a great many not all names are read)
        key = (what, *map(tuple, files or ()), count, kept_back, about, len(self.talk))
        if key not in self._looks:
            t0 = time.perf_counter()
            ordered = self.second(self.talk[:], what, files, about, count, kept_back, cancelled=self._cut)
            self.emit({"type": "log", "text": f"second look: {'none' if ordered is None else 'go' if ordered else 'ask'}, {time.perf_counter() - t0:.1f} s"})
            if ordered is None:
                return None
            self._looks[key] = ordered
        return self._looks[key]

    def _given(self, what: str) -> bool:
        """Was that what they have just been asked, and said yes to?"""
        if given := self.approved and limits.answered(self._agreed[0], what, self.words, self.files_of(what)):
            self._passed(what)
        return given

    def _passed(self, what: str) -> None:
        self._now.append(what)
        self._then = {w.hwnd for w in self.windows()} if self.once else set()

    def _asked(self, *what, on: tuple[int, str, str] | None = None) -> bool:
        self.control.about = on or (self._front_window(), "", "")
        # (files are named in it for the person, and where the model may not know of them it hears no more than this)
        self.control.told = self.control.told or ("删除选中的文件" if system.EMPTIES and re.match("(?:永久)?删除「", what[0]) else "")
        try:
            ok = self.control.ask(*what)
        finally:
            self.control.told = ""
        if ok:
            if limits.costs(what[0]):
                self._paid.append(f"{what[0]} {on[2] if on else ''}")
            self.yeses.append(what[0])
            self._passed(what[0])
        if ok or not self.control.preempt:         # (what they said instead comes by itself)
            self.talk += second.said("yes" if ok else "no", what[0])
        return ok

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
        if self.control.preempt and not self.control.stop.is_set():        # they said how they want it instead: that is no no
            return Outcome("refused", "Not done yet: the user had something to say to the question.")
        if say:
            self.emit({"type": "say", "text": say})
        return STOPPED if self.control.stop.is_set() else Outcome("refused")

    def _drafted(self) -> Outcome:
        self.emit({"type": "say", "text": "已按要求停在发送前。"})
        return Outcome("refused")

    def files_of(self, what: str) -> tuple[list[str], list[str]] | None:
        """For a question about files that go: all of those (none when it cannot be told), and what lies in that folder. A question names three at most."""
        hwnd = self._front_window()
        if not limits.takes_away(what) or P.window_class(hwnd) not in _FOLDERS:
            return None
        named, there = re.findall(r"[「“\"](.+?)[」”\"]", what), system.listed(self, hwnd)
        going = (folders.selected(hwnd, most=200) or ([], 0))[0] or system.selected(self, hwnd) or [e.name for e in (self.snap.elements if self.snap else ()) if e.hwnd == hwnd and "selected" in e.state and e.name in there]
        return named if any(not any(g.startswith(n) for g in going) for n in named) else going, there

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

    def _runs(self, fg: int) -> bool:
        """Is what stands in the box with the keyboard carried out by Windows on Enter? (In a folder it may as well be the new name of a file.)"""
        program = P.process_name(P.window_pid(fg)).lower()
        return program == "explorer.exe" and (P.window_class(fg) == _DIALOG or self._naming(fg) and bool(_ADDRESS.search(self.per.focused_name()))) or program in _START

    def _line(self, text: str, fg: int) -> Outcome | None:
        """A line that deletes, given to a console or to Windows, is asked about: there is no bin then. (They may have dictated just that)"""
        erases = _ERASES_LINE.search if P.window_class(fg) in _CONSOLES or system.is_console(P.process_name(P.window_pid(fg))) else _ERASES_HERE.match if self._runs(fg) else None
        line = next((x.strip() for x in text.splitlines() if erases(x[:2000]) and not os.path.exists(x.strip())), "") if erases else ""
        if not line or line.casefold() in self.words.casefold():
            return None
        return self._yes("永久删除", "{}：" + line[:60].replace("{", "").replace("}", ""), None)

    def _script(self, path: str) -> Outcome | None:
        """An agent starts a script as it is, and when a line of it deletes, they are asked first, as about that line in a console. (Most are only
        opened in an editor, though; and somebody who says it themselves knows their script.)"""
        ending = os.path.splitext(path)[1].lower()
        if not self.once or ending not in _SCRIPTS or not os.path.isfile(path) or not launching.runs(ending):
            return None
        try:
            with open(path, "rb") as f:
                raw = f.read(400_000)
        except OSError:
            return None
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
        erases = _ERASES_SCRIPT.get(ending, _ERASES_SCRIPT[""])
        line = next((x.strip() for x in text.splitlines() if erases.search(x[:2000]) and not _REMARK.match(x)), "")
        return self._yes("永久删除", "{}：" + f"{os.path.basename(path)} 里有一行 {line[:60]}".replace("{", "").replace("}", ""), None, (0, path, "")) if line else None

    def _on_send(self, key: str) -> str:
        """The name of the button that this key would press, if it is one that sends."""
        if key not in ("enter", "space") or self.per.focused_type() not in _PUSHES:
            return ""
        name = self.per.focused_name()
        return name if _SEND.search(hant.plain(name)) else ""

    def _push(self, fg: int, key: str) -> tuple[str, P.Element | None]:
        """What there is to be asked about when this key presses a button, and which: the same that is asked about a click on it. Enter and Space
        press what has the keyboard; Alt with a letter the button that has this letter, and so does the letter alone while no text is written."""
        letter, press = re.fullmatch(r"(alt\+)?([a-z0-9])", key), _PRESSES.fullmatch(key)
        f = self.per.focus() if press or letter and not letter[1] else None
        # (a line of a list bears the name of a chat, a mail or a folder. Enter on it is asked about only when it is called like a button)
        if not (letter and letter[1]) and (f is None or f.ctype not in _PRESSABLE and not (press and press[1] == "enter" and f.ctype in _LIST_THINGS and limits.a_command(f.name))):
            return "", None
        snap = self.snap if self.snap and self.snap.hwnd == fg and not self.dirty else self.look()
        if letter:
            mark = re.compile(rf"\(&?{letter[2]}\)", re.I)
            for e in snap.elements:
                if e.kind not in ("button", "link") or not (risk := self._risk_of(e, e.name)) or not limits.serious(risk):
                    continue
                its = re.search(r"([a-z0-9])\W*$", self.per.access_key(e) if hasattr(self.per, "access_key") else "", re.I)
                # (where the program does not tell, it may be the letter with which its name begins; that is worth a question for money, and for what is gone for good)
                maybe = letter[1] and not its and not re.search(r"\(&?[a-z0-9]\)", e.name, re.I) and re.match(rf"\W*{letter[2]}", e.name, re.I) and (limits.each_time(risk) or limits.gone_for_good(risk))
                if mark.search(e.name) or its and its[1].casefold() == letter[2] or maybe:
                    return self._as_it_is(e, risk)
            return "", None
        e = next((x for x in snap.elements if x.key and x.key == f.key), None) or P.Element(0, P.INTERACTIVE.get(f.ctype, "button"), f.name, f.rect, raw=f.raw, key=f.key, ctype=f.ctype, hwnd=fg)
        risk = self._risk_of(e, e.name)
        return self._as_it_is(e, risk) if limits.serious(risk) else ("", None)

    def _as_it_is(self, e: P.Element, risk: str) -> tuple[str, P.Element]:
        """The question about this button, and the button, as it stands at this moment."""
        e = self._afresh(e)
        risk = self._risk_of(e, e.name) or risk
        return risk + self._whose(risk, e), e

    def _answer(self, fg: int, key: str) -> P.Element | None:
        """The button of a box that this key presses, as it stands at this moment."""
        e = system.answer_to(self, fg, key) if hasattr(system, "answer_to") else None
        return self._afresh(e) if e else None

    def _typed_onto(self, box: P.Probe | None, fg: int, text: str) -> tuple[str, P.Element | None]:
        """The same for a text that is typed while a button has the keyboard: each blank and each line break in it presses that, and a letter may press another one."""
        if box is None or box.ctype not in _PUSHES and not (box.ctype in _LIST_THINGS and text[:1] == "\n"):         # (a letter there goes to another line of the list)
            return "", None
        keys = ({" ": "space", "\n": "enter"}.get(ch, ch) for ch in dict.fromkeys(text.split("\t")[0].casefold()) if ch.isalnum() or ch in " \n")
        return next((got for key in keys if (got := self._push(fg, key))[0]), ("", None))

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
        if not names:
            return _called(names, count)
        if not names[0]:
            return "选中的文件" if folder else "选中的内容"
        everything = self._all == fg and not folder        # Ctrl+A: only those that can be seen were counted
        return "、".join(f"「{n[:24]}」" for n in names[:3]) + "等，是这里全部的内容" if everything else _called(names, count)

    def _leaves(self, fg: int, typed: str) -> bool:
        """Does Enter take the browser to another page after this was typed? That takes its time, and is waited for."""
        return bool(fg and P.process_name(P.window_pid(fg)).lower().removesuffix(".exe") in BROWSERS
                    and (is_search_box(self.per.focused_name()) or re.match(r"(?:https?://|www\.)", typed, re.I)))

    def _onto_the_slide(self) -> Outcome | None:
        """After a click on one of the small slides beside the large one the keyboard stays with them, also when a slide is added. Text
        goes nowhere there, and PowerPoint tells nobody: a new slide stayed empty and was said to be done. F6 gives it to the large one."""
        if P.window_class(user32.GetForegroundWindow() or 0) != "PPTFrameClass":
            return None
        small = lambda f: f is not None and f.ctype == 50007 and bool(_SLIDE.match(f.name))  # noqa: E731
        if not small(self.per.focus()):
            return None
        out = self._interrupted()
        if out:
            return out
        self._acting()
        self.input.combo("f6")
        self._acted()
        if self._until(lambda: (f := self.per.focus()) is not None and not small(f) and bool(_SLIDE.match(f.name)), 0.6, 0.02):
            return None
        self.input.combo("shift+f6")
        return self._ended() or Outcome("stale", "the keyboard is with the small pictures of the slides, where no text goes, and there is no large slide beside them (Slide Sorter?). "
                                        "Nothing was typed. `dclick` the slide it belongs on first.")

    def _for_one(self, box: P.Probe | None, fg: int) -> str:
        """What goes into this box, as a question calls it, when that is a secret; else "". One for the number of a card shows what is typed.
        (What is searched for or written to people is none.)"""
        if box is None or box.password:
            return "密码" if box is not None else ""
        strict = self.once and not limits.of_a_member(box.name, P.window_title(fg))
        return f" {limits.as_a_secret(box.name)} " if limits.for_a_secret(box.name, strict) and not is_search_box(box.name) and not self._sends(fg) else ""

    def _as_told(self, c: Command) -> Command:
        """The command as it may be shown beside the pointer and written down, while it is not known yet where all of it goes: nothing of what a box for a secret gets or
        what they called one, and of a line that goes on in another box only what comes before that."""
        if not (c.op in ("type", "replace") or c.op in ("key", "keys") and any(_FILLS.fullmatch(k) and "+" not in k for k in c.text.split())):
            return c
        fg, told = user32.GetForegroundWindow() or 0, c
        box = self.per.focus()
        part = re.match(r"([^\t\n]*)([\t\n]?)(.?)", c.text, re.S)
        secret, more = self._for_one(box, fg), part[2] + "…" * bool(part[3])
        if c.op == "type" and part[3] and (secret or self._turns(box, fg)):
            told = replace(c, text=part[1] + more)
        if secret or c.op in ("type", "replace") and any(one in told.name + told.text for one in named(self.words)):
            told = replace(c, name=GONE if c.name else "", text=GONE + more if c.text else "")
        self.shown[str(c)] = str(told)
        return told

    def as_shown(self, line: str) -> str:
        """The same for a line that is written down once more. (One that never came to where it was meant for says nothing.)"""
        return self.shown.get(line) or (re.sub(r'(?s)".*', f'"{GONE}"', line) if line.startswith(("type ", "replace ")) else line)

    def noticed(self) -> None:
        """A box for a secret that has the keyboard and shows what stands in it, after a paste say."""
        box = self.per.focus()
        if box is not None and not box.password and self._for_one(box, self._front_window()):
            self.unsaid(self.per.focused_value() or "")

    def alters(self, c: Command) -> bool:
        """Is anything another than it was once this is done? The view may be, or where the keyboard is: that does not count."""
        return c.op in _CHANGES and c.op not in _MOVES and not (c.op == "click" and self._in_box or c.op == "key" and c.text in ("tab", "shift+tab"))

    def _turns(self, box: P.Probe | None, fg: int) -> Callable[[str], bool] | None:
        """For Input.turned: after a Tab or an Enter in a text the keyboard may be in a box for a secret, or on a button that pays, and the rest waits
        for a yes. None where they lead to no other box: in a sheet, a letter, a text of several lines."""
        if P.window_class(fg) in _CONSOLES or (self.per.native_edit() or (0, False))[1]:
            return None
        if (box is None or box.ctype in (effects.DOCUMENT, targets.DATA_TYPE)) and (P.window_class(fg) in P.OFFICE or P.process_name(P.window_pid(fg)).lower() in _TAKES_BACK):
            return None                            # (anywhere else a page may have the keyboard before one of its boxes has it)
        at, stays = box.key if box is not None else None, 0

        def turned(rest: str) -> bool:
            nonlocal at, stays
            other = lambda: (f := self.per.focus()) is not None and f.key != at and f  # noqa: E731
            now = self._until(other, 0.3 if stays < 3 else 0.03, 0.02)       # (the program takes the key when it gets round to it)
            if not now:
                stays += 1
                return True                        # still in the box that was looked at before
            at = now.key
            return not self._for_one(now, fg) and not self._typed_onto(now, fg, rest)[0]
        return turned

    def _type(self, c: Command) -> Outcome:
        out = self._astray() or self._in_a_search_box() or self._onto_the_slide()
        if out:
            return out
        if ("\t" in c.text or "\n" in c.text.strip()) and self._start_page():
            out = self._blank(c)                   # a table or several lines: they are for a document, and there is none yet
            if not out.ok:
                return out
        if out := self._astray():                  # (what came to the front while that was being looked at is not meant either)
            return out
        fg, text = user32.GetForegroundWindow() or 0, c.text
        box = self.per.focus()
        secret = self._for_one(box, fg)
        self.hidden = bool(secret)                 # (what goes in there is written down nowhere: logbook.py)
        if self.half and self.half[0] == text:     # the same line once more, after the question: only what is left of it
            self.hidden = self.hidden or self.half[4]            # (it is written down as one line, wherever the rest of it goes)
            if secret or box is not None and box.key == self.half[3]:
                text = text[self.half[1]:]
            elif not self.half[2]:
                self.half = None
                return Outcome("stale", "The keyboard is no longer where this text had come to. Nothing was typed. Click there, and type only what is left of it; what comes before that stands already.")
        self.filled = re.split(r"[\t\n]", text)[0] if secret else ""
        if secret:
            self.unsaid(text)
        enter = bool(secret and re.match(r"[^\t\n]*\n", text))
        beside, deed = self._around(box, fg) if enter and self.once else ("", "")
        if secret and self.once and not enter:     # (six digits may go off by themselves)
            beside = self._around(box, fg, paid=True)[0]
        if deed and self.approved and not limits.answered(self._agreed[0], deed, self.words):
            self.approved = False                  # (they were asked about the password, and nobody told them what Enter does behind it)
        this = (c.text, text, fg, box.key, P.window_title(fg), beside) if secret and self.once else None
        out = self._yes(secret, "把{}填进去" + "，并按回车提交" * enter, box.rect, (fg, box.name, beside)) if secret and (this is None or this != self._let) else None
        if out:
            return out
        self._let = this
        turned = self._turns(box, fg) if re.search(r"[\t\n].", text, re.S) else None
        if out := self._line(text, fg):
            return out
        presses, (onto, button) = "\n" in text and self._named_risk(system.by_key(self, fg, "enter"), fg), self._typed_onto(box, fg, text)       # Enter, whatever it is called
        if presses == "付款" and (deed if self.once else enter):
            presses = ""                           # (the button of that box: they were told the sum just now, and that Enter follows)
        if presses and not button and limits.each_time(presses):
            button = self._answer(fg, "enter")
        if onto and not presses and len(text) > 1:
            return Outcome("stale", f'The keyboard is on the button "{box.name[:40]}", and what is typed there presses it. Nothing was typed. Click where the text belongs, or `key enter` if that button is meant.')
        if (presses or onto) and (out := self._yes(presses or onto, "{}", button and button.rect, self._on(button) if button else None)):
            return out
        soft = self.draft_only and "\n" in text and self._may_send(fg, "enter") and self.per.focused_type() not in _LIST_THINGS
        if soft and text.endswith("\n"):           # Enter, whatever it is called
            return self._drafted()
        # (what goes into a box for a secret was asked about, and Enter with it; so was a button that Enter presses, by its name. Of any other line only what comes before the first Tab is
        # shown: after it there may be such a box)
        if "\n" in text and not soft and not secret and (presses or onto) not in self._now and (self._sends(fg) or self.risk and text.endswith("\n") and not self._writes(fg)):
            out = self._yes(self.risk or "发送", "{}：" + re.split(r"[\t\n]", text.strip())[0][:24].replace("{", "").replace("}", ""), None)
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
        self.half = self._let = None
        self._acting()
        ends = text.endswith("\n") and self._naming(fg)
        self.input.soft = soft                     # a line that ends in the middle of what must not be sent
        self.input.turned = turned
        try:
            eff = effects.act(self.per, self.input, "type", None, text[:-1] if apart else text, hwnd=fg, stop=self._cut, between=self._between)
        finally:
            self.input.soft, self.input.turned = False, None
        if ends and eff.sent:
            self._renaming = False
        if eff.sent:
            self._acted()
            for (sheet, cell), stood in (eff.was or {}).items():
                self.was.setdefault((fg, sheet, cell), stood)
            self._typed, self._typed_in, self._in_box = text, fg, True
            self.nav = there or self.nav           # the next look is for the page, not for the one before it
        self._used = eff.part if eff.why == "cut" else text
        self.again += eff.again
        out = self._did(eff, opens=P.window_class(fg) not in _FOLDERS or text.endswith("\n") and not ends)
        if eff.why == "cut" and self.input.cut == "box":           # the rest is asked about, as if it had come by itself
            before, self.part = len(c.text) - len(text) + len(eff.part), "" if self.hidden else eff.part
            now = self.per.focus()
            self.half = c.text, before, False, now.key if now is not None else (), self.hidden
            self._now = []                         # (a yes to the box before is none to this one)
            out = self._type(c)
            if out.ok:
                self._used = c.text
                return out
            self._used = eff.part
            return replace(out, effect=out.effect or eff, note=out.note if out.status == "refused" else f"The first {before} characters stand: do not type them again. {out.note}")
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

    def _replace(self, c: Command) -> Outcome:
        """Words in the text they write in, written anew where they stand."""
        if not getattr(system, "REWRITES", False):         # (a model may write it unasked)
            return self._unknown(c)
        if out := self._astray():
            return out
        old = c.name
        if self._for_one(self.per.focus(), user32.GetForegroundWindow() or 0):
            self.unsaid(old)
        if c.text:                                 # a new line that the new words do not bring stays, or two lines would run into one
            old = old if c.text.endswith("\n") else old.rstrip()
            old = old if c.text.startswith("\n") else old.lstrip()
        got, more = self.per.choose(old)
        if got == "missing":
            return Outcome("missing", "These words do not stand there like that. Copy them exactly from the text in the listing, or click into the text first.")
        if got == "several":
            return Outcome("ambiguous", f"They stand there {more} times. Take more of the text around the one that is meant.")
        if got == "silent":
            return Outcome("failed", "This program does not tell what its text is. Select what is to be changed (click, keys, or ctrl+a), then type.")
        if self._interrupted():
            return self._ended() or STOPPED
        text = c.text
        if got == "whole":
            text = more.format(text)
            self.input.combo("ctrl+a")
        if text:
            out = self._type(Command("type", text=text))
        else:
            self._acting()
            self.input.combo("delete")
            self._acted()
            out = self._did(effects.Effect(True, "keys", "none", "the words were deleted", True))
        self._used = f"{quote(c.name)} {quote(c.text)}"
        return out

    def _key(self, c: Command) -> Outcome:
        if parse_combo(c.text) is None:
            return Outcome("unknown", f"Unknown key '{c.text}'.")
        if c.text == "esc" and not _LET_GO_OF_IT.search(self.words) and self.per.cell_editor() and not any(op == "type" for op, _, _ in self.journal):
            c = replace(c, text="enter")           # they were writing into that cell of Excel, and what they wrote stays
        out = self._astray() or (self._onto_the_slide() if c.text == "ctrl+enter" else None)
        if out:
            return out
        fg = user32.GetForegroundWindow() or 0
        box = self.per.focus() if _FILLS.fullmatch(c.text) else None
        if box is not None and (box.password or box.ctype in (effects.EDIT, 50003)) and (secret := self._for_one(box, fg)):
            self.hidden = True
            if self._filling != (fg, box.key):
                if out := self._yes(secret, "把{}填进去", box.rect, (fg, box.name, self._around(box, fg, paid=True)[0] if self.once else "")):
                    return out
                self._filling = fg, box.key        # (letter by letter it is one thing that is filled in)
        if c.text == "enter" and self._runs(fg) and (value := self.per.focused_value() or "").strip() != self._typed.strip() and (out := self._line(value, fg)):
            return out                             # (it was pasted there, or stood there already)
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
        if self.approved and self._prev_op == "confirm" and self._at_yes and not self._still_aimed(self._at_yes):
            return self._ended() or other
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
            question = risk
        pushes, pushed = self._push(fg, c.text)
        boxed = self._named_risk(system.by_key(self, fg, c.text), fg)
        if boxed and pushed is None and limits.each_time(boxed):
            pushed = self._answer(fg, c.text)
        if boxed == "付款" and pushed:              # (with the sum, where it is another one)
            boxed = self._risk_of(pushed, pushed.name) or boxed
        question = boxed or pushes or question
        if c.text == "enter" and not limits.costs(question) and (held := self.per.focus()) is not None and (held.password or held.ctype in (effects.EDIT, 50003)) and (
                self._for_one(held, fg) and self._around(held, fg, paid=True)[1]):
            question = "付款"                       # the password stands there, and this sends it off
        aimed = self._aimed() if question else ()
        self.control.about = fg, "", ""
        ask = bool(question) and not (doomed and c.text != "shift+delete" and self._agreed_to(doomed)) and not self._given(question) and self._must_ask(question)
        if isinstance(ask, Outcome):
            return ask
        if question and not ask and doomed and self._doomed(fg, c.text) != doomed:
            return self._ended() or other          # (that may have taken two seconds, and something else is selected now)
        if ask:
            self.control.told = ("删除选中的文件" if P.window_class(fg) in _FOLDERS else "删除选中的内容") if doomed and system.EMPTIES else ""
            has = next((e for e in self.snap.elements if e.name == self.per.focused_name() and e.kind != "text"), None) if self.snap and limits.each_time(question) else None
            yes = self._asked(question, on=self._on(pushed) if pushed else (fg, self.per.focused_name(), self._beside(self._afresh(has)) if has else ""))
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
        if copies and not system.EMPTIES:
            self._carried = folders.chosen(fg) if c.text == "ctrl+x" and out.ok and P.window_class(fg) in _FOLDERS else []
        if c.text == "ctrl+v" and system.EMPTIES and out.ok and self.input.as_copy:
            return Outcome("unproved", "Something else was copied after the files were cut, so what was pasted is a copy: the originals are still in their folder.", effect=eff)
        left = self._left_behind() if c.text == "ctrl+v" and out.ok and P.window_class(fg) in _FOLDERS else ""
        if left:
            return Outcome("failed", left, effect=eff)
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
        if c.text == "ctrl+v" and self._carried:   # not all of them have gone yet, and nobody has them open: something may be asked
            self._linger, self._unsure = 1.5, False
        return out

    def _left_behind(self) -> str:
        """Files were cut and pasted into a folder: what stayed where it was because a program has it open, or "". The folder shows that something
        came, and one of two files was enough for "done", while Windows asked about the other a second later: seen in the live tests."""
        still = lambda: [p for p in self._carried if os.path.lexists(p)]  # noqa: E731
        self._until(lambda: not still(), 0.8, 0.05)
        self._carried = still()
        held = {p: by for p in self._carried[:20] if (by := folders.held_by(p))}
        if not held or self._halted():
            return ""
        self._until(lambda: self._stranger(over=True), 1.5, 0.05)          # the box about it, so that the next look has it
        self._carried = []
        what = "; ".join(f'"{os.path.basename(p)}" is open in {" and ".join(by)}' for p, by in held.items())
        return (f"Not moved, it still lies where it was: {what}. Windows does not move a file that is open, and has a box up about it. Close that file in its program "
                "(its window or tab only; what is not saved there is saved first), then press the box's button to try again (重试), and see that the file has come over.")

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
        if out := self._script(name.strip().strip("\"'“”")):
            return out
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

    def _uninstall(self, c: Command) -> Outcome:
        """Start the program's own uninstaller and have it in front."""
        one, near = programs.find(c.text, self.launcher.installed())
        if one is None:
            return Outcome("failed", f'No installed program is called "{c.text}"' + (": there is " + ", ".join(f'"{n}"' for n in near) if near else
                                                                                    ". An app from the Store is listed only in open \"ms-settings:appsfeatures\"") + ".")
        out = self._yes(f"卸载「{one.name}」", "{}", None, (0, one.name, "") if self.once else None)
        if out:
            return out
        front, before, since = user32.GetForegroundWindow() or 0, {w.hwnd for w in self.windows()}, {}
        start, began, told = self.launcher.uninstall(one), time.monotonic(), False
        self._acted()
        self.dirty = True

        def up() -> int | str:
            nonlocal told
            if start.error:
                return "error"
            now = time.monotonic()
            if start.error is None and now - began > 1.0 and not told:       # Windows does not say that it is asking, and nobody but them can answer
                told = True
                self.emit({"type": "say", "text": "Windows 在问要不要允许，请点“是”"})
            for w in self.windows():
                if w.hwnd not in before and P.window_class(w.hwnd) not in _DESKTOP and now - since.setdefault(w.hwnd, now) >= 0.15:
                    return w.hwnd
            return "gone" if not start.there() else 0

        got = self._until(up, 25.0)
        if not got and start.error is None:        # they have not answered Windows yet
            got = self._until(up, 90.0)
        if self._ended():
            return self._ended()
        if got == "error":
            return Outcome("failed", "The user did not allow it." if start.error == programs.DECLINED else f'The uninstaller of "{one.name}" does not start (error {start.error}).')
        if got == "gone":
            return Outcome("failed", f'"{one.name}" is uninstalled already: its uninstaller did it without a window. Nothing is left to do about it.')
        if not got:
            return Outcome("failed", f'The uninstaller of "{one.name}" was started and has shown no window yet.')
        return self._bring(got, 1.0)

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

    @staticmethod
    def _start_page() -> bool:
        """Is the page in front on which Excel, Word or PowerPoint offers documents? Its title is the bare name of the program."""
        fg = user32.GetForegroundWindow() or 0
        return P.window_class(fg) in P.OFFICE and _bare_title(fg) in _BLANKS

    def _blank(self, c: Command) -> Outcome:
        """Office was started, or asked for a new document: get to it. It is taken for one only when its title says that it
        is new and has no name yet. Nothing on the start page is ever used by its place: what stands first there can be
        the file somebody worked on yesterday (seen for real: it was opened, written into and saved under another name)."""
        def now() -> tuple[str, str]:
            """What is in front ("" while that is not clear), and the title, for a start page the program's name."""
            hwnd = user32.GetForegroundWindow() or 0
            title = _bare_title(hwnd)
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
            if now()[0] != "start":
                continue                           # that took up to three seconds, and the key is for that page alone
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

    def _where_they_work(self) -> str:
        """The folder for a new document that was given only a name: the one that is open in a window and holds a document that is open too, or "". The
        program would put it into the user's documents, where nobody looks for the list that was made out of the table in this folder."""
        wins = P.list_windows(self.per.self_pid)
        titles = [w.title for w in wins if P.window_class(w.hwnd) not in _FOLDERS]
        for w in wins:
            if P.window_class(w.hwnd) in _FOLDERS and (at := folders.place(w.hwnd, 0.5)):
                stems = {os.path.splitext(n)[0] for n in folders.names(at) or ()}
                if any(len(s) > 1 and re.match(re.escape(s) + r"(?:\.\w{2,5})?(?: +[-–—]| *$)", t.lstrip("*● ")) for s in stems for t in titles):
                    return at
        return ""

    def _save_as(self, c: Command) -> Outcome:
        """Save the document in front under this path: open the Save As dialog with the key the program
        uses for it, put the whole path into the file name box, confirm, and wait for the file. A name alone goes where the dialog
        opens, which is beside the document; whether there is such a file already only the program knows then, and it says so."""
        path = os.path.normpath(os.path.expanduser(c.text.strip().strip('"')) if system.save_as else c.text.strip().strip('"'))
        out = self._astray()
        if out:
            return out
        fg = user32.GetForegroundWindow() or 0
        full = bool(re.match(system.PATH, path))
        if not fg or P.window_pid(fg) == self.per.self_pid or not full and (system.save_as or not path.strip(". ") or re.search(r'[\\/:*?"<>|]', path)):
            return Outcome("failed", f"saveas needs a full path like {system.PATH_EXAMPLE} and a document window in front.")
        old = os.path.getmtime(path) if full and os.path.isfile(path) else 0.0
        out = self._yes(os.path.basename(path) if old else "", "覆盖已有的「{}」", None)
        if out:
            return out
        if not self._front(fg):                    # (the question may have taken the keyboard)
            return Outcome("failed", f'"{system.named(fg, P.window_title(fg))[:40]}" does not come to the front. Nothing was saved.')
        if full:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        if system.save_as:
            self._acted()
            self.dirty = True
            return system.save_as(self, path, fg)
        proc = P.process_name(P.window_pid(fg)).lower()
        f12 = proc in ("excel.exe", "winword.exe", "powerpnt.exe", "mspaint.exe", "wps.exe", "et.exe", "wpp.exe", "visio.exe")
        dlg = fg if savebox.is_open(fg, P.window_title(fg)) else 0           # what is printed to a PDF, or downloaded, has its dialog open: another key would end that
        fg = user32.GetWindow(dlg, 4) or fg if dlg else fg                   # (4: the window it belongs to)
        if f12 and not dlg:
            self.input.focus_document(fg)          # a side pane may hold the keyboard
        if not dlg and proc in ("excel.exe", "et.exe") and self.per.focused_type() == effects.EDIT:
            self.input.combo("enter")              # a cell still being edited swallows F12: finish the cell first
            self._until(lambda: self.per.focused_type() != effects.EDIT, 0.5)
        self._acted()
        self.dirty = True

        def another() -> int:
            """A window that came to the front over the document, once it has its title."""
            cur = user32.GetForegroundWindow() or 0
            return cur if cur not in (0, fg) and P.window_title(cur) and P.window_pid(cur) != self.per.self_pid else 0

        # the first Save As of a session can take many seconds; when nothing at all has come after four, the key was swallowed
        for secs in () if dlg else (4.0, 11.0):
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
        if user32.GetForegroundWindow() != dlg:    # (they have gone elsewhere: these keys are for nobody else)
            return self._ended() or Outcome("stale", f'"{title}" is open, but another window came to the front. Nothing was saved yet. Look again.')
        # (now: some kinds of file take the dialog to a folder of their own, and the way to PDF leads over them)
        at = "" if full else (_NEW_DOC.match(P.window_title(fg)) and self._where_they_work()) or savebox.folder(dlg)
        file = path if full else os.path.join(at, path) if at else ""
        if file and os.path.isdir(file) and not savebox.ending(path):        # a folder is called so: the dialog would only go into it
            box = savebox.kinds_box(dlg)
            own = savebox.own(*(savebox.kinds(box) if box else ([], -1)), proc)
            path, file = (f"{x}.{own}" if own else x for x in (path, file))
        out, whole = self._as_kind(dlg, path, proc)          # (before the name: the dialog changes its ending with the kind)
        if out:
            return out
        made = savebox.ending(path) in savebox.MADE
        was = savebox.lies_there(file, not whole) if file else {}
        there = savebox.lies_there(file, True) if file and whole else {}
        name = os.path.splitext(os.path.basename(path))[0]
        had = name.lower() in P.window_title(fg).lower()                     # then that it is in the title says nothing
        calm, new = 0.0, ""                        # since when the document has been in front again, with nothing over it; and what has been written
        if user32.GetForegroundWindow() != dlg:    # (to change the kind takes up to two seconds)
            return self._ended() or Outcome("stale", f'"{title}" is open, but another window came to the front. Nothing was saved yet. Look again.')
        self.input.combo("alt+n")                  # the file name box, whatever had the focus
        self._until(lambda: self.per.focused_type() == effects.EDIT, 0.5, 0.03)
        self.input.combo("ctrl+a")
        eff = effects.act(self.per, self.input, "type", None, file or path, hwnd=dlg, stop=self._cut)
        if not eff.ok or (self.per.focused_value() or file or path).strip() != (file or path):
            return self._ended() or Outcome("failed", f'The file name box of "{title}" does not hold the path. Nothing was saved. {eff.note}')
        if user32.GetForegroundWindow() != dlg:
            return self._ended() or Outcome("stale", f'"{title}" is open, but another window came to the front. Nothing was saved yet. Look again.')
        self.input.combo("enter")

        def busy(cur: int) -> bool:                # (not the document itself: it may be called "Energy saving plan")
            return cur not in (0, dlg, fg) and bool(_BUSY.search(P.window_title(cur).replace(name, "")))

        def end() -> str:
            nonlocal calm, new, fg
            cur = user32.GetForegroundWindow() or 0
            if fg == dlg and cur not in (0, dlg) and P.window_class(cur) != "#32770":
                fg = cur                           # (a dialog that belonged to no window: behind it lay this)
            if cur == dlg:
                calm = 0.0
                return ""
            if file:
                new = next((f for f, t in savebox.lies_there(file, not whole).items() if t > was.get(f, 0.0)), "")
                if new:
                    return "saved" if not (made or busy(cur)) or savebox.finished(new) else ""
            if busy(cur):
                calm = 0.0
                return ""
            if not file and cur == fg and name.lower() in P.window_title(fg).lower():
                calm = calm or time.monotonic()
                if not had or time.monotonic() - calm > 2:
                    return "saved"
            return P.window_title(cur) if cur not in (0, fg) else ""

        if savebox.ending(path) in ("mp4", "wmv"):           # (PowerPoint makes it while one goes on working, for minutes)
            came = self._until(end, 4.0)
            if came == "" and user32.GetForegroundWindow() == fg:
                return Outcome("stale", f"The video {path} is being made now. That takes minutes, with a bar for it at the bottom of the window, and the program has to stay open until then. It is not there yet.")
        came = self._until(end, 15.0)
        if came == "" and (made and file or busy(user32.GetForegroundWindow() or 0)):       # "Publishing...": it is at it
            came = self._until(end, 60.0)
        plain = bool(re.match(r"\s*(?:确认|confirm)", hant.plain(came or ""), re.I))                      # (and not "文件转换 - 订单确认.txt")
        swap = None if plain or came in (None, "", "saved") else self._replaces()
        if plain or swap:                          # "replace the existing file?"
            box = user32.GetForegroundWindow() or 0
            if not old:                            # nobody knew of it before
                out = self._yes(os.path.basename(path), "覆盖已有的「{}」", None)
                if out:
                    if out.status == "refused" and not self._cut() and self._front(box):
                        self.input.combo("alt+n" if plain else "esc")      # (the one with only Yes and No does not hear Escape)
                        if self._until(lambda: user32.GetForegroundWindow() == dlg, 1.5):
                            self.input.combo("esc")
                    return out
                if not self._front(box):
                    return self._ended() or Outcome("stale", f'"{came}" is waiting for an answer: whether to replace the old {path}. The user says yes.')
            if swap:
                effects.act(self.per, self.input, "click", swap, stop=self._cut, restore=self._own_pointer, show=self._show)
            if plain or swap.kind != "button":
                self.input.combo("alt+y" if plain else "enter")
            came = self._until(lambda: (got := end()) and (got == "saved" or user32.GetForegroundWindow() != box) and got, 15.0)
        if came == "saved":
            return Outcome("ok", f"It is called {os.path.basename(new)}.") if new not in ("", file) and savebox.ending(path) else OK
        if came == "" and (busy(user32.GetForegroundWindow() or 0) or made and file and os.path.exists(file) and not savebox.finished(file)):
            return self._ended() or Outcome("stale", f"{path} is still being written. Look again before saying that it is there.")
        other = [os.path.basename(f) for f in savebox.lies_there(file, True) if f != file and f not in there] if file and whole else []
        return self._ended() or Outcome("failed", f'{path} was not written. "{came}" is waiting for an answer.' if came else
                                        f"{path} was not written" + (f', but "{other[0]}" was: it is of another kind than was wanted, and it is what is open now.' if other else ", and no message says why."))

    def _as_kind(self, dlg: int, path: str, program: str) -> tuple[Outcome | None, bool]:
        """Choose the kind of file that the ending of `path` stands for. Nothing said: it is chosen, or the dialog has no such choice.
        And whether the file will be called just so, with no other ending put behind it."""
        end, box = savebox.ending(path), savebox.kinds_box(dlg)
        names, now = savebox.kinds(box) if end and box else ([], -1)
        want = savebox.pick(names, end)
        if names and savebox.cannot(names, end, program):
            title = P.window_title(dlg)
            self.input.combo("esc")
            shut = self._until(lambda: user32.GetForegroundWindow() != dlg, 1.5)
            return self._ended() or Outcome("failed", f'This program cannot save as .{end}: its list "Save as type" has no such kind. Nothing was saved, and "{title}" is {"closed again" if shut else "still open"}.'
                                            + (' For a PDF print it, to "Microsoft Print to PDF".' if end == "pdf" else "")), True
        whole = want is not None or end in savebox.MADE
        if want is None or want == now or now >= 0 and savebox.pick([names[now]], end) is not None and "*.*" not in names[now]:
            return None, whole
        savebox.choose(box, want)
        if self._until(lambda: savebox.chosen(box) == want, 2.0, 0.03):
            return self._ended(), whole
        return self._ended() or Outcome("failed", f'"{P.window_title(dlg)}" is open. "{names[want]}" could not be chosen in its list "Save as type". Nothing was saved.'), whole

    def _replaces(self) -> P.Element | None:
        """What says "replace the old file" in the box in front, where a program asks that in words of its own, as Word and Excel do."""
        there = self.look().elements
        if not any(re.search(r"已(?:经)?存在|already exists", e.name, re.I) for e in there):
            return None
        return next((e for e in there if re.search(r"替换(?:现有|已有|原有)|replace (?:the )?existing", e.name, re.I) and e.kind != "text"), None) or next(
            (e for e in there if e.kind == "button" and re.fullmatch(r"(?:是|替换|yes|replace)\s*(?:\(&?\w\))?", e.name.strip(), re.I)), None)

    # ------------------------------------------------------------------ the rest
    def _say(self, c: Command) -> Outcome:
        self._acted()
        self.emit({"type": "say", "text": c.text, **self.place(c.text, c), **({"show": shown(c.look)} if c.look else {})})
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

    _OTHERS = {**dict.fromkeys(("tap", "dtap", "rtap", "swipe"), _tap), **dict.fromkeys(("set", "preset", "record", "self"), _set),
               **dict.fromkeys(("minimize", "maximize"), _size), **dict.fromkeys(("look", "see"), _see),
               "type": _type, "replace": _replace, "key": _key, "keys": _keys, "scroll": _scroll, "await": _await, "await_edit": _await_edit, "folders": _folders,
               "expect": _expect, "switch": _switch, "open": _open, "blank": _blank, "saveas": _save_as, "uninstall": _uninstall, "say": _say,
               "clear": _clear, "wait": _wait}


def document(title: str) -> str:
    """What a window has open and which program it is, without what changes while one works: "周报 - Word"."""
    parts = [x.strip(" ●•*\u200e\u202a\u202c") for x in re.split(r"\s+[-–—]\s+", title)]
    parts = [re.sub(r"[「」]", "", x) for x in parts if x]
    return " - ".join((parts[0], parts[-1]) if len(parts) > 1 else parts)[:60]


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


def _bare_title(hwnd: int) -> str:
    return re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", P.window_title(hwnd)).strip()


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
