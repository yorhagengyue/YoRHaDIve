"""Close only this installed copy before replacing/removing its program files."""
from __future__ import annotations

from time import monotonic, sleep

from PySide6.QtCore import QCoreApplication, QLockFile

from . import leaving
from .config import DATA, INSTALLED
from .instance import instance_lock, request


def main() -> int:
    if not INSTALLED:
        return 2
    if not leaving.end_all(8):                     # the hands it lent to Claude, see mcp.py
        return 1
    app = QCoreApplication([])
    widget = QLockFile(str(DATA / "desktop-widget.lock"))
    widget.setStaleLockTime(0)
    locks = (widget, instance_lock())
    deadline = monotonic() + 38
    for lock, is_widget in zip(locks, (True, False)):
        if not DATA.is_dir():
            break
        while not lock.tryLock(0):
            if monotonic() >= deadline:
                return 1
            request("stop", widget=is_widget, timeout=400)
            app.processEvents()
            sleep(0.15)
    # QLockFile is released just before the processes unload Qt's DLLs.
    sleep(0.35)
    for lock in locks:
        lock.unlock()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
