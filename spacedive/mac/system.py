"""What differs on a Mac, apart from seeing and acting: names, keys, paths. See ../system.py for what each is for.

The app thinks in one set of words, those it learned on Windows. In here they are turned into the Mac's and back:

    ctrl    is the Command key, control the Control key, alt the Option key. So ctrl+c copies on both.
    explorer.exe, notepad.exe, ...    are the Finder, TextEdit and so on
"""
from __future__ import annotations

import contextlib
import itertools
import os
import re
import threading
import time
import unicodedata
import zipfile
from types import SimpleNamespace

import objc

PATH = r"(?:/|~/)"
PATH_EXAMPLE = "/Users/name/folder/name.ext"
SAME_MOMENT = 0.02
COPY_NAME = r"(?: (?:的?副本|copy))?(?: \d+)?"
SETTINGS_PAGE = "x-apple.systempreferences:"
_PAGE = "com.apple.{}-Settings.extension".format
SETTINGS = {
    "蓝牙": "com.apple.BluetoothSettings", "显示器": _PAGE("Displays"), "显示": _PAGE("Displays"), "屏幕": _PAGE("Displays"), "分辨率": _PAGE("Displays"),
    "亮度": _PAGE("Displays"), "声音": _PAGE("Sound"), "音量": _PAGE("Sound"), "网络": _PAGE("Network"), "wifi": "com.apple.wifi-settings-extension",
    "wi-fi": "com.apple.wifi-settings-extension", "无线网络": "com.apple.wifi-settings-extension", "关于": "com.apple.SystemProfiler.AboutExtension",
    "关于本机": "com.apple.SystemProfiler.AboutExtension", "外观": _PAGE("Appearance"), "壁纸": _PAGE("Wallpaper"), "背景": _PAGE("Wallpaper"),
    "系统更新": "com.apple.Software-Update-Settings.extension", "更新": "com.apple.Software-Update-Settings.extension",
    "存储": "com.apple.settings.Storage", "电池": _PAGE("Battery"), "日期和时间": _PAGE("Date-Time"), "时间": _PAGE("Date-Time"),
    "语言": _PAGE("Localization"), "输入法": _PAGE("Keyboard"), "键盘": _PAGE("Keyboard"), "鼠标": _PAGE("Mouse"), "触控板": _PAGE("Trackpad"),
    "触摸板": _PAGE("Trackpad"), "通知": _PAGE("Notifications"), "锁屏": _PAGE("Lock-Screen"), "锁定屏幕": _PAGE("Lock-Screen"),
    "隐私": "com.apple.settings.PrivacySecurity.extension", "隐私与安全性": "com.apple.settings.PrivacySecurity.extension",
    "打印机": "com.apple.Print-Scan-Settings.extension", "辅助功能": "com.apple.Accessibility-Settings.extension", "程序坞": _PAGE("Desktop"), "桌面与程序坞": _PAGE("Desktop"),
    "bluetooth": "com.apple.BluetoothSettings", "display": _PAGE("Displays"), "sound": _PAGE("Sound"), "network": _PAGE("Network"),
    "keyboard": _PAGE("Keyboard"), "notifications": _PAGE("Notifications"), "mouse": _PAGE("Mouse"), "battery": _PAGE("Battery"),
}

CODEX = ("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex", "/opt/homebrew/bin/codex", "/usr/local/bin/codex")

# ---------------------------------------------------------------------------- programs
_PROGRAMS = {
    "com.apple.finder": ("explorer.exe", "Finder"), "com.apple.TextEdit": ("notepad.exe", "TextEdit"), "com.apple.calculator": ("calculatorapp.exe", "Calculator"),
    "com.apple.Terminal": ("windowsterminal.exe", "Terminal"), "com.google.Chrome": ("chrome.exe", "Google Chrome"),
    "com.google.Chrome.for.testing": ("chrome.exe", "Google Chrome"), "org.chromium.Chromium": ("chrome.exe", "Google Chrome"),
    "com.microsoft.edgemac": ("msedge.exe", "Microsoft Edge"), "org.mozilla.firefox": ("firefox.exe", "Firefox"), "com.brave.Browser": ("brave.exe", "Brave Browser"),
    "company.thebrowser.Browser": ("arc.exe", "Arc"), "com.apple.systempreferences": ("systemsettings.exe", "System Settings"),
    "com.apple.ActivityMonitor": ("taskmgr.exe", "Activity Monitor"), "com.microsoft.VSCode": ("code.exe", "Visual Studio Code"),
    "com.microsoft.Excel": ("excel.exe", "Microsoft Excel"), "com.microsoft.Word": ("winword.exe", "Microsoft Word"),
    "com.microsoft.Powerpoint": ("powerpnt.exe", "Microsoft PowerPoint"), "com.microsoft.Outlook": ("outlook.exe", "Microsoft Outlook"),
    "com.tencent.xinWeChat": ("wechat.exe", "WeChat"), "com.tencent.qq": ("qq.exe", "QQ"), "net.whatsapp.WhatsApp": ("whatsapp.exe", "WhatsApp"),
    "com.apple.MobileSMS": ("messages.exe", "Messages"), "com.apple.mail": ("mail.exe", "Mail"), "ru.keepcoder.Telegram": ("telegram.exe", "Telegram"),
    "com.tinyspeck.slackmacgap": ("slack.exe", "Slack"), "com.hnc.Discord": ("discord.exe", "Discord"), "com.microsoft.teams2": ("ms-teams.exe", "Microsoft Teams"),
    "com.apple.SafariTechnologyPreview": ("safari.exe", "Safari Technology Preview"), "com.tdesktop.Telegram": ("telegram.exe", "Telegram"),
    "org.telegram.desktop": ("telegram.exe", "Telegram"), "com.microsoft.teams": ("ms-teams.exe", "Microsoft Teams"),
    "com.electron.lark": ("lark.exe", "Lark"), "com.alibaba.DingTalkMac": ("dingtalk.exe", "DingTalk"),
}
CHATS = frozenset({"messages.exe", "mail.exe", "企业微信.exe", "wecom.exe"})
MAILS = frozenset({"mail.exe"})
SEND_KEYS = {"mail.exe": "ctrl+shift+d"}
BROWSERS = ("safari",)
ADDRESS = r"智能搜索栏|智能搜索字段|smart search"
_NAMES = {exe: name for exe, name in reversed(_PROGRAMS.values())} | {"safari.exe": "Safari"}
_FAMILY = (("com.google.Chrome", "chrome.exe"), ("com.microsoft.edgemac", "msedge.exe"), ("com.brave.Browser", "brave.exe"))      # also Canary, and sites that were made a program
_CHROMIUM = re.compile(r"^(?:com\.google\.Chrome|org\.chromium\.|com\.microsoft\.edgemac|com\.brave\.Browser|company\.thebrowser\.|com\.vivaldi\.|com\.operasoftware\.)", re.I)
APPS = {"notepad": "文本编辑", "file explorer": "访达", "settings": "系统设置", "task manager": "活动监视器", "this pc": "访达", "recycle bin": "废纸篓"}


def program(bundle: str, file: str) -> str:
    """A running program under the name the rules know it by; one they do not know under its own."""
    known = _PROGRAMS.get(bundle) or next(((exe,) for family, exe in _FAMILY if bundle.startswith(family + ".")), None)
    return known[0] if known else file.removesuffix(".app") + ".exe" if file else ""


def app_name(process: str) -> str:
    return _NAMES.get(process.lower()) or process.removesuffix(".exe")


def is_chromium(bundle: str) -> bool:
    return bool(_CHROMIUM.match(bundle or ""))


def shows_pages(bundle: str) -> bool:
    """A browser of another make."""
    return bundle in ("com.apple.Safari", "org.mozilla.firefox")


def keys_only(process: str) -> bool:
    """A command line takes what is typed from the keyboard, and what it holds is all that ever scrolled through it."""
    return process.lower() in ("windowsterminal.exe", "iterm.exe", "iterm2.exe", "ghostty.exe", "kitty.exe", "warp.exe")


