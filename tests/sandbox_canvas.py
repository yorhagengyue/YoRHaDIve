"""A stage that exposes nothing to UI Automation: everything is painted, like a game or a canvas app.

The only way to use it is to look at the pixels. Clicks are written to data/sandbox_state.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

STATE = Path(__file__).resolve().parents[1] / "data" / "sandbox_state.json"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_cloud_vision import ICONS, draw_icon  # noqa: E402  (the same line icons as the pointing test)
TILES = [("红色", "#E5484D"), ("绿色", "#30A46C"), ("蓝色", "#3E63DD"), ("黄色", "#F5B800"),
         ("紫色", "#8E4EC6"), ("橙色", "#F76B15")]


class Canvas(QWidget):
    def __init__(self, w: int, h: int) -> None:
        super().__init__()
        self.setWindowTitle("画布试验台")
        self.setFixedSize(w, h)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.events: list[str] = []
        self.rects: dict[str, QRectF] = {}
        cols, tw, th, gap = 3, 250, 150, 40
        x0 = (w - (cols * tw + (cols - 1) * gap)) / 2
        y0 = 260
        for i, (name, _c) in enumerate(TILES):
            r, c = divmod(i, cols)
            self.rects[name] = QRectF(x0 + c * (tw + gap), y0 + r * (th + gap), tw, th)
        self.rects["重置"] = QRectF(w / 2 - 90, y0 + 2 * (th + gap) + 20, 180, 56)
        self.icons: dict[str, QRectF] = {}
        if "--icons" in sys.argv:              # bare icons, no text anywhere near them
            x = 60.0
            for kind in ICONS:
                self.icons[kind] = QRectF(x, 40, 56, 56)
                x += 96
        self.dump()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#F3F4F8"))
        p.setPen(QColor("#1F2330"))
        p.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
        p.drawText(QRectF(60, 160, 800, 40), Qt.AlignmentFlag.AlignLeft, "画布试验台  ·  点色块")
        p.setFont(QFont("Segoe UI", 12))
        p.setPen(QColor("#3B6FE0"))
        last = "、".join(self.events[-6:]) if self.events else "还没有点过"
        p.drawText(QRectF(60, 205, 1100, 32), Qt.AlignmentFlag.AlignLeft, f"已点：{last}")
        for kind, r in self.icons.items():
            p.setPen(QPen(QColor("#C9CDDA"), 1))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(r, 10, 10)
            draw_icon(p, kind, r)
        colors = dict(TILES)
        for name, r in self.rects.items():
            if name == "重置":
                p.setPen(QPen(QColor("#C9CDDA"), 1))
                p.setBrush(QColor("#FFFFFF"))
                p.drawRoundedRect(r, 10, 10)
                p.setPen(QColor("#1F2330"))
                p.setFont(QFont("Segoe UI", 12))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, "重置")
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(colors[name]))
            p.drawRoundedRect(r, 18, 18)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Segoe UI", 16, QFont.Weight.DemiBold))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, name)
        p.end()

    def mousePressEvent(self, e) -> None:
        for kind, r in self.icons.items():
            if r.contains(e.position()):
                self.events.append(kind)
                self.update()
                self.dump()
                return
        for name, r in self.rects.items():
            if r.contains(e.position()):
                if name == "重置":
                    self.events.clear()
                else:
                    self.events.append(name)
                break
        self.update()
        self.dump()

    def dump(self) -> None:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        g = self.frameGeometry()
        dpr = self.devicePixelRatioF()
        scr = QGuiApplication.primaryScreen().geometry()
        STATE.write_text(json.dumps({
            "events": self.events,
            "rect": [int(scr.x() + (g.x() - scr.x()) * dpr), int(scr.y() + (g.y() - scr.y()) * dpr),
                     int(g.width() * dpr), int(g.height() * dpr)],
        }, ensure_ascii=False), "utf-8")

    def moveEvent(self, e) -> None:
        super().moveEvent(e)
        self.dump()


def main() -> int:
    app = QApplication(sys.argv[:1])
    g = QGuiApplication.primaryScreen().availableGeometry()
    w, h = min(1280, g.width()), min(820, g.height())
    c = Canvas(w, h)
    c.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    c.move(g.x() + (g.width() - w) // 2, g.y())
    c.show()
    c.raise_()
    c.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
