"""Finding the right thing on screen, acting on it, and knowing whether it worked: with stand-ins for
Windows, so no window, pointer, key or screen is touched.  python tests/test_targets.py"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from spacedive import actions as A  # noqa: E402
from spacedive import effects as F  # noqa: E402
from spacedive import perception as P  # noqa: E402
from spacedive import sheet as S  # noqa: E402
from spacedive import targets as T  # noqa: E402
from spacedive.perception import Element, Snapshot  # noqa: E402

BUTTON, CHECKBOX, EDIT, ITEM, TEXT, DOCUMENT = 50000, 50002, 50004, 50007, 50020, 50030


def screen(*things, **more) -> Snapshot:
    """A look at a window with these things in it, each "kind name" or (kind, name, extras), one below the other."""
    out = []
    for i, t in enumerate(things):
        kind, name, extra = (*t.split(" ", 1), {}) if isinstance(t, str) else (*t, {})[:3]
        extra = dict(extra)
        rect = extra.pop("rect", (100, 40 * i, 300, 40 * i + 30))
        e = Element(i, kind, name, rect)
        for k, v in extra.items():
            setattr(e, k, v)
        out.append(e)
    s = Snapshot(1, "App", "app.exe", (0, 0, 2000, 2000), out, 0.0)
    for k, v in more.items():
        setattr(s, k, v)
    return s


# ---------------------------------------------------------------------------- which one is meant
class Naming(unittest.TestCase):
    """Through Snapshot.resolve and Snapshot.find, which the agent and the fast path call."""

    def finds(self, said, want, *things, n=None):
        got = screen(*things).resolve(said, n)
        self.assertEqual(got.name if got else None, want, said)

    def test_a_loose_match_never_turns_the_meaning_around(self):
        for said, there in (("保存", "不保存"), ("Save", "Don't Save"), ("订阅", "取消订阅"), ("subscribe", "Unsubscribe"),
                            ("删除", "全部删除"), ("send", "Resend"), ("Save", "Save As"), ("静音", "取消静音"), ("delete", "Delete all")):
            self.finds(said, None, f"button {there}")
            self.assertIsNone(screen(f"button {there}").find(said), said)

    def test_numbers_are_whole_numbers(self):
        for said, there in (("1.5", "15"), ("15", "1.5"), ("photo 1", "photo 10"), ("报告1", "报告10"), ("第1章", "第11章"),
                            ("photo 1", "photo 1 (2).jpg"), ("5", "-5"), ("v1.2", "v1.20")):
            self.finds(said, None, f"item {there}")

    def test_the_name_beats_the_number(self):
        self.finds("保存", "保存", "button 不保存", "button 取消", "button 保存", n=0)
        self.finds("photo 1", "photo 1.jpg", "item photo 10.jpg", "item photo 1.jpg", n=0)
        self.finds("Reply", None, "button Forward", n=0)

    def test_the_number_breaks_a_tie_and_confirms_a_part(self):
        self.finds("Delete", "Delete", "button Delete", "button Delete", n=1)
        s = screen("button Delete", "button Delete")
        self.assertEqual(s.resolve("Delete", 1).id, 1)
        self.finds("quarterly", "Open the quarterly numbers for the board meeting", "link Open the quarterly numbers for the board meeting",
                   "link The quarterly party", n=0)

    def test_equals_are_not_silently_the_first(self):
        s = screen("button Delete", "button Delete")
        self.assertIsNone(s.resolve("Delete"))
        self.assertIsNone(s.find("delete"))
        self.assertEqual(s.last_match.why, "ambiguous")

    def test_people_and_files_go_by_their_own_names(self):
        self.finds("张三", "张三 晚上见 12:30", "item 张三丰", "item 张三 晚上见 12:30")
        self.finds("张三", None, "item 张三丰")
        self.finds("report", "report.docx", "item report.docx", "item report final.docx")

    def test_how_people_say_it_still_works(self):
        for said, there in (("保存", "保存(S)"), ("save", "Save  Ctrl+S"), ("保存按钮", "保存"), ("搜索", "搜索框"), ("the cancel button", "Cancel"),
                            ("OK", "ＯＫ"), ("Wi-Fi", "Wi‑Fi"), ("8760", "8,760"), ("设置", "设置…"), ("播放", "播放 (k)")):
            self.finds(said, there, f"button {there}", "button 其他东西")

    def test_a_menu_in_front_comes_before_the_window(self):
        s = screen("button 复制", ("menu", "复制", {"popup": True}))
        self.assertEqual(s.resolve("复制").id, 1)


class Resolving(unittest.TestCase):
    def test_what_tells_equals_apart(self):
        rows = []
        for i, who in enumerate(("Anna", "Bert")):
            y = 100 + 50 * i
            rows += [("text", who, {"rect": (10, y, 90, y + 30)}), ("button", "Remove", {"rect": (400, y, 480, y + 30)})]
        m = T.resolve(screen(*rows), "Remove")
        self.assertEqual((m.why, len(m.candidates)), ("ambiguous", 2))
        self.assertIn('on the row of "Anna"', m.choices[0])
        self.assertIn('on the row of "Bert"', m.note)
        m = T.resolve(screen(*rows), "Remove", within="Bert")
        self.assertEqual((m.why, m.element.id), ("ok", 3))

    def test_containers_and_headings_tell_apart_too(self):
        s = screen(("button", "Add", {"path": ("Cart", "Fruit")}), ("button", "Add", {"path": ("Cart", "Bread")}))
        self.assertIn('in "Fruit"', T.resolve(s, "Add").choices[0])
        self.assertEqual(T.resolve(s, "add", within="bread").element.id, 1)
        s = screen(("text", "Video", {"rect": (10, 0, 90, 20), "heading": True}), ("combo", "Quality", {"rect": (10, 30, 90, 50)}),
                   ("text", "Audio", {"rect": (10, 100, 90, 120), "heading": True}), ("combo", "Quality", {"rect": (10, 130, 90, 150)}))
        self.assertIn('under "Audio"', T.resolve(s, "Quality").choices[1])
        self.assertEqual(T.resolve(s, "Quality", within="audio").element.id, 3)

    def test_nothing_to_tell_them_apart_gives_the_position(self):
        m = T.resolve(screen("button Add", "button Add", "button Add"), "Add")
        self.assertIn("number 2 of 3", m.choices[1])

    def test_missing_says_what_is_there_instead(self):
        m = T.resolve(screen("button 不保存", "button 取消"), "保存")
        self.assertEqual(m.why, "missing")
        self.assertIn("不保存", m.note)
        s = screen("button 取消")
        s.disabled = screen("button 保存").elements
        self.assertIn("greyed out", T.resolve(s, "保存").note)

    def test_kind_narrows_down(self):
        s = screen("link 设置", "button 设置")
        self.assertEqual(T.resolve(s, "设置").why, "ambiguous")
        self.assertEqual(T.resolve(s, "设置", kind="link").element.id, 0)
        self.assertEqual(T.resolve(s, "设置按钮").element.id, 1)

    def test_a_switch_is_a_checkbox_even_when_windows_calls_it_a_button(self):
        s = screen(("button", "Bluetooth", {"state": "[off]"}), "button Bluetooth devices")
        self.assertEqual(T.resolve(s, "Bluetooth", kind="checkbox").element.id, 0)
        self.assertEqual(T.resolve(s, "Bluetooth devices", kind="checkbox").why, "missing")

    def test_the_window_itself_can_be_what_it_is_in(self):
        s = screen("button OK", ("button", "OK", {"path": ("Font",)}), title="Settings")
        self.assertEqual(T.resolve(s, "OK", within="Font").element.id, 1)
        self.assertTrue(T.resolve(screen("button OK", title="Mouse Properties"), "OK", within="Mouse Properties").ok)
        self.assertFalse(T.resolve(screen("button OK", title="Mouse Properties"), "OK", within="Sound").ok)

    def test_a_row_and_the_link_that_fills_it_are_one_thing(self):
        s = screen(("item", "News", {"rect": (0, 0, 200, 40)}), ("link", "News", {"rect": (5, 5, 190, 35)}))
        self.assertEqual(T.resolve(s, "News").element.id, 1)

    def test_the_taskbar_is_read_only_when_the_window_does_not_have_it(self):
        read = []

        def more():
            read.append(1)
            e = Element(-1, "button", "Start", (0, 1900, 40, 1940))
            e.zone = "taskbar"
            return [e]

        s = screen("button Save", more=more)
        self.assertTrue(T.resolve(s, "Save").ok)
        self.assertEqual(read, [])
        self.assertEqual(T.resolve(s, "Start").element.zone, "taskbar")
        T.resolve(s, "nothing like it")
        self.assertEqual(read, [1])


    def test_a_button_is_known_by_its_name_in_the_other_language(self):
        """Seen live: Office speaks English on this Chinese Windows, "加粗" was not found, and that took 4 s."""
        s = screen(("button", "Bold"), ("button", "Save As"), ("combo", "Font Size"), ("button", "Bold Text Options"))
        for said, meant in (("加粗", "Bold"), ("粗体", "Bold"), ("另存为", "Save As"), ("字号", "Font Size")):
            self.assertEqual(T.resolve(s, said).element.name, meant)
        self.assertEqual(T.resolve(screen(("button", "加粗")), "bold").element.name, "加粗")
        for said in ("保存", "字体", "发送", "撤销"):                 # "Save As" is not "Save", and "Font Size" is not "Font"
            m = T.resolve(s, said)
            self.assertEqual((m.why, m.element), ("missing", None), said)
            self.assertIn(said, m.note)

    def test_the_name_as_it_was_said_comes_first(self):
        s = screen(("button", "Close"), ("button", "关闭提醒"), ("button", "Cancel"), ("button", "Cancel", {"rect": (300, 300, 380, 330)}))
        m = T.resolve(s, "关闭")
        self.assertIn("关闭提醒", [e.name for e in (m.element, *m.candidates) if e])
        self.assertEqual(T.resolve(s, "取消").why, "ambiguous")

    def test_greyed_out_in_the_other_language(self):
        s = screen(("button", "File"))
        s.disabled = [Element(0, "button", "Bold", (0, 0, 9, 9))]
        m = T.resolve(s, "加粗")
        self.assertEqual((m.why, m.candidates[0].name), ("missing", "Bold"))
        self.assertIn("greyed out", m.note)


class Identity(unittest.TestCase):
    def test_a_target_survives_a_second_look(self):
        a = screen(("button", "Send", {"key": (42, 1)}), ("button", "Send", {"key": (42, 2)}))
        b = screen(("text", "new line", {"key": (42, 9)}), ("button", "Send", {"key": (42, 1)}), ("button", "Send", {"key": (42, 2)}))
        self.assertEqual([e.id for e in b.elements if T.same(a.elements[1], e)], [2])

    def test_made_anew_it_is_known_by_its_id_and_place(self):
        a = screen(("button", "Go", {"key": (1,), "auto": "go", "path": ("Bar",)}))
        b = screen(("button", "Go", {"key": (7,), "auto": "x", "path": ("Foot",)}), ("button", "Go", {"key": (8,), "auto": "go", "path": ("Bar",)}))
        a.elements[0].key = ()
        self.assertEqual([e.id for e in b.elements if T.same(a.elements[0], e)], [1])

    def test_a_row_that_was_handed_to_another_file_is_not_the_same(self):
        a = screen(("item", "photo 2", {"key": (5, 2)}))
        self.assertFalse(T.same(a.elements[0], screen(("item", "photo 3", {"key": (5, 2)})).elements[0]))
        self.assertTrue(T.same(a.elements[0], screen(("item", "photo 2", {"key": (5, 2)})).elements[0]))

    def test_diff_names_what_came_went_and_changed(self):
        a = screen(("button", "Play", {"key": (1,)}), ("checkbox", "Loop", {"key": (2,), "state": "[ ]"}), ("button", "Old", {"key": (3,)}))
        b = screen(("menu", "Copy", {"key": (9,), "popup": True}), ("checkbox", "Loop", {"key": (2,), "state": "[x]"}), ("button", "Play", {"key": (1,)}))
        d = T.diff(a, b)
        self.assertEqual(([e.name for e in d.added], [e.name for e in d.removed]), (["Copy"], ["Old"]))
        self.assertEqual(d.lines(), ['changed: checkbox "Loop" #1 [x] (state "[ ]" -> "[x]")', 'new: menu "Copy" #0', 'gone: "Old"'])
        self.assertFalse(T.diff(a, a))
        many = T.diff(screen(), screen(*(f"button b{i}" for i in range(40))))
        self.assertEqual(len(many.lines(6)), 6)
        self.assertIn("35 more", many.lines(6)[-1])

    def test_only_moved_is_no_change(self):
        a, b = screen("button A"), screen("button A")
        b.elements[0].rect = (0, 500, 50, 520)
        self.assertFalse(T.diff(a, b))


# ---------------------------------------------------------------------------- what the model is shown
class Listing(unittest.TestCase):
    def test_an_open_menu_is_listed_whole_and_first(self):
        rows = [Element(-1, "button", f"b{i}", (0, 20 * i, 90, 20 * i + 18)) for i in range(T.MAX_INTERACTIVE + 10)]
        for i in range(60):
            e = Element(-1, "menu", f"m{i}", (0, 5000 + 20 * i, 90, 5018 + 20 * i))
            e.popup = True
            rows.append(e)
        out = T.arrange(rows)
        self.assertEqual(sum(e.popup and e.listed for e in out), 60)
        self.assertTrue(all(e.popup for e in out[:60]))
        s = Snapshot(1, "", "", (0, 0, 1, 1), out, 0.0)
        text = s.listing()
        self.assertLess(text.index('"m59"'), text.index('"b0"'))
        self.assertIn("(and 10 more controls", text)
        self.assertEqual(s.resolve(f"b{T.MAX_INTERACTIVE + 9}").name, f"b{T.MAX_INTERACTIVE + 9}")     # not listed, still found

    def sheet(self, **filled):
        """As Excel lists itself: some buttons, the letters and numbers along the edge, and a cell for every place."""
        rows = [Element(-1, "button", f"b{i}", (20 * i, 0, 20 * i + 18, 18)) for i in range(5)]
        rows += [Element(-1, "row", c, (60 * i, 100, 60 * i + 58, 118), ctype=T.DATA_TYPE) for i, c in enumerate("ABCDEF")]
        for n in range(1, 41):
            rows.append(Element(-1, "row", str(n), (-60, 100 + 20 * n, -2, 118 + 20 * n), ctype=50034))
            rows += [Element(-1, "row", f"{c}{n}", (60 * i, 100 + 20 * n, 60 * i + 58, 118 + 20 * n), filled.get(f"{c}{n}"), key=(i, n), ctype=T.DATA_TYPE,
                             state="[selected]" if f"{c}{n}" == "B3" else "") for i, c in enumerate("ABCDEF")]
        rows.append(Element(-1, "tab", "Sheet1", (0, 2000, 60, 2018)))
        return Snapshot(1, "进度 - Excel", "EXCEL.EXE", (0, 0, 9000, 9000), T.arrange(rows), 0.0)

    def test_what_stands_in_the_cells_is_told_row_by_row(self):
        """Seen live: the model had to read the table off a picture, and wrote into the row above the right one."""
        a = self.sheet(A1="项目", B1="负责人", A2="归档", B2="李强", A3="图纸", B3="吴倩", C3="55")
        text = a.listing()
        self.assertIn('A1="项目"  B1="负责人"\nA2="归档"  B2="李强"\nA3="图纸"  B3="吴倩"  C3="55"\nSelected: B3\n', text)
        self.assertNotIn("more controls", text)                             # 240 empty cells are no news
        self.assertNotIn('"F7"', text)
        self.assertIn('tab "Sheet1"', text)
        self.assertEqual(a.resolve("F7").name, "F7")                        # still there to be clicked
        b = self.sheet(A1="项目", B1="负责人", A2="归档", B2="李强", A3="图纸", B3="吴倩", C3="80")
        self.assertIn('(value "55" -> "80")', "\n".join(T.diff(a, b).lines()))

    def test_a_long_sheet_is_cut_and_says_so(self):
        text = self.sheet(**{f"{c}{n}": "很长的一段话" * 15 for n in range(1, 41) for c in "ABC"}).listing()
        self.assertRegex(text, r"\(and \d+ more rows\)")
        self.assertLess(len(text), T.MAX_CELLS + 1500)

    def test_the_text_of_a_document_is_told_with_the_caret(self):
        a = screen("button A", writing=("周报\n本周进度如下", "", ""))
        self.assertIn("▮ is the caret):\n周报\n本周进度如下▮\n", a.listing())
        self.assertIn("⟦进度⟧", screen("button A", writing=("本周", "进度", "如下")).listing())
        self.assertNotIn("document", screen("button A").listing())
        b = screen("button A", writing=("周报\n本周进度如下\n预算还没批", "", ""))
        self.assertIn('"" -> "\n预算还没批"', "\n".join(T.diff(a, b).lines()))
        self.assertFalse(T.diff(a, screen("button A", writing=("周报", "", "\n本周进度如下"))))         # only the caret went somewhere else

    def test_a_pane_that_never_answers_does_not_take_excel_with_it(self):
        """Seen live: with the pane of an add-in in it, Excel read as a whole gave nothing at all, for as long as anybody waited."""
        class El:
            def __init__(self, h, *kids, own=()):
                self.h, self.kids, self.own = h, kids, own

            def GetCachedPropertyValue(self, p):
                return (42, self.h)                                       # a thing drawn in a window has that window's number here

            def GetCachedChildren(self):
                return None

            def FindAllBuildCache(self, *a):
                if self.h == 5:
                    time.sleep(5)
                return SimpleNamespace(Length=len(self.own), GetElement=lambda i: self.own[i])
        sheet = El(3)
        els = {1: El(1, 2, 3, own=(El(10), sheet)), 2: El(2, 4, 5), 3: sheet, 4: El(4), 5: El(5)}      # 2: a dock with a pane (4) and one that hangs (5)
        asked = []

        def read(h, _):
            asked.append(h)
            if h in (2, 5) and _ == "tree":
                time.sleep(5)
            return els[h]
        per = P.Perception.__new__(P.Perception)
        per._bad_parts, per._parts, per._late, per.tree, per.cache, per.windowless = {}, {}, {}, "tree", "cache", None
        per.uia = SimpleNamespace(ElementFromHandleBuildCache=read, ElementFromHandle=lambda h: els[h])
        with patch.object(P, "window_class", lambda h: "XLMAIN"), patch.object(P, "child_windows", lambda h: list(els[h].kids)), \
                patch.object(P.user32, "IsWindow", lambda h: True), patch.object(P.sheet, "read", lambda top: None):
            for limit in (3.5, 0.4):                                      # the second look knows what hangs
                nodes, asked[:] = [], []
                t0 = time.monotonic()
                self.assertTrue(per._tree_of(1, nodes, time.monotonic() + 4.0))
                self.assertLess(time.monotonic() - t0, limit)
                self.assertEqual(sorted(el.h for el, _ in nodes), [1, 2, 3, 4, 5, 10])             # each once, the hanging one as a thing without parts
                self.assertTrue(all(p < i for i, (_, p) in enumerate(nodes)))

    def test_old_partial_and_unreadable_are_said(self):
        self.assertIn("not answering", screen("button A", stale=40.0).listing())
        self.assertIn("Only part", screen("button A", partial=True).listing())
        self.assertIn("could not be read: no language", screen("button A", screen_error="no language").listing())


# ---------------------------------------------------------------------------- waiting for it
class Clock:
    """A screen that changes at set times, on a clock that only moves when somebody waits."""

    def __init__(self, *frames, **things):
        self.t, self.frames, self.looks = 0.0, sorted(frames, key=lambda f: f[0]), 0
        self.at = things.get("at", lambda e, t: e.rect)

    def look(self):
        self.looks += 1
        return [s for t, s in self.frames if t <= self.t][-1]

    def pause(self, secs):
        """Ends with the next change, like the real one."""
        nxt = min((t for t, _ in self.frames if t > self.t), default=1e9)
        self.t = min(self.t + secs, max(nxt, self.t + 1e-6))

    def wait(self, name, **more):
        return T.wait_for(self.look, name, pause=self.pause, now=lambda: self.t, live=lambda e: self.at(e, self.t), **more)


class Waiting(unittest.TestCase):
    def test_it_ends_with_the_change_and_not_with_a_clock(self):
        c = Clock((0, screen("button File")), (1.37, screen("button File", ("menu", "Save as", {"popup": True}))))
        m = c.wait("Save as")
        self.assertTrue(m.ok)
        self.assertLess(c.t, 1.45)

    def test_a_dialog_in_another_window_counts(self):
        dialog = screen("button 保存")
        dialog.hwnd, dialog.title = 2, "另存为"
        m = Clock((0, screen("button 打开")), (0.6, dialog)).wait("保存")
        self.assertEqual((m.why, m.snapshot.hwnd), ("ok", 2))

    def test_what_is_left_of_the_old_screen_is_not_taken_while_something_is_opening(self):
        before = screen(("button", "保存", {"key": (1,)}))
        dialog = screen(("button", "保存", {"key": (2,)}))
        dialog.hwnd = 2
        m = Clock((0, before), (0.2, dialog)).wait("保存", base=before)
        self.assertEqual(m.element.key, (2,))
        c = Clock((0, before))
        self.assertEqual(c.wait("保存", base=before).element.key, (1,))        # nothing is opening: then it is that one
        self.assertLess(c.t, 0.6)

    def test_it_waits_until_it_stands_still(self):
        def at(e, t):
            return (0, int(300 - min(t, 0.5) * 400), 100, int(330 - min(t, 0.5) * 400))      # slides in for half a second

        c = Clock((0, screen("button OK")), at=at)
        m = c.wait("OK")
        self.assertTrue(m.ok)
        self.assertGreaterEqual(c.t, 0.5)
        self.assertEqual(m.element.rect, (0, 100, 100, 130))

    def test_several_equals_are_reported_and_a_new_one_among_them_is_taken(self):
        one, two = ("button", "OK", {"key": (1,)}), ("button", "OK", {"key": (2,)})
        c = Clock((0, screen(one, two)))
        self.assertEqual(c.wait("OK").why, "ambiguous")
        self.assertLess(c.t, 1.0)
        self.assertEqual(Clock((0, screen(one, two))).wait("OK", base=screen(one)).element.key, (2,))
        self.assertEqual(Clock((0, screen(one, two))).wait("OK", base=screen(one, two), number=1).element.key, (2,))

    def test_stop_ends_it(self):
        c = Clock((0, screen("button A")))
        m = c.wait("B", stop=lambda: c.t > 0.3)
        self.assertEqual((m.why, m.element), ("stopped", None))
        self.assertLess(c.t, 0.6)

    def test_missing_is_known_before_the_time_is_up_when_nothing_happens(self):
        c = Clock((0, screen("button A")))
        self.assertEqual(c.wait("B", timeout=20).why, "missing")
        self.assertLess(c.t, 3)
        c = Clock(*((i * 0.5, screen(*(f"text line {k}" for k in range(i + 1)))) for i in range(20)), (9.8, screen("button B")))
        self.assertTrue(c.wait("B", timeout=20).ok)                                   # a page that is still loading is waited for

    def test_a_running_clock_keeps_nobody_waiting(self):
        """On a page with a player or a timer something changes all the time, always in the same place."""
        def page(*more):
            return lambda i: (i * 0.3, screen(f"text 0:{i:02}", *more))

        c = Clock(*map(page("button A"), range(40)))
        self.assertEqual(c.wait("B", idle=lambda: c.t % 0.3).why, "missing")
        self.assertLess(c.t, 3.6)
        one, two = ("button", "OK", {"key": (1,)}), ("button", "OK", {"key": (2,)})
        c = Clock(*map(page(one, two), range(40)))
        self.assertEqual(c.wait("OK", idle=lambda: c.t % 0.3).why, "ambiguous")
        self.assertLess(c.t, 1.3)

    def test_greyed_out_is_not_ready(self):
        off = screen("button Cancel")
        off.disabled = screen("button Next").elements
        c = Clock((0, off), (0.9, screen("button Cancel", "button Next")))
        self.assertTrue(c.wait("Next").ok)
        self.assertGreaterEqual(c.t, 0.9)

    def test_it_is_found_beyond_the_edge_of_a_list(self):
        far = Element(-1, "item", "Zebra", (0, 9000, 10, 9010))
        self.assertIs(Clock((0, screen("item Ape"))).wait("Zebra", hidden=lambda n: [far]).element, far)
        self.assertEqual(Clock((0, screen("item Ape"))).wait("Zebra", hidden=lambda n: [far, far]).why, "missing")


class Reports(unittest.TestCase):
    """The change reports of Windows, fed by hand."""

    def setUp(self):
        self.ev = P.Events(hook=False)

    def test_a_wait_ends_with_the_report(self):
        threading.Timer(0.05, lambda: self.ev.note(0x8000, {1}, ("x",))).start()
        t0 = time.monotonic()
        self.assertTrue(self.ev.wait(self.ev.seq, 2.0))
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertFalse(self.ev.wait(self.ev.seq, 0.02))
        self.assertFalse(self.ev.wait(self.ev.seq, 5.0, stop=lambda: True))

    def test_quiet_means_quiet(self):
        end = time.monotonic() + 0.25

        def busy():
            n = 0
            while time.monotonic() < end:
                self.ev.note(0x8000, {1}, ("x", n := n + 1))
                time.sleep(0.02)

        threading.Thread(target=busy).start()
        t0 = time.monotonic()
        self.assertEqual(self.ev.quiet(1, still=0.08, cap=2.0), "quiet")
        self.assertGreater(time.monotonic() - t0, 0.25)
        self.assertLess(time.monotonic() - t0, 0.8)

    def test_a_clock_does_not_hold_it_up_and_a_busy_page_has_a_limit(self):
        for source, want in ((lambda n: ("clock",), "quiet"), (lambda n: ("row", n), "cap")):
            over = threading.Event()

            def tick():
                n = 0
                while not over.is_set():
                    self.ev.note(0x800E, {1}, source(n := n + 1))
                    time.sleep(0.02)

            t = threading.Thread(target=tick)
            t.start()
            self.assertEqual(self.ev.quiet(1, still=0.1, cap=0.6), want)
            over.set()
            t.join()

    def test_what_our_last_action_changed_is_not_changing_by_itself(self):
        with patch.object(P.Events, "poked", 0.0):
            self.ev.note(0x800C, {1}, ("clock",))
            P.Events.poke()
            for source in ("clock", "display"):
                self.ev.note(0x800C, {1}, (source,))
            self.assertEqual(self.ev.busy_before(1), {("clock",)})

    def test_other_windows_do_not_count_but_a_menu_does(self):
        seq = self.ev.seq
        self.ev.note(0x8000, {7}, ("x",))
        self.assertEqual(self.ev.since(seq, 1), [])
        self.ev.note(0x0006, {0}, ("menu",))
        self.assertEqual(len(self.ev.since(seq, 1)), 1)


# ---------------------------------------------------------------------------- perception, with a made-up accessibility tree
class Node:
    def __init__(self, ctype, name, rect=(10, 10, 90, 40), kids=(), **props):
        self.CachedControlType, self.CachedName, self.kids, self.props = ctype, name, kids, props
        self.CachedBoundingRectangle = SimpleNamespace(left=rect[0], top=rect[1], right=rect[2], bottom=rect[3])
        self.CachedIsEnabled = props.get("enabled", True)

    def GetCachedPropertyValue(self, p):
        return self.props.get({P.P_KEY: "key", P.P_AUTOID: "auto", P.P_VALUE: "value", P.P_TOGGLE: "toggle", P.P_FRAME: "frame",
                               P.P_PASSWORD: "password", P.P_FOCUS: "focus"}.get(p), None)

    def GetCachedChildren(self):
        return SimpleNamespace(Length=len(self.kids), GetElement=lambda i: self.kids[i]) if self.kids else None


def eyes(**windows) -> P.Perception:
    """A Perception without COM. `windows` are w<number>=Node, a function that makes one, or an exception."""
    per = P.Perception.__new__(P.Perception)
    per.events = P.Events(hook=False)
    per._trees, per._pending, per._bad_parts, per._slow_classes = {}, {}, {}, set()
    per._warm, per._warming, per._watched, per._reader = set(), {}, 0, None
    per.self_pid, per.last_target, per.whole_desktop = -1, 1, True
    per.tree = per.cache = None
    per.reads = []
    per.side = []
    per._watch = lambda h: None
    per._companions = lambda h: per.side
    per._icons = lambda h: 0

    def tree(h, _):
        per.reads.append(h)
        got = windows[f"w{h}"]
        got = got() if callable(got) else got
        if isinstance(got, Exception):
            raise got
        return got

    per.uia = SimpleNamespace(ElementFromHandleBuildCache=tree)
    return per


class Seeing(unittest.TestCase):
    def setUp(self):
        for name, fake in (("window_rect", lambda h: (0, 0, 1000, 1000)), ("window_title", lambda h: f"w{h}"), ("window_pid", lambda h: h),
                           ("window_class", lambda h: "Main"), ("process_name", lambda p: "app.exe")):
            p = patch.object(P, name, fake)
            p.start()
            self.addCleanup(p.stop)
        self.user32 = Mock(FindWindowW=lambda *a: 9, IsWindowVisible=lambda h: True)
        p = patch.object(P, "user32", self.user32)
        p.start()
        self.addCleanup(p.stop)

    def test_text_read_off_the_screen_is_checked_again(self):
        per = P.Perception.__new__(P.Perception)
        e = Element(0, "text", "报告1", (100, 100, 160, 120), zone="screen")
        for seen, want in ((None, False), ("报告10", False), ("别的", False), ("报告1", True)):
            hits = [SimpleNamespace(text=seen, rect=(102, 101, 162, 121))] if seen else []
            per._ocr = per._reader = SimpleNamespace(read=lambda region=None: hits)
            per._ocr = lambda: per._reader
            self.assertEqual(per.still_there(e), want, seen)
        self.assertEqual(e.rect, (102, 101, 162, 121))                    # and the point to click is where it is now

    def test_no_answer_is_not_a_yes(self):
        per = P.Perception.__new__(P.Perception)
        per._timed = lambda fn, secs, default=None: default
        self.assertFalse(per.still_there(Element(0, "button", "OK", (0, 0, 10, 10), raw=object())))

    def test_a_failed_recogniser_is_said_and_tried_again(self):
        per = P.Perception.__new__(P.Perception)
        per._reader = Mock()
        per._reader.read.side_effect = RuntimeError("no recogniser language")
        s = screen("button A")
        self.assertEqual(per.add_screen_text(s), 0)
        self.assertFalse(s.screen_read)
        self.assertIn("no recogniser language", s.listing())

    def test_menu_window_and_taskbar(self):
        win = Node(50032, "App", (0, 0, 1000, 1000), [Node(50033, "Tools", (0, 0, 900, 90), [Node(BUTTON, "Save", key=(1, 2), frame="XAML")])])
        per = eyes(w1=win, w5=Node(50009, "", (0, 0, 500, 500), [Node(50011, "Copy")]), w9=Node(50033, "Taskbar", kids=[Node(BUTTON, "Start")]))
        per.side = [5]
        s = per.snapshot(1)
        self.assertEqual((s.screen_read, s.stale, s.partial, s.screen_error), (False, 0.0, False, ""))
        self.assertEqual([(e.name, e.popup) for e in s.elements], [("Copy", True), ("Save", False)])
        save = s.elements[1]
        self.assertEqual((save.key, save.path, save.frame, save.hwnd), ((1, 2), ("Tools",), "XAML", 1))
        self.assertNotIn(9, per.reads)                                    # nobody asked for the taskbar
        self.assertEqual(save.state, "")
        self.assertEqual(s.resolve("Start").zone, "taskbar")
        self.assertEqual(per.reads.count(9), 1)

    def test_a_switch_says_when_it_is_off(self):
        kids = [Node(BUTTON, "Bold", toggle=0), Node(BUTTON, "Italic", toggle=1), Node(BUTTON, "Save", toggle=2)]
        s = eyes(w1=Node(50032, "App", (0, 0, 1000, 1000), kids)).snapshot(1)
        self.assertEqual({e.name: e.state for e in s.elements}, {"Bold": "[off]", "Italic": "[on]", "Save": ""})

    def test_windows_are_read_at_the_same_time(self):
        def slow(name):
            def make():
                time.sleep(0.15)
                return Node(50032, "", (0, 0, 900, 900), [Node(BUTTON, name)])
            return make

        per = eyes(w1=slow("a"), w5=slow("b"), w6=slow("c"))
        per.side = [5, 6]
        t0 = time.monotonic()
        self.assertEqual(len(per.snapshot(1).elements), 3)
        self.assertLess(time.monotonic() - t0, 0.4)

    def test_a_window_that_stops_answering(self):
        go = threading.Event()
        state = {"hang": False}

        def make():
            if state["hang"]:
                go.wait(3)
            return Node(50032, "", (0, 0, 900, 900), [Node(BUTTON, "Save")])

        per = eyes(w1=make)
        per._read([(1, 1.0, True)])
        state["hang"] = True
        t0 = time.monotonic()
        tree = per._read([(1, 0.1, True)])[1]
        self.assertGreater(tree.age, 0)                                   # what it held before, marked as old
        self.assertEqual(per._read([(1, 0.1, True)])[1].age > 0, True)
        self.assertEqual(per.reads.count(1), 2)                           # and it is not asked a third time meanwhile
        self.assertLess(time.monotonic() - t0, 0.5)
        with patch.object(per, "_read", lambda wants, fresh=False: {1: tree}):
            self.assertIn("not answering", per.snapshot(1, taskbar=False).listing())
        go.set()

    def test_what_was_read_in_time_is_used(self):
        """The part-by-part read got 7 s from itself and 4.5 s from whoever waited for it: all of it was lost."""
        per = eyes()

        def crawl(h, nodes, until, parts):
            nodes += [(Node(50032, "", (0, 0, 900, 900)), -1), (Node(BUTTON, "Save"), 0)]
            time.sleep(0.6)
            return True

        per._tree_of = crawl
        tree = per._read([(1, 0.1, True)])[1]
        self.assertTrue(tree.partial)
        self.assertEqual([e.name for e in per._rows(tree, 1)[0]], ["Save"])

    def test_nothing_changed_means_no_second_read(self):
        per = eyes(w1=lambda: Node(50032, "", (0, 0, 900, 900), [Node(BUTTON, "Save")]))
        per.events.alive = True
        per.events.note(0x800E, {1}, ("x",))                              # this window does report its changes
        per.events.last[1] -= 5
        with patch.object(P, "_last_input", lambda: time.monotonic() - 5), patch.object(P.Events, "poked", 0.0):
            for _ in range(3):
                per._read([(1, 1.0, True)])
            self.assertEqual(per.reads, [1])
            per.events.note(0x800E, {1}, ("x",))
            per._read([(1, 1.0, True)])
            self.assertEqual(per.reads, [1, 1])                           # it reported something
            per.events.last[1] -= 5
            per._trees[1].began -= 0
            P.Events.poke()
            per._read([(1, 1.0, True)])
            self.assertEqual(per.reads, [1, 1, 1])                        # we pressed something

    def test_a_browser_is_not_believed_when_it_reports_nothing(self):
        n = iter(range(100))
        per = eyes(w1=lambda: Node(50032, "", (0, 0, 900, 900), [Node(TEXT, f"line {min(next(n), 3)}")]))
        per.events.alive = True
        per.events.talks.add(1)
        per.front = lambda: 1
        self.assertTrue(per.reports(1))
        with patch.object(P, "window_class", lambda h: "Chrome_WidgetWin_1"):
            self.assertFalse(per.reports(1))
            self.assertEqual(per.settle(1, still=0.02, cap=2.0), "quiet")
            self.assertEqual(len(per.reads), 5)                           # until two looks were the same
            n = iter(range(100))
            per.uia = SimpleNamespace(ElementFromHandleBuildCache=lambda h, _: Node(50032, "", kids=[Node(TEXT, f"line {next(n)}")]))
            self.assertEqual(per.settle(1, still=0.02, cap=0.2), "cap")
            self.assertEqual(per.settle(1, still=0.02, cap=0.2, stop=lambda: True), "stopped")

    def test_a_silent_window_is_always_read(self):
        per = eyes(w1=lambda: Node(50032, "", (0, 0, 900, 900), [Node(BUTTON, "Save")]))
        per.events.alive = True
        with patch.object(P, "_last_input", lambda: time.monotonic() - 5):
            for _ in range(2):
                per._read([(1, 1.0, True)])
        self.assertEqual(per.reads, [1, 1])

    def test_a_late_answer_of_the_point_before_is_asked_again(self):
        per = P.Perception.__new__(P.Perception)
        said = [("other", 'button "Back"'), ("yes", "")]
        per._timed = lambda fn, secs, default=None: said.pop(0)
        self.assertEqual(per.hit(Element(0, "button", "Save", (0, 0, 9, 9)), 1, 1)[0], "yes")
        said[:] = [("other", 'button "Back"')] * 2
        self.assertEqual(per.hit(Element(0, "button", "Save", (0, 0, 9, 9)), 1, 1)[0], "other")


class PageOfABrowser(unittest.TestCase):
    def test_a_page_is_there_when_something_is_listed_in_it(self):
        bare = lambda: Node(50032, "北京大学 - Google Chrome", (0, 0, 900, 900), [Node(BUTTON, "重新加载", (0, 0, 9, 9))])  # noqa: E731
        empty = lambda: Node(50032, "北京大学 - Google Chrome", (0, 0, 900, 900), [Node(50030, "北京大学", (0, 90, 900, 900))])  # noqa: E731
        page = lambda: Node(50032, "北京大学 - Google Chrome", (0, 0, 900, 900), [  # noqa: E731
            Node(50030, "北京大学", (0, 90, 900, 900), [Node(BUTTON, "历史", (0, 100, 90, 130))])])
        now = [bare]
        with patch.object(P, "window_rect", lambda h: (0, 0, 900, 900)), patch.object(P, "window_title", lambda h: "x"), \
                patch.object(P, "window_class", lambda h: "Chrome_WidgetWin_1"):
            per = eyes(w1=lambda: now[0]())
            per._warm.add(1)                               # the page before this one had been read
            for now[0], there in ((bare, False), (empty, False), (page, True)):
                self.assertEqual(per.page_listed(1), there)
            self.assertNotIn(1, per._warm)                 # it may still be growing: the next look makes sure
            self.assertTrue(per._is_warm(1, per._read([(1, 1.0, True)], fresh=True)[1]))
            now[0] = lambda: Node(50032, "北京大学 - Google Chrome", (0, 0, 900, 900), [
                Node(50030, "北京大学", (0, 90, 600, 900)), Node(50030, "DevTools", (600, 90, 900, 900), [Node(BUTTON, "Elements", (600, 100, 690, 130))])])
            self.assertFalse(per.page_listed(1))           # what stands beside the page is not the page
            now[0] = page
            old = per._read([(1, 1.0, True)], fresh=True)[1]
            old.age = 1.5
            with patch.object(per, "_read", lambda *a, **k: {1: old}):
                self.assertFalse(per.page_listed(1))       # the browser did not answer: that is what it held before


class Recogniser(unittest.TestCase):
    def reader(self, monitors):
        from spacedive.screen_ocr import ScreenReader
        r = ScreenReader.__new__(ScreenReader)
        r.engine, r._loop = object(), Mock(is_running=lambda: False)
        r.grabbed = []

        def grab(box):
            r.grabbed.append(box)
            return SimpleNamespace(bgra=b"", width=box["width"], height=box["height"])

        def seen(*_):
            w = SimpleNamespace(text="Hi", bounding_rect=SimpleNamespace(x=5, y=6, width=20, height=10))
            return SimpleNamespace(lines=[SimpleNamespace(words=[w])])

        r._grab = Mock(monitors=monitors, grab=grab)
        r._recognize = seen
        return r

    def test_screen_by_screen_and_clipped(self):
        a, b = dict(left=-500, top=0, width=500, height=900), dict(left=0, top=0, width=1000, height=800)
        r = self.reader([dict(left=-500, top=0, width=1500, height=900), a, b])
        self.assertEqual([h.rect for h in r.read()], [(-495, 6, -475, 16), (5, 6, 25, 16)])
        self.assertEqual(r.grabbed, [a, b])
        r.read((-600, -50, 100, 100))
        self.assertEqual(r.grabbed[-1], dict(left=-500, top=0, width=600, height=100))
        self.assertEqual(r.read((2000, 0, 2100, 50)), [])

    def test_closed_is_an_error_and_not_an_empty_screen(self):
        r = self.reader([dict(left=0, top=0, width=10, height=10)])
        r.close()
        r._grab.close.assert_called_once()
        r._loop.close.assert_called_once()
        self.assertRaises(RuntimeError, r.read)


# ---------------------------------------------------------------------------- opening things, keys
def windows(*pairs):
    return [P.WindowInfo(i + 1, title, proc, i + 100, False) for i, (title, proc) in enumerate(pairs)]


class Opening(unittest.TestCase):
    def setUp(self):
        self.l = A.Launcher(Path("no-such-folder"))

    def test_a_file_name_is_no_address(self):
        for t in ("report.docx", "照片.jpg", "v1.2", "notepad.exe", "readme.md", "script.py", "archive.zip", "1.5", "图片.png", "data.json"):
            self.assertFalse(self.l.is_url(t), t)
        for t in ("bilibili.com", "https://x.y/z", "www.a.b", "zh.wikipedia.org", "openai.com/docs", "t.cn", "localhost:3000", "claude.ai"):
            self.assertTrue(self.l.is_url(t), t)

    def test_what_exists_is_opened_as_what_it_is(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "notes.com")
            Path(f).write_text("x")
            here = os.getcwd()
            os.chdir(d)
            try:
                self.assertFalse(self.l.is_url("notes.com"))
                with patch.object(A.os, "startfile") as start:
                    self.assertTrue(self.l.launch("notes.com"))
                start.assert_called_once_with(os.path.abspath("notes.com"), cwd=self.l.HOME)       # and not https://notes.com, nor out of our own folder
            finally:
                os.chdir(here)

    def test_the_window_of_a_program_and_not_one_that_mentions_it(self):
        ws = windows(("a.txt - Notepad++", "notepad++.exe"), ("calculator - Google Search - Google Chrome", "chrome.exe"),
                     ("", "msedgewebview2.exe"), ("How to use Word - YouTube - Google Chrome", "chrome.exe"))
        for name in ("notepad", "记事本", "calculator", "计算器", "edge", "word"):
            self.assertIsNone(self.l.find_window(name, ws), name)
        ws += windows(("计算器", "ApplicationFrameHost.exe"), ("季度报告.docx - Word", "WINWORD.EXE"), ("无标题 - 记事本", "Notepad.exe"))
        for name, title in (("calculator", "计算器"), ("word", "季度报告.docx - Word"), ("季度报告", "季度报告.docx - Word"),
                            ("notepad", "无标题 - 记事本"), ("notepad++", "a.txt - Notepad++"), ("chrome", ws[1].title)):
            got = self.l.find_window(name, ws)
            self.assertEqual(got.title if got else None, title, name)

    def test_what_is_to_be_closed_is_called_just_that(self):
        one = windows(("报告二稿.docx - Word", "WINWORD.EXE"))
        two = one + windows(("报告.docx - Word", "WINWORD.EXE"))
        both = two + windows(("报告.xlsx - Excel", "EXCEL.EXE"))
        for ws, title in ((one, None), (two, "报告.docx - Word"), (both, None)):
            got = self.l.find_window("报告", ws, strict=True)
            self.assertEqual(got.title if got else None, title)
        self.assertEqual(self.l.find_window("word", both, strict=True).title, "报告二稿.docx - Word")

    def test_an_installed_program_is_not_its_longer_named_neighbour(self):
        self.l.apps = [{"name": n, "id": n} for n in ("Notepad++", "Uninstall Steam", "Keyword Tool", "微信开发者工具", "Visual Studio Code")]
        for name in ("notepad", "steam", "word", "微信"):
            self.assertIsNone(self.l.find_app(name), name)
        self.assertEqual(self.l.find_app("visual studio code")["name"], "Visual Studio Code")


class Keys(unittest.TestCase):
    """What is sent is written down here and not sent."""

    def setUp(self):
        self.front = 1
        self.sent = []
        self.after = {}                          # number of characters sent -> the window that is then in front

        def send(n, arr, _):
            for x in arr:
                if x.ki.dwFlags & 0x0002:        # the key goes up
                    self.sent.append(chr(x.ki.wScan) if x.ki.dwFlags & 0x0004 else x.ki.wVk)
            self.front = self.after.get(len(self.sent), self.front)
            return n

        fake = Mock(SendInput=send, GetForegroundWindow=lambda: self.front, SetForegroundWindow=lambda h: 0, IsIconic=lambda h: 0,
                    BringWindowToTop=lambda h: 0, AttachThreadInput=lambda *a: 0, GetWindowThreadProcessId=lambda h, p: h)
        for target, name, new in ((A, "user32", fake), (P, "window_pid", lambda h: h), (P, "process_name", lambda p: {5: "SearchHost.exe",
                                  4: "StartMenuExperienceHost.exe"}.get(p, "app.exe"))):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.inp = A.Input()

    def test_the_rest_does_not_go_into_a_window_that_pops_up(self):
        self.after = {48: 2}
        self.inp.text("x" * 200)
        self.assertEqual(len(self.sent), 48)
        self.assertEqual(self.inp.cut, "focus")
        self.sent.clear()
        self.front, self.after = 1, {2: 2}
        self.assertEqual(self.inp.text("今天下午三点"), 2)

    def test_the_start_menu_hands_over_to_its_search(self):
        self.front, self.after = 4, {1: 5}
        self.assertEqual(self.inp.text("计算器"), 3)

    def test_no_keys_when_the_window_did_not_come_to_the_front(self):
        self.assertFalse(self.inp.focus_window(7))
        self.sent.clear()                                                 # (it taps Alt, or Windows would not let it)
        self.inp.text("secret")
        self.inp.combo("ctrl+s")
        self.assertEqual(self.sent, [])
        self.assertTrue(self.inp.combo("win"))                            # belongs to no window
        self.front = 7
        self.assertEqual(self.inp.text("ok"), 2)

    def test_all_of_it_arrives_when_nothing_happens(self):
        self.assertEqual(self.inp.text("a b\n第二行"), 7)
        self.assertEqual(self.sent, ["a", " ", "b", 0x0D, "第", "二", "行"])
        self.assertEqual(self.inp.cut, "")


# ---------------------------------------------------------------------------- acting, and the proof of it
class Stage:
    """A pretend Perception and Input in one: controls with a state, windows, and what happens when they are used."""

    def __init__(self):
        P.Events.poked = 0.0                     # (what the test before this one did is over)
        self.events = P.Events(hook=False)
        self.events.talks.add(1)
        self.fg, self.names, self.menus = 1, {1: "App"}, []
        self.now: dict[int, P.Probe] = {}
        self.kb = None                           # the element that has the keyboard
        self.log = []                            # everything that was done
        self.on = {}                             # what follows: "click", "invoke", ... -> function
        self.answers = {}                        # what do() says; True unless given
        self.over = {}                           # (x, y) -> window, or what covers it
        self.near = self.native = self.cells = None
        self.drawn = ""                          # words that can be seen in the window, and that is all
        self.cut = ""
        self.limit = None
        self.looks = []

    def add(self, name, ctype=BUTTON, rect=(100, 100, 200, 140), frame="Win32", can=(), kind="button", **state):
        n = len(self.now) + 1
        e = Element(n, kind, name, rect, raw=object(), key=(n,), ctype=ctype, hwnd=1, frame=frame)
        self.now[n] = P.Probe(True, name, "", rect, ctype=ctype, frame=frame, key=(n,), can=frozenset(can), **state)
        return e

    def st(self, e):
        return self.now[e.key[0]]

    def fire(self, what):
        self.log.append(what)
        self.on.get(what, lambda: None)()

    # -- as Perception
    def probe(self, e, secs=1.0):
        p = self.now.get(e.key[0])
        return p and P.replace(p, focused=self.kb is e)

    def do(self, e, what, arg=None, secs=1.5):
        self.fire(what if arg is None else f"{what}={arg}")
        got = self.answers.get(what, True)
        if what == "focus" and got:
            self.kb = e
        return got

    front = property(lambda self: lambda: self.fg)
    title = lambda self, h: self.names.get(h, "")
    exists = lambda self, h: h in self.names
    together = lambda self, a, b: self.kin.get(a, a) == self.kin.get(b, b)
    kin: dict = {}                               # window -> its program, where one has several
    own = lambda self, h: h == 99
    popups = lambda self, h: list(self.menus)
    is_tooltip = lambda self, h: h == 77
    focus = lambda self: self.probe(self.kb) if self.kb else None
    window_at = lambda self, x, y: self.over.get((x, y), 1) if isinstance(self.over.get((x, y), 1), int) else 1
    native_edit = lambda self: self.native
    font = lambda self, h: None
    seat = lambda self: (7, 7) if getattr(self.kb, "name", "") != "in the cell" else (6, 6)
    cell_editor = lambda self: 6 if self.seat()[0] == 6 else 0
    saved = lambda self, h: self.on_disk
    on_disk = None                                  # what the title bar says about the file: it is saved, it is not, nothing
    sheet = lambda self, f: self.cells and (lambda names: {n: self.cells[n] for n in names if n in self.cells})
    text_before_caret = lambda self, n: self.near
    settle = lambda self, *a: "quiet"
    snapshot = lambda self, h: self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
    reports = lambda self, h: h in self.events.talks
    cost = lambda self, h: 0.03
    picture = 1
    glimpse = lambda self, h, but=None: self.picture
    shot = lambda self, h: (h, self.drawn)
    appeared = lambda self, shot, text: text in self.drawn and text not in shot[1]
    still_there = lambda self, e: True

    def hit(self, e, x, y):
        what = self.over.get((x, y))
        return ("other", what) if isinstance(what, str) else ("yes", "")

    def insert(self, h, text):
        self.fire("insert")
        self.st(self.kb).value = (self.st(self.kb).value or "") + text
        return True

    # -- as Input
    cursor = lambda self: (0, 0)
    kept = lambda self, begin: self.fg == begin

    def move(self, x, y):
        self.log.append(("move", x, y))
        self.on.get("move", lambda: None)()

    def click(self, x, y, button="left", count=1, restore=True, hold=0, settle=False):
        self.log.append((button, count, x, y))
        self.on.get("click", lambda: None)()
        return True

    def combo(self, c):
        self.fire(c)
        return True

    def focus_window(self, h):
        self.log.append(("front", h))
        if h in self.names and self.limit != "front":
            self.fg = h
        return self.fg == h

    def text(self, s, stop=None):
        self.log.append(("text", s))
        self.on.get("text", lambda: None)()
        self.cut = "focus" if self.fg != 1 else ""
        return 3 if self.cut else len(s)

    def act(self, op, e=None, text="", **more):
        return F.act(self, self, op, e, text, **{"budget": 0.12, **more})

    clicks = property(lambda self: [x for x in self.log if isinstance(x, tuple) and x[0] in ("left", "right")])


class Acting(unittest.TestCase):
    def setUp(self):
        self.s = Stage()

    def test_a_native_button_is_used_without_the_mouse(self):
        s, e = self.s, self.s.add("Options", can=("invoke",))
        s.on["invoke"] = lambda: (s.names.update({2: "Options"}), setattr(s, "fg", 2))
        got = s.act("click", e)
        self.assertEqual((got.ok, got.how, got.evidence), (True, "invoke", "window_opened"))
        self.assertEqual(s.log, ["invoke"])

    def test_a_web_button_is_clicked_where_it_is_now(self):
        s, e = self.s, self.s.add("Like", frame="Chrome", can=("invoke",))
        s.st(e).rect = (500, 600, 540, 620)                               # it moved since the look
        s.on["click"] = lambda: setattr(s.st(e), "name", "Liked")
        got = s.act("click", e)
        self.assertEqual((got.how, got.evidence, got.at), ("mouse", "state_changed", (520, 610)))
        self.assertEqual(s.clicks, [("left", 1, 520, 610)])
        self.assertEqual(s.log[-1], ("move", 0, 0))                       # and the pointer is back where it was

    def test_what_is_no_longer_it_is_not_clicked(self):
        for change, word in (({"name": "photo 3"}, "now"), ({"alive": False}, "no longer"), ({"enabled": False}, "greyed"),
                             ({"offscreen": True}, "out of view")):
            s = Stage()
            e = s.add("photo 2", ITEM, kind="item")
            for k, v in change.items():
                setattr(s.st(e), k, v)
            got = s.act("dclick", e)
            self.assertEqual((got.ok, got.sent, s.clicks), (False, False, []))
            self.assertIn(word, got.note)
        s = Stage()
        e = s.add("photo 2")
        s.now.clear()                                                     # its program does not answer
        self.assertIn("does not answer", s.act("click", e).note)

    def test_an_option_is_not_covered_by_its_own_dropdown(self):
        """Seen live: Chrome lists the options of a dropdown under the page and draws them in a window of their own."""
        s = Stage()
        row, box = s.add("周涛", 50007, (0, 0, 20, 20), frame="Chrome", kind="item"), s.add("消息内容", 50004, (0, 0, 20, 20), frame="Chrome", kind="edit")
        s.over[10, 10] = 48
        self.assertFalse(F.aim(s, row).ok)                                  # some other window
        s.menus.append(48)
        s.hit = lambda e, x, y: ("other", 'button "清空"')                    # what the page has under it
        self.assertEqual((F.aim(s, row).ok, F.aim(s, row).x), (True, 10))
        self.assertFalse(F.aim(s, box).ok)                                  # that one really lies under it

    def test_what_lies_over_it_is_named(self):
        s, e = self.s, self.s.add("Pay", rect=(0, 0, 20, 20), frame="Chrome")
        s.names[2] = "Chat"
        s.over[10, 10] = 2
        got = s.act("click", e)
        self.assertEqual((got.ok, s.clicks), (False, []))
        self.assertIn('"Chat" is over "Pay"', got.note)
        s.over[10, 10] = 'button "Accept cookies"'
        self.assertIn('Button "Accept cookies" is over', s.act("click", e).note)

    def test_a_free_corner_is_enough(self):
        s, e = self.s, self.s.add("Wide", rect=(0, 0, 100, 20), frame="Chrome")
        s.over[50, 10] = 'button "x"'
        s.act("click", e)
        self.assertEqual(s.clicks, [("left", 1, 25, 10)])

    def test_a_button_that_only_shows_under_the_pointer(self):
        s, e = self.s, self.s.add("Reply", rect=(0, 0, 20, 20), frame="Chrome")
        s.over[10, 10] = 'item "message"'
        s.on["move"] = s.over.clear
        s.act("click", e)
        self.assertEqual(len(s.clicks), 1)

    def test_no_sign_is_no_success_and_it_is_not_done_twice(self):
        s, e = self.s, self.s.add("Send", frame="Chrome")
        got = s.act("click", e)
        self.assertEqual((got.ok, got.evidence, got.sent), (False, "none", True))
        self.assertEqual(len(s.clicks), 1)
        self.assertIn("nothing on screen shows", got.note)

    def test_what_was_changing_anyway_is_no_sign(self):
        s, e = self.s, self.s.add("Send", frame="Chrome")
        s.events.note(0x800E, {1}, ("clock",))
        s.on["click"] = lambda: s.events.note(0x800E, {1}, ("clock",))
        self.assertFalse(s.act("click", e).ok)
        s.on["click"] = lambda: s.events.note(0x8000, {1}, ("new line",))
        got = s.act("click", e)
        self.assertEqual((got.ok, got.evidence, got.clear), (True, "tree_changed", False))

    def test_a_tip_under_the_pointer_is_no_sign_and_a_menu_is(self):
        s, e = self.s, self.s.add("File", frame="Chrome")
        s.on["click"] = lambda: s.menus.append(77)
        self.assertFalse(s.act("click", e).ok)
        s.on["click"] = lambda: s.menus.append(5)
        self.assertEqual(s.act("rclick", e).evidence, "window_opened")

    def test_a_program_that_reports_nothing_is_looked_at_again(self):
        s, e = self.s, self.s.add("Next", frame="Chrome")
        s.events.talks.clear()
        s.looks = [screen("button Next", "text Page 1"), screen("button Next", "text Page 2")]
        t0 = time.monotonic()
        got = s.act("click", e, budget=2.0)
        self.assertEqual((got.ok, got.evidence, got.clear), (True, "tree_changed", False))
        self.assertIn("Page 2", got.changed)
        self.assertLess(time.monotonic() - t0, 0.6)
        s.cost = lambda h: 2.0                                            # one that takes 2 s to read is not read again before it
        s.looks = [screen("button Next", "text Page 2")]
        self.assertTrue(s.act("click", e, base=screen("button Next", "text Page 1")).ok)

    def test_what_cannot_be_read_again_is_looked_at_as_a_picture(self):
        """A page that takes long to read, clicked a second time in one plan, and words in a program that draws itself."""
        for kind in ("heavy", "drawn"):
            s = Stage()
            e = s.add("Add 2", frame="Chrome")
            s.looks = [screen("button Add 2")]
            if kind == "heavy":
                s.events.talks.clear()
                s.cost = lambda h: 0.3
            else:
                e = P.Element(0, "text", "Add 2", (100, 100, 200, 140), zone="screen")
            self.assertFalse(s.act("click", e, budget=0.3).ok, kind)
            s.on["click"] = lambda: setattr(s, "picture", 2)
            got = s.act("click", e, budget=0.3)
            self.assertEqual((got.ok, got.clear), (True, False), kind)
            frames = iter(range(10, 999))
            s.glimpse = lambda h, but=None: next(frames)                  # a film is running in it
            self.assertFalse(s.act("click", e, budget=0.3).ok, kind)

    def test_a_timer_on_a_page_is_no_sign(self):
        s, e = self.s, self.s.add("Send", frame="Chrome")
        s.events.talks.clear()
        page = lambda clock, *more: screen("button Send", f"text 0:{clock}", *more)
        s.looks = [page(12), page(13)]
        self.assertFalse(s.act("click", e, base=page(11)).ok)
        s.looks = [page(12), page(13, "text Sent")]
        got = s.act("click", e, base=page(11))
        self.assertTrue(got.ok)
        self.assertEqual(got.changed, 'new: text "Sent" #2')

    def test_a_button_that_only_got_the_keyboard_has_done_nothing_yet(self):
        s, e = self.s, self.s.add("Send", frame="Chrome")
        s.on["click"] = lambda: setattr(s, "kb", e)
        self.assertFalse(s.act("click", e).ok)
        box = s.add("Search", EDIT, kind="edit", frame="Chrome")
        s.on["click"] = lambda: setattr(s, "kb", box)
        self.assertEqual(s.act("click", box).evidence, "focus_moved")
        self.assertTrue(s.act("click", box).ok)                           # and once more: it still has it

    def test_a_switch_is_set_and_not_flipped(self):
        s, e = self.s, self.s.add("Wi-Fi", can=("toggle",), toggle=1)
        got = s.act("toggle", e, want=True)
        self.assertEqual((got.ok, got.sent, s.log), (True, False, []))
        s.on["toggle"] = lambda: setattr(s.st(e), "toggle", 0)
        self.assertTrue(s.act("toggle", e, want=False).ok)
        self.assertEqual(s.log, ["toggle"])

    def test_when_the_quiet_way_does_nothing_the_mouse_does_it(self):
        s, e = self.s, self.s.add("Dark", can=("toggle",), toggle=0)
        s.on["click"] = lambda: setattr(s.st(e), "toggle", 1)
        got = s.act("toggle", e, want=True)
        self.assertEqual((got.ok, got.how, len(s.clicks)), (True, "mouse", 1))

    def test_a_late_answer_is_not_a_refusal(self):
        s, e = self.s, self.s.add("Print", can=("invoke",))
        s.answers["invoke"] = None                                        # a dialog is open over there
        got = s.act("click", e)
        self.assertEqual((got.sent, s.clicks), (True, []))
        s.answers["invoke"] = False                                       # refused: nothing has happened yet
        s.act("click", e)
        self.assertEqual(len(s.clicks), 1)

    def test_out_of_view_is_scrolled_to(self):
        s, e = self.s, self.s.add("Row 90", ITEM, frame="Chrome", can=("reveal",), kind="item", offscreen=True)
        s.on["reveal"] = lambda: setattr(s.st(e), "offscreen", False)
        s.act("click", e)
        self.assertEqual((s.log[0], len(s.clicks)), ("reveal", 1))

    def test_another_window_in_front_is_moved_aside_first(self):
        s, e = self.s, self.s.add("Go", frame="Chrome")
        s.names[2] = s.fg = 2
        s.act("click", e)
        self.assertEqual(s.log[0], ("front", 1))

    def test_stop_before_anything_is_done(self):
        s, e = self.s, self.s.add("Send")
        self.assertFalse(s.act("click", e, stop=lambda: True).sent)
        self.assertEqual(s.clicks, [])

    def test_a_key_that_does_nothing_is_no_success(self):
        s = self.s
        self.assertEqual((s.act("key", text="f5").ok, s.log), (False, ["f5"]))
        s.on["ctrl+s"] = lambda: s.names.update({1: "App (saved)"})
        self.assertTrue(s.act("key", text="ctrl+s").ok)

    def test_the_pointer_is_shown_where_it_happens(self):
        s, e = self.s, self.s.add("Go", can=("invoke",))
        seen = []
        s.act("click", e, show=lambda x, y: seen.append((x, y)))
        self.assertEqual(seen, [(150, 120)])


class Typing(unittest.TestCase):
    def setUp(self):
        self.s = Stage()
        self.box = self.s.add("Message", EDIT, kind="edit", frame="Chrome", value="")
        self.s.kb = self.box
        self.s.on["text"] = lambda: setattr(self.s.st(self.box), "value", "hello")

    def test_it_is_read_back(self):
        got = self.s.act("type", self.box, "hello")
        self.assertEqual((got.ok, got.evidence, got.how), (True, "value_matches", "keys"))

    def test_an_empty_box_afterwards_is_no_success(self):
        self.s.on["text"] = lambda: None
        got = self.s.act("type", self.box, "hello")
        self.assertEqual((got.ok, got.sent), (False, True))
        self.s.on["text"] = lambda: setattr(self.s.st(self.box), "value", "hella")
        self.assertIn("hella", self.s.act("type", self.box, "hello").note)

    def test_a_box_that_enter_empties_has_taken_it(self):
        s = self.s
        s.on["text"] = lambda: s.events.note(0x8000, {1}, ("new row",))
        got = s.act("type", self.box, "milk\n")
        self.assertEqual((got.ok, got.evidence), (True, "tree_changed"))
        s.on["text"] = lambda: None                                       # a program that says nothing about it
        got = s.act("type", self.box, "milk\n")
        self.assertEqual((got.ok, got.sent), (False, True))
        self.assertNotIn("as it was", got.note)                           # which reads as: do it again
        s.near = "milk"                                                   # a page, where Enter is a new line
        self.assertEqual(s.act("type", self.box, "milk\n").evidence, "value_matches")

    def test_another_window_does_not_get_it(self):
        s = self.s
        s.names[2] = "Chat"
        s.fg, s.limit = 2, "front"                                        # and Windows does not let ours come forward
        got = s.act("type", self.box, "hello")
        self.assertFalse(got.ok or got.sent)
        self.assertNotIn(("text", "hello"), s.log)
        s.fg, s.limit = 1, None
        s.on["text"] = lambda: setattr(s, "fg", 2)
        got = s.act("type", self.box, "hello")
        self.assertIn('After 3 of 5 characters "Chat" came to the front', got.note)

    def test_a_window_that_comes_up_when_the_last_key_is_down(self):
        """Seen live: a reminder came in the same moment. It was asked for two seconds whether it holds the words, and said that it reads "" """
        for value in ("", None, "x"):
            s = self.s = Stage()
            s.names[2] = "提醒"
            s.kb = s.add("", 50033, frame="Chrome", value=value)
            other = s.add("稍后", BUTTON)
            s.on["text"] = lambda: threading.Timer(0.05, lambda: s.__dict__.update(fg=2, kb=other)).start()
            t0 = time.monotonic()
            got = s.act("type", None, "25", budget=0.7)
            self.assertEqual((got.ok, got.sent), (False, True), value)
            self.assertIn('"提醒" came to the front', got.note)
            self.assertLess(time.monotonic() - t0, 0.6)
        s = self.s = Stage()                                              # the box closes by itself when it has all of the code
        s.names[2], s.kb = "登录好了", s.add("", 50004, value="")
        s.on["text"] = lambda: threading.Timer(0.05, lambda: (s.names.pop(1), s.__dict__.update(fg=2, kb=None))).start()
        got = s.act("type", None, "482913", budget=0.7)
        self.assertTrue(got.ok, got.note)
        s = self.s = Stage()                                              # one that is gone again at once is nothing
        s.names[2], s.kb = "x", s.add("", 50004, value="")
        s.on["text"] = lambda: (setattr(s, "fg", 1), threading.Timer(0.02, lambda: setattr(s, "fg", 2)).start(), threading.Timer(0.06, lambda: setattr(s, "fg", 1)).start(),
                                threading.Timer(0.2, lambda: setattr(s.st(s.kb), "value", "25")).start())
        self.assertTrue(s.act("type", None, "25", budget=0.7).ok)

    def test_the_box_gets_the_keyboard_first_or_nothing_is_typed(self):
        s = self.s
        s.kb = None
        self.assertTrue(s.act("type", self.box, "hello").ok)
        self.assertEqual(s.log[0], "focus")
        s.kb, s.answers["focus"] = None, False
        got = s.act("type", self.box, "hello")
        self.assertIn("does not take the keyboard", got.note)
        self.assertEqual(len([x for x in s.log if x == ("text", "hello")]), 1)

    def test_a_box_that_reads_as_empty_and_a_title_that_says_unsaved(self):
        s = self.s
        s.kb = self.box
        s.st(self.box).value = ""
        s.on["text"] = lambda: s.names.__setitem__(1, "● " + s.names[1])
        t0 = time.monotonic()
        got = s.act("type", None, "83")
        self.assertEqual((got.ok, got.evidence), (True, "tree_changed"))
        self.assertLess(time.monotonic() - t0, 0.4)
        s.on["text"] = lambda: None
        self.assertFalse(s.act("type", None, "83").ok)

    def test_a_program_that_keeps_its_text_to_itself(self):
        """PowerPoint says nothing about its slide, VS Code that its editor is empty: then it is what can be seen that counts."""
        for value, near in ((None, None), ("", "settings.py\n"), ("", None)):
            s = self.s = Stage()
            s.kb = s.add("", 50033, frame="Chrome", value=value)
            s.near = near
            s.on["text"] = lambda s=s: setattr(s, "drawn", "季度汇报")
            t0 = time.monotonic()
            got = s.act("type", None, "季度汇报")
            self.assertEqual((got.ok, got.evidence), (True, "value_matches"), (value, near))
            self.assertLess(time.monotonic() - t0, 0.4)
            got = s.act("type", None, "季度汇报")                             # it stood there before
            self.assertFalse(got.ok, (value, near))
        s = self.s = Stage()
        s.kb = s.add("Search", 50004, value="")
        s.near, s.shot = "", lambda h: self.fail("a box that can be read needs no picture")
        s.on["text"] = lambda: s.st(s.kb).__setattr__("value", "abc")
        self.assertTrue(s.act("type", None, "abc").ok)

    def test_a_busy_program_draws_what_was_typed_later(self):
        """Seen live: PowerPoint, busy with its pane of designs, showed a name after 1.3 s, and the model was asked twice more."""
        s = self.s = Stage()
        s.kb = s.add("", 50033, frame="", value=None)
        s.near = None
        s.on["text"] = lambda: threading.Timer(1.2, lambda: setattr(s, "drawn", "赵磊")).start()
        got = s.act("type", None, "赵磊")
        self.assertEqual((got.ok, got.evidence), (True, "value_matches"))

    def test_what_a_recogniser_makes_of_it(self):
        for want, got, same in (("季度汇报", "叵季度汇报", True), ("季度汇报", "季度汇服", True), ("季度汇报", "季度汇", False), ("季度汇报", "度度度度", False),
                                ("79", "speed79", True), ("79", "speed78", False), ("2026年", "2028年", False), ("陈静", "陈净", False)):
            self.assertEqual(P._reads(P._bare(want), P._bare(got)), same, (want, got))
        self.assertTrue(P._reads(P._bare("port = 8080"), P._bare("Port = B08O")))

    def test_where_two_pictures_differ(self):
        import numpy as np
        a = np.zeros((600, 1000, 4), np.uint8)
        b = a.copy()
        b[100:114, 200:208] = b[100:114, 212:220] = 9                         # two digits
        b[400:440, 500:800] = 9                                               # a line somewhere else
        b[..., 3] = 7                                                         # (the fourth byte means nothing)
        spots = P.changed_spots(a, b)
        self.assertEqual(len(spots), 2)
        for (l, t, r, bottom), (x1, y1, x2, y2) in zip(spots, ((500, 400, 800, 440), (200, 100, 220, 114))):
            self.assertTrue(l <= x1 and t <= y1 and r >= x2 and bottom >= y2 and r - l < x2 - x1 + 200, (l, t, r, bottom))
        self.assertEqual(P.changed_spots(a, a), [])
        self.assertEqual(P.changed_spots(a, a + 1), [(0, 0, 1000, 600)])

    def in_a_sheet(self, text, **after):
        """`text` typed from B2 on, and what the cells hold then. Excel makes a new cell of one that was written in: the old one is gone."""
        s = self.s = Stage()
        cell = s.kb = s.add("B2", T.DATA_TYPE, kind="row", frame="XLDESK", value="35")
        s.cells = {"B2": "35", "C2": "", "B3": "", "C3": ""}
        s.on["text"] = lambda: (s.cells.update(after), s.st(cell).__setattr__("alive", False), setattr(s, "kb", s.add("" if s.log[-1][1].endswith("\n") else "in the cell", 50033)))
        t0 = time.monotonic()
        got = s.act("type", None, text)
        self.assertLess(time.monotonic() - t0, 0.4 if got.ok else 1.3)
        return got

    def test_a_sheet_says_what_was_written_in_its_cells(self):
        """Seen live: every cell cost 0.8 s of waiting, and "it cannot be read back"."""
        got = self.in_a_sheet("95\n", B2="95")
        self.assertEqual((got.ok, got.evidence, got.clear), (True, "value_matches", True))
        got = self.in_a_sheet("菜谱\t10\n总计\t=SUM(C1:C2)\n", B2="菜谱", C2="10", B3="总计", C3="45")
        self.assertIn("4 cells", got.changed)
        self.assertTrue(self.in_a_sheet("0.5\t2026-12-22\n", B2="50%", C2="22/12/2026").ok)          # shown in the format of the cell
        self.assertTrue(self.in_a_sheet("95").ok)                                                   # still being written in

    def test_the_sheet_is_left_alone_until_it_has_taken_it_in(self):
        """Seen live: asked about a cell while it was still busy with the keys, Excel answered nothing any more for 40 s."""
        s, asked = Stage(), []
        s.kb = s.add("B2", T.DATA_TYPE, kind="row", value="")
        later = lambda secs, name, kind: threading.Timer(secs, lambda: setattr(s, "kb", s.add(name, kind, value=""))).start()  # noqa: E731
        s.on["text"] = lambda: later(0.3, "B3", T.DATA_TYPE) if s.log[-1][1] == "\n" else later(starts, "in the cell", 50033)
        s.sheet = lambda f: lambda names: asked.append(s.kb.name) or {n: "95" for n in names}
        for starts in (0.0, 0.25):                                            # and a busy machine is late to begin with it
            s.kb, asked[:] = s.add("B2", T.DATA_TYPE, kind="row", value=""), []
            self.assertTrue(s.act("type", None, "95\n").ok)
            self.assertEqual(asked, ["B2", "B3"], starts)

    def test_nor_is_it_asked_anything_when_a_key_or_a_click_ends_the_cell(self):
        """Seen live: "80", then Enter by itself, asked at once where the keyboard is, and Excel answered nothing for 14 s."""
        for what in ("key", "text", "click", "tap"):
            s, asked = Stage(), []
            button = s.add("Bold", frame="Win32")
            s.kb = s.add("in the cell", 50033)
            left = []

            def ends(s=s, left=left):
                left.append(time.monotonic())
                threading.Timer(0.15, lambda: setattr(s, "kb", s.add("B3", T.DATA_TYPE, value=""))).start()
            s.on["enter"] = s.on["text"] = s.on["click"] = ends
            focus = s.focus
            s.focus = lambda: (left and asked.append((time.monotonic() - left[0], s.kb.name)), focus())[1]
            got = (s.act("key", None, "enter") if what == "key" else s.act("type", None, "\n") if what == "text" else
                   s.act("click", button) if what == "click" else F.press(s, s, "tap", [(5, 5)], 1))
            self.assertTrue(left, what)
            self.assertTrue(all(name == "B3" and t > 0.25 for t, name in asked), (what, asked))
            self.assertLess(time.monotonic() - left[0], 1.3, (what, got))

    def test_a_click_that_excel_does_not_take_says_why(self):
        s = self.s = Stage()
        box = s.add("Name Box", 50003, frame="Win32")
        s.kb = s.add("in the cell", 50033)
        got = s.act("click", box)
        self.assertIn("`key enter` first", got.note)
        self.assertFalse(got.ok)

    def test_a_cell_that_holds_something_else_is_no_success(self):
        self.assertIn('cell B2 reads "菜谱", not "菜"', self.in_a_sheet("菜\n", B2="菜谱").note)            # Excel completes words
        self.assertIn('cell C2 is empty', self.in_a_sheet("菜谱\t张敏\n", B2="菜谱").note)
        self.assertIn("#NAME?", self.in_a_sheet("菜谱\t=SUMM(A1)\n", B2="菜谱", C2="#NAME?").note)
        self.assertFalse(self.in_a_sheet("95\n").ok)                                               # as it was

    def test_places_in_a_sheet(self):
        for name, at in (("A1", (1, 1)), ("Z9", (9, 26)), ("AA10", (10, 27)), ("AZ3", (3, 52)), ("XFD1048576", (1048576, 16384))):
            self.assertEqual((T.place(name), T.cell_at(*at)), (at, name))

    def test_windows_own_box_takes_it_in_one_piece(self):
        self.s.native = (7, False)
        got = self.s.act("type", self.box, "你好，世界")
        self.assertEqual((got.ok, got.how), (True, "insert"))
        self.assertEqual(F.typing_way("a\nb", (7, False)), "keys")        # Enter in a box of one line means "go"
        self.assertEqual(F.typing_way("a\nb", (7, True)), "insert")
        self.assertEqual(F.typing_way("a\tb", (7, True)), "keys")

    def test_set_replaces_and_checks(self):
        s = self.s
        e = s.add("Name", EDIT, kind="edit", can=("value",), value="old")
        s.on["value=new"] = lambda: setattr(s.st(e), "value", "new")
        got = s.act("set", e, "new")
        self.assertEqual((got.ok, got.how, got.evidence), (True, "value", "state_changed"))
        s.on["text"] = lambda: setattr(s.st(self.box), "value", "hello")
        s.kb = self.box
        s.st(self.box).value = "before"
        self.assertTrue(s.act("set", self.box, "hello").ok)               # a web page: select all and type
        self.assertIn("ctrl+a", s.log)

    def test_a_password_is_never_claimed_to_be_right(self):
        s = self.s
        s.st(self.box).password, s.st(self.box).value = True, None
        got = s.act("type", self.box, "pw")
        self.assertEqual((got.ok, got.sent), (False, True))
        self.assertNotIn("pw", got.note.replace("password", ""))

    def test_what_programs_make_of_quotes_and_line_ends(self):
        self.assertEqual(F.arrived('say "hi" - now', "", "say “hi” – now", None), "yes")
        self.assertEqual(F.arrived("a\nb", "", "a\r\nb", None), "yes")
        self.assertEqual(F.arrived("abc", "x", None, "x abc"), "yes")
        self.assertEqual(F.arrived("abc", None, None, None), "unknown")

    def test_a_number_the_cell_has_changed_is_told(self):
        """Excel keeps fifteen digits, drops leading noughts and makes dates of scores; and what was typed may have gone behind what stood there."""
        for typed, shown in (("110101199003071234", "1.10101E+17"), ("00123", "123"), ("3-2", "3月2日"), ("95", "195")):
            with self.subTest(typed):
                got = self.in_a_sheet(typed + "\n", B2=shown)
                self.assertTrue(not got.ok or got.note, f"{typed} was typed, the cell shows {shown}, and nobody is told")

    def test_a_number_in_the_format_of_the_cell_is_what_was_typed(self):
        for typed, shown in (("0.5", "50%"), ("5", "5.00%"), ("1234.5", "¥1,234.50"), ("3.14159", "3.14"), ("2.5", "3"), ("123456789012", "1.23457E+11"), ("95", "95分"),
                             ("2025-03-02", "2025/3/2"), ("2025-03", "Mar-25"), ("3/2", "3月2日"), ("12:30", "12:30:00"), ("95", "####")):
            with self.subTest(typed, shown=shown):
                self.assertTrue(self.in_a_sheet(typed + "\n", B2=shown).ok)

    def test_whether_a_cell_shows_what_was_typed_into_it(self):
        for typed, shown, same in (("0.5", "50%", True), ("1234.5", "¥1,234.50", True), ("2025-3-2", "2025/3/2", True), ("0.5", "0.6", False), ("2025-3-2", "2025/4/2", False),
                                   ("85", "", False), ("张三", "李四", False), ("8月", "9月1日", False)):
            with self.subTest(typed, shown=shown):
                self.assertEqual(F.shows(shown, typed), same)


class TheTitleBarOfOffice(unittest.TestCase):
    """What stands there was read from Excel, Word and PowerPoint themselves."""

    def test_it_says_whether_the_file_is_saved(self):
        for title, caption, saved in (
                ("成绩 - Excel", "\u202a成绩\u202c  -  Saved to this PC", True), ("成绩 - Excel", "\u202a成绩\u202c", False),
                ("Book1 - Excel", "\u202aBook1\u202c  -  Excel", False), ("Document1 - Word", "\u202aDocument1\u202c  -  Word", False),      # in no file yet
                ("报告 - 终稿 - Word", "\u202a报告 - 终稿\u202c  -  已保存到这台电脑", True), ("报告 - 终稿 - Word", "\u202a报告 - 终稿\u202c", False),
                ("成绩 - Excel", "", None), ("成绩 - Excel", None, False)):         # it says nothing; it does not answer
            per = P.Perception.__new__(P.Perception)
            answers = [None, caption]             # Excel's own objects say nothing here
            per._timed = lambda ask, secs: answers.pop(0)  # noqa: B023
            with patch.multiple(P, window_class=lambda h: "XLMAIN", window_title=lambda h: title, window_rect=lambda h: (0, 0, 9, 9)):  # noqa: B023
                self.assertIs(per.saved(1), saved, (title, caption))

    def test_what_excel_itself_says_goes_first(self):
        for own in (True, False):
            per = P.Perception.__new__(P.Perception)
            per._timed = lambda ask, secs: ask()
            with patch.multiple(P, window_class=lambda h: "XLMAIN", sheet=SimpleNamespace(saved=lambda h: own)):  # noqa: B023
                self.assertIs(per.saved(1), own)


class Com:
    """Excel's own objects, as far as `sheet` asks for them: a name, or a name with what is in the brackets, and the answer."""

    def __init__(self, **said):
        self.said, self.asked, self.corner, self.pane = said, [], (0, 0), 7

    def get(self, name, *args, kind=""):
        self.asked.append(name)
        got = self.said[name]
        return got(*args) if callable(got) else got


