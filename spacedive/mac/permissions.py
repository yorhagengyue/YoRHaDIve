"""What has to be allowed on a Mac, one after the other, in the window of the first start (see onboarding.py, whose looks it has).

Only the person can allow these things, in the system's own windows. This one says what each is for, opens the right page of the
settings and goes on by itself as soon as it is allowed. It is there again at the next start as long as something is missing, and
whatever is put off is asked about where it is needed (system.not_allowed).
"""
from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable

import objc
import Quartz
from PySide6.QtCore import QEventLoop, QTimer

from . import perception as P
from . import private, system
from .instance import ControlServer
from .onboarding import Welcome

_PAGE = "x-apple.systempreferences:com.apple.preference.security?Privacy_{}"


# ---------------------------------------------------------------------------- the microphone
def _capture():
    if not hasattr(_capture, "cls"):
        objc.loadBundle("AVFoundation", {}, "/System/Library/Frameworks/AVFoundation.framework")
        objc.registerMetaDataForSelector(b"AVCaptureDevice", b"requestAccessForMediaType:completionHandler:", {"arguments": {3: {"callable": {
            "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}})
        _capture.cls = objc.lookUpClass("AVCaptureDevice")
    return _capture.cls


def microphone() -> int:
    """0 nobody was asked yet, 1 it may not be allowed here, 2 refused, 3 allowed."""
    return int(_capture().authorizationStatusForMediaType_("soun"))


_waiting: list = []                                # the question is on the screen already


def _ask_for_microphone() -> bool:
    if microphone() != 0:
        return False
    if _capture() in _waiting:
        return True
    _waiting.append(_capture())
    _capture().requestAccessForMediaType_completionHandler_("soun", lambda yes: _waiting.clear())
    return True


# ---------------------------------------------------------------------------- the others
def _ask_for_access() -> bool:
    P.AX.AXIsProcessTrustedWithOptions({P.AX.kAXTrustedCheckOptionPrompt: True})       # puts us into the list, and says so in a window with a button to it
    return False


def _ask_for_the_screen() -> bool:
    Quartz.CGRequestScreenCaptureAccess()
    return False


def _ask_for_the_finder() -> bool:
    threading.Thread(target=private._may_ask, args=(True,), daemon=True, name="may-ask").start()
    return True


@dataclass(frozen=True)
class Need:
    page: str                                      # of the settings
    title: str
    body: str
    note: str
    has: Callable[[], bool]
    ask: Callable[[], bool]                        # brings up the system's question; True when that is all it takes


ACCESS = Need("Accessibility", "允许操作窗口", "打开「辅助功能」权限，spacedive 才看得到窗口里的按钮，才能替你点击和打字。",
              "在系统设置的列表里找到 spacedive，打开它右边的开关。打开后这里会自动继续。", private.trusted, _ask_for_access)
SCREEN = Need("ScreenCapture", "允许看屏幕", "打开「录屏与系统录音」权限，它才能看图回答问题，面板才能透出后面的画面。",
              "在列表里打开 spacedive。系统要是让你「退出并重新打开」，点它，会回到这里接着来。", lambda: bool(Quartz.CGPreflightScreenCaptureAccess()), _ask_for_the_screen)
FINDER = Need("Automation", "允许问访达", "让它问访达现在打开的是哪个文件夹、选中了哪些文件，好把事情做在对的地方。",
              "点「允许」后系统会问一次，再点一次允许就行。", private._may_ask, _ask_for_the_finder)
EARS = Need("Microphone", "允许用麦克风", "打开「麦克风」权限，它才听得到你说话。声音只在这台电脑上识别，不上传。",
            "点「允许」后系统会问一次，再点一次允许就行。", lambda: microphone() == 3, _ask_for_microphone)


def missing(cfg) -> list[Need]:
    return [n for n in (ACCESS, SCREEN, FINDER, *(() if cfg.keyboard_only else (EARS,))) if not n.has()]


class Permissions(Welcome):
    """The same window, with a page for each."""

    def __init__(self, cfg, needs: list[Need], open_page=lambda page: subprocess.Popen(["/usr/bin/open", _PAGE.format(page)])) -> None:
        super().__init__(cfg, None)
        self.needs, self.open_page = list(needs), open_page
        self.asked = 0.0
        self.badge.hide()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self._look)
        self.poll.start(700)
        self._next()

    def _next(self) -> None:
        if not self.needs:
            self.poll.stop()
            self.accept()
            return
        n, self.asked = self.needs[0], 0.0
        self._display("permission", n.title, n.body, "稍后再说", "允许" if n in (FINDER, EARS) else "打开系统设置", n.note)

    def _primary(self) -> None:
        n = self.needs[0]
        if self.asked and time.monotonic() - self.asked < 1:
            return
        again, self.asked = bool(self.asked), time.monotonic()
        if again or not n.ask():                   # the system asks once; whoever has said no then finds it in the settings
            self.open_page(n.page)
            self.primary.setText("打开系统设置")

    def _secondary(self) -> None:
        self.needs.pop(0)
        self._next()

    def _look(self) -> None:
        if self.needs and self.needs[0].has():
            self.needs.pop(0)
            self._next()
            self.raise_()
            self.activateWindow()


def ask(cfg) -> bool:
    """False when it was told to end while the window was there. Closing the window puts off all that is left."""
    needs = missing(cfg)
    if not needs:
        return True
    dialog = Permissions(cfg, needs)
    server = ControlServer(dialog, mode="setup")
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    try:
        if dialog.needs:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            loop.exec()
        return not server.stopping
    finally:
        system.said_later()                        # it starts with a word about what is missing: the settings are not put before them once more
        dialog.poll.stop()
        server.close()
        dialog.deleteLater()
