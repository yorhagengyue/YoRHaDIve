"""Opt-in Word acceptance checks on a dedicated Windows test PC.

python benchmarks/word_live.py --run-isolated
python benchmarks/word_live.py --run-private --worker C:\\absolute\\venv\\Scripts\\python.exe

Never attach to an existing Word instance. The hidden case simulates frame
discovery, approval and foreground detection. The private desktop case tests
real frame discovery and cancellation, simulating only the allow decision.
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.excel_live import _created  # noqa: E402
from spacedive import rules, word_native as word  # noqa: E402
from spacedive.turns import HAND, Turn  # noqa: E402


class Failed(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Failed(reason)


def _word_pids():
    got = subprocess.check_output([str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"),
                                   "/FI", "IMAGENAME eq WINWORD.EXE", "/NH", "/FO", "CSV"],
                                  timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    rows = csv.reader(got.decode("mbcs", "replace").splitlines())
    return [int(r[1]) for r in rows if r and r[0].casefold() == word.PROGRAM]


def _test(home):
    from comtypes.automation import VARIANT, IDispatch
    from comtypes.client import CreateObject

    from spacedive.excel_native import _put
    from spacedive.logbook import Logbook
    from spacedive.sheet import _Com

    require(not _word_pids(), "existing_word_skip")
    started = time.time_ns() // 100 + 116444736000000000
    app = _Com(CreateObject("Word.Application", interface=IDispatch), "Word.Application", [0])
    pids = _word_pids()
    require(len(pids) == 1, "ambiguous_word")
    pid = pids[0]
    created = _created(pid)
    require(created >= started, "not_a_new_process")
    documents = word._obj(app, "Documents")

    def own():
        return (_created(pid) == created and app.get("Visible") is False and
                word._obj(app, "Windows").get("Count") == 0 and
                word._obj(app, "ProtectedViewWindows").get("Count") == 0)

    require(own() and documents.get("Count") == 0, "not_empty_and_hidden")
    doc = None
    closed = False
    try:
        # Settings only on this newly created hidden process, never on a
        # running user's Word. Suppress macros when creating the test document.
        _put(app, "AutomationSecurity", 3)
        _put(app, "DisplayAlerts", 0)
        doc = word._obj(documents, "Add", VARIANT.missing, False, 0, False)
        require(own() and documents.get("Count") == 1 and doc.get("Path") == "", "fixture_changed")
        title = doc.get("Name")
        contents = "Spacedive • 隔离文本测试 😀\nSecond paragraph\nThird line."
        args = {"mode": "apply", "title": title, "app": "winword", "text": contents}
        policy = home / "access.json"
        host_rules = home / "agents.json"
        hands = SimpleNamespace(
            busy=False, halted=False, request="", open=None, unwanted=lambda: False,
            ex=SimpleNamespace(control=SimpleNamespace(stop=threading.Event())),
            P=SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 0)),
            _consent=lambda _: False, _shut=lambda program: program in rules.load(host_rules).closed,
            _shut_off=lambda: bool(rules.load(host_rules).wrong),
            hand=Turn(HAND), book=Logbook(home / "logs", zh=False), rules=host_rules,
        )

        def frame(_):
            require(own() and documents.get("Count") == 1, "lost_instance")
            return 0, pid  # No actual or fabricated desktop HWND is used.

        def resolve(p):
            frame(p)
            current = word._obj(documents, "Item", 1)
            require(word._same_document(doc, current), "lost_document")
            return word._Target(0, pid, _Com(app.p, "Word.Application", [0]),
                                _Com(current.p, "Word.Document", [0]))

        prompts = []

        def decide(name, text, cancelled):
            require(name == title and text == contents and not cancelled(), "unexpected_decision_request")
            prompts.append(1)
            if len(prompts) == 2:
                policy.write_text('{"clients":{"sdk":{"read_only":true}}}', encoding="ascii")
                return True
            return len(prompts) == 3

        with patch.object(word, "_resolve", resolve), patch.object(word, "_top", frame), \
                patch.object(word, "_prompt", decide), patch.object(rules, "PATH", host_rules):
            require(word.execute(None, dict(args, mode="preview"))["status"] == "ready", "invalid_preview")
            denial = word.execute(hands, args)
            require(denial.get("reason") == "declined_or_stopped", "denial_failed")
            revoked = word.execute(hands, args)
            require(revoked["status"] == "not_run" and len(prompts) == 2, "revocation_failed")
            require(word._obj(doc, "Content").get("Text") == "\r" and doc.get("Saved") is True, "changed_on_refusal")
            policy.write_text("{}", encoding="ascii")
            start = time.perf_counter()
            result = word.execute(hands, args)
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            require(result["verified"] and not result["saved"], result.get("reason", "not_verified"))
            require(result["characters"] == len(contents), "bad_length")
            require(word._obj(doc, "Content").get("Text") == contents.replace("\n", "\r") + "\r", "mismatch")
            repeat = word.execute(hands, args)
            require(repeat["status"] == "not_run" and len(prompts) == 3, "repeat_not_prevented")

        # Exercise exactly one Undo in this wholly owned, synthetic document.
        # Production never calls Undo, which could affect an unrelated edit.
        require(own() and documents.get("Count") == 1 and doc.get("Path") == "" and
                word._same_document(doc, word._obj(documents, "Item", 1)), "not_owned")
        doc.p.Invoke(doc.p.GetIDsOfNames("Undo")[0], 1, _lcid=1033)
        require(word._obj(doc, "Content").get("Text") == "\r", "single_undo_failed")
    finally:
        if (own() and doc is not None and documents.get("Count") == 1 and doc.get("Path") == "" and
                word._same_document(doc, word._obj(documents, "Item", 1))):
            doc.p.Invoke(doc.p.GetIDsOfNames("Close")[0], 0, _lcid=1033)
        if own() and documents.get("Count") == 0:
            app.p.Invoke(app.p.GetIDsOfNames("Quit")[0], 0, _lcid=1033)
            closed = True

    require(closed, "owned_instance_not_closed")
    return pid, {"ok": True, "mode": "hidden_owned_word", "result": result, "execution_ms": elapsed,
            "approval_stub": True, "frame_stub": True, "decline_unchanged": True, "revoked_unchanged": True,
            "retry_refused": True, "one_undo_restored": True, "closed_without_saving": True}


def _private_worker(args):
    """Venv worker. Only the synthetic Office PID on our private desktop."""
    import ctypes
    import re
    from ctypes import wintypes as w
    from threading import get_native_id

    sys.coinit_flags = 0
    home = Path.cwd().resolve()
    desktop, pid = args.private, args.owned_pid
    require(home.name.startswith("sd-private-") and re.fullmatch("spacedive-test-[a-f0-9]{32}", desktop),
            "not_private")
    user = ctypes.WinDLL("user32")
    user.GetThreadDesktop.argtypes = (w.DWORD,)
    user.GetThreadDesktop.restype = w.HANDLE
    user.GetUserObjectInformationW.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))

    def on_desktop(thread):
        name = ctypes.create_unicode_buffer(256)
        handle = user.GetThreadDesktop(thread)
        return (handle and user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name), None)
                and name.value == desktop)

    require(on_desktop(get_native_id()) and not user.GetForegroundWindow(), "wrong_worker_desktop")
    require(pid and _word_pids() == [pid] and _created(pid) == args.created, "not_our_word")
    from spacedive import config, mcp, perception

    def verify_frame(hwnd):
        owner = w.DWORD()
        thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        require(thread and owner.value == pid and on_desktop(thread) and _created(pid) == args.created
                and not user.GetForegroundWindow(), "wrong_frame")

    # Wait only for this instance to expose a usable blank document. Do not
    # click through the start screen, a modal dialog or a system prompt.
    deadline = time.monotonic() + 10
    reason = "not_ready"
    while time.monotonic() < deadline:
        try:
            stage = "frame"
            hwnd, owner = word._top(perception)
            require(owner == pid, "foreign_word")
            verify_frame(hwnd)
            stage = "binding"
            initial = word._resolve(perception)
            require(initial.pid == pid and initial.hwnd == hwnd, "changed_window")
            stage = "document"
            title = initial.doc.get("Name")
            word._check(initial, title)
            break
        except Failed:
            raise
        except word._Refusal as exc:
            reason = str(exc)
        except Exception as exc:
            reason = "provider_" + type(exc).__name__
        time.sleep(.25)
    else:
        return dict(ok=False, reason=reason, stage=stage)

    text = "Spacedive 私有桌面测试 😀\nOnly this blank document."
    task = dict(mode="apply", app="winword", title=title, text=text)
    prompt_count = 0

    def live():
        verify_frame(hwnd)
        current = word._resolve(perception)
        require(current.hwnd == hwnd and current.pid == pid and
                word._same_document(initial.doc, current.doc), "lost_document")
        return current

    def approve(name, preview, cancelled):
        nonlocal prompt_count
        require(name == title and preview == text and not cancelled(), "bad_preview")
        word._check(live(), title)
        prompt_count += 1
        return True

    with patch.object(config, "state_dir", return_value=home), patch.object(rules, "PATH", home / "agents.json"):
        reader = mcp.Reader("sdk", lambda: False)
        try:
            reader.enter_objects()
            # Exercise the real dialog on the non-input desktop first. Cancel
            # it via the production cancellation path without posting events.
            timer_seen = []

            def cancel():
                timer_seen.append(True)
                return True

            require(not word._prompt(title, text, cancel) and timer_seen, "dialog_preview_or_timer_failed")
            start = time.perf_counter()
            with patch.object(word, "_prompt", approve):
                result = mcp.Objects(reader).run(word, task)
                elapsed = round((time.perf_counter() - start) * 1000, 2)
                require(result == dict(status="verified", verified=True, characters=len(text), saved=False),
                        result.get("reason", "insert_failed"))
                retry = mcp.Objects(reader).run(word, task)
                require(retry.get("reason") == "not_empty" and prompt_count == 1, "repeat_not_prevented")
            current = live()
            word._check(current, title, text.replace("\n", "\r"))
            current.doc.p.Invoke(current.doc.p.GetIDsOfNames("Undo")[0], 1, _lcid=1033)
            restored = live()
            require(restored.doc.get("Path") == "" and word._obj(restored.doc, "Content").get("Text") == "\r",
                    "undo_failed")
            restored.doc.p.Invoke(restored.doc.p.GetIDsOfNames("Close")[0], 0, _lcid=1033)
            if _word_pids() == [pid] and _created(pid) == args.created:
                require(word._obj(restored.app, "Documents").get("Count") == 0, "unknown_documents")
                restored.app.p.Invoke(restored.app.p.GetIDsOfNames("Quit")[0], 0, _lcid=1033)
        finally:
            reader.close()
    return dict(ok=True, mode="private_desktop_owned_word", frame_stub=False, approval_stub=True,
                dialog_cancelled=True, retry_refused=True, one_undo_restored=True, closed_without_saving=True,
                execution_ms=elapsed, result=result)


def _desktop_test(args):
    from excel_desktop import office_process, office_program, private, verify_process
    private(args.private)
    require(not _word_pids(), "existing_word_skip")
    exe = office_program("WINWORD.EXE")
    # /w explicitly requests one separate instance with one blank document.
    # Skip systems with startup templates under either standard location.
    for folder in (exe.parent / "STARTUP", Path(os.environ["APPDATA"]) / "Microsoft/Word/STARTUP"):
        require(not folder.is_dir() or not any(folder.iterdir()), "word_startup_in_use")
    with office_process(args.private, exe, ["/w"]) as pid:
        deadline = time.monotonic() + 6
        while True:
            try:
                verify_process(pid, args.private)
                break
            except Exception:
                if time.monotonic() >= deadline:
                    raise Failed("wrong_office_desktop")
                time.sleep(.1)
        started = _created(pid)
        scratch = Path.cwd()
        env = dict(os.environ, SPACEDIVE_RUNTIME_CLIENT="sdk", LOCALAPPDATA=str(scratch),
                   SPACEDIVE_LOGBOOK=str(scratch / "logs"), SPACEDIVE_LOCK=str(scratch / "locks"))
        command = [str(args.worker), "-B", "-I", str(Path(__file__).resolve()), "--run-private",
                   "--private", args.private, "--owned-pid", str(pid), "--created", str(started)]
        reply = subprocess.run(command, capture_output=True, timeout=45, env=env,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        require(reply.stdout, "no_worker_result")
        report = json.loads(reply.stdout)
        if report.get("ok"):
            deadline = time.monotonic() + 50
            while pid in _word_pids():
                if time.monotonic() >= deadline:
                    return dict(report, ok=False, reason="quit_not_confirmed")
                time.sleep(.5)
            report["process_exited"] = True
        return report


def _private_main(args):
    try:
        if args.owned_pid:
            require(args.private and args.created, "incomplete_fixture_identity")
            result = _private_worker(args)
        elif args.private:
            result = _desktop_test(args)
        else:
            from repeated import _outside
            args.worker = (args.worker or Path(sys.executable)).resolve(strict=True)
            require(args.worker.name.casefold() == "python.exe", "expected_python_exe")
            # Reuse the benchmark's private Win32 desktop and job lifecycle.
            args.command, args.runs = ["--", str(args.worker)], 1
            result = _outside(args, entry=__file__)
    except Exception as exc:
        result = {"ok": False, "reason": str(exc) if isinstance(exc, Failed) else type(exc).__name__}
    if args.private and not args.owned_pid and Path.cwd().name.startswith("sd-private-"):
        with Path("result.json").open("x", encoding="utf-8") as file:
            json.dump(result, file)
        return 0
    print(json.dumps(result, allow_nan=False))
    return int(not result.get("ok"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-isolated", action="store_true")
    mode.add_argument("--run-private", action="store_true")
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--private", help=argparse.SUPPRESS)
    parser.add_argument("--owned-pid", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--created", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows required")
    if args.run_private:
        if not args.worker and not args.owned_pid:
            args.worker = Path(sys.executable)
        if args.worker and not args.worker.is_absolute():
            parser.error("Use an absolute path to the virtual environment's python.exe")
        return _private_main(args)
    try:
        with tempfile.TemporaryDirectory(prefix="spacedive-word-") as scratch:
            home = Path(scratch)
            with patch.dict(os.environ, SPACEDIVE_LOCK=str(home / "locks"), SPACEDIVE_RUNTIME_CLIENT="sdk"):
                pid, result = _test(home)
            gc.collect()
            deadline = time.monotonic() + 50
            while pid in _word_pids():
                require(time.monotonic() < deadline, "quit_not_confirmed")
                time.sleep(.5)
            result["process_exited"] = True
    except Exception as exc:
        result = {"ok": False, "reason": str(exc) if isinstance(exc, Failed) else type(exc).__name__}
    print(json.dumps(result, allow_nan=False))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
