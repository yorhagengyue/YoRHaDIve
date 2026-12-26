"""Offline, metadata-only Excel inspection. No desktop or COM required."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import excel_info as info, excel_native as excel  # noqa: E402

PATH = r"C:\work\Budget.xlsx"
HWND = 901


class Object(Obj):
    def get(self, key, *args, **kwargs):
        value = getattr(self, key)
        return value(*args) if callable(value) else value


class Inspection(unittest.TestCase):
    def setUp(self):
        self.private_read = Mock(side_effect=AssertionError("cell content access"))
        private = dict(Value=self.private_read, Value2=self.private_read, Formula=self.private_read,
                       FormulaLocal=self.private_read, Text=self.private_read)
        self.book = Object(Path=r"C:\work", Name="Budget.xlsx", FullName=PATH, HasVBProject=False,
                           FileFormat=51, AutoSaveOn=False, MultiUserEditing=False,
                           Excel4MacroSheets=Object(Count=0), Excel4IntlMacroSheets=Object(Count=0))
        self.used = Object(Address=Mock(return_value="B3:E101"), **private)
        self.sheet = Object(Name="销售", Type=-4167, Visible=-1, Parent=self.book, UsedRange=self.used)
        self.selected = Object(Address=Mock(return_value="B5"), Areas=Object(Count=1), Parent=self.sheet, **private)
        self.app = Object(ProtectedViewWindows=Object(Count=0), Ready=True)
        self.window = Object(Hwnd=HWND, Application=self.app, ActiveSheet=self.sheet, Selection=self.selected,
                             SelectedSheets=Object(Count=1), RangeSelection=self.private_read)
        self.api = Obj(GetForegroundWindow=lambda: 77, IsWindowEnabled=lambda _: True, GetWindow=lambda h, _: h)
        self.p = Obj(user32=self.api, window_pid=Mock(return_value=200))
        self.reader = Obj(P=self.p, book=Mock(), unwanted=Mock(return_value=False),
                          _shut_off=Mock(return_value=""), _shut=Mock(return_value=False),
                          _consent=Mock(return_value=""), _about=Mock(return_value="excel.exe"),
                          leave_out=Mock(side_effect=lambda s: s))
        self.windows = self.mock(excel, "_excel_windows", return_value=[HWND])
        self.bind = self.mock(excel, "_bind", return_value=self.window)
        self.fixed = self.mock(excel, "_fixed_drive", return_value=True)
        self.host = self.mock(info.rules, "host_allowed", return_value=True)
        self.is_range = self.mock(info, "_is_range", return_value=True)
        self.mock(info, "_same", side_effect=lambda x, y: x is y)
        self.addCleanup(self.private_read.assert_not_called)

    def mock(self, obj, name, **kwargs):
        m = patch.object(obj, name, **kwargs)
        self.addCleanup(m.stop)
        return m.start()

    def run_info(self, args=None, *, verified=True):
        out = info.inspect(self.reader, {} if args is None else args)
        self.assertEqual(out["status"], "verified" if verified else "not_run", out)
        self.assertEqual(out["verified"], verified)
        if not verified:
            self.assertEqual(set(out), {"status", "verified", "reason"})
            self.assertNotIn("Budget", str(out))
        return out

    def test_unique_confirmed_book_no_content_or_log_path(self):
        self.assertEqual(self.run_info({"workbook": PATH}), dict(status="verified", verified=True,
                         workbook=PATH, sheet="销售", used_range="B3:E101", selection="B5"))
        self.assertEqual(self.bind.call_count, 2)
        self.used.Address.assert_called_with(False, False)
        self.assertGreaterEqual(self.host.call_count, 3)
        self.host.assert_called_with("excel_info", "excel.exe", writing=False)
        self.reader.book.read.assert_called_once_with("Excel", "excel.exe", False)

    def test_unsaved_returns_document_name(self):
        self.book.Name, self.book.Path = "工作簿1", ""
        self.book.FullName = self.private_read
        self.assertEqual(self.run_info()["workbook"], "工作簿1")
        self.fixed.assert_not_called()

    def test_bad_args_never_bind(self):
        for args in ([], {"sheet": "A"}, {"read": True}, {"workbook": None}, {"workbook": True},
                     {"workbook": ""}, {"workbook": "A\nB"}, {"workbook": r"folder\file.xlsx"},
                     {"workbook": r"C:\..\private.xlsx"}, {"workbook": r"\\server\file\a.xlsx"},
                     {"workbook": "https://example.org/test.xlsx"}, {"workbook": r"C:\macro.xlsm"}):
            with self.subTest(args=args):
                self.assertEqual(self.run_info(args, verified=False)["reason"], "invalid_arguments")
        self.windows.assert_not_called()
        self.bind.assert_not_called()

    def test_exact_assertion_cannot_pick_one_of_multiple(self):
        for choices in ([], [HWND, 903]):
            self.windows.return_value = choices
            self.run_info({"workbook": PATH}, verified=False)
        self.bind.assert_not_called()
        self.windows.return_value = [HWND]
        for name in ("Budget.xlsx", PATH.lower(), "Budget", r"C:\other\Budget.xlsx"):
            self.assertEqual(self.run_info(dict(workbook=name), verified=False)["reason"], "workbook_mismatch")
        self.used.Address.assert_not_called()

    def test_policy_applies_before_window_discovery(self):
        for guard, value in [(self.host, False), (self.reader._shut_off, "blocked"), (self.reader._shut, True),
                             (self.reader._consent, "consent"), (self.reader.unwanted, True)]:
            old, guard.return_value = guard.return_value, value
            self.run_info(verified=False)
            guard.return_value = old
        self.windows.assert_not_called()
        self.bind.assert_not_called()

    def test_revoked_or_cancelled_after_first_read(self):
        for guard, toggle in [(self.host, False), (self.reader._shut_off, "invalid"),
                              (self.reader._shut, True), (self.reader.unwanted, True)]:
            old = guard.return_value
            self.used.Address.side_effect = lambda *_: setattr(guard, "return_value", toggle) or "A1"
            self.run_info(verified=False)
            guard.return_value = old
        self.reader.book.read.assert_not_called()

    def test_foreign_popup_or_process_swapped(self):
        with patch.object(self.api, "GetWindow", return_value=500):
            self.run_info(verified=False)
        with patch.object(self.api, "IsWindowEnabled", return_value=False):
            self.run_info(verified=False)
        self.reader._about.return_value = "not_excel.exe"
        self.run_info(verified=False)
        self.bind.assert_not_called()
        self.reader._about.return_value = "excel.exe"
        self.p.window_pid.side_effect = (200, 201)
        self.run_info(verified=False)
        self.reader.book.read.assert_not_called()

    def test_enabled_window_without_popup_on_non_input_desktop(self):
        with patch.object(self.api, "GetWindow", return_value=None):
            self.run_info()
            with patch.object(self.api, "IsWindowEnabled", return_value=False):
                self.run_info(verified=False)

    def test_no_partial_result_on_changed_sheet_book_or_address(self):
        for first, second in [("B3:E101", "B3:E100"), ("A1", "B4")]:
            with patch.object(self.used, "Address", side_effect=(first, second)):
                self.run_info(verified=False)
        same_titles = Object(**vars(self.sheet))
        self.window.ActiveSheet = Mock(side_effect=(self.sheet, same_titles))
        self.window.Selection = None
        self.run_info(verified=False)
        self.window.ActiveSheet = self.sheet
        self.sheet.Parent = Mock(side_effect=(self.book, Object(**vars(self.book))))
        self.run_info(verified=False)
        self.reader.book.read.assert_not_called()

    def test_selected_range_only_when_known_and_stable(self):
        self.is_range.return_value = False
        self.assertNotIn("selection", self.run_info())
        self.selected.Address.assert_not_called()
        self.is_range.return_value = True
        for obj, name, value in [(self.window, "Selection", None), (self.selected.Areas, "Count", 2),
                                 (self.selected, "Parent", Object(**vars(self.sheet))),
                                 (self.selected, "Address", lambda *_: "A:A"),
                                 (self.selected, "Address", lambda *_: "A1,B2")]:
            with self.subTest(name=name), patch.object(obj, name, value):
                self.assertNotIn("selection", self.run_info())
        self.selected.Address.side_effect = ("B3", "C4")
        self.run_info(verified=False)

    def test_unsupported_workbooks_and_views(self):
        for obj, key, value in [(self.app.ProtectedViewWindows, "Count", 1), (self.app, "Ready", False),
                                (self.sheet, "Visible", 0), (self.sheet, "Type", -4109),
                                (self.window.SelectedSheets, "Count", 2), (self.window, "Hwnd", HWND + 1),
                                (self.book, "AutoSaveOn", True), (self.book, "FileFormat", 52),
                                (self.book, "HasVBProject", True), (self.book, "MultiUserEditing", True),
                                (self.book.Excel4MacroSheets, "Count", 1),
                                (self.book.Excel4IntlMacroSheets, "Count", 1),
                                (self.book, "FullName", r"\\server\work\Budget.xlsx"),
                                (self.book, "FullName", "Budget.xlsx"), (self.book, "Path", r"C:\other"),
                                (self.sheet, "Name", "A\u202eB")]:
            with self.subTest(key=key), patch.object(obj, key, value):
                self.run_info(verified=False)
        self.fixed.return_value = False
        self.run_info(verified=False)
        self.used.Address.assert_not_called()

    def test_address_bounds(self):
        for value in ("A0", "A1:A1048577", "XFE1", "A1,B2", "D3:B2", "A1:B2!field", "=1+1", 4, None):
            self.used.Address.return_value = value
            self.run_info(verified=False)
        self.used.Address.return_value = "A1:XFD1048576"
        self.assertEqual(self.run_info()["used_range"], "A1:XFD1048576")

    def test_sensitive_names_and_provider_errors_hidden(self):
        self.reader.leave_out.side_effect = lambda _: "[hidden]"
        self.run_info(verified=False)
        self.bind.side_effect = RuntimeError("Budget private confidential")
        self.assertEqual(self.run_info(verified=False)["reason"], "excel_unavailable")
        self.reader.book.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
