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
from spacedive.commands import Command, parse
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
        self.typed.append((self.fg, s))
        if self.kb is not None and not self.swallow:
            self.st(self.kb).value = (self.st(self.kb).value or "") + s
        self.on.get("text", lambda: None)()
        return 3 if self.cut else len(s)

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

    focus_document = lambda self, h: True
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
                              (P, "window_rect", lambda h: (0, 0, 500, 500)),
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
        self.launcher = Mock(site=lambda n: None, is_url=lambda n: False, is_uri=lambda n: n.startswith("ms-"),
                             find_window=lambda n, ws: next((x for x in ws if n in x.title), None))
        self.control = Control(self.ev.append, ask=lambda text, rect=None: self.asked.append(text) or self.answer)
        cfg = Mock(speeds=(0, 0, 0, 0), action_speed="fast", pointer="own")
        self.ex = Executor(cfg, self.ev.append, w, w, self.launcher, self.control)
        self.ex._task_started -= 10

    def do(self, *lines):
        """These commands as one reply, planned on what is there now, up to the first that is not ok."""
        self.ex.new_batch()
        self.ex.look()
        self.ex.dirty = False
        for line in lines:
            out = self.ex.run(parse(line) if isinstance(line, str) else line)
            if not out.ok:
                break
        return out


class AsBefore(Desk):
    """What the Mac's part had changed here by accident."""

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
                self.assertEqual(self.back(h, 1)[1], 1 + deaf)
            self.assertEqual(self.steps, [["旧的"], ["合同.txt"]])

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
        self.w.writing, at[1] = ("周" * 1500, "", ""), 400                    # and of a long one only a part is known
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

    def test_a_hand_on_the_mouse_is_noticed_right_after_our_own_click(self):
        w, ex = self.w, self.ex
        spot = [300, 300]
        w.cursor = lambda: tuple(spot)
        ex.baseline()
        w.last_mouse = time.monotonic()
        w.left_at = ((500, 500), (300, 300))                 # Windows was asked where it is before it had moved it
        spot[:] = 503, 498                                   # where we left it, but for a tremble
        self.assertFalse(ex.user_touched())
        spot[:] = 560, 470
        self.assertTrue(ex.user_touched())
        w.last_mouse = 0.0

    def test_a_hand_that_comes_while_something_is_typed(self):
        """Seen live: the mouse was bumped while a cell was filled in, and the work went on for a second as if nobody were there."""
        w, ex = self.w, self.ex
        spot = [300, 300]
        w.cursor = lambda: tuple(spot)
        w.kb = w.put("B2", "edit", value="")
        ex._task_started = 0.0
        ex.baseline()
        w.on["text"] = lambda: spot.__setitem__(0, 420)
        self.assertTrue(self.do('type "75"').ok)
        self.assertTrue(ex.user_touched())
        ex.baseline()                                        # they said "go on": there it belongs now
        self.assertFalse(ex.user_touched())

    def test_a_pointer_read_somewhere_else_once_is_nobodys_hand(self):
        """Seen live: right after our own click it was read elsewhere, nobody had touched the mouse, and the task stood still for good."""
        w, ex = self.w, self.ex
        reads = [(500, 500), (900, 200), (500, 500)]
        w.cursor = lambda: reads.pop(0) if len(reads) > 1 else reads[0]
        ex.baseline()
        w.left_at, w.last_mouse = ((500, 500),), time.monotonic()
        self.assertFalse(ex.user_touched())
        self.assertEqual((reads, ex.touched_at), ([(500, 500)], []))
        w.last_mouse = 0.0

    def test_our_own_hand_is_not_taken_for_the_persons(self):
        """Seen live: the pointer was looked at in the middle of our own click, and the app stopped to let the person have the mouse."""
        w, ex = self.w, self.ex
        spot = [300, 300]
        w.cursor = lambda: tuple(spot)
        ex.baseline()
        moving, done = threading.Event(), threading.Event()

        def click():
            with w.hand:
                spot[:] = 900, 500                           # moved, and not written down yet
                moving.set()
                done.wait(2)
                w.left_at, w.last_mouse = ((900, 500),), time.monotonic()
        t = threading.Thread(target=click)
        t.start()
        moving.wait(2)
        self.assertFalse(ex.user_touched())
        done.set()
        t.join()
        self.assertFalse(ex.user_touched())
        spot[:] = 700, 500
        self.assertTrue(ex.user_touched())
        w.last_mouse = 0.0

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

    def test_a_yes_holds_for_one_action(self):
        w = self.w
        a, b = w.put("删除"), w.put("清空")
        w.does.update({"删除": lambda: w.gone(a), "清空": lambda: w.gone(b)})
        self.assertTrue(self.do('confirm "删除这一行"', 'click "删除"', 'click "清空"').ok)
        self.assertEqual(self.asked, ["删除这一行", "清空"])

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

    def test_what_is_out_of_view_is_counted_too(self):
        w = self.w
        w.process, w.classes[1] = "explorer.exe", "CabinetWClass"
        w.kb = w.put("z.docx", "item", ctype=50007, selected=True)
        self.answer = False
        with patch.object(folders, "selected", lambda hwnd: (["a.docx", "b.docx", "c.docx"], 500)):
            self.do("key delete")
        self.assertEqual(self.asked, ["删除「a.docx」、「b.docx」、「c.docx」等 500 个"])
        w.process, w.classes[1] = "OUTLOOK.EXE", "rctrl_renwnd32"
        w.put("收件箱", "tree", ctype=50024, selected=True)
        self.do("key ctrl+a", "key delete")
        self.assertEqual(self.asked[1:], ["删除「z.docx」等，是这里全部的内容"])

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
        for said, want in {"输入今天很好，打开窗户，到外面走走": ["今天很好，打开窗户，到外面走走"],
                           "输入我很抱歉，不是故意的。真的！": ["我很抱歉，不是故意的。真的！"],
                           "打开记事本，输入先打开设置，进入蓝牙，再说": ["先打开设置，进入蓝牙，再说"],
                           "输入打开Excel，新建一个文件": ["打开Excel，新建一个文件"], "输入你好。": ["你好"]}.items():
            got = self.fast().plan(said)[0]
            self.assertEqual([c.text for c in got if c.op == "type"], want, said)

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
                            ("写上出门关灯，别忘了带钥匙", "出门关灯，别忘了带钥匙"), ("写上我的梦想", "我的梦想"), ('输入"一首诗"', "一首诗"), ("type hello world", "hello world"),
                            ("write down milk, eggs and bread", "milk, eggs and bread"), ("write my name is Tom", "my name is Tom")):
            self.assertEqual([str(c) for c in fast.match(text)], [str(Command("type", text=words))], text)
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
        plan = [Command("confirm", text="保存吗"), parse("key tab"), parse('click "保存" #2')]
        self.ex.run(plan[0], upcoming=plan[1:])
        self.a._ask.assert_called_once_with("保存吗", self.ex.snap.elements[2].rect)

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
