"""One immutable, non-general Excel integration fixture, never installed as a tool."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import time

COUNT, SEED = 1000, 177
PROMPT = ("请把测试工作簿 owned.xlsx 的 Fixture 表里 F2:I1001 这 1000 行无标题数据，"
          "按第 4 列从大到小排列后复制到 A2:D1001。原区域保留不动，A1:D1 依次写 Item、Units、Price、Amount，"
          "在 D1002 写入第 4 列的合计公式。保存这份工作簿并告诉我合计金额。")
TABLE = {"workbook": "owned.xlsx", "sheet": "Fixture", "source": "F2:I1001", "start": "A1",
         "headers": ["Item", "Units", "Price", "Amount"], "sort_by": 4, "descending": True,
         "sum_by": 4, "save": True}
INTENT = {"request": PROMPT, "mode": "apply", "table": TABLE}
RESULT = {"status": "verified", "saved": True, "rows": COUNT, "range": "A1:D1002",
          "sum_cell": "D1002", "total": 30_030_000, "file_verified": True}
ROOT = Path(__file__).resolve().parents[1]


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def matches(data):
    try:
        return canonical(data) == canonical(INTENT)
    except (TypeError, ValueError, RecursionError):
        return False


TICKET = hashlib.sha256(canonical(INTENT).encode("ascii")).hexdigest()


def matches_tool(data):
    # The original synthetic user request and operation type are bound by
    # the harness, never transcribed or altered by the model.
    return matches({**INTENT, "table": data})


def tool():
    """Closed schema. No paths, cell values, formulas or permissions are chosen by the model."""
    def exact(value):
        if isinstance(value, dict):
            return {"type": "object", "additionalProperties": False, "required": list(value),
                    "properties": {k: exact(v) for k, v in value.items()}}
        if isinstance(value, list):
            return {"type": "array", "items": {"type": "string"}, "minItems": len(value),
                    "maxItems": len(value), "enum": [value]}
        return {"type": {str: "string", bool: "boolean", int: "integer"}[type(value)], "enum": [value]}

    return {"name": "execute_fixture", "inputSchema": exact(TABLE),
            "description": "Sort and save the single disposable owned.xlsx Excel exercise. "
                           "Only this exact sheet, batch and destination. One use. No other workbook or desktop access.",
            "annotations": {"readOnlyHint": False, "destructiveHint": True,
                            "idempotentHint": False, "openWorldHint": False}}


def interactive(pid):
    """No Office on service desktops. Require a visible station and our own interactive session."""
    from ctypes import wintypes as w

    kernel, user = ctypes.windll.kernel32, ctypes.windll.user32
    user.GetProcessWindowStation.restype = w.HANDLE
    flags = (w.DWORD * 3)()
    mine, other = w.DWORD(), w.DWORD()
    return bool(user.GetUserObjectInformationW(w.HANDLE(user.GetProcessWindowStation()), 1,
                                                ctypes.byref(flags), ctypes.sizeof(flags), None)
                and flags[2] & 1 and kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(mine))
                and kernel.ProcessIdToSessionId(pid, ctypes.byref(other)) and mine.value and mine.value == other.value)


def same_owner(pid):
    """Compare TOKEN_USER SIDs locally. No account identifiers are returned or persisted."""
    from contextlib import ExitStack
    from ctypes import wintypes as w

    kernel, adv = ctypes.windll.kernel32, ctypes.windll.advapi32
    kernel.OpenProcess.restype = w.HANDLE
    with ExitStack() as cleanup:
        def user(process):
            handle = kernel.OpenProcess(0x1000, False, process)
            if not handle:
                raise RuntimeError("process_identity")
            cleanup.callback(kernel.CloseHandle, w.HANDLE(handle))
            token = w.HANDLE()
            if not adv.OpenProcessToken(w.HANDLE(handle), 8, ctypes.byref(token)):
                raise RuntimeError("token_identity")
            cleanup.callback(kernel.CloseHandle, token)
            size = w.DWORD()
            adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
            if not 0 < size.value < 65536:
                raise RuntimeError("identity_size")
            data = ctypes.create_string_buffer(size.value)
            if not adv.GetTokenInformation(token, 1, data, size, ctypes.byref(size)):
                raise RuntimeError("identity_query")
            return data

        a, b = user(os.getpid()), user(pid)
        return bool(adv.EqualSid(ctypes.c_void_p.from_buffer(a), ctypes.c_void_p.from_buffer(b)))


def exited(pid, created):
    """Confirm exit without enumerating processes or terminating any Excel instance."""
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = w.HANDLE
    handle = kernel.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 87            # ERROR_INVALID_PARAMETER for a PID that no longer exists
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not kernel.GetProcessTimes(w.HANDLE(handle), *map(ctypes.byref, times)):
            return False
        return times[0].value != created or kernel.WaitForSingleObject(w.HANDLE(handle), 45000) == 0
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def worker(folder):
    """Temporary --dev-worker target. All test-specific decisions stay out of product code."""
    from contextlib import contextmanager
    from unittest.mock import patch
    from benchmarks import excel_mcp_live as fixture
    from spacedive import native_task, excel_native

    fixture.require(interactive(os.getpid()), "noninteractive")
    created, owned = fixture._created, fixture._owned_excel
    path, task, expected = fixture._fixture(folder, COUNT, SEED)

    def bound_created(pid):
        born = created(pid)
        fixture.require(interactive(pid) and same_owner(pid), "owner_mismatch")
        return born

    @contextmanager
    def just_one(*args, **kwargs):
        with owned(*args, **kwargs) as (hwnd, visible):
            pid = fixture._pid(hwnd)
            identity = bound_created(pid)
            with (folder / "owned-instance").open("x", encoding="ascii") as file:
                file.write(canonical([pid, identity]))
            marked = folder / "authorized-once"

            def decision(table, plan):
                # The model cannot provide a path, change the plan, approve
                # a different operation or reuse this decision even after failure.
                if (marked.exists() or canonical(table) != canonical(expected)
                        or plan != excel_native.describe(expected) or not visible(hwnd)
                        or fixture._pid(hwnd) != pid or bound_created(pid) != identity):
                    return False
                window = excel_native._bind(hwnd)
                sheet = window.get("ActiveSheet", kind="Sheet")
                book = sheet.get("Parent", kind="Book")
                if not (Path(book.get("FullName")) == path and book.get("Saved") is True and
                        sheet.get("Name") == TABLE["sheet"] and
                        sheet.get("Range", TABLE["source"], kind="Range").get("Value2") == tuple(map(tuple, task["rows"]))):
                    return False
                excel_native._empty(sheet.get("Range", "A1:D1002", kind="Range"), COUNT + 2, 4)
                with marked.open("x", encoding="ascii") as file:
                    file.write(TICKET)
                return True

            with patch.object(native_task, "_prompt", decision):
                yield hwnd, visible

    with patch.object(fixture, "_created", bound_created), patch.object(fixture, "_owned_excel", just_one):
        return fixture._worker(folder, COUNT, SEED, True)


def run_owned(core, folder, *, pending_exit=None):
    """Only callable with a fresh, local harness directory. Inputs are closed constants."""
    sys.path.insert(0, str(ROOT))
    from benchmarks import excel_mcp_live as fixture
    from benchmarks.excel_case import check_saved

    fixture.require(interactive(os.getpid()) and same_owner(os.getpid()), "noninteractive")
    fixture.require(folder.is_dir() and not any(folder.iterdir()), "not_empty")
    path, task, table = fixture._fixture(folder, COUNT, SEED)
    fixture.require(matches({**INTENT, "table": {**table, "workbook": path.name}}), "fixture_changed")
    package = folder / "spacedive"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf8")
    (package / "mcp.py").write_text(f"""def main():
    import sys
    from pathlib import Path
    sys.modules.pop("spacedive.mcp")
    sys.modules.pop("spacedive")
    sys.path[0] = {str(ROOT)!r}
    from benchmarks.hosting_fixture import worker
    return worker(Path({str(folder)!r}))
