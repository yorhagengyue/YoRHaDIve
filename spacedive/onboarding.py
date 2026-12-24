"""Installed first run: Codex owns the browser login. No audio or screen reads here."""
from __future__ import annotations

import threading

from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .codex import CodexError, CodexRuntime, SignInRequired, model_name
from . import MAC, desk, system
from .config import EFFORT
from .instance import ControlServer
from .ui.widgets import orb_pixmap


_STYLE = """
QDialog { background: #111827; color: #f5f8ff; }
QLabel, QComboBox, QPushButton, QCheckBox {
    font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 14px; color: #f0f4fe;
}
QLabel#brand { font-size: 19px; font-weight: 600; }
QLabel#title { font-size: 25px; font-weight: 600; }
QLabel#body { font-size: 14px; color: #bdcbe0; }
QLabel#note { font-size: 13px; color: #a8bbd4; }
QCheckBox { spacing: 8px; }
QCheckBox:disabled { color: #a8bbd4; }
QLabel#badge { background: #1a3040; color: #92dfd1; padding: 5px 10px; border-radius: 9px; }
QFrame#rule { background: #2d3b52; }
QPushButton, QComboBox {
    padding: 10px 16px; border: 1px solid #3b4d6b; border-radius: 9px; background: #1c293e;
}
QPushButton:hover, QComboBox:hover { background: #293b55; }
QPushButton:focus, QComboBox:focus { border-color: #a6caff; }
QPushButton#primary { background: #386cad; border: 1px solid #598ed4; font-weight: 600; }
QPushButton#primary:hover { background: #467dc5; }
QPushButton#primary:disabled { background: #20334f; color: #91a7c6; border-color: #334663; }
QPushButton:disabled { color: #91a7c6; border-color: #334663; }
QComboBox::drop-down { border: none; width: 32px; }
QComboBox QAbstractItemView { background: #1c293e; color: white; selection-background-color: #386cad; }
""".replace("Microsoft YaHei UI", desk.TEXT_FONT).replace("Segoe UI", desk.FONT)


class ModelBox(QComboBox):
    """Use the same high-contrast chevron with light and dark Windows themes."""

    def paintEvent(self, event):
        super().paintEvent(event)
        x, y = self.width() - 19, self.height() // 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#bdd6fc"), 1.6))
        p.drawLine(x - 5, y - 2, x, y + 3)
        p.drawLine(x, y + 3, x + 5, y - 2)
        p.end()


