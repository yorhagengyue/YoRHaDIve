"""The programs that are installed, and their own uninstallers, as Windows keeps them in its registry. The page in Settings starts
the very same command; finding the row there, its menu and its second question takes ten seconds and three replies of the planner."""
from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass

from .limits import is_program

HERE = sys.platform == "win32"
_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
DECLINED = 1223                                  # they said no to "Do you want to allow this app to make changes?"


@dataclass(frozen=True)
class Program:
    name: str
    command: str
    where: tuple = ()


def installed() -> list[Program]:
    """All that can be uninstalled and has a name, each once. Apps from the Store are not among them. (Some 10 ms.)"""
    if not HERE:
        return []
    import winreg as w
    out: dict[tuple, Program] = {}
    for hive, view in ((w.HKEY_CURRENT_USER, 0), (w.HKEY_LOCAL_MACHINE, w.KEY_WOW64_64KEY), (w.HKEY_LOCAL_MACHINE, w.KEY_WOW64_32KEY)):
        try:
            top = w.OpenKey(hive, _KEY, 0, w.KEY_READ | view)
        except OSError:
            continue
        with top:
            for i in range(w.QueryInfoKey(top)[0]):
                try:
                    key = w.EnumKey(top, i)
                    with w.OpenKey(top, key, 0, w.KEY_READ | view) as k:
                        got = {}
                        for n in ("DisplayName", "UninstallString", "SystemComponent", "NoRemove", "ParentKeyName"):
                            try:
                                got[n] = w.QueryValueEx(k, n)[0]
                            except OSError:
                                pass
                except OSError:
                    continue
                name, command = str(got.get("DisplayName", "")).strip(), str(got.get("UninstallString", "")).strip()
                if name and command and got.get("SystemComponent") != 1 and got.get("NoRemove") != 1 and not got.get("ParentKeyName"):
                    out.setdefault((name.casefold(), command.casefold()), Program(name, command, (hive, view, key)))
    return list(out.values())


def find(name: str, among: list[Program]) -> tuple[Program | None, list[str]]:
    """The one that is called so, and else the names it could be."""
    said = re.sub(r"\s+", " ", name).strip().casefold()
    same = [p for p in among if p.name.casefold() == said] or [p for p in among if is_program(p.name, said)]
    if len(same) == 1:
        return same[0], []
    near = same or [p for p in among if len(said) > 1 and (said in p.name.casefold() or p.name.casefold() in said)]
    return None, [p.name for p in near[:6]]


def there(p: Program) -> bool:
    """Is it still installed?"""
    import winreg as w
    try:
        w.OpenKey(p.where[0], f"{_KEY}\\{p.where[2]}", 0, w.KEY_READ | p.where[1]).Close()
        return True
    except OSError:
        return False


def split(command: str) -> tuple[str, str]:
    """"C:\\Program Files\\X\\uninst.exe /S" -> the file and what comes after it. Many are written without quotes."""
    command = os.path.expandvars(command.strip())
    if command.startswith('"'):
        file, _, rest = command[1:].partition('"')
    else:
        ends = [m.end() for m in re.finditer(r"\.(?:exe|com|bat|cmd)(?=\s|$)", command, re.I)]
        end = next((e for e in ends if os.path.isfile(command[:e])), ends[0] if ends else len(command.split(" ")[0]))
        file, rest = command[:end], command[end:]
    rest = rest.strip()
    if re.search(r"msiexec(?:\.exe)?$", file, re.I):
        rest = re.sub(r"/I\s*(?=\{)", "/X", rest, flags=re.I)      # "/I" would offer to repair it
    return file, rest


def _level(process: int) -> int | None:
    """How much a process may do (0x2000: an ordinary one, 0x3000: as administrator). None: we may not even ask it that."""
    adv, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    token, size, buf = wintypes.HANDLE(), wintypes.DWORD(), ctypes.create_string_buffer(128)
    if not adv.OpenProcessToken(wintypes.HANDLE(process), 0x8, ctypes.byref(token)):
        return None if ctypes.get_last_error() == 5 else 0
    try:
        if not adv.GetTokenInformation(token, 25, buf, len(buf), ctypes.byref(size)):
            return 0
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        adv.GetSidSubAuthorityCount.restype, adv.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD)
        adv.GetSidSubAuthorityCount.argtypes, adv.GetSidSubAuthority.argtypes = [ctypes.c_void_p], [ctypes.c_void_p, wintypes.DWORD]
        return adv.GetSidSubAuthority(sid, adv.GetSidSubAuthorityCount(sid)[0] - 1)[0]
    finally:
        kernel.CloseHandle(token)


_beyond: dict[int, bool] = {}


def beyond_us(pid: int) -> bool:
    """Does it run as administrator while we do not? Windows then lets no click and no key of ours through, without a word. (Some
    0.05 ms, once for each process.)"""
    if not HERE or not pid:
        return False
    if pid not in _beyond:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype, kernel.GetCurrentProcess.restype = wintypes.HANDLE, wintypes.HANDLE
        h = kernel.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        try:
            own, its = _level(kernel.GetCurrentProcess()) or 0x2000, _level(h)
        finally:
            kernel.CloseHandle(wintypes.HANDLE(h))
        if len(_beyond) > 500:
            _beyond.clear()
        _beyond[pid] = own < 0x3000 and (its is None or its > own)
    return _beyond[pid]


class Start:
    """Its uninstaller, on the way. Windows may ask for permission first, and does not come back before that is answered."""

    def __init__(self, p: Program) -> None:
        self.program = p
        self.error: int | None = None              # None: not known yet; 0: it runs
        self.file, self.rest = split(p.command)
        threading.Thread(target=self._go, daemon=True, name="uninstaller").start()

    def there(self) -> bool:
        return there(self.program)

    def _go(self) -> None:
        self.error = _shell(self.file, self.rest)


def _shell(file: str, rest: str) -> int:
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("mask", ctypes.c_ulong), ("hwnd", wintypes.HWND), ("verb", wintypes.LPCWSTR), ("file", wintypes.LPCWSTR),
                    ("rest", wintypes.LPCWSTR), ("folder", wintypes.LPCWSTR), ("show", ctypes.c_int), ("inst", wintypes.HINSTANCE), ("idl", ctypes.c_void_p),
                    ("cls", wintypes.LPCWSTR), ("key", wintypes.HKEY), ("hot", wintypes.DWORD), ("icon", wintypes.HANDLE), ("process", wintypes.HANDLE)]

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    info = Info(ctypes.sizeof(Info), 0x100 | 0x400, None, None, file, rest or None, os.path.expanduser("~"), 1)      # wait until it is started; no message box; and not in its own folder, which is to go
    ctypes.windll.ole32.CoInitializeEx(None, 2)
    try:
        return 0 if shell.ShellExecuteExW(ctypes.byref(info)) else ctypes.get_last_error() or -1
    finally:
        ctypes.windll.ole32.CoUninitialize()
