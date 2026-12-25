"""Mouse, keyboard, windows and programs on a Mac.

Everything sent from here carries MAGIC, and `person` listens to all that is typed and clicked: what comes without it is the
person's (or somebody's who works this machine from elsewhere), and they always win.
"""
from __future__ import annotations

import functools
import os
import plistlib
import re
import subprocess
import threading
import time
import weakref
from collections import deque
from pathlib import Path

import Quartz
from AppKit import NSBundle, NSFileManager, NSRunningApplication, NSScreen  # noqa: F401
from CoreFoundation import CFMachPortCreateRunLoopSource, CFRunLoopAddSource, CFRunLoopGetCurrent, CFRunLoopRunInMode, kCFRunLoopCommonModes, kCFRunLoopDefaultMode, kCFRunLoopRunFinished

from . import perception as P
from . import system
from .launching import BROWSERS, Names, _web  # noqa: F401
from .targets import grade

MAGIC = 0x10CA1D1E

# where a key lies on the keyboard
VK = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53, "delete": 117, "del": 117, "insert": 114, "home": 115, "end": 119,
    "pageup": 116, "pgup": 116, "pagedown": 121, "pgdn": 121, "left": 123, "right": 124, "down": 125, "up": 126, "capslock": 57,
    "ctrl": 55, "cmd": 55, "shift": 56, "alt": 58, "control": 59, "fn": 63, "win": 0x10001, "volumeup": 0x20000, "volumedown": 0x20001, "mute": 0x20007, "playpause": 0x20010,
    "plus": 24, "minus": 27, "comma": 43, "period": 47, "slash": 44, "=": 24, "-": 27, ",": 43, ".": 47, "/": 44, ";": 41, "'": 39, "[": 33, "]": 30, "\\": 42, "`": 50,
    "multiply": 67, "add": 69, "subtract": 78, "decimal": 65, "divide": 75, "apps": 110, "menu": 110,
}
VK |= {c: n for c, n in zip("asdfhgzxcv", range(10))} | dict(zip("bqweryt", range(11, 18))) | {
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46}
VK |= {f"num{i}": n for i, n in enumerate((82, 83, 84, 85, 86, 87, 88, 89, 91, 92))}
VK |= {f"f{i + 1}": n for i, n in enumerate((122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90))}
FLAGS = {55: Quartz.kCGEventFlagMaskCommand, 56: Quartz.kCGEventFlagMaskShift, 58: Quartz.kCGEventFlagMaskAlternate, 59: Quartz.kCGEventFlagMaskControl,
         63: Quartz.kCGEventFlagMaskSecondaryFn}
_PAD = Quartz.kCGEventFlagMaskNumericPad
_HELD = 0
for _flag in FLAGS.values():
    _HELD |= _flag
_ARROWS = {123, 124, 125, 126}
ANYWHERE = {0x10001, 0x20000, 0x20001, 0x20007, 0x20010}
_HOLD = {0x11: Quartz.kCGEventFlagMaskCommand, 0x10: Quartz.kCGEventFlagMaskShift}       # what `effects` asks to be held: Ctrl, Shift


def _vk(name: str) -> int | None:
    return VK.get(name.strip().lower())


def parse_combo(combo: str) -> list[int] | None:
    parts = [p for p in re.split(r"\s*\+\s*", combo.strip()) if p]
    if combo.strip().endswith("+") and combo.strip() != "+":
        parts.append("plus")
    codes = [_vk(p) for p in parts]
    return None if (not codes or any(c is None for c in codes)) else codes  # type: ignore[return-value]


_PICTURES, _COMMAND_SHIFT = (20, 21, 23), Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift


# These have no work in them, one only goes to another window with them or looks at something: the Dock, what stands at the right of the menu bar, all windows side by side
_SWITCHES = ("com.apple.dock", "com.apple.controlcenter", "com.apple.systemuiserver", "com.apple.notificationcenterui", "com.apple.WindowManager")
_BARS = (24, 25)                                   # where the window server draws the menu bar and what stands in it. (The menus themselves are their program's)
_TAB, _SPACE, _ESCAPE = 48, 49, 53
_WRITES = {*range(36), *range(37, 48), 49, 50, 51, 65, 67, 69, 75, 78, *range(81, 90), *range(91, 96)}       # letters, digits, signs, the space and Backspace, by their place
_WITH = Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift | Quartz.kCGEventFlagMaskAlternate | Quartz.kCGEventFlagMaskControl


def undo_of(pid: int) -> int | str:
    """Whose Undo knows of what is done in this program: its own, by number; all folders and the desktop have one together. "": nobody's. 0: it cannot be told."""
    bundle = P.bundle_of(pid) if pid else ""
    if bundle == "com.apple.appkit.xpc.openAndSavePanelService":           # (a panel of some program, drawn by another)
        return 0
    return "" if pid == os.getpid() or bundle in _SWITCHES else "folders" if bundle == P.FINDER else pid