is_console = keys_only


def is_sidebar(path: tuple[str, ...]) -> bool:
    return any(p in ("边栏", "sidebar", "Sidebar") for p in path)


# ---------------------------------------------------------------------------- keys
# written by the planner, or said -> in the app's words
_IN = {"cmd": "ctrl", "command": "ctrl", "⌘": "ctrl", "meta": "ctrl", "ctrl": "control", "control": "control", "⌃": "control", "option": "alt", "opt": "alt",
       "⌥": "alt", "alt": "alt", "shift": "shift", "⇧": "shift", "return": "enter", "escape": "esc", "delete": "backspace", "forwarddelete": "delete", "del": "delete",
       "pgup": "pageup", "pgdn": "pagedown", "fn": "fn"}
_ORDER = ("ctrl", "control", "alt", "shift")
_SAME = {"ctrl+shift+z": "ctrl+y", "ctrl+[": "alt+left", "ctrl+]": "alt+right", 
         "ctrl+left": "home", "ctrl+right": "end", "alt+left": "ctrl+left", "alt+right": "ctrl+right",
         "ctrl+r": "f5", "control+tab": "ctrl+tab", "shift+control+tab": "ctrl+shift+tab", "control+shift+tab": "ctrl+shift+tab", "ctrl+tab": "alt+tab",
         "ctrl+space": "win", "control+ctrl+f": "f11", "ctrl+control+f": "f11", "ctrl+shift+4": "win+shift+s", "ctrl+shift+left": "shift+home", "ctrl+shift+right": "shift+end",
         "ctrl+shift+up": "ctrl+shift+home", "ctrl+shift+down": "ctrl+shift+end", "alt+shift+left": "ctrl+shift+left", "alt+shift+right": "ctrl+shift+right",
         "fn+left": "home", "fn+right": "end", "fn+up": "pageup", "fn+down": "pagedown", "fn+backspace": "delete"}
# and the other way round. What is not in here goes as it is, with ctrl for Command
_OUT = {**{ours: theirs for theirs, ours in reversed(_SAME.items()) if not theirs.startswith("fn+")}, "home": "ctrl+left", "end": "ctrl+right", "ctrl+shift+tab": "control+shift+tab",
        "ctrl+home": "ctrl+up", "ctrl+end": "ctrl+down", "alt+f4": "ctrl+w", "win+d": "fn+f11", "win+left": "control+fn+left", "win+right": "control+fn+right",
        "win+up": "control+fn+f", "win+down": "control+fn+r", "ctrl+plus": "ctrl+=", "win+shift+s": "ctrl+shift+4", "f2": "f2"}
_WRITTEN = {"ctrl": "cmd", "control": "ctrl", "alt": "option", "backspace": "delete", "delete": "forwarddelete"}
_KEY_LINE = re.compile(r"(\bkey )([^\s`;\"]+)")
_KEY_PRESSED = re.compile(r"(?<![\w`+])((?:(?:ctrl|control|alt|shift|win|fn)\+)+[^\s`;\"+]+|backspace|delete)(?=\"? (?:was|could not be) pressed)")          # "ctrl+z was pressed, but nothing on screen changed"
# said -> as the planner would write it; see said_keys
SPOKEN_KEYS = {"command": "cmd", "控制": "ctrl", "control": "ctrl", "option": "option", "选项": "option", "删除": "delete", "退格": "delete"}
RISKS = r"清倒|倾倒|清空废纸篓|移到废纸篓|移至废纸篓|放入废纸篓|抹掉|抹除|move to (?:the )?(?:trash|bin)"
STAKES = r"清倒|倾倒|废纸篓(?:里的东西)?(?:给我?)?(?:都|全)?倒|倒(?:掉|了|空)?废纸篓|抹掉|抹除|(?:移|放|拖|挪)(?:动)?[到进入至]{1,2}废纸篓|\bmove .{1,40} to (?:the )?(?:trash|bin)\b"
ORDERS = r"[移放拖挪丢扔](?:动)?[到进入至]{0,2}(?:了)?废纸篓(?:里面?)?|倒(?:掉|了|空)?废纸篓|废纸篓(?:里的东西)?(?:给我?)?(?:都|全)?倒"
BUNDLES = True
DELETE_KEYS = ("delete", "shift+delete")         # Command+D makes a copy here
ERASES = ("delete", "backspace", *(f"{mods}+{key}" for key in ("backspace", "delete") for mods in ("ctrl", "alt", "shift", "ctrl+alt", "ctrl+shift")))
EMPTIES = ("ctrl+shift+backspace", "ctrl+alt+shift+backspace")
WHOLE_LISTS = (50008, 50023, 50036)              # a list, an outline, a table: the row that is selected in it seldom says that it has the keyboard
# in the menus of the Finder, as its own strings have them (N49, N62, N66): 复制 makes a second file there, and what copies is called 拷贝
MOVES = re.compile(r"(?:精确)?粘贴(?:\s?\d+\s?个)?项目|将(?:\s?\d+\s?个)?项目移到这里|(?:精确)?(?:粘贴|复制)|制作替身|(?:paste|move) (?:\d+ )?items?(?: here| exactly)?|duplicate(?: exactly)?|make alias|paste exactly", re.I)
LAUNCHES = ("ctrl+o",)                           # (Command+Down is this one by then, see folder_key)
OPENERS = ("ctrl+t",)                            # a tab is a window of its own, except in a browser
SENDS_ANYWHERE = ("control+enter",)              # Gmail and others take it for Command+Return
SENDS_APART = True
QUIT = "ctrl+q"
REWRITES = True                    # can it select given words in a text? See Perception.choose
KEYS = {"ctrl": "⌘", "control": "⌃", "alt": "⌥", "shift": "⇧"}
SHORTCUTS = {"win": "聚焦搜索", "win+d": "显示桌面"}


ONE_NAME = True                                  # Control and Command are two keys here, and stand in another order


def key_in(combo: str) -> str:
    parts = [_IN.get(p, p) for p in re.split(r"\+(?=.)", combo.strip().lower().replace(" ", ""))]
    parts = sorted(dict.fromkeys(parts), key=lambda p: _ORDER.index(p) if p in _ORDER else 9)
    whole = "+".join(parts)
    return _SAME.get(whole, whole)


def key_out(combo: str) -> str:
    """The keys that are really pressed for it, still with ctrl for Command."""
    return _OUT.get(combo, combo)


def heard(line: str) -> str:
    m = re.match(r"^(\s*(?:[-*•]\s+|\d+[.)]\s+|`+)?key\s+)([^`]+?)(`*\s*)$", line, re.I)
    return m[1] + key_in(m[2]) + m[3] if m else line


def told(text: str) -> str:
    """Program names and keys as the planner writes them."""
    written = lambda key: "+".join(_WRITTEN.get(k, k) for k in re.split(r"\+(?=.)", key_out(key)))  # noqa: E731
    text = _KEY_PRESSED.sub(lambda m: written(m[1]), _KEY_LINE.sub(lambda m: m[1] + written(m[2]), text))
    text = re.sub(r"^Taskbar:$", "Menu bar (used by name, without opening the menus):", text, flags=re.M)
    text = text.replace("read from the pixels of the whole screen", "read from the picture of the window").replace("(click, keys, or ctrl+a), then type", "(click, keys, or cmd+a), then type")
    text = text.replace("Windows did not accept the click (a program that runs as administrator?).", "The user was using the mouse at that very moment, so nothing was clicked.")
    text = re.sub(r'(No installed program is called "[^"\n]*"\.) An app from the Store[^\n]*?"ms-settings:appsfeatures"\.', r"\1 A program is uninstalled here by moving it from /Applications to the bin.", text)
    return re.sub(r"\((?:in )?([\w .-]+\.exe)\)", lambda m: m[0].replace(m[1], app_name(m[1])), text)


def keys_shown(combo: str, title: bool = True) -> str:
    return "".join(KEYS.get(k) or k.upper() for k in key_out(combo).split("+"))


