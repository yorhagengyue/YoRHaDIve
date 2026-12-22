"""Offline checks for the Codex boundary, model catalog and persistent selection."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from localdive import codex, config, selfset
from localdive.codex import CodexBrain, CodexError, CodexRuntime, _Server
from localdive.config import Config, DEFAULT_MODEL, EFFORT
from localdive.agent import Agent


def entry(name, *, hidden=False, modes=("text", "image"), efforts=("low",)):
    return dict(model=name, hidden=hidden, inputModalities=list(modes),
                supportedReasoningEfforts=[dict(reasoningEffort=e) for e in efforts])


class CodexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / "models.json"
        self.enterContext(patch.object(config, "ROOT", self.root))
        self.enterContext(patch.object(codex, "MODEL_CACHE", self.cache))
        self.cfg = Config.load()
        self.runtime = CodexRuntime(self.cfg)
        self.addCleanup(self.runtime.close)

    def test_clean_install_and_selection_persist(self):
        self.assertEqual((self.cfg.codex_model, EFFORT), ("gpt-6.3-astra", "low"))
        agent = Agent(self.cfg, Mock())
        self.addCleanup(agent.quit)
        self.assertTrue(agent.select_model("gpt-6.1-terra"))
        self.assertEqual(Config.load().codex_model, "gpt-6.1-terra")
        self.assertEqual(agent.brain.model, agent.answers.client.model)
        agent.submit("切到 Astra", "typed")
        self.assertEqual(Config.load().codex_model, DEFAULT_MODEL)
        self.assertFalse(agent.select_model("https://invalid.example"))
        self.assertEqual(Config.load().codex_model, DEFAULT_MODEL)
        for key in ("codex_exe", "codex_model", "codex_fast"):
            with self.assertRaises(ValueError):
                selfset.coerce(key, "test")

    def test_fast_defaults_and_saved_opt_out(self):
        self.assertTrue(self.cfg.codex_fast)
        old = self.root / "config.json"
        old.write_text('{"codex_model": "gpt-6.1-terra", "hotkey_open": "ctrl+f7"}', "utf8")
        cfg = Config.load()
        self.assertTrue(cfg.codex_fast)
        agent = Agent(cfg, Mock())
        self.addCleanup(agent.quit)
        self.assertTrue(agent.select_fast(False))
        loaded = Config.load()
        self.assertFalse(loaded.codex_fast)
        self.assertEqual(loaded.codex_model, "gpt-6.1-terra")
        self.assertEqual(loaded.hotkey_open, "ctrl+f7")
        self.assertIn("标准", agent.model_label)
        with patch.object(Config, "save", side_effect=PermissionError):
            self.assertFalse(agent.select_fast(True))
        self.assertFalse(cfg.codex_fast)
        self.assertFalse(agent.select_fast("fast"))

    def test_widget_speed_does_not_connect_or_touch_the_global_profile(self):
        from localdive import instance
        with (patch.object(instance, "DATA", self.root),
              patch.object(instance, "request") as request,
              patch.object(codex, "_Server") as create):
            self.assertTrue(instance.choose_fast(False))
            self.assertFalse(Config.load().codex_fast)
            self.assertFalse(instance.choose_fast(1))
            request.assert_not_called()
            create.assert_not_called()
            lock = instance.instance_lock()
            self.assertTrue(lock.tryLock(0))
            try:
                request.return_value = "selected"
                self.assertTrue(instance.choose_fast(True))
                request.assert_called_once_with("speed:fast", timeout=600)
                self.assertFalse(Config.load().codex_fast)
            finally:
                lock.unlock()
        with self.assertRaises(ValueError):
            instance.request("speed:ultrafast")

    def test_speed_catalog_does_not_guess_from_the_model_id(self):
        fast = entry("one") | {"serviceTiers": [{"id": "priority", "name": "Fast"}]}
        legacy = entry("two") | {"additionalSpeedTiers": ["fast"]}
        other = entry("three") | {"serviceTiers": [{"id": "ultrafast"}], "additionalSpeedTiers": ["fast"]}
        hidden = entry("hidden", hidden=True) | {"serviceTiers": [{"id": "fast"}]}
        server = Mock()
        server.rpc.side_effect = [{"data": [fast, hidden], "nextCursor": "next"},
                                  {"data": [entry(DEFAULT_MODEL), legacy, other]}]
        models = set()
        self.assertEqual(_Server.models(server, lambda: None, fast_models=models),
                         (DEFAULT_MODEL, "one", "two", "three"))
        self.assertEqual(models, {"one", "two"})
        self.assertTrue(codex.offers_fast({"serviceTiers": [{"id": "fast"}]}))

    def test_fast_requires_matching_service_tier_before_prompt(self):
        server = Mock(work="temp")
        data = dict(model=DEFAULT_MODEL, modelProvider="openai", reasoningEffort=EFFORT,
                    thread=dict(ephemeral=True, id="t"), sandbox=dict(type="readOnly"))
        for active, ack, ok in [(True, "priority", True), (True, "fast", True), (True, "default", False),
                                (True, None, False), (True, "ultrafast", False),
                                (False, "default", True), (False, "priority", False)]:
            with self.subTest(fast=active, ack=ack):
                server.rpc.return_value = data | {"serviceTier": ack}
                if ok:
                    self.assertEqual(_Server.start(server, DEFAULT_MODEL, EFFORT, "A", Mock(), fast=active), "t")
                else:
                    with self.assertRaisesRegex(CodexError, "速度档"):
                        _Server.start(server, DEFAULT_MODEL, EFFORT, "A", Mock(), fast=active)
                params = server.rpc.call_args.args[1]
                self.assertEqual(params["serviceTier"], "fast" if active else "default")
                self.assertEqual(params["config"]["model_reasoning_effort"], "low")
                self.assertNotIn("input", params)

    def test_default_qa_and_planner_use_fast_and_drop_old_speed_context(self):
        server = Mock()
        server.proc.poll.return_value = None
        def models(check, *, fast_models):
            fast_models.add(DEFAULT_MODEL)
            return (DEFAULT_MODEL, "plain")
        server.models.side_effect = models
        server.start.side_effect = ("qa-fast", "qa-normal", "plan-fast", "qa-fallback")
        server.complete.return_value = "ok"
        self.runtime.server = server
        qa = CodexBrain(self.runtime, "question", qa=True)
        planner = CodexBrain(self.runtime, "planner")
        text = {"role": "user", "content": "test"}
        for brain, prefer, model, want in (
            (qa, True, DEFAULT_MODEL, True), (qa, False, DEFAULT_MODEL, False),
            (planner, True, DEFAULT_MODEL, True), (qa, True, "plain", False),
        ):
            self.cfg.codex_fast = prefer
            self.cfg.codex_model = model
            self.assertEqual(list(brain.live([text, text])), ["ok"])
            self.assertIs(server.start.call_args.kwargs["fast"], want)
            self.assertEqual(server.start.call_args.args[:2], (model, "low"))
            self.assertFalse(brain.last_stats["reused"])
        self.assertEqual(server.start.call_count, 4)
        self.assertIs(self.runtime.supports_fast("plain"), False)
        self.assertTrue(self.cfg.codex_fast)

    def test_widget_selects_while_off_without_starting_codex(self):
        from localdive import instance
        with (patch.object(instance, "DATA", self.root),
              patch.object(instance, "request") as request,
              patch.object(codex, "_Server") as create):
            self.assertTrue(instance.choose_model("gpt-6.1-terra"))
            self.assertEqual(Config.load().codex_model, "gpt-6.1-terra")
            self.assertFalse(instance.choose_model("made-up-model"))
            request.assert_not_called()
            create.assert_not_called()
        self.assertFalse((self.root / "localdive.lock").exists())

    def test_setting_io_failure_preserves_current_choice(self):
        agent = Agent(self.cfg, Mock())
        self.addCleanup(agent.quit)
        with patch.object(Config, "save", side_effect=PermissionError):
            self.assertFalse(agent.select_model("gpt-6.1-terra"))
        self.assertEqual(self.cfg.codex_model, DEFAULT_MODEL)

    def test_legacy_settings_are_not_routes(self):
        path = self.root / "config.json"
        path.write_text(json.dumps(dict(brain="local", cloud_model="legacy", cloud_vision="off",
                                        presets={"old": {"cloud_model": "legacy", "codex_exe": "wrong"}},
                                        hotkey_open="ctrl+shift+l")), "utf-8")
        cfg = Config.load()
        self.assertTrue(cfg.codex_paused)
        self.assertEqual(cfg.vision, "off")
        self.assertEqual(cfg.codex_model, DEFAULT_MODEL)
        cfg.save()
        clean = json.loads(path.read_text("utf-8"))
        self.assertEqual(clean["hotkey_open"], "ctrl+shift+l")
        self.assertNotIn("cloud_model", clean)
        self.assertEqual(clean["presets"]["old"], {})
        path.write_text(json.dumps(dict(cloud_provider="codex", cloud_model="gpt-6.1-terra")), "utf-8")
        self.assertEqual(Config.load().codex_model, "gpt-6.1-terra")

    def test_paginated_model_list_and_offline_cache(self):
        server = Mock()
        server.rpc.side_effect = [
            {"data": [entry("gpt-other"), entry("hidden", hidden=True), entry("no-low", efforts=["high"]),
                      entry("text-only", modes=["text"]), entry("invalid/model")], "nextCursor": "next"},
            {"data": [entry("gpt-other"), entry(DEFAULT_MODEL), entry("gpt-6.1-terra")]},
        ]
        self.assertEqual(_Server.models(server, lambda: None), (*codex.STARTER_MODELS, "gpt-other"))
        self.assertFalse(server.rpc.call_args.args[1]["includeHidden"])
        self.assertEqual(server.rpc.call_args.args[1]["cursor"], "next")
        self.runtime.server = server
        server.proc.poll.return_value = None
        server.models.return_value = (DEFAULT_MODEL, "gpt-other")
        self.runtime.refresh()
        self.assertEqual(codex.cached_models(), (DEFAULT_MODEL, "gpt-other"))
        self.assertEqual(json.loads(self.cache.read_text("utf-8")), [DEFAULT_MODEL, "gpt-other"])
        self.cache.write_text("{", "utf-8")
        self.assertEqual(codex.cached_models(), codex.STARTER_MODELS)

    def test_anonymous_or_key_only_sign_in_is_rejected(self):
        for account in (None, {"type": "apiKey"}):
            child = Mock(stdout=io.BytesIO())
            with (patch.object(codex, "DATA", self.root),
                  patch.object(codex.subprocess, "Popen", return_value=child),
                  patch.object(_Server, "send"),
                  patch.object(_Server, "rpc", side_effect=[{}, {"account": account}]) as rpc):
                with self.assertRaisesRegex(CodexError, "ChatGPT"):
                    _Server("mock", lambda: None)
                self.assertEqual(rpc.call_args.args[0], "account/read")
                child.stdin.close.assert_called_once()

    def test_paused_blocks_every_request(self):
        self.cfg.codex_paused = True
        with patch.object(codex, "_Server") as create:
            with self.assertRaises(CodexError):
                list(CodexBrain(self.runtime, "test").live([{"content": "test"}]))
            create.assert_not_called()

    def test_missing_model_sends_no_prompt_or_image(self):
        server = Mock()
        server.proc.poll.return_value = None
        server.models.return_value = ("gpt-other",)
        self.runtime.server = server
        with self.assertRaises(CodexError):
            list(CodexBrain(self.runtime, "test").live([{"content": "test", "images": ["private"]}]))
        server.start.assert_not_called()
        server.complete.assert_not_called()
        self.assertIsNone(self.runtime.server)

    def test_model_and_sandbox_are_checked_before_turn(self):
        server = Mock(work="temp")
        valid = dict(model=DEFAULT_MODEL, modelProvider="openai", reasoningEffort=EFFORT,
                     thread=dict(ephemeral=True, id="thread"), sandbox=dict(type="readOnly"))
        server.rpc.return_value = valid
        self.assertEqual(_Server.start(server, DEFAULT_MODEL, EFFORT, "A\nB", lambda: None), "thread")
        params = server.rpc.call_args.args[1]
        self.assertFalse(params["allowProviderModelFallback"])
        self.assertTrue(params["ephemeral"])
        self.assertEqual(params["environments"], [])
        for mismatch in (dict(model="wrong"), dict(reasoningEffort="high"), dict(modelProvider="other"),
                         dict(thread={"ephemeral": False}), dict(sandbox={"type": "workspaceWrite"})):
            server.rpc.return_value = {**valid, **mismatch}
            with self.assertRaises(CodexError):
                _Server.start(server, DEFAULT_MODEL, EFFORT, "A\nB", lambda: None)

    def test_reroute_or_tool_never_yields_a_plan(self):
        for event in [dict(method="model/rerouted"),
                      dict(method="item/started", params=dict(item=dict(type="commandExecution")))]:
            server = Mock()
            server.rpc.return_value = {"turn": {"id": "turn"}}
            server.receive.return_value = event
            with self.assertRaises(CodexError):
                _Server.complete(server, "thread", DEFAULT_MODEL, EFFORT, dict(content="test"), lambda: None, None)

    def test_timeout_or_cancel_discards_transport(self):
        for error in (TimeoutError, codex._Cancelled):
            server = Mock()
            server.proc.poll.return_value = None
            server.models.return_value = (DEFAULT_MODEL,)
            server.complete.side_effect = error
            self.runtime.server = server
            brain = CodexBrain(self.runtime, "test")
            if error is TimeoutError:
                with self.assertRaises(TimeoutError):
                    list(brain.live([{"content": "test"}]))
            else:
                self.assertEqual(list(brain.live([{"content": "test"}])), [])
            self.assertIsNone(self.runtime.server)
            server.close.assert_called_once_with(force=True)

    def test_qa_context_never_reused_by_planner(self):
        server = Mock()
        server.proc.poll.return_value = None
        server.models.return_value = (DEFAULT_MODEL,)
        server.start.side_effect = ("answer", "plan")
        server.complete.return_value = "done"
        self.runtime.server = server
        answer = CodexBrain(self.runtime, "question", qa=True)
        plan = CodexBrain(self.runtime, "planner")
        text = {"role": "user", "content": "test"}
        list(answer.live([text]))
        list(answer.live([text, text]))
        self.assertEqual(answer.last_stats["reused"], 1)
        list(plan.live([text]))
        self.assertEqual(plan.last_stats["reused"], 0)
        self.assertEqual(server.start.call_count, 2)
        self.assertIsNone(server.complete.call_args.args[-1])


if __name__ == "__main__":
    unittest.main()
