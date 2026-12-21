"""Open Calculator, snapshot only that window, print timing and the element listing.

Reads nothing from any other window, so it is safe to run while other apps are open.
"""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdive import perception as P  # noqa: E402

per = P.Perception()
before = {w.hwnd for w in P.list_windows()}
subprocess.Popen(["calc.exe"])
hwnd = 0
for _ in range(60):
    time.sleep(0.1)
    for w in P.list_windows():
        if w.hwnd not in before and "calc" in w.process.lower() + w.title.lower() or (
                w.hwnd not in before and w.title in ("计算器", "Calculator")):
            hwnd = w.hwnd
            title = w.title
    if hwnd:
        break
if not hwnd:
    print("calculator window not found; new windows:",
          [(w.title, w.process) for w in P.list_windows() if w.hwnd not in before])
    sys.exit(1)
time.sleep(0.8)
times = []
for _ in range(5):
    snap = per.snapshot(hwnd)
    times.append(round(snap.took_ms, 1))
print("window:", snap.title, "|", snap.process, "| raw elements:", snap.raw_count,
      "| kept:", len(snap.elements), "| ms:", times)
print(snap.listing())
print("find('七'/'Seven'):", snap.find("七") or snap.find("Seven"))
print("HWND", hwnd)
