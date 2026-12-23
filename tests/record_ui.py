"""The real app with its panel, on the real desktop, driven by a scripted person, recorded.

The app records itself (--record): the overlay is left out of ordinary screen copies, so only its
own recorder can show it.

    python tests/record_ui.py NAME [SCRIPT] [--set=key=value ...]

Only this run's own File Explorer window on the demo folder and its Calculator are closed afterwards.
"""
from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from spacedive import perception as P  # noqa: E402

user32 = ctypes.WinDLL("user32")
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
DEMO = Path(r"D:\localdive-demo")


def main() -> int:
    plain = [a for a in sys.argv[1:] if not a.startswith("--")]
    name = plain[0]
    script = plain[1] if len(plain) > 1 else str(ROOT / "tests" / "ui_demo_script.txt")
    sets = [a for a in sys.argv[1:] if a.startswith("--set=")]
    if DEMO.exists():
        shutil.rmtree(DEMO)
    DEMO.mkdir()
    before = {w.hwnd for w in P.list_windows()}

    def pids(image: str) -> set[int]:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True, creationflags=0x08000000).stdout
        return {int(c[1]) for c in (line.replace('"', "").split(",") for line in out.splitlines()) if len(c) > 1 and c[1].isdigit()}

    programs = ("excel.exe", "winword.exe", "powerpnt.exe", "mspaint.exe")
    old = {image: pids(image) for image in programs}          # running before: never ended by this run
    out = ROOT / "data" / "recordings" / f"{name}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    app = subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "spacedive", "--no-stt", "--log",
                            "--script", script, "--record", str(out), *sets], cwd=ROOT)
    # where this run's own windows are, so that frames can be cropped to them when checking the recording
    import json
    rects: dict[str, list[int]] = {}
    end = time.time() + 480
    while app.poll() is None and time.time() < end:
        for w in P.list_windows():
            if w.hwnd in before:
                continue
            if w.process.lower() == "explorer.exe" and DEMO.name in w.title:
                rects["explorer"] = list(P.window_rect(w.hwnd))
            elif w.title in ("计算器", "Calculator"):
                rects["calculator"] = list(P.window_rect(w.hwnd))
        time.sleep(0.5)
    (ROOT / "data" / "ui_demo_rects.json").write_text(json.dumps(rects), "utf-8")
    if app.poll() is None:
        app.kill()
    closed = 0
    for w in P.list_windows():
        if w.hwnd in before:
            continue
        if w.title in ("计算器", "Calculator") or (w.process.lower() == "explorer.exe" and DEMO.name in w.title):
            user32.PostMessageW(w.hwnd, 0x0010, 0, 0)
            closed += 1
    for image in programs:                                      # programs the scripted person had it start
        for pid in pids(image) - old[image]:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
            closed += 1
    print("demo folder:", sorted(p.name for p in DEMO.iterdir()), "| windows of ours closed:", closed,
          "| video:", out.name, f"{out.stat().st_size / 1e6:.1f} MB" if out.exists() else "MISSING")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