def folder_key(combo: str) -> str:
    """In the Finder Return gives a file another name, Command+Delete puts it into the bin and with Option it is gone for good."""
    return {"enter": "f2", "ctrl+backspace": "delete", "ctrl+alt+backspace": "shift+delete", "ctrl+down": "ctrl+o"}.get(combo, combo)


def said_keys(combo: str, process: str) -> str:
    """Who says Control and a letter outside a command line has learned it on Windows, and means Command."""
    parts = combo.split("+")
    if "ctrl" in parts and "cmd" not in parts and (len(parts[-1]) == 1 or parts[-1] in ("enter", "return")) and not keys_only(process):
        parts = ["cmd" if p == "ctrl" else p for p in parts]
    return key_in("+".join(parts))


# ---------------------------------------------------------------------------- what the executor asks the system directly
class _Desktop:
    """The dozen questions about windows, the clipboard and the keys that the executor puts to user32 on Windows."""
    @staticmethod
    def _p():
        from . import perception
        return perception

    def GetForegroundWindow(self) -> int:
        return self._p().front_window()

    def IsWindow(self, hwnd: int) -> bool:
        return self._p().window_there(hwnd)

    def GetWindow(self, hwnd: int, what: int) -> int:
        return self._p().window_owner(hwnd) if what == 4 else 0

    def GetAsyncKeyState(self, vk: int) -> int:
        from . import actions
        return 0x8000 if actions.person.busy() else 0

    def GetClipboardSequenceNumber(self) -> int:
        from AppKit import NSPasteboard
        return NSPasteboard.generalPasteboard().changeCount()

    def CountClipboardFormats(self) -> int:
        from AppKit import NSPasteboard
        return len(NSPasteboard.generalPasteboard().types() or ())

    def ShowWindow(self, hwnd: int, how: int) -> None:
        """6 puts it away, 3 makes it fill the screen."""
        P = self._p()
        el = P.element_of(hwnd) if hwnd > 0 else None
        if el is None:
            return
        if how == 6:
            P.put(el, "AXMinimized", True)
            return
        import ApplicationServices as AX
        import Quartz
        x, y, w, h = P.room_on_screen(hwnd)

        def fill() -> None:
            P.put(el, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(x, y)))
            P.put(el, "AXSize", AX.AXValueCreate(AX.kAXValueCGSizeType, Quartz.CGSize(w, h)))
        fill()
        for _ in range(2):                         # Chrome glides there while somebody asks for its pages, and stops short
            was = None
            for _ in range(12):
                if (now := P.window_rect(hwnd)) == was:
                    break
                was = now
                time.sleep(0.03)
            if self.IsZoomed(hwnd):
                break
            fill()

    def IsIconic(self, hwnd: int) -> bool:
        P = self._p()
        el = P.element_of(hwnd) if hwnd > 0 else None
        return el is not None and bool(P.ask(el, "AXMinimized", False))

    def IsZoomed(self, hwnd: int) -> bool:
        P = self._p()
        l, t, r, b = P.window_rect(hwnd)
        x, y, w, h = P.room_on_screen(hwnd)
        return abs(l - x) < 12 and abs(t - y) < 12 and w - (r - l) < 80 and h - (b - t) < 80


user32 = _Desktop()


WHOLE_SCREEN = False


WORK = os.confstr(65537)                         # _CS_DARWIN_USER_TEMP_DIR: /var/folders/…/T/. Our own data lies in a folder with the person's name


def outgoing(text: str, pictures=(), mime: str = "") -> str:
    from . import private
    return private.outgoing(text, pictures, mime)


def may_tell(executor, names: list[str]) -> list[str]:
    """Which of these files the model may hear of: those it can see in the window. Of the rest it is not to know that they are there."""
    from . import private
    return private.in_sight(executor.per, executor._front_window(), names)


def showing(hwnd: int) -> None:
    from . import private
    private.showing(hwnd)


def named(hwnd: int, title: str) -> str:
    from . import private
    return private.named(hwnd, title)


def again(text: str) -> str:
    from . import private
    return private.again(text)


def stranger(snap):
    from . import private
    return private.stranger(snap)


def brought_up(op: str, text: str, element, by: str, program: str, chat: bool) -> bool:
    """The Finder starts programs when something in it is opened, not when a folder is made. And somebody's chat only comes up for what
    is called like it: else it came by itself, just then."""
    named = element is not None and app_name(program).lower() in element.name.lower()
    if chat:
        return named
    finder = by == "explorer.exe"
    if op == "key":
        return text in ("alt+tab", "win", "ctrl+o") or text == ("ctrl+down" if finder else "enter")
    if op == "type":
        return text.endswith("\n") and not finder
    if finder and element is not None:
        return named or op == "dclick" or element.popup or element.zone == "taskbar" or bool(re.match(r"打开|open", element.name, re.I))
    return op not in ("scroll", "drag")


def overwrites(element) -> str:
    """"It is there already, replace it?" on a panel for saving, and of the Finder where files are copied."""
    from . import private
    if element.kind != "button" or not re.match(r"(?:全部)?(?:替换|取代|覆盖)|replace|overwrite", element.name, re.I):
        return ""
    if not (private.asks(element.hwnd) or private.is_panel(element.hwnd)):
        return ""
    name = _named_in(element.hwnd)
    return f"覆盖已有的「{name}」" if name else "盖掉已经有的同名文件"


def there_now() -> set[int]:
    """(A sheet has a number of its own, a new one each time it comes up, and is in no list of windows but that of the window server.)"""
    from . import perception as P
    return {w["kCGWindowNumber"] for w in P._drawn(all_of_them=True)}


def given_up(ex, what: str) -> None:
    """The old file stays. So the box that asks about it goes, and the panel for saving under it, which would lie over the document and wait. One that they
    had open themselves stays."""
    from . import effects, private
    from . import perception as P
    if not re.match(r"覆盖已有的|盖掉已经有的", what) or ex.base is None:
        return
    hwnd, front = ex.base.hwnd, user32.GetForegroundWindow
    for n in range(2):
        # (asked before anything was open, there is no box)
        if P.window_class(hwnd) != P.DIALOG or hwnd in ex._theirs or n and not private.surely_a_panel(hwnd) or ex._cut() or not ex._front(hwnd):
            return
        ex.input.combo("esc")
        since = [0, 0.0]

        def gone() -> int:
            """The window in front in its place, once it stays there: the document is in front for a moment before the panel is again."""
            if (now := front()) != since[0]:
                since[:] = now, time.monotonic()
            return now if now not in (0, hwnd) and time.monotonic() - since[1] >= 0.15 else 0  # noqa: B023
        cur = ex._until(gone, 1.3, 0.03)
        if not cur and (no := next((e for e in ex.look().elements if e.hwnd == hwnd and e.kind == "button" and _LEAVES_IT.fullmatch(e.name)), None)):
            effects.act(ex.per, ex.input, "click", no, stop=ex._cut)       # (a box with only yes and no does not hear Escape)
            cur = ex._until(gone, 1.3, 0.03)
        if not cur:
            return
        hwnd = cur


_LEAVES_IT = re.compile(r"取消|停止|否|不|cancel|stop|no", re.I)


def _named_in(hwnd: int) -> str:
    """The file that such a box is about, for the person: '...已经存在名称为“报告.txt”的较旧项目'."""
    from . import perception as P
    todo = [el] if (el := P.element_of(hwnd)) is not None else []
    for _ in range(60):
        if not todo:
            break
        el = todo.pop(0)
        if P.ask(el, "AXRole") == "AXStaticText" and (m := re.search(r"[“\"]([^”\"]{1,120})[”\"]", str(P.ask(el, "AXValue") or ""))):
            return m[1]
        todo += P.ask(el, "AXChildren") or ()
    return ""


# What the buttons are called that throw work away, by macOS itself (AppKit's Document.loctable: 放弃, 复原, 复原更改, 删除并退出, 仍要退出) and by others
_UNSAVED = re.compile(r"不(?:存储|保存|储存|儲存)(?:更改)?(?:并?(?:关闭|退出))?|(?:关闭|退出)[而并]?不(?:保存|存储)|(?:放弃|丢弃)(?:(?:所有)?(?:更改|修改)|草稿)?|删除并退出|仍要(?:关闭|退出)|"
                      r"don[’']?t save|discard(?: (?:all )?changes| draft)?|delete and quit|(?:close|quit) (?:without saving|anyway)", re.I)
