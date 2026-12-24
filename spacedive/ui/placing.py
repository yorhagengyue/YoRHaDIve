"""Where a box of words goes.

It lies next to what it is about, on whichever side has room and hides the least: under it, over it, to its right or its left,
anywhere along that side, and in the shape that fits there. Where everything around is full of words, or nothing on the screen is what it is about,
it goes to a quiet spot: under our orb if it is quiet there, else beside the window in front, or on an empty part of it.
How quiet a spot is, is read off the screen itself; that holds for games and for every program.

All measures are logical pixels, a rectangle is (left, top, right, bottom)."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace

import numpy as np

GAP, TAIL = 6, 15             # between a thing and the tip of the drop; how far the drop reaches out of the pane
EDGE = 8                      # to the edge of the screen
TILE = 12                     # a piece of screen this large is either empty or has something on it: about a line of text
STEP = 20                     # the places it looks at lie this far apart: some thousands on a screen
EDGY = 18                     # so much brighter or darker than its neighbour is a line or a letter, and no shade
SIDES = {"below": 0.0, "above": 0.04, "right": 0.06, "left": 0.08}         # which one it takes when all are as quiet
QUIET, OWN, FAR, BEHIND = 0.25, 0.20, 0.35, 0.4        # good enough to look no further; a spot of its own; how much distance counts; what lies outside their window


@dataclass(frozen=True)
class Spot:
    x: float
    y: float
    side: str = ""                              # seen from the thing it is about; "" stands by itself and points at nothing
    tip: tuple[float, float] | None = None
    cost: float = 0.0
    size: int = 0                               # which of the sizes it was offered


class Seen:
    """A piece of the screen, and how much there is to see in any part of it: 0 nothing, 1 something everywhere."""

    def __init__(self, pixels, x: float, y: float, scale: float = 1.0) -> None:
        step = max(1, round(scale))
        g = pixels[::step, ::step, 1].astype(np.int16)
        self.x, self.y, self.n = x, y, max(2, round(TILE * scale / step))
        self.per = self.n * step / scale                     # one tile, in logical pixels
        edge = np.zeros(g.shape, bool)
        edge[:, 1:] |= np.abs(np.diff(g, axis=1)) > EDGY
        edge[1:, :] |= np.abs(np.diff(g, axis=0)) > EDGY
        h, w = (max(1, s // self.n) for s in g.shape)
        edge = edge[:h * self.n, :w * self.n]
        full = edge.reshape(h, edge.shape[0] // h, w, edge.shape[1] // w).any(axis=(1, 3))
        self.sums = np.pad(full.astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    def __call__(self, r):
        """For one rectangle, or for many at once (arrays)."""
        h, w = self.sums.shape[0] - 1, self.sums.shape[1] - 1
        a, c = (np.clip(np.floor((np.asarray(v) - self.x) / self.per), 0, w).astype(int) for v in (r[0], r[2] + self.per - 1))
        b, d = (np.clip(np.floor((np.asarray(v) - self.y) / self.per), 0, h).astype(int) for v in (r[1], r[3] + self.per - 1))
        s = self.sums
        return (s[d, c] - s[b, c] - s[d, a] + s[b, a]) / np.maximum(1, (c - a) * (d - b))


def copied(grab, x: int, y: int, w: int, h: int):
    """Pixels of the screen (physical), a large piece in several goes: see copying.py."""
    n = -(-w * h // 1_400_000) if os.name == "nt" else 1
    if n < 2:
        return grab(x, y, w, h)
    rows, parts = -(-h // n), []
    for at in range(0, h, rows):
        if at:
            time.sleep(0.004)
        parts.append(np.array(grab(x, y + at, w, min(rows, h - at))))
    return np.concatenate(parts)


def _shared(a, b):
    return np.maximum(0.0, np.minimum(a[2], b[2]) - np.maximum(a[0], b[0])) * np.maximum(0.0, np.minimum(a[3], b[3]) - np.maximum(a[1], b[1]))


def _within(v: float, low: float, high: float) -> float:
    return max(low, min(v, high))


def _steps(low: float, high: float, step: float = STEP) -> list[float]:
    return [low + (high - low) * i / n for i in range(n + 1)] if (n := int((high - low) // step) + 1) and high > low else [low]


def around(size, screen, thing, aim=None, sides=tuple(SIDES), i: int = 0, extra: float = 0.0) -> list[Spot]:
    """The places next to a thing that have room, all along each side. `aim`: the point its drop is to be near, else the middle of the thing."""
    w, h = size
    l, t, r, b = thing
    ax, ay = aim or ((l + r) / 2, (t + b) / 2)
    x0, x1, y0, y1 = screen[0] + EDGE, screen[2] - EDGE - w, screen[1] + EDGE, screen[3] - EDGE - h
    if x1 < x0 or y1 < y0:
        return []
    out = []
    for side in sides:
        upright = side in ("below", "above")
        fixed = {"below": b + GAP + TAIL, "above": t - GAP - TAIL - h, "right": r + GAP + TAIL, "left": l - GAP - TAIL - w}[side]
        if not (y0 <= fixed <= y1 if upright else x0 <= fixed <= x1):
            continue
        low, high, ideal = (max(x0, min(l - w + 60, x1)), min(x1, max(r - 60, x0)), _within(ax - w / 2, x0, x1)) if upright else \
                           (max(y0, min(t - h + 40, y1)), min(y1, max(b - 40, y0)), _within(ay - h / 2, y0, y1))
        for v in (ideal, *_steps(low, high)):
            x, y = (v, fixed) if upright else (fixed, v)
            tip = (_within(_within(ax, l, r), x + 34, x + w - 34), b + GAP if side == "below" else t - GAP) if upright else \
                  (r + GAP if side == "right" else l - GAP, _within(_within(ay, t, b), y + min(26, h / 2), y + h - min(26, h / 2)))
            off = max(l - tip[0], tip[0] - r, 0) if upright else max(t - tip[1], tip[1] - b, 0)          # the drop would point past the thing
            out.append(Spot(x, y, side, tip, extra + SIDES[side] + 0.08 * min(1.0, abs(v - ideal) / (w if upright else 3 * h)) + 0.02 * off, i))
    return out


def choose(sizes, screen, thing=None, home=None, window=None, clear=None, keep=(), look=None, at=None) -> Spot:
    """The place for a pane, and which of these `sizes` (width, height, how much less it is wanted) it takes there. `thing`: what
    the words are about. `home`: our orb with its line. `window`: the one in front. `clear`: a box that has to stay readable.
    `keep`: ((rectangle, how bad it is to lie on it), ...). `look(rectangle)` gives a Seen; without it every place counts as empty.
    `at`: the point somebody asked for, in parts of the screen: there, and nothing else is asked."""
    aim = None
    if at:
        w, h = sizes[0][:2]
        return Spot(*(_within(low + (high - low) * f - s / 2, low + EDGE, max(low + EDGE, high - EDGE - s))
                      for f, s, low, high in ((at[0], w, screen[0], screen[2]), (at[1], h, screen[1], screen[3]))))
    if thing:
        thing = (max(thing[0], screen[0]), max(thing[1], screen[1]), min(thing[2], screen[2]), min(thing[3], screen[3]))
        aim = (thing[0] + thing[2]) / 2, (thing[1] + thing[3]) / 2
        if thing[2] - thing[0] > 0.6 * (screen[2] - screen[0]) and thing[3] - thing[1] > 0.5 * (screen[3] - screen[1]):
            thing, window = None, window or thing              # a whole page: there is no "next to it"
    clear = clear if clear and any(around(s[:2], screen, clear) for s in sizes) else None          # (it fills the screen)
    keep = [*keep, *([(thing, 2.0)] if thing else []), *([(clear, 3.0)] if clear else [])]

    def best(spots, more=None, behind=None):
        if not spots:
            return None
        x, y = np.array([s.x for s in spots]), np.array([s.y for s in spots])
        w, h = (np.array([sizes[s.size][k] for s in spots]) for k in (0, 1))
        r = x, y, x + w, y + h
        cost = np.array([s.cost for s in spots])
        for rect, bad in keep:
            on = _shared(r, rect)
            cost += bad * (on > 0) * (0.3 + 0.7 * on / np.maximum(1.0, np.minimum(w * h, (rect[2] - rect[0]) * (rect[3] - rect[1]))))
        if more:
            cost += more(r)
        if look:                                   # (a little of a line hidden is a line nobody can read: the first bit counts most)
            full = look((x.min(), y.min(), r[2].max(), r[3].max()))(r) ** 0.6
            cost += full * (behind(r) if behind else 1.0)
        k = int(cost.argmin())
        return replace(spots[k], cost=float(cost[k]))

    def near(thing, **how):
        return [s for i, (w, h, less) in enumerate(sizes) for s in around((w, h), screen, thing, i=i, extra=less, **how)]

    # next to it. For a question about a dialog, next to the dialog, and its drop near the thing in it
    spots = (near(clear, aim=aim) if clear else []) or (near(thing) if thing else [])
    spots = spots or (near(home, sides=("below", "above")) if home and not thing else [])
    first = best(spots)
    if first and (look is None or first.cost <= QUIET):
        return first
    # somewhere by itself, near to where they look
    eye = ((thing[0] + thing[2]) / 2, (thing[1] + thing[3]) / 2) if thing else ((home[0] + home[2]) / 2, home[3]) if home else \
          ((screen[0] + screen[2]) / 2, screen[1])
    wide = ((screen[2] - screen[0]) ** 2 + (screen[3] - screen[1]) ** 2) ** 0.5
    if look:
        free = [Spot(x, y, cost=OWN + less, size=i) for i, (w, h, less) in enumerate(sizes) if w + 2 * EDGE < screen[2] - screen[0] and h + 2 * EDGE < screen[3] - screen[1]
                for x in _steps(screen[0] + EDGE, screen[2] - EDGE - w, 32) for y in _steps(screen[1] + EDGE, screen[3] - EDGE - h, 32)]
        alone = best(free, lambda r: FAR * np.hypot((r[0] + r[2]) / 2 - eye[0], (r[1] + r[3]) / 2 - eye[1]) / wide,
                     (lambda r: BEHIND + (1 - BEHIND) * _shared(r, window) / ((r[2] - r[0]) * (r[3] - r[1]))) if window else None)
        if alone and (first is None or alone.cost < first.cost):
            return alone
    if first:
        return first
    # no room at all: under it or over it, as far as the screen goes
    w, h = sizes[0][:2]
    x0, x1, y0, y1 = screen[0] + EDGE, screen[2] - EDGE - w, screen[1] + EDGE, screen[3] - EDGE - h
    l, t, r, b = thing or home or (eye[0], eye[1], eye[0], eye[1])
    under = b + GAP + TAIL + h + EDGE <= screen[3]
    x, y = _within((l + r - w) / 2, x0, max(x0, x1)), _within(b + GAP + TAIL if under else t - GAP - TAIL - h, y0, max(y0, y1))
    return Spot(x, y, "below" if under else "above", (_within((l + r) / 2, x + 34, x + w - 34), y - TAIL if under else y + h + TAIL), 9.0)
