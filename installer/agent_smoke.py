"""Run the actual trusted Windows Agent EXE against disposable, isolated profiles.

    python -I -B installer/agent_smoke.py --setup PATH.exe --scratch TEMP_PARENT [--previous OLD.exe]

The production /ISOLATED path uses an in-directory replacement for the HKCU key,
a real .lnk in a disposable Start Menu, and no visible or authenticated client.
This is a process environment test, not a security sandbox for untrusted binaries.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core_bundle  # noqa: E402

HOSTS = ("codex", "claude", "cursor", "claude-desktop")
SDK_CHECK = """
from pathlib import Path
import json, sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root / "sdk.zip"))
from spacedive_client import Spacedive
with Spacedive(timeout=10) as client:
    assert client.executable == root / "spacedive-core.exe"
    assert client.capabilities()["client"] == "sdk"
    assert client.status()["status"] == "idle"
    tools = {t["name"] for t in client.list_tools()}
    assert {"observe", "inspect", "status", "workflow", "cancel", "execute", "excel_preview"} <= tools
    table = {"workbook": "Book1", "sheet": "Sheet1", "source": "A2:B10", "start": "D2", "sum_by": 2}
    result = client.excel_preview("Preview the target range and sum cell.", table)
    assert result["range"] == "D2:E11" and result["sum_cell"] == "E11"
    assert result["workbook_accessed"] is False and result["preview_only"] is True
    assert client.capabilities()["worker_started"] is False
    print(json.dumps({"tools":len(tools), "range":result["range"], "sum_cell":result["sum_cell"]}))
