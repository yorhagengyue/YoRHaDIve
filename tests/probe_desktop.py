"""What does the agent see of the whole desktop?  Prints the taskbar section and timing.

Only the taskbar (app names, tray, clock) is printed; the content of the window in front is
summarised as a count.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from spacedive import perception as P  # noqa: E402

per = P.Perception()
times = []
for _ in range(4):
    snap = per.snapshot()
    times.append(round(snap.took_ms))
main = [e for e in snap.elements if not e.zone]
bar = [e for e in snap.elements if e.zone == "taskbar"]
print(f"window in front: {len(main)} elements (not printed) | taskbar: {len(bar)} elements | ms: {times}")
for e in bar:
    print("  ", e.line())
