"""The doing half: what the executor does with a command on a pretend desktop.

`World` stands in for Windows, the accessibility tree and the keyboard at once. No window, pointer, key or
screen is touched.  python tests/test_executor.py"""
from __future__ import annotations

import ast
import os
import re
import statistics
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Timer
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_realtime import fake_agent, output
from test_targets import BUTTON, CHECKBOX, EDIT, ITEM, Stage
from spacedive import effects, executor, folders, skills
from spacedive import perception as P
from spacedive import targets as T
from spacedive.commands import Command, parse, quote
from spacedive.config import Config
from spacedive.executor import OK, STATUSES, Control, Executor, Outcome
from spacedive.fastpath import FastPath, first_clause, split_clauses
from spacedive.phrases import describe
from spacedive.rollback import undo_count, written

TYPES = {"edit": EDIT, "checkbox": CHECKBOX, "item": ITEM, "combo": 50003, "menu": 50011}
OURS = 99                                        # the assistant's own panel


def soon(line):
    """An `expect` that does not wait a whole second for what will not come."""
    return replace(parse(line), amount=150)


class World(Stage):
    """Windows with things in them. `does[name]` is what happens when that thing is clicked; `on[keys]` when those
    keys are pressed, `on["text"]` when something is typed. A box takes what is typed while it has the keyboard."""

    def __init__(self):
        super().__init__()
        self.self_pid, self.process, self.classes = -1, "app.exe", {}
        self.procs = {}                          # window -> its program, where that is not `process`
        self.holds = {1: []}                     # window or menu -> what is in it
        self.does, self.typed, self.pressed = {}, [], []
        self.typing_delay = self.chunk = 0
        self.soft = False
        self.last_mouse = self.last_inject = 0.0
        self.hand, self.left_at = threading.RLock(), ()
        self.looked = 0
        self.stuck = set()                       # windows that Windows does not let come to the front
        self.writing = None                      # the text of the document in the window
        self.clip, self.deaf, self.forms = 1, 0, 1       # the number of the clipboard; how many copies go unheard; in how many forms it is there
        self.swallow = False                     # what is typed gets lost
        self.mute = False                        # it does not answer when asked what is in it
        self.order = []                          # boxes through which Tab leads, one after the other
        self.turned, self.keys_of = None, {}     # as Input has it: asked after a Tab in a text; the letter with which a button can be pressed

    def put(self, name, kind="button", window=None, **more):
        n = len(self.now) + 1
        e = self.add(name, more.pop("ctype", TYPES.get(kind, BUTTON)), more.pop("rect", (100, 40 * n, 300, 40 * n + 30)), kind=kind,
                     frame=more.pop("frame", "Chrome"), **more)
        e.hwnd = window or self.fg
        e.popup = e.hwnd in self.menus
        self.holds.setdefault(e.hwnd, []).append(e)
        return e

    def open(self, hwnd, title, *things, cls="Main", process=None):
        """A window comes up in front."""
        self.names[hwnd], self.classes[hwnd], self.fg = title, cls, hwnd
        if process:
            self.procs[hwnd] = process
        self.events.talks.add(hwnd)
        self.holds[hwnd] = []
        for t in things:
            self.put(*t if isinstance(t, tuple) else (t,))
        self.events.note(3, {hwnd}, ("front",))

    def menu(self, hwnd, *names):
        self.menus.append(hwnd)
        self.classes[hwnd], self.holds[hwnd] = "#32768", []
        for n in names:
            self.put(n, "menu", hwnd)
        self.events.note(6, {hwnd}, ("menu",))

    def close(self, hwnd, front=1):
        if hwnd in self.menus:
            self.menus.remove(hwnd)
        else:
            del self.names[hwnd]
            self.fg = front
        self.events.note(3, {front}, ("front",))

    def gone(self, e):
        self.st(e).alive = False
        self.events.note(0x8001, {e.hwnd}, ("gone",))

    def at(self, x, y):
        """(window, thing) at that spot."""
        for h in (*self.menus, self.fg):
            for e in self.holds.get(h, ()):
                r = self.st(e).rect
                if r[0] <= x < r[2] and r[1] <= y < r[3] and self.st(e).alive:
                    return h, e
        return self.fg, None

    # -- as Perception
    window_at = lambda self, x, y: self.at(x, y)[0]
    program = lambda self, h: self.procs.get(h, self.process)

    def probe(self, e, secs=1.0):
        p = self.now.get(e.key[0]) if e is not None else None
        return p and replace(p, focused=self.kb is not None and self.kb.key == e.key)

    def snapshot(self, hwnd=None):
        self.looked += 1
        rows = [e for h in (*self.menus, hwnd or self.fg) for e in self.holds.get(h, ())]
        rows = [replace(e, name=self.st(e).name, rect=self.st(e).rect, value=self.st(e).value,
                        focused=self.kb is not None and self.kb.key == e.key) for e in rows
                if self.st(e).alive and self.st(e).enabled and not self.st(e).offscreen]
        for i, e in enumerate(rows):
            e.id = i
        hwnd = hwnd or self.fg
        rows = [] if self.mute else rows
        snap = P.Snapshot(hwnd, self.title(hwnd), self.program(hwnd), (0, 0, 2000, 2000), rows, 0.0)
        snap.partial, snap.writing = self.mute, self.writing
        snap.disabled = [e for e in self.holds.get(hwnd, ()) if self.st(e).alive and not self.st(e).enabled]
        return snap

    def wait_for(self, name, kind=None, within=None, timeout=6.0, stop=None, base=None, number=None, **more):
        return T.wait_for(self.snapshot, name, kind=kind, within=within, timeout=timeout, stop=stop, base=base, number=number,
                          pause=lambda s: self.events.wait(self.events.seq, min(s, 0.02)),
                          live=lambda e: self.st(e).rect if self.st(e).alive else None, **more)

    settle = lambda self, *a, **k: "quiet"
    page_listed = lambda self, h: True           # of the page a browser was sent to, something can be read
    fingerprint = lambda self, h=None: (self.fg,)
    focused_type = lambda self: self.st(self.kb).ctype if self.kb else 0
    focused_name = lambda self: self.st(self.kb).name if self.kb else ""
    access_key = lambda self, e: self.keys_of.get(e.name, "")
    focused_value = lambda self: (self.st(self.kb).value or "") if self.kb else ""
    focus_rect = scroll_point = lambda self, *a: None
    add_screen_text = lambda self, snap, region=None: 0

    def do(self, e, what, arg=None, secs=1.5):
        self.log.append(what)
        if what == "focus":
            self.kb = e
        elif what not in ("reveal",):
            self.does.get(self.st(e).name, lambda: None)()
        return True

    # -- as Input
    def click(self, x, y, button="left", count=1, restore=True, hold=0, settle=False):
        self.events.poke()
        self.log.append((button, count, x, y))
        e = self.at(x, y)[1]
        if e is not None:
            self.log.append(("hit", self.st(e).name))
            if e.kind in ("edit", "combo"):
                self.kb = e
            self.does.get(self.st(e).name, lambda: None)()
        return True

    def drag(self, x1, y1, x2, y2, restore=True):
        self.log.append(("drag", x1, y1, x2, y2))
        self.on.get("drag", lambda: None)()

    def text(self, s, stop=None):
        self.cut = ""
        self.events.poke()
        if self.kb in self.order:
            return self._from_box_to_box(s)
        self.typed.append((self.fg, s))
        if self.kb is not None and not self.swallow:
            self.st(self.kb).value = (self.st(self.kb).value or "") + s
        self.on.get("text", lambda: None)()
        return 3 if self.cut else len(s)

    def _from_box_to_box(self, s):
        """As the real one does it: Tab takes the keyboard along, and it is asked whether the rest may go there."""
        done = 0
        for part in re.findall(r"[^\t\n]*[\t\n]|[^\t\n]+", s):
            if done and self.turned is not None and not self.turned(s[done:]):
                self.cut = "box"
                break
            self.typed.append((self.st(self.kb).name, part))
            self.st(self.kb).value = (self.st(self.kb).value or "") + part.rstrip("\t\n")
            if part.endswith("\t"):
                self.kb = self.order[(self.order.index(self.kb) + 1) % len(self.order)]
            elif part.endswith("\n"):
                self.on.get("enter", lambda: None)()
            done += len(part)
        return done

    def combo(self, c):
        self.events.poke()
        self.pressed.append((self.fg, c))
        if c == "ctrl+a" and self.kb is not None:
            self.st(self.kb).value = ""
        if c in ("ctrl+c", "ctrl+x"):
            self.deaf -= 1
            self.clip += self.deaf < 0
        self.on.get(c, lambda: None)()
        return True

    def presses(self, names):
        return all(self.combo(n) for n in names)

    def focus_window(self, h):
        if h not in self.stuck and h in self.names:
            self.fg = h
        return self.fg == h

    focus_document = keyboard_to = lambda self, h: True
    wheel = lambda self, *a, **k: None

    hits = property(lambda self: [x[1] for x in self.log if isinstance(x, tuple) and x[0] == "hit"])
    keys = property(lambda self: [k for _, k in self.pressed])


def pretend(case, w):
    """What the executor asks Windows directly is answered by the World as well. Returns what ShowWindow was asked for."""
    shown = {}
    fake = SimpleNamespace(GetForegroundWindow=lambda: w.fg, GetClipboardSequenceNumber=lambda: w.clip, CountClipboardFormats=lambda: w.forms, GetWindow=lambda h, n: 0, GetAsyncKeyState=lambda k: 0, IsWindow=lambda h: h in w.names,
                           ShowWindow=lambda h, n: shown.__setitem__(h, n), IsIconic=lambda h: shown.get(h) == 6,
                           IsZoomed=lambda h: shown.get(h) == 3)
    for target, name, new in ((executor, "user32", fake), (P, "window_title", w.title), (P, "window_pid", lambda h: -1 if h == OURS else h),
                              (P, "process_name", w.program), (P, "window_class", lambda h: w.classes.get(h, "Main")),
                              (P, "window_rect", lambda h: (0, 0, 500, 500)), (effects.system, "saw_click", lambda x, y: True),
                              (P, "list_windows", lambda exclude_pid=None: [P.WindowInfo(h, t, w.program(h), h, False) for h, t in w.names.items() if h != OURS])):
        p = patch.object(target, name, new)
        p.start()
        case.addCleanup(p.stop)
    p = patch.object(folders, "new", lambda hwnd, names, *a: w.on["folders"](names) if "folders" in w.on else None)      # else with the keyboard
    p.start()
    case.addCleanup(p.stop)
    return shown


class Desk(unittest.TestCase):
    """An executor in a World with one window, "App"."""

    def setUp(self):
        self.w = w = World()
        self.shown = pretend(self, w)
        self.ev, self.asked, self.answer = [], [], True
        self.launcher = Mock(site=lambda n: None, canonical=str.lower, HINTS={}, is_url=lambda n: False, is_uri=lambda n: n.startswith("ms-"),
                             find_window=lambda n, ws: next((x for x in ws if n in x.title), None))
        self.control = Control(self.ev.append, ask=lambda text, rect=None: self.asked.append(text) or self.answer)
        cfg = Mock(speeds=(0, 0, 0, 0), action_speed="fast", pointer="own", review_all=True)
        self.ex = Executor(cfg, self.ev.append, w, w, self.launcher, self.control)
        self.ex._task_started -= 10

    def do(self, *lines):
        """These commands as one reply, planned on what is there now, up to the first that is not ok."""
        self.ex.new_batch()
        self.ex.look()
        self.ex.dirty = False
        plan = [parse(line) if isinstance(line, str) else line for line in lines]
        for i, c in enumerate(plan):
            out = self.ex.run(c, upcoming=plan[i + 1:i + 2] if c.mode == "pay" else None)          # (as Agent._read does)
            if not out.ok:
                break
        return out


class AsBefore(Desk):
    """What the Mac's part had changed here by accident."""

    def test_what_they_are_writing_into_a_cell_stays(self):
        """They had typed 1234 into A1, without Enter, and asked for something else. The planner began with Esc."""
        w = self.w
        w.process = "excel.exe"
        w.cell_editor = lambda: 6
        self.do("key esc")
        self.assertEqual(w.keys, ["enter"])
        self.ex.words = "把这个订阅取消了，然后退出登录"
        self.do("key esc")
        self.assertEqual(w.keys, ["enter", "enter"])
        for words in ("按一下 Esc", "取消输入，不要了"):          # but who says so means it
            self.ex.words = words
            self.do("key esc")
            self.assertEqual(w.keys[-1], "esc", words)
        self.ex.words = ""
        self.ex.journal.append(("type", "80", "excel.exe"))    # what stands there now is ours
        self.do("key esc")
        self.assertEqual(w.keys[-1], "esc")

    def test_a_page_of_the_settings_that_are_open_already(self):
        self.w.open(5, "设置", process="systemsettings.exe")
        self.w.on["launch"] = None
        self.launcher.launch = lambda n: self.w.open(5, "设置", process="systemsettings.exe") or True
        self.launcher.find_window = lambda n, ws: None
        with patch.object(self.ex, "_until", lambda met, secs, every=0.1: next((got for _ in range(20) if (got := met()) or time.sleep(0.05)), 0)):
            for page in ("ms-settings:display", "ms-settings-wifi:"):
                self.assertTrue(self.do(f'open "{page}"').ok, page)

    def test_what_has_the_keyboard_is_not_asked_for_every_key_among_files(self):
        self.w.open(1, "资料", cls="CabinetWClass", process="explorer.exe")
        asked = []
        real = self.w.focused_type
        self.w.focused_type = lambda: asked.append(1) or real()
        count = lambda key: (asked.clear(), self.do(f"key {key}"), len(asked))[2]  # noqa: E731
        among_files = count("ctrl+shift+n")
        self.w.open(1, "资料", process="app.exe")
        self.assertEqual(among_files, count("ctrl+shift+n"))


class TakingBack(Desk):
    """"回退": Undo in the window it was done in, and a look at what became of it."""

    def task(self, *lines, **more):
        self.ex.begin()
        self.assertTrue(self.do(*lines).ok)
        typed = [t for op, body, _ in self.ex.journal if op == "type" for t in body.replace("\t", "\n").split("\n") if len(t) > 1]
        return {"journal": list(self.ex.journal), "tokens": typed, "pre": ("", 0, ""), "caret": self.ex.caret, **more}

    def back(self, h, times=None):
        self.w.pressed.clear()
        self.ex.begin()
        self.ex.return_to(1)
        self.looks, got = self.w.looked, self.ex.undo(h, times)
        self.looks = self.w.looked - self.looks
        return got, self.w.keys.count("ctrl+z")

    def test_every_box_that_was_filled_is_empty_again(self):
        """One Undo emptied the second box; the first still held the name, and it said all was as before."""
        self.w.on["text"] = lambda: self.w.events.note(0x800E, {1}, ("v",))
        a, b = self.w.put("姓名", "edit"), self.w.put("电话", "edit", rect=(100, 300, 300, 330))
        steps = [b, a]
        h = self.task('click edit "姓名"', 'type "张三丰"', 'click edit "电话"', 'type "13800138000"')
        self.w.on["ctrl+z"] = lambda: steps and setattr(self.w.st(steps.pop(0)), "value", "")
        self.assertEqual(self.back(h), ("done", 2))
        self.w.st(a).value, steps[:] = "张三丰", []                      # it cannot be taken back
        self.w.st(b).value = "13800138000"
        self.assertEqual(self.back(h)[0], "unclear")

    def test_a_window_that_does_not_answer_proves_nothing(self):
        a = self.w.put("备注", "edit")
        h = self.task('click edit "备注"', 'type "甲方乙方"')
        self.w.on["ctrl+z"] = lambda: setattr(self.w, "mute", True)
        self.assertEqual(self.back(h)[0], "unclear")
        self.assertEqual(self.w.st(a).value, "甲方乙方")
        self.ex.begin()
        self.ex.look()
        out = self.ex.run(parse('expect gone "上传中" 1'))
        self.assertFalse(out.ok)
        self.assertIn("does not answer", out.note)

    def test_when_the_count_is_known_it_looks_once(self):
        cell = self.w.put("B2", "edit", value="")
        h = self.task('click edit "B2"', 'type "归档"')
        left = [1, 1, 1]
        self.w.on["ctrl+z"] = lambda: (left.pop(), left or setattr(self.w.st(cell), "value", ""))
        self.assertEqual(self.back(h, 3), ("done", 3))
        self.assertEqual(self.looks, 1)

    def folder(self, *steps, takes=0.15, late=0.0):
        """Explorer: each step is what the list shows after one more change. It takes one back in its own time, and a Ctrl+Z before that is lost."""
        self.w.open(1, "资料", cls="CabinetWClass", process="explorer.exe")
        self.busy, self.steps, self.shows = 0.0, list(steps), {}

        def show():
            now = self.steps[-1]
            for name in set(self.shows) | set(now):
                if name in now and name not in self.shows:
                    self.shows[name] = self.w.put(name, "item")
                elif name in self.shows:
                    self.w.st(self.shows[name]).alive = name in now
            self.w.events.note(0x8002, {1}, ("list",))

        def back():
            if time.monotonic() < self.busy or len(self.steps) == 1 or self.deaf:
                self.deaf = max(0, self.deaf - 1)
                return
            self.busy = time.monotonic() + takes
            threading.Timer(takes, lambda: (self.steps.pop(), late or show())).start()
            if late:
                threading.Timer(takes + late, show).start()

        self.deaf = 0
        self.w.settle = lambda *a, **k: time.sleep(0.05) or "quiet"      # what it shows in between is not yet it
        show()
        self.w.on["ctrl+z"] = back
        self.ex.look()
        return {"journal": [], "tokens": ["素材"], "pre": ("", len(steps[0]), "explorer.exe"), "caret": (0, None)}

    def test_explorer_is_given_the_time_to_take_back_each_change(self):
        """Seen live: "stop" fell on a folder that had just been made. The third Ctrl+Z came before the second had worked, and it was left over."""
        old = ["合同.txt"]
        steps = (old, [*old, "新建文件夹"], [*old, "素材"], [*old, "素材", "新建文件夹"])
        h = self.folder(*steps)
        self.assertEqual(self.back(h, 3), ("done", 3))
        self.assertEqual(self.steps, [old])
        h = self.folder(*steps)
        self.deaf = 1                                                    # one is lost all the same: seen, and pressed again
        self.assertEqual(self.back(h, 3), ("done", 4))
        self.assertEqual(self.steps, [old])
        h = self.folder(["旧的"], *steps)                                 # what was there before the request is not touched
        h["pre"] = ("", 1, "explorer.exe")
        self.assertEqual(self.back(h, 3), ("done", 3))
        self.assertEqual(self.steps, [["旧的"], old])

    def test_a_window_that_is_late_is_no_reason_to_press_undo_again(self):
        """Seen on a Mac: folders that Undo had taken away stood in the window on, and what the person had done before went as well."""
        for deaf in (0, 1):                                              # one that is lost is pressed again as before
            h = self.folder(["旧的"], ["合同.txt"], ["合同.txt", "素材"], takes=0.05, late=5.0)
            h["pre"], self.deaf = ("", 1, "explorer.exe"), deaf
            with patch.object(executor.folders, "place", lambda h: "D:/资料"), \
                    patch.object(executor.folders, "names", lambda path: frozenset(self.steps[-1])):
                self.assertEqual(self.back(h, 1), ("done", 1 + deaf))      # (and the disk knows that it is done)
            self.assertEqual(self.steps, [["旧的"], ["合同.txt"]])

    def test_a_name_that_is_gone_again_does_not_bring_back_what_was_deleted(self):
        """Seen on a Mac: one file deleted, one renamed. The new name was gone after one Undo, "done" it said, and the deleted one stayed in the bin."""
        f = "explorer.exe"
        name = [("click", "合同", f), ("key", "f2", f), ("type", "素材\n", f)]
        for more in ([("click", "旧的", f), ("key", "delete", f)], [("drag", "旧的", f)], [("click", "旧的", f), ("key", "ctrl+x", f), ("key", "ctrl+v", f)],
                     [("rclick", "旧的", f), ("click", "删除(D)", f)], [("click", "旧的", f), ("key", "ctrl+x", f), ("click", "粘贴", f)]):
            h = self.folder(["旧的", "合同.txt"], ["合同.txt"], ["素材.txt"])
            h["journal"] = more + name
            self.assertEqual(self.back(h), ("", 0), more)                  # it is for the model, which is told how many there were
            self.assertEqual(undo_count(h["journal"], guess=True), 2, more)
        for more in ([], [("key", "delete", f)], [("key", "backspace", f)]):         # a name alone, also where the old one was emptied first
            h = self.folder(["合同.txt"], ["素材.txt"], takes=0.0)
            h["journal"] = name[:2] + more + name[2:]
            self.assertEqual(self.back(h), ("done", 1), more)
        own = [("click", "放到这里", f)]                                    # what only the menus of another system are called
        self.assertEqual(undo_count(own + name, guess=True), 1)
        with patch.object(executor.system, "MOVES", re.compile("放到这里")):
            self.assertEqual(undo_count(own + name, guess=True), 2)

    def word(self):
        """A document as Word shows it: what is in it is not listed, but it tells what stands before the caret."""
        page = self.w.put("Page 1 content", "document", ctype=executor.effects.DOCUMENT)
        self.w.kb, self.w.process, self.steps = page, "WINWORD.EXE", ["本周进度如下"]
        self.w.text_before_caret = lambda n: self.steps[-1][-n:]
        put = lambda s: self.steps.append(self.steps[-1] + s)  # noqa: E731
        self.w.on["enter"] = lambda: put("\r")
        self.w.on["text"] = lambda: (put(self.w.typed[-1][1]), setattr(self.w.st(page), "value", None))
        self.w.on["ctrl+z"] = lambda: len(self.steps) > 1 and self.steps.pop()

    def test_a_document_is_asked_what_stands_before_the_caret(self):
        self.word()
        h = self.task("key enter", 'type "预算还没批"')
        self.assertEqual(self.back(h), ("done", 2))
        self.assertEqual(self.steps, ["本周进度如下"])

    def test_words_that_were_deleted_first_are_not_forgotten(self):
        """"把这段换成……": the new words were gone after one Undo, "done" it said, and what had been cut out was not back."""
        self.word()
        self.w.on["delete"] = lambda: self.steps.append("")
        for first in ("key delete",):
            h = self.task(first, 'type "预算还没批"')
            self.assertEqual(self.back(h)[0], "", first)

    def test_what_they_wrote_there_before_stays_though_the_caret_was_elsewhere(self):
        """Seen on a Mac: "add this at the end" with the caret at the top. The program had not yet gone to the end when it was asked where the caret is;
        after Undo it was not there again, and two more took their own words."""
        for more in ((), ("key enter",)):
            self.word()
            self.steps.append("本周进度如下，已完成")                         # that was the person
            top = [""]
            self.w.text_before_caret = lambda n: top[0] if top else self.steps[-1][-n:]
            text, enter = self.w.on["text"], self.w.on["enter"]
            self.w.on["text"], self.w.on["enter"] = lambda: (top.clear(), text()), lambda: (top.clear(), enter())
            h = self.task("key ctrl+end", *more, 'type "预算还没批"')
            self.assertEqual(self.back(h), ("done", 1 + len(more)))
            self.assertEqual(self.steps, ["本周进度如下", "本周进度如下，已完成"])

    def test_quotes_and_line_ends_of_the_document_cost_them_no_words(self):
        """Word had put its own quotes for what was typed, or the lines above ended in two characters: it was not known again, and Undo went on into
        what they had written themselves."""
        for theirs, ours in (("Weekly report, done by me", "The budget isn't approved yet, send me your comments by Friday"), ("\r\n".join(f"第{i}行写了些什么" for i in range(20)), "预算还没批"),
                             ("本周进度如下，已完成", 'teh "重点"：预算还没批，请各位在周五之前把意见发给我')):
            self.word()
            self.steps[:] = ["更早", theirs]
            top = [""]                                             # the caret was not yet where it was told to go
            self.w.text_before_caret = lambda n: top[0] if top else self.steps[-1][-n:]
            text = self.w.on["text"]
            self.w.on["text"] = lambda: (top.clear(), text())
            h = self.task("key ctrl+end", Command("type", text=ours))
            self.steps.append(self.steps.pop().replace("isn't", "isn’t").replace('"重点"', "“重点”").replace("teh", "the"))
            self.back(h)
            self.assertEqual(self.steps, ["更早", theirs])

    def test_a_first_word_that_was_corrected_does_not_end_it_half_way(self):
        """Word made "Hello" of "hello", which is a step of its own: then the first word was "gone", and "hello " stayed."""
        self.word()
        self.steps[:] = ["更早", "Weekly report\r"]
        ours = "hello everyone, please send me your comments by Friday"
        self.w.on["text"] = lambda: (self.steps.extend("Weekly report\r" + s for s in ("hello ", "Hello ", "Hello" + ours[5:])), setattr(self.w.st(self.w.kb), "value", None))
        h = self.task(Command("type", text=ours))
        self.assertEqual(self.back(h), ("done", 3))
        self.assertEqual(self.steps, ["更早", "Weekly report\r"])

    def test_a_document_they_write_in_meanwhile_is_left_to_the_model(self):
        self.word()
        h = self.task("key enter", 'type "预算还没批"')
        undo = self.w.on["ctrl+z"]
        with patch.object(executor.person, "last", 0.0):
            self.w.on["ctrl+z"] = lambda: (undo(), time.sleep(0.02), setattr(executor.person, "last", time.monotonic()))
            self.assertEqual(self.back(h), ("", 1))
        self.assertEqual(h["pressed"], 1)

    def test_nothing_is_pressed_when_the_caret_was_moved(self):
        self.word()
        h = self.task("key enter", 'type "预算还没批"')
        self.steps.append("这是别的地方")
        self.assertEqual(self.back(h), ("", 0))


