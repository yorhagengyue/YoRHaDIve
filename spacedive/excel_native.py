"""One batch into unused cells of an explicitly named, already open Excel sheet.

The caller owns authorization, cancellation and the workbook lock. Every write
re-checks its guard. Nothing here opens, selects, activates or closes a workbook.
No caller-supplied formula, macro, arbitrary COM method or Save As is accepted.
After a write has started, never fall back to typing or repeat the operation.

With source, approval is for a rectangular address, not a historical snapshot.
The values at execution may differ from the ones seen in an earlier session.
Read them locally after authorization. Recheck before writing and saving.
"""
from __future__ import annotations

import math
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from typing import Callable

from .targets import cell_at, place

_FIELDS = {"workbook", "sheet", "start", "rows", "source", "headers", "sort_by", "descending", "sum_by", "save"}
_CELL = r"[A-Za-z]{1,3}[1-9][0-9]{0,6}"
_MAX_CELLS = 100_000
_MAX_TEXT = 4_000_000


class _Stop(Exception):
    """Only fixed codes, never the content of cells or error messages from Excel."""


def _require(ok, reason: str) -> None:
    if not ok:
        raise _Stop(reason)


def _number(v) -> bool:
    return type(v) in (int, float) and abs(v) < 10**15 and math.isfinite(v)


def _literal(v):
    if v is None or type(v) is bool or _number(v):
        return v
    _require(type(v) is str and len(v) <= 32767, "unsupported_value")
    if not v:
        return None
    _require(not any(c in v for c in ("\0", "\r", "\n", "\t")), "unsupported_text")
    _require(len(v.encode("utf-16-le", "surrogatepass")) <= 65532 and
             not re.search(r"[\ud800-\udfff]", v), "unsupported_text")
    leading = unicodedata.normalize("NFKC", v).lstrip()
    _require(not leading.startswith(("=", "+", "-", "@", "'")), "formula_input")
    return v


@dataclass(frozen=True)
class _Plan:
    workbook: str
    sheet: str
    area: str
    data_area: str
    values: tuple[tuple, ...]
    count: int
    width: int
    save: bool
    order: int | None
    descending: bool
    add: int | None
    source: str = ""
    sum_cell: str = ""
    formula: str = ""
    total: float | None = None


def _identity(task: dict) -> tuple[str, str]:
    _require(type(task) is dict, "invalid_task")
    book, sheet = task.get("workbook"), task.get("sheet")
    _require(type(book) is str and 0 < len(book) <= 1024 and
             not re.search(r'[\x00-\x1f<>"|?*\ud800-\udfff]', book), "invalid_workbook")
    _require(type(sheet) is str and 0 < len(sheet) <= 31 and
             not re.search(r"[\x00-\x1f:\\/*?\[\]\ud800-\udfff]", sheet), "invalid_sheet")
    path = PureWindowsPath(book)
    if path.is_absolute():
        _require(re.fullmatch("[A-Za-z]:", path.drive) and path.suffix.lower() == ".xlsx"
                 and ".." not in path.parts and ":" not in book[2:], "invalid_workbook")
    else:
        _require(path.name == book and not task.get("save") and ":" not in book, "need_local_path")
    return book, sheet


def _with_rows(plan: _Plan, rows) -> _Plan:
    data = [tuple(_literal(v) for v in row) for row in rows]
    _require(sum(len(v) for row in (*plan.values, *data) for v in row if type(v) is str) <= _MAX_TEXT, "too_much_text")
    for col in (plan.order, plan.add):
        if col is not None:
            _require(all(_number(row[col - 1]) for row in data), "not_numeric")
    if plan.order is not None:
        data.sort(key=lambda row: row[plan.order - 1], reverse=plan.descending)
    total = None
    if plan.add is not None:
        numbers = [row[plan.add - 1] for row in data]
        total = math.fsum(numbers)
        if abs(total) >= 2**53 and all(int(v) == v for v in numbers):
            # An odd integer just beyond 2**53 can round to 2**53 in Excel
            # and fsum alike. Cross-check against unbounded integer arithmetic.
            _require(sum(map(int, numbers)) == total, "inexact_integer_sum")
    return replace(plan, values=plan.values + tuple(data), total=total)


