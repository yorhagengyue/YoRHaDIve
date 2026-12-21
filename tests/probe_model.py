"""Ask the local model for commands on a synthetic calculator listing, in a few request shapes."""
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from localdive.brain import SYSTEM  # noqa: E402

names = ["最小化 计算器", "关闭 计算器", "清除", "除以", "七", "八", "九", "乘以", "四", "五", "六", "减",
         "一", "二", "三", "加", "零", "等于"]
listing = "\n".join(f'{i} button "{n}"' for i, n in enumerate(names))
user = f'Task: 帮我算一下 12 乘以 34\nOpen windows: "计算器"\nWindow in front: "计算器" (ApplicationFrameHost.exe)\nElements:\n{listing}'


def run(label, **extra):
    body = {"model": "qwen3.8-27b", "stream": False, "keep_alive": "60m",
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "options": {"num_ctx": 8192, "num_predict": 260, "temperature": 0}}
    body.update(extra)
    t0 = time.perf_counter()
    d = httpx.post("http://127.0.0.1:11434/api/chat", json=body, timeout=300).json()
    msg = d.get("message", {})
    print(f"--- {label}: {time.perf_counter() - t0:.2f}s out_tokens={d.get('eval_count')} done_reason={d.get('done_reason')}")
    print("content:", json.dumps(msg.get("content", ""), ensure_ascii=False))
    if msg.get("thinking"):
        print("thinking:", json.dumps(msg["thinking"][:300], ensure_ascii=False))


run("think=false", think=False)
run("think omitted")
run("think=false + /no_think style user suffix", think=False,
    messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": user + "\n\nCommands:"}])
