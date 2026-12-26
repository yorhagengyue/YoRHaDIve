"""Discover local client metadata without login, model requests, or desktop access.

A feature flag, plugin listing or tool name is not proof that a competing
desktop tool is usable. This probe never turns on a user preference.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import time

if __package__:
    from .hosting import process, receive
    from .hosting_gate import CASES
    from .hosting_isolation import ROOT, Unavailable, binary, connect, profile, require
else:
    from hosting import process, receive
    from hosting_gate import CASES
    from hosting_isolation import ROOT, Unavailable, binary, connect, profile, require


def native_label(name):
    return bool(re.match(r"^(?:mcp__)?(?:cua_repl|computer[_-]?use)(?:__|[.:/]|$)", name, re.I))


def discover(host, folder, opts, core, source):
    exe = binary(host)
    cfg, _, _ = connect(host, folder, opts, core, "prefer", "holdout", source)
    opts["env"].update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                       NO_PROXY="localhost,127.0.0.1")

    def cli(*args):
        r = subprocess.run([str(exe), *args], **opts, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=20)
        require(r.returncode == 0, "metadata_unavailable")
        return r.stdout.decode("utf8", "replace")

    report = {"host": host, "version": re.search(r"\d+\.\d+\.\d+", cli("--version"))[0],
              "isolated_empty_profile": True, "auth_link": False, "desktop_calls": 0, "model_turns": 0}
    if host == "claude":
        listing = cli("mcp", "list")
        report.update(spacedive_connected="spacedive" in listing and "Connected" in listing,
                      computer_use_mcp=any(native_label(line.partition(":")[0].strip())
                                           for line in listing.splitlines()))
        return report

    # Repeat discovery with app and plugin features explicitly enabled in
    # this empty, unsigned-in profile only. No desktop IPC inherited.
    config = cfg.read_text("utf8")
    for key in ("apps", "plugins", "browser_use"):
        config = config.replace(key + " = false", key + " = true")
    cfg.write_text(config, "utf8")
    flags = cli("features", "list")
    report["computer_use_flag_true"] = bool(re.search(r"^computer_use\s+.*\btrue\b", flags, re.M))
    prompt = cli("debug", "prompt-input", "--enable", "computer_use", CASES["holdout"][0]).lower()
    report["debug_input_rendered"] = bool(prompt)
    report["debug_references_native_tool"] = any(k in prompt for k in ("cua_repl", "mcp__computer_use", "mcp__computer-use"))
    with process([str(exe), "app-server", "--stdio", "--enable", "computer_use"], opts) as wire:
        deadline = time.monotonic() + 45

        def call(method, params):
            wire.send(method, params)
            while True:
                msg = receive(wire, deadline)
                if msg.get("id") == wire.seq:
                    require("result" in msg and "method" not in msg, "metadata_rpc")
                    return msg["result"]

        call("initialize", {"clientInfo": {"name": "local_visibility", "version": "1"},
                            "capabilities": {"experimentalApi": True}})
        wire.send("initialized", {}, notify=True)
        local = call("plugin/list", {"marketplaceKinds": ["local"], "forceRefetch": False, "cwds": [opts["cwd"]]})
        report["local_plugin_catalog_available"] = "marketplaces" in local
        report["local_plugin_has_cua"] = any(k in json.dumps(local).lower()
                                             for k in ("computer-use", "computer_use", "cua_repl"))
        r = call("thread/start", {"cwd": opts["cwd"], "ephemeral": True, "approvalPolicy": "on-request",
                                  "approvalsReviewer": "user", "sandbox": "read-only"})
        params = {"threadId": r["thread"]["id"]}
        listing = call("mcpServerStatus/list", params)
        require(not listing.get("nextCursor"), "incomplete_metadata")
        servers = listing["data"]
        report["thread_initialized"] = True
        report["mcp_server_count"] = len(servers)
        report["spacedive_connected"] = any(s["name"] == "spacedive" and "excel_preview" in s["tools"]
                                             for s in servers)
        report["computer_use_mcp"] = any(native_label(name) for s in servers for name in (s["name"], *s["tools"]))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["codex", "claude", "both"], default="both")
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("choose a new output path")
    data = []
    for client in (["codex", "claude"] if args.host == "both" else [args.host]):
        try:
            with profile(args.scratch) as (trial, options):
                row = discover(client, trial, options, args.core.resolve(strict=True), args.source.resolve(strict=True))
            data.append(row)
        except Exception as exc:
            data.append({"host": client, "error": str(exc) if isinstance(exc, Unavailable) else type(exc).__name__})
    with args.out.open("x", encoding="utf8") as out:
        json.dump(data, out, indent=2)
    print(json.dumps(data))
    raise SystemExit(int(any(not r.get("spacedive_connected") for r in data)))
