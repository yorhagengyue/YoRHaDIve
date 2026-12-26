"""Metadata of one open Excel window, on the MCP reader's COM thread.

No sheet contents, title-based search, actions, activation, file opens or
fallback to the active application. The workbook hint is only an assertion.
"""
from __future__ import annotations

import ctypes
import re
import unicodedata
from pathlib import PureWindowsPath

from . import excel_native as excel, logbook, rules
from .targets import place

PROGRAM = "excel.exe"
_CELL = r"[A-Z]{1,3}[1-9][0-9]{0,6}"


class _Refusal(Exception):
    pass


def _require(ok, why: str):
    if not ok:
        raise _Refusal(why)


def _plain(value):
    return (type(value) is str and value.strip() and
            not any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value))


def _valid(book, tab="Sheet"):
    if not _plain(book) or not _plain(tab):
        return False
    try:
        excel._identity({"workbook": book, "sheet": tab})
    except excel._Stop:
        return False
    return str(PureWindowsPath(book)) == book


def _policy(reader):
    _require(not reader.unwanted() and not getattr(reader, "halted", False), "stopped")
    _require(rules.host_allowed("excel_info", PROGRAM, writing=False) and
             not reader._shut_off() and not reader._shut(PROGRAM), "permission_denied")
    _require(not reader._consent(reader.P.user32.GetForegroundWindow() or 0), "system_prompt")


def _target(reader):
    _policy(reader)
    p = reader.P
    found = excel._excel_windows(p)
    _require(len(found) == 1, "need_one_excel_window")
    hwnd = found[0]
    pid = p.window_pid(hwnd)
    _require(pid and reader._about(hwnd) == PROGRAM and not reader._consent(hwnd) and
             p.user32.IsWindowEnabled(hwnd) and p.user32.GetWindow(hwnd, 6) in (None, 0, hwnd),
             "window_unavailable")
    return hwnd, pid


def _same(first, second):
    from comtypes import IUnknown

    a = first.p.QueryInterface(IUnknown)
    b = second.p.QueryInterface(IUnknown)
    return ctypes.cast(a, ctypes.c_void_p).value == ctypes.cast(b, ctypes.c_void_p).value


def _is_range(obj):
    from comtypes import GUID, IUnknown

    # Window.Selection can be a chart or shape. Never dispatch Range members
    # on those objects or substitute the previously selected RangeSelection.
    return bool(obj.p.QueryInterface(IUnknown, GUID("{00020846-0000-0000-C000-000000000046}")))


def _address(area):
    address = area.get("Address", False, False)
    if type(address) is not str or not re.fullmatch(f"{_CELL}(?::{_CELL})?", address):
        return None
    cells = address.split(":")
    top, left = place(cells[0])
    bottom, right = place(cells[-1])
    return address if top <= bottom <= 1048576 and left <= right <= 16384 else None


def _selection(window, sheet):
    try:
        area = window.get("Selection", kind="Range")
        if (area is not None and _is_range(area) and area.get("Areas").get("Count") == 1
                and _same(area.get("Parent", kind="Sheet"), sheet)):
            return _address(area)
    except Exception:
        # Unavailable, non-Range or unsupported selections are not reliable.
        pass
    return None


def _metadata(reader, hwnd, expected):
    window = excel._bind(hwnd)
    _require(window.get("Hwnd") & 0xffffffff == hwnd, "window_changed")
    _require(window.get("SelectedSheets").get("Count") == 1, "grouped_sheets")
    app = window.get("Application", kind="Application")
    _require(app.get("ProtectedViewWindows").get("Count") == 0 and app.get("Ready") is True, "excel_not_idle")
    sheet = window.get("ActiveSheet", kind="Sheet")
    _require(sheet.get("Type") == -4167 and sheet.get("Visible") == -1, "unsupported_sheet")
    book = sheet.get("Parent", kind="Book")
    path = book.get("Path")
    _require(type(path) is str, "unsupported_workbook")
    name = book.get("FullName" if path else "Name")
    _require(_valid(name) and PureWindowsPath(name).is_absolute() == bool(path), "unsupported_workbook")
    _require(expected is None or expected == name, "workbook_mismatch")
    if path:
        _require(PureWindowsPath(name).parent == PureWindowsPath(path) and excel._fixed_drive(name)
                 and book.get("FileFormat") in (51, 61) and book.get("AutoSaveOn") is False,
                 "need_local_xlsx")
    _require(book.get("HasVBProject") is False and book.get("MultiUserEditing") is False and
             book.get("Excel4MacroSheets").get("Count") == 0 and
             book.get("Excel4IntlMacroSheets").get("Count") == 0, "unsupported_workbook")
    tab = sheet.get("Name")
    _require(_valid(name, tab) and all(reader.leave_out(logbook.clean(s)) == s for s in (name, tab)),
             "sensitive_or_invalid_name")
    _policy(reader)
    used = _address(sheet.get("UsedRange", kind="Range"))
    _require(used, "unavailable_used_range")
    record = dict(workbook=name, sheet=tab, used_range=used)
    selected = _selection(window, sheet)
    if selected:
        record["selection"] = selected
    return book, sheet, record


def inspect(reader, args: dict) -> dict:
    """Only return a stable observation. No partial results on refusal."""
    try:
        _require(type(args) is dict and not args.keys() - {"workbook"} and
                 ("workbook" not in args or _valid(args["workbook"])), "invalid_arguments")
        expected = args.get("workbook")
        target = _target(reader)
        book, sheet, record = _metadata(reader, target[0], expected)
        _require(_target(reader) == target, "window_changed")
        again, tab, check = _metadata(reader, target[0], expected)
        _require(_same(book, again) and _same(sheet, tab) and check == record, "observation_changed")
        _require(_target(reader) == target, "window_changed")
        # A local audit entry never contains a workbook, worksheet, path or address.
        reader.book.read("Excel", PROGRAM, False)
        _policy(reader)
        return dict(status="verified", verified=True, **record)
    except _Refusal as exc:
        reason = str(exc)
    except Exception:
        # COM exceptions may contain filenames or user data.
        reason = "excel_unavailable"
    return dict(status="not_run", verified=False, reason=reason)
