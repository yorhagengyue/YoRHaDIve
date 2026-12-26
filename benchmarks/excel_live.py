"""Opt-in Windows integration check, only on a dedicated Excel installation.

python benchmarks/excel_live.py --run-isolated
python benchmarks/excel_live.py --run-isolated --source

Create a new, hidden Excel process and one temporary .xlsx. Never attach to a
running Excel instance. Machine-readable output reports native execution time
separately from creating Excel and checking the saved file. This does not test
agent tool selection, discovery of visible windows or end-to-end agent latency.
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import json
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.excel_case import check_saved, make_task  # noqa: E402
from spacedive import excel_native  # noqa: E402


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def _created(pid: int) -> int:
    api = ctypes.windll.kernel32
    api.OpenProcess.restype = wintypes.HANDLE
    handle = api.OpenProcess(0x1000, False, pid)
    if not handle:
        raise RuntimeError("Unable to identify the new Excel process")
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not api.GetProcessTimes(wintypes.HANDLE(handle), *map(ctypes.byref, times)):
            raise RuntimeError("Unable to establish the Excel process creation time")
        return times[0].value
    finally:
        api.CloseHandle(wintypes.HANDLE(handle))


def _run(path: Path, count: int, seed: int, source: bool = False) -> dict:
    from comtypes.automation import IDispatch
    from comtypes.client import CreateObject

    from spacedive.sheet import _Com

    # FILETIME epoch in 100ns ticks. Never change even a setting on an Excel
    # instance that was present before we requested one.
    started = time.time_ns() // 100 + 116444736000000000
    app = _Com(CreateObject("Excel.Application", interface=IDispatch), "Application", [0])
    pid = _pid(app.get("Hwnd"))
    if not pid or _created(pid) < started or app.get("Visible") is not False:
        raise RuntimeError("No dedicated hidden Excel instance. Nothing was changed.")
    books = app.get("Workbooks")
    if books.get("Count") != 0:
        raise RuntimeError("The instance is not empty. Nothing was changed.")
    book = None

    def ours():
        return _pid(app.get("Hwnd")) == pid and app.get("Visible") is False

    try:
        excel_native._put(app, "AutomationSecurity", 3)  # msoAutomationSecurityForceDisable
        excel_native._put(app, "EnableEvents", False)
        excel_native._put(app, "DisplayAlerts", False)
        book = books.get("Add", -4167, kind="Book")      # xlWBATWorksheet
        if not ours() or books.get("Count") != 1 or path.exists():
            raise RuntimeError("Lost the isolated fixture")
        window = book.get("Windows").get("Item", 1, kind="Window")
        sheet = window.get("ActiveSheet", kind="Sheet")
        task = make_task(str(path), sheet=sheet.get("Name"), count=count, seed=seed, save=True)
        data = copy.deepcopy(task)
        if source:
            data["source"] = f"F2:I{count + 1}"
            fixture = sheet.get("Range", data["source"], kind="Range")
            original = tuple(map(tuple, data.pop("rows")))
            excel_native._put(fixture, "Value2", excel_native._matrix(original))
        book.p.Invoke(book.p.GetIDsOfNames("SaveAs")[0], str(path), 51, _lcid=1033)
        hwnd = window.get("Hwnd") & 0xffffffff

        def guard():
            return _pid(hwnd) == pid and ours() and books.get("Count") == 1

        # The normal resolver intentionally only exposes visible Excel sheets.
        # Pass this hidden workbook's Window directly. All target, emptiness,
        # write, formula, save and readback checks are identical to run().
        focus = ctypes.windll.user32.GetForegroundWindow()
        before = time.perf_counter()
        result = excel_native._run(hwnd, data, guard, lambda _: window)
        duration = time.perf_counter() - before
        same = focus == ctypes.windll.user32.GetForegroundWindow()
        unchanged = not source or fixture.get("Value2") == original
    finally:
        if ours() and book is not None and books.get("Count") == 1:
            book.p.Invoke(book.p.GetIDsOfNames("Close")[0], False, _lcid=1033)
        if ours() and books.get("Count") == 0:
            excel_native._call(app, "Quit")

    errors = check_saved(task, path)
    if not unchanged:
        errors.append("Input range changed")
    return {"mode": "hidden_owned_excel", "input": "source" if source else "rows",
            "execution_ms": round(duration * 1000, 2),
            "foreground_same_at_end": same, "result": result, "file_errors": errors,
            "ok": result.get("status") == "verified" and result.get("saved") is True and not errors}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-isolated", action="store_true", help="create a new hidden Excel instance")
    parser.add_argument("--source", action="store_true", help="read synthetic input from a second area of this sheet")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if not args.run_isolated:
        parser.error("--run-isolated is required to launch a new Excel process")
    if sys.platform != "win32" or not 1 <= args.rows <= 10000:
        parser.error("Windows and 1 to 10000 rows required")
    try:
        with tempfile.TemporaryDirectory(prefix="spacedive-excel-") as folder:
            report = _run(Path(folder).resolve() / "fixture.xlsx", args.rows, args.seed, args.source)
    except Exception as exc:
        # Do not echo local paths or provider text in reports.
        report = {"ok": False, "error": type(exc).__name__}
        if type(exc) is RuntimeError:
            report["error"] = str(exc)
        if hasattr(exc, "hresult"):
            report["hresult"] = hex(exc.hresult & 0xffffffff)
    print(json.dumps(report, ensure_ascii=True, allow_nan=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
