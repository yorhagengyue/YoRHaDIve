"""No browser, microphone or desktop access. All state is scoped to a temporary profile."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from localdive import codex, config
from localdive.config import Config, DEFAULT_MODEL
from localdive.onboarding import Welcome
from localdive.stt import Stt


class LoginTests(unittest.TestCase):
    def rpc_server(self, url="https://auth.openai.com/authorize"):
        server = object.__new__(codex._Server)
        server.rpc = Mock(return_value={"type": "chatgpt", "authUrl": url, "loginId": "current"})
        return server

    def test_login_matches_flow_and_rechecks_session(self):
        server = self.rpc_server()
        server.receive = Mock(side_effect=[
            {"method": "account/updated"},
            {"method": "account/login/completed", "params": {"loginId": "old", "success": False}},
            {"method": "account/login/completed", "params": {"loginId": "current", "success": True}},
        ])
        server.signed_in = Mock(return_value=True)
        launch, check = Mock(), Mock()
        server.login(launch, check)
        server.rpc.assert_called_once_with("account/login/start", {"type": "chatgpt"}, check)
        launch.assert_called_once_with("https://auth.openai.com/authorize")
        server.signed_in.assert_called_once_with(check)

    def test_unexpected_login_url_never_opens(self):
        for url in ("http://auth.openai.com/login", "https://auth.openai.com.example.org",
                    "https://auth.openai.com@example.org", "file:///invalid"):
            with self.subTest(url=url):
                launch = Mock()
                with self.assertRaises(codex.CodexError):
                    self.rpc_server(url).login(launch, Mock())
                launch.assert_not_called()

    def test_oauth_result_alone_is_not_authentication(self):
        server = self.rpc_server()
        server.receive = Mock(return_value={
            "method": "account/login/completed", "params": {"loginId": "current", "success": True}})
        server.signed_in = Mock(return_value=False)
        with self.assertRaises(codex.SignInRequired):
            server.login(Mock(), Mock())

    def test_installed_codex_ignores_path_and_other_exes(self):
        with (patch.object(codex, "INSTALLED", True),
              patch.object(codex, "BUNDLED_CODEX", Path(__file__)),
              patch.object(codex.shutil, "which") as which):
            self.assertEqual(codex.executable(sys.executable), __file__)
            which.assert_not_called()

    def test_missing_voice_worker_reports_failure(self):
        events = []
        stt = Stt(Config(stt_python=sys.executable), events.append)
        with (tempfile.TemporaryDirectory() as tmp, patch("localdive.stt.DATA", Path(tmp)),
              patch("localdive.stt.subprocess.Popen", side_effect=OSError)):
            stt.start()
        self.assertEqual(events[0]["type"], "error")


class WelcomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=folder.name))
        self.enterContext(patch.object(config, "INSTALLED", True))
        self.state = self.root / "YoRHaDIve/config.json"
        self.runtime = Mock(models=(DEFAULT_MODEL, "gpt-6.1-terra"))
        self.runtime.supports_fast.return_value = True
        self.cfg = Config()
        self.dialog = Welcome(self.cfg, self.runtime)
        self.dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)

    def tearDown(self):
        self.dialog.finish()
        self.dialog.close()
        self.dialog.deleteLater()
        self.qt.processEvents()

    def test_cancel_leaves_no_settings(self):
        self.dialog._result("login", "")
        self.assertEqual(self.dialog.page, "login")
        self.dialog.secondary.click()
        self.assertFalse(self.state.exists())
        self.assertFalse(self.cfg.setup_complete)

    def test_keyboard_only_is_explicit_and_survives_relaunch(self):
        self.dialog._result("ready", self.runtime.models)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.dialog.models.currentData(), DEFAULT_MODEL)
        self.dialog.secondary.click()
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        cfg = Config.load()
        self.assertTrue(cfg.keyboard_only)
        self.assertTrue(cfg.setup_complete)
        raw = json.loads(self.state.read_text("utf8"))
        self.assertFalse({"stt_python", "stt_model", "stt_device", "codex_exe"} & raw.keys())
        self.assertEqual(cfg.codex_model, DEFAULT_MODEL)

    def test_missing_preferred_model_needs_user_selection(self):
        self.cfg.setup_complete = True
        self.runtime.models = ("another-compatible-model",)
        self.dialog._result("ready", self.runtime.models)
        self.assertEqual(self.dialog.models.currentIndex(), -1)
        self.assertFalse(self.dialog.primary.isEnabled())
        self.assertFalse(self.dialog.secondary.isEnabled())
        self.assertFalse(self.state.exists())
        self.dialog.models.setCurrentIndex(0)
        self.dialog.primary.click()
        self.assertEqual(Config.load().codex_model, self.runtime.models[0])
        self.assertFalse(Config.load().keyboard_only)

    def test_speed_default_and_opt_out_follow_model_support(self):
        self.runtime.supports_fast.side_effect = lambda model: model == DEFAULT_MODEL
        self.dialog._result("ready", self.runtime.models)
        self.assertTrue(self.dialog.fast.isEnabled())
        self.assertTrue(self.dialog.fast.isChecked())
        self.dialog.models.setCurrentIndex(1)
        self.assertFalse(self.dialog.fast.isEnabled())
        self.assertFalse(self.dialog.fast.isChecked())
        self.assertIn("标准", self.dialog.fast.text())
        self.dialog.models.setCurrentIndex(0)
        self.assertTrue(self.dialog.fast.isChecked())
        self.dialog.fast.click()
        self.dialog.models.setCurrentIndex(1)
        self.dialog.models.setCurrentIndex(0)
        self.assertFalse(self.dialog.fast.isChecked())
        self.dialog.secondary.click()
        self.assertFalse(Config.load().codex_fast)

    def test_login_error_is_retryable(self):
        self.dialog._result("error", "test")
        self.assertEqual(self.dialog.page, "error")
        self.assertTrue(self.dialog.primary.isEnabled())
        self.assertFalse(self.state.exists())

    def test_saved_model_can_skip_prompt(self):
        self.cfg.setup_complete = True
        self.dialog._result("ready", self.runtime.models)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.runtime.close.assert_not_called()

    def test_save_failure_stays_on_welcome(self):
        self.dialog._result("ready", self.runtime.models)
        with patch.object(Config, "save", side_effect=PermissionError):
            self.dialog.primary.click()
        self.assertNotEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(self.cfg.setup_complete)
        self.assertIn("无法保存", self.dialog.note.text())


if __name__ == "__main__":
    unittest.main()
