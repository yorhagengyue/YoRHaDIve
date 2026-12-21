"""Open our own test page in a browser with a throwaway profile and show what UI Automation exposes.

A fresh, empty profile directory is used, so none of the person's tabs, history or accounts
are opened or read. The browser window is closed again at the end.

    python tests/probe_browser.py [chrome|msedge] [--keep] [--run "指令" ...]
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from localdive import perception as P  # noqa: E402

CANDIDATES = {
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
    "msedge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
               r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
}


def launch(which: str) -> tuple[subprocess.Popen, Path]:
    exe = next((p for p in CANDIDATES[which] if Path(p).exists()), None)
    if not exe:
        raise SystemExit(f"{which} not found")
    profile = Path(tempfile.mkdtemp(prefix="localdive_browser_"))
    url = (ROOT / "tests" / "page.html").as_uri()
    proc = subprocess.Popen([exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                             "--disable-sync", "--window-size=1100,900", "--window-position=200,60", url])
    return proc, profile


def find_window(timeout: float = 15.0) -> int:
    end = time.time() + timeout
    while time.time() < end:
        for w in P.list_windows():
            if w.title.startswith("网页试验台"):
                return w.hwnd
        time.sleep(0.2)
    return 0


def main() -> int:
    which = next((a for a in sys.argv[1:] if a in CANDIDATES), "chrome")
    per = P.Perception()
    proc, profile = launch(which)
    try:
        hwnd = find_window()
        if not hwnd:
            print("test page window did not appear")
            return 1
        time.sleep(1.5)
        for attempt in range(3):
            snap = per.snapshot(hwnd)
            inter = [e for e in snap.elements if e.kind != "text"]
            print(f"attempt {attempt}: raw {snap.raw_count}, kept {len(snap.elements)}, interactive {len(inter)}, {snap.took_ms:.0f} ms")
            if any(e.name == "查询" for e in inter):
                break
            time.sleep(1.0)
        print(snap.listing())
        print("HWND", hwnd)
    finally:
        if "--keep" not in sys.argv:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            time.sleep(1.0)
            shutil.rmtree(profile, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
