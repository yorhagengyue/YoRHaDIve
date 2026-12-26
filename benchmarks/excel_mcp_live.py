"""Private Rust -> MCP -> Python -> Excel integration fixture for Windows.

python benchmarks/excel_mcp_live.py --preview-only
python benchmarks/excel_mcp_live.py --run-isolated
python benchmarks/excel_mcp_live.py --run-isolated --revoke

An isolated run creates ONE new hidden Excel instance. Run on a dedicated test PC.
The local decision and window discovery are simulated only in the temporary
test worker. No user's input, application, document or approval is requested.
With --revoke the policy also changes between the decision and the first write.
This measures the tool path, not a model, a real approval or natural routing.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from benchmarks.excel_case import check_saved, make_task  # noqa: E402
from benchmarks.excel_live import _created, _pid  # noqa: E402


class Failed(Exception):
    """Fixed diagnostic codes. Do not include arbitrary provider output."""


def require(ok, why: str) -> None:
    if not ok:
        raise Failed(why)


def _fixture(folder: Path, count: int, seed: int):
    path = folder / "owned.xlsx"
    task = make_task(str(path), "Fixture", count, seed, save=True)
    table = {key: val for key, val in task.items() if key != "rows"}
    table["source"] = f"F2:I{count + 1}"
    return path, task, table


@contextmanager
def _owned_excel(folder, count, seed, revoke=False):
    """Create, bind, check and release on the one server thread that uses COM."""
    from comtypes.automation import IDispatch
    from comtypes.client import CreateObject
    from spacedive import excel_native as native
    from spacedive import native_task
    from spacedive.sheet import _Com

    path, task, expected = _fixture(folder, count, seed)
    since = time.time_ns() // 100 + 116444736000000000
    app = _Com(CreateObject("Excel.Application", interface=IDispatch), "Application", [0])
    pid = _pid(app.get("Hwnd"))
    require(pid and _created(pid) >= since and app.get("Visible") is False, "no_owned_excel")
    books = app.get("Workbooks")
    require(books.get("Count") == 0, "instance_not_empty")
    book = None
    audit = {"prompts": 0, "clean_after_rejection": False, "source_unchanged": False, "closed": False}

    def ours():
        return _pid(app.get("Hwnd")) == pid and app.get("Visible") is False

    try:
        native._put(app, "AutomationSecurity", 3)
        native._put(app, "EnableEvents", False)
        native._put(app, "DisplayAlerts", False)
        book = books.get("Add", -4167, kind="Book")
        require(ours() and books.get("Count") == 1 and not path.exists(), "lost_instance")
        window = book.get("Windows").get("Item", 1, kind="Window")
        sheet = window.get("ActiveSheet", kind="Sheet")
        native._put(sheet, "Name", task["sheet"])
        source = sheet.get("Range", expected["source"], kind="Range")
        original = tuple(map(tuple, task["rows"]))
        native._put(source, "Value2", native._matrix(original))
        book.p.Invoke(book.p.GetIDsOfNames("SaveAs")[0], str(path), 51, _lcid=1033)
        hwnd = window.get("Hwnd") & 0xffffffff
        require(_pid(hwnd) == pid and source.get("Value2") == original, "fixture_mismatch")

        def bind(handle):
            require(handle == hwnd and ours() and _pid(handle) == pid and books.get("Count") == 1, "not_owned")
            require(Path(book.get("FullName")) == path and sheet.get("Name") == task["sheet"], "target_changed")
            return _Com(window.p, "Window", [0])

        def synthetic_visible(handle):
            # Only this test process's still-hidden, single-workbook instance
            # may stand in for a visible window. Never query other handles.
            return handle == hwnd and _pid(hwnd) == pid and ours() and books.get("Count") == 1

        def decision(table, plan):
            # Closed over fixed synthetic data, never supplied by an MCP client.
            bind(hwnd)
            if table != expected or plan != native.describe(expected):
                return False
            audit["prompts"] += 1
            step = audit["prompts"]
            if step == 1 or step > 2 + int(revoke):
                return False
            target = sheet.get("Range", plan["range"], kind="Range")
            native._empty(target, count + 2, 4)
            audit["clean_after_rejection"] = book.get("Saved") is True and source.get("Value2") == original
            if revoke and step == 2 and audit["clean_after_rejection"]:
                # A true local decision cannot override a newly closed policy.
                (folder / "agents.json").write_text('{"closed":["excel.exe"]}', encoding="ascii")
                audit["revoked_after_approval"] = True
            return audit["clean_after_rejection"]

        # The real resolver still matches workbook + sheet and checks uniqueness.
        # Only the enumeration and binding of this invisible fixture are supplied.
        with patch.object(native, "_windows", lambda: [hwnd]), patch.object(native, "_bind", bind), \
                patch.object(native_task, "_prompt", decision):
            yield hwnd, synthetic_visible
        audit["source_unchanged"] = source.get("Value2") == original
    finally:
        if ours() and book is not None and books.get("Count") == 1:
            book.p.Invoke(book.p.GetIDsOfNames("Close")[0], False, _lcid=1033)
        if ours() and books.get("Count") == 0:
            native._call(app, "Quit")
            audit["closed"] = True
        (folder / "audit.json").write_text(json.dumps(audit), encoding="utf8")


def _worker(folder: Path, count: int, seed: int, live: bool, revoke=False) -> int:
    """Called only by the private shim that the test creates for --dev-worker."""
    import comtypes
    from spacedive import mcp, turns
    from spacedive.logbook import Logbook

    require(Path(mcp.__file__).resolve() == ROOT / "spacedive" / "mcp.py", "wrong_server")
    # Rust canonicalize may use Windows' extended-length path prefix.
    require(Path.cwd().samefile(folder), "wrong_worker_directory")

    class Hands(mcp.Hands):
        def __init__(self):
            require(live, "preview_must_not_instantiate_hands")
            self.stack = ExitStack()
            try:
                comtypes.CoInitialize()
                self.stack.callback(comtypes.CoUninitialize)
                from spacedive import perception
                # Do not start input hooks, enumerate windows or read an unrelated
                # foreground title. PID and executable checks still go to Win32.
                self.busy = self.halted = False
                self.request, self.open = "", None
                self.ex = SimpleNamespace(control=SimpleNamespace(stop=threading.Event()))
                self.rules = folder / "agents.json"
                self.hand = turns.Turn(turns.HAND)
                self.book = Logbook(folder / "logs", zh=False)
                hwnd, visible = self.stack.enter_context(_owned_excel(folder, count, seed, revoke))
                api = SimpleNamespace(GetForegroundWindow=lambda: 0, IsWindowVisible=visible,
                                      IsIconic=lambda window: window != hwnd)
                self.P = SimpleNamespace(user32=api, _cloaked=lambda window: window != hwnd,
                                         window_pid=perception.window_pid, process_name=perception.process_name)
            except BaseException:
                self.stack.close()
                raise

        def close(self):
            self.stack.close()

    server = mcp.Server

    def isolated(lines, write):
        instance = server(lines, write, make=Hands)
        (folder / "test-worker").write_text("ready", encoding="ascii")
        return instance

    with patch.object(mcp, "Server", isolated):
        return mcp.main()


def _shim(folder: Path, count: int, seed: int, live: bool, revoke=False) -> None:
    # The shim and all decision logic live outside the distributed worker.
    package = folder / "spacedive"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf8")
    (package / "mcp.py").write_text(f"""def main():
    import sys
    from pathlib import Path
    sys.modules.pop('spacedive.mcp')
    sys.modules.pop('spacedive')
    sys.path[0] = {str(ROOT)!r}
    from benchmarks.excel_mcp_live import _worker
    return _worker(Path({str(folder)!r}), {count!r}, {seed!r}, {live!r}, {revoke!r})
