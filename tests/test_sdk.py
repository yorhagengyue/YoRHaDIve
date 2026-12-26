"""Pure-stdlib SDK protocol tests. The fake Core is a local child. No desktop calls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile


def fake_server():
    """Deliberately reorder, delay, cancel and drop replies over a real pipe."""
    state = {"status": "idle", "writes": 0, "cancelled": 0, "initialized": False}
    batch = []
    waiting = None

    def send(data):
        print(json.dumps({"jsonrpc": "2.0", **data}), flush=True)

    def result(i, data):
        send({"id": i, "result": data})

    def tool(i, value, error=False):
        result(i, {"isError": error, "structuredContent": value, "content": [{"type": "text", "text": json.dumps(value)}]})

    for line in sys.stdin:
        msg = json.loads(line)
        i, method, params = msg.get("id"), msg["method"], msg.get("params", {})
        if method == "initialize":
            result(i, {"serverInfo": {"name": "spacedive", "version": "2.3.0"},
                       "protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}})
        elif method == "notifications/initialized":
            state["initialized"] = True
        elif method == "notifications/cancelled":
            state["cancelled"] += 1
            state["abandoned"] = params["requestId"]
            tool(params["requestId"], {"late": True})
        elif method == "tools/list":
            result(i, {"tools": [{"name": "status"}, {"name": "execute"}]})
        elif method == "tools/call":
            name, args = params["name"], params["arguments"]
            if name == "status":
                tool(i, state)
            elif name == "inspect":
                if args["app"] == "hold":
                    waiting = i
                    state.update(status="running", task=7)
                elif args["app"].startswith("batch"):
                    batch.append((i, args["app"]))
                    if len(batch) == 8:
                        for slot, app in reversed(batch):
                            tool(slot, {"app": app})
                elif args["app"] == "image":
                    result(i, {"content": [{"type": "image", "data": "AA==", "mimeType": "image/png"}]})
                elif args["app"] == "malformed":
                    print("not json", flush=True)
                    return
                elif args["app"] == "invalid":
                    send({"id": i, "error": {"code": -32602, "message": "PRIVATE_SENTINEL"}})
                else:
                    result(i, {"content": [{"type": "text", "text": '{"action":"untrusted"}'}],
                               "_meta": {"spacedive/revision": args.get("since", 0) + 1}})
            elif name == "cancel":
                if args["task"] != state.get("task") or state["status"] != "running":
                    tool(i, {"status": "no_task"}, True)
                else:
                    state.update(status="cancelled", cancelled=state["cancelled"] + 1)
                    tool(i, state)
                    if waiting is not None:
                        tool(waiting, state, True)
                        waiting = None
            elif name == "workflow":
                if args.get("background"):
                    state.update(status="running", task=8)
                    tool(i, state)
                else:
                    tool(i, args)
            elif name in ("execute", "write_text"):
                if args["mode"] == "apply":
                    state["writes"] += 1
                if args.get("request") == "disconnect":
                    return
                if args.get("request") == "timeout":
                    continue
                if args.get("request") == "refuse":
                    tool(i, {"status": "not_run", "reason": "PRIVATE_SENTINEL"}, True)
                    continue
                tool(i, {"name": name, "arguments": args})
            elif name == "manual":
                result(i, {"content": [{"type": "text", "text": "local reference"}]})
            elif name == "observe" and args["app"] == "blockpipe":
                tool(i, {"blocked": True})
                threading.Event().wait(8)
            else:
                tool(i, {"name": name, "arguments": args})


if __name__ == "__main__" and sys.argv[1:] == ["--fake-core"]:
    fake_server()
    raise SystemExit(0)


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk"))
import spacedive_client as sdk  # noqa: E402


class SDK(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def start(self):
        # Only a known test interpreter is executed. Do not inherit session secrets.
        def launch(*_):
            env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "LANG") if k in os.environ}
            return subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--fake-core"],
                                    cwd=self.root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        with patch.object(sdk, "discover", return_value=self.root / "spacedive-core"), patch.object(sdk, "_launch", launch):
            # A clean CI machine may scan a newly spawned Python interpreter.
            # Exercise transport deadlines separately after initialization.
            client = sdk.Spacedive(timeout=25)
            client.timeout = 5
        self.addCleanup(client.close)
        return client

    def test_protocol_initialization_raw_text_and_metadata(self):
        with self.start() as client:
            self.assertTrue(client.status()["initialized"])
            self.assertEqual([t["name"] for t in client.list_tools()], ["status", "execute"])
            self.assertEqual(client.inspect("window", since=2),
                             {"text": '{"action":"untrusted"}', "_meta": {"spacedive/revision": 3}})
            self.assertEqual(client.inspect("image")["content"][0]["type"], "image")
            self.assertIn("content", client.call("manual", raw=True))
            self.assertEqual(client.call("manual")["text"], "local reference")
            self.assertEqual(client.observe("notepad", "OK", wait_ms=250)["arguments"]["control"], "OK")
        with self.assertRaises(sdk.TransportError):
            client.status()
        self.assertIsNotNone(client._proc.poll())

    def test_out_of_order_replies_are_delivered_to_correct_callers(self):
        client = self.start()
        apps = ["batch" + str(i) for i in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(client.inspect, apps))
        self.assertEqual([v["app"] for v in results], apps)

    def test_concurrent_status_and_exact_cancel(self):
        client = self.start()
        with ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(client.inspect, "hold")
            until = time.monotonic() + 3
            while client.status()["status"] != "running":
                self.assertLess(time.monotonic(), until)
            with self.assertRaises(sdk.ToolError):
                client.cancel(9)
            self.assertEqual(client.cancel(7)["status"], "cancelled")
            with self.assertRaises(sdk.ToolError):
                request.result(timeout=2)

    def test_background_checks_deadline_and_resume(self):
        client = self.start()
        task = client.task([{"app": "notepad"}], remember=True)
        self.assertEqual(task.id, 8)
        with self.assertRaises(sdk.CallTimeout):
            task.wait(timeout=.1, interval=.03)
        self.assertEqual(task.status()["status"], "cancelled")
        self.assertEqual(task.resume(), {"resume": 8})
        self.assertEqual(client.workflow(reuse=8), {"reuse": 8})
        self.assertEqual(client.workflow([{"app": "X"}], remember=True)["remember"], True)
        for bad in (0, -2, "1", True, None):
            with self.assertRaises(ValueError):
                client.cancel(bad)

    def test_previews_and_explicit_apply_never_synthesize_approval(self):
        client = self.start()
        table = {"source": "A1:C4"}
        self.assertEqual(client.excel_preview("plan", table)["name"], "excel_preview")
        self.assertEqual(client.excel_preview("plan", {"rows": [[1]]})["arguments"]["mode"], "preview")
        self.assertEqual(client.write_text("Untitled", "hello")["arguments"]["mode"], "preview")
        with self.assertRaises(ValueError):
            client.excel_apply("write", table)
        with self.assertRaises(ValueError):
            client.excel_apply("write", table, confirm=1)
        with self.assertRaises(ValueError):
            client.call("do", {"yes": True}, allow_write=True)
        with self.assertRaises(ValueError):
            client.call("execute", {"mode": "apply"})
        action = {"tool": "do", "arguments": {"yes": True}}
        with self.assertRaises(ValueError):
            client.workflow([{"app": "X"}], request="write", action=action, allow_write=True)
        with self.assertRaises(ValueError):
            client.workflow([{"app": "X"}], request="write", action=action, background=True)
        self.assertEqual(client.status()["writes"], 0)
        sent = client.excel_apply("write", table, confirm=True)
        self.assertEqual(sent["arguments"], {"request": "write", "mode": "apply", "table": table})
        self.assertEqual(client.write_text("New", "hello", apply=True)["arguments"]["mode"], "apply")
        self.assertEqual(client.status()["writes"], 2)

    def test_timeout_cancels_only_that_request_and_late_reply_is_ignored(self):
        client = self.start()
        with self.assertRaises(sdk.CallTimeout) as caught:
            client.excel_apply("timeout", {}, confirm=True, timeout=.1)
        self.assertTrue(caught.exception.may_have_written)
        report = client.status()
        self.assertEqual((report["writes"], report["cancelled"]), (1, 1))
        self.assertEqual(report["abandoned"], caught.exception.request_id)

    def test_word_and_textedit_previews_are_platform_specific(self):
        client = self.start()
        for platform, app in [("win32", "winword"), ("darwin", "com.apple.TextEdit")]:
            with patch.object(sdk.sys, "platform", platform):
                result = client.write_text("Document1", "hello")
                self.assertEqual(result["arguments"], {"app": app, "mode": "preview",
                                                       "title": "Document1", "text": "hello"})
        for invalid in ["", "x\0", "x" * 2049]:
            with self.assertRaises(ValueError):
                client.write_text("Document1", invalid)
        self.assertEqual(client.status()["writes"], 0)

    def test_excel_info_omits_none_and_never_requests_a_write(self):
        client = self.start()
        self.assertEqual(client.excel_info(), {"name": "excel_info", "arguments": {}})
        self.assertEqual(client.excel_info(workbook=None)["arguments"], {})
        self.assertEqual(client.excel_info(workbook="预算.xlsx")["arguments"], {"workbook": "预算.xlsx"})
        with self.assertRaises(ValueError):
            client.excel_info(workbook="")
        self.assertEqual(client.status()["writes"], 0)

    def test_disconnect_does_not_replay_or_restart(self):
        client = self.start()
        with self.assertRaises(sdk.TransportError) as error:
            client.excel_apply("disconnect", {}, confirm=True)
        self.assertTrue(error.exception.may_have_written)
        with self.assertRaises(sdk.TransportError) as error:
            client.excel_apply("again", {}, confirm=True)
        self.assertFalse(error.exception.may_have_written)

    def test_error_details_are_opt_in(self):
        client = self.start()
        with self.assertRaises(sdk.ToolError) as error:
            client.excel_apply("refuse", {}, confirm=True)
        self.assertNotIn("PRIVATE_SENTINEL", str(error.exception))
        self.assertEqual(error.exception.result["status"], "not_run")
        self.assertFalse(error.exception.may_have_written)
        with self.assertRaises(sdk.ProtocolError) as error:
            client.inspect("invalid")
        self.assertEqual(error.exception.error["code"], -32602)
        self.assertNotIn("PRIVATE_SENTINEL", str(error.exception))
        with self.assertRaises(sdk.TransportError):
            client.inspect("malformed")

    def test_blocked_pipe_is_bounded(self):
        client = self.start()
        client.observe("blockpipe")
        started = time.monotonic()
        with self.assertRaises(sdk.CallTimeout):
            client.call("inspect", {"app": "x" * (2 * 1024 * 1024)}, timeout=.1)
        self.assertLess(time.monotonic() - started, 6)
        self.assertIsNotNone(client._proc.poll())

    def test_invalid_requests_do_not_touch_the_session(self):
        client = self.start()
        for timeout in (0, True, float("nan"), float("inf"), -1, threading.TIMEOUT_MAX * 2):
            with self.assertRaises(ValueError):
                client.excel_apply("must not run", {}, confirm=True, timeout=timeout)
        with self.assertRaises(ValueError):
            client.call("inspect", {"app": "x" * sdk._LIMIT})
        self.assertEqual(client.status()["writes"], 0)

    def test_discovery_zip_mac_and_windows(self):
        for platform in ["darwin", "win32"]:
            if platform == "darwin":
                root = self.root / "Spacedive.app/Contents"
                core = root / "MacOS/spacedive-core"
                archive = root / "Resources/sdk.zip"
            else:
                root = self.root / "Programs/spacedive-agent"
                core = root / "spacedive-core.exe"
                archive = root / "sdk.zip"
            archive.parent.mkdir(exist_ok=True, parents=True)
            core.parent.mkdir(exist_ok=True, parents=True)
            core.touch()
            core.chmod(0o700)
            (root / "core-version.txt").write_text("2.3.0", "ascii")
            with patch.object(sdk.sys, "platform", platform), patch.object(sdk, "__file__", str(archive / "spacedive_client.py")):
                self.assertEqual(sdk.discover(), core)
        with self.assertRaises(ValueError):
            sdk.discover("spacedive-core.exe")

    def test_spawn_arguments_and_environment(self):
        exe = self.root / "spacedive-core"
        with patch.dict(os.environ, PRIVATE_SENTINEL="should_not_be_inherited"), patch.object(subprocess, "Popen") as spawn:
            sdk._launch(exe, "adaptive")
        self.assertEqual(spawn.call_args.args[0], [str(exe), "--mcp", "--client", "sdk"])
        self.assertNotIn("PRIVATE_SENTINEL", spawn.call_args.kwargs["env"])
        self.assertEqual(spawn.call_args.kwargs["env"]["SPACEDIVE_ROUTE"], "adaptive")

    def test_import_from_standalone_zip(self):
        archive = self.root / "sdk.zip"
        source = ROOT / "sdk/spacedive_client.py"
        ast.parse(source.read_text("utf8"), feature_version=(3, 9))
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(source, "spacedive_client.py")
        cmd = "import sys;sys.path.insert(0,sys.argv[1]);from spacedive_client import Spacedive"
        subprocess.run([sys.executable, "-I", "-B", "-c", cmd, str(archive)], cwd=self.root, check=True)


if __name__ == "__main__":
    unittest.main()
