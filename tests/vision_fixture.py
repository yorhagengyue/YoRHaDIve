"""Synthetic screen and controls used by the vision and canvas tests."""
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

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
    path = ROOT / "data" / "vision_fixture.png"
    path.parent.mkdir(exist_ok=True)
    img.save(str(path), "PNG")
    return path.read_bytes(), {k: (v.left(), v.top(), v.right(), v.bottom()) for k, v in rects.items()}
