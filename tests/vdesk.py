"""A fresh, empty virtual desktop for a test that drives the real mouse and keyboard, so that
none of the person's own windows are on screen while it runs.

    before = vdesk.enter()
    ...
    vdesk.leave(before, ours=lambda w: w.title == "my test window")

`leave` closes the desktop only when nothing but our own windows is left on it; if the person's
windows are visible (the desktop was switched under us), it leaves everything alone.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from localdive import perception as P  # noqa: E402
from localdive.actions import Input  # noqa: E402


def enter() -> set[int]:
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
        return False
    Input().combo("ctrl+win+f4")
    time.sleep(1.0)
    return True
