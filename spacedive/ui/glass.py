"""Liquid glass: the material every piece of the overlay is made of.

A pane shows what is behind it on the screen, bent the way a thick piece of glass bends it: nearly
straight through in the middle, pulled inwards along the rim, with a thin bright edge where the
light catches it. It takes the colour of what is under it, turns dark over dark content and light
over light content, and two shapes that come close run together like drops.

How it sees behind itself: the overlay's windows are marked "leave me out of screen copies"
(SetWindowDisplayAffinity). A copy of the screen taken while the overlay is showing is then the
desktop as it would be without the overlay. The price: screenshots and other programs' recordings
do not show the overlay either. The app's own recorder (see app.py, --record) puts it back in.
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes
from dataclasses import astuple, dataclass

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPen

user32 = ctypes.WinDLL("user32")
gdi32 = ctypes.WinDLL("gdi32")
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.BitBlt.restype = wintypes.BOOL
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]


class _Grabber:
    """Copies a piece of the screen into memory. One bitmap per size is kept and reused."""

    def __init__(self) -> None:
        self.screen = user32.GetDC(None)
        self.mem = gdi32.CreateCompatibleDC(self.screen)
        self._bmps: dict[tuple[int, int], tuple[int, np.ndarray]] = {}

    def _bitmap(self, w: int, h: int) -> tuple[int, np.ndarray]:
        hit = self._bmps.get((w, h))
        if hit:
            return hit
        if len(self._bmps) > 24:                       # sizes come and go while a pane changes width
            for bmp, _ in self._bmps.values():
                gdi32.DeleteObject(bmp)
            self._bmps.clear()
        head = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(self.screen, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits.value:
            raise OSError("CreateDIBSection failed")
        view = np.ctypeslib.as_array((ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)).reshape(h, w, 4)
        self._bmps[(w, h)] = (bmp, view)
        return bmp, view

    def grab(self, x: int, y: int, w: int, h: int, layered: bool = False) -> np.ndarray:
        bmp, view = self._bitmap(w, h)
        old = gdi32.SelectObject(self.mem, bmp)
        ok = gdi32.BitBlt(self.mem, 0, 0, w, h, self.screen, x, y, SRCCOPY | (CAPTUREBLT if layered else 0))
        gdi32.SelectObject(self.mem, old)
        if not ok:
            raise OSError("BitBlt failed")
        return view.copy()


_grabber: _Grabber | None = None
SOURCE = None        # tests put a function here: (x, y, w, h) -> BGRA pixels, instead of the real screen


def grab(x: int, y: int, w: int, h: int, layered: bool = False) -> np.ndarray:
    """BGRA pixels of a screen rectangle (physical pixels). Windows marked with hide_from_captures
    are not in it."""
    global _grabber
    if SOURCE is not None:
        return SOURCE(x, y, w, h)
    if _grabber is None:
        _grabber = _Grabber()
    return _grabber.grab(int(x), int(y), int(w), int(h), layered)


def window_rect_px(widget) -> tuple[int, int, int, int]:
    """Where a top-level widget is on the screen, in physical pixels."""
    origin = getattr(widget, "_glass_origin", None)          # tests: a place on a picture, no real window
    if origin is not None:
        dpr = widget.devicePixelRatioF()
        return origin[0], origin[1], origin[0] + round(widget.width() * dpr), origin[1] + round(widget.height() * dpr)
    r = wintypes.RECT()
    user32.GetWindowRect(int(widget.winId()), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


# ---------------------------------------------------------------------------------------------
# the material
# ---------------------------------------------------------------------------------------------
PAD = 30            # logical px kept around the shapes: room for the shadow, and for the blur to read from
BEVEL = 15          # logical px: how far in from the rim the glass is still curved
REFRACT = 0.85      # at the very rim, the glass shows what lies this many bevel widths further in
ABERRATION = 0.09   # red and blue bend a little less and a little more than green
BLUR = 4.0          # logical px: how soft things look through the glass
POOL = 2            # the blur is done on a picture this many times smaller
SATURATE = 1.45     # colours seen through the glass are a little richer than behind it
CAPTURABLE = False  # True: the overlay shows up in screenshots, and the glass can no longer see behind itself
MILK, SMOKE = 0.44, 0.58   # how much white light glass carries, how much black dark glass carries
TONE = "auto"       # auto: light over light things, dark over dark things | light | dark
STYLES = {"clear": (2.2, 0.30, 0.42), "standard": (4.0, 0.44, 0.58), "frosted": (9.0, 0.62, 0.72)}   # blur, milk, smoke
_REV = 0            # moves on whenever the look is changed, so that every pane paints itself again


def set_style(style: str | None = None, tone: str | None = None, capturable: bool | None = None) -> None:
    """Change the look of all glass while the app is running."""
    global BLUR, MILK, SMOKE, TONE, CAPTURABLE, _REV
    if style in STYLES:
        BLUR, MILK, SMOKE = STYLES[style]
    if tone in ("auto", "light", "dark"):
        TONE = tone
    if capturable is not None:
        CAPTURABLE = bool(capturable)
    _REV += 1


def hide_from_captures(widget) -> None:
    """Mark a top-level overlay window so that screen copies leave it out. That is what lets a pane
    copy the screen and get what is *behind* it. With CAPTURABLE the mark is taken off again."""
    try:
        user32.SetWindowDisplayAffinity(wintypes.HWND(int(widget.winId())), 0 if CAPTURABLE else 0x11)
    except (OSError, ctypes.ArgumentError):
        pass


@dataclass(frozen=True)
class Blob:
    """A rounded rectangle; without a radius, a capsule."""
    x: float
    y: float
    w: float
    h: float
    r: float = 1e9

    def box(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.x + self.w, self.y + self.h

    def sdf(self, X, Y, s: float):
        hw, hh = self.w * s / 2, self.h * s / 2
        r = min(self.r * s, hw, hh)
        qx = np.abs(X - (self.x * s + hw)) - (hw - r)
        qy = np.abs(Y - (self.y * s + hh)) - (hh - r)
        return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r


@dataclass(frozen=True)
class Drop:
    """A nub that tapers from (x0, y0) to (x1, y1): the way a pane reaches for what it is about."""
    x0: float
    y0: float
    x1: float
    y1: float
    r0: float
    r1: float

    def box(self) -> tuple[float, float, float, float]:
        m = max(self.r0, self.r1)
        return (min(self.x0, self.x1) - m, min(self.y0, self.y1) - m,
                max(self.x0, self.x1) + m, max(self.y0, self.y1) + m)

    def sdf(self, X, Y, s: float):
        ax, ay, bx, by = self.x0 * s, self.y0 * s, self.x1 * s, self.y1 * s
        bax, bay = bx - ax, by - ay
        t = np.clip(((X - ax) * bax + (Y - ay) * bay) / max(bax * bax + bay * bay, 1e-6), 0, 1)
        return np.hypot(X - ax - bax * t, Y - ay - bay * t) - (self.r0 + (self.r1 - self.r0) * t) * s


def _smin(a, b, k: float):
    """The smaller of two distances, rounded where they meet: two shapes that come close run together."""
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def _box_blur(a, r: int):
    for ax in (0, 1):
        pad = [(0, 0)] * a.ndim
        pad[ax] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode="edge"), axis=ax, dtype=np.float32)
        n = a.shape[ax]
        a = (np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=ax) - np.take(c, np.arange(0, n), axis=ax)) / (2 * r + 1)
    return a


class _Form:
    """Everything about a shape that does not depend on what is behind it: where the glass is, how
    much each point of it bends the view, where its edge catches the light, the shadow under it."""

    def __init__(self, prims: tuple, dpr: float, k: float) -> None:
        boxes = [p.box() for p in prims]
        self.ox = math.floor((min(b[0] for b in boxes) - PAD) * dpr)       # canvas origin, device px in the widget
        self.oy = math.floor((min(b[1] for b in boxes) - PAD) * dpr)
        self.cw = math.ceil((max(b[2] for b in boxes) + PAD) * dpr) - self.ox
        self.ch = math.ceil((max(b[3] for b in boxes) + PAD) * dpr) - self.oy
        self.dpr = dpr
        cw, ch = self.cw, self.ch
        X = (np.arange(cw, dtype=np.float32) + 0.5 + self.ox)[None, :]
        Y = (np.arange(ch, dtype=np.float32) + 0.5 + self.oy)[:, None]
        d = None
        for p in prims:
            dp = np.broadcast_to(p.sdf(X, Y, dpr), (ch, cw)).astype(np.float32)
            d = dp if d is None else _smin(d, dp, k * dpr)
        alpha = np.clip(0.5 - d, 0, 1)
        self.idx = np.flatnonzero(alpha > 0)
        iy, ix = np.divmod(self.idx, cw)
        self.alpha = alpha.ravel()[self.idx]
        gy, gx = np.gradient(d)
        gl = np.hypot(gx, gy) + 1e-6
        nx, ny = (gx / gl).ravel()[self.idx], (gy / gl).ravel()[self.idx]       # outward
        depth = np.maximum(-d, 0).ravel()[self.idx]
        inradius = float(depth.max()) if depth.size else 1.0
        bevel = max(2.0, min(inradius, BEVEL * dpr))
        u = 1 - np.clip(depth / bevel, 0, 1)
        sag = 1 - np.sqrt(np.maximum(1 - u * u, 0))             # a quarter-circle edge: steep at the rim, flat inside
        disp = REFRACT * bevel * sag
        # where each point of the glass looks, in the small blurred picture; one set per colour
        self.lw, self.lh = -(-cw // POOL), -(-ch // POOL)
        self.samp = []
        for scale in (1 + ABERRATION, 1.0, 1 - ABERRATION):     # B, G, R
            sx = np.clip((ix + 0.5 - nx * disp * scale) / POOL - 0.5, 0, self.lw - 1.001)
            sy = np.clip((iy + 0.5 - ny * disp * scale) / POOL - 0.5, 0, self.lh - 1.001)
            x0, y0 = np.floor(sx).astype(np.int32), np.floor(sy).astype(np.int32)
            fx, fy = (sx - x0).astype(np.float32), (sy - y0).astype(np.float32)
            i00 = y0 * self.lw + x0
            self.samp.append((i00, i00 + 1, i00 + self.lw, i00 + self.lw + 1,
                              (1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy))
        # light: a crisp bright line on the rim, strongest towards the lamp (up and to the left) and
        # again, weaker, on the far side; a soft glow just inside it
        f = nx * -0.55 + ny * -0.83
        lit, far = np.maximum(f, 0), np.maximum(-f, 0)
        line = np.clip(1 - depth / (1.25 * dpr), 0, 1)
        self.light = (215 * line * (0.30 + 0.70 * lit ** 1.3 + 0.50 * far ** 2.2)
                      + 30 * np.exp(-depth / (4.5 * dpr)) * (0.45 + 0.55 * lit)).astype(np.float32)
        self.rim = line.astype(np.float32)                      # for the hairline that keeps light glass visible on white
        self.shade = (np.exp(-depth / (6.0 * dpr)) * far).astype(np.float32)   # the far inner edge is a touch darker
        # shadow: soft and low, plus a tight one right at the edge
        ds = np.maximum(np.roll(d, int(round(6 * dpr)), axis=0), 0)
        sh = 0.20 * np.exp(-(ds / (11 * dpr)) ** 2) + 0.10 * np.exp(-(np.maximum(d, 0) / (1.8 * dpr)) ** 2)
        sh[d <= -1] = 0
        self.shadow = np.clip(sh * 255, 0, 255).astype(np.uint8)
        # for the capturable mode: which pixels of a screen copy are certainly not our own
        self.ours_low = None
        self._d = d

    def heal(self, raw):
        """A screen copy that has our own pane in it: fill the pane's place from what is around it."""
        if self.ours_low is None:
            far = (self._d > 12 * self.dpr).astype(np.float32)
            padded = np.pad(far, ((0, self.lh * POOL - self.ch), (0, self.lw * POOL - self.cw)), mode="edge")
            self.ours_low = padded.reshape(self.lh, POOL, self.lw, POOL).min(axis=(1, 3)) < 0.5
        low = self._pool(raw)
        known = (~self.ours_low).astype(np.float32)
        img = low * known[..., None]
        for _ in range(60):
            if known.min() > 0:
                break
            num, den = _box_blur(img, 2), _box_blur(known, 2)
            got = (den > 1e-3) & (known == 0)
            img[got] = num[got] / den[got][:, None]
            known[got] = 1
        return img

    def _pool(self, raw):
        a = raw[..., :3].astype(np.float32)
        ph, pw = self.lh * POOL - self.ch, self.lw * POOL - self.cw
        if ph or pw:
            a = np.pad(a, ((0, ph), (0, pw), (0, 0)), mode="edge")
        return a.reshape(self.lh, POOL, self.lw, POOL, 3).mean(axis=(1, 3))

    def render(self, raw, tint, dark: float, healed: bool = False):
        """BGRA screen pixels behind the canvas -> (premultiplied BGRA picture of the pane, how bright
        the things behind it are, 0..1)."""
        low = raw if healed else self._pool(raw)
        sigma = BLUR * self.dpr / POOL
        r = max(1, int(round((math.sqrt(4 * sigma * sigma + 1) - 1) / 2)))
        for _ in range(3):
            low = _box_blur(low, r)
        flat = low.reshape(-1, 3)
        n = self.idx.size
        c = np.empty((n, 3), np.float32)
        for ch, (i00, i01, i10, i11, w00, w01, w10, w11) in enumerate(self.samp):
            col = flat[:, ch]
            c[:, ch] = w00 * col[i00] + w01 * col[i01] + w10 * col[i10] + w11 * col[i11]
        lum = c @ np.array([0.114, 0.587, 0.299], np.float32)
        behind = float(lum.mean()) / 255 if n else 1.0
        c = lum[:, None] + (c - lum[:, None]) * SATURATE
        if tint is not None:                                     # coloured glass: the colour, with the world showing through
            t = np.array(tint[::-1], np.float32)
            c = c * 0.27 + t * 0.73
            c += self.light[:, None] * 0.85
            c -= self.shade[:, None] * 26
        else:
            light = c * (1 - MILK) + 255 * MILK                        # over light things: milky, bright
            light -= self.rim[:, None] * 26                      # a hairline, or it would vanish on a white page
            night = c * (1 - SMOKE) + 20 * SMOKE                         # over dark things: smoked
            c = light * (1 - dark) + night * dark
            c += self.light[:, None] * (0.55 + 0.45 * dark)
            c -= self.shade[:, None] * (10 + 12 * dark)
        np.clip(c, 0, 255, out=c)
        out = np.zeros((self.ch * self.cw, 4), np.uint8)
        out[:, 3] = self.shadow.ravel()
        a = self.alpha
        out[self.idx, :3] = (c * a[:, None]).astype(np.uint8)
        out[self.idx, 3] = (255 * a + out[self.idx, 3] * (1 - a)).astype(np.uint8)
        return out.reshape(self.ch, self.cw, 4), behind


