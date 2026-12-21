"""Can a model that is bad at coordinates still point, if it only has to name a grid cell?

Takes one screenshot of our own sandbox stage, draws a labelled grid on it, and asks the model
which cell holds each control; then zooms into the chosen cell with a finer grid and asks again.
A hit means the final point lands inside the real control (rectangles come from UI Automation).

    python tests/probe_grid.py MODEL [--think] [--cols N --rows N]
"""
from __future__ import annotations

import base64
import io
import os
import re
import sys
import time
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")
from bench_vision import TARGETS, capture  # noqa: E402

HOST = os.environ.get("LD_OLLAMA", "http://127.0.0.1:11434")
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"


def font(size: int):
    try:
        return ImageFont.truetype("arialbd.ttf", size)
    except OSError:
        return ImageFont.load_default()


def draw_grid(img: Image.Image, cols: int, rows: int) -> Image.Image:
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cw, ch = out.width / cols, out.height / rows
    f = font(max(12, int(min(cw, ch) * 0.16)))
    for c in range(1, cols):
        d.line([(c * cw, 0), (c * cw, out.height)], fill=(255, 0, 90, 150), width=1)
    for r in range(1, rows):
        d.line([(0, r * ch), (out.width, r * ch)], fill=(255, 0, 90, 150), width=1)
    for r in range(rows):
        for c in range(cols):
            tag = f"{LETTERS[c]}{r + 1}"
            x, y = c * cw + 3, r * ch + 2
            box = d.textbbox((x, y), tag, font=f)
            d.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), fill=(255, 255, 255, 215))
            d.text((x, y), tag, font=f, fill=(200, 0, 60, 255))
    return Image.alpha_composite(out, layer).convert("RGB")


def ask(model: str, img: Image.Image, question: str, think: bool) -> tuple[str, float]:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    t0 = time.perf_counter()
    d = httpx.post(f"{HOST}/api/chat", timeout=300, json={
        "model": model, "stream": False, "think": think, "keep_alive": "10m",
        "messages": [{"role": "user", "content": question, "images": [base64.b64encode(buf.getvalue()).decode()]}],
        "options": {"temperature": 0, "num_predict": 900 if think else 12, "num_ctx": 8192}}).json()
    return d.get("message", {}).get("content", "").strip(), time.perf_counter() - t0


def cell_of(reply: str, cols: int, rows: int) -> tuple[int, int] | None:
    m = re.search(r"\b([A-HJ-NP-Z])\s*([0-9]{1,2})\b", reply.upper())
    if not m:
        return None
    c, r = LETTERS.find(m.group(1)), int(m.group(2)) - 1
    return (c, r) if 0 <= c < cols and 0 <= r < rows else None


def main() -> int:
    model = next(a for a in sys.argv[1:] if not a.startswith("--") and not a.isdigit())
    think = "--think" in sys.argv
    cols = int(sys.argv[sys.argv.index("--cols") + 1]) if "--cols" in sys.argv else 8
    rows = int(sys.argv[sys.argv.index("--rows") + 1]) if "--rows" in sys.argv else 5
    img, rects = capture()
    scale = 1280 / img.width if img.width > 1280 else 1.0
    small = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS) if scale != 1.0 else img
    coarse = draw_grid(small, cols, rows)
    coarse.save(ROOT / "data" / "shots" / "grid_coarse.png")
    cw, ch = small.width / cols, small.height / rows
    q1 = ("The screenshot has a grid drawn on it. Each cell has a label in its top-left corner, such as A1 or C3 "
          "(letter = column from the left, number = row from the top). Which cell contains: {name}? "
          "Reply with the cell label only.")
    hit1 = hit2 = 0
    times = []
    for name in TARGETS:
        if name not in rects:
            continue
        l, t, r, b = [v * scale for v in rects[name]]
        cx, cy = (l + r) / 2, (t + b) / 2
        reply, s1 = ask(model, coarse, q1.format(name=f'the control labelled "{name}"'), think)
        cell = cell_of(reply, cols, rows)
        # a control can span several cells; any cell it overlaps counts
        ok1 = bool(cell) and (cell[0] * cw < r and (cell[0] + 1) * cw > l and cell[1] * ch < b and (cell[1] + 1) * ch > t)
        hit1 += ok1
        line = f"{name}: step 1 said {reply[:12]!r} -> {'ok' if ok1 else 'MISS'} ({s1:.1f}s)"
        if cell:
            # zoom: the chosen cell plus half a cell around it, enlarged, with a finer grid
            x0, y0 = max(0, (cell[0] - 0.5) * cw), max(0, (cell[1] - 0.5) * ch)
            x1, y1 = min(small.width, (cell[0] + 1.5) * cw), min(small.height, (cell[1] + 1.5) * ch)
            crop = small.crop((int(x0), int(y0), int(x1), int(y1)))
            zoom = crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS)
            fine = draw_grid(zoom, 6, 6)
            reply2, s2 = ask(model, fine, q1.format(name=f'the centre of the control labelled "{name}"'), think)
            sub = cell_of(reply2, 6, 6)
            if sub:
                px = x0 + (sub[0] + 0.5) * (x1 - x0) / 6
                py = y0 + (sub[1] + 0.5) * (y1 - y0) / 6
                ok2 = l <= px <= r and t <= py <= b
                hit2 += ok2
                line += f"; step 2 said {reply2[:12]!r} -> point ({px:.0f},{py:.0f}) {'INSIDE' if ok2 else 'outside'} ({s2:.1f}s)"
                times.append(s1 + s2)
            else:
                line += f"; step 2 unreadable {reply2[:20]!r}"
        print(line)
    n = len([x for x in TARGETS if x in rects])
    times.sort()
    print(f"## {model} think={think} grid {cols}x{rows}: right cell {hit1}/{n}, final point inside the control {hit2}/{n},"
          f" median {times[len(times) // 2]:.1f}s for both steps" if times else f"## {model}: right cell {hit1}/{n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
