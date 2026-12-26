"""Publish a complete personal App from NSIS private storage, without a profile.

The temporary Python interpreter lives outside the install tree. Only paths in
the new distribution are replaced. In particular an upgrade does not disconnect
agents, uninstall the previous version, or move/delete unrelated user files.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile


class Stop(Exception):
    def __init__(self, code):
        self.code = code


def require(ok, code=21):
    if not ok:
        raise Stop(code)


def identity(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    attrs = getattr(info, "st_file_attributes", 0)
    require(not (attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(info.st_mode)))
    if directory:
        require(stat.S_ISDIR(info.st_mode))
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        require(not attrs & stat.FILE_ATTRIBUTE_READONLY, 22)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def available(path):
    """Check existing program files without modifying them or stopping a host."""
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    access = kernel.CreateFileW
    access.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    access.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    # GENERIC_WRITE|DELETE, OPEN_EXISTING. A mapped image, a held file or a
    # write-protected destination fails before the old installation is touched.
    handle = access(str(path), 0x40010000, 7, None, 3, 0, None)
    require(handle != w.HANDLE(-1).value, 22)
    kernel.CloseHandle(handle)


def move(src, dst):
    # Windows rename refuses to replace a file that appeared after preflight.
    src.rename(dst)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").digest()


def publish(source, root):
    require(root.is_absolute() and root != Path(root.anchor) and ".." not in root.parts)
    for parent in [*reversed(root.parents), root]:
        identity(parent, directory=True)
    require(not (root.is_relative_to(source) or source.is_relative_to(root)))
    required = {"spacedive.exe", "Uninstall.exe", "runtime/python.exe", "runtime/pythonw.exe",
                "spacedive/shutdown.py", "spacedive/connect.py", "spacedive/connect_ui.py"}
    for name in required:
        require(identity(source / name), 24)

    # Always stage beside the destination. The system TEMP may be on another
    # drive. A copy error (including a full disk) leaves every live file intact.
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".spacedive-stage-", dir=root.parent) as temp:
        staged = Path(temp) / "new"
        shutil.copytree(source, staged, copy_function=shutil.copyfile)
        files = []
        dirs = []
        def fail(error):
            raise error
        for folder, subs, names in os.walk(staged, onerror=fail):
            rel = Path(folder).relative_to(staged)
            identity(root / rel, directory=True)
            for name in subs:
                dirs.append(rel / name)
            for name in names:
                key = rel / name
                require(digest(staged / key) == digest(source / key), 24)
                previous = identity(root / key)
                if previous:
                    available(root / key)
                files.append((key, previous, identity(staged / key)))
        require(required <= {p.as_posix() for p, _, _ in files}, 24)
        if not root.exists():
            move(staged, root)
            return
        if any(root.iterdir()):
            require(identity(root / "Uninstall.exe") and identity(root / "spacedive.exe"))
        # Hide launchers first, publish them last. Do not merge a partial
        # deployment with the previous client-facing entry points.
        entries = {"spacedive.exe", "spacedive-core.exe", "runtime/pythonw.exe", "runtime/python.exe", "Uninstall.exe"}
        files.sort(key=lambda item: item[0].as_posix() not in entries)
        replace(root, staged, files, dirs)


def replace(root, staged, files, dirs):
    # Backups are deliberately outside TemporaryDirectory. If someone edits a
    # file mid-rollback, keep the original and never erase their changes.
    backup = Path(tempfile.mkdtemp(prefix=".spacedive-previous-", dir=root.parent))
    old, new, created = [], [], []

    def discard_empty_backup():
        for folder in reversed(dirs):
            if (backup / folder).is_dir():
                (backup / folder).rmdir()
        backup.rmdir()

    try:
        for folder in dirs:
            if not identity(root / folder, directory=True):
                (root / folder).mkdir()
                created.append(root / folder)
        for rel, previous, _ in files:
            if previous:
                require(identity(root / rel) == previous, 22)
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                move(root / rel, backup / rel)
                old.append((rel, previous))
        for rel, _, incoming in reversed(files):
            require(identity(root / rel) is None, 22)
            move(staged / rel, root / rel)
            new.append((rel, incoming))
    except Exception:
        try:
            for rel, incoming in reversed(new):
                require(identity(root / rel) == incoming, 28)
                move(root / rel, staged / rel)
            for rel, previous in reversed(old):
                require(identity(root / rel) is None and identity(backup / rel) == previous, 28)
                move(backup / rel, root / rel)
            for path in reversed(created):
                path.rmdir()
            discard_empty_backup()
        except (OSError, Stop) as exc:
            raise Stop(28) from exc
        raise
    try:
        for rel, previous in old:
            require(identity(backup / rel) == previous, 27)
            (backup / rel).unlink()
        discard_empty_backup()
    except (OSError, Stop) as exc:
        raise Stop(27) from exc


def main():
    try:
        publish(Path(__file__).resolve().parent / "payload", Path(sys.argv[1]))
        return 0
    except Stop as exc:
        return exc.code
    except OSError as exc:
        return 22 if getattr(exc, "winerror", None) in {5, 32, 33} else 25
    except Exception:
        return 25


if __name__ == "__main__":
    raise SystemExit(main())