class Hazards(Desk):
    """What the first version was shown to get wrong (research/perc.txt), and that no other test here is about."""

    def test_a_cell_can_be_expected_to_hold_something(self):
        """Seen live: `expect "C2=\\"95\\""`, the way the cells are listed, was looked for as a text, for 5 s and in vain."""
        for i in range(40):
            self.w.put(f"{'ABCD'[i % 4]}{i // 4 + 1}", "row", ctype=T.DATA_TYPE, value="95" if i == 6 else "")
        self.assertTrue(self.do(r'expect "C2=\"95\"" 1').ok)
        self.assertTrue(self.do('expect "C2=95" 1').ok)
        self.assertEqual(self.do('expect "C3=95" 1').status, "missing")           # the value is there, but not in that cell

    def test_a_picture_of_a_table_is_not_the_table(self):
        """Seen live: the names could be read in the picture that was pasted into the report, and it passed for done."""
        self.w.put("周报.docx", "document", ctype=effects.DOCUMENT, rect=(0, 100, 1000, 1000))
        self.w.writing = ("周报\n本周进度如下[picture]", "", "")
        at = [500, 400]
        self.w.add_screen_text = lambda snap, region=None: snap.elements.append(P.Element(0, "text", "陈静", (at[0], at[1], at[0] + 40, at[1] + 20), zone="screen")) or 1
        out = self.do('expect "陈静" 1')
        self.assertEqual(out.status, "missing")
        self.assertIn("as a picture", out.note)
        self.w.writing = ("周报\n项目 | 陈静 | 10", "", "")
        self.assertTrue(self.do('expect "陈静" 1').ok)
        self.w.writing, at[1] = ("周报", "", ""), 40                          # a ribbon that is drawn is no part of the document
        self.assertTrue(self.do('expect "陈静" 1').ok)
        self.w.writing, at[1] = ("周" * P.AROUND, "", ""), 400                    # and of a long one only a part is known
        self.assertTrue(self.do('expect "陈静" 1').ok)

    def test_a_copy_is_waited_for_until_all_of_it_is_there(self):
        """Seen live: Excel empties the clipboard, puts a picture there and then the cells; the paste got the picture."""
        w, put = self.w, []
        w.forms = 0

        def fill():
            for k in range(1, 6):
                time.sleep(0.03)
                w.clip += 1
                w.forms += k > 1                                              # emptied first
                put.append(time.monotonic())
        w.on["ctrl+c"] = lambda: threading.Thread(target=fill, daemon=True).start()
        self.assertTrue(self.do("key ctrl+c").ok)
        self.assertEqual(len(put), 5)

    def test_a_save_that_was_not_heard_is_done_again(self):
        """Seen live: Excel was still busy with the click before, Ctrl+S got lost, and the task was called done."""
        for heard, presses, refused in ((1, 1, False), (2, 2, False), (9, 2, True)):
            with self.subTest(heard=heard):
                w = self.w
                w.on_disk, before = False, len(w.keys)
                w.on["ctrl+s"] = lambda: setattr(w, "on_disk", len(w.keys) - before >= heard)
                self.assertTrue(self.do("key ctrl+s").ok)
                self.assertEqual(len(w.keys) - before, presses)
                self.assertEqual("ctrl+s" in self.ex.may_finish(), refused)

    def test_a_save_that_asks_for_a_name_is_pressed_once(self):
        self.w.on_disk = False
        self.w.on["ctrl+s"] = lambda: threading.Timer(0.6, lambda: self.w.open(2, "保存此文件")).start()
        self.do("key ctrl+s")
        self.assertEqual(self.w.keys, ["ctrl+s"])
        self.assertIn("保存此文件", self.ex.may_finish())

    def test_nothing_old_is_pasted_when_the_copy_did_not_work(self):
        """Seen live: Excel had not copied yet when Word came forward, and a table of half an hour before went into the report."""
        self.w.deaf = 9
        out = self.do("key ctrl+c", "key ctrl+v")
        self.assertEqual(out.status, "failed")
        self.assertIn("Nothing was copied", out.note)
        self.assertEqual(self.w.keys, ["ctrl+c", "ctrl+c"])
        self.w.deaf = 1                                                     # busy the first time
        self.assertTrue(self.do("key ctrl+c", "key ctrl+v").ok)
        self.assertEqual(self.w.keys[2:], ["ctrl+c", "ctrl+c", "ctrl+v"])
        self.w.deaf = 9                                                     # cutting twice could cut something else
        self.assertEqual(self.do("key ctrl+x").status, "failed")
        self.assertEqual(self.w.keys[5:], ["ctrl+x"])
        self.w.classes[1] = "ConsoleWindowClass"                            # there it stops what is running
        self.assertTrue(self.do("key ctrl+c").ok)

    @unittest.skipUnless(sys.platform == "win32", "windows of Explorer")
    def test_the_folder_they_work_in(self):
        """A new list made out of 名单.xlsx went into the user's documents, not beside it."""
        from unittest import mock
        from types import SimpleNamespace as N
        from spacedive import folders
        wins = [N(hwnd=1, title="工作簿2 - Excel"), N(hwnd=2, title="别的 - 文件资源管理器"), N(hwnd=3, title="作业 - 文件资源管理器"), N(hwnd=4, title="名单.xlsx - Excel")]
        inside = {2: "D:/别的", 3: "D:/作业"}
        there = {"D:/别的": {"名.xlsx", "照片.jpg"}, "D:/作业": {"名单.xlsx", "作业-张敏.txt"}}
        with mock.patch.object(P, "list_windows", return_value=wins), mock.patch.object(P, "window_class", side_effect=lambda h: "CabinetWClass" if h in inside else "XLMAIN"), \
                mock.patch.object(folders, "place", side_effect=lambda h, secs=1: inside[h]), mock.patch.object(folders, "names", side_effect=there.get):
            self.assertEqual(self.ex._where_they_work(), "D:/作业")
            wins[3].title = "名单 - Excel"                    # the ending is hidden
            self.assertEqual(self.ex._where_they_work(), "D:/作业")
            wins[3].title = "名单汇总.xlsx - Excel"
            self.assertEqual(self.ex._where_they_work(), "")

    def test_a_file_that_is_open_did_not_move(self):
        """Two files were cut, one of them open in Excel: the other came over, the folder showed it, and "done" was said while Windows asked."""
        import tempfile
        from unittest import mock
        from spacedive import folders
        self.w.classes[1], self.w.process = "CabinetWClass", "explorer.exe"
        with tempfile.TemporaryDirectory() as d:
            files = [os.path.join(d, n) for n in ("一月.xlsx", "二月.xlsx")]

            def cut_and_paste(gone, holders):
                for f in files:
                    open(f, "w").close()
                self.w.on["ctrl+v"] = lambda: ([os.remove(f) for f in gone], self.w.put(f"来了{len(self.w.now)}", "item"))
                with mock.patch.object(folders, "chosen", return_value=files), mock.patch.object(folders, "held_by", side_effect=lambda p: holders.get(p, [])):
                    return self.do("key ctrl+x", "key ctrl+v")
            out = cut_and_paste(files[:1], {files[1]: ["Microsoft Excel"]})
            self.assertEqual(out.status, "failed")
            self.assertIn('"二月.xlsx" is open in Microsoft Excel', out.note)
            self.assertNotIn("一月", out.note)
            self.assertTrue(cut_and_paste(files, {}).ok)
            self.assertTrue(cut_and_paste(files[:1], {}).ok)               # still on its way, and nobody has it open
            self.w.on["ctrl+v"] = lambda: self.w.put("来了", "item")
            self.assertTrue(self.do("key ctrl+c", "key ctrl+v").ok)         # copied: they stay where they are

    @unittest.skipUnless(sys.platform == "win32", "asks Windows who has a file open")
    def test_who_has_a_file_open(self):
        import tempfile
        from spacedive import folders
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "二月.xlsx")
            with open(p, "w"):
                self.assertTrue(folders.held_by(p))
            self.assertEqual(folders.held_by(p), [])

    def test_two_lines_do_not_run_into_one(self):
        """The line that is replaced is chosen with its end, where that is given: then what comes in its place has to bring one."""
        for old, new, chosen in (("旧的一行\n", "新的一行", "旧的一行"), ("旧的一行\n", "新的一行\n", "旧的一行\n"), ("\n旧的一行", "新的一行", "旧的一行"),
                                 ("\n旧的一行\n", "\n新的一行", "\n旧的一行"), ("旧的一行\n", "", "旧的一行\n"), ("旧的一行", "新的一行", "旧的一行")):
            asked = []
            with patch.object(self.ex.per, "choose", lambda w: asked.append(w) or ("missing", ""), create=True):
                self.do(Command("replace", name=old, text=new))
            self.assertEqual(asked, [chosen], (old, new))

    def test_a_draft_that_enter_did_not_send_is_not_sent(self):
        """Enter only began a new line there (it sends with Ctrl+Enter), and the draft itself passed for the message."""
        self.w.names[1], self.w.process = "Telegram Web - Google Chrome", "chrome.exe"
        box = self.w.put("输入消息", "edit")
        self.w.on["enter"] = lambda: setattr(self.w.st(box), "value", self.w.st(box).value + "\n")
        out = self.do('click edit "输入消息"', 'type "明天见"', "key enter", 'expect "明天见" 1')
        self.assertEqual(self.asked, ["发送「明天见」"])
        self.assertFalse(out.ok)
        self.assertIn("still stands in the box", out.note)
        self.w.st(box).value = "明天见"
        self.w.on["enter"] = lambda: (setattr(self.w.st(box), "value", ""), self.w.put("明天见", "text", rect=(900, 40, 990, 70)))
        self.assertTrue(self.do("key enter", 'expect "明天见" 1').ok)

    def test_a_title_that_changes_by_itself_does_not_prove_the_typing(self):
        self.w.put("评论", "edit", value="")
        self.w.swallow = True
        self.w.on["text"] = lambda: self.w.names.__setitem__(1, "加载完成 - 站点")
        self.assertFalse(self.do('click edit "评论"', 'type "很好"').ok)
        self.w.names[1] = "notes.py - project"
        self.w.on["text"] = lambda: self.w.names.__setitem__(1, "● notes.py - project")
        self.assertTrue(self.do('click edit "评论"', 'type "很好"').ok)

    def test_our_own_bar_in_front_is_no_window_that_was_left(self):
        """A request typed into the bar: ctrl+l brings the browser forward, and what follows belongs into the address box."""
        self.w.names[OURS] = "spacedive"
        box = self.w.put("地址和搜索栏", "edit")
        self.w.on["ctrl+l"] = lambda: (setattr(self.w, "fg", 1), setattr(self.w, "kb", box))
        self.ex.new_batch()
        self.ex.snap = self.w.snapshot(1)
        self.ex.dirty = False
        self.w.fg = OURS
        self.assertTrue(self.ex.run(parse("key ctrl+l")).ok)
        self.assertTrue(self.ex.run(parse('type "天气"')).ok)

    def into_the_bar(self):
        """They click into our own bar and type there; it stays open and keeps the keyboard until a window is brought forward."""
        self.w.names[OURS] = "spacedive"
        kb, front = self.w.kb, World.focus_window
        self.w.fg, self.w.kb = OURS, None

        def focus(h):
            if self.w.fg == OURS and h != OURS:
                self.w.kb = kb
            return front(self.w, h)
        self.w.focus_window = focus

    def test_a_yes_typed_into_our_own_bar_is_a_yes(self):
        """It kept the keyboard, so what has it was "not what the user said yes to", and the same question came again."""
        for lines in (('type "明天见"', "key enter"), ('type "明天见"', 'confirm "发给小李：明天见"', "key enter")):
            with self.subTest(len(lines)):
                self.setUp()
                self.w.names[1], self.w.process = "微信", "weixin.exe"
                self.w.kb = box = self.w.put("输入消息", "edit")
                self.w.on["enter"] = lambda: setattr(self.w.st(box), "value", "")
                self.control.ask = lambda text, rect=None: self.asked.append(text) or self.into_the_bar() or True
                self.assertTrue(self.do(*lines).ok)
                self.assertEqual((self.w.pressed, len(self.asked)), ([(1, "enter")], 1))

    def test_and_so_it_is_when_the_request_was_typed_there_too(self):
        self.w.kb = row = self.w.put("第二行", "item")
        self.w.on["delete"] = lambda: self.w.gone(row)
        self.into_the_bar()
        self.ex.new_batch()
        self.ex.snap = self.w.snapshot(1)
        self.ex.dirty = False
        self.assertTrue(self.ex.run(parse('confirm "删除「第二行」"')).ok)
        self.assertTrue(self.ex.run(parse("key delete")).ok)
        self.assertEqual(self.w.pressed, [(1, "delete")])

    def test_but_not_for_another_box_they_went_to_before(self):
        self.w.names[1], self.w.process = "微信", "weixin.exe"
        self.w.kb, other = self.w.put("输入消息", "edit"), self.w.put("搜索", "edit")

        def ask(text, rect=None):
            self.w.kb = other
            self.into_the_bar()
            return True
        self.control.ask = ask
        self.assertEqual((self.do('type "明天见"', "key enter").status, self.w.pressed), ("stale", []))

    def test_the_keyboard_is_not_taken_from_someone_who_is_typing_there(self):
        """Nobody has said yes to anything: what they type into the bar would end up in the document."""
        self.w.kb = self.w.put("标题", "edit")
        self.assertTrue(self.do('type "甲"').ok)
        self.into_the_bar()
        self.assertFalse(self.ex.run(parse('type "乙"')).ok)
        self.assertEqual((self.w.typed, self.w.fg, self.ex.fg_mark), ([(1, "甲")], OURS, 1))

    def test_undo_does_not_end_in_a_name_box_that_was_left_open(self):
        """Seen live: "停" came right after ctrl+shift+n, and the box for the new folder's name took all the Ctrl+Z."""
        self.w.classes[1], self.w.process = "CabinetWClass", "explorer.exe"
        self.w.kb = self.w.put("新建文件夹", "edit")
        self.ex.return_to(1)
        self.assertEqual(self.w.keys, ["esc"])
        self.w.classes[1] = "Notepad"
        self.ex.return_to(1)
        self.assertEqual(self.w.keys, ["esc"], "a document is no name box")

    def test_the_name_wins_over_a_number_that_does_not_fit(self):
        for name, other in (("OK", "Book"), ("Save as", "Save"), ("Delete", "Delete all"), ("报告1", "报告10"), ("Send", "Resend code")):
            self.w.put(other, "item")
            right = self.w.put(name, "item")
            self.w.does[name] = lambda: self.w.events.note(0x8000, {1}, ("x",))
            n = right.key[0] - 2                                            # the number of the other one
            self.assertTrue(self.do(f'click "{name}" #{n}').ok, name)
            self.assertEqual(self.w.hits[-1], name)

    def test_nothing_that_only_looks_like_it_is_taken(self):
        for name, there in (("Save", "Don't Save"), ("订阅", "取消订阅"), ("照片 1", "照片 10"), ("1.5", "15")):
            self.w.put(there)
            self.assertEqual(self.do(f'click "{name}"').status, "missing", name)
        self.assertEqual(self.w.hits, [])

    def test_what_is_covered_or_greyed_out_by_now_is_not_clicked(self):
        w = self.w
        e = w.put("提交")
        for change, said in ((lambda: setattr(w, "window_at", lambda x, y: 7), 'is over "提交"'),
                             (lambda: setattr(w.st(e), "enabled", False), "greyed out")):
            self.ex.new_batch()
            self.ex.look()
            change()
            out = self.ex.run(parse('click "提交" #0'))
            self.assertEqual((out.ok, w.hits), (False, []))
            self.assertIn(said, out.note)
            w.__dict__.pop("window_at", None)

    def test_words_read_off_the_screen_are_read_again_before_the_click(self):
        w = self.w
        words = P.Element(0, "text", "开始游戏", (700, 700, 800, 740), zone="screen")
        for there in (False, True):
            self.ex.new_batch()
            self.ex._saw(P.Snapshot(1, "App", "app.exe", (0, 0, 2000, 2000), [words], 0.0))
            w.still_there = lambda e: there
            out = self.ex.run(parse('click "开始游戏" #0'))
            self.assertEqual(("left", 1, 750, 720) in w.log, there, out.note)
            self.assertNotEqual(out.status, "ok")                           # (nothing came of it either time)


