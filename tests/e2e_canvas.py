"""Control a window that lists no controls at all (everything is painted), using only the
text read off the screen.  Verifies from the sandbox's own record of what was clicked.

Opens and closes only its own sandbox window. Recognised screen text is never printed.

    python tests/e2e_canvas.py [--set=key=value ...]
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from localdive import perception as P  # noqa: E402
from localdive.agent import Agent  # noqa: E402
from localdive.config import Config  # noqa: E402

user32 = ctypes.WinDLL("user32")
STATE = ROOT / "data" / "sandbox_state.json"
STEPS = [
    ("点击蓝色", ["蓝色"]),
    ("点一下黄色，然后点红色", ["蓝色", "黄色", "红色"]),
    ("点击重置", []),
    ("依次点绿色、紫色、橙色", ["绿色", "紫色", "橙色"]),
]


def events() -> list[str]:
    return json.loads(STATE.read_text("utf-8"))["events"]


def main() -> int:
    cfg = Config.load()
    for a in sys.argv[1:]:
        if a.startswith("--set="):  # (--record=NAME is read further down)
            k, _, v = a[6:].partition("=")
            setattr(cfg, k, type(getattr(cfg, k))(v))
    done, ready, last, trace = threading.Event(), threading.Event(), {}, []

    def emit(ev: dict) -> None:
        if ev["type"] == "ready":
            ready.set()
        elif ev["type"] == "action":
            trace.append(ev["text"])
        elif ev["type"] == "task_done":
            last.clear()
            last.update(ev)
            done.set()

    if STATE.exists():
        STATE.unlink()
    import vdesk
    before = vdesk.enter()              # an empty virtual desktop: none of the person's windows on screen
    rec = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--record=")), "")
    ff = None
    if rec:
        (ROOT / "data" / "recordings").mkdir(parents=True, exist_ok=True)
        ff = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "ddagrab=output_idx=0:framerate=24:draw_mouse=1,hwdownload,format=bgra,scale=1920:-2",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
             str(ROOT / "data" / "recordings" / f"{rec}.mp4")], stdin=subprocess.PIPE, cwd=ROOT)
    stage = subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), str(ROOT / "tests" / "sandbox_canvas.py")])
    agent = Agent(cfg, emit)
    agent.start()
    passed = 0
    try:
        if not ready.wait(180):
            print("agent not ready")
            return 1
        for _ in range(80):
            if STATE.exists():
                break
            time.sleep(0.1)
        hwnd = next((w.hwnd for w in P.list_windows() if w.title == "画布试验台"), 0)
        if not hwnd or not agent.input.focus_window(hwnd):
            print("could not bring the sandbox to the front; not running")
            return 1
        time.sleep(0.6)
        for text, want in STEPS:
            if vdesk.strangers(before, lambda w: w.title == "画布试验台" or w.process.lower().startswith("python")):
                print("STOPPED: windows that are not ours are on screen")
                break
            if user32.GetForegroundWindow() != hwnd:
                agent.input.focus_window(hwnd)
                time.sleep(0.4)
            done.clear()
            trace.clear()
            agent.submit(text, "typed")
            if not done.wait(120):
                print("TIMEOUT ", text)
                agent.stop()
                continue
            time.sleep(0.4)
            got = events()
            ok = got == want
            passed += ok
            print(f"{'ok  ' if ok else 'FAIL'} {text}  [{last.get('path')}, first action {last.get('first_action_ms')} ms,"
                  f" total {last.get('ms')} ms]  clicked so far: {got}  commands: {len(trace)}")
            if not ok:
                print("       wanted:", want, "| commands:", [t for t in trace if t.split()[0] in ("click", "tap", "done", "look", "see")][:12])
    finally:
        if ff is not None:
            time.sleep(1.0)
            try:
                ff.stdin.write(b"q")
                ff.stdin.flush()
                ff.wait(timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                ff.kill()
        agent.quit()
        stage.terminate()
        try:
            stage.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        vdesk.leave(before, lambda w: False)
    spent = getattr(agent.brain, "spent", None)
    print(f"canvas e2e: {passed}/{len(STEPS)} with {agent.brain.model}, brain={cfg.brain}" + (f", tokens {spent}" if spent else ""))
    return 0 if passed == len(STEPS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
