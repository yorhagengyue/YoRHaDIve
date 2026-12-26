"""How the servers of mcp.py are ended when this copy of the program is replaced or taken away.

Every session of Claude has one running for as long as it lasts, with no window to close it by, and Windows does not let the files of a
running program be written over: an update with Claude open would come to a stop in the middle. So each of them waits for an event that
carries the name of its folder. Whoever sets it knows that all have gone when nobody has it any more.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import threading
import time
from ctypes import wintypes
from typing import Callable

from .config import ROOT


def _name() -> str:
    return "Local\\spacedive-mcp-" + hashlib.sha256(os.path.normcase(str(ROOT.resolve())).encode("utf8")).hexdigest()[:24]


def _kernel():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = k.OpenEventW.restype = wintypes.HANDLE
    k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.SetEvent.argtypes = k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    return k


def when_told(leave: Callable[[], None]) -> None:
    """In a server: `leave` is called, on another thread, when it has to go."""
    k = _kernel()
    event = k.CreateEventW(None, True, False, _name())

    def wait() -> None:
        if event and k.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
            leave()
    threading.Thread(target=wait, daemon=True, name="leaving").start()


def end_all(secs: float) -> bool:
    """Tell those of this folder to go. True when none is left."""
    k, until = _kernel(), time.monotonic() + secs
    while event := k.OpenEventW(0x0002, False, _name()):           # EVENT_MODIFY_STATE
        k.SetEvent(event)
        k.CloseHandle(event)
        if time.monotonic() > until:
            return False
        time.sleep(0.1)
    return ctypes.get_last_error() == 2                            # ERROR_FILE_NOT_FOUND. (Who may not open it does not know whether they have gone)
