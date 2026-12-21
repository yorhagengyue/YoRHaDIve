"""Load a model once and report how long it took, how it was split between GPU and RAM, and its speed."""
import json
import subprocess
import sys
import time

import httpx

sys.stdout.reconfigure(encoding="utf-8")
model = sys.argv[1]
HOST = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:11434"


def mem() -> str:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "$o=Get-CimInstance Win32_OperatingSystem; '{0:N1}' -f ($o.FreePhysicalMemory/1MB)"],
                         capture_output=True, text=True, creationflags=0x08000000).stdout.strip()
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader"], capture_output=True,
                         text=True, creationflags=0x08000000).stdout.strip()
    return f"RAM free {out} GB, GPU used {gpu}"


print("before:", mem())
t0 = time.perf_counter()
try:
    r = httpx.post(f"{HOST}/api/chat", timeout=900, json={
        "model": model, "stream": False, "think": False, "keep_alive": "10m",
        "messages": [{"role": "user", "content": "Reply with exactly: click \"Save\" #3"}],
        "options": {"num_ctx": 8192, "num_predict": 30, "temperature": 0}})
    d = r.json()
except Exception as e:  # noqa: BLE001
    print("request failed:", type(e).__name__, e)
    sys.exit(1)
if "error" in d:
    print("error:", d["error"][:400])
    sys.exit(1)
print(f"first reply after {time.perf_counter() - t0:.1f}s (load {d.get('load_duration', 0) / 1e9:.1f}s):",
      json.dumps(d["message"]["content"], ensure_ascii=False))
print("after load:", mem())
for m in httpx.get(f"{HOST}/api/ps", timeout=30).json().get("models", []):
    print(f"loaded {m['name']}: total {m['size'] / 1e9:.1f} GB, on GPU {m['size_vram'] / 1e9:.1f} GB "
          f"({100 * m['size_vram'] / max(m['size'], 1):.0f}%), context {m.get('context_length')}")
# speed on a longer answer, warm
t0 = time.perf_counter()
d = httpx.post(f"{HOST}/api/chat", timeout=900, json={
    "model": model, "stream": False, "think": False, "keep_alive": "10m",
    "messages": [{"role": "user", "content": "用中文写三句话介绍 Windows 的任务栏。"}],
    "options": {"num_ctx": 8192, "num_predict": 120, "temperature": 0}}).json()
ev, dur = d.get("eval_count", 0), d.get("eval_duration", 1) / 1e9
print(f"warm: {ev} tokens in {dur:.1f}s = {ev / dur:.1f} tok/s; prompt {d.get('prompt_eval_count')} tokens in "
      f"{d.get('prompt_eval_duration', 0) / 1e9:.2f}s; whole call {time.perf_counter() - t0:.1f}s")
print("reply:", d["message"]["content"][:120].replace("\n", " "))
