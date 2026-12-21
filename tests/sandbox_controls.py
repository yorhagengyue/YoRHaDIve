"""A window with one of every ordinary control: menu bar, tabs, text boxes, drop-down, radio buttons,
check box, slider, number box, tree, table, long list with a right-click menu, a message box, and
the real Windows "Save as" dialog. Nothing private in it.

Everything that happens is written to data/controls_state.json so a test can check it.

    python tests/sandbox_controls.py [--monitor=N]     N = 2 puts it on the second screen
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QFont, QGuiApplication
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

STATE = Path(__file__).resolve().parents[1] / "data" / "controls_state.json"
CITIES = ["北京", "上海", "广州", "深圳", "新加坡"]
SHIP = ["自取", "快递", "同城配送"]
PEOPLE = [("张三", "销售", "在职"), ("李四", "研发", "休假"), ("王五", "财务", "在职")]


class Gallery(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("控件试验台")
        self.resize(1080, 760)
        self.events: list[str] = []
        self.setStyleSheet("QWidget{font:11pt 'Microsoft YaHei UI';}")

        bar = self.menuBar()
        m_file = bar.addMenu("文件")
        for name in ("新建", "另存为…", "导出"):
            a = QAction(name, self)
            a.triggered.connect(lambda _=False, n=name: self.menu(n))
            m_file.addAction(a)
        m_edit = bar.addMenu("编辑")
        for name in ("撤销", "清空备注"):
            a = QAction(name, self)
            a.triggered.connect(lambda _=False, n=name: self.menu(n))
            m_edit.addAction(a)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        # ---- tab 1: a form
        basic = QWidget()
        form = QFormLayout(basic)
        form.setContentsMargins(40, 30, 40, 20)
        form.setVerticalSpacing(16)
        self.name = QLineEdit()
        self.name.setAccessibleName("姓名")
        form.addRow("姓名", self.name)
        self.city = QComboBox()
        self.city.addItems(CITIES)
        self.city.setAccessibleName("城市")
        form.addRow("城市", self.city)
        row = QHBoxLayout()
        self.ship = QButtonGroup(self)
        for i, s in enumerate(SHIP):
            r = QRadioButton(s)
            r.setChecked(i == 0)
            self.ship.addButton(r, i)
            row.addWidget(r)
        row.addStretch(1)
        form.addRow("配送方式", row)
        self.sub = QCheckBox("订阅通知")
        form.addRow("", self.sub)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(30)
        self.vol.setAccessibleName("音量")
        form.addRow("音量", self.vol)
        self.qty = QSpinBox()
        self.qty.setRange(1, 99)
        self.qty.setAccessibleName("数量")
        form.addRow("数量", self.qty)
        btns = QHBoxLayout()
        for name in ("提交", "重置", "删除记录", "弹出提示"):
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: self.pressed(n))
            btns.addWidget(b)
        btns.addStretch(1)
        form.addRow("", btns)
        self.tabs.addTab(basic, "基本")

        # ---- tab 2: tree, table, long list, notes
        adv = QWidget()
        lay = QHBoxLayout(adv)
        left = QVBoxLayout()
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setAccessibleName("项目树")
        for top, kids in (("项目A", ["子项1", "子项2"]), ("项目B", ["子项3"])):
            t = QTreeWidgetItem([top])
            for k in kids:
                t.addChild(QTreeWidgetItem([k]))
            self.tree.addTopLevelItem(t)
        self.tree.itemClicked.connect(lambda it, _c: self.note(f"树:{it.text(0)}"))
        self.tree.itemExpanded.connect(lambda it: self.note(f"展开:{it.text(0)}"))
        left.addWidget(QLabel("项目树"))
        left.addWidget(self.tree, 1)
        self.table = QTableWidget(len(PEOPLE), 3)
        self.table.setHorizontalHeaderLabels(["姓名", "部门", "状态"])
        self.table.setAccessibleName("员工表")
        for r, rowv in enumerate(PEOPLE):
            for c, v in enumerate(rowv):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.table.cellClicked.connect(lambda r, c: self.note(f"表:{PEOPLE[r][0]}"))
        left.addWidget(QLabel("员工表"))
        left.addWidget(self.table, 1)
        lay.addLayout(left, 1)
        right = QVBoxLayout()
        self.records = QListWidget()
        self.records.setAccessibleName("记录列表")
        for i in range(1, 41):
            self.records.addItem(f"记录 {i}")
        self.records.itemClicked.connect(lambda it: self.note(f"列表:{it.text()}"))
        self.records.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.records.customContextMenuRequested.connect(self.context)
        right.addWidget(QLabel("记录列表"))
        right.addWidget(self.records, 2)
        self.memo = QPlainTextEdit()
        self.memo.setAccessibleName("备注")
        right.addWidget(QLabel("备注"))
        right.addWidget(self.memo, 1)
        lay.addLayout(right, 1)
        self.tabs.addTab(adv, "高级")

        self.status = QLabel("就绪")
        self.statusBar().addWidget(self.status)
        for sig in (self.name.textChanged, self.city.currentIndexChanged, self.sub.toggled, self.vol.valueChanged,
                    self.qty.valueChanged, self.memo.textChanged, self.tabs.currentChanged, self.ship.idClicked,
                    self.records.verticalScrollBar().valueChanged):
            sig.connect(lambda *_: self.dump())
        self.dump()

    # ---- what the controls do
    def note(self, what: str) -> None:
        self.events.append(what)
        self.status.setText(what)
        self.dump()

    def menu(self, name: str) -> None:
        if name == "另存为…":
            path, _ = QFileDialog.getSaveFileName(self, "另存为", "", "文本文件 (*.txt)")
            if path:
                Path(path).write_text(self.memo.toPlainText(), "utf-8")
                self.note(f"已保存:{Path(path).name}")
            else:
                self.note("另存为:取消")
            return
        if name == "清空备注":
            self.memo.clear()
        self.note(f"菜单:{name}")

    def pressed(self, name: str) -> None:
        if name == "重置":
            self.name.clear()
            self.city.setCurrentIndex(0)
            self.sub.setChecked(False)
            self.vol.setValue(30)
            self.qty.setValue(1)
            self.ship.button(0).setChecked(True)
        elif name == "弹出提示":
            box = QMessageBox(QMessageBox.Icon.Question, "提示", "要继续吗？",
                              QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, self)
            box.button(QMessageBox.StandardButton.Ok).setText("确定")
            box.button(QMessageBox.StandardButton.Cancel).setText("取消")
            got = box.exec()
            self.note("提示:确定" if got == QMessageBox.StandardButton.Ok else "提示:取消")
            return
        self.note(f"按钮:{name}")

    def context(self, pos) -> None:
        it = self.records.itemAt(pos)
        if it is None:
            return
        menu = QMenu(self)
        for name in ("查看", "置顶", "移除"):
            a = QAction(name, menu)
            a.triggered.connect(lambda _=False, n=name, t=it.text(): self.note(f"右键:{t}:{n}"))
            menu.addAction(a)
        menu.exec(self.records.viewport().mapToGlobal(pos))

    def dump(self) -> None:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({
            "name": self.name.text(), "city": self.city.currentText(), "ship": SHIP[max(self.ship.checkedId(), 0)],
            "sub": self.sub.isChecked(), "vol": self.vol.value(), "qty": self.qty.value(), "memo": self.memo.toPlainText(),
            "tab": self.tabs.tabText(self.tabs.currentIndex()), "events": self.events, "status": self.status.text(),
            "scroll": self.records.verticalScrollBar().value(),
        }, ensure_ascii=False), "utf-8")


def main() -> int:
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Microsoft YaHei UI", 11))
    which = next((int(a.split("=")[1]) for a in sys.argv[1:] if a.startswith("--monitor=")), 1)
    screens = QGuiApplication.screens()
    primary = QGuiApplication.primaryScreen()
    others = [s for s in screens if s is not primary]
    scr = others[0] if (which == 2 and others) else primary
    g = scr.availableGeometry()
    w = Gallery()
    for a in sys.argv[1:]:
        if a.startswith("--memo="):
            w.memo.setPlainText(a.split("=", 1)[1])
        if a.startswith("--tab="):
            w.tabs.setCurrentIndex(1 if a.split("=", 1)[1] == "高级" else 0)
    w.resize(min(1080, g.width() - 40), min(760, g.height() - 80))
    w.move(g.x() + (g.width() - w.width()) // 2, g.y() + 40)
    w.show()
    w.raise_()
    w.activateWindow()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
