"""Give spacedive ONE sentence on the real desktop, record what it does, check the result.

    python tests/run_task.py NAME "sentence" [--set key=value ...]

Safety, after the 2026-12-21 incident:
- the run happens on a fresh, empty virtual desktop;
- a watchdog looks at the visible windows four times a second. The moment a window shows up
  that this run cannot have opened (the person's own windows became visible, a chat popped
  up), the agent process is killed on the spot;
- afterwards only Calculator and the Explorer window of the demo folder are closed, and the
  virtual desktop is closed only if nothing else is on it.
Window titles of anything that is not ours are never printed.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from spacedive import perception as P  # noqa: E402
from spacedive.actions import Input  # noqa: E402

user32 = ctypes.WinDLL("user32")
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
DEMO = Path(r"D:\localdive-demo")
OUT = ROOT / "data" / "recordings"
LOG = ROOT / "data" / "session.log"
# parts of Windows itself (Start, search, notifications, the input method); never the person's content
SHELL = {"searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
         "lockapp.exe", "ffmpeg.exe"}
CALC = ("计算器", "Calculator")


def python_pids() -> set[int]:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         creationflags=0x08000000).stdout
    pids = set()
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) > 1 and cols[0].lower() in ("python.exe", "pythonw.exe"):
            try:
                pids.add(int(cols[1]))
            except ValueError:
                pass
    return pids


def main() -> int:
    plain = [a for a in sys.argv[1:] if not a.startswith("--")]
    sets = [a for a in sys.argv[1:] if a.startswith("--set")]
    name, task = plain[0], plain[1]
    if task.startswith("@"):               # the sentence from a UTF-8 file: the shell mangles Chinese arguments
        task = Path(task[1:]).read_text("utf-8").strip()
    DEMO.mkdir(exist_ok=True)
    had = {p.name for p in DEMO.iterdir()}
    old_py = python_pids()

    def ours(w) -> bool:
        p = w.process.lower()
        if p in ("applicationframehost.exe", "calculatorapp.exe"):
            return w.title in CALC or not w.title
        if p == "explorer.exe":
            # a File Explorer window carries a generic title for a moment while it opens
            names = {DEMO.name} | {q.name for q in DEMO.iterdir()}
            return (w.title in ("", "文件资源管理器", "File Explorer") or DEMO.name in w.title
                    or any(w.title == n or w.title.startswith(n + " ") for n in names))
        if p in ("python.exe", "pythonw.exe"):
            return P.window_pid(w.hwnd) not in old_py
        return p in SHELL

    per = P.Perception()
    inp = Input()
    inp.combo("ctrl+win+d")                # a new, empty virtual desktop
    time.sleep(1.5)
    before = {w.hwnd for w in P.list_windows()}
    print("windows visible on the new desktop before the run:", len(before))

    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{name}.mp4"
    ff = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         "ddagrab=output_idx=0:framerate=24:draw_mouse=1,hwdownload,format=bgra,scale=1920:-2",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", str(target)],
        stdin=subprocess.PIPE, cwd=ROOT)
    time.sleep(1.0)
    log_from = LOG.stat().st_size if LOG.exists() else 0
    args = [str(PY), "-m", "spacedive", "--no-stt", "--muted", "--log", "--auto-answer", "yes",
            "--exit-after", "1", "--say", task, *sets]
    t0 = time.time()
    app = subprocess.Popen(args, cwd=ROOT)
    aborted: list[str] = []
    seen_before: set[int] = set()
    while app.poll() is None:
        if time.time() - t0 > 240:
            print("run timed out; stopping the agent")
            app.kill()
            break
        strangers = [w for w in P.list_windows() if w.hwnd not in before and not ours(w)]
        # two looks in a row: a window of ours may show an unfinished title for one of them
        twice = [w for w in strangers if w.hwnd in seen_before]
        seen_before = {w.hwnd for w in strangers}
        if twice:
            app.kill()
            aborted = sorted({w.process for w in twice})
            print("STOPPED: windows that are not ours became visible, from:", aborted)
            break
        time.sleep(0.25)
    took = time.time() - t0
    time.sleep(1.0)

    # what the agent did, from its own log
    if LOG.exists():
        with open(LOG, encoding="utf-8") as f:
            f.seek(log_from)
            for line in f.read().splitlines():
                if any(k in line for k in ('"step ', "task_done", '"error"', "model ready", '"say"')):
                    print("  log:", line[:900])

    # what is really there now
    mine = [w for w in P.list_windows() if w.hwnd not in before and ours(w)]
    print(f"run took {took:.0f}s; our windows: {[(w.title[:30], w.process) for w in mine]}")
    for w in mine:
        if w.title in CALC:
            snap = per.snapshot(w.hwnd)
            shown = next((e.name for e in snap.elements if e.name.startswith(("显示为", "Display is"))), "?")
            print("calculator:", shown)
    now = sorted(p.name for p in DEMO.iterdir())
    print("demo folder now:", now, "| new:", sorted(set(now) - had))

    try:
        ff.stdin.write(b"q")
        ff.stdin.flush()
        ff.wait(timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        ff.kill()
    closing = [w for w in mine if w.process.lower() not in ("python.exe", "pythonw.exe") and w.process.lower() not in SHELL]
    for w in closing:
        user32.PostMessageW(w.hwnd, 0x0010, 0, 0)
    time.sleep(1.5)
    left = [w for w in P.list_windows() if w.hwnd not in before]
    if left:                               # something that is not ours is on screen: this is not our empty desktop
        print("not closing any virtual desktop; windows still visible here:", len(left))
    else:
        inp.combo("ctrl+win+f4")
        time.sleep(1.0)
    print("closed:", [w.title for w in closing])
    print("video:", target, f"{target.stat().st_size / 1e6:.1f} MB" if target.exists() else "MISSING")
    return 1 if aborted else 0


if __name__ == "__main__":
    raise SystemExit(main())
