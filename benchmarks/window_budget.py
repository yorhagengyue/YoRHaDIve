"""Reproduce a slow UI Automation provider using synthetic controls only.

Both paths return incomplete observations on the slow fixture. This measures
the wait for a timeout, not time to a correct result or agent throughput.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch


def run(runs: int, budget_ms: int) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_targets import BUTTON, Node, P, eyes
    from agent_report import stats

    def trial(ms, stalled):
        release = threading.Event()
        done = threading.Event()

        def answer():
            if stalled:
                release.wait(8)
            done.set()
            return Node(BUTTON, "Example")

        per = eyes(w1=answer)
        try:
            start = time.perf_counter()
            snap = per.snapshot(1, taskbar=False, budget_ms=ms)
            elapsed = (time.perf_counter() - start) * 1000
        finally:
            release.set()
        if not done.wait(1):
            raise RuntimeError("Synthetic reader did not exit")
        # The provider may still be unwinding after its answer was abandoned.
        for late in per._pending.values():
            late.thread.join(1)
        end = time.monotonic() + 1
        while P._OBSERVING:
            if time.monotonic() > end:
                raise RuntimeError("The observation worker did not exit")
            time.sleep(.005)
        expected = [] if stalled else ["Example"]
        if snap.partial != stalled or [e.name for e in snap.elements] != expected:
            raise RuntimeError("Unexpected completeness or content")
        return elapsed

    stubs = {"window_rect": lambda _: (0, 0, 800, 600), "window_title": lambda _: "Example",
             "window_pid": lambda h: h, "window_class": lambda _: "Example",
             "process_name": lambda _: "example.exe", "user32": Mock()}
    data = {"stalled_default_ms": [], "stalled_budget_ms": [], "ready_default_ms": [], "ready_budget_ms": []}
    with patch.multiple(P, **stubs):
        for i in range(runs):
            for stalled in (False, True):
                arms = [("default", None), ("budget", budget_ms)]
                for name, ms in (arms[::-1] if i % 2 else arms):
                    tag = "stalled" if stalled else "ready"
                    data[f"{tag}_{name}_ms"].append(trial(ms, stalled))
    return {"kind": "synthetic_provider", "budget_ms": budget_ms, "stalled_result": "partial, no controls",
            "ready_result": "complete, one control", "metrics": {k: stats(v) for k, v in data.items()}, "samples": data}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--budget-ms", type=int, default=120)
    args = parser.parse_args()
    if sys.platform != "win32" or args.runs <= 0 or not 0 < args.budget_ms < 4500:
        parser.error("Windows, positive runs and budget-ms between 1 and 4499 required")
    print(json.dumps(run(args.runs, args.budget_ms), indent=2))
