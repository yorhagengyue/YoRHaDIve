"""Shared choices in the tray and the independent desktop switch."""
from __future__ import annotations

import sys

from PySide6.QtGui import QActionGroup

from ..codex import model_name
from ..config import DEFAULT_MODEL, EFFORT


def _connection_command():
    """Prefer the standalone Agent when installed. An existing App link stays manageable."""
    import os
    from pathlib import Path
    from .. import connect
    from ..config import GUI_PYTHON, INSTALLED, ROOT

    root, python = ROOT, GUI_PYTHON
    if not INSTALLED and not python.is_file():
        gui = Path(sys.executable).with_name("pythonw.exe")
        python = gui if gui.is_file() else Path(sys.executable)
    if INSTALLED:
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        agent = local / "Programs/spacedive-agent"
        marker = agent / ".spacedive-agent.json"
        if agent.is_absolute() and marker.is_file():
            # Read only the fixed installation inventory and ownership hashes.
            # Never launch a command read from a host's MCP configuration.
            info = connect._json(connect._read(marker).decode("utf8"))
            links = connect._json((connect._read(connect.Profile.current().state) or b"{}").decode("utf8"))
            own = any(item["owner"] == connect._key(ROOT) for item in links.values())
            if not own and info["product"] == "spacedive-agent" and Path(info["root"]) == agent:
                for name in ("runtime/pythonw.exe", "spacedive/connect_ui.py", "spacedive-core.exe"):
                    data = connect._read(agent / name)
                    if not data or connect._digest(data) != info["files"][name]:
                        raise OSError("Incomplete Agent installation")
                root, python = agent, agent / "runtime/pythonw.exe"
    flags = ["-I"] if INSTALLED else []
    return str(python), [*flags, "-B", "-X", "utf8", "-m", "spacedive.connect_ui"], str(root)


def agent_action(parent):
    """Adding the menu item has no registration, login or microphone side effects."""
    if sys.platform != "win32":
        return None
    action = parent.addAction("接入 AI 助手…")

    def open_dialog():
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMessageBox
        from ..connect import Conflict
        try:
            launched, _ = QProcess.startDetached(*_connection_command())
            if launched:
                return
        except (OSError, Conflict, LookupError, ValueError, TypeError, AttributeError):
            pass
        QMessageBox.warning(None, "spacedive", "无法打开接入窗口。请检查安装是否完整，再从开始菜单重试。")

    action.triggered.connect(open_dialog)
    return action


def fast_action(parent, cfg, choose, supported=None):
    """The widget can change the preference without opening a Codex connection."""
    action = parent.addAction("优先使用 Codex Fast（用量更高）")
    action.setCheckable(True)
    if supported is False:
        action.setText("标准速度（当前模型不支持 Fast）")
        action.setEnabled(False)
    else:
        action.setChecked(cfg.codex_fast)

        def toggle(enabled):
            if not choose(enabled):
                action.setChecked(not enabled)

        action.triggered.connect(toggle)
    return action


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
