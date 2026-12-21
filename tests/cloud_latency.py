"""How long the relay itself takes: time to the first token for a tiny request, one model at a
time, over one kept-open connection. Also tries the Anthropic-native path for Claude models.

    python tests/cloud_latency.py MODEL [MODEL ...] [--native] [--n=4]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from localdive.config import load_env  # noqa: E402

ASK = "Reply with exactly: click \"OK\" #1"


def openai_ttft(c: httpx.Client, base: str, model: str, extra: dict) -> tuple[float, float, str]:
    body = {"model": model, "stream": True, "max_tokens": 30, "messages": [{"role": "user", "content": ASK}], **extra}
    t0 = time.perf_counter()
    first, text = None, ""
    with c.stream("POST", f"{base}/v1/chat/completions", json=body) as r:
        if r.status_code != 200:
            return -1, -1, f"{r.status_code} {r.read().decode('utf-8', 'replace')[:160]}"
        for raw in r.iter_lines():
            if not raw.startswith("data:") or raw[5:].strip() == "[DONE]":
                continue
            try:
                d = json.loads(raw[5:])
            except ValueError:
                continue
            for ch in d.get("choices") or []:
                piece = (ch.get("delta") or {}).get("content") or ""
                if piece and first is None:
                    first = time.perf_counter() - t0
                text += piece if isinstance(piece, str) else ""
    return first or -1, time.perf_counter() - t0, text.strip()[:50]


def native_ttft(c: httpx.Client, base: str, key: str, model: str) -> tuple[float, float, str]:
    body = {"model": model, "stream": True, "max_tokens": 30, "messages": [{"role": "user", "content": ASK}]}
    head = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    t0 = time.perf_counter()
    first, text = None, ""
    with c.stream("POST", f"{base}/v1/messages", json=body, headers=head) as r:
        if r.status_code != 200:
            return -1, -1, f"{r.status_code} {r.read().decode('utf-8', 'replace')[:160]}"
        for raw in r.iter_lines():
            if not raw.startswith("data:"):
                continue
            try:
                d = json.loads(raw[5:])
            except ValueError:
                continue
            if d.get("type") == "content_block_delta":
                piece = (d.get("delta") or {}).get("text") or ""
                if piece and first is None:
                    first = time.perf_counter() - t0
                text += piece
    return first or -1, time.perf_counter() - t0, text.strip()[:50]


def main() -> int:
    env = load_env()
    base, key = env["LD_CLOUD_BASE"], env["LD_CLOUD_KEY"]
    models = [a for a in sys.argv[1:] if not a.startswith("--")]
    native = "--native" in sys.argv
    n = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--n=")), 4)
    extra = {}
    for a in sys.argv:
        if a.startswith("--extra="):
            extra = json.loads(a.split("=", 1)[1])
    c = httpx.Client(timeout=httpx.Timeout(60.0, connect=6.0), headers={"Authorization": f"Bearer {key}"})
    c.get(f"{base}/v1/models")
    for m in models:
        rows = []
        for _ in range(n):
            try:
                rows.append(native_ttft(c, base, key, m) if native else openai_ttft(c, base, m, extra))
            except httpx.HTTPError as e:
                rows.append((-1, -1, type(e).__name__))
        firsts = sorted(r[0] for r in rows if r[0] > 0)
        med = f"{firsts[len(firsts) // 2]:.2f}s" if firsts else "-"
        print(f"{m:28} {'native' if native else 'openai'}  first token median {med}  all {[round(r[0], 2) for r in rows]}"
              f"  reply {rows[-1][2]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
