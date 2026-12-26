"""Opt-in inspection check on one new hidden Excel instance.

python -B benchmarks/excel_info_live.py --run-isolated

No ROT lookup, no attach to existing workbooks, no foreground enumeration.
Only visible-frame checks are simulated. All COM properties, identity, host
policies, redaction and the actual Reader come from the production backend.
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Failed(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Failed(reason)


def excel_pids():
    got = subprocess.check_output([str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"),
                                   "/FI", "IMAGENAME eq EXCEL.EXE", "/NH", "/FO", "CSV"],
                                  timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    records = csv.reader(got.decode("mbcs", "replace").splitlines())
    return [int(r[1]) for r in records if r and r[0].casefold() == "excel.exe"]


def run(home):
    from comtypes.automation import IDispatch
    from comtypes.client import CreateObject

    from benchmarks.excel_live import _created, _pid
    from spacedive import config, excel_info, excel_native as excel, mcp, rules
    from spacedive.sheet import _Com

    require(not excel_pids(), "existing_excel_skip")
    started = time.time_ns() // 100 + 116444736000000000
    app = _Com(CreateObject("Excel.Application", interface=IDispatch), "Application", [0])
    pid = _pid(app.get("Hwnd"))
    require(pid and _created(pid) >= started and excel_pids() == [pid], "not_a_new_process")
    created = _created(pid)
    books = app.get("Workbooks")

    def own():
        return (_created(pid) == created and app.get("Visible") is False and
                _pid(app.get("Hwnd")) == pid and app.get("ProtectedViewWindows").get("Count") == 0)

    require(own() and books.get("Count") == 0, "not_empty_and_hidden")
    book = reader = None
    closed = False
    try:
        excel._put(app, "AutomationSecurity", 3)
        excel._put(app, "EnableEvents", False)
        excel._put(app, "DisplayAlerts", False)
        book = books.get("Add", -4167, kind="Book")
        require(own() and books.get("Count") == 1 and book.get("Path") == "", "fixture_changed")
        window = book.get("Windows").get("Item", 1, kind="Window")
        hwnd = window.get("Hwnd") & 0xffffffff
        sheet = window.get("ActiveSheet", kind="Sheet")
        title, tab = book.get("Name"), sheet.get("Name")
        fake = "synthetic-contents-not-returned"
        excel._put(sheet.get("Range", "B4", kind="Range"), "Value2", fake)
        excel._put(sheet.get("Range", "F8", kind="Range"), "Formula", "=1+2")
        require(book.get("Saved") is False, "fixture_not_changed")
        with patch.object(config, "state_dir", return_value=home):
            reader = mcp.Reader("sdk", lambda: False)
        reader.enter_objects()
        reader.rules = rules.PATH
        require(rules.PATH.is_relative_to(home), "not_isolated")
        rules.PATH.parent.mkdir(exist_ok=True)
        policy = rules.PATH.with_name("access.json")
        policy.write_text('{"clients":{"sdk":{"read_only":true}}}', encoding="ascii")

        def bind(actual):
            require(own() and actual == hwnd and _pid(actual) == pid and books.get("Count") == 1, "lost_ownership")
            # New wrapper for each request with its own COM call budget.
            return _Com(window.p, "Window", [0])

        frame = SimpleNamespace(GetForegroundWindow=lambda: 0, IsWindowEnabled=lambda h: h == hwnd,
                                GetWindow=lambda h, flag: h if h == hwnd and flag == 6 else 0)
        reader.P = SimpleNamespace(user32=frame, process_name=reader.P.process_name, window_pid=reader.P.window_pid,
                                   window_title=reader.P.window_title, window_class=reader.P.window_class)
        with patch.object(excel, "_excel_windows", return_value=[hwnd]), patch.object(excel, "_bind", bind):
            def verify(params, name):
                start = time.perf_counter()
                record = excel_info.inspect(reader, params)
                ms = round((time.perf_counter() - start) * 1000, 2)
                expected = dict(status="verified", verified=True, workbook=name,
                                sheet=tab, used_range="B4:F8", selection="A1")
                require(record == expected, record.get("reason", "bad_" + "_".join(
                    k for k in expected if expected[k] != record.get(k))))
                return ms

            unsaved = verify({}, title)
            require(book.get("Saved") is False and book.get("Path") == "", "reader_saved_workbook")
            require(excel_info.inspect(reader, {"workbook": "no_match"}).get("reason") == "workbook_mismatch",
                    "bad_exact_match")
            path = home / "owned-info.xlsx"
            require(not path.exists() and own() and books.get("Count") == 1, "not_our_file")
            book.p.Invoke(book.p.GetIDsOfNames("SaveAs")[0], str(path), 51, _lcid=1033)
            old = path.stat()
            saved = verify({"workbook": str(path)}, str(path))
            require(book.get("Saved") is True and path.stat().st_mtime_ns == old.st_mtime_ns and
                    path.stat().st_size == old.st_size, "reader_changed_file")
            policy.write_text('{"clients":{"sdk":{"deny_tools":["excel_info"]}}}', encoding="ascii")
            require(excel_info.inspect(reader, {}).get("reason") == "permission_denied", "host_not_enforced")
            policy.write_text("{}", encoding="ascii")
            rules.PATH.write_text('{"closed":["Excel.exe"]}', encoding="ascii")
            require(excel_info.inspect(reader, {}).get("reason") == "permission_denied", "local_not_enforced")
            require(reader._per is None, "uia_started")
        logs = list((home / "logs").glob("*.txt"))
        require(logs and all(t.encode("utf-8") not in f.read_bytes() for f in logs
                             for t in (str(home), path.name, fake, "=1+2", tab)), "metadata_logged")
    finally:
        if reader is not None:
            reader.close()
        if (own() and book is not None and books.get("Count") == 1 and
                excel_info._same(books.get("Item", 1, kind="Book"), book)):
            book.p.Invoke(book.p.GetIDsOfNames("Close")[0], False, _lcid=1033)
        if own() and books.get("Count") == 0:
            excel._call(app, "Quit")
            closed = True
    require(closed, "quit_failed")
    return pid, {"ok": True, "mode": "hidden_owned_excel_info", "unsaved_ms": unsaved, "saved_ms": saved,
                 "frame_stub": True, "selection_verified": True, "exact_match": True, "revocation": True,
                 "file_unchanged": True, "metadata_not_logged": True, "uia_started": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-isolated", action="store_true")
    if not parser.parse_args().run_isolated or sys.platform != "win32":
        parser.error("Windows and --run-isolated are required")
    sys.coinit_flags = 0  # Same MTA as the MCP worker thread.
    try:
        with tempfile.TemporaryDirectory(prefix="sd-excel-info-") as scratch:
            home = Path(scratch).resolve()
            with patch.dict(os.environ, LOCALAPPDATA=str(home), SPACEDIVE_LOGBOOK=str(home / "logs"),
                            SPACEDIVE_RUNTIME_CLIENT="sdk"):
                pid, result = run(home)
            gc.collect()
            deadline = time.monotonic() + 30
            while pid in excel_pids():
                require(time.monotonic() < deadline, "quit_not_confirmed")
                time.sleep(.5)
            result["process_exited"] = True
    except Exception as exc:
        result = {"ok": False, "reason": str(exc) if isinstance(exc, Failed) else type(exc).__name__}
    print(json.dumps(result, allow_nan=False))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