class Person:
    """Hears every key and click on this machine and tells the person's from ours."""
    # A click or a key is taking over. To move the mouse or to scroll is not, and Command or Shift alone do nothing yet
    KINDS = (Quartz.kCGEventKeyDown, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventRightMouseDown, Quartz.kCGEventOtherMouseDown)
    LET_GO = (Quartz.kCGEventLeftMouseUp, Quartz.kCGEventRightMouseUp, Quartz.kCGEventOtherMouseUp)
    MOVES = (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDragged, Quartz.kCGEventRightMouseDragged, Quartz.kCGEventScrollWheel)

    def __init__(self) -> None:
        self.last = 0.0                            # when they last pressed something, not in our own windows
        self.clicked = 0.0                         # when they last pressed a button of the mouse, on whatever that was
        self.held = False                          # and were not heard to let go of it. (Whether one is down can be asked at any time, but not whose hand it is)
        self.before = 0.0                          # when they last pressed anything at all, also in our own windows
        self.moved, self.at = 0.0, (0, 0)          # when they last moved the mouse, and to where. Heard only while a task is at work
        self.restless = False                      # their hand did not come to rest when it was waited for, in this task
        self.scrolled: dict[int, float] = {}       # when they last scrolled in which window. (What slides on by itself comes as more of the same)
        self._over = (0.0, (0, 0), 0)              # when that was looked up last, for which place, and the window there
        self.pressed: dict[int | str, float] = {}  # when they last did, for each Undo that may know of it (undo_of)
        self._were: tuple[float, dict, float] = 0.0, {}, 0.0         # `last`, `pressed` and `wrote` right before the last press: to take it back
        self._what: tuple[int, int] | None = None  # which key that was, and what was held with it. None: a button
        self._hotkey = -1                          # the key that was one of ours just now: held down it comes again and again
        self._down: tuple[float, float] | None = None                    # where they pressed the button that is down, when that was not in ours
        self.works = False
        self.in_bar = False                        # our own bar has the keyboard, though another program may be the one in front
        self.wrote = 0.0                           # when they last wrote something, a letter or a sign, not in our windows
        self.taken: set[int] = set()               # keys that mean something to us just now, whoever presses them (see desk.Hotkeys)
        self.our_keys: set[tuple[int, int]] = set()          # these and our shortcuts, each with what is held with it
        self.escapes: deque[float] = deque(maxlen=50)        # when they pressed Escape, each press once: whoever only looks now and then whether it is down misses a short one
        self.our_escapes: deque[float] = deque(maxlen=50)    # and when we did
        self.seen_escapes: deque[tuple[float, float]] = deque(maxlen=50)     # one that was seen to be down: not pressed before the first, nor after the second
        self._glance, self._glanced = (time.monotonic(), False), threading.Lock()
        self._esc = (-9.0, True)                   # when it came last, and was it let go of since?
        self._pardoned = 0.0
        self._begun = self._working = False
        self._tap = self._moves = None

    def at_work(self, on: bool) -> None:
        self._working, self.restless = on, False
        if self._moves is not None:
            Quartz.CGEventTapEnable(self._moves, on)
        elif on and not self._begun:               # it was not allowed when the program started. It may be by now
            from . import private
            if private.trusted():
                self.listen()

    def holds(self) -> bool:
        """Is a button of the mouse down? (Asked while our own hand is still, or before it does anything.)"""
        return self.works and any(Quartz.CGEventSourceButtonState(Quartz.kCGEventSourceStateCombinedSessionState, b) for b in (0, 1, 2))

    def drags(self) -> bool:
        """The same, and not on something of ours: to move our own panel aside is no taking over."""
        return self.holds() and P.Perception._hit_window(*Input.cursor())[1] != os.getpid()

    def listen(self) -> None:
        if not self._begun:
            self._begun = True
            threading.Thread(target=self._run, daemon=True, name="person").start()

    def _run(self) -> None:
        def tap(kinds):
            made = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGTailAppendEventTap, Quartz.kCGEventTapOptionListenOnly, sum(1 << k for k in kinds), self._heard, None)
            if made is not None:
                CFRunLoopAddSource(CFRunLoopGetCurrent(), CFMachPortCreateRunLoopSource(None, made, 0), kCFRunLoopCommonModes)
            return made
        self._tap = tap((*self.KINDS, *self.LET_GO, Quartz.kCGEventKeyUp))
        if self._tap is None:                      # not allowed to listen: then the state of the keys has to do
            self._begun = False
            return
        Quartz.CGEventTapEnable(self._tap, True)
        self._moves = tap(self.MOVES)
        if self._moves is not None:
            Quartz.CGEventTapEnable(self._moves, self._working)
        self.works = True
        while True:                                # until the program ends. During a task it looks for Escape as well: the panel is busy then, and looks too seldom
            if CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.02 if self._working else 0.25, False) == kCFRunLoopRunFinished:
                time.sleep(0.02)                   # (nothing left to listen to: it comes back at once)
            if self._working:
                self.glance()

    def glance(self) -> None:
        """Is Escape down just now? Asked by the listener during a task, and by the panel all the time: whoever sees a press first notes it, and it is noted once."""
        with self._glanced:
            now, down, (before, was) = time.monotonic(), bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, _ESCAPE)), self._glance
            self._glance = now, down
            if down and not was:
                self.seen_escapes.append((before, now))

    def _heard(self, _proxy, kind, event, _info):
        if kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            if self._tap is not None and not Quartz.CGEventTapIsEnabled(self._tap):
                Quartz.CGEventTapEnable(self._tap, True)
            if self._working and self._moves is not None and not Quartz.CGEventTapIsEnabled(self._moves):
                Quartz.CGEventTapEnable(self._moves, True)
        elif Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == MAGIC:
            pass
        elif kind == Quartz.kCGEventScrollWheel:
            self._scrolls(event)
        elif kind in self.MOVES:
            at = Quartz.CGEventGetLocation(event)
            self.moved, self.at = time.monotonic(), (round(at.x), round(at.y))
        elif kind == Quartz.kCGEventKeyUp:
            if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode) == _ESCAPE:
                self._esc = self._esc[0], True
        elif kind in self.KINDS:
            self.before = time.monotonic()
            if kind == Quartz.kCGEventKeyDown and Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode) == _ESCAPE:
                when, up = self._esc
                if not self._again(event) and (up or self.before - when > 1):          # held down it is one press, also when it comes again without saying so
                    sent = Quartz.CGEventGetTimestamp(event) / 1e9                     # (the same clock. When it is heard may be a good while later)
                    self.escapes.append(sent if 0 <= self.before - sent < 5 else self.before)
                self._esc = self.before, False
            ours, key = self._for_us(kind, event), kind == Quartz.kCGEventKeyDown
            if not key:
                at = Quartz.CGEventGetLocation(event)
                self._down = None if ours else (at.x, at.y)
                self.clicked, self.held = self.before, True
            if not ours:
                what = (Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode), Quartz.CGEventGetFlags(event) & _WITH) if key else None
                self._did(self._where_typed(event) if key else self._where(at), what, key and self._again(event))
                if key and what[0] in _WRITES and not (what[0] == _SPACE and what[1] & (Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskControl)):       # (another input method)
                    self.wrote = self.last
        elif kind in self.LET_GO:
            self.held = False
            if self._down is None:
                return event
            at, was, self._down = Quartz.CGEventGetLocation(event), self._down, None
            if abs(at.x - was[0]) + abs(at.y - was[1]) > 4:              # what they dragged there is dropped; or it was a menu, and is a command of it
                self._note(self._where(at), time.monotonic())
        return event

    @staticmethod
    def _where(at) -> int | str:
        n, pid = P.Perception._hit_window(int(at.x), int(at.y))
        return "" if n and (P._described(n) or {}).get("kCGWindowLayer") in _BARS else undo_of(pid)

    @staticmethod
    def _where_typed(event) -> int | str:
        """Command+Tab only goes elsewhere, and Escape, twice, is how they stop us: no Undo knows of either."""
        key = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
        nothing = key == _ESCAPE or key == _TAB and Quartz.CGEventGetFlags(event) & Quartz.kCGEventFlagMaskCommand
        return "" if nothing else undo_of(P.front_pid())

    @staticmethod
    def _again(event) -> bool:
        """The same press still: a key that is held down is sent over and over."""
        return bool(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat))

    def _did(self, where: int | str, what: tuple[int, int] | None, again: bool = False) -> None:
        now = time.monotonic()
        if what is None or what != self._what or not (again or now - self.last < 0.3):       # (who works this machine from elsewhere may send it without saying "again")
            self._were = self.last, dict(self.pressed), self.wrote
        self.last, self._what = now, what
        self._note(where, now)

    def _note(self, where: int | str, when: float) -> None:
        self.pressed[where] = when
        if len(self.pressed) > 50:                 # what is forgotten is no longer known: it may have been anywhere
            self.pressed[0] = max(self.pressed.get(0, 0.0), self.pressed.pop(min((w for w in self.pressed if w != 0), key=self.pressed.get)))

    def _scrolls(self, event) -> None:
        now, at = time.monotonic(), Quartz.CGEventGetLocation(event)
        when, place, hwnd = self._over
        if now - when > 0.3 or abs(at.x - place[0]) + abs(at.y - place[1]) > 4:            # (it comes a hundred times a second)
            hwnd = P.Perception._hit_window(int(at.x), int(at.y))[0]
            self._over = now, (at.x, at.y), hwnd
        self.scrolled.pop(hwnd, None)
        self.scrolled[hwnd] = now
        if len(self.scrolled) > 50:
            del self.scrolled[next(iter(self.scrolled))]

    def pardon(self, key: int | None = None, secs: float = 1.0) -> None:
        """They have just pressed one of our own keys, `key`, and are about to let go of it: that is no taking over. What they did before it
        still counts. (Whether we hear of the key itself before this or after it is not sure: only that one press is taken back.)"""
        self._pardoned, self._hotkey = time.monotonic() + secs, -1 if key is None else key
        if self._what is not None and key in (None, self._what[0]) and time.monotonic() - self.last < 0.3:
            (self.last, self.pressed, self.wrote), self._what = self._were, None

    def _for_us(self, kind, event) -> bool:
        if kind == Quartz.kCGEventKeyDown:
            key = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if (key, Quartz.CGEventGetFlags(event) & _WITH) in self.our_keys:
                return True                        # (it is heard here first: Return, the yes to a question, was taken for work in another program, and was no yes any more when it got to us)
            if key == self._hotkey and self._again(event):
                return True                        # our own key, held down for as long as they speak
            self._hotkey = -1 if key != self._hotkey or time.monotonic() >= self._pardoned else key
            if key in _PICTURES and not ~Quartz.CGEventGetFlags(event) & _COMMAND_SHIFT:
                return True                        # Command+Shift+3, 4, 5: a picture of the screen does nothing to the work
            return self.in_bar or time.monotonic() < self._pardoned or P.front_pid() == os.getpid()       # typed into our own bar
        at = Quartz.CGEventGetLocation(event)
        return P.Perception._hit_window(int(at.x), int(at.y))[1] == os.getpid()

    def busy(self) -> bool:
        """Is a key or a button down that is not ours, or was one in the last tenth of a second?"""
        if self.works:
            return time.monotonic() - self.last < 0.1
        state = Quartz.kCGEventSourceStateHIDSystemState
        return any(Quartz.CGEventSourceButtonState(state, b) for b in (0, 1)) or any(Quartz.CGEventSourceKeyState(state, k) for k in range(127))


