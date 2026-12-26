"""Installer worker. Runs from the NSIS private directory using embedded CPython 3.13.

No agent is connected here. The visible, separate opt-in window is started by NSIS
after a successful interactive install. A silent install never authorizes an agent.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
NAME = "spacedive-agent"
MARKER = ".spacedive-agent.json"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\spacedive.Agent"
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
kernel.CreateFileW.restype = w.HANDLE
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
kernel.CreateMutexW.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]


class Stop(Exception):
    def __init__(self, code):
        self.code = code


def check(ok, code=24):
    if not ok:
        raise Stop(code)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def regular(path, *, folder=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    check(not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT), 21)
    if folder:
        check(stat.S_ISDIR(info.st_mode), 21)
    else:
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 21)
    return True


def directory(path):
    check(path.is_absolute() and path.drive and not path.drive.startswith("\\") and ".." not in path.parts, 20)
    for parent in [*reversed(path.parents), path]:
        regular(parent, folder=True)


def isolation(scope, root, menu):
    local = Path(os.environ["LOCALAPPDATA"])
    check(root == local / "Programs" / NAME, 20)
    directory(root)
    directory(menu)
    token = os.environ.get("SPACEDIVE_AGENT_SANDBOX")
    if scope == "user":
        check(not token, 20)
        return None
    check(scope == "isolated" and token, 20)
    base = Path(token)
    directory(base)
    check(regular(base / ".spacedive-agent-test"), 20)
    for key in ("LOCALAPPDATA", "USERPROFILE", "HOME", "APPDATA", "TEMP", "TMP", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        path = Path(os.environ[key])
        check(path.is_relative_to(base), 20)
        directory(path)
    check(menu.is_relative_to(base) and HERE.is_relative_to(base), 20)
    return base


def safe_name(name):
    rel = PurePosixPath(name)
    check(name == rel.as_posix() and rel.parts and not rel.is_absolute() and ".." not in rel.parts
          and "\\" not in name and ":" not in name and not any(os.path.isreserved(p) for p in rel.parts))
    return rel


def inventory(folder):
    files = {}
    def fail(_error):
        raise Stop(21)
    for here, dirs, names in folder.walk(on_error=fail):
        for name in dirs:
            check(regular(here / name, folder=True), 21)
        for name in names:
            path = here / name
            check(regular(path), 21)
            files[path.relative_to(folder).as_posix()] = path
    return files


def check_delete_access(path, *, folder=False):
    # A terminal's current directory blocks a directory rename even when no
    # executable is running. A Start Menu link can also be held by the shell.
    flags = 0x02000000 if folder else 0  # FILE_FLAG_BACKUP_SEMANTICS
    handle = kernel.CreateFileW(str(path), 0x10000, 7, None, 3, flags, None)
    check(handle != w.HANDLE(-1).value, 22)
    kernel.CloseHandle(handle)


def idle(root):
    # An idle stdio server can hold only the native executable. Never terminate
    # another process. Request an exclusive write handle without changing a byte.
    check_delete_access(root, folder=True)
    for rel in ("spacedive-core.exe", "runtime/python.exe", "runtime/pythonw.exe", "runtime/python313.dll"):
        path = root / rel
        if regular(path):
            # A shared broker may still be winding down after the last host
            # disconnected. Give it its normal idle grace period, never kill it.
            deadline = time.monotonic() + (5.5 if rel == "spacedive-core.exe" else 0)
            while True:
                handle = kernel.CreateFileW(str(path), 0x40000000, 0, None, 3, 0, None)
                if handle != w.HANDLE(-1).value:
                    kernel.CloseHandle(handle)
                    break
                check(time.monotonic() < deadline, 22)
                time.sleep(.1)


def existing(root):
    if not root.exists():
        return None
    check(regular(root / MARKER), 21)
    idle(root)
    record = json.loads((root / MARKER).read_bytes())
    check(record["product"] == NAME and Path(record["root"]) == root, 21)
    files = inventory(root)
    files.pop(MARKER)
    # A new setup can replace a missing component. It cannot adopt foreign
    # content or delete a file whose bytes no longer match the installation.
    check(set(files) <= set(record["files"]), 21)
    for name, path in files.items():
        # Check delete sharing too. A developer may still hold sdk.zip open
        # with no running Core process, or an external editor may hold a module.
        check(not path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY, 22)
        check_delete_access(path)
        check(sha(path) == record["files"][name], 21)
    record["files"] = {name: record["files"][name] for name in files}
    return record


def retire(folder, record):
    # Only delete named files from a verified, retired copy. A new or changed
    # file is preserved, and a directory is removed only when it is empty.
    for name, digest in record["files"].items():
        path = folder / safe_name(name)
        if regular(path) and sha(path) == digest:
            path.unlink()
    (folder / MARKER).unlink(missing_ok=True)
    for directory_path, _, _ in folder.walk(top_down=False):
        directory_path.rmdir()


def write_file(path, content):
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as f:
        candidate = Path(f.name)
        f.write(content)
    try:
        candidate.replace(path)
    finally:
        candidate.unlink(missing_ok=True)


class Shell:
    """Only this product's Start Menu shortcut and its own, per-user uninstall key."""
    def __init__(self, root, menu, sandbox, owner):
        self.root = root
        self.link = menu / "spacedive Agent.lnk"
        self.test = sandbox / "uninstall-record.json" if sandbox else None
        self.before = self.link.read_bytes() if regular(self.link) else None
        self.old_values = self.read()
        if self.before is not None:
            check(owner and owner["shortcut"] == sha(self.link), 21)
            check_delete_access(self.link)
        if self.old_values:
            check(owner and Path(self.old_values["InstallLocation"]) == root, 21)

    def read(self):
        if self.test:
            return json.loads(self.test.read_bytes()) if regular(self.test) else {}
        import winreg
        try:
            handle = winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            return {}
        with handle:
            return {name: value for name, value, _ in (
                winreg.EnumValue(handle, i) for i in range(winreg.QueryInfoKey(handle)[1]))}

    def registry(self, values):
        if self.test:
            write_file(self.test, json.dumps(values).encode() if values else None)
            return
        import winreg
        access = winreg.KEY_WRITE | winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, access) as handle:
            # Leave values added by an unrelated program alone.
            for name in self.values("", 0).keys() - values.keys():
                try:
                    winreg.DeleteValue(handle, name)
                except FileNotFoundError:
                    pass
            for name, value in values.items():
                if name in self.values("", 0):
                    kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
                    winreg.SetValueEx(handle, name, 0, kind, value)
            empty = winreg.QueryInfoKey(handle)[:2] == (0, 0)
        if empty:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, KEY, winreg.KEY_WOW64_64KEY)

    def values(self, version, size):
        uninstall = f'"{self.root / "Uninstall.exe"}"'
        return {
            "DisplayName": "spacedive Agent", "DisplayVersion": version, "Publisher": "spacedive",
            "InstallLocation": str(self.root), "DisplayIcon": str(self.root / "Agent.ico"),
            "UninstallString": uninstall, "QuietUninstallString": uninstall + " /S",
            "NoModify": 1, "NoRepair": 1, "EstimatedSize": size // 1024,
        }

    def publish(self, record):
        if record:
            size = sum(path.stat().st_size for path in inventory(self.root).values())
            write_file(self.link, (HERE / "Agent.lnk").read_bytes())
            self.registry(self.values(record["version"], size))
        else:
            write_file(self.link, None)
            self.registry({})

    def restore(self):
        if (self.link.read_bytes() if regular(self.link) else None) != self.before:
            write_file(self.link, self.before)
        if self.read() != self.old_values:
            self.registry(self.old_values)