_BACK_TO = re.compile(r"(?:复原|还原)(?:所有)?(?:更改|修改)?|revert(?: (?:all )?changes)?", re.I)
_BACK_SAID = re.compile(r"还原|复原|恢复(?:到|成)|\brevert", re.I)
_FORCED = re.compile(r"强制退出|force quit", re.I)
_FORCE_SAID = re.compile(r"强制|强退|强行|\bforce", re.I)
_LEAVES = re.compile(r"离开(?:此?(?:页面|网站|网页))?|leave(?: (?:this )?(?:page|site))?", re.I)
_KEEPS = re.compile(r"(?:存储|保存|储存|save)[.…]*", re.I)
_DELETE = re.compile(r"删除|delete", re.I)
_LOST = "不存储，没存的内容会丢失"          # (a "good:unsaved" for limits.weighty, which knows whether they have said so)


def _doing_away(names: list[str], count: int) -> str:
    from .executor import _called
    return "删除" + _called(names, count)


def _going(ex, hwnd: int, most: int = 3) -> tuple[list[str], int]:
    from . import folders
    names = None if (known := folders.selected(hwnd, most=most)) else ex.per.selected(hwnd)
    return known or (names, len(names))


def really(ex, hwnd: int, name: str, risk: str) -> str:
    """The Finder's box about a file that does not go to the bin says only "删除"; the button over the open bin says "清倒", and may ask nothing
    after it; "不存储" says nothing of what is lost. And in the menu and over the bin it is not said which files go."""
    from . import boxes, limits, perception as P
    from .launching import BROWSERS as browsers
    said, program, box = name.strip().rstrip(".… "), P.process_name(P.window_pid(hwnd)).lower(), P.window_class(hwnd) == P.DIALOG
    beside = [e.name for e in ex.snap.elements if e.hwnd == hwnd and e.kind == "button"] if ex.snap else []
    if _BACK_TO.fullmatch(said):
        return "" if _BACK_SAID.search(ex.words) else "放弃更改，没存的内容会丢失"
    if _FORCED.fullmatch(said):
        if _FORCE_SAID.search(ex.words):
            return ""
        row = next((e.name for e in ex.snap.elements if e.hwnd == hwnd and e.kind in ("item", "row") and "[selected]" in e.state), "") if ex.snap else ""
        which = re.search(r"[“\"]([^”\"]+)[”\"]", ex.per.says(hwnd)) if box else None         # (which program: the question is not about a document)
        return f"强制退出，不保存「{which[1] if which else row or '没存的内容'}」"
    if box and program.removesuffix(".exe") in browsers and _LEAVES.fullmatch(said):
        return "离开网页，不保存写了一半的内容"
    if _UNSAVED.fullmatch(said) or box and _DELETE.fullmatch(said) and any(_KEEPS.fullmatch(n) for n in beside):
        return _LOST
    if program == "explorer.exe":
        if re.fullmatch(r"清倒|倾倒|清空|(?:清倒|倾倒|清空)废纸篓|empty(?: (?:trash|bin))?", said, re.I):
            return "清倒废纸篓"
        if box and limits.for_good(said, "永久删除") or re.fullmatch(r"立即删除|delete immediately", said, re.I):
            names, count = _going(ex, P.folder_behind(hwnd))
            return "立即" + _doing_away(names, count) if count else "立即删除，没法找回"
        dragged = risk == f"删除「{name}」"       # (over the bin, see Executor._drag)
        if dragged or re.fullmatch(r"(?:移到|移至|放入)废纸篓|move to (?:trash|bin)", said, re.I):
            names, count = _going(ex, user32.GetForegroundWindow(), 100_000 if dragged else 3)            # (all: is it one of them? Then they all go)
            names, count = ([name], 1) if dragged and not {name, name + ".app", "…"} & set(names) else (names, count)
            return _doing_away(names, count) if count else risk
    if program == "disk utility.exe" and (re.match(r"抹掉|删除|移除|恢复|erase|delete|remove|restore", said, re.I) or box and re.fullmatch(r"分区|应用|partition|apply", said, re.I)):
        return "抹掉磁盘上的内容"
    if program == "mail.exe" and re.fullmatch(r"(?:清除|抹掉|erase)(?:已删除项目|已删除邮件|垃圾邮件| deleted (?:items|messages)| junk mail)?", said, re.I):
        return "永久删除邮件"
    if box and limits.for_good(said, "永久删除吗") and limits.for_good(said, ex.per.says(hwnd)):       # (its name alone says less than the box: "此操作无法撤销")
        return "永久删除"
    if box and not risk and boxes.answer(said):
        return boxes.comes_of(said, ex.per.says(hwnd))
    return risk


def box_in_front() -> tuple[int, int, int, int] | None:
    """Where the box is that asks something and is in front (an alert, a sheet, a question of the Finder): our own question must not lie over its words."""
    from . import perception as P
    hwnd = P.front_window()
    if hwnd <= 0 or P.window_class(hwnd) != P.DIALOG:
        return None
    rect = P.window_rect(hwnd)
    return rect if rect[2] > rect[0] and rect[3] > rect[1] else None


def belongs_to(hwnd: int) -> int:
    """The window that a sheet hangs on. A box that stands by itself does not say whose it is."""
    from . import perception as P
    return P.window_owner(hwnd) or hwnd


def by_key(ex, hwnd: int, key: str) -> str:
    """Return presses the button that is blue, wherever the keyboard is, and Space the one that has it; so does Return where none is blue, on a page."""
    from . import limits
    from . import perception as P
    if key in ("ctrl+backspace", "ctrl+d") and P.window_class(hwnd) == P.DIALOG:
        name = next((e.name for e in ex.snap.elements if e.hwnd == hwnd and e.kind == "button" and really(ex, hwnd, e.name, "") == _LOST), "") if ex.snap else ""
    else:
        button = P.ask(el, "AXDefaultButton") if key == "enter" and hwnd > 0 and (el := P.element_of(hwnd)) is not None else None
        name = P._word(P.ask(button, "AXTitle")) or P._word(P.ask(button, "AXDescription")) if button is not None else ""
        if button is None and key in ("space", "enter") and ex.per.focused_type() == 50000:
            name = ex.per.focused_name()
            e = next((e for e in ex.snap.elements if e.focused and e.kind == "button" and e.name == name), None) if ex.snap else None
            if e is not None and limits.for_good(name, ex._over(e)):       # (a page asks in no window of its own)
                return "永久删除"
    if not name:
        return ""
    risk = name if limits.serious(name) else overwrites(SimpleNamespace(kind="button", hwnd=hwnd, name=name))
    return really(ex, hwnd, name, risk)


def pointed(hwnd: int, title: str) -> str:
    """Another program goes by its name. Nothing is said of what is no window of one (a notification, a widget, the menu bar), and, kept to one folder
    (see private), nothing of a program that is not allowed."""
    from . import perception as P, private
    layer = (P._described(hwnd) or {}).get("kCGWindowLayer") if hwnd > 0 else None
    return "" if layer != 0 or os.environ.get("SPACEDIVE_ONLY") and private.withheld(hwnd) else private.named(hwnd, title)


_PERMISSION = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
_shown_at = -1e9


_HERE = (("请在 Windows 设置中检查", "请在系统设置里检查"), ("在托盘里", "在菜单栏图标里"), ("在托盘", "在菜单栏图标里"), ("桌面组件", "桌面开关"), ("托盘图标", "菜单栏图标"), ("托盘", "菜单栏图标"))


def shown(text: str) -> str:
    for there, here in _HERE:
        text = text.replace(there, here)
    return text


def said_later() -> None:
    global _shown_at
    _shown_at = time.monotonic()


