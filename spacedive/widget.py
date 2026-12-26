"""Small desktop-only switch. Runs independently of the microphone and the assistant."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import (QEasingCurve, QLockFile, QPoint, QPointF, QRectF, QSettings, Qt,
                            QTimer, QVariantAnimation)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from . import MAC, system
from .codex import cached_models
from .config import Config, DATA, adopt
from .instance import ControlServer, choose_fast, choose_model
from .ui.models import agent_action, fast_action, model_menu
from .control import Power, STATES

BUSY = ("starting", "stopping", "busy")

WORDS, LETTERS = "Microsoft YaHei UI", "Cascadia Mono"
if MAC:
    from . import desk
    WORDS, LETTERS = desk.TEXT_FONT, desk.MONO
else:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetShellWindow.restype = _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]


def place_on_desktop(hwnd, shell, foreground):
    """Move only the widget. Win+D can bring the shell in front of bottom-most tools."""
    if not shell:
        return
    above = _user32.GetWindow(shell, 3)  # GW_HWNDPREV
    if above == hwnd:
        return
    if foreground == shell:
        # Do not inherit the always-on-top band of the taskbar or a system overlay.
        if above and _user32.GetWindowLongW(above, -20) & 0x8:
            above = 0  # HWND_TOP in the regular (non-topmost) band
    else:
        above = 1  # HWND_BOTTOM
    # NOSENDCHANGING | NOACTIVATE | NOMOVE | NOSIZE
    _user32.SetWindowPos(hwnd, above, 0, 0, 0, 0, 0x400 | 0x10 | 0x02 | 0x01)


class DesktopSwitch(QWidget):
    def __init__(self, settings=None):
        flags = Qt.WindowType
        super().__init__(None, flags.FramelessWindowHint | flags.Tool | flags.WindowDoesNotAcceptFocus |
                         flags.NoDropShadowWindowHint)
        self.setWindowTitle("spacedive 桌面开关")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(254, 70)
        self.settings = settings or QSettings(str(DATA / "widget.ini"), QSettings.Format.IniFormat)
        self.hover = False
        self.origin = None
        self.dragging = False
        self.power = Power(self)
        self.power.changed.connect(self.changed)
        self.knob = 0.0 if self.power.state == "off" else 1.0
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(210)
        self.slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(self._slide)
        self.spin = 0
        self.motion = QTimer(self)
        self.motion.timeout.connect(self._spin)
        self.layer = QTimer(self)
        self.layer.timeout.connect(self._sync_layer)
        self.last_layer = None
        self.place()
        self.changed()
        QApplication.primaryScreen().availableGeometryChanged.connect(self.place)

    def showEvent(self, event):
        super().showEvent(event)
        if QApplication.platformName() == "windows":
            self.last_layer = None
            self._sync_layer()
            self.layer.start(200)
        elif MAC:
            desk.on_desktop(self)

    def _sync_layer(self):
        if self.dragging or QApplication.activePopupWidget():
            return
        shell, foreground = _user32.GetShellWindow(), _user32.GetForegroundWindow()
        layer = (shell, foreground == shell)
        if layer != self.last_layer:
            place_on_desktop(int(self.winId()), shell, foreground)
            self.last_layer = layer

    def place(self, *_):
        screen = QApplication.primaryScreen()
        g, area = screen.geometry(), screen.availableGeometry()
        x = self.settings.value("x", 0.5, type=float)
        y = self.settings.value("y", 0.32, type=float)
        at = QPoint(g.left() + round(x * g.width()), g.top() + round(y * g.height()))
        there = QApplication.screenAt(at)          # (it may have been put on another screen, and that one may be gone)
        self._clamped_move(at - QPoint(self.width() // 2, self.height() // 2), there.availableGeometry() if there else area)

    def _clamped_move(self, point, area):
        x = max(area.left(), min(point.x(), area.right() + 1 - self.width()))
        y = max(area.top(), min(point.y(), area.bottom() + 1 - self.height()))
        self.move(x, y)

    def reset_position(self):
        for key in ("x", "y"):
            self.settings.remove(key)
        self.settings.sync()
        self.place()

    def changed(self):
        state = self.power.display
        busy = state in BUSY
        if busy:
            self.motion.start(45)
        else:
            self.motion.stop()
            self.slide.stop()
            self.slide.setStartValue(self.knob)
            self.slide.setEndValue(0.0 if state == "off" else 1.0)
            self.slide.start()
        action = "打开设置" if state == "setup" else "启动" if state == "off" else "关闭"
        self.setAccessibleName(f"spacedive {STATES[state]}")
        info = STATES[state] if busy else f"{STATES[state]}  ·  单击{action} spacedive"
        self.setToolTip((system.shown(self.power.error) or info) + "\n按住拖动位置，右键打开菜单")
        self.update()

    def _slide(self, value):
        self.knob = float(value)
        self.update()

    def _spin(self):
        self.spin = (self.spin + 15) % 360
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        bg = QRectF(8, 8, 238, 54)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(6, 0, -1):
            p.setBrush(QColor(4, 9, 20, 3 + (6 - i)))
            p.drawRoundedRect(bg.adjusted(-i, -i + 2, i, i + 2), 27 + i, 27 + i)
        fill = QLinearGradient(0, 8, 0, 62)
        fill.setColorAt(0, QColor(68, 78, 101, 176 if self.hover else 123))
        fill.setColorAt(1, QColor(15, 21, 37, 183 if self.hover else 134))
        p.setBrush(fill)
        p.setPen(QPen(QColor(237, 243, 255, 148 if self.hover else 87), 0.9))
        p.drawRoundedRect(bg, 27, 27)
        ink = QColor(244, 247, 255, 250 if self.hover else 222)
        lamp = QColor(255, 225, 147) if self.knob > 0.5 else ink
        self._lamp(p, lamp)
        state = self.power.display
        busy = state in BUSY
        if busy or self.power.error:
            message = "请重试" if self.power.error else STATES[state]
            font = QFont(WORDS)
            font.setPixelSize(14)
        else:
            message = "spacedive"
            font = QFont(LETTERS)
            font.setPixelSize(16)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.7)
        p.setFont(font)
        p.setPen(ink)
        p.drawText(QRectF(55, 8, 124, 54), Qt.AlignmentFlag.AlignCenter, message)
        track = QRectF(186, 24, 41, 22)
        p.setPen(QPen(QColor(248, 248, 255, 103), 1.0))
        p.setBrush(QColor(8, 14, 31, 90))
        p.drawRoundedRect(track, 11, 11)
        p.setPen(Qt.PenStyle.NoPen)
        if busy:
            p.setPen(QPen(ink, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(200, 28.5, 13, 13), -16 * self.spin, 16 * 255)
        else:
            p.setBrush(QColor(251, 219, 140, round(230 * self.knob)))
            p.drawRoundedRect(track, 11, 11)
            p.setBrush(ink if self.knob < 0.5 else QColor(54, 47, 40))
            p.drawEllipse(QPointF(197 + 19 * self.knob, 35), 7.5, 7.5)
        p.end()

    def _lamp(self, p, color):
        p.save()
        p.translate(38.5, 35.0)
        if self.knob:
            halo = QRadialGradient(0, 1, 25)
            halo.setColorAt(0.0, QColor(255, 224, 112, round(142 * self.knob)))
            halo.setColorAt(1.0, QColor(255, 203, 93, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(0, 1), 25, 25)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath(QPointF(-3.5, -8))
        path.cubicTo(-3.5, -14, 3.5, -14, 3.5, -8)
        path.moveTo(-8.5, -5)
        for x, y in [(-5, -8), (5, -8), (8.5, -5), (-8.5, -5)]:
            path.lineTo(x, y)
        path.moveTo(-6.5, -5)
        path.lineTo(-5, 8)
        path.moveTo(6.5, -5)
        path.lineTo(5, 8)
        path.moveTo(-7, 9)
        path.lineTo(7, 9)
        p.drawPath(path)
        flame = QPainterPath(QPointF(0, -2.7))
        flame.cubicTo(0.7, 0.2, 2.5, 0.8, 2.5, 3)
        flame.cubicTo(2.5, 6.5, -2.5, 6.5, -2.5, 3)
        flame.cubicTo(-2.5, 1.2, -1.5, 0, 0, -2.7)
        p.fillPath(flame, color)
        p.restore()

    def enterEvent(self, event):
        self.hover = True
        self.update()

    def leaveEvent(self, event):
        self.hover = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.globalPosition().toPoint()
            self.offset = self.origin - self.pos()
            self.dragging = False

    def mouseMoveEvent(self, event):
        if self.origin is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        cursor = event.globalPosition().toPoint()
        if (cursor - self.origin).manhattanLength() >= QApplication.startDragDistance():
            self.dragging = True
        if self.dragging:
            there = QApplication.screenAt(cursor) or QApplication.primaryScreen()
            self._clamped_move(cursor - self.offset, there.availableGeometry())

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.origin is None:
            return
        self.origin = None
        self.last_layer = None
        if self.dragging:
            self.dragging = False
            g = QApplication.primaryScreen().geometry()
            self.settings.setValue("x", (self.x() + self.width() / 2 - g.x()) / g.width())
            self.settings.setValue("y", (self.y() + self.height() / 2 - g.y()) / g.height())
            self.settings.sync()
        elif self.rect().contains(event.position().toPoint()):
            if self.power.display == "setup":
                self.power.begin("start")
            else:
                self.power.toggle()

    def _select(self, model):
        if not choose_model(model):
            self.power.fail("无法切换，请在托盘刷新 Codex 模型列表。")
        elif self.power.error:
            self.power.error = ""
            self.changed()

    def _select_fast(self, enabled):
        if not choose_fast(enabled):
            self.power.fail("无法保存 Codex 速度设置，请稍后重试。")
            return False
        self.power.error = ""
        self.changed()
        return True

    def contextMenuEvent(self, event):
        menu = QMenu()
        state = self.power.display
        menu.addAction("spacedive   ·   " + STATES[state]).setEnabled(False)
        menu.addSeparator()
        toggle = menu.addAction("启动 spacedive" if state == "off" else "关闭 spacedive")
        toggle.setEnabled(state not in BUSY)
        show = menu.addAction("展开面板") if state == "hidden" else None
        cfg = Config.load()
        can_change = state not in BUSY and state != "setup"
        models = model_menu(menu, cfg, cached_models, self._select)
        models.setEnabled(can_change)
        fast_action(menu, cfg, self._select_fast).setEnabled(can_change)
        menu.addSeparator()
        agent_action(menu)
        reset = menu.addAction("还原默认位置")
        exit_widget = menu.addAction("仅关闭桌面组件")
        selected = menu.exec(event.globalPos())
        self.last_layer = None
        if selected is toggle and state == self.power.display:
            self.power.toggle()
        elif show and selected is show:
            self.power.begin("start")
        elif selected is reset:
            self.reset_position()
        elif selected is exit_widget:
            self.close()


def main():
    adopt()
    DATA.mkdir(parents=True, exist_ok=True)
    qt = QApplication(sys.argv[:1])
    if MAC:
        desk.ready()
    lock = QLockFile(str(DATA / "desktop-widget.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return 0
    window = DesktopSwitch()
    server = ControlServer(window, mode="widget")
    window.show()
    if QApplication.platformName() == "windows":
        place_on_desktop(int(window.winId()), _user32.GetShellWindow(), _user32.GetForegroundWindow())
    try:
        return qt.exec()
    finally:
        server.close()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
