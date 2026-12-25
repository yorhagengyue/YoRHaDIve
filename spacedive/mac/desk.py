"""What the overlay asks of the system itself, on a Mac. See ../desk.py for what each is for.

Qt and the controls count in the same units here, points; only pictures have more pixels on a Retina screen. The glass works in
pixels, so what it is given (`window_rect`, `monitor_rect`, `grab`) is points times the screen's scale.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import time

import numpy as np
import objc
import Quartz
from AppKit import NSAppearance, NSApplication, NSColor, NSCursor, NSRunningApplication, NSWindow
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QEnterEvent, QGuiApplication, QMouseEvent, QPainterPath, QRegion

from .actions import FLAGS, person
from .config import APP

FONT = "Helvetica Neue"
TEXT_FONT = "PingFang SC"
POINTS = 96 / 72                   # a point is a pixel here, on Windows it is one and a third
MONO = "Menlo"
FFMPEG = next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if os.path.exists(p)), "ffmpeg")       # a program that is opened has no PATH of the person's
FILMS = "Movies"
TRAY_OPENS_MENU = True
NO_WINDOW = 0
_ours: dict[int, bool] = {}        # the number of each of our windows -> is it to be left out of copies


def _window(widget):
    view = objc.objc_object(c_void_p=int(widget.winId()))
    return view.window()


def _pixels(image, w: int = 0, h: int = 0) -> np.ndarray:
    """A CGImage as rows of BGRA, drawn at that size if one is given."""
    iw, ih = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
    w, h = w or iw, h or ih
    out = np.zeros((h, w, 4), np.uint8)
    ctx = Quartz.CGBitmapContextCreate(out, w, h, 8, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaNoneSkipFirst | Quartz.kCGBitmapByteOrder32Little)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationLow if (w, h) != (iw, ih) else Quartz.kCGInterpolationNone)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), image)
    return out


def _behind(rect):
    """The screen in there without our own windows: what lies below the lowest of them."""
    shown = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) if _ours else ()
    lowest = next((w["kCGWindowNumber"] for w in reversed(shown or ()) if _ours.get(w["kCGWindowNumber"])), 0)
    how = Quartz.kCGWindowListOptionOnScreenBelowWindow if lowest else Quartz.kCGWindowListOptionOnScreenOnly
    return Quartz.CGWindowListCreateImage(rect, how, lowest or Quartz.kCGNullWindowID, Quartz.kCGWindowImageBestResolution)


def _scale(x: float, y: float) -> float:
    for s in QGuiApplication.screens():
        g, k = s.geometry(), s.devicePixelRatio()
        if g.x() * k <= x < (g.x() + g.width()) * k and g.y() * k <= y < (g.y() + g.height()) * k:
            return k
    return QGuiApplication.primaryScreen().devicePixelRatio()


def grab(x: int, y: int, w: int, h: int, layered: bool = False) -> np.ndarray:
    k = _scale(x + w / 2, y + h / 2)
    with objc.autorelease_pool():
        image = _behind(Quartz.CGRectMake(x / k, y / k, w / k, h / k))
        if image is None:
            raise OSError("the screen cannot be copied (is screen recording allowed?)")
        return _pixels(image, w, h)


def window_rect(widget) -> tuple[int, int, int, int]:
    k = widget.devicePixelRatioF()
    x, y = round(widget.x() * k), round(widget.y() * k)
    return x, y, x + round(widget.width() * k), y + round(widget.height() * k)


def monitor_rect(x: int, y: int) -> tuple[int, int, int, int]:
    best = QGuiApplication.primaryScreen()
    for s in QGuiApplication.screens():
        g, k = s.geometry(), s.devicePixelRatio()
        if g.x() * k <= x < (g.x() + g.width()) * k and g.y() * k <= y < (g.y() + g.height()) * k:
            best = s
    g, k = best.geometry(), best.devicePixelRatio()
    return round(g.x() * k), round(g.y() * k), round((g.x() + g.width()) * k), round((g.y() + g.height()) * k)


def leave_out(widget, out: bool) -> None:
    if QGuiApplication.platformName() != "cocoa":
        return
    widget.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)      # else it goes when another program is used
    win = _window(widget)
    if win is None:
        return
    win.setSharingType_(0 if out else 1)
    if widget.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus:
        _aside(widget, win)
    elif widget.windowHandle() and not hasattr(widget, "_taking"):
        widget._taking = _Taking(widget)
    win.setHasShadow_(False)                       # the glass draws its own
    if widget.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):          # what points at things, also at those in the Dock
        win.setLevel_(max(win.level(), Quartz.CGWindowLevelForKey(Quartz.kCGDockWindowLevelKey) + 1))
    win.setCollectionBehavior_(1 | 1 << 4 | 1 << 8)          # on every desktop, not moved by Mission Control, over full screens
    _ours[win.windowNumber()] = out


def _aside(widget, win) -> None:
    """A click on it leaves the program in front that is being used, and is told what it would be told in front."""
    win.setStyleMask_(win.styleMask() | 1 << 7)    # a panel that does not activate its program
    if win.respondsToSelector_("_setPreventsActivation:"):
        win._setPreventsActivation_(True)          # the mask alone is only read when the window is made
    widget.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
    if not hasattr(widget, "_over") and not widget.windowFlags() & Qt.WindowType.WindowTransparentForInput:
        widget._over = _Over(widget)
        if hasattr(widget, "_way"):
            widget._cut = _Cut(widget)
        elif hasattr(widget, "inner_w"):
            _hollow(widget)


def _hollow(w) -> None:
    """A ring around something they are to press: what it goes around is not the ring's, and neither is what lies beside its few words. (See _Cut.)"""
    ring = QRectF(0, w.LABEL_H, w.inner_w + 2 * w.PAD, w.inner_h + 2 * w.PAD)
    left = QRegion(ring.toAlignedRect()) - _rounded(ring.adjusted(5, 5, -5, -5), 7)
    left += QRegion(w._close_rect().toAlignedRect().adjusted(-1, -1, 1, 1))
    if w.text:
        left += QRegion(23, 2, w.label_w + 2, 24)
    w.setMask(left)


