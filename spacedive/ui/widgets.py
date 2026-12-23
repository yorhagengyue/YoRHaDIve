"""On-screen pieces: the orb panel at the top of the screen, the agent's own pointer with a tag
saying what it is doing, callouts that sit next to the thing they are about, and the text field
for typed requests.

The orb follows the reference screenshots: blue, scalloped, with a pointer glyph. Everything that
carries words is liquid glass (see glass.py): it shows what is behind it, bent at the rim, and
turns light or dark with what it lies on.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QLineEdit, QWidget

from .. import desk, system
from ..desk import FONT, POINTS, TEXT_FONT
from . import glass
from .glass import Blob, Drop, Pane

TEXT_PT = 15        # what the agent is doing, answers, questions: read at a glance from a normal seat
LINE_PT = 13        # the one line under the orb
PILL_PT = 11        # the state word in the pill
TINT_BLUE = (22, 112, 244)      # the agent's own colour, as glass: what it is doing right now
TINT_RED = (206, 44, 44)        # something went wrong
LABELS = {"starting": "Starting", "listening": "Listening", "working": "Working", "paused": "Paused",
          "confirm": "Review", "muted": "Muted", "typing": "Typing"}


def to_logical(px: float, py: float) -> QPointF:
    """Physical screen pixel -> Qt logical coordinate, per monitor."""
    for s in QGuiApplication.screens():
        g, dpr = s.geometry(), desk.per_point(s)
        if g.x() <= px < g.x() + g.width() * dpr and g.y() <= py < g.y() + g.height() * dpr:
            return QPointF(g.x() + (px - g.x()) / dpr, g.y() + (py - g.y()) / dpr)
    s = QGuiApplication.primaryScreen()
    return QPointF(px / desk.per_point(s), py / desk.per_point(s))


def flower(cx: float, cy: float, r: float, rot: float = 0.0, lobes: int = 8) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    rl, d = r * 0.34, r * 0.66
    for i in range(lobes):
        a = rot + i * 2 * math.pi / lobes
        path.addEllipse(QPointF(cx + d * math.cos(a), cy + d * math.sin(a)), rl, rl)
    path.addEllipse(QPointF(cx, cy), d, d)
    return path.simplified()


def pointer_glyph(cx: float, cy: float, r: float) -> QPainterPath:
    """The rounded arrow that sits inside the orb and also serves as the agent's pointer."""
    pts = [(-0.32, -0.29), (0.41, -0.03), (0.13, 0.12), (-0.03, 0.44)]
    path = QPainterPath()
    path.moveTo(cx + pts[0][0] * r, cy + pts[0][1] * r)
    for x, y in pts[1:]:
        path.lineTo(cx + x * r, cy + y * r)
    path.closeSubpath()
    return path


def paint_orb(p: QPainter, cx: float, cy: float, r: float, rot: float = 0.2, dim: float = 0.0) -> None:
    shape = flower(cx, cy, r, rot)
    g = QRadialGradient(QPointF(cx + 0.05 * r, cy + 0.5 * r), r * 1.35)
    g.setColorAt(0.0, QColor("#4A63FF"))
    g.setColorAt(0.32, QColor("#3E9BFF"))
    g.setColorAt(0.66, QColor("#74DBFF"))
    g.setColorAt(1.0, QColor("#E6FAFF"))
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillPath(shape, QBrush(g))
    p.setClipPath(shape)
    p.setPen(QPen(QColor(255, 255, 255, 150), r * 0.16))
    p.drawPath(shape)                       # soft light rim, as on the reference icon
    p.setClipping(False)
    p.setPen(QPen(QColor(108, 132, 230, 190), max(1.0, r * 0.035)))
    p.drawPath(shape)
    gl = pointer_glyph(cx, cy, r * 0.92)
    lg = QLinearGradient(QPointF(cx, cy - 0.3 * r), QPointF(cx, cy + 0.45 * r))
    lg.setColorAt(0.0, QColor("#0B6790"))
    lg.setColorAt(1.0, QColor("#07007C"))
    pen = QPen(QBrush(lg), r * 0.17)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(QBrush(lg))
    p.drawPath(gl)
    if dim > 0:
        p.fillPath(shape, QColor(120, 124, 140, int(150 * dim)))
    p.restore()


def orb_pixmap(size: int = 64) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    paint_orb(p, size / 2, size / 2, size * 0.46)
    p.end()
    return pm


SCALE = 1.0         # every word on the overlay, and the pieces that hold them, grow and shrink with this


def set_scale(v: float) -> None:
    global SCALE
    SCALE = min(1.6, max(0.8, float(v)))


