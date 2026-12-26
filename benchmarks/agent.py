"""Reproducible spacedive MCP wire timings and task reports. See README.md."""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

if __package__:
    from .agent_report import report, stats
else:
    from agent_report import report, stats

VERSION = "2025-06-18"
LIMIT = 1024 * 1024


class ProbeError(Exception):
    pass


def _own_tree(proc):
    """Stop just our MCP child and any helpers it launched, including on timeout."""
    if os.name != "nt":
        def stop():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        return stop

    import ctypes as c
    from ctypes import wintypes as w

    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    if not k.AssignProcessToJobObject(job, int(proc._handle)):
        reason = c.get_last_error()
        k.CloseHandle(job)
        raise c.WinError(reason)

    def stop():
        try:
            if not k.TerminateJobObject(job, 1):
                raise c.WinError(c.get_last_error())
        finally:
            k.CloseHandle(job)
    return stop


class Wire:
    def __init__(self, proc, timeout):
        self.proc = proc
        self.timeout = timeout
        self.seq = 0
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._listen, daemon=True)
        self.reader.start()

    def _listen(self):
        try:
            while line := self.proc.stdout.readline(LIMIT + 1):
                self.lines.put(line)
                if len(line) > LIMIT or self.lines.qsize() > 64:
                    break
        finally:
            self.lines.put(None)

    def send(self, method, params, *, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self.seq += 1
            msg["id"] = self.seq
        self.proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method, params=None):
        start = time.perf_counter()
        self.send(method, params or {})
        while True:
            try:
                left = self.timeout - (time.perf_counter() - start)
                if left <= 0:
                    raise queue.Empty
                line = self.lines.get(timeout=left)
            except queue.Empty:
                raise ProbeError("timeout") from None
            if not line:
                raise ProbeError("closed")
            if len(line) > LIMIT:
                raise ProbeError("reply_too_large")
            msg = json.loads(line.decode("utf-8"))
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                raise ProbeError("bad_jsonrpc")
            if "id" not in msg and msg.get("method", "").startswith("notifications/"):
                continue
            if type(msg.get("id")) is not int or msg["id"] != self.seq:
                raise ProbeError("wrong_id")
            if "error" in msg:
                raise ProbeError("rpc_error")
            result = msg.get("result")
            if not isinstance(result, dict):
                raise ProbeError("missing_result")
            return result, (time.perf_counter() - start) * 1000, len(line)


def _probe(p, row, start, timeout, warm, tool, required):
    row["stage"] = "setup"
    stop = _own_tree(p)
    wire = None
    try:
        wire = Wire(p, timeout)
        row["stage"] = "initialize"
        hello, _, row["initialize_bytes"] = wire.call("initialize", {
            "capabilities": {}, "protocolVersion": VERSION,
            "clientInfo": {"name": "spacedive-probe", "version": "1"}})
        row["initialize_ms"] = (time.perf_counter() - start) * 1000
        if (hello.get("protocolVersion") != VERSION or "tools" not in hello.get("capabilities", {})
                or not hello.get("serverInfo", {}).get("name")):
            raise ProbeError("bad_initialize")
        row["version"] = hello["serverInfo"]["version"]
        wire.send("notifications/initialized", {}, notify=True)
        row["stage"] = "tools/list"
        catalog, _, row["catalog_bytes"] = wire.call("tools/list")
        row["ready_ms"] = (time.perf_counter() - start) * 1000
        names = []
        for obj in catalog["tools"]:
            if not obj["name"] or obj["inputSchema"].get("type") != "object":
                raise ProbeError("bad_tool")
            names.append(obj["name"])
        if not names or len(names) != len(set(names)) or not set(required).issubset(names):
            raise ProbeError("missing_or_duplicate_tool")
        row["tools"] = names
        if tool != "none":
            if tool not in names:
                raise ProbeError("missing_read_tool")
            for i in range(warm + 1):
                row["stage"] = "first_call" if not i else "warm_call"
                result, ms, size = wire.call("tools/call", {"name": tool, "arguments": {}})
                if result.get("isError") or not any(
                        b.get("type") == "text" and b.get("text") for b in result["content"]):
                    raise ProbeError("bad_tool_reply")
                if not i:
                    row["first_call_ms"], row["reply_bytes"] = ms, size
                    row["first_result_ms"] = (time.perf_counter() - start) * 1000
                else:
                    row.setdefault("warm_call_ms", []).append(ms)
        row["stage"] = "ping"
        row["ping_ms"] = [wire.call("ping")[1] for _ in range(warm)]
        row["stage"] = "shutdown"
        p.stdin.close()
        if p.wait(timeout=timeout):
            raise ProbeError("nonzero_exit")
    finally:
        stop()
        if wire:
            wire.reader.join(1)