def _rounded(r: QRectF, by: float) -> QRegion:
    path = QPainterPath()
    path.addRoundedRect(r, by, by)
    return QRegion(path.toFillPolygon().toPolygon())


class _Cut(QObject):
    """The orb's window is much larger than what is painted in it, and here it takes every click in its rectangle, where nothing is painted too: Qt says of each
    window that it does not ignore the mouse, and from then on the system no longer looks whether there is anything. What was cut off is not the window's any more."""

    def __init__(self, widget) -> None:
        super().__init__(widget)
        self.now = QRegion()
        widget.installEventFilter(self)
        self.cut()

    def eventFilter(self, on, e) -> bool:
        if on is self.parent() and e.type() in (QEvent.Type.UpdateRequest, QEvent.Type.Show):
            self.cut()
        return False

    def cut(self) -> None:
        w, r = self.parent(), 36                   # (the orb breathes, and glows a little)
        left = QRegion(w.width() // 2 - r, w.ORB_Y - r, 2 * r, 2 * r, QRegion.RegionType.Ellipse)
        if w.hover:                                # the two buttons and the way to them
            for part in w._way().toSubpathPolygons():
                left += QRegion(part.toPolygon())
        for b in w.pane.prims:                     # the glass with its shadow, which falls downwards, to whole fours: it moves
            x, y = int((b.x - 22) // 4) * 4, int((b.y - 16) // 4) * 4
            left += QRegion(x, y, -int(-(b.x + b.w + 22) // 4) * 4 - x, -int(-(b.y + b.h + 28) // 4) * 4 - y)
        left &= w.rect()
        if left != self.now:
            self.now = left
            w.setMask(left)


class _Taking(QObject):
    """A click into a window that is typed in brings the keyboard. The system does not do that for a panel of a program that is not in front, and Qt's own
    activateWindow does not either."""

    def __init__(self, widget) -> None:
        super().__init__(widget)
        widget.windowHandle().installEventFilter(self)

    def eventFilter(self, _on, e) -> bool:
        if e.type() == QEvent.Type.MouseButtonPress and QGuiApplication.focusWindow() is None:
            QTimer.singleShot(0, self.take)
        return False

    def take(self) -> None:
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        _window(self.parent()).makeKeyAndOrderFront_(None)


class _Over(QObject):
    """Is the pointer on it? While another program is in front nobody tells a window of ours that."""

    def __init__(self, widget) -> None:
        super().__init__(widget)
        self.at = None                             # where on the widget it was last; None: not on it
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.look)
        self.timer.start(60)

    def look(self) -> None:
        w, at = self.parent(), QCursor.pos()
        if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton or not w.isVisible() and self.at is None:
            return
        on = w.isVisible() and w.geometry().contains(at)
        if on:                                     # where it is painted, not in all of its rectangle
            p = Quartz.CGEventGetUnflippedLocation(Quartz.CGEventCreate(None))
            on = NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_(p, 0) == _window(w).windowNumber()
        if not on:
            if self.at is not None or w.underMouse():         # (Qt counts all of the rectangle while we are in front, also what was cut off)
                self.at = None
                QCoreApplication.sendEvent(w, QEvent(QEvent.Type.Leave))
            return
        here, there = QPointF(w.mapFromGlobal(at)), QPointF(at)
        if self.at is None:
            QCoreApplication.sendEvent(w, QEnterEvent(here, here, there))
        if self.at != here:
            self.at = here
            QCoreApplication.sendEvent(w, QMouseEvent(QEvent.Type.MouseMove, here, there, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def _give_back() -> None:
    """Our bar has gone and took the keyboard with it: the program that is seen in front gets it, as on Windows."""
    app = NSApplication.sharedApplication()
    if not app.isActive() or any(w.isVisible() and not w.flags() & Qt.WindowType.WindowDoesNotAcceptFocus for w in QGuiApplication.topLevelWindows()):
        return
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or ():
        if w["kCGWindowLayer"] == 0 and w.get("kCGWindowAlpha", 1) > 0 and w["kCGWindowOwnerPID"] != os.getpid():
            other = NSRunningApplication.runningApplicationWithProcessIdentifier_(w["kCGWindowOwnerPID"])
            break
    else:
        other = next(iter(NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.finder")), None)
    if other is not None:
        other.activateWithOptions_(0)


def per_point(screen) -> float:
    return 1.0


def screen_size() -> tuple[int, int]:
    s = QGuiApplication.primaryScreen()
    return round(s.geometry().width() * s.devicePixelRatio()), round(s.geometry().height() * s.devicePixelRatio())


class Screen:
    """Copies the primary screen, made smaller, into `frame` again and again."""

    def __init__(self, sw: int, sh: int, ow: int, oh: int) -> None:
        self.ow, self.oh = ow, oh
        self.bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        self.k = ow / self.bounds.size.width
        self.frame = np.zeros((oh, ow, 4), np.uint8)

    def copy(self) -> None:
        with objc.autorelease_pool():
            image = _behind(self.bounds)
            if image is not None:
                self.frame[:] = _pixels(image, self.ow, self.oh)

    def pointer(self) -> None:
        with objc.autorelease_pool():
            at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            arrow = NSCursor.arrowCursor()
            shape, hot = arrow.image(), arrow.hotSpot()
            cg = shape.CGImageForProposedRect_context_hints_(None, None, None)
            if isinstance(cg, tuple):
                cg = cg[0]
            w, h = max(8, round(shape.size().width * self.k)), max(8, round(shape.size().height * self.k))
            pic = np.zeros((h, w, 4), np.uint8)
            ctx = Quartz.CGBitmapContextCreate(pic, w, h, 8, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little)
            Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg)
        x, y = round((at.x - hot.x) * self.k), round((at.y - hot.y) * self.k)
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, self.ow), min(y + h, self.oh)
        if x1 > x0 and y1 > y0:
            src, dst = pic[y0 - y:y1 - y, x0 - x:x1 - x], self.frame[y0:y1, x0:x1, :3]
            dst[:] = np.minimum(src[..., :3].astype(np.uint16) + dst.astype(np.uint16) * (255 - src[..., 3:4].astype(np.uint16)) // 255, 255)

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------- keys and the pointer
_carbon = ctypes.CDLL(ctypes.util.find_library("Carbon"))


class _ID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _Kind(ctypes.Structure):
    _fields_ = [("cls", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
_carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, _HANDLER, ctypes.c_ulong, ctypes.POINTER(_Kind), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_carbon.RemoveEventHandler.argtypes = [ctypes.c_void_p]
_carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _ID, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
_carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
_carbon.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
_MODS = {55: 0x100, 56: 0x200, 58: 0x800, 59: 0x1000}
_code = lambda s: int.from_bytes(s.encode(), "big")  # noqa: E731


class Hotkeys:
    """Keys that reach us whatever program is in front, and that program not. Nothing has to be allowed for this."""

    def __init__(self, qt, on_hotkey) -> None:
        self.refs: dict[int, ctypes.c_void_p] = {}
        self.keys: dict[int, int] = {}
        self.whole: dict[int, tuple[int, int]] = {}          # the same, with what is held
        if hasattr(qt, "focusWindowChanged"):
            qt.focusWindowChanged.connect(lambda window: setattr(person, "in_bar", window is not None))
            qt.focusWindowChanged.connect(lambda window: window or QTimer.singleShot(30, _give_back))

        def heard(_next, event, _data):
            which = _ID()
            if _carbon.GetEventParameter(event, _code("----"), _code("hkid"), None, ctypes.sizeof(which), None, ctypes.byref(which)) == 0:
                person.pardon(self.keys.get(int(which.id)))
                on_hotkey(int(which.id))
            return 0

        self._call = _HANDLER(heard)               # has to be kept, or it is gone when a key comes
        self._handler = ctypes.c_void_p()
        _carbon.InstallEventHandler(_carbon.GetApplicationEventTarget(), self._call, 1, ctypes.byref(_Kind(_code("keyb"), 5)), None, ctypes.byref(self._handler))

    def put_on(self, ident: int, codes: list[int]) -> bool:
        mods, key = 0, None
        for c in codes:
            if c in _MODS:
                mods |= _MODS[c]
            else:
                key = c
        if key is None or key > 0xFFFF:
            return False
        ref = ctypes.c_void_p()
        if _carbon.RegisterEventHotKey(key, mods, _ID(_code("spcd"), ident), _carbon.GetApplicationEventTarget(), 0, ctypes.byref(ref)):
            return False
        self.refs[ident], self.keys[ident] = ref, key
        self.whole[ident] = key, sum({FLAGS[c] for c in codes if c in _MODS})
        person.our_keys.add(self.whole[ident])
        if not mods:
            person.taken.add(key)
        return True

    def take_off(self, ident: int) -> None:
        ref = self.refs.pop(ident, None)
        if ref is not None:
            _carbon.UnregisterEventHotKey(ref)
            person.our_keys.discard(self.whole.get(ident))
            person.taken.discard(self.keys.get(ident))

    def close(self) -> None:
        for ident in list(self.refs):
            self.take_off(ident)
        _carbon.RemoveEventHandler(self._handler)


class Escapes:
    """Every press of Escape once. Whoever listens hears each of them, also those that were over before we looked; but where a password is typed the system
    keeps the keys from who listens, and only the state of the key is left. So both count, and one press that was heard and seen counts once: a task that
    was stopped by a single Escape would be worse than one that takes a third."""
    NEAR, WAIT = 0.03, 0.15                        # how far two clocks may be apart; how long a press that was seen has to be heard

    def __init__(self) -> None:
        self.told, self.owed = False, 0
        self.known: list[float] = []               # presses that were heard, and our own
        self.seen: list[list] = []                 # [not before, not after, was it counted?]

    def look(self, now: float) -> bool:
        """Is it down? Each press is told once, with an "up" after it."""
        while person.our_escapes:
            self.known.append(person.our_escapes.popleft())
        while person.escapes:
            at = person.escapes.popleft()
            late = next((s for s in self.seen if s[2] and self._same(at, s)), None)
            if late:
                self.seen.remove(late)             # heard only after it had been counted
            else:
                self.known.append(at)
                self.owed += 1
        while person.seen_escapes:
            self.seen.append([*person.seen_escapes.popleft(), False])
        for s in [s for s in self.seen if not s[2]]:
            if any(self._same(at, s) for at in self.known):
                self.seen.remove(s)
            elif now - s[1] >= (self.WAIT if person.works else 0):
                s[2] = True
                self.owed += 1
        self.known, self.seen = [at for at in self.known if now - at < 5], [s for s in self.seen if now - s[1] < 5]
        self.told = not self.told and self.owed > 0
        self.owed -= self.told
        return self.told

    def _same(self, at: float, seen: list) -> bool:
        return seen[0] - self.NEAR <= at <= seen[1] + self.NEAR


_escapes = Escapes()


def esc_down() -> bool:
    person.glance()
    return _escapes.look(time.monotonic())


def nudge(dx: int, dy: int) -> None:
    at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    Quartz.CGWarpMouseCursorPosition((at.x + dx, at.y + dy))


def title_bar(widget, colour: str) -> None:
    """The window goes on in its title bar: a white one over a dark window looks like two that lie on each other."""
    win = _window(widget) if QGuiApplication.platformName() == "cocoa" else None
    if win is not None:
        c = QColor(colour)
        win.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua" if c.lightnessF() < 0.5 else "NSAppearanceNameAqua"))
        win.setTitlebarAppearsTransparent_(True)
        win.setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(c.redF(), c.greenF(), c.blueF(), 1))


def on_desktop(widget) -> None:
    """Just above the icons of the desktop and under every window, on every desktop, and there also when the windows are moved aside."""
    if QGuiApplication.platformName() != "cocoa":
        return
    widget.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
    win = _window(widget)
    if win is not None:
        widget.setMask(_rounded(QRectF(1, 3, widget.width() - 2, widget.height() - 3), 33))          # (see _Cut: beside its round ends lie the icons)
        win.setHidesOnDeactivate_(False)
        win.setLevel_(Quartz.CGWindowLevelForKey(Quartz.kCGDesktopIconWindowLevelKey) + 1)
        win.setHasShadow_(False)
        if APP and not hasattr(widget, "_here"):   # the program was thrown away: a switch for nothing does not stay behind
            widget._here = QTimer(widget)
            widget._here.timeout.connect(lambda: APP.exists() or QCoreApplication.quit())
            widget._here.start(5000)
        win.setCollectionBehavior_(1 | 1 << 4 | 1 << 6)          # on every desktop, stays where it is, not one of those that Command+` goes through


def opened_again(qt, show) -> None:
    """Opening a program that runs only tells it so: it becomes the active one."""
    qt.applicationStateChanged.connect(lambda state: show() if state == Qt.ApplicationState.ApplicationActive else None)


def ears(tray, muted: bool) -> None:
    """The icon in the menu bar while it was told not to listen: pale, with a line through it, and its menu says so. Who has chosen the keyboard has no ears to close."""
    from PySide6.QtGui import QIcon, QPainter, QPen

    from .ui.widgets import orb_pixmap, paint_orb
    picture = orb_pixmap(64)
    if muted:
        picture.fill(Qt.GlobalColor.transparent)
        p = QPainter(picture)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(0.45)
        paint_orb(p, 32, 32, 29)
        p.setOpacity(1.0)
        for colour, width in (("#FFFFFF", 11), ("#D9304F", 6)):
            p.setPen(QPen(QColor(colour), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(12, 52, 52, 12)
        p.end()
    tray.setIcon(QIcon(picture))
    tray.setToolTip(tray.toolTip().removesuffix(_NOT_HEARING) + (_NOT_HEARING if muted else ""))
    for act in tray.contextMenu().actions() if tray.contextMenu() else ():
        if act.text().removesuffix(_NOT_HEARING) == "启用麦克风":
            act.setText("启用麦克风" + (_NOT_HEARING if muted else ""))


_NOT_HEARING = " · 静音中，没在听"


def microphone(go, refused) -> None:
    """Without leave the system gives silence, and no error. So it is asked first, and nothing is opened before there is an answer."""
    from . import permissions as leave
    state = leave.microphone()
    if state == 0:
        leave._ask_for_microphone()
        QTimer.singleShot(400, lambda: microphone(go, refused))
    elif state == 3:
        go()
    else:
        refused()


def _login_item():
    """The desktop switch, a program of its own inside of ours, as the system keeps it: taken off the list with us, and seen in its settings."""
    if not hasattr(_login_item, "cls"):
        objc.loadBundle("ServiceManagement", {}, "/System/Library/Frameworks/ServiceManagement.framework")
        for name in (b"registerAndReturnError:", b"unregisterAndReturnError:"):
            objc.registerMetaDataForSelector(b"SMAppService", name, {"arguments": {2: {"type_modifier": b"o"}}})
        _login_item.cls = objc.lookUpClass("SMAppService")
    return _login_item.cls.loginItemServiceWithIdentifier_("dev.spacedive.mac.widget")


def at_login(menu) -> None:
    """Off until somebody ticks it. The tick is what the system says, for it can be changed in its settings as well."""
    act = menu.addAction("登录时显示桌面开关")
    act.setCheckable(True)

    def look() -> None:
        act.setChecked(_login_item().status() == 1)

    def put(on: bool) -> None:
        item = _login_item()
        (item.registerAndReturnError_ if on else item.unregisterAndReturnError_)(None)
        QTimer.singleShot(1500, lambda: settled(on))           # (its list is given a moment)

    def settled(on: bool) -> None:
        look()
        if on and _login_item().status() == 2:                 # it was switched off in the settings once: only there it can be allowed again
            _login_item.cls.openSystemSettingsLoginItems()

    act.triggered.connect(put)
    menu.aboutToShow.connect(look)
    look()


def permissions(cfg) -> bool:
    from .permissions import ask
    return ask(cfg)


def ready() -> None:
    """No icon in the Dock and no menu bar of its own: it is there beside the program that is being used."""
    if QGuiApplication.platformName() == "cocoa":
        NSApplication.sharedApplication().setActivationPolicy_(1)