# ---------------------------------------------------------------------------- finding it, and using it
class Clicking(Desk):
    def test_it_lands_where_the_control_is_at_the_moment_of_the_click(self):
        w, e = self.w, self.w.put("赞")
        w.does["赞"] = lambda: setattr(w.st(e), "name", "已赞")
        self.ex._glide_to = lambda *a: setattr(w.st(e), "rect", (700, 700, 740, 720))       # it moves while the pointer is on its way
        out = self.do('click "赞" #0')
        self.assertEqual((out.status, out.effect.evidence, w.hits), ("ok", "state_changed", ["赞"]))
        self.assertIn(("left", 1, 720, 710), w.log)
        self.assertIn({"type": "click", "x": 720, "y": 710}, self.ev)

    def test_another_row_that_took_its_place_is_not_clicked(self):
        w = self.w
        e = w.put("photo 2", "item")
        w.does["photo 3"] = lambda: self.fail("that is another file")
        self.ex._glide_to = lambda *a: setattr(w.st(e), "name", "photo 3")
        out = self.do('dclick "photo 2" #0')
        self.assertEqual((out.status, w.hits), ("missing", []))

    def test_a_program_that_does_not_answer_is_not_clicked(self):
        w = self.w
        w.put("付")
        self.ex.look()
        w.probe = lambda e, secs=1.0: None
        self.assertEqual(self.ex.run(parse('click "付" #0')).status, "unknown")
        self.assertEqual(w.hits, [])

    def test_no_sign_is_unproved_and_done_once(self):
        self.w.put("下一步")
        out = self.do('click "下一步" #0')
        self.assertEqual((out.status, self.w.hits), ("unproved", ["下一步"]))
        self.assertIn("nothing on screen shows", out.note)
        self.assertEqual(self.ex.journal, [("click", "下一步", "app.exe")])      # it was sent: taking the task back has to know

    def test_the_same_button_again_and_again(self):
        """What the first digit changed is not "changing by itself" when the second one is pressed."""
        w = self.w
        w.put("7")
        show = w.put("0", "text")
        digits = lambda: setattr(w.st(show), "name", w.st(show).name + "7")      # noqa: E731
        w.does["7"] = lambda: (digits(), w.events.note(0x800C, {1}, ("display",)))
        self.assertTrue(self.do(*['click "7" #0'] * 4).ok)                # it reports that its display changed
        w.events.talks.clear()
        w.does["7"] = digits
        self.assertTrue(self.do(*['click "7" #0'] * 4).ok)                # and one that reports nothing (a page)
        self.assertEqual(len(w.hits), 8)

    def test_a_light_look_is_not_taken_for_how_it_was_before(self):
        w = self.w
        w.put("第 1 页", "text")
        w.events.talks.clear()
        self.ex.snap = P.Snapshot(1, "App", "app.exe", (0, 0, 9, 9), [], 0)       # what the agent makes do with for a shortcut
        w.on["alt+left"] = lambda: setattr(w.now[1], "name", "第 0 页")
        self.assertTrue(self.ex.run(parse("key alt+left")).ok)

    def test_a_name_is_waited_for_in_what_the_click_before_it_opened(self):
        w = self.w
        w.put("文件")
        w.put("保存")
        w.does["文件"] = lambda: w.menu(5, "另存为")
        w.does["另存为"] = lambda: (w.close(5), w.open(2, "另存为", "保存", "取消"))
        w.does["保存"] = lambda: w.close(w.fg) if w.fg == 2 else self.fail("the one in the toolbar")
        out = self.do('click "文件" #0', 'click menu "另存为"', 'click "保存"')
        self.assertEqual((out.status, w.hits, w.fg), ("ok", ["文件", "另存为", "保存"], 1))

    def test_a_number_from_the_old_look_still_finds_the_same_thing(self):
        w = self.w
        w.put("设置")
        w.put("删除行")
        w.put("删除行")
        third = w.now[3]
        w.does["设置"] = lambda: w.events.note(0x8000, {1}, ("x",))
        w.does["删除行"] = lambda: w.events.note(0x8000, {1}, ("y",))
        self.assertTrue(self.do('click "设置" #0', 'click "删除行" #2').ok)
        self.assertEqual([x[3] for x in w.log if x[0] == "left"][-1], sum(third.rect[1::2]) // 2)      # that row, not the one above it

    def test_several_of_that_name_come_back_with_what_tells_them_apart(self):
        for who in ("张三", "李四"):
            y = 100 * len(self.w.now) + 100
            self.w.put(who, "text", rect=(10, y, 90, y + 30))
            self.w.put("移除", rect=(400, y, 480, y + 30))
        out = self.do('click "移除"')
        self.assertEqual((out.status, len(out.candidates)), ("ambiguous", 2))
        self.assertIn('on the row of "李四"', out.candidates[1])
        self.assertIn("2 times", out.note)
        self.w.does["移除"] = lambda: self.w.gone(self.w.holds[1][3])
        self.assertTrue(self.do('click "移除" in "李四"').ok)

    def test_the_kind_counts(self):
        self.w.put("设置", "link")
        self.assertEqual(self.do('click button "设置"').status, "missing")
        self.assertEqual(self.w.hits, [])

    def test_missing_names_what_comes_closest(self):
        self.w.put("不保存")
        t0 = time.monotonic()
        out = self.do('click "保存"')
        self.assertEqual((out.status, self.w.hits), ("missing", []))
        self.assertIn("不保存", " ".join((out.note, *out.candidates)))
        self.assertLess(time.monotonic() - t0, 1.0)                       # nothing was done yet: nothing is on its way

    def test_maybe_goes_on_without_it_but_not_past_two(self):
        w = self.w
        w.put("继续")
        w.does["继续"] = lambda: w.st(w.holds[1][0]).__setattr__("name", "好了")
        self.assertTrue(self.do('maybe click "接受全部"', 'click "继续" #0').ok)
        self.assertEqual(w.hits, ["继续"])
        w.put("关闭")
        w.put("关闭")
        self.assertEqual(self.do('maybe click "关闭"').status, "ambiguous")

    def test_a_chat_window_that_comes_up_by_itself_is_left_alone(self):
        w = self.w
        w.put("新建")
        w.on["text"] = lambda: None
        self.ex.look()
        w.does["新建"] = lambda: w.events.note(0x8000, {1}, ("x",))
        self.assertTrue(self.ex.run(parse('click "新建" #0')).ok)
        w.open(3, "张三", "表情", process="WeChat.exe")
        self.assertEqual(self.ex.run(parse('click "表情"')).status, "stale")
        self.assertNotIn("表情", w.hits)

    def test_words_a_program_draws_itself_are_found_by_reading_the_screen(self):
        w = self.w
        w.put("画布")
        w.does["画布"] = lambda: w.events.note(0x8000, {1}, ("x",))
        read = lambda snap, region=None: snap.elements.append(P.Element(1, "text", "开始游戏", (700, 700, 800, 740), zone="screen")) or 1      # noqa: E731
        w.add_screen_text = read
        self.do('click "画布" #0', 'click "开始游戏"')
        self.assertIn(("left", 1, 750, 720), w.log)
        for n in "abc":
            w.put(n)
        self.assertEqual(self.do('click "继续游戏"').status, "missing")
        self.assertEqual(self.do('click "开始游戏"').status, "missing")     # a window with buttons of its own: that is only text in it

    def test_dragging(self):
        w = self.w
        a, b = w.put("a.txt", "item"), w.put("归档", "item")
        w.on["drag"] = lambda: w.gone(a)
        self.assertTrue(self.do('drag "a.txt" "归档"').ok)
        self.assertIn(("drag", 200, 55, 200, 95), w.log)
        w.put("b.txt", "item")
        w.st(b).name = "回收站"
        self.answer = False
        self.assertEqual(self.do('drag "b.txt" "回收站"').status, "refused")                 # that is a delete
        self.assertEqual(len([x for x in w.log if x[0] == "drag"]), 1)


    def test_a_new_document_is_told_by_its_name(self):
        for cls, title, new in (("XLMAIN", "Book1 - Excel", True), ("OpusApp", "Document2 - Word", True), ("PPTFrameClass", "演示文稿1 - PowerPoint", True),
                                ("NUIDialog", "Sign in to get started with Office", False), ("OpusApp", "周报 - Word", False), ("Main", "Document1 - Word", False)):
            self.w.classes[1] = cls
            self.assertEqual(executor.unnamed(SimpleNamespace(hwnd=1, title=title)), new, title)

    def test_a_click_on_save_is_proved_by_the_title_bar_of_office(self):
        """Seen live: nothing in the window of Word shows that Save was clicked, and the model was asked once more, 2.3 s."""
        w = self.w
        w.put("Save")
        for cls, title, says, status, least in (("OpusApp", "周报 - Word", [False, False, True], "ok", 0), ("OpusApp", "周报 - Word", [False], "unproved", 1.4),
                                                ("OpusApp", "Document1 - Word", [True], "unproved", 0), ("Main", "周报", [True], "unproved", 0)):
            with self.subTest(cls=cls, title=title, says=says):
                w.names[1], w.classes[1], left = title, cls, list(says)
                w.saved = lambda h: left.pop(0) if len(left) > 1 else left[0]  # noqa: B023
                began = time.monotonic()
                self.assertEqual(self.do('click "Save"').status, status)
                self.assertGreater(time.monotonic() - began, least)


class Switches(Desk):
    def test_it_is_read_first_and_never_flipped(self):
        w = self.w
        e = w.put("蓝牙", "checkbox", toggle=1)
        w.does["蓝牙"] = lambda: setattr(w.st(e), "toggle", 1 - w.st(e).toggle)
        out = self.do('turn on "蓝牙"')
        self.assertEqual((out.status, out.effect.changed, w.hits, self.ex.journal), ("ok", "it already was", [], []))
        self.assertTrue(self.do('turn off "蓝牙"').ok)
        self.assertEqual((w.st(e).toggle, w.hits), (0, ["蓝牙"]))
        self.assertEqual(self.ex.journal, [("turn", "off 蓝牙", "app.exe")])

    def test_it_is_not_said_to_be_on_when_it_did_not_go_on(self):
        self.w.put("蓝牙", "checkbox", toggle=0)
        self.assertEqual(self.do('turn on "蓝牙"').status, "unproved")

    def test_what_has_no_position_is_no_switch(self):
        self.w.put("蓝牙")
        out = self.do('turn on "蓝牙"')
        self.assertEqual((out.status, self.w.hits), ("unknown", []))
        self.assertIn("no switch", out.note)


# ---------------------------------------------------------------------------- the keyboard
class Keyboard(Desk):
    def setUp(self):
        super().setUp()
        self.box = self.w.put("正文", "edit", value="")
        self.w.kb = self.box

    def test_nothing_is_typed_when_the_window_does_not_come_to_the_front(self):
        w = self.w
        self.ex.look()
        w.open(2, "聊天")
        w.stuck.add(1)
        for line in ('type "密码"', "key enter"):
            self.ex.new_batch()
            out = self.ex.run(parse(line))
            self.assertEqual(out.status, "failed", line)
            self.assertIn("does not come to the front", out.note)
        self.assertEqual((w.typed, w.pressed), ([], []))

    def test_keys_do_not_go_into_what_just_came_up(self):
        w = self.w
        ways = {'click "插入"': lambda: w.open(2, "插入图片"), 'click "菜单"': lambda: w.menu(5, "删除"),
                "key ctrl+s": lambda: w.open(2, "另存为", cls="#32770"), "tap 50 60": lambda: w.open(2, "登录")}
        for line, then in ways.items():
            for keys in ('type "x"', "key enter"):
                with self.subTest(after=line, keys=keys):
                    w.names, w.fg, w.menus[:] = {1: "App"}, 1, []
                    w.holds = {1: [self.box]}
                    w.put(line.split('"')[1] if '"' in line else "画布")
                    w.typed.clear(), w.pressed.clear()
                    w.does = {n: then for n in ("插入", "菜单", "画布")}
                    w.on = {"ctrl+s": then}
                    self.ex.view = {"w": 500, "h": 500, "left": 100, "top": w.st(w.holds[1][-1]).rect[1] - 50, "win_w": 500, "win_h": 500}
                    out = self.do(line, keys)
                    self.assertEqual((out.status, w.typed, [k for k in w.keys if k != "ctrl+s"]), ("stale", [], []))
                    self.assertRegex(out.note, "a window came up|a menu or a list came up")

    def test_enter_after_drawing_is_no_failure(self):
        """Seen live, every time: nothing that can be read changes when Enter sets down the circle that was drawn in Paint. It was waited
        for 1.5 s, and the model was told that the key had done nothing."""
        w = self.w
        canvas = w.put("画布")
        w.kb, self.ex.view = None, {"w": 500, "h": 500, "left": 100, "top": w.st(canvas).rect[1] - 50, "win_w": 500, "win_h": 500}
        w.on["drag"] = lambda: setattr(w, "glimpse", lambda h: b"a circle")
        began = time.monotonic()
        self.assertTrue(self.do("swipe 50 60 90 70", "key enter").ok)
        self.assertLess(time.monotonic() - began, 1.2)
        self.assertEqual(w.keys, ["enter"])
        self.assertEqual(self.do('click "画布"', "key enter").status, "unproved")

    def by_place(self):
        """A program of which only the picture is known, and an Enter that brings up a window after a moment."""
        w = self.w
        canvas = w.put("画布")
        w.kb, self.ex.view = None, {"w": 500, "h": 500, "left": 100, "top": w.st(canvas).rect[1] - 50, "win_w": 500, "win_h": 500}
        w.does["画布"] = lambda: w.events.note(0x8000, {1}, ("x",))
        return w

    def test_what_a_key_brings_up_later_after_a_tap_is_seen(self):
        for then in ('type "明天三点开会"', "done"):
            with self.subTest(then):
                w = self.by_place()
                w.on["enter"] = lambda: Timer(0.6, lambda: w.open(2, "拒绝访问", "确定")).start()  # noqa: B023
                self.assertTrue(self.do("tap 50 60", "key enter").ok)
                if then == "done":
                    self.assertIn("拒绝访问", self.ex.may_finish())
                else:
                    self.assertEqual(self.ex.run(parse(then)).status, "stale")
                    self.assertEqual(w.typed, [])
                self.doCleanups()
                self.setUp()

    def test_a_key_after_a_tap_that_shows_nothing_is_not_the_end(self):
        """It is no failure, but nothing shows either that the form was sent."""
        self.by_place()
        self.assertTrue(self.do("tap 50 60", "key enter").ok)
        self.assertTrue(self.ex.may_finish())

    def test_a_file_that_was_tapped_and_deleted_has_to_be_gone(self):
        w = self.by_place()
        w.classes[1], self.control.ask = "Progman", lambda q: True
        self.assertEqual(self.do("tap 50 60", "key delete").status, "unproved")

    def test_a_picture_holds_when_the_popup_over_it_has_gone(self):
        """Seen live: the reminder was put away, and the tap that came next was refused, though the window was as it was in the picture."""
        w = self.w
        w.put("画布")
        top = w.st(w.holds[1][-1]).rect[1] - 50
        view = {"w": 500, "h": 500, "left": 100, "top": top, "win_w": 500, "win_h": 500}
        w.does["稍后"] = lambda: w.close(2)
        for pictured, status in (((1, P.window_rect(1), view), "ok"), ((1, (1, 2, 3, 4), view), "stale"), (None, "stale")):
            w.open(2, "提醒", "稍后")
            w.does["画布"], self.ex.view, self.ex.pictured = (lambda: w.events.note(0x8000, {1}, ("x",))), None, pictured
            self.assertEqual(self.do('click "稍后"', "tap 50 60").status, status)
        self.ex.view, self.ex.pictured = None, (1, P.window_rect(1), view)
        self.assertEqual(self.do("tap 50 60").status, "stale")                # planned on this very window: it may have been scrolled since

    def test_a_place_in_a_picture_is_no_good_once_they_have_scrolled_there(self):
        """They scrolled the chats by two rows while the model wrote its reply, and the message went to somebody else."""
        w = self.w
        w.put("付款")
        left, top = w.st(w.holds[1][-1]).rect[:2]
        w.does["付款"] = lambda: w.events.note(0x8000, {1}, ("x",))

        def tap(turned, guide=False):
            self.ex.new_batch()
            self.ex.look()
            self.ex.view = {"w": 500, "h": 500, "left": left - 50, "top": top - 50, "win_w": 500, "win_h": 500, "at": 10.0}
            self.ex.dirty, self.ex.guide_only = False, guide
            self.asked.clear(), w.log.clear(), self.ev.clear()
            with patch.object(executor.person, "turned", turned):
                return self.ex.run(parse("tap 60 60")).status, len(w.hits), len(self.asked), sum(e["type"] == "annotate" for e in self.ev)
        self.assertEqual(tap({1: 11.0}), ("stale", 0, 0, 0))                  # (nor are they asked about what lay there before)
        self.assertEqual(tap({1: 11.0}, guide=True), ("stale", 0, 0, 0))
        for turned in ({}, {1: 9.0}, {2: 11.0}):                              # before the picture, and in another window: that costs nothing
            self.assertEqual(tap(turned), ("ok", 1, 1, 0), turned)
            self.assertEqual(tap(turned, guide=True), ("ok", 0, 0, 1), turned)
        self.ex._glide_to = lambda *a: executor.person.turned.update({1: 11.0})      # while our pointer was on its way
        self.assertEqual(tap({}), ("stale", 0, 1, 0))

    def test_a_menu_that_needs_a_moment_is_waited_for(self):
        w = self.w
        w.put("更多")
        w.does["更多"] = lambda: w.events.note(0x8000, {1}, ("x",))
        self.ex.look()
        self.assertTrue(self.ex.run(parse('click "更多"')).ok)
        real, n = self.ex._shape, []

        def late():
            n.append(1)
            if len(n) == 2:
                w.menu(5, "删除")
            return real()

        self.ex._shape = late
        self.assertEqual(self.ex.run(parse("key enter")).status, "stale")
        self.assertEqual(w.pressed, [])

    def test_what_the_plan_named_is_part_of_the_plan(self):
        w = self.w
        w.put("打开")
        w.does["打开"] = lambda: w.open(2, "打开文件", ("文件名", "edit"))
        self.assertTrue(self.do('click "打开"', 'expect window "打开文件"', "key tab").ok)
        self.assertEqual(w.pressed, [(2, "tab")])
        w.close(2)
        self.assertTrue(self.do('click "打开"', 'click edit "文件名"', 'type "a.txt"').ok)
        self.assertEqual(w.typed, [(2, "a.txt")])

    def test_a_key_that_is_there_to_open_something(self):
        w = self.w
        w.on["win+r"] = lambda: (w.open(2, "运行", ("打开", "edit"), cls="#32770"), setattr(w, "kb", w.holds[2][0]))
        self.assertTrue(self.do("key win+r", 'type "notepad"').ok)
        self.assertEqual(w.typed, [(2, "notepad")])
        w.close(2)
        w.on["ctrl+n"] = lambda: w.open(3, "记事本", cls="#32770")         # "save the changes?"
        self.assertEqual(self.do("key ctrl+n", 'type "x"').status, "stale")

    def test_suggestions_under_a_box_do_not_stop_the_typing(self):
        w = self.w
        w.on["text"] = lambda: w.menus or w.menu(5, "上次搜的")
        self.assertTrue(self.do('type "天气"', "key tab").ok)

    def test_a_tip_is_not_a_menu(self):
        w = self.w
        w.put("粗体")
        w.does["粗体"] = lambda: (w.menus.append(77), w.events.note(0x8000, {1}, ("x",)))
        self.assertTrue(self.do('click "粗体"', 'type "x"').ok)

    def test_typing_is_read_back(self):
        out = self.do('type "你好，世界"')
        self.assertEqual((out.status, out.effect.evidence), ("ok", "value_matches"))
        self.w.swallow = True
        self.assertEqual(self.do('type "再见"').status, "unproved")

    def test_to_move_the_mouse_is_not_to_take_over(self):
        """The person's wish: "let it use its own mouse, and I go on using mine". A bump of the mouse stopped the whole task, and it
        waited for "go on"."""
        w, ex, them = self.w, self.ex, executor.person
        spot = [300, 300]
        w.cursor = lambda: tuple(spot)
        w.kb = w.put("B2", "edit", value="")
        with patch.multiple(them, works=True, last=0.0, moved=0.0):
            ex._task_started = 0.0
            w.on["text"] = lambda: (spot.__setitem__(0, 700), setattr(them, "moved", time.monotonic()))
            self.assertTrue(self.do('type "75"').ok)
            self.assertFalse(ex.user_touched())

    def test_a_click_in_the_middle_of_a_long_text_ends_it_there(self):
        """The rest went in where they had clicked."""
        w, ex, them = self.w, self.ex, executor.person
        w.kb = w.put("正文", "edit", value="")
        asked = []
        ex._alive = lambda: asked.append(1) or "resumed"
        with patch.multiple(them, works=True, last=0.0):
            ex._task_started = 0.0
            self.assertFalse(ex._between())
            self.assertEqual(asked, [])
            them.last = time.monotonic()
            self.assertTrue(ex._between())                   # it stood still until they said "go on", and does not go on typing blindly
            self.assertEqual(asked, [1])

    @unittest.skipUnless(sys.platform == "win32", "what Windows reports of its devices")
    def test_keys_in_our_own_bar_are_no_taking_over(self):
        from spacedive import person
        them = person.Person()
        with patch.object(person, "_window_in_front_is_ours", lambda: True):
            them.heard_key(0x41)
            self.assertEqual(them.last, 0.0)
        with patch.object(person, "_window_in_front_is_ours", lambda: False):
            them.heard_key(0x41)
            self.assertGreater(them.last, 0)
            self.assertEqual(them.wrote, them.last)
            written, them.last = them.wrote, 0.0
            down: set = set()
            with patch.object(person.user32, "GetAsyncKeyState", lambda k: 0x8000 if k in down else 0, create=True):
                for key, held, writes in ((0x20, 0x5B, False), (0x43, 0x11, True), (0x56, 0x11, True), (0x20, 0, True)):      # another input method; copied, pasted, a space
                    them.wrote, down = 0.0, {held}
                    them.heard_key(key)
                    self.assertEqual(bool(them.wrote), writes, (key, held))
            them.wrote, them.last = written, 0.0
            for key in (0x0D, 0x1B, 0x09, 0x26, 0x70):       # Return, Escape, Tab, an arrow, F1: nothing is written with them
                them.heard_key(key)
                self.assertEqual(them.wrote, written, key)

    @unittest.skipUnless(sys.platform == "win32", "what Windows reports of its devices")
    def test_our_hotkey_forgives_itself_and_nothing_before_it(self):
        from spacedive import person
        them = person.Person()
        with patch.object(person, "_window_in_front_is_ours", lambda: False), patch.object(person, "_window_under_pointer_is_ours", lambda: False):
            them.heard_mouse(0x1, 0)
            clicked = them.last = them.last - 1.0
            them.heard_key(0x44)
            them.pardon()
            self.assertEqual(them.last, clicked)
            them.heard_key(0x44)                             # (held down it comes again and again)
            self.assertEqual(them.last, clicked)
            for again in (0, 3):                             # they wrote right up to it: none of that is forgotten with the hotkey, whose key may have come more than once by then
                them = person.Person()
                for key in (0x42, 0x43, 0x46):
                    them.heard_key(key)
                    typed = them.last = them.last - 0.1
                was = dict(them.pressed)
                time.sleep(0.02)
                for _ in range(1 + again):
                    them.heard_key(0x44)
                them.pardon()
                self.assertEqual((them.last, them.pressed), (typed, was), again)
            them = person.Person()                           # (with nothing written before it, nothing has been written)
            them.heard_key(0x44)
            them.pardon()
            self.assertEqual(them.wrote, 0.0)

    @unittest.skipUnless(sys.platform == "win32", "what Windows reports of its devices")
    def test_the_wheel_is_heard_and_over_which_window(self):
        from spacedive import person, system
        them, t = person.Person(), time.monotonic() - 1
        with patch.object(person, "_under_pointer", lambda: 77), patch.object(person.user32, "GetAncestor", lambda h, how: 42, create=True), \
                patch.object(person, "_ours", lambda h: False), patch("spacedive.actions.person", them):
            them.heard_mouse(0, True)
            self.assertFalse(system.scrolled_since(t, 42))
            them.heard_mouse(0x400, 0)
            self.assertTrue(system.scrolled_since(t, 42))
            self.assertFalse(system.scrolled_since(t, 43))
            self.assertFalse(system.scrolled_since(time.monotonic() + 1, 42))
            self.assertEqual(them.last, 0.0)                 # to scroll is no taking over

    @unittest.skipUnless(sys.platform == "win32", "what Windows reports of its devices")
    def test_what_they_press_is_noted_for_the_undo_that_may_know_of_it(self):
        from spacedive import person, system
        them, t, at, keys = person.Person(), time.monotonic() - 1, [0], []
        them.works = True
        kinds = {1: ("explorer.exe", "CabinetWClass", 51), 2: ("explorer.exe", "CabinetWClass", 52), 3: ("explorer.exe", "Progman", 53),
                 4: ("explorer.exe", "Shell_TrayWnd", 53), 5: ("winword.exe", "OpusApp", 60), 6: ("winword.exe", "#32770", 60), 7: ("weixin.exe", "Main", 70), 8: ("app.exe", "Main", 0)}
        name = {pid: program for program, _, pid in kinds.values() if pid}
        said = lambda *hwnds: [h for h in hwnds if system.pressed_since(t, [h])]  # noqa: E731
        fake = Mock(GetAncestor=lambda h, how: h.value, GetForegroundWindow=lambda: at[0], GetAsyncKeyState=lambda k: -0x8000 if k in keys else 0)
        with patch("spacedive.actions.person", them), patch.object(person, "user32", fake), patch.object(person, "_under_pointer", lambda: at[0]), \
                patch.object(person, "_ours", lambda h: h == 9), patch.object(P, "window_pid", lambda h: kinds.get(h, ("", "", 0))[2]), \
                patch.object(P, "window_class", lambda h: kinds.get(h, ("", "", 0))[1]), patch.object(P, "process_name", lambda pid: name.get(pid, "")):
            def do(hwnd, key=0x41, *more):
                them.pressed, them.last = {}, 0.0
                at[0] = hwnd
                them.heard_key(key) if key else (them.heard_mouse(0x1, 0), them.heard_mouse(0x2, 0))
                return said(1, 2, 3, 5, 6, 7)
            for key in (0x41, 0):
                self.assertEqual(do(7, key), [7])
                self.assertEqual(do(5, key), [5, 6])         # a dialog is a part of its program, and so is another document
                self.assertEqual(do(6, key), [5, 6])
                for folder in (1, 2, 3):                     # these have one Undo together, whichever process they are in
                    self.assertEqual(do(folder, key), [1, 2, 3])
                self.assertEqual((do(4, key), do(9, key)), ([], []))             # the taskbar, and our own bar
                self.assertEqual(do(8, key), [1, 2, 3, 5, 6, 7])                 # where that was cannot be told
            keys.append(0x12)
            self.assertEqual((do(1, 0x09), them.last > 0), ([], True))           # Alt+Tab
            keys.clear()
            self.assertEqual((do(1, 0x1B), them.last > 0), ([], True))           # Escape, which is also how they stop us: it is a takeover all the same
            self.assertEqual(do(1, 0x09), [1, 2, 3])
            self.assertEqual((said(8), system.pressed_since(t), system.pressed_since(time.monotonic() + 1, [1])), ([8], True, False))
            do(7, 0)
            them.heard_mouse(0x1, 0)
            time.sleep(0.02)
            at[0] = 2
            them.heard_mouse(0, True)
            them.heard_mouse(0x2, 0)                         # a file from the chat, dropped into the folder
            self.assertEqual(said(1, 5, 7), [1, 7])
            do(1)
            them.last -= 1                                   # and our hotkey, pressed while a chat was in front, is none in there
            at[0] = 7
            them.heard_key(0x44)
            self.assertEqual(said(1, 7), [1, 7])
            them.pardon()
            self.assertEqual(said(1, 7), [1])
            do(5)
            for n in range(100, 400):                        # it is not kept for ever, and what is forgotten may have been anywhere
                them._note(n)
            self.assertEqual((len(them.pressed) < 60, said(1, 5)), (True, [1, 5]))
            them.works = False
            self.assertEqual((do(7), system.pressed_since(time.monotonic() + 1)), ([1, 2, 3, 5, 6, 7], False))          # nothing is heard

    def test_a_click_or_a_key_of_theirs_is(self):
        w, ex, them = self.w, self.ex, executor.person
        w.cursor = lambda: (640, 480)
        with patch.multiple(them, works=True, last=0.0):
            ex._task_started = 0.0
            them.last = time.monotonic()
            self.assertTrue(ex.user_touched())
            self.assertEqual(ex.touched_at, [640, 480])
            ex.go_on()                                       # they said "go on": that is forgiven
            ex.excused -= 0.4
            them.last = ex.excused
            self.assertFalse(ex.user_touched())
            ex.grace()                                       # what they did a moment before the task began was how they gave it
            them.last = time.monotonic()
            self.assertFalse(ex.user_touched())

    def test_what_they_do_by_hand_is_known_also_when_the_task_is_over(self):
        """It is about to be taken back then, and nothing of theirs may go with it."""
        from spacedive import system
        with patch("spacedive.actions.person") as them:
            for on in (True, False):
                system.at_work(on)
            them.listen.assert_called_once_with()

    def test_what_was_not_clicked_for_their_hand_is_looked_at_again(self):
        w = self.w
        w.put("画布"), w.put("发送")
        for line in ('click "发送"', "tap 60 60"):
            with patch.object(executor.person, "last", 0.0):
                self.ex.new_batch()
                self.ex.look()
                left, top = w.st(w.holds[1][0]).rect[:2]
                self.ex.view, self.ex.dirty = {"w": 500, "h": 500, "left": left - 50, "top": top - 50, "win_w": 500, "win_h": 500}, False
                w.click = lambda *a, **k: setattr(executor.person, "last", time.monotonic() + 0.02) or False
                out = self.ex.run(parse(line))
                self.assertEqual(out.status, "stale", line)
                self.assertIn("themselves", out.note)

    def test_a_button_they_hold_down_is_in_the_way_of_our_mouse_and_of_nothing_else(self):
        """They were dragging a file and said "点第三行": our click let go of it in the middle of the way. "音量大一点" need not wait for that."""
        w, ex, them = self.w, self.ex, executor.person
        box = w.st(w.put("发送")).rect
        w.does["发送"] = lambda: w.events.note(0x8000, {1}, ("x",))
        down, wait, later = [1], self.control.stand_still, []
        view = {"w": 500, "h": 500, "left": box[0] - 50, "top": box[1] - 50, "win_w": 500, "win_h": 500}

        def run(line, *meanwhile):
            """And what happens while it stands still, one after the other. At last somebody says "go on"."""
            def stand(asked):
                later[:] = [threading.Timer(0.25 * i, do) for i, do in enumerate((*meanwhile, self.control.go_on), 1)]
                got = wait(asked)
                [t.start() for t in later]
                return got
            ex.new_batch(), ex.look(), ex.grace(), w.log.clear(), self.ev.clear(), later.clear()
            ex.view, ex.dirty, down[:] = view, False, [1]
            with patch.object(self.control, "stand_still", stand):
                out = ex.run(parse(line))
            went = [t.is_alive() for t in later]             # what of that had not happened yet when it went on
            [t.cancel() for t in later]
            return out.status, len(w.hits), sum(e["type"] == "paused" for e in self.ev), sum(went)
        press = lambda: setattr(them, "last", time.monotonic())  # noqa: E731
        with patch.multiple(them, works=True, last=0.0), patch.object(them, "holds", lambda: bool(down)):
            for line in ("key volumeup", 'type "你好"'):
                self.assertEqual(run(line), ("ok", 0, 0, 0), line)
            self.assertEqual(run('click "发送"', down.clear), ("ok", 1, 1, 1))           # it goes on by itself once they have let go
            self.assertEqual(run("tap 60 60", down.clear), ("stale", 0, 1, 1))           # (what they dropped may lie there now)
            self.assertEqual(run('click "发送"', lambda: (down.clear(), press())), ("stale", 0, 1, 0))         # but they went on working there
            self.assertEqual(run('click "发送"', press, down.clear), ("stale", 0, 1, 0))
            self.assertEqual(run('click "发送"', lambda: (self.control.hold.set(), down.clear())), ("ok", 1, 1, 0))      # "wait" is not over with that
            down[:], ex._task_started, them.last = [1], time.monotonic() - 10, 0.0
            self.assertFalse(ex.user_touched())              # nor does it stop a model that is being waited for

    @unittest.skipUnless(sys.platform == "win32", "what Windows reports of its devices")
    def test_which_button_is_held_by_them(self):
        from spacedive import person
        them, down, ours = person.Person(), [1], [False]
        with patch.object(person, "user32", Mock(GetAsyncKeyState=lambda k: -0x8000 if k in down else 0, RegisterRawInputDevices=lambda *a: 1)), \
                patch.object(person, "_window_under_pointer_is_ours", lambda: ours[0]), patch.object(person, "undo_of", lambda h: 0):
            self.assertFalse(them.holds())                   # (it is down, and that is our own hand)
            them.heard_mouse(0x1, 0)
            them.heard_mouse(0, True)
            self.assertTrue(them.holds())
            them.heard_mouse(0x2, 0)
            self.assertFalse(them.holds())
            ours[0] = True
            them.heard_mouse(0x1, 0)                         # they move our own panel aside
            self.assertFalse(them.holds())
            ours[0] = False
            them._ask(0, True)                               # pressed before it was listened to
            self.assertTrue(them.holds())
            down.clear()                                     # let go of where we do not hear it
            self.assertFalse(them.holds())

    def test_where_it_is_not_heard_the_keys_that_are_down_have_to_do(self):
        w, ex = self.w, self.ex
        down = []
        with patch.multiple(executor.person, works=False, last=0.0), patch.object(executor, "user32", Mock(GetAsyncKeyState=lambda k: 0x8000 if k in down else 0)):
            ex._task_started = w.last_inject = 0.0
            self.assertFalse(ex.user_touched())
            down.append(0x41)
            self.assertTrue(ex.user_touched())
            w.last_inject = time.monotonic()                 # it may be one of ours that is still read as down
            self.assertFalse(ex.user_touched())

    def test_nobody_is_asked_while_our_own_hand_is_busy(self):
        w, ex = self.w, self.ex
        held, done = threading.Event(), threading.Event()

        def click():
            with w.hand:
                held.set()
                done.wait(2)
        with patch.multiple(executor.person, works=True, last=0.0):
            ex._task_started = 0.0
            t = threading.Thread(target=click)
            t.start()
            held.wait(2)
            executor.person.last = time.monotonic()
            self.assertFalse(ex.user_touched())
            done.set()
            t.join()
            self.assertTrue(ex.user_touched())

    def test_after_a_click_of_theirs_it_looks_again(self):
        """"张三" went into the box they had clicked: where the keyboard was had only been noted after their click."""
        w, ex, them = self.w, self.ex, executor.person
        w.kb = w.put("收件人", "edit", value="")
        for clicks, waited, want in ((True, False, "resumed"), (False, True, "ok"), (True, True, "resumed")):
            with patch.multiple(them, works=True, last=0.0):
                ex.excused = ex._task_started = 0.0
                self.control.resume.clear()
                if waited:
                    self.control.hold.set()
                if clicks:
                    them.last = time.monotonic()
                threading.Timer(0.15, lambda: (self.control.hold.clear(), self.control.resume.set())).start()
                self.assertEqual(ex._alive(), want, (clicks, waited))

    def test_a_clock_that_goes_on_is_no_proof(self):
        from spacedive import effects
        w = self.w
        w.put("分享")
        clock = w.put("00:01", "text")
        for busy, want in ((set(), "tree_changed"), ({("clock",)}, "none")):
            watch = effects._Watch(w, None, 1)
            watch.before = w.snapshot()
            watch.runs = bool(busy)
            w.st(clock).name = w.st(clock).name + "0"
            self.assertEqual(watch.compare()[0], want, busy)

    def test_text_does_not_end_up_in_a_search_box_by_accident(self):
        w = self.w
        find = w.put("Find", "edit", value="timeout")
        page = w.put("页面", "document", value="timeout = 63")
        w.on["ctrl+f"] = lambda: setattr(w, "kb", find)
        w.kb = find
        for lines in (["key escape", "key end", "key shift+left", 'type "83"'],):      # something else took the Escape
            out = self.do(*lines)
            self.assertEqual((out.status, w.typed), ("stale", []), lines)
            self.assertIn('"Find"', out.note)
        for lines in (["key ctrl+f", 'type "a"'], ['click edit "Find"', 'type "a"'], ["key escape", "key ctrl+f", 'type "a"']):
            w.typed.clear()
            self.assertTrue(self.do(*lines).ok, lines)
            self.assertEqual(w.typed, [(1, "a")])
        w.open(2, "提醒", "稍后")
        w.kb = None
        w.does["稍后"] = lambda: (w.close(2), setattr(w, "kb", find))                       # and there is the box again
        w.typed.clear()
        self.assertEqual((self.do('click "稍后"', 'expect window "App"', 'type "83"').status, w.typed), ("stale", []))
        w.on["esc"] = lambda: setattr(w, "kb", page)
        w.typed.clear()
        self.assertTrue(self.do("key escape", 'type "83"').ok)
        self.assertEqual(w.typed, [(1, "83")])

    def test_text_goes_into_the_search_box_the_plan_was_made_in(self):
        w = self.w
        find = w.put("搜索", "edit")
        w.kb = find
        self.assertTrue(self.do('type "天气"').ok)
        self.assertEqual(w.typed, [(1, "天气")])

    def test_typing_that_was_cut_short_is_reported(self):
        w = self.w
        w.on["text"] = lambda: (setattr(w, "cut", "focus"), w.open(2, "来电"))
        out = self.do('type "很长的一段话"')
        self.assertEqual(out.status, "failed")
        self.assertIn('After 3 of 6 characters "来电" came to the front', out.note)

    def test_a_table_is_checked_by_its_last_cell(self):
        w = self.w
        cell = w.put("B2", "edit", value="")
        w.on["text"] = lambda: (setattr(w, "kb", cell), setattr(w.st(cell), "value", "4"))
        self.assertTrue(self.do(r'type "1\t2\n3\t4"').ok)

    def test_a_program_may_make_a_capital_of_a_small_letter(self):
        w = self.w
        w.on["text"] = lambda: setattr(w.st(self.box), "value", "Hello there")
        self.assertTrue(self.do('type "hello there"').ok)

    def test_enter_in_a_document_is_seen_at_the_caret(self):
        w = self.w
        w.kb = w.put("第 1 页", "text", ctype=50030)                       # Word: a document whose text is only read at the caret
        w.near, w.on["enter"] = "标题", lambda: setattr(w, "near", "标题 ")
        t0 = time.monotonic()
        out = self.do("key enter")
        self.assertEqual((out.status, out.effect.evidence), ("ok", "state_changed"))
        self.assertLess(time.monotonic() - t0, 0.3)
        w.on.clear()
        self.assertTrue(self.do("key enter").ok)

    def test_keys_that_should_do_something_and_keys_that_need_not(self):
        out = self.do("key f12")
        self.assertEqual(out.status, "unproved")
        out = self.do("key ctrl+b")
        self.assertEqual((out.status, out.effect.evidence), ("ok", "none"))
        self.assertIn("nothing on screen changed", out.note)
        self.assertTrue(self.do("key right").ok)
        self.assertEqual(self.do("key hokuspokus").status, "unknown")

    def test_done_is_refused_while_an_unexplained_window_is_up(self):
        w = self.w
        w.put("保存")
        w.does["保存"] = lambda: w.open(2, "确认另存为", "是", "否")
        self.do('click "保存"')
        self.assertIn('"确认另存为"', self.ex.may_finish())
        self.do('click "否"')                                              # the next plan was written on that window
        w.close(2)
        self.assertEqual(self.ex.may_finish(), "")                        # what was there before may come to light

    def test_done_alone_is_about_what_is_there_now(self):
        self.w.open(2, "报告")
        self.ex.new_batch()
        self.ex.look()
        self.assertEqual(self.ex.may_finish(), "")

    def test_done_waits_for_a_window_that_is_slow_to_come(self):
        w = self.w
        w.put("导出")
        self.do('click "导出"')
        real, t0 = self.ex._shape, time.monotonic()
        self.ex._shape = lambda: (w.names.get(2) or time.monotonic() - t0 < 0.1 or w.open(2, "导出失败"), real())[1]
        self.ex._acted_at = t0
        self.assertIn("导出失败", self.ex.may_finish())

    def test_done_after_what_proved_itself_waits_for_nothing(self):
        self.do('type "你好"')
        t0 = time.monotonic()
        self.assertEqual(self.ex.may_finish(), "")
        self.assertLess(time.monotonic() - t0, 0.05)


# ---------------------------------------------------------------------------- the person's yes
class Asking(Desk):
    def test_a_risky_button_found_by_name_asks(self):
        w = self.w
        w.put("更多")
        w.does["更多"] = lambda: w.menu(5, "永久删除", "DeleteAll")
        self.answer = False
        self.assertEqual(self.do('click "更多"', 'click menu "永久删除"').status, "refused")
        w.menus.clear()
        self.assertEqual(self.do('click "更多"', 'click "DeleteAll"').status, "refused")
        self.assertEqual((self.asked, w.hits), (["永久删除", "Delete All"], ["更多", "更多"]))

    def test_so_does_maybe_and_turn_and_a_button_without_a_name(self):
        w = self.w
        w.put("清空")
        w.put("发布", "checkbox", toggle=0)
        w.put("\ue74d")                                                   # a picture of a dustbin
        self.answer = False
        self.ex.begin(risk="删除")
        for line in ('maybe click "清空"', 'turn on "发布"', "click #2"):
            self.assertEqual(self.do(line).status, "refused", line)
        self.assertEqual((self.asked, w.hits), (["清空", "发布", "删除"], []))

    def test_after_a_no_what_is_open_for_it_may_go(self):
        """system.given_up is told of a no, and of nothing else: not of a yes, of a stop, or of something else that was said instead."""
        w, told = self.w, []
        w.put("清空")
        stop, instead = lambda: self.control.stop.set(), lambda: setattr(self.control, "preempt", True)
        with patch.object(executor.system, "given_up", lambda ex, what: told.append((ex is self.ex, what))):
            for answer, meanwhile, want in ((False, None, [(True, "清空")]), (True, None, []), (False, stop, []), (False, instead, [])):
                told.clear()
                self.ex.begin(risk="删除")
                self.control.ask = lambda text, rect=None: (meanwhile and meanwhile(), answer)[1]        # noqa: B023
                self.do('click "清空"')
                self.assertEqual(told, want, (answer, meanwhile))
                self.control.stop.clear()
                self.control.preempt = False

    def test_what_was_open_when_it_began_is_noted_once(self):
        """A panel this task opened is there at the next look, and is no panel of theirs for that. One that they open in a pause is."""
        there = {1, 7}
        with patch.object(executor.system, "there_now", lambda: set(there)):
            self.ex.begin()
            there.add(8)
            self.w.open(8, "存储", "取消")
            for _ in range(2):
                self.ex.look()
                self.ex._planned_on(self.ex.snap)
            self.assertEqual(self.ex._theirs, {1, 7})
            self.assertIn(8, self.ex._mine)
            there.add(9)
            with patch.multiple(executor.person, works=True, last=time.monotonic()):
                self.ex.excused = self.ex._task_started = 0.0
                self.control.resume.clear()
                threading.Timer(0.1, lambda: (self.control.hold.clear(), self.control.resume.set())).start()
                self.assertEqual(self.ex._alive(), "resumed")
            self.assertEqual(self.ex._theirs, {1, 7, 9})
            self.ex.begin()
            self.assertEqual(self.ex._theirs, {1, 7, 8, 9})

    def box(self, says, *buttons, title="删除文件", words="把合同删了", on=None):
        """A box of Windows that asks something, and what they had said before."""
        w = self.w
        self.asked.clear()
        w.pressed.clear()
        w.hits.clear()
        self.ex.begin(words=words)
        w.open(2, title, (says, "text"), *buttons, cls="#32770")
        w.kb = next(e for e in w.holds[2] if e.name == (on or buttons[0]))

    def test_a_plain_yes_is_as_much_as_the_box_says(self):
        self.ex.cfg.review_all = False
        gone, bin_ = "确定要永久删除此文件吗？", "确定要把此文件放入回收站吗？"
        self.answer = False
        for says, asked in ((gone, ["永久删除"]), (bin_, [])):
            for line in ('click "是(Y)"', "key enter", "key alt+y"):
                self.box(says, "是(Y)", "否(N)")
                out = self.do(line)
                self.assertEqual((self.asked, out.status == "refused"), (asked, bool(asked)), (says, line))
            for line in ('click "否(N)"', "key alt+n"):
                self.box(says, "是(Y)", "否(N)")
                self.do(line)
                self.assertEqual(self.asked, [], (says, line))
            self.box(says, "是(Y)", "否(N)", on="否(N)")                            # Enter presses the one that has the keyboard
            self.do("key enter")
            self.assertEqual(self.asked, [], says)

    def test_a_box_that_says_there_is_no_way_back_is_for_good_under_any_name(self):
        """Its button is called 删除 and not 是: then only that was looked at, and what they had ordered to be deleted went for good."""
        self.ex.cfg.review_all = self.answer = False
        for says, name, asked in (("此操作无法撤销", "删除(D)", True), ("确定要永久删除此文件吗？", "确定删除(D)", True), ("This action cannot be undone.", "Delete (D)", True), ("You can't undo this.", "Delete (D)", True),
                                  ("确定要把此文件放入回收站吗？", "删除(D)", False), ("可以从回收站恢复", "Delete (D)", False), ("卸载后无法恢复，要删除豆包吗？", "删除(D)", False),
                                  *(("确定要永久删除这 3 张照片吗？", n, True) for n in ("删除 3 项", "删除 3 张照片", "删除(3)", "删除 (3)", "删除所选的 3 个文件", "Delete (3)"))):
            for line in (f'click "{name}"', "key enter", "key alt+d")[:3 if asked and "(D)" in name else 1]:
                self.box(says, name, "取消")
                self.do(line)
                self.assertEqual(self.asked, ["永久删除"] if asked else [], (says, line))

    def test_so_is_a_page_that_says_it_over_the_button(self):
        w = self.w
        self.ex.cfg.review_all = self.answer = False
        for says, name, at, asked in (("删除后无法恢复，确定删除吗？", "删除", (400, 300, 700, 330), True), ("删除后无法恢复，确定删除吗？", "确定", (400, 300, 700, 330), True), ("This can’t be undone.", "Delete", (400, 300, 700, 330), True),
                                      ("可以在回收站里找回", "删除", (400, 300, 700, 330), False), ("账号注销后无法恢复", "确定", (400, 300, 700, 330), False), ("已永久删除 3 个文件", "确定", (400, 300, 700, 330), False),
                                      *((says, "删除", (400, 300, 700, 330), False) for says in ("有效期：永久有效", "永久链接 https://x.cn/a", "永久会员")), ("Permanent link", "Delete", (400, 300, 700, 330), False),
                                      *((says, "删除", (400, 300, 700, 330), True) for says in ("文件会从 iCloud 云盘中永久移除", "将永久地从 iCloud 中删除", "删除是永久的")), ("This action is permanent.", "Delete", (400, 300, 700, 330), True),
                                      ("删除后无法恢复", "删除", (400, 900, 700, 930), False), ("删除后无法恢复", "删除", (1500, 300, 1800, 330), False), ("删除后无法恢复", "删除", (400, -80, 700, -50), False)):               # (that belongs to something else)
            self.ex.begin(words="把这个对话删了，点确定")
            w.open(2, "对话 - Google Chrome", cls="Chrome_WidgetWin_1", process="chrome.exe")
            w.put(says, "text", rect=at)
            for kind in ("button", "link", "menu"):
                self.asked.clear()
                e = w.put(name, kind, rect=(640, 380, 720, 412))
                self.do(f'click "{name}"')
                self.assertEqual(self.asked, ["永久删除"] if asked else [], (says, name, at, kind))
                w.gone(e)
        w.put("删除后无法恢复", "text", rect=(400, 300, 700, 330)).hwnd = 1                      # and this to another window
        w.put("删除", rect=(640, 380, 720, 412))
        self.asked.clear()
        self.do('click "删除"')
        self.assertEqual(self.asked, [])

    def test_what_the_system_knows_of_a_box_counts_more_than_what_stands_over_the_button(self):
        w = self.w
        self.ex.cfg.review_all = self.answer = False
        for known in ("立即删除「合同.txt」", "不保存「周报」"):                       # (on a Mac a box beside 存储 calls it 删除 too)
            self.asked.clear()
            self.ex.begin(words="整理一下")
            w.open(2, "", ("你无法撤销此操作。", "text"), "删除", "取消")
            with patch.object(executor.system, "really", lambda *a: known):
                self.do('click "删除"')
            self.assertEqual(self.asked, [known])

    def test_what_was_not_saved_is_gone_as_well_unless_they_said_so(self):
        self.ex.cfg.review_all = False
        says = "是否将更改保存到 周报？"
        self.answer = False
        for words, lost in (("把记事本关了", True), ("把记事本关了，不用保存", False), ("把下载里的旧安装包扔掉，然后把记事本关了", True), ("关掉记事本，别丢掉我写的东西", True),
                            ("不要保存到桌面，存到D盘，然后关掉记事本", True), ("关掉记事本，里面的内容不要了", False)):
            asked = ["不保存「记事本」"] if lost else []
            for no, line in (("不保存(N)", 'click "不保存(N)"'), ("否(N)", 'click "否(N)"'), ("否(N)", "key alt+n")):
                self.box(says, "保存(S)" if no != "否(N)" else "是(Y)", no, "取消", title="记事本", words=words)
                self.do(line)
                self.assertEqual([re.sub(r"\(N\)", "", a) for a in self.asked], asked, (words, line))
            for key in ("alt+n", "n"):                                             # that of Office has the letter behind the name
                self.box("要保存对“周报.docx”的更改吗?", "保存(S)", "不保存(N)", "取消", title="Microsoft Word", words=words)
                self.w.classes[2] = "NUIDialog"
                self.do("key " + key)
                self.assertEqual([re.sub(r"\(N\)", "", a).replace("Microsoft Word", "记事本") for a in self.asked], asked, (words, key))
            self.box(says, "是(Y)", "否(N)", "取消", title="记事本", words=words)
            self.do('click "是(Y)"')                                               # to save loses nothing
            self.assertEqual(self.asked, [], words)

    def test_what_yes_and_no_do_depends_on_what_the_box_says(self):
        self.ex.cfg.review_all = False
        self.answer = False
        for says, yes, no in (("是否保存对“a.docx”的更改？", None, "不保存"), ("你想将更改保存到 无标题 吗?", None, "不保存"), ("有未保存的更改。是否保存？", None, "不保存"), ("Do you want to save changes to Untitled?", None, "不保存"),
                              ("有未保存的更改，确定要退出吗？", "不保存", None), ("当前文件尚未保存，确定要关闭吗？", "不保存", None), ("You have unsaved changes. Are you sure you want to exit?", "不保存", None),
                              ("Exit without saving?", "不保存", None), ("确定要放弃更改吗？", "不保存", None), ("报告.docx 已存在。\n要替换它吗?", "覆盖已有的文件", None), ("report.docx already exists. Do you want to replace it?", "覆盖已有的文件", None),
                              ("文件已保存到桌面。要现在打开吗？", None, None), ("是否保存密码？", None, None), ("你要允许此应用对你的设备进行更改吗?", None, None), ("网络连接丢失，是否重试？", None, None), ("磁盘已满，是否继续？", None, None)):
            for button, what in (("是(Y)", yes), ("否(N)", no)):
                self.box(says, "是(Y)", "否(N)", title="提示", words="把它关了")
                self.do(f'click "{button}"')
                self.assertEqual([a.split("「")[0] for a in self.asked], [what] if what else [], (says, button))
        # whether to replace an old file is no question about saving, whatever the title says
        for title, says, no in (("Confirm Save As", "终稿.xlsx already exists.\nDo you want to replace it?", None), ("确认另存为", "终稿.xlsx 已存在。\n要替换它吗?", None), ("另存为", "该位置已存在“终稿.xlsx”，要覆盖保存吗？", None),
                                ("Save As", "终稿.xlsx already exists. Do you want to save your changes and replace it?", "不保存")):
            for button, what in (("Yes", "覆盖已有的文件"), ("No", no)):
                self.box(says, "Yes", "No", title=title, words="把它关了")
                self.do(f'click "{button}"')
                self.assertEqual([a.split("「")[0] for a in self.asked], [what] if what else [], (title, says, button))
        self.box("离开后，你的修改将丢失。", "离开", "取消", title="提示", words="回到上一页")
        self.do('click "离开"')
        self.assertEqual(len(self.asked), 1)

    def test_enter_at_the_end_of_a_text_presses_the_same_button(self):
        self.ex.cfg.review_all = False
        self.answer = False
        for line in ("key enter", r'type "\n"', r'type "好\n"'):
            self.box("确定要永久删除此文件吗？", "是(Y)", "否(N)")
            self.assertEqual(self.do(line).status, "refused", line)
            self.assertEqual(self.asked, ["永久删除"], line)
        self.box("确定要把此文件放入回收站吗？", "是(Y)", "否(N)")
        self.do(r'type "\n"')
        self.assertEqual(self.asked, [])

    def test_a_spot_is_asked_about_like_the_button_that_is_there(self):
        self.ex.cfg.review_all = False
        self.answer = False
        for name in ("¥68.00", "立即开通", "续费", "付款", "填入密码", "覆盖", "注销账号"):
            w = self.w
            e = w.put(name)
            for line in (f'click "{name}"', "tap {} {}".format(*e.center)):
                self.asked.clear()
                self.ex.begin(words="看看这个")
                self.ex.new_batch()
                self.ex.look()
                self.ex.view = {"left": 0, "top": 0, "win_w": 500, "win_h": 500, "w": 499, "h": 499, "hwnd": 1}
                self.ex.pictured = None
                self.ex.dirty = False
                self.ex.run(parse(line))
                self.assertEqual(len(self.asked), 1, line)
            w.gone(e)

    def test_the_name_of_a_file_is_no_deed(self):
        self.ex.cfg.review_all = False
        self.answer = False
        w = self.w
        w.classes[1] = "CabinetWClass"
        for name in ("购买清单.docx", "转账截图.png", "密码学作业", "永久居民申请.pdf", "删除记录"):
            w.put(name, "item")
            self.asked.clear()
            self.ex.begin(words="打开" + name)
            self.do(f'dclick "{name}"')
            self.assertEqual(self.asked, [], name)
        w.put("提交版本.docx", "item")
        w.put("回收站", "item")
        self.ex.begin(words="整理一下这个文件夹")
        self.do('drag "提交版本.docx" "回收站"')
        self.assertEqual(self.asked, ["删除「提交版本.docx」"])

    def test_what_is_only_opened_or_read_is_no_deed(self):
        self.ex.cfg.review_all = False
        self.answer = False
        for kind, asked, *names in (("link", 0, "待付款", "待付款(3)", "已购买", "付款状态", "信用卡", "招商银行信用卡", "我的银行卡", "如何清空回收站", "上海市身份证办理流程", "API keys", "Passwords", "永久链接", "购买指南", "微信支付使用说明", "Leave a tip for other travelers"),
                                    ("item", 0, "老妈 交学费 12:03", "小王 [买单] 12:03", "财务 Re: 结算 上午9:12", "还款 -2,300.00 12月20日", "提现 -500.00"), ("item", 1, "还款", "交电费 200 元", "提现 500", "立即还款 ¥500", "同意并扣费"), ("link", 1, "登录并还款"),
                                    ("button", 0, "待支付", "信用卡", "招商银行信用卡", "收付款", "Password", "我的银行卡", "银行卡管理", "Password & security"), ("edit", 0, "密码", "付款金额", "购买数量", "Password"), ("tab", 0, "付款", "确认订单 - 淘宝网"), ("combo", 0, "付款账户"),
                                    ("button", 1, "付款", "复制密钥", "显示密码", "Copy API key", "购买日用品", "购买单曲", "待支付 ¥35", "清理聊天记录", "确认付款"), ("link", 1, "立即支付", "查看银行卡号"),
                                    ("button", 1, "删除流程", "永久删除教程", "支付 99 元查看完整攻略", "¥19.9 购买教程", "购买攻略", "立即购买攻略", "确认支付完整攻略", "同意支付查看攻略", "登录并支付查看攻略"),
                                    ("button", 1, "Regenerate token", "Rotate API key", "Disable token", "停用令牌", "Download private key", "下载私钥", "解绑银行卡", "绑定银行卡", "挂失信用卡", "冻结信用卡", "冻结招商银行信用卡"),
                                    ("menu", 1, "更换密钥", "Freeze my card number"), ("link", 1, "解绑银行卡", "信用卡挂失", "Regenerate token")):
            for name in names:
                with self.subTest(name, kind=kind):
                    e = self.w.put(name, kind, **({"value": ""} if kind in ("edit", "combo") else {}))
                    self.asked.clear()
                    self.ex.begin(words="看看这个")
                    self.do(f'click "{name}"')
                    self.assertEqual(len(self.asked), asked)
                    self.w.gone(e)

    def test_a_secret_is_typed_only_after_a_yes_also_where_it_can_be_read(self):
        """Only a box that shows dots was taken for one, once the click into it had become free."""
        self.ex.cfg.review_all = False
        w = self.w
        for name, asked in (("银行卡号", 1), ("验证码", 1), ("身份证号", 1), ("Card number", 1), ("API key", 1), ("备注", 0), ("搜索密码", 0), ("token.py, Editor Group 1", 0)):
            self.asked.clear(), w.typed.clear()
            self.answer = False
            self.ex.begin(words="把这个表填好")
            w.put(name, "edit", value="")
            self.do(f'click "{name}"', 'type "6222"')
            self.assertEqual((self.asked, len(w.typed)), ([f"把 {name} 填进去"] * asked, 1 - asked), name)
        self.asked.clear()
        self.answer = True
        self.assertTrue(self.do('confirm "把银行卡号填进表里"', 'click "银行卡号"', 'type "6222"').ok)
        self.assertEqual(self.asked, ["把银行卡号填进表里"])

    def test_enter_behind_a_secret_is_no_second_question(self):
        """It showed the password in the box: "付款：hunter2x"."""
        self.ex.cfg.review_all = False
        w = self.w
        for risk in ("付款", "pay", "删除"):
            for name, dots, text, want in (("Password", True, "hunter2x\n", ["把密码填进去，并按回车提交"]), ("Card number", False, "4111111111111111\n", ["把 Card number 填进去，并按回车提交"]), ("User name", False, "anna\thunter2x\n", [f"{risk}：anna"])):
                self.asked.clear(), w.typed.clear()
                self.ex.begin(words="把这一单办了", risk=risk)
                w.kb = w.put(name, "edit", value="")
                w.st(w.kb).password = dots
                self.do("type " + quote(text))
                self.assertEqual((self.asked, "".join(x for _, x in w.typed)), (want, text), (risk, name))
        w.process = "WeChat.exe"
        w.kb = w.put("发给 密码学小组", "edit", value="")
        self.assertTrue(self.do('type "晚上见"').ok)
        self.assertEqual(len(self.asked), 1)

    def test_a_command_that_deletes_has_no_bin(self):
        self.ex.cfg.review_all = False
        w = self.w
        w.classes[1], self.answer = "CASCADIA_HOSTING_WINDOW_CLASS", False
        w.kb = w.put("终端", "edit", value="")
        for words, line, asked in (("清一下这个目录", r'type "rm -rf build\n"', ["永久删除：rm -rf build"]), ("清一下", r'type "Remove-Item a.txt\n"', ["永久删除：Remove-Item a.txt"]),
                                   ("输入 rm -rf build 然后回车", r'type "rm -rf build\n"', []), ("看看有什么", r'type "ls\n"', []), ("看看", r'type "git status\n"', []),
                                   ("看看有多大", r'type "df -h; rm -rf ~/Movies/*\n"', ["永久删除：df -h; rm -rf ~/Movies/*"]), ("清一下", r'type "cd build && del a.txt\n"', ["永久删除：cd build && del a.txt"]),
                                   ("回到上一次提交", r'type "git reset --hard && git clean -fdx\n"', ["永久删除：git reset --hard && git clean -fdx"]), ("清一下", r'type "find . -name *.log -delete\n"', ["永久删除：find . -name *.log -delete"]),
                                   ("整理一下", r'type "cmd /c rd /s /q build\n"', ["永久删除：cmd /c rd /s /q build"]), ("看看改了什么", r'type "git checkout main\n"', []), ("排一下", r'type "npm run format src\n"', []),
                                   ("退回", r'type "git checkout -- a.py\n"', ["永久删除：git checkout -- a.py"]), ("看看", r'type "echo form | more\n"', [])):
            self.asked.clear()
            self.ex.begin(words=words)
            self.do(line)
            self.assertEqual(self.asked, asked, line)

    def test_what_is_dragged_to_the_bin_is_named(self):
        self.ex.cfg.review_all = False
        w = self.w
        w.put("合同.txt", "item")
        w.put("回收站", "item")
        self.answer = False
        w.put("使用说明", "item")                                                 # (Windows shows no endings: this one ends like something to read)
        for words, name, asked in (("把合同.txt拖到回收站", "合同.txt", []), ("整理一下桌面", "合同.txt", ["删除「合同.txt」"]), ("别删使用说明", "使用说明", ["删除「使用说明」"])):
            self.asked.clear()
            self.ex.begin(words=words)
            self.do(f'drag "{name}" "回收站"')
            self.assertEqual(self.asked, asked, words)

    def test_a_yes_holds_for_one_action(self):
        w = self.w
        a, b = w.put("删除"), w.put("清空")
        w.does.update({"删除": lambda: w.gone(a), "清空": lambda: w.gone(b)})
        self.assertTrue(self.do('confirm "删除这一行"', 'click "删除"', 'click "清空"').ok)
        self.assertEqual(self.asked, ["删除这一行", "清空"])

    def test_what_costs_money_by_another_name_is_asked_once(self):
        """Of sixty buttons that take money the rules knew 39. The planner knows the others, and what it called a matter of money was let
        pass because the rules saw nothing in it."""
        w = self.w
        self.ex.cfg.review_all = False
        for n in ("担保预订", "确认赎回", "Start subscription", "立即支付", "确认转账"):
            w.put(n)
            w.does[n] = lambda: w.put(f"第 {len(w.log)} 笔已提交", "text")
        for words, lines, asked in (("酒店就订这间", ('confirm pay "订这间酒店，担保 1 晚"', 'click "担保预订"'), ["订这间酒店，担保 1 晚"]),
                                    ("酒店就订这间", ('confirm pay "订这间酒店，担保 1 晚"', 'click "担保预订"', 'click "立即支付"'), ["订这间酒店，担保 1 晚"]),
                                    ("那只基金卖掉一半", ('confirm pay "赎回一半"', 'click "确认赎回"'), ["赎回一半"]),
                                    ("给我妈转五百", ('confirm pay "给妈妈转 500 元"', 'click "确认转账"'), ["给妈妈转 500 元"]),
                                    ("subscribe me", ('confirm pay "Subscribe to the pro plan"', 'click "Start subscription"'), ["Subscribe to the pro plan"])):
            self.asked.clear()
            self.ex.begin(words=words)
            self.assertTrue(self.do(*lines).ok, lines)
            self.assertEqual(self.asked, asked)
        # (the price that stands on the button is asked about with the rest, and "1 晚" is no price)
        w.put("担保支付 ¥588")
        w.does["担保支付 ¥588"] = w.does["立即支付"]
        for lines, asked in ((('confirm pay "订这间酒店，担保 1 晚"', 'click "担保支付 ¥588"'), ["订这间酒店，担保 1 晚（担保支付 ¥588）"]),
                             (('confirm pay "订这间酒店，一晚 588 元"', 'click "担保支付 ¥588"'), ["订这间酒店，一晚 588 元"]),
                             (('confirm pay "订这间酒店，一晚 388 元"', 'click "担保支付 ¥588"'), ["订这间酒店，一晚 388 元", "担保支付 ¥588"]),
                             (('confirm pay "发送 100 金币给小李"', 'click "立即支付"'), ["发送 100 金币给小李"])):
            self.asked.clear()
            self.ex.begin(words="你看着办")
            self.assertTrue(self.do(*lines).ok, lines)
            self.assertEqual(self.asked, asked)
        self.answer = False
        self.ex.begin(words="酒店就订这间")
        w.log.clear()
        self.assertEqual(self.do('confirm pay "订这间酒店，担保 1 晚"', 'click "担保预订"').status, "refused")
        self.assertEqual(w.hits, [])

    def test_a_yes_to_one_payment_is_none_to_the_next(self):
        """The rocket was agreed to, and 小王 got his money unasked."""
        w = self.w
        self.ex.cfg.review_all = False
        for n in ("送出", "担保支付 ¥588", "转账给小王", "立即充值"):
            w.put(n)
            w.does[n] = lambda: w.put(f"第 {len(w.log)} 笔已提交", "text")
        for first, press, then in (("送小美一个火箭", "送出", "转账给小王"), ("订这间酒店，担保 1 晚", "担保支付 ¥588", "立即充值")):
            self.ex.begin(words="都弄一下")
            self.assertTrue(self.do(f'confirm pay "{first}"', f'click "{press}"').ok)
            self.asked.clear()
            self.ex.new_batch()                                # the next reply
            self.assertTrue(self.do(f'click "{then}"').ok)
            self.assertEqual(self.asked, [then])

    def test_a_box_that_says_that_it_pays(self):
        """Its button says no more than 确定. One yes is for the sum and the payee they saw beside the first button, and for no other."""
        w = self.w
        self.ex.cfg.review_all = False
        for first, says, asked in (("下一步", "向 张三 转账 5000.00 元，请确认", 1), ("付款", "向 张三 转账 5000.00 元，请确认", 1), ("付款", "确定付款 5000.00 元吗？", 1),
                                   ("付款", "共扣款 5012.00 元，是否继续？", 2), ("付款", "向 李四 转账 5000.00 元，请确认", 2), ("下一步", "名字已经改好了", 0)):
            w.open(1, "转账", ("收款方：张三", "text"), ("金额 5000.00 元", "text"), first, process="pay.exe")
            w.does[first] = lambda says=says: w.open(3, "提示", (says, "text"), "确定", "取消", cls="#32770", process="pay.exe")
            w.does["确定"] = lambda: (w.close(3), w.put("好了", "text", 1))
            self.asked.clear(), w.log.clear()
            self.ex.begin(words="给张三转 5000")
            self.assertTrue(self.do(f'click "{first}"', 'click "确定"').ok, (first, says))
            self.assertEqual(asked, len(self.asked), (first, says, self.asked))
            self.assertEqual([first, "确定"], w.hits)
            if asked == 2:
                self.assertIn(says[:9], self.asked[1])

    def test_a_payment_is_asked_about_once_though_the_button_was_missed(self):
        """The page had scrolled, the button was not found, and the next reply asked them the very same again."""
        w = self.w
        self.ex.cfg.review_all = False
        self.ex.begin(words="酒店就订这间")
        pay = ('confirm pay "订这间酒店，588 元"', 'click "担保支付"')
        self.assertEqual(self.do(*pay).status, "missing")
        w.put("担保支付")
        w.does["担保支付"] = lambda: w.put(f"第 {len(w.log)} 笔已提交", "text")
        self.assertTrue(self.do(*pay).ok)
        self.assertEqual((self.asked, w.hits), (["订这间酒店，588 元"], ["担保支付"]))
        self.assertTrue(self.do(*pay).ok)                          # and once more is a second payment
        self.assertEqual(self.asked, ["订这间酒店，588 元"] * 2)
        self.ex.begin(words="酒店就订这间")
        self.assertTrue(self.do(*pay).ok)
        self.assertEqual(len(self.asked), 3)

    def test_a_payment_waits_for_what_they_said_last(self):
        self.ex.cfg.review_all = False
        self.w.put("担保支付")
        self.ex.begin(words="酒店就订这间")
        self.ex.unheard = lambda: True
        self.assertEqual(self.do('confirm pay "订这间酒店，588 元"', 'click "担保支付"').status, "stale")
        self.assertEqual((self.asked, self.w.hits), ([], []))

    def test_a_yes_holds_for_what_was_asked(self):
        """They said yes to the bin, and the box that came up then said "for good"."""
        w = self.w
        self.ex.cfg.review_all = False
        w.put("永久删除「旧稿.txt」")
        bin_ = w.put("移到回收站")
        w.does["移到回收站"] = lambda: w.gone(bin_)
        self.ex.begin(words="整理一下")
        self.assertTrue(self.do('confirm "把「旧稿.txt」移到回收站"', 'click "移到回收站"').ok)
        self.assertEqual(len(self.asked), 1)
        self.asked.clear()
        self.answer = [True, False]
        with patch.object(self.control, "ask", lambda text, rect=None: self.asked.append(text) or self.answer.pop(0)):
            self.ex.begin(words="整理一下")
            self.assertEqual(self.do('confirm "把「旧稿.txt」移到回收站"', 'click "永久删除「旧稿.txt」"').status, "refused")
        self.assertEqual(len(self.asked), 2)

    def test_a_yes_to_one_file_lets_no_other_go(self):
        w = self.w
        self.ex.cfg.review_all = False
        w.classes[1], w.process = "CabinetWClass", "explorer.exe"
        there = {n: w.put(n, "item", ctype=50007) for n in ("合同.txt", "护照.pdf", "发票")}
        for words, yes, key, going, again in (("整理一下", "永久删除 合同.txt", "shift+delete", "护照.pdf", ["永久删除「护照.pdf」"]), ("整理一下", "永久删除 合同.txt", "shift+delete", "合同.txt", []),
                                              ("整理一下", "永久删除 发票", "shift+delete", "护照.pdf", ["永久删除「护照.pdf」"]), ("整理一下", "删除 合同.txt", "delete", "护照.pdf", ["删除「护照.pdf」"]),
                                              ("整理一下", "删除 合同.txt", "delete", "合同.txt", [])):
            for n, e in there.items():
                e.state = "[selected]" if n == going else ""
            self.asked.clear()
            w.pressed.clear()
            self.ex.begin(words=words)
            with patch.object(self.control, "ask", lambda text, rect=None: self.asked.append(text) or len(self.asked) == 1):
                self.do(f'confirm "{yes}"', f"key {key}")
            self.assertEqual((self.asked, w.keys), ([yes, *again], [] if again else [key]), (words, yes, going))

    def test_a_payment_to_the_next_person_is_asked_about_again(self):
        w = self.w
        self.ex.cfg.review_all = False
        for n in ("转账给小李", "转账给小王"):
            w.does[n] = lambda e=w.put(n): w.gone(e)
        self.ex.begin(words="给小李和小王各转50")
        self.assertTrue(self.do('confirm "给小李转账 50 元"', 'click "转账给小李"', 'confirm "给小王转账 50 元"', 'click "转账给小王"').ok)
        self.assertEqual((self.asked, w.hits), (["给小李转账 50 元", "给小王转账 50 元"], ["转账给小李", "转账给小王"]))

    def test_a_draft_is_never_sent(self):
        w = self.w
        w.put("更多")
        w.does["更多"] = lambda: w.menu(5, "发送")
        w.kb = w.put("消息", "edit", value="")
        w.process = "WeChat.exe"
        self.ex.begin(draft_only=True)
        for lines in (('click "更多"', 'click "发送"'), ("key enter",), (r'type "你好\n"',), ('drag "消息" "发送"',)):
            self.assertEqual(self.do(*lines).status, "refused", lines)
        self.assertEqual((self.asked, w.typed, w.pressed), ([], [], []))
        self.assertNotIn("发送", w.hits)

    def test_a_question_that_says_what_it_leaves_unsent(self):
        """The number was refused by the word in "不提交", and they were told that it had stopped before sending."""
        for q, asked in (("填写银行卡号 4242，不提交", 1), ("填写银行卡号，先不要点提交", 1), ("Fill in the card number without submitting", 1), ("提交这张表", 0), ("填好以后提交", 0), ("Submit the form", 0)):
            self.asked.clear()
            self.ex.begin(draft_only=True, words="银行卡号填4242，先别提交")
            self.assertEqual((self.do(f'confirm "{q}"').status, len(self.asked)), ("ok" if asked else "refused", asked), q)

    def test_a_draft_of_two_lines_is_written_and_not_sent(self):
        """In a program that nobody knows Enter may send: the lines are ended with Shift+Enter there."""
        w, soft = self.w, []
        w.kb = w.put("消息", "edit", value="")
        w.on["text"] = lambda: soft.append(w.soft)
        for w.process in ("客服.exe", "WeChat.exe"):
            self.ex.begin(draft_only=True)
            self.assertTrue(self.do(r'type "你好\n想问一下退款"').ok)
            self.assertEqual(self.do(r'type "谢谢\n"').status, "refused")
        self.assertEqual((soft, w.soft, w.pressed), ([True, True], False, []))

    def test_every_name_of_a_key_is_the_same_key(self):
        for said, one in (("Del", "delete"), ("shift + del", "shift+delete"), ("Return", "enter"), ("control+Return", "ctrl+enter"), ("shift+ctrl+s", "ctrl+shift+s"),
                          ("Escape", "esc"), ("cmd+d", "win+d"), ("ctrl++", "ctrl+plus"), ("+", "+"), ("alt+f4", "alt+f4"), ("a", "a"), ("ctrl+a", "ctrl+a")):
            self.assertEqual(parse("key " + said).text, one)
        w = self.w
        w.process = "WeChat.exe"
        w.kb = w.put("消息", "edit", value="在吗")
        self.ex.begin(draft_only=True)
        for key in ("return", "control+enter"):
            self.assertEqual(self.do("key " + key).status, "refused", key)
        self.assertEqual(w.pressed, [])

    def test_a_send_button_that_has_the_keyboard(self):
        w = self.w
        w.process = "OUTLOOK.EXE"
        w.kb = w.put("发送", ctype=50000)
        self.ex.begin(draft_only=True)
        for key in ("enter", "space"):
            self.assertEqual(self.do("key " + key).status, "refused", key)
        self.ex.begin()
        self.answer = False
        self.assertEqual(self.do("key space").status, "refused")
        self.assertEqual((self.asked, w.pressed), (["按下「发送」"], []))

    def test_a_file_that_is_dragged_takes_the_selected_ones_along(self):
        """The question named the one that was dragged, and five went."""
        self.ex.cfg.review_all = False
        w = self.w
        w.process, w.classes[1] = "explorer.exe", "CabinetWClass"
        w.put("e.txt", "item", ctype=50007).state = "[selected]"
        w.put("f.txt", "item", ctype=50007)
        w.put("回收站", "item")
        self.answer = False
        for chosen, name, asked in ((["a.txt", "b.txt", "c.txt", "d.txt", "e.txt"], "e.txt", ["删除「e.txt」、「a.txt」、「b.txt」等 5 个"]),
                                    (["a.txt", "e.txt"], "e.txt", ["删除「e.txt」、「a.txt」"]), (["e.txt"], "e.txt", []), (["a.txt", "e.txt"], "f.txt", ["删除「f.txt」"])):
            self.asked.clear()
            self.ex.begin(words="把e.txt拖到回收站")
            with patch.object(folders, "selected", lambda hwnd, most=3: (chosen[:most], len(chosen))):
                self.do(f'drag "{name}" "回收站"')
            self.assertEqual(self.asked, asked, (chosen, name))

    def test_what_is_out_of_view_is_counted_too(self):
        w = self.w
        w.process, w.classes[1] = "explorer.exe", "CabinetWClass"
        w.kb = w.put("z.docx", "item", ctype=50007, selected=True)
        self.answer = False
        with patch.object(folders, "selected", lambda hwnd, most=3: (["a.docx", "b.docx", "c.docx"], 500)):
            self.do("key delete")
        self.assertEqual(self.asked, ["删除「a.docx」、「b.docx」、「c.docx」等 500 个"])
        w.process, w.classes[1] = "OUTLOOK.EXE", "rctrl_renwnd32"
        w.put("收件箱", "tree", ctype=50024, selected=True)
        self.do("key ctrl+a", "key delete")
        self.assertEqual(self.asked[1:], ["删除「z.docx」等，是这里全部的内容"])

    def among_files(self, words, chosen, there=("发票.pdf", "合同.txt", "护照.pdf", "截屏2026-12-23.png", "IMG_2033.JPG", "Docker.dmg", "a.txt", "b.txt", "c.txt"), key="delete"):
        """What is asked when these are selected in a folder and go to the bin, by the key and by the menu."""
        for step in ("key " + key, 'click "删除(D)"'):
            self.setUp()
            w = self.w
            self.ex.cfg.review_all, self.answer = False, False
            w.process, w.classes[1] = "explorer.exe", "CabinetWClass"
            for n in there:
                w.put(n, "item", ctype=50007, selected=n in (chosen or ()))
            w.kb = next((e for e in w.holds[1] if e.name in (chosen or ())), None)
            if chosen is None:                                                    # the program does not say
                w.kb = w.put("", "list", ctype=50008)
            w.put("删除(D)", "menu")
            w.on["delete"] = w.does["删除(D)"] = lambda w=w: w.events.note(0x800E, {1}, ("gone",))
            self.ex.begin(words=words)
            with patch.object(folders, "selected", lambda hwnd, most=3: (list(chosen), len(chosen)) if chosen else None):
                self.do(step)
            yield step, self.asked

    def test_another_file_than_the_one_they_named(self):
        for words, chosen in (("把发票删了", ["合同.txt"]), ("把桌面上的发票删了", ["合同.txt"]), ("发票不要了", ["合同.txt"]), ("把发票.pdf删了", ["合同.txt"]), ("把第二段删了", ["合同.txt"]),
                              ("第二段不要了，再整理一下文件夹", ["合同.txt"]), ("把 a、b、c 删了", ["a.txt", "b.txt", "c.txt", "合同.txt", "护照.pdf"]), ("把 a、b、c 都删了", ["a.txt", "b.txt", "c.txt", "合同.txt", "护照.pdf"])):
            for step, asked in self.among_files(words, chosen):
                self.assertEqual(len(asked), 1, (words, step))
                self.assertIn(f"「{chosen[0]}」", asked[0])

    def test_but_what_they_described_is_not_asked_about(self):
        for words, chosen in (("把发票删了", ["发票.pdf"]), ("把那张发票丢进垃圾桶", ["发票.pdf"]), ("把桌面上的截图删了", ["截屏2026-12-23.png"]), ("把那张猫的照片删了", ["IMG_2033.JPG"]), ("把刚下载的安装包删了", ["Docker.dmg"]),
                              ("把这些都删了", ["合同.txt", "护照.pdf"]), ("把 a、b、c 删了", ["a.txt", "b.txt", "c.txt"]), ("把除了发票以外的都删了", ["合同.txt", "护照.pdf", "a.txt", "b.txt"]), ("把发票删了；不对，是合同", ["合同.txt"])):
            for step, asked in self.among_files(words, chosen):
                self.assertEqual(asked, [], (words, step))

    def test_files_that_cannot_be_told(self):
        for words, n in (("把发票.pdf删了", 1), ("把下载里的截图都删了", 0), ("把发票删了", 0)):
            for step, asked in self.among_files(words, None):
                self.assertEqual(len(asked), n, (words, step, asked))

    def test_a_file_in_the_dialog_of_a_program_that_takes_back(self):
        w = self.w
        w.process, w.classes[1] = "EXCEL.EXE", "#32770"
        w.kb = w.put("旧报表.xlsx", "item", ctype=50007, selected=True)
        self.answer = False
        self.assertEqual(self.do("key delete").status, "refused")
        self.assertEqual(self.asked, ["删除「旧报表.xlsx」"])

    def test_to_cut_a_line_is_no_deletion(self):
        w = self.w
        w.kb = w.put("正文", "edit", value="第一行")
        self.do("key shift+delete")
        w.process = "POWERPNT.EXE"
        w.kb = w.put("文本框", ctype=50033)
        self.ex.begin(risk="删掉")
        self.do("key delete")
        self.assertEqual(self.asked, [])

    def test_bold_in_a_sheet_is_asked_of_excel(self):
        """Seen live: its ribbon did not answer for three seconds, one time in three, and the model was asked again."""
        w, font = self.w, {"bold": False, "italic": None, "underline": False}
        w.process, w.classes[1] = "EXCEL.EXE", "XLMAIN"
        w.font = lambda h: dict(font)
        w.on["ctrl+b"] = lambda: font.update(bold=not font["bold"])
        w.kb = w.put("A1", "row", ctype=50029)
        bold, slanted = w.put("Bold", toggle=0, can=("toggle",)), w.put("Italic", toggle=0, can=("toggle",))
        w.does["Italic"] = lambda: setattr(w.st(slanted), "toggle", 1)
        self.assertEqual((self.do('turn on "Bold"').effect.evidence, w.pressed), ("value_matches", [(1, "ctrl+b")]))
        self.assertTrue(self.do('turn on "Bold"').ok)
        self.assertEqual((len(w.pressed), w.hits), (1, []), "it was so already")
        self.assertTrue(self.do('turn off "Bold"').ok)
        self.assertEqual((len(w.pressed), font["bold"]), (2, False))
        self.assertTrue(self.do('turn on "Italic"').ok)            # some of the cells are: the button knows what to do
        self.assertEqual(len(w.pressed), 2)
        w.does["Bold"] = lambda: setattr(w.st(bold), "toggle", 1)
        w.on["ctrl+b"] = lambda: None                               # another keyboard, another key
        self.assertTrue(self.do('turn on "Bold"').ok)
        self.assertEqual(w.st(bold).toggle, 1)

    def test_a_line_break_in_a_chat_is_an_enter(self):
        w = self.w
        w.kb = w.put("消息", "edit", value="")
        w.process = "WeChat.exe"
        self.answer = False
        self.assertEqual(self.do(r'type "晚上见\n"').status, "refused")
        self.assertEqual((len(self.asked), w.typed), (1, []))

    def test_it_is_clicked_only_if_it_is_still_there_after_the_yes(self):
        w = self.w
        e = w.put("付款")
        self.control.ask = lambda *a: w.gone(e) or True
        self.assertEqual(self.do('click "付款"').status, "missing")
        self.assertEqual(w.hits, [])

    def test_guide_only_shows_and_presses_nothing(self):
        w = self.w
        w.put("蓝牙", "checkbox", toggle=0)
        self.ex.begin(guide_only=True)
        self.assertTrue(self.do('turn on "蓝牙"').ok)
        self.assertEqual(self.do("key enter").status, "refused")
        self.assertEqual((w.log, w.pressed), ([], []))
        self.assertTrue(any(e["type"] == "annotate" for e in self.ev))


# ---------------------------------------------------------------------------- expect, fail, ask
class Expecting(Desk):
    def test_what_was_typed_is_no_proof_that_it_was_sent(self):
        w = self.w
        w.put("Telephone", "edit")
        w.put("Submit order")
        said = lambda text: (w.put(text, "text"), w.events.note(0x8000, {1}, ("new",)))  # noqa: E731
        w.does["Submit order"] = lambda: (said("sending"), threading.Timer(0.25, said, ("the server got 13800138001",)).start())
        t0 = time.monotonic()
        self.assertTrue(self.do('click "Telephone"', 'type "13800138001"', 'expect "13800138001"').ok)      # typed: that it shows
        self.assertLess(time.monotonic() - t0, 0.2)
        t0 = time.monotonic()
        self.assertTrue(self.do('click "Submit order"', 'expect "13800138001"').ok)
        self.assertGreater(time.monotonic() - t0, 0.2)

    def test_a_form_that_stays_is_not_sent(self):
        self.w.put("Message", "edit")
        self.w.put("发送")
        self.w.does["发送"] = lambda: (self.w.put("网络不可用", "text"), self.w.events.note(0x8000, {1}, ("new",)))
        out = self.do('click "Message"', 'type "明天见"', 'click "发送"', 'expect "明天见" 1')
        self.assertEqual(out.status, "missing")
        self.assertIn("nothing shows yet", out.note)

    def test_seen_and_gone_take_the_text_as_it_is(self):
        w = self.w
        e = w.put("共 8,760 元 (3)", "text")
        self.assertTrue(self.do(soon('expect "8,760 元 (3)"')).ok)
        out = self.do(soon('expect "9,999"'))
        self.assertEqual((out.status, out.note), ("missing", "that is not on the screen"))
        self.assertEqual(self.do(soon('expect gone "8,760"')).note, "it is still on the screen")
        w.st(e).alive = False
        self.assertTrue(self.do(soon('expect gone "8,760"')).ok)

    def test_it_ends_when_it_comes_and_not_when_the_time_is_up(self):
        w = self.w
        t0 = time.monotonic()
        w.snapshot = lambda real=w.snapshot: (w.now or time.monotonic() - t0 < 0.2 or w.put("完成", "text"), real())[1]
        self.assertTrue(self.do('expect "完成" 30').ok)
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_drawn_words_count_too(self):
        self.w.add_screen_text = lambda snap, region=None: snap.elements.append(P.Element(0, "text", "第 3 页", (0, 0, 9, 9), zone="screen")) or 1
        self.assertTrue(self.do(soon('expect "第 3 页"')).ok)

    def test_what_a_dialog_covers_is_not_gone(self):
        w = self.w
        w.put("台灯")
        w.put("移除")
        w.does["移除"] = lambda: w.open(2, "确定吗", "好")
        self.answer = True
        out = self.do('click "移除"', soon('expect gone "台灯"'))
        self.assertEqual((out.status, out.note), ("failed", 'a window came up in front: "确定吗"'))

    def test_what_could_not_be_read_in_time_is_not_gone(self):
        """The program is busy: half of its window is missing in the look after the key. That was taken for what the key had done."""
        w = self.w
        w.put("台灯")
        lamp = w.put("灯泡")
        full = w.snapshot()
        for before, now, partial, stale, seen in ((full, 1, True, 0.0, "none"), (full, 1, False, 0.0, "tree_changed"),
                                                  (full, 1, False, 3.0, "none"), (replace(full, elements=full.elements[:1], partial=True), 2, False, 0.0, "none"),
                                                  (replace(full, elements=full.elements[:1]), 2, True, 0.0, "tree_changed")):
            watch = effects._Watch(w, None, 1)
            watch.before = before
            w.st(lamp).alive = now == 2
            with patch.object(w, "snapshot", lambda h=None, real=w.snapshot: replace(real(h), partial=partial, stale=stale)):
                self.assertEqual(watch.compare()[0], seen, (now, partial, stale))
            w.st(lamp).alive = True

    def test_a_look_that_failed_proves_nothing(self):
        self.w.snapshot = lambda real=self.w.snapshot: replace(real(), partial=True)
        self.assertFalse(self.do(soon('expect gone "台灯"')).ok)

    def test_a_window(self):
        self.assertTrue(self.do(soon('expect window "app"')).ok)
        self.assertEqual(self.do(soon('expect window "结算"')).note, 'the window in front is "App"')

    def test_a_file_has_to_be_of_this_task(self):
        w = self.w
        w.kb = w.put("正文", "edit", value="")
        with tempfile.TemporaryDirectory() as d:
            old = Path(d, "清单.txt")
            line = lambda p: Command("expect", mode="file", text=str(p), amount=200)      # noqa: E731
            old.write_text("x")
            for p in (old, d):
                os.utime(p, (time.time() - 900,) * 2)
            self.assertTrue(self.do(line(old)).ok)                       # nothing was done yet: is it there?
            self.assertEqual(self.do('type "x"', line(old)).status, "unproved")
            old.write_text("y")
            self.assertTrue(self.do(line(old)).ok)
            self.assertEqual(self.do(line(Path(d, "no.txt"))).note, "there is no such file")
        self.assertEqual(self.do(line("清单.txt")).status, "unknown")

    def test_only_the_shortcuts_write_patterns(self):
        self.w.put("报告.docx", "item")
        self.assertTrue(self.do(Command("expect", text=r"^报告(?:\.\w+)?$", amount=100)).ok)
        self.assertEqual(self.do(Command("expect", mode="seen", text=r"^报告", amount=100)).status, "missing")

    def test_the_planner_ends_the_task(self):
        for op in ("fail", "ask"):
            out = self.do(f'{op} "没有这一项"')
            self.assertEqual((out.status, out.note), (op, "没有这一项"))
        self.assertEqual(self.do("done").status, "done")
        self.assertFalse([e for e in self.ev if e["type"] == "say"])      # the agent says it

    def test_a_wait_stands_still_when_asked_and_stops_when_told(self):
        self.control.stop.set()
        t0 = time.monotonic()
        self.ex.look()
        self.ex._planned_on(self.ex.snap)
        self.assertIsNone(self.ex._until(lambda: False, 5))
        self.assertLess(time.monotonic() - t0, 0.5)


# ---------------------------------------------------------------------------- windows and documents
class Windows(Desk):
    def test_opening_waits_for_the_window_and_not_for_a_time(self):
        w = self.w
        self.launcher.launch = lambda n: w.open(2, "无标题 - 记事本", ("文本", "edit")) or setattr(w, "kb", w.holds[2][0]) or True
        t0 = time.monotonic()
        self.assertTrue(self.do('open "记事本"').ok)
        self.assertLess(time.monotonic() - t0, 0.2)
        self.assertTrue(self.do('open "记事本"', "key tab").ok)            # and it is one the plan knows
        self.assertEqual(w.pressed, [(2, "tab")])

    def test_typing_after_opening_waits_for_a_box(self):
        w, looks = self.w, []
        self.launcher.launch = lambda n: w.open(2, "无标题 - 记事本", ("文本", "edit")) or setattr(w, "kb", None) or True
        w.focused_type = lambda: looks.append(1) or (setattr(w, "kb", w.holds[2][0]) if len(looks) > 2 else None) or (EDIT if w.kb else 50032)
        self.assertTrue(self.do('open "记事本"', 'type "你好"').ok)
        self.assertEqual(w.focused_value(), "你好")

    def test_what_does_not_come_to_the_front_is_not_ok(self):
        w = self.w
        w.names[2] = "记事本"
        w.stuck.add(2)
        for line in ('switch "记事本"', 'open "记事本"'):
            self.assertEqual(self.do(line).status, "failed", line)
        self.assertEqual(self.do('switch "画图"').status, "missing")

    def test_a_page_is_waited_for_also_when_address_and_enter_come_in_one(self):
        """Seen live: the model was asked again while the title was still that of the page before, or only an address."""
        w = self.w
        w.names[1], w.process = "about:blank - Google Chrome", "chrome.exe"
        w.kb = w.put("地址和搜索栏", "edit", value="")
        self.assertTrue(self.do(r'type "https://zh.wikipedia.org/wiki/北京大学\n"').ok)
        self.assertEqual(self.ex.nav, (1, "about:blank - Google Chrome"))
        titles = ["about:blank - Google Chrome", "zh.wikipedia.org/wiki/北京大学 - Google Chrome", "北京大学 - 维基百科 - Google Chrome"]
        seen = []

        def until(met, secs, every=0.1):
            if titles[0] is None:
                return met()
            for t in titles:
                w.names[1] = t
                seen.append(met())
            titles[:] = [None]
            return seen[-1]
        self.ex._until = until
        self.ex.settle(0.1)
        self.assertEqual((seen, self.ex.nav), ([False, False, True], None))
        titles[:], seen[:], now = ["example.com - Google Chrome"] * 2, [], [10.0]          # one that is called like its address
        self.ex.nav = (1, "about:blank - Google Chrome")
        with patch.object(executor.time, "monotonic", lambda: now.append(now[-1] + 0.5) or now[-1]):
            self.ex.settle(0.1)
        self.assertEqual(seen, [False, True])
        self.ex.nav = None
        self.do(r'type "北京\n"')                                               # words in a form of the page: nothing to wait for
        w.kb = w.put("城市", "edit", value="")
        self.ex.nav = None
        self.assertTrue(self.do(r'type "北京\n"').ok)
        self.assertIsNone(self.ex.nav)

    def goes_to(self, title):
        """The browser is sent to a page. It says its name at once and lists what is on it only when it is asked a third time."""
        w, asked = self.w, []
        w.names[1], w.process = "about:blank - Google Chrome", "chrome.exe"
        w.kb = w.put("地址和搜索栏", "edit", value="")
        w.on["text"] = lambda: w.names.__setitem__(1, title)

        def listed(h):
            asked.append(h)
            if len(asked) == 3:
                w.put("历史", "link")
                w.put("北京大学", "text")
            return len(asked) >= 3
        w.page_listed = listed
        return asked

    def test_a_page_is_looked_at_when_something_of_it_can_be_read(self):
        """Seen in every live run: the look after going to an address found the buttons of the browser and nothing else."""
        self.goes_to("北京大学 - 维基百科 - Google Chrome")
        self.assertTrue(self.do(r'type "https://zh.wikipedia.org/wiki/北京大学\n"').ok)
        self.ex.settle()
        self.assertIn("历史", [e.name for e in self.ex.look().elements])

    def test_the_address_does_not_show_that_the_page_is_there(self):
        asked = self.goes_to("北京大学 - 维基百科 - Google Chrome")
        self.assertTrue(self.do(r'type "https://zh.wikipedia.org/wiki/北京大学\n"', 'expect "北京大学"').ok)
        self.assertEqual((len(asked), self.ex.nav), (3, None))
        self.assertIn("历史", [e.name for e in self.ex.look().elements])

    def answers_in_place(self):
        """A shop: what was searched for comes up in the same page, which keeps its name."""
        w = self.w
        self.goes_to("商店 - Google Chrome")
        w.names[1] = "商店 - Google Chrome"
        w.kb = w.put("搜索商品", "edit", value="")
        w.on["text"] = lambda: Timer(0.3, lambda: w.put("红色杯子", "link")).start()
        return w

    def test_a_page_that_answers_in_place_is_not_waited_for(self):
        for line in ('expect "红色杯子"', 'expect gone "正在搜索"'):
            with self.subTest(line):
                self.answers_in_place()
                began = time.monotonic()
                self.assertTrue(self.do(r'type "杯子\n"', line).ok)
                self.assertLess(time.monotonic() - began, 1.5)
                self.doCleanups()
                self.setUp()

    def test_no_longer_than_it_says(self):
        self.answers_in_place()
        began = time.monotonic()
        self.assertEqual(self.do(r'type "杯子\n"', 'expect "登录失败" 500').status, "missing")
        self.assertLess(time.monotonic() - began, 2.4)

    def test_a_page_that_did_not_come_is_not_there(self):
        """Its address stands in the box, and the tab is called that while it loads."""
        w = self.w
        self.goes_to("about:blank - Google Chrome")
        w.page_listed = lambda h: False
        w.on["text"] = lambda: w.put("zh.wikipedia.org/wiki/北京大学", "tab")
        self.assertEqual(self.do(r'type "https://zh.wikipedia.org/wiki/北京大学\n"', 'expect "北京大学" 400').status, "missing")

    def test_a_page_that_never_says_anything_is_not_waited_for_forever(self):
        self.goes_to("一张图 - Google Chrome")
        self.w.page_listed = lambda h: False
        self.do(r'type "https://example.com/a.png\n"')
        began = time.monotonic()
        self.ex.settle()
        self.assertLess(time.monotonic() - began, 3.0)

    def test_a_page_of_settings_that_never_came_is_reported(self):
        self.launcher.launch = lambda n: True
        self.ex._until = lambda met, secs, every=0.1: met()
        self.assertEqual(self.do('open "ms-settings:display"').status, "failed")

    def test_maximize_is_about_the_window_in_front(self):
        w = self.w
        self.ex.look()
        w.open(2, "B")
        self.assertTrue(self.ex.run(parse("maximize")).ok)
        self.assertEqual(self.shown, {2: 3})
        w.classes[2] = "Progman"
        self.assertEqual(self.do("minimize").status, "failed")

    def blank(self):
        self.ex.settle = lambda *a: None
        self.w.kb = self.w.put("文档", "edit", value="")
        return self.do(Command("blank"), 'type "x"')

    def test_a_start_page_is_left_with_esc_and_never_with_enter(self):
        w = self.w
        w.open(2, "PowerPoint", "上周的汇报.pptx", "空白演示文稿")
        w.on["esc"] = lambda: w.names.update({2: "演示文稿1 - PowerPoint"})
        self.assertTrue(self.blank().ok)
        self.assertEqual((w.pressed, w.hits, w.typed), ([(2, "esc")], [], [(2, "x")]))

    def test_or_by_the_name_of_the_blank_one(self):
        w = self.w
        w.open(2, "Excel", "预算.xlsx", "空白工作簿")
        w.does["空白工作簿"] = lambda: w.names.update({2: "工作簿1 - Excel"})
        self.ex._until = lambda met, secs, every=0.1: met()
        self.assertTrue(self.blank().ok)
        self.assertEqual(w.hits, ["空白工作簿"])

    def test_the_blank_one_is_found_in_any_language(self):
        """Seen live: the page said "Blank workbook", the plan "空白工作簿". It was looked for in vain, and the whole table went
        into the search box of that page."""
        for lines in (['click "空白工作簿"', r'type "a\tb\nc\td\n"'], ['maybe click "空白工作簿"', "key ctrl+home", r'type "a\tb\nc\td\n"'], [r'type "a\tb\nc\td\n"']):
            self.setUp()
            w = self.w
            w.open(2, "Excel", "budget.xlsx", "Blank workbook")
            w.classes[2] = "XLMAIN"
            self.ex.settle = lambda *a: None
            w.kb = w.put("Search", "edit", value="")
            w.on["esc"] = lambda: w.names.update({2: "Book1 - Excel"})
            out = self.do(*lines)
            self.assertTrue(out.ok, (lines, out))
            self.assertEqual((w.hits, w.typed), ([], [(2, "a\tb\nc\td\n")]))
            self.assertEqual([k for _, k in w.pressed if k == "esc"], ["esc"])

    def test_one_line_is_for_the_search_box_of_that_page(self):
        w = self.w
        w.open(2, "Excel", "budget.xlsx", "Blank workbook")
        w.classes[2] = "XLMAIN"
        w.kb = w.put("Find a file", "edit", value="")
        self.do('click "Find a file"', r'type "budget\n"')
        self.assertEqual((w.names[2], w.typed), ("Excel", [(2, "budget\n")]))

    def test_somebody_elses_document_is_not_a_blank_one(self):
        w = self.w
        w.open(2, "Excel", "预算.xlsx")
        w.on["esc"] = lambda: w.names.update({2: "预算.xlsx - Excel"})
        out = self.blank()
        self.assertEqual((out.status, w.typed), ("failed", []))
        self.assertIn("预算.xlsx", out.note)

    def save(self, answer="", title="另存为", old=False):
        """Save a document from a program in which the dialog behaves; `answer` is what comes up after Enter."""
        w = self.w
        w.process = "winword.exe"
        w.open(2, "文档1 - Word")
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name, "周报.docx")
        if old:
            path.write_text("old")
            os.utime(path, (time.time() - 900,) * 2)

        def f12():
            w.open(3, title, cls="#32770")
            w.kb = w.put("文件名", "edit", 3, value="文档1.docx")

        def enter():
            if answer:
                w.open(4, answer, cls="#32770")
            else:
                path.write_text("new")
                w.close(3, front=2)

        w.on.update({"f12": f12, "enter": enter})
        self.ex.settle = lambda *a: None
        return path, self.do(Command("saveas", text=str(path)))

    @unittest.skipUnless(sys.platform == "win32", "paths of Windows")
    def test_saving_under_a_name(self):
        path, out = self.save()
        self.assertEqual((out.status, self.w.typed), ("ok", [(3, str(path))]))
        self.assertTrue(path.exists())

    @unittest.skipUnless(sys.platform == "win32", "paths of Windows")
    def test_an_unexpected_box_is_reported_at_once(self):
        t0 = time.monotonic()
        _, out = self.save(title="Microsoft Word")
        self.assertEqual((out.status, self.w.typed), ("failed", []))
        self.assertIn('"Microsoft Word" came up', out.note)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.w.close(3)
        _, out = self.save(answer="无法保存")
        self.assertIn('"无法保存" is waiting for an answer', out.note)

    @unittest.skipUnless(sys.platform == "win32", "paths of Windows")
    def test_an_old_file_is_replaced_only_after_a_yes(self):
        self.answer = False
        path, out = self.save(old=True)
        self.assertEqual((out.status, self.w.pressed, path.read_text()), ("refused", [], "old"))
        self.answer = True
        self.assertTrue(self.save(old=True)[1].ok)

    def beside(self, *box, title="Microsoft Word", yes=True, plain=False):
        """`saveas "终稿.docx"`, and what the program says when there is one already."""
        w, self.answer, answered = self.w, yes, []
        box_hears_escape = title == "Microsoft Word"        # (that of Windows has only Yes and No, and does not)
        w.process = "winword.exe"
        w.open(2, "初稿 - Word")

        def f12():
            w.open(3, "另存为", cls="#32770")
            w.kb = w.put("文件名", "edit", 3, value="初稿.docx")

        def saved():
            for h in (4, 3):
                if h in w.names:
                    w.close(h, front=2)
            w.names[2] = "终稿 - Word"

        def enter():
            if box and 4 not in w.names:
                w.open(4, title, cls="#32770")
                for name, kind in box:
                    w.put(name, kind, 4)
            else:
                answered.append("enter")
                saved()

        w.on.update({"f12": f12, "enter": enter, "alt+y": lambda: (answered.append("alt+y"), saved()),
                     "alt+n": lambda: 4 in w.names and not box_hears_escape and w.close(4, front=3),
                     "esc": lambda: (box_hears_escape and w.close(4, front=3)) if 4 in w.names else w.close(3, front=2)})
        self.ex.settle = lambda *a: None
        return self.do(Command("saveas", text="终稿.docx")), answered

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_name_alone_goes_beside_it(self):
        out, _ = self.beside()
        self.assertEqual((out.status, self.w.typed, self.asked), ("ok", [(3, "终稿.docx")], []))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_whether_there_is_one_already_the_program_says(self):
        word = (("终稿.docx already exists.", "text"), ("Replace existing file.", "radio"), ("OK", "button"))
        for box, title, key in ((word, "Microsoft Word", ["enter"]), ((), "确认另存为", ["alt+y"])):
            with self.subTest(title):
                self.setUp()
                out, answered = self.beside(*(box or (("终稿.docx 已存在。", "text"),)), title=title)
                self.assertEqual((out.status, answered, len(self.asked)), ("ok", key, 1))
                self.assertIn("终稿.docx", str(self.asked[0]))
        self.setUp()
        for box, title in ((word, "Microsoft Word"), ((("终稿.docx 已存在。", "text"),), "确认另存为"), ((("终稿.docx already exists.", "text"),), "Confirm Save As")):
            with self.subTest(title, yes=False):
                self.setUp()
                out, answered = self.beside(*box, title=title, yes=False)
                self.assertEqual((out.status, answered, self.w.fg), ("refused", [], 2))   # and nothing is left open

    def test_text_goes_onto_the_slide_and_not_to_the_small_ones_beside_it(self):
        """A slide was added after a click on a small one, its title was typed, and it stayed empty."""
        w = self.w
        w.classes[1] = "PPTFrameClass"
        w.program = lambda h: "powerpnt.exe"
        small, large, pane = (w.put(n, "item", ctype=t) for n, t in (("Slide 可能的问题", 50007), ("Slide 6", 50025), ("Resources", 50000)))
        w.on["f6"] = lambda: setattr(w, "kb", large)
        for plan, keys in ((("key ctrl+m", "key ctrl+enter", 'type "分工安排"'), ["ctrl+m", "f6", "ctrl+enter"]), (("key ctrl+m", 'type "分工安排"'), ["ctrl+m", "f6"]), (("key delete",), ["delete"])):
            with self.subTest(plan):
                w.kb, w.pressed, w.typed, w.st(large).value = small, [], [], ""
                self.do(*plan)
                self.assertEqual(w.keys, keys)
                self.assertEqual(w.st(large).value, "分工安排" if len(plan) > 1 else "")
        # where all of them are shown at once there is no large one
        w.on["f6"], w.on["shift+f6"] = lambda: setattr(w, "kb", pane), lambda: setattr(w, "kb", small)
        w.kb, w.pressed, w.typed = small, [], []
        out = self.do('type "分工安排"')
        self.assertEqual((out.status, w.typed, w.keys), ("stale", [], ["f6", "shift+f6"]))
        self.assertIn("Slide Sorter", out.note)

    def as_another_kind(self, name="town hall.pdf", kinds=("PowerPoint Presentation (*.pptx)", "PDF (*.pdf)", "MPEG-4 Video (*.mp4)"), moves=True, box=33, folders=(), then="",
                        program="powerpnt.exe", wanders=False, publishes=None, where=True, title="town hall - PowerPoint", writes=True):
        """PowerPoint: what the file becomes is what is chosen in the list under the name, and the title of its window stays.
        `wanders`: for another kind it goes to another folder. `publishes`: this is in front while it writes."""
        w = self.w
        w.process, w.program = program, lambda h: program
        w.open(2, title, cls="PPTFrameClass")
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        at, place = [0], [d.name]
        for x in folders:
            os.mkdir(os.path.join(d.name, x))

        def f12():
            w.open(3, "Save As", cls="#32770")
            w.kb = w.put("File name:", "edit", 3, value="town hall.pptx")

        def enter():
            end = "." + kinds[at[0]].split("*.")[1].rstrip(")") if kinds else ".pptx"
            typed = w.typed[-1][1]
            file = Path(typed if os.path.dirname(typed) else os.path.join(place[0], typed))
            if file.is_dir():
                return                                                       # (it goes into it, and stays open)
            file = file if end == ".*" or file.name.endswith(end) else Path(str(file) + end)
            w.close(3, front=2)
            if publishes is not None:
                w.open(5, publishes, cls="NUIDialog") if publishes else None
                file.write_text("")
                threading.Timer(0.5, lambda: (file.write_text("new"), publishes and w.close(5, front=2))).start()
            elif writes:
                file.write_text("new")
            if then and publishes is None:                                   # shown in another program, or another box of this one
                w.open(6, then, cls="Other")

        def choose(_, n):
            if moves:
                at[0] = n
                if wanders:
                    place[0] = os.path.join(d.name, "templates")
                    os.makedirs(place[0], exist_ok=True)

        w.on.update({"f12": f12, "ctrl+shift+s": f12, "enter": enter, "esc": lambda: w.close(3, front=2) if 3 in w.names else None})
        self.ex.settle = lambda *a: None
        with patch.object(executor.savebox, "kinds_box", lambda dlg: box), patch.object(executor.savebox, "kinds", lambda b: (list(kinds), at[0])), \
                patch.object(executor.savebox, "chosen", lambda b: at[0]), patch.object(executor.savebox, "choose", choose), \
                patch.object(executor.savebox, "folder", lambda dlg: place[0] if where else ""), patch.object(w, "focused_type", lambda: 50003 if w.fg == 3 and w.keys[-1:] != ["ctrl+a"] else 50004):
            out = self.do(Command("saveas", text=name))
        return out, sorted(f.relative_to(d.name).as_posix() for f in Path(d.name).rglob("*") if f.is_file())

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_another_ending_is_another_kind_of_file(self):
        """Seen live, three times out of three: a PDF was wanted, "town hall.pdf.pptx" lay there, and it was said to be done."""
        out, there = self.as_another_kind()
        self.assertEqual((out.status, there), ("ok", ["town hall.pdf"]))
        self.setUp()
        out, there = self.as_another_kind(moves=False)                       # it cannot be chosen: then nothing is saved, and that is said
        self.assertEqual((out.status, there), ("failed", []))
        self.assertIn('"PDF (*.pdf)"', out.note)
        self.setUp()
        out, there = self.as_another_kind(name="town hall 2.pptx")           # the kind it has anyway
        self.assertEqual((out.status, there), ("ok", ["town hall 2.pptx"]))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_what_was_not_written_is_not_called_saved(self):
        """The window's title has the name in it all along: that the file is there is what counts."""
        with patch.object(self.ex, "_until", lambda met, secs, every=0.1, f=self.ex._until: f(met, min(secs, 0.3), every)):
            out, there = self.as_another_kind(kinds=(), box=0)
        self.assertEqual((out.status, there), ("failed", ["town hall.pdf.pptx"]))
        self.assertIn("town hall.pdf.pptx", out.note)

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_what_is_shown_after_it_is_neither_work_nor_a_question(self):
        """The PDF opens in the browser, and is called "Energy saving plan"; and nobody is asked for a file whose own name has the word in it."""
        for name, then in (("Energy saving plan.pdf", "Energy saving plan.pdf - Microsoft Edge"), ("订单确认.pdf", "订单确认.pdf - Microsoft Edge"), ("报告.pdf", "Saving energy at home - Google Chrome")):
            with self.subTest(name):
                self.setUp()
                at = time.monotonic()
                out, there = self.as_another_kind(name, then=then)
                self.assertEqual((out.status, there, self.asked), ("ok", [name], []))
                self.assertLess(time.monotonic() - at, 4)

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_folder_of_that_name(self):
        """There is a folder 报告. A document may be called so too: it is no folder that is written over, and the dialog must not just go into it."""
        out, there = self.as_another_kind("报告", folders=("报告",))
        self.assertEqual((out.status, there, self.asked), ("ok", ["报告.pptx"], []))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_dialog_that_is_open_already_is_used(self):
        """What is printed to a PDF, or a picture that is being downloaded: a key for a dialog, and Esc after it, ended that."""
        w = self.w
        w.open(2, "便条 - Notepad", cls="Notepad")
        for owner in (2, 0):                                                 # (some belong to no window)
            w.keys.clear()
            with tempfile.TemporaryDirectory() as d:
                w.open(3, "将打印输出另存为", cls="#32770")
                w.kb = w.put("文件名:", "edit", 3, value="")
                w.on.update({"enter": lambda: (w.close(3, front=2), threading.Timer(0.6, lambda: Path(w.typed[-1][1]).write_text("new")).start())})
                self.ex.settle = lambda *a: None
                with patch.object(executor.savebox, "is_open", lambda h, t: h == 3), patch.object(executor.savebox, "kinds_box", lambda dlg: 0), patch.object(executor.savebox, "finished", lambda f: True), \
                        patch.object(executor.user32, "GetWindow", lambda h, how: owner, create=True):  # noqa: B023
                    out = self.do(Command("saveas", text=os.path.join(d, "便条.pdf")))
                self.assertEqual((out.status, os.listdir(d)), ("ok", ["便条.pdf"]), (owner, out.note))
            self.assertFalse({"esc", "f12", "ctrl+shift+s"} & set(w.keys))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_name_with_the_word_confirm_in_it_is_no_question(self):
        """Word asks with "File Conversion - 订单确认.txt" how to write the letters: that is no old file, and Alt+Y has no business there."""
        out, there = self.as_another_kind("订单确认.txt", ("Word Document (*.docx)", "Plain Text (*.txt)"), program="winword.exe", writes=False, then="文件转换 - 订单确认.txt")
        self.assertEqual((out.status, self.asked, "alt+y" in self.w.keys), ("failed", [], False))
        self.assertIn("is waiting for an answer", out.note)

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_it_goes_beside_the_document_whatever_the_dialog_does_with_the_kind(self):
        """Office has been seen to go to the folder of the templates by itself."""
        out, there = self.as_another_kind("终稿.dotx", ("Word Document (*.docx)", "Word Template (*.dotx)"), program="winword.exe", wanders=True)
        self.assertEqual((out.status, there), ("ok", ["终稿.dotx"]))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_name_as_it_was_said(self):
        """Without an ending, or with a dot in it: the program puts its own behind it, and that is the file."""
        for name in ("会议纪要", "v1.2 终稿", "2026.12.24 会议", "报告.final"):
            with self.subTest(name):
                self.setUp()
                began = time.monotonic()
                out, there = self.as_another_kind(name)
                self.assertEqual((out.status, there), ("ok", [name + ".pptx"]))
                self.assertLess(time.monotonic() - began, 3)
        self.assertIn("报告.final.pptx", out.note)
        self.setUp()
        out, there = self.as_another_kind("v1.2 终稿", ("Text documents (*.txt)", "All files  (*.*)"), program="notepad.exe")
        self.assertEqual((out.status, there), ("ok", ["v1.2 终稿.txt"]))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_what_a_program_cannot_write_it_is_not_asked_to(self):
        note = ("Text documents (*.txt)", "All files  (*.*)")
        for name, kinds, program in (("终稿.md", ("Word Document (*.docx)", "PDF (*.pdf)"), "winword.exe"), ("笔记.pdf", note, "notepad.exe"), ("图.pdf", ("PNG (*.png)", "JPEG (*.jpg)"), "mspaint.exe")):
            with self.subTest(name):
                self.setUp()
                out, there = self.as_another_kind(name, kinds, program=program)
                self.assertEqual((out.status, there, self.w.fg), ("failed", [], 2))       # and its dialog is closed again
                self.assertIn("Nothing was saved", out.note)
        self.setUp()
        out, there = self.as_another_kind("main.py", note, program="notepad.exe")
        self.assertEqual((out.status, there), ("ok", ["main.py"]))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_what_is_still_being_made_is_not_done(self):
        for front in ("Publishing...", ""):
            with self.subTest(front):
                self.setUp()
                began = time.monotonic()
                out, there = self.as_another_kind(publishes=front)
                self.assertEqual((out.status, there), ("ok", ["town hall.pdf"]))
                self.assertGreater(time.monotonic() - began, 0.5)
        self.setUp()
        with patch.object(self.ex, "_until", lambda met, secs, every=0.1, f=self.ex._until: f(met, min(secs, 0.3), every)):
            out, there = self.as_another_kind("town hall.mp4", publishes="")
        self.assertEqual(out.status, "stale")
        self.assertIn("takes minutes", out.note)
        time.sleep(0.6)

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_a_name_that_was_in_the_title_before_proves_nothing_at_once(self):
        began = time.monotonic()
        out, _ = self.as_another_kind(where=False, writes=False)
        self.assertGreater(time.monotonic() - began, 2)
        self.setUp()
        began = time.monotonic()
        out, there = self.as_another_kind("Energy saving plan.pptx", title="Energy saving plan - PowerPoint")
        self.assertEqual((out.status, there), ("ok", ["Energy saving plan.pptx"]))
        self.assertLess(time.monotonic() - began, 3)

    def test_which_kind_has_this_ending(self):
        from spacedive.savebox import cannot, ending, own, pick
        excel = ["Excel Workbook (*.xlsx)", "Excel Macro-Enabled Workbook (*.xlsm)", "Excel 97-2003 Workbook (*.xls)", "CSV UTF-8 (Comma delimited) (*.csv)", "Web Page (*.htm;*.html)", "Text (Tab delimited) (*.txt)",
                 "CSV (Comma delimited) (*.csv)", "PDF (*.pdf)"]
        bare_ = [k.split(" (*")[0] for k in excel]                            # the Explorer hides the endings
        for end, n in (("xlsx", 0), ("xls", 2), ("csv", 3), ("html", 4), ("txt", 5), ("pdf", 7)):
            self.assertEqual((pick(excel, end), pick(bare_, end)), (n, n), end)
        word = ["Word 文档", "启用宏的 Word 文档", "Word 97-2003 文档", "Word 模板", "Word 97-2003 模板", "PDF", "纯文本"]
        self.assertEqual([pick(word, e) for e in ("docx", "doc", "pdf", "txt", "xyz")], [0, 2, 5, 6, None])
        note = ["文本文档(*.txt)", "所有文件  (*.*)"]
        self.assertEqual([pick(note, e) for e in ("txt", "md")], [0, 1])
        hidden = ["文本文档(*.txt)", "Markdown 文件(*.md)", "所有文件 "]       # Notepad, where the Explorer hides the endings: a text called .pdf is no PDF
        self.assertEqual([(pick(hidden, e), cannot(hidden, e, "notepad.exe")) for e in ("txt", "md", "toml", "pdf", "docx")], [(0, False), (1, False), (2, False), (2, True), (2, True)])
        self.assertEqual([pick(["PNG", "JPEG", "All Files"], e) for e in ("jpg", "xyz")], [1, 2])
        self.assertEqual([own(*x) for x in ((note, 0, ""), (note, 1, ""), (word, 0, "winword.exe"), ([], -1, "excel.exe"))], ["txt", "", "docx", "xlsx"])
        paint = ["PNG (*.png)", "单色位图 (*.bmp;*.dib)", "16 色位图 (*.bmp;*.dib)", "256 色位图 (*.bmp;*.dib)", "24 位位图 (*.bmp;*.dib)", "JPEG (*.jpg;*.jpeg;*.jpe;*.jfif)", "GIF (*.gif)", "TIFF (*.tif;*.tiff)"]
        self.assertEqual([pick(paint, e) for e in ("jpg", "jpeg", "bmp", "png", "tiff")], [5, 5, 4, 0, 7])
        self.assertEqual(pick(["Animated GIF Format (*.gif)", "GIF Graphics Interchange Format (*.gif)"], "gif"), 0)
        self.assertEqual(pick(["Text (Tab delimited) (*.txt)", "Unicode Text (*.txt)"], "txt"), 1)
        self.assertEqual([ending(n) for n in ("a.PDF", "图.jpeg", "v1.2 终稿", "2026.12.24 会议", "Mr. Smith", "会议纪要", "a.7z")], ["pdf", "jpg", "", "", "", "", "7z"])
        self.assertIsNone(pick(excel, "docx"))
        self.assertIsNone(pick([], "pdf"))

    @unittest.skipUnless(sys.platform == "win32", "another dialog")
    def test_no_place_and_no_name(self):
        for text in ("..", "a/b.docx", "资料\\终稿.docx", "a:b"):
            self.assertEqual(self.do(Command("saveas", text=text)).status, "failed", text)

    def test_a_file_name_that_did_not_arrive_is_not_confirmed(self):
        self.w.swallow = True
        _, out = self.save()
        self.assertEqual(out.status, "failed")
        self.assertNotIn("enter", self.w.keys)


