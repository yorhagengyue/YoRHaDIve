"""Record a demo: the real app driving the sandbox stage, captured as video.

    python tests/record_stage.py NAME [--seconds N] -- <args passed to spacedive>

Only the stage window's rectangle is recorded, so nothing else on the desktop ends up in
the file. Output: data/recordings/NAME.mp4
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
STATE = ROOT / "data" / "sandbox_state.json"
OUT = ROOT / "data" / "recordings"


def main() -> int:
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1:] if "--" in argv else []
    own = argv[:argv.index("--")] if "--" in argv else argv
    name = own[0]
    seconds = float(own[own.index("--seconds") + 1]) if "--seconds" in own else 60.0
    stage_script = own[own.index("--stage") + 1] if "--stage" in own else "sandbox_app.py"
    OUT.mkdir(parents=True, exist_ok=True)
    if STATE.exists():
        STATE.unlink()
    stage = subprocess.Popen([str(PY), str(ROOT / "tests" / stage_script)], cwd=ROOT)
    for _ in range(80):
        if STATE.exists():
            break
        time.sleep(0.1)
    time.sleep(0.8)
    x, y, w, h = json.loads(STATE.read_text("utf-8"))["rect"]
    w -= w % 2
    h -= h % 2
    target = OUT / f"{name}.mp4"
    grab = (f"ddagrab=output_idx=0:framerate=30:offset_x={x}:offset_y={y}:video_size={w}x{h}:draw_mouse=1,"
            "hwdownload,format=bgra")
    ff = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", grab,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", str(target)],
        stdin=subprocess.PIPE, cwd=ROOT)
    time.sleep(1.0)
    app = subprocess.Popen([str(PY), "-m", "spacedive", "--log", *extra], cwd=ROOT)
    t0 = time.time()
    while app.poll() is None and time.time() - t0 < seconds:
        time.sleep(0.2)
    if app.poll() is None:
        app.terminate()
    time.sleep(1.0)
    try:
        ff.stdin.write(b"q")
        ff.stdin.flush()
        ff.wait(timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        ff.kill()
    print("final state:", STATE.read_text("utf-8"))
    stage.terminate()
    print("video:", target, f"{target.stat().st_size / 1e6:.1f} MB" if target.exists() else "MISSING",
          f"{time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