""", encoding="utf8")


@contextmanager
def _client(core: Path, folder: Path):
    env = dict(os.environ, SPACEDIVE_LOCK=str(folder / "locks"), SPACEDIVE_NOTES=str(folder / "notes.json"),
               SPACEDIVE_LOGBOOK=str(folder / "logs"))
    cmd = [str(core), "--mcp", "--dev-worker", sys.executable, str(folder)]
    proc = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf8")
    messages = queue.Queue()

    def collect():
        for line in proc.stdout:
            messages.put(line)
        messages.put("")

    threading.Thread(target=collect, daemon=True).start()
    sequence = 0

    def ask(method, **params):
        nonlocal sequence
        sequence += 1
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not method.startswith("notifications/"):
            request["id"] = sequence
        proc.stdin.write(json.dumps(request) + "\n")
        proc.stdin.flush()
        if "id" not in request:
            return
        try:
            line = messages.get(timeout=60)
        except queue.Empty:
            raise Failed("response_timeout") from None
        require(line, "unexpected_eof")
        reply = json.loads(line)
        require(reply.get("jsonrpc") == "2.0" and reply.get("id") == sequence and "result" in reply, "bad_rpc_reply")
        return reply["result"]

    try:
        yield ask
    finally:
        proc.stdin.close()
        try:
            require(proc.wait(10) == 0, "host_exit")
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise Failed("host_exit_timeout") from None
        finally:
            proc.stdout.close()


def scenario(core: Path, folder: Path, count: int, seed: int, live: bool, revoke=False) -> dict:
    path, task, table = _fixture(folder, count, seed)
    _shim(folder, count, seed, live, revoke)
    mark = folder / "test-worker"
    args = {"mode": "apply", "request": "Sort this range by Amount, write to A1, total Amount and save.", "table": table}
    with _client(core, folder) as ask:
        hello = ask("initialize", protocolVersion="2025-06-18", capabilities={},
                    clientInfo={"name": "isolated_excel_benchmark", "version": "1"})
        require(hello["serverInfo"]["name"] == "spacedive", "bad_handshake")
        ask("notifications/initialized")
        tools = {t["name"] for t in ask("tools/list")["tools"]}
        require({"execute", "capabilities"} <= tools, "missing_tools")

        def check_worker(started):
            value = ask("tools/call", name="capabilities", arguments={})
            info = json.loads(value["content"][0]["text"])
            require(info["runtime"] == "rust" and info["worker_started"] is started, "unexpected_worker_state")

        def execute(changes=None, expect=None):
            response = ask("tools/call", name="execute", arguments=args | (changes or {}))
            text = response["content"][0]["text"]
            require("Item-" not in text and path.name not in text, "cell_or_path_disclosed")
            try:
                details = json.loads(text)
            except json.JSONDecodeError as e:
                raise Failed("worker_unavailable" if "Worker unavailable" in text else
                             "non_json_response_" + (expect or args["mode"])) from e
            if expect:
                require(response["isError"] and details.get("status") == "not_run" and
                        details.get("reason") == expect, "expected_" + expect)
                return None
            require(not response["isError"] and response.get("structuredContent") == details, "bad_worker_result")
            plan = response["_meta"]["spacedive/plan"]
            require(plan["rows"] == count and plan["range"] == f"A1:D{count + 2}" and
                    {"read_source", "sort", "write_range", "sum", "save", "verify_saved"} <= set(plan["stages"]),
                    "wrong_plan")
            return details

        execute({"yes": True}, "invalid_arguments")
        check_worker(False)
        require(not mark.exists(), "invalid_request_started_worker")
        preview = execute({"mode": "preview"})
        check_worker(True)
        require(preview["status"] == "ready" and mark.is_file() and not path.exists(), "preview_touched_excel")
        report = {"mode": "mcp_owned_excel" if live else "mcp_preview_only",
                  "version": hello["serverInfo"]["version"], "rust_preflight": True,
                  "preview": True, "rows": count, "range": preview["range"]}
        if live:
            execute(expect="declined_or_stopped")
            policy = folder / "agents.json"
            policy.write_text('{"closed":["excel.exe"]}', encoding="ascii")
            execute(expect="permission_denied")
            policy.write_text('{"closed":[]}', encoding="ascii")
            if revoke:
                execute(expect="declined_or_stopped")
                require(json.loads(policy.read_text(encoding="ascii")) == {"closed": ["excel.exe"]},
                        "revocation_not_seen")
                policy.write_text('{"closed":[]}', encoding="ascii")
            start = time.perf_counter()
            verified = execute()
            elapsed = time.perf_counter() - start
            require(verified["verified"] and verified["saved"] and verified["status"] == "verified" and
                    verified["total"] == sum(row[3] for row in task["rows"]), "wrong_sum_or_save")
            report.update(decline_stub=True, closed_policy=True, execution_ms=round(elapsed * 1000, 2))
    if live:
        audit = json.loads((folder / "audit.json").read_text(encoding="utf8"))
        expected = {"prompts": 2 + int(revoke), "clean_after_rejection": True,
                    "source_unchanged": True, "closed": True}
        if revoke:
            expected["revoked_after_approval"] = True
        require(audit == expected, "bad_fixture_audit")
        require(not check_saved(task, path), "independent_file_check_failed")
        report.update(file_verified=True, **audit)
    return {"ok": True, **report}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-isolated", action="store_true", help="create a dedicated hidden Excel instance")
    mode.add_argument("--preview-only", action="store_true", help="test protocol and preview, never start Excel")
    parser.add_argument("--revoke", action="store_true", help="also test policy revocation after a local decision")
    parser.add_argument("--core", type=Path, default=ROOT / "core/target/release/spacedive-core.exe")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    if args.preview_only and args.revoke:
        parser.error("--revoke requires --run-isolated")
    if sys.platform != "win32" or not args.core.is_file() or not 1 <= args.rows <= 10000:
        parser.error("Requires Windows, a built Rust host and 1 to 10000 rows")
    try:
        with tempfile.TemporaryDirectory(prefix="spacedive-mcp-") as scratch:
            result = scenario(args.core.resolve(), Path(scratch).resolve(), args.rows, args.seed,
                              args.run_isolated, args.revoke)
    except Exception as e:
        result = {"ok": False, "reason": str(e) if isinstance(e, Failed) else type(e).__name__}
    print(json.dumps(result, allow_nan=False))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
