"""Protocol regressions on the actual Rust process. Never access an app or a user's profile."""
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = Path(os.environ.get("SPACEDIVE_TEST_CORE") or ROOT / "core" / "target" / "release" / "spacedive-core.exe")
PACKAGED = bool(os.environ.get("SPACEDIVE_TEST_CORE"))


@unittest.skipUnless(sys.platform == "win32" and CORE.is_file(), "Build core --release first on Windows")
class Core(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = dict(os.environ, LOCALAPPDATA=temp.name, SPACEDIVE_NOTES=str(Path(temp.name) / "notes.json"),
                   SPACEDIVE_LOCK=str(Path(temp.name) / "lock"))
        cmd = [CORE.resolve(), "--mcp"]
        if not PACKAGED:
            cmd += ["--dev-worker", sys.executable, ROOT]
        self.profile = Path(temp.name)
        self.env = env
        self.proc = subprocess.Popen(cmd, cwd=temp.name, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        self.addCleanup(self.stop)
        self.replies = queue.Queue()

        def listen():
            for line in self.proc.stdout:
                self.replies.put(json.loads(line))

        self.reader = threading.Thread(target=listen, daemon=True)
        self.reader.start()
        self.send(1, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "core-test", "version": "1"})
        self.assertEqual(self.expect(1)["result"]["protocolVersion"], "2025-06-18")
        self.send(None, "notifications/initialized")

    def stop(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(8)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
            self.fail("bridge did not terminate after EOF")
        finally:
            self.reader.join(1)
            self.proc.stdout.close()
        self.assertEqual(0, self.proc.returncode)

    def send(self, seq, method, **params):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if seq is not None:
            msg["id"] = seq
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()

    def expect(self, seq):
        msg = self.replies.get(timeout=15)
        self.assertEqual(seq, msg["id"])
        self.assertEqual("2.0", msg["jsonrpc"])
        return msg

    def call(self, seq, name, **args):
        self.send(seq, "tools/call", name=name, arguments=args)
        return self.expect(seq)["result"]

    def started(self, seq):
        return json.loads(self.call(seq, "capabilities")["content"][0]["text"])["worker_started"]

    def test_protocol_and_no_worker_until_needed(self):
        self.send(2, "tools/list")
        tools = {tool["name"]: tool for tool in self.expect(2)["result"]["tools"]}
        self.assertIn("since", tools["inspect"]["inputSchema"]["properties"])
        self.assertFalse(self.started(3))
        self.send(4, "tools/call", name="inspect", arguments={"app": "notepad", "since": -1})
        self.assertEqual(-32602, self.expect(4)["error"]["code"])
        bad = self.call(5, "execute", mode="preview", request="sort rows", table={
            "workbook": "Book1", "sheet": "Sheet1", "start": "A1", "source": "A1:D6"})
        self.assertTrue(bad["isError"])
        self.assertFalse(self.started(6))
        result = self.call(7, "execute", mode="preview", request="排序并求和", table={
            "workbook": "Book1", "sheet": "Sheet1", "start": "F1", "source": "A2:D1001",
            "headers": ["a", "b", "c", "d"], "sum_by": 4, "sort_by": 2})
        self.assertFalse(result["isError"], result)
        self.assertEqual("F1:I1002", result["structuredContent"]["range"])
        self.assertEqual("ready", result["structuredContent"]["status"])
        self.assertIn("read_back", result["_meta"]["spacedive/plan"]["stages"])
        self.assertTrue(self.started(8))

    def test_preview_only_discovery_cli_and_client_policy(self):
        example = dict(request="Calculate the output range", table=dict(
            workbook="Book1", sheet="Sheet1", start="F1", source="A2:D1001", sum_by=4))
        r = self.call(2, "excel_preview", **example)
        data = r["structuredContent"]
        self.assertEqual(data["range"], "F1:I1001")
        self.assertEqual(data["sum_cell"], "I1001")
        self.assertIs(data["workbook_accessed"], False)
        self.assertIs(data["verified"], False)
        self.assertFalse(self.started(3))
        def cli(*args, payload=None):
            return subprocess.run([CORE.resolve(), *args], env=self.env, cwd=self.profile, capture_output=True,
                                  input=json.dumps(payload or {}).encode(), timeout=12)
        tools = json.loads(cli("--list").stdout)["tools"]
        request_schemas = {tool["name"]: tool["inputSchema"]["properties"]["request"]
                           for tool in tools if tool["name"] in {"execute", "excel_preview"}}
        self.assertEqual(request_schemas["execute"], request_schemas["excel_preview"])
        self.assertIn("verbatim", request_schemas["execute"]["description"])
        self.assertTrue({"excel_preview", "write_text", "observe", "workflow", "status", "cancel"}
                        .issubset({t["name"] for t in tools}))
        self.assertEqual(data, json.loads(cli("--call", "excel_preview", payload=example).stdout)["structuredContent"])
        self.assertNotEqual(0, cli("--call", "cancel", payload={"task": 1}).returncode)
        policy = self.profile / "spacedive" / "access.json"
        policy.parent.mkdir(exist_ok=True)
        policy.write_text(json.dumps({"clients": {"sdk": {"closed": ["EXCEL.EXE"]}}}), "utf-8")
        self.assertNotEqual(0, cli("--call", "excel_preview", payload=example).returncode)
        self.assertFalse(self.call(4, "excel_preview", **example)["isError"])
        policy.write_text('{"clients":{"other":{"closed":["excel"]}}}', "utf-8")
        self.assertTrue(self.call(5, "excel_preview", **example)["isError"])
        policy.write_text("malformed", "utf-8")
        self.assertTrue(self.call(6, "manual")["isError"])
        self.assertFalse(self.started(7))

    def test_document_preview_and_forged_decision(self):
        args = {"app": "winword", "mode": "preview", "title": "Document1", "text": "本机 😀"}
        self.assertTrue(self.call(2, "write_text", **args, yes=True)["isError"])
        self.assertFalse(self.started(3))
        result = self.call(4, "write_text", **args)
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["characters"], 4)
        self.assertEqual(result["structuredContent"]["status"], "ready")
        self.assertFalse(result["structuredContent"]["saved"])
        self.assertFalse(result["structuredContent"]["verified"])
        self.assertNotIn("本机", str(result))

    def test_status_and_nested_action_denials_require_no_os_access(self):
        self.assertEqual("idle", self.call(2, "status")["structuredContent"]["status"])
        self.assertTrue(self.call(3, "cancel", task=99)["isError"])
        req = {"checks": [{"app": "notepad"}], "request": "Type hello", "background": True,
               "action": {"tool": "do", "arguments": {"commands": 'switch "notepad"'}}}
        self.assertTrue(self.call(4, "workflow", **req)["isError"])
        req["background"] = False
        req["action"]["arguments"]["yes"] = "yes"
        self.assertTrue(self.call(5, "workflow", **req)["isError"])
        self.assertFalse(self.started(6))
        policy = self.profile / "spacedive" / "access.json"
        policy.parent.mkdir(exist_ok=True)
        policy.write_text('{"deny_tools":["observe"]}', "utf-8")
        result = self.call(7, "workflow", checks=[{"app": "notepad"}])
        self.assertEqual("observation_failed", result["structuredContent"]["status"])
        self.assertFalse(self.started(8))

    def test_cancel_retired_worker_cannot_fail_next_request(self):
        self.send("slow", "tools/call", name="manual", arguments={})
        self.send(None, "notifications/cancelled", requestId="slow")
        self.send("count", "ping")
        self.assertEqual({}, self.expect("count")["result"])
        self.assertIn("# Commands", self.call("again", "manual")["content"][0]["text"])
        self.assertTrue(self.started(9))

    def test_busy_and_discovery_are_independent(self):
        self.send(2, "tools/call", name="manual", arguments={})
        self.send(3, "tools/call", name="manual", arguments={})
        self.send(4, "ping")
        self.assertTrue(self.expect(3)["result"]["isError"])
        self.assertEqual({}, self.expect(4)["result"])
        self.assertFalse(self.expect(2)["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
