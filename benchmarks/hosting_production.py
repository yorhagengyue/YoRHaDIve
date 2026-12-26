"""One Excel task through the full release catalog and the packaged prefer skill.

Run from a trusted, extracted Windows release containing the benchmark sources.
Use system Python with pywin32, psutil, openpyxl. --python is the matching product
venv. --offline sends one synthetic MCP request without login or model usage.
--run uses one billable client turn. Claude runs over trusted SSH with only this
test gate's execute entry preauthorized. Codex stops on any approval request.
The 14 tools and their schema are unchanged. The gate admits one exact request
and a second process independently verifies it on a private Win32 desktop.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hosting import process, receive, source_digest
from hosting_fixture import COUNT, SEED, canonical
from hosting_isolation import ROOT, Unavailable, require
from hosting_production_gate import (CORE, INTENT, REQUEST, catalog_hash, checked_result, equal, notice, sha)
from excel_case import check_saved, make_task


def launcher(args):
    mode = "--offline" if args.offline else "--run"
    if args.peer or args.directory:
        require(args.host == "claude" and args.peer and args.directory and
                re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.peer) and
                re.fullmatch(r"[a-zA-Z]:/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+", args.directory), "invalid_relay")
        return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
                "-o", "ClearAllForwardings=yes", args.peer, "python -B -I -X utf8 " + args.directory
                + "/hosting_production_client.py --host claude " + mode]
    return [sys.executable, "-B", "-I", "-X", "utf8", str(HERE / "hosting_production_client.py"),
            "--host", args.host, mode]


def execute_once(packet, report, table, handoff):
    require(not report["invocations"], "replay")
    require(equal(packet, {"invocation": REQUEST, "catalog": report["catalog_sha256"],
                           "core": report["core_sha256"], "source": report["source_sha256"],
                           "skill": report["skill_sha256"]}), "different_invocation")
    require(equal({**table, "workbook": INTENT["table"]["workbook"]}, INTENT["table"]), "table_changed")
    report["invocations"] = 1
    # Only the model's logical workbook address changes. No row injection,
    # approval bit, request editing, additional tool, or dynamically chosen path.
    model = packet["invocation"]
    supplied = model["arguments"]
    mapped = {**supplied["table"], "workbook": table["workbook"]}
    bound = {**model, "arguments": {**supplied, "table": mapped}}
    report["path_binding"] = "synthetic_alias_to_one_verified_temporary_xlsx"
    return handoff(bound)


def run_client(args, report, table, handoff):
    command = launcher(args)
    started = time.perf_counter()
    opts = dict(stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 175
    with process(command, opts) as wire:
        while True:
            msg = receive(wire, deadline)
            if "invocation" in msg:
                reply = notice()
                try:
                    reply = execute_once(msg, report, table, handoff)
                    require(checked_result(reply), "unchecked_reply")
                finally:
                    wire.proc.stdin.write((canonical(reply if checked_result(reply) else notice()) + "\n").encode("ascii"))
                    wire.proc.stdin.flush()
            elif set(msg) == {"summary"}:
                client = msg["summary"]
                require(client.get("host") == args.host and client.get("offline") is args.offline, "wrong_client")
                report["client"] = client
                report["client_wall_ms"] = round((time.perf_counter() - started) * 1000, 2)
                return
            else:
                raise Unavailable("unexpected_message")


def inside(args, report):
    import excel_desktop as isolated
    from openpyxl import Workbook
    from repeated import _session
    isolated.private(args.private)
    sys.path.append(str(args.python.parent.parent / "Lib/site-packages"))
    sys.path.insert(0, str(ROOT))
    from spacedive import connect, excel_native as excel, perception
    require(Path(excel.__file__).resolve() == ROOT / "spacedive/excel_native.py", "wrong_release")
    perception.ensure_dpi_aware()
    folder = Path.cwd()
    report.update(core_sha256=sha(CORE.read_bytes()), source_sha256=source_digest(ROOT),
                  skill_sha256=sha(connect._skill()), invocations=0, rust_business_calls=0)
    xlsx, template = folder / "owned.xlsx", folder / "Template.xltx"
    task = make_task(str(xlsx), "Fixture", COUNT, SEED, save=True)
    source = tuple(map(tuple, task["rows"]))
    table = {**INTENT["table"], "workbook": str(xlsx)}
    require(equal({k:v for k,v in task.items() if k != "rows"},
                  {k:v for k,v in table.items() if k != "source"}), "fixture_changed")
    workbook = Workbook()
    workbook.template = True
    workbook.active.title = "Fixture"
    for row, cells in enumerate(source, 2):
        for col, val in enumerate(cells, 6):
            workbook.active.cell(row, col, val)
    workbook.save(template)
    workbook.close()
    start = time.perf_counter()
    with isolated.office_process(args.private, isolated.office_program(), ["/x", str(template)]) as pid:
        hwnd = isolated._wait_sheet(pid, args.private)
        app, book = isolated._binding(excel, hwnd, pid, args.private, source)

        def verify_identity():
            isolated.verify_process(pid, args.private)
            require(perception.window_pid(hwnd) == pid and excel._windows() == [hwnd] and excel.resolve(table) == hwnd,
                    "wrong_window")
            window = excel._bind(hwnd)
            sheet = window.get("ActiveSheet", kind="Sheet")
            current = sheet.get("Parent", kind="Book")
            require(current.get("Application", kind="Application").get("Workbooks").get("Count") == 1
                    and current.get("Saved") is True and Path(current.get("FullName")) == xlsx
                    and xlsx.resolve(strict=True) == xlsx and not xlsx.is_symlink() and xlsx.stat().st_nlink == 1
                    and sheet.get("Name") == "Fixture"
                    and sheet.get("Range", "F2:I1001", kind="Range").get("Value2") == source, "lost_fixture")
            return sheet

        try:
            excel._put(app, "AutomationSecurity", 3)
            excel._put(app, "EnableEvents", False)
            require(not xlsx.exists(), "occupied_path")
            book.p.Invoke(book.p.GetIDsOfNames("SaveAs")[0], str(xlsx), 51, _lcid=1033)
            excel._empty(verify_identity().get("Range", "A1:D1002", kind="Range"), COUNT + 2, 4)
            report["opened_before_prompt"] = True
            before = sha(xlsx.read_bytes())
            isolated._shim(folder, ROOT, args.private, pid, hwnd, table)
            os.environ.update(SPACEDIVE_LOCK=str(folder / "locks"), SPACEDIVE_ROUTE="prefer")
            cmd = [str(CORE), "--mcp", "--client", args.host, "--dev-worker", str(args.python), str(folder)]
            with _session(cmd, args.private, folder) as (wire, worker, _):
                catalog, _, _ = wire.call("tools/list")
                report["catalog_sha256"] = catalog_hash(catalog)
                report["setup_ms"] = round((time.perf_counter() - start) * 1000, 2)

                def apply(bound):
                    require(report["rust_business_calls"] == 0 and worker.is_running()
                            and sha(xlsx.read_bytes()) == before, "operation_changed")
                    sheet = verify_identity()
                    excel._empty(sheet.get("Range", "A1:D1002", kind="Range"), COUNT + 2, 4)
                    report["rust_business_calls"] = 1
                    reply, elapsed, size = wire.call("tools/call", bound)
                    report.update(execute_ms=round(elapsed, 2), reply_bytes=size)
                    require(checked_result(reply), "unexpected_worksheet_result")
                    require((folder / "decision").read_text("ascii") == "approved_once", "missing_decision")
                    verify_identity()
                    require(sha(xlsx.read_bytes()) != before and not check_saved(task, xlsx, check_source=True),
                            "saved_file_mismatch")
                    report.update(receipt=reply["structuredContent"], file_verified_before_reply=True,
                                  source_unchanged=True)
                    return reply

                run_client(args, report, table, apply)
                verify_identity()
                if not report["rust_business_calls"]:
                    report["file_unchanged"] = sha(xlsx.read_bytes()) == before and not (folder / "decision").exists()
        finally:
            isolated.verify_process(pid, args.private)
            if app.get("Workbooks").get("Count") == 1 and Path(book.get("FullName")) == xlsx:
                book.p.Invoke(book.p.GetIDsOfNames("Close")[0], False, _lcid=1033)
            if app.get("Workbooks").get("Count") == 0:
                excel._call(app, "Quit")
    report["process_reaped"] = True
    require(report["core_sha256"] == sha(CORE.read_bytes()) and report["source_sha256"] == source_digest(ROOT),
            "build_changed")
    client = report["client"]
    if report["rust_business_calls"]:
        require(not check_saved(task, xlsx, check_source=True), "post_close_mismatch")
        report["file_verified_after_close"] = True
    else:
        require(report.get("file_unchanged") and sha(xlsx.read_bytes()) == before, "unexpected_write")
    report["ok"] = bool(report.get("file_verified_after_close") and client.get("cleaned") and not client.get("error")
                        and client["catalog_sha256"] == report["catalog_sha256"]
                        and (client.get("offline_reply") if args.offline else client["passed"]))
    if not report["ok"]:
        report["failure"] = client.get("error", "incomplete")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", choices=("claude","codex"), required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--offline", action="store_true", help="No model. Runs a real write to one disposable test file")
    group.add_argument("--run", action="store_true", help="One billable, isolated model turn")
    p.add_argument("--private", help=argparse.SUPPRESS)
    p.add_argument("--python", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--peer")
    p.add_argument("--directory")
    args = p.parse_args()
    if (os.name != "nt" or not args.python.is_absolute() or not args.python.is_file() or not CORE.is_file()
            or not args.out.is_absolute() or args.out.exists()):
        p.error("Requires Windows, a trusted extracted release, absolute paths and a new report name.")
    from repeated import _outside
    data = {"kind":"full_catalog_offline" if args.offline else "full_catalog_model_excel",
            "ok":False, "private_desktop":True, "model_requested":not args.offline, "arm":"prefer",
            "native_comparison":False, "local_decision":"fixed_synthetic_workbook_once", "host":args.host}
    started = time.perf_counter()
    try:
        launcher(args)
        if args.private:
            inside(args, data)
        else:
            args.command = ["--", str(CORE), "--mcp", "--client", args.host, "--dev-worker", str(args.python), str(ROOT)]
            args.runs = 10
            data = _outside(args, entry=__file__)
            data["temporary_desktop_removed"] = True
    except Exception as exc:
        import traceback
        data.update(ok=False, failure=str(exc) if isinstance(exc, Unavailable) else type(exc).__name__,
                    failure_line=traceback.extract_tb(exc.__traceback__)[-1].lineno)
    if args.private:
        with Path("result.json").open("x", encoding="utf8") as f:
            json.dump(data,f)
    else:
        data["wall_ms_including_setup_and_cleanup"] = round((time.perf_counter() - started) * 1000, 2)
        with args.out.open("x", encoding="utf8") as f:
            json.dump(data,f,indent=2)
        print(canonical(data))
        raise SystemExit(int(not data["ok"]))


if __name__ == "__main__":
    main()
