"""A stage for tests and recordings: one window with ordinary controls and nothing private in it.

Every change is written to data/sandbox_state.json so a test can check what really happened.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QPushButton, QTextEdit, QVBoxLayout, QWidget)

STATE = Path(__file__).resolve().parents[1] / "data" / "sandbox_state.json"


class Stage(QWidget):
    def __init__(self, w: int, h: int) -> None:
        super().__init__()
        self.setWindowTitle("试验台")
        self.setFixedSize(w, h)
        self.setStyleSheet(
            "QWidget{background:#F3F4F8;color:#1F2330;font:11pt 'Segoe UI';}"
            "QLineEdit,QTextEdit,QListWidget{background:#FFFFFF;border:1px solid #D5D8E2;border-radius:8px;padding:8px;}"
            "QPushButton{background:#FFFFFF;border:1px solid #C9CDDA;border-radius:8px;padding:9px 22px;}"
            "QPushButton:hover{background:#EAF2FF;}"
            "QLabel#status{color:#3B6FE0;font:12pt 'Segoe UI';}"
            "QLabel#h{font:600 15pt 'Segoe UI';}")
        self.events: list[str] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(60, 150, 60, 40)
        root.setSpacing(18)
        head = QLabel("试验台  ·  便签")
        head.setObjectName("h")
        root.addWidget(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(14)
        grid.addWidget(QLabel("备注"), 0, 0)
        self.note = QLineEdit()
        self.note.setAccessibleName("备注")
        grid.addWidget(self.note, 0, 1)
        grid.addWidget(QLabel("正文"), 1, 0, Qt.AlignmentFlag.AlignTop)
        self.body = QTextEdit()
        self.body.setAccessibleName("正文")
        self.body.setFixedHeight(150)
        grid.addWidget(self.body, 1, 1)
        root.addLayout(grid)

        row = QHBoxLayout()
        self.remind = QCheckBox("提醒我")
        row.addWidget(self.remind)
        row.addStretch(1)
        for name in ("保存", "清空", "发送"):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: self.pressed(n))
            row.addWidget(b)
        root.addLayout(row)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color:#D5D8E2;")
        root.addWidget(line)
        root.addWidget(QLabel("已保存的便签"))
        self.saved = QListWidget()
        self.saved.setAccessibleName("已保存的便签")
        for i in range(1, 31):
            self.saved.addItem(f"示例便签 {i}")
        root.addWidget(self.saved, 1)
        self.status = QLabel("就绪")
        self.status.setObjectName("status")
        root.addWidget(self.status)

        self.note.textChanged.connect(self.dump)
        self.body.textChanged.connect(self.dump)
        self.remind.toggled.connect(self.dump)
        self.saved.verticalScrollBar().valueChanged.connect(self.dump)
        self.dump()

    def pressed(self, name: str) -> None:
        self.events.append(name)
        if name == "保存":
            text = self.note.text().strip() or "(空)"
            self.saved.insertItem(0, text)
            self.status.setText(f"已保存：{text}")
        elif name == "清空":
            self.note.clear()
            self.body.clear()
            self.status.setText("已清空")
        elif name == "发送":
            self.status.setText("已发送")
        self.dump()

    def dump(self) -> None:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        g = self.frameGeometry()
        dpr = self.devicePixelRatioF()
        scr = self.screen().geometry()
        STATE.write_text(json.dumps({
            "note": self.note.text(), "body": self.body.toPlainText(), "remind": self.remind.isChecked(),
            "events": self.events, "status": self.status.text(), "scroll": self.saved.verticalScrollBar().value(),
            "first_saved": self.saved.item(0).text() if self.saved.count() else "",
            # physical pixels, for cropping screenshots and recordings to this window only
            "rect": [int(scr.x() + (g.x() - scr.x()) * dpr), int(scr.y() + (g.y() - scr.y()) * dpr),
                     int(g.width() * dpr), int(g.height() * dpr)],
        }, ensure_ascii=False), "utf-8")

    def moveEvent(self, e) -> None:
        super().moveEvent(e)
        self.dump()


def main() -> int:
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Segoe UI", 11))
    g = QGuiApplication.primaryScreen().availableGeometry()
    w, h = min(1280, g.width()), min(820, g.height())
    stage = Stage(w, h)
    stage.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    stage.move(g.x() + (g.width() - w) // 2, g.y())
    stage.show()
    stage.raise_()
    stage.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
