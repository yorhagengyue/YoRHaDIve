"""There is one mouse, and there may be many who would use it: the app, and a server of mcp.py for every session of Claude.

Two marks in one file, that go with the process that holds them. ERRAND: a session is in the middle of something, also while it thinks about
the next step; other sessions wait for its end. HAND: mouse and keyboard are in use at this moment. The app looks at that one alone:
whoever talks to it sits before the screen, and does not wait for a session that is thinking.
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import time
from pathlib import Path

ERRAND, HAND = 0, 1


class Turn:
    def __init__(self, what: int = ERRAND, path: Path | None = None) -> None:
        self.path, self.what = path or Path(os.environ.get("SPACEDIVE_LOCK") or Path(tempfile.gettempdir()) / "spacedive-desktop.lock"), what
        self.file = None

    def take(self) -> bool:
        if self.file or sys.platform != "win32":   # (on a Mac there is only the app)
            return True
        import msvcrt
        try:
            f = open(self.path, "a+b")
        except OSError:                            # nobody can tell then, and nobody is kept from working by it
            return True
        try:
            f.seek(self.what)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            f.close()
            return False
        self.file = f
        return True

    def leave(self) -> None:
        f, self.file = self.file, None
        if f:
            import msvcrt
            f.seek(self.what)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            f.close()


@contextlib.contextmanager
def alone(path: Path, secs: float = 1.0):
    """While one session writes a file, another one waits: for a moment, and then it goes on all the same. `path`: a file of its own for that,
    as the one that is written may be open in an editor."""
    turn, until = Turn(0, path), time.monotonic() + secs
    while not turn.take() and time.monotonic() < until:
        time.sleep(0.01)
    try:
        yield
    finally:
        turn.leave()
