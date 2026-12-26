"""Offline contracts for Word write_text. No Office instance or desktop."""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import rules, word_native as word  # noqa: E402

TASK = dict(mode="apply", app="winword", title="文档1", text="Hello 😀\n后续\n最后一行。")


class Com(Obj):
    def get(self, name, *args, **_):
        v = getattr(self, name)
        return v(*args) if callable(v) else v


class Lock:
    file = None
    available = True

    def take(self):
        self.file = object() if self.available else None
        return self.available

    def leave(self):
        self.file = None


class Contract(unittest.TestCase):
    def test_pure_validation(self):
        for arg in (None, [], {}, TASK | {"save": False}, TASK | {"yes": True},
                    TASK | {"mode": "run"}, TASK | {"app": "winword.exe"}):
            with self.subTest(arg=arg):
                self.assertEqual(word.execute(None, arg)["status"], "not_run")
        for field, invalid in (
                ("title", ["", " X", "Doc ", "C:\\Word", "\n", "Doc\u202e", "a" * 129, 1]),
                ("text", ["", " ", "\t", "\r\n", "\0", "x\u2028y", "x\udb00", "\u200d", "a" * 2049, None])):
            for value in invalid:
                with self.subTest(field=field, value=str(value)[:8]):
                    self.assertEqual(word.execute(None, TASK | {field: value})["reason"], "invalid_" + field)
        self.assertEqual(word.execute(None, TASK | dict(text="😀" * 2048, mode="preview")),
                         dict(status="ready", verified=False, characters=2048, saved=False))

    def test_prompt_contains_exact_preview_both_languages(self):
        for zh in (True, False):
            binary = word._dialog_template(TASK["title"], TASK["text"], zh)
            self.assertIn(TASK["text"].replace("\n", "\r\n").encode("utf-16-le"), binary)
            self.assertIn(TASK["title"].encode("utf-16-le"), binary)
            self.assertIn(("拒绝" if zh else "Cancel").encode("utf-16-le"), binary)


class Frames(unittest.TestCase):
    def setUp(self):
        self.windows = {10: ("OpusApp", 42), 20: ("Other", 91)}
        self.api = Obj(EnumWindows=lambda cb, _: all(cb(h, 0) for h in self.windows),
                       IsWindowVisible=lambda _: True, IsIconic=lambda _: False,
                       IsWindowEnabled=lambda _: True, GetWindow=lambda h, _: h)
        self.p = Obj(EnumWindowsProc=lambda cb: cb, user32=self.api, _cloaked=lambda _: False,
                     window_pid=lambda h: self.windows[h][1], window_class=lambda h: self.windows[h][0])
        trust = patch.object(word, "_trusted_word", return_value=True)
        self.trust = trust.start()
        self.addCleanup(trust.stop)

    def test_unrelated_windows_do_not_leak(self):
        self.assertEqual(word._top(self.p), (10, 42))

    def test_peer_popup_or_two_windows(self):
        for kind, pid in [("OpusApp", 99), ("OpusApp", 42), ("#32770", 42)]:
            self.windows[30] = kind, pid
            with self.assertRaises(word._Refusal):
                word._top(self.p)

    def test_nonactivating_input_overlay_is_not_a_popup(self):
        self.windows[30] = "UAC Input Indicator", 42
        self.windows[31] = "UAC_InputIndicatorOverlayWnd", 42
        self.p.window_rect = lambda _: (0, 0, 50, 50)
        self.api.GetWindow = lambda *_: None
        self.api.GetWindowLongW = lambda *_: 0x08000000
        self.assertEqual(word._top(self.p), (10, 42))
        with patch.object(self.api, "GetWindowLongW", return_value=0), self.assertRaises(word._Refusal):
            word._top(self.p)
        with patch.object(self.api, "GetWindow", return_value=10), self.assertRaises(word._Refusal):
            word._top(self.p)
        self.p.window_rect = lambda _: (0, 0, 500, 500)
        with self.assertRaises(word._Refusal):
            word._top(self.p)

    def test_incomplete_enumeration_or_unavailable_window(self):
        for name, value in [("IsWindowVisible", False), ("IsIconic", True),
                            ("GetWindow", 11), ("IsWindowEnabled", False), ("EnumWindows", False)]:
            with self.subTest(name=name), patch.object(self.api, name, return_value=value):
                with self.assertRaises(word._Refusal):
                    word._top(self.p)
        with patch.object(self.p, "_cloaked", return_value=True), self.assertRaises(word._Refusal):
            word._top(self.p)
        self.trust.return_value = False
        with self.assertRaises(word._Refusal):
            word._top(self.p)


