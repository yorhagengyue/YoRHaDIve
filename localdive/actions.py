"""Low-level input: keyboard, mouse, window switching and app launching.

Everything injected here is stamped with MAGIC and a timestamp so the rest of the app
can tell its own input from the person's (the person's input always wins).
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

from . import perception as P

user32 = ctypes.WinDLL("user32", use_last_error=True)

MAGIC = 0x10CA1D1E
ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x1, 0x8000, 0x4000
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


class Input:
    def __init__(self) -> None:
        self.last_inject = 0.0
        self.last_mouse = 0.0         # when we last moved or pressed the mouse ourselves
        self.typing_delay = 0.004     # seconds between character chunks
        self.chunk = 24

    # -- plumbing -------------------------------------------------------------
    def _send(self, items: list[INPUT]) -> None:
        arr = (INPUT * len(items))(*items)
        self.last_inject = time.monotonic()
        user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
        self.last_inject = time.monotonic()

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
        if any(c is None for c in codes):
            return False
        for c in codes:
            self._send([self._key(c), self._key(c, flags=KEYEVENTF_KEYUP)])
            time.sleep(gap)
        return True

    def combo(self, combo: str) -> bool:
        codes = parse_combo(combo)
        if not codes:
            return False
        mods = [c for c in codes if c in MODIFIERS]
        keys = [c for c in codes if c not in MODIFIERS] or []
        seq = [self._key(m) for m in mods]
        for k in keys:
            seq += [self._key(k), self._key(k, flags=KEYEVENTF_KEYUP)]
        seq += [self._key(m, flags=KEYEVENTF_KEYUP) for m in reversed(mods)]
        self._send(seq)
        return True

    def text(self, s: str, stop=None) -> None:
        """Type `s`. `stop()` is asked between chunks, so a long dictation can be cut short."""
        buf: list[INPUT] = []

        def flush():
            if buf:
                self._send(buf)
                buf.clear()
                time.sleep(self.typing_delay)

        count = 0
        for ch in s.replace("\r\n", "\n"):
            if ch == "\n":
                flush()
                self._send([self._key(0x0D), self._key(0x0D, flags=KEYEVENTF_KEYUP)])
                time.sleep(self.typing_delay)
                continue
            if ch == "\t":
                flush()
                self._send([self._key(0x09), self._key(0x09, flags=KEYEVENTF_KEYUP)])
                continue
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE))
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            count += 1
            if ord(ch) > 0x7F:
                # Chinese goes out one character at a time. Several in one batch reach a program with an
                # input method running as the same character again and again, or only the first arrives
                # (seen in Word and PowerPoint: 本周进度 came out as 度度度度, 本周进度汇报 as 本).
                flush()
                time.sleep(0.003)
                if stop is not None and stop():
                    return
            elif count % self.chunk == 0:
                flush()
                if stop is not None and stop():
                    return
        flush()

    # -- mouse ----------------------------------------------------------------
    @staticmethod
    def cursor() -> tuple[int, int]:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def move(self, x: int, y: int) -> None:
        self.last_inject = time.monotonic()
        user32.SetCursorPos(int(x), int(y))
        self.last_inject = self.last_mouse = time.monotonic()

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

    def click(self, x: int, y: int, button: str = "left", count: int = 1, restore: bool = True, hold: int = 0,
              settle: bool = False) -> None:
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
        for i in range(count):
            self._send([self._mouse(down)])
            time.sleep(0.02)
            self._send([self._mouse(up)])
            if i + 1 < count:
                time.sleep(0.06)
        if hold:
            time.sleep(0.02)
            self._send([self._key(hold, flags=KEYEVENTF_KEYUP)])
        self.last_mouse = time.monotonic()
        if restore:
            time.sleep(0.03)
            self.move(*back)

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
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if user32.GetForegroundWindow() == hwnd:
            return True
        # a tap on Alt lifts Windows' foreground lock for this process
        self._send([self._key(0x12), self._key(0x12, flags=KEYEVENTF_KEYUP)])
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        for _ in range(20):
            if user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.02)
        return user32.GetForegroundWindow() == hwnd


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
_URL = re.compile(r"^(https?://|www\.)|^[\w-]+(\.[\w-]+)+(/\S*)?$", re.I)
_URI = re.compile(r"^(ms-[a-z-]+|shell|mailto):\S*$", re.I)      # ms-settings:display and the like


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
        return ALIASES.get(n, n)

    @staticmethod
    def site(name: str) -> str:
        """The address behind a site's everyday name ("B站" -> bilibili.com), or ""."""
        got = ALIASES.get(name.strip().strip("\"'“”").lower(), "")
        return got if _URL.match(got) else ""

    def is_url(self, target: str) -> bool:
        return bool(_URL.match(target.strip())) and " " not in target.strip()

    @staticmethod
    def is_uri(target: str) -> bool:
        return bool(_URI.match(target.strip()))

    def find_window(self, name: str, windows: list[P.WindowInfo]) -> P.WindowInfo | None:
        n = self.canonical(name)
        hint = PROCESS_HINTS.get(n, n.replace(" ", ""))
        for w in windows:
            proc = w.process.lower().removesuffix(".exe")
            if proc == hint or (len(hint) >= 3 and hint in proc):
                return w
        # the same app under any of its spoken names (计算器 / calculator / calc)
        names = {n, name.strip().strip("\"'“”").lower()} | {k for k, v in ALIASES.items() if v == n}
        names = {x for x in names if len(x) >= 2}
        for w in windows:
            title = w.title.lower()
            if any(x in title for x in names):
                return w
        return None

    def find_app(self, name: str) -> dict | None:
        n = self.canonical(name)
        best = None
        for a in self.apps:
            an = a["name"].lower()
            if an == n:
                return a
            if an.startswith(n) or n in an:
                if best is None or len(an) < len(best["name"]):
                    best = a
        return best

    def launch(self, name: str) -> bool:
        target = name.strip().strip("\"'“”")
        if self.is_uri(target):
            os.startfile(target)
            return True
        spoken = ALIASES.get(target.lower(), "")
        if spoken and self.is_url(spoken):          # a site by the name people call it
            target = spoken
        if self.is_url(target):
            url = target if re.match(r"^https?://", target, re.I) else "https://" + target
            os.startfile(url)
            return True
        if os.path.exists(target):
            os.startfile(target)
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