def workbook(values, active="A1", chosen=None, left=100, top=200, wide=lambda c: 48.0, high=lambda r: 15.0, forms="General", text=None, **more):
    """A window of Excel that shows the sheet from A1 on, at 72 dots to the inch: a point is a pixel."""
    rows, columns = len(values), len(values[0])

    def cells(address, *_):
        t, l, b, r = S._span(address)
        r, b = min(r, columns), min(b, rows)
        return Com(Address=lambda *a: address, Width=sum(wide(c) for c in range(l, r + 1)), Height=sum(high(n) for n in range(t, b + 1)),
                   Left=sum(wide(c) for c in range(1, l)), Top=sum(high(n) for n in range(1, t)), Value2=values if (rows, columns) != (1, 1) else values[0][0],
                   NumberFormat=forms, MergeCells=False, Text=(text or {}).get(address))
    whole = f"A1:{T.cell_at(rows, columns)}"
    pane = Com(PointsToScreenPixelsX=lambda _: left, PointsToScreenPixelsY=lambda _: top, VisibleRange=cells(whole))
    page = Com(Name="Sheet1", UsedRange=cells(whole), Range=cells, ListObjects=Com(Count=more.get("tables", 0)), AutoFilterMode=more.get("filter", False))
    return Com(ActiveSheet=page, Zoom=100, ActiveCell=cells(active), RangeSelection=cells(chosen or active), Panes=Com(Count=1, Item=lambda i: pane), DisplayHeadings=True)


