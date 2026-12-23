"""Low-level input: keyboard, mouse, window switching and app launching.

Everything injected here is stamped with MAGIC and a timestamp so the rest of the app
can tell its own input from the person's (the person's input always wins).
"""
from __future__ import annotations

import ctypes
import functools
import json
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import perception as P
from .targets import LOOSE, fold, grade

user32 = ctypes.WinDLL("user32", use_last_error=True)

MAGIC = 0x10CA1D1E
ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_MOVE = 0x1
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_WHEEL = 0x800


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.BringWindowToTop.argtypes = [wintypes.HWND]

VK = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B, "super": 0x5B,
    "capslock": 0x14, "printscreen": 0x2C, "apps": 0x5D, "menu": 0x5D,
    "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE, "slash": 0xBF,
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3,
    "=": 0xBB, "-": 0xBD, ",": 0xBC, ".": 0xBE, "/": 0xBF, ";": 0xBA, "'": 0xDE,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC, "`": 0xC0,
}
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x6F + _i
# the number pad: these reach an app as digits and operators whatever input method is active
for _i in range(10):
    VK[f"num{_i}"] = 0x60 + _i
VK.update({"multiply": 0x6A, "add": 0x6B, "subtract": 0x6D, "decimal": 0x6E, "divide": 0x6F})
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x5D}
MODIFIERS = {0x11, 0x10, 0x12, 0x5B}
SHELL = {"startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "shellexperiencehost.exe"}
ANYWHERE = {0x5B, 0xAF, 0xAE, 0xAD, 0xB3}      # Windows key, volume, play: these are for no window in particular


def _vk(name: str) -> int | None:
    name = name.strip().lower()
    if name in VK:
        return VK[name]
    if len(name) == 1 and (name.isalnum()):
        return ord(name.upper())
    return None


def parse_combo(combo: str) -> list[int] | None:
    parts = [p for p in re.split(r"\s*\+\s*", combo.strip()) if p]
    if combo.strip().endswith("+") and combo.strip() != "+":
        parts.append("plus")
    codes = [_vk(p) for p in parts]
    return None if (not codes or any(c is None for c in codes)) else codes  # type: ignore[return-value]


def _by_hand(fn):
    """One movement of our hand. Another thread that looks at the pointer in the middle of it sees it somewhere we
    have not written down yet, and would take our hand for the person's."""
    @functools.wraps(fn)
    def one(self, *args, **kwargs):
        with self.hand:
            return fn(self, *args, **kwargs)
    return one


class Input:
    def __init__(self) -> None:
        self.last_inject = 0.0
        self.hand = threading.RLock()                 # held while we move or press the mouse
        self.left_at: tuple[tuple[int, int], ...] = ()       # where we last left the pointer: as asked for, and as it was read back
        self.last_mouse = 0.0         # when we last moved or pressed the mouse ourselves
        self.typing_delay = 0.004     # seconds between character chunks
        self.soft = False             # lines are ended with Shift+Enter
        self.chunk = 24
        self.cut = ""                 # why the last text() ended early: "stopped", "focus" (another window came to the front)
        self.missed: tuple[int, float] | None = None      # a window that would not come to the front, and when that was

    # -- plumbing -------------------------------------------------------------
    def _send(self, items: list[INPUT]) -> bool:
        """False when Windows did not take all of it."""
        arr = (INPUT * len(items))(*items)
        self.last_inject = time.monotonic()
        sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
        self.last_inject = time.monotonic()
        P.Events.poke()
        return sent == len(items)

    def _astray(self) -> bool:
        """The window the next keys are for would not come to the front, and it still is not there. Keys go to
        whatever is in front: better none than into somebody else's window."""
        if self.missed is None:
            return False
        hwnd, when = self.missed
        front = user32.GetForegroundWindow() or 0
        if front == hwnd or (front and P.window_pid(front) == P.window_pid(hwnd)) or time.monotonic() - when > 5:
            self.missed = None
        return self.missed is not None

    @staticmethod
    def kept(begin: int) -> bool:
        """Is the window that had the keyboard still in front? The Start menu hands over to its search window
        with the first letter: that is one place. While one window gives way to another none is in front."""
        for _ in range(12):
            front = user32.GetForegroundWindow() or 0
            if front == begin:
                return True
            if front:
                return all(P.process_name(P.window_pid(h)).lower() in SHELL for h in (begin, front))
            time.sleep(0.01)
        return False

    @staticmethod
    def _key(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        if vk in EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        return INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, MAGIC))

    @staticmethod
    def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
        return INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, MAGIC))

    # -- keyboard -------------------------------------------------------------
    def presses(self, names: list[str], gap: float = 0.018) -> bool:
        """Several single keys one after another, as fast as an app reliably takes them."""
        codes = [_vk(n) for n in names]
        if any(c is None for c in codes) or self._astray():
            return False
        for c in codes:
            self._send([self._key(c), self._key(c, flags=KEYEVENTF_KEYUP)])
            time.sleep(gap)
        return True

    def combo(self, combo: str) -> bool:
        codes = parse_combo(combo)
        if not codes or (self._astray() and not set(codes) & ANYWHERE and codes != [0x12, 0x09]):
            return False
        mods = [c for c in codes if c in MODIFIERS]
        keys = [c for c in codes if c not in MODIFIERS] or []
        seq = [self._key(m) for m in mods]
        for k in keys:
            seq += [self._key(k), self._key(k, flags=KEYEVENTF_KEYUP)]
        seq += [self._key(m, flags=KEYEVENTF_KEYUP) for m in reversed(mods)]
        return self._send(seq)

    def text(self, s: str, stop=None) -> int:
        """Type `s` and return how many characters went out. Before each chunk `stop()` is asked, so a long
        dictation can be cut short, and it is checked that the same window is still in front: a chat window
        that pops up must not get the rest of the sentence. `cut` says why it ended early."""
        self.cut = ""
        if self._astray():
            self.cut = "focus"
            return 0
        begin = user32.GetForegroundWindow() or 0
        buf: list[INPUT] = []
        waiting = done = 0                         # characters in `buf`, characters sent

        def ok() -> bool:
            if stop is not None and stop():
                self.cut = "stopped"
            elif not self.kept(begin):
                self.cut = "focus"
            return not self.cut

        def flush() -> bool:
            nonlocal waiting, done
            if buf:
                if not ok():
                    return False
                self._send(buf)
                buf.clear()
                done += waiting
                waiting = 0
                time.sleep(self.typing_delay)
            return True

        for ch in s.replace("\r\n", "\n"):
            if ch in "\n\t":
                if not flush() or not ok():
                    return done
                vk = 0x0D if ch == "\n" else 0x09
                line = [self._key(vk), self._key(vk, flags=KEYEVENTF_KEYUP)]
                if ch == "\n" and self.soft:       # in a chat Enter would send it: with Shift it is a new line everywhere
                    line = [self._key(0x10), *line, self._key(0x10, flags=KEYEVENTF_KEYUP)]
                self._send(line)
                done += 1
                if ch == "\n":
                    time.sleep(self.typing_delay)
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE))
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            waiting += 1
            if ord(ch) > 0x7F:
                # Chinese goes out one character at a time. Several in one batch reach a program with an
                # input method running as the same character again and again, or only the first arrives
                # (seen in Word and PowerPoint: 本周进度 came out as 度度度度, 本周进度汇报 as 本).
                if not flush():
                    return done
                time.sleep(0.003)
            elif waiting >= self.chunk and not flush():
                return done
        flush()
        return done

    # -- mouse ----------------------------------------------------------------
    @staticmethod
    def cursor() -> tuple[int, int]:
        pt = wintypes.POINT()
        for _ in range(3):
            if user32.GetCursorPos(ctypes.byref(pt)):
                break
            time.sleep(0.005)                      # (it can refuse for a moment, and then 0, 0 is no place)
        return pt.x, pt.y

    @_by_hand
    def move(self, x: int, y: int) -> None:
        self.last_inject = time.monotonic()
        user32.SetCursorPos(int(x), int(y))
        self.left_at = ((int(x), int(y)), self.cursor())      # (at the edge of the screen the two differ)
        self.last_inject = self.last_mouse = time.monotonic()

    @_by_hand
    def arrive(self, x: int, y: int, dwell: float = 0.16) -> None:
        """Come to rest on a point the way a hand does: from just beside it, then a moment of stillness.
        A drawing surface only arms its tool once it has seen the pointer over it. Measured in Paint:
        the first stroke after picking a shape drew nothing when the button went down 50 ms after the
        pointer landed, and drew every time with this."""
        # real movement, as the mouse itself would report it: placing the pointer with SetCursorPos
        # alone is not seen as the pointer coming in
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        for dx, wait in ((-6, 0.3), (-2, 0.25), (0, 0.45)):
            nx = int((x + dx - vx) * 65535 / max(1, vw - 1))
            ny = int((y + dx - vy) * 65535 / max(1, vh - 1))
            self._send([self._mouse(MOUSEEVENTF_MOVE | 0x8000 | 0x4000, nx, ny)])     # absolute, whole virtual desktop
            time.sleep(dwell * wait)
        self.move(x, y)

    @_by_hand
    def click(self, x: int, y: int, button: str = "left", count: int = 1, restore: bool = True, hold: int = 0,
              settle: bool = False) -> bool:
        """Click at screen pixel (x, y). With restore, the real pointer jumps back afterwards.
        `hold` is a key kept down during the click (0x11 Ctrl, 0x10 Shift): adding to a selection.
        `settle` rests on the point first (for points on a canvas, see arrive)."""
        back = self.cursor()
        if settle:
            self.arrive(x, y)
        else:
            self.move(x, y)
            time.sleep(0.012)
        if hold:
            self._send([self._key(hold)])
            time.sleep(0.02)
        down, up = ((MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right"
                    else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
        self.missed = None                         # from here on what was clicked has the keyboard
        took = True
        for i in range(count):
            took = self._send([self._mouse(down)]) and took
            time.sleep(0.02)
            took = self._send([self._mouse(up)]) and took
            if i + 1 < count:
                time.sleep(0.06)
        if hold:
            time.sleep(0.02)
            self._send([self._key(hold, flags=KEYEVENTF_KEYUP)])
        self.last_mouse = time.monotonic()
        if restore:
            time.sleep(0.03)
            self.move(*back)
        return took

    @_by_hand
    def drag(self, x1: int, y1: int, x2: int, y2: int, restore: bool = True) -> None:
        back = self.cursor()
        self.arrive(x1, y1)
        self._send([self._mouse(MOUSEEVENTF_LEFTDOWN)])
        time.sleep(0.06)
        steps = 18
        for i in range(1, steps + 1):
            self.move(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
            self._send([self._mouse(MOUSEEVENTF_MOVE, 0, 0)])
            time.sleep(0.012)
        time.sleep(0.05)
        self._send([self._mouse(MOUSEEVENTF_LEFTUP)])
        self.last_mouse = time.monotonic()
        if restore:
            time.sleep(0.03)
            self.move(*back)

    @_by_hand
    def wheel(self, notches: int, at: tuple[int, int] | None = None, restore: bool = True) -> None:
        back = self.cursor()
        if at:
            self.move(*at)
            time.sleep(0.01)
        step = 1 if notches > 0 else -1
        for _ in range(abs(notches)):
            self._send([self._mouse(MOUSEEVENTF_WHEEL, data=120 * step)])
            time.sleep(0.008)
        self.last_mouse = time.monotonic()
        if at and restore:
            time.sleep(0.02)
            self.move(*back)

    # -- windows --------------------------------------------------------------
    def focus_document(self, hwnd: int) -> bool:
        """Put the keyboard into the document area of an Office window. A click on a side pane leaves
        the keyboard there, and then F12, Ctrl+Z or Ctrl+B do nothing to the document."""
        found: list[int] = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(h, _):
            buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(h, buf, 64)
            if buf.value in ("EXCEL7", "_WwG", "paneClassDC") and user32.IsWindowVisible(h):
                found.append(h)
                return False
            return True

        user32.EnumChildWindows(wintypes.HWND(hwnd), proto(each), 0)
        if not found:
            return False
        there = user32.GetWindowThreadProcessId(wintypes.HWND(found[0]), None)
        here = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(here, there, True)
        try:
            user32.SetFocus(wintypes.HWND(found[0]))
        finally:
            user32.AttachThreadInput(here, there, False)
        return True

    def focus_window(self, hwnd: int) -> bool:
        """Bring a window to the front. When Windows does not allow it, that is remembered, and keys are held
        back until it is there after all (see _astray)."""
        self.missed = None
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if user32.GetForegroundWindow() == hwnd:
            return True
        # A tap on Alt lifts Windows' foreground lock for this process. By itself it also opens the menu of the window
        # that is still in front (the ribbon in Office, the menu bar in VS Code), which then takes the next keys; not
        # with another key in between. 0xE8 is assigned to nothing.
        self._send([self._key(0x12), self._key(0xE8), self._key(0xE8, flags=KEYEVENTF_KEYUP), self._key(0x12, flags=KEYEVENTF_KEYUP)])
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        for _ in range(40):
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.01)
        self.missed = (hwnd, time.monotonic())
        return False


# ---------------------------------------------------------------------------
# launching apps
# ---------------------------------------------------------------------------
ALIASES = {
    "winword": "word", "winword.exe": "word", "powerpnt": "powerpoint", "powerpnt.exe": "powerpoint", "ppt": "powerpoint",
    "excel.exe": "excel", "mspaint": "paint", "mspaint.exe": "paint", "taskmgr": "task manager", "wt": "terminal",
    "记事本": "notepad", "笔记本": "notepad", "计算器": "calculator", "计算机": "calculator",
    "浏览器": "chrome", "谷歌浏览器": "chrome", "谷歌": "chrome", "资源管理器": "file explorer",
    "文件管理器": "file explorer", "文件夹": "file explorer",
    "设置": "settings", "画图": "paint", "终端": "terminal", "命令行": "command prompt",
    "命令提示符": "command prompt", "任务管理器": "task manager",
    "截图工具": "snipping tool", "日历": "calendar", "时钟": "clock", "相机": "camera",
    "照片": "photos", "邮件": "outlook", "商店": "microsoft store", "便笺": "sticky notes",
    "edge浏览器": "edge", "vscode": "visual studio code", "vs code": "visual studio code",
    "explorer": "file explorer", "calc": "calculator", "cmd": "command prompt",
    "此电脑": "this pc", "我的电脑": "this pc", "这台电脑": "this pc",
    "下载": "downloads", "下载文件夹": "downloads", "下载目录": "downloads",
    "文档": "documents", "我的文档": "documents", "文档文件夹": "documents",
    "桌面文件夹": "desktop folder", "图片": "pictures", "图片文件夹": "pictures", "回收站": "recycle bin",
    "b站": "bilibili.com", "哔哩哔哩": "bilibili.com", "bilibili": "bilibili.com", "百度": "baidu.com",
    "必应": "bing.com", "谷歌搜索": "google.com", "github": "github.com", "维基百科": "zh.wikipedia.org",
    "知乎": "zhihu.com", "油管": "youtube.com", "youtube": "youtube.com",
}
PROCESS_HINTS = {
    "notepad": "notepad", "calculator": "calculatorapp", "chrome": "chrome", "edge": "msedge",
    "file explorer": "explorer", "settings": "systemsettings", "paint": "mspaint",
    "terminal": "windowsterminal", "command prompt": "cmd", "task manager": "taskmgr",
    "weixin": "weixin", "visual studio code": "code", "word": "winword", "excel": "excel",
    "powerpoint": "powerpnt",
}
DIRECT = {
    "this pc": "shell:MyComputerFolder", "downloads": "shell:Downloads", "documents": "shell:Personal",
    "desktop folder": "shell:Desktop", "pictures": "shell:My Pictures", "recycle bin": "shell:RecycleBinFolder",
    "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
    "command prompt": "cmd.exe", "task manager": "taskmgr.exe", "file explorer": "explorer.exe",
    "settings": "ms-settings:", "terminal": "wt.exe",
}
_URI = re.compile(r"^(ms-[a-z-]+|shell|mailto):\S*$", re.I)      # ms-settings:display and the like
_WEB = re.compile(r"^(?:https?://|www\.)\S+$|^(?:localhost|(?:\d{1,3}\.){3}\d{1,3})(?::\d{1,5})?(?:/\S*)?$", re.I)
_HOST = re.compile(r"^(?:[\w-]+\.)+([a-z]{2,24})(?::\d{1,5})?(?:[/?#]\S*)?$", re.I)
# What a bare name.ending must end in to be an address. Everything else is a file (report.docx) or a number (v1.2).
_TLDS = set("""com net org edu gov mil int info biz app dev xyz online site store shop tech cloud blog wiki page top club vip pro mobi
    live news group design art space fun today world email link games game media studio academy agency center chat city company digital
    education events finance health life plus press run social software solutions support systems team tools video zone work""".split())
_FILES = set("py md sh rs pl ps so js ts cs rb gz xz db hs ml mm vb".split())       # two letters, but no country anyone means
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "360se", "360chrome", "qqbrowser"}
_AFFIX = {"ms", "microsoft", "app", "win", "desktop", "client", "x64", "x86", "64", "32"}
_VARIANT = {"insiders", "beta", "dev", "canary", "preview", "nightly", "helper", "webview"}


def _web(target: str) -> bool:
    t = target.strip()
    if _WEB.match(t):
        return True
    m = _HOST.match(t)
    if not m:
        return False
    end = m.group(1).lower()
    return end in _TLDS or (len(end) == 2 and (end not in _FILES or "/" in t))


def _runs(hint: str, process: str) -> bool:
    """Is this the program that was named? Whole names only: notepad is not notepad++, and what draws the web
    pages inside other programs (msedgewebview2) is not Edge."""
    stem = process.lower().removesuffix(".exe")
    if stem == hint:
        return True
    bare = "".join(re.sub(r"(?:64|32)$", "", w) for w in re.split(r"[\s._-]+", stem) if w not in _AFFIX)
    return bare == hint


class Launcher:
    def __init__(self, cache_dir: Path) -> None:
        self.cache = cache_dir / "start_apps.json"
        self.apps: list[dict] = []

    def load(self, force: bool = False) -> None:
        """Start-menu app list (name + AppID). Cached on disk because PowerShell takes a second."""
        if not force and self.cache.exists() and time.time() - self.cache.stat().st_mtime < 86400:
            try:
                self.apps = json.loads(self.cache.read_text("utf-8"))
                return
            except (OSError, ValueError):
                pass
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, timeout=30, creationflags=0x08000000)
            data = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
            self.apps = [{"name": d["Name"], "id": d["AppID"]} for d in (data if isinstance(data, list) else [data])]
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(self.apps, ensure_ascii=False), "utf-8")
        except (OSError, ValueError, subprocess.SubprocessError, KeyError):
            self.apps = []

    @staticmethod
    def canonical(name: str) -> str:
        n = name.strip().strip("\"'“”").lower()
        return ALIASES.get(n) or ALIASES.get(n.removesuffix(".exe")) or n.removesuffix(".exe")

    @staticmethod
    def site(name: str) -> str:
        """The address behind a site's everyday name ("B站" -> bilibili.com), or ""."""
        got = ALIASES.get(name.strip().strip("\"'“”").lower(), "")
        return got if _web(got) else ""

    def is_url(self, target: str) -> bool:
        """Is this a web address? What exists as a file or folder is that, whatever it looks like."""
        return _web(target) and not os.path.exists(target.strip())

    @staticmethod
    def is_uri(target: str) -> bool:
        return bool(_URI.match(target.strip()))

    def find_window(self, name: str, windows: list[P.WindowInfo], strict: bool = False) -> P.WindowInfo | None:
        """An open window by the name of its program or, for something that is no program, by its document.
        A title that merely mentions the name does not count: a web page about calculators is no calculator.
        `strict`, for closing one: "报告" is not "报告二稿" then, and when two documents are called that, neither is taken."""
        n = self.canonical(name)
        hint = PROCESS_HINTS.get(n, n.replace(" ", ""))
        for w in windows:
            if _runs(hint, w.process):
                return w
        said = {w for w in n.split() if len(w) > 2}
        for w in windows:                          # "premiere" for "Adobe Premiere Pro.exe"
            words = set(w.process.lower().removesuffix(".exe").split())
            if said and said <= words and not words & _VARIANT:
                return w
        # the same app under any of its spoken names (计算器 / calculator / calc)
        names = {n, name.strip().strip("\"'“”").lower()} | {k for k, v in ALIASES.items() if v == n}
        names = {fold(x) for x in names if len(x) >= 2}
        program = n in PROCESS_HINTS or n in DIRECT or self.find_app(name) is not None
        best: tuple[int, P.WindowInfo] | None = None
        equals = 0
        for w in windows:
            parts = [x for x in re.split(r"\s[-–—|]\s", w.title) if x.strip()]
            if not parts:
                continue
            proc = w.process.lower().removesuffix(".exe")
            score = None
            if fold(w.title) in names or fold(parts[-1]) in names:
                score = 0                          # "计算器", "报告.docx - Word"
            elif proc == "explorer" and fold(parts[0]) in names:
                score = 0                          # a folder: "下载 - 文件资源管理器"
            elif not program:
                enough = LOOSE if proc in BROWSERS else 2 if strict else 9
                got = [g for x in names if (g := grade(x, parts[0])) is not None and g <= enough]
                score = 1 + min(got) if got else None
            if score is not None and (best is None or score < best[0]):
                best, equals = (score, w), 0
            equals += best is not None and score == best[0]
        return best[1] if best and not (strict and equals > 1) else None

    def find_app(self, name: str) -> dict | None:
        """An installed program by its name or by whole words of it ("code" for Visual Studio Code), the
        shortest one when several fit. Never what the name is only a part of, nor its uninstaller."""
        n = self.canonical(name)
        best: tuple[tuple[bool, int], dict] | None = None
        for a in self.apps:
            g = grade(n, a["name"], cover=0.0 if n.isascii() else 0.5) if len(n) > 1 else None
            if g is None:
                continue
            if g <= 1:
                return a
            key = (g > LOOSE, len(a["name"]))
            if best is None or key < best[0]:
                best = (key, a)
        return best[1] if best else None

    def launch(self, name: str) -> bool:
        target = name.strip().strip("\"'“”")
        if self.is_uri(target) or os.path.exists(target):       # what is really there comes before what it looks like
            os.startfile(target)
            return True
        spoken = ALIASES.get(target.lower(), "")
        if spoken and self.is_url(spoken):          # a site by the name people call it
            target = spoken
        if self.is_url(target):
            url = target if re.match(r"^https?://", target, re.I) else "https://" + target
            os.startfile(url)
            return True
        n = self.canonical(target)
        if n in DIRECT:
            try:
                os.startfile(DIRECT[n])
                return True
            except OSError:
                pass
        app = self.find_app(target)
        if app:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app["id"]], creationflags=0x08000000)
            return True
        return False
