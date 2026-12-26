"""Compare 10 fresh MCP sessions with 10 inspections in one retained session.

Windows only. Optional harness dependencies pywin32 and psutil. The entire
measurement runs on a temporary, non-input desktop. It is never switched to.
Only the fixture's controls are in scope. Optional --images checks isolated
window captures in memory using Pillow. Never fall back to the input desktop.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

if sys.platform == "win32":
    import ctypes
    import psutil
    import pywintypes
    import win32api
    import win32con as wc
    import win32event
    import win32gui
    import win32job
    import win32process
    import win32service

from agent import VERSION, ProbeError, Wire, _own_tree
from agent_report import stats


class Skip(Exception):
    pass


def _desktop(tid):
    """The Windows thread owns its desktop handle. The wrapper must not close it."""
    handle = win32service.GetThreadDesktop(tid)
    try:
        name = ctypes.create_unicode_buffer(256)
        if not ctypes.windll.user32.GetUserObjectInformationW(
                ctypes.c_void_p(int(handle)), 2, name, ctypes.sizeof(name), None):
            raise Skip("Cannot verify thread desktop")
        return name.value
    finally:
        handle.Detach()


def _verify_worker(root, expected):
    # Run only after a harmless manual call starts the local worker. A venv
    # launcher can sit between the Rust process and the actual interpreter.
    # A packaged interpreter launched with CREATE_NO_WINDOW may own a hidden
    # console host. Reject all other children, including an intermediate venv
    # launcher that delegated to another interpreter. Still require every
    # identifiable thread to run on exactly the non-input desktop below.
    workers = [p for p in psutil.Process(root).children(recursive=True)
               if p.name().casefold() == "python.exe"
               and all(c.name().casefold() == "conhost.exe" for c in p.children())]
    if len(workers) != 1:
        raise Skip("Cannot identify one Python worker")
    seen = set()
    for thread in workers[0].threads():
        try:
            seen.add(_desktop(thread.id))
        except pywintypes.error as exc:
            if exc.winerror not in (0, 6):    # a thread without a GUI queue can have no desktop handle
                raise Skip("Cannot verify worker isolation") from None
    if seen != {expected}:
        raise Skip("Worker is not on the private desktop")
    return workers[0]


@contextlib.contextmanager
def _fixture(desktop, large):
    ready = threading.Event()
    state = {}

    def loop():
        if _desktop(threading.get_native_id()) != desktop:
            ready.set()
            return
        width, height = (2048, 1280) if large else (460, 180)
        hwnd = win32gui.CreateWindowEx(0, "Static", "Synthetic fixture", wc.WS_CAPTION | wc.WS_POPUP,
                                       80, 80, width, height, 0, 0, 0, None)
        try:
            button = win32gui.CreateWindowEx(0, "Button", "Example", wc.WS_CHILD | wc.WS_VISIBLE,
                                              20, 20, 340, 50, hwnd, 1, 0, None)
            win32gui.SetWindowPos(hwnd, wc.HWND_BOTTOM, 0, 0, 0, 0,
                                  wc.SWP_NOACTIVATE | wc.SWP_SHOWWINDOW | wc.SWP_NOMOVE | wc.SWP_NOSIZE)
            state.update(hwnd=hwnd, button=button)
            ready.set()
            win32gui.PumpMessages()
        finally:
            win32gui.DestroyWindow(hwnd)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        if not ready.wait(3) or not state:
            raise Skip("Fixture unavailable")
        yield state["hwnd"], state["button"]
    finally:
        if thread.is_alive() and ready.is_set():
            win32api.PostThreadMessage(thread.native_id, wc.WM_QUIT, 0, 0)
        thread.join(2)


@contextlib.contextmanager
def _session(command, desktop, directory):
    env = {**os.environ, "SPACEDIVE_CORE_MODE": "standalone",
           "LOCALAPPDATA": str(directory), "APPDATA": str(directory),
           "SPACEDIVE_NOTES": str(directory / "notes.json"),
           "SPACEDIVE_LOGBOOK": str(directory / "logs")}
    start = time.perf_counter()
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW, env=env) as proc:
        wire = stop = None
        try:
            stop = _own_tree(proc)
            wire = Wire(proc, 15)
            result, _, _ = wire.call("initialize", {"protocolVersion": VERSION, "capabilities": {},
                                                     "clientInfo": {"name": "repetition", "version": "1"}})
            wire.send("notifications/initialized", {}, notify=True)
            catalog, _, _ = wire.call("tools/list")
            if result.get("protocolVersion") != VERSION or "inspect" not in [t["name"] for t in catalog["tools"]]:
                raise Skip("Server is missing inspect")
            manual, _, _ = wire.call("tools/call", {"name": "manual", "arguments": {}})
            if manual.get("isError"):
                raise Skip("Cannot start worker with manual")
            setup_ms = (time.perf_counter() - start) * 1000
            worker = _verify_worker(proc.pid, desktop)
            yield wire, worker, setup_ms
            proc.stdin.close()
            if proc.wait(10):
                raise ProbeError("nonzero_exit")
        finally:
            if stop:
                stop()
            if proc.poll() is None:
                proc.kill()
            if wire:
                wire.reader.join(1)


def _validate(worker, hwnd, button):
    if (not win32gui.IsWindow(hwnd) or not win32gui.IsChild(hwnd, button)
            or win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid()
            or win32gui.GetForegroundWindow() or not worker.is_running()):
        raise Skip("Window or worker identity changed, or foreground present")


def _inspect(wire, worker, hwnd, button, index):
    # The label changes on every read. A cached, empty or partial response must fail.
    marker = f"Sample{index:03d}Ready"
    _validate(worker, hwnd, button)
    win32gui.SetWindowText(button, marker)
    reply, ms, size = wire.call("tools/call", {"name": "inspect", "arguments": {
        "app": psutil.Process().name(), "mode": "controls", "budget_ms": 350}})
    if reply.get("isError") or not any(f"button {marker}" in item.get("text", "") for item in reply["content"]):
        if reply["content"][0].get("text", "").startswith(("Need exactly one", "Window unavailable", "Read disabled")):
            raise Skip("Cannot identify an allowed fixture")
        raise ProbeError("partial_or_missing_fixture_marker")
    if win32gui.GetForegroundWindow():
        raise ProbeError("unexpected_focus")
    return {"ms": ms, "bytes": size}


def _trial(command, desktop, directory, fixture, runs, reuse):
    started = time.perf_counter()
    setup, calls = [], []
    for _ in range(1 if reuse else runs):
        with _session(command, desktop, directory) as (wire, worker, ms):
            setup.append(ms)
            for _ in range(runs if reuse else 1):
                calls.append(_inspect(wire, worker, *fixture, len(calls)))
    elapsed = (time.perf_counter() - started) * 1000
    timings = [call["ms"] for call in calls]
    return {"verified": len(calls), "sessions": len(setup), "wall_ms": elapsed,
            "setup_ms": setup, "setup_plus_inspect_ms": sum(setup) + sum(timings),
            "calls": calls, "inspect_ms": stats(timings), "warm_inspect_ms": stats(timings[1:] if reuse else [])}


def _images(wire, worker, hwnd, button, runs):
    import base64
    import io
    import re
    from PIL import Image

    app = psutil.Process().name()
    def grab(**params):
        _validate(worker, hwnd, button)
        reply, ms, size = wire.call("tools/call", {"name": "inspect", "arguments": {
            "app": app, "mode": "image", "budget_ms": 350, **params}})
        _validate(worker, hwnd, button)
        blocks = reply["content"]
        frame = re.search(r"frame=([0-9a-f]{64})", blocks[0].get("text", ""))
        if reply.get("isError") or not frame:
            raise ProbeError("missing_fixture_frame")
        images = [b["data"] for b in blocks if b["type"] == "image"]
        pixels = dims = None
        if images:
            with Image.open(io.BytesIO(base64.b64decode(images[0], validate=True))) as im:
                pixels, dims = im.tobytes(), im.size
        return frame.group(1), dims, pixels, {"ms": ms, "bytes": size}

    _inspect(wire, worker, hwnd, button, 0)
    _, full_size, _, full = grab()
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right - left, bottom - top
    region = [10, 27, 179, 105] if w > 1000 else [50, 200, 800, 750]
    x, y, r, b = region
    expected = ((r*w + 999)//1000 - x*w//1000, (b*h + 999)//1000 - y*h//1000)
    changed, unchanged = [], []
    labels = {}
    prior, initial_dims, previous, _ = grab(region=region)
    if initial_dims != expected:
        raise ProbeError("wrong_region_dimensions")
    for i in range(runs):
        _validate(worker, hwnd, button)
        marker = "W" * (2 if i % 2 else 16)
        win32gui.SetWindowText(button, marker)
        if win32gui.GetWindowText(button) != marker:
            raise ProbeError("fixture_label_not_applied")
        # The control can expose its new label before Windows repaints it. Allow
        # one redraw before checking a *stable* frame. Outside the timed call.
        win32gui.RedrawWindow(button, None, None, wc.RDW_INVALIDATE | wc.RDW_UPDATENOW)
        time.sleep(.15)
        frame, dims, pixels, metric = grab(region=region, frame=prior, wait_ms=1000)
        if dims != expected or frame == prior or pixels == previous:
            raise ProbeError(f"cropped_image_did_not_change at step {i}")
        if labels.setdefault(marker, pixels) != pixels:
            raise ProbeError(f"fixture_pixels_differ at step {i}")
        changed.append(metric)
        prior, previous = frame, pixels
        token, _, image, metric = grab(region=region, frame=prior)
        if token != frame or image is not None:
            raise ProbeError(f"duplicate_frame_not_suppressed at step {i}")
        unchanged.append(metric)
    return {"kind": "isolated_windows_images", "window_px": [w, h], "full_px": full_size, "region_px": expected,
            "fixture_rgb_sha256": [hashlib.sha256(p).hexdigest() for p in labels.values()],
            "full": full, "changed": changed, "unchanged": unchanged,
            "changed_bytes": stats([m["bytes"] for m in changed]), "unchanged_bytes": stats([m["bytes"] for m in unchanged]),
            "changed_ms": stats([m["ms"] for m in changed]), "unchanged_ms": stats([m["ms"] for m in unchanged])}


def _inside(args):
    desktop = args.private
    if not desktop.startswith("spacedive-test-") or _desktop(threading.get_native_id()) != desktop:
        raise Skip("Not on the test desktop")
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # match the observer's physical pixels
    directory = Path.cwd()
    command = args.command[1:]
    result = {"kind": "isolated_windows_inspect", "runs": args.runs,
              "setup": "MCP initialize, tools/list and manual", "control": "synthetic Win32 button"}
    with _fixture(desktop, args.large) as fixture:
        if args.images:
            with _session(command, desktop, directory) as (wire, worker, _):
                return _images(wire, worker, *fixture, args.runs)
        for reuse in ([True, False] if args.reverse else [False, True]):
            result["retained" if reuse else "restart"] = _trial(command, desktop, directory, fixture, args.runs, reuse)
    return result


def _build(command):
    files = {"exe": Path(command[1])}
    if "--dev-worker" in command:
        for name in ("perception.py", "observer.py", "behind.py", "mcp.py"):
            files[name] = Path(command[-1]) / "spacedive" / name
    return {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in files.items()}


def _outside(args, entry=__file__):
    before = _build(args.command)
    desktop = "spacedive-test-" + uuid.uuid4().hex
    # No DESKTOP_SWITCHDESKTOP access. This is a separate Win32 desktop,
    # unlike a Task View virtual desktop on which user windows may be pinned.
    isolated = win32service.CreateDesktop(desktop, 0, 0xff, None)
    job = win32job.CreateJobObject(None, desktop + "-processes")
    try:
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        si = win32process.STARTUPINFO()
        si.lpDesktop = desktop
        cmd = [sys.executable, str(Path(entry).resolve()), "--private", desktop, *sys.argv[1:]]
        with tempfile.TemporaryDirectory(prefix="sd-private-") as tmp:
            proc, thread, _, _ = win32process.CreateProcess(
                sys.executable, subprocess.list2cmdline(cmd), None, None, False,
                subprocess.CREATE_NO_WINDOW | wc.CREATE_SUSPENDED, None, tmp, si)
            try:
                win32job.AssignProcessToJobObject(job, proc)
                win32process.ResumeThread(thread)
                if win32event.WaitForSingleObject(proc, 90000 + args.runs * 20000) != wc.WAIT_OBJECT_0:
                    raise ProbeError("harness_timeout")
                if win32process.GetExitCodeProcess(proc):
                    raise ProbeError("harness_exit")
                if before != _build(args.command):
                    raise ProbeError("build_changed")
                return {"sha256": before, **json.loads(Path(tmp, "result.json").read_text("utf-8"))}
            finally:
                if win32process.GetExitCodeProcess(proc) == 259:
                    win32process.TerminateProcess(proc, 1)
                win32job.TerminateJobObject(job, 1)
                thread.Close()
                proc.Close()
    finally:
        job.Close()
        isolated.CloseDesktop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--reverse", action="store_true", help="test retained first")
    parser.add_argument("--images", action="store_true", help="verify region and repeat-frame behavior separately")
    parser.add_argument("--large", action="store_true", help="use a 2048 x 1280 synthetic window")
    parser.add_argument("--private", help=argparse.SUPPRESS)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- absolute path to spacedive-core.exe --mcp ...")
    config = parser.parse_args()
    if (sys.platform != "win32" or not 2 <= config.runs <= 100 or len(config.command) < 3 or config.command[0] != "--"
            or not Path(config.command[1]).is_absolute()):
        parser.error("requires Windows, 2 to 100 runs and -- absolute path to the MCP executable with arguments")
    try:
        output = _inside(config) if config.private else _outside(config)
    except Skip as exc:
        output = {"skipped": str(exc)}
    except ProbeError as exc:
        output = {"failed": str(exc)}
    except Exception as exc:
        import traceback
        output = {"failed": type(exc).__name__, "winerror": getattr(exc, "winerror", None),
                  "line": traceback.extract_tb(exc.__traceback__)[-1].lineno}
    if config.private:
        with Path("result.json").open("x", encoding="utf-8") as out:
            json.dump(output, out)
    else:
        print(json.dumps(output, indent=2))
        sys.exit(int("failed" in output or "skipped" in output))