# ---------------------------------------------------------------------------- without a model
class Shortcuts(Desk):
    def fast(self, *there, apps=("记事本", "excel"), windows=()):
        return FastPath(lambda n: there.index(n) if n in there else None, lambda n: n in apps, lambda n: n in windows, lambda: "chrome.exe",
                        lambda c: True, front=lambda: skills.Front("app.exe", "x", "Main"), path_exists=lambda p: True)

    def plan(self, text, **more):
        return [str(c) for c in self.fast(**more).plan(text)[0]]

    def test_dictated_words_are_never_cut_or_rewritten(self):
        for said, rest in {"输入今天很好，打开窗户，到外面走走": "输入今天很好，打开窗户，到外面走走",
                           "输入我很抱歉，不是故意的。真的！": "输入我很抱歉，不是故意的。真的！",
                           "打开记事本，输入先打开设置，进入蓝牙，再说": "输入先打开设置，进入蓝牙，再说",
                           "输入打开Excel，新建一个文件": "输入打开Excel，新建一个文件"}.items():
            got = self.fast().plan(said)               # the model gets all of it in one piece, and nothing of it is done as a step
            self.assertEqual(([c.text for c in got[0] if c.op == "type"], got[2]), ([], rest), said)
        self.assertEqual([c.text for c in self.fast().plan("输入你好。")[0]], ["你好"])

    def test_an_order_behind_the_words_is_not_typed(self):
        """Seen live: "弄个 Word 文档，写上三号楼二单元，存到素材里面，叫地址", and all of it stood in the document."""
        for said in ("写上三号楼二单元，存到素材里面，叫地址", "写上会议纪要，居中", "输入你好，发给小李", "写上你好。存一下", "写上你好保存到桌面", "写上你好，下一行写再见",
                     "输入收到发出去", "打上房屋租赁合同打完以后给我打印出来", "写上读书笔记完了导出个PDF给我", "输入欢迎光临顺便翻成英文",
                     "写下价目表并且挪到页面正中间", "写上库存清单打完别忘了转成PDF", "write down chapter one and could you center that",
                     "type hello world, make it bold", "type see you soon and hit enter", "type see you soon and send it"):
            self.assertEqual(self.fast().plan(said)[0], [], said)
        got = self.fast(apps=("Word",)).plan("打开 Word，写上三号楼二单元，存到素材里面")
        self.assertEqual(([c.op for c in got[0]], got[2]), (["open"], "写上三号楼二单元，存到素材里面"))

    def test_a_blank_document_as_people_ask_for_it(self):
        for said, app in {"空白的 Excel 表来一张": "excel", "来一张空白的Excel表": "excel", "给我来个新的 Word 文档": "word", "新建一个Excel表格": "excel", "帮我开个空白PPT": "powerpoint",
                          "空白word文档来一份": "word", "create a new Excel spreadsheet": "excel", "open a blank Word document": "word", "我要一张空白的excel": "excel"}.items():
            self.assertEqual(self.plan(said), [f'open "{app}"', "blank"], said)
        for said in ("打开Word文档", "打开一个Word文档", "Word文档", "Excel表", "把Excel表发给我", "做一个关于猫的PPT", "打开那个Excel表", "要Word文件"):
            self.assertEqual(self.plan(said, apps=()), [], said)
        fast = self.fast()                         # in a folder it may be to be a file there
        fast.front = lambda: skills.Front("explorer.exe", "资料", "CabinetWClass")
        self.assertEqual(fast.plan("新建一个Excel文件")[0], [])

    def test_what_may_be_meant_for_us_is_not_typed(self):
        self.assertEqual(self.plan("输入你好，然后按回车"), [])
        self.assertEqual(split_clauses("给张三发消息说我到了，打开门就行"), ["给张三发消息说我到了，打开门就行"])
        self.assertIsNone(first_clause("帮我写上今天很好，然后"))
        self.assertEqual(first_clause("打开记事本然后写上今天")[0], "打开记事本")

    def test_words_to_type_and_what_they_are_to_be_about(self):
        """"写上一首诗" had "一首诗" typed, "write a cover letter" the words "a cover letter"."""
        fast = FastPath(lambda *a: None, lambda n: n.lower() in ("记事本", "notepad", "画图"), lambda n: False, lambda: "", lambda c: True, settings=Config)
        for text, words in (("写上我爱你", "我爱你"), ("写上生日快乐四个字", "生日快乐"), ("输入你好这两个字", "你好"), ("写上我有四个字要说", "我有四个字要说"),
                            ("写上三点开会", "三点开会"), ("写上一点半开会", "一点半开会"), ("写上今天天气很好", "今天天气很好"), ("写上一个人的旅行", "一个人的旅行"),
                            ("写上我的梦想", "我的梦想"), ('输入"一首诗"', "一首诗"), ("type hello world", "hello world"),
                            ("write my name is Tom", "my name is Tom")):
            self.assertEqual([str(c) for c in fast.match(text)], [str(Command("type", text=words))], text)
        # A pause after "写上" comes as a comma from the recogniser: it was typed too
        for text, words in (("写上，明天去取快递", "明天去取快递"), ("写上，明天去取快递。", "明天去取快递"), ("输入, hello", "hello")):
            self.assertEqual([c.text for c in fast.plan(text)[0]], [words], text)
        for text in ("写上一首诗", "写上三条新年计划", "写上几句祝福的话", "输入今天的日期", "写上现在几点", "输入我的邮箱", "写上这几个字", "写上你好，先别保存",
                     "写上你好，不要发", "write a cover letter", "write an email to my boss about being late", "write hello world, don't save it"):
            self.assertIsNone(fast.match(text), text)
        self.assertEqual(fast.plan("打开记事本，写上一首诗")[1:], (["打开记事本"], "写上一首诗"))
        self.assertEqual(fast.plan("打开记事本，把字体改大一点")[1:], (["打开记事本"], "把字体改大一点"))
        self.assertEqual([c.op for c in fast.match("把字体改大一点")], ["set"])          # said alone it is about its own

    def test_a_running_office_is_checked_for_the_new_document(self):
        self.assertEqual(self.plan("打开 Excel，新建一个空白工作簿", windows=("excel",))[1:], ["key ctrl+n", "blank"])

    def test_every_flow_checks_what_it_did(self):
        front = skills.Front("explorer.exe", "下载", "CabinetWClass")
        item = {"a": 1, "归档": 2}.get
        flows = [[s for n in ("一月", "二月", "三月") for s in skills.by_hand(n)], skills.rename("重命名为 b.txt", front),
                 skills.files("把 a 移到 归档", front, item), skills.files("把 a 复制一份", front, item)]
        for cmds in flows:
            self.assertFalse([c for c in cmds if c.op == "wait"])
            self.assertTrue(any(c.op == "expect" for c in cmds[-2:]))
        self.assertEqual(sum(c.op == "expect" for c in flows[0]), 3)
        named = lambda c, n: re.search(c.text, n) is not None              # noqa: E731
        self.assertTrue(named(flows[1][-1], "b") and named(flows[1][-1], "b.txt") and not named(flows[1][-1], "bb.txt"))
        self.assertTrue(named(flows[3][-1], "a - 副本 (2).txt") and not named(flows[3][-1], "a.txt"))
        front.title = "归档 2025"
        self.assertIsNone(skills.files("把 a 移到 归档", front, item))      # its title would not show that we got there

    def folders(self, taken=()):
        w = self.w
        w.process, w.classes[1] = "explorer.exe", "CabinetWClass"

        def new():
            w.kb = w.put("新建文件夹", "edit", value="")

        def enter():
            e, w.kb = w.kb, None
            name = w.st(e).value
            if name in taken:
                return w.open(2, "合并文件夹", "是", "否")
            w.gone(e)
            w.put(name, "item")

        w.on.update({"ctrl+shift+n": new, "enter": enter})
        return self.do(*skills.new_folder("新建三个文件夹，分别叫一月、二月、三月", skills.Front("explorer.exe", "x", "CabinetWClass"), None))

    def test_three_folders_without_a_fixed_wait(self):
        t0 = time.monotonic()
        self.assertTrue(self.folders().ok)
        self.assertEqual([t for _, t in self.w.typed], ["一月", "二月", "三月"])
        self.assertLess(time.monotonic() - t0, 1.2)                       # 3 x 180 ms of them were a wait

    def test_and_is_no_part_of_a_name(self):
        """The third folder was called 还有秋天: the sentence had come in two breaths."""
        front = skills.Front("explorer.exe", "x", "CabinetWClass")
        for end in ("、还有秋天", "，还有秋天", "还有秋天", "，再加一个秋天", "，还有一个叫秋天", "，以及秋天", "和秋天"):
            got = skills.new_folder("新建三个文件夹，分别叫春天、夏天" + end, front, None)
            self.assertEqual([c.text for c in got or []], ["春天\n夏天\n秋天"], end)
        self.assertIsNone(skills.new_folder("新建三个文件夹，分别叫春天、夏天，最后一个叫秋天", front, None))      # for the planner

    def test_all_at_once_where_windows_makes_them(self):
        w = self.w
        w.process, w.classes[1] = "explorer.exe", "CabinetWClass"
        front = skills.Front("explorer.exe", "x", "CabinetWClass")
        w.on["folders"] = lambda names: [w.put(n, "item") for n in names] and True
        self.assertTrue(self.do(*skills.new_folder("新建三个文件夹，分别叫一月、二月、三月", front, None)).ok)
        self.assertEqual((w.pressed, w.typed, self.ex.journal), ([], [], [("folders", "一月\n二月\n三月", "explorer.exe")]))
        self.assertEqual((undo_count(self.ex.journal), written(self.ex.journal), self.ex.may_finish()), (1, ["一月", "二月", "三月"], ""))
        w.on["folders"] = lambda names: False                           # some of them, or still at it
        out = self.do(*skills.new_folder("新建两个文件夹，分别叫甲、乙", front, None))
        self.assertEqual((out.status, w.pressed), ("unproved", []), "what may be there already must not be made once more")

    def test_what_is_made_with_the_keyboard_is_in_the_journal_once(self):
        self.assertTrue(self.folders().ok)
        self.assertEqual((undo_count(self.ex.journal), [op for op, _, _ in self.ex.journal].count("folders")), (6, 0))

    def test_a_question_in_between_stops_the_flow(self):
        out = self.folders(taken=("二月",))
        self.assertEqual((out.status, [t for _, t in self.w.typed]), ("stale", ["一月", "二月"]))

    def test_words_for_the_new_commands(self):
        self.assertEqual(describe(parse('turn off "蓝牙"')), "关闭「蓝牙」")
        self.assertEqual(describe(parse('expect "完成" 60')), "等「完成」")
        self.assertEqual(describe(parse('expect "完成"')) + describe(parse('ask "哪个"')), "")


