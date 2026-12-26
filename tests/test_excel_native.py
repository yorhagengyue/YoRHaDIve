"""Offline Excel tests. No foreground desktop, files or Excel instance required."""
from __future__ import annotations

import copy
import stat
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import excel_native as excel  # noqa: E402

HWND = 781
PATH = r"C:\test\fixture.xlsx"


def task():
    return {"workbook": PATH, "sheet": "Data", "start": "B3",
            "headers": ["Label", "Count"], "rows": [["B", 7], ["A", 8], ["C", 7]],
            "sort_by": 2, "descending": True, "sum_by": 2, "save": True}


class Object:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def get(self, name, *args, **kwargs):
        value = getattr(self, name)
        return value(*args) if callable(value) else value


def area(address, value=None):
    return Object(Address=lambda *_: address, MergeCells=False, HasFormula=False,
                  EntireRow=Object(Hidden=False), EntireColumn=Object(Hidden=False), Value2=value)


class Fixture(unittest.TestCase):
    """Only _bind and the COM boundary are substituted."""

    def setUp(self):
        self.ops = []
        self.book = Object(Path=r"C:\test", FullName=PATH, Saved=True, AutoSaveOn=False, ReadOnly=False,
                           MultiUserEditing=False, HasVBProject=False, FileFormat=51,
                           Excel4MacroSheets=Object(Count=0), Excel4IntlMacroSheets=Object(Count=0))
        self.area = area("B3:C7", ((None, None),) * 5)
        self.data = area("B3:C6")
        self.summary = area("C7")
        self.totals = area("B7:C7", lambda: ((None, self.summary.Value2),))
        self.source = area("E2:F4", (("B", 7), ("A", 8), ("C", 7)))
        self.ranges = {"B3:C7": self.area, "B3:C6": self.data, "C7": self.summary,
                       "E2:F4": self.source, "B7:C7": self.totals}
        self.sheet = Object(Name="Data", Parent=self.book, Range=self.ranges.__getitem__, Type=-4167,
                            ProtectContents=False, ListObjects=Object(Count=0), AutoFilterMode=False)
        self.window = Object(Hwnd=HWND, ActiveSheet=self.sheet, SelectedSheets=Object(Count=1))
        self.bind = self.mock("_bind", return_value=self.window)
        self.fixed = self.mock("_fixed_drive", return_value=True)
        self.version = self.mock("_file_version", return_value=(1, 2, 3, 4))
        self.mock("_matrix", side_effect=lambda v: v)
        self.put = self.mock("_put", side_effect=self.write)
        self.call = self.mock("_call", side_effect=self.method)

    def mock(self, name, **kwargs):
        p = patch.object(excel, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def write(self, obj, key, value):
        self.ops.append(key)
        setattr(obj, key, value)
        self.book.Saved = False
        if key == "Formula":
            self.summary.HasFormula = True
            self.summary.Value2 = 22.0

    def method(self, obj, name):
        self.ops.append(name)
        if obj is self.book and name == "Save":
            self.book.Saved = True
            self.version.return_value = (1, 99, 4, 5)

    def execute(self, guard=lambda: True, **changes):
        return excel.run(HWND, task() | changes, guard=guard)

    def copy_source(self):
        t = task() | {"source": "e2:f4"}
        del t["rows"]
        return excel.run(HWND, t, guard=lambda: True)

    def test_source_copy_never_touches_original_or_returns_contents(self):
        old = self.source.Value2
        result = self.copy_source()
        self.assertTrue(result["verified"])
        self.assertEqual(old, self.source.Value2)
        self.assertNotIn("values", result)
        self.assertEqual(self.data.Value2, (("Label", "Count"), ("A", 8), ("B", 7), ("C", 7)))
        self.assertEqual(self.summary.Formula, "=SUM(C4:C6)")
        self.assertEqual(self.ops, ["Value2", "Formula", "Save"])

    def test_unusable_source_not_copied(self):
        for obj, field, changed in (
            (self.source, "MergeCells", True), (self.source, "HasFormula", None),
            (self.source.EntireColumn, "Hidden", True), (self.source.EntireRow, "Hidden", None),
            (self.source, "Value2", (("B", 7), ("A", 8), ("C", False))),
            (self.source, "Value2", ((None, 7), ("A", 8), ("C", 7))),
            (self.source, "Value2", (("=1", 7), ("A", 8), ("C", 7))),
            (self.source, "Value2", (("B", "7"), ("A", 8), ("C", 7))),
            (self.source, "Value2", (("B", 7),)), (self.source, "Address", lambda *_: "E3:F5"),
        ):
            with self.subTest(field=field, changed=changed), patch.object(obj, field, changed):
                result = self.copy_source()
                self.assertEqual(result["status"], "not_run")
                self.assertNotIn("error_type", result)
                self.assertFalse(self.ops)

    def test_recheck_source_before_writing_and_saving(self):
        values = self.source.Value2
        changed = (("B", 9), ("A", 8), ("C", 7))
        for n, expected in ((1, "not_run"), (2, "partial"), (3, "uncertain")):
            with self.subTest(read=n):
                self.ops.clear()
                self.book.Saved = True
                self.summary.Value2 = None
                self.summary.HasFormula = False
                self.source.Value2 = Mock(side_effect=[values] * n + [changed])
                result = self.copy_source()
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["reason"], "source_changed")
                self.assertEqual("Save" in self.ops, n == 3)

    def test_resolve_needs_exact_unique_visible_workbook_and_sheet(self):
        just_name = {"workbook": PATH, "sheet": "Data"}
        other = Object(Hwnd=10, ActiveSheet=Object(Name="Data", Parent=Object(Path="x", FullName="other.xlsx")))
        self.bind.side_effect = {HWND: self.window, 10: other}.__getitem__
        with patch.object(excel, "_windows", return_value=[10, HWND]):
            self.assertEqual(excel.resolve(just_name), HWND)
            self.assertIsNone(excel.resolve(just_name | {"workbook": "fixture.xlsx"}))
            self.assertIsNone(excel.resolve(just_name | {"sheet": "Other"}))
            other.ActiveSheet.Parent = self.book
            self.assertIsNone(excel.resolve(just_name))
            other.ActiveSheet.Name = "Other"
            self.assertEqual(excel.resolve(just_name), HWND)
            self.bind.side_effect = OSError("inaccessible")
            self.assertIsNone(excel.resolve(just_name))
        self.assertFalse(self.ops)

    def test_sorted_stable_batch_sum_and_save(self):
        source = task()
        before = copy.deepcopy(source)
        result = excel.run(HWND, source, guard=lambda: True)
        self.assertEqual(result, dict(status="verified", rows=3, verified=True, saved=True,
                                      range="B3:C7", total=22.0, sum_cell="C7"))
        self.assertEqual(before, source)
        self.assertEqual(self.data.Value2, (("Label", "Count"), ("A", 8), ("B", 7), ("C", 7)))
        self.assertEqual(self.summary.Formula, "=SUM(C4:C6)")
        self.assertEqual(self.ops, ["Value2", "Formula", "Save"])
        self.bind.assert_called_once_with(HWND)

    def test_unsaved_workbook_has_no_implicit_save(self):
        self.book.Path = ""
        self.book.Saved = False
        self.book.Name = "Book1"
        result = self.execute(workbook="Book1", save=False)
        self.assertTrue(result["verified"])
        self.assertFalse(result["saved"])
        self.assertEqual(self.ops, ["Value2", "Formula"])
        self.version.assert_not_called()

    def test_file_changed_before_write_or_save(self):
        for n, expected in ((1, "not_run"), (2, "partial")):
            with self.subTest(n=n):
                self.version.side_effect = [(1, 2, 3, 4)] * n + [(1, 9, 3, 4)]
                result = self.execute()
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["reason"], "file_changed")
                self.assertNotIn("Save", self.ops)

    def test_single_cell_without_header_or_summary(self):
        self.area.Address = lambda *_: "B3"
        self.area.Value2 = None
        self.ranges["B3:B3"] = self.area
        result = self.execute(rows=[["Hello"]], headers=[], sort_by=None, descending=False, sum_by=None, save=False)
        self.assertTrue(result["verified"])
        self.assertEqual(self.ops, ["Value2"])

    def test_closed_or_changed_target_never_mutates(self):
        for obj, field, changed in (
            (self.window, "Hwnd", 9), (self.window.SelectedSheets, "Count", 2),
            (self.book, "FullName", r"D:\other\fixture.xlsx"), (self.book, "Path", ""),
            (self.book, "MultiUserEditing", True), (self.book, "AutoSaveOn", True),
            (self.book, "ReadOnly", True), (self.book, "Saved", False), (self.book, "HasVBProject", True),
            (self.book, "FileFormat", 52), (self.book, "FileFormat", 6), (self.book, "FileFormat", None),
            (self.book.Excel4MacroSheets, "Count", 1), (self.book.Excel4IntlMacroSheets, "Count", 1),
            (self.sheet, "Name", "Not the target"), (self.sheet, "ProtectContents", True),
            (self.sheet, "AutoFilterMode", True), (self.sheet.ListObjects, "Count", 1),
            (self.area, "MergeCells", True), (self.area, "MergeCells", None),
            (self.area.EntireRow, "Hidden", True), (self.area.EntireColumn, "Hidden", None),
            (self.area, "HasFormula", None), (self.area, "HasFormula", True),
            (self.area, "Value2", ((False,),)), (self.area, "Value2", ((0,),)),
            (self.area, "Value2", (("",),)), (self.area, "Address", lambda *_: "A1:B5"),
        ):
            with self.subTest(field=field, changed=changed), patch.object(obj, field, changed):
                result = self.execute()
                self.assertEqual(result["status"], "not_run")
                self.assertNotIn("error_type", result)
                self.assertFalse(self.ops)
        self.fixed.return_value = False
        self.assertEqual(self.execute()["status"], "not_run")
        self.assertFalse(self.ops)

    def test_guard_veto_before_each_action(self):
        for n, expected in enumerate([[], [], ["Value2"], ["Value2", "Formula"]]):
            with self.subTest(guard=n):
                self.ops.clear()
                self.book.Saved = True
                self.summary.Value2 = None
                result = self.execute(Mock(side_effect=[True] * n + [False]))
                self.assertEqual(result["reason"], "stopped")
                self.assertEqual(result["status"], "partial" if expected else "not_run")
                self.assertEqual(self.ops, expected)

    def test_after_write_never_retry_if_provider_raises(self):
        self.put.side_effect = OSError("private cell contents")
        result = self.execute()
        self.assertEqual(result["status"], "uncertain")
        self.assertNotIn("private", str(result))
        self.assertEqual(self.put.call_count, 1)
        self.call.assert_not_called()

    def test_save_not_confirmed(self):
        self.call.side_effect = None
        result = self.execute()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["reason"], "save_unconfirmed")
        self.assertFalse(result["saved"])

    def test_writable_saved_flag_alone_does_not_confirm_persistence(self):
        def no_disk_change(obj, name):
            self.ops.append(name)
            obj.Saved = True
        self.call.side_effect = no_disk_change
        result = self.execute()
        self.assertEqual(result["reason"], "save_unconfirmed")
        self.assertEqual(result["status"], "uncertain")
        self.assertFalse(result["verified"] or result["saved"])
        self.assertEqual(self.ops, ["Value2", "Formula", "Save"])

    def test_recheck_after_save(self):
        def save(obj, name):
            self.method(obj, name)
            self.data.Value2 = ((0,),)
        self.call.side_effect = save
        result = self.execute()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual(result["reason"], "value_mismatch")

    def test_do_not_write_sum_when_user_changed_sheet_or_cell(self):
        def write_data(*args):
            self.write(*args)
            self.summary.Value2 = "someone else's entry"
        self.put.side_effect = write_data
        result = self.execute()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["reason"], "not_empty")
        self.assertEqual(self.ops, ["Value2"])

    def test_target_changed_during_operation(self):
        def change(*args):
            self.write(*args)
            self.window.ActiveSheet = Object(Name="Other")
        self.put.side_effect = change
        result = self.execute()
        self.assertEqual(result["reason"], "wrong_sheet")
        self.assertEqual(self.ops, ["Value2"])

    def test_same_sheet_name_but_active_workbook_changed(self):
        def change(*args):
            self.write(*args)
            other = Object(Path=r"C:\test", FullName=r"C:\test\other.xlsx")
            self.window.ActiveSheet = Object(Name="Data", Parent=other)
        self.put.side_effect = change
        result = self.execute()
        self.assertEqual(result["reason"], "wrong_workbook")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(self.ops, ["Value2"])

    def test_never_calculate_replaced_formula(self):
        def change(*args):
            self.write(*args)
            if args[1] == "Formula":
                self.summary.Formula = "=2+3"
                self.summary.Value2 = 0
        self.put.side_effect = change
        result = self.execute()
        self.assertEqual(result["reason"], "formula_mismatch")
        self.assertEqual(self.ops, ["Value2", "Formula"])

    def test_no_sum_if_written_data_contains_a_formula(self):
        def replace(*args):
            self.write(*args)
            self.data.HasFormula = None
        self.put.side_effect = replace
        self.assertEqual(self.execute()["reason"], "unexpected_formula")
        self.assertEqual(self.ops, ["Value2"])

    def test_decimal_sum_reports_observation_and_rejects_material_errors(self):
        for numbers, observed, ok in (
            ((100_000_000_000_000.5, 0, 0), 100_000_000_000_002.5, False),
            ((1e-14, 0, 0), 0, False),
            ((0.1, 0.2, 0), 0.3, True),
        ):
            def write(*args):
                self.write(*args)
                if args[1] == "Formula":
                    self.summary.Value2 = observed
            with self.subTest(numbers=numbers):
                self.ops.clear()
                self.book.Saved = True
                self.summary.Value2 = None
                self.summary.HasFormula = False
                self.put.side_effect = write
                result = self.execute(rows=[[str(i), n] for i, n in enumerate(numbers)])
                self.assertEqual(result["verified"], ok)
                if ok:
                    self.assertEqual(result["total"], observed)
                else:
                    self.assertEqual(result["reason"], "sum_mismatch")
                    self.assertNotIn("Save", self.ops)

    def test_no_save_if_reserved_summary_cells_are_changed(self):
        self.totals.Value2 = (("new edit", 22),)
        result = self.execute()
        self.assertEqual(result["reason"], "summary_row_changed")
        self.assertNotIn("Save", self.ops)

    def test_occupied_target_prevents_a_repeat_even_after_provider_failure(self):
        def interrupted(*args):
            self.write(*args)
            self.area.Value2 = self.data.Value2 + ((None, None),)
            raise OSError("write happened but no receipt")
        self.put.side_effect = interrupted
        self.assertEqual(self.execute(save=False)["status"], "uncertain")
        retry = self.execute(save=False)
        self.assertEqual((retry["status"], retry["reason"]), ("not_run", "not_empty"))
        self.assertEqual(self.ops, ["Value2"])

    def test_bad_cell_or_sum_never_saves(self):
        for obj, name, other in (
            (self.data, "Value2", (("",),)),
            (self.data, "HasFormula", True),
            (self.summary, "Formula", "=1+21"),
            (self.summary, "HasFormula", False),
            (self.summary, "Value2", 23),
        ):
            def damaged(*args):
                self.write(*args)
                if args[1] == "Formula":
                    setattr(obj, name, other)
            with self.subTest(name=name, value=other), patch.object(obj, name, other, create=True):
                self.book.Saved = True
                self.data.HasFormula = False
                self.summary.Value2 = None
                self.summary.HasFormula = False
                self.put.side_effect = damaged
                result = self.execute()
                self.assertEqual(result["status"], "partial")
                self.assertNotIn("Save", self.ops)

    def test_allow_local_sum_recalculation(self):
        def pending(*args):
            self.write(*args)
            if args[1] == "Formula":
                self.summary.Value2 = 0

        def calc(obj, name):
            self.method(obj, name)
            if name == "Calculate":
                self.summary.Value2 = 22
        self.put.side_effect, self.call.side_effect = pending, calc
        self.assertTrue(self.execute()["verified"])
        self.assertEqual(self.ops, ["Value2", "Formula", "Calculate", "Save"])

    def test_no_user_data_to_com_even_for_malformed_requests(self):
        for bad in (dict(rows=[]), dict(rows=[[1], [1, 2]]), dict(headers=["one"]),
                    dict(start="XFD1"), dict(start="A1048576"), dict(start="Other!A1"),
                    dict(workbook="test.xlsx"), dict(workbook=r"Z:\a.xlsm"), dict(workbook=r"\\srv\x\t.xlsx"),
                    dict(save=1), dict(descending=1), dict(sort_by=0), dict(sum_by=True), dict(sort_by=3),
                    dict(formula="=1"), dict(rows=[[{}, 7]]), dict(rows=[["X", True]]),
                    dict(rows=[["X", float("nan")]]), dict(rows=[["X", float("inf")]]),
                    dict(rows=[["X", "7"]]), dict(rows=[["X", 10**16]]), dict(headers=["=x", "Y"]),
                    dict(rows=[["\t=12+8", 7]]), dict(rows=[[" =12+8", 7]]),
                    dict(rows=[["＋1", 7]]), dict(rows=[["@x", 7]]), dict(rows=[["-x", 7]]),
                    dict(rows=[["\0", 7]]), dict(rows=[["x" * 32768, 7]])):
            with self.subTest(keys=list(bad)):
                result = self.execute(**bad)
                self.assertEqual(result["status"], "not_run")
                self.assertNotIn("error_type", result)
                self.bind.assert_not_called()


