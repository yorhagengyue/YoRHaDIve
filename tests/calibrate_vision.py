"""Find out which coordinate system a vision model answers in.

Draws a single dot at known places on blank pictures of several shapes, asks the model where
it is, and fits  true = scale * answered  separately for x and y.  The result tells the app
how to turn the model's numbers into screen pixels.

    python tests/calibrate_vision.py MODEL
"""
from __future__ import annotations

import base64
import io
import json
import re
import sys

import httpx
from PIL import Image, ImageDraw

sys.stdout.reconfigure(encoding="utf-8")
HOST = __import__("os").environ.get("LD_OLLAMA", "http://127.0.0.1:11434")
SIZES = [(1280, 820), (1280, 720), (1000, 1000), (800, 1200)]
SPOTS = [(0.2, 0.25), (0.5, 0.5), (0.8, 0.75), (0.25, 0.8), (0.75, 0.2)]


def ask(model: str, img: Image.Image) -> tuple[float, float] | None:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    body = {"model": model, "stream": False, "think": False, "keep_alive": "10m",
            "messages": [{"role": "user", "images": [base64.b64encode(buf.getvalue()).decode()],
                          "content": f"This picture is {img.width}x{img.height} pixels. Where is the centre of the red dot? "
                                     'Reply with only JSON: {"x": <number>, "y": <number>}'}],
            "options": {"temperature": 0, "num_predict": 60, "num_ctx": 4096}}
    d = httpx.post(f"{HOST}/api/chat", json=body, timeout=300).json()
    text = d.get("message", {}).get("content", "")
    nums = re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"[A-Za-z_]+\d*[A-Za-z_]*\"?\s*:", " ", text))
    return (float(nums[0]), float(nums[1])) if len(nums) >= 2 else None


def main() -> int:
    model = sys.argv[1]
    rows = []
    for w, h in SIZES:
        for fx, fy in SPOTS:
            img = Image.new("RGB", (w, h), "#F3F4F8")
            d = ImageDraw.Draw(img)
            x, y = int(fx * w), int(fy * h)
            d.ellipse((x - 16, y - 16, x + 16, y + 16), fill="#E5242A")
            got = ask(model, img)
            if got:
                rows.append({"w": w, "h": h, "x": x, "y": y, "gx": got[0], "gy": got[1]})
    for w, h in SIZES:
        sub = [r for r in rows if (r["w"], r["h"]) == (w, h)]
        if not sub:
            continue
        # least squares through the origin
        sx = sum(r["x"] * r["gx"] for r in sub) / max(sum(r["gx"] ** 2 for r in sub), 1e-9)
        sy = sum(r["y"] * r["gy"] for r in sub) / max(sum(r["gy"] ** 2 for r in sub), 1e-9)
        err = max(max(abs(r["x"] - sx * r["gx"]), abs(r["y"] - sy * r["gy"])) for r in sub)
        print(f"{w}x{h}: true = {sx:.3f}*x, {sy:.3f}*y  -> answers span x 0..{w / sx:.0f}, y 0..{h / sy:.0f}; worst error {err:.0f}px")
        print("   ", [(r["x"], r["y"], round(r["gx"]), round(r["gy"])) for r in sub])
    print(json.dumps({"model": model, "n": len(rows)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
