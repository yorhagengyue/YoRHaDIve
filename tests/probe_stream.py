"""Same synthetic calculator task, but through Brain.stream, to compare with the non-streaming call."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from localdive.brain import Brain  # noqa: E402

names = ["最小化 计算器", "关闭 计算器", "清除", "除以", "七", "八", "九", "乘以", "四", "五", "六", "减",
         "一", "二", "三", "加", "零", "等于"]
listing = "\n".join(f'{i} button "{n}"' for i, n in enumerate(names))
user = f'Task: 帮我算一下 12 乘以 34\nOpen windows: "计算器"\nWindow in front: "计算器" (ApplicationFrameHost.exe)\nElements:\n{listing}'

b = Brain("http://127.0.0.1:11434", "qwen3.8-27b")
for label, content in (("plain", user), ("after warm", user)):
    if label == "after warm":
        print("warm:", round(b.warm(), 2), "s")
    lines = list(b.stream([{"role": "user", "content": content}]))
    print(label, lines, b.last_stats)
