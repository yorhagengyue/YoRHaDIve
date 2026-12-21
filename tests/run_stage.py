"""Run the real app against the sandbox stage and save cropped screenshots of the stage only.

    python tests/run_stage.py [--shots N] [--every SECONDS] -- <args passed to localdive>

Screenshots are cropped to the stage window, so nothing else on the desktop is captured.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import mss
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
STATE = ROOT / "data" / "sandbox_state.json"
SHOTS = ROOT / "data" / "shots"


def main() -> int:
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1:] if "--" in argv else []
    own = argv[:argv.index("--")] if "--" in argv else argv
    every = float(own[own.index("--every") + 1]) if "--every" in own else 0.6
    limit = int(own[own.index("--shots") + 1]) if "--shots" in own else 40
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in SHOTS.glob("*.png"):
        old.unlink()
    if STATE.exists():
        STATE.unlink()
    stage = subprocess.Popen([str(PY), str(ROOT / "tests" / "sandbox_app.py")], cwd=ROOT)
    for _ in range(80):
        if STATE.exists():
            break
        time.sleep(0.1)
    time.sleep(0.6)
    rect = json.loads(STATE.read_text("utf-8"))["rect"]
    app = subprocess.Popen([str(PY), "-m", "localdive", "--log", *extra], cwd=ROOT)
    n = 0
    with mss.mss() as grab:
        box = {"left": rect[0], "top": rect[1], "width": rect[2], "height": rect[3]}
        while app.poll() is None and n < limit:
            time.sleep(every)
            raw = grab.grab(box)
            Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").save(SHOTS / f"shot{n:02d}.png")
            n += 1
    try:
        app.wait(timeout=60)
    except subprocess.TimeoutExpired:
        app.kill()
    print("final state:", STATE.read_text("utf-8"))
    stage.terminate()
    print("shots:", n, "rect:", rect)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