class Write(unittest.TestCase):
    def setUp(self):
        self.app = Com(Documents=Com(Count=1), ProtectedViewWindows=Com(Count=0), BackgroundSavingStatus=0,
                       NormalTemplate=Com(FullName="test.dotm"), UndoRecord=Com(IsRecordingCustomRecord=False))
        self.point = Com(Start=0, End=0, StoryType=1)
        self.doc = Com(Name=TASK["title"], Path="", Type=0, SaveFormat=16, HasVBProject=False, Saved=True,
                       IsMasterDocument=False, AttachedTemplate=Com(FullName="test.dotm"),
                       ReadOnly=False, ProtectionType=-1, TrackRevisions=False,
                       StoryRanges=Com(Count=1), Sections=Com(Count=1), Content=Com(Start=0, End=1, Text="\r"),
                       Range=Mock(return_value=self.point))
        for field in ("Tables", "Shapes", "InlineShapes", "Fields", "ContentControls", "Comments", "Revisions",
                      "Footnotes", "Endnotes", "Hyperlinks", "Bookmarks"):
            setattr(self.doc, field, Com(Count=0))
        self.hands = Obj(busy=False, halted=False, unwanted=Mock(return_value=False), request="", open=None,
                         hand=Lock(), _shut_off=lambda: "", _shut=lambda _: False, _consent=Mock(return_value=""),
                         ex=Obj(control=Obj(stop=threading.Event())), rules="test", book=Mock(trouble=False),
                         P=Obj(user32=Obj(GetForegroundWindow=lambda: 0)))
        self.lock = Lock()
        self.target = word._Target(10, 42, self.app, self.doc)
        self.mock(word, "Turn", return_value=self.lock)
        self.top = self.mock(word, "_top", return_value=(10, 42))
        self.resolve = self.mock(word, "_resolve", return_value=self.target)
        self.mock(word, "_same_document", side_effect=lambda a, b: a is b)
        self.prompt = self.mock(word, "_prompt", return_value=True)
        self.insert = self.mock(word, "_insert", side_effect=self.write)
        self.host = self.mock(rules, "host_allowed", return_value=True)
        self.local = self.mock(rules, "load", return_value=rules.Rules())

    def mock(self, module, name, **kwargs):
        p = patch.object(module, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def write(self, point, text):
        self.assertIs(point, self.point)
        self.doc.Content.Text = text + "\r"
        self.doc.Content.End = len(text.encode("utf-16-le")) // 2 + 1
        self.doc.Saved = False

    def run_task(self, status):
        out = word.execute(self.hands, TASK)
        self.assertEqual(status, out["status"], out)
        self.assertEqual(status == "verified", out["verified"])
        self.assertEqual(len(TASK["text"]), out["characters"])
        self.assertFalse(out["saved"])
        self.assertNotIn(TASK["title"], str(out))
        self.assertNotIn("Hello", str(out))
        self.assertIsNone(self.hands.hand.file)
        self.assertIsNone(self.lock.file)
        self.assertFalse(self.hands.busy)
        self.assertEqual(self.hands.request, "")
        return out

    def test_exact_single_insertion_no_replay(self):
        self.run_task("verified")
        self.doc.Range.assert_called_once_with(0, 0)
        self.insert.assert_called_once_with(self.point, TASK["text"].replace("\n", "\r"))
        self.hands.book.begin.assert_called_once_with(f"Word ({len(TASK['text'])})", True)
        self.assertGreaterEqual(self.host.call_count, 5)
        self.host.assert_called_with("write_text", "winword.exe", writing=True)
        self.run_task("not_run")
        self.assertEqual((self.prompt.call_count, self.insert.call_count), (1, 1))

    def test_decline_and_no_coercion(self):
        for answer in (False, None, "yes", 1):
            self.prompt.return_value = answer
            self.assertEqual(self.run_task("not_run")["reason"], "declined_or_stopped")
        self.insert.assert_not_called()

    def test_not_allowed_does_not_resolve(self):
        for mock, value in [(self.host, False), (self.local, rules.Rules(wrong="error")),
                            (self.local, rules.Rules(closed=frozenset(["winword.exe"]))),
                            (self.hands._consent, "system_prompt"), (self.hands.unwanted, True)]:
            old, mock.return_value = mock.return_value, value
            self.run_task("not_run")
            mock.return_value = old
        self.hands.ex.control.stop.set()
        self.run_task("not_run")
        self.resolve.assert_not_called()
        self.insert.assert_not_called()

    def test_both_locks_must_be_held(self):
        for lock in (self.lock, self.hands.hand):
            lock.available = False
            self.run_task("not_run")
            lock.available = True
        self.resolve.assert_not_called()

    def test_policy_cancel_or_window_change_during_approval(self):
        for mock, value in [(self.host, False), (self.local, rules.Rules(wrong="error")),
                            (self.hands.unwanted, True), (self.top, (11, 42)), (self.top, (10, 43))]:
            old = mock.return_value
            self.prompt.side_effect = lambda *_: setattr(mock, "return_value", value) or True
            self.run_task("not_run")
            mock.return_value = old
        self.insert.assert_not_called()
        self.assertEqual(self.prompt.call_count, 5)

    def test_matching_hwnd_and_name_do_not_establish_identity(self):
        self.resolve.side_effect = [self.target, word._Target(10, 42, self.app, Com(**vars(self.doc)))]
        self.assertEqual(self.run_task("not_run")["reason"], "target_changed")
        self.insert.assert_not_called()

    def test_recheck_after_prompt(self):
        self.prompt.side_effect = lambda *_: setattr(self.doc, "Path", "unexpected") or True
        self.run_task("not_run")
        self.insert.assert_not_called()

    def test_reject_existing_protected_macro_or_unsupported(self):
        for item, key, value in [(self.doc, "Name", "Different"), (self.doc, "Path", "saved"),
                                 (self.doc, "ReadOnly", True), (self.doc, "TrackRevisions", True),
                                 (self.doc, "ProtectionType", 0), (self.doc, "Type", 1),
                                 (self.doc, "HasVBProject", True), (self.doc, "SaveFormat", 13),
                                 (self.doc, "IsMasterDocument", True), (self.doc, "Saved", False),
                                 (self.doc.AttachedTemplate, "FullName", "other"),
                                 (self.doc.StoryRanges, "Count", 2), (self.doc.Revisions, "Count", 1),
                                 (self.doc.Shapes, "Count", 1), (self.doc.Fields, "Count", 1),
                                 (self.app.Documents, "Count", 2), (self.app.ProtectedViewWindows, "Count", 1),
                                 (self.app.UndoRecord, "IsRecordingCustomRecord", True),
                                 (self.app, "BackgroundSavingStatus", 1)]:
            with self.subTest(key=key), patch.object(item, key, value):
                self.run_task("not_run")
        self.prompt.assert_not_called()
        self.insert.assert_not_called()

    def test_non_empty_document_does_not_read_text(self):
        self.doc.Content.End = 2
        self.doc.Content.Text = Mock(side_effect=AssertionError())
        self.run_task("not_run")
        self.doc.Content.Text.assert_not_called()
        self.prompt.assert_not_called()

    def test_collapsed_main_story_only(self):
        for key in ("Start", "End", "StoryType"):
            with patch.object(self.point, key, 2):
                self.run_task("not_run")
        self.insert.assert_not_called()

    def test_revocation_at_insertion_and_after_dispatch(self):
        self.point.StoryType = lambda: setattr(self.host, "return_value", False) or 1
        self.run_task("not_run")
        self.insert.assert_not_called()
        self.point.StoryType = 1
        self.host.return_value = True
        self.insert.side_effect = lambda *_: setattr(self.host, "return_value", False)
        self.run_task("uncertain")
        self.insert.assert_called_once()

    def test_provider_error_and_stale_readback_never_retried(self):
        for op in (RuntimeError("Hello private"), lambda *_: None):
            self.insert.side_effect = op
            self.run_task("uncertain")
            self.insert.assert_called_once()
            self.insert.reset_mock()

    def test_lost_log_after_verified_write_does_not_request_retry(self):
        self.hands.book.end.side_effect = OSError()
        self.assertEqual(self.run_task("verified")["warning"], "local_log_unavailable")
        self.insert.assert_called_once()


if __name__ == "__main__":
    unittest.main()
