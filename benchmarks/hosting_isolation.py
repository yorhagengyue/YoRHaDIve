"""Transient Windows CLI profile. No user settings, chat history, or credential copies."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Unavailable(Exception):
    """Use fixed codes only. Do not expose host output, home paths or account identifiers."""


def require(condition, reason):
    if not condition:
        raise Unavailable(reason)


def binary(host):
    npm = Path(os.environ["APPDATA"]) / "npm/node_modules"
    paths = {
        "codex": [npm / "@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"],
        "claude": [npm / "@anthropic-ai/claude-code/bin/claude.exe", Path.home() / ".local/bin/claude.exe"],
    }
    for path in paths[host]:
        if path.is_absolute() and path.is_file():
            return path
    raise Unavailable("cli_missing")


@contextlib.contextmanager
def _read_only(source: Path, link: Path):
    """Deny writes, rename and deletion of the original while the CLI follows this link.

    No read function is called on the handle. A credential refresh that needs a
    write must fail closed. Never fall back to copying bytes or changing ACLs.
    """
    from ctypes import wintypes as w

    require(source.is_file() and not source.is_symlink(), "no_file_login")
    require(not link.exists() and not link.is_symlink(), "unexpected_login_file")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    handle = kernel.CreateFileW(str(source), 0x80000000, 1, None, 3, 0, None)  # GENERIC_READ, FILE_SHARE_READ
    require(handle not in (None, w.HANDLE(-1).value), "login_unavailable")
    try:
        link.symlink_to(source)
        try:
            require(link.is_symlink() and link.samefile(source), "invalid_login_link")
            yield
        finally:
            if link.is_symlink():
                link.unlink()
    finally:
        kernel.CloseHandle(handle)


def login(host, folder):
    if host == "claude":
        return contextlib.nullcontext()
    path, key = ".codex/auth.json", "CODEX_HOME"
    source = Path(os.environ[key]) / Path(path).name if os.environ.get(key) else Path.home() / path
    require(source.is_absolute(), "not_absolute")
    return _read_only(source, folder / "home" / path)


@contextlib.contextmanager
def _trial_directory(parent):
    trial = tempfile.TemporaryDirectory(prefix="trial-", dir="\\\\?\\" + str(parent))
    try:
        yield trial.name
    finally:
        # A just-stopped Windows launcher may still have the cwd open briefly.
        end = time.monotonic() + 8
        while True:
            try:
                trial.cleanup()
                break
            except PermissionError:
                if time.monotonic() >= end:
                    raise
                time.sleep(.2)


@contextlib.contextmanager
def profile(parent):
    """A new, empty project is also the ceiling for repository instructions."""
    parent = parent.resolve(strict=True)
    require(os.name == "nt" and len(parent.drive) == 2 and parent.is_dir(), "windows_local_only")
    with _trial_directory(parent) as tmp:
        folder = parent / Path(tmp).name
        project, home = folder / "project", folder / "home"
        (project / ".git").mkdir(parents=True)
        paths = {
            "USERPROFILE": home, "HOME": home, "LOCALAPPDATA": home / "local", "APPDATA": home / "roaming",
            "TMP": folder / "temp", "TEMP": folder / "temp", "XDG_CONFIG_HOME": home / "xdg",
            "CODEX_HOME": home / ".codex", "CLAUDE_CONFIG_DIR": home / ".claude",
        }
        for path in paths.values():
            path.mkdir(exist_ok=True, parents=True)
        # No inherited shell, agent pipes, remote providers, API keys or model overrides.
        windows = Path(os.environ["SystemRoot"])
        env = {k: str(v) for k, v in paths.items()}
        env.update(SystemRoot=str(windows), WINDIR=str(windows), PATH=str(windows / "System32"),
                   HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):], NO_COLOR="1",
                   DISABLE_TELEMETRY="1", DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1")
        (home / ".codex/config.toml").write_text(
            'cli_auth_credentials_store = "file"\nweb_search = "disabled"\n'
            'sandbox_mode = "read-only"\napproval_policy = "on-request"\napprovals_reviewer = "user"\n'
            '[analytics]\nenabled = false\n[features]\napps = false\nplugins = false\n'
            'browser_use = false\nshell_tool = false\nshell_snapshot = false\nmulti_agent = false\n'
            'skill_mcp_dependency_install = false\n', encoding="utf8")
        yield folder, {"env": env, "cwd": str(project), "stderr": subprocess.DEVNULL,
                       "creationflags": subprocess.CREATE_NO_WINDOW}


def preflight(host, exe, opts):
    def cli(*args, version=False):
        return subprocess.run([str(exe), *args], **opts, timeout=20, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if version else subprocess.DEVNULL)

    match = re.search(rb"\b\d+\.\d+\.\d+\b", cli("--version", version=True).stdout)
    require(match, "cli_version")
    if host == "codex":
        require(cli("login", "status").returncode == 0, "not_signed_in")
    else:
        status = cli("--setting-sources", "user", "auth", "status", "--json", version=True)
        facts = json.loads(status.stdout)
        require(status.returncode == 0 and facts.get("loggedIn") and facts.get("apiProvider") == "firstParty",
                "not_signed_in")
    return match[0].decode("ascii")


def claude_process_environment(opts):
    """For this standalone harness process only. No credential bytes copied or read here."""
    require(not any(name in os.environ for name in ("ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")), "external_provider")
    for key in list(os.environ):
        if key not in {"ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"}:
            del os.environ[key]
    os.environ.update(opts["env"])
    return {**opts, "env": None}


def connect(host, folder, opts, core, arm, case, source=ROOT, *, preview_only=False):
    """Install real metadata, interpose a preview-only stdio gate in the temporary profile."""
    require(core.name.lower() == "spacedive-core.exe" and core.is_file() and core.is_absolute(), "no_core")
    home = folder / "home"
    cfg = home / (".codex/config.toml" if host == "codex" else ".claude/.claude.json")
    skill = cfg.parent / "skills/spacedive-desktop/SKILL.md"
    require(arm in ("prefer", "adaptive") and (source / "spacedive/connect.py").is_file(), "missing_source")
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "spacedive.connect",
                             "connect", host, "--launcher", str(core), "--mode", arm, "--apply"],
                            **{**opts, "cwd": str(source)}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, timeout=25)
    require(result.returncode == 0 and cfg.is_file() and skill.is_file() == (arm == "prefer"), "registration_failed")
    text = cfg.read_text("utf-8-sig")
    servers = (tomllib.loads(text)["mcp_servers"] if host == "codex" else json.loads(text)["mcpServers"])
    require(list(servers) == ["spacedive"], "unexpected_mcp")
    server = servers["spacedive"]
    require(Path(server["command"]) == core and server["args"][:1] == ["--mcp"]
            and server.get("env", {}) == {"SPACEDIVE_ROUTE": arm}, "wrong_mcp")
    audit = folder / "events.jsonl"
    gate = Path(__file__).with_name("hosting_gate.py").resolve()
    args = ["-I", "-B", "-X", "utf8", str(gate), str(audit), case]
    if preview_only:
        args.append("--preview-only")
    args.extend([str(core), *server["args"]])
    # Rewrite only the fresh registration. Preserve the exact skill and live MCP catalog.
    if host == "codex":
        a, b = text.index("[mcp_servers.spacedive]"), text.index("# <<< spacedive managed MCP")
        block = "[mcp_servers.spacedive]\ncommand = " + json.dumps(sys.executable)
        block += "\nargs = " + json.dumps(args) + "\ntool_timeout_sec = 600\n"
        block += 'env = { SPACEDIVE_ROUTE = "' + arm + '" }\n'
        new = text[:a] + block + text[b:]
        require(tomllib.loads(new)["mcp_servers"]["spacedive"]["args"] == args, "bad_gate")
    else:
        server.update(command=sys.executable, args=args)
        new = json.dumps({"mcpServers": servers})
    cfg.write_text(new, encoding="utf-8")
    return cfg, skill, audit
