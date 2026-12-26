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
from . import programs
from .launching import BROWSERS, Names, _web  # noqa: F401
from .person import person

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


def _taken(vk: int) -> bool:
    """Has another program claimed Alt and this letter, wherever it is pressed? Windows gives a key to one only. Takes some microseconds."""
    if user32.RegisterHotKey(None, _TRY, 0x0001, vk):
        user32.UnregisterHotKey(None, _TRY)
        return False
    return True


_TRY = 0x5D01                     # a number for that question, and for nothing else


class Input:
    def __init__(self) -> None:
        self.last_inject = 0.0
        self.hand = threading.RLock()                 # held while we move or press the mouse
        self.left_at: tuple[tuple[int, int], ...] = ()       # where we last left the pointer: as asked for, and as it was read back
        self.put_at = 0.0             # and when that was
        self.last_mouse = 0.0         # when we last moved or pressed the mouse ourselves
        self.typing_delay = 0.004     # seconds between character chunks
        self.soft = False             # lines are ended with Shift+Enter
        self.pace = None              # for a sheet: what waits until a cell is being written in, and until it has been left (effects._Cells)
        self.meant = False            # they spoke of such a key themselves, or of what another program does with it (a picture of the screen)
        self.into = 0                 # the window that text is meant for, where that was settled a while before it goes out. 0: the one in front then
        self.chunk = 24
        self.cut = ""                 # why the last text() ended early: "stopped", "focus" (another window came to the front)
        self.missed: tuple[int, float] | None = None      # a window that would not come to the front, and when that was
        self.guard = None             # window -> why nothing may be pressed or typed in it, or "": the last look before it happens (mcp.py)
        self.refused = ""             # and what it said the last time
        self.turned = None            # after a Tab or a line break in the middle of a text: may this rest of it go where the keyboard is now?
        self._borrowed = 0.0          # since when their mouse is borrowed, up to the click it was borrowed for
        self.their_place: tuple[int, int] | None = None        # where they have the pointer, while it is away for us and will be given back

    # -- plumbing -------------------------------------------------------------
    def _send(self, items: list[INPUT]) -> bool:
        """False when Windows did not take all of it."""
        arr = (INPUT * len(items))(*items)
        self.last_inject = time.monotonic()
        sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
        self.last_inject = time.monotonic()
        P.Events.poke()
        return sent == len(items)

    def _kept_out(self, hwnd: int) -> bool:
        """May nothing be pressed in this window? Everything that is pressed or typed here asks that right before it goes out: between the
        look at a window and the key something else can have come up."""
        self.refused = self.guard(hwnd) if self.guard and hwnd else ""
        return bool(self.refused)

    def _astray(self) -> bool:
        """The window the next keys are for would not come to the front, and it still is not there. Keys go to
        whatever is in front: better none than into somebody else's window."""
        if self.missed is None:
            return False
        hwnd, when = self.missed
        front = user32.GetForegroundWindow() or 0
        # (a list that hung off a button and has closed by itself: nothing is waiting for it any more)
        if front == hwnd or (front and P.window_pid(front) == P.window_pid(hwnd)) or not user32.IsWindow(hwnd) or time.monotonic() - when > 5:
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
    @staticmethod
    def _given_back(*codes: int) -> None:
        """Return was the yes to a question until a moment ago, whoever presses it, and would come to us again and to nobody else."""
        end = time.monotonic() + 0.4
        while person.taken.intersection(codes) and time.monotonic() < end:
            time.sleep(0.005)

    def presses(self, names: list[str], gap: float = 0.018) -> bool:
        """Several single keys one after another, as fast as an app reliably takes them."""
        codes = [_vk(n) for n in names]
        if any(c is None for c in codes) or self._astray():
            return False
        self._given_back(*codes)
        for c in codes:
            if self._kept_out(user32.GetForegroundWindow() or 0):
                return False
            self._send([self._key(c), self._key(c, flags=KEYEVENTF_KEYUP)])
            time.sleep(gap)
        return True

    def combo(self, combo: str) -> bool:
        codes = parse_combo(combo)
        if not codes or (self._astray() and not set(codes) & ANYWHERE and codes != [0x12, 0x09]):
            return False
        if not set(codes) & ANYWHERE and self._kept_out(user32.GetForegroundWindow() or 0):
            return False
        mods = [c for c in codes if c in MODIFIERS]
        keys = [c for c in codes if c not in MODIFIERS] or []
        if mods == [0x12] and len(keys) == 1 and 0x41 <= keys[0] <= 0x5A and not self.meant and _taken(keys[0]):
            # Alt+A opens a tab of Excel, and is WeChat's key for a picture of the screen: that lay over everything for seven hours.
            # A menu or a ribbon is opened just as well by Alt and then the letter, and no other program hears of that
            done = self._send([self._key(0x12), self._key(0x12, flags=KEYEVENTF_KEYUP)])
            time.sleep(0.12)
            return done and self._send([self._key(keys[0]), self._key(keys[0], flags=KEYEVENTF_KEYUP)])
        seq = [self._key(m) for m in mods]
        if not mods:
            self._given_back(*keys)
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
        begin = self.into or user32.GetForegroundWindow() or 0
        if self._kept_out(user32.GetForegroundWindow() or 0):       # (another one that comes up later is seen by `kept`)
            self.cut = "refused"
            return 0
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

        s = s.replace("\r\n", "\n")
        for i, ch in enumerate(s):
            if i and s[i - 1] in "\n\t" and self.turned is not None and not self.turned(s[i:]):
                self.cut = "box"
                return done
            if ch in "\n\t":
                if not flush() or not ok():
                    return done
                vk = 0x0D if ch == "\n" else 0x09
                self._given_back(vk)
                line = [self._key(vk), self._key(vk, flags=KEYEVENTF_KEYUP)]
                if ch == "\n" and self.soft:       # in a chat Enter would send it: with Shift it is a new line everywhere
                    line = [self._key(0x10), *line, self._key(0x10, flags=KEYEVENTF_KEYUP)]
                cells = self.pace if self.pace and self.pace.wrote else None
                self._send(line)
                done += 1
                if cells and not cells.left() and ok():
                    self._send(line)               # it is still being written in: the key was lost
                    cells.left()
                if ch == "\n":
                    time.sleep(self.typing_delay)
                continue
            first = self.pace and not self.pace.wrote
            data = ch.encode("utf-16-le")
            for at in range(0, len(data), 2):
                unit = int.from_bytes(data[at:at + 2], "little")
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE))
                buf.append(self._key(scan=unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            waiting += 1
            if first:                              # the first letter opens the cell, and only then do the others follow
                self.pace.wrote, letter = True, list(buf)
                if not flush():
                    return done
                if not self.pace.begun() and ok():
                    self._send(letter)             # it was lost
                    self.pace.begun()
            elif ord(ch) > 0x7F:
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
    # The person has their hand on the same mouse, and may move it at any moment. We borrow it for a click and give it back.
    @staticmethod
    def _wait_for_rest(secs: float = 0.4) -> None:
        """Their hand is on its way somewhere: let it arrive first, but not for long, and not each time when it does not come to rest."""
        end = time.monotonic() + (0.1 if person.restless else secs)
        while (moving := time.monotonic() - person.moved < 0.08) and time.monotonic() < end:
            time.sleep(0.01)
        person.restless = moving

    def _button(self, flag: int, x: int, y: int) -> bool:
        """A button goes down or up at this point. When the pointer is not there any more, because their hand moved on, the
        place goes out in one piece with the button, and nothing can come in between."""
        now = self.cursor()
        if abs(now[0] - x) + abs(now[1] - y) <= 1:
            return self._send([self._mouse(flag)])
        vx, vy, vw, vh = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        nx, ny = (((x - vx) * 65536 + vw - 1) // max(1, vw), ((y - vy) * 65536 + vh - 1) // max(1, vh))
        return self._send([self._mouse(flag | MOUSEEVENTF_MOVE | 0x8000 | 0x4000, nx, ny)])

    def borrow(self) -> tuple[int, int]:
        """Where they have the pointer, before we take it: for give_back()."""
        if time.monotonic() - self._borrowed > 1 or person.last > self._borrowed:       # (else it has just been waited for)
            self._borrowed = time.monotonic()
            self._wait_for_rest()
        return self.cursor()

    def _theirs(self) -> bool:
        """Have they pressed something since we began to wait for their hand, or do they hold a button down? Ours would follow right on
        top of theirs, or end what they drag."""
        if person.last > self._borrowed or person.holds():
            self._borrowed = 0.0
            return True
        return False

    def give_back(self, back: tuple[int, int]) -> None:
        """The pointer goes back to where they had it, and as much further as they have moved it since we put it somewhere. Not once they have
        pressed a button since: they are somewhere else with it by now, and what they press on would be dragged along."""
        self._borrowed = 0.0
        # (the clock may stand still for 16 ms: "at the same time" can be just after)
        (now, at) = (self.cursor(), self.left_at[-1]) if self.left_at and person.moved >= self.put_at else ((0, 0), (0, 0))
        put = now != at and person.placed >= self.put_at         # (from the other end of a remote desktop: it is where they want it)
        if not (put or person.clicked > self.put_at or person.holds()):
            self.move(back[0] + now[0] - at[0], back[1] + now[1] - at[1])
        self.their_place = None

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
        self.last_inject = self.last_mouse = self.put_at = time.monotonic()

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
        `settle` rests on the point first (for points on a canvas, see arrive).
        False: it was not accepted, or they were at it themselves just then (system.pressed_since) and nothing was pressed."""
        back = self.borrow() if restore or time.monotonic() - self._borrowed > 3 else (0, 0)       # (else effects.act has borrowed it)
        if self._theirs() or self._kept_out(P.Perception.window_at(x, y) if self.guard else 0):
            return False
        if restore:
            self.their_place = back
        if settle:
            self.arrive(x, y)
        else:
            self.move(x, y)
            time.sleep(0.012)
        if self.guard and self._kept_out(P.Perception.window_at(x, y)):          # (something came up under the pointer while it went there)
            if restore:
                self.give_back(back)
            return False
        if hold:
            self._send([self._key(hold)])
            time.sleep(0.02)
        down, up = ((MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if button == "right"
                    else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
        self.missed = None                         # from here on what was clicked has the keyboard
        took = True
        for i in range(count):
            took = self._button(down, x, y) and took
            time.sleep(0.02)
            took = self._button(up, x, y) and took
            if i + 1 < count:
                time.sleep(0.06)
        if hold:
            time.sleep(0.02)
            self._send([self._key(hold, flags=KEYEVENTF_KEYUP)])
        self.last_mouse, self._borrowed = time.monotonic(), 0.0
        if restore:
            time.sleep(0.03)
            self.give_back(back)
        return took

    @_by_hand
    def drag(self, x1: int, y1: int, x2: int, y2: int, restore: bool = True) -> bool:
        back = self.borrow()
        if self._theirs() or self.guard and any(self._kept_out(P.Perception.window_at(*at)) for at in ((x1, y1), (x2, y2))):
            return False
        if restore:
            self.their_place = back
        self.arrive(x1, y1)
        if self.guard and self._kept_out(P.Perception.window_at(x1, y1)):
            if restore:
                self.give_back(back)
            return False
        self._button(MOUSEEVENTF_LEFTDOWN, x1, y1)
        time.sleep(0.06)
        steps = 18
        for i in range(1, steps + 1):
            self.move(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
            self._send([self._mouse(MOUSEEVENTF_MOVE, 0, 0)])
            time.sleep(0.012)
        time.sleep(0.05)
        lands = not (self.guard and self._kept_out(P.Perception.window_at(x2, y2)))
        if not lands:                              # it goes back to where it was taken from
            self.move(x1, y1)
            self._send([self._mouse(MOUSEEVENTF_MOVE, 0, 0)])
        self._button(MOUSEEVENTF_LEFTUP, *((x2, y2) if lands else (x1, y1)))
        self.last_mouse, self._borrowed = time.monotonic(), 0.0
        if restore:
            time.sleep(0.03)
            self.give_back(back)
        return lands

    @_by_hand
    def wheel(self, notches: int, at: tuple[int, int] | None = None, restore: bool = True) -> None:
        if at and self.guard and self._kept_out(P.Perception.window_at(*at)):
            return
        back = self.cursor()                       # (a hand on its way is not waited for: nothing is pressed)
        if at:
            self.their_place = back if restore else None
            self.move(*at)
            time.sleep(0.01)
        step = 1 if notches > 0 else -1
        for _ in range(abs(notches)):
            self._send([self._mouse(MOUSEEVENTF_WHEEL, data=120 * step)])
            time.sleep(0.008)
        self.last_mouse = time.monotonic()
        if at and restore:
            time.sleep(0.02)
            self.give_back(back)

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
        return bool(found) and self.keyboard_to(found[0])

    def keyboard_to(self, part: int) -> bool:
        """Give the keyboard to this part of the window in front."""
        there = user32.GetWindowThreadProcessId(wintypes.HWND(part), None)
        here = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(here, there, True)
        try:
            user32.SetFocus(wintypes.HWND(part))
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
class Launcher(Names):
    ALIASES, HINTS, DIRECT = ALIASES, PROCESS_HINTS, DIRECT

    def __init__(self, cache_dir: Path) -> None:
        self.cache = cache_dir / "start_apps.json"
        self.apps: list[dict] = []
        self.installed, self.uninstall = programs.installed, programs.Start
        self._defer_menu = False

    def defer_menu(self) -> None:
        """Named live windows usually resolve by executable without the Start menu."""
        self._defer_menu = True

    def find_app(self, name: str) -> dict | None:
        if self._defer_menu:
            self.load()
        return super().find_app(name)

    def load(self, force: bool = False) -> None:
        """Start-menu app list (name + AppID). Cached on disk because PowerShell takes a second."""
        self._defer_menu = False
        if not force and self.cache.exists() and time.time() - self.cache.stat().st_mtime < 86400:
            try:
                self.apps = json.loads(self.cache.read_text("utf-8"))
                return
            except (OSError, ValueError):
                pass
        try:
            out = subprocess.run(
                [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                 "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, timeout=30, creationflags=0x08000000)
            data = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
            self.apps = [{"name": d["Name"], "id": d["AppID"]} for d in (data if isinstance(data, list) else [data])]
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(self.apps, ensure_ascii=False), "utf-8")
        except (OSError, ValueError, subprocess.SubprocessError, KeyError):
            self.apps = []

    HOME = os.path.expanduser("~")     # where a program begins: in our own folder it would keep that from being removed

    @staticmethod
    def is_uri(target: str) -> bool:
        return bool(_URI.match(target.strip()))

    def launch(self, name: str) -> bool:
        target = name.strip().strip("\"'“”")
        if self.is_uri(target) or os.path.exists(target):       # what is really there comes before what it looks like
            os.startfile(target if self.is_uri(target) else os.path.abspath(target), cwd=self.HOME)
            return True
        spoken = ALIASES.get(target.lower(), "")
        if spoken and self.is_url(spoken):          # a site by the name people call it
            target = spoken
        if self.is_url(target):
            url = target if re.match(r"^https?://", target, re.I) else "https://" + target
            os.startfile(url, cwd=self.HOME)
            return True
        n = self.canonical(target)
        if n in DIRECT:
            try:
                os.startfile(DIRECT[n], cwd=self.HOME)
                return True
            except OSError:
                pass
        app = self.find_app(target)
        if app:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app["id"]], creationflags=0x08000000, cwd=self.HOME)
            return True
        return False