def sample(command, timeout=10, warm=3, tool="manual", required=()):
    if tool not in {"manual", "capabilities", "none"}:
        raise ValueError("Only a read-only metadata tool may be probed")
    row = {"stage": "spawn", "ok": False}
    with tempfile.TemporaryDirectory(prefix="sd-probe-") as tmp:
        env = {**os.environ, "SPACEDIVE_NOTES": str(Path(tmp) / "notes.json"),
               "SPACEDIVE_LOGBOOK": str(Path(tmp) / "logbook"),
               "LOCALAPPDATA": tmp}
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        start = time.perf_counter()
        try:
            with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, **flags) as proc:
                try:
                    _probe(proc, row, start, timeout, warm, tool, required)
                finally:
                    if proc.poll() is None:
                        proc.kill()
            row["ok"] = True
        except ProbeError as exc:
            row["error"] = str(exc)
        except subprocess.TimeoutExpired:
            row["error"] = "timeout"
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            row["error"] = type(exc).__name__
        row["elapsed_ms"] = (time.perf_counter() - start) * 1000
    return row


def probe(command, *, runs=10, warm=3, timeout=10, tool="manual", required=()):
    if not (runs > 0 and warm > 0 and math.isfinite(timeout) and timeout > 0):
        raise ValueError("runs, warm and timeout must be positive")
    samples = [sample(command, timeout, warm, tool, required) for _ in range(runs)]
    valid = [r for r in samples if r["ok"]]
    metrics = {}
    for key in ("initialize_ms", "ready_ms", "first_result_ms", "first_call_ms", "warm_call_ms", "ping_ms",
                "initialize_bytes", "catalog_bytes", "reply_bytes"):
        observations = [v for r in valid if key in r for v in (r[key] if isinstance(r[key], list) else [r[key]])]
        if observations:
            metrics[key] = stats(observations)
    return {"kind": "stdio", "protocol": VERSION, "platform": sys.platform, "tool": tool, "runs": runs,
            "warm": warm, "timeout_seconds": timeout, "ok": len(valid), "failed": runs - len(valid),
            "metrics": metrics, "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="mode", required=True)
    p = subs.add_parser("probe", help="fresh-process startup and warm stdio timings")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--warm", type=int, default=3)
    p.add_argument("--timeout", type=float, default=10, help="seconds per request or shutdown")
    p.add_argument("--tool", choices=("manual", "capabilities", "none"), default="manual")
    p.add_argument("--require", action="append", default=[], metavar="TOOL")
    p.add_argument("--artifact", type=Path, help="optional package file whose size should be measured")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- executable [args ...]")
    r = subs.add_parser("report", help="score de-identified, independently checked task traces")
    r.add_argument("records", type=Path)
    for sub in (p, r):
        sub.add_argument("--out", type=Path, help="write a new JSON file instead of stdout")

    args = parser.parse_args()
    try:
        if args.mode == "probe":
            if len(args.command) < 2 or args.command[0] != "--":
                parser.error("expected -- executable [args ...]")
            result = probe(args.command[1:], runs=args.runs, warm=args.warm, timeout=args.timeout,
                           tool=args.tool, required=args.require)
            if args.artifact:
                result["artifact_bytes"] = args.artifact.stat().st_size
        else:
            with args.records.open(encoding="utf-8-sig") as stream:
                result = report(stream)
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        if args.out:
            with args.out.open("x", encoding="utf-8") as out:
                out.write(encoded)
        else:
            sys.stdout.buffer.write(encoded.encode("utf-8"))
        return int(args.mode == "probe" and result["failed"] > 0)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
