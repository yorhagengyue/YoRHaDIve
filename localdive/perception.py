"""Screen perception through Windows UI Automation.

One cached cross-process query per window, so a snapshot costs tens of milliseconds
instead of one COM round trip per property. Every element gets a small integer id the
model can refer to. All calls must happen on the thread that created `Perception`.
"""
from __future__ import annotations

import ctypes
import os
import sys
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

import comtypes
import comtypes.client

from .config import INSTALLED

if INSTALLED:
    # Keep generated, machine-specific bindings in memory.
    comtypes.client.gen_dir = None
comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
psapi = ctypes.WinDLL("psapi")

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14
GW_OWNER = 4

# control type id -> short kind shown to the model
INTERACTIVE = {
    50000: "button", 50031: "button", 50002: "checkbox", 50003: "combo", 50004: "edit",
    50030: "edit", 50005: "link", 50007: "item", 50011: "menu", 50013: "radio",
    50015: "slider", 50019: "tab", 50024: "tree", 50029: "row", 50016: "spinner",
}
TEXT_TYPE = 50020
DOCUMENT_TYPE = 50030

P_NAME = 30005
P_TYPE = 30003
P_RECT = 30001
P_ENABLED = 30010
P_OFFSCREEN = 30022
P_FOCUS = 30008
P_VALUE = 30045
P_TOGGLE = 30086
P_SELECTED = 30079
P_PASSWORD = 30019
P_HAS_VALUE = 30043
P_AUTOID = 30011
P_CLASS = 30012
P_EXPAND = 30070
CACHED = [P_NAME, P_TYPE, P_RECT, P_ENABLED, P_FOCUS, P_VALUE, P_TOGGLE, P_SELECTED,
          P_PASSWORD, P_HAS_VALUE, P_AUTOID, P_CLASS, P_EXPAND]

MAX_INTERACTIVE = 150
MAX_TEXT = 45
MAX_TASKBAR = 45
NAME_LIMIT = 64
_ws = re.compile(r"\s+")


def window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_name(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def _cloaked(hwnd: int) -> bool:
    v = wintypes.DWORD(0)
    dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(v), 4)
    return bool(v.value)


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    process: str
    pid: int
    minimized: bool


def list_windows(exclude_pid: int | None = None) -> list[WindowInfo]:
    """Top-level windows a user would see in Alt+Tab, front to back."""
    out: list[WindowInfo] = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or _cloaked(hwnd):
            return True
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW or ex & WS_EX_NOACTIVATE:
            return True
        if user32.GetWindow(hwnd, GW_OWNER):
            return True
        title = window_title(hwnd)
        if not title:
            return True
        pid = window_pid(hwnd)
        if exclude_pid and pid == exclude_pid:
            return True
        out.append(WindowInfo(hwnd, title, process_name(pid), pid, bool(user32.IsIconic(hwnd))))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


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
    zone: str = ""          # "" = the window in front, "taskbar" = the Windows taskbar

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
class Snapshot:
    hwnd: int
    title: str
    process: str
    rect: tuple[int, int, int, int]
    elements: list[Element]
    took_ms: float
    raw_count: int = 0
    screen_read: bool = False       # whole-screen text has been added to `elements`

    def by_id(self, n: int) -> Element | None:
        return self.elements[n] if 0 <= n < len(self.elements) else None

    def listing(self, taskbar: bool = True) -> str:
        """What the model is shown. Elements left out here keep their numbers and can still be
        resolved by name, so a fast-path "click Start" works whether or not the taskbar was listed."""
        headers = {"taskbar": "Taskbar:",
                   "screen": "Screen text (read from the pixels of the whole screen; click it like any element):"}
        lines: list[str] = []
        zone = ""
        for e in self.elements:
            if e.zone == "taskbar" and not taskbar:
                continue
            if e.zone != zone:
                zone = e.zone
                lines.append(headers.get(zone, ""))
            lines.append(e.line())
        return "\n".join(lines)

    def resolve(self, name: str, n: int | None) -> Element | None:
        """Pick the element a command means. The name wins over the number when they disagree."""
        e = self.by_id(n) if n is not None else None
        if not name:
            return e
        q = _norm(name.replace("'", '"'))
        if e is not None:
            en = _norm(e.name)
            if en == q or (q and (q in en or en in q) and en):
                return e
        exact = [x for x in self.elements if (x.kind != "text" or x.zone == "screen") and _norm(x.name) == q]
        listed = [x for x in exact if x.zone != "screen"]
        if listed:
            exact = listed      # a real control beats the same words merely read off the screen
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            # same label several times: trust the number if it is one of them, else the first
            return e if e in exact else exact[0]
        loose = self.find(name)
        if loose is not None:
            return loose
        return None

    def find(self, query: str, kinds: set[str] | None = None) -> Element | None:
        """Best element for a spoken name: exact, then prefix, then substring. None if ambiguous-free match fails."""
        q = _norm(query)
        if not q:
            return None
        best: tuple[int, int, Element] | None = None
        for e in self.elements:
            on_screen = e.zone == "screen"
            if (e.kind == "text" and not on_screen) or (kinds and e.kind not in kinds):
                continue
            n = _norm(e.name)
            if not n:
                continue
            if n == q:
                score = 0
            elif n.startswith(q):
                score = 1
            elif q in n and len(q) * 2 >= len(n):
                score = 2       # a loose match must cover at least half of the name
            elif n in q and len(n) >= 2 and len(n) * 2 >= len(q):
                score = 3
            else:
                continue
            if on_screen:
                score += 4      # words read off the screen rank below any listed control
            key = (score, abs(len(n) - len(q)), e)
            if best is None or key[:2] < best[:2]:
                best = key
        return best[2] if best else None


