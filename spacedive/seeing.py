"""What the eyes of every system have in common: what one control is like, what has been changing on screen, how text and
pictures are compared. Nothing in here asks the system anything; that is in `perception`, one for each.

Controls go by the numbers of UI Automation everywhere (50000 is a button): the Mac's own roles are turned into them, so that
what finds a target and what proves an action are the same code on both.
"""
from __future__ import annotations

import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any

# control type id -> short kind shown to the model
INTERACTIVE = {
    50000: "button", 50031: "button", 50002: "checkbox", 50003: "combo", 50004: "edit",
    50030: "edit", 50005: "link", 50007: "item", 50011: "menu", 50013: "radio",
    50015: "slider", 50019: "tab", 50024: "tree", 50029: "row", 50016: "spinner",
}
TEXT_TYPE = 50020
# what other things sit in: their names say where a control is
CONTAINERS = {50026, 50033, 50008, 50036, 50028, 50029, 50007, 50023, 50024, 50032, 50021, 50018, 50030, 50025, 50034, 50010, 50009}

NAME_LIMIT = 64
_ws = re.compile(r"\s+")


def _clean(s: Any, limit: int = NAME_LIMIT) -> str:
    if not isinstance(s, str):
        return ""
    s = _ws.sub(" ", s).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    process: str
    pid: int
    minimized: bool


# ---------------------------------------------------------------------------- what is changing on screen
class Events:
    """The system tells whoever asks when something on screen appears, goes, or changes its name, value or
    state. This listens, so that a wait can end with the change it is waiting for and not with a clock.

    Everything is kept per top-level window, and for the window that one belongs to. A few things (another
    window in front, a menu, a dialog) count for every window: number 0. Our own windows are left out."""

    GLOBAL = {0x0003, 0x0006, 0x0007, 0x0010, 0x0011}        # foreground; a menu opened, closed; a dialog opened, closed
    FOCUS = 0x8005
    WORDS = {0x800A, 0x800C, 0x800E}                         # state, name, value
    poked = 0.0             # when we last pressed something ourselves, the same for everyone who listens

    def __init__(self, hook: bool = True) -> None:
        self.cv = threading.Condition()
        self.seq = 0
        self.log: deque = deque(maxlen=4000)      # (number, when, windows, source, is it only the focus)
        self.last: dict[int, float] = {}
        self.talks: set[int] = set()              # windows that have reported a changed name, value or state
        self.restless: dict[tuple, float] = {}    # what changes without anybody doing anything, and when it last did
        self.alive = False
        self._thread: threading.Thread | None = None
        if hook:
            ready = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True, name="screen-events")
            self._thread.start()
            ready.wait(1.0)

    def note(self, event: int, windows: set[int], source: tuple = ()) -> None:
        now = time.monotonic()
        with self.cv:
            self.seq += 1
            self.log.append((self.seq, now, windows, source, event == self.FOCUS))
            if now - self.poked > 0.6 or now - self.restless.get(source, 0.0) < 2.0:       # else it is what our last action did
                self.restless[source] = now
            for w in windows:
                self.last[w] = now
                if event in self.WORDS:
                    self.talks.add(w)
            if len(self.last) > 500:
                self.last = {w: t for w, t in self.last.items() if now - t < 60}
            if len(self.restless) > 4000:
                self.restless = {s: t for s, t in self.restless.items() if now - t < 2}
            self.cv.notify_all()

    def _run(self, ready: threading.Event) -> None:
        """Listens until close(): each system in its own way (see perception)."""
        raise NotImplementedError

    def close(self) -> None:
        """Has to happen before the process ends."""

    @classmethod
    def poke(cls) -> None:
        """We pressed something: what was read before no longer counts, whether or not anything is reported."""
        cls.poked = time.monotonic()

    def idle(self, hwnd: int) -> float:
        """Seconds since anything was reported for this window, or since we last did something."""
        return time.monotonic() - max(self.last.get(hwnd, 0.0), self.last.get(0, 0.0), self.poked)

    def since(self, seq: int, hwnd: int) -> list[tuple]:
        with self.cv:
            return [x for x in self.log if x[0] > seq and (hwnd in x[2] or 0 in x[2])]

    def busy_before(self, hwnd: int, secs: float = 2.0) -> set[tuple]:
        """What has been changing by itself: a clock, a video, a page that is still writing its answer. More of
        that is no sign that an action worked. (What the action before this one changed is not among it: the display
        of a calculator changes with every digit.)"""
        t = time.monotonic() - secs
        with self.cv:
            return {x[3] for x in self.log if x[1] > t and hwnd in x[2] and not x[4] and self.restless.get(x[3], 0.0) > t}

    def wait(self, seq: int, secs: float, stop=None) -> bool:
        """Until anything newer than number `seq` is reported, at most `secs`. True when there was something."""
        end = time.monotonic() + secs
        with self.cv:
            while self.seq <= seq:
                left = end - time.monotonic()
                if left <= 0 or (stop is not None and stop()):
                    return False
                self.cv.wait(min(left, 0.05) if stop is not None else left)
            return True

    def quiet(self, hwnd: int, still: float = 0.12, cap: float = 1.5, stop=None) -> str:
        """Wait until nothing has changed in this window for `still` seconds: "quiet", or "cap" when it never
        settles, or "stopped". Something that keeps changing in the same place (a clock, a counter) does
        not hold the window up: after three times it is taken for that."""
        begin = time.monotonic()
        seq = self.seq
        last = begin - self.idle(hwnd)
        seen: Counter = Counter()
        while True:
            if stop is not None and stop():
                return "stopped"
            for n, when, _, source, _ in self.since(seq, hwnd):
                seq = max(seq, n)
                seen[source] += 1
                if seen[source] <= 3:
                    last = max(last, when)
            now = time.monotonic()
            if now - last >= still:
                return "quiet"
            if now - begin >= cap:
                return "cap"
            self.wait(max(seq, self.seq), min(still - (now - last), cap - (now - begin)) + 0.001, stop)