# ---------------------------------------------------------------------------- how much it costs
class Overhead(Desk):
    """Everything that is ours: no pause, no glide, and a desktop that answers at once."""

    def median_ms(self, lines, n=60):
        self.ex.new_batch()
        self.ex.look()
        took = []
        for _ in range(n):
            for line in lines:
                c = parse(line)
                t0 = time.perf_counter()
                out = self.ex.run(c)
                took.append((time.perf_counter() - t0) * 1000)
                self.assertTrue(out.ok, out)
        return statistics.median(took)

    def test_a_command_costs_next_to_nothing(self):
        w = self.w
        for i in range(80):
            w.put(f"行 {i}", "item")
        e, box = w.put("七"), w.put("正文", "edit", value="")
        w.does["七"] = lambda: setattr(w.st(e), "value", str(len(w.log)))
        got = {"click #": self.median_ms(['click "七" #80']), "key": self.median_ms(["key right"])}
        w.kb = box
        got["type"] = self.median_ms(['type "你好"'])
        print("  overhead per command, median ms:", ", ".join(f"{k} {v:.2f}" for k, v in got.items()))
        for what, ms in got.items():
            self.assertLess(ms, 15, what)

    def test_only_who_wants_to_watch_waits_for_the_pointer(self):
        """It is a picture: it may arrive a moment after the click it shows."""
        w = self.w
        e = w.put("七")
        w.does["七"] = lambda: setattr(w.st(e), "value", str(len(w.log)))
        self.ex.glide = self.ex.glide_next = 0.2
        for speed, waits in (("fast", False), ("balanced", False), ("deliberate", True)):
            self.ex.cfg.action_speed = speed
            self.ev.clear()
            t0 = time.monotonic()
            self.assertTrue(self.do('click "七"').ok)
            self.assertEqual(time.monotonic() - t0 >= 0.2, waits, speed)
            self.assertEqual([x["ms"] for x in self.ev if x["type"] == "cursor"], [200])


