"""Whole-desktop check on real Windows apps, recorded as video.

Runs on a fresh, empty virtual desktop so none of the windows already open are touched or
shown; the desktop is closed again at the end and every window the run opened is closed.
Files are only created under D:\\localdive-demo.

    python tests/e2e_desktop.py [NAME] [--set key=value ...]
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
from spacedive.actions import Input  # noqa: E402

user32 = ctypes.WinDLL("user32")
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
DEMO = Path(r"D:\localdive-demo")
OUT = ROOT / "data" / "recordings"


def running(image: str) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True, text=True,
                         creationflags=0x08000000).stdout
    return image.lower() in out.lower()


def main() -> int:
    name = next((a for a in sys.argv[1:] if not a.startswith("--")), "desktop_demo")
    sets = [a for a in sys.argv[1:] if a.startswith("--set")]
    if DEMO.exists():
        shutil.rmtree(DEMO)
    DEMO.mkdir()
    (DEMO / "报告草稿.txt").write_text("这是一份测试用的草稿。\n", "utf-8")
    (DEMO / "旧记录.txt").write_text("旧记录\n", "utf-8")

    steps = [
        "打开计算器，算一下 25 乘以 4",
        rf"打开 {DEMO}",
        "在这里新建一个文件夹，名字叫发票",
        "把这个窗口靠到屏幕左边",
        "切到计算器，再算 100 除以 8",
        "点击开始",
        "按 esc",
    ]
    if not running("SystemSettings.exe"):
        steps.append("打开设置，进入蓝牙和其他设备")
    else:
        print("Settings is already open on another desktop; skipping the Settings step")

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
    args = [str(PY), "-m", "spacedive", "--no-stt", "--muted", "--log", "--auto-answer", "yes",
            "--exit-after", str(len(steps))]
    for s in sets:
        args.append(s if "=" in s[5:] else s)
    for s in steps:
        args += ["--say", s]
    t0 = time.time()
    app = subprocess.Popen(args, cwd=ROOT)
    try:
        app.wait(timeout=300)
    except subprocess.TimeoutExpired:
        print("run timed out; stopping the app")
        app.terminate()
    took = time.time() - t0

    # what really happened
    mine = [w for w in P.list_windows() if w.hwnd not in before]
    print(f"run took {took:.0f}s; windows opened by the run: {[(w.title[:30], w.process) for w in mine]}")
    for w in mine:
        if w.title in ("计算器", "Calculator"):
            snap = per.snapshot(w.hwnd)
            shown = next((e.name for e in snap.elements if e.name.startswith(("显示为", "Display is"))), "?")
            print("calculator:", shown)
        if w.process.lower() == "explorer.exe":
            l, t, r, b = P.window_rect(w.hwnd)
            sw = user32.GetSystemMetrics(0)
            print(f"explorer window '{w.title[:30]}' spans x {l}..{r} of screen width {sw}")
        if w.process.lower() in ("systemsettings.exe", "applicationframehost.exe") and w.title in ("设置", "Settings"):
            snap = per.snapshot(w.hwnd)
            heads = [e.name for e in snap.elements if e.kind == "text"][:6]
            print("settings shows:", heads)
    print("folder 发票 exists:", (DEMO / "发票").is_dir(), "| contents:", sorted(p.name for p in DEMO.iterdir()))

    time.sleep(1.0)
    try:
        ff.stdin.write(b"q")
        ff.stdin.flush()
        ff.wait(timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        ff.kill()
    # Close ONLY what this run can prove it opened: Calculator, Settings, and the Explorer window
    # showing the demo folder. On 2026-12-21 this step closed every window that was not in
    # `before`; the virtual desktop had gone away mid-run, so that was nearly every window the
    # person had open. "Appeared since the start" is not proof of ownership.
    def ours(w) -> bool:
        if w.title in ("计算器", "Calculator", "设置", "Settings") and w.process.lower() == "applicationframehost.exe":
            return True
        return w.process.lower() == "explorer.exe" and w.title.startswith(DEMO.name)

    closing = [w for w in mine if ours(w)]
    for w in closing:
        user32.PostMessageW(w.hwnd, 0x0010, 0, 0)
    time.sleep(1.5)
    # only leave the virtual desktop if it is still the empty one we made
    strangers = [w.title[:30] for w in P.list_windows() if w.hwnd not in before and not ours(w)]
    if strangers:
        print("other windows are visible here, so this is not our empty desktop any more; not closing any desktop")
    else:
        inp.combo("ctrl+win+f4")
        time.sleep(1.0)
    print("closed:", [w.title for w in closing])
    print("video:", target, f"{target.stat().st_size / 1e6:.1f} MB" if target.exists() else "MISSING")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
