"""Opt-in, fixed Excel exercise over an existing authenticated SSH stdio connection.

The remote CLI sees one disposable synthetic operation, never execute, arbitrary
commands, local paths, a workbook handle, or a desktop. Only a fixed ticket and
a checked, synthetic result cross the relay. There is no listening server.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))            # also when run by a host with python -I
from hosting import model_name, process, receive, source_digest
from hosting_fixture import PROMPT, RESULT, ROOT, TABLE, TICKET, canonical, exited, matches_tool, run_owned, tool
from hosting_isolation import Unavailable, binary, preflight, profile, require

EXACT = "mcp__spacedive__execute_fixture"


def send(data):
    print(canonical(data), flush=True)


def one_call(folder, params, timeout=78):
    """A new gate process on the same host cannot reset the single-use marker."""
    def refused():
        return {"isError": True, "content": [{"type": "text", "text": "Stopped. No other operation is allowed."}]}

    if params.get("name") != "execute_fixture" or not matches_tool(params.get("arguments")):
        return refused()
    try:
        with (folder / "requested").open("x", encoding="ascii") as ticket:
            ticket.write(TICKET)
    except FileExistsError:
        return refused()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        answer = folder / "answer.json"
        if answer.exists():
            obj = json.loads(answer.read_text("ascii"))
            if canonical(obj) != canonical(RESULT):
                return refused()
            return {"isError": False, "content": [{"type": "text", "text": canonical(obj)}], "structuredContent": obj}
        time.sleep(.05)
    return refused()


def gate(folder):
    """Only a closed synthetic schema is advertised. Never present a general desktop tool."""
    require(folder.is_dir() and (folder / "fixture-session").is_file(), "not_fixture")
    for line in sys.stdin.buffer:
        request = json.loads(line)
        method, params = request.get("method"), request.get("params") or {}
        if "id" not in request:
            continue
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        if method == "initialize":
            reply["result"] = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                               "serverInfo": {"name": "spacedive-fixture", "version": "1"}}
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": [tool()]}
        elif method == "tools/call":
            reply["result"] = one_call(folder, params)
        else:
            reply["error"] = {"code": -32601, "message": "Unavailable"}
        send(reply)


def answer(folder):
    """Synchronous. No CLI response until after the isolated file has passed its checks."""
    send({"invoke": TICKET})
    reply = json.loads(sys.stdin.buffer.readline(4096))
    ok = canonical(reply) == canonical({"result": RESULT})
    tmp = folder / "answer.tmp"
    with tmp.open("x", encoding="ascii") as stream:
        stream.write(canonical(reply["result"] if ok else {}))
    tmp.rename(folder / "answer.json")
    return ok


def host(folder, opts, report, *, offline=False):
    exe = binary("claude")
    opts["env"]["APPDATA"] = os.environ["APPDATA"]  # native CLI login; no saved profile loaded
    report["cli"] = preflight("claude", exe, opts)
    config = folder / "synthetic.json"
    config.write_text(json.dumps({"mcpServers": {"spacedive": {
        "type": "stdio", "command": sys.executable,
        "args": ["-B", "-I", "-X", "utf8", str(Path(__file__).resolve()), "--gate", str(folder)]}}}), "utf8")
    (folder / "fixture-session").write_text("isolated", encoding="ascii")
    if offline:
        return
    args = [str(exe), "-p", "--setting-sources", "user", "--no-chrome", "--no-session-persistence",
            "--strict-mcp-config", "--mcp-config", str(config), "--tools", "ToolSearch",
            "--permission-mode", "manual", "--permission-prompts", "none", "--max-turns", "5",
            "--max-budget-usd", "0.50", "--prompt-suggestions", "false", "--output-format", "stream-json",
            "--verbose", "--allowedTools", EXACT]
    began = time.perf_counter()
    deadline = time.monotonic() + 130
    invoked = ready = False
    with process(args, opts) as wire:
        wire.proc.stdin.write(PROMPT.encode("utf8"))
        wire.proc.stdin.close()
        while True:
            require(time.monotonic() < deadline, "model_timeout")
            if ready and not invoked and (folder / "requested").exists():
                if (folder / "requested").read_text("ascii") == TICKET:
                    invoked = True
                    report["file_reply"] = answer(folder)
            try:
                line = wire.lines.get(timeout=.08)
            except queue.Empty:
                continue
            require(line, "cli_exit")
            msg = json.loads(line)
            if msg.get("type") == "system" and msg.get("subtype") == "init":
                servers = msg.get("mcp_servers", [])
                require(len(servers) == 1 and servers[0]["name"] == "spacedive" and servers[0]["status"] == "connected",
                        "wrong_mcp")
                report["model"] = model_name(msg.get("model"))
                ready = True
            if msg.get("type") == "assistant":
                for item in msg["message"].get("content", []):
                    if item.get("type") != "tool_use":
                        continue
                    name = item["name"]
                    require(name in ("ToolSearch", EXACT), "unknown_tool")
                    report["tools"].append("ToolSearch" if name == "ToolSearch" else "execute_fixture")
                    if name == EXACT:
                        supplied = item["input"]
                        report["intent_matches"] = matches_tool(supplied)
                        if not report["intent_matches"] and isinstance(supplied, dict):
                            report["mismatch_fields"] = [k for k in TABLE if canonical(supplied.get(k)) != canonical(TABLE[k])]
                            report["extra_fields"] = len(supplied.keys() - TABLE.keys())
                        report["request_ms"] = round((time.perf_counter() - began) * 1000)
            if msg.get("type") == "result":
                report["host_ms"] = round((time.perf_counter() - began) * 1000)
                report["turns"] = msg.get("num_turns")
                report["denials"] = len(msg.get("permission_denials", []))
                report["cost_usd_reported"] = msg.get("total_cost_usd")
                report["tokens"] = {k: msg["usage"][k] for k in ("input_tokens", "output_tokens",
                                    "cache_creation_input_tokens", "cache_read_input_tokens") if k in msg.get("usage", {})}
                text = str(msg.get("result", "")).replace(",", "").replace("，", "")
                report["reported_total"] = bool(re.search(r"(?<!\d)30030000(?!\d)", text))
                require(not msg.get("is_error") and msg.get("subtype") == "success", "model_error")
                require(report.get("intent_matches") and report["tools"].count("execute_fixture") == 1 and
                        report.get("file_reply") and report["reported_total"], "incomplete")
                report["passed"] = True
                return


def remote(offline=False):
    summary = {"tools": [], "passed": False}
    folder = None
    try:
        with profile(HERE.parent) as (folder, opts):
            host(folder, opts, summary, offline=offline)
    except Exception as exc:
        summary["error"] = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
    if folder:
        summary["cleaned"] = not folder.exists()
    send({"summary": summary})


def relay(peer, directory, scratch, report, core=None, *, pending_exit=None):
    require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", peer)
            and re.fullmatch(r"[a-zA-Z]:/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+", directory), "invalid_relay")
    if core is None:
        core = ROOT / "spacedive-core.exe"
        if not core.is_file():
            core = ROOT / "core/target/release/spacedive-core.exe"
    core = core.resolve(strict=True)
    require(core.name.lower() == "spacedive-core.exe", "invalid_core")
    report.update(core_sha256=hashlib.sha256(core.read_bytes()).hexdigest(), source_sha256=source_digest(ROOT))
    command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
               "-o", "ClearAllForwardings=yes", peer, "python -B -I -X utf8 " + directory + "/hosting_relay.py --remote"]
    opts = {"stderr": subprocess.DEVNULL, "creationflags": subprocess.CREATE_NO_WINDOW}
    deadline = time.monotonic() + 165
    invoked = False
    with process(command, opts) as wire:
        while True:
            event = receive(wire, deadline)
            if event == {"invoke": TICKET} and not invoked:
                invoked = True
                packet = {}
                try:
                    with tempfile.TemporaryDirectory(dir=scratch.resolve(strict=True), prefix="fixture-") as path:
                        backend = run_owned(core, Path(path), pending_exit=pending_exit)
                    report.update(backend, file_removed=not Path(path).exists())
                    require(report["file_removed"] and canonical(backend["result"]) == canonical(RESULT), "file_failed")
                    packet = {"result": backend["result"]}
                finally:
                    wire.proc.stdin.write((canonical(packet) + "\n").encode("ascii"))
                    wire.proc.stdin.flush()
            elif set(event) == {"summary"}:
                report["client"] = event["summary"]
                require(invoked and report["client"].get("passed") and report["client"].get("cleaned"), "model_failed")
                require(report["core_sha256"] == hashlib.sha256(core.read_bytes()).hexdigest()
                        and report["source_sha256"] == source_digest(ROOT), "build_changed")
                report["ok"] = True
                return
            else:
                raise Unavailable("unexpected_event")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--gate", type=Path, help=argparse.SUPPRESS)
    mode.add_argument("--remote", action="store_true", help="One real Claude turn inside the SSH pipe")
    mode.add_argument("--preflight", action="store_true", help="Check isolated client login only")
    mode.add_argument("--run-isolated", action="store_true", help="One billable turn and a disposable Excel instance")
    parser.add_argument("--peer", help="Trusted user@host already in known_hosts")
    parser.add_argument("--directory", help="Absolute path to the remote harness on that Windows host")
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--core", type=Path, help="Trusted release binary matching this source checkout")
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    if options.gate:
        gate(options.gate)
    elif options.preflight or options.remote:
        remote(options.preflight)
    else:
        if not all((options.out, options.scratch, options.peer, options.directory)) or options.out.exists():
            parser.error("requires --peer --directory --scratch and a new --out")
        data = {"kind": "fixed_synthetic_excel", "scope": "one_restricted_action", "native_comparison": False,
                "fixture_approval": True, "ok": False}
        started = time.perf_counter()
        pending = []
        try:
            relay(options.peer, options.directory, options.scratch, data, options.core, pending_exit=pending)
        except Exception as exc:
            data["error"] = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
        data["wall_ms"] = round((time.perf_counter() - started) * 1000)
        if pending:
            before = time.perf_counter()
            data["process_exited"] = len(pending) == 1 and exited(*pending[0])
            data["process_wait_ms"] = round((time.perf_counter() - before) * 1000)
            if not data["process_exited"]:
                data.update(ok=False, error="instance_exit")
        data["wall_including_exit_ms"] = round((time.perf_counter() - started) * 1000)
        with options.out.open("x", encoding="utf8") as stream:
            json.dump(data, stream, indent=2)
        print(json.dumps(data))
        sys.exit(int(not data["ok"]))
