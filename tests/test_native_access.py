"""Synthetic host policy, one-shot document authorization and cancellation."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from spacedive import rules

if sys.platform == "win32":
    from spacedive import mcp, native_task


class HostRules(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.p = Path(temp.name, "access.json")
        self.enterContext(patch.dict(os.environ, SPACEDIVE_RUNTIME_CLIENT="codex"))

    def policy(self, **options):
        self.p.write_text(json.dumps(options), encoding="utf-8-sig")

    def ok(self, tool="inspect", program="winword.exe", write=False):
        return rules.host_allowed(tool, program, writing=write, path=self.p)

    def test_missing_and_malformed(self):
        self.assertTrue(self.ok())
        for text in ("[]", "{", "null", " " * 65536 + "{}", '{"clients":{"unknown":{}}}',
                     '{"closed":[""]}', '{"disabled":0}', '{"clients":{"sdk":{"deny_tools":"look"}}}',
                     '{"clients":{"sdk":{"unknown":"value"}}}', '{"read_only":"true"}'):
            with self.subTest(problem=text[:50]):
                self.p.write_text(text, encoding="utf8")
                self.assertFalse(self.ok())
        self.p.unlink()
        self.p.mkdir()
        self.assertFalse(self.ok())

    def test_union_and_revocation(self):
        self.policy(closed=[r"C:\Apps\EXCEL.EXE"], clients={"codex": {"closed": ["WinWord"], "deny_tools": ["INSPECT"]}})
        self.assertFalse(self.ok("write_text", write=True))
        self.assertFalse(self.ok("inspect", "notepad"))
        self.assertFalse(self.ok("excel_info", "excel"))
        self.assertTrue(self.ok("observe", "notepad"))
        for tool in ("note", "do", "look", "manual"):
            self.assertFalse(self.ok(tool, "notepad"))
        with patch.dict(os.environ, SPACEDIVE_RUNTIME_CLIENT="claude"):
            self.assertTrue(self.ok("write_text", write=True))
            self.assertFalse(self.ok("execute", "EXCEL", True))
        self.policy(read_only=True)
        self.assertTrue(self.ok("execute", "excel"))
        self.assertFalse(self.ok("execute", "excel", True))
        self.policy(disabled=True)
        self.assertFalse(self.ok())
        self.policy()
        self.assertTrue(self.ok())
        with patch.dict(os.environ, SPACEDIVE_RUNTIME_CLIENT="unregistered"):
            self.assertFalse(self.ok())


@unittest.skipUnless(sys.platform == "win32", "Windows document worker")
class Native(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.enterContext(patch.object(rules, "PATH", self.path / "agents.json"))
        self.enterContext(patch.dict(os.environ, SPACEDIVE_LOCK=str(self.path / "private.lock"),
                                     SPACEDIVE_RUNTIME_CLIENT="codex"))
        self.args = dict(mode="apply", request="Copy and sort these numbers in Excel",
                         table=dict(workbook="Book1", sheet="Sheet1", start="F1", rows=[[2], [1]], sort_by=1))
        self.reader = NS(P=NS(user32=NS(GetForegroundWindow=lambda: 0, IsIconic=lambda w: False,
                                        IsWindowVisible=lambda w: True),
                              window_pid=lambda h: 11, process_name=lambda p: "Excel.exe", _cloaked=lambda w: False),
                         rules=rules.PATH, unwanted=lambda: False, book=Mock(trouble=False))
        self.hands = mcp.Objects(self.reader)
        self.resolve = self.enterContext(patch.object(native_task.excel_native, "resolve", return_value=35))
        self.prompt = self.enterContext(patch.object(native_task, "_prompt", return_value=True))
        self.write = self.enterContext(patch.object(native_task.excel_native, "run",
                                                  return_value=dict(status="verified", verified=True)))

    def invoke(self, **changes):
        reply = native_task.execute(self.hands, {**self.args, **changes})
        self.assertIsNone(self.hands.hand.file)
        self.assertFalse(self.hands.busy)
        self.assertFalse(self.hands.request)
        return reply

    def test_preview_and_forged_permissions_never_touch_an_app(self):
        self.assertEqual("ready", self.invoke(mode="preview")["status"])
        self.assertEqual("not_run", self.invoke(yes=True)["status"])
        self.assertEqual("not_run", self.invoke(approve=1)["status"])
        self.resolve.assert_not_called()
        self.prompt.assert_not_called()
        self.write.assert_not_called()

    def test_approval_is_single_use_and_not_an_agent_string(self):
        self.prompt.side_effect = [True, False, "approved", 1]
        self.assertEqual("verified", self.invoke()["status"])
        for _ in range(3):
            self.assertEqual("not_run", self.invoke()["status"])
        self.assertEqual(4, self.prompt.call_count)
        self.write.assert_called_once()
        self.assertFalse(self.write.call_args.kwargs["guard"]())
        self.assertNotIn("Book1", str(self.hands.book.begin.call_args))

    def test_revoke_while_person_decides(self):
        for path, text in [(self.path / "access.json", '{"clients":{"codex":{"read_only":true}}}'),
                           (self.path / "agents.json", '{"closed":["EXCEL"]}')]:
            with self.subTest(policy=path.name):
                def approve(*_):
                    path.write_text(text, "utf8")
                    return True
                self.prompt.side_effect = approve
                self.assertEqual("not_run", self.invoke()["status"])
                path.unlink()
        self.write.assert_not_called()

    def test_cancel_during_decision_or_change_target(self):
        self.resolve.side_effect = [35, 39]
        self.assertEqual("target_changed", self.invoke()["reason"])
        self.resolve.side_effect = None

        def cancelled(*_):
            self.hands.ex.control.stop.set()
            return True
        self.prompt.side_effect = cancelled
        self.assertEqual("not_run", self.invoke()["status"])
        self.write.assert_not_called()

    def test_lock_contention_denies_without_prompt(self):
        lock = mcp.Turn(native_task.EXCEL)
        self.assertTrue(lock.take() and lock.file is not None)
        try:
            self.assertEqual("busy", self.invoke()["reason"])
        finally:
            lock.leave()
        self.prompt.assert_not_called()
        self.write.assert_not_called()

    def test_document_path_does_not_create_input_executor_or_install_hooks(self):
        reader = self.reader
        reader.enter_objects = Mock()
        reader.close = Mock()
        srv = mcp.Server([], lambda *_: None)
        with patch.object(mcp, "Reader", return_value=reader), \
             patch.object(mcp.Hands, "__init__", side_effect=AssertionError), \
             patch.object(mcp.system, "at_work", side_effect=AssertionError), \
             patch.object(mcp.Objects, "_watch", lambda self: self._done.wait(1)):
            result = srv._call("execute", self.args)
        self.assertEqual("verified", json.loads(result[0]["text"])["status"])
        self.assertIsNone(srv.hands)
        reader.enter_objects.assert_called_once()
        self.assertFalse(any(t.name == "document-escape" for t in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()
