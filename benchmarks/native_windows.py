"""Native observation benchmark on a private, never activated Windows desktop.

Build cargo build --release --locked and cargo build --release --example
spacedive-fixture --locked in core/. Requires psutil and pywin32 for isolation.
No real windows or input devices. Never attempt to switch desktops.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from agent import Wire, VERSION, ProbeError
from agent_report import stats
from repeated import _outside, _desktop, Skip

HERE = Path(__file__).resolve().parents[1] / "core/target/release"
APP = "spacedive-fixture"


def require(ok, message):
    if not ok:
        raise ProbeError(message)


@contextlib.contextmanager
def child(command):
    # A packaged Core would otherwise start a broker. This benchmark verifies
    # direct reads in one native process. shared.py covers broker behavior.
    env = {**os.environ, "LOCALAPPDATA": str(Path.cwd() / "test-user"), "SPACEDIVE_CORE_MODE": "standalone"}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW, env=env) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            require(proc.returncode == 0, "child_failed")


def check(args):
    import psutil
    require(args.private.startswith("spacedive-test-") and _desktop(threading.get_native_id()) == args.private, "isolation")
    latencies, cold, sizes = [], [], []
    with child([args.fixture, args.private]) as fixture:
        require(fixture.stdout.readline().strip() == b"ready", "fixture_not_ready")

        def change(label):
            fixture.stdin.write((label + "\n").encode())
            fixture.stdin.flush()
            require(fixture.stdout.readline().strip() == b"changed", "fixture_stopped")

        for run in range(args.runs):
            started = time.perf_counter()
            with child([args.core, "--mcp", "--client", "sdk"]) as proc:
                wire = Wire(proc, 15)
                wire.call("initialize", {"protocolVersion": VERSION, "clientInfo": {"name": "local-bench", "version": "1"}, "capabilities": {}})
                wire.send("notifications/initialized", {}, notify=True)
                catalog, _, _ = wire.call("tools/list")
                require("observe" in [t["name"] for t in catalog["tools"]], "native_tool_missing")
                # This process has no Python worker. Confirm its main thread is isolated.
                tid = psutil.Process(proc.pid).threads()[0].id
                require(_desktop(tid) == args.private, "server_desktop")

                def observe(label, wait=0):
                    answer, ms, n = wire.call("tools/call", {"name": "observe",
                        "arguments": {"app": APP, "control": label, "wait_ms": wait}})
                    require(answer.get("isError") is False, "native_error_" + answer["content"][0]["text"][:110])
                    data = answer["structuredContent"]
                    require(data["visible"] and data["matched"] and data["enabled"], "missed_control")
                    return ms, n

                observe("Ready")
                cold.append((time.perf_counter() - started) * 1000)
                for j in range(6):
                    expected = f"Button_{run}_{j}"
                    change(expected)
                    ms, n = observe(expected)
                    latencies.append(ms)
                    sizes.append(n)
                # Change a label after the observer starts. No mouse or keyboard.
                thread = threading.Timer(.080, change, ["Ready"])
                thread.start()
                try:
                    delay, _ = observe("Ready", 1500)
                finally:
                    thread.join()
                require(45 <= delay <= 1750, "event_wait")
                caps = wire.call("tools/call", {"name": "capabilities", "arguments": {}})[0]
                require(json.loads(caps["content"][0]["text"])["worker_started"] is False, "python_loaded")
                children = [child.name().casefold() for child in psutil.Process(proc.pid).children()]
                require(all(name in {"conhost.exe", "openconsole.exe"} for name in children), "unexpected_worker_" + ",".join(children))
                if args.workflows:
                    verify_flow(wire, change)
                policy = Path("test-user") / "spacedive/access.json"
                policy.parent.mkdir(exist_ok=True, parents=True)
                with policy.open("x", encoding="utf8") as f:
                    json.dump({"clients": {"sdk": {"closed": [APP + ".exe"]}}}, f)
                answer = wire.call("tools/call", {"name": "observe", "arguments": {"app": APP}})[0]
                require(answer.get("isError") is True, "policy_ignored")
                policy.unlink()

    return {"kind": "isolated_native_windows", "runs": args.runs, "cold_including_initialize_list_ms": stats(cold),
            "warm_ms": stats(latencies), "response_bytes": stats(sizes), "matched": len(latencies) + len(cold) * 2,
            "python_loaded": False, "access_revoked": True, "workflows": args.workflows,
            "fixture_sha256": hashlib.sha256(args.fixture.read_bytes()).hexdigest()}


def verify_flow(wire, change):
    def run(tool="workflow", expected=False, **args):
        response = wire.call("tools/call", {"name": tool, "arguments": args})[0]
        require(response.get("isError") == expected, "invalid_flow_status_" + tool)
        return response.get("structuredContent", {})

    ready = {"app": APP, "control": "Ready"}
    missing = {"app": APP, "control": "Next"}
    completed = run(checks=[dict(ready, repeat=3), dict(missing, on_miss="continue"), ready], remember=True)
    require(completed["status"] == "verified" and completed["attempts"] == 5 and
            completed["completed_checks"] == 3 and completed["optional_misses"] == 1, "flow_repetition")
    require(run(reuse=completed["task"])["status"] == "verified", "reuse")
    skipped = run(checks=[dict(missing, on_miss="skip_action")], request="preview", action={
        "tool": "execute", "arguments": {"mode": "preview", "table": {
            "workbook": "Book1", "sheet": "Sheet1", "start": "F2", "source": "A1:D3"}}})
    require(skipped["status"] == "condition_skipped" and not skipped["action_dispatched"], "missed_branch")
    paused = run(checks=[ready, dict(missing, wait_ms=100)], expected=True)
    require(paused["status"] == "waiting_for_condition" and paused["completed_checks"] == 1, "checkpoint")
    # Re-read earlier guards on resume. A stale first success must not authorize a later action.
    change("Next")
    paused = run(resume=paused["task"], expected=True)
    require(paused["completed_checks"] == 0, "expired_guard")
    paused = run(checks=[ready], expected=True)
    change("Ready")
    require(run(resume=paused["task"])["status"] == "verified", "resume")
    started = run(checks=[dict(missing, wait_ms=4000)], background=True)
    task = started["task"]
    require(run("status", task=task)["status"] == "running", "background")
    run("cancel", expected=True, task=task+1)
    require(run("cancel", task=task)["status"] == "cancelled", "cancel")
    require(run("status", task=task)["status"] == "cancelled", "cancel_status")
    require(run(checks=[ready])["status"] == "verified", "recovery")
    caps = wire.call("tools/call", {"name": "capabilities", "arguments": {}})[0]
    require(json.loads(caps["content"][0]["text"])["worker_started"] is False, "workflow_started_python")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", help=argparse.SUPPRESS)
    parser.add_argument("--runs", default=5, type=int)
    parser.add_argument("--core", type=Path, default=HERE / "spacedive-core.exe")
    parser.add_argument("--fixture", type=Path, default=HERE / "examples/spacedive-fixture.exe")
    parser.add_argument("--workflows", action="store_true")
    args = parser.parse_args()
    if sys.platform != "win32" or not args.core.is_absolute() or not args.fixture.is_absolute() or not 1 <= args.runs <= 100:
        parser.error("Requires Windows, absolute paths, 1–100 runs.")
    args.command = ["--", str(args.core), "--mcp"]
    try:
        result = check(args) if args.private else _outside(args, __file__)
    except (Skip, ProbeError) as e:
        result = {"failed": str(e)}
    if args.private:
        with open("result.json", "x", encoding="utf8") as out:
            json.dump(result, out)
    else:
        print(json.dumps(result, indent=2))
        return int("failed" in result)


if __name__ == "__main__":
    sys.exit(main())