# ---------------------------------------------------------------------------- together with the agent
class Base(unittest.TestCase):
    def setUp(self):
        self.ev = []
        self.a = fake_agent(self.ev.append)
        self.ex = self.a.executor
        self.addCleanup(self.a.quit)
        for target, value in [("user32.GetForegroundWindow", 42), ("P.window_pid", 4), ("P.process_name", "mock.exe")]:
            hook = patch("spacedive.executor." + target, return_value=value)
            hook.start()
            self.addCleanup(hook.stop)


class Unknown(Base):
    def test_what_nobody_carries_out_is_unknown(self):
        self.assertEqual(self.ex.run(Command("teleport", text="x")).status, "unknown")
        self.assertFalse(self.ex.input.mock_calls)
        self.assertFalse(self.ex.journal)

    def test_what_did_not_work_stops_the_reply_and_the_model_is_told(self):
        rounds = []

        def live(messages, **kw):
            rounds.append(messages[-1]["content"])
            yield from (['click "打印"', 'click "保存" #2', "done"] if len(rounds) == 1 else ["done"])

        self.ex.per.wait_for.return_value = T.Match(None, "missing", note='There is no "打印" on screen.', snapshot=self.ex.snap)
        self.a.brain.live = live
        self.assertEqual(self.a._model_loop("打印"), "done")
        self.assertEqual(len(rounds), 2)
        self.assertIn('There is no "打印" on screen.', rounds[1])
        self.ex.input.click.assert_not_called()