def _font(pt: float) -> QFont:
    font = QFont(TEXT_FONT)
    font.setPointSizeF(pt * SCALE * POINTS)
    return font


def _pill_font() -> QFont:
    """The state word: Latin in Segoe UI, Chinese in YaHei, a little heavier so it holds on glass."""
    font = QFont([FONT, TEXT_FONT])
    font.setPointSizeF(PILL_PT * SCALE * POINTS)
    font.setWeight(QFont.Weight.DemiBold)
    return font


def _overlay_flags(accept_focus: bool = False, click_through: bool = False) -> Qt.WindowType:
    f = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
    if not accept_focus:
        f |= Qt.WindowType.WindowDoesNotAcceptFocus
    if click_through:
        f |= Qt.WindowType.WindowTransparentForInput
    return f


class Panel(QWidget):
    """The orb, the state pill with its stop button, and at most one line of words under them.

    Nothing here is a conversation. What the agent does and says is shown where it happens on the
    screen (see Pointer and Callout); this line only carries what has no place of its own: words
    that were heard but not acted on yet, and how to talk to it.

    The pill and the line are one piece of glass: the line runs out of the pill like a drop when
    there is something to say and draws back into it afterwards.
    """
    stop_clicked = Signal()
    orb_clicked = Signal()
    minimize_clicked = Signal()
    quit_clicked = Signal()
    chip_clicked = Signal(str)             # the small button on the line was pressed
    moved = Signal()

    W, H = 640, 224
    ORB_Y, ORB_R = 36, 25

    @property
    def PILL_H(self) -> int:
        return round(30 * SCALE)

    @property
    def LINE_H(self) -> int:
        return round(38 * SCALE)

    def rescale(self) -> None:
        """The words changed size: make room for them."""
        self.setFixedSize(self.W, self.ORB_Y + self.ORB_R + 6 + self.PILL_H + 8 + 52 + self.LINE_H + 28)
        self._pw = self._lw = 0.0

    def __init__(self) -> None:
        super().__init__(None, _overlay_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(self.W, self.H)
        self.setMouseTracking(True)
        self.state = "starting"
        self.muted = False
        self.level = 0.0
        self._level_s = 0.0
        self.line = ""                 # the one line of words
        self.line_kind = "heard"       # heard | faint (heard, not acted on) | hint | error
        self.line_chip: tuple[str, str] | None = None
        self._line_until = 0.0
        self._chip_rect: tuple[QRectF, str] | None = None
        self.activity = ""             # only "thinking": everything else is shown where it happens
        self.queue = 0                 # requests waiting behind the one being worked on
        self.hover = False
        self.typing_open = False
        self._press: QPoint | None = None
        self._dragged = False
        self._t = 0.0
        self.anchor = "center"
        self.pane = Pane()
        self._shown: tuple[str, str, tuple[str, str] | None] | None = None   # the line on screen; lingers while it draws back
        self._lk = self._lv = 0.0      # how far the line has run out of the pill, and how fast it is moving
        self._lw = 0.0                 # its width now
        self._pw = 0.0                 # the pill's width now
        self._line_rect: QRectF | None = None
        self._n = 0
        glass.hide_from_captures(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    # -- placement ------------------------------------------------------------
    def place(self, anchor: str | None = None) -> None:
        self.anchor = anchor or self.anchor
        g = QGuiApplication.primaryScreen().availableGeometry()
        x = {"left": g.x() + 8 - (self.W - 420) // 2, "right": g.x() + g.width() - self.W - 8 + (self.W - 420) // 2}.get(
            self.anchor, g.x() + (g.width() - self.W) // 2)
        self.move(x, g.y() + 4)
        self.moved.emit()

    def orb_center_global(self) -> QPointF:
        return QPointF(self.x() + self.W / 2, self.y() + self.ORB_Y)

    # -- state ----------------------------------------------------------------
    def set_state(self, s: str) -> None:
        self.state = s
        if s != "working":
            self.activity = ""
        if s == "listening":
            self.queue = 0
        self.update()

    def set_line(self, text: str, kind: str = "heard", chip: tuple[str, str] | None = None,
                 seconds: float = 3.0) -> None:
        self.line, self.line_kind, self.line_chip = system.shown(text) if kind in ("hint", "error") else text, kind, chip
        self._line_until = time.monotonic() + seconds
        self.update()

    def clear_line(self, kinds: tuple[str, ...] = ()) -> None:
        if not kinds or self.line_kind in kinds:
            self.line, self.line_chip = "", None
            self.update()

    def set_activity(self, text: str) -> None:
        self.activity = text
        self.update()

    def _tick(self) -> None:
        self._t += 0.033
        self._level_s += (min(1.0, self.level * 14) - self._level_s) * 0.35
        now = time.monotonic()
        if self.hover and self.line_chip:
            self._line_until = max(self._line_until, now + 1.0)     # about to be clicked: keep it
        if self.line and now > self._line_until:
            self.line, self.line_chip = "", None
        moving = self._flow()
        self._n += 1
        if self.isVisible() and (moving or self._n % 2 == 0):
            self.pane.refresh(self)
        self.update()

    def _flow(self, jump: bool = False) -> bool:
        """Move the glass one step towards where it should be. True while it is still moving."""
        if self.line:
            self._shown = (self.line, self.line_kind, self.line_chip)
        want = 1.0 if self.line else 0.0
        if jump:
            self._lk, self._lv = want, 0.0
        else:
            self._lv = (self._lv + (want - self._lk) * 0.22) * 0.60
            self._lk += self._lv
        if not self.line and self._lk < 0.02:
            self._lk = self._lv = 0.0
            self._shown = None
        pw = self._pill_want()
        self._pw = pw if jump or self._pw == 0 or abs(pw - self._pw) < 0.6 else self._pw + (pw - self._pw) * 0.35
        lay = self._line_layout()
        if lay:
            lw = lay[-1]
            self._lw = lw if jump or self._lw == 0 or abs(lw - self._lw) < 0.6 else self._lw + (lw - self._lw) * 0.35
        else:
            self._lw = 0.0
        pr = self._pill_rect()
        prims = [Blob(pr.x(), pr.y(), pr.width(), pr.height())]
        self._line_rect = None
        if lay and self._lk > 0.02:
            e = self._lk
            ty = pr.bottom() + 8 + (52 if self.typing_open else 0)
            y = pr.y() + (ty - pr.y()) * e
            w = pr.width() + (self._lw - pr.width()) * min(1.0, e)
            h = pr.height() + (self.LINE_H - pr.height()) * min(1.0, e)
            self._line_rect = QRectF((self.W - w) / 2, y, w, h)
            prims.append(Blob((self.W - w) / 2, y, w, h))
        self.pane.set(*prims)
        return abs(self._lv) > 0.003 or abs(pw - self._pw) > 0.6 or (lay is not None and abs(lay[-1] - self._lw) > 0.6)

    def settle(self) -> None:
        """Jump to the finished look (for pictures of a state, where no time passes)."""
        self._flow(jump=True)
        self.pane.refresh(self)

    # -- geometry of the interactive bits --------------------------------------
    def _label(self) -> str:
        if self.muted and self.state == "listening":
            return LABELS["muted"]
        base = LABELS.get(self.state, self.state.title())
        if self.activity and self.state == "working":
            base += "  ·  " + self.activity
        if self.queue and self.state in ("working", "paused"):
            base += f"   +{self.queue}"
        return base

    def _pill_want(self) -> float:
        return min(self.W - 80, QFontMetrics(_pill_font()).horizontalAdvance(self._label()) + 18 + 32)

    def _pill_rect(self) -> QRectF:
        w = self._pw or self._pill_want()
        return QRectF((self.W - w) / 2, self.ORB_Y + self.ORB_R + 6, w, self.PILL_H)

    def _stop_rect(self) -> QRectF:
        r = self._pill_rect()
        return QRectF(r.right() - 25, r.top() + (r.height() - 18) / 2, 18, 18)

    def _close_rect(self) -> QRectF:
        return QRectF(self.W / 2 + self.ORB_R - 3, self.ORB_Y - self.ORB_R - 4, 20, 20)

    def _minimize_rect(self) -> QRectF:
        close = self._close_rect()
        return QRectF(self.W - close.right(), close.top(), close.width(), close.height())

    def _orb_hit(self, pos: QPoint) -> bool:
        return math.hypot(pos.x() - self.W / 2, pos.y() - self.ORB_Y) <= self.ORB_R + 2

    def _line_layout(self):
        """(text, tail note, tail width, chip width, whole width) of the line on screen, or None."""
        if not self._shown:
            return None
        line, kind, chip = self._shown
        fm = QFontMetrics(_font(LINE_PT))
        tail = "没当成对我说的" if kind == "faint" else ""
        tail_w = QFontMetrics(_font(LINE_PT - 2)).horizontalAdvance(tail) + 14 if tail else 0
        chip_w = QFontMetrics(_font(LINE_PT - 1)).horizontalAdvance(chip[0]) + 28 if chip else 0
        room = self.W - 2 * 34 - 40 - tail_w - (chip_w + 10 if chip_w else 0)
        text = fm.elidedText(line, Qt.TextElideMode.ElideRight, int(room))
        return text, tail, tail_w, chip_w, fm.horizontalAdvance(text) + 40 + tail_w + (chip_w + 10 if chip_w else 0)

    # -- painting -------------------------------------------------------------
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self.pane.paint(p)
        ink = self.pane.ink
        cx = self.W / 2
        listening = self.state == "listening" and not self.muted
        scale = 1.0 + (0.10 * self._level_s if listening else 0.0)
        if self.state == "working":
            scale = 1.0 + 0.035 * math.sin(self._t * 6.0)
        rot = 0.2 + (self._t * 0.9 if self.state == "working" else self._t * 0.08)
        idle_muted = self.muted and self.state == "listening"
        dim = 0.75 if (idle_muted or self.state in ("paused", "starting")) else 0.0
        paint_orb(p, cx, self.ORB_Y, self.ORB_R * scale, rot, dim)

        # state pill: the word, and the round stop button
        r = self._pill_rect()
        font = _pill_font()
        p.setFont(font)
        p.setPen(ink)
        label = QFontMetrics(font).elidedText(self._label(), Qt.TextElideMode.ElideRight, int(r.width() - 40))
        p.drawText(QRectF(r.left() + 14, r.top(), r.width() - 40, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        s = self._stop_rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.pane.soft(0.88))
        p.drawEllipse(s)
        inv = QColor(255, 255, 255) if self.pane.dark < 0.5 else QColor(18, 19, 24)
        p.setPen(QPen(inv, 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(s.center(), 4.2, 4.2)

        if self.hover:
            c = self._close_rect()
            mini = self._minimize_rect()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(40, 42, 54, 215))
            p.drawEllipse(mini)
            p.setBrush(QColor(190, 47, 55, 244))
            p.drawEllipse(c)
            p.setPen(QPen(QColor(255, 255, 255), 1.5))
            m = 6.0
            p.drawLine(QPointF(mini.left() + 5, mini.center().y()), QPointF(mini.right() - 5, mini.center().y()))
            p.drawLine(QPointF(c.left() + m, c.top() + m), QPointF(c.right() - m, c.bottom() - m))
            p.drawLine(QPointF(c.right() - m, c.top() + m), QPointF(c.left() + m, c.bottom() - m))

        # the one line
        self._chip_rect = None
        lay, rect = self._line_layout(), self._line_rect
        if lay and rect is not None and self._lk > 0.45:
            text, tail, tail_w, chip_w, _w = lay
            _line, kind, chip = self._shown
            p.setOpacity(min(1.0, (self._lk - 0.45) / 0.4))
            p.setClipRect(rect)
            font = _font(LINE_PT)
            fm = QFontMetrics(font)
            dark = self.pane.dark >= 0.5
            p.setFont(font)
            p.setPen((QColor("#FF9A93") if dark else QColor("#B3261E")) if kind == "error"
                     else self.pane.soft(0.74) if kind == "faint" else ink)
            x = rect.left() + 20
            p.drawText(QRectF(x, rect.top(), fm.horizontalAdvance(text) + 2, rect.height()), Qt.AlignmentFlag.AlignVCenter, text)
            x += fm.horizontalAdvance(text) + 14
            if tail:
                p.setFont(_font(LINE_PT - 2))
                p.setPen(self.pane.soft(0.62))
                p.drawText(QRectF(x, rect.top(), tail_w, rect.height()), Qt.AlignmentFlag.AlignVCenter, tail)
            if chip:
                c = QRectF(rect.right() - chip_w - 6, rect.top() + 5, chip_w, rect.height() - 10)
                glass.button(p, c, chip[0], _font(LINE_PT - 1), self.pane, primary=True)
                self._chip_rect = (c, chip[1])
            p.setClipping(False)
            p.setOpacity(1.0)
        p.end()

    # -- mouse ----------------------------------------------------------------
    def enterEvent(self, _e) -> None:
        self.hover = True
        self.update()

    def leaveEvent(self, _e) -> None:
        self.hover = False
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._press = e.globalPosition().toPoint() - self.pos()
        self._dragged = False

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        hint = ("退出 spacedive，释放麦克风和快捷键" if self._close_rect().contains(pos) else
                system.shown("收起面板，保留托盘图标") if self._minimize_rect().contains(pos) else "")
        if hint != self.toolTip():
            self.setToolTip(hint)
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            new = e.globalPosition().toPoint() - self._press
            if (new - self.pos()).manhattanLength() > 3 or self._dragged:
                self._dragged = True
                self.move(new)
                self.moved.emit()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        pos = e.position().toPoint()
        if self._dragged:
            g = QGuiApplication.primaryScreen().availableGeometry()
            cx = self.x() + self.W / 2 - g.x()
            third = g.width() / 3
            self.place("left" if cx < third else "right" if cx > 2 * third else "center")
        elif self._chip_rect and self._chip_rect[0].adjusted(-3, -3, 3, 3).contains(pos):
            self.chip_clicked.emit(self._chip_rect[1])
        elif self._stop_rect().adjusted(-4, -4, 4, 4).contains(pos):
            self.stop_clicked.emit()
        elif self.hover and self._close_rect().contains(pos) and self._close_rect().contains(self._press):
            self.quit_clicked.emit()
        elif self.hover and self._minimize_rect().contains(pos):
            self.minimize_clicked.emit()
        elif self._orb_hit(pos):
            self.orb_clicked.emit()
        self._press = None
        self._dragged = False


class Pointer(QWidget):
    """The agent's own pointer, with a tag beside it saying what it is doing there.

    The words travel with the pointer, so they are always next to the thing being acted on: the
    button it presses, the box it types into, the window it has just opened. The tag is a drop of
    blue glass; it stretches and shrinks to its words. Click-through.
    """
    W, H = 1240, 200
    TIPX, TIPY = 620.0, 84.0        # the arrow's tip sits here in the window

    def __init__(self) -> None:
        super().__init__(None, _overlay_flags(click_through=True))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedSize(self.W, self.H)
        self._tip = QPointF(0, 0)
        self._ripple = 0.0
        self._opacity = 0.0
        self._last = 0.0
        self.label = ""
        self.pane = Pane(tint=TINT_BLUE, k=8.0)
        self._tw = 0.0                 # the tag's width now
        self._tag: QRectF | None = None
        self._text = ""
        self._n = 0
        glass.hide_from_captures(self)
        self.anim = QVariantAnimation(self)
        self.anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.anim.valueChanged.connect(self._moved)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def _moved(self, v) -> None:
        self._tip = QPointF(v)
        self.move(int(self._tip.x() - self.TIPX), int(self._tip.y() - self.TIPY))

    def tip_global(self) -> QPointF:
        return QPointF(self._tip)

    def set_label(self, text: str) -> None:
        self.label = text
        self._last = time.monotonic()
        if text:
            self._opacity = 1.0
            if not self.isVisible():
                self.show()
            if not self._timer.isActive():
                self._timer.start(16)
        self.update()

    def glide(self, px: int, py: int, ms: int, origin: QPointF | None = None) -> None:
        target = to_logical(px, py)
        if self._opacity <= 0.01 and origin is not None:
            self._moved(origin)
        self._opacity = 1.0
        self._last = time.monotonic()
        if not self.isVisible():
            self.show()
        self.anim.stop()
        self.anim.setDuration(max(1, ms))
        self.anim.setStartValue(QPointF(self._tip))
        self.anim.setEndValue(target)
        self.anim.start()
        if not self._timer.isActive():
            self._timer.start(16)

    def hold(self) -> None:
        """Stay visible (paused: it marks where the work stopped)."""
        self._last = time.monotonic() + 3600

    def release(self) -> None:
        self._last = time.monotonic()

    def ripple(self) -> None:
        """The ring of a click. The click does not wait for the pointer; the ring waits until it is there."""
        left = self.anim.duration() - self.anim.currentTime() if self.anim.state() == self.anim.State.Running else 0
        QTimer.singleShot(left, self._ring)

    def _ring(self) -> None:
        self._ripple = 1.0
        self._last = max(self._last, time.monotonic())
        if not self._timer.isActive():
            self._timer.start(16)

    def _tick(self) -> None:
        if self._ripple > 0:
            self._ripple = max(0.0, self._ripple - 0.055)
        idle = time.monotonic() - self._last
        if idle > 2.2:
            self._opacity = max(0.0, self._opacity - 0.06)
            if self._opacity <= 0:
                self._timer.stop()
                self.label = ""
                self._tw = 0.0
                self.pane.set()
                self.hide()
                return
        self._flow()
        self._n += 1
        if self._n % 2 == 0 and self.isVisible():
            self.pane.refresh(self)
        self.update()

    def _flow(self, jump: bool = False) -> None:
        """Stretch the tag one step towards the width of its words, and put it on the side of the
        pointer where there is room for it."""
        if not self.label:
            self._tag = None
            self._tw = 0.0
            self.pane.set()
            return
        font = _font(TEXT_PT)
        fm = QFontMetrics(font)
        self._text = fm.elidedText(self.label, Qt.TextElideMode.ElideRight, int(self.W / 2 - 80))
        w, h = fm.horizontalAdvance(self._text) + 34, fm.height() + 16
        self._tw = w if jump or abs(w - self._tw) < 0.6 else max(h, self._tw) + (w - max(h, self._tw)) * 0.38
        scr = QGuiApplication.screenAt(self._tip.toPoint()) or QGuiApplication.primaryScreen()
        g = scr.geometry()
        right = self._tip.x() + 26 + w + 10 <= g.x() + g.width()
        below = self._tip.y() + 22 + h + 10 <= g.y() + g.height()
        x = self.TIPX + 26 if right else self.TIPX - 14 - self._tw
        y = self.TIPY + 22 if below else self.TIPY - 14 - h
        self._tag = QRectF(x, y, self._tw, h)
        self.pane.set(Blob(x, y, self._tw, h))

    def settle(self) -> None:
        self._flow(jump=True)
        self.pane.refresh(self)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setOpacity(self._opacity)
        cx, cy = self.TIPX, self.TIPY
        if self._tag is not None:
            self.pane.paint(p)
            if self._tw > self._tag.height() * 1.4:
                p.setClipRect(self._tag.adjusted(10, 0, -10, 0))
                p.setFont(_font(TEXT_PT))
                p.setPen(QColor(255, 255, 255))
                p.drawText(self._tag, Qt.AlignmentFlag.AlignCenter, self._text)
                p.setClipping(False)
        if self._ripple > 0:
            k = 1.0 - self._ripple
            p.setPen(QPen(QColor(70, 150, 255, int(230 * self._ripple)), 2.2))
            p.setBrush(QColor(90, 170, 255, int(70 * self._ripple)))
            p.drawEllipse(QPointF(cx, cy), 6 + 26 * k, 6 + 26 * k)
        # arrow with its tip exactly on the target
        r = 30.0
        gl = pointer_glyph(cx + 0.32 * r, cy + 0.29 * r, r)
        pen = QPen(QColor(255, 255, 255), 2.4)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(QPen(QColor(0, 0, 0, 60), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(gl.translated(0.6, 1.4))
        p.setPen(pen)
        p.setBrush(QColor("#12131A"))
        p.drawPath(gl)
        p.end()


class Annotation(QWidget):
    """Guide mode: a ring around something on screen with a short note, drawn above every app.

    Only the ring, the note and the small close mark take clicks; the middle stays click-through
    so the person can press the thing being pointed at.
    """
    PAD, LABEL_H = 9, 30

    def __init__(self, rect_px: tuple[int, int, int, int], text: str) -> None:
        super().__init__(None, _overlay_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.text = text
        tl, br = to_logical(rect_px[0], rect_px[1]), to_logical(rect_px[2], rect_px[3])
        self.inner_w, self.inner_h = max(8.0, br.x() - tl.x()), max(8.0, br.y() - tl.y())
        fm = QFontMetrics(QFont(FONT, round(10 * POINTS)))
        self.label_w = fm.horizontalAdvance(text) + 22 if text else 0
        w = int(max(self.inner_w + 2 * self.PAD, self.label_w + 26))
        h = int(self.inner_h + 2 * self.PAD + self.LABEL_H)
        self.setFixedSize(w, h)
        self.move(int(tl.x() - self.PAD), int(tl.y() - self.PAD - self.LABEL_H))
        self._t0 = time.monotonic()
        glass.hide_from_captures(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update)
        self._timer.start(33)

    def _close_rect(self) -> QRectF:
        return QRectF(0, 4, 20, 20)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        grow = min(1.0, (time.monotonic() - self._t0) / 0.25)
        ring = QRectF(1.5, self.LABEL_H + 1.5, self.inner_w + 2 * self.PAD - 3, self.inner_h + 2 * self.PAD - 3)
        inset = (1 - grow) * 10
        ring = ring.adjusted(-inset, -inset, inset, inset).intersected(QRectF(1.5, self.LABEL_H + 1.5, self.width() - 3, self.height() - self.LABEL_H - 3)) if inset else ring
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 220), 5))
        p.drawRoundedRect(ring, 10, 10)
        p.setPen(QPen(QColor("#2F8CFF"), 3))
        p.drawRoundedRect(ring, 10, 10)
        c = self._close_rect()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(34, 37, 58, 235))
        p.drawEllipse(c)
        p.setPen(QPen(QColor(255, 255, 255), 1.6))
        m = 6.5
        p.drawLine(QPointF(c.left() + m, c.top() + m), QPointF(c.right() - m, c.bottom() - m))
        p.drawLine(QPointF(c.right() - m, c.top() + m), QPointF(c.left() + m, c.bottom() - m))
        if self.text:
            lab = QRectF(24, 3, self.label_w, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#2F8CFF"))
            p.drawRoundedRect(lab, 11, 11)
            p.setPen(QColor(255, 255, 255))
            p.setFont(QFont(FONT, round(10 * POINTS)))
            p.drawText(lab, Qt.AlignmentFlag.AlignCenter, self.text)
        p.end()

    def mouseReleaseEvent(self, e) -> None:
        if self._close_rect().adjusted(-3, -3, 3, 3).contains(e.position()):
            self.close()


class Callout(QWidget):
    """Words that belong to a place on the screen: an answer next to the thing that was asked
    about, a question next to the thing about to be changed, "stopped here" where the work stopped.

    A pane of glass that reaches towards its subject with a small drop. Large text; when there is
    something to answer, a row of buttons carrying the very words one can also say. Never a thread
    of messages: one pane, on the spot, gone when it has been read or answered.
    """
    chip_clicked = Signal(str)
    MAXW = 560
    M, TAIL, RADIUS = 30, 15, 22      # room around the pane for its shadow; how far the drop reaches; the corners

    def __init__(self, text: str, anchor_px: tuple[int, int, int, int], chips=(), hint: str = "",
                 seconds: float | None = None, kind: str = "say") -> None:
        super().__init__(None, _overlay_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.text, self.chips, self.hint, self.kind = text, list(chips), hint, kind
        self._chip_rects: list[tuple[QRectF, str]] = []
        self._hover = False
        self._until = float("inf") if seconds is None and chips else time.monotonic() + (
            seconds if seconds is not None else min(22.0, 4.0 + 0.12 * len(text)))
        font, cfont, hfont = _font(TEXT_PT), _font(TEXT_PT - 1), _font(TEXT_PT - 4)
        fm = QFontMetrics(font)
        br = fm.boundingRect(0, 0, self.MAXW - 48, 600, Qt.TextFlag.TextWordWrap, text)
        self._cw = [QFontMetrics(cfont).horizontalAdvance(lab) + 38 for lab, _ in self.chips]
        chips_w = sum(self._cw) + 10 * max(0, len(self._cw) - 1)
        hint_w = QFontMetrics(hfont).horizontalAdvance(hint) if hint else 0
        self._text_h = br.height()
        self._box_w = max(br.width(), chips_w, hint_w) + 48
        self._chh, self._hh = round(36 * SCALE), round(22 * SCALE)     # a button's height, the hint's
        self._box_h = self._text_h + 30 + (self._chh + 10 if self.chips else 0) + (self._hh if hint else 0)
        m = self.M
        self.setFixedSize(int(self._box_w) + 2 * m, int(self._box_h) + self.TAIL + 2 * m)
        # below its subject when there is room, otherwise above; the pane never leaves the screen it belongs to
        tl, br2 = to_logical(anchor_px[0], anchor_px[1]), to_logical(anchor_px[2], anchor_px[3])
        ax = (tl.x() + br2.x()) / 2
        scr = QGuiApplication.screenAt(QPoint(int(ax), int((tl.y() + br2.y()) / 2))) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        self._below = br2.y() + 6 + self.TAIL + self._box_h + 8 <= g.y() + g.height()
        x = min(max(ax - self.width() / 2, g.x() + 6 - m), g.x() + g.width() - self.width() - 6 + m)
        y = br2.y() + 6 - m if self._below else tl.y() - 6 - self.TAIL - self._box_h - m
        y = min(max(y, g.y() + 4 - m), g.y() + g.height() - self.height() - 4 + m)
        self._tail_x = min(max(ax - x, m + 34), self.width() - m - 34)
        self.move(int(x), int(y))
        top = m + (self.TAIL if self._below else 0)
        self._box = QRectF(m, top, self._box_w, self._box_h)
        self._tip = QPointF(self._tail_x, m + 2 if self._below else self._box.bottom() + self.TAIL - 2)
        root = QPointF(self._tail_x, self._box.top() + 9 if self._below else self._box.bottom() - 9)
        self.pane = Pane(tint=TINT_RED if kind == "error" else None, k=11.0)
        self.pane.set(Blob(self._box.x(), self._box.y(), self._box_w, self._box_h, self.RADIUS),
                      Drop(root.x(), root.y(), self._tip.x(), self._tip.y(), 11.0, 2.6))
        self._born = time.monotonic()
        self._going = 0.0               # when it started to leave; 0 while it stays
        self._n = 0
        glass.hide_from_captures(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._born = time.monotonic()
        self.pane.refresh(self)

    def settle(self) -> None:
        self._born = time.monotonic() - 10
        self.pane.refresh(self)

    def dismiss(self) -> None:
        """Leave the way it came, then close."""
        if not self._going:
            self._going = time.monotonic()

    def _tick(self) -> None:
        now = time.monotonic()
        if self._hover and self._until != float("inf"):
            self._until = max(self._until, now + 1.2)      # being read: stay
        if now > self._until:
            self.dismiss()
        if self._going and now - self._going > 0.16:
            self._timer.stop()
            self.close()
            return
        self._n += 1
        arriving = now - self._born < 0.4
        if (self._n % 2 == 0 and self.pane.refresh(self)) or arriving or self._going:
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # it grows out of the point it is about, and goes back into it
        now = time.monotonic()
        a = min(1.0, (now - self._born) / 0.28)
        s = 0.80 + 0.20 * (1 + 2.2 * (a - 1) ** 3 + 1.2 * (a - 1) ** 2)     # past full size for a moment, then settles
        op = min(1.0, a * 2.2)
        if self._going:
            b = min(1.0, (now - self._going) / 0.16)
            s, op = 1 - 0.14 * b, 1 - b
        if abs(s - 1.0) > 1e-3:
            p.translate(self._tip)
            p.scale(s, s)
            p.translate(-self._tip)
        p.setOpacity(op)
        self.pane.paint(p)
        box, pane = self._box, self.pane
        p.setFont(_font(TEXT_PT))
        p.setPen(pane.ink)
        p.drawText(QRectF(box.left() + 24, box.top() + 15, box.width() - 48, self._text_h),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.text)
        y = box.top() + 15 + self._text_h + 12
        self._chip_rects = []
        if self.chips:
            x = box.left() + 24
            cfont = _font(TEXT_PT - 1)
            for i, ((lab, what), w) in enumerate(zip(self.chips, self._cw)):
                c = QRectF(x, y, w, self._chh)
                glass.button(p, c, lab, cfont, pane, primary=i == 0)
                self._chip_rects.append((c, what))
                x += w + 10
            y += self._chh + 8
        if self.hint:
            p.setFont(_font(TEXT_PT - 4))
            p.setPen(pane.soft(0.78))
            p.drawText(QRectF(box.left() + 24, y - 2, box.width() - 48, self._hh - 2), Qt.AlignmentFlag.AlignVCenter, self.hint)
        p.end()

    def enterEvent(self, _e) -> None:
        self._hover = True

    def leaveEvent(self, _e) -> None:
        self._hover = False

    def mouseReleaseEvent(self, e) -> None:
        pos = e.position()
        for c, what in self._chip_rects:
            if c.adjusted(-3, -3, 3, 3).contains(pos):
                self.chip_clicked.emit(what)
                return
        if not self.chips:
            self.dismiss()                 # read it: a click puts it away


class InputBar(QWidget):
    """Typed requests. Unlike the panel this window takes keyboard focus while it is open."""
    submitted = Signal(str)
    closed = Signal()
    W, H = 460, 50
    M = 30                              # room around the glass for its shadow

    def __init__(self) -> None:
        super().__init__(None, _overlay_flags(accept_focus=True))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.W + 2 * self.M, self.H + 2 * self.M)
        self.pane = Pane()
        self.pane.set(Blob(self.M, self.M, self.W, self.H))
        self._dark: bool | None = None
        self._scale = 0.0
        self.edit = QLineEdit(self)
        self.edit.setGeometry(self.M + 22, self.M + 6, self.W - 44, self.H - 12)
        self.edit.setPlaceholderText("打字告诉它，回车发送")
        self.edit.setFrame(False)
        self.edit.returnPressed.connect(self._send)
        self._ink()
        glass.hide_from_captures(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def _ink(self) -> None:
        dark = self.pane.dark >= 0.5
        if dark != self._dark or self._scale != SCALE:
            self._dark, self._scale = dark, SCALE
            self.edit.setStyleSheet(
                f"QLineEdit{{background:transparent;color:{'#FFFFFF' if dark else '#15161B'};font:{LINE_PT * SCALE * POINTS:.1f}pt '{TEXT_FONT}';"
                f"placeholder-text-color:{'rgba(255,255,255,170)' if dark else 'rgba(21,22,27,150)'};"
                f"selection-background-color:{'#2F6FD0' if dark else '#9CCBFF'};}}")

    def _tick(self) -> None:
        if self.pane.refresh(self):
            self._ink()
            self.update()

    def _send(self) -> None:
        text = self.edit.text().strip()
        self.edit.clear()
        if text:
            self.submitted.emit(text)

    def open_under(self, panel: Panel) -> None:
        self.move(int(panel.x() + (panel.W - self.W) / 2 - self.M), int(panel.y() + panel.ORB_Y + panel.ORB_R + 42 - self.M))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self._tick()
        self._timer.start(66)

    def hideEvent(self, e) -> None:
        self._timer.stop()
        super().hideEvent(e)

    def settle(self) -> None:
        self.pane.refresh(self)
        self._ink()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
            self.closed.emit()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.pane.paint(p)
        p.end()
