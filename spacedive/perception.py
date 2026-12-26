"""Screen perception through Windows UI Automation.

One cached cross-process query per window, so a snapshot costs tens of milliseconds
instead of one COM round trip per property. Every element gets a small integer id the
model can refer to. All calls must happen on the thread that created `Perception`.

What a name means and how a list is made of what was read is in `targets`, free of COM. This file
asks Windows: what is there, what is it like right now, what is at this pixel, what has changed.
"""
from __future__ import annotations

import atexit
import ctypes
import os
import re
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, replace
from typing import Any, Callable

import comtypes
import comtypes.client
import mss.windows.gdi

mss.windows.gdi.CAPTUREBLT = 0                   # asks for windows that are in every copy anyway, and can make the pointer blink each time

from . import copying, seeing, sheet, targets
from .config import INSTALLED
from .seeing import (AROUND, CONTAINERS, INTERACTIVE, NAME_LIMIT, TEXT_TYPE, Probe, WindowInfo, _bare, _clean, _lines, _plain, _reads,  # noqa: F401
                     changed_spots)
from .targets import CELL, DATA_TYPE, DOCUMENT_TYPE, Element, Match, Snapshot, place
from .targets import norm as _norm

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
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
WinEventProc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
                                  wintypes.DWORD, wintypes.DWORD)
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WinEventProc, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.DWORD]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT,
                                       wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 4

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14
GW_OWNER = 4

P_KEY = 30000            # RuntimeId
P_NAME = 30005
P_HWND = 30020
P_TYPE = 30003
P_RECT = 30001
P_ENABLED = 30010
P_OFFSCREEN = 30022
P_FOCUS = 30008
P_VALUE = 30045
P_TOGGLE = 30086
P_SELECTED = 30079
P_PASSWORD = 30019
P_AUTOID = 30011
P_FRAME = 30024
P_HEADING = 30173
CACHED = [P_KEY, P_NAME, P_TYPE, P_RECT, P_ENABLED, P_FOCUS, P_VALUE, P_TOGGLE, P_SELECTED,
          P_PASSWORD, P_AUTOID, P_FRAME, P_HEADING]
# what can be done to a control without the mouse: name -> (pattern, its interface, "is it available")
PATTERNS = {
    "invoke": (U.UIA_InvokePatternId, U.IUIAutomationInvokePattern, U.UIA_IsInvokePatternAvailablePropertyId),
    "toggle": (U.UIA_TogglePatternId, U.IUIAutomationTogglePattern, U.UIA_IsTogglePatternAvailablePropertyId),
    "select": (U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern, U.UIA_IsSelectionItemPatternAvailablePropertyId),
    "expand": (U.UIA_ExpandCollapsePatternId, U.IUIAutomationExpandCollapsePattern, U.UIA_IsExpandCollapsePatternAvailablePropertyId),
    "value": (U.UIA_ValuePatternId, U.IUIAutomationValuePattern, U.UIA_IsValuePatternAvailablePropertyId),
    "range": (U.UIA_RangeValuePatternId, U.IUIAutomationRangeValuePattern, U.UIA_IsRangeValuePatternAvailablePropertyId),
    "reveal": (U.UIA_ScrollItemPatternId, U.IUIAutomationScrollItemPattern, U.UIA_IsScrollItemPatternAvailablePropertyId),
}
P_EXPANDED, P_READONLY, P_RANGE = 30070, 30046, 30047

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


def _worked(process) -> float:
    """So many seconds of a processor this program has used."""
    times = [ctypes.c_ulonglong() for _ in range(4)]
    kernel32.GetProcessTimes(process, *map(ctypes.byref, times))
    return (times[2].value + times[3].value) / 1e7


def calm(pid: int, stop=None, most: float = 2.0) -> bool:
    """Waits until this program does next to nothing for a fifth of a second. An Excel that has just come up is busy with
    itself for a second more, and of the keys it gets meanwhile it loses some: every third table had a hole."""
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        end, seen = time.monotonic() + most, []
        while time.monotonic() < end and not (stop is not None and stop()):
            now = time.monotonic()
            seen.append((now, _worked(h)))
            old = [x for x in seen if now - x[0] >= 0.2]
            if old and seen[-1][1] - old[-1][1] < 0.25 * (now - old[-1][0]):
                return True
            time.sleep(0.02)
        return False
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


def ensure_dpi_aware() -> None:
    """Work in real pixels everywhere. Without this a plain Python process gets scaled coordinates
    from UI Automation while screenshots come back unscaled, and the two no longer line up.
    A no-op when the process is already aware (Qt sets this itself)."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # per-monitor v2
    except (AttributeError, OSError):
        pass


TRACE = bool(os.environ.get("LD_TRACE_UIA"))      # print how long each window took to read


# ---------------------------------------------------------------------------- what is changing on screen
class Events(seeing.Events):
    RANGES = ((0x0003, 0x0011), (0x8000, 0x800A), (0x800C, 0x800E))     # (without "it moved": the pointer alone sends hundreds)
    _tid = 0

    def _run(self, ready: threading.Event) -> None:
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)      # makes the queue that close() posts to
        self._tid = kernel32.GetCurrentThreadId()
        proc = WinEventProc(self._on)
        hooks = [user32.SetWinEventHook(lo, hi, None, proc, 0, 0, 2) for lo, hi in self.RANGES]     # 2: not from our own process
        self.alive = all(hooks)
        ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        self.alive = False
        for h in hooks:
            if h:
                user32.UnhookWinEvent(h)

    def close(self) -> None:
        """Has to happen before the process ends: an event that arrives while Python is being taken down
        would call into what is no longer there."""
        t, self._thread = self._thread, None
        if t is not None and self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)     # WM_QUIT
            t.join(1.0)

    def _on(self, _hook, event, hwnd, obj, child, _thread, _time) -> None:
        try:
            if obj in (-8, -9):                   # the caret blinks, the pointer changes its shape
                return
            windows: set[int] = {0} if event in self.GLOBAL else set()
            if hwnd:
                root = user32.GetAncestor(hwnd, 2) or 0
                if root:
                    cls = window_class(root)
                    if "tooltip" in cls.lower():
                        return
                    windows |= {root, user32.GetAncestor(hwnd, 3) or root} if cls != "#32768" else {0, root}
            if windows:
                self.note(event, windows, (hwnd, obj, child, event))
        except Exception:  # noqa: BLE001 - nothing may escape into Windows
            pass


class _Structure(comtypes.COMObject):
    """UI Automation's own report that controls came or went, for programs that do not use the older kind."""
    _com_interfaces_ = [U.IUIAutomationStructureChangedEventHandler]

    def __init__(self, tell) -> None:
        super().__init__()
        self._tell = tell

    def HandleStructureChangedEvent(self, _sender, _change, _key):
        self._tell()
        return 0


class _GuiThread(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", wintypes.HWND), ("focus", wintypes.HWND),
                ("capture", wintypes.HWND), ("menu", wintypes.HWND), ("move", wintypes.HWND), ("caret", wintypes.HWND),
                ("rect", wintypes.RECT)]