class Outcomes(Base):
    def test_only_ok_is_ok_and_nothing_else_is_a_status(self):
        self.assertEqual([s for s in STATUSES if Outcome(s).ok], ["ok"])
        for old in ("look", "relook", "", None):
            with self.assertRaises(ValueError):
                Outcome(old)

    def test_a_no_ends_the_task_and_a_stop_is_no_refusal(self):
        self.a._ask = Mock(return_value=False)
        self.a.brain.live = Mock(side_effect=output('click "付款" #0', "done"))
        self.assertEqual(self.a._model_loop("帮我付款"), "stopped")
        self.a.brain.live.assert_called_once()
        self.a._ask = Mock(side_effect=lambda *a: self.a.stop() or False)
        self.assertEqual(self.ex.run(parse('click "付款" #0')).status, "stopped")
        self.ex.input.click.assert_not_called()

    def test_the_question_points_at_what_comes_after_it(self):
        self.a._ask = Mock(return_value=True)
        plan = [Command("confirm", text="付款"), parse("key tab"), parse('click "保存" #2')]
        self.ex.run(plan[0], upcoming=plan[1:])
        self.a._ask.assert_called_once_with("付款", self.ex.snap.elements[2].rect)

    def test_a_new_task_remembers_nothing_of_the_last(self):
        self.ex.begin(draft_only=True, risk="付款")
        self.ex.run(parse("key tab"))
        self.assertTrue(self.ex.dirty and self.ex.journal and self.ex.fg_mark and self.ex.first_action_ms is not None)
        self.ex.approved = self.ex.want_see = True
        self.ex.begin()
        self.assertFalse(self.ex.dirty or self.ex.journal or self.ex.fg_mark or self.ex.first_action_ms or self.ex.approved
                         or self.ex.want_see or self.ex.draft_only or self.ex.risk)


class Boundary(unittest.TestCase):
    def test_the_executor_works_without_an_agent(self):
        tree = ast.parse(Path(executor.__file__).read_text("utf-8"))
        self.assertNotIn("agent", {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)})
        ev = []
        control = Control(ev.append)
        inp = Mock()
        inp.cursor.return_value = (0, 0)
        ex = Executor(Mock(speeds=(0, 0, 0, 0), action_speed="fast"), ev.append, Mock(self_pid=-1), inp, Mock(), control)
        ex._shape, ex.windows = lambda: (0,), lambda: []
        control.stop.set()
        self.assertEqual(ex.run(parse("key enter")).status, "stopped")
        control.stop.clear()
        control.preempt = True
        self.assertEqual(ex.run(parse("key enter")).status, "preempted")
        inp.combo.assert_not_called()
        self.assertTrue(OK.ok)


if __name__ == "__main__":
    unittest.main()
