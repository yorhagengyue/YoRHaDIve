"""What the cloud key can reach: which documented domain answers fastest, which models it may
call, and what is left on it. Prints model ids and timings, never the key.

    python tests/cloud_probe.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from localdive.config import load_env  # noqa: E402

# only the domains the provider documents (https://4sapi.apifox.cn/9264308m0)
DOMAINS = ["https://4sapi.com", "https://4sapi.top", "https://4sapi.ai", "https://4sapi.org", "https://4sapi.net",
           "https://us.4sapi.com", "https://4stoken.com"]


def main() -> int:
    env = load_env()
    key = env.get("LD_CLOUD_KEY", "")
    if not key:
        print("no LD_CLOUD_KEY in .env")
        return 1
    head = {"Authorization": f"Bearer {key}"}
    models: list[str] = []
    with httpx.Client(timeout=httpx.Timeout(15.0, connect=6.0)) as c:
        for d in DOMAINS:
            times = []
            status = "?"
            for _ in range(3):
                t0 = time.perf_counter()
                try:
                    r = c.get(f"{d}/v1/models", headers=head)
                    status = r.status_code
                    times.append(time.perf_counter() - t0)
                    if r.status_code == 200 and not models:
                        models = sorted(m.get("id", "") for m in r.json().get("data", []))
                except httpx.HTTPError as e:
                    status = type(e).__name__
                    break
            best = f"{min(times) * 1000:.0f} ms best of {len(times)}" if times else "-"
            print(f"{d:24} {status}  {best}")
        base = env.get("LD_CLOUD_BASE", DOMAINS[0])
        for path in ("/v1/dashboard/billing/subscription", "/v1/dashboard/billing/usage"):
            try:
                r = c.get(base + path, headers=head)
                print(path, r.status_code, r.text[:300].replace(key, "<key>"))
            except httpx.HTTPError as e:
                print(path, type(e).__name__)
    print(f"\n{len(models)} models:")
    for m in models:
        print(" ", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