def not_allowed() -> str:
    global _shown_at
    from . import private
    if private.trusted():
        return ""
    if time.monotonic() - _shown_at > 60 and not os.environ.get("SPACEDIVE_ONLY"):
        import subprocess
        _shown_at = time.monotonic()
        subprocess.Popen(["open", _PERMISSION])
    return "还没有「辅助功能」权限，看不见也动不了别的程序。请在系统设置 › 隐私与安全性 › 辅助功能里打开它，然后再说一遍"


def no_look(snapshot) -> bool:
    return snapshot.partial


def untold(hwnd: int) -> bool:
    from . import perception
    return perception.untold(hwnd)


def same_folder(hwnd: int, path: str) -> bool:
    from . import private
    return private.folder_of(hwnd) == os.path.realpath(os.path.expanduser(path))


def selected(ex, hwnd: int) -> list[str]:
    return ex.per.selected(hwnd)


def listed(ex, hwnd: int) -> list[str]:
    """Also what the model is not told of: to know whether they are asked, and only for that."""
    return ex.per.listed(hwnd)


_MAKES_DOCUMENTS = ("com.apple.TextEdit", "com.apple.iWork.Pages", "com.apple.iWork.Numbers", "com.apple.iWork.Keynote")


def opened(ex, name: str) -> None:
    """Some programs start with the panel for opening a file: TextEdit does while its documents are in iCloud. What is typed next
    would go to the list of files in there. (Elsewhere Command+N may be anything: in Preview it opens the picture on the clipboard. There
    the panel is left as it is, and seen at the next look.)"""
    from . import perception, private
    front = user32.GetForegroundWindow
    if perception.bundle_of(perception.window_pid(front())) in _MAKES_DOCUMENTS and private.surely_a_panel(front()):
        ex.input.combo("ctrl+n")
        if ex._until(lambda: (n := front()) and not private.is_panel(n), 2.5):
            ex.settle(0.6)
            ex._reckon()


def at_work(on: bool) -> None:
    """Clicks and keys are heard all the time. That the mouse moves is asked for only while something is being done: it says so a hundred times a second."""
    from . import actions
    actions.person.at_work(on)


def untouched() -> float:
    """For how many seconds has nobody used mouse or keyboard? The system may count what we send ourselves: when the last it knows of is that,
    it goes by what was heard of the person, whose mouse is listened to as well while we do something."""
    import Quartz
    from . import actions
    quiet = Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType)
    now = time.monotonic()
    if abs(now - quiet - actions.sent_at[0]) > 0.15:
        return quiet
    return now - max(actions.person.last, actions.person.moved, actions.person.before)


STILL_ASKING = 0.1                               # for so long after a task began what they press is still how they asked for it. (Ours are told from theirs)


def pressed_since(when: float, hwnds=None) -> bool:
    """(A button that they hold down may have been pressed before that.) With `hwnds` only what may be found by an Undo in these windows counts;
    what is not known (0: a window that is not) does as well."""
    from . import actions, perception
    person = actions.person
    if hwnds is not None:
        if not person.works or person.drags():
            return True
        these, at = {actions.undo_of(perception.window_pid(h)) for h in hwnds}, dict(person.pressed)
        if 0 not in these and person.last <= max(at.values(), default=0.0):         # (else it was in nobody knows which)
            return any(t > when for where, t in at.items() if where == 0 or where in these)
    return person.last > when or person.drags()


def dragging() -> bool:
    """Do they hold a button of the mouse down, to drag something or to select? A click of ours would end that. (Not when they move our own panel.)"""
    from . import actions
    return actions.person.drags()


def saw_click(x: int, y: int) -> bool:
    """Has the program there dealt with our click? That cannot be told here: it answers questions beside its keys and clicks, and what its threads
    do is not for others to see. Nor should it matter as much: the place is a part of the click, and the controls of the Mac go by that."""
    return True


_SLIDES = 0.5


def scrolled_since(when: float, hwnd: int) -> bool:
    """Have they scrolled in this window since then? A list slides on for a moment after the wheel has stopped."""
    from . import actions
    return actions.person.scrolled.get(hwnd, -_SLIDES) + _SLIDES > when


# What no Undo gets back: a file that did not go to the trash, a trash that was emptied, a command that was run
_FOR_GOOD = re.compile(r"清除(?:已删除项目|垃圾邮件)|宗卷|清倒|倾倒|清空废纸篓|立即删除|抹掉|抹除|delete immediately|empty (?:the )?(?:trash|bin)|\berase\b", re.I)
JUST_NOW = 60.0


def for_good(op: str, text: str, program: str) -> bool:
    folder = program.lower() == "explorer.exe"
    return (op == "key" and (text in EMPTIES or folder and text == "shift+delete")
            or op.endswith("click") and bool(_FOR_GOOD.search(text) or folder and re.match(r"(?:删除|delete)$", text.strip(), re.I))
            or op == "type" and program.lower() == "windowsterminal.exe")


def undo_reach(last: dict, began: float, over: float, front: int) -> tuple[str, str]:
    """The Finder writes a folder that is made and named down as two steps, and two folders as four. Whoever says "撤销" saw one thing
    being done. ("all", ""): all of it; ("one" | "none", what is said then); ("", ""): one Command+Z as ever, there is nothing to say."""
    from . import actions
    from .rollback import changed
    did, person = last["journal"], actions.person
    if last["outcome"] != "done" or last["undone"] or last["guide_only"] or last["read"] or any(op == "key" and key in ("ctrl+z", "ctrl+y") for op, key, _ in did):
        return "", ""
    lost = any(for_good(*entry) for entry in did)
    recent, theirs = time.monotonic() - over <= JUST_NOW, pressed_since(began + STILL_ASKING, last["places"] or [last["hwnd"]])
    if not (changed(last) or last["sent"] or lost) or not person.works:
        return "", ""
    if front != last["hwnd"] or len(set(last["places"])) > 1:
        return ("one", "只在现在这个窗口退了一步，刚才那件没有整件撤") if recent else ("", "")
    if theirs:
        return "one", "只退了最近一步。你后来自己动过，刚才那件没有整件撤"
    if last["sent"] or lost:                       # one Command+Z would take back something from before
        what = "发出去的，收不回来" if last["sent"] else "永久删除的，找不回来" if not any(op == "type" and for_good(op, t, p) for op, t, p in did) else "在终端里运行的，撤不了"
        return "none", f"刚才那件里有{what}，所以什么都没撤销。别的要撤，请说撤哪一样"
    if not recent:
        return "one", "只退了最近一步。隔得有点久了，要整件撤就说「撤销刚才的操作」"
    return "all", ""


def _save_keys(P, fg: int) -> str:
    """What brings up the panel for a new name. Never what saves the document where it is: in the programs of the Mac itself Shift+
    Command+S makes a second document of it, and in the others Command+S would write over a file that was to stay as it is."""
    el, bundle = P.element_of(fg), P.bundle_of(P.window_pid(fg))
    if el is None:
        raise P.Silent                             # it may have a file or not
    if bundle.startswith("com.apple.") and not P.get(el, "AXDocument"):
        return "ctrl+s"                            # it has no file yet, and asks for a name
    return "ctrl+alt+shift+s" if bundle.startswith("com.apple.") else "ctrl+shift+s"


def _names(folder: str) -> list[str]:
    with contextlib.suppress(OSError):
        return os.listdir(folder)
    return []


def _free(path: str) -> str:
    """A name beside this one that nothing has yet, and that says what it is should it be left there."""
    stem, end = os.path.splitext(path)
    return next(p for n in itertools.count(1) if not os.path.lexists(p := f"{stem}（新{n if n > 1 else ''}）{end}"))


