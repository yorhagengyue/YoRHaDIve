"""What the overlay asks of the system itself: the picture behind it, to be left out of screen copies, hotkeys that work in every
program. This is Windows'; the Mac's is mac/desk.py."""
from __future__ import annotations

import ctypes
import subprocess
from ctypes import wintypes

import numpy as np
from PySide6.QtCore import QAbstractNativeEventFilter

from .person import person

FONT = "Segoe UI"
TEXT_FONT = "Microsoft YaHei UI"   # for words meant to be read: clear Chinese at larger sizes
POINTS = 1.0                       # how much a size in points has to grow to look the same here
FFMPEG = "ffmpeg"
FILMS = "Videos"                   # the folder of the person's own for these
TRAY_OPENS_MENU = False            # does a plain click on our icon open its menu?
NO_WINDOW = subprocess.CREATE_NO_WINDOW

user32 = ctypes.WinDLL("user32")
gdi32 = ctypes.WinDLL("gdi32")
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.BitBlt.restype = wintypes.BOOL
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]


class _Grabber:
    """Copies a piece of the screen into memory. One bitmap per size is kept and reused."""

    def __init__(self) -> None:
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        self._bmps: dict[tuple[int, int], tuple[int, np.ndarray]] = {}

    def _bitmap(self, w: int, h: int) -> tuple[int, np.ndarray]:
        hit = self._bmps.get((w, h))
        if hit:
            return hit
        if len(self._bmps) > 24:                       # sizes come and go while a pane changes width
            for bmp, _ in self._bmps.values():
                gdi32.DeleteObject(bmp)
            self._bmps.clear()
        head = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(self.screen, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits.value:
            raise OSError("CreateDIBSection failed")
        view = np.ctypeslib.as_array((ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)).reshape(h, w, 4)
        self._bmps[(w, h)] = (bmp, view)
        return bmp, view

    def grab(self, x: int, y: int, w: int, h: int, layered: bool = False) -> np.ndarray:
        bmp, view = self._bitmap(w, h)
        old = gdi32.SelectObject(self.mem, bmp)
        ok = gdi32.BitBlt(self.mem, 0, 0, w, h, self.screen, x, y, SRCCOPY | (CAPTUREBLT if layered else 0))
        gdi32.SelectObject(self.mem, old)
        if not ok:
            raise OSError("BitBlt failed")
        return view.copy()


_grabber: _Grabber | None = None


def grab(x: int, y: int, w: int, h: int, layered: bool = False) -> np.ndarray:
    global _grabber
    if _grabber is None:
        _grabber = _Grabber()
    return _grabber.grab(x, y, w, h, layered)


def window_rect(widget) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(int(widget.winId()), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def leave_out(widget, out: bool) -> None:
    """Whether screen copies are to be without this window."""
    try:
        user32.SetWindowDisplayAffinity(wintypes.HWND(int(widget.winId())), 0x11 if out else 0)
    except (OSError, ctypes.ArgumentError):
        pass


def monitor_rect(x: int, y: int) -> tuple[int, int, int, int]:
    mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.rcMonitor
    return r.left, r.top, r.right, r.bottom


def per_point(screen) -> float:
    """How many of the units in which controls are measured go into one of Qt's."""
    return screen.devicePixelRatio()


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


# ---------------------------------------------------------------------------- a film of the screen
gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT, wintypes.HANDLE, wintypes.UINT]


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT)]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]


