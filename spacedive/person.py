"""The person's own hand on mouse and keyboard, told from ours.

Windows hands every program that asks for it what the devices report ("raw input"), with the mark that was put on what a program
sent itself. Asked for from the first task on, and never waited for by anything: the mouse of the person does not get slower. All that is
kept is when that was and in which program, never what they pressed.

To move the mouse is not to take over: they may look at something, point at it, or rest their hand. A click outside our own
windows is, and so is a key.
"""
from __future__ import annotations

import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes

from . import perception as P

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
MAGIC = 0x10CA1D1E                               # the mark on what we send (actions.MAGIC)
_MOUSE, _KEYBOARD, _HEAD = 0, 1, 24
_BUTTONS = 0x1 | 0x4 | 0x10 | 0x40 | 0x100       # one goes down. The wheel is none: it scrolls what lies under the pointer
_LET_GO = _BUTTONS << 1
_WHEELS = 0x400 | 0x800                           # up and down, to the left and right
_ALONE = {0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6),               # Shift, Ctrl, Alt and Windows do nothing by themselves,
          0x2C, *range(0xAD, 0xB4),                                       # nor to the work: a picture of the screen, the volume, the music;
          0x07, 0x0A, 0x0B, 0x0E, 0x0F, *range(0x3A, 0x41), 0x5E, *range(0x88, 0x90), *range(0x97, 0xA0), 0xB8, 0xB9,
          *range(0xC1, 0xDB), 0xE0, 0xE8, 0xFC, 0xFF}                     # and these are on no keyboard. Programs send them to come to the front
_WRITES = {0x08, 0x20, *range(0x30, 0x3A), *range(0x41, 0x5B), *range(0x60, 0x70), *range(0xBA, 0xC1), *range(0xDB, 0xDF), 0xE2}       # letters, digits, signs, the space and Backspace
# Of the Explorer, but one only goes to another window with them: the taskbar and what comes up over it, Alt+Tab, all windows side by side
_SWITCHES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "TaskListThumbnailWnd", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame",
             "TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow"}
_SINK, _REMOVE = 0x100, 0x1
_BEGIN, _END = 0x8001, 0x8002


class _Device(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD), ("target", wintypes.HWND)]


user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4,
                                   wintypes.HWND, wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID]
user32.GetRawInputBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
user32.GetRawInputBuffer.restype = ctypes.c_uint
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_Device), wintypes.UINT, wintypes.UINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]


def _ours(hwnd: int | None) -> bool:
    pid = wintypes.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value == os.getpid()


def _under_pointer() -> int:
    p = wintypes.POINT()
    return (user32.WindowFromPoint(p) or 0) if user32.GetCursorPos(ctypes.byref(p)) else 0


def _window_under_pointer_is_ours() -> bool:
    return _ours(_under_pointer())


def _window_in_front_is_ours() -> bool:
    return _ours(user32.GetForegroundWindow())


def _button_down() -> bool:
    return any(user32.GetAsyncKeyState(b) & 0x8000 for b in (1, 2, 4))


def undo_of(hwnd: int | None) -> int | str:
    """Whose Undo knows of what is done in this window: that of its program, by number, as a dialog is a part of it and Excel has one for all its
    windows. The folders and the desktop have one together, in however many processes they are. "": of nobody's. 0: it cannot be told."""
    top = hwnd and (user32.GetAncestor(wintypes.HWND(hwnd), 2) or hwnd)
    pid = P.window_pid(top) if top else 0
    if P.process_name(pid).lower() != "explorer.exe":
        return pid
    return "" if P.window_class(top) in _SWITCHES else "folders"


