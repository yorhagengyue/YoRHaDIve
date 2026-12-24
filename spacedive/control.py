"""Windows desktop launcher. Only the assistant process owns the hotkeys and microphone."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time

from PySide6.QtCore import QCoreApplication, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .config import APP, Config, GUI_PYTHON, INSTALLED, ROOT
from .instance import request


STATES = {
    "off": "已关闭",
    "busy": "正在连接…",
    "starting": "正在启动…",
    "setup": "等待首次设置",
    "stopping": "正在关闭…",
    "hidden": "运行中 · 面板已收起",
    "muted": "运行中 · 已静音",
    "typing": "运行中 · 打字模式",
    "running": "运行中",
}


def launch(again: bool = False):
    if APP:                                        # by way of the system, or it would be a part of the program that starts it. Waits until it has ended
        # `again`: by the one that is just ending. It still counts as running, and without -n that one would only be called to the front
        return subprocess.Popen(["/usr/bin/open", *(["-n"] if again else ["-W"]), "-g", str(APP)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    flags = ["-B", "-X", "utf8"] if INSTALLED else []
    return subprocess.Popen([str(GUI_PYTHON), *flags, "-m", "spacedive", "--timings"], cwd=str(ROOT),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


class Power(QObject):
    """One state machine for the desktop widget, the small dialog and one-shot shortcuts."""
    changed = Signal()
    finished = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pending = None
        self.error = ""
        self.state = request()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1200)

    @property
    def display(self):
        return {"start": "starting", "stop": "stopping"}.get(self.pending, self.state)

    def toggle(self):
        if self.display not in ("busy", "starting", "stopping"):
            self.begin("start" if self.state == "off" else "stop")

    def begin(self, action):
        if self.pending or action not in ("start", "stop"):
            return
        self.error = ""
        self.pending = action
        self.deadline = time.monotonic() + (45 if action == "stop" else 25)
        self.child = None
        self.sent = False
        if action == "start" and request() == "off":
            try:
                self.child = launch()
            except OSError:
                self.fail("启动失败，请检查安装是否完整。")
                return
        self.timer.setInterval(250)
        self.changed.emit()
        self.refresh()

    def fail(self, message):
        self.pending = None
        self.error = message
        self.timer.setInterval(1200)
        self.changed.emit()

    def refresh(self):
        command = "status"
        if self.pending and not self.sent:
            command = "stop" if self.pending == "stop" else "show"
        state = request(command)
        previous = self.state
        self.state = state
        if self.pending:
            self.sent = self.sent or state in ("running", "muted", "typing", "setup", "stopping")
            ok = (state == "off" if self.pending == "stop" else state in ("running", "muted", "typing", "setup"))
            if ok:
                self.pending = None
                self.timer.setInterval(1200)
                self.changed.emit()
                self.finished.emit(state)
                return
            if self.child and self.child.poll() is not None and state == "off":
                self.fail("spacedive 未能启动，请检查安装和配置。")
                return
            if time.monotonic() > self.deadline:
                self.fail("还没有收到完成确认，请稍后重试。")
                return
        if state != previous:
            self.error = ""
            self.changed.emit()


class Switch(QDialog):
    """Read status on demand. No persistent launcher, service, or additional shortcuts."""

    def __init__(self, action=None):
        super().__init__()
        from . import desk
        from .ui.widgets import orb_pixmap

        self.setWindowTitle("spacedive 开关")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        icon = QIcon(orb_pixmap(128))
        self.setWindowIcon(icon)
        self.setMinimumWidth(362)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 21)
        layout.setSpacing(16)
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icon.pixmap(QSize(52, 52), self.devicePixelRatioF()))
        head.addWidget(logo)
        head.setSpacing(14)
        title = QVBoxLayout()
        title.setSpacing(2)
        name = QLabel("spacedive")
        name.setFont(QFont(desk.FONT, round(16 * desk.POINTS), QFont.Weight.DemiBold))
        self.status = QLabel()
        title.addWidget(name)
        title.addWidget(self.status)
        head.addLayout(title, 1)
        layout.addLayout(head)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 2 + 4)
        layout.addWidget(self.note)
        row = QHBoxLayout()
        self.reopen = QPushButton("展开面板")
        self.controller = Power(self)
        self.reopen.clicked.connect(lambda: self.controller.begin("start"))
        self.power = QPushButton()
        self.power.setDefault(True)
        self.power.clicked.connect(self.controller.toggle)
        for button in (self.reopen, self.power):
            button.setMinimumHeight(37)
            row.addWidget(button, 1)
        layout.addLayout(row)
        self.cfg = Config.load()
        self.controller.changed.connect(self.refresh)
        self.controller.finished.connect(self.done_action)
        self.refresh()
        if action:
            self.controller.begin(action)

    def done_action(self, state):
        self.controller.timer.stop()
        self.power.setEnabled(False)
        self.reopen.hide()
        self.status.setText(STATES[state])
        self.note.setText("spacedive 已退出。" if state == "off" else "spacedive 已启动。")
        self.power.setText("已关闭" if state == "off" else "已启动")
        QTimer.singleShot(450, self.accept)

    def refresh(self):
        state = self.controller.display
        busy = state in ("stopping", "starting", "busy")
        self.reopen.setVisible(state in ("hidden", "setup"))
        self.power.setEnabled(not busy)
        self.status.setText(STATES[state])
        if busy:
            self.power.setText(STATES[state])
            self.note.setText(self.controller.error or ("正在结束任务并释放麦克风和快捷键。" if state == "stopping"
                                                       else "正在等待 spacedive 就绪。"))
        else:
            off = state == "off"
            self.power.setText("启动 spacedive" if off else "关闭 spacedive")
            if off:
                note = "启动后会显示悬浮球" + ("和打字栏。" if self.cfg.keyboard_only else
                                            "并开启语音聆听。" if self.cfg.start_listening else "，麦克风默认静音。")
            else:
                note = "关闭会停止当前任务，释放麦克风和全局快捷键。"
            self.note.setText(self.controller.error or note)


def main(argv=None):
    parser = argparse.ArgumentParser(description="spacedive 开关")
    parser.add_argument("action", nargs="?", choices=("start", "stop", "status"))
    action = parser.parse_args(argv).action
    if action == "status":
        qt = QCoreApplication(sys.argv[:1])
        print(request())
        return 0
    qt = QApplication(sys.argv[:1])
    dialog = Switch(action)
    dialog.show()
    return qt.exec()


if __name__ == "__main__":
    raise SystemExit(main())