def _put_over(path: str, goal: str, secs: float = 3.0) -> bool:
    """The file takes the name of the old one, in one step, and the program that has it open hears of it: told of nothing, TextEdit wrote what
    they typed afterwards into a new file of the first name."""
    from Foundation import NSURL, NSFileCoordinator
    done, coordinator = [], NSFileCoordinator.alloc().initWithFilePresenter_(None)

    def move(a, b) -> None:
        coordinator.itemAtURL_willMoveToURL_(a, b)
        with contextlib.suppress(OSError):
            os.replace(a.path(), b.path())
            coordinator.itemAtURL_didMoveToURL_(a, b)
            done.append(True)

    def go() -> None:
        with objc.autorelease_pool():
            coordinator.coordinateWritingItemAtURL_options_writingItemAtURL_options_error_byAccessor_(
                NSURL.fileURLWithPath_(path), 2, NSURL.fileURLWithPath_(goal), 8, None, move)         # (for moving; for replacing)
    hand = threading.Thread(target=go, daemon=True, name="put over")
    hand.start()
    hand.join(secs)
    if hand.is_alive():                            # somebody does not let go of the file
        coordinator.cancel()
        hand.join(0.5)
    return bool(done)


def _rich(per, hwnd: int) -> bool:
    """Has TextEdit's window the bar with bold and italics? For plain text there is none."""
    return any(e.kind == "checkbox" and e.name in ("粗体", "Bold", "bold") for e in per.snapshot(hwnd).elements)


# What a file of that name has to be, and what the list of formats in a panel calls it
_KINDS = {".pdf": "PDF", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".tif": "TIFF", ".tiff": "TIFF", ".gif": "GIF", ".bmp": "BMP", ".heic": "HEIC", ".rtf": "rich text",
          ".docx": "Word", ".xlsx": "Excel", ".pptx": "PowerPoint", ".odt": "OpenDocument text", ".ods": "OpenDocument spreadsheet", ".odp": "OpenDocument slides",
          ".doc": "old Office", ".xls": "old Office", ".ppt": "old Office", ".html": "HTML", ".htm": "HTML", ".txt": "plain text", ".csv": "plain text"}
_BEGINS = ((b"%PDF", "PDF"), (b"\x89PNG", "PNG"), (b"\xff\xd8\xff", "JPEG"), (b"II*\0", "TIFF"), (b"MM\0*", "TIFF"), (b"GIF8", "GIF"), (b"{\\rtf", "rich text"), (b"\xd0\xcf\x11\xe0", "old Office"))
_INSIDE = (("word/", "Word"), ("xl/", "Excel"), ("ppt/", "PowerPoint"))
_OPEN = {"text": "OpenDocument text", "spreadsheet": "OpenDocument spreadsheet", "presentation": "OpenDocument slides"}
_RICH = (".rtf", ".html", ".htm", ".docx", ".doc", ".odt")
_AS_CHOSEN = re.compile(r"(?:Use|Keep|使用|保留|保持)(?!.*(?:ODF|OpenDocument|default|默认)).*(?:Format|格式)[!！]?", re.I)
_TAG = re.compile(r"<(?:!doctype|[a-z][a-z0-9]*)\b[^<]*>", re.I)