def _monitor_rect(x: int, y: int) -> tuple[int, int, int, int]:
    mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.rcMonitor
    return r.left, r.top, r.right, r.bottom


def backdrop(x: int, y: int, w: int, h: int) -> np.ndarray:
    """Screen pixels for a rectangle that may hang over the edge of its monitor: what is off the
    monitor repeats the nearest pixels on it."""
    if SOURCE is not None:
        return SOURCE(x, y, w, h)
    mx0, my0, mx1, my1 = _monitor_rect(x + w // 2, y + h // 2)
    cx0, cy0, cx1, cy1 = max(x, mx0), max(y, my0), min(x + w, mx1), min(y + h, my1)
    if cx1 <= cx0 or cy1 <= cy0:
        return np.full((h, w, 4), 128, np.uint8)
    a = grab(cx0, cy0, cx1 - cx0, cy1 - cy0)
    if (cx0, cy0, cx1, cy1) != (x, y, x + w, y + h):
        a = np.pad(a, ((cy0 - y, y + h - cy1), (cx0 - x, x + w - cx1), (0, 0)), mode="edge")
    return a


class Pane:
    """One piece of glass inside an overlay window. Give it shapes (in the widget's own logical
    coordinates), call refresh() on a timer and paint() from paintEvent."""

    def __init__(self, tint: tuple[int, int, int] | None = None, k: float = 12.0) -> None:
        self.tint = tint             # (r, g, b): coloured glass with white words. None: clear glass, light or dark with what is behind
        self.k = k                   # how readily neighbouring shapes run together, logical px
        self.prims: tuple = ()
        self.dark = 0.0              # 0 light glass .. 1 dark glass
        self._dark_to: float | None = None
        self._forms: dict = {}
        self._form: _Form | None = None
        self._key = None
        self._raw = None
        self._img: QImage | None = None
        self._buf = None

    def set(self, *prims) -> None:
        self.prims = tuple(p for p in prims if p is not None)

    @property
    def ink(self) -> QColor:
        """The colour for words on this pane."""
        if self.tint is not None:
            return QColor(255, 255, 255)
        d = self.dark
        return QColor(int(18 + 237 * d), int(19 + 236 * d), int(24 + 231 * d))

    def soft(self, alpha: float) -> QColor:
        c = self.ink
        c.setAlphaF(alpha)
        return c

    def refresh(self, widget) -> bool:
        """Look behind the pane again. True when its picture changed."""
        if not self.prims:
            had = self._img is not None
            self._img = self._form = self._raw = None
            return had
        dpr = widget.devicePixelRatioF()
        key = (tuple((type(p).__name__,) + tuple(round(v * dpr * 2) for v in astuple(p)) for p in self.prims), dpr, self.tint, _REV)
        form = self._forms.get(key)
        if form is None:
            if len(self._forms) > 12:
                self._forms.clear()
            form = self._forms[key] = _Form(self.prims, dpr, self.k)
        wx, wy, _, _ = window_rect_px(widget)
        raw = backdrop(wx + form.ox, wy + form.oy, form.cw, form.ch)
        settled = self._dark_to is not None and self.dark == self._dark_to
        if (key == self._key and settled and self._raw is not None and raw.shape == self._raw.shape
                and np.array_equal(raw, self._raw)):
            return False
        self._key, self._raw, self._form = key, raw, form
        healed = CAPTURABLE and SOURCE is None
        src = form.heal(raw) if healed else raw
        buf, behind = form.render(src, self.tint, self.dark, healed)
        first = self._dark_to is None
        if TONE != "auto":
            self._dark_to = 1.0 if TONE == "dark" else 0.0
        elif first:
            self._dark_to = 1.0 if behind < 0.47 else 0.0
        elif behind < 0.42:
            self._dark_to = 1.0
        elif behind > 0.52:
            self._dark_to = 0.0
        if self.dark != self._dark_to:
            self.dark = self._dark_to if first or abs(self._dark_to - self.dark) < 0.04 else self.dark + (self._dark_to - self.dark) * 0.3
            if first and self.tint is None:
                buf, _ = form.render(src, self.tint, self.dark, healed)
        self._buf = buf
        img = QImage(buf.data, form.cw, form.ch, form.cw * 4, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        self._img = img
        return True

    def paint(self, p) -> None:
        if self._img is not None and self._form is not None:
            f = self._form
            p.drawImage(QPointF(f.ox / f.dpr, f.oy / f.dpr), self._img)


def button(p, rect, label: str, font, pane: Pane, primary: bool, colour: QColor | None = None) -> None:
    """A button lying on a pane. The main one is coloured glass; the others are a lighter or darker
    patch of the pane they lie on."""
    r = rect.height() / 2
    p.save()
    if primary:
        base = colour or QColor("#1E7BFF")
        g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        g.setColorAt(0.0, base.lighter(118))
        g.setColorAt(1.0, base)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1.0))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(rect, r, r)
        p.setPen(QColor(255, 255, 255))
    else:
        fill = pane.soft(0.10 if pane.tint is None else 0.20)
        p.setPen(QPen(pane.soft(0.16), 1.0))
        p.setBrush(fill)
        p.drawRoundedRect(rect, r, r)
        p.setPen(pane.ink)
    p.setFont(font)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
    p.restore()