"""


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def trusted(path):
    path = path.resolve(strict=True)
    require(path.name.startswith("spacedive-Agent-") and path.name.endswith("-x64.exe"), "installer_name")
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    require(path.with_suffix(".exe.sha256").read_text("ascii").split()[0] == digest, "installer_digest")
    return path


def acl(path):
    security = ctypes.WinDLL("advapi32", use_last_error=True).GetFileSecurityW
    length = ctypes.c_ulong()
    security(str(path), 4, None, 0, ctypes.byref(length))
    data = ctypes.create_string_buffer(length.value)
    require(security(str(path), 4, data, length.value, ctypes.byref(length)), "acl")
    return data.raw


def shortcut_target(path):
    """Ask IShellLinkW for the saved local target. Never invoke or resolve it."""
    c = ctypes
    ole = c.OleDLL("ole32")
    def guid(first):
        return c.create_string_buffer(uuid.UUID(first + "-0000-0000-c000-000000000046").bytes_le)

    def method(ptr, index, *types):
        table = c.cast(ptr, c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(c.c_long, c.c_void_p, *types)(table[index])

    link, file = c.c_void_p(), c.c_void_p()
    ole.CoInitialize(None)
    try:
        ole.CoCreateInstance(guid("00021401"), None, 1, guid("000214f9"), c.byref(link))
        require(method(link, 0, c.c_void_p, c.c_void_p)(link, guid("0000010b"), c.byref(file)) == 0, "shortcut_interface")
        require(method(file, 5, c.c_wchar_p, c.c_uint)(file, str(path), 0) == 0, "shortcut_load")
        data = c.create_unicode_buffer(2048)
        get_path = method(link, 3, c.c_wchar_p, c.c_int, c.c_void_p, c.c_uint)
        require(get_path(link, data, len(data), None, 4) == 0, "shortcut_getpath")
        return Path(data.value)
    finally:
        for ptr in (file, link):
            if ptr:
                method(ptr, 2)(ptr)
        ole.CoUninitialize()


def environment(folder):
    home = folder / "用户 日本語"
    paths = {"HOME": home, "USERPROFILE": home, "APPDATA": home / "roaming", "LOCALAPPDATA": home / "local",
             "CODEX_HOME": home / ".codex", "CLAUDE_CONFIG_DIR": home / ".claude", "TEMP": folder / "tmp",
             "TMP": folder / "tmp", "SPACEDIVE_AGENT_SANDBOX": folder}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    (folder / ".spacedive-agent-test").touch()
    windows = Path(os.environ["SystemRoot"])
    env = {key: str(path) for key, path in paths.items()}
    env.update(SystemRoot=str(windows), WINDIR=str(windows), PATH=str(windows / "System32"),
               HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):],
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
    return home, dict(env=env, cwd=folder, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def smoke(folder, setup, previous, report):
    home, options = environment(folder)
    app = home / "local/Programs/spacedive-agent"
    link = home / "roaming/Microsoft/Windows/Start Menu/Programs/spacedive Agent.lnk"
    registry = folder / "uninstall-record.json"
    configs = {"codex": home / ".codex/config.toml", "claude": home / ".claude/.claude.json",
               "cursor": home / ".cursor/mcp.json", "claude-desktop": home / "roaming/Claude/claude_desktop_config.json"}
    skills = {k: home / ("." + k) / "skills/spacedive-desktop/SKILL.md" for k in HOSTS[:-1]}
    for host, path in configs.items():
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b'# sample\r\n[mcp_servers.other]\r\ncommand="unused"\r\n'
                         b'[mcp_servers.other.tools.example]\r\napproval_mode="prompt"\r\n' if host == "codex" else
                         b'{ "permissions":{"ask":["sample"]}, "mcpServers":{"other":{"command":"unused"}} }\r\n')
    voice = home / "local/Programs/spacedive/spacedive.exe"
    preferences = home / "local/spacedive/config.json"
    for file in [voice, preferences]:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"untouched")
    original = {path: (path.read_bytes(), acl(path)) for path in [*configs.values(), voice, preferences]}

    def step(name):
        report["stage"] = name
        print(name, file=sys.stderr, flush=True)

    def run_installer(exe, code=0):
        uninstall = exe == app / "Uninstall.exe"
        marker = folder / "status.json"
        marker.unlink(missing_ok=True)
        proc = subprocess.run([str(exe), "/S", "/ISOLATED"], timeout=180, **options)
        # NSIS normally copies its uninstaller to TEMP and returns to its caller
        # before the child has finished. Wait for that child's actual outcome.
        until = time.monotonic() + 90
        while uninstall and not marker.exists() and time.monotonic() < until:
            time.sleep(.05)
        require(marker.is_file(), "missing_worker_status_" + str(proc.returncode))
        actual = json.loads(marker.read_bytes())
        require(actual == {"action": "uninstall" if uninstall else "install", "code": code},
                "unexpected_worker_status_" + str(actual["code"]))
        require(proc.returncode in ({0, code} if uninstall else {code}), "nsis_exit_" + str(proc.returncode))

    def cli(*args):
        proc = subprocess.run([str(app / "runtime/python.exe"), "-I", "-B", "-X", "utf8", "-m",
                               "spacedive.connect", *args, "--json"], **options, timeout=45)
        require(proc.returncode == 0, "cli_exit_" + str(proc.returncode))
        return {r["client"]: r for r in json.loads(proc.stdout)}

    def snapshots():
        return {p: p.read_bytes() for p in [*configs.values(), *skills.values(), link, registry, app / ".spacedive-agent.json"]}

    def shell():
        record = json.loads(registry.read_bytes())
        require(Path(record["InstallLocation"]) == app and link.is_file(), "shell_registration")
        require(shortcut_target(link) == app / "runtime/pythonw.exe", "shortcut_target")
        require("spacedive.connect_ui".encode("utf-16le") in link.read_bytes(), "shell_arguments")
        require((app / "spacedive-desktop.zip").is_file(), "optional_desktop_skill")
        require(not (app / "models").exists() and not (app / "codex").exists(), "agent_only")

    step("isolated_install")
    run_installer(previous or setup)
    shell()
    require(all((p.read_bytes(), acl(p)) == expected for p, expected in original.items()), "install_wrote_user_settings")
    require(all(r["state"] == "available" for r in cli("status").values()), "detect")
    step("client_consent")
    rows = cli("connect", "--detected", "--apply")
    require(set(rows) == set(HOSTS) and all(r["state"] == "connected" for r in rows.values()), "client_registration")
    require(all(p.is_file() for p in skills.values()), "prefer_skills")
    require(not (configs["claude-desktop"].parent / "skills").exists(), "desktop_skills")
    for name, path in configs.items():
        require(acl(path) == original[path][1], "preserve_acl")
        data = tomllib.loads(path.read_text("utf8")) if name == "codex" else json.loads(path.read_bytes())
        entry = data["mcp_servers" if name == "codex" else "mcpServers"]["spacedive"]
        require(Path(entry["command"]) == app / "spacedive-core.exe" and entry["args"] == ["--mcp", "--client", name]
                and entry["env"] == {"SPACEDIVE_ROUTE": "prefer"}, "route_arguments")
    before = snapshots()
    require(all(r["state"] == "managed" for r in cli("connect", "--detected", "--apply").values()), "idempotence")
    require(before == snapshots(), "repeat_side_effects")
    step("modes")
    rows = cli("connect", *HOSTS, "--mode", "adaptive", "--apply")
    require(all(r["mode"] == "adaptive" for r in rows.values()) and not any(p.exists() for p in skills.values()),
            "adaptive_mode")
    require(all(r["state"] == "managed" and r["mode"] == "adaptive" for r in cli("status").values()), "adaptive_status")
    if previous:
        step("adaptive_upgrade")
        protected = [*configs.values(), home / "local/spacedive/agent-links.json"]
        saved = {p: p.read_bytes() for p in protected}
        run_installer(setup)
        shell()
        rows = cli("check")
        require(set(rows) == set(HOSTS) and all(
            r["mode"] == "adaptive" and r.get("verified") and len(r["tools"]) == 14 for r in rows.values()
        ), "adaptive_upgrade_handshake")
        require(all(p.read_bytes() == saved[p] for p in protected)
                and not any(p.exists() for p in skills.values()), "adaptive_upgrade_settings")
        report["adaptive_upgrade"] = True
    cli("connect", *HOSTS, "--mode", "prefer", "--apply")
    before = snapshots()
    step("busy_upgrade")
    with subprocess.Popen([str(app / "spacedive-core.exe"), "--mcp"], **{**options, "stdin": subprocess.PIPE}) as proc:
        try:
            run_installer(setup, 22)
            require(proc.poll() is None and before == snapshots(), "busy_process_preserved")
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    step("failed_upgrade_rollback")
    old_identity = app.stat().st_ino
    # This is a real sharing violation at the shell publication step. The
    # installer must put the previous directory and shortcut back in place.
    with registry.open("rb"):
        run_installer(setup, 25)
    require(before == snapshots() and app.stat().st_ino == old_identity, "rollback")
    step("busy_shell")
    with link.open("rb"):
        run_installer(setup, 22)
    with subprocess.Popen([sys.executable, "-I", "-B", "-c", "import sys; print(1,flush=True); sys.stdin.read()"],
                          **{**options, "cwd": app, "stdin": subprocess.PIPE}) as proc:
        try:
            require(proc.stdout.readline().strip() == b"1", "terminal_started")
            run_installer(setup, 22)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    require(before == snapshots() and app.stat().st_ino == old_identity
            and not any(app.parent.glob(".agent-*")), "busy_shell_restore")
    step("resource_ownership")
    resource = app / "spacedive-desktop.zip"
    with resource.open("rb"):
        run_installer(setup, 22)
    require(before == snapshots(), "locked_resource")
    external = app / "preserve.txt"
    external.write_bytes(b"not owned by installer")
    run_installer(setup, 21)
    require(external.read_bytes() == b"not owned by installer", "foreign_file")
    external.unlink()
    resource.unlink()  # simulate a missing bundled component, repaired by the upgrade
    step("upgrade")
    run_installer(setup)
    shell()
    require(app.stat().st_ino != old_identity, "directory_switch")
    rows = cli("status")
    require(all(r["state"] in ("managed", "update") for r in rows.values()), "preserve_links")
    cli("connect", *HOSTS, "--mode", "prefer", "--apply")
    require(all(r["state"] == "managed" for r in cli("status").values()), "upgrade_links")
    checked = cli("check")
    require(all(r.get("verified") and {"manual", "execute", "capabilities"} <= set(r["tools"])
                for r in checked.values()), "client_handshake")
    step("packaged_manual")
    version, tools = core_bundle.check(core_bundle._probe(app / "spacedive-core.exe", folder))
    require(json.loads(registry.read_bytes())["DisplayVersion"] == version, "version")
    report.update(core=version, tools=len(tools), setup_bytes=setup.stat().st_size, pyc=len(list(app.rglob("*.pyc"))))
    step("packaged_sdk")
    sdk = subprocess.run([str(app / "runtime/python.exe"), "-I", "-B", "-X", "utf8", "-c", SDK_CHECK, str(app)],
                         timeout=30, **options)
    require(sdk.returncode == 0, "sdk_import_and_preview")
    report["sdk"] = json.loads(sdk.stdout)
    require(report["sdk"]["tools"] == len(tools), "sdk_catalog")
    step("protected_uninstall")
    before = snapshots()
    with configs["cursor"].open("rb"):
        run_installer(app / "Uninstall.exe", 23)
    require(before == snapshots(), "locked_host_settings_rollback")
    skill = skills["codex"]
    pristine = skill.read_bytes()
    skill.write_bytes(b"user edit")
    before = snapshots()
    run_installer(app / "Uninstall.exe", 23)
    require(before == snapshots(), "modified_skill_preserved")
    skill.write_bytes(pristine)
    step("uninstall")
    run_installer(app / "Uninstall.exe")
    require(not app.exists() and not registry.exists() and not link.exists(), "shell_cleanup")
    require(not any(app.parent.glob(".agent-*")), "staging_cleanup")
    require(not any(p.exists() for p in skills.values()), "skill_cleanup")
    require(not (home / "local/spacedive/agent-links.json").exists(), "ledger_cleanup")
    require(all((p.read_bytes(), acl(p)) == expected for p, expected in original.items()), "restore_exactly")
    until = time.monotonic() + 15
    while list((folder / "tmp").glob("ns*.tmp")) and time.monotonic() < until:
        time.sleep(.1)
    report.update(stage="done", hosts=list(HOSTS), rollback=True, exact_restore=True, real_user_registry=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--setup", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows only")
    report = {"stage": "prepare"}
    try:
        parent = args.scratch.resolve(strict=True)
        require(parent.is_dir() and len(parent.drive) == 2, "local_scratch")
        setup = trusted(args.setup)
        previous = trusted(args.previous) if args.previous else None
        with tempfile.TemporaryDirectory(prefix="sd-", dir="\\\\?\\" + str(parent)) as folder:
            smoke(parent / Path(folder).name, setup, previous, report)
    except Exception as exc:
        report["error"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
    print(json.dumps(report, indent=2))
    return int("error" in report)


if __name__ == "__main__":
    raise SystemExit(main())
