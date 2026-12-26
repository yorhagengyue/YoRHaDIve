"""An isolated Excel /x, real window enumeration and COM, synthetic approval only.

Use system Python with pywin32, openpyxl and psutil. Pass the product's venv
interpreter as --python. No input, foreground switch or dialog interaction.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

if sys.platform == "win32":
    import psutil
    import pywintypes
    import win32api
    import win32con
    import win32event
    import win32gui
    import win32job
    import win32process
    import winreg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from agent import ProbeError
from repeated import _desktop, _outside, _session, Skip
from excel_case import make_task, check_saved
from hosting_fixture import COUNT, SEED, PROMPT, same_owner


def require(ok, reason):
    if not ok:
        raise ProbeError(reason)


def private(desktop):
    require(re.fullmatch("spacedive-test-[0-9a-f]{32}", desktop)
            and _desktop(threading.get_native_id()) == desktop
            and Path.cwd().name.startswith("sd-private-")
            and win32job.IsProcessInJob(win32api.GetCurrentProcess(), None)
            and not win32gui.GetForegroundWindow(), "not_isolated")


def office_program(name="EXCEL.EXE"):
    """Use only an Office binary installed under Program Files and registered machine-wide."""
    name = name.upper()
    require(name in ("EXCEL.EXE", "WINWORD.EXE"), "not_office")
    subkey = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + name
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ | view) as key:
                path = Path(winreg.QueryValueEx(key, "")[0].strip('"')).resolve(strict=True)
            if (path.name.upper() == name and path.is_file() and
                    any(path.is_relative_to(Path(os.environ[k]).resolve() / "Microsoft Office")
                        for k in ("ProgramFiles", "ProgramFiles(x86)") if k in os.environ)):
                return path
        except OSError:
            pass
    raise Skip("unregistered_office")


def verify_process(pid, desktop):
    """Check every queryable Office thread. A windowless helper may not have a desktop."""
    private(desktop)
    process = psutil.Process(pid)
    seen = set()
    for thread in process.threads():
        try:
            seen.add(_desktop(thread.id))
        except pywintypes.error as exc:
            if exc.winerror not in (0, 6):
                raise Skip("cannot_verify_thread") from None
    require(seen == {desktop} and same_owner(pid) and process.is_running(), "wrong_office_identity")


def excel_startup(exe):
    """Do not launch an interactive copy if startup workbooks are configured."""
    for folder in (exe.parent / "XLSTART", Path(os.environ["APPDATA"]) / "Microsoft/Excel/XLSTART"):
        if folder.is_dir() and any(folder.iterdir()):
            raise Skip("excel_startup_folder_in_use")
    key = r"Software\Microsoft\Office\16.0\Excel\Options"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            for index in range(winreg.QueryInfoKey(handle)[1]):
                name = winreg.EnumValue(handle, index)[0]
                if re.fullmatch(r"OPEN\d*|AltStartup|AltStartupPath", name, re.I):
                    raise Skip("excel_startup_configured")
    except FileNotFoundError:
        pass


@contextlib.contextmanager
def office_process(desktop, exe, args):
    """Start suspended and verify job ownership before allowing Office to run."""
    private(desktop)
    require(exe == office_program(exe.name), "untrusted_executable")
    require(args and all(arg in ("/x", "/s", "/safe", "/automation", "/n", "/w", "/a", "/q", "/t")
                         or (Path(arg).is_absolute() and Path(arg).resolve().is_relative_to(Path.cwd()))
                         for arg in args), "not_a_fixture")
    if exe.name.upper() == "EXCEL.EXE":
        require(len(args) == 2 and args[0] == "/x" and Path(args[1]).suffix.lower() == ".xltx",
                "isolated_excel_required")
        excel_startup(exe)
    si = win32process.STARTUPINFO()
    si.lpDesktop = desktop
    job = win32job.CreateJobObject(None, desktop + "-office-" + os.urandom(8).hex())
    try:
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        exe_str = str(exe)
        folder = Path.cwd()
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)",
                "ProgramW6432", "CommonProgramFiles", "CommonProgramFiles(x86)", "CommonProgramW6432",
                "ProgramData", "COMSPEC", "SystemDrive", "PROCESSOR_ARCHITECTURE", "OS") if k in os.environ}
        for key in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP"):
            path = folder / key
            path.mkdir(exist_ok=True)
            env[key] = str(path)
        env["HOME"] = env["USERPROFILE"]
        if exe.name.upper() == "EXCEL.EXE":
            # Redirect roaming, local and temporary state, but let Office
            # recognize its Windows user. Otherwise it opens a startup dialog.
            for key in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN"):
                if key in os.environ:
                    env[key] = os.environ[key]
        env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        process, thread, pid, _ = win32process.CreateProcess(
            exe_str, subprocess.list2cmdline([exe_str, *args]), None, None, False,
            win32con.CREATE_SUSPENDED | win32con.CREATE_UNICODE_ENVIRONMENT,
            env, str(folder), si)
        try:
            win32job.AssignProcessToJobObject(job, process)
            require(win32job.IsProcessInJob(process, job) and same_owner(pid), "not_our_job")
            win32process.ResumeThread(thread)
            yield pid
        finally:
            if win32event.WaitForSingleObject(process, 800) != win32con.WAIT_OBJECT_0:
                # A blocked first-run dialog or a slow Excel shutdown belongs to this job only.
                if win32job.IsProcessInJob(process, job):
                    win32job.TerminateJobObject(job, 1)
                else:  # assignment failed before ResumeThread
                    win32process.TerminateProcess(process, 1)
            ended = win32event.WaitForSingleObject(process, 5000)
            thread.Close()
            process.Close()
            require(ended == win32con.WAIT_OBJECT_0, "office_not_reaped")
    finally:
        job.Close()


def _wait_sheet(pid, desktop):
    deadline = time.monotonic() + 25
    modal = False
    while time.monotonic() < deadline:
        require(psutil.pid_exists(pid), "excel_exited")
        tops = []

        def visit(hwnd, _):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd):
                tops.append(hwnd)
            return True

        try:
            win32gui.EnumWindows(visit, None)
            if tops:
                verify_process(pid, desktop)
                modal = any(win32gui.GetClassName(h) in ("NUIDialog", "#32770") for h in tops)
                targets = [h for h in tops if win32gui.GetClassName(h) == "XLMAIN"]
                if not modal and len(targets) == 1 and win32gui.IsWindowEnabled(targets[0]):
                    hwnd = targets[0]
                    children = []
                    win32gui.EnumChildWindows(hwnd, lambda child, _: children.append(child) or True, None)
                    if any(win32gui.IsWindowVisible(c) and win32gui.GetClassName(c) == "EXCEL7" for c in children):
                        return hwnd
        except pywintypes.error as exc:
            if exc.winerror != 1400:  # splash window was destroyed during enumeration
                raise
        time.sleep(.12)
    raise Skip("office_dialog" if modal else "no_excel_pane")


def _isolated_server(root, directory, desktop, pid, hwnd, expected):
    """Copied to the temporary worker, with no harness dependencies."""
    import ctypes
    from ctypes import wintypes as w
    import json
    from pathlib import Path
    from unittest.mock import patch

    from spacedive import excel_native, mcp, native_task
    from spacedive.perception import window_pid

    def on_test_desktop():
        user = ctypes.windll.user32
        user.GetThreadDesktop.restype = w.HANDLE
        handle = user.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
        label = ctypes.create_unicode_buffer(256)
        return (handle and user.GetUserObjectInformationW(w.HANDLE(handle), 2, label, ctypes.sizeof(label), None)
                and label.value == desktop and not user.GetForegroundWindow())

    if not (on_test_desktop() and Path(mcp.__file__).resolve() == Path(root) / "spacedive/mcp.py"):
        return 1

    def decision(table, plan):
        if not (on_test_desktop() and window_pid(hwnd) == pid and
                json.dumps(table, sort_keys=True) == json.dumps(expected, sort_keys=True)
                and plan == excel_native.describe(expected) and excel_native._windows() == [hwnd]
                and excel_native.resolve(expected) == hwnd):
            return False
        try:
            with (Path(directory) / "decision").open("x", encoding="ascii") as mark:
                mark.write("approved_once")
        except OSError:
            return False
        return True

    with patch.object(native_task, "_prompt", decision):
        return mcp.main()


def _shim(folder, source, desktop, pid, hwnd, expected):
    package = folder / "spacedive"
    package.mkdir()
    (package / "__init__.py").write_text("", "utf8")
    body = inspect.getsource(_isolated_server) + f"""