@dataclass
class Probe:
    """One control as it is at this moment."""
    alive: bool = True
    name: str = ""
    auto: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    enabled: bool = True
    offscreen: bool = False
    focused: bool = False
    password: bool = False
    ctype: int = 0
    frame: str = ""
    key: tuple = ()
    can: frozenset = frozenset()        # which of PATTERNS it offers
    value: str | None = None
    readonly: bool = False
    toggle: int | None = None           # 0 off, 1 on, 2 in between
    selected: bool | None = None
    expanded: int | None = None         # 0 closed, 1 open, 2 partly
    raw: Any = field(default=None, repr=False, compare=False)


AROUND = 5000            # so many characters of a document before the caret, and as many behind it


def _lines(text: str) -> str:
    """Text as a program hands it out, for reading: Word ends a cell of a table with \\r\\a and a line with \\v, and has
    \\ufffc where a picture or an object of another program stands."""
    return text.replace("\r\n", "\n").replace("\r\a", " | ").replace("\a", " | ").replace("\r", "\n").replace("\v", "\n").replace("\ufffc", "[picture]")


def _plain(text: str) -> str:
    """A name without the marks for the direction of writing, and with single blanks."""
    return " ".join(re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text or "").split())


def _bare(text: str) -> str:
    """Letters, digits and Chinese characters: what a recogniser can be trusted with. Those that it takes for each other are one."""
    return re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", text.casefold()).translate(_ALIKE)


_ALIKE = str.maketrans("oøilbsz", "0011852")


