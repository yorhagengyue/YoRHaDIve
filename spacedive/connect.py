"""Connect local agents to this copy of spacedive. Preview only unless --apply.

    python -m spacedive.connect status
    python -m spacedive.connect check --json
    python -m spacedive.connect connect codex claude --apply
    python -m spacedive.connect connect cursor claude-desktop --mode adaptive --apply
    python -m spacedive.connect disconnect --detected --apply

No host command, hook or tool is executed. The only subprocess is this
installation's own MCP server, for initialize and tools/list before connection.
"""
from __future__ import annotations

import argparse
import codecs
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass

from .config import INSTALLED, ROOT

CLIENTS = ("codex", "claude", "cursor", "claude-desktop")
MODES = ("prefer", "adaptive")
SKILL = "spacedive-desktop"
BEGIN, END = "# >>> spacedive managed MCP", "# <<< spacedive managed MCP"


class Conflict(Exception):
    """Only fixed, non-sensitive descriptions go here. Never echo a host configuration."""


@dataclass(frozen=True)
class Profile:
    home: Path
    codex: Path
    claude: Path
    claude_json: Path
    state: Path
    commands: tuple[str, ...] = ()
    desktop: Path | None = None

    @classmethod
    def current(cls):
        home = Path.home()
        codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
        claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        source = claude if os.environ.get("CLAUDE_CONFIG_DIR") else home
        local = Path(os.environ.get("LOCALAPPDATA") or home / ".local" / "state")
        desktop = Path(os.environ.get("APPDATA") or home / "AppData/Roaming") / "Claude"
        # A Store installation may have a private roaming directory. Only follow
        # an existing, unambiguous config when the documented path is absent.
        if not (desktop / "claude_desktop_config.json").is_file():
            files = list((local / "Packages").glob("Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"))
            if len(files) == 1:
                desktop = files[0].parent
        return cls(home, codex, claude, source / ".claude.json", local / "spacedive" / "agent-links.json",
                   tuple(name for name in CLIENTS if name != "claude-desktop" and shutil.which(name)), desktop)

    def paths(self, client):
        if client == "claude-desktop":
            # Desktop skills are imported by the account owner in Claude. Its local
            # MCP config is separate from the Claude Code CLI and has no skills root.
            folder = self.desktop or self.home / "AppData/Roaming/Claude"
            return folder / "claude_desktop_config.json", None
        config = {"codex": self.codex / "config.toml", "claude": self.claude_json,
                  "cursor": self.home / ".cursor" / "mcp.json"}[client]
        # Keep the skill tied to this host/profile. ~/.agents can affect clients the user
        # did not choose and is not consistently loaded under a custom CODEX_HOME.
        skills = self.claude if client == "claude" else config.parent
        return config, skills / "skills" / SKILL / "SKILL.md"

    def detected(self, client):
        config, _ = self.paths(client)
        folder = self.claude if client == "claude" else config.parent
        return client in self.commands or folder.is_dir() or config.is_file()


def _entry(launcher):
    # Never search PATH or a user's MCP configuration for a server to execute.
    # pythonw runs the setup dialog but does not have the stdio needed by MCP.
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    if launcher is not None and launcher != "python":
        path = Path(launcher)
        if not path.is_absolute() or path.name.lower() not in {"spacedive-core.exe", "spacedive.exe"} or not path.is_file():
            raise Conflict("Choose the absolute path to an installed spacedive-core.exe or spacedive.exe.")
        if path.name.lower() == "spacedive-core.exe" and not (path.parent / "runtime/python.exe").is_file():
            if INSTALLED:
                raise Conflict("Choose the complete Rust Core bundle, including its runtime.")
            return {"command": str(path), "args": ["--mcp", "--dev-worker", str(python), str(ROOT)]}
        return {"command": str(path), "args": ["--mcp"]}
    if INSTALLED and launcher is None:
        for name in ("spacedive-core.exe", "spacedive.exe"):
            if (ROOT / name).is_file():
                return {"command": str(ROOT / name), "args": ["--mcp"]}
    # A source checkout should not let the client's current directory shadow spacedive.
    entry = {"command": str(python), "args": ["-B", "-P", "-X", "utf8", "-m", "spacedive.mcp"]}
    if not INSTALLED:
        entry["env"] = {"PYTHONPATH": str(ROOT)}
    return entry


