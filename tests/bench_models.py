"""Compare local models as the planner: accuracy on tests/bench_cases.py and speed on this PC.

    python tests/bench_models.py MODEL [MODEL ...] [--verbose]

Uses the exact system prompt and command parser the app uses. Results are appended to
data/bench_results.json so runs can be compared later.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from bench_cases import CASES, Case, effective  # noqa: E402
from localdive.brain import system_prompt  # noqa: E402

SYSTEM = system_prompt()      # the prompt exactly as the app sends it, settings lines included
from localdive.commands import parse  # noqa: E402

HOST = __import__("os").environ.get("LD_OLLAMA", "http://127.0.0.1:11434")
client = httpx.Client(timeout=httpx.Timeout(300.0, connect=5.0))


def context(c: Case) -> list[dict]:
    msgs: list[dict] = []
    for user, reply in c.history:
        msgs += [{"role": "user", "content": user}, {"role": "assistant", "content": reply}]
    parts = []
    if c.task:
        parts.append(f"Task: {c.task}")
    parts.append(f"Open apps: {c.apps}")
    parts.append(f'Window in front: "{c.front}" ({c.process})')
    parts.append("Elements:\n" + c.listing)
    msgs.append({"role": "user", "content": "\n".join(parts)})
    return msgs


def ask(model: str, messages: list[dict], think: object) -> dict:
    body = {"model": model, "stream": True, "keep_alive": "10m",
            "messages": [{"role": "system", "content": SYSTEM}, *messages],
            "options": {"num_ctx": 8192, "num_predict": PREDICT, "temperature": 0}}
    if think is not None:
        body["think"] = think
    t0 = time.perf_counter()
    first_line = None
    text = ""
    thinking = 0
    stats: dict = {}
    with client.stream("POST", f"{HOST}/api/chat", json=body) as r:
        if r.status_code != 200:
            return {"error": r.read().decode("utf-8", "replace")[:300]}
        for raw in r.iter_lines():
            if not raw:
                continue
            d = json.loads(raw)
            if "error" in d:
                return {"error": d["error"]}
            m = d.get("message", {})
            if m.get("thinking"):
                thinking += len(m["thinking"])
            text += m.get("content", "")
            if first_line is None and "\n" in text.strip() or (first_line is None and d.get("done") and text.strip()):
                first_line = time.perf_counter() - t0
            if d.get("done"):
                stats = d
                break
    total = time.perf_counter() - t0
    ev = stats.get("eval_count", 0)
    return {"text": text, "first_line_s": first_line if first_line is not None else total, "total_s": total,
            "out_tokens": ev, "tok_s": ev / max(stats.get("eval_duration", 1) / 1e9, 1e-9),
            "prompt_tokens": stats.get("prompt_eval_count", 0), "thinking_chars": thinking,
            "load_s": stats.get("load_duration", 0) / 1e9}


THINK: object = False     # set by --think=low|medium|high|true to compare a short thinking phase
PREDICT = 300


def run_model(model: str, verbose: bool) -> dict:
    # find out whether this model accepts the think setting; fall back to leaving it unset
    think: object = THINK
    probe = ask(model, [{"role": "user", "content": "Task: (none)\nElements:\n(none)"}], think)
    if "error" in probe:
        if "think" in probe["error"].lower():
            think = None
            probe = ask(model, [{"role": "user", "content": "Task: (none)\nElements:\n(none)"}], think)
        if "error" in probe:
            return {"model": model, "error": probe["error"]}
    load_s = probe.get("load_s", 0)
    rows = []
    for c in CASES:
        res = ask(model, context(c), think)
        if "error" in res:
            rows.append({"case": c.name, "ok": False, "why": res["error"][:120]})
            continue
        cmds = effective([x for x in (parse(line) for line in res["text"].splitlines()) if x])
        try:
            ok, why = c.check(cmds)
        except Exception as e:  # noqa: BLE001 - a check tripping over odd output counts as a failure
            ok, why = False, f"{type(e).__name__}: {e}"
        rows.append({"case": c.name, "ok": bool(ok), "why": "" if ok else str(why)[:160],
                     "first_line_s": round(res["first_line_s"], 2), "total_s": round(res["total_s"], 2),
                     "out_tokens": res["out_tokens"], "tok_s": round(res["tok_s"], 1),
                     "thinking_chars": res["thinking_chars"], "raw": res["text"][:400]})
    good = [r for r in rows if "total_s" in r]
    ps = client.get(f"{HOST}/api/ps").json().get("models", [])
    mem = next((m for m in ps if m.get("name", "").split(":")[0] == model.split(":")[0]), ps[0] if ps else {})
    summary = {
        "model": model, "think": think, "passed": sum(r["ok"] for r in rows), "of": len(rows),
        "median_first_line_s": round(sorted(r["first_line_s"] for r in good)[len(good) // 2], 2) if good else None,
        "median_total_s": round(sorted(r["total_s"] for r in good)[len(good) // 2], 2) if good else None,
        "median_tok_s": round(sorted(r["tok_s"] for r in good)[len(good) // 2], 1) if good else None,
        "thinking_leak": sum(1 for r in good if r["thinking_chars"]),
        "load_s": round(load_s, 1),
        "size_gb": round(mem.get("size", 0) / 1e9, 1), "vram_gb": round(mem.get("size_vram", 0) / 1e9, 1),
        "rows": rows,
    }
    print(f"\n## {model}: {summary['passed']}/{summary['of']} passed | first line {summary['median_first_line_s']}s"
          f" | whole reply {summary['median_total_s']}s | {summary['median_tok_s']} tok/s"
          f" | in memory {summary['size_gb']} GB ({summary['vram_gb']} GB on GPU) | load {summary['load_s']}s")
    for r in rows:
        if not r["ok"]:
            print(f"   FAIL {r['case']}: {r['why']}")
            if verbose and r.get("raw"):
                print("        " + r["raw"].replace("\n", " ⏎ ")[:300])
    return summary


def main() -> int:
    global THINK, PREDICT
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    verbose = "--verbose" in sys.argv
    with_stt = "--with-stt" in sys.argv
    tag = ""
    for a in sys.argv[1:]:
        if a.startswith("--think="):
            v = a.split("=", 1)[1]
            THINK = True if v == "true" else v
            PREDICT = 1500
            tag = f"_think_{v}"
    out = ROOT / "data" / (("bench_results_with_stt" if with_stt else "bench_results") + tag + ".json")
    results = json.loads(out.read_text("utf-8")) if out.exists() else {}
    holder = None
    if with_stt:
        # same GPU load as the running app: the speech model stays resident next to the planner
        import subprocess
        holder = subprocess.Popen([r"D:\AI\whisper-env\Scripts\python.exe", str(ROOT / "tests" / "hold_whisper.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        print("speech model on GPU:", holder.stdout.readline().strip())
    for model in args:
        s = run_model(model, verbose)
        if "error" in s:
            print(f"\n## {model}: ERROR {s['error'][:200]}")
        results[model] = s
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")
        # free the GPU before the next model so one run does not slow down the other
        try:
            client.post(f"{HOST}/api/generate", json={"model": model, "keep_alive": 0})
        except httpx.HTTPError:
            pass
        time.sleep(1.5)
    if holder is not None:
        holder.stdin.close()
        holder.wait(timeout=20)
    print("\n(speech model resident on the GPU during these runs)" if with_stt else "")
    print("| model | passed | first line | whole reply | tok/s | GPU GB |")
    print("|---|---|---|---|---|---|")
    for name, s in results.items():
        if "error" in s:
            continue
        print(f"| {name} | {s['passed']}/{s['of']} | {s['median_first_line_s']}s | {s['median_total_s']}s |"
              f" {s['median_tok_s']} | {s['vram_gb']}/{s['size_gb']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
