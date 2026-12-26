"""Screen perception on a Mac, through its accessibility interface (AX).

Every question to another program is a round trip of 0.1 ms, so a control is asked for all it has in one go, and what is
scrolled out of view is not asked at all. The Mac's roles are turned into the numbers of UI Automation and its programs into
the names the rest of the app knows them by (see system): finding a target and proving an action are the same code everywhere.

A window goes by its number in the window server. Two things have none: a menu is known by the small window it is drawn in,
and a program in front without any window by minus its process id (for the Finder that is the desktop).
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import ApplicationServices as AX
import objc
import Quartz
from AppKit import NSRunningApplication, NSWorkspace
from CoreFoundation import (CFRunLoopAddSource, CFRunLoopAddTimer, CFRunLoopGetCurrent, CFRunLoopRun, CFRunLoopStop, CFRunLoopTimerCreate,
                            CFAbsoluteTimeGetCurrent, kCFRunLoopDefaultMode)

from . import seeing, system, targets
from .seeing import (AROUND, INTERACTIVE, NAME_LIMIT, TEXT_TYPE, Probe, WindowInfo, _bare, _clean, _lines, _plain, _reads,  # noqa: F401
                     changed_spots)
from .targets import DOCUMENT_TYPE, Element, Match, Snapshot
from .targets import norm as _norm

_lib = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
_lib._AXUIElementGetWindow.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]


class _Psn(ctypes.Structure):
    _fields_ = [("high", ctypes.c_uint32), ("low", ctypes.c_uint32)]


OFFICE: set[str] = set()                         # windows whose title bar tells whether the file is saved: here every program is asked
FINDER, FOLDER, DESKTOP, DIALOG, MENU, BROWSER = "com.apple.finder", "CabinetWClass", "Progman", "#32770", "#32768", "Chrome_WidgetWin_1"
MENU_LAYER = 101                                 # where the window server draws open menus
_SHELL = {"Dock", "Window Server", "Notification Center", "NotificationCenter", "Control Center", "ControlCenter", "Spotlight", "Screenshot"}
_LISTS = {"AXTable", "AXOutline"}
_NO_ANSWER = -25204                              # kAXErrorCannotComplete: the program is busy, or takes longer than it was given
_NOT_ALLOWED = -25211                            # nobody has given us the permission for Accessibility
WEB, NATIVE = "Chrome", "AppKit"                 # Element.frame: what drew it
NAME_BOX = "文件名"                               # the box in which the Finder has a name written, which has none itself

ROLES = {
    "AXButton": 50000, "AXMenuButton": 50000, "AXDisclosureTriangle": 50000, "AXColorWell": 50000, "AXDockItem": 50000,
    "AXCheckBox": 50002, "AXSwitch": 50002, "AXPopUpButton": 50003, "AXComboBox": 50003, "AXTextField": 50004, "AXSearchField": 50004,
    "AXTextArea": 50030, "AXWebArea": 50030, "AXLink": 50005, "AXRadioButton": 50013, "AXSlider": 50015, "AXIncrementor": 50016,
    "AXStepper": 50016, "AXRow": 50007, "AXMenuItem": 50011, "AXMenuBarItem": 50011, "AXStaticText": TEXT_TYPE, "AXHeading": TEXT_TYPE,
    "AXImage": 50006, "AXWindow": 50032, "AXSheet": 50032, "AXGroup": 50026, "AXToolbar": 50021, "AXTabGroup": 50018, "AXList": 50008,
    "AXOutline": 50023, "AXTable": 50036, "AXGrid": 50036, "AXBrowser": 50008, "AXSplitGroup": 50033, "AXScrollArea": 50033, "AXMenu": 50009, "AXMenuBar": 50010}
_CONTAINER = {"AXGroup", "AXToolbar", "AXTabGroup", "AXList", "AXOutline", "AXTable", "AXSplitGroup", "AXSheet", "AXWebArea", "AXRow", "AXPopover",
              "AXRadioGroup", "AXBrowser", "AXMenu"}

ASKED = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPosition", "AXSize", "AXEnabled", "AXFocused", "AXSelected",
         "AXIdentifier", "AXTitleUIElement", "AXPlaceholderValue", "AXExpanded", "AXChildren")


# ---------------------------------------------------------------------------- the smallest questions
_AXValue = type(AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(0, 0)))
_KINDS = {AX.kAXValueCGPointType: lambda v: (v.x, v.y), AX.kAXValueCGSizeType: lambda v: (v.width, v.height),
          AX.kAXValueCFRangeType: lambda v: (v.location, v.length) if hasattr(v, "location") else tuple(v),
          AX.kAXValueCGRectType: lambda v: (v.origin.x, v.origin.y, v.size.width, v.size.height)}


def _plain_value(v):
    """What came back as something Python can use. None for "it has no such thing"."""
    if v is None or v is objc.NULL or type(v).__name__ == "NSNull":
        return None
    if isinstance(v, _AXValue):
        kind = AX.AXValueGetType(v)
        if kind not in _KINDS:
            return None                            # an error, wrapped up as a value
        ok, got = AX.AXValueGetValue(v, kind, None)
        return _KINDS[kind](got) if ok else None
    return str(v) if isinstance(v, str) else v     # (theirs may leave a copy behind with each use, and a document is long)


class Silent(Exception):
    """The program did not answer in time."""


def get(el, name: str):
    with objc.autorelease_pool():                  # (the threads that ask have none of their own, and would keep all they were ever told)
        err, v = AX.AXUIElementCopyAttributeValue(el, name, None)
        got = _plain_value(v) if err == 0 else None
    if err == _NO_ANSWER:
        raise Silent
    return got


def ask(el, name: str, default=None):
    """The same, where no answer is as good as none."""
    try:
        got = get(el, name)
    except Silent:
        return default
    return default if got is None else got


def many(el, names=ASKED) -> dict[str, Any] | None:
    """All of these at once; None when the control is gone."""
    with objc.autorelease_pool():
        err, got = AX.AXUIElementCopyMultipleAttributeValues(el, names, 0, None)
        told = None if err or got is None else {n: _plain_value(v) for n, v in zip(names, got)}
        del got
    if err == _NO_ANSWER:
        raise Silent
    return told


def put(el, name: str, value) -> bool | None:
    err = AX.AXUIElementSetAttributeValue(el, name, value)
    return True if err == 0 else None if err == _NO_ANSWER else False


def can_put(el, name: str) -> bool:
    err, yes = AX.AXUIElementIsAttributeSettable(el, name, None)
    return err == 0 and bool(yes)


def actions(el) -> tuple[str, ...]:
    err, names = AX.AXUIElementCopyActionNames(el, None)
    return tuple(names or ()) if err == 0 else ()


def number_of(el) -> int:
    """The window server's number of a window, 0 when it has none."""
    if el is None:
        return 0
    n = ctypes.c_uint32(0)
    return n.value if _lib._AXUIElementGetWindow(objc.pyobjc_id(el), ctypes.byref(n)) == 0 else 0


def pid_of(el) -> int:
    err, pid = AX.AXUIElementGetPid(el, None)
    return pid if err == 0 else 0


# ---------------------------------------------------------------------------- programs and windows
_apps: dict[int, Any] = {}
_bundles: dict[int, str] = {}
_woken: dict[int, float] = {}                    # when each was told that somebody asks
_engines: dict[int, str] = {}                    # programs that show pages: they do not tell of all that changes in them


def app_of(pid: int):
    if pid not in _apps:
        _apps[pid] = AX.AXUIElementCreateApplication(pid)
        AX.AXUIElementSetMessagingTimeout(_apps[pid], 1.0)
    return _apps[pid]


def bundle_of(pid: int) -> str:
    if pid not in _bundles:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return ""
        path = app.bundleURL().path() if app.bundleURL() else ""
        _bundles[pid] = (app.bundleIdentifier() or "") + "\n" + os.path.basename(path or app.localizedName() or "")
    return _bundles[pid].split("\n")[0]


def launched(pid: int) -> float:
    """When a program was started, as time.time() has it."""
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    when = app.launchDate() if app is not None else None
    return when.timeIntervalSince1970() if when is not None else 0.0


def process_name(pid: int) -> str:
    bundle = bundle_of(pid)
    return system.program(bundle, _bundles[pid].split("\n")[1]) if pid in _bundles else ""


def front_pid() -> int:
    psn, pid = _Psn(), ctypes.c_int(0)
    if _lib.GetFrontProcess(ctypes.byref(psn)) or _lib.GetProcessPID(ctypes.byref(psn), ctypes.byref(pid)):
        return 0
    return pid.value


def worked_in() -> tuple[int, int]:
    """The program that is being used and its foremost window, also while our own panel has the keyboard: (pid, window or 0)."""
    pid = front_pid()
    for w in _drawn():
        if w["kCGWindowLayer"] == 0 and w.get("kCGWindowAlpha", 1) > 0 and w["kCGWindowOwnerPID"] != os.getpid() and (pid == os.getpid() or w["kCGWindowOwnerPID"] == pid):
            return w["kCGWindowOwnerPID"], w["kCGWindowNumber"]
    return (0 if pid == os.getpid() else pid), 0


def wake(pid: int) -> None:
    """Browsers and what is built from one say nothing of what is in them until they are told that somebody asks."""
    now = time.monotonic()
    if pid in _woken or now < _asleep.get(pid, 0.0):
        return
    bundle = bundle_of(pid)
    kind = "chromium" if system.is_chromium(bundle) else "electron" if os.path.isdir(_framework(pid)) else "other" if system.shows_pages(bundle) else ""
    if kind:
        _engines[pid] = kind
    how = {"chromium": "AXEnhancedUserInterface", "electron": "AXManualAccessibility"}.get(kind)
    if how and put(app_of(pid), how, True) is None:
        _asleep[pid] = now + 3.0                   # it is still starting. Not sooner: each time it is told, Chrome begins its two seconds anew
        return
    _woken[pid] = now


_asleep: dict[int, float] = {}


def _framework(pid: int) -> str:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    path = app.bundleURL().path() if app is not None and app.bundleURL() else ""
    return os.path.join(path or "/nowhere", "Contents/Frameworks/Electron Framework.framework")


