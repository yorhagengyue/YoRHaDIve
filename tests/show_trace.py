"""Print data/apps_trace.log: every step of every task of the last app runs, one line each."""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
for line in open(Path(__file__).resolve().parents[1] / "data" / "apps_trace.log", encoding="utf-8"):
    t, _, js = line.partition(" ")
    ev = json.loads(js)
    k = ev["type"]
    if k == "log" and ev["text"].startswith("step"):
        head, _, tail = ev["text"].partition(" -> ")
        first = head.split("'first_token_s': ")[1].split(",")[0] if "first_token_s" in head else "?"
        print(t, head.split(":")[0], f"首字 {first}s", "->", tail[:int(sys.argv[1]) if len(sys.argv) > 1 else 600])
    elif k in ("task", "say", "gear", "confirm", "error", "task_done", "setting"):
        print(t, k, {a: b for a, b in ev.items() if a not in ("type", "rect", "at", "win")})
