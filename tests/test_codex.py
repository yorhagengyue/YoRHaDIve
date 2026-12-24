"""Offline checks for the Codex boundary, model catalog, persistent selection and the streaming link.

The link is tested against FakeCodex, which speaks the app-server's own protocol in this process.
The order of its events was copied from a real `codex app-server` 0.179.0."""
from __future__ import annotations

import io
import json
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from spacedive import codex, config, selfset
from spacedive.agent import Agent
from spacedive.codex import CodexBrain, CodexError, CodexRuntime, _Server
from spacedive.commands import whole_commands
from spacedive.config import Config, DEFAULT_MODEL, EFFORT


def entry(name, *, hidden=False, modes=("text", "image"), efforts=("low",), tiers=()):
    return dict(model=name, hidden=hidden, inputModalities=list(modes), serviceTiers=[dict(id=t) for t in tiers],
                supportedReasoningEfforts=[dict(reasoningEffort=e) for e in efforts])


def ask(text, *earlier, **more):
    return [*earlier, dict(role="user", content=text, **more)]


def said(text):
    return dict(role="assistant", content=text)


def wait_for(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("did not happen in time")
        time.sleep(0.005)


class Pipe:
    """stdout of the fake process: lines until None."""

    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        return iter(self.lines.get, None)

    def close(self):
        pass


class FakeCodex:
    """Stands in for subprocess.Popen. `play` is called with each new turn; a test can go on
    sending events later. Turns are numbered turn1, turn2 and threads thread1, thread2."""

    def __init__(self, play=None):
        self.play = play or (lambda turn: turn.reply("done"))
        self.stdout, self.stdin = Pipe(), self
        self.sent, self.turns = [], []
        self.threads = 0
        self.code = None
        self.confirms = True            # answers turn/interrupt
        self.steers = True              # accepts turn/steer
        self.tiers = {"fast": "priority"}               # what it calls the tier that was asked for
        self.fast = {DEFAULT_MODEL, "gpt-6.1-terra"}    # the models that have Fast
        self.models = [DEFAULT_MODEL, "gpt-6.1-terra"]

    # process
    def poll(self):
        return self.code

    def terminate(self):
        if self.code is None:
            self.code = 1
            self.stdout.lines.put(None)

    kill = terminate

    def wait(self, timeout=None):
        self.terminate()
        return self.code

    def flush(self):
        pass

    def close(self):
        pass

    # protocol
    def emit(self, method, **params):
        self.stdout.lines.put(json.dumps({"method": method, "params": params}).encode())

    def write(self, data):
        msg = json.loads(data)
        method, p = msg.get("method"), msg.get("params") or {}
        self.sent.append((method, p))
        if "id" not in msg or method is None:
            return
        after = None
        if method == "account/read":
            result = {"account": {"type": "chatgpt"}}
        elif method == "model/list":
            result = {"data": [entry(m, tiers=("priority",) if m in self.fast else ()) for m in self.models]}
        elif method == "thread/start":
            self.threads += 1
            result = dict(model=p["model"], modelProvider="openai", sandbox=dict(type="readOnly"),
                          reasoningEffort=p["config"]["model_reasoning_effort"],
                          serviceTier=self.tiers.get(p["serviceTier"], p["serviceTier"]),
                          thread=dict(id=f"thread{self.threads}", ephemeral=True))
        elif method == "turn/start":
            turn = FakeTurn(self, p["threadId"], f"turn{len(self.turns) + 1}", p["input"])
            self.turns.append(turn)
            result, after = {"turn": {"id": turn.id}}, lambda: self.play(turn)
        elif method == "turn/interrupt":
            if not self.confirms:
                return
            turn = next(t for t in self.turns if t.id == p["turnId"])
            result, after = {}, lambda: turn.end("interrupted")
        elif method == "turn/steer":
            if not self.steers:
                self.stdout.lines.put(json.dumps({"id": msg["id"], "error": {"code": -32600}}).encode())
                return
            turn = self.turns[-1]
            result = {"turnId": turn.id}
            after = lambda: turn.event("item/started", item=dict(type="userMessage", id="u2",
                                                                 clientId=p["clientUserMessageId"]))
        else:
            result = {}
        self.stdout.lines.put(json.dumps({"id": msg["id"], "result": result}).encode())
        if after:
            after()

    def asked(self, method):
        return [p for m, p in self.sent if m == method]


class FakeTurn:
    def __init__(self, server, thread, id, inputs):
        self.server, self.thread, self.id, self.inputs = server, thread, id, inputs
        self.text = inputs[0]["text"]

    def event(self, method, **params):
        self.server.emit(method, threadId=self.thread, turnId=self.id, **params)

    def start(self, item="m1", phase="final_answer", type="agentMessage"):
        self.event("item/started", item=dict(id=item, type=type, phase=phase))

    def say(self, *deltas, item="m1"):
        for delta in deltas:
            self.event("item/agentMessage/delta", itemId=item, delta=delta)

    def finish(self, text, item="m1", phase="final_answer"):
        self.event("item/completed", item=dict(id=item, type="agentMessage", phase=phase, text=text))

    def usage(self, last, total):
        names = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens")
        self.event("thread/tokenUsage/updated", tokenUsage=dict(
            last=dict(zip(names, last)), total=dict(zip(names, total)), modelContextWindow=258400))

    def end(self, status="completed"):
        self.server.emit("turn/completed", threadId=self.thread, turn=dict(id=self.id, status=status, items=[]))

    def reply(self, text):
        self.start()
        self.say(text)
        self.finish(text)
        self.end()


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / "models.json"
        self.enterContext(patch.object(config, "ROOT", self.root))
        self.enterContext(patch.object(codex, "MODEL_CACHE", self.cache))
        self.enterContext(patch.object(codex, "DATA", self.root))
        self.enterContext(patch.object(codex, "executable", lambda preferred="": "fake"))
        self.popen = self.enterContext(patch.object(codex.subprocess, "Popen",
                                                    side_effect=AssertionError("the real Codex must not start")))
        self.cfg = Config.load()
        self.runtime = CodexRuntime(self.cfg)
        self.addCleanup(self.runtime.close)


class CodexTests(Base):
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
        from spacedive import instance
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
                                (False, "default", True), (False, None, True), (False, "priority", False)]:
            with self.subTest(fast=active, ack=ack):
                server.rpc.return_value = data | {"serviceTier": ack}
                if ok:
                    thread = _Server.start(server, DEFAULT_MODEL, "A", active, Mock())
                    self.assertEqual((thread.id, thread.tier), ("t", ack or ""))
                else:
                    with self.assertRaisesRegex(CodexError, "速度档"):
                        _Server.start(server, DEFAULT_MODEL, "A", active, Mock())
                params = server.rpc.call_args.args[1]
                self.assertEqual(params["serviceTier"], "fast" if active else "default")
                self.assertEqual(params["config"]["model_reasoning_effort"], "low")
                self.assertNotIn("input", params)

    def test_widget_selects_while_off_without_starting_codex(self):
        from spacedive import instance
        with (patch.object(instance, "DATA", self.root),
              patch.object(instance, "request") as request,
              patch.object(codex, "_Server") as create):
            self.assertTrue(instance.choose_model("gpt-6.1-terra"))
            self.assertEqual(Config.load().codex_model, "gpt-6.1-terra")
            self.assertFalse(instance.choose_model("made-up-model"))
            request.assert_not_called()
            create.assert_not_called()
        self.assertFalse((self.root / "spacedive.lock").exists())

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
        server = Mock(dead=False)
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
            with (patch.object(codex.subprocess, "Popen", return_value=child),
                  patch.object(_Server, "send"),
                  patch.object(_Server, "rpc", side_effect=[{}, {"account": account}]) as rpc):
                with self.assertRaisesRegex(CodexError, "ChatGPT"):
                    _Server("mock", lambda: None)
                self.assertEqual(rpc.call_args.args[0], "account/read")
                child.stdin.close.assert_called_once()

    def test_model_and_sandbox_are_checked_before_turn(self):
        server = Mock(work="temp")
        valid = dict(model=DEFAULT_MODEL, modelProvider="openai", reasoningEffort=EFFORT, serviceTier=None,
                     thread=dict(ephemeral=True, id="thread"), sandbox=dict(type="readOnly"))
        server.rpc.return_value = valid
        thread = _Server.start(server, DEFAULT_MODEL, "A\nB", False, lambda: None)
        self.assertEqual((thread.id, thread.tier), ("thread", ""))
        params = server.rpc.call_args.args[1]
        self.assertFalse(params["allowProviderModelFallback"])
        self.assertTrue(params["ephemeral"])
        self.assertEqual(params["environments"], [])
        for mismatch in (dict(model="wrong"), dict(reasoningEffort="high"), dict(modelProvider="other"),
                         dict(thread={"ephemeral": False}), dict(sandbox={"type": "workspaceWrite"})):
            server.rpc.return_value = {**valid, **mismatch}
            with self.assertRaises(CodexError):
                _Server.start(server, DEFAULT_MODEL, "A\nB", False, lambda: None)