class Person:
    def __init__(self) -> None:
        self.last = 0.0                          # when they last pressed a key or a button of the mouse, not in our windows
        self.pressed: dict[int | str, float] = {}         # the same for each Undo that may know of it (undo_of)
        self._earlier, self._were, self._had = 0.0, {}, 0.0         # and both right before that, and when they had last written
        self._key = 0                            # which key that was, 0 for a button: held down it comes again and again, and is one press all the same
        self.moved = 0.0                         # when they last moved the mouse
        self.clicked = 0.0                       # when they last pressed a button of it, on whatever that was
        self.restless = False                    # their hand was waited for in this task and did not come to rest
        self.placed = 0.0                        # the same, if it was put to a place and not pushed: by a finger, a pen, somebody at the other end of a remote desktop
        self.turned: dict[int, float] = {}       # when they last turned the wheel over which window
        self.held = False                        # they have pressed a button, not on something of ours, and were not heard to let go of it
        self.works = False                       # is it heard at the moment?
        self.wrote = 0.0                         # when they last wrote something, a letter or a sign, not in our windows
        self.taken: set[int] = set()             # keys that mean something to us just now, whoever presses them (desk.Hotkeys)
        self.escapes = 0                         # how often they pressed Escape: whoever only looks now and then whether it is down misses a short press
        self._esc = (-9.0, True)                 # when it came last, and was it let go of since?
        self._pardoned = 0.0
        self._thread = 0
        self._up = threading.Event()

    def listen(self, on: bool = True) -> None:
        """From now on, or no longer."""
        self.restless = False
        if on and not self._thread:
            self._up.clear()
            threading.Thread(target=self._run, daemon=True, name="person").start()
            self._up.wait(1.0)
        if self._thread:
            user32.PostThreadMessageW(self._thread, _BEGIN if on else _END, 0, 0)

    def pardon(self, secs: float = 1.0) -> None:
        """They have just pressed one of our own keys: that is no taking over. What they did before it still counts."""
        now = time.monotonic()
        if now - self.last < 0.3:
            self.last, self.pressed, self.wrote = self._earlier, self._were, self._had
        self._pardoned = now + secs

    def holds(self) -> bool:
        """Do they keep a button of the mouse down, to drag something or to select? A click of ours would end that where we click."""
        return self.held and _button_down()

    # ------------------------------------------------------------------ on its own thread
    def _run(self) -> None:
        hwnd = user32.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)      # -3: a window for messages only
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)               # (from here on it has a queue)
        self._thread = kernel32.GetCurrentThreadId() if hwnd else 0
        self._up.set()
        buf = ctypes.create_string_buffer(64 * 256 + 8)
        at = (ctypes.addressof(buf) + 7) & ~7
        while hwnd:
            user32.MsgWaitForMultipleObjectsEx(0, None, 0xFFFFFFFF, 0x04FF, 0x4)       # anything new, or something that is there already
            for low, high in ((0, 0xFE), (0x100, 0xFFFF)):                   # (all but WM_INPUT: that stays for GetRawInputBuffer)
                while user32.PeekMessageW(ctypes.byref(msg), None, low, high, 1):
                    if msg.message in (_BEGIN, _END):
                        self._ask(hwnd, msg.message == _BEGIN)
                    else:
                        user32.DispatchMessageW(ctypes.byref(msg))
            while True:
                size = wintypes.UINT(64 * 256)
                n = user32.GetRawInputBuffer(at, ctypes.byref(size), _HEAD)
                if not n or n == 0xFFFFFFFF:
                    break
                self._read(ctypes.string_at(at, 64 * 256), n)
            time.sleep(0.01)                     # a mouse can report 8,000 times a second: a hundred looks at all of it are enough

    def _ask(self, hwnd: int, on: bool) -> None:
        flags, target = (_SINK, hwnd) if on else (_REMOVE, None)
        both = (_Device * 2)(_Device(1, 2, flags, target), _Device(1, 6, flags, target))
        if on and not self.works:                # (pressed before it was listened to)
            self.held = _button_down() and not _window_under_pointer_is_ours()
        self.works = bool(user32.RegisterRawInputDevices(both, 2, ctypes.sizeof(_Device))) and on

    def _read(self, raw: bytes, n: int) -> None:
        at = 0
        for _ in range(n):
            kind, size = struct.unpack_from("<II", raw, at)
            if kind == _MOUSE:
                flags, buttons, dx, dy, mark = struct.unpack_from("<H2xH6xiiI", raw, at + _HEAD)
                if mark != MAGIC:
                    self.heard_mouse(buttons, dx or dy, flags & 1)
            elif kind == _KEYBOARD:
                up, key, mark = struct.unpack_from("<2xH2xH4xI", raw, at + _HEAD)
                if mark != MAGIC and key == 0x1B:
                    self.heard_escape(up & 1)
                if mark != MAGIC and not up & 1:
                    self.heard_key(key)
            if size < _HEAD:
                return
            at += (size + 7) & ~7

    def heard_mouse(self, buttons: int, moved, to_a_place=0) -> None:
        if moved:
            self.moved = time.monotonic()
            self.placed = self.moved if to_a_place else 0.0
        if buttons & _WHEELS and (over := user32.GetAncestor(wintypes.HWND(_under_pointer()), 2)):      # 2: the whole window
            self.turned[over] = time.monotonic()
        if buttons & _LET_GO:
            if self.held and self.moved > self.last:       # what they dragged there is dropped
                self._note(undo_of(_under_pointer()))
            self.held = False
        if buttons & _BUTTONS:
            self.clicked = time.monotonic()
            if not _window_under_pointer_is_ours():
                self.held = True
                self._did(undo_of(_under_pointer()))

    def heard_escape(self, up) -> None:
        now, (when, let_go) = time.monotonic(), self._esc
        if not up and (let_go or now - when > 1):          # held down it comes again and again, and is one press
            self.escapes += 1
        self._esc = (when, True) if up else (now, False)

    def heard_key(self, key: int) -> None:
        if key not in _ALONE and time.monotonic() >= self._pardoned and not _window_in_front_is_ours():       # (they type a question into our bar)
            nothing = key == 0x1B or key == 0x09 and user32.GetAsyncKeyState(0x12) & 0x8000       # Escape, which twice is how they stop us, and Alt+Tab
            self._did("" if nothing else undo_of(user32.GetForegroundWindow()), key)
            held = lambda *keys: any(user32.GetAsyncKeyState(k) & 0x8000 for k in keys)  # noqa: E731
            if key in _WRITES and not (key == 0x20 and held(0x5B, 0x5C, 0x11)):          # (another input method. A copy counts: in Excel the Return after it pastes)
                self.wrote = self.last

    def _did(self, where: int | str, key: int = 0) -> None:
        now = time.monotonic()
        if key != self._key or now - self.last >= 0.3:
            self._earlier, self._were, self._had = self.last, dict(self.pressed), self.wrote
        self.last, self._key = now, key
        self._note(where)

    def _note(self, where: int | str) -> None:
        self.pressed[where] = time.monotonic()
        if len(self.pressed) > 50:               # what is forgotten is no longer known: it may have been anywhere
            self.pressed[0] = max(self.pressed.get(0, 0.0), self.pressed.pop(min((w for w in self.pressed if w != 0), key=self.pressed.get)))


person = Person()
