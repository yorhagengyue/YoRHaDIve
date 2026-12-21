"""Cloud models on the same 21 planning cases as the local ones, through the app's own client.

    python tests/bench_cloud.py MODEL [MODEL ...] [--verbose]

Models run side by side (each one works through its cases in order), so the timings are what
a single request really takes. Results go to data/bench_cloud.json.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from bench_cases import CASES, effective  # noqa: E402
from bench_models import context  # noqa: E402
from localdive.cloud import CloudBrain  # noqa: E402
from localdive.commands import parse  # noqa: E402
from localdive.config import load_env  # noqa: E402


EFFORT = "low"
THINK = False


def run_model(model: str, env: dict, out: dict) -> None:
    b = CloudBrain(env["LD_CLOUD_BASE"], env["LD_CLOUD_KEY"], model, effort=EFFORT, think=THINK)
    b.warm()
    rows = []
    for c in CASES:
        t0 = time.perf_counter()
        first_line = None
        lines: list[str] = []
        try:
            for line in b.stream(context(c)):
                if first_line is None:
                    first_line = time.perf_counter() - t0
                lines.append(line)
        except Exception as e:  # noqa: BLE001
            rows.append({"case": c.name, "ok": False, "why": f"{type(e).__name__}: {e}"[:200]})
            continue
        total = time.perf_counter() - t0
        cmds = effective([x for x in (parse(ln) for ln in lines) if x])
        try:
            ok, why = c.check(cmds)
        except Exception as e:  # noqa: BLE001
            ok, why = False, f"{type(e).__name__}: {e}"
        rows.append({"case": c.name, "ok": bool(ok), "why": "" if ok else str(why)[:160],
                     "first_line_s": round(first_line if first_line is not None else total, 2),
                     "total_s": round(total, 2), "raw": "\n".join(lines)[:400]})
    good = sorted(r["first_line_s"] for r in rows if "first_line_s" in r)
    tot = sorted(r["total_s"] for r in rows if "total_s" in r)
    out[model] = {
        "model": model, "passed": sum(r["ok"] for r in rows), "of": len(rows),
        "median_first_line_s": good[len(good) // 2] if good else None,
        "p90_first_line_s": good[int(len(good) * 0.9)] if good else None,
        "median_total_s": tot[len(tot) // 2] if tot else None,
        "tokens_in": b.spent["in"], "tokens_out": b.spent["out"], "cache_read": b.spent["cache_read"],
        "cache_write": b.spent["cache_write"], "effort": EFFORT, "think": THINK, "dropped": sorted(b._drop),
        "rows": rows,
    }


def main() -> int:
    global EFFORT, THINK
    models = [a for a in sys.argv[1:] if not a.startswith("--")]
    verbose = "--verbose" in sys.argv
    for a in sys.argv[1:]:
        if a.startswith("--effort="):
            EFFORT = a.split("=", 1)[1]
        if a == "--think":
            THINK = True
    env = load_env()
    out: dict = {}
    threads = [threading.Thread(target=run_model, args=(m, env, out)) for m in models]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    path = ROOT / "data" / "bench_cloud.json"
    prev = json.loads(path.read_text("utf-8")) if path.exists() else {}
    prev.update(out)
    path.write_text(json.dumps(prev, ensure_ascii=False, indent=1), "utf-8")
    print("| model | passed | first line (median) | first line (p90) | whole reply | tokens in/out |")
    print("|---|---|---|---|---|---|")
    for m in models:
        s = out.get(m)
        if not s:
            continue
        print(f"| {m} | {s['passed']}/{s['of']} | {s['median_first_line_s']}s | {s['p90_first_line_s']}s |"
              f" {s['median_total_s']}s | {s['tokens_in']}/{s['tokens_out']} cache r{s['cache_read']} w{s['cache_write']}"
              f" dropped {s['dropped']} |")
    for m in models:
        s = out.get(m)
        if not s:
            continue
        for r in s["rows"]:
            if not r["ok"]:
                print(f"   {m} FAIL {r['case']}: {r['why']}")
                if verbose and r.get("raw"):
                    print("        " + r["raw"].replace("\n", " ⏎ ")[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
