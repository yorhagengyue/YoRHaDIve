"""Find which part of the real context makes the model answer with nothing.

Prints model output and sizes only; window titles are never printed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from localdive import perception as P  # noqa: E402
from localdive.brain import Brain  # noqa: E402

per = P.Perception()
calc = next((w for w in P.list_windows() if w.title in ("计算器", "Calculator")), None)
if not calc:
    print("open Calculator first")
    sys.exit(1)
snap = per.snapshot(calc.hwnd)
titles = [w.title[:40] for w in P.list_windows()][:12]
b = Brain("http://127.0.0.1:11434", "qwen3.8-27b")
task = "Task: 帮我算一下 12 乘以 34"
front = f'Window in front: "{snap.title}" ({snap.process})'
els = "Elements:\n" + snap.listing()

variants = {
    "full": "\n".join([task, "Open windows: " + " | ".join(f'"{t}"' for t in titles), front, els]),
    "no window list": "\n".join([task, front, els]),
    "masked titles": "\n".join([task, "Open windows: " + " | ".join(f'"window {i}"' for i in range(len(titles))), front, els]),
}
for i, t in enumerate(titles):
    variants[f"only title #{i} (len {len(t)}, ascii={t.isascii()})"] = "\n".join(
        [task, f'Open windows: "{t}"', front, els])
for label, content in variants.items():
    lines = list(b.stream([{"role": "user", "content": content}]))
    print(f"{label}: out_tokens={b.last_stats.get('out_tokens')} lines={lines}")