def _reads(want: str, got: str) -> bool:
    """Is `want` in what was recognised? One in four characters of a longer text may have been taken for another; none may be
    missing (a program that is busy loses some), and digits have to be right."""
    n = len(want)
    if want in got or n < 4:
        return want in got
    return any(4 * sum(x == y for x, y in zip(want, got[i:])) >= 3 * n and all(x == y for x, y in zip(want, got[i:]) if x.isdigit())
               for i in range(len(got) - n + 1))


def _repeats(strip) -> bool:
    """Does it look the same again some way further down, as the rows of a table do? Then it may have moved by that much, and nobody sees it."""
    import numpy as np
    most = 0
    for down in range(1, len(strip) // 2):
        other = np.count_nonzero(abs(strip[down:] - strip[:-down]) > 8)
        most = max(most, other)
        if 5 * other < most:
            return True
    return False


def has_moved(was: str, now: str, spots) -> bool:
    """They have turned the wheel somewhere in a window: may something else lie at one of these spots now? Two pictures of it (JPEG in base64), and
    spots in them. All that has changed is taken for one area, as rows look alike in parts. A button beside it that looks as before may be that
    of another row, unless a line or an edge from top to bottom lies in between, and what is beyond it is no other column of the same table."""
    if was == now:
        return False
    import base64
    import io

    import numpy as np
    from PIL import Image
    try:
        a, b = (np.asarray(Image.open(io.BytesIO(base64.b64decode(p))).convert("L"), np.int16) for p in (was, now))
        ys, xs = np.nonzero(abs(a - b) > 8)
    except (OSError, ValueError):                  # no picture, or one of another size
        return True
    if not len(ys):
        return False
    l, t, r, bottom = int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())
    for x, y in ((round(x), round(y)) for x, y in spots):       # (they come as fractions)
        if t - 12 <= y <= bottom + 12:
            beside = b[t:bottom + 1, min(x, r):max(x, l) + 1]
            lines = np.flatnonzero((abs(np.diff(beside, axis=1)) > 2).mean(axis=0) > 0.9) if not l - 12 <= x <= r + 12 else ()
            if not len(lines) or _repeats(beside[:, lines[-1] + 2:][:, -60:] if x > r else beside[:, :lines[0]][:, :60]):
                return True
    return False


def changed_spots(a, b, cell: int = 16) -> list[tuple[int, int, int, int]]:
    """Where two pictures of the same size differ, as rectangles with some room around them, the largest first. Differences
    that are close together, as the letters of a line are, make one rectangle."""
    import numpy as np
    rows, cols = -(-a.shape[0] // cell), -(-a.shape[1] // cell)
    other = (np.ascontiguousarray(a).view(np.uint32)[..., 0] ^ np.ascontiguousarray(b).view(np.uint32)[..., 0]) & 0xFFFFFF != 0
    other = np.pad(other, ((0, rows * cell - a.shape[0]), (0, cols * cell - a.shape[1])))
    ys, xs = np.nonzero(other.reshape(rows, cell, cols, cell).any(axis=(1, 3)))
    if len(ys) > 0.6 * rows * cols:                # nearly all of it: another page
        return [(0, 0, a.shape[1], a.shape[0])]
    left = set(zip(ys.tolist(), xs.tolist()))
    found = []
    while left:
        todo = [left.pop()]
        t, l = bottom, r = todo[0]
        while todo:
            y, x = todo.pop()
            t, l, bottom, r = min(t, y), min(l, x), max(bottom, y), max(r, x)
            near = [(y + dy, x + dx) for dy in (-1, 0, 1) for dx in range(-3, 4) if (y + dy, x + dx) in left]
            left.difference_update(near)
            todo += near
        found.append((max(0, l - 5) * cell, max(0, t - 1) * cell, min(cols, r + 6) * cell, min(rows, bottom + 2) * cell))
    found = [(x1, y1, min(x2, a.shape[1]), min(y2, a.shape[0])) for x1, y1, x2, y2 in found]
    return sorted(found, key=lambda s: (s[0] - s[2]) * (s[3] - s[1]))
