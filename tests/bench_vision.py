"""Can a model find a control from pixels alone?  Used for apps that expose nothing to UI Automation.

    python tests/bench_vision.py MODEL [MODEL ...]

Opens the sandbox stage (our own window), takes one screenshot of it, reads the true
rectangles of its controls through UI Automation, then asks each model to point at each
control. A hit means the returned point lies inside the control. Both pixel coordinates
and 0-1000 normalised coordinates are accepted, and the script reports which one a model uses.
"""
from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
import mss
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from localdive import perception as P  # noqa: E402

HOST = __import__("os").environ.get("LD_OLLAMA", "http://127.0.0.1:11434")
TARGETS = ["保存", "清空", "发送", "提醒我", "备注", "正文", "示例便签 3"]
PROMPT = ('This is a screenshot of a window, {w}x{h} pixels. Point at the control described as: "{name}". '
          'Reply with only JSON: {{"x": <number>, "y": <number>}} giving the centre of that control.')


def capture() -> tuple[Image.Image, dict[str, tuple[int, int, int, int]]]:
    state = ROOT / "data" / "sandbox_state.json"
    if state.exists():
        state.unlink()
    proc = subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), str(ROOT / "tests" / "sandbox_app.py")])
    try:
        for _ in range(80):
            if state.exists():
                break
            time.sleep(0.1)
        time.sleep(1.0)
        x, y, w, h = json.loads(state.read_text("utf-8"))["rect"]
        per = P.Perception()
        win = next(wi for wi in P.list_windows() if wi.title == "试验台")
        snap = per.snapshot(win.hwnd)
        rects = {}
        for name in TARGETS:
            e = next((el for el in snap.elements if el.name == name and el.kind != "text"), None)
            if e:
                rects[name] = (e.rect[0] - x, e.rect[1] - y, e.rect[2] - x, e.rect[3] - y)
        with mss.MSS() as grab:
            raw = grab.grab({"left": x, "top": y, "width": w, "height": h})
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return img, rects
    finally:
        proc.terminate()


def main() -> int:
    models = [a for a in sys.argv[1:] if not a.startswith("--")]
    img, rects = capture()
    scale = 1280 / img.width if img.width > 1280 else 1.0
    small = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS) if scale != 1.0 else img
    buf = io.BytesIO()
    small.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    (ROOT / "data").mkdir(exist_ok=True)
    small.save(ROOT / "data" / "vision_probe.png")
    print(f"image {small.width}x{small.height}, targets: {list(rects)}")
    client = httpx.Client(timeout=300)
    out = {}
    for model in models:
        hits_px = hits_norm = 0
        times = []
        fails = []
        raw_replies: list[str] = []
        for name, (l, t, r, b) in rects.items():
            think = "--think" in sys.argv
            body = {"model": model, "stream": False, "think": think, "keep_alive": "10m",
                    "messages": [{"role": "user", "content": PROMPT.format(w=small.width, h=small.height, name=name),
                                  "images": [b64]}],
                    "options": {"temperature": 0, "num_predict": 900 if think else 60, "num_ctx": 8192}}
            t0 = time.perf_counter()
            resp = client.post(f"{HOST}/api/chat", json=body)
            d = resp.json()
            if "error" in d and "think" in d["error"].lower():
                body.pop("think")
                d = client.post(f"{HOST}/api/chat", json=body).json()
            times.append(time.perf_counter() - t0)
            if "error" in d:
                fails.append(f"{name}: {d['error'][:80]}")
                continue
            text = d.get("message", {}).get("content", "")
            # keys such as "bbox_2d" or "point_2d" contain digits of their own; drop them first
            nums = re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"[A-Za-z_]+\d*[A-Za-z_]*\"?\s*:", " ", text))
            if len(nums) < 2:
                fails.append(f"{name}: {text[:60]!r}")
                continue
            vals = [float(v) for v in nums]
            if len(vals) >= 4:      # a box: take its centre
                px, py = (vals[0] + vals[2]) / 2, (vals[1] + vals[3]) / 2
            else:
                px, py = vals[0], vals[1]
            if all(0 <= v <= 1 for v in vals[:4]):   # fractions of the picture
                px, py = px * small.width, py * small.height
            raw_replies.append(text.strip()[:70])
            sl, st, sr, sb = l * scale, t * scale, r * scale, b * scale
            in_px = sl <= px <= sr and st <= py <= sb
            nx, ny = px / 1000 * small.width, py / 1000 * small.height
            in_norm = sl <= nx <= sr and st <= ny <= sb
            hits_px += in_px
            hits_norm += in_norm
            if not (in_px or in_norm):
                fails.append(f"{name}: got ({px:.0f},{py:.0f}), box ({sl:.0f},{st:.0f})-({sr:.0f},{sb:.0f})")
        times.sort()
        med = round(times[len(times) // 2], 2) if times else None
        out[model] = {"pixel_hits": hits_px, "norm1000_hits": hits_norm, "of": len(rects), "median_s": med}
        print(f"## {model}: pixel {hits_px}/{len(rects)}, 0-1000 {hits_norm}/{len(rects)}, median {med}s")
        for f in fails:
            print("   miss", f)
        if raw_replies:
            print("   sample reply:", raw_replies[0])
        try:
            client.post(f"{HOST}/api/generate", json={"model": model, "keep_alive": 0})
        except httpx.HTTPError:
            pass
        time.sleep(1.5)
    path = ROOT / "data" / "bench_vision.json"
    prev = json.loads(path.read_text("utf-8")) if path.exists() else {}
    prev.update(out)
    path.write_text(json.dumps(prev, ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
