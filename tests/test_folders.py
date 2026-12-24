"""New folders made by Windows itself, on a real disk, in a folder of their own that goes away again. No window is opened: which folder
a window of Explorer shows is asked of a list that the test gives.

    python tests/test_folders.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import executor, folders  # noqa: E402


class New(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        for name, new in (("where", lambda hwnd: self.dir if hwnd == 7 else None),
                          ("_FLAGS", folders._FLAGS & ~0x20000000)):                      # the next Ctrl+Z of whoever sits here is not for these
            p = patch.object(folders, name, new)
            p.start()
            self.addCleanup(p.stop)

    def there(self):
        return sorted(os.listdir(self.dir))

    def test_the_last_one_is_selected(self):
        """"Call it something else" is about the folder that was just made. The view hears of it a moment later."""
        chosen, tries = [], []
        view = SimpleNamespace(Folder=SimpleNamespace(ParseName=lambda n: SimpleNamespace(Path=os.path.join(self.dir, n), Name=n)),
                               SelectItem=lambda item, how: (tries.append(how), len(tries) > 2 and chosen.__setitem__(slice(None), [item])),
                               SelectedItems=lambda: SimpleNamespace(Count=len(chosen), Item=lambda i: chosen[i]))
        with patch.object(folders, "_view", lambda hwnd: view):
            self.assertIs(folders.new(7, ["清单", "草稿"]), True)
            self.assertEqual(folders.selected(7), (["草稿"], 1))
        self.assertEqual(tries, [0x1D] * 3)

    def test_all_that_are_selected_are_told(self):
        """A question names three. Whether they are the ones that were ordered to go is a matter of all."""
        chosen = [SimpleNamespace(Name=f"{i}.txt") for i in range(5)]
        with patch.object(folders, "_view", lambda hwnd: SimpleNamespace(SelectedItems=lambda: SimpleNamespace(Count=len(chosen), Item=lambda i: chosen[i]))):
            self.assertEqual(folders.selected(7), (["0.txt", "1.txt", "2.txt"], 5))
            self.assertEqual(folders.selected(7, most=200), (["0.txt", "1.txt", "2.txt", "3.txt", "4.txt"], 5))

    def test_how_many_there_are_is_known_before_their_names(self):
        """Two hundred names took a quarter of a second, each time that somebody asked, and when the computer was busy there was no number either."""
        slow = lambda i: (time.sleep(0.05 if i < 2 else 1.0), SimpleNamespace(Name=f"{i}.txt"))[1]  # noqa: E731
        with patch.object(folders, "_view", lambda hwnd: SimpleNamespace(SelectedItems=lambda: SimpleNamespace(Count=300, Item=slow))):
            self.assertEqual(folders.selected(7, most=200, secs=0.4), (["0.txt", "1.txt"], 300))
        self.assertEqual(executor._called([], 300), "选中的 300 个文件")
        for names, count, said in ((["甲", "乙", "丙", "丁"], 300, "「甲」、「乙」、「丙」等 300 个"), (["甲", "乙", "丙"], 3, "「甲」、「乙」、「丙」"),
                                   (["甲"], 3, "「甲」等 3 个"), (["甲"], 1, "「甲」"), ([], 0, "")):
            self.assertEqual(executor._called(names, count), said)

    def test_all_of_them_at_once(self):
        names = ["清单", "报销", "课件 (2)", "a.b", "合同", "图纸", "会议", "草稿"]
        t0 = time.monotonic()
        self.assertIs(folders.new(7, names), True)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(self.there(), sorted(names))

    def test_none_of_them_where_one_cannot_be(self):
        """Then it is done with the keyboard, and Windows asks what it has to ask."""
        Path(self.dir, "报销").write_text("a file, and not a folder")
        for names in (["清单", "报销"], ["甲", "甲"], ["a", "A"], ["a/b"], ["a:b"], ["con"], ["nul.txt"], ["完了."], [" 前"], ["后 "], ["甲", ""]):
            self.assertIs(folders.new(7, names), None, names)
            self.assertEqual(self.there(), ["报销"], names)
        self.assertIs(folders.new(8, ["清单"]), None)                    # no folder is to be seen in that window
        self.assertEqual(Path(self.dir, "报销").read_text(), "a file, and not a folder")

    def test_what_did_not_begin_in_time_does_not_begin_later(self):
        gate = threading.Event()
        with patch.object(folders, "where", lambda hwnd: gate.wait(3) and self.dir):
            self.assertIs(folders.new(7, ["清单"], secs=0.1), None)
            gate.set()
            for t in [t for t in threading.enumerate() if t.name == "folders"]:
                t.join(3)
        self.assertEqual(self.there(), [])

    def test_only_some_of_them(self):
        with patch.object(folders, "make", lambda path, names: os.mkdir(os.path.join(path, names[0]))):
            self.assertIs(folders.new(7, ["清单", "报销"]), False)
        with patch.object(folders, "make", lambda path, names: None):                # Windows says no: nothing was made
            self.assertIs(folders.new(7, ["甲", "乙"]), None)


class Where(unittest.TestCase):
    def test_which_of_the_tabs(self):
        """Folders in tabs are all listed with the one window they share."""
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            win = lambda hwnd, path, tab: SimpleNamespace(HWND=hwnd, tab=tab, Document=SimpleNamespace(      # noqa: E731
                Folder=SimpleNamespace(Self=SimpleNamespace(Path=path))))
            rows = [win(5, b, 50), None, win(7, a, 70), win(7, b, 71), win(9, "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}", 90)]
            shell = SimpleNamespace(Windows=lambda: SimpleNamespace(Count=len(rows), Item=lambda i: rows[i]))
            with (patch.object(folders.comtypes.client, "CreateObject", lambda *a, **k: shell), patch.object(folders, "_tab", lambda w: w.tab),
                  patch.object(folders, "user32", SimpleNamespace(FindWindowExW=lambda *a: 71))):
                self.assertEqual([folders.where(h) for h in (5, 7, 9, 11)], [b, b, None, None])


if __name__ == "__main__":
    unittest.main()
