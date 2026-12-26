"""Compare packaged routes against the same changing Win32 button.

No model, desktop switch, user file or input. Pass unzipped baseline and release
Windows MCP bundles as --old and --new. Each trial starts one clean server.
The measured question is whether the expected button is visible. The
different replies include different amounts of additional information.
"""
from __future__ import annotations

import argparse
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


def check_catalog(names, *, baseline, native):
    """All backends report 2.3.0. Only the Rust frontend exposes observe."""
    if ("inspect" in names) == baseline or ("observe" in names) != native or (baseline and native):
        raise ProbeError("baseline_or_release")


def stamp(folder):
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
            for name in ("runtime/python.exe", "spacedive/mcp.py", "spacedive/perception.py")}


def measure(c):
    import psutil
    import win32gui
    import win32process
    from native_windows import APP, child, require
    from repeated import _desktop

    require(c.private.startswith("spacedive-test-") and _desktop(threading.get_native_id()) == c.private,
            "non_input_desktop_required")
    require(not win32gui.GetForegroundWindow(), "unexpected_foreground")
    old = [c.old / "runtime/python.exe", "-I", "-B", "-X", "utf8", "-m", "spacedive.mcp"]
    new = [c.new / "runtime/python.exe", *old[1:]]
    rust = [c.new / "spacedive-core.exe", "--mcp"]
    routes = [("baseline_python_look", old, "look"),
              ("release_python_look", new, "look"),
              ("release_rust_look", rust, "look"),
              ("release_python_inspect", new, "inspect"),
              ("release_rust_inspect", rust, "inspect"),
              ("release_rust_observe", rust, "observe")]
    data = {k: {field: [] for field in ("list_ms", "list_bytes", "to_answer_ms", "first_bytes", "warm_ms", "warm_bytes")}
            for k, *_ in routes}
    with child([c.fixture, c.private]) as fx:
        require(fx.stdout.readline().strip() == b"ready", "fixture")
        hwnd = win32gui.FindWindow("Static", "Synthetic fixture")
        require(hwnd and win32process.GetWindowThreadProcessId(hwnd)[1] == fx.pid, "fixture_pid")

        def check(proc):
            tid = psutil.Process(proc.pid).threads()[0].id
            require(_desktop(tid) == c.private and not win32gui.GetForegroundWindow(), "desktop_changed")
            require(win32process.GetWindowThreadProcessId(hwnd)[1] == fx.pid, "owner_changed")

        def probe(name, command, tool, trial):
            record = data[name]
            profile = Path.cwd() / f"{name}-{trial}"
            profile.mkdir()
            env = {**os.environ, "SPACEDIVE_CORE_MODE": "standalone", "LOCALAPPDATA": str(profile),
                   "SPACEDIVE_NOTES": str(profile / "notes.json"), "SPACEDIVE_LOGBOOK": str(profile / "logs"),
                   "SPACEDIVE_LOCK": str(profile / "desktop-lock"), "APPDATA": str(profile),
                   "USERPROFILE": str(profile), "HOME": str(profile)}
            begin = time.perf_counter()
            with subprocess.Popen(command, cwd=profile, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                try:
                    wire = Wire(proc, 15)
                    hello, _, _ = wire.call("initialize", {"protocolVersion": VERSION,
                        "clientInfo": {"name": "comparison", "version": "1"}, "capabilities": {}})
                    wire.send("notifications/initialized", {}, notify=True)
                    tools, _, size = wire.call("tools/list")
                    record["list_ms"].append((time.perf_counter() - begin) * 1000)
                    record["list_bytes"].append(size)
                    require(hello["serverInfo"]["version"] == "2.3.0", "version")
                    names = {t["name"] for t in tools["tools"]}
                    check_catalog(names, baseline=command is old, native=command is rust)
                    require(tool in names, "tool_" + tool)
                    check(proc)
                    for n in range(c.samples + 1):
                        marker = f"Ready{trial:02d}Sample{n:02d}Via{routes.index((name,command,tool))}"
                        fx.stdin.write((marker + "\n").encode("ascii"))
                        fx.stdin.flush()
                        require(fx.stdout.readline().strip() == b"changed", "fixture_control")
                        params = {"app": APP}
                        if tool == "observe":
                            params["control"] = marker
                        reply, elapsed, size = wire.call("tools/call", {"name": tool, "arguments": params})
                        if tool == "observe":
                            details = reply.get("structuredContent", {})
                            verified = details.get("visible") and details.get("matched") and details.get("enabled")
                        else:
                            verified = any(marker in item.get("text", "") for item in reply["content"])
                        require(not reply.get("isError") and verified, f"unverified_{name}_trial{trial}_step{n}")
                        check(proc)
                        if n == 0:
                            record["to_answer_ms"].append((time.perf_counter() - begin) * 1000)
                            record["first_bytes"].append(size)
                        else:
                            record["warm_ms"].append(elapsed)
                            record["warm_bytes"].append(size)
                finally:
                    proc.stdin.close()
                    try:
                        proc.wait(10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                require(proc.returncode == 0, "worker_exit")

        for trial in range(c.runs):
            for name, cmd, tool in (routes if trial % 2 == 0 else list(reversed(routes))):
                probe(name, cmd, tool, trial)
    return {"kind": "same_button_packaged_backends", "desktop": "non_input", "models": 0,
            "old": stamp(c.old), "new": stamp(c.new), "rounds": c.runs, "warm_reads_each": c.samples,
            "verified": c.runs * (c.samples + 1) * len(routes),
            "routes": {name: {k: stats(values) for k, values in record.items()} for name, record in data.items()},
            "samples": data}


def main():
    from native_windows import HERE
    from repeated import _outside, Skip

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--old", type=Path, required=True)
    ap.add_argument("--new", type=Path, required=True)
    ap.add_argument("--private", help=argparse.SUPPRESS)
    ap.add_argument("--fixture", type=Path, default=HERE / "examples/spacedive-fixture.exe")
    ap.add_argument("--runs", type=int, default=6)
    ap.add_argument("--samples", type=int, default=5)
    c = ap.parse_args()
    if (sys.platform != "win32" or not all(p.is_absolute() and p.exists() for p in (c.old, c.new, c.fixture))
            or not 1 <= c.runs <= 25 or not 1 <= c.samples <= 20):
        ap.error("Requires Windows, absolute paths, 1–25 rounds and 1–20 warm reads.")
    c.command = ["--", str(c.new / "spacedive-core.exe"), "--mcp"]
    try:
        report = measure(c) if c.private else _outside(c, __file__)
    except (ProbeError, Skip) as e:
        report = {"failed": str(e)}
    if c.private:
        with open("result.json", "x", encoding="utf8") as f:
            json.dump(report, f)
    else:
        print(json.dumps(report, indent=2))
        return int("failed" in report)


if __name__ == "__main__":
    raise SystemExit(main())