def _route(entry, client, mode):
    """Only a marked, stable Core 2.3+ accepts --client. Keep older launchers usable."""
    binary = Path(entry["command"])
    args = list(entry["args"])
    if binary.name.lower() == "spacedive-core.exe":
        version = binary.with_name("core-version.txt")
        if version.is_file():
            stable = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version.read_text("ascii").strip())
            if stable and tuple(map(int, stable.groups())) >= (2, 3, 0):
                args.extend(["--client", client])
    return {**entry, "args": args, "env": {**entry.get("env", {}), "SPACEDIVE_ROUTE": mode}}


def verify(entry):
    messages = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                                     "clientInfo": {"name": "spacedive-connect", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
    ]
    lines = "".join(json.dumps({"jsonrpc": "2.0", **msg}) + "\n" for msg in messages)
    try:
        # A local registration probe should never forward the host's API tokens
        # or application IPC environment. The actual client starts its own server.
        keys = ("SystemRoot", "WINDIR", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
                "TMP", "TEMP", "TMPDIR", "LANG", "SPACEDIVE_CORE_MODE")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        if os.name == "nt":
            env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
        result = subprocess.run([entry["command"], *entry["args"]], input=lines, encoding="utf8", cwd=ROOT,
                                env={**env, **entry.get("env", {})}, capture_output=True, timeout=15, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        replies = {msg["id"]: msg["result"] for msg in map(json.loads, result.stdout.splitlines()) if "id" in msg}
        tools = {t["name"] for t in replies[2]["tools"]}
        if replies[1]["serverInfo"]["name"] in {"spacedive", "spacedive-core"} and (
                {"look", "do"} <= tools or {"observe", "execute"} <= tools):
            return sorted(tools)
    except (OSError, subprocess.SubprocessError, LookupError, ValueError, TypeError):
        pass
    raise Conflict("The bundled MCP server did not return the expected desktop tools. No settings were written.")


def _skill():
    text = (ROOT / "plugin/skills/desktop/SKILL.md").read_text("utf-8-sig")
    if not text.startswith("---\nname: "):
        raise Conflict("The desktop skill is missing its name.")
    return re.sub(r"(?m)^name: .*", "name: " + SKILL, text, count=1).encode()


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _key(path):
    return _digest(os.path.normcase(str(path)).encode())


def _fingerprint(obj):
    return _digest(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def _object(data):
    if not isinstance(data, dict):
        raise Conflict("Expected an object in the client settings.")
    return data


def _json(text):
    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise Conflict("Duplicate JSON keys. Check the client settings.")
        return result

    def invalid(_):
        raise Conflict("Invalid JSON value. Check the client settings.")

    return _object(json.loads(text, object_pairs_hook=unique, parse_constant=invalid))


def _parse(client, text):
    data = tomllib.loads(text) if client == "codex" else _json(text)
    return data, _object(data.get("mcp_servers" if client == "codex" else "mcpServers", {}))


def _member(text, key, start=0):
    """Locate one JSON object member without normalizing any other field."""
    decoder = json.JSONDecoder()
    first = text.index("{", start) + 1
    cursor = first
    while True:
        pos = re.compile(r"\s*").match(text, cursor).end()
        name, end = decoder.raw_decode(text, pos)
        value = re.compile(r"\s*:\s*").match(text, end).end()
        _, end = decoder.raw_decode(text, value)
        comma = re.compile(r"\s*,").match(text, end)
        if name == key:
            # Prefer removing the following comma. When last, take the preceding one.
            return (pos if comma or cursor == first else cursor - 1), value, end, (comma.end() if comma else end)
        if not comma:
            raise Conflict("The host settings changed during registration.")
        cursor = comma.end()


def _json_edit(text, data, servers, entry, had_table):
    # Preserve all other host settings, formatting, numbers and escape sequences.
    if "spacedive" in servers:
        remove_group = entry is None and len(servers) == 1 and not had_table
        start, value, end, after = _member(text, "mcpServers")
        if not remove_group:
            start, value, end, after = _member(text, "spacedive", value)
        if entry is None:
            return text[:start] + text[after:]
        return text[:value] + json.dumps(entry, ensure_ascii=False) + text[end:]
    field = '"spacedive":' + json.dumps(entry, ensure_ascii=False)
    if "mcpServers" in data:
        at = _member(text, "mcpServers")[1] + 1
        others = servers
    else:
        at = text.index("{") + 1
        field = '"mcpServers":{' + field + '}'
        others = data
    return text[:at] + field + ("," if others else "") + text[at:]


def _toml_block(entry, nl):
    lines = ["", BEGIN, "[mcp_servers.spacedive]"]
    for k, v in entry.items():
        if k == "env":
            lines.append("env = { " + ", ".join(f"{name} = {json.dumps(s, ensure_ascii=False)}" for name, s in v.items()) + " }")
        else:
            lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    return nl.join([*lines, END, ""])


def _edit(client, before, data, servers, entry, record):
    bom = codecs.BOM_UTF8 if before and before.startswith(codecs.BOM_UTF8) else b""
    text = before.decode("utf-8-sig") if before is not None else ("" if client == "codex" else "{}")
    if client == "codex":
        nl = "\r\n" if "\r\n" in text else "\n"
        if "spacedive" in servers:
            block = _toml_block(servers["spacedive"], nl)
            if text.count(block) != 1:
                raise Conflict("The managed Codex block was edited. Keep it intact or remove it manually.")
            text = text.replace(block, "", 1)
        if BEGIN in text or END in text:
            raise Conflict("An unrecognized spacedive marker is already present.")
        if entry is not None:
            text += _toml_block(entry, nl)
    else:
        text = _json_edit(text, data, servers, entry, record["had_table"])
    # Verify the complete parse tree, including permission and unrelated sections.
    expected = dict(data)
    group = "mcp_servers" if client == "codex" else "mcpServers"
    updated = dict(servers)
    if entry is None:
        updated.pop("spacedive", None)
    else:
        updated["spacedive"] = entry
    if not updated and not record["had_table"]:
        expected.pop(group, None)
    else:
        expected[group] = updated
    parsed, _ = _parse(client, text)
    if parsed != expected:
        raise Conflict("Editing would affect other settings. No changes made.")
    if entry is None and record["created"] and text in ("", "{}"):
        return None
    return bom + text.encode()


def _read(path):
    if not path.is_absolute():
        raise Conflict("Settings paths must be absolute.")
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise Conflict("A settings path is a link or reparse point. Use the manual setup.")
        if part == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise Conflict("Cannot replace a shared or non-regular settings file.")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _dacl(path):
    """Read the self-relative descriptor, including inherited-vs-explicit ACE flags."""
    import ctypes as c
    security = c.WinDLL("advapi32", use_last_error=True).GetFileSecurityW
    security.argtypes = [c.c_wchar_p, c.c_ulong, c.c_void_p, c.c_ulong, c.POINTER(c.c_ulong)]
    size = c.c_ulong()
    security(str(path), 4, None, 0, c.byref(size))  # DACL_SECURITY_INFORMATION
    if not size.value:
        raise c.WinError(c.get_last_error())
    data = c.create_string_buffer(size.value)
    if not security(str(path), 4, data, size.value, c.byref(size)):
        raise c.WinError(c.get_last_error())
    return data.raw


def _preserve_dacl(path, descriptor):
    if _dacl(path) != descriptor:
        import ctypes as c
        api = c.WinDLL("advapi32", use_last_error=True)
        copy = c.create_string_buffer(descriptor)
        control, revision = c.c_ushort(), c.c_ulong()
        if not api.GetSecurityDescriptorControl(copy, c.byref(control), c.byref(revision)):
            raise c.WinError(c.get_last_error())
        # Windows clears SE_DACL_AUTO_INHERITED on a descriptor supplied without
        # SE_DACL_AUTO_INHERIT_REQ, including protected, explicitly set ACLs.
        if control.value & 0x0400 and not api.SetSecurityDescriptorControl(copy, 0x0100, 0x0100):
            raise c.WinError(c.get_last_error())
        setter = api.SetFileSecurityW
        setter.argtypes = [c.c_wchar_p, c.c_ulong, c.c_void_p]
        if not setter(str(path), 4, copy):
            raise c.WinError(c.get_last_error())
        if _dacl(path) != descriptor:
            raise Conflict("The file permissions could not be preserved.")


def _replace_windows(path, stage, before, after, descriptor):
    import ctypes as c
    replace = c.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = [c.c_wchar_p] * 3 + [c.c_ulong, c.c_void_p, c.c_void_p]
    backup = stage.with_name(stage.name + ".previous")
    if _read(backup) is not None or _dacl(path) != descriptor:
        raise Conflict("Settings or permissions changed during registration.")
    if not replace(str(path), str(stage), str(backup), 0, None, None):
        raise c.WinError(c.get_last_error())
    try:
        # ReplaceFileW can convert explicit ACEs into inherited ACEs. Keep the
        # original file until the exact access descriptor has been confirmed.
        _preserve_dacl(path, descriptor)
        backup.unlink()
    except (OSError, Conflict):
        if _read(path) != after or _read(backup) != before:
            raise Conflict("Settings changed during rollback. Check the listed paths before retrying.")
        os.replace(backup, path)
        raise


def _write(path, before, after):
    """Flush a private temporary file next to its destination. Do not change existing ACLs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = _dacl(path) if os.name == "nt" and before is not None and after is not None else None
    stage = None
    try:
        if after is not None:
            with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=".spacedive-", delete=False) as file:
                stage = Path(file.name)
                if descriptor is not None:
                    _preserve_dacl(stage, descriptor)
                file.write(after)
                file.flush()
                os.fsync(file.fileno())
        if _read(path) != before:
            raise Conflict("Another process edited the settings. Close the client and retry.")
        if after is None:
            path.unlink()
        elif os.name == "nt" and before is not None:
            _replace_windows(path, stage, before, after, descriptor)
        elif before is None:
            if os.name == "nt":
                stage.rename(path)     # refuses an existing file on Windows
            else:
                os.link(stage, path)   # same guarantee when testing on other platforms
        else:
            stage.chmod(stat.S_IMODE(path.stat().st_mode))
            os.replace(stage, path)
    finally:
        if stage:
            stage.unlink(missing_ok=True)


def _commit(changes):
    done = []
    try:
        for path, before, after in changes:
            if before != after:
                _write(path, before, after)
                done.append((path, after, before))
        for path, expected, _ in done:
            if _read(path) != expected:
                raise Conflict("A client changed settings before registration finished.")
    except (Conflict, OSError):
        failed = False
        for step in reversed(done):
            try:
                _write(*step)
            except (Conflict, OSError):
                failed = True
        if failed:
            raise Conflict("Settings changed during rollback. Check the listed paths before retrying.")
        raise


@contextlib.contextmanager
def _locked(state):
    lock = state.with_suffix(".lock")
    _read(lock)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as file:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _other_server(servers):
    for k, entry in servers.items():
        if k.lower() == "spacedive":
            return True
        if isinstance(entry, dict):
            args = entry.get("args")
            exe = str(entry.get("command", "")).replace("\\", "/").split("/")[-1].lower()
            if exe in {"spacedive.exe", "spacedive-core.exe"} or isinstance(args, list) and "spacedive.mcp" in args:
                return True
    return False


def _no_duplicates(profile, client, data, servers, want_skill):
    if _other_server({k: v for k, v in servers.items() if k != "spacedive"}):
        raise Conflict("A spacedive server already exists under another name.")
    extra = []
    if client == "claude-desktop":
        folder = profile.paths(client)[0].parent
        extensions = folder / "Claude Extensions"
        if extensions.is_dir() and any("spacedive" in path.name.lower() for path in extensions.iterdir()):
            raise Conflict("A Claude Desktop extension already supplies spacedive.")
        return
    if client == "claude":
        for project in _object(data.get("projects", {})).values():
            if isinstance(project, dict) and _other_server(_object(project.get("mcpServers", {}))):
                raise Conflict("A local Claude project already has a spacedive server.")
        for filename in ("settings.json", "settings.local.json"):
            settings = _read(profile.claude / filename)
            if settings:
                plugins = _object(_json(settings.decode("utf-8-sig")).get("enabledPlugins", {}))
                if any(k.split("@")[0].lower() == "spacedive" and enabled for k, enabled in plugins.items()):
                    raise Conflict("The Claude Code plugin already supplies spacedive.")
    else:
        extra = [profile.home / ".agents" / "skills"]
        if client == "codex":
            disabled = _object(data.get("skills", {})).get("config", [])
            for rule in disabled:
                if want_skill and isinstance(rule, dict) and rule.get("enabled") is False and (
                        rule.get("name") == SKILL or Path(str(rule.get("path", ""))) == profile.paths(client)[1]):
                    raise Conflict("The user disabled this Codex skill. Their choice is preserved.")
            for name, setting in _object(data.get("plugins", {})).items():
                if name.split("@")[0].lower() == "spacedive" and isinstance(setting, dict) and setting.get("enabled", True):
                    raise Conflict("A Codex plugin already supplies spacedive.")
    if not want_skill:
        return
    target = profile.paths(client)[1]
    for folder in [target.parent.parent, *extra]:
        for name in (SKILL, "spacedive", "desktop"):
            path = folder / name / "SKILL.md"
            if path != target and path.is_file() and b"spacedive" in (_read(path) or b"").lower():
                raise Conflict("There is already a personal skill for spacedive.")


def _plan(profile, client, action, launcher, mode, row):
    config, skill = profile.paths(client)
    before = _read(config)
    source = before.decode("utf-8-sig") if before is not None else ("" if client == "codex" else "{}")
    data, servers = _parse(client, source)
    state_before = _read(profile.state)
    links = _json(state_before.decode("utf8")) if state_before is not None else {}
    key, skill_id = _key(config), _key(skill) if skill else None
    record = _object(links[key]) if key in links else None
    if record is not None and record["owner"] != _key(ROOT):
        raise Conflict("Another copy of spacedive owns this registration. Disconnect it there first.")
    if record is not None and record["target"] != skill_id:
        raise Conflict("This profile now points to a different skill folder.")
    previous = record.get("mode", "prefer") if record else None
    mode = mode or (previous if action != "connect" else None) or "prefer"
    if mode not in MODES:
        raise Conflict("Unknown registration mode.")
    want_skill = mode == "prefer" and skill is not None
    row.update(mode=mode, skill_managed=bool(record and record["skill"]))
    probe = _route(_entry(launcher), client, mode)
    entry = probe
    if client == "claude":
        entry = {"type": "stdio", **entry}
    elif client == "codex":
        entry = {**entry, "tool_timeout_sec": 600}
    if "spacedive" in servers:
        if record is None:
            if servers["spacedive"] == entry:
                return "external", "Already configured outside this installer. It will be left alone.", [], probe
            raise Conflict("An existing spacedive entry is owned by the client or another installation.")
        if record["entry"] != _fingerprint(servers["spacedive"]):
            raise Conflict("The server was edited after connection. Its settings will be preserved.")
    if action == "disconnect" and record is None:
        return "available", "No managed registration to remove.", [], probe
    # Adaptive mode leaves unrelated skill files alone. When changing modes, only
    # remove a file that still matches the exact bytes installed by this copy.
    own_skill = record and record["skill"]
    skill_before = _read(skill) if skill and (own_skill or (want_skill and action != "disconnect")) else None
    if skill_before is not None and (not record or record["skill"] != _digest(skill_before)):
        raise Conflict("The desktop skill already exists or was edited. It will be preserved.")
    if action != "disconnect":
        _no_duplicates(profile, client, data, servers, want_skill)
    changes = []
    if action == "disconnect":
        if "spacedive" in servers:
            changes.append((config, before, _edit(client, before, data, servers, None, record)))
        if skill_before is not None:
            changes.append((skill, skill_before, None))
        del links[key]
        status, detail = "would_disconnect", "Remove the managed MCP entry and release its skill."
    else:
        skill_text = _skill() if want_skill else None
        if record is None:
            record = {"owner": _key(ROOT), "created": before is None,
                      "had_table": ("mcp_servers" if client == "codex" else "mcpServers") in data,
                      "target": skill_id}
            status = "available"
            detail = "Can register the local MCP server" + (" and desktop skill." if want_skill else ".")
        elif servers.get("spacedive") == entry and skill_before == skill_text and mode == previous:
            return "managed", "Registration matches. Reload the client to discover changes.", [], probe
        else:
            status, detail = "update", "The managed link needs an update or repair."
        if servers.get("spacedive") != entry:
            changes.append((config, before, _edit(client, before, data, servers, entry, record)))
        if skill_before != skill_text:
            changes.append((skill, skill_before, skill_text))
        record.update(entry=_fingerprint(entry), skill=_digest(skill_text) if skill_text else None, mode=mode)
        links[key] = record
    state_after = (json.dumps(links, indent=2) + "\n").encode() if links else None
    changes.append((profile.state, state_before, state_after))
    return status, detail, changes, probe


def manage(action="status", clients=None, *, apply=False, launcher=None, profile=None, mode=None):
    """Return one redacted result per client. 'managed' means registered, not chosen by the model.

    Call this on a worker thread. Passing apply=True for a mutating action is the caller's
    explicit approval. A failure is isolated to the named client. In a connect/disconnect
    request, clients=None selects detected clients. Profile is injectable for isolated tests.
    """
    if action not in ("status", "check", "connect", "disconnect") or (apply and action in ("status", "check")):
        raise ValueError("Only connect or disconnect may be applied.")
    if mode is not None and (mode not in MODES or action != "connect"):
        raise ValueError("Use prefer or adaptive when connecting.")
    profile = profile or Profile.current()
    if isinstance(clients, str):
        clients = [clients]
    selected = list(dict.fromkeys(CLIENTS if clients is None else clients))
    if any(name not in CLIENTS for name in selected):
        raise ValueError("Unknown agent.")
    results = []
    verified = set()
    for client in selected:
        config, skill = profile.paths(client)
        detected = profile.detected(client)
        row = {"client": client, "detected": detected, "config": str(config), "skill": str(skill) if skill else None,
               "changed": False, "mode": None, "skill_managed": False}
        if not detected and (action in ("status", "check") or clients is None):
            row.update(state="not_detected", detail="No local client, profile or command found.")
        else:
            try:
                with _locked(profile.state) if apply else contextlib.nullcontext():
                    state, detail, changes, probe = _plan(profile, client, action, launcher, mode, row)
                    if action == "check" and state == "managed":
                        row["tools"] = verify(probe)
                        row["verified"] = True
                        detail = "Local MCP handshake passed. Confirm client discovery after reloading."
                    if changes and apply:
                        if action == "connect" and _fingerprint(probe) not in verified:
                            verify(probe)
                            verified.add(_fingerprint(probe))
                        _commit(changes)
                        state = "connected" if action == "connect" else "disconnected"
                        detail = "Reload the client or start a fresh session."
                        row.update(changed=True, skill_managed=bool(action == "connect" and skill and row["mode"] == "prefer"))
                    elif changes and action == "connect":
                        state = "would_connect"
                    row.update(state=state, detail=detail)
            except Conflict as e:
                row.update(state="conflict", detail=str(e))
            except (ValueError, TypeError, KeyError, RecursionError):
                row.update(state="error", detail="Invalid client settings or registration record. No settings changed.")
            except OSError as e:
                row.update(state="error", detail=f"Settings unavailable ({type(e).__name__}). Check permissions or close the client.")
        results.append(row)
    return results


def cleanup(profile=None):
    """Used by the Windows uninstaller. Never detach a different app or standalone bundle."""
    profile = profile or Profile.current()
    try:
        ledger = _read(profile.state)
        if not ledger:
            return 0
        # Uninstall is one transaction. If any selected host cannot be restored,
        # leave the others working and let the user resolve the conflict first.
        with _locked(profile.state):
            ledger = _read(profile.state)
            if not ledger:
                return 0
            links = _json(ledger.decode("utf8"))
            mine = {key for key, record in links.items() if _object(record)["owner"] == _key(ROOT)}
            clients = [name for name in CLIENTS if _key(profile.paths(name)[0]) in mine]
            if len(mine) != len(clients):
                return 1  # A custom profile can be absent from the uninstall environment.
            changes = []
            for name in clients:
                _, _, group, _ = _plan(profile, name, "disconnect", None, None, {})
                changes.extend(step for step in group if step[0] != profile.state)
            if mine:
                for key in mine:
                    del links[key]
                after = (json.dumps(links, indent=2) + "\n").encode() if links else None
                _commit([*changes, (profile.state, ledger, after)])
            return 0
    except (Conflict, OSError, ValueError, TypeError, KeyError, RecursionError):
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("status", "check", "connect", "disconnect", "cleanup"))
    parser.add_argument("clients", nargs="*", metavar="CLIENT", help=", ".join(CLIENTS))
    parser.add_argument("--mode", choices=MODES, help="prefer adds a skill where supported (default), adaptive is MCP only.")
    parser.add_argument("--detected", action="store_true", help="Select all detected local clients.")
    parser.add_argument("--apply", action="store_true", help="Write the requested registration changes.")
    parser.add_argument("--launcher", help="Use 'python' or an absolute path to the trusted spacedive-core.exe or spacedive.exe.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "cleanup":
        if not args.apply or args.clients or args.detected or args.launcher or args.mode:
            parser.error("Use cleanup --apply only to remove this installation's managed entries.")
        return cleanup()
    if args.clients and args.detected:
        parser.error("Use client names or --detected, not both.")
    if not args.clients and not args.detected and args.action not in ("status", "check"):
        parser.error("Select one or more clients or pass --detected.")
    try:
        rows = manage(args.action, args.clients or None, apply=args.apply, launcher=args.launcher, mode=args.mode)
    except ValueError as e:
        parser.error(str(e))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    else:
        for row in rows:
            print(f"{row['client']}  {row['state']}  {row['mode'] or '-'}  {row['detail']}")
            if row["state"] != "not_detected":
                print(f"  {row['config']}")
                if row["skill"] and (row["skill_managed"] or row["mode"] == "prefer"):
                    print(f"  {row['skill']}")
        if not args.apply and args.action not in ("status", "check"):
            print("Preview only. Review paths, then add --apply to write.")
    return int(any(row["state"] in {"conflict", "error"} for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