class Planning(unittest.TestCase):
    def test_enumeration_needs_no_titles_and_never_uses_partial_results(self):
        def enumerate_all(visit, _):
            return all(visit(hwnd, 0) for hwnd in (1, 2, 3, 4, 5))
        api = Object(EnumWindows=enumerate_all, IsWindowVisible=lambda h: h != 2, IsIconic=lambda h: h == 3)
        p = Object(user32=api, window_class=lambda h: "Other" if h == 4 else "XLMAIN",
                   _cloaked=lambda h: h == 5, EnumWindowsProc=lambda fn: fn)
        self.assertEqual(excel._excel_windows(p), [1])
        p.window_class = Mock(side_effect=["XLMAIN", OSError("failed enumeration")])
        with self.assertRaisesRegex(excel._Stop, "enumeration_failed"):
            excel._excel_windows(p)

    def test_save_metadata_refuses_missing_or_indirect_file(self):
        info = Object(st_dev=1, st_ino=2, st_size=3, st_mtime_ns=4, st_mode=stat.S_IFREG,
                      st_nlink=1, st_file_attributes=0)
        with patch.object(excel.os, "stat", return_value=info) as get:
            self.assertEqual(excel._file_version(PATH), (1, 2, 3, 4))
            get.assert_called_once_with(PATH, follow_symlinks=False)
            for field, value in (("st_mode", stat.S_IFDIR), ("st_nlink", 2), ("st_size", 0),
                                 ("st_file_attributes", stat.FILE_ATTRIBUTE_REPARSE_POINT)):
                with patch.object(info, field, value), self.assertRaisesRegex(excel._Stop, "not_plain_file"):
                    excel._file_version(PATH)
            get.side_effect = FileNotFoundError("contents hidden")
            with self.assertRaisesRegex(excel._Stop, "file_unavailable"):
                excel._file_version(PATH)

    def test_pure_description_knows_extent_including_headers_and_total(self):
        t = task() | {"source": "f2:g1001"}
        del t["rows"]
        with patch.object(excel, "_bind") as bind:
            self.assertEqual(excel.describe(t), {"status": "ready", "range": "B3:C1004",
                                                 "rows": 1000, "sum_cell": "C1004", "source": "F2:G1001"})
            self.assertEqual(excel.describe(task()), {"status": "ready", "range": "B3:C7",
                                                      "rows": 3, "sum_cell": "C7"})
            bind.assert_not_called()

    def test_source_must_be_explicit_local_bounded_and_non_overlapping(self):
        t = task()
        del t["rows"]
        bad = ["A1", "AZ:BA", "Other!A1:B3", "E2:F10002", "F4:E2", "A0:B2", "XFD1:XFE3",
               "E1048575:F1048577", "A3:B5", "C6:D8", "A7:B9", "A1:B3", None, 2]
        for source in bad:
            with self.subTest(source=source):
                self.assertEqual(excel.describe(t | {"source": source})["status"], "not_run")
        self.assertEqual(excel.describe(task() | {"source": "E2:F4"})["status"], "not_run")
        self.assertEqual(excel.describe(t)["status"], "not_run")
        del t["start"]
        self.assertEqual(excel.describe(t | {"source": "E2:F4"})["status"], "not_run")

    def test_numeric_ascending_across_az(self):
        p = excel._plan(task() | dict(start="az8", headers=[], descending=False))
        self.assertEqual((p.area, p.data_area, p.formula), ("AZ8:BA11", "AZ8:BA10", "=SUM(BA8:BA10)"))
        self.assertEqual(p.values, (("B", 7), ("C", 7), ("A", 8)))

    def test_1000_rows(self):
        p = excel._plan(task() | dict(rows=[[f"Item-{i}", i] for i in range(1000)]))
        self.assertEqual((p.area, p.total, p.formula), ("B3:C1004", 499500, "=SUM(C4:C1003)"))

    def test_integer_total_must_be_exact_in_excel(self):
        rows = [["A", 900_000_000_000_000]] * 11 + [["B", 1]]
        self.assertEqual(excel.describe(task() | {"rows": rows}),
                         {"status": "not_run", "reason": "inexact_integer_sum"})
        self.assertEqual(excel.describe(task() | {"rows": rows[:-1]})["status"], "ready")

    @unittest.skipUnless(sys.platform == "win32", "SAFEARRAY is Windows-only")
    def test_safearray_shape_and_types_without_opening_excel(self):
        try:
            from comtypes.automation import VARIANT
        except ImportError:
            self.skipTest("requires comtypes")
        arr = excel._matrix((("007", 3, True), ("测试😀", -2.5, None)))
        self.assertEqual(VARIANT(arr).value, (("'007", 3.0, True), ("'测试😀", -2.5, None)))


if __name__ == "__main__":
    unittest.main()