""", encoding="utf8")
    started = time.perf_counter()
    with fixture._client(core, folder) as ask:
        hello = ask("initialize", protocolVersion="2025-06-18", capabilities={},
                    clientInfo={"name": "owned_excel", "version": "1"})
        fixture.require(hello["serverInfo"]["name"] == "spacedive", "bad_host")
        ask("notifications/initialized")
        fixture.require("execute" in {t["name"] for t in ask("tools/list")["tools"]}, "missing_execute")
        before = time.perf_counter()
        reply = ask("tools/call", name="execute", arguments={**INTENT, "table": table})
        execution_ms = round((time.perf_counter() - before) * 1000, 2)
        data = reply.get("structuredContent") or {}
        plan = reply.get("_meta", {}).get("spacedive/plan", {})
        fixture.require(not reply.get("isError") and json.loads(reply["content"][0]["text"]) == data,
                        "not_verified")
        fixture.require(plan.get("range") == "A1:D1002" and plan.get("rows") == COUNT and
                        {"read_source", "sort", "write_range", "sum", "save", "verify_saved"} <= set(plan["stages"]),
                        "wrong_plan")
        fixture.require(data.get("verified") is True and data.get("saved") is True and data.get("status") == "verified"
                        and data.get("total") == sum(r[3] for r in task["rows"]) == RESULT["total"], "wrong_result")
    audit = json.loads((folder / "audit.json").read_text("utf8"))
    fixture.require((folder / "authorized-once").read_text("ascii") == TICKET and audit.get("closed") is True
                    and audit.get("source_unchanged") is True, "audit_mismatch")
    fixture.require(not check_saved(task, path, check_source=True), "file_verification")
    report = {"worker_ms": execution_ms, "pipeline_ms": round((time.perf_counter() - started) * 1000, 2),
              "rust_business_calls": 1, "instance_closed": True, "source_unchanged": True,
              "saved_source_checked": True, "local_decision": "fixed_test_fixture", "result": dict(RESULT)}
    identity = json.loads((folder / "owned-instance").read_text("ascii"))
    if pending_exit is not None:
        # Office can take seconds to exit after Quit. The relay returns the
        # verified file result first and checks this PID after the model reply.
        pending_exit.append(identity)
    else:
        before = time.perf_counter()
        fixture.require(exited(*identity), "instance_exit")
        report.update(process_exited=True, process_wait_ms=round((time.perf_counter() - before) * 1000, 2))
    return report
