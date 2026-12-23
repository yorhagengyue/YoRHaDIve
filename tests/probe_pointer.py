"""Show the agent's pointer over a plain backdrop of our own and save a screenshot of just that area."""
import sys
from pathlib import Path

import mss
from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spacedive.ui.widgets import Pointer, to_logical  # noqa: E402

app = QApplication(sys.argv[:1])
scr = QGuiApplication.primaryScreen()
dpr = scr.devicePixelRatio()
g = scr.availableGeometry()
back = QWidget()
pal = back.palette()
pal.setColor(QPalette.ColorRole.Window, QColor("#F3F4F8"))
back.setPalette(pal)
back.setWindowTitle("pointer probe")
back.setGeometry(g.x() + 200, g.y() + 200, 420, 260)
back.show()
ptr = Pointer()
# physical pixel of the backdrop centre
px = int((g.x() + 200 + 210) * dpr)
py = int((g.y() + 200 + 130 + 30) * dpr)
info = {}


def go():
    ptr.glide(px, py, 200, origin=to_logical(px - 300, py - 150))


def click():
    ptr.ripple()


def shot():
    info["visible"] = ptr.isVisible()
    info["geom"] = (ptr.x(), ptr.y(), ptr.width(), ptr.height())
    info["opacity"] = ptr._opacity
    fg = back.frameGeometry()
    box = {"left": int(fg.x() * dpr), "top": int(fg.y() * dpr), "width": int(fg.width() * dpr), "height": int(fg.height() * dpr)}
    with mss.MSS() as grab:
        raw = grab.grab(box)
    out = ROOT / "data" / "shots" / "pointer_probe.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").save(out)
    print(info, "target", (px, py), "dpr", dpr, "->", out)
    app.quit()


QTimer.singleShot(500, go)
QTimer.singleShot(850, click)
QTimer.singleShot(1000, shot)
app.exec()
