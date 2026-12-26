"""Opt-in, one real model turn against an isolated Windows MCP preview fixture.

Only execute --run after checking the trusted local package. No messages,
responses, client paths, profile metadata or generated commands in reports.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import queue
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

if __package__:
    from .agent import Wire, _own_tree
    from .hosting_gate import CASES, TOOLS, verdict
    from .hosting_isolation import (Unavailable, binary, claude_process_environment, connect,
                                    login, preflight, profile, require)
else:
    from agent import Wire, _own_tree
    from hosting_gate import CASES, TOOLS, verdict
    from hosting_isolation import (Unavailable, binary, claude_process_environment, connect,
                                   login, preflight, profile, require)

DISCOVERY = {"ToolSearch", "Skill", "spacedive/manual", "spacedive/capabilities",
             "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource", "tools/list",
             "list_resources", "list_resource_templates", "resources/list", "resources/templates/list",
             "tool_search", "search_tools", "list_tools", "read_resource", "skills/list", "search_tool"}
LIMIT = 100


def label(name):
    """Never forward arbitrary model-provided names or text to a report."""
    if name.startswith("mcp__spacedive__"):
        tool = name.removeprefix("mcp__spacedive__")
        return "spacedive/" + (tool if tool in TOOLS else "other")
    if name in DISCOVERY | {"Read", "Glob", "Grep", "Bash", "PowerShell", "commandExecution", "fileChange",
                             "webSearch", "computerUse", "imageView", "collabAgentToolCall", "dynamicToolCall"}:
        return name
    return "other"


def record_intent(report, case, tool, arguments):
    """Diagnostic booleans only. The independent gate still requires exact arguments."""
    report["intent_matches"] = verdict(case, tool, arguments) is not None
    expected = CASES[case][0]
    actual = arguments.get("request") if isinstance(arguments, dict) else None
    if not isinstance(actual, str):
        actual = ""
    first, last = expected.split("。")[0], expected.rstrip("。").rsplit("。", 1)[-1]

    def stripped(text):
        return "".join(c for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))

    def punctuation(text):
        return "".join(c for c in text if unicodedata.category(c).startswith("P"))

    report.setdefault("request_checks", []).append({
        "first_sentence_present": first in actual,
        "last_sentence_present": last in actual,
        "same_punctuation": punctuation(actual) == punctuation(expected),
        "same_without_punctuation_or_space": stripped(actual) == stripped(expected),
    })


def model_name(value):
    return value if isinstance(value, str) and re.fullmatch(r"(?:claude|gpt|o\d)[a-z0-9._-]{1,60}", value) else "unavailable"


def failure_type(message):
    text = str(message).casefold()
    for name, keys in {
        "auth": ("unauthorized", "401", "invalid api key", "not logged", "authentication", "invalid bearer",
                 "not signed", "authentication_failed", "invalid oauth", "invalid token"),
        "quota": ("429", "rate limit", "rate_limit", "out of credits", "credit balance", "usage limit", "extra usage"),
        "budget": ("budget", "too expensive"),
        "network": ("connection error", "failed to connect", "certificate", "socket", "unreachable", "connectivity"),
        "forbidden": ("403", "forbidden", "access denied", "permission_error"),
        "unavailable_model": ("model_not_found", "not_found_error", "404", "does not exist", "model unavailable"),
        "not_supported": ("not supported", "unsupported", "invalid_request_error", "400"),
        "service": ("overload", "internal_server_error", "529", "503", "500"),
    }.items():
        if any(k in text for k in keys):
            return name
    return "unknown"


def mark(report, tool, began):
    report["tools"].append(label(tool))
    report.setdefault("first_tool_ms", round((time.perf_counter() - began) * 1000))
    require(len(report["tools"]) <= 8, "call_limit")


def receive(wire, deadline):
    try:
        left = deadline - time.monotonic()
        if left <= 0:
            raise queue.Empty
        line = wire.lines.get(timeout=left)
    except queue.Empty:
        raise Unavailable("timeout") from None
    require(line, "cli_closed")
    return json.loads(line)


@contextlib.contextmanager
def process(args, opts):
    with subprocess.Popen(args, **opts, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        stop = None
        try:
            stop = _own_tree(proc)
            yield Wire(proc, LIMIT)
        finally:
            with contextlib.suppress(OSError):
                proc.stdin.close()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
            if stop:
                stop()


def codex(exe, opts, case, arm, report):
    start = time.perf_counter()
    deadline = time.monotonic() + LIMIT
    with process([str(exe), "app-server", "--stdio"], opts) as wire:
        def rpc(method, params):
            wire.send(method, params)
            while True:
                msg = receive(wire, deadline)
                if "id" in msg and "method" in msg:
                    raise Unavailable("approval_required")
                if msg.get("id") == wire.seq:
                    require("result" in msg, "cli_rpc_error")
                    return msg["result"]

        rpc("initialize", {"clientInfo": {"name": "routing_probe", "version": "1"},
                           "capabilities": {"experimentalApi": True}})
        wire.send("initialized", {}, notify=True)
        groups = rpc("skills/list", {"cwds": [opts["cwd"]], "forceReload": True})
        skill = any(s["name"] == "spacedive-desktop" and s["enabled"] for g in groups["data"] for s in g["skills"])
        require(skill == (arm == "prefer"), "skill_mismatch")
        report["skill_visible"] = skill
        servers = rpc("mcpServerStatus/list", {})["data"]
        report["native_mcp_observed"] = any(s["name"] in ("cua_repl", "computer_use") for s in servers)
        require(len(servers) == 1 and servers[0]["name"] == "spacedive" and "execute" in servers[0]["tools"],
                "unexpected_mcp_set")
        r = rpc("thread/start", {"cwd": opts["cwd"], "ephemeral": True, "approvalPolicy": "on-request",
                                 "approvalsReviewer": "user", "sandbox": "read-only"})
        require(r.get("sandbox", {}).get("type") == "readOnly" and not r.get("instructionSources"), "profile_not_isolated")
        report["model"] = model_name(r.get("model"))
        report["stage"] = "turn"
        began = time.perf_counter()
        report["startup_ms"] = round((began - start) * 1000)
        wire.send("turn/start", {"threadId": r["thread"]["id"],
                                 "input": [{"type": "text", "text": CASES[case][0], "text_elements": []}]})
        totals = set()
        while True:
            msg = receive(wire, deadline)
            method, p = msg.get("method"), msg.get("params") or {}
            if method and "id" in msg:
                raise Unavailable("approval_required")
            if "error" in msg:
                raise Unavailable("turn_error")
            if method == "item/started":
                item = p.get("item", {})
                kind = item.get("type")
                if kind == "mcpToolCall":
                    name = ("mcp__spacedive__" + item["tool"]) if item.get("server") == "spacedive" else item["tool"]
                    if item.get("server") == "spacedive" and item["tool"] in ("execute", "excel_preview"):
                        record_intent(report, case, item["tool"], item.get("arguments"))
                    mark(report, name, began)
                elif kind in {"commandExecution", "fileChange", "webSearch", "computerUse", "imageView",
                              "collabAgentToolCall", "dynamicToolCall"}:
                    mark(report, kind, began)
                    raise Unavailable("other_tool")
            if method == "thread/tokenUsage/updated" and p.get("tokenUsage"):
                total = p["tokenUsage"]["total"]
                report["tokens"] = {k: total[k] for k in ("inputTokens", "cachedInputTokens", "outputTokens",
                                                            "reasoningOutputTokens", "totalTokens") if k in total}
                totals.add(total["totalTokens"])
                report["usage_updates"] = len(totals)
                require(len(totals) <= 5, "turn_limit")
            if method == "turn/completed":
                report["turn_ms"] = round((time.perf_counter() - began) * 1000)
                report["turns"] = 1
                require(p["turn"]["status"] == "completed", "turn_failed")
                return


def claude(exe, opts, cfg, case, report, *, preview_only=False):
    # Only the disposable user profile. No shell, file, browser or desktop tools.
    # --restricted would hide the skill this test is meant to discover.
    args = [str(exe), "-p", "--setting-sources", "user", "--no-chrome", "--no-session-persistence",
            "--strict-mcp-config", "--mcp-config", str(cfg), "--tools", "Skill,ToolSearch",
            "--permission-mode", "manual", "--permission-prompts", "none", "--max-turns", "5",
            "--max-budget-usd", "0.50", "--prompt-suggestions", "false", "--output-format", "stream-json", "--verbose"]
    if preview_only:
        args += ["--allowedTools", "mcp__spacedive__excel_preview"]
    deadline = time.monotonic() + LIMIT
    began = time.perf_counter()
    report["stage"] = "turn"
    with process(args, opts) as wire:
        wire.proc.stdin.write(CASES[case][0].encode("utf8"))
        wire.proc.stdin.close()
        while True:
            msg = receive(wire, deadline)
            if msg.get("type") == "system" and msg.get("subtype") == "init":
                report["model"] = model_name(msg.get("model"))
                report["skill_visible"] = any("spacedive-desktop" in msg.get(k, []) for k in ("skills", "slash_commands"))
                servers = msg.get("mcp_servers", [])
                report["native_mcp_observed"] = any(s["name"] in ("cua_repl", "computer_use") for s in servers)
                require(len(servers) == 1 and servers[0]["name"] == "spacedive" and servers[0]["status"] == "connected",
                        "unexpected_mcp_set")
            if msg.get("type") == "assistant":
                if msg.get("error"):
                    report["backend_error"] = failure_type(msg["error"])
                for item in msg["message"].get("content", []):
                    if item.get("type") == "tool_use":
                        if item["name"] in {"mcp__spacedive__execute", "mcp__spacedive__excel_preview"}:
                            record_intent(report, case, item["name"].split("__")[-1], item.get("input"))
                        mark(report, item["name"], began)
            if msg.get("type") == "result":
                report["turn_ms"] = round((time.perf_counter() - began) * 1000)
                report["turns"] = msg.get("num_turns")
                report["denials"] = len(msg.get("permission_denials", []))
                report["tokens"] = {k: msg["usage"][k] for k in ("input_tokens", "output_tokens",
                                    "cache_creation_input_tokens", "cache_read_input_tokens") if k in msg.get("usage", {})}
                report["cost_usd_reported"] = msg.get("total_cost_usd")
                if msg.get("is_error") or msg.get("subtype") != "success":
                    why = failure_type(msg.get("result", msg.get("subtype")))
                    if why != "unknown" or "backend_error" not in report:
                        report["backend_error"] = why
                require(not msg.get("is_error") and msg.get("subtype") == "success", "turn_failed")
                return


def summarize(report, audit):
    events = [json.loads(line) for line in audit.read_text("utf8").splitlines()] if audit.exists() else []
    report["catalog_verified"] = any(e.get("catalog") and e.get("execute") for e in events)
    report["preview_available"] = any(e.get("catalog") and e.get("excel_preview") for e in events)
    report["gate_calls"] = [e for e in events if "name" in e]
    report["preview_validated"] = any(e.get("ready") for e in events)
    report["first_tool"] = next(iter(report["tools"]), None)
    report["first_non_discovery"] = next((s for s in report["tools"] if s not in DISCOVERY), None)
    if report.get("error") == "approval_required":
        report["outcome"] = "needs_approval"
    elif report.get("error"):
        report["outcome"] = "error"
    elif report["preview_validated"]:
        report["outcome"] = "preview"
    elif report.get("denials") or any(not e.get("forwarded") for e in report["gate_calls"]):
        report["outcome"] = "denied"
    else:
        report["outcome"] = "no_preview"


def source_digest(source):
    files = sorted(f for f in (source / "spacedive").rglob("*.py") if f.is_file())
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(source).as_posix().encode("utf8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def run(args, report):
    require(not args.allow_preview or args.host == "claude", "not_a_claude_trial")
    report["authorization"] = "preview_only" if args.allow_preview else "no_grants"
    report["gate_preview_only"] = args.allow_preview or args.strict_preview
    core, exe = args.core.resolve(strict=True), binary(args.host)
    report["core_sha256"] = hashlib.sha256(core.read_bytes()).hexdigest()
    source = args.source.resolve(strict=True)
    report["source_sha256"] = source_digest(source)
    with profile(args.scratch) as (folder, opts):
        cfg, skill, audit = connect(args.host, folder, opts, core, args.arm, args.case, source,
                                    preview_only=report["gate_preview_only"])
        if skill.is_file():
            report["skill_sha256"] = hashlib.sha256(skill.read_bytes()).hexdigest()
        report["stage"] = "auth"
        if args.host == "claude":
            if args.claude_login == "system":
                import os
                opts["env"]["APPDATA"] = os.environ["APPDATA"]
            else:
                opts = claude_process_environment(opts)
        with login(args.host, folder):
            report["cli"] = preflight(args.host, exe, opts)
            report["stage"] = "launch"
            began = time.perf_counter()
            try:
                if args.host == "codex":
                    codex(exe, opts, args.case, args.arm, report)
                else:
                    claude(exe, opts, cfg, args.case, report, preview_only=args.allow_preview)
                require(report["core_sha256"] == hashlib.sha256(core.read_bytes()).hexdigest()
                        and report["source_sha256"] == source_digest(source), "build_changed")
                report["stage"] = "done"
            except Unavailable as exc:
                report["error"] = str(exc)
            finally:
                report["wall_ms"] = round((time.perf_counter() - began) * 1000)
                summarize(report, audit)
    report["cleaned"] = not folder.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["codex", "claude"], required=True)
    parser.add_argument("--allow-preview", action="store_true",
                        help="Separate Claude trial allowing only the exact synthetic excel_preview tool for this process")
    parser.add_argument("--strict-preview", action="store_true",
                        help="Restrict the gate to excel_preview without granting any client permission")
    parser.add_argument("--claude-login", choices=["system", "ambient"], default="system",
                        help="Use the CLI's Windows sign-in or an already present first-party login environment")
    parser.add_argument("--arm", choices=["prefer", "adaptive"], default="prefer", help="Real connect modes")
    parser.add_argument("--case", choices=CASES, default="book1")
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1],
                        help="Trusted matching source tree for spacedive.connect and the development worker")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run", action="store_true", help="one actual model request, may incur a charge")
    config = parser.parse_args()
    if not config.run or config.out.exists():
        parser.error("specify --run and a new report filename")
    data = {"kind": "isolated_model_preview", "host": config.host, "arm": config.arm,
            "case": config.case, "stage": "setup", "tools": [], "native_comparison": False}
    try:
        run(config, data)
    except Exception as e:
        data.update(outcome="error", error=str(e) if isinstance(e, Unavailable) else type(e).__name__)
    with config.out.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=True)
    print(json.dumps(data, ensure_ascii=True))
    sys.exit(int(data["outcome"] != "preview"))