class ExcelsOwnWord(unittest.TestCase):
    """The cells as Excel's own objects tell them. That this is what UI Automation says too was compared on twenty kinds of real sheets."""

    def test_the_cells_with_their_places_and_texts(self):
        got = S._read(workbook((("项目", None, 0.5), ("归档", 12.0, True)), active="B2", chosen="B1:B2", wide=lambda c: 60.0 if c == 2 else 48.0), 72)
        cells = {c.name: c for c in got.cells}
        self.assertEqual(list(cells), ["A1", "B1", "C1", "A2", "B2", "C2"])
        self.assertEqual([cells[n].text for n in ("A1", "B1", "C1", "B2", "C2")], ["项目", "", "0.5", "12", "TRUE"])
        self.assertEqual(cells["C2"].rect, (208, 215, 256, 230))
        self.assertEqual([c.name for c in got.cells if c.selected], ["B1", "B2"])
        self.assertEqual([c.name for c in got.cells if c.active], ["B2"])
        self.assertEqual({c.name: c.rect for c in got.heads}["B"], (148, 0, 208, 200))
        self.assertTrue(got.plain)

    def test_what_is_hidden_is_not_there(self):
        got = S._read(workbook(((1.0, 2.0, 3.0),), wide=lambda c: 0.0 if c == 2 else 48.0), 72)
        self.assertEqual([(c.name, c.rect[0]) for c in got.cells], [("A1", 100), ("C1", 148)])
        self.assertNotIn("B", [c.name for c in got.heads])

    def test_a_number_that_is_too_wide_for_its_cell_is_told_in_full(self):
        got = S._read(workbook(((123456.0,),), forms="#,##0.000", text={"A1": "#####"}), 72)
        self.assertEqual(got.cells[0].text, "123456")
        got = S._read(workbook(((45717.0,),), forms="yyyy/m/d", text={"A1": "2025/3/1"}), 72)
        self.assertEqual(got.cells[0].text, "2025/3/1")

    def test_a_table_or_a_filter_is_left_to_ui_automation(self):
        self.assertFalse(S._read(workbook(((1.0,),), tables=1), 72).plain)
        self.assertFalse(S._read(workbook(((1.0,),), filter=True), 72).plain)

    def test_numbers_are_written_as_excel_does(self):
        for v, form, text in ((85.0, "General", "85"), (0.1 + 0.2, "General", "0.3"), (1 / 3, "General", "0.333333333"), (-0.5, "General", "-0.5"), (1e11, "General", "1E+11"),
                              (123456789012.0, "General", "1.23457E+11"), (0.5, "0%", "50%"), (1234.5, "#,##0.00", "1,234.50"), (2.5, "0", "3"), (0.125, "0.0%", "12.5%"),
                              (3.0, "yyyy", None)):
            with self.subTest(v, form=form):
                self.assertEqual(S._shown(v, form), text)

    def test_when_excel_refuses_there_is_no_answer(self):
        def refuse(*_):
            raise P.comtypes.COMError(-2146827284, "a cell is open", None)
        for ask in (S.read, S.active, S.saved, lambda top: S.texts(top, ["A1"])):
            with patch.object(S, "_window", lambda top: Com(ActiveSheet=refuse, ActiveCell=refuse, Parent=refuse, Zoom=100)):
                self.assertIsNone(ask(1))
            with patch.object(S, "_window", lambda top: None):               # no sheet in this window
                self.assertIsNone(ask(1))