def _plan(task: dict) -> _Plan:
    book, sheet = _identity(task)
    _require(task.keys() <= _FIELDS and ("rows" in task) != ("source" in task), "invalid_task")
    start = task.get("start", "" if "source" in task else "A1")
    _require(type(start) is str and re.fullmatch(_CELL, start), "invalid_start")
    start = start.upper()
    top, left = place(start)
    save, desc = task.get("save", False), task.get("descending", False)
    _require(type(save) is bool and type(desc) is bool, "invalid_option")

    rows, headers = task.get("rows"), task.get("headers", [])
    source = ""
    if "source" in task:
        source = task["source"]
        _require(type(source) is str and re.fullmatch(f"{_CELL}:{_CELL}", source), "invalid_source")
        source = source.upper()
        (r1, c1), (r2, c2) = map(place, source.split(":"))
        _require(r1 <= r2 <= 1048576 and c1 <= c2 <= 16384, "invalid_source")
        count, width = r2 - r1 + 1, c2 - c1 + 1
    else:
        _require(type(rows) is list and 1 <= len(rows) <= 10000 and type(rows[0]) is list, "invalid_rows")
        count, width = len(rows), len(rows[0])
        _require(all(type(row) is list and len(row) == width for row in rows), "invalid_shape")
    _require(count <= 10000 and 0 < width * count <= _MAX_CELLS, "invalid_shape")
    _require(type(headers) is list and (not headers or (len(headers) == width and
             all(type(h) is str and h for h in headers))), "invalid_headers")
    head = (tuple(_literal(h) for h in headers),) if headers else ()
    _require(sum(map(len, headers)) <= _MAX_TEXT, "too_much_text")
    order, add = task.get("sort_by"), task.get("sum_by")
    for col in (order, add):
        if col is not None:
            _require(type(col) is int and 1 <= col <= width, "invalid_column")
    _require(not desc or order is not None, "missing_sort_column")
    bottom, right = top + count + len(head) - 1, left + width - 1
    end = bottom + int(add is not None)
    _require(end <= 1048576 and right <= 16384, "out_of_sheet")
    if source:
        _require(r2 < top or end < r1 or c2 < left or right < c1, "overlapping_source")
    area = f"{start}:{cell_at(end, right)}"
    block = f"{start}:{cell_at(bottom, right)}"
    cell, formula = "", ""
    if add is not None:
        col = left + add - 1
        cell = cell_at(end, col)
        formula = f"=SUM({cell_at(top + len(head), col)}:{cell_at(bottom, col)})"
    plan = _Plan(book, sheet, area, block, head, count, width, save, order, desc, add, source, cell, formula)
    return plan if source else _with_rows(plan, rows)


def describe(task: dict) -> dict:
    """Validate shape and compute the full destination without inspecting Excel.

    source excludes any header. sort_by and sum_by count from 1 relative to
    that rectangle. Its contents are read at execution only.
    """
    try:
        plan = _plan(task)
    except _Stop as e:
        return {"status": "not_run", "reason": str(e)}
    result = {"status": "ready", "range": plan.area, "rows": plan.count}
    if plan.source:
        result["source"] = plan.source
    if plan.sum_cell:
        result["sum_cell"] = plan.sum_cell
    return result