def _last_input() -> float:
    """When the person (or we) last touched the mouse or the keyboard, on the monotonic clock."""
    class _Info(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]

    info = _Info(ctypes.sizeof(_Info))
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return time.monotonic()
    return time.monotonic() - ((kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000


# ---------------------------------------------------------------------------- reading
@dataclass
class _Tree:
    """One window as it was read: every control with the place of its parent in the list, parents first."""
    nodes: list[tuple[Any, int]]
    began: float
    at: float
    rect: tuple = ()
    title: str = ""
    partial: bool = False
    age: float = 0.0        # the window did not answer this time; this is what it held so many seconds ago


def _own_box(h: int) -> int:
    """`h`, when it is one of Windows' own text boxes; else 0."""
    return h if h and window_class(h).lower() in ("edit", "combobox") else 0


def _children(h: int) -> list[int]:
    out: list[int] = []
    user32.EnumChildWindows(h, EnumWindowsProc(lambda c, _: out.append(c) or True), 0)
    return out


class _Ask:
    """One question to another program's interface, on a thread of its own. A program that is busy answers
    such a question late or never (Excel with an add-in took 7 s for a 28-pixel button and minutes for its
    window); the limits UI Automation offers apply to each small exchange, not to the question. So it is
    asked aside and simply not waited for any longer. Several can be under way at once."""

    def __init__(self, fn, default=None) -> None:
        self.answer = default
        self.began = time.monotonic()
        self.took = 0.0

        def run() -> None:
            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except OSError:
                pass
            try:
                self.answer = fn()
            except Exception:  # noqa: BLE001 - whatever went wrong over there, the answer is "unknown"
                pass
            self.took = time.monotonic() - self.began

        self.thread = threading.Thread(target=run, daemon=True, name="uia")
        self.thread.start()

    def wait(self, secs: float) -> bool:
        """Is the answer in, `secs` after it was asked?"""
        self.thread.join(max(0.0, self.began + secs - time.monotonic()))
        return not self.thread.is_alive()


OFFICE = {"XLMAIN", "OpusApp", "PPTFrameClass"}
_GAMES = re.compile(r"LWJGL|GLFW|SDL_app|UnityWndClass|UnrealWindow|Engine$|Valve|YYGameMaker|Direct3D|OpenGL|RenderWindow", re.I)
_NEVER_DRAWN = ("Chrome_WidgetWin", "Mozilla", "ApplicationFrame", "Windows.UI", "Qt", "CabinetW", "#32")       # these say what is in them, if not at once

# A provider can outlive the time its caller was willing to wait. Do not launch
# more readers on the same hung HWND, or an unbounded number on different HWNDs.
_OBSERVING: set[int] = set()
_OBSERVATION_LOCK = threading.Lock()
_MAX_OBSERVERS = 4


def child_windows(h: int) -> list[int]:
    """The visible windows directly in a window."""
    out, w = [], user32.GetWindow(wintypes.HWND(h), 5)
    while w and len(out) < 200:
        if user32.IsWindowVisible(wintypes.HWND(w)):
            out.append(w)
        w = user32.GetWindow(wintypes.HWND(w), 2)
    return out


GRID_TYPE = 50028


def _key(el, name: str | None = None) -> tuple:
    """What tells one control from another. Excel numbers its cells anew for every look at them: there the name says which it is."""
    key = tuple(el.GetCachedPropertyValue(P_KEY) or ())
    if len(key) == 4 and el.CachedControlType == DATA_TYPE and window_class(key[1]) == "EXCEL7":
        return (*key[:3], name if name is not None else _clean(el.CachedName))
    return key


class _OwnCell:
    """A cell that Excel itself has told of (see sheet). What UI Automation makes of it is looked up when somebody asks for that."""

    def __init__(self, per, pane: int, cell: sheet.Cell, grids=()) -> None:
        self.per, self.pane, self.cell, self.grids = per, pane, cell, grids

    @property
    def key(self) -> tuple:
        return (42, self.pane, 4, self.cell.name)

    def live(self):
        name, uia = self.cell.name, self.per.uia
        if not self.grids:
            found = uia.ElementFromHandle(self.pane).FindAll(U.TreeScope_Descendants, uia.CreatePropertyCondition(P_TYPE, GRID_TYPE))
            self.grids = tuple(found.GetElement(i) for i in range(found.Length))
        for grid in self.grids:                    # (four of them when panes are frozen)
            table = grid.GetCurrentPattern(U.UIA_GridPatternId).QueryInterface(U.IUIAutomationGridPattern)
            rows, columns = table.CurrentRowCount, table.CurrentColumnCount
            for edge in (1, 0):                    # row and column 0 are the letters and numbers at the edge, where a part has them
                if rows <= edge or columns <= edge or not CELL.fullmatch(first := table.GetItem(edge, edge).CurrentName or ""):
                    continue
                top, left = place(first)
                r, c = place(name) if CELL.fullmatch(name) else (0, place(name + "1")[1]) if name.isalpha() else (int(name), 0)
                r, c = r and r - top + edge, c and c - left + edge
                if 0 <= r < rows and 0 <= c < columns and (el := table.GetItem(r, c)).CurrentName == name:
                    return el
                break
        for grid in self.grids:                    # rows are hidden: 0.03 to 0.4 s
            el = grid.FindFirst(U.TreeScope_Descendants, uia.CreatePropertyCondition(P_NAME, name))
            if el:
                return el
        raise comtypes.COMError(-2147220991, "it is not on the sheet any more", None)

    def __getattr__(self, name: str):
        return getattr(self.live(), name)

    @property
    def _as_parameter_(self):
        return self.live()


class _NoAnswer:
    """Stands for a window that has said nothing about itself, when there is something to say about what is in it."""
    CachedControlType, CachedName = 50032, ""

    def GetCachedPropertyValue(self, _):
        return None


def _keep_awake(asks: list[tuple[int, _Ask]]) -> None:
    """Some programs doze between two messages, and every little question then waits for them to wake up. Word
    does so from the moment something was pasted into it: a look at it took 0.2 s before and 3 to 4.5 s, or
    more than there was time for, ever after. Sent an empty message (WM_NULL, which means nothing) all the
    while, it took 0.27 s. Each is sent when the one before has been taken, so none pile up in a busy program."""
    asks = [(h, a) for h, a in asks if not a.wait(0.12)]
    if not asks:
        return

    def nudge() -> None:
        end = time.monotonic() + 5.0
        got = ctypes.c_size_t()
        while time.monotonic() < end:
            left = [h for h, a in asks if a.thread.is_alive()]
            if not left:
                return
            for h in left:
                user32.SendMessageTimeoutW(wintypes.HWND(h), 0, wintypes.WPARAM(0), wintypes.LPARAM(0), 2, 60, ctypes.byref(got))
            time.sleep(0.001)

    threading.Thread(target=nudge, daemon=True, name="awake").start()


def enter_thread() -> None:
    """To be called on every thread that asks other programs what is in them."""
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass  # thread already initialised in another mode; UIA still works


class Perception:
    for_answers = False                          # it reads for a question: all of a text, and of a document what can be seen and not what the caret stands in

    def __init__(self) -> None:
        ensure_dpi_aware()
        enter_thread()
        cls = getattr(U, "CUIAutomation8", None) or U.CUIAutomation
        self.uia = comtypes.client.CreateObject(cls, interface=U.IUIAutomation)
        try:
            # A window that has stopped answering must cost a second, not minutes: by default one call
            # may wait 20 s, and a snapshot is hundreds of calls.
            two = self.uia.QueryInterface(U.IUIAutomation2)
            two.ConnectionTimeout = 1500
            two.TransactionTimeout = 3000      # a whole window that takes longer is read part by part (see _tree_of)
        except (comtypes.COMError, AttributeError, OSError):
            pass
        self._drawn: dict[int, float] = {}     # windows that tell nothing of what they show, and until when that is taken as known
        self._empty: dict[int, float] = {}     # since when nothing was found in a window
        self._slow_classes: set[str] = set()   # kinds of side windows that could not be read in time: left alone from then on
        self._trees: dict[int, _Tree] = {}     # per window: what it held when it was last read
        self._pending: dict[int, _Ask] = {}    # reads that ran out of time and are still on their way
        self.cache = self.uia.CreateCacheRequest()
        for pid in CACHED:
            self.cache.AddProperty(pid)
        self.cond = self.uia.CreateAndCondition(
            self.uia.CreatePropertyCondition(P_OFFSCREEN, False), self.uia.ControlViewCondition)
        # The whole tree with everything asked for, in one exchange. Measured on a browser window with 284
        # controls: 22 ms, where a search over the same window took 55, and it keeps what sits in what.
        self.tree = self.uia.CreateCacheRequest()
        for pid in CACHED:
            self.tree.AddProperty(pid)
        self.tree.TreeScope = U.TreeScope_Subtree
        self.tree.TreeFilter = self.cond
        self.windowless = self.uia.CreateAndCondition(self.cond, self.uia.CreatePropertyCondition(P_HWND, 0))
        self.title_bar = self.uia.CreatePropertyCondition(U.UIA_ClassNamePropertyId, "NetUIOfficeCaption")
        self.now = self.uia.CreateCacheRequest()       # everything there is to know about one control
        for pid in (*CACHED, P_OFFSCREEN, P_EXPANDED, P_READONLY, P_RANGE, *(have for _, _, have in PATTERNS.values())):
            self.now.AddProperty(pid)
        self.self_pid = os.getpid()
        self.last_target: int = 0
        self._guessed = False          # it was never seen in front (see target_window)
        self.whole_desktop = True      # the taskbar can be listed too, not only the window in front
        self._reader = None            # whole-screen text recogniser, created on first use
        self._grab = None
        self._warm: set[int] = set()
        self._warming: dict[int, tuple[int, int, int]] = {}
        self._bad_parts: dict[int, dict[str, float]] = {}     # per window: the parts that could not be read, and since when
        self._parts: dict[int, list[tuple[Any, int]]] = {}    # Excel: what each part of its window held when it last answered
        self._late: dict[Any, _Ask] = {}       # and the last question about each, which may still be waiting for its answer
        self.events = Events()
        self._watched = 0
        self._calm: set[int] = set()           # those that a table has been typed into
        self._excels: set[int] = set()         # windows of Excel whose first answer was waited for
        self._own_ask: _Ask | None = None      # the last question to Excel's own objects about the cell with the keyboard
        self._handler = _Structure(lambda: self.events.note(0x8004, {self._watched}, ("structure", self._watched)))
        atexit.register(self.close)    # (registered after comtypes registered its own: so it runs before COM goes away)

    def close(self) -> None:
        """Let go of everything Windows could still call back into, or that needs COM to be let go of."""
        self.events.close()
        if self._watched:
            self._watched = 0
            self._timed(self.uia.RemoveAllEventHandlers, 0.5)
        for thing in (self._reader, self._grab):
            if thing is not None:
                try:
                    thing.close()
                except Exception:  # noqa: BLE001 - still in use by a thread that is about to end with the process
                    pass
        self._reader = self._grab = None
        self._trees.clear()

    # -- which window is the user working in ---------------------------------
    def target_window(self) -> int:
        """Foreground window, ignoring our own overlay."""
        hwnd = user32.GetForegroundWindow() or 0
        if hwnd and window_pid(hwnd) != self.self_pid:
            self.last_target, self._guessed = hwnd, False
        elif hwnd and (self._guessed or not self.last_target):         # we were started and written to at once: what lies behind our bar is what is meant
            self.last_target, self._guessed = next((w.hwnd for w in list_windows(self.self_pid) if not w.minimized), self.last_target), True
        return self.last_target

    def _companions(self, hwnd: int) -> list[int]:
        """Popups that belong to the target but live in their own top-level window (menus, dropdowns)."""
        pids = {window_pid(hwnd)}
        inner = user32.FindWindowExW(hwnd, None, "Windows.UI.Core.CoreWindow", None)
        if inner:
            pids.add(window_pid(inner))           # a Store app: the frame is another program than what is in it
        found: list[int] = []
        above = True

        def cb(h, _):
            nonlocal above
            if h == hwnd:
                above = False
                return True
            if not user32.IsWindowVisible(h) or _cloaked(h):
                return True
            cls = window_class(h)
            mine = window_pid(h) in pids
            if cls == "#32768" or (mine and (user32.GetWindow(h, GW_OWNER) or above and "popup" in cls.lower())):
                r = window_rect(h)
                if r[2] - r[0] > 4 and r[3] - r[1] > 4:
                    found.append(h)
            return True

        user32.EnumWindows(EnumWindowsProc(cb), 0)
        return found[:4]

    # -- asking another program ------------------------------------------------
    @staticmethod
    def _timed(fn, secs: float, default=None):
        """Ask with a hard time limit; `default` when it fails or takes too long."""
        ask = _Ask(fn, default)
        return ask.answer if ask.wait(secs) else default

    def draws_itself(self, hwnd: int = 0) -> bool:
        """Does this window draw all it shows by itself, and tell nobody what that is? A game does. Whatever it is asked takes it a quarter of a second,
        and a key in it asked five times: so for some seconds it is not asked again, and nobody waits until it stands still."""
        return time.monotonic() < self._drawn.get(hwnd or self.front(), 0.0)

    def _tells_nothing(self, hwnd: int, tree: _Tree) -> None:
        if tree.age or tree.partial or tree.at <= self._drawn.get(hwnd, 0.0) - 10.0:
            return
        cls = window_class(hwnd)
        bar: set[int] = set()                      # the title bar, and what is on it
        for i, (el, up) in enumerate(tree.nodes[:40]):
            if up in bar or el.CachedControlType == 50037:
                bar.add(i)
        if len(tree.nodes) - len(bar) > 1 or cls in OFFICE or cls.startswith(_NEVER_DRAWN):
            self._drawn.pop(hwnd, None)
            self._empty.pop(hwnd, None)
        elif _GAMES.search(cls) or tree.at - self._empty.setdefault(hwnd, tree.at) > 3.0:         # (others may still be starting)
            self._drawn[hwnd] = tree.at + 10.0

    def reports(self, hwnd: int) -> bool:
        """Does this window say when it changes? Chromium does not, whatever it is asked for: a page that changed
        20 times in 20 seconds sent 6 reports, none of them about that. Others are believed once they have
        reported a changed name, value or state."""
        return self.events.alive and hwnd in self.events.talks and not window_class(hwnd).startswith(("Chrome_WidgetWin", "Mozilla"))

    def cost(self, hwnd: int) -> float:
        """Seconds the last look at this window took; a lot when that is not known."""
        t = self._trees.get(hwnd)
        return t.at - t.began if t is not None else 9.0

    def _reuse(self, h: int) -> _Tree | None:
        """What was read before, when nothing can have changed since: the window is one that reports its
        changes and has reported none, nobody has touched the mouse or the keyboard, it had already been
        still for a while when it was read, and that was a moment ago."""
        t = self._trees.get(h)
        if t is None or t.age or t.partial or not self.reports(h):
            return None
        if time.monotonic() - t.at > 2.0 or t.began - (time.monotonic() - self.events.idle(h)) < 0.6:
            return None
        if t.began - _last_input() < 0.6 or window_rect(h) != t.rect or window_title(h) != t.title:
            return None
        return t

    def _before(self, h: int) -> _Tree | None:
        """What the window held the last time it answered, marked with how long ago that was."""
        t = self._trees.get(h)
        age = time.monotonic() - t.at if t else 0.0
        return replace(t, age=max(age, 0.1)) if t and age < 90 else None

    def _read(self, wants: list[tuple[int, float, bool]], fresh: bool = False) -> dict[int, _Tree | None]:
        """Read several windows at once: (window, seconds it may take, may it be read part by part). When one
        does not answer in time, what has come in so far is used, else what it held before, marked as old;
        and it is not asked again while the late answer is still on its way."""
        got: dict[int, _Tree | None] = {}
        asks: list[tuple[int, float, _Ask, list, tuple, str]] = []
        for h, secs, parts in wants:
            if self.draws_itself(h) and h in self._trees:
                got[h] = self._trees[h]
                continue
            late = self._pending.get(h)
            if late is not None and late.thread.is_alive():
                got[h] = self._before(h)
                continue
            self._pending.pop(h, None)
            old = None if fresh else self._reuse(h)
            if old is not None:
                got[h] = old
                continue
            nodes: list[tuple[Any, int]] = []
            until = time.monotonic() + secs
            asks.append((h, secs, _Ask(lambda h=h, n=nodes, p=parts, u=until: self._tree_of(h, n, u, p)), nodes,
                         window_rect(h), window_title(h)))
        _keep_awake([(h, ask) for h, _, ask, *_ in asks])
        for h, secs, ask, nodes, rect, title in asks:
            done = ask.wait(secs)
            some = list(nodes)
            if TRACE:
                print(f"uia read: {window_class(h)[:28]:28} {ask.took or secs:6.2f}s {len(some):>6}{'' if done else ' LATE'}"
                      f"  bad parts {len(self._bad_parts.get(h, ()))}", file=sys.stderr, flush=True)
            if done:
                got[h] = _Tree(some, ask.began, time.monotonic(), rect, title) if ask.answer and some else None
                if got[h]:
                    self._trees[h] = got[h]
            else:
                self._pending[h] = ask
                got[h] = (_Tree(some, ask.began, time.monotonic(), rect, title, partial=True) if len(some) > 1
                          else self._before(h))
        while len(self._trees) > 16:
            self._trees.pop(next(iter(self._trees)))
        return got

    @staticmethod
    def _walk(top, nodes: list[tuple[Any, int]], parent: int, *, until: float | None = None) -> None:
        stack = [(top, parent)]
        while stack:
            if until is not None and time.monotonic() >= until:
                raise TimeoutError
            el, up = stack.pop()
            nodes.append((el, up))
            me = len(nodes) - 1
            try:
                kids = el.GetCachedChildren()
                if kids:
                    for i in range(kids.Length - 1, -1, -1):
                        if until is not None and time.monotonic() >= until:
                            raise TimeoutError
                        stack.append((kids.GetElement(i), me))
            except comtypes.COMError:
                if until is not None:
                    raise
                continue

    def _tree_of(self, h: int, nodes: list[tuple[Any, int]], until: float, parts: bool = True) -> bool:
        """Put every element of a window into `nodes`. One call gets the whole tree. When that call fails or
        runs out of time, the window is read part by part and the part that fails is left out: a pane with a
        web page in it can spoil the whole read (seen: an add-in pane in Excel, after which the ribbon and
        the sheet were no longer listed at all, or the read took minutes).

        What failed is remembered for a minute, so the price is not paid on every look. It stops at `until`,
        and whoever asked can use what is in `nodes` by then."""
        h = self._icons(h) or h
        bad = self._bad_parts.setdefault(h, {})
        now = time.monotonic()
        for k in [k for k, t in bad.items() if now - t > 60]:
            del bad[k]
        if window_class(h) in OFFICE:
            return self._by_windows(h, nodes, until, bad)
        if "whole" not in bad:
            try:
                self._walk(self.uia.ElementFromHandleBuildCache(h, self.tree), nodes, -1)
                return True
            except comtypes.COMError:
                nodes.clear()
                if not user32.IsWindow(h):
                    return False
                bad["whole"] = now
        if not parts:
            return False
        try:
            root = self.uia.ElementFromHandleBuildCache(h, self.cache)
        except comtypes.COMError:
            return False
        nodes.append((root, -1))

        def part(node, at: int, path: str, depth: int) -> None:
            try:
                kids = node.FindAllBuildCache(U.TreeScope_Children, self.cond, self.cache)
                n = kids.Length
            except comtypes.COMError:
                return
            for i in range(n):
                if time.monotonic() > until - 0.1:
                    return
                kid = kids.GetElement(i)
                try:
                    key = f"{path}/{kid.CachedControlType}:{_clean(kid.CachedName)[:30]}"
                except comtypes.COMError:
                    continue
                if key not in bad:
                    try:
                        self._walk(kid.BuildUpdatedCache(self.tree), nodes, at)
                        continue
                    except comtypes.COMError:
                        bad[key] = time.monotonic()
                nodes.append((kid, at))            # it fails as a whole: its parts may still read
                if depth < 3:
                    part(kid, len(nodes) - 1, key, depth + 1)

        part(root, 0, "", 0)
        return len(nodes) > 1

    def _by_windows(self, top: int, nodes: list[tuple[Any, int]], until: float, bad: dict) -> bool:
        """Read a window by the windows it is made of, all at once. Office consists of a dozen: ribbon, sheet, status
        bar, and the panes of add-ins, which are other programs. Asked for as a whole, Excel with such a pane in it
        gave no answer at all, for as long as anybody waited, while each of its windows took 0.05 s and the sheet 0.23.
        One that does not answer is gone into in its turn, and from then on for a minute at once."""
        def whole(w):
            some: list[tuple[Any, int]] = []
            self._walk(self.uia.ElementFromHandleBuildCache(w, self.tree), some, -1)
            return some

        def rest(w):                             # what is drawn in it without a window of its own
            some: list[tuple[Any, int]] = []
            parts = set(child_windows(w))
            kids = self.uia.ElementFromHandle(w).FindAllBuildCache(U.TreeScope_Children, self.windowless, self.tree)
            for i in range(kids.Length):
                key = tuple(kids.GetElement(i).GetCachedPropertyValue(P_KEY) or ())
                if len(key) < 2 or key[1] not in parts:      # (the second number is the window it is drawn in: Excel's sheet is listed here too)
                    self._walk(kids.GetElement(i), some, -1)
            return some

        def itself(w):
            return self.uia.ElementFromHandleBuildCache(w, self.cache)

        def desk(w):                             # Excel's sheet with what lies on it and beside it, but not its thousands of cells
            if own is None or not own.wait(0.8) or not own.answer or not own.answer.plain:
                return whole(w)
            some: list[tuple[Any, int]] = []

            def go(el, up: int) -> None:
                some.append((el, up))
                at = len(some) - 1
                kids = el.FindAllBuildCache(U.TreeScope_Children, self.cond, self.cache)
                for i in range(kids.Length):
                    kid = kids.GetElement(i)
                    if kid.CachedControlType == GRID_TYPE:
                        some.append((kid, at))
                    elif kid.CachedControlType == 50033:
                        go(kid, at)
                    else:
                        self._walk(kid.BuildUpdatedCache(self.tree), some, at)
            go(itself(w), -1)
            return some

        excel = window_class(top) == "XLMAIN"
        if excel:
            for kept in (self._parts, self._late):           # windows that are gone
                for w in [w for w in kept if not user32.IsWindow(abs(w[1] if isinstance(w, tuple) else w))]:
                    del kept[w]

        def asked(w, fn) -> _Ask | None:
            """None: Excel still owes the answer to the last question of this kind about this part."""
            if not excel:
                return _Ask(fn)
            late = self._late.get(w)
            if late is not None and late.thread.is_alive():
                return None
            self._late[w] = ask = _Ask(fn)
            return ask

        own = asked(("sheet", top), lambda: sheet.read(top)) if excel else None
        todo = [(top, -1, 0)]
        first, mute = True, False                # mute: Excel answers no question of this kind at the moment, for 14 to 50 s. Its own objects do
        while todo:
            asks = []
            for w, up, depth in todo:
                if first or w in bad:            # its parts
                    at, me = up, asked(("itself", w), lambda w=w: itself(w))
                    if me is not None and me.wait(0.6 if first and excel else 1.0 if first else 0.2) and me.answer is not None:
                        nodes.append((me.answer, up))
                        at = len(nodes) - 1
                        if first and excel:
                            self._parts[w] = nodes[-1:]
                    elif first and own is not None and own.wait(0.6) and own.answer:
                        nodes += self._parts.get(w) or [(_NoAnswer(), -1)]
                        at, mute = 0, True
                    elif first:
                        return False
                    asks += [(k, at, depth + 1, None if k in bad else asked(k, lambda k=k, f=desk if excel and window_class(k) == "XLDESK" else whole: f(k)))
                             for k in child_windows(w)]
                    if -w not in bad:            # (a number below zero: what is in that window without one of its own)
                        asks.append((-w, at, depth, asked(-w, lambda w=w: rest(w))))
                else:
                    asks.append((w, up, depth, _Ask(lambda w=w: whole(w))))
            todo = []
            end = min(until - 0.05, time.monotonic() + (0.0 if mute else 1.0))
            there = [(w, ask.answer if ask is not None and ask.wait(max(0.0, end - ask.began)) else None) for w, _, _, ask in asks]
            if first:                            # (later rounds ask only what did not answer before)
                mute = own is not None and own.answer is not None and not any(some for w, some in there if w > 0)
            first = False
            for (w, up, depth, _), (_, some) in zip(asks, there):
                if some is None and mute:        # what they held before
                    some = self._parts.get(w)
                    if some is None:
                        continue
                if some is not None:
                    base = len(nodes)
                    nodes.extend((el, p + base if p >= 0 else up) for el, p in some)
                    if excel:
                        self._parts[w] = some
                elif user32.IsWindow(abs(w)) and depth < 6:
                    bad.setdefault(w, time.monotonic())
                    if w > 0:
                        todo.append((w, up, depth))
            if time.monotonic() > until - 0.1:
                break
        if own is not None and own.wait(0.0) and own.answer:
            self._add_cells(own.answer, nodes, mute)
        return len(nodes) > 1

    def _add_cells(self, own: sheet.Sheet, nodes: list[tuple[Any, int]], mute: bool) -> None:
        """Hangs the cells Excel itself has told of into what was read of its window. `mute`: that is from an earlier look."""
        there = {_clean(el.CachedName): i for i, (el, _) in enumerate(nodes) if el.CachedControlType == DATA_TYPE and own.pane in _key(el)}
        if there and not mute:
            return                               # UI Automation was asked for them, because it knows more of this sheet
        grids = [i for i, (el, _) in enumerate(nodes) if el.CachedControlType == GRID_TYPE and own.pane in _key(el)]     # (the ribbon has some too)
        tables, at = tuple(nodes[i][0] for i in grids), grids[0] if grids else 0
        for c in (*own.heads, *own.cells):
            cell, old = _OwnCell(self, own.pane, c, tables), there.get(c.name)
            if old is None:
                nodes.append((cell, at))
            else:
                nodes[old] = cell, nodes[old][1]

    @staticmethod
    def _icons(h: int) -> int:
        """The desktop is a window with the icons in one corner of it, and wallpaper programs hang their own
        windows into it, which answer slowly: reading it whole took 5.5 s, the list of icons 0.2 s."""
        if window_class(h) not in ("Progman", "WorkerW"):
            return 0
        view = user32.FindWindowExW(h, None, "SHELLDLL_DefView", None)
        return (user32.FindWindowExW(view, None, "SysListView32", None) or 0) if view else 0

    def _rows(self, tree: _Tree, h: int, zone: str = "", popup: bool = False,
              with_text: bool = True, *, until: float | None = None) -> tuple[list[Element], list[Element]]:
        """What was read as elements: those that can be used, and those that are greyed out."""
        out: list[Element] = []
        off: list[Element] = []
        bounds = window_rect(h)
        paths: list[tuple[str, ...]] = []
        private: set[int] = set()
        for el, up in tree.nodes:
            if until is not None and time.monotonic() >= until:
                raise TimeoutError
            path = paths[up] if up >= 0 else ()
            paths.append(path)
            if type(el) is _OwnCell:
                c = el.cell
                if c.rect[2] - c.rect[0] >= 3 and c.rect[3] - c.rect[1] >= 3:
                    out.append(Element(-1, "row", c.name, c.rect, _clean(c.text or "", 200) or None, c.active, "[selected]" if c.selected else "", el, zone,
                                       key=el.key, auto=c.name if c.text is not None else "", path=path, popup=popup, ctype=DATA_TYPE, hwnd=h, frame=""))
                continue
            try:
                # The detached reader strips values, so omit a password control
                # and all its descendants *before* their labels are considered.
                if until is not None and (up in private or el.GetCachedPropertyValue(P_PASSWORD)):
                    private.add(len(paths) - 1)
                    continue
                ctype = el.CachedControlType
                name = _clean(el.CachedName, 400 if self.for_answers or ctype == TEXT_TYPE else NAME_LIMIT)
                if ctype in CONTAINERS and up >= 0 and name and path[-1:] != (name,):
                    paths[-1] = (*path, name)
                kind = INTERACTIVE.get(ctype)
                if kind is None and not (with_text and ctype == TEXT_TYPE and not zone and name):
                    continue
                r = el.CachedBoundingRectangle
                rect = (r.left, r.top, r.right, r.bottom)
                if rect[2] - rect[0] < 3 or rect[3] - rect[1] < 3:
                    continue
                if rect[2] <= bounds[0] or rect[0] >= bounds[2] or rect[3] <= bounds[1] or rect[1] >= bounds[3]:
                    continue
                value = None
                state = ""
                focused = False
                auto = ""
                if kind is not None:
                    auto = _clean(el.GetCachedPropertyValue(P_AUTOID))
                    if not name:
                        name = auto
                        if not name and kind not in ("edit", "combo"):
                            continue
                    focused = bool(el.GetCachedPropertyValue(P_FOCUS))
                    if kind in ("edit", "combo", "slider", "spinner"):
                        if el.GetCachedPropertyValue(P_PASSWORD):
                            value = "•••"
                        elif ctype != DOCUMENT_TYPE:
                            value = _clean(el.GetCachedPropertyValue(P_VALUE), 2000 if self.for_answers else NAME_LIMIT) or None
                    elif ctype == DATA_TYPE and CELL.fullmatch(name):
                        value = _clean(el.GetCachedPropertyValue(P_VALUE), 200) or None
                    if kind in ("checkbox", "button", "menu"):
                        tg = el.GetCachedPropertyValue(P_TOGGLE)
                        if kind == "checkbox":
                            state = "[x]" if tg == 1 else "[ ]"
                        elif tg in (0, 1):               # (2 is what every plain button says)
                            state = "[on]" if tg else "[off]"
                    if kind in ("tab", "item", "radio", "tree", "row") and el.GetCachedPropertyValue(P_SELECTED):
                        state = "[selected]"
                row = Element(-1, kind or "text", name, rect, value, focused, state, el, zone,
                              key=_key(el, name), auto=auto, path=path, popup=popup, ctype=ctype,
                              hwnd=h, frame=el.GetCachedPropertyValue(P_FRAME) or "",
                              heading=kind is None and 0 < (el.GetCachedPropertyValue(P_HEADING) or 0) - 80050 < 10)
                (out if kind is None or el.CachedIsEnabled else off).append(row)
            except comtypes.COMError:
                if until is not None:
                    raise
                continue
        return out, off

    # -- the control that has the keyboard -------------------------------------
    def _in_sheet(self) -> int:
        """The window of Excel in front, when a cell in it has the keyboard and none is being written in; else 0. Asked of Windows."""
        front = user32.GetForegroundWindow() or 0
        return front if front and window_class(front) == "XLMAIN" and window_class(self.seat()[0]) == "EXCEL7" else 0

    def _cell_now(self, secs: float = 0.7) -> Probe | None:
        """That cell, from Excel itself. Right after Enter it takes some 0.2 s until it says; UI Automation, asked in that moment, now
        and then gave no answer at all any more."""
        front = self._in_sheet()
        if not front or self._own_ask is not None and self._own_ask.thread.is_alive():
            return None
        # An Excel that has just come up says nothing for up to a second. Once for each window that is waited for
        end = time.monotonic() + (1.5 if front not in self._excels else 0)
        while True:
            ask = self._own_ask = _Ask(lambda: sheet.active(front))
            got = ask.answer if ask.wait(secs) else None
            if got is not None or ask.thread.is_alive() or time.monotonic() >= end or self._in_sheet() != front:
                break
            time.sleep(0.05)
        self._excels.add(front)
        if got is None:
            return None
        pane, cell = got
        return Probe(True, cell.name, cell.name, cell.rect, focused=True, ctype=DATA_TYPE, key=(42, pane, 4, cell.name), can=frozenset({"select", "value", "invoke"}),
                     value=_clean(cell.text or "", 200), selected=True, raw=_OwnCell(self, pane, cell))

    def _else(self, box: int, ask, secs: float, windows, default=None):
        """What UI Automation says; when that does not come soon, and for as long as the question is still open, what Windows
        says about `box`, one of its own text boxes (0: there is none, and there is only UI Automation to ask). Excel answers
        UI Automation nothing for some seconds now and then, and goes on working meanwhile."""
        if not box:
            return default if self.draws_itself() else self._timed(ask, secs, default)
        late = self._late.get(("box", box))
        if late is None or not late.thread.is_alive():
            late = self._late["box", box] = _Ask(ask, default)
            if late.wait(min(secs, 0.3)):
                return late.answer
        return windows()

    def _box(self, h: int) -> Probe:
        """One of Windows' own text boxes, as Windows has it."""
        if not user32.IsWindow(h):
            return Probe(alive=False, enabled=False)
        style, text, down = user32.GetWindowLongW(h, -16), self._box_text(h), ctypes.c_size_t()
        combo = window_class(h).lower() == "combobox"
        return Probe(True, rect=window_rect(h), enabled=bool(user32.IsWindowEnabled(h)), offscreen=not user32.IsWindowVisible(h),
                     focused=_own_box(self.seat()[0]) in (h, *_children(h)), password=not combo and bool(style & 0x20), ctype=50003 if combo else 50004,
                     key=(42, h), can=frozenset({"value"}), value=None if text is None or not combo and style & 0x20 else _clean(text, 200),
                     readonly=not combo and bool(style & 0x800),
                     expanded=int(bool(down.value)) if combo and user32.SendMessageTimeoutW(h, 0x157, 0, 0, 2, 200, ctypes.byref(down)) else None)   # CB_GETDROPPEDSTATE

    @staticmethod
    def _box_text(h: int, limit: int = 4000) -> str | None:
        """What stands in it. None: no answer (the program is busy)."""
        buf, res = ctypes.create_unicode_buffer(limit), ctypes.c_size_t()
        return buf.value if user32.SendMessageTimeoutW(h, 0x0D, limit, ctypes.addressof(buf), 2, 200, ctypes.byref(res)) else None      # WM_GETTEXT

    def _box_before_caret(self, h: int, n: int) -> str | None:
        first, res = wintypes.DWORD(), ctypes.c_size_t()
        text = self._box_text(h)
        if text is None or not user32.SendMessageTimeoutW(h, 0xB0, ctypes.addressof(first), 0, 2, 200, ctypes.byref(res)):               # EM_GETSEL
            return None
        return text[max(0, first.value - n):first.value]

    def focused_name(self) -> str:
        """The name of the control that has the keyboard right now ("" when it cannot be read)."""
        if (cell := self._cell_now()) is not None:
            return cell.name
        return "" if self.draws_itself() else self._timed(lambda: _clean(self.uia.GetFocusedElement().CurrentName), 0.7, "") or ""

    def focused_value(self) -> str:
        """The text in the box that has the keyboard right now ("" when it cannot be read)."""
        p = self.focus()
        return (p.value or "") if p is not None else ""

    def focus(self) -> Probe | None:
        """The control that has the keyboard, as it is now."""
        box = _own_box(self.seat()[0])
        return self._cell_now() or self._else(box, lambda: self._probe(self.uia.GetFocusedElement()), 0.7, lambda: self._box(box))

    def sheet(self, cell: Probe) -> Callable[[list[str]], dict[str, str] | None] | None:
        """For a cell of a sheet: what tells the values of cells in it by their names. The cell cannot be asked itself
        afterwards: Excel throws it away when it is written in and makes a new one. Half a millisecond for each."""
        def find():
            pat = self.uia.ControlViewWalker.GetParentElement(cell.raw).GetCurrentPattern(U.UIA_GridPatternId)
            return pat.QueryInterface(U.IUIAutomationGridPattern) if pat else None

        def ask(grid, names):
            first = place(grid.GetItem(1, 1).CurrentName)           # (row and column 0 are the letters and numbers at the edge)
            out = {}
            for name in names:
                at = place(name)
                r, c = at[0] - first[0] + 1, at[1] - first[1] + 1
                if 0 < r < grid.CurrentRowCount and 0 < c < grid.CurrentColumnCount:
                    e = grid.GetItem(r, c)
                    if e.CurrentName == name:                       # (rows can be hidden, panes frozen)
                        out[name] = e.GetCurrentPropertyValue(P_VALUE) or ""
            return out

        top = user32.GetAncestor(cell.key[1], 2) if len(cell.key) == 4 and window_class(cell.key[1]) == "EXCEL7" else 0
        if top and self._timed(lambda: sheet.active(top), 0.5):
            def tells(names):
                return self._timed(lambda: sheet.texts(top, names), 0.6 + 0.002 * len(names))
            tells.formulas = lambda names: self._timed(lambda: sheet.formulas(top, names), 0.6 + 0.002 * len(names))
            tells.sheet = lambda: self._timed(lambda: sheet.called(top), 0.5) or ""
            tells.calm = lambda stop: top in self._calm or self._calm.add(top) or calm(window_pid(top), stop)
            tells.here = lambda: at[1].name if (at := self._timed(lambda: sheet.active(top), 0.5)) else ""
            return tells
        grid = self._timed(find, 0.5) if cell.raw is not None else None
        return (lambda names: self._timed(lambda: ask(grid, names), 0.6)) if grid else None

    @staticmethod
    def seat() -> tuple[int, int]:
        """The small windows that have the keyboard and the caret. Asked of Windows, not of the program, so it does not
        disturb one that is still busy with what was typed."""
        info = _GuiThread(ctypes.sizeof(_GuiThread))
        thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow() or 0, None)
        ok = thread and user32.GetGUIThreadInfo(thread, ctypes.byref(info))
        return (info.focus or 0, info.caret or 0) if ok else (0, 0)

    @staticmethod
    def answers(hwnd: int, secs: float) -> bool:
        """Does this window still take what Windows sends it? Waited for so long."""
        got = ctypes.c_size_t()
        return bool(user32.SendMessageTimeoutW(wintypes.HWND(hwnd), 0, 0, 0, 0x2, int(secs * 1000), ctypes.byref(got)))      # (WM_NULL; give up on one that hangs)

    def cell_editor(self) -> int:
        """The small window in which a cell of Excel is being written in, while it has the keyboard; else 0. Asked of Windows."""
        focus = self.seat()[0]
        return focus if focus and window_class(focus) == "EXCEL6" else 0

    def font(self, hwnd: int) -> dict[str, bool | None] | None:
        """Are the selected cells of this window of Excel bold, italic, underlined?"""
        return self._timed(lambda: sheet.font(hwnd), 0.5)

    def saved(self, hwnd: int) -> bool | None:
        """Does this window say that its file is saved? Office writes it beside the name in the title bar ("成绩 - Saved to this
        PC"); after a change the bare name stands there, and the program's own name ("Book1 - Excel") for what is in no file yet.
        None: it says nothing about that."""
        if window_class(hwnd) not in OFFICE:
            return None
        if window_class(hwnd) == "XLMAIN" and (own := self._timed(lambda: sheet.saved(hwnd), 0.5)) is not None:
            return own
        whole = window_title(hwnd)
        title, _, program = whole.rpartition(" - ")
        box = window_rect(hwnd)

        def ask() -> str:
            bars: list[int] = []

            def each(h, _):
                if window_class(h) == "NetUIHWND" and window_rect(h)[1] - box[1] < 24:
                    bars.append(h)                # (the one along the top edge; the others hold big panes and took 40 ms each)
                return True
            user32.EnumChildWindows(hwnd, EnumWindowsProc(each), 0)
            for h in bars:
                bar = self.uia.ElementFromHandle(h).FindFirst(U.TreeScope_Descendants, self.title_bar)
                if bar:
                    return bar.CurrentName or ""
            return ""

        says = self._timed(ask, 0.5)
        if says is None:                          # it is too busy to answer: not yet, as far as anybody can tell
            return False
        says, title = _plain(says), _plain(title)
        if not title or not says.startswith(title):
            return None
        return says[len(title):].strip(" -") not in ("", _plain(program))

    def native_edit(self) -> tuple[int, bool] | None:
        """The text box that has the keyboard, when it is one of Windows' own (Edit, RichEdit) and may be written
        to: its handle, and whether it takes several lines. Those accept text as a message."""
        info = _GuiThread(ctypes.sizeof(_GuiThread))
        thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow() or 0, None)
        if not thread or not user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.focus:
            return None
        cls = window_class(info.focus).lower()
        style = user32.GetWindowLongW(info.focus, -16)
        if not re.search(r"^edit$|richedit|\.edit\.", cls) or style & (0x800 | 0x20):        # read-only, password
            return None
        return info.focus, bool(style & 4)

    @staticmethod
    def insert(hwnd: int, text: str) -> bool | None:
        """Put text into one of Windows' own text boxes, at the caret and in place of the selection, as one step
        that Undo takes back. None: no answer in time, so it may have happened or not."""
        buf = ctypes.create_unicode_buffer(text.replace("\r\n", "\n").replace("\n", "\r\n"))
        res = ctypes.c_size_t()
        ctypes.set_last_error(0)
        if user32.SendMessageTimeoutW(hwnd, 0xC2, 1, ctypes.addressof(buf), 2, 1500, ctypes.byref(res)):      # EM_REPLACESEL
            return True
        return None if ctypes.get_last_error() in (0, 1460) else False

    # -- small questions for `effects` ------------------------------------------
    @staticmethod
    def front() -> int:
        return user32.GetForegroundWindow() or 0

    @staticmethod
    def title(hwnd: int) -> str:
        return window_title(hwnd) if hwnd else ""

    @staticmethod
    def exists(hwnd: int) -> bool:
        return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))

    @staticmethod
    def together(a: int, b: int) -> bool:
        """Do these two windows belong to the same program?"""
        return bool(a and b) and window_pid(a) == window_pid(b)

    def own(self, hwnd: int) -> bool:
        return bool(hwnd) and window_pid(hwnd) == self.self_pid

    def popups(self, hwnd: int) -> list[int]:
        """Menus, dropdowns and dialogs hanging off a window."""
        return self._companions(hwnd) if hwnd else []

    def text_before_caret(self, n: int) -> str | None:
        """The `n` characters in front of the caret, from programs that let their text be read. None from others."""
        if self._in_sheet():
            return None                            # a cell is no text to write in
        def ask():
            pat = self.uia.GetFocusedElement().GetCurrentPattern(U.UIA_TextPatternId)
            if not pat:
                return None
            text = pat.QueryInterface(U.IUIAutomationTextPattern)
            sel = text.GetSelection()
            if not sel or not sel.Length:
                return None
            r = sel.GetElement(0).Clone()
            r.MoveEndpointByRange(U.TextPatternRangeEndpoint_End, r, U.TextPatternRangeEndpoint_Start)
            r.MoveEndpointByUnit(U.TextPatternRangeEndpoint_Start, U.TextUnit_Character, -n)
            return r.GetText(n + 8)

        box = _own_box(self.seat()[0])
        return self._else(box, ask, 0.7, lambda: self._box_before_caret(box, n))

    def access_key(self, e: Element) -> str:
        """The key that presses this button from anywhere in its window, as the program tells it ("Alt+P"), or ""."""
        return self._timed(lambda: _clean(e.raw.CurrentAccessKey), 0.3, "") or ""

    def is_tooltip(self, hwnd: int) -> bool:
        """A tip that comes up over whatever the pointer rests on. It looks like a popup window but
        takes no keys and offers nothing to press."""
        if "tooltip" in window_class(hwnd).lower() or user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0x20:
            return True
        return bool(self._timed(lambda: self.uia.ElementFromHandle(hwnd).CurrentControlType == 50022, 0.6, False))

    # -- browsers and Electron apps build their tree lazily -------------------
    def _is_warm(self, hwnd: int, tree: _Tree | None) -> bool:
        """Chromium only exposes page content after something has asked for it once, and then needs a moment.
        It is there when two reads in a row find the same number of things and the page is not empty; when
        there is no page to be seen, after three; and when it never stops growing, after ten."""
        if hwnd in self._warm:
            return True
        nodes, page = tree.nodes if tree else [], self._page_in(tree)
        n, same, looks = self._warming.get(hwnd, (-1, 0, 0))
        same = same + 1 if nodes and len(nodes) == n else 0
        self._warming[hwnd] = (len(nodes), same, looks + 1)
        if same >= (1 if page else 3) or looks >= 10:
            if len(self._warm) > 400:
                self._warm.clear()
            self._warm.add(hwnd)
            self._warming.pop(hwnd, None)
            return True
        return False

    @staticmethod
    def _page_in(tree: _Tree | None) -> bool:
        """Is there a page in it, with something on it? (The largest one: the tools of a developer beside it are pages too.)"""
        nodes = tree.nodes if tree else []
        parents = {up for _, up in nodes}

        def size(el) -> int:
            r = el.CachedBoundingRectangle
            return (r.right - r.left) * (r.bottom - r.top)
        try:
            pages = [(size(el), i in parents) for i, (el, _) in enumerate(nodes) if el.CachedControlType == DOCUMENT_TYPE]
            return bool(pages) and max(pages)[1]
        except comtypes.COMError:
            return False

    def page_listed(self, hwnd: int) -> bool:
        """Is anything listed of the page this browser was sent to? Its name is in the title well before that (seen in every
        live run: the look right after it found the buttons of the browser and nothing else). The next snapshot waits until
        it has stopped growing."""
        tree = self._read([(hwnd, 2.0, True)], fresh=True)[hwnd]
        if tree is None or tree.age or not self._page_in(tree):          # (with an age it is what the browser held before)
            return False
        self._warm.discard(hwnd)
        self._warming.pop(hwnd, None)
        self._is_warm(hwnd, tree)
        return True

    def prewarm(self, hwnd: int) -> None:
        """Ask as soon as a browser window comes to the front, so its tree is complete by the time a request
        arrives. One cheap look per call; safe to call often."""
        if hwnd and hwnd not in self._warm and window_class(hwnd).startswith("Chrome_WidgetWin"):
            self._is_warm(hwnd, self._read([(hwnd, 1.0, False)], fresh=True)[hwnd])

    # -- snapshot -------------------------------------------------------------
    def foreground(self) -> Snapshot:
        """Just the window for an exact keyboard shortcut. No UIA enumeration."""
        hwnd = self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        return Snapshot(hwnd, window_title(hwnd), process_name(window_pid(hwnd)), window_rect(hwnd), [], 0.0)

    def snapshot(self, hwnd: int | None = None, with_text: bool = True, taskbar: bool | None = None,
                 *, budget_ms: int | None = None, listing_ms: int | None = None) -> Snapshot:
        """The window in front with its popups. The taskbar is its own window (Start, search, running apps,
        tray, clock) and is hardly ever what a step needs: by default it is read when a name is not found
        without it or when it is to be listed. True reads it along with the rest, False leaves it out.

        An explicit budget requests a detached, read-only observation of controls
        and visible labels only. It must never replace the full snapshot used to
        authorize or perform an action. A named MCP look sets listing_ms
        on the live tree fetch, permitting IDs only on a complete reply. The
        executor retains its separate original timing for interactions."""
        if listing_ms is not None and (type(listing_ms) is not int or not 1 <= listing_ms <= 4500 or budget_ms is not None):
            raise ValueError("Invalid live listing limit")
        if budget_ms is not None:
            return self._observe(hwnd, with_text, bool(taskbar), budget_ms)
        t0 = time.perf_counter()
        hwnd = hwnd or self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        self._watch(hwnd)
        bar = 0
        if self.whole_desktop and taskbar is not False:
            bar = user32.FindWindowW("Shell_TrayWnd", None) or 0
            if bar == hwnd or not bar or not user32.IsWindowVisible(bar):
                bar = 0
        # A popup hanging off the window (a menu, a dropdown) gets under a second. Programs also own
        # windows that are no menu at all and answer slowly or never: an add-in's helper window in
        # Excel took 10 and 18 seconds for two elements, on every look. Such a kind is skipped afterwards.
        side = [] if self.draws_itself(hwnd) else [h for h in self._companions(hwnd) if window_class(h) not in self._slow_classes]
        cost = listing_ms / 1000 if listing_ms is not None else 4.5
        deadline = time.monotonic() + cost
        trees = self._read([(hwnd, cost, True), *((h, min(cost, .9), False) for h in side),
                            *([(bar, min(cost, 1.5), True)] if bar and taskbar else [])])
        for h in side:
            if trees[h] is None or trees[h].age or trees[h].partial:
                if window_class(h) != "#32768":
                    self._slow_classes.add(window_class(h))
        if window_class(hwnd).startswith("Chrome_WidgetWin"):
            end = time.monotonic() + 1.2
            if listing_ms is not None:
                end = min(end, deadline)
            while not self._is_warm(hwnd, trees[hwnd]) and time.monotonic() < end:
                time.sleep(0.05)
                remaining = deadline - time.monotonic() if listing_ms is not None else 2.0
                if remaining <= 0:
                    break
                trees[hwnd] = self._read([(hwnd, min(2., remaining), True)], fresh=True)[hwnd] or trees[hwnd]
        if listing_ms is not None and any(t is None or t.partial or t.age for t in trees.values()):
            return Snapshot(hwnd, window_title(hwnd), process_name(window_pid(hwnd)), window_rect(hwnd),
                            [], (time.perf_counter() - t0) * 1000, partial=True)
        rows: list[Element] = []
        greyed: list[Element] = []
        for h in (*side, hwnd):
            if trees[h] is not None:
                on, off = self._rows(trees[h], h, "", h != hwnd, with_text)
                rows += on
                greyed += off
        if bar and taskbar and trees[bar] is not None:
            rows += self._rows(trees[bar], bar, "taskbar")[0]
        main = trees[hwnd]
        snap = Snapshot(hwnd, window_title(hwnd), process_name(window_pid(hwnd)), window_rect(hwnd), targets.arrange(rows, self.for_answers), 0.0,
                        stale=main.age if main else 0.0, partial=main is None or main.partial, disabled=greyed)
        if main:
            self._tells_nothing(hwnd, main)
        if main and not self.draws_itself(hwnd):
            snap.writing = self._writing(rows)
            snap.view = self._writing(rows, True) if snap.writing else None
            snap.box = None if snap.writing else self._in_the_box(hwnd)
        if bar and not taskbar:
            snap.more = lambda: self._taskbar(bar)
        snap.took_ms = (time.perf_counter() - t0) * 1000
        return snap

    def _observe(self, hwnd: int | None, with_text: bool, taskbar: bool, budget_ms: int) -> Snapshot:
        """One deadline for the whole query. Late answers cannot enter the live cache."""
        if type(budget_ms) is not int or budget_ms < 0:
            raise ValueError("budget_ms must be a non-negative integer")
        start = time.monotonic()
        until = start + budget_ms / 1000
        h = hwnd or self.target_window()
        pid = window_pid(h) if h else 0
        title = window_title(h) if pid else ""
        bounds = window_rect(h) if pid else (0, 0, 0, 0)
        process = process_name(pid) if pid else ""

        def partial():
            return Snapshot(h, title, process, bounds, [], (time.monotonic() - start) * 1000, partial=True)

        def collect():
            try:
                # No shared tree, warm-up counters, event hooks or failed-part
                # lists. No helper threads from the long, interactive read path.
                snap = self._observe_tree(h, pid, title, process, bounds, with_text, taskbar, until)
                if (time.monotonic() < until and window_pid(h) == pid and window_rect(h) == bounds
                        and window_title(h) == title):
                    return snap
            finally:
                with _OBSERVATION_LOCK:
                    _OBSERVING.discard(h)

        with _OBSERVATION_LOCK:
            if not pid or h in _OBSERVING or len(_OBSERVING) >= _MAX_OBSERVERS or time.monotonic() >= until:
                return partial()
            _OBSERVING.add(h)
        try:
            ask = _Ask(collect)
        except RuntimeError:                   # unable to start a thread
            with _OBSERVATION_LOCK:
                _OBSERVING.discard(h)
            return partial()
        if not ask.wait(until - ask.began) or ask.answer is None or time.monotonic() >= until:
            return partial()
        ask.answer.took_ms = (time.monotonic() - start) * 1000
        return ask.answer

    def _observe_tree(self, h, pid, title, process, bounds, with_text, taskbar, until):
        """Use one whole-tree UIA query per window. No stale or split-pane fallback."""
        # _companions also finds menus belonging to unrelated apps. A named
        # observation must stay within the process that was requested.
        side = [w for w in self._companions(h) if window_pid(w) == pid]
        bar = user32.FindWindowW("Shell_TrayWnd", None) if self.whole_desktop and taskbar else 0
        if bar and (bar == h or not user32.IsWindowVisible(bar)):
            bar = 0
        rows, disabled = [], []
        for w in [*side, h, *([bar] if bar else [])]:
            chrome = w == h and window_class(w).startswith("Chrome_WidgetWin") and w not in self._warm
            previous, same = -1, 0
            while True:
                began = time.monotonic()
                if began >= until:
                    raise TimeoutError
                if w != bar and window_pid(w) != pid:
                    raise RuntimeError("target changed")
                nodes = []
                self._walk(self.uia.ElementFromHandleBuildCache(self._icons(w) or w, self.tree), nodes, -1, until=until)
                tree = _Tree(nodes, began, time.monotonic())
                if not chrome:
                    break
                same = same + 1 if previous == len(nodes) else 0
                previous = len(nodes)
                if same >= (1 if self._page_in(tree) else 3):
                    break
                if time.monotonic() + 0.05 >= until:
                    raise TimeoutError
                time.sleep(0.05)
            on, off = self._rows(tree, w, "taskbar" if w == bar else "", w in side, with_text, until=until)
            rows.extend(on)
            disabled.extend(off)
        snap = Snapshot(h, title, process, bounds, targets.arrange(rows, self.for_answers), 0, disabled=disabled)
        # No document / focused-field query. An observation has no use for
        # off-screen text or a caret position, and these can block for seconds.
        for e in (*rows, *disabled):
            e.raw = None                         # no live COM handles leave the worker
            e.value = None                       # inspect uses names and states only
        return snap

    def _writing(self, rows: list[Element], seen: bool = False) -> tuple | None:
        """What stands in the document of a window, around the caret: Word and the Windows editor list it as one thing and
        do not say what is in it. (A page in a browser lists its text, bit by bit.) Takes 1 to 3 ms.
        `seen`: what of it can be seen, wherever the caret is, and what is selected."""
        pages = [e.raw for e in rows if e.ctype == DOCUMENT_TYPE and e.raw is not None and not e.popup and e.frame != "Chrome"][:4]

        def ask():
            for el in pages:
                pat = el.GetCurrentPattern(U.UIA_TextPatternId)
                sel = pat.QueryInterface(U.IUIAutomationTextPattern).GetSelection() if pat else None
                if not sel or not sel.Length:
                    continue                       # an add-in's page beside it
                here = sel.GetElement(0)
                if seen:
                    parts = pat.QueryInterface(U.IUIAutomationTextPattern).GetVisibleRanges()
                    return _lines("".join(parts.GetElement(i).GetText(6000) for i in range(min(parts.Length if parts else 0, 200)))), _lines(here.GetText(1000))
                before, after = here.Clone(), here.Clone()
                before.MoveEndpointByRange(U.TextPatternRangeEndpoint_End, here, U.TextPatternRangeEndpoint_Start)
                before.MoveEndpointByUnit(U.TextPatternRangeEndpoint_Start, U.TextUnit_Character, -AROUND)
                after.MoveEndpointByRange(U.TextPatternRangeEndpoint_Start, here, U.TextPatternRangeEndpoint_End)
                after.MoveEndpointByUnit(U.TextPatternRangeEndpoint_End, U.TextUnit_Character, AROUND)
                return tuple(_lines(r.GetText(n)) for r, n in ((before, AROUND + 8), (here, AROUND), (after, AROUND + 8)))
            return None

        return self._timed(ask, 0.6) if pages else None

    def _in_the_box(self, hwnd: int) -> tuple | None:
        """What stands in the box they write in (a message, a field on a page, a comment), all of it: before the caret, selected, after it. Its line in the listing
        has only the beginning. None: it is short, or none has the keyboard. The first is None when the program does not tell where the caret is."""
        def ask():
            el = self.uia.GetFocusedElement()
            if el.CurrentIsPassword or el.CurrentControlType in (DOCUMENT_TYPE, DATA_TYPE) or el.CurrentProcessId != window_pid(hwnd):
                return None
            value = el.GetCurrentPattern(U.UIA_ValuePatternId)
            value = value.QueryInterface(U.IUIAutomationValuePattern) if value else None
            if el.CurrentControlType != 50004 and (value is None or value.CurrentIsReadOnly):
                return None
            text = el.GetCurrentPattern(U.UIA_TextPatternId)
            sel = text.QueryInterface(U.IUIAutomationTextPattern).GetSelection() if text else None
            if sel and sel.Length:
                whole, here = text.QueryInterface(U.IUIAutomationTextPattern).DocumentRange, sel.GetElement(0)
                before, after = whole.Clone(), whole.Clone()
                before.MoveEndpointByRange(U.TextPatternRangeEndpoint_End, here, U.TextPatternRangeEndpoint_Start)
                after.MoveEndpointByRange(U.TextPatternRangeEndpoint_Start, here, U.TextPatternRangeEndpoint_End)
                got = tuple(_lines(r.GetText(2 * AROUND)) for r in (before, here, after))
                if any(got):
                    return got[0][-AROUND:], got[1][:AROUND], got[2][:AROUND]
            return (None, "", _lines(value.CurrentValue or "")[:2 * AROUND]) if value is not None else None

        got = self._timed(ask, 0.4)
        return got if got and (got[1] or len(got[0] or "") + len(got[2]) >= NAME_LIMIT or "\n" in (got[0] or "") + got[2]) else None

    def choose(self, words: str) -> tuple[str, str]:
        """Select these words in the text they write in, to be written over. ("ok", ""); ("missing", ""); ("several", how often); ("whole", all of the text with
        `{}` where they stand) when the program only tells and takes the text as a whole; ("silent", "") when it tells nothing."""
        bare = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
        want, parts = bare(words), [x.strip() for x in words.replace("\r", "\n").split("\n") if x.strip()]
        if not want:
            return "missing", ""
        head, tail = parts[0][:80], parts[-1][-80:]

        def texts():
            el = self.uia.GetFocusedElement()
            yield el
            top = self.uia.ElementFromHandle(self.target_window())
            found = top.FindAll(U.TreeScope_Descendants, self.uia.CreatePropertyCondition(30003, DOCUMENT_TYPE))
            for i in range(min(found.Length, 4)):
                yield found.GetElement(i)

        def ask():
            silent = True
            for el in texts():
                pat = el.GetCurrentPattern(U.UIA_TextPatternId)
                whole = pat.QueryInterface(U.IUIAutomationTextPattern).DocumentRange if pat else None
                if whole is None:
                    continue
                silent, hits, left = False, [], whole.Clone()
                for _ in range(200):
                    a = left.FindText(head, False, False)
                    if not a:
                        break
                    rest = whole.Clone()
                    rest.MoveEndpointByRange(U.TextPatternRangeEndpoint_Start, a, U.TextPatternRangeEndpoint_Start)
                    r = a.Clone()
                    for _ in range(50):            # up to the end of it that makes it as long as it is to be
                        z = rest.FindText(tail, False, False)
                        if not z:
                            break
                        r.MoveEndpointByRange(U.TextPatternRangeEndpoint_End, z, U.TextPatternRangeEndpoint_End)
                        has = bare(r.GetText(len(words) * 3 + 200))
                        if has == want:
                            hits.append(r)
                        if len(has) >= len(want):
                            break
                        rest.MoveEndpointByRange(U.TextPatternRangeEndpoint_Start, z, U.TextPatternRangeEndpoint_End)
                    left.MoveEndpointByRange(U.TextPatternRangeEndpoint_Start, a, U.TextPatternRangeEndpoint_End)
                if len(hits) > 1:                  # one of them may be in what they have selected
                    return "several", str(len(hits))
                if hits:
                    if not el.CurrentHasKeyboardFocus:
                        el.SetFocus()
                    hits[0].Select()
                    hits[0].ScrollIntoView(True)
                    now = pat.QueryInterface(U.IUIAutomationTextPattern).GetSelection()
                    if now and now.Length and bare(now.GetElement(0).GetText(len(words) * 3 + 200)) == want:
                        return "ok", ""
                    silent = True
            pat = self.uia.GetFocusedElement().GetCurrentPattern(U.UIA_ValuePatternId)
            value = pat.QueryInterface(U.IUIAutomationValuePattern) if pat else None
            if value is not None and not value.CurrentIsReadOnly:
                all_ = _lines(value.CurrentValue or "")
                n = all_.count(words)
                return ("whole", all_.replace("{", "{{").replace("}", "}}").replace(words.replace("{", "{{").replace("}", "}}"), "{}")) if n == 1 else ("several", str(n)) if n else ("missing", "")
            return ("silent" if silent else "missing"), ""

        return self._timed(ask, 3.0) or ("silent", "")

    def _taskbar(self, bar: int) -> list[Element]:
        tree = self._read([(bar, 1.5, True)])[bar]
        return targets.arrange(self._rows(tree, bar, "taskbar")[0]) if tree else []

    def _watch(self, hwnd: int) -> None:
        """Have UI Automation report what comes and goes in this window. (Browsers do not, see reports.)"""
        if hwnd == self._watched or window_class(hwnd).startswith(("Chrome_WidgetWin", "Mozilla")):
            return
        had, self._watched = self._watched, hwnd

        def go() -> None:
            if had:
                self.uia.RemoveAllEventHandlers()
            self.uia.AddStructureChangedEventHandler(self.uia.ElementFromHandle(hwnd), U.TreeScope_Subtree, None, self._handler)

        _Ask(go)                                  # (6 ms where it was measured; nobody waits for it)

    def hidden(self, name: str, hwnd: int = 0) -> list[Element]:
        """Controls with this name that are scrolled out of view: further down in a list, a dropdown, a page."""
        hwnd = hwnd or self.target_window()

        def ask():
            found = []
            cond = self.uia.CreateAndCondition(
                self.uia.CreatePropertyCondition(P_OFFSCREEN, True),
                self.uia.CreatePropertyConditionEx(P_NAME, name, U.PropertyConditionFlags_IgnoreCase | U.PropertyConditionFlags_MatchSubstring))
            for h in (*self._companions(hwnd), hwnd):
                arr = self.uia.ElementFromHandle(h).FindAllBuildCache(U.TreeScope_Descendants, cond, self.cache)
                for i in range(min(arr.Length, 40)):
                    el = arr.GetElement(i)
                    kind = INTERACTIVE.get(el.CachedControlType)
                    r = el.CachedBoundingRectangle
                    if kind and el.CachedIsEnabled:
                        found.append(Element(-1, kind, _clean(el.CachedName), (r.left, r.top, r.right, r.bottom), raw=el, hwnd=h,
                                             key=tuple(el.GetCachedPropertyValue(P_KEY) or ()), ctype=el.CachedControlType,
                                             auto=_clean(el.GetCachedPropertyValue(P_AUTOID)), popup=h != hwnd,
                                             frame=el.GetCachedPropertyValue(P_FRAME) or ""))
            return found

        return self._timed(ask, 1.0, []) if hwnd else []

    # -- waiting ----------------------------------------------------------------
    def wait_for(self, name: str, kind=None, within: str | None = None, timeout: float = 6.0, stop=None,
                 base: Snapshot | None = None, number: int | None = None, hwnd: int | None = None, **more) -> Match:
        """Look at whatever is in front until exactly one thing with this name can be pressed (see
        targets.wait_for). A menu, a dropdown and a dialog that comes to the front are looked at too."""
        seq = 0

        def look() -> Snapshot:
            nonlocal seq
            seq = self.events.seq
            return self.snapshot(hwnd)

        def pause(secs: float) -> None:
            if not self.events.alive:
                time.sleep(min(secs, 0.1))
            elif self.events.wait(seq, secs, stop):
                time.sleep(0.01)                  # changes come in bursts: let this one get through

        def live(e: Element) -> tuple | None:
            if e.raw is None:
                return e.rect
            p = self.probe(e)
            return p.rect if p is not None and p.alive and p.enabled and not p.offscreen and targets.same_name(e.name, p.name or p.auto) else None

        more.setdefault("poll", 0.25 if self.reports(hwnd or self.target_window()) else 0.1)
        return targets.wait_for(look, name, number=number, kind=kind, within=within, timeout=timeout, stop=stop, base=base,
                                live=live, pause=pause, idle=lambda: self.events.idle(hwnd or self.last_target) if self.events.alive else 99.0,
                                hidden=lambda n: self.hidden(n, hwnd or 0), **more)

    def settle(self, hwnd: int | None = None, still: float = 0.12, cap: float = 1.5, stop=None) -> str:
        """Wait until the window in front has stopped changing: "quiet", "cap" or "stopped"."""
        hwnd = hwnd or self.target_window()
        if self.draws_itself(hwnd):                       # it never stands still: long enough for what a click brings up
            end = time.monotonic() + min(cap, 0.3)
            while time.monotonic() < end:
                if stop is not None and stop():
                    return "stopped"
                time.sleep(0.02)
            return "quiet"
        if self.reports(hwnd):
            return self.events.quiet(hwnd, still, cap, stop)
        end, prev = time.monotonic() + cap, None  # it does not tell us: look twice, a moment apart (25 ms a look)
        while True:
            tree = self._read([(hwnd, max(0.3, cap), False)], fresh=True)[hwnd]
            now = (self.front(), window_title(hwnd), tuple(self.popups(hwnd)),
                   [(el.CachedControlType, el.CachedName) for el, _ in tree.nodes] if tree else None)
            if now == prev:
                return "quiet"
            prev, seq = now, self.events.seq
            left = min(still, end - time.monotonic())
            if left <= 0:
                return "cap"
            while left > 0 and self.events.wait(seq, left, stop):      # a report means it is not quiet yet
                seq, left = self.events.seq, min(still, end - time.monotonic())
            if stop is not None and stop():
                return "stopped"

    def screenshot(self, hwnd: int, max_edge: int = 1280, jpeg: bool = False) -> dict | None:
        """The window as a picture for models that can see. Returns the picture (base64) plus what is
        needed to turn a point in the picture back into a screen pixel. hwnd 0 = the whole of the
        monitor that is in use (the one holding the window in front), not every monitor glued together:
        two monitors side by side would shrink everything to half size in the picture."""
        import mss
        if self._grab is None:
            self._grab = mss.MSS()
        return grab_frame(self._grab, hwnd, max_edge, jpeg)

    def glimpse(self, hwnd: int, but: tuple | None = None) -> int:
        """What a window looks like, as a number that is only good for comparing. `but`: a part that is left out."""
        import mss
        if self._grab is None:
            self._grab = mss.MSS()
        l, t, r, b = window_rect(hwnd)
        try:
            shot = copying.copy(self._grab, {"left": l, "top": t, "width": max(1, r - l), "height": max(1, b - t)})
            pixels, w, h = bytearray(shot.raw), shot.width, shot.height
            if but:
                x1, x2 = (4 * min(max(0, x - l), w) for x in (but[0], but[2]))
                for y in range(max(0, but[1] - t), min(max(0, but[3] - t), h)):
                    pixels[y * 4 * w + x1:y * 4 * w + x2] = bytes(max(0, x2 - x1))
            return hash(bytes(pixels))
        except Exception:  # noqa: BLE001 - a window on a disconnected monitor, a secure desktop, ...
            return 0

    def shot(self, hwnd: int):
        """What a window looks like, for `appeared`: its pixels. None when it cannot be seen. About 15 ms for a full screen."""
        import mss
        import numpy as np
        if self._grab is None:
            self._grab = mss.MSS()
        l, t, r, b = window_rect(hwnd)
        whole = self._grab.monitors[0]
        l, t = max(l, whole["left"]), max(t, whole["top"])
        r, b = min(r, whole["left"] + whole["width"]), min(b, whole["top"] + whole["height"])
        if r - l < 8 or b - t < 8:
            return None
        try:
            got = copying.copy(self._grab, {"left": l, "top": t, "width": r - l, "height": b - t})
        except Exception:  # noqa: BLE001 - a secure desktop, a monitor that has gone
            return None
        return hwnd, np.frombuffer(got.raw, np.uint8).reshape(got.height, got.width, 4)

    def appeared(self, shot, text: str) -> bool:
        """Can `text` be read where the window has changed since `shot`, and could it not be read there before? For programs
        that keep to themselves what stands in them: the slide in PowerPoint, the editor in VS Code, a document on a web page
        that is drawn. 20 ms, and 10 to 30 for each place that has changed."""
        want = _bare(text)
        now = self.shot(shot[0]) if shot is not None and want else None
        if now is None or now[1].shape != shot[1].shape:
            return False
        shows = lambda picture, spot: any(_reads(want, _bare(t)) for t in self._ocr().readings(picture[spot[1]:spot[3], spot[0]:spot[2]]))  # noqa: E731
        try:
            return any(shows(now[1], s) and not shows(shot[1], s) for s in changed_spots(shot[1], now[1])[:8])
        except Exception:  # noqa: BLE001 - Windows has no recogniser, or it hangs: then it is not known
            return False

    def scroll_point(self, hwnd: int) -> tuple[int, int]:
        """Where to put the wheel: the middle of the largest scrollable area, else the window centre."""
        l, t, r, b = window_rect(hwnd)
        middle = ((l + r) // 2, (t + b) // 2)

        def ask():
            best, best_area = middle, 0
            cond = self.uia.CreateAndCondition(
                self.uia.CreatePropertyCondition(30034, True),      # IsScrollPatternAvailable
                self.uia.CreatePropertyCondition(P_OFFSCREEN, False))
            arr = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(U.TreeScope_Subtree, cond, self.cache)
            for i in range(arr.Length):
                rc = arr.GetElement(i).CachedBoundingRectangle
                x0, y0, x1, y1 = max(rc.left, l), max(rc.top, t), min(rc.right, r), min(rc.bottom, b)
                area = max(0, x1 - x0) * max(0, y1 - y0)
                if area > best_area:
                    best, best_area = ((x0 + x1) // 2, (y0 + y1) // 2), area
            return best

        return self._timed(ask, 0.8, middle)

    # -- text read off the pixels ------------------------------------------------
    def _ocr(self):
        if self._reader is None:
            from .screen_ocr import ScreenReader
            self._reader = ScreenReader()
        return self._reader

    def add_screen_text(self, snap: Snapshot, limit: int = 90, region: tuple[int, int, int, int] | None = None) -> int:
        """Append everything readable anywhere on the screen (or in `region`) to the snapshot as clickable text.

        Covers what the control listing cannot: other windows, the desktop, and apps that draw
        their own interface. Text sitting on a control that is already listed is left out. When the text
        cannot be read, `snap.screen_error` says why and the next call tries again.
        """
        if snap.screen_read:
            return 0
        snap.load_more()
        try:
            hits = self._ocr().read(region)
        except Exception as e:  # noqa: BLE001 - no recogniser language, capture refused, ...
            snap.screen_error = str(e) or type(e).__name__
            return 0
        snap.screen_read, snap.screen_error = True, ""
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
        ours = {snap.hwnd, *self.popups(snap.hwnd)} if region is not None else set()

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
            at = self.window_at(cx, cy)
            if ours and at not in ours:
                continue        # another window lies over this one
            if n in names and any(l <= cx <= r and t <= cy <= b for l, t, r, b in covered):
                continue        # the label of a control that is already listed
            snap.elements.append(Element(len(snap.elements), "text", _clean(hit.text), hit.rect, zone="screen", hwnd=at))
            added += 1
            if added >= limit:
                break
        return added

    def _text_still_there(self, e: Element) -> bool:
        """Text read off the pixels has no live handle to ask, so read that spot again (7 ms). The recogniser
        does not always see a word cut out as closely as that; then with more around it (30 ms)."""
        l, t, r, b = e.rect
        for mx, my in ((max(12, b - t),) * 2, (400, 120)):
            try:
                hits = self._ocr().read((l - mx, t - my, r + mx, b + my))
            except Exception:  # noqa: BLE001 - cannot be read: then it is not known to be there
                return False
            for hit in hits:
                cx, cy = (hit.rect[0] + hit.rect[2]) // 2, (hit.rect[1] + hit.rect[3]) // 2
                if l - 6 <= cx <= r + 6 and t - 6 <= cy <= b + 6 and targets.reads_like(e.name, hit.text):
                    e.rect = hit.rect
                    return True
        return False

    # -- one control right now ------------------------------------------------
    def _probe(self, raw) -> Probe:
        try:
            el = raw.BuildUpdatedCache(self.now)
            r = el.CachedBoundingRectangle
            get = el.GetCachedPropertyValue
            can = frozenset(k for k, (_, _, have) in PATTERNS.items() if get(have))
            password = bool(get(P_PASSWORD))
            value = get(P_VALUE) if "value" in can else str(get(P_RANGE)) if "range" in can else None
            return Probe(True, _clean(el.CachedName), _clean(get(P_AUTOID)), (r.left, r.top, r.right, r.bottom), bool(el.CachedIsEnabled),
                         bool(get(P_OFFSCREEN)), bool(get(P_FOCUS)), password, el.CachedControlType, get(P_FRAME) or "",
                         _key(el), can, None if password else value, bool(get(P_READONLY)) if "value" in can else False,
                         get(P_TOGGLE) if "toggle" in can else None, bool(get(P_SELECTED)) if "select" in can else None,
                         get(P_EXPANDED) if "expand" in can and get(P_EXPANDED) != 3 else None, raw)
        except comtypes.COMError:
            return Probe(alive=False, enabled=False)

    def probe(self, e: Element, secs: float = 1.0) -> Probe | None:
        """The control as it is now. `alive` is False when it is gone; None when its program does not answer."""
        if type(e.raw) is _OwnCell:
            return self._probe_cell(e.raw, secs)
        if e.raw is None:
            return None
        box = _own_box(e.key[1]) if len(e.key) == 2 and e.key[0] == 42 else 0
        return self._else(box, lambda: self._probe(e.raw), secs, lambda: replace(self._box(box), name=e.name, ctype=e.ctype, frame=e.frame, raw=e.raw))

    def _probe_cell(self, raw: _OwnCell, secs: float) -> Probe | None:
        """The same for a cell of Excel. When UI Automation gets no answer, Excel's own objects tell where it is and what it shows."""
        late = self._late.get(("cell", raw.pane))
        if late is None or not late.thread.is_alive():
            ask = self._late["cell", raw.pane] = _Ask(lambda: self._probe(raw))
            if ask.wait(min(secs, 0.4)):
                return ask.answer
        now = self._timed(lambda: sheet.read(user32.GetAncestor(raw.pane, 2)), secs)
        if now is None:
            return None
        c = next((c for c in (*now.cells, *now.heads) if c.name == raw.cell.name), None)
        return Probe(alive=False, enabled=False) if c is None else Probe(
            True, c.name, c.name, c.rect, focused=c.active, ctype=DATA_TYPE, key=raw.key, can=frozenset({"select", "value", "invoke"}),
            value=_clean(c.text or "", 200), selected=c.selected, raw=raw)

    def still_there(self, e: Element) -> bool:
        """Re-check an element right before acting on it (it may have moved or vanished), and bring its
        rectangle up to date: take `center` after this, not before. No answer means no: what cannot be
        checked is not clicked where it used to be."""
        if e.raw is None:
            return e.zone == "screen" and self._text_still_there(e)
        p = self.probe(e)
        if p is None or not p.alive or not p.enabled or p.offscreen:
            return False
        if p.rect[2] - p.rect[0] < 2 or p.rect[3] - p.rect[1] < 2:
            return False
        # A list hands out its rows by position. After a rename the list sorts itself again and the
        # row that was "photo 2" now holds another file (seen for real: the wrong file was renamed).
        if e.name and not targets.same_name(e.name, p.name or p.auto):
            return False
        e.rect = p.rect
        return True

    def do(self, e: Element, what: str, arg=None, secs: float = 1.5) -> bool | None:
        """Use one of the ways a control offers to be used without the mouse. False: it refused, nothing
        happened. None: no answer in time, which says nothing about whether it happened (a button that opens
        a dialog may only answer when the dialog is closed again)."""
        def go() -> bool:
            if what == "focus":
                e.raw.SetFocus()
                return True
            name = {"collapse": "expand"}.get(what, what)
            number, iface, _ = PATTERNS[name]
            pat = e.raw.GetCurrentPattern(number).QueryInterface(iface)
            {"invoke": lambda: pat.Invoke(), "toggle": lambda: pat.Toggle(), "select": lambda: pat.Select(), "expand": lambda: pat.Expand(),
             "collapse": lambda: pat.Collapse(), "value": lambda: pat.SetValue(arg), "range": lambda: pat.SetValue(float(arg)),
             "reveal": lambda: pat.ScrollIntoView()}[what]()
            return True

        self.events.poke()
        ask = _Ask(go, False)
        return ask.answer if ask.wait(secs) else None

    # -- what is at a pixel ------------------------------------------------------
    @staticmethod
    def window_at(x: int, y: int) -> int:
        """The top-level window that a click at this pixel would reach."""
        h = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        return (user32.GetAncestor(h, 2) or h) if h else 0

    def things_at(self, x: int, y: int) -> _Ask:
        """What lies at this pixel, the smallest first, and what that is a part of: (name, control type, key) of each. For any
        thread: the answer is waited for by whoever needs it."""
        def ask():
            el, up, out = self.uia.ElementFromPointBuildCache(U.tagPOINT(int(x), int(y)), self.cache), self.uia.ControlViewWalker, []
            while el and len(out) < 12 and el.CachedControlType != 50032:          # (a window)
                out.append((_clean(el.CachedName), el.CachedControlType, _key(el)))
                el = up.GetParentElementBuildCache(el, self.cache)
            return out
        return _Ask(ask)

    def hit(self, e: Element, x: int, y: int) -> tuple[str, str]:
        """What a click at this pixel would land on: ("yes", "") when it is the element or something in it;
        ("around", "") when the program only says it is something the element sits in; ("other", what) when
        something else is in the way; ("unknown", "") when there is no answer."""
        key = _key
        box = _own_box(e.key[1]) if len(e.key) == 2 and e.key[0] == 42 else 0
        if box and (user32.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0) in (box, *_children(box)):
            return "yes", ""                      # that needs no asking: a window of its own, and nothing lies over it

        def ask():
            el = self.uia.ElementFromPointBuildCache(U.tagPOINT(int(x), int(y)), self.cache)
            want = e.key or tuple(e.raw.GetRuntimeId() or ())
            up = self.uia.RawViewWalker
            cur = el
            for _ in range(24):
                if not cur:
                    break
                if key(cur) == want:
                    return "yes", ""
                cur = up.GetParentElementBuildCache(cur, self.cache)
            top, cur = key(el), up.GetParentElementBuildCache(e.raw, self.cache)
            for _ in range(24):
                if not cur:
                    break
                if key(cur) == top:
                    return "around", ""
                cur = up.GetParentElementBuildCache(cur, self.cache)
            r, ctype = el.CachedBoundingRectangle, el.CachedControlType
            l, t, rr, b = e.rect
            if ctype in (TEXT_TYPE, 50006) and l - 2 <= r.left and t - 2 <= r.top and r.right <= rr + 2 and r.bottom <= b + 2:
                return "around", ""               # its own label or picture, drawn on top of it as a neighbour
            return "other", f'{INTERACTIVE.get(ctype, "something")} "{_clean(el.CachedName)}"'

        # A browser looks a point up in the background and meanwhile answers with what it found at the point
        # before (measured: 6 of 125 buttons in one window). Only an answer that stays the same counts.
        got = self._timed(ask, 0.8, ("unknown", ""))
        for wait in (0.02, 0.04):
            if got[0] != "other":
                break
            time.sleep(wait)
            was, got = got, self._timed(ask, 0.8, ("unknown", ""))
            if got == was:
                break
        return got

    def below_the_fold(self, hwnd: int, limit: int = 140) -> list[str]:
        """The words in a window that are scrolled out of view, in reading order. A question such as
        "what is the screen resolution" is usually answered further down the page; with this the model
        can read the answer straight away, where it would otherwise have to scroll and look again.
        Nothing here can be clicked until it has been scrolled into view."""
        if not hwnd:
            return []

        def ask():
            cond = self.uia.CreateAndCondition(self.uia.CreatePropertyCondition(P_OFFSCREEN, True),
                                               self.uia.ControlViewCondition)
            arr = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(U.TreeScope_Descendants, cond, self.cache)
            return [arr.GetElement(i) for i in range(min(arr.Length, 1500))]

        out: list[str] = []
        seen: set[str] = set()
        for el in self._timed(ask, 3.0, []):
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

        if (cell := self._cell_now()) is not None:
            return cell.rect
        box = _own_box(self.seat()[0])
        return self._else(box, ask, 0.7, lambda: window_rect(box))

    def focused_type(self) -> int:
        """Control type of whatever has the keyboard (50004 = a text box), 0 if unknown."""
        if self._in_sheet():
            return DATA_TYPE
        box = _own_box(self.seat()[0])
        return self._else(box, lambda: int(self.uia.GetFocusedElementBuildCache(self.cache).CachedControlType), 0.7, lambda: self._box(box).ctype, 0) or 0

    def fingerprint(self, hwnd: int | None = None) -> tuple:
        """Cheap signature of what is in front, used to wait for the screen to settle."""
        hwnd = hwnd or (user32.GetForegroundWindow() or 0)

        if (cell := self._cell_now()) is not None:
            return hwnd, window_title(hwnd), (cell.ctype, cell.name, cell.value)

        def ask():
            focused = self.uia.GetFocusedElementBuildCache(self.cache)
            r = focused.CachedBoundingRectangle
            return (focused.CachedControlType, focused.CachedName, r.left, r.top)

        return (hwnd, window_title(hwnd), self._timed(ask, 0.7, ()))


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
        raw = copying.copy(grab, {"left": l, "top": t, "width": w, "height": h})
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
        # (over our own bar, where they have just typed the question, it points at nothing: the picture shows what lies behind it)
        if user32.GetCursorPos(ctypes.byref(pt)) and l <= pt.x < r and t <= pt.y < b and window_pid(user32.WindowFromPoint(pt) or 0) != os.getpid():
            frame["pointer"] = (int((pt.x-l)*img.width/w), int((pt.y-t)*img.height/h))
        frame["thumbnail"] = img.convert("L").resize((64, 36)).tobytes()
    return frame
