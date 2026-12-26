"""Doing something on screen, and knowing whether it worked.

    act(per, inp, "click", element)      -> Effect
    act(per, inp, "type", element, text) -> Effect
    drag(per, inp, element, onto)        -> Effect
    press(per, inp, "tap", points, hwnd) -> Effect        for what is only a spot in a picture

Every action goes the same way: is it still that control and can it be used; the surest way to use it
(through UI Automation where that is the same as a click, else the real mouse, at where the control is
now and only when nothing lies over it); then watch for a sign that it did something, and return with
the first good one. No sign is reported as such and is not success.

`per` is a Perception and `inp` an Input. All that is decided here can be tested with stand-ins for both.
The clipboard is never used: what other programs have put there (cut cells, formats made on demand) cannot
be put back completely.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from . import system
from .targets import CELL, DATA_TYPE, Element, Snapshot, cell_at, diff, place, same_name, spot

BUTTON, CHECKBOX, EDIT, LINK, MENU_ITEM, RADIO, TAB, DOCUMENT = 50000, 50002, 50004, 50005, 50011, 50013, 50019, 50030
PRESSED = {BUTTON, CHECKBOX, LINK, MENU_ITEM, 50031}         # they take the keyboard when clicked, whether or not they do anything
ENDS_CELL = {"enter", "shift+enter", "ctrl+enter", "tab", "shift+tab", "esc", "ctrl+s"}      # keys after which a cell is no longer being written in
OPTIONS = {50007, 50011, 50024}                  # a list row, a menu item: of a dropdown on a page they are listed under the page, but drawn in a window of their own
# Drawn by Windows' own toolkits: their buttons do the same whether they are clicked or invoked. A web page
# is not in here: many of its buttons listen for the pointer going down, which an invoked one never sees.
NATIVE = {"Win32", "WinForm", "WPF", "XAML", "DirectUI", "AppKit"}
MOUSE = {"click": (1, "left", 0), "dclick": (2, "left", 0), "rclick": (1, "right", 0),
         "cclick": (1, "left", 0x11), "sclick": (1, "left", 0x10)}
BUDGET = {"dclick": 2.5}                         # seconds to look for a sign; 0.7 for the rest
CHEAP = 0.04                                     # seconds: a window that is read so quickly is compared with what it was, whatever it reports
LINGER = 0.08                                    # after a faint sign, how long to look for a clear one


@dataclass
class Effect:
    ok: bool
    how: str = ""               # invoke, toggle, select, expand, value, insert, keys, mouse; "" when nothing was done
    evidence: str = "none"      # state_changed, value_matches, focus_moved, window_opened, tree_changed, none
    changed: str = ""           # the same in words
    sent: bool = False          # it was carried out. Without evidence, doing it again may do it twice
    note: str = ""              # why not, for the planner
    at: tuple[int, int] | None = None
    clear: bool = True          # False: something changed right after it, but nothing that ties the change to it
    why: str = ""               # what stood in the way: one of Aim.why, "unreadable", "stopped", "cut" (typed only in part), "theirs" (see _not_clicked)
    part: str = ""              # cut: as much of the text as was typed
    again: int = 0              # so many cells were written over once more: Undo knows each as a step of its own
    was: dict | None = None     # what stood in the cells before, by sheet and cell: as one would type it, "" in an empty one


@dataclass
class Aim:
    """Where to click for an element, or why not."""
    why: str                    # ok, gone, renamed, disabled, hidden (out of view), covered, silent (no answer)
    x: int = 0
    y: int = 0
    note: str = ""
    now: object = None          # the Probe it was decided on
    how: str = "mouse"          # the way to do it (see way)

    @property
    def ok(self) -> bool:
        return self.why == "ok"


# ---------------------------------------------------------------------------- can it be used, and where
def aim(per, e: Element, hover=None, op: str = "", mouse: bool = True) -> Aim:
    """Check an element and find the pixel to click, now. The rectangle in `e` is brought up to date.
    `hover(x, y)` moves the pointer: some buttons only come up when it is over their row. With `op` it is also
    decided how to do it, and when that needs no mouse (or `mouse` is False), what lies over it is of no matter."""
    name = f'"{e.name}"' if e.name else f"the {e.kind}"
    if e.raw is None:                            # words read off the screen
        if not per.still_there(e):
            return Aim("gone", note=f"{name} is no longer on screen where it was read.")
        x, y = e.center
        top = per.window_at(x, y)
        if per.own(top) or e.hwnd and top != e.hwnd:
            over = "The assistant's own panel" if per.own(top) else f'The window "{system.named(top, per.title(top))[:40]}"'
            return Aim("covered", x, y, f"{over} is over {name}.")
        return Aim("ok", x, y)
    p = per.probe(e)
    if p is None:
        return Aim("silent", note=f"The program does not answer, so it is not certain that {name} is still there.")
    if not p.alive:
        return Aim("gone", note=f"{name} is no longer on screen.", now=p)
    called = p.name or p.auto
    if e.name and not same_name(e.name, called):
        return Aim("renamed", note=f'What was {name} is now "{called}".', now=p)
    if not p.enabled:
        return Aim("disabled", note=f"{name} is greyed out.", now=p)
    l, t, r, b = p.rect
    if p.offscreen or r - l < 2 or b - t < 2:
        return Aim("hidden", note=f"{name} is out of view.", now=p)
    e.rect = p.rect
    how = way(op, p) if op else "mouse"
    if how != "mouse" or not mouse:
        return Aim("ok", *e.center, "", p, how)
    w, h = r - l, b - t
    spots = [(0.5, 0.5)] + ([(0.25, 0.5), (0.75, 0.5)] if w >= 24 else []) + ([(0.5, 0.25), (0.5, 0.75)] if h >= 24 else [])
    over = ""
    for fx, fy in spots:
        x, y = int(l + w * fx), int(t + h * fy)
        top = per.window_at(x, y)
        if e.hwnd and top and top != e.hwnd:
            if p.ctype in OPTIONS and top in per.popups(e.hwnd):
                return Aim("ok", x, y, now=p)     # the page would name what lies under the dropdown there
            over = over or ("The assistant's own panel" if per.own(top) else f'The window "{system.named(top, per.title(top))[:40]}"')
            continue
        verdict, what = per.hit(e, x, y)
        if verdict == "other" and hover is not None:
            hover(x, y)
            time.sleep(0.05)
            verdict, what = per.hit(e, x, y)
        if verdict != "other":
            return Aim("ok", x, y, now=p)
        over = over or what[:1].upper() + what[1:]
    x, y = e.center
    return Aim("covered", x, y, f"{over} is over {name}.", p)


def way(op: str, p) -> str:
    """The way to carry out `op` on a control that is like `p`: the name of a pattern, or "mouse"."""
    if op == "click" and p.frame in NATIVE and "expand" not in p.can:
        if p.ctype in (BUTTON, LINK) and "invoke" in p.can:
            return "invoke"
        if p.ctype in (BUTTON, CHECKBOX) and "toggle" in p.can:
            return "toggle"
        if p.ctype in (RADIO, TAB) and "select" in p.can:
            return "select"
        if p.ctype == MENU_ITEM and p.frame == "XAML" and "invoke" in p.can:
            return "invoke"                      # while such a menu is still opening it takes no click: "Uninstall" in Settings did nothing
    elif op in ("toggle", "select", "expand", "collapse"):
        if ("expand" if op == "collapse" else op) in p.can:
            return op                            # what it did is checked, and the mouse is there when it did nothing
    elif op == "set" and not p.readonly and p.frame not in ("Chrome", "Gecko"):
        return "range" if "range" in p.can else "value" if "value" in p.can else "keys"
    return "keys" if op == "set" else "mouse"


# ---------------------------------------------------------------------------- did it do anything
SILENT = "the program does not answer, so there is no telling whether it did anything"


def drawn(per, hwnd: int) -> bool:
    """A game, say: nothing in it can be asked for, and no sign of anything will come. (See Perception.draws_itself.)"""
    return getattr(per, "draws_itself", lambda h: False)(hwnd) is True


class _Watch:
    """What things were like before, to compare with."""

    def __init__(self, per, e: Element | None, hwnd: int, before=None, base: Snapshot | None = None, lists: bool = True) -> None:
        """`lists`: compare() is going to be asked. For typing and for a spot in a picture it is not, and a look is saved."""
        self.per, self.e = per, e if e is not None and e.raw is not None else None
        self.hwnd = hwnd or per.front()
        self.front = per.front()
        new = system.untold(self.hwnd)            # (before it is asked)
        self.title = per.title(self.hwnd)
        self.popups = set(per.popups(self.hwnd))
        self.was = before if before is not None else per.probe(self.e) if self.e is not None else None
        self.focus = self._focus()
        self.busy = per.events.busy_before(self.hwnd)
        base = base if base is not None and base.hwnd == self.hwnd else None
        self.before: Snapshot | None = None       # for windows that do not say when they change: how it was
        self.own: set[tuple] = set()              # places in it that change by themselves
        self.quick = per.cost(self.hwnd) < 0.15   # a look at it is cheap enough to take one now and more later
        self.restless = base is not None and base.title != self.title or new
        self.but: tuple | None = None             # what the pointer lights up when it comes: no sign of anything
        self.opens = False                        # it is to open something: that it got selected is no sign of that
        self.then = None                          # to be done a moment after the click, and not when it was seen what came of it. It says no while it is too early
        self.picture = 0                          # what the window looks like, where nothing better is to be had
        silent = not per.reports(self.hwnd)
        self.runs = not silent and bool(self.busy)      # it says when it changes, and has a clock or a counter
        # A window may tell of some changes and not of others: the Calculator reports its row of history, and not the number on its display.
        if lists and (silent or per.cost(self.hwnd) < CHEAP):
            self.before = per.snapshot(self.hwnd) if self.quick else base
            if self.quick and base is not None:
                d = diff(base, self.before)
                self.own = {spot(x) for x in (*d.added, *d.removed, *(e for e, _ in d.changed))}
        if e is not None and (e.raw is None or silent and not self.quick):       # it draws itself, or it is too big to read twice
            l, t, r, b = e.rect
            self.but = l - 8, t - 8, r + 8, b + 8
            first, self.picture = per.glimpse(self.hwnd, self.but), per.glimpse(self.hwnd, self.but)
            if first != self.picture:
                self.picture = 0                  # it moves by itself
        self.compared = self.peeked = time.monotonic()
        self.seq = per.events.seq

    def _focus(self) -> tuple:
        f = self.per.focus()
        return (f.key or (f.ctype, f.name, f.rect)) if f is not None and f.alive else ()

    def look(self) -> tuple[str, str, bool]:
        """(evidence, in words, is it a clear sign)"""
        per, e, was = self.per, self.e, self.was
        front = per.front()
        if front and front != self.front and not per.own(front):
            if self.front and not per.exists(self.front):
                return "tree_changed", "the window closed", True
            return "window_opened", f'"{system.named(front, per.title(front))[:60]}" came to the front', True
        popups = set(per.popups(self.hwnd))
        if any(not per.is_tooltip(h) for h in popups - self.popups):
            return "window_opened", "a menu or a popup opened", True
        if self.popups - popups:
            return "tree_changed", "the menu closed", True
        now = per.probe(e) if e is not None else None
        if e is not None and was is not None and now is not None:
            if not now.alive:
                return "tree_changed", "it is no longer there", True
            for what, a, b in (("toggle", was.toggle, now.toggle), ("selected", was.selected, now.selected),
                               ("open", was.expanded, now.expanded), ("value", was.value, now.value), ("name", was.name, now.name)):
                if a != b and not (self.opens and what == "selected"):
                    return "state_changed", f"{what}: {_short(a)} -> {_short(b)}", True
        title = per.title(self.hwnd)
        if title != self.title and not self.restless:
            return "tree_changed", f'the title is now "{title[:60]}"', True
        focus = self._focus()
        if focus and focus != self.focus and not (now is not None and now.focused and now.ctype in PRESSED):
            box = now is not None and now.focused and now.ctype in (EDIT, DOCUMENT)      # a box that was clicked to type into
            return "focus_moved", "the keyboard went to " + (f'"{e.name}"' if box else "another control"), box
        if len(self.busy) < 3 and any(not only_focus and source not in self.busy
                                      for _, _, _, source, only_focus in per.events.since(self.seq, self.hwnd)):
            return "tree_changed", "something in the window changed", False
        return "none", "", False

    def compare(self) -> tuple[str, str, bool]:
        """For a window that does not say when it changes: look, and see what is different from before. What had
        been changing by itself (a timer, a counter, a page that is still being written) does not count."""
        self.compared = time.monotonic()
        if self.before is None:
            return "none", "", False
        now = self.per.snapshot(self.hwnd)
        if system.no_look(self.before) or system.no_look(now):
            return "none", SILENT if system.no_look(now) else "", False
        if self.before.stale or now.stale:
            return "none", "", False              # it did not answer: one of the two is from an earlier time
        d = diff(self.before, now)
        # what there was no time to read is not gone, and not new when the next look gets to it
        d.added = [e for e in d.added if spot(e) not in self.own and not self.before.partial]
        d.removed = [e for e in d.removed if spot(e) not in self.own and not now.partial]
        d.changed = [(e, what) for e, what in d.changed if spot(e) not in self.own
                     and not (self.e is not None and e.key == self.e.key and what == "has the keyboard now" and e.ctype in PRESSED)]     # a button takes it from any click
        if self.runs:                             # (its clock went on, which look() knows to be no sign)
            d.changed = [(e, what) for e, what in d.changed if self.e is not None and e.key == self.e.key]
            d.added, d.removed = ([e for e in x if e.kind != "text"] for x in (d.added, d.removed))
        return ("tree_changed", "; ".join(d.lines(3)), False) if d else ("none", "", False)

    def until(self, budget: float, stop=None, met=None, also=None) -> tuple[str, str, bool]:
        """The first clear sign, or after a moment a faint one, or nothing. With `met` (a question about the
        control as it is now) only a yes to that counts. `also` gives one more sign to look for, or None."""
        end = time.monotonic() + budget
        faint: tuple[str, str, bool] | None = None
        since = 0.0
        while True:
            if self.then is not None and time.monotonic() >= end - budget + 0.03 and self.then():
                self.then = None
            seq = self.per.events.seq
            if met is not None:
                p = self.per.probe(self.e)
                if p is not None and p.alive and met(p):
                    return "state_changed", "it is now as asked for", True
            else:
                got = (also() if also is not None else None) or self.look()
                if got[0] == "none" and self.quick and time.monotonic() - self.compared >= 0.1:
                    got = self.compare()
                if got[0] == "none" and self.picture and time.monotonic() - self.peeked >= 0.1:
                    self.peeked = time.monotonic()
                    if self.per.glimpse(self.hwnd, self.but) not in (0, self.picture):
                        got = "tree_changed", "the window looks different", False
                if self.opens and not got[2]:
                    got = "none", "", False
                if got[2]:
                    return got
                if got[0] != "none" and faint is None:
                    faint, since = got, time.monotonic()
                if faint is not None and time.monotonic() - since >= LINGER:
                    return faint
            left = end - time.monotonic()
            if left <= 0 or (stop is not None and stop()):
                return faint or (self.compare() if met is None and not self.opens else ("none", "", False))
            self.per.events.wait(seq, min(left, 0.03), stop)


def _short(v) -> str:
    return f'"{v[:40]}"' if isinstance(v, str) else {None: "nothing", 0: "off", 1: "on"}.get(v, str(v))


# ---------------------------------------------------------------------------- acting
def act(per, inp, op: str, e: Element | None = None, text: str = "", want: bool | None = None, *, stop=None, hwnd: int = 0,
        base: Snapshot | None = None, budget: float | None = None, restore: bool = True, show=None, between=None) -> Effect:
    """Carry out `op` on `e` and say what came of it.

    click dclick rclick cclick sclick      with the mouse, or the control's own way when that is the same
    toggle (want=True/False/None)          a check box or switch; nothing is done when it is already so
    select, expand, collapse               the same for list rows, radio buttons, tabs; trees, menus, dropdowns
    set                                    put `text` in place of what the box or slider holds
    type                                   write `text` at the caret, in `e` when given, else where the keyboard is
    key                                    press `text` ("ctrl+s") in window `hwnd`, or in the one in front

    `base` is the last look at the window: it tells what in there changes by itself. `show(x, y)` is told where it
    happens, just before it does (to draw a pointer). `restore` puts the real pointer back afterwards. `between()` is asked
    before each piece of a text that is typed: it may take its time, and a yes ends it there."""
    if op == "type":
        return _type(per, inp, e, text, False, stop, hwnd, budget, between)
    if op == "key":
        return _key(per, inp, text, hwnd, stop, base, budget)
    if e is None:
        return Effect(False, note="There is nothing to act on.")
    back, began = [], time.monotonic()

    def take(place) -> bool:
        """Right before the pointer is moved. Have we had it already, for what only shows under it?"""
        had = bool(back)
        if not had:
            back.append(place)
            inp.their_place = place if restore else None        # (for whoever asks meanwhile what they point at)
        return had

    def give(*at) -> bool:
        """`at`: where was clicked. Then not before that was seen there: a busy program would look for the pointer when it is gone."""
        if restore and back:
            if at and not system.saw_click(*at):
                return False
            inp.give_back(back.pop())
        inp.their_place = None
        return True

    def hover(x: int, y: int) -> None:
        place = inp.borrow()                     # (and they may have pressed something while their hand was waited for)
        if not system.pressed_since(began):
            take(place)
            inp.move(x, y)

    try:
        return _use(per, inp, op, e, text, want, stop, hwnd, base, budget if budget is not None else BUDGET.get(op, 0.7), hover, take, give, show)
    finally:
        give()


def refused(per, inp, *where) -> Effect | None:
    """The last look before something is pressed: may it be, in this window, or in whatever lies at this point just now? (A question that Windows
    itself asks lies over everything and need not be in front.) What it is about knows whoever set `Input.guard`."""
    guard = getattr(inp, "guard", None)
    for at in where if guard else ():
        hwnd = per.window_at(*at) if isinstance(at, tuple) else at
        if why := hwnd and guard(hwnd):
            return Effect(False, note=why, why="barred")
    return None


def _use(per, inp, op, e, text, want, stop, hwnd, base, limit, hover, take, give, show) -> Effect:
    began = time.monotonic()
    if no := refused(per, inp, e.hwnd):
        return no
    a = aim(per, e, hover, op)
    if a.why == "hidden" and "reveal" in a.now.can and per.do(e, "reveal"):
        per.settle(e.hwnd or None, 0.08, 0.6, stop)
        a = aim(per, e, hover, op)
    if not a.ok:
        return Effect(False, note=a.note, why=a.why)
    if stop is not None and stop():
        return _stopped()
    p, how = a.now, a.how
    if how == "keys" or op == "set" and p is not None and p.password:
        return _type(per, inp, e, text, True, stop, hwnd, limit)
    met = _goal(op, text, want, p)
    if op == "toggle" and want is not None and met is None:
        return Effect(False, note=f'"{e.name}" is no switch or checkbox whose position can be read.', why="unreadable")
    if met is not None and met(p):
        return Effect(True, "", "value_matches", "it already was", False, "", e.center)
    if e.hwnd and not e.popup and not e.zone and per.front() != e.hwnd:
        inp.focus_window(e.hwnd)                 # the keys that follow are for this window
        a = aim(per, e, hover, op)               # and it may have come up somewhere else
        if not a.ok:
            return Effect(False, note=a.note, why=a.why)
    if how == "mouse":
        waits = time.monotonic()
        inp.borrow()
        if time.monotonic() - waits > 0.05:      # their hand was on its way, and what we aim at may have moved in that time
            a = aim(per, e, hover, op)
            if not a.ok:
                return Effect(False, note=a.note, why=a.why)
            p = a.now
    if no := refused(per, inp, e.hwnd, *([(a.x, a.y)] if how == "mouse" else [])):
        return no
    window = hwnd or (e.hwnd if not e.popup else base.hwnd if base is not None else per.front())     # (a menu is gone once it was used)
    watch = _Watch(per, e, window, p, base)
    if show is not None:
        show(a.x, a.y)
    if how != "mouse":
        per.events.poke()
        did = per.do(e, how, text if how in ("value", "range") else None, 0.4)     # a button that opens a dialog may answer
        if did is not False:                                                       # only when that is closed: do not wait for it
            got = watch.until(limit, stop, met)
            if got[0] != "none" or met is None or did is None:
                return _effect(how, got, e)
        # it refused, or the state it was to reach is not there: that can be tried another way without doing it twice
        if op == "set":
            return _type(per, inp, e, text, True, stop, hwnd, limit)
        a = aim(per, e, hover)
        if not a.ok:
            return Effect(False, how, sent=did is not False, note=a.note, why=a.why)
        watch = _Watch(per, e, window, None, base)
    watch.opens = op == "dclick" and e.kind in ("item", "row", "tree")
    count, button, hold = MOUSE.get(op, MOUSE["click"])
    cell = per.cell_editor()
    place = inp.borrow()
    if system.pressed_since(began):              # (then nothing was moved, and there is nothing to give back)
        return _not_clicked(began)
    if no := refused(per, inp, (a.x, a.y)):
        return no
    hovers = take(place)
    if inp.click(a.x, a.y, button=button, count=count, restore=False, hold=hold) is False:
        return _not_clicked(began)
    if not hovers and button == "left":          # else it stays until that was looked at: what shows only under the pointer would be gone, and a menu comes up there
        watch.then = lambda: give(a.x, a.y)
    if cell:
        _taken_in(per, cell, stop)
    out = _effect("mouse", watch.until(limit, stop, met), e)
    out.at = (a.x, a.y)
    if not out.ok and cell and per.cell_editor() == cell:
        out.note = f'A cell is still being written in, and Excel takes no click on "{e.name}" before that is ended: `key enter` first.'
    if not out.ok and op == "click" and p is not None:       # a click that changes nothing because it was so already
        if p.focused and p.ctype in (EDIT, DOCUMENT):
            out.ok, out.evidence, out.changed, out.note = True, "focus_moved", "it already had the keyboard", ""
        elif p.selected:
            out.ok, out.evidence, out.changed, out.note = True, "value_matches", "it was already selected", ""
    return out


def drag(per, inp, e: Element, onto: Element, *, stop=None, base: Snapshot | None = None, budget: float = 1.0,
         restore: bool = True, show=None) -> Effect:
    """Drag one control onto another, with the same checks before and after as `act`."""
    began = time.monotonic()
    if e.hwnd and not e.popup and not e.zone and per.front() != e.hwnd:
        inp.focus_window(e.hwnd)
    inp.borrow()                                 # (their hand may be on its way: what is aimed at after that still holds)
    a, b = aim(per, e), aim(per, onto)
    for end in (a, b):
        if not end.ok:
            return Effect(False, note=end.note, why=end.why)
    if stop is not None and stop():
        return _stopped()
    watch = _Watch(per, e, e.hwnd or per.front(), a.now, base)
    if no := refused(per, inp, (a.x, a.y), (b.x, b.y)):
        return no
    if show is not None:
        show(a.x, a.y)
    if system.pressed_since(began) or inp.drag(a.x, a.y, b.x, b.y, restore=restore) is False:
        return _not_clicked(began)
    out = _effect("mouse", watch.until(budget, stop), e)
    out.at = (a.x, a.y)
    return out


def press(per, inp, op: str, points: list[tuple[int, int]], hwnd: int, *, stop=None, base: Snapshot | None = None,
          budget: float = 0.7, restore: bool = True, show=None) -> Effect:
    """tap, dtap, rtap at a point, or swipe from one to another: places in a picture, with no control there that could
    be asked. Where Windows reports nothing, that the window no longer looks as it did is the sign, a faint one."""
    (x, y), began = points[0], time.monotonic()
    inp.borrow()
    top = per.window_at(x, y)
    if per.own(top):
        return Effect(False, note="The assistant's own panel is over that spot.", why="covered")
    if no := refused(per, inp, *points):
        return no
    if stop is not None and stop():
        return _stopped()
    watch = _Watch(per, None, hwnd, None, base, lists=False)
    before, cell = per.glimpse(top or hwnd), per.cell_editor()
    if show is not None:
        show(x, y)
    if system.pressed_since(began):
        took = False
    elif op == "swipe":
        took = inp.drag(x, y, *points[1], restore=restore)
    else:
        took = inp.click(x, y, button="right" if op == "rtap" else "left", count=2 if op == "dtap" else 1, restore=restore, settle=True)
    if took is False:
        return _not_clicked(began)
    if cell:
        _taken_in(per, cell, stop)
    end = time.monotonic() + budget
    while True:
        seq = per.events.seq
        got = watch.look()
        if got[0] == "none" and per.glimpse(top or hwnd) != before:
            got = "tree_changed", "the window looks different", False
        if got[0] != "none" or time.monotonic() >= end or (stop is not None and stop()):
            break
        per.events.wait(seq, 0.05, stop)
    return Effect(got[0] != "none", "mouse", got[0], got[1], True,
                  "" if got[0] != "none" else "That spot was clicked, but the window looks as it did before.", (x, y), got[2])


def _not_clicked(began: float) -> Effect:
    if system.pressed_since(began):
        return Effect(False, note="The user was using mouse or keyboard themselves just then, so nothing was clicked. Look again.", why="theirs")
    return Effect(False, "mouse", note="Windows did not accept the click (a program that runs as administrator?).")


def _stopped() -> Effect:
    return Effect(False, note="Stopped before anything was done.", why="stopped")


def _goal(op: str, text: str, want: bool | None, p):
    """What the control has to be like for the action to have worked, when that can be read from it."""
    if p is None:
        return None
    if op == "toggle" and want is not None and p.toggle is not None:
        return lambda p: p.toggle == int(want)
    if op == "select" and p.selected is not None:
        return lambda p: bool(p.selected)
    if op in ("expand", "collapse") and p.expanded is not None:
        return lambda p: p.expanded == int(op == "expand")
    if op == "set" and p.value is not None:
        return lambda p: p.value is not None and _same_value(p.value, text)
    return None


def _same_value(a: str, b: str) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-6
    except ValueError:
        return _flat(a) == _flat(b)


def _effect(how: str, got: tuple[str, str, bool], e: Element) -> Effect:
    evidence, words, clear = got
    if evidence == "none":
        return Effect(False, how, "none", "", True, f'"{e.name}" was used, but {words or "nothing on screen shows that it did anything"}.', e.center)
    return Effect(True, how, evidence, words, True, "", e.center, clear)


# ---------------------------------------------------------------------------- the keyboard
def _in_front(per, inp, hwnd: int) -> str:
    """Make sure keys go to window `hwnd` (0: whatever is in front, as long as it is not us). "" or what is wrong."""
    front = per.front()
    if hwnd and front != hwnd and front not in per.popups(hwnd):
        if not inp.focus_window(hwnd):
            return f'"{system.named(hwnd, per.title(hwnd))[:40]}" does not come to the front; "{system.named(per.front(), per.title(per.front()))[:40]}" has the keyboard.'
    elif not front or per.own(front):
        return "No application window has the keyboard."
    return ""


def _key(per, inp, combo: str, hwnd: int, stop, base, budget) -> Effect:
    wrong = _in_front(per, inp, hwnd)
    if wrong:
        return Effect(False, note=wrong)
    front = per.front()
    watch = _Watch(per, None, hwnd, None, base)
    f = per.focus()
    writing = f is not None and f.ctype in (EDIT, DOCUMENT)
    near = per.text_before_caret(40) if writing and f.value is None else None
    cell = per.cell_editor()

    def written() -> tuple[str, str, bool] | None:
        now = per.focus()
        if now is None or now.key != f.key:
            return None
        if now.value != f.value:
            return "state_changed", f"value: {_short(f.value)} -> {_short(now.value)}", True
        if near is not None and per.text_before_caret(40) != near:
            return "state_changed", "the text at the caret changed", True
        return None

    if no := refused(per, inp, per.front()):
        return no
    if not inp.kept(front):
        return Effect(False, note=_another(per), why="cut")
    if not inp.combo(combo):
        return Effect(False, note=f'"{combo}" could not be pressed.')
    if cell:
        _taken_in(per, cell, stop, combo in ENDS_CELL)
    got = watch.until(0.05 if drawn(per, front) else budget if budget is not None else 0.7, stop, also=written if f is not None else None)
    return Effect(got[0] != "none", "keys", got[0], got[1], True, "" if got[0] != "none" else f"{combo} was pressed, but {got[1] or 'nothing on screen changed'}.",
                  None, got[2])


def typing_way(text: str, native: tuple[int, bool] | None) -> str:
    """How to get text into the box that has the keyboard. Windows' own text boxes take it in one message: at the
    caret, in place of the selection, with undo, and it cannot end up in another window. What is more than text (Enter
    in a box of one line, Tab in a table) and every other kind of box gets keys."""
    if native is None or "\t" in text or ("\n" in text and not native[1]):
        return "keys"
    return "insert"


def _flat(s: str) -> str:
    """Text for comparing: programs turn quotes, dashes and line ends into their own."""
    s = re.sub(r"[“”„‟]", '"', re.sub(r"[‘’‚]", "'", s or ""))
    return re.sub(r"\s+", " ", re.sub(r"[–—]", "-", s.replace("…", "..."))).strip()


def arrived(text: str, before: str | None, after: str | None, near: str | None, replaced: bool = False) -> str:
    """Is what was typed there? "yes", "no" (the box is as it was), "differs", or "unknown" when it cannot be read.
    `before` and `after` are what the box holds, `near` is what stands in front of the caret. A capital letter that
    the program made of a small one is no difference."""
    want = _flat(text).casefold()
    if near and want and _flat(near).casefold().endswith(want):
        return "yes"
    if after is None:
        return "unknown" if not near else "differs"
    now = _flat(after).casefold()
    if replaced:
        return "yes" if now == want else "no" if after == before else "differs"
    if after == before:
        return "no" if want else "yes"
    return "yes" if want in now else "differs"


def _another(per) -> str:
    return f'"{system.named(per.front(), per.title(per.front()))[:40]}" came to the front just then. Nothing of this command was typed or pressed; what the ones before it did stands.'


def _type(per, inp, e: Element | None, text: str, replace: bool, stop, hwnd: int, budget: float | None,
          between=None) -> Effect:
    hwnd = hwnd or (e.hwnd if e is not None else 0)
    wrong = _in_front(per, inp, hwnd)
    if wrong:
        return Effect(False, note=wrong)
    front = per.front()
    asks, over = between or stop, [False]

    def ended() -> bool:
        """Once that has said so it is over: whoever took the mouse meanwhile may be in a document of their own by now, and what
        begins to type after it would take that for its place. (A table went into their letter.)"""
        over[0] = over[0] or asks is not None and bool(asks())
        return over[0]
    if e is not None and e.raw is not None and not _has_keyboard(per, e):
        per.do(e, "focus", None, 0.5)
        if not _soon(lambda: _has_keyboard(per, e), per, 0.15):
            a = aim(per, e)
            if not a.ok:
                return Effect(False, note=a.note, why=a.why)
            began = time.monotonic()
            if inp.click(a.x, a.y) is False:
                return _not_clicked(began)
            if not _soon(lambda: _has_keyboard(per, e), per, 0.4):
                return Effect(False, note=f'"{e.name}" does not take the keyboard. Nothing was typed.')
    # Half a second may pass up to the first letter (an Excel that has just come up is waited for). A window that comes to the
    # front in that time is not where the text belongs. (Three letters of a table went into their letter.)
    if no := refused(per, inp, per.front()):
        return no
    if not inp.kept(front) and not per.together(front, per.front()):
        return Effect(False, note=_another(per), why="cut")
    front = per.front()
    f = per.focus()
    before = f.value if f is not None else None
    tells = per.sheet(f) if f is not None and f.ctype == DATA_TYPE and CELL.fullmatch(f.name) else None
    seat = per.seat() if tells is not None else None
    cell = per.cell_editor()
    want_in = _written_cells(f, text) if tells is not None else {}
    held = (tells(list(want_in)) or {}) if want_in else {}
    stood = _stood(tells, want_in, held)
    native = per.native_edit()
    how = typing_way(text, native)
    if (replace or how == "insert") and not inp.kept(front):
        return Effect(False, note=_another(per), why="cut")
    if replace:
        inp.combo("ctrl+a")
        time.sleep(0.03)
    if stop is not None and stop():
        return _stopped()
    watch = _Watch(per, None, hwnd or front, lists=False)
    # A program that keeps its text to itself says nothing, or that its box is empty while words stand before the caret
    # (VS Code). What it shows then has to do: a look at the window before, and one after
    mute, shot = False, None
    if tells is None and native is None and not before and not (f is not None and f.password):
        ahead = per.text_before_caret(8)
        mute = ahead is None or before == "" and bool(ahead)
        shot = per.shot(watch.hwnd) if mute else None
    seen_at = time.monotonic()
    if how == "insert":
        per.events.poke()
        took = per.insert(native[0], text)
        if took is None:
            return Effect(False, how, sent=True, note="The program did not answer; the text may or may not be there.")
        if not took:
            how = "keys"
    if how == "keys":
        # In a sheet the keys that end the last cell wait until it is being written in: a machine that is busy starts late,
        # and a sheet that has not begun with it looks just like one that is done
        head = text.rstrip("\t\n") if tells is not None else text
        inp.pace = _Cells(per, seat, ended) if hasattr(tells, "calm") else None        # (Excel's own cells)
        if len(want_in) > 1 and (calm := getattr(tells, "calm", None)):
            calm(ended)
        inp.into = front
        try:
            n = inp.text(head or text, stop=ended)     # (stops by itself when another window comes to the front)
            if head and head != text and not inp.cut:
                _soon(lambda: per.seat() != seat, per, 0.6)
                n += inp.text(text[len(head):], stop=ended)
        finally:
            inp.pace, inp.into = None, 0
        if inp.cut:
            why = "it was stopped" if inp.cut == "stopped" else "the keyboard came into a box for a secret" if inp.cut == "box" else f'"{system.named(per.front(), per.title(per.front()))[:40]}" came to the front'
            return Effect(False, how, "none", "", n > 0, f"After {n} of {len(text)} characters {why}; the rest was not typed.", why="cut", part=text[:n], was=stood)
    if f is not None and f.password:
        return Effect(False, how, sent=True, note="It was typed into a password box, which does not let itself be read.")
    pieces = re.split(r"[\t\n]", text)
    if tells is not None and len(pieces) > 1:
        if not _at_rest(per, seat, 1.0 + 0.02 * len(text), stop):
            return Effect(True, how, "focus_moved", "the sheet is still busy with it", True, "What was typed cannot be read back in this program.", clear=False, was=stood)
        budget = 0.7 if budget is None else budget
        now, wrong = _look_in_the_cells(per, tells, want_in, held, budget, stop)
        at, meant = tells.here() if wrong and hasattr(tells, "here") else "", _ends_in(f, text)
        if at and at != meant:                    # Enter leads elsewhere here (a setting, a merged cell, a row that is selected), and so all of it went elsewhere
            out = _in_the_cells(want_in, now, wrong, how)
            out.was = None
            out.note += f" The cursor stands in {at} now and not in {meant}: Tab and Enter lead elsewhere in this sheet. Look where the text went, and what stood there before."
            return out
        more = _retype(per, inp, tells, _written_cells(f, text, str), wrong, seat, hwnd or front, ended) if at else None
        if more is not None:
            now, wrong = _look_in_the_cells(per, tells, want_in, held, budget, stop)
        out = _in_the_cells(want_in, now, wrong, how)
        out.again, out.was = more or 0, stood
        return out
    if cell and len(pieces) > 1:
        _taken_in(per, cell, stop, True)
    if tells is not None:
        if _soon(lambda: per.seat() != seat, per, 0.3):
            return Effect(True, how, "focus_moved", f"cell {f.name} is being written in; Enter or Tab ends that", True)
    # (Nothing else tells of it where only the picture does, and PowerPoint, busy with a pane of its own, drew the words after 1.3 s)
    end = time.monotonic() + max(budget if budget is not None else 0.7, 0 if shot is None or drawn(per, front) else 2.2)
    entered = text.endswith("\n")                 # and the box may have been emptied for it: sent, added to a list, gone to
    last = next((s for s in reversed(pieces) if s), "") if entered else pieces[-1]
    sign = ("none", "", False)
    gone = 0.0                                    # since when another window has been in front of the one it was typed into
    while True:
        seq = per.events.seq
        if entered or per.own(per.front()) or inp.kept(front):
            gone = 0.0
        elif gone and time.monotonic() - gone > 0.1:
            if not per.exists(front) or per.together(front, per.front()):
                got = "unknown"                   # it closed when it had all of it, or brought up a window of its own: that is an answer
                break
            # What has the keyboard now is not the box, and says nothing about it. (Two seconds were spent on asking a reminder.)
            return Effect(False, how, "none", "", True, f'"{system.named(per.front(), per.title(per.front()))[:40]}" came to the front just then. Whether this was still typed cannot be seen: look before you type it again.')
        else:
            gone = gone or time.monotonic()
        now = per.focus()
        near = per.text_before_caret(min(len(last) + entered, 2000)) if last and not replace else None
        moved = f is not None and now is not None and now.key != f.key      # Tab or Enter in it went on to the next cell or box
        got = arrived(pieces[-1] if moved else last if near else text, None if moved else before,
                      now.value if now is not None and now.alive else None, near, replace)
        if shot is not None and got != "yes" and time.monotonic() - seen_at > 0.06:
            if per.appeared(shot, last):
                return Effect(True, how, "value_matches", f"it can be read in the window: {_short(last)}", True)
            seen_at = time.monotonic()
        if entered and got in ("no", "differs"):
            got, sign = "unknown", watch.look()
            if sign[0] != "none":
                break
        if got == "no" and (mute or not (before or near)):
            # As empty as before. A program that does not let its text be read says the same (VS Code), but marks its
            # title: "● notes.py - project". Any other sign may be about something else: a page that has finished loading
            title = per.title(watch.hwnd)
            if title != watch.title and _UNSAVED.sub("", title) == watch.title:
                got, sign = "unknown", ("tree_changed", f'the title is now "{title[:60]}"', True)
                break
        if got == "yes" or time.monotonic() >= end or (stop is not None and stop()):
            break
        per.events.wait(seq, 0.03, stop)
    if got == "yes":
        return Effect(True, how, "value_matches", f"it now reads {_short((now.value or near) if now else near)}", True)
    if got == "differs":
        shown = near if near else now.value
        return Effect(False, how, "state_changed", f"it now reads {_short(shown)}", True, f"The box does not hold what was typed: it reads {_short(shown)}.")
    if sign[0] == "none":
        sign = watch.look()
    if got == "unknown" and sign[0] != "none":
        return Effect(True, how, sign[0], sign[1], True, "What was typed cannot be read back in this program.", None, False)
    return Effect(False, how, "none", "", True, "It was typed, but the box is as it was." if got == "no" else
                  "It was typed, but this program neither shows its text nor reports a change.")


def _stood(tells, want: dict[str, str], held: dict[str, str]) -> dict | None:
    """What was in the cells that are about to be written in, so that it can be put back by hand."""
    if not want or len(want) > 60 or not hasattr(tells, "sheet") or any(n not in held for n in want):
        return None
    wrote = tells.formulas(full) or {} if (full := [n for n in want if held[n]]) else {}
    name = tells.sheet()
    return {(name, n): (wrote[n][-1] if n in wrote else held[n]) if held[n] else "" for n in want} if name else None


def _taken_in(per, cell, stop, ends: bool = False, secs: float = 1.5) -> None:
    """A key or a click has just gone to a cell that was being written in, whose small window is `cell`. Most of them end
    that, and Excel must be asked nothing while it takes in what was typed: asked where the keyboard is in that moment, it
    answered nothing at all for 14 s. Which small window has the keyboard is for Windows to say; when that has been the
    same for a moment, it is over."""
    began = since = time.monotonic()
    last = None
    while time.monotonic() - began < secs and not (stop is not None and stop()):
        now, seat = time.monotonic(), per.seat()
        if seat != last:
            last, since = seat, now
        if now - since >= 0.12 and (seat[0] != cell or not ends and now - began >= 0.35):      # (an arrow key may only move about in it)
            return
        time.sleep(0.005)


class _Cells:
    """Goes along with a table while it is typed. When a cell has been left the sheet has the keyboard again, then for a
    millisecond or two the main window of Excel, then the sheet for good. A key that comes in between is lost: an Enter after a
    sum was gone, and the next name stood in the cell of the sum. In an Excel that has just started it is a tenth of a second,
    and every other table was spoilt. So the rest of a word waits until its first letter has opened the cell, and the next cell
    until the sheet has the keyboard back for good. Windows says who has it, Excel is asked nothing."""
    LATE = 0.4                                    # after the first one that moment may come this late: 132 ms where an add-in began its work with the first change
    SURE = 24                                     # so many cells are waited for to the end; then it runs smoothly, and what follows is quicker

    def __init__(self, per, seat, stop) -> None:
        self.per, self.grid, self.stop = per, seat[0], stop
        self.wrote = False                        # something in this cell
        self.count = 0

    def _wait(self, question, secs: float) -> bool:
        end = time.perf_counter() + secs
        while not question():
            if time.perf_counter() >= end or self.stop is not None and self.stop():
                return False
            time.sleep(0.0005)
        return True

    def begun(self) -> bool:
        """False: the first letter has not opened the cell (the first cell of all took half a second). When the keyboard has gone
        anywhere else in Excel it has: people can have their cells written in the line above the sheet. And one that is slow to
        answer Windows still has the letter before it."""
        def away() -> bool:                       # for longer than on the way out of the cell before, which says nothing about this one
            if self.per.seat()[0] == self.grid:
                return False
            time.sleep(0.012)
            return self.per.seat()[0] != self.grid
        return self._wait(lambda: self.per.cell_editor() or away(), 1.2) or self.per.answers(self.grid, 3.0) and self._wait(away, 0.3) or away()

    def left(self) -> bool:
        """False: it is still being written in, the key did not get through."""
        self.wrote, self.count = False, self.count + 1
        sent = time.perf_counter()
        if not self._wait(lambda: not self.per.cell_editor(), 0.8):
            return False
        if self.count > self.SURE:
            return True
        back, away = time.perf_counter(), [False]
        long = self.LATE if self.count == 1 else max(0.02, 1.3 * (back - sent))     # (the moment in between can be too short to be seen. It comes sooner than this)

        def for_good() -> bool:
            here = self.per.seat()[0] == self.grid
            away[0] |= not here
            return here and (away[0] or time.perf_counter() - back > long)
        self._wait(for_good, 0.6)
        return True


def _at_rest(per, seat, secs: float, stop) -> bool:
    """Has the sheet taken in all that was typed? A cell that is written in has a small window of its own; the keyboard
    is back in the sheet for good when that has been so for a moment. Excel must not be asked anything before: a question
    about a cell in the middle of it, and it answered none any more for 40 s."""
    end, since = time.monotonic() + secs, None
    while time.monotonic() < end and not (stop is not None and stop()):
        now = time.monotonic()
        since = (since or now) if per.seat() == seat else None
        if since is not None and now - since >= 0.12:
            return True
        time.sleep(0.005)
    return False


def _written_cells(cell, text: str, as_is=_flat) -> dict[str, str]:
    """Which cells a text fills that is typed from `cell` on: Tab goes to the right, Enter to the start of the next row."""
    row, column = place(cell.name)
    lines = text.split("\n")
    want = {cell_at(row + i, column + j): as_is(piece) for i, line in enumerate(lines) for j, piece in enumerate(line.split("\t")) if _flat(piece)}
    if lines[-1]:                                     # the last one is still being written in
        want.pop(cell_at(row + len(lines) - 1, column + lines[-1].count("\t")), None)
    return want


def _ends_in(cell, text: str) -> str:
    """The cell in which the cursor stands after that text."""
    row, column = place(cell.name)
    lines = text.split("\n")
    return cell_at(row + len(lines) - 1, column + lines[-1].count("\t"))


def _look_in_the_cells(per, tells, want: dict[str, str], before: dict[str, str], budget: float, stop) -> tuple[dict[str, str], dict[str, str]]:
    """A sheet says what stands in its cells, but only once Tab or Enter has left them. Every cell that was left is looked at.
    Returns what they show, and of those that are not as typed what they have instead."""
    end = time.monotonic() + budget
    sums = [n for n, w in want.items() if w.startswith("=")]
    ask = getattr(tells, "formulas", None) if sums else None      # (a sum that lost a letter on the way shows a number as well)
    while want:
        seq = per.events.seq
        now = tells(list(want)) or {}
        wrong = {n: now[n] for n, w in want.items() if n in now and not _took(w, now[n], before.get(n))}
        written = ask(sums) or {} if ask and now else {}
        for n, f in written.items():
            if _formula(want[n]) not in map(_formula, f):
                wrong[n] = f[-1]
            elif not now.get(n):
                wrong.pop(n, None)                                # (it may well show nothing: =IF(A2="","",B2))
        if now and not wrong or time.monotonic() >= end or stop is not None and stop():
            return now, wrong
        per.events.wait(seq, 0.03, stop)
    return {}, {}


def _formula(s: str) -> str:
    """For comparing: Excel writes names large, closes a bracket, leaves out blanks and noughts that say nothing, writes the one before
    a point, and puts an @ before some names."""
    s = re.sub(r"(?<![\d.])\.(?=\d)", "0.", s)
    s = re.sub(r"(\d+\.\d*?)0+(?!\d)", r"\1", s.upper())
    return re.sub(r"[^A-Z0-9一-鿿:.*/^<>=&+-]|\.(?!\d)", "", s)


def _retype(per, inp, tells, want: dict[str, str], wrong: dict[str, str], seat, hwnd: int, stop) -> int | None:
    """Writes the cells once more in which something of what was typed is missing. (An Excel that is busy with itself swallows
    keys.) Goes there with the arrow keys and comes back. None: nothing was done, what is in them did not come about that way.
    Else how many of them had held something."""
    here, over = tells.here, 0

    def rest_of_row(name: str) -> str:
        """(where a Tab was lost the next cell stands in this one as well)"""
        r, c = place(name)
        return "".join(w for n, w in want.items() if place(n)[0] == r and place(n)[1] >= c)
    if not wrong or not all(_missing(want[n], has) or _missing("'" + rest_of_row(n), has) for n, has in wrong.items()):
        return None

    def go(name: str) -> bool:
        at = here()
        if not at or stop is not None and stop() or not inp.kept(hwnd):
            return False
        (r, c), (to_r, to_c) = place(at), place(name)
        for key, times in (("down" if to_r > r else "up", abs(to_r - r)), ("right" if to_c > c else "left", abs(to_c - c))):
            for _ in range(min(times, 200)):
                inp.combo(key)
        return _soon(lambda: here() == name, per, 0.6)
    start = here()
    for name, has in wrong.items():
        if not go(name):
            return over
        over += bool(has)
        inp.pace, inp.into = _Cells(per, seat, stop), hwnd
        try:
            inp.text(want[name] + "\n", stop=stop)
        finally:
            inp.pace, inp.into = None, 0
        if inp.cut or not _at_rest(per, seat, 1.0, stop):
            return over
    if start:
        go(start)
    return over


def _missing(typed: str, has: str) -> bool:
    """Is that what was typed, with letters left out?"""
    rest = iter(_formula(typed) if typed.startswith("=") else typed.casefold())
    return all(ch in rest for ch in (_formula(has) if typed.startswith("=") else _flat(has).casefold()))


def _in_the_cells(want: dict[str, str], now: dict[str, str], wrong: dict[str, str], how: str) -> Effect:
    if not want:
        return Effect(True, how, "focus_moved", "nothing was written into a cell", True)
    if wrong:
        n, has = next(iter(wrong.items()))
        rest = f" and {len(wrong) - 1} more are not as typed" if len(wrong) > 1 else ""
        return Effect(False, how, "none", "", True, f'It was typed, but cell {n} ' + (f"reads {_short(has)}, not {_short(want[n])}" if has else f"is empty instead of {_short(want[n])}") + rest + ".")
    if not now:
        return Effect(True, how, "focus_moved", "the cells written in are out of view", True, "What was typed cannot be read back in this program.", clear=False)
    n = next(iter(now))
    return Effect(True, how, "value_matches", f"cell {n} now reads {_short(now[n])}" + (f", and so on for {len(now)} cells" if len(now) > 1 else ""), True)


def _took(typed: str, has: str, before: str | None) -> bool:
    """Is what a cell shows what was typed into it? A formula shows its result, a number or a date its format; a word stays as it is."""
    has = _flat(has)
    if typed.startswith(("=", "+", "-", "@")):
        return bool(has) and not re.match(r"#[A-Z]", has)            # #NAME?, #DIV/0!
    typed = typed.lstrip("'")
    if has.casefold() == typed.casefold() or re.fullmatch("#+", has):        # (too narrow to show it)
        return True
    if re.fullmatch(r"0(?:[.,]0*)?", typed) and re.fullmatch(r"[^\w]*[-–—][^\w]*", has):          # (how a column of money writes nothing)
        return True
    if typed.isdigit() and re.fullmatch(rf"[^\d.,-]*{typed}[^\d.,-]*", has):  # "95分"
        return True
    want, got = _number(typed), _number(has, r"[^\d.,()-]{0,6}")
    if want and got:                                                 # the same, as far as the format shows it; 5 in a cell of percents is 5%
        return not re.match(r"0\d", typed) and want[2] <= 15 and any(
            abs(want[0] - got[0] * k) <= got[1] * k * 0.5000001 for k in (1, 100 if "%" in has else 1))
    # a date in the format of the cell. "3-2" is a score as well, and nobody may have meant the second of March
    return bool(_DATE.match(typed) and has != _flat(before or "") and _groups(typed) & _groups(has))


def _groups(s: str) -> set[int]:
    return {int(n) % 100 for n in re.findall(r"\d+", s)}            # (2025-03 is shown as Mar-25)


def shows(cell: str, typed: str) -> bool:
    """Is this what a cell makes of a number or a date that was typed into it ("0.5" as 50%, "2025-3-2" as 2025/3/2)?"""
    if not (cell and re.match(r"[-(.¥$]?\d", typed)):
        return False
    if _number(typed):
        return bool(cell) and "#" not in cell and _took(typed, cell, None)
    return bool(_DATE.match(typed)) and len(_groups(cell)) > 1 and _groups(cell) <= _groups(typed)


_DATE = re.compile(r"(?!\d{1,2}-\d{1,2}$)\d{1,4}\s?[-/.:年月时点]\s?\d{1,2}|\d{1,2}[日号]$|\d{1,4}年$|\d{1,2}月$")


def _number(s: str, unit: str = "") -> tuple[float, float, int] | None:
    """A number as a cell writes it (1,234.50, ¥50, 30%, 1.2E+05): its value, how much its last digit is worth, how many digits it has."""
    m = re.fullmatch(r"[^\w.,()-]?\s?(\(?-?)(\d[\d,]*|(?=\.))(?:\.(\d*))?(?:e([+-]?\d+))?\)?\s?(%?)\s?" + unit, s, re.I)
    if not m:
        return None
    sign, whole, part, power, percent = m.groups()
    whole, part = whole.replace(",", ""), part or ""
    scale = 10.0 ** (int(power or 0) - (2 if percent else 0))
    return (-1 if sign else 1) * float(f"{whole or 0}.{part or 0}") * scale, 10.0 ** -len(part) * scale, len((whole + part).lstrip("0"))


_UNSAVED = re.compile(r"[●•*]\s?")               # what programs put before or behind the name of a file that is not saved


def _has_keyboard(per, e: Element) -> bool:
    """Does the element have the keyboard, or something inside it (the box in a dropdown, the page in a document)?"""
    f = per.focus()
    if f is None or not f.alive:
        return False
    if e.key and f.key == e.key:
        return True
    l, t, r, b = e.rect
    return f.ctype in (EDIT, DOCUMENT) and l - 3 <= f.rect[0] and t - 3 <= f.rect[1] and f.rect[2] <= r + 3 and f.rect[3] <= b + 3


def _soon(question, per, secs: float) -> bool:
    end = time.monotonic() + secs
    while True:
        seq = per.events.seq
        if question():
            return True
        if time.monotonic() >= end:
            return False
        per.events.wait(seq, 0.02)