class LinkTests(Base):
    def setUp(self):
        super().setUp()
        self.fakes = []
        self.play = self.tiers = None
        self.popen.side_effect = self.launch
        self.brain = CodexBrain(self.runtime, "Planner.\nPlan.")
        self.answers = CodexBrain(self.runtime, "Answers.\nAnswer.", qa=True)

    def launch(self, *args, **kwargs):
        self.fakes.append(FakeCodex(lambda turn: self.play(turn) if self.play else turn.reply("done")))
        if self.tiers:
            self.fake.tiers = self.tiers
        return self.fakes[-1]

    @property
    def fake(self):
        return self.fakes[-1]

    def connect(self):
        """As at the app's start: the model list, then a spare thread for each brain."""
        self.runtime.refresh()
        wait_for(lambda: len(self.runtime.spares) == 2)

    # ---- streaming

    def test_a_line_is_yielded_while_the_rest_is_being_written(self):
        self.play = lambda turn: (turn.start(), turn.say('cli', 'ck "A" #1', '\nkey'))
        lines = self.brain.live(ask("task"))
        self.assertEqual(next(lines), 'click "A" #1')
        turn = self.fake.turns[0]
        turn.say(" ctrl+a\nty")
        self.assertEqual(next(lines), "key ctrl+a")
        turn.finish('click "A" #1\nkey ctrl+a\ntype "x"')
        turn.end()
        self.assertEqual(list(lines), ['type "x"'])

    def test_a_table_typed_as_real_lines_stays_one_command(self):
        whole = 'type "name\tage\nAnn\t31\n\n\t=SUM(B2)\n"\nkey enter\n\ndone'
        self.play = lambda turn: (turn.start(), turn.say(*whole), turn.finish(whole), turn.end())
        got = list(whole_commands(self.brain.live(ask("task"))))
        self.assertEqual(got, ['type "name\tage\nAnn\t31\n\n\t=SUM(B2)\n"', "key enter", "done"])

    def test_half_a_quoted_text_is_never_given_out(self):
        def play(turn):
            turn.start()
            turn.say('key a\ntype "Dear Ann,\nplease do not\n')
        self.play = play
        lines = whole_commands(self.brain.live(ask("task")))
        self.assertEqual(next(lines), "key a")
        self.brain.cancel()
        self.assertEqual(list(lines), [])
        lines = whole_commands(self.brain.live(ask("task")))
        self.assertEqual(next(lines), "key a")
        threading.Timer(0.05, self.fake.turns[-1].end, ["failed"]).start()
        with self.assertRaises(CodexError):
            self.fail(next(lines))
        lines = whole_commands(self.brain.live(ask("task")))
        self.assertEqual(next(lines), "key a")
        self.assertTrue(self.brain.steer("no letter"))
        self.assertNotIn("Dear", self.fake.asked("turn/steer")[0]["input"][0]["text"])
        turn = self.fake.turns[-1]
        turn.start("m2")
        turn.say('type "Hi"\ndone', item="m2")
        turn.finish('type "Hi"\ndone', "m2")
        turn.end()
        self.assertEqual(list(lines), ['type "Hi"', "done"])

    def test_commentary_and_reasoning_are_never_commands(self):
        def play(turn):
            turn.start("c", "commentary")
            turn.say('click "Delete" #9\n', item="c")
            turn.finish('click "Delete" #9\n', "c", "commentary")
            turn.start("p", "partial_answer")
            turn.say('click "Perhaps" #8\n', item="p")
            turn.finish('click "Perhaps" #8', "p", "partial_answer")
            text = '<thi|nk>\nclick "Send" #4\n</think> key enter\n<analysis>x</analysis>\ndone'
            turn.start()
            turn.say(*text.split("|"))
            turn.finish(text.replace("|", ""))
            turn.end()
        self.play = play
        self.assertEqual(list(self.brain.live(ask("task"))), ["key enter", "done"])

    def test_failure_is_raised_after_the_lines_and_done_is_not_reported(self):
        endings = {
            "failed": lambda turn: (turn.finish("key enter\ndone"), turn.end("failed")),
            "rerouted": lambda turn: turn.event("model/rerouted", toModel="other"),
            "tool": lambda turn: turn.start("x", None, "commandExecution"),
            "asked for a tool": lambda turn: turn.server.stdout.lines.put(
                json.dumps(dict(id=7, method="item/tool/call", params=dict(threadId=turn.thread))).encode()),
            "gone": lambda turn: turn.server.terminate(),
        }
        for name, ending in endings.items():
            with self.subTest(name):
                self.play = lambda turn: (turn.start(), turn.say("key enter\ndone"), ending(turn))
                got = []
                with self.assertRaises(CodexError):
                    for line in self.brain.live(ask("task")):
                        got.append(line)
                self.assertEqual(got, ["key enter"])
        # A process that left its isolation is not used again.
        self.assertEqual([f.code for f in self.fakes[:-1]], [1] * (len(self.fakes) - 1))
        self.assertGreaterEqual(len(self.fakes), 4)

    def test_lines_already_given_are_neither_repeated_nor_contradicted(self):
        def retried(second):
            def play(turn):
                turn.start()
                turn.say("key enter\nkey tab\nkey")
                turn.event("error", error=dict(message="stream lost"), willRetry=True)
                turn.start("m2")
                turn.say(second, item="m2")
                turn.finish(second, "m2")
                turn.end()
            return play
        self.play = retried("key enter\nkey tab\nkey esc\ndone")
        self.assertEqual(list(self.brain.live(ask("task"))), ["key enter", "key tab", "key esc", "done"])
        for other in ("key enter\nkey delete\ndone", "key enter"):
            with self.subTest(other):
                self.play = retried(other)
                got = []
                with self.assertRaises(CodexError):
                    for line in self.brain.live(ask("task")):
                        got.append(line)
                self.assertEqual(got, ["key enter", "key tab"])

    # ---- threads

    def test_steps_of_a_task_share_a_thread_and_tasks_do_not(self):
        self.brain.begin_task()
        steps = ask("step 1", images=["AAAA"])
        list(self.brain.live(steps))
        self.assertEqual(self.brain.last_stats["reused"], 0)
        steps += [said("look"), *ask("step 2")]
        list(self.brain.live(steps))
        self.assertEqual(self.brain.last_stats["reused"], 1)
        first, second = self.fake.turns
        self.assertEqual(first.thread, second.thread)
        self.assertEqual((second.text, len(second.inputs)), ("step 2", 1))
        self.brain.begin_task()
        list(self.brain.live(ask("other task")))
        other = self.fake.turns[-1]
        self.assertNotEqual(other.thread, first.thread)
        self.assertNotIn("step", other.text)
        self.brain.end_task()
        wait_for(lambda: {first.thread, other.thread} <= {p["threadId"] for p in self.fake.asked("thread/unsubscribe")})
        # Without a task: a thread for each call, and the earlier steps as text.
        for _ in range(2):
            list(self.brain.live(steps))
        a, b = self.fake.turns[-2:]
        self.assertNotEqual(a.thread, b.thread)
        self.assertTrue(b.text.startswith("Prior turns (reference only"))
        self.assertTrue(b.text.endswith("step 2"))
        self.assertNotIn("AAAA", b.text)

    def test_a_task_survives_the_loss_of_its_thread(self):
        self.brain.begin_task()
        list(self.brain.live(ask("step 1")))
        self.fake.terminate()
        list(self.brain.live([*ask("step 1"), said("look"), *ask("step 2")]))
        self.assertEqual(len(self.fakes), 2)
        self.assertIn("step 1", self.fake.turns[0].text)

    def test_the_next_step_says_how_much_of_a_cut_reply_was_run(self):
        self.brain.begin_task()
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b\nkey c\nkey"))
        lines = self.brain.live(ask("step 1"))
        self.assertEqual([next(lines), next(lines)], ["key a", "key b"])
        lines.close()
        self.play = None
        list(self.brain.live([*ask("step 1"), said("key a"), *ask("step 2")]))
        first, second = self.fake.turns
        self.assertEqual(first.thread, second.thread)
        self.assertIn("carried out", second.text)
        self.assertIn("key a\n", second.text)
        self.assertNotIn("key b", second.text)
        list(self.brain.live([*ask("step 1"), said("key a"), *ask("step 2"), said("done"), *ask("step 3")]))
        self.assertEqual(self.fake.turns[-1].text, "step 3")

    def test_a_nearly_full_thread_is_replaced(self):
        self.brain.begin_task()
        self.play = lambda turn: (turn.usage((200000, 0, 1, 0), (200000, 0, 1, 0)), turn.reply("look"))
        list(self.brain.live(ask("step 1")))
        list(self.brain.live([*ask("step 1"), said("look"), *ask("step 2")]))
        first, second = self.fake.turns
        self.assertNotEqual(first.thread, second.thread)
        self.assertIn("step 1", second.text)

    def test_a_spare_thread_is_ready_and_follows_the_settings(self):
        self.connect()
        spare = self.runtime.spares[False]
        started = len(self.fake.asked("thread/start"))
        self.assertEqual(list(self.brain.live(ask("task"))), ["done"])
        self.assertEqual(self.fake.turns[0].thread, spare.id)
        wait_for(lambda: self.runtime.spares.get(False))          # and one for the next request
        self.assertEqual(len(self.fake.asked("thread/start")), started + 1)
        changes = (lambda: setattr(self.cfg, "codex_model", "gpt-6.1-terra"),
                   lambda: setattr(self.brain, "system", "Planner.\nOther."),
                   lambda: setattr(self.cfg, "codex_fast", False))
        for change in changes:
            old = self.runtime.spares[False]
            change()
            self.brain.prepare()
            wait_for(lambda: self.runtime.spares.get(False) not in (None, old))
            self.assertIn({"threadId": old.id}, self.fake.asked("thread/unsubscribe"))
        wanted = self.fake.asked("thread/start")[-1]
        self.assertEqual((wanted["model"], wanted["developerInstructions"], wanted["serviceTier"]),
                         ("gpt-6.1-terra", "Other.", "default"))
        # An outdated spare is not used even if nobody asked for a new one.
        self.brain.system = "Planner.\nThird."
        list(self.brain.live(ask("task")))
        number = int(self.fake.turns[-1].thread.removeprefix("thread"))
        self.assertEqual(self.fake.asked("thread/start")[number - 1]["developerInstructions"], "Third.")
        # Nor one that has waited so long that its connection may be gone.
        wait_for(lambda: self.runtime.spares.get(False))
        old = self.runtime.spares[False]
        old.born -= codex.SPARE_S
        list(self.brain.live(ask("task")))
        self.assertNotEqual(self.fake.turns[-1].thread, old.id)
        self.assertIn({"threadId": old.id}, self.fake.asked("thread/unsubscribe"))

    def test_no_spare_before_the_first_connection_or_while_paused(self):
        self.brain.prepare()
        self.brain.begin_task()
        self.brain.end_task()
        time.sleep(0.05)
        self.assertEqual(self.fakes, [])
        self.connect()
        self.cfg.codex_paused = True
        self.brain.system = "Planner.\nOther."
        before = len(self.fake.sent)
        self.brain.prepare()
        time.sleep(0.05)
        self.assertEqual(len(self.fake.sent), before)
        with self.assertRaises(CodexError):
            list(self.brain.live(ask("task")))
        self.assertEqual(self.fake.turns, [])

    # ---- cancelling

    def test_cancel_keeps_the_process_and_no_late_event_reaches_the_next_turn(self):
        self.brain.begin_task()
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b\nkey"))
        lines = self.brain.live(ask("step 1"))
        self.assertEqual(next(lines), "key a")
        self.brain.cancel()
        self.assertEqual(list(lines), [])
        old = self.fake.turns[0]
        self.assertEqual(self.fake.asked("turn/interrupt"), [dict(threadId=old.thread, turnId=old.id)])
        old.say(" delete\n")                       # between the turns

        def play(turn):                            # and all through the next one, on the same thread
            old.start()
            turn.start("n1")
            old.say('click "Send" #1\n')
            turn.say("key x\nkey", item="n1")
            old.finish('click "Send" #1\ndone')
            old.usage((1, 1, 1, 1), (1, 1, 1, 1))
            old.end()
            old.event("model/rerouted")
            self.fake.emit("item/agentMessage/delta", threadId=turn.thread, itemId="n1", delta="key delete\n")
            turn.say(" y\ndone", item="n1")
            turn.finish("key x\nkey y\ndone", "n1")
            turn.end()
        self.play = play
        got = list(self.brain.live([*ask("step 1"), said("key a"), *ask("step 2")]))
        self.assertEqual(got, ["key x", "key y", "done"])
        self.assertEqual(self.fake.turns[1].thread, old.thread)
        self.assertEqual(len(self.fakes), 1)
        self.assertIsNone(self.fake.code)

    def test_cancel_before_the_first_token(self):
        self.play = lambda turn: threading.Timer(0.05, self.brain.cancel).start()
        self.assertEqual(list(self.brain.live(ask("task"))), [])
        self.play = None
        self.assertEqual(list(self.brain.live(ask("task"))), ["done"])
        self.assertEqual(len(self.fakes), 1)

    def test_an_unconfirmed_interrupt_ends_the_process(self):
        self.enterContext(patch.object(codex, "INTERRUPT_S", 0.05))
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b"))
        lines = self.brain.live(ask("task"))
        next(lines)
        self.fake.confirms = False
        self.brain.cancel()
        self.assertEqual(list(lines), [])
        self.assertEqual(self.fakes[0].code, 1)
        self.fakes[0].turns[0].say("\nkey c\n")
        self.play = None
        self.assertEqual(list(self.brain.live(ask("task"))), ["done"])

    # ---- steering

    def test_steer_replaces_the_rest_of_the_plan(self):
        self.play = lambda turn: (turn.start(), turn.say('type "1"\ntype "2"\ntype "'))
        lines = self.brain.live(ask("task"))
        self.assertEqual(next(lines), 'type "1"')
        self.assertTrue(self.brain.steer("no, press enter"))
        sent = self.fake.asked("turn/steer")[0]
        self.assertEqual(sent["expectedTurnId"], "turn1")
        self.assertIn("no, press enter", sent["input"][0]["text"])
        self.assertIn('type "1"', sent["input"][0]["text"])
        self.assertNotIn('type "2"', sent["input"][0]["text"])
        turn = self.fake.turns[0]
        turn.start("m2")
        turn.say("key enter\ndone", item="m2")
        turn.finish("key enter\ndone", "m2")
        turn.end()
        self.assertEqual(list(lines), ["key enter", "done"])

    def test_what_was_only_read_ahead_was_not_carried_out(self):
        """The line after `confirm pay` is read before the question is put. They said "不对" to that, and the model was told that the button had been pressed."""
        self.play = lambda turn: (turn.start(), turn.say('type "1"\nconfirm pay "350 元"\nclick "支付"\ntype "'))
        lines = self.brain.live(ask("task"))
        self.assertEqual([next(lines), next(lines), next(lines)][2], 'click "支付"')
        self.brain.not_run(2)
        self.assertTrue(self.brain.steer("no, two nights"))
        told = self.fake.asked("turn/steer")[0]["input"][0]["text"]
        self.assertIn('type "1"', told)
        self.assertNotIn("支付", told)
        self.assertNotIn("350", told)
        turn = self.fake.turns[0]
        turn.start("m2")
        turn.say("done", item="m2")
        turn.finish("done", "m2")
        turn.end()
        self.assertEqual(list(lines), ["done"])

    def test_steer_that_is_refused_or_not_answered(self):
        self.assertFalse(self.brain.steer("nothing is running"))
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b\n"))
        lines = self.brain.live(ask("task"))
        next(lines)
        self.fake.steers = False
        self.assertFalse(self.brain.steer("too late"))
        self.fake.turns[0].finish("key a\nkey b\ndone")
        self.fake.turns[0].end()
        self.assertEqual(list(lines), ["key b", "done"])
        self.assertFalse(self.brain.steer("it is over"))
        # Accepted, but the turn ends with the old plan: that must not pass for a finished task.
        self.fake.steers = True
        lines = self.brain.live(ask("task"))
        next(lines)
        with patch.object(FakeTurn, "event"):
            self.assertTrue(self.brain.steer("no"))
        self.fake.turns[-1].finish("key a\nkey b\ndone")
        self.fake.turns[-1].end()
        with self.assertRaises(CodexError):
            self.fail(next(lines))

    # ---- time and numbers

    def test_a_long_plan_may_take_long_but_silence_may_not(self):
        def slowly(turn):
            def write():
                turn.start()
                for n in range(8):
                    turn.say(f"key {n}\n")
                    time.sleep(0.05)
                turn.finish("\n".join(f"key {n}" for n in range(8)))
                turn.end()
            threading.Thread(target=write, daemon=True).start()
        self.play = slowly
        self.assertEqual(len(list(self.brain.live(ask("task"), idle=0.2))), 8)

        def one_line(turn):                        # no line for longer than that, but it is being written
            def write():
                turn.start()
                for _ in range(8):
                    turn.say("x")
                    time.sleep(0.05)
                turn.finish("x" * 8)
                turn.end()
            threading.Thread(target=write, daemon=True).start()
        self.play = one_line
        self.assertEqual(list(self.brain.live(ask("task"), idle=0.2)), ["x" * 8])
        self.play = slowly
        with self.assertRaises(TimeoutError):
            list(self.brain.live(ask("task"), idle=0.2, timeout=0.2))
        self.assertIsNone(self.fake.code)
        # The caller may stop to ask the person something; that is not Codex being slow.
        lines = self.brain.live(ask("task"), idle=0.2, timeout=0.6)
        for _ in range(3):
            next(lines)
            time.sleep(0.3)
        self.assertEqual(len(list(lines)), 5)
        self.play = lambda turn: None
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            list(self.brain.live(ask("task"), idle=0.1))
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(self.fakes[0].code, 1)     # nothing came at all: do not build on that link

    def test_stats_count_one_turn_and_the_time_of_codex_only(self):
        self.brain.begin_task()
        self.fake_total = [0, 0, 0, 0]

        def play(turn):
            turn.start()
            turn.say("key a\n")
            used = (1000, 900, 20, 5)
            self.fake_total = [a + b for a, b in zip(self.fake_total, used)]
            turn.usage(used, self.fake_total)
            turn.finish("key a\ndone")
            turn.end()
        self.play = play
        for step in range(2):
            for _ in self.brain.live(ask(f"step {step}")):
                time.sleep(0.1)
            stats = self.brain.last_stats
            self.assertEqual([stats[k] for k in ("prompt_tokens", "cached_tokens", "out_tokens", "reasoning_tokens")],
                             [1000, 900, 20, 5])
            self.assertLessEqual(stats["first_token_s"], stats["first_line_s"])
            self.assertLessEqual(stats["first_line_s"], stats["total_s"])
            self.assertLess(stats["total_s"], 0.1)
            self.assertEqual((stats["reused"], stats["tier"], stats["model"]), (step, "priority", DEFAULT_MODEL))

    # ---- speed

    def started(self, turn):
        """What the thread of a turn was started with."""
        return self.fake.asked("thread/start")[int(turn.thread.removeprefix("thread")) - 1]

    def test_default_qa_and_planner_use_fast_and_drop_old_speed_context(self):
        self.play = lambda turn: (self.fake.models.append("plain"), turn.reply("ok"))
        self.assertIsNone(self.runtime.supports_fast(DEFAULT_MODEL))       # nobody has asked yet
        list(self.brain.live(ask("task")))
        self.assertEqual(self.started(self.fake.turns[0])["serviceTier"], "fast")      # the very first request too
        self.runtime.refresh()
        history = [*ask("test"), said("ok")]
        threads = set()
        for brain, prefer, model, want in (
            (self.answers, True, DEFAULT_MODEL, "fast"), (self.answers, False, DEFAULT_MODEL, "default"),
            (self.brain, True, DEFAULT_MODEL, "fast"), (self.answers, True, "plain", "default"),
        ):
            with self.subTest(qa=brain.qa, prefer=prefer, model=model):
                self.cfg.codex_fast = prefer
                self.cfg.codex_model = model
                self.assertEqual(list(brain.live(ask("test", *history))), ["ok"])
                params = self.started(self.fake.turns[-1])
                self.assertEqual((params["model"], params["serviceTier"]), (model, want))
                self.assertEqual(brain.last_stats["tier"], {"fast": "priority"}.get(want, want))
                self.assertFalse(brain.last_stats["reused"])
                threads.add(self.fake.turns[-1].thread)
        self.assertEqual(len(threads), 4)
        self.assertIs(self.runtime.supports_fast("plain"), False)
        self.assertTrue(self.cfg.codex_fast)

    def test_the_speed_switch_ends_a_reply_and_the_task_goes_on_in_a_thread_of_the_new_speed(self):
        self.connect()
        self.brain.begin_task()
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b\nkey"))
        lines = self.brain.live(ask("step 1"))
        self.assertEqual(next(lines), "key a")
        self.cfg.codex_fast = False
        self.assertEqual(list(lines), [])
        self.play = None
        list(self.brain.live([*ask("step 1"), said("key a"), *ask("step 2")]))
        self.assertEqual([self.started(t)["serviceTier"] for t in self.fake.turns], ["fast", "default"])

    def test_the_agent_throws_the_spares_away_with_the_speed(self):
        agent = Agent(self.cfg, Mock(), runtime=self.runtime)
        self.addCleanup(agent.quit)
        self.connect()
        speeds = lambda: [t.key[2] for t in dict(self.runtime.spares).values()]
        old = [t.id for t in self.runtime.spares.values()]
        self.assertEqual(speeds(), [True, True])
        self.assertIn("Fast", agent.model_label)
        for enabled in (False, True):
            self.assertTrue(agent.select_fast(enabled))
            wait_for(lambda: speeds() == [enabled, enabled])
            gone = [p["threadId"] for p in self.fake.asked("thread/unsubscribe")]
            self.assertLessEqual(set(old), set(gone))
            old = [t.id for t in self.runtime.spares.values()]
        self.assertEqual(self.fake.turns, [])

    def test_another_speed_than_asked_for_sends_no_prompt_or_image(self):
        for prefer, self.tiers in ((True, {"fast": "default"}), (False, {"default": "priority"})):
            with self.subTest(prefer=prefer):
                self.cfg.codex_fast = prefer
                with self.assertRaisesRegex(CodexError, "速度档"):
                    list(self.answers.live(ask("what is this?", images=["AAAA"])))
                self.assertEqual(self.fake.turns, [])
                self.assertEqual(self.fake.code, 1)

    # ---- questions

    def test_a_question_is_answered_while_a_plan_is_being_carried_out(self):
        self.connect()
        self.brain.begin_task()
        self.play = lambda turn: (turn.start(), turn.say("key a\nkey b\n"))
        plan = self.brain.live(ask("task"))
        self.assertEqual(next(plan), "key a")
        self.play = lambda turn: turn.reply("Five.\nReally.")
        shown = []
        self.assertEqual(list(self.answers.live(ask("how many?"), timeout=2, preview=shown.append)), ["Five.", "Really."])
        self.assertEqual(shown, ["Five.\nReally."])
        # A question that is dropped half way does not take the plan with it either.
        self.play = lambda turn: threading.Timer(0.02, self.answers.cancel).start()
        self.assertEqual(list(self.answers.live(ask("and now?"), timeout=2)), [])
        turn = self.fake.turns[0]
        turn.finish("key a\nkey b\ndone")
        turn.end()
        self.assertEqual(list(plan), ["key b", "done"])
        self.assertEqual(len({t.thread for t in self.fake.turns}), 3)
        self.assertIsNone(self.fake.code)

    def test_answers_are_never_handed_out_before_they_are_complete(self):
        self.play = lambda turn: (turn.start(), turn.say("One\nTwo\n"), turn.end("failed"))
        got = []
        with self.assertRaises(CodexError):
            for line in self.answers.live(ask("question")):
                got.append(line)
        self.assertEqual(got, [])

    def test_only_consecutive_questions_share_a_thread(self):
        def threads(*calls):
            start = len(self.fake.turns)
            for call in calls:
                call()
            used = [t.thread for t in self.fake.turns[start:]]
            return [used.index(t) for t in used]
        history = [*ask("one"), said("1")]
        first = lambda: list(self.answers.live(ask("one")))
        more = lambda: list(self.answers.live(ask("two", *history)))
        look = lambda: list(self.answers.live(ask("this?", *history, images=["BBBB"])))
        plan = lambda: list(self.brain.live(ask("task")))
        self.runtime.refresh()
        self.assertEqual(threads(first, more), [0, 0])
        self.assertEqual(self.answers.last_stats["reused"], 1)
        self.assertEqual(self.fake.turns[-1].text, "two")
        self.assertEqual(threads(first, plan, more), [0, 1, 2])          # the screen has changed since
        self.assertEqual(threads(first, look, more), [0, 1, 2])          # chat and pictures are kept apart
        self.assertNotIn("BBBB", self.fake.turns[-1].text)
        self.assertEqual(threads(first, self.runtime.forget, more), [0, 1])
        self.assertEqual(threads(first, more, more, more, more), [0, 0, 0, 0, 4])
        self.play = lambda turn: threading.Timer(0.02, self.answers.cancel).start()
        more()
        self.play = None
        more()
        self.assertNotEqual(*[t.thread for t in self.fake.turns[-2:]])

    def test_a_screen_is_forgotten_after_a_while(self):
        self.cfg.scene_seconds = 0.15
        list(self.answers.live(ask("this?", images=["BBBB"])))
        thread = {"threadId": self.fake.turns[0].thread}
        self.assertNotIn(thread, self.fake.asked("thread/unsubscribe"))
        wait_for(lambda: thread in self.fake.asked("thread/unsubscribe"))
        list(self.answers.live(ask("and this?", *ask("this?"), said("1"), images=["CCCC"])))
        self.assertNotEqual(self.fake.turns[1].thread, thread["threadId"])

    def test_pause_forget_and_a_new_model_stop_an_answer(self):
        def stops(action, error=None):
            self.play = lambda turn: threading.Timer(0.02, action).start()
            if error:
                with self.assertRaises(error):
                    list(self.answers.live(ask("question", images=["BBBB"])))
            else:
                self.assertEqual(list(self.answers.live(ask("question", images=["BBBB"]))), [])
            self.assertIn({"threadId": self.fake.turns[-1].thread}, self.fake.asked("thread/unsubscribe"))
        self.runtime.refresh()
        stops(self.runtime.forget)
        stops(lambda: setattr(self.cfg, "codex_model", "gpt-6.1-terra"))
        stops(lambda: setattr(self.cfg, "codex_paused", True), CodexError)

    def test_missing_model_sends_no_prompt_or_image(self):
        self.runtime.refresh()
        self.fake.models = ["gpt-other"]
        self.runtime.verified = False
        with self.assertRaises(CodexError):
            list(self.brain.live(ask("test", images=["private"])))
        self.assertEqual(self.fakes[0].turns, [])
        self.assertIsNone(self.runtime.server)


if __name__ == "__main__":
    unittest.main()