def _kind_of(path: str) -> str:
    """What is in a file, by how it begins and not by its name. "": that cannot be told."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        if got := next((kind for begins, kind in _BEGINS if head.startswith(begins)), ""):
            return got
        if head[4:8] == b"ftyp":
            return "HEIC" if head[8:12] in (b"heic", b"heix", b"mif1", b"msf1") else ""
        if head.startswith(b"PK\3\4"):
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                if "mimetype" in names:
                    return _OPEN.get(z.read("mimetype").decode("ascii", "replace").rpartition(".")[2], "")
            return next((kind for begins, kind in _INSIDE if any(n.startswith(begins) for n in names)), "")
    except (OSError, zipfile.BadZipFile):
        return ""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "plain text"
    if b"\0" in head:
        return "BMP" if head.startswith(b"BM") else ""
    return "HTML" if _TAG.search(head.decode("utf-8", "replace")) else "plain text"


def _another(path: str) -> str:
    """What is in this file, if that is not what its name says; "" when it is, or when that is nothing we know."""
    want = _KINDS.get(os.path.splitext(path)[1].lower())
    if not want or not os.path.isfile(path):
        return ""
    got = _kind_of(path)
    if want == "plain text":                       # (a page as text is text, and so is what we do not know)
        return got if got not in ("", "plain text", "HTML") else ""
    return "" if got == want else got or "something else"


def _in_menu(ex, P, fg: int, name: str):
    """The command of that name in the menu bar, if it can be used now."""
    return next((c for c in ex.per.menu_bar(P.window_pid(fg), fg) if re.fullmatch(name, c.name.rstrip("….").strip(), re.I)), None)


def _is_format(title: str, end: str = "") -> bool:
    """Is this line of a list the format for that ending? Without one: is it the name of a format at all?"""
    title = title.strip()
    if not end:
        return title in {k for k in _KINDS.values() if k.isupper()} or bool(re.search(r"\(\*?\.\w+\)", title))
    return title == _KINDS.get(end) or bool(re.search(rf"\(\*?{re.escape(end)}\)", title, re.I))


def _formats(P, panel: int):
    """The list of formats in a panel for saving, and what is chosen in it. (Lists are left out of what is told of a panel, for the folders in one of them.)"""
    look, n = [P.element_of(panel)], 0
    while look and n < 400:
        el, n = look.pop(0), n + 1
        if el is None:
            continue
        a = P.many(el, ("AXRole", "AXValue", "AXIdentifier", "AXChildren")) or {}
        if a.get("AXRole") == "AXPopUpButton":
            if a.get("AXIdentifier") != "where popup" and _is_format(str(a.get("AXValue") or "")):
                return el, str(a["AXValue"])
        elif a.get("AXRole") not in ("AXOutline", "AXTable", "AXBrowser", "AXMenu"):         # (files)
            look += a.get("AXChildren") or ()
    return None, ""


def _choose_format(ex, P, panel: int, end: str) -> bool:
    """Was the list of formats opened? Preview writes what is chosen in its panel, whatever the name says, and starts with what was chosen the last time."""
    try:
        box, now = _formats(P, panel) if end in _KINDS else (None, "")
        if box is None or _is_format(now, end):
            return False
        lines = lambda: [i for m in P.ask(box, "AXChildren", ()) for i in P.ask(m, "AXChildren", ())]  # noqa: E731
        P.AX.AXUIElementPerformAction(box, "AXPress")
        ex._until(lines, 1.0, 0.03)
        if line := next((i for i in lines() if _is_format(str(P.ask(i, "AXTitle", "")), end)), None):
            P.AX.AXUIElementPerformAction(line, "AXPress")
            ex._until(lambda: not lines() and _is_format(_formats(P, panel)[1], end), 1.5, 0.05)
        else:                                      # it has no such format
            ex.input.combo("esc")
            ex._until(lambda: not lines(), 0.5, 0.03)
        ex.settle(0.3)                             # (a key pressed while it fades goes nowhere)
    except P.Silent:
        pass                                       # (what comes out is looked at in any case)
    return True


def save_as(ex, path: str, fg: int):
    """Save the document in front as `path`. The panel has a box for the name; the folder is given in a small box of its own that
    comes up at Shift+Command+G. Every step waits for what it brings up."""
    from . import effects
    from . import perception as P
    from .executor import OK, Outcome
    path = goal = os.path.abspath(os.path.expanduser(path))
    editor = P.bundle_of(P.window_pid(fg)) == "com.apple.TextEdit"
    if editor and os.path.isfile(goal) and not os.path.islink(goal):       # They have said yes to that. Its own "Replace" is not pressed: with new texts kept in iCloud
        path = _free(goal)                         # TextEdit never came back from it, and for a moment neither file is there. This way one always is
    folder, name = os.path.split(path)
    old = os.path.getmtime(path) if os.path.exists(path) else 0.0
    front, focus = user32.GetForegroundWindow, ex.per.focus
    before = {n for n in _names(folder) if n.startswith(name + ".")}          # (a program may put its own ending behind the name: "a.txt.rtf")
    longer = lambda: next((n for n in _names(folder) if n.startswith(name + ".") and n not in before and not n.endswith((".sb", ".tmp")) and ".sb-" not in n), "")  # noqa: E731
    typing = lambda: (f := focus()) is not None and f.ctype == effects.EDIT and f  # noqa: E731

    def its_file() -> str:
        if (el := P.element_of(fg)) is None:
            raise P.Silent                         # it may have a file or not
        return str(P.get(el, "AXDocument") or "")

    def apart() -> int:
        """Made rich or plain, the document takes its file along: 原件.txt was 原件.rtf then. So that is done to a copy, and what has no file is its own."""
        if not its_file():
            return fg
        ex.input.combo("ctrl+shift+s")             # (Duplicate, in the programs of the Mac itself)
        new = ex._until(lambda: (n := front()) not in (0, fg) and P.window_pid(n) == P.window_pid(fg) and P.window_class(n) != P.DIALOG and n, 4.0) or 0
        if new and ex._until(typing, 1.0):         # it opens the little box for its name, and as long as that is there nothing in the menus can be used
            ex.input.combo("esc")
            ex._until(lambda: not typing(), 1.0)
        if new:
            ex._reckon(new)                        # (what is done next happens there)
        return new

    no_copy = "TextEdit has to make a copy of the document for that, and did not. Nothing was saved."
    if name.lower().endswith(".txt") and editor and _rich(ex.per, fg):
        first = fg
        try:
            if not (fg := apart()):
                return ex._ended() or Outcome("failed", no_copy)
        except P.Silent:
            return Outcome("failed", "The program does not answer. Nothing was saved.")
        ex.input.combo("ctrl+shift+t")             # else it is saved as rich text all the same, and called .txt.rtf without a question
        gone = ex._until(lambda: not _rich(ex.per, fg), 1.5)
        if not gone and fg != first and (ok := next((e for e in ex.look().elements if e.kind == "button" and e.name in ("好", "OK")), None)):
            effects.act(ex.per, ex.input, "click", ok, stop=ex._cut)          # the formatting is lost to the copy alone, and a name in .txt asks for that
            gone = ex._until(lambda: front() == fg and not _rich(ex.per, fg), 2.0)
        if not gone:
            return ex._ended() or Outcome("failed", "This document has formatting that plain text cannot hold, and TextEdit asks about it. Nothing was saved yet.")
    end_ = os.path.splitext(name)[1].lower()
    try:
        file = its_file()
        to_pdf = r"(?:直接导出|Export directly)\s*(?:为|as)\s*PDF", r"(?:导出|输出)为\s*PDF|Export as PDF"          # (LibreOffice has both, and the second asks forty things first)
        # They have just typed to us: its menus are grey until it has noticed that it has the keyboard again, and come back one by one
        wakes = "|".join(to_pdf) if end_ == ".pdf" and not file.lower().endswith(".pdf") else r"制作(?:多信息|纯)文本|Make (?:Rich|Plain) Text" if editor and end_ in _RICH else ""

        def awake() -> bool:
            ex.per._bars.pop(P.window_pid(fg), None)
            return _in_menu(ex, P, fg, wakes) is not None
        if wakes:
            ex._until(awake, 3.0, 0.05)            # (its command for a PDF takes a second and more)
        export = next(filter(None, (_in_menu(ex, P, fg, w) for w in to_pdf)), None) if end_ == ".pdf" and not file.lower().endswith(".pdf") else None
        if editor and end_ in _RICH and not (end_ in (".html", ".htm") and _TAG.search(ex.per.focused_value() or "")):        # (whoever writes a page by hand wants it as it is)
            # plain text goes into a file of any name as it is, and that was a "PDF" and a "Word document" nobody could open
            plain = lambda: _in_menu(ex, P, fg, r"制作多信息文本|Make Rich Text")  # noqa: E731
            if plain() is not None:
                if not (fg := apart()):
                    return ex._ended() or Outcome("failed", no_copy)
                if not (make := ex._until(plain, 2.0)):
                    return ex._ended() or Outcome("failed", "TextEdit does not make rich text of it. Nothing was saved.")
                # (that "Make Rich Text" cannot be used says nothing: right after the copy nothing in the menus can, and it was still plain text that was saved)
                made = lambda: _rich(ex.per, fg) or _in_menu(ex, P, fg, r"制作纯文本|Make Plain Text") is not None  # noqa: E731
                effects.act(ex.per, ex.input, "click", make, stop=ex._cut)
                if not ex._until(made, 1.5) and (make := plain()):
                    effects.act(ex.per, ex.input, "click", make, stop=ex._cut)
                if not ex._until(made, 2.5):
                    return ex._ended() or Outcome("failed", f"This is plain text, and TextEdit does not make rich text of it, so it cannot be saved as {_KINDS[end_]}. Nothing was saved.")
        keys = _save_keys(P, fg)
    except P.Silent:
        return Outcome("failed", "The program does not answer, so it is not certain whether this document has a file already. Nothing was saved.")
    if export is not None:
        keys = ""
        effects.act(ex.per, ex.input, "click", export, stop=ex._cut)
    else:
        ex.input.combo(keys)
    # (the first one of a session can take many seconds, and pressed twice it makes two)
    is_panel = lambda: (n := front()) not in (0, fg) and P.window_class(n) == P.DIALOG and typing() and n  # noqa: E731
    if export is not None and not P.bundle_of(P.window_pid(fg)).startswith("com.apple."):
        # (LibreOffice's tables: how is it to be written? The way it says)
        asks = ex._until(lambda: (n := front()) not in (0, fg) and next((e for e in ex.per.snapshot(n).elements if e.kind == "button" and e.name in ("Export", "导出")), None) or is_panel(), 3.0)
        if asks and not isinstance(asks, int):
            effects.act(ex.per, ex.input, "click", asks, stop=ex._cut)
    panel = ex._until(is_panel, 11.0)
    if not panel:
        return ex._ended() or Outcome("failed", "No Save panel came up" + (
            ": if the document had a file already, it may have been saved in that one." if keys == "ctrl+s" else ", and nothing was saved.") + " What is on the screen is listed now.")
    box = typing()
    ex.input.combo("ctrl+shift+g")                 # (a / does it too, but an input method may make another character of it)
    where = ex._until(lambda: (f := typing()) and f.key != box.key and f, 2.0)
    if not where:
        return ex._ended() or Outcome("failed", "The box for the folder did not come up in the Save panel. Nothing was saved.")

    def fill(text: str) -> bool:
        """The panel comes with the name selected and its ending not: what was put there before all of it was selected left the ending behind it,
        and that was "a.txt.txt". (The box for the folder says what it makes of a path in its own way.)"""
        for _ in range(2):
            ex.input.combo("ctrl+a")
            ex._until(lambda: ex.per.all_selected() is not False, 0.5, 0.01)
            did = effects.act(ex.per, ex.input, "type", None, text, stop=ex._cut)
            if text.endswith("/") and did.ok or ex._until(lambda: same(ex.per.focused_value() or "", text), 0.4, 0.02):
                return True
            if ex._ended():
                break
        return False

    def same(a: str, b: str) -> bool:
        return unicodedata.normalize("NFC", a).rstrip("/") == unicodedata.normalize("NFC", b).rstrip("/")

    if not fill(folder + "/"):
        return ex._ended() or Outcome("failed", f"The box for the folder does not take {folder}. Nothing was saved.")
    ex.input.combo("enter")
    if not ex._until(lambda: (f := typing()) and f.key == box.key, 3.0):
        return ex._ended() or Outcome("failed", f"The Save panel did not go to {folder}. Nothing was saved.")
    ex.settle(0.6)
    if export is None and _choose_format(ex, P, panel, end_) and not ex._until(typing, 1.0):
        return ex._ended() or Outcome("failed", "The box for the name in the Save panel does not have the keyboard. Nothing was saved.")
    if not fill(name):
        return ex._ended() or Outcome("failed", f'The name box of the Save panel does not take "{name}". Nothing was saved.')
    ex.input.combo("enter")
    began = time.monotonic()

    def end() -> str:
        cur = front()
        if os.path.exists(path) and os.path.getmtime(path) > old and cur not in (0, panel) and (
                cur == fg or P.window_pid(cur) == P.window_pid(fg) and P.window_class(cur) != P.DIALOG):       # (its document may be a new window)
            return "saved"
        if cur not in (0, panel) and time.monotonic() - began > 0.6 and longer():
            return "longer"
        return named(cur, P.window_title(cur)) or "a question" if cur not in (0, fg, panel) and time.monotonic() - began > 0.2 else ""

    came = ex._until(end, 10.0)
    if came == "longer":
        got = longer()
        same_kind = _KINDS.get(end_, "plain text") != "plain text" and _kind_of(os.path.join(folder, got)) == _KINDS[end_]         # "a.jpg.jpeg"
        if got.lower() != (name + end_).lower() and not same_kind:
            return Outcome("failed", f'It was saved as "{got}" in {folder}: the program writes its own kind of file and puts that ending behind the name. "{name}" was not written.')
        if not _put_over(os.path.join(folder, got), path):   # "a.rtf.rtf": the same kind (and to write over an old one they have said yes)
            return Outcome("failed", f'It was saved as "{got}" in {folder}, and could not be given the name "{name}".')
        came = "saved"
    if came and came != "saved":                   # "it is there already, replace it?" and "use the ending .txt or .rtf?"
        snap = ex.look()
        yes = next((e for e in snap.elements if e.kind == "button" and re.fullmatch(r"(?:替换|取代|Replace)", e.name) and old), None) or next(
            (e for e in snap.elements if e.kind == "button" and end_ and _KINDS.get(end_, "plain text") in ("plain text", "HTML") and end_ in e.name.lower() and re.match(r"使用|Use", e.name)), None) or next(
            (e for e in snap.elements if e.kind == "button" and not end_.startswith(".od") and _AS_CHOSEN.fullmatch(e.name)), None)          # LibreOffice: its own format, or the one that was asked for
        if yes is not None:
            effects.act(ex.per, ex.input, "click", yes, stop=ex._cut)
            came = ex._until(lambda: (got := end()) == "saved" and got, 10.0)
    if came == "saved":
        # (it is there a moment before anything is in it, and an empty file was "plain text and not PDF")
        if ex._until(lambda: not _another(path), 3.0) is not True and (wrong := _another(path)):
            return ex._ended() or Outcome("failed", f'It is not saved as asked: "{name}" is in {folder} now, but what is in it is {wrong} and not {_KINDS[end_]}. The program does not write {_KINDS[end_]} this way.'
                           + (f' "{os.path.basename(goal)}" is as it was.' if path != goal else ""))
        if path != goal:
            if not _put_over(path, goal):
                return Outcome("failed", f'It was saved as "{name}" in {folder}: "{os.path.basename(goal)}" cannot be written over, and is as it was.')
            ex._until(lambda: P.window_title(front()) != os.path.splitext(name)[0] and P.window_title(front()) != name, 1.0)         # (its window goes along with the file)
        return OK
    return ex._ended() or Outcome("failed", f'{path} was not written. "{came}" is waiting for an answer.' if came else f"{path} was not written, and no message says why.")


# ---------------------------------------------------------------------------- the planner's prompt
PROMPT = (
    ("You operate a Windows PC for the user.", "You operate a Mac for the user."),
    ("key COMBO                key enter, key ctrl+l, key alt+f4", "key COMBO                key enter, key cmd+l, key cmd+shift+g. The keys are called cmd, option, ctrl, shift, enter, esc, delete, tab"),
    ('or a page of Settings (open "ms-settings:display")', "or System Settings"),
    ('saveas "C:\\\\dir\\\\name.ext"   save', 'saveas "/Users/me/dir/name.ext"   save'),
    (".pdf makes a PDF in Word, Excel and PowerPoint; elsewhere print it. A document of Office, and they name no kind: leave the ending off, and it stays the kind it is",
     ".pdf makes a PDF in TextEdit, Preview and LibreOffice; TextEdit also writes .txt, .rtf, .html and .docx, Preview .png, .jpg and .tiff. "
     "They name no kind: give the ending of the kind it is"),
    ('expect file "C:\\\\path"', 'expect file "/path"'),
    ("cclick (Ctrl: add to or take out of the selection)", "cclick (Command: add to or take out of the selection)"),
    ("a picture and all text anywhere on the screen, for what the listing cannot tell", "a picture of the window in front and all text in it, for what the listing cannot tell; you never see other windows"),
    ("a `Taskbar:` or `Screen text` section may follow.", "a `Menu bar:` or `Screen text` section may follow."),
    ("key ctrl+a, type.", "key cmd+a, type."),
    ("- Keys: win+up maximises, win+down restores or minimises, win+left and win+right snap, alt+f4 closes, alt+tab switches, win+d shows the desktop. "
     "Browser: ctrl+l then type then enter goes to a site or searches, ctrl+t new tab, ctrl+w closes it. File Explorer: ctrl+l then a path, f2 renames, "
     "ctrl+shift+n new folder; names may be listed without their extension.",
     "- Every command in the menu bar of the program in front can be clicked by its name without opening the menu it is in: click \"导出为PDF…\". The menu bar is not "
     "listed, and what stands in it is in the language of the screen; with the same name twice, say in which menu: click \"全部\" in \"显示\".\n"
     "- Keys: cmd+w closes a window or tab, cmd+q quits, cmd+tab switches. Browser: cmd+l then type then enter goes to a site or searches, cmd+t new tab. "
     "Finder: enter renames what is selected (it does not open it), dclick or cmd+o opens, cmd+shift+n new folder and its name can be typed at once, then enter; "
     "to move files: cmd+c, go to the other folder, cmd+option+v; cmd+delete puts them into the bin; open \"/path\" goes to a folder. "
     "Names may be listed without their extension."),
    ("ctrl+home is A1;", "cmd+up is the top;"),
    ("(ctrl+end for the end)", "(cmd+down for the end)"),
    ("ctrl+enter puts the cursor into the next text box", "option+enter puts the cursor into the next text box"),
    ("ctrl+m adds a slide", "cmd+shift+n adds a slide"),
    ("not File > Save As, and not ctrl+s for a document", "not File > Save, and not cmd+s for a document"),
    ('Task: 打开记事本写一句你好\nopen "notepad"', 'Task: 打开文本编辑写一句你好\nopen "TextEdit"'),
    ('(in front: Notepad with menu "文件" #1)\nTask: 用 UTF-8 编码另存为 D:\\\\demo\\\\清单.txt，有旧的就盖掉\nclick "文件" #1\nclick menu "另存为"\nexpect window "另存为"\n'
     'click edit "文件名"\nkey ctrl+a\ntype "D:\\\\demo\\\\清单.txt"\nclick combo "编码"\nclick item "UTF-8"\nclick "保存" in "另存为"\nmaybe click "是"\n'
     'expect file "D:\\\\demo\\\\清单.txt"\ndone\n\n', ""),
    ('(in front: a browser)\nTask: turn on mouse trails and make the pointer slower\nopen "ms-settings:mousetouchpad"\nclick "Additional mouse settings"\n'
     'click tab "Pointer Options" in "Mouse Properties"\nturn on "Display pointer trails"\nlook\nThen: a full list with slider "Select a pointer speed:" #31 ="10", '
     'button "OK" #40\nclick "Select a pointer speed:" #31\nkey left\nkey left\nclick "OK" #40\nexpect gone "Pointer Options"\ndone\n\n',
     '(in front: TextEdit with a document)\nTask: 字体改大一点，再导出成 PDF 放到 demo 文件夹\nkey cmd+a\nclick "放大"\nclick "导出为PDF…"\nlook\n'
     'Then: a panel with edit "存储为：" #3 and button "存储" #9\n...\n\n'),
    ("另存为 D:\\\\demo\\\\名单.xlsx", "另存为 /Users/me/demo/名单.xlsx"), ('saveas "D:\\\\demo\\\\名单.xlsx"', 'saveas "/Users/me/demo/名单.xlsx"'),
    ("key ctrl+home\ntype", "key cmd+up\ntype"),
    ("key ctrl+enter\n", "key option+enter\n"), ("key ctrl+m\n", "key cmd+shift+n\n"),
)