def _norm(s: str) -> str:
    return re.sub(r"[\s\u3000,.。，、:：;；!！?？\"'“”‘’()（）\[\]【】]+", "", s).lower()


def _clean(s: Any) -> str:
    if not isinstance(s, str):
        return ""
    s = _ws.sub(" ", s).strip()
    return s if len(s) <= NAME_LIMIT else s[: NAME_LIMIT - 1] + "…"


def ensure_dpi_aware() -> None:
    """Work in real pixels everywhere. Without this a plain Python process gets scaled coordinates
    from UI Automation while screenshots come back unscaled, and the two no longer line up.
    A no-op when the process is already aware (Qt sets this itself)."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except (AttributeError, OSError):
        pass


TRACE = bool(os.environ.get("LD_TRACE_UIA"))      # print how long each window took to read


class Perception:
    def __init__(self) -> None:
        ensure_dpi_aware()
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # thread already initialised in another mode; UIA still works
        cls = getattr(U, "CUIAutomation8", None) or U.CUIAutomation
        self.uia = comtypes.client.CreateObject(cls, interface=U.IUIAutomation)
        try:
            # A window that has stopped answering must cost a second, not minutes: by default one call
            # may wait 20 s, and a snapshot is hundreds of calls.
            two = self.uia.QueryInterface(U.IUIAutomation2)
            two.ConnectionTimeout = 1500
            two.TransactionTimeout = 3000      # a whole window that takes longer is read part by part (see _all_elements)
            self._two = two
        except (comtypes.COMError, AttributeError, OSError):
            self._two = None
        self._slow_classes: set[str] = set()   # kinds of side windows that could not be read in time: left alone from then on
        self._last_read: dict[int, tuple[float, list]] = {}    # per window: when it was last read in full, and what it held
        self._pending: dict[int, threading.Thread] = {}        # reads that ran out of time and are still on their way
        self.cache = self.uia.CreateCacheRequest()
        for pid in CACHED:
            self.cache.AddProperty(pid)
        self.cond = self.uia.CreateAndCondition(
            self.uia.CreatePropertyCondition(P_OFFSCREEN, False), self.uia.ControlViewCondition)
        self.self_pid = os.getpid()
        self.last_target: int = 0
        self.whole_desktop = True      # also list the taskbar, not only the window in front
        self._reader = None            # whole-screen text recogniser, created on first use
        self._grab = None
        self._warm: set[int] = set()
        self._warming: dict[int, tuple[int, int]] = {}
        self._bad_parts: dict[int, set[str]] = {}     # per window: the parts whose elements could not be read

    # -- which window is the user working in ---------------------------------
    def target_window(self) -> int:
        """Foreground window, ignoring our own overlay."""
        hwnd = user32.GetForegroundWindow() or 0
        if hwnd and window_pid(hwnd) != self.self_pid:
            self.last_target = hwnd
        return self.last_target

    def _companions(self, hwnd: int) -> list[int]:
        """Popups that belong to the target but live in their own top-level window (menus, dropdowns)."""
        pid = window_pid(hwnd)
        found: list[int] = []

        def cb(h, _):
            if h == hwnd or not user32.IsWindowVisible(h) or _cloaked(h):
                return True
            cls = window_class(h)
            if cls == "#32768" or (window_pid(h) == pid and user32.GetWindow(h, GW_OWNER)):
                r = window_rect(h)
                if r[2] - r[0] > 4 and r[3] - r[1] > 4:
                    found.append(h)
            return True

        user32.EnumWindows(EnumWindowsProc(cb), 0)
        return found[:4]

    def _timed(self, fn, secs: float, default=None):
        """Run one query of another program's interface with a hard time limit. A program that is busy
        answers such a query late or never (Excel with an add-in took 7 s for a 28-pixel button and
        minutes for its window); the limits UI Automation offers apply to each small exchange, not to
        the query. So the query runs on a thread of its own and is simply not waited for any longer."""
        box: list = []

        def run() -> None:
            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except OSError:
                pass
            try:
                box.append(fn())
            except Exception:  # noqa: BLE001 - whatever went wrong over there, the answer is "unknown"
                box.append(default)

        t = threading.Thread(target=run, daemon=True, name="uia")
        t.start()
        t.join(secs)
        return (box[0] if box else default), t

    def _read(self, h: int, secs: float, parts: bool = True) -> list | None:
        """A window's elements, within `secs`. When the window does not answer in time, what it held
        the last time it did is used (things are checked again before they are clicked), and it is
        not asked again while the late answer is still on its way."""
        late = self._pending.get(h)
        if late is not None and late.is_alive():
            old = self._last_read.get(h)
            return old[1] if old and time.monotonic() - old[0] < 90 else None
        got, t = self._timed(lambda: self._all_elements(h, parts), secs)
        if t.is_alive():
            self._pending[h] = t
            old = self._last_read.get(h)
            return old[1] if old and time.monotonic() - old[0] < 90 else None
        self._pending.pop(h, None)
        if got:
            self._last_read[h] = (time.monotonic(), got)
        return got

    def _limit(self, ms: int) -> None:
        """How long one read may take from here on."""
        if self._two is not None:
            try:
                self._two.TransactionTimeout = ms
                self._two.ConnectionTimeout = min(1500, ms)
            except comtypes.COMError:
                pass

    def _all_elements(self, h: int, parts: bool = True) -> list | None:
        """Every element of a window. One call gets the whole tree. When that call fails or runs out
        of time, the window is read part by part and the part that fails is left out: a pane with a
        web page in it can spoil the whole read (seen: an add-in pane in Excel, after which the
        ribbon and the sheet were no longer listed at all, or the read took minutes).

        What failed is remembered per window, so the price is paid once; and the whole read has a time
        limit, after which what has been read so far is used."""
        try:
            root = self.uia.ElementFromHandleBuildCache(h, self.cache)
        except comtypes.COMError:
            return None
        bad = self._bad_parts.setdefault(h, set())
        if "whole" not in bad:
            try:
                arr = root.FindAllBuildCache(U.TreeScope_Descendants, self.cond, self.cache)
                return [arr.GetElement(i) for i in range(arr.Length)]
            except comtypes.COMError:
                bad.add("whole")
        if not parts:
            return None
        out: list = []
        deadline = time.monotonic() + 7.0

        def part(node, path: str, depth: int) -> None:
            try:
                kids = node.FindAllBuildCache(U.TreeScope_Children, self.cond, self.cache)
                n = kids.Length
            except comtypes.COMError:
                return
            for i in range(n):
                kid = kids.GetElement(i)
                out.append(kid)
                try:
                    key = f"{path}/{kid.CachedControlType}:{_clean(kid.CachedName)[:30]}"
                except comtypes.COMError:
                    continue
                if time.monotonic() > deadline:
                    continue
                if key in bad:
                    if depth < 3 and key + "*" not in bad:
                        part(kid, key, depth + 1)  # known to fail as a whole: its parts may still read
                    continue
                try:
                    sub_ = kid.FindAllBuildCache(U.TreeScope_Descendants, self.cond, self.cache)
                    out.extend(sub_.GetElement(j) for j in range(sub_.Length))
                except comtypes.COMError:
                    bad.add(key)
                    if depth < 3:
                        part(kid, key, depth + 1)
                    else:
                        bad.add(key + "*")         # as deep as it goes: leave this piece out from now on

        part(root, "", 0)
        return out or None

    def focused_name(self) -> str:
        """The name of the control that has the keyboard right now ("" when it cannot be read)."""
        return self._timed(lambda: _clean(self.uia.GetFocusedElement().CurrentName), 0.7, "")[0] or ""

    def focused_value(self) -> str:
        """The text in the box that has the keyboard right now ("" when it cannot be read)."""
        def ask():
            pat = self.uia.GetFocusedElement().GetCurrentPattern(U.UIA_ValuePatternId)
            return (pat.QueryInterface(U.IUIAutomationValuePattern).CurrentValue or "") if pat else ""

        return self._timed(ask, 0.7, "")[0] or ""

    def is_tooltip(self, hwnd: int) -> bool:
        """A tip that comes up over whatever the pointer rests on. It looks like a popup window but
        takes no keys and offers nothing to press."""
        if "tooltip" in window_class(hwnd).lower() or user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0x20:
            return True
        return bool(self._timed(lambda: self.uia.ElementFromHandle(hwnd).CurrentControlType == 50022, 0.6, False)[0])

    # -- browsers and Electron apps build their tree lazily -------------------
    def _count(self, hwnd: int) -> int:
        try:
            root = self.uia.ElementFromHandleBuildCache(hwnd, self.cache)
            return root.FindAllBuildCache(U.TreeScope_Descendants, self.cond, self.cache).Length
        except comtypes.COMError:
            return 0

    def prewarm(self, hwnd: int) -> None:
        """Chromium only exposes page content after something has asked for it once, and then
        needs a moment. Ask as soon as such a window comes to the front, so the tree is complete
        by the time a request arrives. One cheap query per call; safe to call often."""
        if not hwnd or hwnd in self._warm or not window_class(hwnd).startswith("Chrome_WidgetWin"):
            return
        n = self._count(hwnd)
        seen = self._warming.get(hwnd)
        if seen is not None and n <= seen[0]:
            if seen[1] >= 2:                 # stopped growing for a few rounds: ready
                self._warm.add(hwnd)
                self._warming.pop(hwnd, None)
                return
            self._warming[hwnd] = (n, seen[1] + 1)
        else:
            self._warming[hwnd] = (n, 0)
        if len(self._warm) > 400:
            self._warm.clear()

    def _wait_warm(self, hwnd: int) -> None:
        end = time.monotonic() + 1.2
        while hwnd not in self._warm and time.monotonic() < end:
            self.prewarm(hwnd)
            if hwnd in self._warm or not window_class(hwnd).startswith("Chrome_WidgetWin"):
                return
            time.sleep(0.12)

    # -- snapshot -------------------------------------------------------------
    def foreground(self) -> Snapshot:
        """Just the window for an exact keyboard shortcut. No UIA enumeration."""
        hwnd = self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        return Snapshot(hwnd, window_title(hwnd), process_name(window_pid(hwnd)), window_rect(hwnd), [], 0.0)

    def snapshot(self, hwnd: int | None = None, with_text: bool = True) -> Snapshot:
        t0 = time.perf_counter()
        hwnd = hwnd or self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        self._wait_warm(hwnd)
        wrect = window_rect(hwnd)
        rows: list[tuple] = []
        raw_count = 0
        sources: list[tuple[int, str]] = [(c, "") for c in self._companions(hwnd)] + [(hwnd, "")]
        if self.whole_desktop:
            # the taskbar is its own window: Start, search, pinned and running apps, tray, clock
            bar = user32.FindWindowW("Shell_TrayWnd", None)
            if bar and bar != hwnd and user32.IsWindowVisible(bar):
                sources.append((bar, "taskbar"))
        for h, zone in sources:
            # A popup hanging off the window (a menu, a dropdown) gets under a second. Programs also own
            # windows that are no menu at all and answer slowly or never: an add-in's helper window in
            # Excel took 10 and 18 seconds for two elements, on every look. Such a kind is skipped afterwards.
            side = h != hwnd and not zone
            cls = window_class(h)
            if side and cls in self._slow_classes:
                continue
            t_src = time.perf_counter()
            els = self._read(h, 0.9 if side else 1.5 if zone else 4.5, parts=not side)
            if side and cls != "#32768" and (els is None or time.perf_counter() - t_src > 1.2):
                self._slow_classes.add(cls)
            if TRACE:
                print(f"uia read: {window_class(h)[:28]:28} {zone or 'window':8} {time.perf_counter() - t_src:6.2f}s "
                      f"{len(els) if els is not None else 'failed':>6}  bad {sorted(self._bad_parts.get(h, ()))[:3]}", file=sys.stderr, flush=True)
                if els and (side or len(els) < 40) and not zone:
                    def _n(e):
                        try:
                            return _clean(e.CachedName)[:18]
                        except comtypes.COMError:
                            return "?"
                    print("          names:", [_n(e) for e in els[:12]], "rect", window_rect(h), file=sys.stderr, flush=True)
            if els is None:
                continue
            raw_count += len(els)
            bounds = window_rect(h)
            for el in els:
                try:
                    ctype = el.CachedControlType
                except comtypes.COMError:
                    continue
                kind = INTERACTIVE.get(ctype)
                if kind is None and not (with_text and ctype == TEXT_TYPE and not zone):
                    continue
                try:
                    r = el.CachedBoundingRectangle
                    rect = (r.left, r.top, r.right, r.bottom)
                    if rect[2] - rect[0] < 3 or rect[3] - rect[1] < 3:
                        continue
                    if rect[2] <= bounds[0] or rect[0] >= bounds[2] or rect[3] <= bounds[1] or rect[1] >= bounds[3]:
                        continue
                    if kind is not None and not el.CachedIsEnabled:
                        continue
                    name = _clean(el.CachedName)
                    value = None
                    state = ""
                    focused = False
                    if kind is None:
                        if not name:
                            continue
                        kind = "text"
                    else:
                        focused = bool(el.GetCachedPropertyValue(P_FOCUS))
                        if kind == "edit" or kind == "combo" or kind == "slider" or kind == "spinner":
                            if el.GetCachedPropertyValue(P_PASSWORD):
                                value = "•••"
                            elif ctype != DOCUMENT_TYPE:
                                value = _clean(el.GetCachedPropertyValue(P_VALUE)) or None
                        if kind in ("checkbox", "button", "menu"):
                            tg = el.GetCachedPropertyValue(P_TOGGLE)
                            if kind == "checkbox":
                                state = "[x]" if tg == 1 else "[ ]"
                            elif tg == 1:
                                state = "[on]"
                        if kind in ("tab", "item", "radio", "tree", "row") and el.GetCachedPropertyValue(P_SELECTED):
                            state = "[selected]"
                        if not name:
                            name = _clean(el.GetCachedPropertyValue(P_AUTOID))
                            if not name and kind not in ("edit", "combo"):
                                continue
                except comtypes.COMError:
                    continue
                rows.append((kind, name, rect, value, focused, state, el, zone))

        rows = self._prune(rows)
        # the window first in reading order, then the taskbar; drop text that only repeats a control's label
        rows.sort(key=lambda t: (t[7] != "", t[2][1] // 14, t[2][0]))
        seen_names = {_norm(t[1]) for t in rows if t[0] != "text"}
        elements: list[Element] = []
        n_inter = n_text = n_bar = 0
        dedupe: set[tuple] = set()
        for kind, name, rect, value, focused, state, el, zone in rows:
            if kind == "text":
                if n_text >= MAX_TEXT or _norm(name) in seen_names:
                    continue
                n_text += 1
            else:
                key = (kind, name, rect[0] // 8, rect[1] // 8)
                if key in dedupe:
                    continue
                if zone:
                    if n_bar >= MAX_TASKBAR:
                        continue
                    n_bar += 1
                elif n_inter >= MAX_INTERACTIVE:
                    continue
                else:
                    n_inter += 1
                dedupe.add(key)
            elements.append(Element(len(elements), kind, name, rect, value, focused, state, el, zone))
        title = window_title(hwnd)
        snap = Snapshot(hwnd, title, process_name(window_pid(hwnd)), wrect, elements,
                        (time.perf_counter() - t0) * 1000, raw_count)
        return snap

    @staticmethod
    def _prune(rows: list[tuple]) -> list[tuple]:
        """Drop wrappers that only repeat what is inside them.

        A web page arrives as one big "document" around all its controls, and a link inside a
        list arrives twice (the list item and the link). Listing both wastes the model's
        attention and makes names ambiguous.
        """
        def inside(a: tuple, b: tuple) -> bool:
            return a[0] >= b[0] - 2 and a[1] >= b[1] - 2 and a[2] <= b[2] + 2 and a[3] <= b[3] + 2

        specific = {"link", "button", "checkbox", "radio", "edit", "combo", "tab", "menu"}
        by_name: dict[str, list[tuple]] = {}
        for row in rows:
            if row[0] != "text":
                by_name.setdefault(_norm(row[1]), []).append(row)
        keep: list[tuple] = []
        for row in rows:
            kind, name, rect = row[0], row[1], row[2]
            if kind == "edit" and row[6] is not None:
                try:
                    is_doc = row[6].CachedControlType == DOCUMENT_TYPE
                except comtypes.COMError:
                    is_doc = False
                if is_doc and sum(1 for o in rows if o is not row and o[0] != "text" and inside(o[2], rect)) >= 2:
                    continue        # a page, not a text box
            if kind in ("item", "row", "tree"):
                twins = [o for o in by_name.get(_norm(name), []) if o is not row and o[0] in specific
                         and inside(o[2], rect)]
                if twins:
                    continue        # the control inside it is the thing to press
            keep.append(row)
        return keep

    def screenshot(self, hwnd: int, max_edge: int = 1280, jpeg: bool = False) -> dict | None:
        """The window as a picture for models that can see. Returns the picture (base64) plus what is
        needed to turn a point in the picture back into a screen pixel. hwnd 0 = the whole of the
        monitor that is in use (the one holding the window in front), not every monitor glued together:
        two monitors side by side would shrink everything to half size in the picture."""
        import mss
        if self._grab is None:
            self._grab = mss.MSS()
        return grab_frame(self._grab, hwnd, max_edge, jpeg)

    def scroll_point(self, hwnd: int) -> tuple[int, int]:
        """Where to put the wheel: the middle of the largest scrollable area, else the window centre."""
        l, t, r, b = window_rect(hwnd)
        best, best_area = ((l + r) // 2, (t + b) // 2), 0
        try:
            root = self.uia.ElementFromHandleBuildCache(hwnd, self.cache)
            cond = self.uia.CreateAndCondition(
                self.uia.CreatePropertyCondition(30034, True),      # IsScrollPatternAvailable
                self.uia.CreatePropertyCondition(P_OFFSCREEN, False))
            arr = root.FindAllBuildCache(U.TreeScope_Subtree, cond, self.cache)
            for i in range(arr.Length):
                rc = arr.GetElement(i).CachedBoundingRectangle
                x0, y0, x1, y1 = max(rc.left, l), max(rc.top, t), min(rc.right, r), min(rc.bottom, b)
                area = max(0, x1 - x0) * max(0, y1 - y0)
                if area > best_area:
                    best, best_area = ((x0 + x1) // 2, (y0 + y1) // 2), area
        except comtypes.COMError:
            pass
        return best

    def add_screen_text(self, snap: Snapshot, limit: int = 90) -> int:
        """Append everything readable anywhere on the screen to the snapshot as clickable text.

        Covers what the control listing cannot: other windows, the desktop, and apps that draw
        their own interface. Text sitting on a control that is already listed is left out.
        """
        if snap.screen_read:
            return 0
        snap.screen_read = True
        try:
            if self._reader is None:
                from .screen_ocr import ScreenReader
                self._reader = ScreenReader()
            hits = self._reader.read()
        except Exception:  # noqa: BLE001 - no recogniser language, capture refused, ...
            return 0
        covered = [e.rect for e in snap.elements if e.kind != "text"]
        names = {_norm(e.name) for e in snap.elements}
        own: list[tuple[int, int, int, int]] = []

        def cb(h, _):
            if user32.IsWindowVisible(h) and window_pid(h) == self.self_pid:
                own.append(window_rect(h))
            return True

        user32.EnumWindows(EnumWindowsProc(cb), 0)
        added = 0
        fl, ft, fr, fb = snap.rect

        def order(t) -> tuple:
            cx, cy = (t.rect[0] + t.rect[2]) // 2, (t.rect[1] + t.rect[3]) // 2
            outside = not (fl <= cx <= fr and ft <= cy <= fb)
            return (outside, t.rect[1] // 14, t.rect[0])     # the window in front first, then the rest

        for hit in sorted(hits, key=order):
            n = _norm(hit.text)
            if not n or (len(n) == 1 and n.isascii()):
                continue
            cx, cy = (hit.rect[0] + hit.rect[2]) // 2, (hit.rect[1] + hit.rect[3]) // 2
            if any(l <= cx <= r and t <= cy <= b for l, t, r, b in own):
                continue        # our own orb and captions
            if n in names and any(l <= cx <= r and t <= cy <= b for l, t, r, b in covered):
                continue        # the label of a control that is already listed
            snap.elements.append(Element(len(snap.elements), "text", _clean(hit.text), hit.rect, zone="screen"))
            added += 1
            if added >= limit:
                break
        return added

    def still_there(self, e: Element) -> bool:
        """Re-check an element right before acting on it (it may have moved or vanished)."""
        if e.raw is None:
            return True     # text read off the screen has no live handle to ask
        got, t = self._timed(lambda: self._still_there(e), 1.0, True)
        return True if t.is_alive() else bool(got)      # no answer in time: go by where it was

    def _still_there(self, e: Element) -> bool:
        try:
            r = e.raw.CurrentBoundingRectangle
            if r.right - r.left < 2 or r.bottom - r.top < 2:
                return False
            # A list hands out its rows by position. After a rename the list sorts itself again and the
            # row that was "photo 2" now holds another file (seen for real: the wrong file was renamed).
            now = _clean(e.raw.CurrentName)
            if e.name and now and now != e.name and not now.startswith(e.name) and not e.name.startswith(now):
                return False
            e.rect = (r.left, r.top, r.right, r.bottom)
            return True
        except comtypes.COMError:
            return False

    def below_the_fold(self, hwnd: int, limit: int = 140) -> list[str]:
        """The words in a window that are scrolled out of view, in reading order. A question such as
        "what is the screen resolution" is usually answered further down the page; with this the model
        can read the answer straight away, where it would otherwise have to scroll and look again.
        Nothing here can be clicked until it has been scrolled into view."""
        if not hwnd:
            return []
        try:
            cond = self.uia.CreateAndCondition(self.uia.CreatePropertyCondition(P_OFFSCREEN, True),
                                               self.uia.ControlViewCondition)
            root = self.uia.ElementFromHandleBuildCache(hwnd, self.cache)
            arr = root.FindAllBuildCache(U.TreeScope_Descendants, cond, self.cache)
        except comtypes.COMError:
            return []
        out: list[str] = []
        seen: set[str] = set()
        for i in range(min(arr.Length, 1500)):
            el = arr.GetElement(i)
            try:
                ctype = el.CachedControlType
                name = _clean(el.CachedName)
                if el.GetCachedPropertyValue(P_PASSWORD):
                    continue
                value = _clean(el.GetCachedPropertyValue(P_VALUE)) if ctype in (50004, 50003, 50015, 50016) else ""
            except comtypes.COMError:
                continue
            if ctype not in (TEXT_TYPE, 50007, 50003, 50004, 50000, 50005, 50002, 50029, 50024):
                continue
            line = (f"{name}: {value}" if value and name else name or value)[:110]
            if len(line) < 2 or line in seen:
                continue
            seen.add(line)
            out.append(line)
            if len(out) >= limit:
                break
        return out

    def focus_rect(self) -> tuple[int, int, int, int] | None:
        """Where the keyboard is: the box that typing would go into."""
        def ask():
            r = self.uia.GetFocusedElementBuildCache(self.cache).CachedBoundingRectangle
            return (r.left, r.top, r.right, r.bottom) if r.right - r.left > 2 and r.bottom - r.top > 2 else None

        return self._timed(ask, 0.7)[0]

    def focused_type(self) -> int:
        """Control type of whatever has the keyboard (50004 = a text box), 0 if unknown."""
        return self._timed(lambda: int(self.uia.GetFocusedElementBuildCache(self.cache).CachedControlType), 0.7, 0)[0] or 0

    def fingerprint(self, hwnd: int | None = None) -> tuple:
        """Cheap signature of what is in front, used to wait for the screen to settle."""
        hwnd = hwnd or (user32.GetForegroundWindow() or 0)
        try:
            focused = self.uia.GetFocusedElementBuildCache(self.cache)
            fr = focused.CachedBoundingRectangle
            f = (focused.CachedControlType, focused.CachedName, fr.left, fr.top)
        except (comtypes.COMError, ValueError):
            f = ()
        return (hwnd, window_title(hwnd), f)

def grab_frame(grab, hwnd: int, max_edge: int, jpeg: bool) -> dict | None:
    """Use an MSS handle owned by the calling thread. Doesn't instantiate UI Automation."""
    import base64
    import io

    from PIL import Image
    if hwnd:
        l, t, r, b = window_rect(hwnd)
    else:
        mons = grab.monitors[1:] or grab.monitors[:1]
        mon = next((m for m in mons if m["left"] == 0 and m["top"] == 0), mons[0])    # primary
        fg = user32.GetForegroundWindow()
        if fg and window_pid(fg) != os.getpid():
            fl, ft, fr, fb = window_rect(fg)
            cx, cy = (fl + fr) // 2, (ft + fb) // 2
            mon = next((m for m in mons if m["left"] <= cx < m["left"] + m["width"]
                        and m["top"] <= cy < m["top"] + m["height"]), mon)
        l, t = mon["left"], mon["top"]
        r, b = l + mon["width"], t + mon["height"]
    w, h = r - l, b - t
    if w < 8 or h < 8:
        return None
    try:
        raw = grab.grab({"left": l, "top": t, "width": w, "height": h})
    except Exception:  # noqa: BLE001 - a window on a disconnected monitor, a secure desktop, ...
        return None
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    scale = min(1.0, max_edge / max(w, h))
    if scale < 1.0:
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS, reducing_gap=2.0)
    buf = io.BytesIO()
    if jpeg:
        img.save(buf, "JPEG", quality=88)
    else:
        img.save(buf, "PNG")
    frame = {"b64": base64.b64encode(buf.getvalue()).decode(), "w": img.width, "h": img.height,
             "left": l, "top": t, "win_w": w, "win_h": h, "mime": "image/jpeg" if jpeg else "image/png"}
    if not hwnd and jpeg:
        # MSS omits the cursor. Keep its position in image pixels for pointer questions.
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)) and l <= pt.x < r and t <= pt.y < b:
            frame["pointer"] = (int((pt.x-l)*img.width/w), int((pt.y-t)*img.height/h))
        frame["thumbnail"] = img.convert("L").resize((64, 36)).tobytes()
    return frame
