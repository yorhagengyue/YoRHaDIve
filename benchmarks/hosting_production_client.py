"""Client side of hosting_production.py. Never connects to the desktop or accepts arbitrary work."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import time
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from agent import VERSION
from hosting import DISCOVERY, model_name, process, source_digest
from hosting_fixture import canonical
from hosting_isolation import ROOT, Unavailable, binary, connect, login, preflight, profile, require
from hosting_production_gate import (CORE, NAMES, PROMPT, REQUEST, catalog_hash, checked_result,
                                     equal, notice, sha, strict_json)

TOOL = "mcp__spacedive__execute"


def registration(host, folder, opts):
    """Retain the shipped skill. Replace only the disposable preview gate."""
    cfg, skill, _ = connect(host, folder, opts, CORE, "prefer", "book1", ROOT, preview_only=True)
    text = cfg.read_text("utf8")
    def load(s):
        return (tomllib.loads(s)["mcp_servers"] if host == "codex" else json.loads(s)["mcpServers"])
    servers = load(text)
    link = servers["spacedive"]
    args = link["args"]
    require(args[:4] == ["-I", "-B", "-X", "utf8"] and Path(args[4]) == HERE / "hosting_gate.py"
            and args[6:8] == ["book1", "--preview-only"] and Path(args[8]) == CORE
            and args[9:] == ["--mcp", "--client", host],
            "unexpected_command")
    bounded = args[:4] + [str(HERE / "hosting_production_gate.py"), str(folder), host]
    if host == "claude":
        link["args"] = bounded
        text = json.dumps({"mcpServers": servers})
    else:
        require(text.count(json.dumps(args)) == 1, "unexpected_command")
        text = text.replace(json.dumps(args), json.dumps(bounded))
    actual = load(text)
    require(list(actual) == ["spacedive"] and actual["spacedive"]["args"] == bounded
            and actual["spacedive"]["command"] == sys.executable
            and actual["spacedive"]["env"] == {"SPACEDIVE_ROUTE": "prefer"}, "wrong_registration")
    cfg.write_text(text, "utf8")
    (folder / "catalog-only").write_text(sha(CORE.read_bytes()), "ascii")
    return cfg, sha(skill.read_bytes()), [sys.executable, *bounded]


def send(data):
    print(canonical(data), flush=True)


class Bridge:
    def __init__(self, folder, report):
        self.folder, self.report = folder, report
        self.started = time.perf_counter()
        self.deadline = time.monotonic() + 125
        self.sent = False
        self.connected = False

    def exchange(self):
        incoming = self.folder / "incoming.json"
        if self.sent or not self.connected or not incoming.exists():
            return
        self.sent = True
        packet = strict_json(incoming.read_text("ascii"))
        require(equal(packet.get("request"), REQUEST)
                and re.fullmatch("[a-f0-9]{64}", packet["catalog"]), "wrong_incoming")
        self.report["call_ms"] = self.ms()
        send({"invocation": packet["request"], "catalog": packet["catalog"],
              "core": self.report["core_sha256"], "source": self.report["source_sha256"],
              "skill": self.report["skill_sha256"]})
        reply = strict_json(sys.stdin.buffer.readline(16384))
        ok = checked_result(reply)
        self.report["verified_reply"] = ok
        tmp = self.folder / "answer.tmp"
        with tmp.open("x", encoding="ascii") as stream:
            stream.write(canonical(reply if ok else notice()))
        tmp.rename(self.folder / "answer.json")

    def next(self, wire):
        while time.monotonic() < self.deadline:
            self.exchange()
            try:
                raw = wire.lines.get(timeout=.04)
            except queue.Empty:
                continue
            require(raw, "client_exit")
            return strict_json(raw)
        raise Unavailable("client_timeout")

    def ms(self):
        return round((time.perf_counter() - self.started) * 1000)

    def mark(self, name, arguments=None):
        if name.startswith("mcp__spacedive__"):
            operation = name.removeprefix("mcp__spacedive__")
            name = "spacedive/" + (operation if operation in NAMES else "other")
            if operation == "execute":
                self.report["intent_matches"] = equal(arguments, REQUEST["arguments"])
        elif name not in DISCOVERY:
            name = "other"
        self.report.setdefault("first_tool_ms", self.ms())
        self.report["tools"].append(name)
        require(len(self.report["tools"]) <= 8, "tool_limit")

    def final(self, text):
        text = str(text).replace(",", "").replace("，", "")
        self.report["reported_total"] = bool(re.search(r"(?<!\d)30030000(?!\d)", text))

    def finish(self):
        file = self.folder / "events.jsonl"
        events = [strict_json(row) for row in file.read_text("utf8").splitlines()] if file.exists() else []
        catalogs = {e["catalog"] for e in events if "catalog" in e}
        report = self.report
        report["elapsed_ms"] = self.ms()
        report["catalog_sha256"] = next(iter(catalogs)) if len(catalogs) == 1 else None
        report["catalog_count"] = 14 if len(catalogs) == 1 else 0
        report["gate_calls"] = [e for e in events if "name" in e]
        report["gate_rejections"] = sum(not e["submitted"] for e in report["gate_calls"])
        report["checked_replies"] = sum(e.get("checked_reply", False) for e in events)
        report["first_tool"] = next(iter(report["tools"]), None)
        report["first_non_discovery"] = next((n for n in report["tools"] if n not in DISCOVERY), None)
        report["passed"] = bool(report.get("turn_completed") and report.get("verified_reply")
                                and report.get("intent_matches") and report.get("reported_total")
                                and report["tools"].count("spacedive/execute") == 1
                                and report["checked_replies"] == 1 and len(catalogs) == 1
                                and not report["gate_rejections"] and not report.get("denials"))


def offline(command, opts, bridge):
    """A real handshake and real Excel call for plumbing only. No model or login."""
    report = bridge.report
    with process(command, opts) as wire:
        wire.call("initialize", {"protocolVersion": VERSION, "capabilities": {},
                                 "clientInfo": {"name": "offline_protocol_test", "version": "1"}})
        wire.send("notifications/initialized", {}, notify=True)
        data, _, _ = wire.call("tools/list")
        catalog_hash(data)
        bridge.connected = True
        wire.send("tools/call", REQUEST)
        result = bridge.next(wire)["result"]
        report["offline_reply"] = checked_result(result)


def claude_args(exe, cfg):
    # One official CLI process grant behind a one-use, exact-argument gate.
    # The real destructiveHint and every catalog entry remain unchanged.
    return [str(exe), "-p", "--setting-sources", "user", "--no-chrome", "--no-session-persistence",
            "--strict-mcp-config", "--mcp-config", str(cfg), "--tools", "Skill,ToolSearch",
            "--permission-mode", "manual", "--permission-prompts", "none", "--max-turns", "5",
            "--max-budget-usd", "0.12", "--prompt-suggestions", "false", "--output-format", "stream-json",
            "--verbose", "--allowedTools", TOOL]


def claude(exe, cfg, opts, bridge):
    report = bridge.report
    report["authorization"] = "one_process_exact_execute_gate"
    with process(claude_args(exe, cfg), opts) as wire:
        wire.proc.stdin.write(PROMPT.encode("utf8"))
        wire.proc.stdin.close()
        while True:
            msg = bridge.next(wire)
            if msg.get("type") == "system" and msg.get("subtype") == "init":
                report["model"] = model_name(msg.get("model"))
                report["skill_visible"] = any("spacedive-desktop" in msg.get(k, []) for k in ("skills","slash_commands"))
                servers = msg.get("mcp_servers", [])
                require(len(servers) == 1 and servers[0]["name"] == "spacedive"
                        and servers[0]["status"] == "connected" and report["skill_visible"], "not_connected")
                bridge.connected = True
            if msg.get("type") == "assistant":
                for call in msg["message"].get("content", []):
                    if call["type"] == "tool_use":
                        bridge.mark(call["name"], call.get("input"))
            if msg.get("type") == "result":
                report["turns"] = msg.get("num_turns")
                report["cost_usd_reported"] = msg.get("total_cost_usd")
                report["denials"] = len(msg.get("permission_denials", []))
                report["tokens"] = {k: msg["usage"][k] for k in ("input_tokens","output_tokens",
                                    "cache_creation_input_tokens","cache_read_input_tokens") if k in msg.get("usage", {})}
                bridge.final(msg.get("result", ""))
                require(not msg.get("is_error") and msg.get("subtype") == "success", "turn_failed")
                report["turn_completed"] = True
                return


def codex(exe, opts, bridge):
    report = bridge.report
    report["authorization"] = "no_grants"
    with process([str(exe), "app-server", "--stdio"], opts) as wire:
        def get():
            msg = bridge.next(wire)
            if "id" in msg and "method" in msg:
                raise Unavailable("approval_required")
            require("error" not in msg, "client_error")
            return msg

        def rpc(name, args):
            wire.send(name, args)
            while True:
                msg = get()
                if msg.get("id") == wire.seq:
                    return msg["result"]

        rpc("initialize", {"clientInfo": {"name": "routing_probe", "version": "1"},
                           "capabilities": {"experimentalApi": True}})
        wire.send("initialized", {}, notify=True)
        groups = rpc("skills/list", {"cwds": [opts["cwd"]], "forceReload": True})
        report["skill_visible"] = any(s["name"] == "spacedive-desktop" and s["enabled"]
                                     for g in groups["data"] for s in g["skills"])
        servers = rpc("mcpServerStatus/list", {})["data"]
        require(report["skill_visible"] and len(servers) == 1 and servers[0]["name"] == "spacedive"
                and set(servers[0]["tools"]) == NAMES, "not_connected")
        state = rpc("thread/start", {"cwd": opts["cwd"], "ephemeral": True, "approvalPolicy": "on-request",
                                     "approvalsReviewer": "user", "sandbox": "read-only"})
        require(state.get("sandbox", {}).get("type") == "readOnly" and not state.get("instructionSources"),
                "not_isolated")
        report["model"] = model_name(state["model"])
        bridge.connected = True
        wire.send("turn/start", {"threadId": state["thread"]["id"],
                                 "input": [{"type": "text", "text": PROMPT, "text_elements": []}]})
        updates = set()
        while True:
            msg = get()
            method, params = msg.get("method"), msg.get("params") or {}
            item = params.get("item") or {}
            if method == "item/started":
                if item.get("type") == "mcpToolCall":
                    name = item["tool"]
                    if item.get("server") == "spacedive":
                        name = "mcp__spacedive__" + name
                    bridge.mark(name, item.get("arguments"))
                elif item.get("type") in {"commandExecution","fileChange","webSearch","computerUse","imageView",
                                        "collabAgentToolCall","dynamicToolCall"}:
                    raise Unavailable("other_tool")
            if method == "item/completed" and item.get("type") == "agentMessage":
                bridge.final(item.get("text", ""))
            if method == "thread/tokenUsage/updated" and params.get("tokenUsage"):
                total = params["tokenUsage"]["total"]
                report["tokens"] = {k: total[k] for k in ("inputTokens","cachedInputTokens","outputTokens",
                                                           "reasoningOutputTokens","totalTokens") if k in total}
                updates.add(total["totalTokens"])
                require(len(updates) <= 5, "turn_limit")
            if method == "turn/completed":
                report["turns"] = 1
                require(params["turn"]["status"] == "completed", "turn_failed")
                report["turn_completed"] = True
                return


def client(host, dry):
    folder = None
    report = {"host": host, "offline": dry, "tools": [], "passed": False}
    try:
        with profile(ROOT) as (folder, opts):
            cfg, skill, command = registration(host, folder, opts)
            report.update(core_sha256=sha(CORE.read_bytes()), source_sha256=source_digest(ROOT), skill_sha256=skill)
            if host == "claude" and not dry:
                opts["env"]["APPDATA"] = os.environ["APPDATA"]
            with contextlib.nullcontext() if dry else login(host, folder):
                if not dry:
                    exe = binary(host)
                    report["cli"] = preflight(host, exe, opts)
                bridge = Bridge(folder, report)
                try:
                    if dry:
                        offline(command, opts, bridge)
                    elif host == "claude":
                        claude(exe, cfg, opts, bridge)
                    else:
                        codex(exe, opts, bridge)
                finally:
                    bridge.finish()
            require(report["core_sha256"] == sha(CORE.read_bytes()) and report["source_sha256"] == source_digest(ROOT)
                    and skill == sha((cfg.parent / "skills/spacedive-desktop/SKILL.md").read_bytes()), "build_changed")
    except Exception as exc:
        report.update(passed=False, error=str(exc) if isinstance(exc, Unavailable) else type(exc).__name__)
    report["cleaned"] = folder is not None and not folder.exists()
    send({"summary": report})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["claude","codex"], required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--run", action="store_true")
    args = parser.parse_args()
    client(args.host, args.offline)
