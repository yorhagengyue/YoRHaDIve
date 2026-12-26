"""Windows-only, opt-in SDK/CLI metadata smoke test on a trusted extracted package.

    python tests/host_registration_smoke.py --package PATH --scratch EMPTY_PARENT

No model turn, desktop call, persistent host profile, GUI or network service. Only a
private stdio app-server is started. Environment isolation is not an OS sandbox.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

EXPECTED = {"look", "do", "manual", "note", "execute", "capabilities", "inspect"}


def require(ok):
    if not ok:
        raise ValueError("unexpected metadata")


def client(name, explicit):
    """Use absolute native binaries. Do not execute a shell shim or search the working directory."""
    if explicit:
        chosen = explicit.resolve(strict=True)
        require(chosen.is_file() and chosen.name.lower() == name + ".exe")
        return chosen
    npm = Path(os.environ["APPDATA"]) / "npm/node_modules"
    candidates = {
        "codex": [npm / "@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"],
        "claude": [npm / "@anthropic-ai/claude-code/bin/claude.exe", Path.home() / ".local/bin/claude.exe"],
    }
    return next((p for p in candidates[name] if p.is_absolute() and p.is_file()), None)


def environment(folder):
    # Build a fresh environment instead of inheriting API keys, session IDs, plugins or IPC handles.
    home, project = folder / "home", folder / "project"
    (project / ".git").mkdir(parents=True)  # stop ancestor project discovery
    paths = {
        "USERPROFILE": home, "HOME": home, "LOCALAPPDATA": home / "local", "APPDATA": home / "roaming",
        "TMP": folder / "temp", "TEMP": folder / "temp", "XDG_CONFIG_HOME": home / "xdg",
        "CODEX_HOME": home / ".codex", "CLAUDE_CONFIG_DIR": home / ".claude",
    }
    for p in paths.values():
        p.mkdir(exist_ok=True, parents=True)
    (paths["CODEX_HOME"] / "config.toml").write_bytes(b'cli_auth_credentials_store = "file"\n[analytics]\nenabled = false\n')
    windows = Path(os.environ["SystemRoot"])
    env = {k: str(v) for k, v in paths.items()}
    env.update(SystemRoot=str(windows), WINDIR=str(windows), PATH=str(windows / "System32"),
               HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):], NO_COLOR="1",
               DISABLE_TELEMETRY="1", DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
    return {"cwd": str(project), "env": env, "text": True, "encoding": "utf8",
            "stderr": subprocess.DEVNULL, "creationflags": subprocess.CREATE_NO_WINDOW}


def run(options, *argv):
    return subprocess.run([str(a) for a in argv], **options, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, timeout=40, check=True).stdout


def version(options, exe):
    return re.search(r"\b\d+\.\d+\.\d+\b", run(options, exe, "--version"))[0]


def codex_list(options, exe):
    # Do not create a thread, authenticate or ask an agent to run a tool.
    with subprocess.Popen([str(exe), "app-server", "--stdio"], **options, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc, ThreadPoolExecutor(max_workers=1) as pool:
        def send(msg):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()

        def metadata(msg):
            send(msg)
            for _ in range(64):  # startup notifications may arrive before replies
                response = json.loads(pool.submit(proc.stdout.readline).result(timeout=20))
                if response.get("id") == msg["id"]:
                    return response["result"]
            raise TimeoutError()

        try:
            metadata({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "spacedive_registration_smoke", "version": "1"},
                "capabilities": {"experimentalApi": True}}})
            send({"method": "initialized"})
            groups = metadata({"id": 2, "method": "skills/list", "params": {"cwds": [options["cwd"]], "forceReload": True}})
            skills = [s for group in groups["data"] for s in group["skills"] if s["name"] == "spacedive-desktop"]
            require(len(skills) == 1 and skills[0]["scope"] == "user" and skills[0]["enabled"])
            servers = metadata({"id": 3, "method": "mcpServerStatus/list", "params": {}})
            tools, = [s["tools"] for s in servers["data"] if s["name"] == "spacedive"]
            require(EXPECTED <= set(tools))
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        require(proc.returncode == 0)
    return {"version": version(options, exe), "skill_scope": "user", "skill_enabled": True, "tools": sorted(tools)}


def check_profiles(folder, core):
    home = folder / "home"
    configs = {
        "codex": tomllib.loads((home / ".codex/config.toml").read_text("utf8"))["mcp_servers"],
        "cursor": json.loads((home / ".cursor/mcp.json").read_bytes())["mcpServers"],
        "claude": json.loads((home / ".claude/.claude.json").read_bytes())["mcpServers"],
        "claude-desktop": json.loads((home / "roaming/Claude/claude_desktop_config.json").read_bytes())["mcpServers"],
    }
    for name, servers in configs.items():
        require(list(servers) == ["spacedive"])
        entry = servers["spacedive"]
        version = core.with_name("core-version.txt")
        marker = version.read_text("ascii").strip() if version.is_file() else ""
        stable = re.fullmatch(r"\d+\.\d+\.\d+", marker) and tuple(map(int, marker.split("."))) >= (2, 3, 0)
        expected = ["--mcp", "--client", name] if stable else ["--mcp"]
        require(Path(entry["command"]) == core and entry["args"] == expected and entry["env"] == {"SPACEDIVE_ROUTE": "prefer"})
        if name != "claude-desktop":
            require((home / ("." + name) / "skills/spacedive-desktop/SKILL.md").is_file())
    require(configs["codex"]["spacedive"]["tool_timeout_sec"] == 600)


def smoke(args, folder, report):
    report["stage"] = "package"
    root = args.package.resolve(strict=True)
    core = root / "spacedive-core.exe"
    python = root / "runtime/pythonw.exe"
    require(all(p.is_file() for p in (core, python, root / "runtime/python313._pth", root / "spacedive/connect.py")))
    report["stage"] = "isolation"
    options = environment(folder)
    command = (python, "-B", "-X", "utf8", "-m", "spacedive.connect")
    report["stage"] = "registration"
    run(options, *command, "connect", "codex", "claude", "cursor", "claude-desktop", "--apply")
    try:
        check_profiles(folder, core)
        report["profiles"] = "registered"
        report["cursor"] = "config_only"
        report["claude-desktop"] = "config_only"
        report["stage"] = "codex"
        codex = client("codex", args.codex)
        report["codex"] = codex_list(options, codex) if codex else "config_only"
        report["stage"] = "claude"
        claude = client("claude", args.claude)
        if claude:
            status = run(options, claude, "mcp", "get", "spacedive")
            require("spacedive-core.exe" in status and re.search(r"(?m)^\s*Status:\s*[^\w]*Connected\s*$", status))
            report["claude"] = {"version": version(options, claude), "mcp": "connected"}
        else:
            report["claude"] = "config_only"
    finally:
        run(options, *command, "cleanup", "--apply")
    report["stage"] = "removal"
    require(not list((folder / "home").glob(".*/skills/spacedive-desktop/SKILL.md")))
    require(not (folder / "home/local/spacedive/agent-links.json").exists())
    for rel in [".codex/config.toml", ".cursor/mcp.json", ".claude/.claude.json", "roaming/Claude/claude_desktop_config.json"]:
        path = folder / "home" / rel
        if path.is_file():
            require(b"spacedive-core.exe" not in path.read_bytes().lower())
    report["cleanup"] = "verified"
    report["stage"] = "done"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Trusted directory containing the extracted Windows Core package")
    parser.add_argument("--scratch", type=Path, required=True, help="Parent for a new disposable test profile outside a project")
    parser.add_argument("--codex", type=Path, help="Trusted native codex.exe, if not installed from npm")
    parser.add_argument("--claude", type=Path, help="Trusted native claude.exe, if not installed in a standard location")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows only")
    report = {"scope": "registration_and_discovery", "model_turns": 0, "stage": "prepare"}
    try:
        parent = args.scratch.resolve(strict=True)
        require(len(parent.drive) == 2 and parent.is_dir())
        # Claude's cache embeds the project path in a second path. TemporaryDirectory
        # needs an extended local path for cleanup even if both clients use normal paths.
        with TemporaryDirectory(prefix="sd-host-", dir="\\\\?\\" + str(parent)) as directory:
            smoke(args, parent / Path(directory).name, report)
    except Exception as exc:
        # Do not emit paths or host output, including on failures.
        report["error"] = type(exc).__name__
    print(json.dumps(report, indent=2))
    return int("error" in report)


if __name__ == "__main__":
    raise SystemExit(main())
