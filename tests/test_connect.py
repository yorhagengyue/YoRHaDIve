"""Registration tests use isolated homes, synthetic MCP entries and no desktop."""
from __future__ import annotations

import codecs
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import connect as c, connect_ui as ui  # noqa: E402


def put(path: Path, content: bytes):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(content)


class Registration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = home = Path(tmp.name).resolve() / "example user's 文件"
        self.user = c.Profile(home, home / ".codex", home / ".claude", home / ".claude.json",
                              home / "spacedive/agent-links.json")
        self.probe = self.enterContext(patch.object(c, "verify"))

    def apply(self, action, clients, **options):
        return c.manage(action, clients, apply=True, profile=self.user, **options)

    def run_one(self, action, client, expected, **options):
        result, = self.apply(action, client, **options)
        self.assertEqual(result["state"], expected, result)
        return result

    def test_read_only_preview_does_not_create_a_directory_or_probe(self):
        self.assertEqual([r["state"] for r in c.manage(profile=self.user)], ["not_detected"] * len(c.CLIENTS))
        row, = c.manage("connect", ["codex"], profile=self.user)
        self.assertEqual("would_connect", row["state"])
        self.assertFalse(row["changed"])
        self.assertFalse(self.home.exists())
        self.probe.assert_not_called()

    def test_detection_and_idempotent_install_uninstall(self):
        self.user.codex.mkdir(parents=True)
        (self.home / ".cursor").mkdir()
        first = self.apply("connect", None)
        self.assertEqual([r["state"] for r in first], ["connected", "not_detected", "connected", "not_detected"])
        self.assertEqual(1, self.probe.call_count)
        self.assertNotEqual(first[0]["skill"], first[2]["skill"])
        self.assertTrue(Path(first[0]["skill"]).is_relative_to(self.user.codex))
        self.assertTrue(Path(first[2]["skill"]).is_relative_to(self.home / ".cursor"))
        config, skill = self.user.paths("codex")
        self.assertIn("name: spacedive-desktop\n", skill.read_text(encoding="utf8"))
        self.assertEqual(600, tomllib.loads(config.read_text(encoding="utf8"))["mcp_servers"]["spacedive"]["tool_timeout_sec"])
        timestamps = [p.stat().st_mtime_ns for p in (config, skill, self.user.state)]
        again = self.apply("connect", None)
        self.assertEqual([r["state"] for r in again], ["managed", "not_detected", "managed", "not_detected"])
        self.assertFalse(any(r["changed"] for r in again))
        self.assertEqual(timestamps, [p.stat().st_mtime_ns for p in (config, skill, self.user.state)])
        self.run_one("disconnect", "cursor", "disconnected")
        self.assertTrue(skill.is_file())
        self.run_one("disconnect", "codex", "disconnected")
        self.assertFalse(config.exists() or skill.exists() or self.user.state.exists())
        self.run_one("disconnect", "codex", "available")

    def test_exact_roundtrip_including_bom_host_permissions_and_other_servers(self):
        samples = {
            "codex": [b"", b"[mcp_servers]\n", b"# comment\r\n[mcp_servers.other]\r\ncommand='local'\r\n"
                      b"[mcp_servers.other.tools.example]\r\napproval_mode='prompt'"],
            "cursor": [b"{}", b'{  "editor": 12e-1, "mcpServers" : {  }  }  \n',
                       b'{\r\n "mcpServers" : { "other": {"url":"https://example.invalid"} } \r\n}\r\n'],
            "claude": [b'{"projects":{"abc":{"mcpServers":{}}},"locale":"zh"}',
                       b'{ "user": "fake token 1234", "mcpServers": {"other":{"env":{"A":"\\u0042"}}}}\n'],
        }
        for client, examples in samples.items():
            for text in examples:
                for bom in (b"", codecs.BOM_UTF8):
                    with self.subTest(client=client, sample=text, bom=bool(bom)):
                        path, skill = self.user.paths(client)
                        put(path, bom + text)
                        self.run_one("connect", client, "connected")
                        self.assertTrue(skill.exists())
                        self.assertNotIn(b"fake token", self.user.state.read_bytes())
                        self.run_one("disconnect", client, "disconnected")
                        self.assertEqual(path.read_bytes(), bom + text)
                        self.assertFalse(skill.exists())

    def test_preserve_intervening_host_writes(self):
        self.run_one("connect", "claude", "connected")
        path, _ = self.user.paths("claude")
        host = json.loads(path.read_text(encoding="utf8"))
        host["user"] = "123"
        host["mcpServers"] = {"other": {"command": "foo"}, **host["mcpServers"]}
        put(path, json.dumps(host, indent=2).encode())
        self.run_one("disconnect", "claude", "disconnected")
        self.assertEqual({"user": "123", "mcpServers": {"other": {"command": "foo"}}}, json.loads(path.read_bytes()))
        self.run_one("connect", "codex", "connected")
        path, _ = self.user.paths("codex")
        new = b"[mcp_servers.other]\ncommand='x'\n"
        put(path, path.read_bytes() + new)
        self.run_one("disconnect", "codex", "disconnected")
        self.assertEqual(path.read_bytes(), new)

    def test_release_core_routing_boundary(self):
        launcher = self.home / "spacedive-core.exe"
        put(launcher, b"stub")
        entry = {"command": str(launcher), "args": ["--mcp"]}
        for version, supported in [("2.2.2", False), ("2.3.0-beta.1", False), ("2.3", False),
                                   ("invalid", False), ("2.3.0", True), ("2.10.0", True)]:
            with self.subTest(version=version):
                put(self.home / "core-version.txt", (version + "\n").encode("ascii"))
                registered = c._route(entry, "codex", "adaptive")
                args = ["--mcp", "--client", "codex"] if supported else ["--mcp"]
                self.assertEqual(registered["args"], args)
                self.assertEqual(registered["env"], {"SPACEDIVE_ROUTE": "adaptive"})

    def test_prefer_adaptive_prefer_and_restore_all_hosts(self):
        launcher = self.home / "spacedive-core.exe"
        put(launcher, b"stub")
        put(self.home / "runtime/python.exe", b"stub")
        put(self.home / "core-version.txt", b"2.3.0\n")
        for client in c.CLIENTS:
            config, skill = self.user.paths(client)
            original = b"# permissions stay\n" if client == "codex" else b'{"permissions":{"allow":[]}}'
            put(config, original)
            for mode in ["prefer", "adaptive", "prefer"]:
                self.run_one("connect", client, "connected", mode=mode, launcher=launcher)
                self.run_one("connect", client, "managed", mode=mode, launcher=launcher)
                entry = c._parse(client, config.read_text("utf8"))[1]["spacedive"]
                self.assertEqual(entry["args"], ["--mcp", "--client", client])
                self.assertEqual(entry["env"], {"SPACEDIVE_ROUTE": mode})
                row, = c.manage("status", [client], profile=self.user, launcher=launcher)
                self.assertEqual((row["state"], row["mode"]), ("managed", mode))
                if skill:
                    self.assertEqual(skill.is_file(), mode == "prefer")
                else:
                    self.assertEqual(client, "claude-desktop")
                    self.assertFalse(row["skill_managed"])
                    self.assertFalse((config.parent / "skills").exists())
            self.run_one("disconnect", client, "disconnected", launcher=launcher)
            self.assertEqual(config.read_bytes(), original)

    def test_adaptive_read_only_for_an_unrelated_skill(self):
        config, skill = self.user.paths("codex")
        put(skill, b"user-owned")
        put(config, b"[[skills.config]]\nname='spacedive-desktop'\nenabled=false\n")
        self.run_one("connect", "codex", "connected", mode="adaptive")
        self.run_one("connect", "codex", "conflict", mode="prefer")
        self.assertEqual(c.cleanup(self.user), 0)
        self.assertEqual(skill.read_bytes(), b"user-owned")
        self.assertNotIn(b"mcp_servers", config.read_bytes())

    def test_desktop_extension_not_duplicated(self):
        config, skill = self.user.paths("claude-desktop")
        self.assertIsNone(skill)
        put(config.parent / "Claude Extensions" / "local.spacedive" / "manifest.json", b"{}")
        self.run_one("connect", "claude-desktop", "conflict")
        self.assertFalse(config.exists())

    def test_atomic_cleanup_refuses_to_leave_partial_registration(self):
        self.apply("connect", c.CLIENTS)
        desktop, _ = self.user.paths("claude-desktop")
        put(desktop, b'{"mcpServers":{"spacedive":{"command":"custom"}}}')
        self.assertEqual(c.cleanup(self.user), 1)
        for client in c.CLIENTS:
            self.assertTrue(self.user.paths(client)[0].exists())

    def test_preserve_foreign_and_changed_settings_in_each_client(self):
        for client in c.CLIENTS:
            path, _ = self.user.paths(client)
            self.run_one("connect", client, "connected")
            initial = path.read_bytes()
            old = self.user.state.read_bytes()
            self.user.state.unlink()
            self.run_one("connect", client, "external")
            self.run_one("disconnect", client, "external")
            self.assertEqual(path.read_bytes(), initial)
            put(self.user.state, old)
            changed = initial.replace(b"spacedive.mcp", b"my.module")
            self.assertNotEqual(changed, initial)
            put(path, changed)
            self.run_one("connect", client, "conflict")
            self.run_one("disconnect", client, "conflict")
            self.assertEqual(path.read_bytes(), changed)
            put(path, initial)
            self.run_one("disconnect", client, "disconnected")

    def test_changed_skill_and_disabled_or_alias_servers_are_not_overwritten(self):
        path, skill = self.user.paths("codex")
        put(skill, b"someone else")
        self.run_one("connect", "codex", "conflict")
        self.assertFalse(path.exists())
        self.assertEqual(skill.read_bytes(), b"someone else")
        skill.unlink()
        for original in (b"[mcp_servers.spacedive]\ncommand='x'\nenabled=false\n",
                         b"[mcp_servers.other]\ncommand='python'\nargs=['-m', 'spacedive.mcp']\n",
                         b"[[skills.config]]\nname='spacedive-desktop'\nenabled=false\n",
                         b"[plugins.'spacedive@test']\nenabled=true\n"):
            put(path, original)
            self.run_one("connect", "codex", "conflict")
            self.assertEqual(path.read_bytes(), original)
        path.unlink()
        self.run_one("connect", "codex", "connected")
        put(skill, b"manual changes")
        self.run_one("disconnect", "codex", "conflict")
        self.assertEqual(b"manual changes", skill.read_bytes())

    def test_claude_plugin_and_per_project_server_avoid_duplicates(self):
        settings = self.user.claude / "settings.json"
        put(settings, b'{"enabledPlugins":{"spacedive@test":true}}')
        self.run_one("connect", "claude", "conflict")
        self.assertFalse(self.user.claude_json.exists())
        settings.unlink()
        put(self.user.claude_json, b'{"projects":{"example":{"mcpServers":{"spacedive":{"command":"x"}}}}}')
        self.run_one("connect", "claude", "conflict")
        self.probe.assert_not_called()

    def test_bad_configs_are_never_printed_repaired_or_used(self):
        for client, original in (("claude", b'{"fake-secret":"not-json"'),
                                 ("cursor", b'{"fake-secret":1,"fake-secret":2}'),
                                 ("codex", b"[fake-secret\n")):
            path, _ = self.user.paths(client)
            put(path, original)
            result, = self.apply("connect", client)
            self.assertIn(result["state"], {"conflict", "error"})
            self.assertNotIn("fake-secret", str(result))
            self.assertEqual(original, path.read_bytes())
        self.probe.assert_not_called()

    def test_failed_handshake_writes_no_registration(self):
        self.probe.side_effect = c.Conflict("unavailable")
        self.run_one("connect", "cursor", "conflict")
        for path in (*self.user.paths("cursor"), self.user.state):
            self.assertFalse(path.exists())

    def test_error_on_last_write_rolls_back_config_and_skill(self):
        path, skill = self.user.paths("claude")
        original = b'{"user":123}'
        put(path, original)
        write = c._write

        def fail_last(target, before, after):
            if target == self.user.state:
                raise PermissionError()
            write(target, before, after)

        with patch.object(c, "_write", side_effect=fail_last):
            self.run_one("connect", "claude", "error")
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(skill.exists())

    def test_host_edit_between_review_and_commit_is_kept(self):
        path, _ = self.user.paths("codex")
        self.probe.side_effect = lambda _: put(path, b"# host changed this")
        self.run_one("connect", "codex", "conflict")
        self.assertEqual(path.read_bytes(), b"# host changed this")
        self.assertFalse(self.user.state.exists())

    def test_hard_link_kept(self):
        path, _ = self.user.paths("codex")
        put(path, b"# original")
        try:
            (path.parent / "duplicate").hardlink_to(path)
        except OSError:
            self.skipTest("hard links unavailable")
        self.run_one("connect", "codex", "conflict")
        self.assertEqual(path.read_bytes(), b"# original")

    def test_upgrade_is_per_host(self):
        self.apply("connect", c.CLIENTS)
        launcher = self.home / "spacedive-core.exe"
        put(launcher, b"stub")
        self.assertEqual(c._entry(launcher)["args"][:2], ["--mcp", "--dev-worker"])
        put(self.home / "runtime/python.exe", b"stub")
        with patch.object(c, "_skill", return_value=b"new skill"):
            self.run_one("connect", "codex", "connected", launcher=launcher)
            config, skill = self.user.paths("codex")
            entry = tomllib.loads(config.read_text(encoding="utf8"))["mcp_servers"]["spacedive"]
            self.assertEqual(str(launcher), entry["command"])
            self.assertEqual(["--mcp"], entry["args"])
            self.assertEqual(b"new skill", skill.read_bytes())
            cursor_skill = self.user.paths("cursor")[1]
            self.assertNotEqual(cursor_skill.read_bytes(), skill.read_bytes())
            self.run_one("connect", "cursor", "connected")
            self.run_one("disconnect", "codex", "disconnected")
            self.assertFalse(skill.exists())
            self.assertTrue(cursor_skill.exists())
            self.run_one("disconnect", "cursor", "disconnected")
            self.assertFalse(cursor_skill.exists())

    def test_missing_or_broken_managed_components(self):
        self.run_one("connect", "cursor", "connected")
        path, skill = self.user.paths("cursor")
        skill.unlink()
        self.run_one("connect", "cursor", "connected")
        self.assertTrue(skill.exists())
        path.unlink()
        self.run_one("disconnect", "cursor", "disconnected")
        self.assertFalse(skill.exists())

    def test_cli_preview_and_opt_in(self):
        with patch.object(c.Profile, "current", return_value=self.user):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(c.main(["connect", "claude", "--json"]), 0)
            self.assertEqual(json.loads(stdout.getvalue())[0]["state"], "would_connect")
            for argv in (["connect", "--apply"], ["status", "--apply"], ["cleanup"], ["connect", "unknown", "--apply"],
                         ["disconnect", "codex", "--detected", "--apply"]):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    c.main(argv)
        self.assertFalse(self.home.exists())

    def test_check_only_probes_this_installs_unchanged_entry(self):
        self.run_one("connect", "codex", "connected", mode="adaptive")
        self.probe.reset_mock()
        self.probe.return_value = ["manual", "inspect", "execute"]
        row, = c.manage("check", "codex", profile=self.user)
        self.assertTrue(row["verified"])
        self.assertIn("execute", row["tools"])
        self.assertEqual(self.probe.call_args.args[0]["env"]["SPACEDIVE_ROUTE"], "adaptive")
        self.probe.reset_mock()
        put(self.user.paths("codex")[0], b"[mcp_servers.spacedive]\ncommand='changed'\n")
        row, = c.manage("check", "codex", profile=self.user)
        self.assertEqual(row["state"], "conflict")
        self.probe.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows security descriptors")
    def test_preserve_dacl_bytes_and_restore_original_on_permission_failure(self):
        path, _ = self.user.paths("cursor")
        put(path, b"{}")
        descriptor = c._dacl(path)
        self.run_one("connect", "cursor", "connected")
        self.assertEqual(c._dacl(path), descriptor)
        self.run_one("disconnect", "cursor", "disconnected")
        self.assertEqual(c._dacl(path), descriptor)
        preserve = c._preserve_dacl
        def fail_after_replace(target, dacl):
            if target == path:
                raise PermissionError()
            preserve(target, dacl)
        with patch.object(c, "_preserve_dacl", side_effect=fail_after_replace):
            self.run_one("connect", "cursor", "error")
        self.assertEqual(path.read_bytes(), b"{}")
        self.assertEqual(c._dacl(path), descriptor)
        self.assertFalse(list(path.parent.glob(".spacedive-*")))

    def test_uninstaller_ignores_a_separate_installation_and_modified_skills(self):
        self.run_one("connect", "claude", "connected")
        second = self.home / "second"
        put(second / "plugin/skills/desktop/SKILL.md", c._skill())
        with patch.object(c, "ROOT", second):
            self.run_one("connect", "codex", "connected")
            self.run_one("disconnect", "claude", "conflict")
            self.assertEqual(c.cleanup(self.user), 0)
        self.assertFalse(self.user.paths("codex")[0].exists())
        path, skill = self.user.paths("claude")
        self.assertTrue(path.exists() and skill.exists())
        put(skill, b"manual changes")
        self.assertEqual(c.cleanup(self.user), 1)
        self.assertTrue(path.exists())
        self.assertEqual(skill.read_bytes(), b"manual changes")

    def test_two_concurrent_writers_cannot_commit_at_once(self):
        with c._locked(self.user.state):
            self.run_one("connect", "codex", "error")
        self.run_one("connect", "codex", "connected")

    def test_pythonw_dialog_registers_a_console_executable_for_stdio(self):
        runtime = self.home / "runtime"
        with patch.object(c, "ROOT", self.home), patch.object(c, "INSTALLED", True), \
                patch.object(c.sys, "executable", str(runtime / "pythonw.exe")):
            self.assertEqual(str(runtime / "python.exe"), c._entry(None)["command"])
            put(self.home / "spacedive.exe", b"test stub")
            self.assertEqual(str(self.home / "spacedive.exe"), c._entry(None)["command"])
            put(self.home / "spacedive-core.exe", b"test stub")
            self.assertEqual(str(self.home / "spacedive-core.exe"), c._entry(None)["command"])
            self.assertEqual(str(runtime / "python.exe"), c._entry("python")["command"])

    def test_native_dialog_status_check_connect_and_disconnect(self):
        self.user.codex.mkdir(parents=True)
        rows, _, initial = ui.inspect(profile=self.user)
        self.assertNotIn(str(self.home), initial)
        self.assertIn(str(self.home), ui.inspect(profile=self.user, show_paths=True)[2])
        self.probe.assert_not_called()
        self.assertEqual(ui.eligible(rows, c.CLIENTS, "connect"), ["codex"])
        self.assertFalse(ui.eligible(rows, c.CLIENTS, "disconnect"))
        rows, summary, _ = ui.inspect("connect", ["codex"], profile=self.user)
        self.assertIn("已接入 Codex", summary)
        self.assertEqual(ui.eligible(rows, c.CLIENTS, "disconnect"), ["codex"])
        self.assertFalse(ui.eligible(rows, c.CLIENTS, "connect"))
        self.probe.side_effect = c.Conflict("The bundled MCP server did not respond")
        rows, summary, info = ui.inspect("check", profile=self.user)
        self.assertIn("未完成", summary)
        self.assertIn("未通过检查", info)
        self.assertEqual(rows[0]["state"], "managed")
        rows, summary, _ = ui.inspect("disconnect", ["codex"], profile=self.user)
        self.assertIn("已断开 Codex", summary)
        self.assertEqual(rows[0]["state"], "available")

    def test_native_template_has_all_controls_without_opening_a_window(self):
        data = ui.template()
        style, _, count = struct.unpack_from("<IIH", data)
        self.assertEqual(count, 26)
        self.assertFalse(style & 0x10000000)
        for label in [*ui.NAMES.values(), "一键接入", "断开并还原", "复查"]:
            self.assertIn(label.encode("utf-16le"), data)