person = Person()
sent_at = [0.0]                                    # when we last sent a key, a click or a movement: see system.untouched


def _by_hand(fn):
    """One movement of our hand: who looks at the pointer in the middle of it would take our hand for the person's."""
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
        self.put_at = 0.0             # and when that was
        self.last_mouse = 0.0         # when we last moved or pressed the mouse ourselves
        self.typing_delay = 0.004     # seconds between character chunks
        self.soft = False             # lines are ended with Shift+Return
        self.pace = None              # (what the sheets of Windows need, see effects._Cells)
        self.into = 0                 # the window that text is meant for, where that was settled a while before it goes out. 0: the one in front then
        self.chunk = 24
        self.cut = ""                 # why the last text() ended early: "stopped", "focus" (another window came to the front)
        self.missed: tuple[int, float] | None = None      # a window that would not come to the front, and when that was
        self._source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        Quartz.CGEventSourceSetLocalEventsSuppressionInterval(self._source, 0.0)
        self.as_copy = False                          # files that were cut have been pasted as copies: something else was copied in between
        self._borrowed = 0.0                          # since when we have been about to use their mouse, while it is borrowed
        self.their_place: tuple[int, int] | None = None                   # where they have the pointer, while it is away for us and will be given back
        P.hand = weakref.ref(self)
        self._carried = 0                             # the clipboard holds files that are to be moved, not copied: its number then
        person.listen()

    # -- plumbing -------------------------------------------------------------
    def _post(self, event, flags: int = 0) -> None:
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, MAGIC)
        Quartz.CGEventSetFlags(event, flags)
        self.last_inject = sent_at[0] = time.monotonic()
        if Quartz.CGEventGetType(event) == Quartz.kCGEventKeyDown and Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode) == _ESCAPE:
            person.our_escapes.append(self.last_inject)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        P.Events.poke()

    def _tap_key(self, code: int, flags: int = 0) -> None:
        if code >= 0x20000:
            return self._media(code - 0x20000)
        if code in _ARROWS or 65 <= code <= 92:
            flags |= _PAD
        end = time.monotonic() + 0.4
        while not flags and code in person.taken and time.monotonic() < end:        # Return was a yes to the question until a moment ago, and would be ours again
            time.sleep(0.005)
        theirs = self._their_flags() if flags & _HELD else 0
        for down in (True, False):
            self._post(Quartz.CGEventCreateKeyboardEvent(self._source, code, down), flags)
        self._let_go(flags, theirs)

    @staticmethod
    def _their_flags() -> int:
        return Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState) & _HELD

    def _let_go(self, flags: int, theirs: int) -> None:
        """The system goes on believing that Command is held when the last key or button came up with it, and the next click of the person's
        is one with Command. What they hold themselves (`theirs`) stays."""
        for key, flag in FLAGS.items():
            if flags & flag & ~theirs:
                self._post(Quartz.CGEventCreateKeyboardEvent(self._source, key, False), theirs)

    def _media(self, key: int) -> None:
        from AppKit import NSEvent
        for state in (0xA, 0xB):
            e = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(14, (0, 0), state << 8, 0, 0, None, 8, key << 16 | state << 8, -1)
            self._post(e.CGEvent(), state << 8)

    def _astray(self) -> bool:
        """The window the next keys are for would not come to the front, and it still is not there."""
        if self.missed is None:
            return False
        hwnd, when = self.missed
        front = P.front_window()
        if front == hwnd or front and P.window_pid(front) == P.window_pid(hwnd) or time.monotonic() - when > 5:
            self.missed = None
        return self.missed is not None

    @staticmethod
    def kept(begin: int) -> bool:
        """Is the window that had the keyboard still in front? A program that was just started had none yet: its first one is the same place.
        And so is the window that a sheet hung on, once that has gone."""
        for _ in range(12):
            front = P.front_window()
            if front:
                return front == begin or begin < 0 and P.window_pid(front) == -begin or begin > 0 and P.window_owner(begin) == front and not P.window_there(begin)
            time.sleep(0.01)
        return False

    # -- keyboard -------------------------------------------------------------
    def presses(self, names: list[str], gap: float = 0.018) -> bool:
        """Several single keys one after another, as fast as an app reliably takes them."""
        codes = [_vk(n) for n in names]
        if any(c is None for c in codes) or self._astray():
            return False
        for c in codes:
            self._tap_key(c)
            time.sleep(gap)
        return True

    def combo(self, combo: str) -> bool:
        """Press keys, given in the app's words (see system): what they are called on this machine is found out here."""
        if parse_combo(combo) is None:
            return False
        if self._astray() and not set(parse_combo(combo)) & ANYWHERE and combo != "alt+tab":
            return False
        if combo == "alt+f4" and self._close():
            return True
        keys = P.bundle_of(P.front_pid()) == P.FINDER and self._among_files(combo) or system.key_out(combo)
        codes = parse_combo(keys) or []
        if any(0x10000 < c < 0x20000 for c in codes):
            return False                           # the Windows key, in a way that means nothing here
        flags = 0
        for c in codes:
            flags |= FLAGS.get(c, 0)
        front = P.front_window()
        naming = combo in ("ctrl+shift+n", "f2", "enter") and P.window_class(front) == P.FOLDER and (combo, self._writes_in())
        address = self._address(front) if combo == "enter" else None
        for c in codes:
            if c not in FLAGS:
                self._tap_key(c, flags)
        # The Finder opens the box for a name a tenth of a second after the key, and closes it as late. "等一下" fell into that moment, the
        # keyboard was elsewhere when they said "继续", and everything was given to the model for that (12 s lost)
        if naming == ("enter", "AXTextField"):
            self._soon(lambda: self._writes_in() != "AXTextField", 0.5)
        elif naming and naming[0] != "enter":
            self._soon(lambda: self._writes_in() == "AXTextField", 0.6)
        elif combo == "ctrl+n":
            # The old window looks different a moment before the new one is there. That was taken for all that came of it, and the new one for a stranger
            self._soon(lambda: P.front_window() not in (0, front, -P.front_pid()), 0.4)
        if address and not self._soon(lambda: self._address(front) is None, 0.6) and P.front_window() == front:
            # It stands there and Chrome does not go to it: typed again, as a person would
            self._tap_key(0, Quartz.kCGEventFlagMaskCommand)
            time.sleep(0.03)
            if self.text(address) == len(address):
                self._tap_key(36)
        return True

    @staticmethod
    def _soon(met, secs: float) -> bool:
        end = time.monotonic() + secs
        while not met():
            if time.monotonic() >= end:
                return False
            time.sleep(0.01)
        return True

    @staticmethod
    def _focused():
        return P.ask(P.app_of(P.front_pid()), "AXFocusedUIElement")

    def _writes_in(self) -> str:
        """The role of what has the keyboard."""
        el = self._focused()
        return P.ask(el, "AXRole") or "" if el is not None else ""

    def _address(self, front: int) -> str | None:
        """The address that stands in the browser's own box, while that has the keyboard."""
        if P.window_class(front) != P.BROWSER or (el := self._focused()) is None or P.ask(el, "AXRole") != "AXTextField":
            return None
        value = P.ask(el, "AXValue")
        named = f"{P.ask(el, 'AXTitle') or ''} {P.ask(el, 'AXDescription') or ''}"
        return value if isinstance(value, str) and re.match(r"https?://\S+$", value) and re.search(r"地址|address", named, re.I) else None

    def _close(self) -> bool:
        """The window in front, by its own button: Command+W would only take the tab that is in front."""
        el = P.element_of(P.front_window())
        button = P.ask(el, "AXCloseButton") if el is not None else None
        if button is None:
            return False
        self.last_inject = time.monotonic()
        P.Events.poke()
        return P.AX.AXUIElementPerformAction(button, "AXPress") in (0, P._NO_ANSWER)

    def took(self) -> None:
        """What was cut has arrived on the clipboard, in as many steps as it took."""
        if self._carried:
            self._carried = system.user32.GetClipboardSequenceNumber()

    def _among_files(self, combo: str) -> str:
        """The keys for it in the Finder, where they are others than elsewhere. It has no cutting of files: they are copied, and
        pasted in a way that takes them along."""
        clip = system.user32.GetClipboardSequenceNumber
        editing = P.ask(P.ask(P.app_of(P.front_pid()), "AXFocusedUIElement"), "AXRole") == "AXTextField" if combo in ("ctrl+x", "delete", "f2", "ctrl+v") else False
        if editing:
            return ""
        self.as_copy = False
        if combo == "ctrl+c":
            self._carried = 0
        if combo == "ctrl+x":
            self._carried = clip() + 1
            return "ctrl+c"
        if combo == "ctrl+v" and self._carried:
            moved, self._carried = clip() == self._carried, 0
            self.as_copy = not moved
            return "ctrl+alt+v" if moved else ""
        return {"f2": "enter", "delete": "ctrl+backspace", "shift+delete": "ctrl+alt+backspace", "alt+up": "ctrl+up", "ctrl+home": "home", "ctrl+end": "end", "ctrl+l": "ctrl+shift+g"}.get(combo, "")

    def text(self, s: str, stop=None) -> int:
        """Type `s` and return how many characters went out. Before each piece `stop()` is asked, and it is checked that the
        same window is still in front. `cut` says why it ended early."""
        self.cut = ""
        if self._astray():
            self.cut = "focus"
            return 0
        begin, done = self.into or P.front_window(), 0
        pieces = [p for part in re.split(r"([\n\t])", s.replace("\r\n", "\n")) if part
                  for p in ([part] if part in "\n\t" else self._pieces(part))]
        for piece in pieces:
            if stop is not None and stop():
                self.cut = "stopped"
            elif not self.kept(begin):
                self.cut = "focus"
            if self.cut:
                break
            if piece in "\n\t":
                # in a chat Return would send it: with Shift it is a new line everywhere
                self._tap_key(36 if piece == "\n" else 48, Quartz.kCGEventFlagMaskShift if self.soft and piece == "\n" else 0)
            else:
                for down in (True, False):
                    e = Quartz.CGEventCreateKeyboardEvent(self._source, 0, down)
                    Quartz.CGEventKeyboardSetUnicodeString(e, len(piece.encode("utf-16-le")) // 2, piece)
                    self._post(e)
            done += len(piece)
            time.sleep(self.typing_delay)
        return done

    def _pieces(self, s: str) -> list[str]:
        """An event holds 20 units of text at most, and a character must not be cut in two."""
        out, room = [""], 0
        for ch in s:
            n = len(ch.encode("utf-16-le")) // 2
            if out[-1] and (room + n > 20 or len(out[-1]) >= self.chunk):
                out.append("")
                room = 0
            out[-1] += ch
            room += n
        return out

    # -- mouse ----------------------------------------------------------------
    # The person has their hand on the same mouse. A button goes down and up where we say, for the place is a part of the event; the pointer
    # is borrowed, and given back to where their hand has got to.
    @staticmethod
    def _wait_for_rest(secs: float = 0.4) -> None:
        """Their hand is on its way somewhere: let it arrive first, but not for long."""
        end = time.monotonic() + (0.1 if person.restless else secs)              # (one that does not rest is not waited for at every click)
        while (moving := time.monotonic() - person.moved < 0.08) and time.monotonic() < end:
            time.sleep(0.01)
        person.restless = moving

    def _theirs(self) -> bool:
        """Have they pressed something since we began to wait for their hand, or do they hold a button down? A click of ours would follow right
        on top of theirs, or end what they drag."""
        if person.last > self._borrowed > 0 or person.holds():
            self._borrowed = 0.0
            return True
        return False

    def borrow(self) -> tuple[int, int]:
        """Where they have the pointer, before we take it: for give_back()."""
        if time.monotonic() - self._borrowed > 1 or person.last > self._borrowed:       # (else it has just been waited for)
            self._borrowed = time.monotonic()
            if person.holds() and not person.drags():      # they are moving our own panel aside: no taking over, and soon done
                self._soon(lambda: not person.holds(), 2.0)
            self._wait_for_rest()
        return self.cursor()

    def give_back(self, back: tuple[int, int]) -> None:
        """A mouse goes on from where the pointer is, so what it went is added to where they had it. Who works this machine from elsewhere, or
        with a pen, says the place itself: then that is where the pointer belongs. The two are told apart by what the place is near to.
        Once they have pressed a button since we moved it, or hold one, it stays: they are somewhere else with it by now, and what they press on
        would be dragged along."""
        self._borrowed = 0.0
        if person.clicked > self.put_at or person.held and person.holds():
            self.their_place = None
            return
        if person.moved > self.put_at and self.left_at:
            now, ours = person.at, self.left_at[0]
            far = lambda a, b: abs(a[0] - b[0]) + abs(a[1] - b[1])  # noqa: E731
            back = now if far(now, back) < far(now, ours) else (back[0] + now[0] - ours[0], back[1] + now[1] - ours[1])
        self.move(*back)
        self.their_place = None

    @staticmethod
    def cursor() -> tuple[int, int]:
        at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return round(at.x), round(at.y)

    def _mouse(self, kind: int, x: float, y: float, button: int = 0, count: int = 0, flags: int = 0) -> None:
        e = Quartz.CGEventCreateMouseEvent(self._source, kind, (float(x), float(y)), button)
        if count:
            Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, count)
        self._post(e, flags)

    @_by_hand
    def move(self, x: int, y: int) -> None:
        self._mouse(Quartz.kCGEventMouseMoved, x, y)
        for _ in range(10):                        # it takes the window server a moment to have it there
            if self.cursor() == (int(x), int(y)):
                break
            time.sleep(0.001)
        self.left_at = ((int(x), int(y)), self.cursor())
        self.last_inject = self.last_mouse = self.put_at = time.monotonic()

    @_by_hand
    def arrive(self, x: int, y: int, dwell: float = 0.16) -> None:
        """Come to rest on a point the way a hand does: from just beside it, then a moment of stillness."""
        for dx, wait in ((-6, 0.3), (-2, 0.25), (0, 0.45)):
            self.move(x + dx, y + dx)
            time.sleep(dwell * wait)

    @_by_hand
    def click(self, x: int, y: int, button: str = "left", count: int = 1, restore: bool = True, hold: int = 0, settle: bool = False) -> bool:
        """Click at screen point (x, y). With restore, the real pointer goes back afterwards. `hold` is a key kept down meanwhile.
        False: they were at it themselves just then, and nothing was pressed."""
        back = self.borrow() if restore or time.monotonic() - self._borrowed > 3 else (0, 0)          # (else effects.act has borrowed it)
        if self._theirs():
            return False
        if restore:
            self.their_place = back
        if settle:
            self.arrive(x, y)
        else:
            self.move(x, y)
            time.sleep(0.012)
        down, up, which = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, 1) if button == "right" else
                           (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, 0))
        self.missed = None                         # from here on what was clicked has the keyboard
        menu, were = P.menu_at(x, y), P.menus()
        flags = _HOLD.get(hold, 0)
        theirs = self._their_flags() if flags else 0
        for i in range(1, count + 1):
            self._mouse(down, x, y, which, i, flags)
            time.sleep(0.02)
            self._mouse(up, x, y, which, i, flags)
            if i < count:
                time.sleep(0.05)
        self._let_go(flags, theirs)
        if menu:
            # While a menu goes away it takes every click and key for itself: the one into the box after it was lost every other time.
            # It is over when the menu is gone, or has opened another one
            if self._soon(lambda: menu not in (now := P.menus()) or bool(now - were), 0.6):
                time.sleep(0.03)
        self.last_mouse, self._borrowed = time.monotonic(), 0.0
        if restore:
            time.sleep(0.03)
            self.give_back(back)
        return True

    @_by_hand
    def drag(self, x1: int, y1: int, x2: int, y2: int, restore: bool = True) -> bool:
        back = self.borrow()
        if self._theirs():
            return False
        if restore:
            self.their_place = back
        began = time.monotonic()
        self.arrive(x1, y1)
        self._mouse(Quartz.kCGEventLeftMouseDown, x1, y1, 0, 1)
        time.sleep(0.12)
        steps = 18
        for i in range(1, steps + 1):
            self._mouse(Quartz.kCGEventLeftMouseDragged, x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps, 0, 1)
            self.last_mouse = time.monotonic()
            time.sleep(0.012)
        time.sleep(0.12)                           # (a folder that something is held over lights up first)
        if self.cursor() != (int(x2), int(y2)):    # their hand took it along: it is let go over the place it was meant for
            self._mouse(Quartz.kCGEventLeftMouseDragged, x2, y2, 0, 1)
            time.sleep(0.03)
        self.put_at = began if person.clicked > began else time.monotonic()        # (they pressed in the middle of it: see give_back)
        self._mouse(Quartz.kCGEventLeftMouseUp, x2, y2, 0, 1)
        self.left_at, self.last_mouse, self._borrowed = ((int(x2), int(y2)),), time.monotonic(), 0.0
        if restore:
            time.sleep(0.03)
            self.give_back(back)
        return True

    @_by_hand
    def wheel(self, notches: int, at: tuple[int, int] | None = None, restore: bool = True) -> None:
        back = self.cursor()                       # (a hand on its way is not waited for: nothing is pressed)
        if at:
            self.their_place = back if restore else None
            self.move(*at)
            time.sleep(0.01)
        step = 1 if notches > 0 else -1
        for _ in range(abs(notches)):
            e = Quartz.CGEventCreateScrollWheelEvent(self._source, Quartz.kCGScrollEventUnitLine, 1, 3 * step)
            if at:
                Quartz.CGEventSetLocation(e, at)
            self._post(e)
            time.sleep(0.008)
        self.last_mouse = time.monotonic()
        if at and restore:
            time.sleep(0.02)
            self.give_back(back)

    # -- windows --------------------------------------------------------------
    def focus_document(self, hwnd: int) -> bool:
        return False

    def focus_window(self, hwnd: int) -> bool:
        """Bring a window to the front: first in its program, then the program. When that does not work it is remembered, and keys
        are held back until it is there after all (see _astray)."""
        self.missed = None
        if P.front_window() == hwnd:
            return True
        pid = P.window_pid(hwnd)
        el = P.element_of(hwnd)
        if not pid or el is None:
            return False
        if hwnd > 0:
            if P.ask(el, "AXMinimized", False):
                P.put(el, "AXMinimized", False)
            P.AX.AXUIElementPerformAction(el, "AXRaise")
            P.put(el, "AXMain", True)
        self.last_inject = time.monotonic()
        for go in (lambda: P.put(P.app_of(pid), "AXFrontmost", True), lambda: self._activate(pid)):
            go()
            for _ in range(30):
                front = P.front_window()
                if front == hwnd or front and P.window_owner(front) == hwnd or hwnd < 0 and P.front_pid() == pid:
                    return True
                time.sleep(0.01)
        self.missed = (hwnd, time.monotonic())
        return False

    @staticmethod
    def _activate(pid: int) -> None:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.unhide()
            app.activateWithOptions_(2)           # even though another program is in use


