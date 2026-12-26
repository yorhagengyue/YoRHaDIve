"""Packaged Windows core. Verify two clients share one host without sharing tasks, workers or authorization.

Requires psutil. Does not look at windows, open files in apps or exercise input.
Run python benchmarks/shared.py --core X:/path/to/spacedive-core.exe
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent import Wire, VERSION, ProbeError

if sys.platform == "win32":
    import psutil


def require(ok, message):
    if not ok:
        raise ProbeError(message)


@contextlib.contextmanager
def client(exe, profile, slot):
    env = dict(os.environ, LOCALAPPDATA=str(profile), USERPROFILE=str(profile),
               SPACEDIVE_CORE_MODE="shared", SPACEDIVE_ROUTE="prefer")
    before = time.perf_counter()
    with subprocess.Popen([exe, "--mcp", "--client", slot], env=env, cwd=profile, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as p:
        wire = Wire(p, 10)
        try:
            wire.call("initialize", {"protocolVersion": VERSION, "capabilities": {}, "clientInfo": {"name": "other", "version": "1"}})
            wire.send("notifications/initialized", {}, notify=True)
            wire.call("tools/list")
            wire.ready = round((time.perf_counter() - before) * 1000, 2)
            require(info(wire)["shared"] is True and info(wire)["client"] == slot, "client_identity")
            yield wire
        finally:
            p.stdin.close()
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                raise ProbeError("proxy_cleanup") from None
            wire.reader.join(1)
            require(not p.returncode, "proxy_failed")


def call(wire, tool, **args):
    return wire.call("tools/call", {"name": tool, "arguments": args})[0]


def info(wire):
    return json.loads(call(wire, "capabilities")["content"][0]["text"])


def preview(wire, start="G1"):
    return call(wire, "excel_preview", request="Plan a copy", table={"workbook": "Book1", "sheet": "Sheet1",
        "start": start, "source": "A1:D15", "sum_by": 4})


def verify(exe, profile, check_idle=False):
    scope = profile / "spacedive"
    scope.mkdir()
    config = scope / "access.json"
    config.write_text('{"clients":{"claude":{"read_only":true,"deny_tools":["excel_preview","manual"]}}}', encoding="utf8")
    with client(exe, profile, "codex") as a:
        children = [p for p in psutil.Process(a.proc.pid).children() if p.name().casefold() == exe.name.casefold()]
        require(len(children) == 1, "first_host")
        engine = children[0]
        require(Path(engine.cwd()).samefile(exe.parent), "client_directory_retained")
        with client(exe, profile, "claude") as b:
            require(not any(p.name().casefold() == exe.name.casefold()
                            for p in psutil.Process(b.proc.pid).children()), "duplicate_host")
            idle = round(engine.memory_info().rss / 2**20, 3)
            require(preview(a)["structuredContent"]["range"] == "G1:J16", "range")
            require(preview(b)["isError"] and call(b, "manual")["isError"], "scope")
            require(not info(a)["worker_started"] and not info(b)["worker_started"], "eager_python")
            # The restriction takes effect live, and the actual client name,
            # never clientInfo supplied by a model, selects the slot.
            config.write_text('{"clients":{"codex":{"deny_tools":["excel_preview"]}}}', encoding="utf8")
            require(preview(a)["isError"] and not preview(b)["isError"], "live_permissions")
            config.write_text('{}', encoding="utf8")
            require(call(b, "status")["structuredContent"]["status"] == "idle" or
                    call(b, "status")["structuredContent"]["status"] == "inspect_before_retry", "status")
            a.send("tools/call", {"name": "manual", "arguments": {}})
            a.send("notifications/cancelled", {"requestId": a.seq}, notify=True)
            require(call(a, "status")["structuredContent"]["status"] == "cancelled", "cancel_a")
            require(call(b, "status")["structuredContent"]["status"] != "cancelled", "leaked_cancel")
            if (exe.parent / "runtime/python.exe").exists():
                require("# Commands" in call(b, "manual")["content"][0]["text"], "worker_b")
                require(info(b)["worker_started"] and not info(a)["worker_started"], "worker_isolation")
            else:
                raise ProbeError("requires_packaged_worker")
            def multiple(wire, column):
                for _ in range(15):
                    require(preview(wire, column+"1")["structuredContent"]["range"].startswith(column+"1:"), "mixed_reply")
            with ThreadPoolExecutor(2) as pool:
                calls = [pool.submit(multiple, a, "K"), pool.submit(multiple, b, "U")]
                for future in calls:
                    future.result(20)
            require(engine.is_running(), "exit_early")
            extra = {}
            if check_idle:
                children = [p for p in engine.children() if p.name().casefold() == "python.exe"]
                require(len(children) == 1, "missing_worker")
                start = time.perf_counter()
                while info(b)["worker_started"] and time.perf_counter() - start < 55:
                    time.sleep(1)
                elapsed = time.perf_counter() - start
                require(not info(b)["worker_started"] and not children[0].is_running(), "dormant_worker")
                resident = [engine, psutil.Process(a.proc.pid), psutil.Process(b.proc.pid)]
                extra = {"released_after_s": round(elapsed, 2),
                         "idle_rss_engine_and_two_clients_mib": round(sum(p.memory_info().rss for p in resident)/2**20, 2)}
                require(not preview(a)["isError"] and not info(a)["worker_started"], "poll_restarted_worker")
                require("# Commands" in call(b, "manual")["content"][0]["text"] and info(b)["worker_started"], "restart")
                extra["restart"] = True
            data = {**extra, "first_ms": a.ready, "additional_ms": b.ready, "idle_engine_mib": idle, "concurrent_previews": 30}
        require(engine.is_running() and info(a)["shared"] and not preview(a)["isError"], "lost_peer")
    try:
        engine.wait(6)
    except psutil.TimeoutExpired:
        raise ProbeError("idle_runtime_left") from None
    return dict(data, ok=True, clean_exit=True, private_tasks=True, live_revocation=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--check-idle", action="store_true", help="Verify 45 s retirement and lazy relaunch")
    args = parser.parse_args()
    if sys.platform != "win32" or not args.core.is_file():
        parser.error("Needs a Windows build of the packaged Core")
    with tempfile.TemporaryDirectory(prefix="sd-shared-") as folder:
        data = verify(args.core.resolve(), Path(folder), args.check_idle)
    print(json.dumps(data))


if __name__ == "__main__":
    main()
