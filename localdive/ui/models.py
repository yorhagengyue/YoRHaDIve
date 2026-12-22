"""The same Codex choices in the tray and the independent desktop switch."""
from __future__ import annotations

from PySide6.QtGui import QActionGroup

from ..codex import model_name
from ..config import DEFAULT_MODEL, EFFORT


def model_menu(parent, cfg, choices, choose, refresh=None):
    current = cfg.codex_model
    menu = parent.addMenu(f"Codex 模型    {model_name(current)} · {EFFORT}")
    group = QActionGroup(menu)

    def populate():
        menu.clear()
        models = choices()
        if current not in models:
            menu.addAction(f"{model_name(current)}（不在列表中）").setEnabled(False)
        for model in models:
            label = model_name(model)
            action = menu.addAction(label + ("    默认" if model == DEFAULT_MODEL else ""))
            action.setData(model)
            action.setCheckable(True)
            action.setChecked(model == current)
            group.addAction(action)
            action.triggered.connect(lambda checked=False, m=model: choose(m))
        if refresh:
            menu.addSeparator()
            action = menu.addAction("刷新 Codex 模型列表")
            action.setEnabled(not cfg.codex_paused)
            action.triggered.connect(lambda: refresh())

    # An account refresh never mutates an open native menu.
    menu.aboutToShow.connect(populate)
    return menu
