"""Does whole-screen text recognition find the painted labels of the canvas sandbox?

Opens the canvas sandbox (a window with no listable controls), reads the WHOLE screen, and
prints only the hits that fall inside that sandbox window plus timing. Text recognised
elsewhere on the screen is counted, never printed.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from spacedive import perception as P  # noqa: E402
from spacedive.screen_ocr import ScreenReader  # noqa: E402

P.ensure_dpi_aware()
state = ROOT / "data" / "sandbox_state.json"
if state.exists():
    state.unlink()
proc = subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), str(ROOT / "tests" / "sandbox_canvas.py")])
try:
    for _ in range(80):
        if state.exists():
            break
        time.sleep(0.1)
    time.sleep(1.0)
    x, y, w, h = json.loads(state.read_text("utf-8"))["rect"]
    reader = ScreenReader()
    times = []
    for _ in range(3):
        hits = reader.read()
        times.append(round(reader.last_ms))
    inside = [t for t in hits if x <= (t.rect[0] + t.rect[2]) / 2 <= x + w and y <= (t.rect[1] + t.rect[3]) / 2 <= y + h]
    print(f"language {reader.language}; whole screen: {len(hits)} pieces of text in {times} ms; inside the sandbox: {len(inside)}")
    for t in inside:
        print("  ", repr(t.text), t.rect)
    region_hits = reader.read((x, y, x + w, y + h))
    print(f"sandbox window only: {len(region_hits)} pieces in {reader.last_ms:.0f} ms")
finally:
    proc.terminate()