def main():
    import sys
    sys.modules.pop("spacedive.mcp")
    sys.modules.pop("spacedive")
    sys.path[0] = {str(source)!r}
    return _isolated_server({str(source)!r}, {str(folder)!r}, {desktop!r}, {pid!r}, {hwnd!r}, {expected!r})
"""
    (package / "mcp.py").write_text(body, encoding="utf8")


def _binding(excel, hwnd, pid, desktop, reference):
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        verify_process(pid, desktop)
        require(win32process.GetWindowThreadProcessId(hwnd)[1] == pid, "wrong_pid")
        try:
            if excel._windows() == [hwnd]:
                window = excel._bind(hwnd)
                book = window.get("ActiveSheet", kind="Sheet").get("Parent", kind="Book")
                app = book.get("Application", kind="Application")
                sheet = window.get("ActiveSheet", kind="Sheet")
                require(app.get("Workbooks").get("Count") == 1, "unexpected_workbooks")
                require(book.get("HasVBProject") is False and sheet.get("Name") == "Fixture", "wrong_template")
                require((not book.get("Path") or Path(book.get("FullName")) == Path.cwd() / "Template.xltx"),
                        "not_template_copy")
                require(sheet.get("Range", "F2:I1001", kind="Range").get("Value2") == reference, "bad_input")
                return app, book
        except ProbeError:
            raise
        except Exception:
            pass
        time.sleep(.15)
    raise Skip("cannot_bind_private_excel")


def _inside(args):
    private(args.private)
    from openpyxl import Workbook
    # Use the worker's installed COM dependencies and the same source version.
    sys.path.append(str(args.python.parent.parent / "Lib/site-packages"))
    sys.path.insert(0, str(args.source))
    from spacedive import excel_native as excel
    from spacedive import perception

    require(Path(excel.__file__).resolve() == args.source / "spacedive/excel_native.py", "wrong_source")
    perception.ensure_dpi_aware()
    folder = Path.cwd()
    template, xlsx = folder / "Template.xltx", folder / "owned.xlsx"
    task = make_task(str(xlsx), "Fixture", COUNT, SEED, save=True)
    reference = tuple(map(tuple, task["rows"]))
    table = {**task, "source": "F2:I1001"}
    del table["rows"]
    wb = Workbook()
    wb.template = True
    wb.active.title = task["sheet"]
    for i, row in enumerate(reference, 2):
        for j, val in enumerate(row, 6):
            wb.active.cell(i, j, val)
    wb.save(template)
    wb.close()
    result = {"kind": "private_excel_desktop", "model_calls": 0, "input_calls": 0}
    start = time.perf_counter()
    with office_process(args.private, office_program(), ["/x", str(template)]) as pid:
        hwnd = _wait_sheet(pid, args.private)
        result["sheet_ms"] = round((time.perf_counter() - start) * 1000, 2)
        app, book = _binding(excel, hwnd, pid, args.private, reference)
        result["window_bound"] = True
        result["popup_is_null"] = not bool(perception.user32.GetWindow(hwnd, 6))
        try:
            excel._put(app, "AutomationSecurity", 3)
            excel._put(app, "EnableEvents", False)
            require(not xlsx.exists(), "occupied_path")
            # AddToMru defaults to False for SaveAs. Never use a recent file.
            book.p.Invoke(book.p.GetIDsOfNames("SaveAs")[0], str(xlsx), 51, _lcid=1033)
            require(Path(book.get("FullName")) == xlsx and book.get("Saved") is True, "bad_fixture_save")
            verify_process(pid, args.private)
            started = time.perf_counter()
            require(excel.resolve(table) == hwnd, "not_resolved")
            result["resolve_ms"] = round((time.perf_counter() - started) * 1000, 2)
            if not args.bind_only:
                _shim(folder, args.source, args.private, pid, hwnd, table)
                os.environ["SPACEDIVE_LOCK"] = str(folder / "locks")
                cmd = [str(args.core), "--mcp", "--dev-worker", str(args.python), str(folder)]
                with _session(cmd, args.private, folder) as (wire, worker, _):
                    verify_process(pid, args.private)
                    require(worker.is_running() and excel.resolve(table) == hwnd, "target_changed")
                    if args.info:
                        reply, ms, _ = wire.call("tools/call", {"name": "excel_info", "arguments": {"workbook": str(xlsx)}})
                        body = reply.get("structuredContent") or {}
                        if reply.get("isError"):
                            try:
                                why = json.loads(reply["content"][0]["text"]).get("reason")
                            except (ValueError, KeyError, IndexError):
                                why = None
                            if why in ("window_unavailable", "not_ready", "excel_unavailable", "permission_denied",
                                       "need_one_excel_window", "unsupported_workbook", "invalid_arguments",
                                       "sensitive_or_invalid_name", "observation_changed", "window_changed"):
                                raise ProbeError("info_" + why)
                        result["info_ms"] = round(ms, 2)
                        require(not reply.get("isError") and body.get("verified") is True
                                and body.get("used_range") == "F2:I1001" and body.get("sheet") == "Fixture"
                                and body.get("workbook") == str(xlsx), "info_not_verified")
                        result["info_verified"] = True
                    reply, ms, size = wire.call("tools/call", {"name": "execute", "arguments": {
                        "request": PROMPT, "table": table, "mode": "apply"}})
                    result["execution_ms"], result["wire_bytes"] = round(ms, 2), size
                    data = reply.get("structuredContent") or {}
                    require(not reply.get("isError") and data.get("verified") is True and data.get("saved") is True
                            and data.get("total") == sum(r[3] for r in reference), "not_verified")
                    result["total"] = data["total"]
                    require((folder / "decision").read_text("ascii") == "approved_once", "approval_not_seen")
                    result["simulated_approval"] = True
            require(book.get("Saved") is True and excel.resolve(table) == hwnd, "lost_workbook")
        finally:
            verify_process(pid, args.private)
            if app.get("Workbooks").get("Count") == 1 and Path(book.get("FullName")) == xlsx:
                book.p.Invoke(book.p.GetIDsOfNames("Close")[0], False, _lcid=1033)
            if app.get("Workbooks").get("Count") == 0:
                excel._call(app, "Quit")
    result["process_reaped"] = True
    if not args.bind_only:
        require(not check_saved(task, xlsx, check_source=True), "saved_file_mismatch")
        result["file_verified"] = True
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", help=argparse.SUPPRESS)
    parser.add_argument("--run-isolated", action="store_true", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bind-only", action="store_true", help="Verify only the private window and COM binding")
    mode.add_argument("--info", action="store_true", help="Check excel_info before the single synthetic mutation")
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True, help="Absolute path to the trusted venv python.exe")
    parser.add_argument("--source", type=Path, default=ROOT, help="Absolute path to matching source tree")
    config = parser.parse_args()
    if sys.platform != "win32" or not all(p.is_absolute() for p in (config.core, config.python, config.source)):
        parser.error("Windows and absolute paths required")
    config.runs = 1
    config.command = ["--", str(config.core), "--mcp", "--dev-worker", str(config.python), str(config.source)]
    try:
        if config.private:
            output = _inside(config)
        else:
            def hashes():
                return {n: hashlib.sha256((config.source / "spacedive" / n).read_bytes()).hexdigest()
                        for n in ("excel_info.py", "excel_native.py", "native_task.py", "sheet.py")}
            before = hashes()
            output = _outside(config, entry=__file__)
            require(before == hashes(), "build_changed")
            output["sha256"].update(before)
    except Skip as exc:
        output = {"skipped": str(exc)}
    except ProbeError as exc:
        output = {"failed": str(exc)}
    except Exception as exc:
        import traceback
        output = {"failed": type(exc).__name__, "winerror": getattr(exc, "winerror", None),
                  "line": traceback.extract_tb(exc.__traceback__)[-1].lineno}
    if config.private:
        with Path("result.json").open("x", encoding="utf8") as out:
            json.dump(output, out)
    else:
        print(json.dumps(output, indent=2))
        sys.exit(int("failed" in output or "skipped" in output))