# ---------------------------------------------------------------------------- starting programs
_SITES = {"b站": "bilibili.com", "哔哩哔哩": "bilibili.com", "bilibili": "bilibili.com", "百度": "baidu.com", "必应": "bing.com", "谷歌搜索": "google.com",
          "github": "github.com", "维基百科": "zh.wikipedia.org", "知乎": "zhihu.com", "油管": "youtube.com", "youtube": "youtube.com"}
ALIASES = {
    "访达": "file explorer", "finder": "file explorer", "资源管理器": "file explorer", "文件管理器": "file explorer", "文件夹": "file explorer", "explorer": "file explorer",
    "文本编辑": "notepad", "textedit": "notepad", "text edit": "notepad", "记事本": "notepad", "计算器": "calculator", "计算机": "calculator", "calc": "calculator",
    "终端": "terminal", "命令行": "terminal", "命令提示符": "terminal", "command prompt": "terminal", "浏览器": "chrome", "谷歌浏览器": "chrome", "谷歌": "chrome",
    "google chrome": "chrome", "系统设置": "settings", "设置": "settings", "system settings": "settings", "系统偏好设置": "settings", "活动监视器": "task manager",
    "任务管理器": "task manager", "activity monitor": "task manager", "vscode": "visual studio code", "vs code": "visual studio code", "ppt": "powerpoint",
    "microsoft word": "word", "microsoft excel": "excel", "microsoft powerpoint": "powerpoint", "edge浏览器": "edge", "microsoft edge": "edge",
    "下载": "downloads", "下载文件夹": "downloads", "下载目录": "downloads", "文稿": "documents", "文档": "documents", "文稿文件夹": "documents",
    "桌面文件夹": "desktop folder", "图片": "pictures", "图片文件夹": "pictures", "应用程序": "applications", "应用程序文件夹": "applications", "个人文件夹": "home folder",
    "回收站": "recycle bin", "废纸篓": "recycle bin", "垃圾桶": "recycle bin", **_SITES}
