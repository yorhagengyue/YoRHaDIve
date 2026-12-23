"""End-to-end check in a real browser: the agent fills in and presses things on our own test page.

Uses a throwaway browser profile (none of the person's tabs or accounts) and verifies each
step from the page itself, which mirrors its last action into the window title.

    python tests/e2e_browser.py [chrome|msedge] [--set key=value ...]
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from probe_browser import CANDIDATES, find_window, launch  # noqa: E402

from spacedive import perception as P  # noqa: E402
from spacedive.agent import Agent  # noqa: E402
from spacedive.config import Config  # noqa: E402

STEPS = [
    # (request, text that must appear in the window title afterwards, or None)
    ("点击搜索", None),
    ("输入本地模型", None),
    ("点击查询", "查询：本地模型"),
    ("勾上我已阅读说明", "已勾选"),
    ("点第二条链接", "点了第二条链接"),
    ("在留言里写上今晚八点开会，然后提交", "已提交：今晚八点开会"),
]


def main() -> int:
    which = next((a for a in sys.argv[1:] if a in CANDIDATES), "chrome")
    cfg = Config.load()
    for a in sys.argv[1:]:
        if a.startswith("--set="):
            k, _, v = a[6:].partition("=")
            cur = getattr(cfg, k)
            setattr(cfg, k, type(cur)(v))
    done = threading.Event()
    ready = threading.Event()
    last: dict = {}
    trace: list[str] = []

    def emit(ev: dict) -> None:
        if ev["type"] == "ready":
            ready.set()
        elif ev["type"] == "action":
            trace.append(ev["text"])
        elif ev["type"] == "confirm":
            trace.append(f"[asked: {ev['text']}]")
            threading.Timer(0.4, lambda: agent.answer(True)).start()
        elif ev["type"] == "error":
            trace.append(f"[error: {ev['text']}]")
        elif ev["type"] == "task_done":
            last.clear()
            last.update(ev)
            done.set()

    agent = Agent(cfg, emit)
    agent.start()
    if not ready.wait(180):
        print("agent not ready")
        return 1
    proc, profile = launch(which)
    passed = 0
    try:
        hwnd = find_window()
        if not hwnd:
            print("test page did not open")
            return 1
        time.sleep(2.0)
        agent.executor.input.focus_window(hwnd)
        time.sleep(0.5)
        for text, expect in STEPS:
            done.clear()
            trace.clear()
            t0 = time.perf_counter()
            agent.submit(text, "typed")
            if not done.wait(120):
                print(f"TIMEOUT  {text}")
                agent.stop()
                continue
            time.sleep(0.5)
            title = P.window_title(hwnd)
            ok = expect is None or expect in title
            passed += ok
            print(f"{'ok  ' if ok else 'FAIL'} {text}  [{last.get('path')}, first action {last.get('first_action_ms')} ms,"
                  f" total {round((time.perf_counter() - t0) * 1000)} ms]  -> {trace}")
            if not ok:
                print(f"       wanted title to contain {expect!r}, title is {title[:60]!r}")
    finally:
        agent.quit()
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        time.sleep(1.0)
        shutil.rmtree(profile, ignore_errors=True)
    print(f"browser e2e: {passed}/{len(STEPS)} with {cfg.model}")
    return 0 if passed == len(STEPS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