class ExcelRead(unittest.TestCase):
    """The window of Excel: its cells from Excel itself, the rest from UI Automation."""

    class El:
        def __init__(self, h, ctype=50033, name="", *kids, key=None, mute=None):
            self.h, self.CachedControlType, self.CachedName, self.kids, self.key, self.mute = h, ctype, name, kids, key or (42, h), mute

        def GetCachedPropertyValue(self, p):
            return self.key if p == P.P_KEY else None

        def GetCachedChildren(self):
            return SimpleNamespace(Length=len(self.kids), GetElement=lambda i: self.kids[i]) if self.kids else None

        def FindAllBuildCache(self, scope, cond, cache):
            if self.mute and self.mute():
                time.sleep(3)
            some = [k for k in self.kids if cond != "windowless"]
            return SimpleNamespace(Length=len(some), GetElement=lambda i: some[i])

        def BuildUpdatedCache(self, _):
            return self

    def excel(self, *cells, plain=True):
        """1: the window, 2: the ribbon, 3: the desk with the sheet, drawn in 7."""
        El, silent = self.El, []
        mute = lambda: bool(silent)  # noqa: E731
        grid = El(7, P.GRID_TYPE, "Grid", *[El(7, P.DATA_TYPE, n, key=(42, 7, 4, i)) for i, n in enumerate(cells)], mute=mute)
        els = {1: El(1, 50032, "Book1 - Excel", mute=mute), 2: El(2, 50021, "Ribbon", El(2, 50000, "Bold"), mute=mute), 3: El(3, 50033, "", El(7, 50033, "Book1", grid, mute=mute), mute=mute)}
        per = P.Perception.__new__(P.Perception)
        per._bad_parts, per._parts, per._late, per.tree, per.cache, per.cond, per.windowless = {}, {}, {}, "tree", "cache", "cond", "windowless"

        def read(h, _):
            if silent:
                time.sleep(3)
            return els[h]
        per.uia = SimpleNamespace(ElementFromHandleBuildCache=read, ElementFromHandle=lambda h: els[h])
        self.own = S.Sheet("Sheet1", 7, [S.Cell("A1", (0, 0, 9, 9), "85", True, True), S.Cell("B1", (9, 0, 18, 9), "")], [S.Cell("A", (0, 0, 9, 9))], plain)
        for p in (patch.multiple(P, window_class=lambda h: {1: "XLMAIN", 3: "XLDESK", 7: "EXCEL7"}.get(h, ""), child_windows=lambda h: [2, 3] if h == 1 else []),
                  patch.object(P.user32, "IsWindow", lambda h: True), patch.object(P.sheet, "read", lambda top: self.own)):
            p.start()
            self.addCleanup(p.stop)
        return per, silent

    def look(self, per, limit):
        nodes, t0 = [], time.monotonic()
        self.assertTrue(per._by_windows(1, nodes, time.monotonic() + 4.0, per._bad_parts.setdefault(1, {})))
        self.assertLess(time.monotonic() - t0, limit)
        self.assertTrue(all(p < i for i, (_, p) in enumerate(nodes)))
        return nodes, {el.cell.name: el.cell.text for el, _ in nodes if type(el) is P._OwnCell}, [el.CachedName for el, _ in nodes if type(el) is not P._OwnCell]

    def test_the_cells_hang_in_the_grid_and_are_not_asked_for_twice(self):
        per, _ = self.excel("A1", "B1")
        nodes, own, rest = self.look(per, 0.5)
        self.assertEqual(own, {"A": None, "A1": "85", "B1": ""})
        self.assertIn("Bold", rest)
        self.assertNotIn("A1", rest)
        self.assertEqual({nodes[p][0].CachedName for el, p in nodes if type(el) is P._OwnCell}, {"Grid"})

    def test_a_sheet_with_a_table_is_read_by_ui_automation(self):
        per, _ = self.excel("Head", "A1", plain=False)
        _, own, rest = self.look(per, 0.5)
        self.assertEqual(own, {})
        self.assertIn("Head", rest)

    def test_when_ui_automation_goes_silent_the_cells_are_still_those_of_now(self):
        for plain in (True, False):
            with self.subTest(plain=plain):
                per, silent = self.excel("Head", "A1", plain=plain)
                self.look(per, 0.5)
                silent.append(1)
                self.own.cells[0].text = "90"
                for limit in (1.9, 0.3, 0.3):                            # the first look finds out, the others do not ask again
                    _, own, rest = self.look(per, limit)
                    self.assertEqual(own["A1"], "90")
                    self.assertIn("Bold", rest)                          # from before
                    self.assertNotIn("A1", rest)                         # and no second A1 with what it held then
                self.assertFalse(per._bad_parts[1])

    def test_one_part_that_hangs_is_not_silence(self):
        """What hangs is remembered, or every look would wait for it anew."""
        per, _ = self.excel("A1")
        read = per.uia.ElementFromHandleBuildCache
        per.uia.ElementFromHandleBuildCache = lambda h, how: time.sleep(3) if h == 2 else read(h, how)
        per.uia.ElementFromHandle = lambda h: SimpleNamespace(FindAllBuildCache=lambda *a: time.sleep(3)) if h == 2 else self.El(h)
        for limit in (2.6, 0.5):
            _, own, rest = self.look(per, limit)
            self.assertEqual(own["A1"], "85")
        self.assertIn(2, per._bad_parts[1])

    @unittest.skipUnless(sys.platform == "win32", "a real text box of Windows")
    def test_windows_answers_for_its_own_text_boxes(self):
        """Seen live: Excel said nothing to UI Automation for some seconds after a cell was filled in. Its Name Box was not clicked for
        that, 2 s were lost, and the model was asked again. That box is a window of its own."""
        u = P.user32
        u.CreateWindowExW.restype = ctypes.c_void_p
        h = u.CreateWindowExW(0, "Edit", "B12", 0x80, 10, 20, 90, 24, None, None, None, None)
        self.addCleanup(u.DestroyWindow, ctypes.c_void_p(h))
        per, asked = P.Perception.__new__(P.Perception), []
        per._late, per._own_ask, per.seat = {}, None, lambda: (h, 0)
        per._probe = lambda raw: (asked.append(raw), time.sleep(3))
        per.uia = SimpleNamespace(GetFocusedElement=lambda: "box", GetFocusedElementBuildCache=lambda _: time.sleep(3))
        per.cache = None
        e = P.Element(1, "edit", "Name Box", P.window_rect(h), key=(42, h), ctype=50004, raw="box", hwnd=1)
        t0 = time.monotonic()
        p = per.probe(e)
        self.assertEqual((p.alive, p.enabled, p.name, p.ctype, p.value, p.rect, p.key), (True, True, "Name Box", 50004, "B12", e.rect, (42, h)))
        self.assertLess(time.monotonic() - t0, 0.6)
        t0 = time.monotonic()
        self.assertEqual((per.focus().value, per.focused_type(), per.focus_rect()), ("B12", 50004, e.rect))
        u.SendMessageW(ctypes.c_void_p(h), 0xB1, 2, 2)                          # the caret after "B1"
        self.assertEqual(per.text_before_caret(8), "B1")
        self.assertLess(time.monotonic() - t0, 0.2)                             # it is silent still: nobody waits for it again
        self.assertEqual(asked, ["box"])
        u.DestroyWindow(ctypes.c_void_p(h))
        self.assertFalse(per._box(h).alive)
        self.assertIsNone(P.Perception._timed(lambda: time.sleep(1), 0.05))

    def test_silent_from_the_start(self):
        per, silent = self.excel("A1")
        silent.append(1)
        _, own, _ = self.look(per, 1.9)
        self.assertEqual(own["A1"], "85")

    def test_a_cell_keeps_its_key(self):
        per, _ = self.excel()
        cell = P._OwnCell(per, 7, self.own.cells[0])
        self.assertEqual(cell.key, P._key(self.El(7, P.DATA_TYPE, "A1", key=(42, 7, 4, 93))))


if __name__ == "__main__":
    ctypes.windll.kernel32.SetErrorMode(0x8007)
    unittest.main(verbosity=1)