class Welcome(QDialog):
    result_ready = Signal(str, object)
    login_link = Signal(str)

    def __init__(self, cfg, runtime):
        super().__init__()
        self.cfg, self.runtime = cfg, runtime
        self._closing = threading.Event()
        self._job = None
        self._url = ""
        self.page = "loading"
        self.setWindowTitle("spacedive")
        self.setWindowIcon(QIcon(orb_pixmap(64)))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setStyleSheet(_STYLE)
        self.setFixedWidth(478)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 28)
        layout.setSpacing(15)
        head = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(orb_pixmap(42))
        head.addWidget(mark)
        head.addWidget(QLabel("spacedive", objectName="brand"))
        head.addStretch()
        self.badge = QLabel("Codex", objectName="badge")
        head.addWidget(self.badge)
        layout.addLayout(head)
        line = QFrame(objectName="rule")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.title = QLabel(objectName="title")
        self.body = QLabel(objectName="body")
        self.body.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.body)
        self.models = ModelBox()
        self.models.setAccessibleName("Codex 模型")
        self.models.currentIndexChanged.connect(self._enable)
        layout.addWidget(self.models)
        self.fast = QCheckBox()
        self._prefer_fast = cfg.codex_fast
        self.fast.clicked.connect(self._fast_clicked)
        layout.addWidget(self.fast)
        self.note = QLabel(objectName="note")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.secondary = QPushButton()
        self.primary = QPushButton(objectName="primary")
        self.primary.setDefault(True)
        self.primary.clicked.connect(self._primary)
        self.secondary.clicked.connect(self._secondary)
        buttons.addWidget(self.secondary, 2)
        buttons.addWidget(self.primary, 3)
        layout.addLayout(buttons)
        self.login_link.connect(self._browser)
        self.result_ready.connect(self._result)
        self._display("loading", "正在连接 Codex", "正在检查这台电脑的登录状态。", "取消", "请稍候")

    def _display(self, page, title, body, secondary, primary, note=""):
        self.page = page
        self.title.setText(title)
        self.body.setText(system.shown(body))
        self.note.setText(system.shown(note))
        self.note.setVisible(bool(note))
        self.models.setVisible(page == "ready")
        self.secondary.setText(secondary)
        self.primary.setText(primary)
        self.badge.setText("Codex 已连接" if page == "ready" else "Codex")
        self._enable()
        self.adjustSize()
        if MAC:                                    # it reckons with letters that have not been given their size yet, and squeezes the buttons
            for w in self.findChildren(QLabel) + self.findChildren(QPushButton):
                w.ensurePolished()
            self.layout().invalidate()
            self.setFixedHeight(self.layout().totalHeightForWidth(self.width()))
            desk.title_bar(self, "#111827")        # as in _STYLE

    def _fast_clicked(self, checked):
        self._prefer_fast = checked

    def _enable(self):
        needs_choice = self.page == "ready" and self.models.currentIndex() < 0
        self.primary.setEnabled(not needs_choice and self.page != "loading")
        self.secondary.setEnabled(not needs_choice)
        model = self.models.currentData()
        self.fast.setVisible(self.page == "ready" and bool(model))
        if model:
            supported = self.runtime.supports_fast(model) is not False
            self.fast.setText("Codex Fast 快速模式（消耗更多额度）" if supported else
                              "标准速度（当前模型不支持 Fast）")
            self.fast.setEnabled(supported)
            self.fast.setChecked(supported and self._prefer_fast)

    def _primary(self):
        if self.page == "ready":
            self._start(False)
        elif self.page == "browser":
            self._browser(self._url)
        elif self.page in ("login", "error"):
            self.check(open_login=self.page == "login")

    def _secondary(self):
        if self.page == "ready":
            self._start(True)
        else:
            self.reject()

    def check(self, open_login=False):
        if self._job and self._job.is_alive():
            return
        self._display("loading", "正在连接 Codex", "正在打开登录页。" if open_login else
                      "正在检查这台电脑的登录状态。", "取消", "请稍候")

        def worker():
            try:
                payload = self.runtime.refresh(browser=self.login_link.emit if open_login else None)
                state = "ready"
            except SignInRequired as exc:
                state, payload = "login", str(exc)
            except Exception as exc:
                state = "error"
                payload = str(exc) if isinstance(exc, CodexError) else "检查网络后重试，或关闭窗口稍后再打开。"
            if not self._closing.is_set():
                self.result_ready.emit(state, payload)

        self._job = threading.Thread(target=worker, name="codex-sign-in", daemon=True)
        self._job.start()

    def _browser(self, url):
        if self._closing.is_set() or not url:
            return
        self._url = url
        opened = QDesktopServices.openUrl(QUrl(url))
        self._display("browser", "在浏览器里完成登录" if opened else "无法打开浏览器",
                      "请在浏览器里登录 ChatGPT，授权 Codex 后回到这里。" if opened else
                      "请在 Windows 设置中检查默认浏览器，然后重试。", "取消", "重新打开浏览器",
                      "本窗口会自动检测登录结果。")
        self.show()

    def _result(self, state, payload):
        if self._closing.is_set():
            return
        self._url = ""
        if state == "login":
            body = payload if self.page == "browser" else "使用 ChatGPT 账号登录，连接看屏问答和桌面操作。"
            self._display("login", "登录 Codex", body,
                          "稍后再说", "使用 ChatGPT 登录",
                          "通过系统浏览器登录。登录前不会开启麦克风或读取屏幕。")
        elif state == "error":
            self._display("error", "暂时连不上 Codex", payload, "关闭", "重新检查")
        else:
            if self.cfg.setup_complete and self.cfg.codex_model in payload:
                self.accept()
                return
            self.models.clear()
            self.models.setPlaceholderText("请选择账号可用的模型")
            for model in payload:
                self.models.addItem(f"{model_name(model)}  ·  {EFFORT}", model)
            selected = self.models.findData(self.cfg.codex_model)
            self.models.setCurrentIndex(selected)
            self.models.setToolTip("只显示当前账号支持看图和 low 推理的模型。")
            message = ("当前模型不可用，请先从列表中选一个。" if selected < 0 else
                       "选好模型和输入方式就可以开始。稍后可在托盘里更改。")
            self._display("ready", "选择可用模型" if selected < 0 else "准备好了", message, "仅用键盘", "开启语音",
                          "语音在本机转录。提问或操作时，相关文字和画面可能发送给 Codex。"
                          "语音模式默认在内存中保留最近 12 秒画面，可在托盘关闭。")
        self.show()
        self.raise_()
        self.activateWindow()

    def _start(self, keyboard):
        model = self.models.currentData()
        if model not in self.runtime.models:
            return
        self.cfg.codex_model = model
        self.cfg.codex_fast = self._prefer_fast
        self.cfg.keyboard_only = keyboard
        self.cfg.setup_complete = True
        try:
            self.cfg.save()
        except OSError:
            self.cfg.setup_complete = False
            self.note.setText("无法保存设置，请检查本机可用空间和用户目录写入权限。")
            return
        self.accept()

    def finish(self):
        self._closing.set()
        self._url = ""
        if self.result() != QDialog.DialogCode.Accepted:
            self.runtime.close()
        if self._job:
            self._job.join(1.5)


def connect(cfg):
    """Reuse the validated app-server to avoid a second login and model lookup."""
    runtime = CodexRuntime(cfg)
    dialog = Welcome(cfg, runtime)
    server = ControlServer(dialog, mode="setup")
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    splash = QTimer(dialog)
    splash.setSingleShot(True)
    splash.timeout.connect(dialog.show)
    splash.start(1000 if cfg.setup_complete else 0)
    try:
        dialog.check()
        loop.exec()
        return runtime if dialog.result() == QDialog.DialogCode.Accepted else None
    finally:
        splash.stop()
        server.close()
        dialog.finish()
        dialog.deleteLater()
