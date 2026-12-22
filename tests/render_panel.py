"""Everything the overlay can show, painted side by side into one picture (no window opens, nothing
of the desktop is in it). For checking that words fit, are large enough, the buttons line up, and
how the glass looks over a light page, over colours and over a dark page.

    python tests/render_panel.py [only]  ->  data/panel_states.png
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from localdive.ui import glass  # noqa: E402
from localdive.ui.widgets import Callout, InputBar, Panel, Pointer  # noqa: E402

INF = 1e9
COLS, CW, CH, HEAD = 3, 780, 250, 30


def panel(setup):
    p = Panel()
    setup(p)
    return p


def pointer(label: str):
    w = Pointer()
    w._opacity = 1.0
    w.label = label
    return w


def backdrop(p: QPainter, kind: int, r: QRectF) -> None:
    """Something to look at through the glass: a page of text, a colourful picture, a dark editor."""
    p.save()
    p.setClipRect(r)
    if kind == 0:
        p.fillRect(r, QColor("#FFFFFF"))
        p.setFont(QFont("Microsoft YaHei UI", 12))
        words = "液态玻璃会透出身后的内容 并在边缘把它折弯 The quick brown fox jumps over the lazy dog 0123456789 "
        for i in range(12):
            p.setPen(QColor("#1A1A1A") if i % 4 else QColor("#0B57D0"))
            p.drawText(QPointF(r.left() + 16, r.top() + 24 + i * 22), (words * 2)[i * 7:i * 7 + 70])
        p.fillRect(QRectF(r.left() + 470, r.top() + 60, 150, 90), QColor("#F2B705"))
        p.fillRect(QRectF(r.left() + 640, r.top() + 60, 110, 90), QColor("#D93025"))
    elif kind == 1:
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QColor("#FF7A59"))
        g.setColorAt(0.5, QColor("#7B5CFF"))
        g.setColorAt(1.0, QColor("#25C3FF"))
        p.fillRect(r, g)
        p.setPen(Qt.PenStyle.NoPen)
        for i, c in enumerate(("#FFE45C", "#27D17F", "#FFFFFF", "#141A3A", "#FF4F9A")):
            p.setBrush(QColor(c))
            p.drawEllipse(QPointF(r.left() + 90 + i * 150, r.top() + 70 + (i % 2) * 90), 46, 46)
        p.setPen(QColor(255, 255, 255))
        p.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
        p.drawText(QPointF(r.left() + 20, r.bottom() - 24), "Wallpaper 壁纸 2026")
    else:
        p.fillRect(r, QColor("#1B1C22"))
        p.setFont(QFont("Consolas", 12))
        code = ["def glide(self, px, py, ms):", "    target = to_logical(px, py)", "    if self._opacity <= 0.01:",
                "        self._moved(origin)", "    self.anim.setDuration(max(1, ms))", "    self.anim.start()   # 开始移动",
                "class Pointer(QWidget):", "    W, H = 1240, 200", "    TIPX, TIPY = 620.0, 84.0", "    return QPointF(self._tip)",
                "for i in range(lobes):", "    a = rot + i * 2 * math.pi / lobes"]
        for i, line in enumerate(code):
            p.setPen(QColor(("#7AA2F7", "#C0CAF5", "#BB9AF7", "#9ECE6A")[i % 4]))
            p.drawText(QPointF(r.left() + 16, r.top() + 24 + i * 22), line + "    " + code[(i + 5) % len(code)].strip())
    p.restore()


def main() -> int:
    app = QApplication(sys.argv[:1])
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    here = (900, 500, 1100, 540)
    tiles = [
        ("顶部：刚启动", lambda: panel(lambda p: (p.set_state("listening"), p.set_line("说话就行  ·  Ctrl+Alt+Shift+D 打字  ·  连按两下 Esc 停", "hint", seconds=INF)))),
        ("顶部：等模型时显示听到的话", lambda: panel(lambda p: (p.set_state("working"), p.set_activity("Codex 在想"), p.set_line("这个文件夹里有几个项目", "heard", seconds=INF)))),
        ("顶部：半句话，等后文", lambda: panel(lambda p: (p.set_state("listening"), p.set_line("新建八个文件夹 …", "heard", seconds=INF)))),
        ("顶部：当前模型", lambda: panel(lambda p: (p.set_state("listening"), p.set_line("Codex · gpt-6.3-astra · low", "hint", seconds=INF)))),
        ("顶部：出错", lambda: panel(lambda p: (p.set_state("listening"), p.set_line("请先用 ChatGPT 登录本机 Codex", "error", seconds=INF)))),
        ("顶部：暂停，后面还排着一件", lambda: panel(lambda p: (p.set_state("paused"), setattr(p, "queue", 1)))),
        ("光标旁：正在点什么", lambda: pointer("点「保存」")),
        ("光标旁：一串里做到第几个", lambda: pointer("输入「橙子」   3/8")),
        ("光标旁：打开了哪个窗口", lambda: pointer("打开 计算器")),
        ("贴着所指的东西：回答", lambda: Callout("128 × 36 = 4608", here, seconds=INF)),
        ("贴着所指的东西：长回答", lambda: Callout("Windows 11 专业版，版本号 26H2（操作系统版本 26300.9974）。", here, seconds=INF)),
        ("贴着要动的东西：动手前先问", lambda: Callout("把「废稿」删到回收站？", here, chips=[("确认", "yes"), ("取消", "no")], hint="直接说也行，或按 Enter / Esc")),
        ("停在哪里就标在哪里：你动了鼠标", lambda: Callout("你在操作，我先停在这里", here, chips=[("继续", "resume"), ("停止", "stop")], hint="说出来也行")),
        ("出错的方框", lambda: Callout("没找到叫「星际迷航」的程序", here, seconds=INF, kind="error")),
        ("打字的输入条", lambda: InputBar()),
    ]
    if only:
        tiles = [t for t in tiles if only in t[0]]
    dpr = app.primaryScreen().devicePixelRatio()
    rows = (len(tiles) + COLS - 1) // COLS
    sheet = QImage(round(COLS * CW * dpr), round(rows * CH * dpr), QImage.Format.Format_RGB32)
    sheet.setDevicePixelRatio(dpr)
    sp = QPainter(sheet)
    sp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    for i, (title, _make) in enumerate(tiles):
        x, y = (i % COLS) * CW, (i // COLS) * CH
        sp.fillRect(QRectF(x, y, CW, HEAD), QColor("#3A3F4B"))
        sp.setPen(QColor(255, 255, 255))
        sp.setFont(QFont("Microsoft YaHei UI", 11))
        sp.drawText(QRectF(x + 10, y, CW - 20, HEAD), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{i + 1}. {title}")
        backdrop(sp, (i + i // COLS) % 3, QRectF(x, y + HEAD, CW, CH - HEAD))
    sp.end()
    ptr = sheet.constBits()
    bg = np.frombuffer(ptr, np.uint8).reshape(sheet.height(), sheet.bytesPerLine() // 4, 4)[:, :sheet.width()].copy()

    def source(x, y, w, h):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, bg.shape[1]), min(y + h, bg.shape[0])
        a = bg[y0:y1, x0:x1]
        return np.pad(a, ((y0 - y, y + h - y1), (x0 - x, x + w - x1), (0, 0)), mode="edge")

    glass.SOURCE = source
    sp = QPainter(sheet)
    for i, (_title, make) in enumerate(tiles):
        w = make()
        x, y = (i % COLS) * CW, (i // COLS) * CH + HEAD
        cut = (w.width() - CW) // 2 if w.width() > CW else 0           # the pointer's window is wider than a tile
        left = x + (0 if cut else (CW - w.width()) // 2)
        top = y + (4 if isinstance(w, Panel) else (CH - HEAD - w.height()) // 2)
        w._glass_origin = (round((left - cut) * dpr), round(top * dpr))
        w.settle()
        pm = w.grab()
        sp.setClipRect(QRectF(x, y, CW, CH - HEAD))
        sp.drawPixmap(QPointF(left - cut, top), pm)
    sp.end()
    out = ROOT / "data" / "panel_states.png"
    sheet.save(str(out))
    print("wrote", out.name, f"{sheet.width()}x{sheet.height()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