def _drawn(all_of_them: bool = False) -> list[dict]:
    """What the window server has on the screen, front to back. About a millisecond."""
    how = Quartz.kCGWindowListOptionAll if all_of_them else Quartz.kCGWindowListOptionOnScreenOnly
    with objc.autorelease_pool():
        return list(Quartz.CGWindowListCopyWindowInfo(how | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or ())


def menus() -> set[int]:
    """The menus that are open, whoever has opened them."""
    return {w["kCGWindowNumber"] for w in _drawn() if w["kCGWindowLayer"] == MENU_LAYER}


def menu_at(x: int, y: int) -> int:
    """The open menu at this pixel, or 0. It lies over everything."""
    return next((w["kCGWindowNumber"] for w in _drawn() if w["kCGWindowLayer"] == MENU_LAYER and (r := _box(w))[0] <= x < r[2] and r[1] <= y < r[3]), 0)


def _described(hwnd: int) -> dict | None:
    if hwnd <= 0:
        return None
    got = Quartz.CGWindowListCreateDescriptionFromArray([hwnd])
    return got[0] if got else None


def _box(info) -> tuple[int, int, int, int]:
    b = info["kCGWindowBounds"]
    return int(b["X"]), int(b["Y"]), int(b["X"] + b["Width"]), int(b["Y"] + b["Height"])


@dataclass
class _Known:
    """What does not change about a window."""
    pid: int
    el: Any
    cls: str
    owner: int = 0
    title: str | None = None                       # the last one it told


_known: dict[int, _Known] = {}


def _class(pid: int, role: str, subrole: str) -> str:
    if role == "AXSheet" or subrole in ("AXDialog", "AXSystemDialog"):
        return DIALOG
    bundle = bundle_of(pid)
    return FOLDER if bundle == FINDER else BROWSER if system.is_chromium(bundle) else NATIVE


def _remember(el, pid: int) -> int:
    """The number of a window or sheet, and what there is to know about it."""
    n = number_of(el)
    if n and n not in _known:
        try:
            a = many(el, ("AXRole", "AXSubrole", "AXParent", "AXIdentifier")) or {}
        except Silent:                             # it is busy: next time
            return n
        role = a.get("AXRole") or ""
        owner = number_of(a.get("AXParent")) if role == "AXSheet" else 0
        if not role or not bundle_of(pid):         # it has only just been started, and nobody can say yet what it is: next time
            return n
        # (the box for a path; and where the Finder shows how far it is with copying, and asks whether to replace a file)
        cls = DIALOG if (said := a.get("AXIdentifier")) in ("GoToWindow", "open-panel", "save-panel") or said == "Progress" and bundle_of(pid) == FINDER else _class(pid, role, a.get("AXSubrole") or "")
        _known[n] = _Known(pid, el, cls, owner)
        if len(_known) > 400:
            for old in list(_known)[:200]:
                _known.pop(old, None)
    return n


def _sheets_on(el) -> list:
    """The sheets that hang on a window, each on the one before it: "it is there already, replace it?" hangs on the Save panel. The
    last one takes the keys."""
    out = []
    try:
        while len(out) < 5 and (el := next((c for c in get(el, "AXChildren") or () if get(c, "AXRole") == "AXSheet"), None)) is not None:
            out.append(el)
    except Silent:                                 # (and not a second for each of forty controls)
        pass
    return out


def element_of(hwnd: int):
    """The window itself, as the accessibility interface knows it. Never one of ours (see front_window)."""
    if hwnd == -os.getpid():
        return None
    if hwnd < 0:
        return app_of(-hwnd)
    if hwnd in _known:
        return _known[hwnd].el
    info = _described(hwnd)
    if info is None:
        return None
    pid = info["kCGWindowOwnerPID"]
    if pid == os.getpid():
        return None
    if info.get("kCGWindowLayer") == MENU_LAYER:
        el = _menu_at(info)
        if el is not None:
            _known[hwnd] = _Known(pid, el, MENU)
        return el
    for w in ask(app_of(pid), "AXWindows", ()):
        _remember(w, pid)
        if hwnd not in _known:
            for s in _sheets_on(w):
                _remember(s, pid)
    return _known[hwnd].el if hwnd in _known else None


def _menu_at(info):
    """The menu that is drawn in this small window: whatever lies on its first line belongs to it."""
    l, t, r, b = _box(info)
    for y in (t + 14, t + 30, (t + b) // 2):
        err, el = AX.AXUIElementCopyElementAtPosition(app_of(info["kCGWindowOwnerPID"]), float((l + r) // 2), float(y), None)
        for _ in range(4):
            if err or el is None:
                break
            if ask(el, "AXRole") == "AXMenu":
                return el
            el = ask(el, "AXParent")
    return None


def front_window() -> int:
    """The window that has the keyboard. A sheet that hangs on it counts as a window of its own, as it would on Windows. 0 while
    one window gives way to another."""
    pid = front_pid()
    if not pid:
        return 0
    if pid == os.getpid():                         # to ask ourselves would run the answer on this thread, and only the first one may touch our windows
        return -pid
    return _front_of(pid)


def behind_us() -> int:
    """The window that would have the keyboard if our bar had not taken it. We have no menus, so those of the program that was used last stay up."""
    app = NSWorkspace.sharedWorkspace().menuBarOwningApplication()
    pid = app.processIdentifier() if app is not None else 0
    return _front_of(pid) if pid > 0 and pid != os.getpid() else 0


def _front_of(pid: int) -> int:
    try:
        el = get(app_of(pid), "AXFocusedWindow") or get(app_of(pid), "AXMainWindow")
        if el is not None:
            for one in (*reversed(_sheets_on(el)), el):
                if n := _remember(one, pid):
                    _fronts[pid] = n
                    return n
        silent = False
    except Silent:
        silent = True
    drawn = [w["kCGWindowNumber"] for w in _drawn() if w["kCGWindowOwnerPID"] == pid and w["kCGWindowLayer"] == 0 and w.get("kCGWindowAlpha", 1) > 0]
    if silent and _fronts.get(pid) in drawn:       # that it does not answer is no sign that another of its windows has come up
        return _fronts[pid]
    return drawn[0] if drawn else _windowless(pid)


_fronts: dict[int, int] = {}                     # the window of each program that was in front when it last answered


_bare_since: dict[int, float] = {}


def _windowless(pid: int) -> int:
    """A program in front that has no window. One that has only just come to the front is still opening its first."""
    now = time.monotonic()
    for old in [p for p in _bare_since if p != pid]:
        del _bare_since[old]
    return -pid if bundle_of(pid) == FINDER or now - _bare_since.setdefault(pid, now) > 0.8 else 0


def window_pid(hwnd: int) -> int:
    if hwnd < 0:
        return -hwnd
    if hwnd in _known:
        return _known[hwnd].pid
    info = _described(hwnd)
    return info["kCGWindowOwnerPID"] if info else 0


def window_title(hwnd: int) -> str:
    if hwnd < 0:
        return "桌面" if bundle_of(-hwnd) == FINDER else (_bundles.get(-hwnd, "\n").split("\n")[1].removesuffix(".app"))
    el = element_of(hwnd) if hwnd else None
    if el is None:
        return ""
    known = _known.get(hwnd)
    try:
        title = get(el, "AXTitle") or ""
    except Silent:                                 # no answer is no empty title: that would look as if something had happened
        return known.title or "" if known else ""
    if not title and known and known.cls == DIALOG:
        title = ask(el, "AXDescription") or _saying(el)
    title = _plain(title)
    if known:
        known.title = title
    return title


def untold(hwnd: int) -> bool:
    """Has this window never yet said what it is called?"""
    return hwnd > 0 and (hwnd not in _known or _known[hwnd].title is None)


def _saying(el) -> str:
    """A dialog without a title is called by the first thing it says."""
    for c in ask(el, "AXChildren", ()):
        if ask(c, "AXRole") == "AXStaticText" and (said := ask(c, "AXValue")):
            return _clean(str(said))
    return ask(el, "AXIdentifier") or ""


def window_class(hwnd: int) -> str:
    if hwnd < 0:
        return DESKTOP if bundle_of(-hwnd) == FINDER else NATIVE
    if hwnd and hwnd not in _known:
        element_of(hwnd)
    return _known[hwnd].cls if hwnd in _known else ""


def window_owner(hwnd: int) -> int:
    return _known[hwnd].owner if hwnd in _known else 0


def folder_behind(hwnd: int) -> int:
    """The Finder's window with files that is in front, or right behind this box of the Finder's."""
    if window_class(hwnd) == FOLDER:
        return hwnd
    return next((w["kCGWindowNumber"] for w in _drawn() if w["kCGWindowLayer"] == 0 and w["kCGWindowOwnerPID"] == window_pid(hwnd) and window_class(w["kCGWindowNumber"]) == FOLDER), hwnd)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    info = _described(hwnd)
    if info is not None:
        return _box(info)
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return (0, 0, int(b.size.width), int(b.size.height)) if hwnd < 0 else (0, 0, 0, 0)


def room_on_screen(hwnd: int) -> tuple[int, int, int, int]:
    """Where a window can go on its screen, between the menu bar and the Dock: left, top, width, height."""
    from AppKit import NSScreen
    screens = NSScreen.screens()
    high = screens[0].frame().size.height          # the Mac counts these from the lower left corner of the first screen
    l, t, r, b = window_rect(hwnd)
    boxes = [(v.origin.x, high - v.origin.y - v.size.height, v.size.width, v.size.height) for v in (s.visibleFrame() for s in screens)]
    x, y = (l + r) / 2, (t + b) / 2
    return tuple(map(int, next((v for v in boxes if v[0] <= x < v[0] + v[2] and v[1] <= y < v[1] + v[3]), boxes[0])))


def window_there(hwnd: int, seen: bool = False) -> bool:
    """Does it still exist, and with `seen`, is it on the screen?"""
    if hwnd < 0:
        return bool(bundle_of(-hwnd)) and (not seen or front_pid() == -hwnd)
    info = _described(hwnd)
    if info is None:
        return False
    if info.get("kCGWindowIsOnscreen"):
        return True
    el = element_of(hwnd)
    return not seen and el is not None and bool(ask(el, "AXRole"))


def _lives(el) -> bool:
    try:
        return bool(get(el, "AXRole"))
    except Silent:
        return True


def list_windows(exclude_pid: int | None = None) -> list[WindowInfo]:
    """The windows a person would find in Mission Control or the Dock, front to back; those that are put away come last."""
    from . import private
    order = {}
    pids: list[int] = []
    for w in _drawn(all_of_them=True):
        pid = w["kCGWindowOwnerPID"]
        if w["kCGWindowLayer"] == 0 and pid != exclude_pid and pid not in pids and w.get("kCGWindowOwnerName") not in _SHELL:
            pids.append(pid)
    for i, w in enumerate(_drawn()):
        order[w["kCGWindowNumber"]] = i
    out: list[WindowInfo] = []
    for pid in pids:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None or app.activationPolicy() != 0:             # 0: it has a place in the Dock
            continue
        AX.AXUIElementSetMessagingTimeout(app_of(pid), 0.3)        # one that hangs must not hold up the list
        try:
            seen: set[int] = set()
            # the first knows only of those on the Space that is showing; the other two also of one that is elsewhere or fills a screen
            away = [w for w in (ask(app_of(pid), "AXMainWindow"), ask(app_of(pid), "AXFocusedWindow")) if w is not None and ask(w, "AXRole") == "AXWindow"]
            for el in (*ask(app_of(pid), "AXWindows", ()), *away):
                n = _remember(el, pid)
                if n in seen or el in away and _described(n) is None:
                    continue
                seen.add(n)
                title = _plain(ask(el, "AXTitle") or "") or ("打开" if n and private.is_panel(n) else "")
                if n and title:
                    out.append(WindowInfo(n, title, process_name(pid), pid, bool(app.isHidden() or ask(el, "AXMinimized", False))))
        finally:
            AX.AXUIElementSetMessagingTimeout(app_of(pid), 1.0)
    return sorted(out, key=lambda w: order.get(w.hwnd, 1 << 20))


def ensure_dpi_aware() -> None:
    """Points are points here."""


# ---------------------------------------------------------------------------- what is changing on screen
class Events(seeing.Events):
    """Reports come from each program that has been in front since we began. That another one came to the front nobody
    reports to a program without a window of its own, so the window server is asked for that, 50 times a second (3 µs)."""

    TOLD = {"AXFocusedWindowChanged": 0x0003, "AXMainWindowChanged": 0x0003, "AXWindowCreated": 0x8000, "AXSheetCreated": 0x0010,
            "AXMenuOpened": 0x0006, "AXMenuClosed": 0x0007, "AXFocusedUIElementChanged": 0x8005, "AXValueChanged": 0x800E,
            "AXTitleChanged": 0x800C, "AXSelectedTextChanged": 0x8014, "AXSelectedChildrenChanged": 0x8006, "AXSelectedRowsChanged": 0x8006,
            "AXSelectedCellsChanged": 0x8006, "AXRowCountChanged": 0x8000, "AXRowExpanded": 0x800A, "AXRowCollapsed": 0x800A, "AXCreated": 0x8000,
            "AXUIElementDestroyed": 0x8001, "AXLayoutChanged": 0x8004, "AXLoadComplete": 0x800E, "AXExpandedChanged": 0x800A,
            "AXWindowMiniaturized": 0x0003, "AXWindowDeminiaturized": 0x0003}
    LOOK = 0.02

    def __init__(self, hook: bool = True) -> None:
        self._loop = None
        self._heard: dict[int, Any] = {}          # process -> its observer
        self._front, self._again = 0, 0.0
        super().__init__(hook)

    def _run(self, ready: threading.Event) -> None:
        self._loop = CFRunLoopGetCurrent()

        def told(observer, el, name, info):        # (a method will not do: a note is stuck on it)
            self._on(observer, el, name, info)
        self._told = objc.callbackFor(AX.AXObserverCreate)(told)
        timer = CFRunLoopTimerCreate(None, CFAbsoluteTimeGetCurrent(), self.LOOK, 0, 0, self._tick, None)
        CFRunLoopAddTimer(self._loop, timer, kCFRunLoopDefaultMode)
        self.alive = True
        ready.set()
        CFRunLoopRun()
        self.alive = False
        self._heard.clear()

    def close(self) -> None:
        t, self._thread = self._thread, None
        if t is not None and self._loop is not None:
            CFRunLoopStop(self._loop)
            t.join(1.0)

    def _tick(self, *_) -> None:
        try:
            pid = front_pid()
            if not pid:
                return
            if pid != self._front:
                self._front, self._again = pid, 0.0
                self.note(0x0003, {0}, ("front", pid))
            if pid not in self._heard and pid != os.getpid() and time.monotonic() >= self._again:
                self._listen(pid)
        except Exception:  # noqa: BLE001 - nothing may escape into the run loop
            pass

    def _listen(self, pid: int) -> None:
        self._again = time.monotonic() + 0.5
        err, observer = AX.AXObserverCreate(pid, self._told, None)
        if err:
            return
        for name in self.TOLD:
            err = AX.AXObserverAddNotification(observer, app_of(pid), name, None)
            if err == _NO_ANSWER:
                return                             # it is still starting, or busy: all of them once more in a moment
            if err == _NOT_ALLOWED:
                self._again = time.monotonic() + 3.0
                return
        self._heard[pid] = observer
        CFRunLoopAddSource(self._loop, AX.AXObserverGetRunLoopSource(observer), kCFRunLoopDefaultMode)

    def _on(self, _observer, el, name, _info) -> None:
        try:
            event = self.TOLD.get(str(name), 0x8000)
            pid = pid_of(el)
            mine = {n for n, w in list(_known.items()) if w.pid == pid} | {-pid}       # (asking which window it is in would cost a round trip)
            self.note(event, mine | ({0} if event in self.GLOBAL else set()), (el, str(name)))
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------- reading
def _rect(a: dict) -> tuple[int, int, int, int]:
    p, s = a.get("AXPosition"), a.get("AXSize")
    if not p or not s:
        return 0, 0, 0, 0
    return round(p[0]), round(p[1]), round(p[0] + s[0]), round(p[1] + s[1])


def _within(a: tuple, b: tuple) -> tuple[int, int, int, int]:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _empty(r: tuple) -> bool:
    return r[2] - r[0] < 2 or r[3] - r[1] < 2


def _word(v) -> str:
    return _plain(v) if isinstance(v, str) else ""


def _name(a: dict, role: str) -> str:
    """What a control is called: its title, else its description, else the words beside it that are its label."""
    if role in ("AXStaticText", "AXHeading"):
        return _word(a.get("AXValue")) or _word(a.get("AXTitle")) or _word(a.get("AXDescription"))
    own = _word(a.get("AXTitle")) or _word(a.get("AXDescription"))
    if own:
        return own
    if (label := a.get("AXTitleUIElement")) is not None:
        own = _word(ask(label, "AXValue")) or _word(ask(label, "AXTitle"))
    return own.rstrip(":： ") or _word(a.get("AXPlaceholderValue"))


_SEND_BUTTON = re.compile(r"(?:发送|傳送|send)", re.I)
_TO_WHOM = re.compile(r"(?:收件人|收件者|抄送|副本|密送|to|cc|bcc)\s*[:：]?", re.I)


def _being_written(page) -> bool:
    """Is this page the text of a mail that is being written? One that is read is a page as well, and says of itself that it is no
    different. A window for writing has a box for whom it goes to, or a button that sends it. Where that is next to a mail that is
    read, the page itself has to say that it can be changed. Whatever is not clear counts as read: then Delete is asked about."""
    from .rollback import MAIL_APPS
    if process_name(pid_of(page)).lower() not in MAIL_APPS:
        return True                                # (nobody asks elsewhere)
    window, until = ask(page, "AXWindow"), time.monotonic() + 0.3
    left, sign, pages = [window] if window is not None else [], False, 0
    while left:
        if time.monotonic() > until:
            return False
        a = many(el := left.pop())
        role = (a or {}).get("AXRole")
        if role == "AXWebArea":
            pages += 1
        elif role in ("AXButton", "AXMenuButton"):
            sign |= bool(_SEND_BUTTON.fullmatch(_name(a, role)))
        elif role in ("AXTextField", "AXTextArea", "AXComboBox"):
            sign |= bool(_TO_WHOM.fullmatch(_name(a, role).strip())) and can_put(el, "AXValue")
        elif a and role not in ("AXOutline", "AXTable", "AXRow", "AXStaticText"):       # the folders and the mails
            left += a.get("AXChildren") or ()
    return sign and (pages <= 1 or can_put(page, "AXValue"))


def _type(a: dict, web: bool) -> int:
    role, sub = a.get("AXRole") or "", a.get("AXSubrole") or ""
    if sub == "AXTabButton":
        return 50019
    if sub in ("AXSwitch", "AXToggle"):
        return 50002
    if role == "AXTextArea" and web:
        return 50004                               # a box on a page, not a document
    return ROLES.get(role, 0)


@dataclass
class _Row:
    """One control as it was read."""
    el: Any
    a: dict
    ctype: int
    name: str
    value: str | None
    rect: tuple
    path: tuple
    web: bool
    out: bool = False                              # scrolled out of view
    item: bool = False                             # one of a list
    column: tuple | None = None                    # and that list is this column of several


class _Reader:
    """Walks one window. `clip` is the part of the screen in which something of it can be seen; what lies outside is left out
    with all that is in it, unless `whole` is asked for."""

    def __init__(self, until: float, whole: bool = False, room: int = NAME_LIMIT) -> None:
        self.until, self.whole, self.room = until, whole, room
        self.rows: list[_Row] = []
        self.partial = False
        self._browser, self._column = 0, None
        self.desktop = False                       # what lies on it is a file, whatever holds it

    def read(self, el, clip: tuple, web: bool = False) -> list[_Row]:
        self._walk(el, (), clip, web, 0, "")
        return self.rows

    def _walk(self, el, path: tuple, clip: tuple, web: bool, depth: int, inside: str, parent: str = "") -> None:
        if time.monotonic() > self.until:
            self.partial = True
        if self.partial or depth > 60:
            return
        try:
            a = many(el)
        except Silent:
            self.partial = True
            return
        if a is None:
            return
        role = a.get("AXRole") or ""
        if depth and role == "AXSheet" or role == "AXMenuBar":        # a window of its own; and see `menu_bar`
            return
        rect = _rect(a)
        seen = _within(rect, clip)
        out = _empty(seen)
        if out and not self.whole and depth and not _empty(rect):
            return
        if role == "AXWebArea" and not web:
            _engines.setdefault(pid_of(el), "other")         # Mail and many others show pages too, and do not tell of all that changes in them
        web = web or role == "AXWebArea"
        name = _name(a, role)
        if self._browser and self._column is None and role in ("AXList", "AXOutline", "AXTable"):
            self._column = rect
            try:
                self._walk(el, path, clip, web, depth, inside, parent)
            finally:
                self._column = None
            return
        row = _Row(el, a, _type(a, web), name, None, rect, path, web, out, column=self._column)
        if role == "AXRow" and not web:
            self._line(row, clip, depth, inside)
            return
        if (inside == "AXList" or self.desktop) and not web and name and role in ("AXGroup", "AXImage", "AXStaticText", "AXTextField", "AXCell", "AXButton"):
            row.ctype, row.item = 50007, True      # a file as an icon, an entry in a list
            self.rows.append(row)
            return
        if web and role == "AXStaticText" and parent == "AXList" and name:
            row.ctype, row.item = 50007, True      # a suggestion under a box: Chrome makes plain text of it. (The text of a list's entry sits in a group)
        if role == "AXCell" and not web and name and inside == "AXGrid":
            row.ctype, row.item = 50007, True
        if depth:
            self.rows.append(row)
        if role in _CONTAINER and name and path[-1:] != (name,):
            path = (*path, _clean(name))
        if role in ("AXScrollArea", "AXWebArea") and not out:
            clip = seen
        self._browser += role == "AXBrowser"
        for kid in self._kids(el, a, role, web):
            self._walk(kid, path, clip, web, depth + 1, "AXList" if role in ("AXList",) or inside == "AXList" and role in ("AXGroup", "AXSectionList", "AXList") else role, role)
        self._browser -= role == "AXBrowser"

    def _kids(self, el, a: dict, role: str, web: bool):
        """Of a long list only what can be seen, unless all of it is wanted."""
        if role in ("AXPopUpButton", "AXMenuButton", "AXButton", "AXCheckBox", "AXMenuItem", "AXStaticText", "AXSlider") and not web:
            return ()
        if not web and not self.whole:
            if role in _LISTS:
                rows = ask(el, "AXVisibleRows")
                if rows is not None:
                    return [*(ask(el, "AXColumns") and [h for h in [ask(el, "AXHeader")] if h is not None] or []), *rows]
            elif role == "AXList":
                kids = ask(el, "AXVisibleChildren")
                if kids:
                    return kids
        return a.get("AXChildren") or ()

    def _line(self, row: _Row, clip: tuple, depth: int, inside: str) -> None:
        """A row of a list is one thing: it goes by the first words in it, and the rest is what there is to know about it. Buttons
        and boxes in it are listed after it."""
        at = len(self.rows)
        self.rows.append(row)
        for kid in row.a.get("AXChildren") or ():
            self._walk(kid, (*row.path, row.name) if row.name else row.path, clip, False, depth + 1, "AXRow")
        words, rest = [], []
        for r in self.rows[at + 1:]:
            if r.ctype in (TEXT_TYPE, 50004) and r.a.get("AXRole") in ("AXStaticText", "AXTextField") and not r.a.get("AXFocused"):
                if (said := _word(r.a.get("AXValue")) or r.name):
                    words.append(said)
            elif r.ctype == 50006 or r.a.get("AXRole") in ("AXCell", "AXGroup"):
                continue
            else:
                rest.append(r)
        del self.rows[at + 1:]
        if not row.name and words:
            row.name = words.pop(0)
        elif words[:1] == [row.name]:
            words.pop(0)
        row.value, row.item = _clean(" | ".join(words), self.room) or None, True
        if not row.name:
            self.rows.pop(at)
        self.rows += rest


def _gone(el, deep: int = 3) -> bool:
    """A file that the Finder still shows and that is not there any more. Its windows are late, by seconds or for good: two folders that
    Undo had taken away stood there on, and Undo was pressed once more. The address of such a one leads nowhere."""
    url = ask(el, "AXURL")
    if url is not None and hasattr(url, "filePathURL"):
        to = url.filePathURL() if url.isFileURL() else url
        return to is None or bool(to.isFileURL()) and not os.path.lexists(str(to.path()))
    return deep > 0 and any(_gone(k, deep - 1) for k in ask(el, "AXChildren", ())[:4])          # in a list and in columns it is told of the name in the row


def _is_program(el, name: str, hwnd: int) -> bool:
    """A file that is a program: the Finder shows 微信 for WeChat.app, and what is deleted then is uninstalled."""
    from . import private

    def address(el, deep: int = 3) -> str:
        url = ask(el, "AXURL")
        if url is not None and hasattr(url, "filePathURL"):
            return str(url.filePathURL().path() if url.isFileURL() and url.filePathURL() is not None else "") or "?"
        return next((a for k in ask(el, "AXChildren", ())[:4] if (a := address(k, deep - 1))), "") if deep else ""
    if at := address(el):
        return at.rstrip("/").endswith(".app")
    folder = private.folder_of(hwnd)               # (it does not always say where the file is)
    return bool(re.match(r"(?:/System)?/Applications(?:/|$)|" + re.escape(os.path.expanduser("~/Applications")), folder)) and not os.path.lexists(os.path.join(folder, name))


class AtLeast(int):
    """A number that may be more: it says so wherever it is written."""
    __str__ = lambda self: f"至少 {int(self)}"  # noqa: E731
    __format__ = lambda self, how: str(self)  # noqa: E731
    __gt__ = lambda self, n: True  # noqa: E731


def _number(el, roles: tuple[str, ...]) -> int | None:
    """How many files the open menu or the box of the Finder is about: "压缩200个项目", "确定要删除所选择的200个项目吗？"; one goes by its name."""
    todo, one = [(el, 0)], False
    while todo:
        el, deep = todo.pop(0)
        a = (many(el, ("AXRole", "AXTitle", "AXValue", "AXIdentifier", "AXChildren")) or {}) if el is not None else {}
        if a.get("AXRole") in roles and (a["AXRole"] != "AXMenuItem" or a.get("AXIdentifier") in ("cmdGroupAsFolder:", "cmdArchiveWithOptions:", "cmdCopyAsPathname:")):
            words = _word(a.get("AXTitle")) or _word(a.get("AXValue"))
            bare = re.sub(r"[“\"「『«].*[”\"」』»]", "", words)
            if n := re.search(r"\d[\d,.\u00a0\u202f']*", bare):
                return int(re.sub(r"\D", "", n[0]))
            one = one or bare != words
        elif deep < 6 and not a.get("AXFilename"):
            todo += [(k, deep + 1) for k in a.get("AXChildren") or ()]
    return 1 if one else None


def _command(name: str, el) -> str:
    """A command of the Finder without the file it is for: 拷贝“工资.xlsx” is 拷贝."""
    return re.sub(r"\s*[“\"「『].*[”\"」』]", "", name).strip() if re.search(r"[“\"「『]", name) and bundle_of(pid_of(el)) == FINDER else name


_BOXES = ("AXTextField", "AXTextArea", "AXComboBox")
_BY_PARAGRAPH = re.compile(r"org\.(?:libreoffice|openoffice)\.|com\.collabora", re.I)


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _part(text: str, a: int, b: int) -> str:
    return text.encode("utf-16-le")[2 * max(0, a):2 * max(0, b)].decode("utf-16-le", "ignore")


def _around(text: str, a: int, b: int) -> tuple[str, str, str]:
    """What stands before a selection, in it and after it."""
    return _lines(_part(text, a - AROUND, a)), _lines(_part(text, a, min(b, a + AROUND))), _lines(_part(text, b, b + AROUND))


def _state(a: dict, kind: str, item: bool) -> str:
    v = a.get("AXValue")
    if kind == "checkbox":
        return "[x]" if v == 1 else "[ ]"
    if kind in ("tab", "radio") and v in (1, True) or (item or kind in ("tab", "tree")) and a.get("AXSelected"):
        return "[selected]"
    return ""


def _shown_value(a: dict, kind: str, room: int = NAME_LIMIT) -> str | None:
    if kind not in ("edit", "combo", "slider", "spinner"):
        return None
    if a.get("AXSubrole") == "AXSecureTextField":
        return "•••"
    v = a.get("AXValue")
    return _clean(v if isinstance(v, str) else f"{v:g}" if isinstance(v, (int, float)) else "", room) or None


def _to_element(r: _Row, hwnd: int, popup: bool = False, zone: str = "", side: bool = False, long: bool = False) -> Element | None:
    kind = INTERACTIVE.get(r.ctype)
    if kind is None and not (r.ctype == TEXT_TYPE and r.name) or r.a.get("AXRole") == "AXWebArea":
        return None
    ident = _word(r.a.get("AXIdentifier"))
    name = _clean(_command(r.name, r.el) if r.ctype == 50011 else r.name, 400 if long or r.ctype == TEXT_TYPE else NAME_LIMIT) or ("" if kind in ("edit", "combo") else _clean(ident))
    if not name and kind not in ("edit", "combo"):
        return None
    document = r.ctype == DOCUMENT_TYPE
    ctype, kind = (50024, "tree") if side and r.item else (r.ctype, kind)
    if ctype == 50011:
        ctype = 50000                              # a menu's entry does the same whether it is clicked or invoked
    return Element(-1, kind or "text", name, r.rect, r.value if r.item else None if document else _shown_value(r.a, kind or "", 2000 if long else NAME_LIMIT), bool(r.a.get("AXFocused")),
                   _state(r.a, kind or "", r.item), r.el, zone, key=("ax", r.el), auto=_clean(ident), path=r.path, popup=popup, ctype=ctype,
                   hwnd=hwnd, frame=WEB if r.web else NATIVE, heading=r.a.get("AXRole") == "AXHeading")


def enter_thread() -> None:
    """(On Windows every thread that asks other programs what is in them has to say so first.)"""


hand: Any = None                                 # what types for us: a weak reference to the Input that was made last (mac/actions.py)


class Perception:
    hand: Any = None
    for_answers = False                          # it reads for a question: longer texts, of a document what can be seen, and nothing that the picture beside it does not show

    def __init__(self) -> None:
        self.hand = hand
        self.self_pid = os.getpid()
        self.last_target = 0
        self.whole_desktop = True
        self.events = Events()
        self._reader = None
        self._grab = None
        self._bars: dict[int, tuple[float, list[Element], int]] = {}
        self._boxes: dict[int, float] = {}         # boxes in which no button could be read yet, and since when
        self._blank: set[tuple[int, str]] = set()               # pages of which nothing is ever listed: a canvas, a drawn PDF
        self._cost: dict[int, float] = {}
        AX.AXUIElementSetMessagingTimeout(AX.AXUIElementCreateSystemWide(), 1.0)

    def close(self) -> None:
        self.events.close()
        if self._reader is not None:
            self._reader.close()
        if self._grab is not None:
            self._grab.close()
            self._grab = None

    # -- windows ----------------------------------------------------------------
    front = staticmethod(front_window)

    @staticmethod
    def title(hwnd: int) -> str:
        from . import private
        return private.title(hwnd) if hwnd else ""

    @staticmethod
    def together(a: int, b: int) -> bool:
        """Do these two windows belong to the same program?"""
        return bool(a and b) and window_pid(a) == window_pid(b)

    @staticmethod
    def exists(hwnd: int) -> bool:
        """Is it still open? A tab that another one has taken the place of is a window that is not drawn, and has not been closed."""
        if window_there(hwnd, seen=True):
            return True
        for _ in range(3):                         # (what was really closed answers for another moment)
            if hwnd not in _known or not _lives(_known[hwnd].el):
                return False
            time.sleep(0.015)
        return True

    def own(self, hwnd: int) -> bool:
        return bool(hwnd) and window_pid(hwnd) == self.self_pid

    _not_seen = False                              # last_target was never seen in front (see target_window)
    _waited = 0.0                                  # when it last waited for a window of ours to go (see window_at)

    def target_window(self) -> int:
        """The window in front, or the last one that was, while our own panel is."""
        hwnd = front_window()
        if hwnd and not self.own(hwnd):
            self.last_target, self._not_seen = hwnd, False
        elif hwnd and (self._not_seen or not self.last_target):              # we were opened and typed into at once: nothing was in front since
            self.last_target, self._not_seen = behind_us() or self.last_target, True
        return self.last_target

    def popups(self, hwnd: int) -> list[int]:
        """The menus that are open, the deepest first. Those of a panel for opening or saving another process draws."""
        from . import private
        pid = window_pid(hwnd) if hwnd else 0
        if pid == os.getpid():
            return []
        menus = [w for w in _drawn() if w["kCGWindowLayer"] == MENU_LAYER] if pid else []
        whose = [w for w in menus if w["kCGWindowOwnerPID"] == pid] or (menus if menus and private.is_panel(hwnd) and front_window() == hwnd else [])
        return [w["kCGWindowNumber"] for w in whose]

    _companions = popups
    is_tooltip = staticmethod(lambda hwnd: False)            # (they are drawn elsewhere, see MENU_LAYER)

    def reports(self, hwnd: int) -> bool:
        """Does it tell of everything that changes in it? What shows pages does not: something added there comes without a word."""
        return self.events.alive and hwnd in self.events.talks and window_class(hwnd) != BROWSER and window_pid(hwnd) not in _engines

    def cost(self, hwnd: int) -> float:
        """Seconds that a look takes. The Finder tells of all that changes in a folder, so its windows are not read before every key only because
        that goes quickly (see effects.CHEAP): it was a twentieth of a second each time, for nothing."""
        took = self._cost.get(hwnd, 0.05)
        return max(took, 0.04) if window_class(hwnd) == FOLDER and self.reports(hwnd) else took

    # -- a look -------------------------------------------------------------------
    def _read(self, hwnd: int, secs: float, whole: bool = False) -> _Reader:
        t0 = time.monotonic()
        reader = _Reader(t0 + secs, whole, 2000 if self.for_answers else NAME_LIMIT)
        el = element_of(hwnd)
        if hwnd < 0:                               # what lies on the desktop hangs directly on the Finder
            el = next((c for c in ask(el, "AXChildren", ()) if ask(c, "AXRole") == "AXScrollArea"), None) if el is not None else None
            reader.desktop = window_class(hwnd) == DESKTOP
        if el is None:
            reader.partial = hwnd > 0
            return reader
        reader.read(el, window_rect(hwnd))
        if window_class(hwnd) in (FOLDER, DESKTOP):
            reader.rows = [r for r in reader.rows if not (r.item and not system.is_sidebar(r.path) and _gone(r.el))]
        if not whole:
            self._cost[hwnd] = time.monotonic() - t0
        return reader

    def _told(self, hwnd: int, secs: float, whole: bool = False) -> tuple[_Reader, list[_Row]]:
        """What is in a window, and of that what may be told."""
        from . import private
        was = private.state(hwnd)                  # it may close or go to another folder while it is read
        reader = self._read(hwnd, secs, whole)
        told = private.tellable(hwnd, reader.rows, was, reader.partial)
        reader.partial |= told is None
        return reader, told or []

    def foreground(self) -> Snapshot:
        hwnd = self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        from . import private
        return Snapshot(hwnd, private.title(hwnd), process_name(window_pid(hwnd)), window_rect(hwnd), [], 0.0)

    def snapshot(self, hwnd: int | None = None, with_text: bool = True, taskbar: bool | None = None) -> Snapshot:
        """The window in front with its open menus. The menu bar is read when a name is not found without it, or when it is to
        be listed: every command in it can be used without opening the menu it is in."""
        from . import private
        t0 = time.perf_counter()
        hwnd = hwnd or self.target_window()
        if not hwnd:
            return Snapshot(0, "", "", (0, 0, 0, 0), [], 0.0)
        pid = window_pid(hwnd)
        if self.for_answers and (as_it_was := private._pictured(hwnd)) is None:
            return Snapshot(hwnd, "", "", (0, 0, 0, 0), [], 0.0)
        wake(pid)
        rows: list[Element] = []
        greyed: list[Element] = []
        documents: list[_Row] = []
        main, told = self._told(hwnd, 3.0)
        engine = _engines.get(pid) or ("chromium" if window_class(hwnd) == BROWSER else "")
        if engine in ("chromium", "electron") and not self._page_in(main):
            page = hwnd, window_title(hwnd)
            # Chrome lists its pages two seconds after it was told that somebody asks, and not before
            end = max(time.monotonic() + (0.0 if page in self._blank else 0.6), _woken.get(pid, 0.0) + (2.6 if engine == "chromium" else 1.0))
            while not self._page_in(main) and time.monotonic() < end:
                self.events.wait(self.events.seq, 0.05)
                main, told = self._told(hwnd, 3.0)
            if not self._page_in(main):
                self._blank = {*list(self._blank)[-50:], page}
        name = private.title(hwnd)
        if self.for_answers:
            if (shown := private.as_pictured(hwnd, main.rows, as_it_was, main.partial)) is None:
                return Snapshot(hwnd, "", "", (0, 0, 0, 0), [], 0.0)
            name, told = shown
        for h in (hwnd,) if self.for_answers else (*self.popups(hwnd), hwnd):        # (a menu is not in the picture)
            for r in told if h == hwnd else self._told(h, 0.9)[1]:
                if r.out or r.ctype == TEXT_TYPE and not with_text or _empty(r.rect):
                    continue
                e = _to_element(r, h, popup=h != hwnd, side=system.is_sidebar(r.path), long=self.for_answers)
                if e is None:
                    continue
                (greyed if r.a.get("AXEnabled") is False and e.kind != "text" else rows).append(e)
                if e.ctype == DOCUMENT_TYPE and h == hwnd:
                    documents.append(r)
        said = private.note(hwnd, main.rows, main.partial)
        if not self.for_answers and (box := self._name_box(hwnd)) is not None:
            if said:                               # (among results that are not shown it is one of them. That it is open has to be known)
                box.value = None
            rows.append(box)
        snap = Snapshot(hwnd, name, process_name(pid), window_rect(hwnd), targets.arrange(rows, self.for_answers), 0.0, partial=main.partial, disabled=greyed)
        if not self.for_answers:                   # (that one is no listing, and may be too late to go out at all)
            private.seen(e.name for e in snap.elements if e.listed)
        snap.writing, snap.view = self._writing(documents), self._in_sight(documents)
        snap.box = None if snap.writing or self.for_answers or main.partial else self._in_the_box(hwnd, told)
        if said:                                   # (it lies nowhere: else it would be what they point at)
            snap.elements.append(Element(len(snap.elements), "text", said, (*snap.rect[:2], *snap.rect[:2]), hwnd=hwnd, frame=NATIVE))
        if self.whole_desktop and taskbar is not False and not self._being_filled(hwnd, (*rows, *greyed)):
            snap.more = lambda: self.menu_bar(pid, hwnd)
            if taskbar:
                snap.load_more()
        snap.took_ms = (time.perf_counter() - t0) * 1000
        return snap

    def _being_filled(self, hwnd: int, rows) -> bool:
        """A box is there a moment before its buttons are. What is not in it yet is not looked for in the menu bar either: "删除" was taken for
        "立即删除…" there, nothing was deleted, and it was said to be done."""
        if window_class(hwnd) != DIALOG or any(e.kind == "button" for e in rows):
            self._boxes.pop(hwnd, None)
            return False
        now = time.monotonic()
        self._boxes = {h: t for h, t in self._boxes.items() if now - t < 60}
        return now - self._boxes.setdefault(hwnd, now) < 1.0

    def _name_box(self, hwnd: int) -> Element | None:
        """The box in which a file or a new folder is being named. Between the icons it is a part of the file, which is listed as one
        thing: the model did not know that it was open, and pressed Return, which closed it."""
        from . import private
        if window_class(hwnd) != FOLDER or front_window() != hwnd or private.withheld(hwnd):
            return None
        try:
            el = self._focused()
            a = many(el) if el is not None else None
        except Silent:
            return None
        if not a or a.get("AXRole") != "AXTextField" or a.get("AXSubrole") == "AXSearchField" or _empty(_rect(a)):
            return None
        return Element(-1, "edit", NAME_BOX, _rect(a), _clean(_word(a.get("AXValue"))) or None, True, "", el, key=("ax", el), ctype=50004, hwnd=hwnd, frame=NATIVE)

    def _wakes(self, name: str, kind, stop=None) -> bool:
        """They have typed to us, so our bar has the keyboard, and the menus of the program they mean are grey for as long. Is this one of its commands?
        Then the program gets the keyboard back, and it is waited for until the command can be used."""
        hwnd = self.target_window()
        pid = window_pid(hwnd) if hwnd > 0 else 0
        if not pid or front_pid() != self.self_pid or not self.whole_desktop:
            return False

        def there(grey: bool) -> bool:
            rows = self.menu_bar(pid, hwnd, grey)
            return targets.resolve(Snapshot(hwnd, "", "", (0, 0, 0, 0), rows, 0.0), name, None, kind).ok
        if there(False) or not there(True):
            return False
        put(app_of(pid), "AXFrontmost", True)
        end = time.monotonic() + 3.0
        while time.monotonic() < end and not (stop is not None and stop()):
            if front_pid() == pid:
                self._bars.pop(pid, None)
                if there(False):
                    return True
            time.sleep(0.05)
        return False

    def menu_bar(self, pid: int, hwnd: int = 0, grey: bool = False) -> list[Element]:
        """Every command of the program, by the menu it is in, without what a menu lists of the user's: recent files, pages, windows. `grey`: also
        those that cannot be used now."""
        from . import private
        kept = None if grey else self._bars.get(pid)
        if kept and time.monotonic() - kept[0] < 1.0 and (kept[2] == hwnd or window_class(hwnd) != DIALOG):       # (a box that comes up greys most of it)
            return kept[1]
        out: list[Element] = []
        until = time.monotonic() + 1.0
        names = ("AXRole", "AXTitle", "AXEnabled", "AXChildren", "AXMenuItemMarkChar", "AXIdentifier")
        bar = ask(app_of(pid), "AXMenuBar")
        tops = [t for t in (ask(bar, "AXChildren", ()) if bar is not None else ())][1:]       # the first is the Apple menu: not the program's

        def into(el, path: tuple, rect: tuple) -> None:
            for menu in ask(el, "AXChildren", ()):
                for item in ask(menu, "AXChildren", ()):
                    if time.monotonic() > until:
                        return
                    a = many(item, names) or {}
                    name = _clean(_word(a.get("AXTitle")))
                    if not name or a.get("AXEnabled") is False and not grey or (private.lists_theirs(name) if a.get("AXChildren") else private.PLACES.fullmatch(name)):
                        continue
                    name = _command(name, item) or name
                    if a.get("AXChildren"):
                        into(item, (*path, name), rect)
                        continue
                    out.append(Element(-1, "menu", name, rect, state="[on]" if a.get("AXMenuItemMarkChar") == "✓" else "", raw=item, zone="taskbar",
                                       key=("ax", item), auto=_clean(_word(a.get("AXIdentifier"))), path=path, ctype=50000, hwnd=hwnd, frame=NATIVE))

        try:
            for top in tops:
                a = many(top, ("AXTitle", "AXPosition", "AXSize"))
                if a and not private.lists_theirs(_word(a.get("AXTitle"))):
                    into(top, (_word(a.get("AXTitle")),), _rect(a))
        except Silent:
            pass
        if front_pid() == pid and not grey:        # while our bar has the keyboard nearly all of it is grey, and a moment later it is not
            self._bars[pid] = time.monotonic(), out, hwnd
        return out

    @staticmethod
    def _page_in(reader: _Reader) -> bool:
        """Is there anything of the page yet, or only the browser around it?"""
        pages = [r for r in reader.rows if r.a.get("AXRole") == "AXWebArea"]
        if not pages:
            return False
        l, t, r_, b = max((p.rect for p in pages), key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))         # a side panel is a page too
        return (any(r.web and r.a.get("AXRole") != "AXWebArea" and l <= (r.rect[0] + r.rect[2]) / 2 < r_ and t <= (r.rect[1] + r.rect[3]) / 2 < b for r in reader.rows)
                or any(p.name in ("about:blank", "新标签页", "New Tab") for p in pages))

    def page_listed(self, hwnd: int) -> bool:
        return self._page_in(self._read(hwnd, 2.0))

    def prewarm(self, hwnd: int) -> None:
        if hwnd:
            wake(window_pid(hwnd))

    @staticmethod
    def _pieces(rows: list[_Row]) -> list[_Row]:
        """The parts that hold the text of a document: one, or in LibreOffice each paragraph that can be seen."""
        texts = [r for r in rows if not r.web and isinstance(r.a.get("AXValue"), str)]
        if len(texts) > 1 and _BY_PARAGRAPH.match(bundle_of(pid_of(texts[0].el))):         # (the boxes for the style and the font are such parts as well)
            return [r for r in texts if (up := ask(r.el, "AXParent")) is None or ask(up, "AXRole") != "AXComboBox"]
        return [r for r in texts if any(r is x for x in rows[:4])][:1]

    @staticmethod
    def _marked(pieces: list[_Row]) -> tuple[str, int, int]:
        """All of that text, and where in it the selection begins and ends (the caret, when nothing is selected), counted as the system does: in UTF-16."""
        whole, marks, at = "\n".join(r.a["AXValue"] for r in pieces), [], 0
        for r in pieces:
            size, got = _units(r.a["AXValue"]), ask(r.el, "AXSelectedTextRange")
            if got and 0 <= got[0] <= size and (got[1] or len(pieces) == 1 or ask(r.el, "AXFocused")):       # (a paragraph without the caret tells of a place far away)
                marks.append((at + got[0], at + min(size, got[0] + got[1])))
            at += size + 1
        return (whole, marks[0][0], marks[-1][1]) if marks else (whole, _units(whole), _units(whole))

    def _writing(self, rows: list[_Row]) -> tuple[str, str, str] | None:
        """What stands in the document of a window, around the caret."""
        if not (pieces := self._pieces(rows)):
            return None
        text, a, b = self._marked(pieces)
        el = pieces[0].el
        if system.keys_only(process_name(pid_of(el))):
            if self.for_answers and not ((seen := ask(el, "AXVisibleCharacterRange")) and seen[1]):
                return None
            if (seen := ask(el, "AXVisibleCharacterRange")) and seen[1]:
                # what was cleared away in Terminal or has scrolled by is still in its text: earlier commands, the name of the person. Only what can be seen is told
                text, a, b = _part(text, seen[0], seen[0] + seen[1]), a - seen[0], b - seen[0]
                if not 0 <= a <= _units(text):
                    a = b = _units(text)
        return _around(text, a, b)

    def _in_sight(self, rows: list[_Row]) -> tuple[str, str] | None:
        """What of that document can be seen, wherever the caret is, and what of that is selected."""
        if not (pieces := self._pieces(rows)):
            return None
        text, a, b = self._marked(pieces)
        at = ask(pieces[0].el, "AXVisibleCharacterRange") if len(pieces) == 1 else (0, _units(text))
        if not at or not at[1]:
            return None
        first, end = max(a, at[0]), min(b, at[0] + at[1])
        return _lines(_part(text, at[0], at[0] + at[1])), _lines(_part(text, first, min(end, first + 1000))) if b > a and end > first else ""

    def _in_the_box(self, hwnd: int, told: list[_Row]) -> tuple | None:
        """All that stands in the box they write in: before the caret, selected, after it (targets.Snapshot.box). Its line in the listing has only the
        beginning. `told`: the rows of the window that the model may have, for it has to be one of those, and private has a word in it."""
        from . import private
        on = ask(app_of(window_pid(hwnd)), "AXFocusedUIElement")       # (it says so also while our own bar has the keyboard)
        r = next((r for r in told if r.a.get("AXRole") in _BOXES and (r.a.get("AXFocused") or on is not None and r.el == on)), None)
        text = r.a.get("AXValue") if r is not None else None
        if not isinstance(text, str) or len(text) < NAME_LIMIT and "\n" not in text and not (ask(r.el, "AXSelectedTextRange") or (0, 0))[1] or not private.box_may_go(hwnd, r):
            return None
        at = ask(r.el, "AXSelectedTextRange")
        if not at or not 0 <= at[0] <= _units(text):
            return None, "", _lines(text)[:2 * AROUND]
        return _around(text, at[0], at[0] + at[1])

    def choose(self, words: str) -> tuple[str, str]:
        """Select these words in the text they write in, to be written over. ("ok", ""); ("missing", ""); ("several", how often); ("whole", all of the text with
        `{}` where they stand) when it can only be written anew as a whole; ("silent", "") when the program does not tell, or does not do it."""
        from . import private
        hwnd = self.target_window()
        parts = words.split()
        if not parts:
            return "missing", ""
        if hwnd <= 0 or private.withheld(hwnd) or private.asks(hwnd) or private.is_panel(hwnd) or system.keys_only(process_name(window_pid(hwnd))):
            return "silent", ""
        core = "(" + r"\s*".join(map(re.escape, parts)) + ")"
        looks = [re.compile(f"(?=({core}))")]                  # (also where one begins inside of another)
        # The new lines before and after them are meant as well: a whole line is taken out with its end, or an empty one is left. Where the text has none there (its last line) the words are taken as they are
        before, after = (words[:-len(words.lstrip())].count("\n"), words[len(words.rstrip()):].count("\n"))
        if before or after:
            looks.insert(0, re.compile("(?=(" + r"\n[^\S\n]*" * before + core + r"[^\S\n]*\n" * after + "))"))
        told = self._told(hwnd, 1.5)[1]
        on = ask(app_of(window_pid(hwnd)), "AXFocusedUIElement")
        box = next((r for r in told if r.a.get("AXRole") in _BOXES and (r.a.get("AXFocused") or on is not None and r.el == on)), None)
        pages = self._pieces([r for r in told if r.ctype == DOCUMENT_TYPE and not r.out])
        if box is not None and box not in pages and not private.box_may_go(hwnd, box):       # (what is not told in full is not written over either)
            return "silent", ""
        silent = True
        for group in ([box] if box is not None and box not in pages else [], pages):
            group = [r for r in group if isinstance(r.a.get("AXValue"), str) and r.a.get("AXSubrole") != "AXSecureTextField"]
            if not group:
                continue
            silent = False
            for look in looks:
                hits = [(r, m) for r in group for m in look.finditer(r.a["AXValue"])]
                across = len(look.findall("\n".join(r.a["AXValue"] for r in group)))
                if not hits and look is not looks[-1]:
                    continue
                if max(len(hits), across) > 1:
                    return "several", str(max(len(hits), across))
                if hits:
                    r, m = hits[0]
                    got = self._choose(r, m.start(1), m[1])
                    return self._choose(r, m.start(2), m[2]) if got[0] == "silent" and m[2] != m[1] else got       # (a page may not count the new line)
                if across:                         # from one paragraph into the next, and each can only be selected by itself
                    return "silent", ""
        return "silent" if silent else "missing", ""

    @staticmethod
    def _choose(r: _Row, i: int, words: str) -> tuple[str, str]:
        el, text = r.el, r.a["AXValue"]
        if not (can_put(el, "AXValue") or can_put(el, "AXSelectedText")):
            return "silent", ""
        was, n = ask(el, "AXSelectedTextRange"), _units(words)
        mark = lambda a, n: AX.AXUIElementSetAttributeValue(el, "AXSelectedTextRange", AX.AXValueCreate(AX.kAXValueCFRangeType, (a, n)))  # noqa: E731
        if can_put(el, "AXSelectedTextRange"):
            if not ask(el, "AXFocused"):
                put(el, "AXFocused", True)
            # (in a page a new line between two blocks is in the text and is not counted)
            for a in dict.fromkeys((_units(text[:i]), _units(text[:i].replace("\n", "")))):
                mark(a, n)
                end = time.monotonic() + 0.4
                while time.monotonic() < end:
                    got = ask(el, "AXSelectedTextRange")
                    if got and tuple(got) == (a, n) and ask(el, "AXSelectedText") == words and ask(el, "AXFocused"):
                        return "ok", ""
                    time.sleep(0.02)
            if was and was[0] <= _units(text):
                mark(*was)
        if r.a.get("AXRole") == "AXTextArea":      # (all of it may be more than this, and what is bold in it would be lost)
            return "silent", ""
        return "whole", text[:i].replace("{", "{{").replace("}", "}}") + "{}" + text[i + len(words):].replace("{", "{{").replace("}", "}}")

    def hidden(self, name: str, hwnd: int = 0) -> list[Element]:
        """Controls with this name that are scrolled out of view."""
        hwnd = hwnd or self.target_window()
        want = targets.fold(name)
        found = [_to_element(r, hwnd) for r in self._told(hwnd, 1.0, whole=True)[1] if r.out and want in targets.fold(r.name)] if hwnd else []
        return [e for e in found if e is not None and e.kind != "text"]

    def below_the_fold(self, hwnd: int, limit: int = 140) -> list[str]:
        out: dict[str, None] = {}
        for r in self._told(hwnd, 3.0, whole=True)[1] if hwnd else ():
            e = _to_element(r, hwnd) if r.out else None
            if e is None or e.value == "•••":
                continue
            line = (f"{e.name}: {e.value}" if e.value and e.name else e.name or e.value or "")[:110]
            if len(line) > 1:
                out.setdefault(line)
            if len(out) >= limit:
                break
        return list(out)

    def says(self, hwnd: int) -> str:
        """All words in a box that asks something, also where the model is not told of them: to know what its buttons do, and only for that."""
        words = [window_title(hwnd), *(w for r in self._read(hwnd, 1.0).rows for w in dict.fromkeys((r.name, _word(r.a.get("AXValue")))) if w)]
        return " ".join(filter(None, words))[:1500]

    def selected(self, hwnd: int) -> list[str]:
        """The files that are selected, also where the model is not told of them and where they are out of view: for a question to the person,
        and only for that."""
        got = self.chosen(hwnd)
        return got[0] if got else self._called([r.el for r in self._read(hwnd, 1.0).rows if r.item and r.a.get("AXSelected") and r.name and not system.is_sidebar(r.path)], hwnd, 2.0, "…")

    @classmethod
    def chosen(cls, hwnd: int, most: int = 100_000, secs: float = 2.0) -> tuple[list[str], int] | None:
        """The same, of a great many the first, with how many there are. Of icons a window has only those in view: then the open menu or the box says the number, else the
        Finder is asked, and when it does not answer it is `AtLeast` as many. None: there is no list of files."""
        from . import private
        lists = cls._lists(hwnd)
        if not lists:
            return None
        some = [s for n, a in lists if (s := a.get("AXSelectedRows") or a.get("AXSelectedChildren"))]
        seen = len(some[-1]) if some else 0
        names = cls._called(some[-1][:most], hwnd, secs, "…") if some else []         # (in columns the last one: in those before it the folder is selected that was gone into)
        if cls._in_view(lists):
            return names, seen
        said = None
        if (box := front_window()) != hwnd and window_class(box) == DIALOG:
            count = _number(element_of(box), ("AXStaticText",))
        elif open_ := [w for w in _drawn() if w["kCGWindowLayer"] == MENU_LAYER]:
            count = next((n for w in open_ if (n := _number(_menu_at(w), ("AXMenuItem",)))), None)
        else:
            said = private.chosen(hwnd)
            count = None if said is None else len(said)
        if count is None or count < seen:          # (it says less than can be seen: that is about something else)
            return names, AtLeast(seen) if seen else 0
        rest = [n for n in said or () if n not in names and os.path.splitext(n)[0] not in names] if count > seen else []
        names = (names + rest)[:min(count, most)]
        unread = min(count, most) - len(names) if most > 3 or names and count <= 3 else 0          # (a question says the number itself where it is more than three)
        return names + ["…"] * unread, count

    def listed(self, hwnd: int) -> list[str]:
        """All that lies in this window of the Finder, by the same names, in view or not. Only to know whether to ask the person, never for
        the model. The disk is asked where it can be, and else the Finder for what the window does not have."""
        from . import folders, private
        lists = self._lists(hwnd)
        with_some = [i for i, (n, a) in enumerate(lists) if a.get("AXSelectedRows") or a.get("AXSelectedChildren")]
        at, there = folders.place(hwnd), None
        rows = []
        if lists:
            el, a = lists[with_some[-1] if with_some else -1]
            rows = ask(el, "AXVisibleRows" if at else "AXRows") or a.get("AXChildren") or ()
            rows = [k for r in rows for k in (ask(r, "AXChildren", ()) if ask(r, "AXSubrole") == "AXSectionList" else (r,))]
        rows = rows or [r.el for r in self._read(hwnd, 1.0, whole=True).rows if r.item and r.name and not system.is_sidebar(r.path)]
        shown = self._called(rows, hwnd, 1.0, "…")
        if at:                                     # (the window says / where the disk says :)
            there = [n.replace(":", "/") for n in folders.names(at) or ()]
        elif lists and ("…" in shown or not self._in_view(lists)) and not menus() and front_window() == hwnd:
            there = private.lying(hwnd)
        shown = [n for n in shown if n != "…"]
        return shown + [n for n in sorted(there or ()) if n not in shown and os.path.splitext(n)[0] not in shown]         # (the window leaves out an ending that is to be hidden)

    @staticmethod
    def _in_view(lists: list[tuple[Any, dict]]) -> bool:
        """Does the window have all of them? Of a list and of columns always; of icons when they need no more room than there is."""
        for el, a in lists:
            if a.get("AXSubrole") == "AXCollectionList":
                full, area = ask(el, "AXFrame"), ask(el, "AXParent")
                room = ask(area, "AXFrame") if area is not None else None
                if not full or not room or full[2] > room[2] + 1 or full[3] > room[3] + 1:
                    return False
        return True

    @staticmethod
    def _lists(hwnd: int) -> list[tuple[Any, dict]]:
        """The lists of files in a window of the Finder, from left to right, without the one at its side."""
        found, todo = [], [(element_of(hwnd), 0)]
        while todo:
            el, deep = todo.pop()
            a = (many(el, ("AXRole", "AXSubrole", "AXDescription", "AXChildren", "AXSelectedRows", "AXSelectedChildren")) or {}) if el is not None else {}
            if system.is_sidebar((_word(a.get("AXDescription")),)):
                continue
            if a.get("AXRole") in _LISTS or a.get("AXRole") == "AXList":
                found.append((el, a))
            elif deep < 9:
                todo += [(k, deep + 1) for k in reversed(a.get("AXChildren") or ())]
        return found

    @staticmethod
    def _called(els, hwnd: int, secs: float, unread: str = "") -> list[str]:
        """What the Finder calls these. When it takes too long, `unread` stands for each of the rest."""
        def file(el, deep: int = 3):
            a = many(el, ("AXFilename", "AXChildren")) or {}
            name = _word(a.get("AXFilename"))
            return (name, el) if name else next((f for k in (a.get("AXChildren") or ())[:3] if (f := file(k, deep - 1))), None) if deep else None
        names, end = [], time.monotonic() + secs
        for el in els:
            if time.monotonic() > end:
                names += [unread] if unread else []
            elif f := file(el):
                names.append(f[0] + ".app" if not f[0].endswith(".app") and _is_program(f[1], f[0], hwnd) else f[0])
        return names

    # -- the control that has the keyboard ------------------------------------------
    @staticmethod
    def _focused():
        pid = front_pid()
        return ask(app_of(pid), "AXFocusedUIElement") if pid and pid != os.getpid() else None

    def focus(self) -> Probe | None:
        el = self._focused()
        return self._probe(el, place=False) if el is not None else None

    def focused_name(self) -> str:
        p = self.focus()
        return p.name if p is not None else ""

    def focused_value(self) -> str:
        p = self.focus()
        return (p.value or "") if p is not None else ""

    def all_selected(self) -> bool | None:
        """Is all that stands in the box with the keyboard selected? None: it does not say."""
        el = self._focused()
        a = (many(el, ("AXValue", "AXSelectedTextRange")) or {}) if el is not None else {}
        value, at = a.get("AXValue"), a.get("AXSelectedTextRange")
        if not isinstance(value, str) or not at:
            return None
        return tuple(at) == (0, len(value.encode("utf-16-le")) // 2)

    def focused_type(self) -> int:
        p = self.focus()
        return p.ctype if p is not None else 0

    def focus_rect(self) -> tuple[int, int, int, int] | None:
        p = self.focus()
        return p.rect if p is not None and not _empty(p.rect) else None

    # Excel and its cells: not here
    sheet = staticmethod(lambda cell: None)
    seat = staticmethod(lambda: (0, 0))
    cell_editor = staticmethod(lambda: 0)

    def saved(self, hwnd: int) -> bool | None:
        """Is what is in this window in its file? A document that has none says nothing."""
        el = element_of(hwnd) if hwnd > 0 else None
        if el is None:
            return None
        button = ask(el, "AXCloseButton")
        edited = ask(button, "AXEdited") if button is not None else None
        return None if edited is None or not ask(el, "AXDocument") else not edited

    def native_edit(self) -> tuple[Any, bool] | None:
        """The text box with the keyboard, when it is one of the system's own and takes text as a message: itself, and whether
        it holds several lines."""
        el = self._focused()
        if el is None:
            return None
        try:
            a = many(el, ("AXRole", "AXSubrole"))
        except Silent:                             # it goes in as keys
            return None
        if not a or a.get("AXRole") not in ("AXTextField", "AXTextArea", "AXComboBox") or a.get("AXSubrole") == "AXSecureTextField":
            return None
        # (an address that was put into Chrome's box stands there, and Return does not go to it: it has to be typed)
        if system.keys_only(process_name(pid_of(el))) or system.is_chromium(bundle_of(pid_of(el))) or self._on_a_page(el) or not can_put(el, "AXSelectedText"):
            return None
        return el, a["AXRole"] == "AXTextArea"

    @staticmethod
    def _on_a_page(el) -> bool:
        for _ in range(40):
            if el is None or (role := ask(el, "AXRole")) in ("AXWindow", "AXSheet", "AXApplication"):
                return False
            if role == "AXWebArea":
                return True
            el = ask(el, "AXParent")
        return False

    def insert(self, el, text: str) -> bool | None:
        """At the caret and in place of the selection. A document does not know that it was changed when all of it is put there: a new one was
        closed without a question, and the text was gone (TextEdit, macOS 26). So its last letter or stop, or the last that has a letter before it, comes from the keyboard. Not all of it: typed
        quotes and dashes are made into others. And no Return, which sends in a chat."""
        text, put_in = text.replace("\r\n", "\n"), lambda s: put(el, "AXSelectedText", s)
        hand = self.hand() if self.hand else None
        # (a quote right before it is made into another as well. What is put there after it is a second step for ⌘Z, so it is as far back as can be)
        i = next((i for i in range(len(text) - 1, -1, -1) if (text[i].isalnum() or i and text[i] in "。，！？；：、）》.!?,;:)") and (not i or text[i - 1].isalnum() or text[i - 1].isspace())), -1)
        if hand is None or i < 0 or ask(el, "AXRole") != "AXTextArea":
            return put_in(text)
        if i and (took := put_in(text[:i])) is not True:
            return took
        caret = lambda: tuple(ask(el, "AXSelectedTextRange") or ())  # noqa: E731
        was = caret()
        if not hand.text(text[i]):                 # (another window has come to the front)
            return put_in(text[i:])
        end = time.monotonic() + 0.5
        while caret() == was and time.monotonic() < end:
            time.sleep(0.004)
        return put_in(text[i + 1:]) if text[i + 1:] else True

    def text_before_caret(self, n: int) -> str | None:
        ours = hand() if hand is not None else None
        if ours is not None and (left := ours.last_inject + 0.1 - time.monotonic()) > 0:
            time.sleep(left)                       # a program answers questions beside its keys: "to the end" was still on its way, and the old place was told
        el = self._focused()
        at = ask(el, "AXSelectedTextRange") if el is not None else None
        if not at:
            return None
        begin = max(0, at[0] - n)
        if at[0] == begin:
            return ""
        what = AX.AXValueCreate(AX.kAXValueCFRangeType, (begin, at[0] - begin))
        err, got = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXStringForRange", what, None)
        return got if err == 0 and isinstance(got, str) else None

    # -- waiting ------------------------------------------------------------------------
    def wait_for(self, name: str, kind=None, within: str | None = None, timeout: float = 6.0, stop=None,
                 base: Snapshot | None = None, number: int | None = None, hwnd: int | None = None, **more) -> Match:
        """Look at whatever is in front until exactly one thing with this name can be pressed (see targets.wait_for)."""
        seq = 0

        def look() -> Snapshot:
            nonlocal seq
            seq = self.events.seq
            return self.snapshot(hwnd)

        def pause(secs: float) -> None:
            if self.events.wait(seq, secs, stop):
                time.sleep(0.01)                  # changes come in bursts: let this one get through

        def live(e: Element) -> tuple | None:
            if e.raw is None:
                return e.rect
            p = self.probe(e)
            return p.rect if p is not None and p.alive and p.enabled and not p.offscreen and targets.same_name(e.name, p.name or p.auto) else None

        more.setdefault("poll", 0.1)
        find = lambda: targets.wait_for(look, name, number=number, kind=kind, within=within, timeout=timeout, stop=stop, base=base, live=live, pause=pause,  # noqa: E731
                                        idle=lambda: self.events.idle(hwnd or self.last_target), hidden=lambda n: self.hidden(n, hwnd or 0), **more)
        m = find()
        return find() if m.why == "missing" and name and not within and hwnd is None and self._wakes(name, kind, stop) else m

    def settle(self, hwnd: int | None = None, still: float = 0.12, cap: float = 1.5, stop=None) -> str:
        """Until the window in front has stopped changing. Not every program tells of everything, so it is looked at as well."""
        hwnd = hwnd or self.target_window()
        if hwnd:
            wake(window_pid(hwnd))                 # so that the time it takes runs while it settles
        end, prev = time.monotonic() + cap, None
        while True:
            now = (front_window(), window_title(hwnd), tuple(self.popups(hwnd)), [(r.ctype, r.name, r.rect) for r in self._read(hwnd, max(0.3, cap)).rows])
            if now == prev:
                return "quiet"
            prev, seq = now, self.events.seq
            left = min(still, end - time.monotonic())
            if left <= 0:
                return "cap"
            while left > 0 and self.events.wait(seq, left, stop):
                seq, left = self.events.seq, min(still, end - time.monotonic())
            if stop is not None and stop():
                return "stopped"

    # -- pictures -------------------------------------------------------------------------
    def _camera(self):
        import mss
        if self._grab is None:
            self._grab = mss.MSS()
        return self._grab

    def screenshot(self, hwnd: int, max_edge: int = 1280, jpeg: bool = False) -> dict | None:
        return grab_frame(None, hwnd, max_edge, jpeg) if hwnd > 0 else None

    def shot(self, hwnd: int):
        """What a window looks like, for `appeared`: its pixels. None when it cannot be seen."""
        import numpy as np
        l, t, r, b = window_rect(hwnd)
        whole = self._camera().monitors[0]
        l, t = max(l, whole["left"]), max(t, whole["top"])
        r, b = min(r, whole["left"] + whole["width"]), min(b, whole["top"] + whole["height"])
        if r - l < 8 or b - t < 8:
            return None
        try:
            got = self._camera().grab({"left": l, "top": t, "width": r - l, "height": b - t})
        except Exception:  # noqa: BLE001 - a monitor that has gone, no permission
            return None
        return hwnd, np.frombuffer(got.raw, np.uint8).reshape(got.height, got.width, 4)

    def glimpse(self, hwnd: int, but: tuple | None = None) -> int:
        """What a window looks like, as a number that is only good for comparing. `but`: a part that is left out."""
        got = self.shot(hwnd)
        if got is None:
            return 0
        pixels = got[1]
        if but:
            l, t = window_rect(hwnd)[:2]
            pixels = pixels.copy()
            pixels[max(0, but[1] - t):max(0, but[3] - t), max(0, but[0] - l):max(0, but[2] - l)] = 0
        return hash(pixels.tobytes())

    def appeared(self, shot, text: str) -> bool:
        """Can `text` be read where the window has changed since `shot`, and could it not be read there before?"""
        want = _bare(text)
        now = self.shot(shot[0]) if shot is not None and want else None
        if now is None or now[1].shape != shot[1].shape:
            return False
        shows = lambda picture, s: any(_reads(want, _bare(t)) for t in self._ocr().readings(picture[s[1]:s[3], s[0]:s[2]]))  # noqa: E731
        try:
            return any(shows(now[1], s) and not shows(shot[1], s) for s in changed_spots(shot[1], now[1])[:8])
        except Exception:  # noqa: BLE001 - then it is not known
            return False

    def scroll_point(self, hwnd: int) -> tuple[int, int]:
        """Where to put the wheel: the middle of the largest thing that scrolls, else the middle of the window."""
        l, t, r, b = window_rect(hwnd)
        best, size = ((l + r) // 2, (t + b) // 2), 0
        for row in self._read(hwnd, 0.8).rows:
            if row.a.get("AXRole") in ("AXScrollArea", "AXWebArea"):
                x0, y0, x1, y1 = _within(row.rect, (l, t, r, b))
                if (area := max(0, x1 - x0) * max(0, y1 - y0)) > size:
                    best, size = ((x0 + x1) // 2, (y0 + y1) // 2), area
        return best

    def _ocr(self):
        if self._reader is None:
            from .screen_ocr import ScreenReader
            self._reader = ScreenReader()
        return self._reader

    def add_screen_text(self, snap: Snapshot, limit: int = 90, region: tuple[int, int, int, int] | None = None) -> int:
        """Append what can be read in the picture of the window to the snapshot, as text that can be clicked. Never of the whole screen."""
        from . import private
        if snap.screen_read:
            return 0
        snap.load_more()
        try:
            got = private.picture(snap.hwnd)
            if got is None:
                return 0
            hits = self._ocr().in_picture(*got)
        except Exception as e:  # noqa: BLE001 - no permission, ...
            snap.screen_error = str(e) or type(e).__name__
            return 0
        snap.screen_read, snap.screen_error = True, ""
        covered = [e.rect for e in snap.elements if e.kind != "text" and e.zone != "taskbar"]
        names = {_norm(e.name) for e in snap.elements}
        # (our own are left out: the picture is of that window alone, and most of what we draw is empty. A click asks what is in its way)
        shown = [(w["kCGWindowOwnerPID"], w["kCGWindowNumber"], _box(w)) for w in _drawn() if w["kCGWindowLayer"] in (0, MENU_LAYER) and w["kCGWindowOwnerPID"] != self.self_pid]
        fl, ft, fr, fb = snap.rect
        ours = {snap.hwnd}
        middle = lambda r: ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)  # noqa: E731
        inside = lambda p, r: r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3]  # noqa: E731
        added = 0
        for hit in sorted(hits, key=lambda h: (not inside(middle(h.rect), (fl, ft, fr, fb)), h.rect[1] // 14, h.rect[0])):
            n, at = _norm(hit.text), middle(hit.rect)
            _, over = next(((p, w) for p, w, r in shown if inside(at, r)), (0, 0))
            if not n or len(n) == 1 and n.isascii() or ours and over not in ours or n in names and any(inside(at, r) for r in covered):
                continue
            snap.elements.append(Element(len(snap.elements), "text", _clean(hit.text), hit.rect, zone="screen", hwnd=over))
            added += 1
            if added >= limit:
                break
        return added

    def _text_still_there(self, e: Element) -> bool:
        l, t, r, b = e.rect
        for mx, my in ((max(12, b - t),) * 2, (400, 120)):
            try:
                hits = self._ocr().read((l - mx, t - my, r + mx, b + my))
            except Exception:  # noqa: BLE001
                return False
            for hit in hits:
                cx, cy = (hit.rect[0] + hit.rect[2]) // 2, (hit.rect[1] + hit.rect[3]) // 2
                if l - 6 <= cx <= r + 6 and t - 6 <= cy <= b + 6 and targets.reads_like(e.name, hit.text):
                    e.rect = hit.rect
                    return True
        return False

    # -- one control right now ---------------------------------------------------------------
    def _probe(self, el, place: bool = True, seen_as: Element | None = None) -> Probe | None:
        with objc.autorelease_pool():              # (asked fifty times a second, of a text that may be long)
            return self._probed(el, place, seen_as)

    def _probed(self, el, place: bool, seen_as: Element | None) -> Probe | None:
        """`place`: also whether it can be seen. `seen_as`: how it was listed, for what a name is put together from."""
        try:
            a = many(el)
            if a is None or not a.get("AXRole"):
                return Probe(alive=False, enabled=False)
            role, sub = a["AXRole"], a.get("AXSubrole") or ""
            rect, web, clip = _rect(a), role == "AXWebArea", None
            up, inside = el, role
            for _ in range(40):                    # what it sits in: whether that is a page, and what of it can be seen
                up = get(up, "AXParent")
                if up is None:
                    break
                b = many(up, ("AXRole", "AXPosition", "AXSize")) or {}
                inside = b.get("AXRole") or ""
                web = web or inside == "AXWebArea"
                if inside in ("AXScrollArea", "AXWebArea", "AXWindow", "AXSheet") and place:
                    clip = _rect(b) if clip is None else _within(clip, _rect(b))
                if inside in ("AXWindow", "AXSheet", "AXApplication"):
                    break
            can = actions(el)
        except Silent:
            return None
        ctype, value, selected, toggle, expanded = _type(a, web), a.get("AXValue"), a.get("AXSelected"), None, None
        name = _clean(_command(_name(a, role), el) if role == "AXMenuItem" else _name(a, role))
        if ctype == 50036 and process_name(pid_of(el)).lower() == "numbers.exe":
            ctype = 50028                          # cells to write in: Delete empties one, and takes away no row
        offers = set()
        bar = seen_as is not None and seen_as.zone == "taskbar"
        # (what a pop-up button offers is told of under its window and drawn in one of its own, over it: that has to be known, see effects.OPTIONS)
        if bar or ctype == 50011 and (seen_as is None or seen_as.popup or window_class(seen_as.hwnd) == MENU):
            ctype = 50000
        if seen_as is not None:                    # a row goes by the words in it
            name = NAME_BOX if seen_as.name == NAME_BOX and seen_as.kind == "edit" and not name else name
            if role == "AXRow" or seen_as.ctype in (50007, 50024):
                now = _Reader(time.monotonic() + 0.3).read(el, (-99999, -99999, 99999, 99999))[:1] if role == "AXRow" else []
                name, ctype = (_clean(now[0].name) if now else "" if role == "AXRow" else name), seen_as.ctype
            if bar:
                rect, clip = seen_as.rect, None
        if "AXPress" in can and role not in ("AXPopUpButton", "AXMenuButton", "AXComboBox"):
            offers.add("invoke")
        if ctype == 50002 and isinstance(value, (int, float)):
            toggle = int(value)
            offers.add("toggle")
        if ctype in (50013, 50019):
            selected = bool(value) if isinstance(value, (int, float)) else bool(selected)
            offers.add("select")
        elif ctype in (50007, 50024) and selected is not None:
            offers.add("select")
        # (on macOS 26 every command of the menu bar says that it is not expanded, as if there were something to expand. Its menu is closed: it has to be pressed)
        if role == "AXDisclosureTriangle" or a.get("AXExpanded") is not None and not bar:
            expanded = int(bool(value if role == "AXDisclosureTriangle" else a["AXExpanded"]))
            offers.add("expand")
        readonly, text = False, None
        password = sub == "AXSecureTextField"
        if ctype in (50003, 50004, DOCUMENT_TYPE) and role != "AXWebArea" and not password:
            text = value if isinstance(value, str) else None if value is None and ctype == DOCUMENT_TYPE else str(value or "")
            readonly = role == "AXPopUpButton" or not can_put(el, "AXValue")
            if ctype == DOCUMENT_TYPE and system.keys_only(process_name(pid_of(el))):
                text = None                        # all that ever scrolled through it
            elif not readonly:
                offers.add("value")
        elif role == "AXWebArea":
            try:
                readonly = not _being_written(el)
            except Silent:
                readonly = True
        elif ctype in (50015, 50016) and isinstance(value, (int, float)):
            text = f"{value:g}"
            offers.add("range")
        if "AXScrollToVisible" in can:
            offers.add("reveal")
        hangs = seen_as is not None and seen_as.popup           # it is drawn in a window of its own, over the edge of the one it was opened from
        out = place and not bar and (_empty(rect) or not hangs and clip is not None and _empty(_within(rect, clip)))
        return Probe(True, name, _clean(_word(a.get("AXIdentifier"))), rect, a.get("AXEnabled") is not False, out, bool(a.get("AXFocused")), password, ctype,
                     WEB if web else NATIVE, ("ax", el), frozenset(offers), text, readonly, toggle, None if selected is None else bool(selected), expanded, el)

    def probe(self, e: Element, secs: float = 1.0) -> Probe | None:
        return None if e.raw is None else self._probe(e.raw, seen_as=e)

    def draws_itself(self, hwnd: int = 0) -> bool:
        """Is it a window that tells nothing of what it shows, so that it is not asked again for a while? Here every window is asked: the answer comes at once."""
        return False

    def still_there(self, e: Element) -> bool:
        if e.raw is None:
            return e.zone == "screen" and self._text_still_there(e)
        p = self.probe(e)
        if p is None or not p.alive or not p.enabled or p.offscreen or _empty(p.rect):
            return False
        if e.name and not targets.same_name(e.name, p.name or p.auto):
            return False
        e.rect = p.rect
        return True

    def do(self, e: Element, what: str, arg=None, secs: float = 1.5) -> bool | None:
        """Use a control without the mouse. False: it refused. None: no answer in time (a button that opens a dialog may only
        answer when that is closed again)."""
        self.events.poke()
        el = e.raw
        if e.kind == "menu" and e.zone == "taskbar" and e.hwnd < 0:
            self._out_from_behind_us(-e.hwnd)
        AX.AXUIElementSetMessagingTimeout(el, secs)
        press = lambda name="AXPress": {0: True, _NO_ANSWER: None}.get(AX.AXUIElementPerformAction(el, name), False)  # noqa: E731
        try:
            if what == "focus":
                return put(el, "AXFocused", True)
            if what == "value":
                return put(el, "AXValue", arg)
            if what == "range":
                return put(el, "AXValue", float(arg))
            if what == "reveal":
                return press("AXScrollToVisible")
            if what == "select" and e.ctype in (50007, 50024):
                return put(el, "AXSelected", True)
            if what in ("expand", "collapse") and can_put(el, "AXExpanded"):
                return put(el, "AXExpanded", what == "expand")
            return press()
        finally:
            AX.AXUIElementSetMessagingTimeout(el, 0.0)       # 0: what holds for everything

    @staticmethod
    def _out_from_behind_us(pid: int) -> None:
        """What a program without a window opens on a command of its menu bar was not seen while our own bar had the keyboard: what is looked at then
        is still the program without a window ("写一句" took five rounds). So that program gets the keyboard first. Only from us: another program that
        is being used keeps it, one that has a window stays where it is, and so does all of it while they are typing to us."""
        if front_pid() != os.getpid() or behind_us() != -pid:
            return
        end = time.monotonic() + 0.5
        while system.pressed_since(time.monotonic() - 0.4):              # (the Enter that sent the request is one too)
            if time.monotonic() > end:
                return
            time.sleep(0.02)
        if front_pid() != os.getpid():
            return
        from . import actions
        actions.Input._activate(pid)               # ("AXFrontmost" does nothing for one that has no window)
        end = time.monotonic() + 0.3
        while front_pid() != pid and time.monotonic() < end:
            time.sleep(0.01)

    # -- what is at a pixel -----------------------------------------------------------------------
    @staticmethod
    def _hit_window(x: int, y: int) -> tuple[int, int]:
        """The window server's number of the window a click here would reach, and whose it is. Windows that let clicks through, like
        our own pointer, are passed over."""
        from AppKit import NSApplication, NSScreen, NSWindow
        NSApplication.sharedApplication()          # without one it is always number 0. (Qt has made its own by then)
        high = NSScreen.screens()[0].frame().size.height
        n = NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_((float(x), high - float(y)), 0)
        info = _described(n)
        return (n, info["kCGWindowOwnerPID"]) if info else (0, 0)

    def _at(self, x: int, y: int):
        """The control there. The program is asked whose window it is: never ourselves (see front_window)."""
        pid = self._hit_window(x, y)[1]
        if not pid or pid == os.getpid():
            return None
        err, el = AX.AXUIElementCopyElementAtPosition(app_of(pid), float(x), float(y), None)
        return el if err == 0 else None

    def window_at(self, x: int, y: int) -> int:
        """The window that a click at this pixel would reach."""
        if menu := menu_at(x, y):
            return menu
        n, whose = self._hit_window(x, y)
        if whose == os.getpid() and time.monotonic() - self._waited > 1 and threading.current_thread() is not threading.main_thread():
            self._waited = time.monotonic()        # a question that has just been answered takes a moment to go, and what was asked about often lies under it
            while whose == os.getpid() and time.monotonic() - self._waited < 0.25:
                time.sleep(0.02)
                n, whose = self._hit_window(x, y)
        if whose == os.getpid():
            return -os.getpid()
        el = self._at(x, y)
        if el is None:                             # the program has no name for that spot, but the window server knows whose it is
            return n
        pid = pid_of(el)
        top = ask(el, "AXTopLevelUIElement") or ask(el, "AXWindow") or (el if ask(el, "AXRole") in ("AXWindow", "AXSheet") else None)
        return _remember(top, pid) if top is not None else -pid

    def hit(self, e: Element, x: int, y: int) -> tuple[str, str]:
        """What a click at this pixel would land on: ("yes", "") when it is the element or something in it; ("around", "") when
        the program only names what the element sits in; ("other", what) when something else is in the way; ("unknown", "")."""
        def look() -> tuple[str, str]:
            el = self._at(x, y)
            if el is None:
                return "unknown", ""
            cur = el
            for _ in range(30):
                if cur is None:
                    break
                if cur == e.raw:
                    return "yes", ""
                cur = ask(cur, "AXParent")
            cur = ask(e.raw, "AXParent")
            for _ in range(30):
                if cur is None:
                    break
                if cur == el:
                    return "around", ""
                cur = ask(cur, "AXParent")
            a = many(el) or {}
            r, ctype = _rect(a), _type(a, False)
            l, t, right, b = e.rect
            if pid_of(el) != pid_of(e.raw):
                return "other", f"a window of {system.app_name(process_name(pid_of(el))) or 'another program'}"
            if ctype not in INTERACTIVE and l - 2 <= r[0] and t - 2 <= r[1] and r[2] <= right + 2 and r[3] <= b + 2:
                return "around", ""               # its own label or picture, drawn on top of it as a neighbour
            return "other", f'{INTERACTIVE.get(ctype, "something")} "{_clean(_name(a, a.get("AXRole") or ""))}"'

        got: tuple[str, str] = ("unknown", "")
        for wait in (0.0, 0.02, 0.04):             # a browser may still answer for the point before
            time.sleep(wait)
            try:
                was, got = got, look()
            except Silent:
                return "unknown", ""
            if got[0] != "other" or got == was:
                break
        return got

    def fingerprint(self, hwnd: int | None = None) -> tuple:
        """Cheap signature of what is in front, used to wait for the screen to settle."""
        hwnd = hwnd or front_window()
        p = self.focus()
        return hwnd, window_title(hwnd), (p.ctype, p.name, *p.rect[:2]) if p is not None else ()


def grab_frame(grab, hwnd: int, max_edge: int, jpeg: bool) -> dict | None:
    """A picture for the model: of that window, or of the one in front, and never of more (see private.picture)."""
    import base64
    import io

    from PIL import Image

    from . import private
    if not hwnd:
        hwnd = worked_in()[1]
    try:
        got = private.picture(hwnd)
    except Silent:
        return None
    if got is None:
        return None
    pixels, (l, t, r, b) = got
    w, h = r - l, b - t
    img = Image.fromarray(pixels[..., 2::-1].copy(), "RGB")
    scale = min(1.0, max_edge / max(img.width, img.height))
    if scale < 1.0:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.Resampling.LANCZOS, reducing_gap=2.0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88) if jpeg else img.save(buf, "PNG")
    frame = {"window": hwnd, "b64": base64.b64encode(buf.getvalue()).decode(), "w": img.width, "h": img.height,
             "left": l, "top": t, "win_w": w, "win_h": h, "mime": "image/jpeg" if jpeg else "image/png"}
    if jpeg:
        at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        if l <= at.x < r and t <= at.y < b and Perception._hit_window(int(at.x), int(at.y))[0] == hwnd:         # (not on something that lies over it)
            frame["pointer"] = (int((at.x - l) * img.width / w), int((at.y - t) * img.height / h))
        frame["thumbnail"] = img.convert("L").resize((64, 36)).tobytes()
    return frame