def child(folder, *args):
    try:
        subprocess.run([str(folder / "runtime/python.exe"), "-I", "-B", "-X", "utf8", *args], cwd=folder,
                       env={**os.environ, "SPACEDIVE_CORE_MODE": "standalone"},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        raise Stop(24) from None


def unpack(folder, root, bundle):
    sources = bundle["files"]
    for name in sources:
        rel = safe_name(name)
        if rel.parts[0] == "runtime":
            src, dst = HERE / rel, folder / rel
            check(regular(src))
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    with tarfile.open(HERE / "agent.tar.xz", "r:xz") as tar:
        for member in tar:
            rel = safe_name(member.name)
            check(member.isfile() and member.name in sources and rel.parts[0] != "runtime")
            dst = folder / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as src, dst.open("xb") as out:
                while block := src.read(1024 * 1024):
                    out.write(block)
    check({n: sha(p) for n, p in inventory(folder).items()} == sources)
    child(folder, "-m", "compileall", "-q", "-f", "--invalidation-mode", "checked-hash", "spacedive", "lib")
    caches = set(bundle["caches"])
    files = inventory(folder)
    check(set(files) == set(sources) | caches)
    for name in caches:
        with files[name].open("rb") as f:
            check(f.read(8)[4:] == b"\x03\x00\x00\x00")
    (folder / "Uninstall.exe").write_bytes((HERE / "Uninstall.exe").read_bytes())
    record = {"product": NAME, "root": str(root), "version": bundle["version"], "shortcut": sha(HERE / "Agent.lnk"),
              "files": {name: sha(path) for name, path in inventory(folder).items()}}
    (folder / MARKER).write_text(json.dumps(record, separators=(",", ":")), "utf8")
    return record


def verify(folder):
    child(folder, "-c", "from spacedive.connect import _entry, _route, verify, CLIENTS\n"
                        "for name in CLIENTS: verify(_route(_entry(None), name, 'prefer'))")


def supported_upgrade(before, target):
    if tuple(map(int, target.split("."))) >= tuple(map(int, before["version"].split("."))):
        return True
    # One pre-release build carried an experimental version number. This path
    # runs only after existing() verifies every file of the installed product.
    files = before["files"]
    return (target == "2.3.0"
            and files.get("spacedive-core.exe") == "8a20c0cf6ee0b6b61c52959825aa35dc24fb9991cd7f9c910589fb6ed6448111"
            and files.get("core-version.txt") == "b97c7f28087977393a99695de8e3a57be7f2c904d9f4132f04c5666a0be39be7"
            and hashlib.sha256((before["version"] + "\r\n").encode("ascii")).hexdigest() == files["core-version.txt"])


def apply(action, root, menu, sandbox, expected):
    before = existing(root)
    shell = Shell(root, menu, sandbox, before)
    root.parent.mkdir(exist_ok=True, parents=True)
    # An old copy never goes into an auto-deleted TemporaryDirectory. It stays
    # recoverable until the new server and shell entry have both been confirmed.
    if action == "install":
        check(sha(HERE / "agent.json") == expected)
        bundle = json.loads((HERE / "agent.json").read_bytes())
        check(bundle["product"] == NAME)
        if before:
            check(supported_upgrade(before, bundle["version"]), 26)
    else:
        check(action == "uninstall" and before, 21)
        # Load the verified module before the atomic rename so its ownership key
        # still describes the original install path when detaching the clients.
        sys.path.insert(0, str(root))
        from spacedive import connect
        check(connect.ROOT == root, 21)

    with tempfile.TemporaryDirectory(prefix=".agent-stage-", dir=root.parent) as folder:
        staged = Path(folder) / NAME
        if action == "install":
            staged.mkdir()
            after = unpack(staged, root, bundle)
            verify(staged)
        else:
            after = None
        backup = None
        if before:
            idle(root)
            backup = Path(tempfile.mkdtemp(prefix=".agent-previous-", dir=root.parent)) / NAME
            try:
                root.rename(backup)
            except OSError as exc:
                backup.parent.rmdir()
                if exc.winerror in {5, 32, 33}:
                    raise Stop(22) from exc
                raise
        activated = False
        try:
            if after:
                staged.rename(root)
                activated = True
                verify(root)
            shell.publish(after)
            if not after:
                check(connect.cleanup() == 0, 23)
        except Exception:
            try:
                if activated:
                    root.rename(staged)
                if backup:
                    backup.rename(root)
                    backup.parent.rmdir()
                shell.restore()
            except (OSError, Stop) as exc:
                # Do not report that a rollback succeeded if another process
                # started using this path during the short publication window.
                raise Stop(28) from exc
            raise
        if backup:
            # Publication (and for uninstall, settings cleanup) has committed.
            # A late reader of the retired copy must never trigger a rollback.
            until = time.monotonic() + 2
            while True:
                try:
                    if regular(backup, folder=True):
                        retire(backup, before)
                    backup.parent.rmdir()
                    break
                except (OSError, Stop) as exc:
                    if time.monotonic() >= until:
                        raise Stop(27) from exc
                    time.sleep(.1)


def main():
    action, scope, location, menu_path, expected = sys.argv[1:]
    root, menu = Path(location), Path(menu_path)
    sandbox = isolation(scope, root, menu)
    ident = hashlib.sha256(os.path.normcase(location).encode()).hexdigest()[:24]
    mutex = kernel.CreateMutexW(None, False, "Local\\spacedive.Agent." + ident)
    error = ctypes.get_last_error()
    try:
        check(mutex and error != 183, 22)
        apply(action, root, menu, sandbox, expected)
        code = 0
    except Stop as e:
        code = e.code
    except Exception:
        code = 25
    finally:
        if mutex:
            kernel.CloseHandle(mutex)
    if sandbox:
        write_file(sandbox / "status.json", json.dumps({"action": action, "code": code}).encode())
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Stop as exc:
        raise SystemExit(exc.code)
