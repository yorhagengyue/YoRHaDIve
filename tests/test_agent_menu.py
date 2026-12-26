"""Offscreen smoke tests for the optional Windows tray and desktop-switch entry."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(sys.platform == "win32" and importlib.util.find_spec("PySide6"), "Windows Qt application")
class AgentMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            from PySide6.QtWidgets import QApplication
            cls.qt = QApplication.instance() or QApplication(["spacedive test", "-platform", "offscreen"])

    def test_tray_and_switch_only_launch_the_consent_ui_after_click(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMenu
        from spacedive import app, widget
        from spacedive.config import Config
        from spacedive.ui import models

        cfg = Config()
        fake = Mock(cfg=cfg)
        fake.agent.fast_supported = True
        fake.args.no_stt = True
        switch = Mock()
        switch.power.display = "off"
        menu_actions = []

        class OffscreenMenu(QMenu):
            def exec(self, *_):
                selected, = [a for a in self.actions() if a.text() == "接入 AI 助手…"]
                menu_actions.append(selected.text())
                selected.trigger()
                return selected

        with patch.object(QProcess, "startDetached", return_value=(True, 1)) as launch, \
                patch.object(app, "INSTALLED", True), patch.object(Config, "load", return_value=cfg), \
                patch.object(widget, "QMenu", OffscreenMenu):
            tray = app.App._menu(fake)
            entry, = [a for a in tray.actions() if a.text() == "接入 AI 助手…"]
            self.assertFalse(tray.isVisible())
            self.assertTrue(any(a.text() == "启用麦克风" for a in tray.actions()))
            launch.assert_not_called()
            entry.trigger()
            widget.DesktopSwitch.contextMenuEvent(switch, Mock())
            self.assertEqual(menu_actions, ["接入 AI 助手…"])
            self.assertEqual(launch.call_count, 2)
            for call in launch.call_args_list:
                self.assertEqual(call.args, models._connection_command())
                self.assertEqual(call.args[1][-2:], ["-m", "spacedive.connect_ui"])
            switch.power.toggle.assert_not_called()
            switch.power.begin.assert_not_called()
            fake._voice.assert_not_called()

    def test_installed_selection_uses_fixed_path_and_respects_link_owner(self):
        from spacedive import config, connect
        from spacedive.ui import models
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp).resolve()
            personal = local / "Programs/spacedive"
            agent = local / "Programs/spacedive-agent"
            interpreter = personal / "runtime/pythonw.exe"
            ledger = local / "spacedive/agent-links.json"
            profile = SimpleNamespace(state=ledger)
            with patch.dict(os.environ, LOCALAPPDATA=str(local)), \
                    patch.object(config, "ROOT", personal), patch.object(config, "GUI_PYTHON", interpreter), \
                    patch.object(config, "INSTALLED", True), patch.object(connect.Profile, "current", return_value=profile):
                self.assertEqual(models._connection_command()[0], str(interpreter))
                manifest = {"product": "spacedive-agent", "root": str(agent), "files": {}}
                for rel in ("runtime/pythonw.exe", "spacedive/connect_ui.py", "spacedive-core.exe"):
                    p = agent / rel
                    p.parent.mkdir(exist_ok=True, parents=True)
                    p.write_bytes(b"test file")
                    manifest["files"][rel] = connect._digest(p.read_bytes())
                (agent / ".spacedive-agent.json").write_text(json.dumps(manifest), "utf8")
                binary, args, folder = models._connection_command()
                self.assertEqual((Path(binary), Path(folder)), (agent / "runtime/pythonw.exe", agent))
                self.assertEqual(args, ["-I", "-B", "-X", "utf8", "-m", "spacedive.connect_ui"])
                ledger.parent.mkdir()
                ledger.write_text(json.dumps({"link": {"owner": connect._key(personal)}}), "utf8")
                self.assertEqual(models._connection_command()[0], str(interpreter))
                ledger.unlink()
                (agent / "runtime/pythonw.exe").write_bytes(b"changed")
                with self.assertRaises(OSError):
                    models._connection_command()

    def test_non_windows_menu_is_unchanged(self):
        from spacedive.ui import models
        menu = Mock()
        with patch.object(models.sys, "platform", "darwin"):
            self.assertIsNone(models.agent_action(menu))
        menu.addAction.assert_not_called()


if __name__ == "__main__":
    unittest.main()
