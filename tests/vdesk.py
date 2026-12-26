"""A fresh, empty virtual desktop for a test that drives the real mouse and keyboard, so that
none of the person's own windows are on screen while it runs.

    before = vdesk.enter()
    ...
    vdesk.leave(before, ours=lambda w: w.title == "my test window")

`leave` closes the desktop only when nothing but our own windows is left on it; if the person's
windows are visible (the desktop was switched under us), it leaves everything alone. Either way they are
taken back to the desktop they were on: a new one is put after all others, and when it is closed Windows
shows the one before it, which with nine of them was not where they had been.
"""
from __future__ import annotations

import sys
import time
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import perception as P  # noqa: E402
from spacedive.actions import Input  # noqa: E402


_home: list[bytes] = []


def desks() -> tuple[list[bytes], bytes]:
    """All virtual desktops from left to right, and the one that is shown."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops") as k:
        raw, now = (bytes(winreg.QueryValueEx(k, n)[0]) for n in ("VirtualDesktopIDs", "CurrentVirtualDesktop"))
    return [raw[i:i + 16] for i in range(0, len(raw), 16)], now


def go_home() -> None:
    home = _home.pop() if _home else b""
    for _ in range(40):
        ids, now = desks()
        if home not in ids or now == home or now not in ids:
            return
        Input().combo("ctrl+win+left" if ids.index(now) > ids.index(home) else "ctrl+win+right")
        time.sleep(0.4)


def enter() -> set[int]:
    _home[:] = [desks()[1]]
    Input().combo("ctrl+win+d")
    time.sleep(1.5)
    return {w.hwnd for w in P.list_windows()}


def strangers(before: set[int], ours) -> list:
    return [w for w in P.list_windows() if w.hwnd not in before and not ours(w)]


def leave(before: set[int], ours) -> bool:
    time.sleep(0.8)
    left = [w for w in P.list_windows() if w.hwnd not in before]
    if left:
        print(f"not closing the virtual desktop: {len(left)} window(s) still on it")
        go_home()
        return False
    Input().combo("ctrl+win+f4")
    time.sleep(1.0)
    go_home()
    return True
