"""Headless runner for testing: feed typed commands to the agent and print what it does.

    python -m localdive.cli "打开计算器" "点击七"

Element listings are never printed, only counts and the actions taken.
"""
from __future__ import annotations

import sys
import threading
import time

from .agent import Agent
from .config import Config


def main(argv: list[str]) -> int:
    cfg = Config.load()
    for a in list(argv):
        if a.startswith("--") and "=" in a:
            k, v = a[2:].split("=", 1)
            if k in vars(cfg):
                cur = getattr(cfg, k)
                setattr(cfg, k, type(cur)(v) if not isinstance(cur, bool) else v.lower() == "true")
            argv.remove(a)
    done = threading.Event()
    ready = threading.Event()
    t_submit = [0.0]

    def emit(ev: dict) -> None:
        kind = ev["type"]
        stamp = f"{(time.perf_counter() - t_submit[0]) * 1000:7.0f}ms" if t_submit[0] else "       -"
        if kind == "ready":
            ready.set()
        elif kind in ("task_done", "answer_end") or (kind in ("say", "setting", "error") and not agent.busy):
            print(stamp, kind, {k: v for k, v in ev.items() if k != "type"}, flush=True)
            done.set()
        elif kind == "confirm":
            print(stamp, "CONFIRM?", ev["text"], "-> auto-answering no (test run)", flush=True)
            agent.answer(False)
        elif kind in ("cursor",):
            return
        else:
            print(stamp, kind, {k: v for k, v in ev.items() if k != "type"}, flush=True)

    agent = Agent(cfg, emit)
    agent.apply_speed()
    agent.start()
    if not ready.wait(120):
        print("agent did not become ready")
        return 1
    for text in argv:
        done.clear()
        t_submit[0] = time.perf_counter()
        print(f"\n>>> {text}", flush=True)
        agent.submit(text, source="typed")
        if not done.wait(180):
            print("timed out")
            agent.stop()
            break
        time.sleep(0.4)
    agent.quit()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