def _matrix(values):
    """2-D SAFEARRAY(VARIANT) in column-major order, with no NumPy dependency.

    comtypes marshals nested lists as an array of arrays, which Excel cannot
    assign to a rectangle. The single owning VARIANT releases all BSTRs.
    """
    import ctypes
    from comtypes import _safearray as sa
    from comtypes.automation import VARIANT, VT_ARRAY, VT_BSTR, VT_VARIANT, _SysAllocStringLen

    rows, cols = len(values), len(values[0])
    bounds = (sa.SAFEARRAYBOUND * 2)(sa.SAFEARRAYBOUND(rows, 1), sa.SAFEARRAYBOUND(cols, 1))
    owned = VARIANT()
    array = sa.SafeArrayCreate(VT_VARIANT, 2, bounds)
    if not array:
        raise MemoryError()
    owned._.c_void_p = ctypes.cast(array, ctypes.c_void_p).value
    owned.vt = VT_ARRAY | VT_VARIANT
    ptr = ctypes.POINTER(VARIANT)()
    sa.SafeArrayAccessData(array, ctypes.byref(ptr))
    try:
        for i, row in enumerate(values):
            for j, value in enumerate(row):
                arg = ptr[j * rows + i]
                if type(value) is str:
                    # Excel's quote prefix prevents date/number coercion. BSTR
                    # lengths count UTF-16 code units, including surrogate pairs.
                    literal = "'" + value
                    arg._.c_void_p = _SysAllocStringLen(literal, len(literal.encode("utf-16-le")) // 2)
                    if not arg._.c_void_p:
                        raise MemoryError()
                    arg.vt = VT_BSTR
                elif value is not None:          # untouched cells are VT_EMPTY
                    arg.value = value if type(value) is bool else float(value)
    finally:
        sa.SafeArrayUnaccessData(array)
    return owned


def _put(obj, name: str, value) -> None:
    from comtypes.automation import DISPATCH_PROPERTYPUT

    obj.p.Invoke(obj.p.GetIDsOfNames(name)[0], value, _invkind=DISPATCH_PROPERTYPUT, _lcid=1033)


def _call(obj, name: str) -> None:
    obj.p.Invoke(obj.p.GetIDsOfNames(name)[0], _lcid=1033)


def _bind(hwnd: int):
    if sys.platform != "win32":
        raise _Stop("windows_only")
    from . import perception, sheet

    pid = perception.window_pid(hwnd)
    _require(pid and perception.window_class(hwnd) == "XLMAIN"
             and perception.user32.IsWindowVisible(hwnd) and not perception.user32.IsIconic(hwnd)
             and not perception._cloaked(hwnd)
             and perception.process_name(pid).lower() == "excel.exe", "not_excel")
    window = sheet._window(hwnd)
    _require(window is not None and perception.window_pid(hwnd) == pid, "unavailable")
    return window


def _windows() -> list[int]:
    if sys.platform != "win32":
        return []
    from . import perception

    return _excel_windows(perception)


def _excel_windows(p) -> list[int]:
    # Alt+Tab listings omit titleless windows and windows whose process name
    # couldn't be read. Neither omission proves that a target is unique.
    # Only _bind verifies process identity and obtains Excel's object.
    found = []

    @p.EnumWindowsProc
    def visit(hwnd, _):
        try:
            if (p.window_class(hwnd) == "XLMAIN" and p.user32.IsWindowVisible(hwnd)
                    and not p.user32.IsIconic(hwnd) and not p._cloaked(hwnd)):
                found.append(hwnd)
            return True
        except Exception:
            # Exceptions escaping a ctypes callback do not propagate normally.
            return False

    _require(p.user32.EnumWindows(visit, 0), "enumeration_failed")
    return found


def _named(book, expected: str) -> bool:
    target = PureWindowsPath(expected)
    path = book.get("Path")
    if not isinstance(path, str):
        return False
    if path:
        return target.is_absolute() and PureWindowsPath(book.get("FullName")) == target
    return not target.is_absolute() and book.get("Name") == expected


def resolve(task: dict) -> int | None:
    """Only one visible window currently showing exactly this workbook and sheet.

    Call only after the user has permitted inspection of Excel. If even one
    candidate is inaccessible, we cannot establish uniqueness.
    """
    try:
        name, tab = _identity(task)
        found = None
        for hwnd in _windows():
            win = _bind(hwnd)
            if win.get("Hwnd") & 0xffffffff != hwnd:
                return None
            sheet = win.get("ActiveSheet", kind="Sheet")
            if sheet.get("Name") == tab and _named(sheet.get("Parent", kind="Book"), name):
                if found is not None:
                    return None
                found = hwnd
        return found
    except Exception:
        return None


def _fixed_drive(path: str) -> bool:
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(PureWindowsPath(path).anchor) == 3


def _file_version(path: str) -> tuple[int, ...]:
    """Save applies to the whole workbook. Stop if its file changed under us."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except OSError:
        raise _Stop("file_unavailable") from None
    _require(stat.S_ISREG(info.st_mode) and info.st_size > 0 and info.st_nlink == 1 and
             not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), "not_plain_file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _check_window(window, hwnd: int, book, sheet, plan: _Plan) -> None:
    _require(window.get("Hwnd") & 0xffffffff == hwnd, "wrong_window")
    active = window.get("ActiveSheet", kind="Sheet")
    _require(sheet.get("Name") == plan.sheet and active.get("Name") == plan.sheet, "wrong_sheet")
    _require(window.get("SelectedSheets").get("Count") == 1, "grouped_sheets")
    _require(_named(book, plan.workbook) and _named(active.get("Parent", kind="Book"), plan.workbook),
             "wrong_workbook")
    if plan.save or PureWindowsPath(plan.workbook).is_absolute():
        _require(_fixed_drive(plan.workbook) and book.get("AutoSaveOn") is False, "remote_or_autosave")
        # Excel can open a file whose actual format differs from its extension.
        _require(book.get("FileFormat") in (51, 61), "unsupported_file_format")  # Open XML or Strict .xlsx
    _require(book.get("ReadOnly") is False and book.get("HasVBProject") is False
             and book.get("MultiUserEditing") is False, "unsupported_workbook")
    # Excel 4 macro sheets are independent of the VBA project.
    _require(book.get("Excel4MacroSheets").get("Count") == 0 and
             book.get("Excel4IntlMacroSheets").get("Count") == 0, "macro_sheets")
    _require(sheet.get("Type") == -4167 and sheet.get("ProtectContents") is False
             and sheet.get("ListObjects").get("Count") == 0 and sheet.get("AutoFilterMode") is False,
             "unsupported_sheet")


def _grid(area) -> tuple:
    value = area.get("Value2")
    return value if type(value) is tuple else ((value,),)


def _exact(area, address: str) -> None:
    seen = area.get("Address", False, False)
    _require(seen == address or f"{seen}:{seen}" == address, "unexpected_range")


def _plain(area) -> None:
    _require(area.get("MergeCells") is False and area.get("HasFormula") is False, "not_plain")
    _require(area.get("EntireRow", kind="Range").get("Hidden") is False and
             area.get("EntireColumn", kind="Range").get("Hidden") is False, "hidden_cells")


def _empty(area, height: int, width: int) -> None:
    _plain(area)
    grid = _grid(area)
    _require(len(grid) == height and all(len(row) == width for row in grid), "unexpected_size")
    _require(all(v is None for row in grid for v in row), "not_empty")


def _source(area, plan: _Plan) -> tuple:
    _exact(area, plan.source)
    _plain(area)
    values = _grid(area)
    _require(len(values) == plan.count and all(len(row) == plan.width for row in values), "unexpected_size")
    _require(all((_number(v) or (type(v) is str and v)) for row in values for v in row), "unsupported_source")
    return values


def _generated_sum(summary, plan: _Plan) -> None:
    _exact(summary, plan.sum_cell)
    _require(summary.get("HasFormula") is True and summary.get("Formula") == plan.formula, "formula_mismatch")


def _verify(data, summary, totals, plan: _Plan) -> float | int | None:
    _exact(data, plan.data_area)
    _require(data.get("HasFormula") is False, "unexpected_formula")
    seen = _grid(data)
    # bool is an int subclass. Turning a Boolean into 0/1 is data loss.
    _require(seen == plan.values and all((type(a) is bool) == (type(b) is bool)
             for src, dst in zip(plan.values, seen) for a, b in zip(src, dst)), "value_mismatch")
    if summary is not None:
        _generated_sum(summary, plan)
        total = summary.get("Value2")
        # A relative tolerance alone can silently admit whole units of error
        # on a large decimal sum. Allow only a few rounding steps, capped at
        # one billionth, and no slack for integers or a value rounded to zero.
        _require(type(total) in (int, float) and (total == plan.total or
                 (not plan.total.is_integer() and total != 0 and
                  abs(total - plan.total) <= min(4 * math.ulp(plan.total), 1e-9))), "sum_mismatch")
        if totals is not None:
            expected = (None,) * (plan.add - 1) + (total,) + (None,) * (plan.width - plan.add)
            _require(_grid(totals) == (expected,), "summary_row_changed")
        return total
    return None


def run(hwnd: int, task: dict, *, guard: Callable[[], bool]) -> dict:
    """Execute in the specified Excel window on a COM-initialized thread.

    guard() must check authorization, cancellation and exclusive ownership.
    Only not_run means no mutation was attempted. A saved result reports
    Excel's confirmation plus a changed file version. Benchmarks check the
    persisted file's cells independently. This adapter never opens the file.
    Excel does not provide an atomic check/write transaction or undo for this
    operation. Do not edit the workbook concurrently, especially during Save.
    """
    return _run(hwnd, task, guard, _bind)


def _run(hwnd, task, guard, bind) -> dict:
    result = {"status": "not_run", "verified": False, "saved": False}

    def allowed():
        _require(guard() is True, "stopped")

    try:
        _require(type(hwnd) is int and 0 < hwnd <= 0xffffffff, "invalid_window")
        plan = _plan(task)
        result.update(range=plan.area, rows=plan.count)
        allowed()
        window = bind(hwnd)
        sheet = window.get("ActiveSheet", kind="Sheet")
        book = sheet.get("Parent", kind="Book")

        def current():
            _check_window(window, hwnd, book, sheet, plan)

        current()
        if plan.save:
            _require(book.get("Saved") is True, "unsaved_changes")
            version = _file_version(plan.workbook)
        if plan.source:
            allowed()
            source = sheet.get("Range", plan.source, kind="Range")
            original = _source(source, plan)
            plan = _with_rows(plan, original)

        def unchanged():
            if plan.source:
                _require(_source(source, plan) == original, "source_changed")

        area = sheet.get("Range", plan.area, kind="Range")
        data = sheet.get("Range", plan.data_area, kind="Range")
        summary = sheet.get("Range", plan.sum_cell, kind="Range") if plan.sum_cell else None
        totals = None
        if summary is not None and plan.width > 1:
            row = place(plan.sum_cell)[0]
            left = place(plan.area.split(":")[0])[1]
            totals = sheet.get("Range", f"{cell_at(row, left)}:{cell_at(row, left + plan.width - 1)}", kind="Range")
        matrix = _matrix(plan.values)
        current()
        _exact(area, plan.area)
        _exact(data, plan.data_area)
        if summary is not None:
            _exact(summary, plan.sum_cell)
        unchanged()
        _empty(area, len(plan.values) + int(summary is not None), plan.width)
        if plan.save:
            _require(book.get("Saved") is True, "unsaved_changes")
            _require(_file_version(plan.workbook) == version, "file_changed")
        allowed()
        result["status"] = "uncertain"
        _put(data, "Value2", matrix)
        result["status"] = "partial"
        if summary is not None:
            current()
            _exact(summary, plan.sum_cell)
            _empty(summary, 1, 1)
            _require(data.get("HasFormula") is False, "unexpected_formula")
            allowed()
            _put(summary, "Formula", plan.formula)
            if summary.get("Value2") != plan.total:
                current()
                # An event or concurrent edit may have replaced our formula.
                _generated_sum(summary, plan)
                _require(data.get("HasFormula") is False, "unexpected_formula")
                allowed()
                _call(summary, "Calculate")
        current()
        unchanged()
        observed = _verify(data, summary, totals, plan)
        if plan.save:
            _require(_file_version(plan.workbook) == version, "file_changed")
            allowed()
            result["status"] = "uncertain"
            _call(book, "Save")
            current()
            unchanged()
            observed = _verify(data, summary, totals, plan)
            # Workbook.Saved is writable even when the file did not change.
            _require(book.get("Saved") is True and _file_version(plan.workbook) != version, "save_unconfirmed")
            result["saved"] = True
        result.update(status="verified", verified=True)
        if plan.sum_cell:
            result.update(sum_cell=plan.sum_cell, total=observed)
    except _Stop as e:
        result["reason"] = str(e)
    except Exception as e:
        # The provider may include workbook names and private values in errors.
        result.update(reason="provider_error", error_type=type(e).__name__)
    return result
