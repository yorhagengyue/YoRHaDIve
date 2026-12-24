"""New folders on the Mac are made with the keyboard: the Finder has no way to make several at once that its own Undo takes back."""
from __future__ import annotations

import os
from typing import Sequence

# To list what is in these the system asks the person first, and everything waits for the answer. There the window is asked, as before
_ASKS_FIRST = ("~/Desktop", "~/Documents", "~/Downloads", "~/Library/Mobile Documents", "~/Library/CloudStorage", "/Volumes", "~/.Trash")


def selected(hwnd: int, most: int = 3, secs: float = 1.5) -> tuple[list[str], int] | None:
    """The names (of a great many the first), and how many there are. None: it cannot be told (see system.selected, which reads the window)."""
    from . import perception
    return perception.Perception.chosen(hwnd, most, secs)


def place(hwnd: int, secs: float = 1.0) -> str | None:
    """The folder that this window shows, if the disk can be asked about it. None: the window is asked, which leaves out what is off
    the disk already."""
    from . import private
    path = private.folder_of(hwnd)
    if not path or any(private._inside(path, os.path.realpath(os.path.expanduser(p))) for p in _ASKS_FIRST):
        return None
    return None if names(path) is None else path               # (what cannot be listed would look as if nothing ever happened to it)


def names(path: str) -> frozenset[str] | None:
    """What is in this folder on the disk, and may be seen: the Finder writes its .DS_Store whenever it likes."""
    try:
        return frozenset(n for n in os.listdir(path) if not n.startswith(".") and n != "Icon\r")
    except OSError:
        return None


def new(hwnd: int, names: Sequence[str], secs: float = 4.0) -> bool | None:
    """None: nothing was made, it takes the keyboard."""
    return None