class Screen:
    """Copies the primary screen, made smaller, into `frame` again and again."""

    def __init__(self, sw: int, sh: int, ow: int, oh: int) -> None:
        self.sw, self.sh, self.ow, self.oh, self.k = sw, sh, ow, oh, ow / sw
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        head = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), ow, -oh, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        self.bmp = gdi32.CreateDIBSection(self.screen, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        self.old = gdi32.SelectObject(self.mem, self.bmp)
        gdi32.SetStretchBltMode(self.mem, 4)            # HALFTONE: averages, so small text stays readable
        gdi32.SetBrushOrgEx(self.mem, 0, 0, None)
        self.frame = np.ctypeslib.as_array((ctypes.c_ubyte * (ow * oh * 4)).from_address(bits.value)).reshape(oh, ow, 4)
        self.ci = _CURSORINFO()
        self.size = max(12, round(32 * sw / 3840 * 1.6 * self.k * 2))

    def copy(self) -> None:
        gdi32.StretchBlt(self.mem, 0, 0, self.ow, self.oh, self.screen, 0, 0, self.sw, self.sh, SRCCOPY)

    def pointer(self) -> None:
        ci = self.ci
        ci.cbSize = ctypes.sizeof(_CURSORINFO)
        if user32.GetCursorInfo(ctypes.byref(ci)) and ci.flags & 1:
            user32.DrawIconEx(self.mem, round(ci.ptScreenPos.x * self.k), round(ci.ptScreenPos.y * self.k), ci.hCursor, self.size, self.size, 0, None, 3)

    def close(self) -> None:
        gdi32.SelectObject(self.mem, self.old)
        gdi32.DeleteObject(self.bmp)
        gdi32.DeleteDC(self.mem)
        user32.ReleaseDC(None, self.screen)


# ---------------------------------------------------------------------------- keys and the pointer
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
WM_HOTKEY = 0x0312
MODS = {0x11: 0x2, 0x12: 0x1, 0x10: 0x4, 0x5B: 0x8}


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey) -> None:
        super().__init__()
        self.on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                person.pardon()                    # (one of ours: they do not want the keyboard for themselves)
                self.on_hotkey(int(msg.wParam))
                return True, 0
        return False, 0


class Hotkeys:
    """Keys that reach us whatever program is in front, and that program not."""

    def __init__(self, qt, on_hotkey) -> None:
        self.qt, self.filter = qt, HotkeyFilter(on_hotkey)
        self.alone: dict[int, int] = {}            # those that are one key and nothing held with it
        qt.installNativeEventFilter(self.filter)

    def put_on(self, ident: int, codes: list[int]) -> bool:
        mods = 0x4000  # no auto-repeat
        vk = 0
        for c in codes:
            if c in MODS:
                mods |= MODS[c]
            else:
                vk = c
        if not vk or not user32.RegisterHotKey(None, ident, mods, vk):
            return False
        if mods == 0x4000:
            self.alone[ident] = vk
            person.taken.add(vk)
        return True

    def take_off(self, ident: int) -> None:
        user32.UnregisterHotKey(None, ident)
        person.taken.discard(self.alone.pop(ident, 0))

    def close(self) -> None:
        self.qt.removeNativeEventFilter(self.filter)


_esc = [0, False]                                  # how many presses were told, and was the last thing told that it is down?


def esc_down() -> bool:
    """Is Escape down? Every press is told once, with an "up" after it, however late we ask: asked while something was being drawn, the key was up
    again, and of two Escapes one was not seen. The task was paused then and not stopped."""
    if person.works:
        _esc[1] = not _esc[1] and person.escapes > _esc[0]
        _esc[0] += _esc[1]
        return _esc[1]
    _esc[0] = person.escapes
    return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)


def nudge(dx: int, dy: int) -> None:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetCursorPos(pt.x + dx, pt.y + dy)


def ready() -> None:
    """Called once, when there is a QApplication and nothing on the screen yet."""


def opened_again(qt, show) -> None:
    """Call `show` when the program is opened while it runs. A second one says so itself here, see instance.request."""


def permissions(cfg) -> bool:
    """What the person has to allow in the system before anything works: nothing. False: it was told to end meanwhile."""
    return True


def microphone(go, refused) -> None:
    """Call `go` once we may listen, `refused` when the person has said no to that. Here the microphone itself says so."""
    go()
