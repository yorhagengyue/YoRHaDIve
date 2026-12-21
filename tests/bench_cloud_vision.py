"""Can a cloud model click what has no readable text: white words on coloured buttons, and bare icons?

    python tests/bench_cloud_vision.py MODEL[:pixel|:norm1000] ... [--render-only]

The test picture is painted off screen (no window opens). Each model gets the app's real
system prompt, the picture, and one task per target; a hit means its `tap X Y` lands inside
the target. Results go to data/bench_cloud_vision.json.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path

# no window is ever shown: the picture is painted into an image in memory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from localdive.cloud import CloudBrain  # noqa: E402
from localdive.commands import parse  # noqa: E402
from localdive.config import load_env  # noqa: E402

W, H = 1280, 820
TILES = [("红色", "#E5484D"), ("绿色", "#30A46C"), ("蓝色", "#3E63DD"), ("黄色", "#F5B800"),
         ("紫色", "#8E4EC6"), ("橙色", "#F76B15")]
ICONS = ["trash", "play", "search", "home", "back", "close", "plus", "gear"]
ASK = {"trash": "点垃圾桶图标", "play": "点播放按钮", "search": "点放大镜（搜索）图标", "home": "点主页图标（小房子）",
       "back": "点返回箭头", "close": "点那个叉（关闭）", "plus": "点加号", "gear": "点设置图标（齿轮）"}


def draw_icon(p: QPainter, kind: str, r: QRectF) -> None:
    """Simple line icons, no text anywhere."""
    p.save()
    p.translate(r.center())
    pen = QPen(QColor("#1F2330"), 3.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "trash":
        p.drawLine(-13, -10, 13, -10)
        p.drawLine(-5, -15, 5, -15)
        p.drawLine(-5, -15, -5, -10)
        p.drawLine(5, -15, 5, -10)
        path = QPainterPath()
        path.moveTo(-10, -10)
        path.lineTo(-8, 15)
        path.lineTo(8, 15)
        path.lineTo(10, -10)
        p.drawPath(path)
        p.drawLine(-3, -4, -3, 9)
        p.drawLine(3, -4, 3, 9)
    elif kind == "play":
        path = QPainterPath()
        path.moveTo(-8, -14)
        path.lineTo(14, 0)
        path.lineTo(-8, 14)
        path.closeSubpath()
        p.setBrush(QColor("#1F2330"))
        p.drawPath(path)
    elif kind == "search":
        p.drawEllipse(QRectF(-14, -14, 20, 20))
        p.drawLine(4, 4, 14, 14)
    elif kind == "home":
        path = QPainterPath()
        path.moveTo(-15, 0)
        path.lineTo(0, -14)
        path.lineTo(15, 0)
        p.drawPath(path)
        p.drawRect(QRectF(-10, 0, 20, 14))
        p.drawRect(QRectF(-3, 5, 6, 9))
    elif kind == "back":
        p.drawLine(-14, 0, 14, 0)
        p.drawLine(-14, 0, -3, -11)
        p.drawLine(-14, 0, -3, 11)
    elif kind == "close":
        p.drawLine(-11, -11, 11, 11)
        p.drawLine(-11, 11, 11, -11)
    elif kind == "plus":
        p.drawLine(-13, 0, 13, 0)
        p.drawLine(0, -13, 0, 13)
    elif kind == "gear":
        for i in range(8):
            p.save()
            p.rotate(i * 45)
            p.drawLine(0, -15, 0, -10)
            p.restore()
        p.drawEllipse(QRectF(-10, -10, 20, 20))
        p.drawEllipse(QRectF(-3.5, -3.5, 7, 7))
    p.restore()


def render() -> tuple[bytes, dict[str, tuple[float, float, float, float]]]:
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    img = QImage(W, H, QImage.Format.Format_RGB32)
    rects: dict[str, QRectF] = {}
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(0, 0, W, H, QColor("#F3F4F8"))
    # a toolbar of bare icons, no labels
    p.fillRect(0, 0, W, 64, QColor("#FFFFFF"))
    x = 40
    for kind in ICONS:
        r = QRectF(x, 8, 48, 48)
        rects[kind] = r
        draw_icon(p, kind, r)
        x += 150 if kind in ("search", "close") else 78
    p.setPen(QColor("#1F2330"))
    p.setFont(QFont("Microsoft YaHei UI", 15, QFont.Weight.DemiBold))
    p.drawText(QRectF(60, 160, 800, 40), Qt.AlignmentFlag.AlignLeft, "画布试验台  ·  点色块")
    cols, tw, th, gap = 3, 250, 150, 40
    x0 = (W - (cols * tw + (cols - 1) * gap)) / 2
    y0 = 260
    for i, (name, color) in enumerate(TILES):
        row, col = divmod(i, cols)
        r = QRectF(x0 + col * (tw + gap), y0 + row * (th + gap), tw, th)
        rects[name] = r
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(r, 18, 18)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Microsoft YaHei UI", 16, QFont.Weight.DemiBold))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, name)
    r = QRectF(W / 2 - 90, y0 + 2 * (th + gap) + 20, 180, 56)
    rects["重置"] = r
    p.setPen(QPen(QColor("#C9CDDA"), 1))
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(r, 10, 10)
    p.setPen(QColor("#1F2330"))
    p.setFont(QFont("Microsoft YaHei UI", 12))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, "重置")
    p.end()
    path = ROOT / "data" / "vision_cloud_probe.png"
    path.parent.mkdir(exist_ok=True)
    img.save(str(path), "PNG")
    return path.read_bytes(), {k: (v.left(), v.top(), v.right(), v.bottom()) for k, v in rects.items()}


def run(spec: str, png: bytes, rects: dict, env: dict, out: dict) -> None:
    model, _, coords = spec.partition(":")
    coords = coords or ("pixel" if model.startswith("claude") else "norm1000")
    b = CloudBrain(env["LD_CLOUD_BASE"], env["LD_CLOUD_KEY"], model, vision=True, cache=False)
    b.warm()
    b64 = base64.b64encode(png).decode()
    mx, my = (W, H) if coords == "pixel" else (1000, 1000)
    hits, times, misses = 0, [], []
    for name, (l, t, r, btm) in rects.items():
        task = ASK.get(name, f"点击{name}")
        text = (f'Task: {task}\nOpen apps: 画布试验台\nWindow in front: "画布试验台" (python.exe)\nElements:\n(none readable)\n'
                f"A picture of the window in front is attached. For things that are not in the listing use "
                f"tap X Y, with X from 0 (left) to {mx} (right) and Y from 0 (top) to {my} (bottom).")
        t0 = time.perf_counter()
        try:
            lines = list(b.stream([{"role": "user", "content": text, "images": [b64]}]))
        except Exception as e:  # noqa: BLE001
            misses.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
            continue
        times.append(time.perf_counter() - t0)
        taps = [c for c in (parse(ln) for ln in lines) if c and c.op == "tap"]
        if not taps:
            misses.append(f"{name}: no tap in {' | '.join(lines)[:100]!r}")
            continue
        x, y = taps[0].xy[0] / mx * W, taps[0].xy[1] / my * H
        if l <= x <= r and t <= y <= btm:
            hits += 1
        else:
            misses.append(f"{name}: tapped ({x:.0f},{y:.0f}), box ({l:.0f},{t:.0f})-({r:.0f},{btm:.0f})")
    times.sort()
    out[spec] = {"hits": hits, "of": len(rects), "coords": coords,
                 "median_s": round(times[len(times) // 2], 2) if times else None,
                 "tokens_in": b.spent["in"] + b.spent["cache_read"] + b.spent["cache_write"],
                 "tokens_out": b.spent["out"], "misses": misses}


def main() -> int:
    png, rects = render()
    print(f"picture {W}x{H}, {len(rects)} targets -> data/vision_cloud_probe.png")
    if "--render-only" in sys.argv:
        return 0
    specs = [a for a in sys.argv[1:] if not a.startswith("--")]
    env = load_env()
    out: dict = {}
    threads = [threading.Thread(target=run, args=(s, png, rects, env, out)) for s in specs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    path = ROOT / "data" / "bench_cloud_vision.json"
    prev = json.loads(path.read_text("utf-8")) if path.exists() else {}
    prev.update(out)
    path.write_text(json.dumps(prev, ensure_ascii=False, indent=1), "utf-8")
    for s in specs:
        r = out.get(s)
        if not r:
            continue
        print(f"## {s}: {r['hits']}/{r['of']} ({r['coords']}), median {r['median_s']}s, tokens {r['tokens_in']}/{r['tokens_out']}")
        for m in r["misses"]:
            print("   miss", m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