HINTS = {"notepad": "notepad", "calculator": "calculatorapp", "chrome": "chrome", "edge": "msedge", "file explorer": "explorer", "settings": "systemsettings",
         "terminal": "windowsterminal", "task manager": "taskmgr", "visual studio code": "code", "word": "winword", "excel": "excel", "powerpoint": "powerpnt"}
DIRECT = {"file explorer": "com.apple.finder", "notepad": "com.apple.TextEdit", "calculator": "com.apple.calculator", "terminal": "com.apple.Terminal",
          "settings": "com.apple.systempreferences", "task manager": "com.apple.ActivityMonitor", "chrome": "com.google.Chrome",
          "downloads": "~/Downloads", "documents": "~/Documents", "desktop folder": "~/Desktop", "pictures": "~/Pictures", "applications": "/Applications",
          "home folder": "~", "recycle bin": "~/.Trash"}
_URI = re.compile(r"^(?:x-apple\.systempreferences|mailto):\S*$", re.I)
_PLACES = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities", "~/Applications")


class Launcher(Names):
    ALIASES, HINTS, DIRECT = ALIASES, HINTS, DIRECT

    def runs_as(self, name: str) -> str:
        """The name a program that is called just this goes by while it runs: 备忘录 is Notes."""
        app = self.find_app(name)
        if app is None or (g := grade(self.canonical(name), app["name"])) is None or g > 1:
            return ""
        bundle = NSBundle.bundleWithPath_(app["id"])
        return system.program(bundle.bundleIdentifier() or "" if bundle else "", os.path.basename(app["id"]))

    def __init__(self, cache_dir: Path) -> None:
        self.apps: list[dict] = []

    def load(self, force: bool = False) -> None:
        """The programs that are installed, under the name shown on the screen and under the one of their file. 30 ms."""
        files = NSFileManager.defaultManager()
        found: dict[str, str] = {}
        for place in map(os.path.expanduser, _PLACES):
            for name in sorted(os.listdir(place)) if os.path.isdir(place) else ():
                if name.endswith(".app"):
                    path = os.path.join(place, name)
                    for called in (files.displayNameAtPath_(path).removesuffix(".app"), name.removesuffix(".app"), self._own_name(path)):
                        if called:
                            found.setdefault(called, path)
        self.apps = [{"name": n, "id": path} for n, path in found.items()]

    @staticmethod
    def _own_name(path: str) -> str:
        """What it is called in Chinese, whatever language this process runs in."""
        try:                                       # the system's own programs keep all languages in one file
            with open(os.path.join(path, "Contents/Resources/InfoPlist.loctable"), "rb") as f:
                tables = plistlib.load(f)
            said = next((tables[k] for k in ("zh_CN", "zh-Hans", "zh_Hans") if k in tables), {})
            if said.get("CFBundleDisplayName") or said.get("CFBundleName"):
                return said.get("CFBundleDisplayName") or said["CFBundleName"]
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
        for table in ("zh_CN.lproj", "zh-Hans.lproj", "zh_Hans.lproj"):
            try:
                with open(os.path.join(path, "Contents/Resources", table, "InfoPlist.strings"), "rb") as f:
                    said = plistlib.load(f)
                return said.get("CFBundleDisplayName") or said.get("CFBundleName") or ""
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
        return ""

    @staticmethod
    def is_uri(target: str) -> bool:
        return bool(_URI.match(target.strip()))

    @staticmethod
    def _start(*args: str) -> bool:
        return subprocess.run(["/usr/bin/open", *args], capture_output=True, timeout=15).returncode == 0

    def launch(self, name: str) -> bool:
        target = os.path.expanduser(name.strip().strip("\"'“”"))
        if self.is_uri(target) or os.path.exists(target) and os.sep in target:       # what is really there comes before what it looks like
            return self._start(target)
        spoken = ALIASES.get(target.lower(), "")
        if spoken and self.is_url(spoken):          # a site by the name people call it
            target = spoken
        if self.is_url(target):
            return self._start(target if re.match(r"^https?://", target, re.I) else "https://" + target)
        known = DIRECT.get(self.canonical(target))
        if known and (self._start(os.path.expanduser(known)) if known[0] in "/~" else self._start("-b", known)):
            return True
        app = self.find_app(target)
        return bool(app) and self._start("-a", app["id"])
