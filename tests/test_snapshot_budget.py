"""Deadline behavior with synthetic UI Automation providers. No desktop reads."""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform == "win32":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_targets import BUTTON, DOCUMENT, EDIT, TEXT, Node, P, eyes


@unittest.skipUnless(sys.platform == "win32", "Windows UI Automation only")
class Budget(unittest.TestCase):
    def setUp(self):
        self.release = threading.Event()
        stubs = {"window_rect": lambda _: (0, 0, 1000, 1000),
                 "window_title": lambda h: f"w{h}", "window_pid": lambda h: 1 if h else 0,
                 "process_name": lambda _: "sample.exe", "window_class": lambda _: "App",
                 "user32": Mock(FindWindowW=lambda *a: 9, IsWindowVisible=lambda h: True)}
        self.enterContext(patch.multiple(P, **stubs))
        self.addCleanup(self.finish)

    def finish(self):
        self.release.set()
        until = time.monotonic() + 2
        while time.monotonic() < until:
            with P._OBSERVATION_LOCK:
                if not P._OBSERVING:
                    return
            time.sleep(.005)
        self.fail("the test reader did not retire")

    def hang(self, *args, **kwargs):
        self.release.wait(5)
        return Node(BUTTON, "late")

    def test_hung_window_is_asked_once_and_late_result_discarded(self):
        per = eyes(w1=self.hang, w2=Node(BUTTON, "ready"))
        per._trees[1] = marker = object()
        started = time.monotonic()
        for _ in range(12):
            snap = per.snapshot(1, budget_ms=60)
            self.assertTrue(snap.partial)
            self.assertEqual(snap.elements, [])
            self.assertIsNone(snap.more)
        self.assertLess(time.monotonic() - started, .6)
        self.assertEqual(per.reads, [1])
        self.assertEqual(per.snapshot(2, budget_ms=500).elements[0].name, "ready")
        self.finish()
        self.assertIs(per._trees[1], marker)
        self.assertFalse(per._pending)
        self.assertFalse(per._bad_parts)
        self.assertFalse(per._warming)
        self.assertFalse(per._slow_classes)
        # A fresh request after recovery must ask again.
        self.assertFalse(per.snapshot(1, budget_ms=500).partial)
        self.assertEqual(per.reads, [1, 2, 1])

    def test_unresponsive_windows_cannot_accumulate_unbounded_workers(self):
        per = eyes(**{f"w{i}": self.hang for i in range(1, 12)})
        for i in range(1, 12):
            self.assertTrue(per.snapshot(i, budget_ms=30).partial)
        self.assertEqual(len(per.reads), P._MAX_OBSERVERS)

    def test_live_look_retains_real_controls_but_discards_incomplete_trees(self):
        one = Node(BUTTON, "Current")
        per = eyes(w1=one, w2=self.hang)
        good = per.snapshot(1, taskbar=False, listing_ms=500)
        self.assertFalse(good.partial)
        self.assertIs(good.elements[0].raw, one)
        before = time.monotonic()
        hung = per.snapshot(2, taskbar=False, listing_ms=70)
        self.assertLess(time.monotonic() - before, .65)
        self.assertTrue(hung.partial)
        self.assertFalse(hung.elements)
        self.assertRaises(ValueError, per.snapshot, 1, listing_ms=0)
        self.assertRaises(ValueError, per.snapshot, 1, listing_ms=400, budget_ms=200)

    def test_hidden_password_descendants_are_not_inspection_results(self):
        per = eyes(w1=Node(50032, "app", kids=[Node(EDIT, "Private", password=True, kids=[Node(TEXT, "Child")]),
                                                  Node(BUTTON, "Public")]))
        snap = per.snapshot(1, budget_ms=500)
        self.assertEqual(["Public"], [e.name for e in snap.elements])

    def test_no_deadline_keeps_normal_cache_and_live_handles(self):
        node = Node(BUTTON, "Save")
        per = eyes(w1=node)
        full = per.snapshot(1, taskbar=False)
        tree = per._trees[1]
        self.assertIs(full.elements[0].raw, node)
        quick = per.snapshot(1, budget_ms=500)
        self.assertIsNone(quick.elements[0].raw)
        self.assertIs(per._trees[1], tree)
        self.assertIs(full.elements[0].raw, node)
        self.assertFalse(quick.partial)

    def test_popup_and_optional_taskbar(self):
        per = eyes(w1=Node(BUTTON, "Save"), w7=Node(BUTTON, "Choose"), w9=Node(BUTTON, "Start"))
        per.side = [7]
        snap = per.snapshot(1, taskbar=True, budget_ms=500)
        self.assertEqual([e.name for e in snap.elements], ["Choose", "Save", "Start"])
        self.assertTrue(snap.elements[0].popup)
        self.assertEqual(snap.elements[-1].zone, "taskbar")

    def test_hung_popup_does_not_get_ignored(self):
        per = eyes(w1=Node(BUTTON, "Save"), w7=self.hang)
        per.side = [7]
        snap = per.snapshot(1, budget_ms=50)
        self.assertTrue(snap.partial)
        self.assertFalse(snap.elements)
        self.assertFalse(per._slow_classes)

    def test_warmup_uses_the_same_deadline(self):
        per = eyes(w1=Node(50032, "app", kids=[Node(DOCUMENT, "page", kids=[Node(TEXT, "text")])]))
        with patch.object(P, "window_class", return_value="Chrome_WidgetWin_1"):
            self.assertTrue(per.snapshot(1, budget_ms=20).partial)
            self.assertFalse(per.snapshot(1, with_text=False, budget_ms=500).partial)
        self.assertFalse(per._warm)
        self.assertFalse(per._warming)

    def test_unrelated_process_menu_is_excluded(self):
        per = eyes(w1=Node(BUTTON, "Save"), w7=Node(BUTTON, "foreign"))
        per.side = [7]
        with patch.object(P, "window_pid", side_effect=lambda h: h):
            snap = per.snapshot(1, budget_ms=500)
        self.assertEqual(per.reads, [1])
        self.assertEqual([e.name for e in snap.elements], ["Save"])

    def test_no_slow_document_or_focused_field_queries(self):
        per = eyes(w1=Node(DOCUMENT, "Some document", focus=True))
        per._writing = Mock()
        per._in_the_box = Mock()
        snap = per.snapshot(1, budget_ms=500)
        self.assertFalse(snap.partial)
        self.assertIsNone(snap.writing)
        per._writing.assert_not_called()
        per._in_the_box.assert_not_called()

    def test_secrets_are_not_read_as_document_text(self):
        node = Node(DOCUMENT, "private", password=True, value="secret", focus=True)
        per = eyes(w1=node)
        node.GetCurrentPattern = Mock()
        per._in_the_box = Mock()
        snap = per.snapshot(1, budget_ms=500)
        self.assertFalse(snap.partial)
        self.assertFalse(snap.elements)
        self.assertNotIn("private", snap.listing())
        self.assertNotIn("secret", snap.listing())
        node.GetCurrentPattern.assert_not_called()
        per._in_the_box.assert_not_called()

    def test_window_identity_changed(self):
        per = eyes(w1=Node(EDIT, "Name", value="untrusted"))
        with patch.object(P, "window_pid", side_effect=[1, 2]):
            snap = per.snapshot(1, budget_ms=500)
        self.assertTrue(snap.partial)
        self.assertFalse(snap.elements)

    def test_zero_invalid_or_unavailable(self):
        per = eyes()
        self.assertTrue(per.snapshot(1, budget_ms=0).partial)
        self.assertEqual(per.reads, [])
        for value in (False, -1, 1.2, "10"):
            with self.assertRaises(ValueError):
                per.snapshot(1, budget_ms=value)
        with patch.object(P, "window_pid", return_value=0):
            self.assertTrue(per.snapshot(1, budget_ms=50).partial)
        self.assertEqual(per.reads, [])


if __name__ == "__main__":
    unittest.main()