class Packaging(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows installer")
    def test_downgrades_remain_blocked(self):
        with patch.object(sys, "path", [str(c.ROOT / "installer"), *sys.path]):
            from agent_install import supported_upgrade
        for old, new, allowed in [("2.3.0", "2.3.0", True), ("2.2.2", "2.3.0", True),
                                  ("2.4.0", "2.3.0", False), ("2.10.0", "2.4.0", False),
                                  ("2.3.1", "2.3.0", False), ("2.9.0", "2.10.0", True)]:
            with self.subTest(old=old, new=new):
                self.assertEqual(supported_upgrade({"version": old, "files": {}}, new), allowed)

    def test_manifest_selects_the_runtime_and_keeps_legacy_entry(self):
        with patch.object(sys, "path", [str(c.ROOT / "installer"), *sys.path]):
            import mcpb
        self.assertTrue({"connect_ui", "connect"} <= set(mcpb.reached()))
        legacy = mcpb.manifest([])["server"]
        self.assertEqual("runtime/python.exe", legacy["entry_point"])
        rust = mcpb.manifest([], "2.3.0-alpha.1")
        self.assertEqual("2.3.0-alpha.1", rust["version"])
        self.assertEqual("spacedive-core.exe", rust["server"]["entry_point"])
        self.assertEqual(["--mcp"], rust["server"]["mcp_config"]["args"])
        self.assertEqual("${__dirname}/spacedive-core.exe", rust["server"]["mcp_config"]["command"])

    def test_packaging_rejects_a_core_that_only_lists_but_cannot_run_the_worker(self):
        with patch.object(sys, "path", [str(c.ROOT / "installer"), *sys.path]):
            import core_bundle
        replies = {
            1: {"serverInfo": {"name": "spacedive", "version": "2.3.0-alpha.1"}},
            2: {"tools": [{"name": n} for n in ("look", "do", "manual", "note", "capabilities", "inspect", "execute")]},
            3: {"content": [{"text": '{"runtime":"rust","platform":"windows","worker_started":false}'}]},
            4: {"isError": True, "content": [{"text": "Worker stopped"}]},
        }
        with self.assertRaisesRegex(ValueError, "manual"):
            core_bundle.check(replies)
        replies[4] = {"content": [{"text": "# Commands"}]}
        self.assertEqual(core_bundle.check(replies)[0], "2.3.0-alpha.1")


class Probe(unittest.TestCase):
    @patch.object(c.subprocess, "run")
    def test_only_lists_tools(self, run):
        replies = [
            {"id": 1, "result": {"serverInfo": {"name": "spacedive"}}},
            {"id": 2, "result": {"tools": [{"name": "look"}, {"name": "do"}]}},
        ]
        run.return_value = subprocess.CompletedProcess([], 0, stdout="\n".join(map(json.dumps, replies)))
        c.verify(c._entry(None))
        methods = [json.loads(line)["method"] for line in run.call_args.kwargs["input"].splitlines()]
        self.assertEqual(methods, ["initialize", "notifications/initialized", "tools/list"])
        run.return_value = subprocess.CompletedProcess([], 0, stdout="{}")
        with self.assertRaises(c.Conflict):
            c.verify(c._entry(None))


if __name__ == "__main__":
    unittest.main()
