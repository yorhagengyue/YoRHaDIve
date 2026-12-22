"""Interaction tests without a microphone, a desktop capture, a real key or network access."""

from __future__ import annotations

import io
import json
import sys
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from localdive.agent import Agent
from localdive.answers import Scenes, guide_only, guide_target, question_kind
from localdive.app import App
from localdive.cloud import CloudBrain, visible_line
from localdive.commands import Command
from localdive.config import Config
from localdive.fastpath import FastPath
from localdive.perception import Element, Snapshot


PROFILE = json.loads((ROOT / "profiles" / "cloud-interactive.json").read_text(encoding="utf-8"))
FRAME = dict(w=640, h=480, win_w=640, win_h=480, top=0, left=0, b64="test", mime="image/jpeg")


def wait_for(condition, timeout=1.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("timed out")


def output(*lines):
    def stream(*args, **kwargs):
        yield from lines

    return stream


def fake_agent(emit):
    cfg = Config(**PROFILE)
    with patch(
        "localdive.agent.load_env",
        return_value={"LD_CLOUD_BASE": "https://example.invalid", "LD_CLOUD_KEY": "test"},
    ):
        a = Agent(cfg, emit)
    a.per = Mock(self_pid=-1)
    a.per.below_the_fold.return_value = []
    a.per.screenshot.return_value = FRAME.copy()
    a.per.still_there.return_value = True
    a._windows = lambda: []
    a._baseline = lambda: None
    a._where = lambda: None
    a._subject = lambda text: {}
    a._window_top = lambda: None
    a._front = lambda hwnd: True
    a._shape = lambda: (42,)
    a._user_touched = lambda: False
    a.input = Mock()
    a._t0 = time.perf_counter()
    a._progress = ""
    a.answers.scenes.grab = Mock(return_value=FRAME.copy())
    els = [
        Element(i, "button", name, (10 + 100 * i, 10, 80 + 100 * i, 60))
        for i, name in enumerate(["付款", "查看", "保存", "设置", "退出"])
    ]
    a.snap = Snapshot(42, "test", "mock.exe", (0, 0, 640, 480), els, 0)
    a.per.snapshot.return_value = a.snap
    a.per.foreground.return_value = Snapshot(42, "test", "mock.exe", (0, 0, 640, 480), [], 0)
    a.fast = FastPath(a._find_element, lambda _: False, lambda _: False, lambda: "mock.exe", lambda _: True)
    a.state = "listening"
    return a


class Routing(unittest.TestCase):
    def test_intents(self):
        groups = {
            "change": [
                "刚才我做了什么",
                "看看我刚刚做的事情",
                "刚才到现在，显示器数量增加了多少？",
                "我刚刚点了哪个图标",
                "What did I just do?",
            ],
            "chat": ["你觉得怎么样", "为什么会这样", "今天午饭吃什么", "那第二个呢"],
            "visual": [
                "你能看到我的屏幕吗",
                "现在我在干什么",
                "这里有几个按钮",
                "左边和右边分别是什么",
                "右边进度最长和最短的分别是哪一项？",
                "你看这个",
                "你看一下",
                "把这个文档总结一下",
                "不对，我是问左边",
                "这个是啥",
                "比较两个窗口的区别",
                "What's on my screen?",
            ],
            "": [
                "打开浏览器搜索今天的天气怎么样",
                "能不能帮我点一下右上角",
                "输入你觉得怎么样",
                "打开记事本，然后写你好",
                "你能帮我查一下天气吗",
                "12乘以34",
                "只圈给我看，不要点击",
                "找到设置按钮",
                "按下回车",
                "ctrl+c",
                "复制",
                "关闭窗口",
                "回车",
                "点击蓝色按钮",
                "Ctrl+Shift+N",
                "请切回 Chrome",
                "请先按一下 Ctrl",
                "帮我把屏幕截图保存到桌面",
            ],
        }
        for expected, phrases in groups.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertEqual(question_kind(phrase, conversational=True), expected)
        for phrase in ["还有呢", "那第二个呢", "然后呢", "它是啥"]:
            self.assertEqual(question_kind(phrase, previous_visual=True), "visual")
        self.assertFalse(guide_only("输入不要点击"))
        self.assertTrue(guide_only("只圈出来给我看"))

    def test_scene_scope(self):
        cfg = Config(**PROFILE)
        grab = Mock(return_value=dict(b64="now"))
        s = Scenes(cfg, grab)
        self.assertEqual(s.frames_for("chat"), [])
        grab.assert_not_called()
        t = time.monotonic()
        s.frames.extend([(t - x, dict(b64=str(x))) for x in [30, 10, 9, 8, 7, 6, 5, 4, 3, 2, 0.5]])
        self.assertEqual([f["b64"] for f in s.frames_for("change")], ["10", "6", "now"])
        self.assertEqual(s.frames_for("visual"), [dict(b64="now")])
        s.listening(False)
        self.assertFalse(s.frames)
        cfg.brain = "local"
        s.listening(True)
        self.assertIsNone(s.stop)
        self.assertEqual(s.frames_for("visual"), [])
        cfg.brain = "cloud"
        cfg.cloud_vision = "off"
        s.listening(True)
        self.assertIsNone(s.stop)
        cfg.cloud_vision = "auto"
        cfg.overlay_in_captures = True
        s.listening(True)
        self.assertIsNone(s.stop)

    def test_previous_frame_and_explicit_time(self):
        cfg = Config(**PROFILE)
        s = Scenes(cfg, lambda _: dict(b64="current"))
        now = time.monotonic()
        s.frames.extend((now - age, dict(b64=tag)) for age, tag in [(10, "A"), (6, "B"), (3, "C"), (2, "current")])
        self.assertEqual(s.frames_for("change", "刚刚")[0]["b64"], "C")
        self.assertEqual(s.frames_for("change", "6秒前")[0]["b64"], "B")
        self.assertEqual(len(s.frames_for("change", "30秒前")), 1)
        self.assertEqual(question_kind("右下角终端警告的最后一个代码是什么"), "visual")
        self.assertEqual(question_kind("从旧到新，选中项目的编号按顺序是什么"), "change")

    def test_muting_during_capture(self):
        entered, released, finished = Event(), Event(), Event()

        def grab(edge):
            entered.set()
            released.wait(1)
            finished.set()
            return FRAME

        s = Scenes(Config(**PROFILE), grab)
        s.listening(True)
        self.assertTrue(entered.wait(1))
        s.listening(False)
        released.set()
        self.assertTrue(finished.wait(1))
        self.assertIsNone(s.stop)
        self.assertFalse(s.frames)

    def test_reasoning(self):
        self.assertEqual(visible_line("<think>click 1", False), ("", True))
        self.assertEqual(visible_line("tap 300 20", True), ("", True))
        self.assertEqual(visible_line("</think>say hello", True), ("say hello", False))
        self.assertEqual(visible_line('type "<think>"', False), ('type "<think>"', False))


class CloudTests(unittest.TestCase):
    def test_blocked_request_cancel_and_timeout(self):
        b = CloudBrain("https://example.invalid", "test", "mock")
        self.addCleanup(b.client.close)
        gate, started = Event(), Event()

        def blocked(*a, **kw):
            started.set()
            gate.wait(2)
            yield "click 1"

        b.stream = blocked
        result = []
        job = Thread(target=lambda: result.extend(b.live([])), daemon=True)
        job.start()
        self.assertTrue(started.wait(1))
        b.cancel()
        job.join(0.3)
        self.assertFalse(job.is_alive())
        self.assertFalse(result)
        with self.assertRaises(TimeoutError):
            list(b.live([], timeout=0.08))
        b.stream = output("say ok")
        self.assertEqual(list(b.live([])), ["say ok"])
        gate.set()
        self.assertFalse(result)

    def test_preview_does_not_reveal_thought_or_trigger_commands(self):
        def handler(request):
            parts = ["<th", "ink>\n", "click 1\n", "</think>\n", "答", "案是", "317。"]
            stream = (
                "".join("data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) + "\n\n" for p in parts)
                + "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=stream.encode())

        with httpx.Client(transport=httpx.MockTransport(handler)) as session:
            b = CloudBrain("https://example.invalid", "test", "mock", client=session)
            preview = []
            self.assertEqual(list(b.live([], preview=preview.append)), ["答案是317。"])
            self.assertIn("答案是", preview)
            self.assertFalse(any("click" in x or "think" in x for x in preview))


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.ev = []
        self.a = fake_agent(self.ev.append)
        for target, value in [
            ("localdive.agent.user32.GetForegroundWindow", 42),
            ("localdive.agent.P.window_pid", 4),
            ("localdive.agent.P.process_name", "mock.exe"),
            ("localdive.agent.P.window_class", "unit"),
        ]:
            hook = patch(target, return_value=value)
            hook.start()
            self.addCleanup(hook.stop)
        self.addCleanup(self.a.cloud_brain.client.close)
        self.addCleanup(self.a.quit)
        for b in [
            self.a.cloud_brain,
            self.a.long_brain,
            self.a.picture_brain,
            self.a.answers.client,
            self.a.answers.fallback,
        ]:
            self.assertIs(b.client, self.a.cloud_brain.client)
            b.stream = output("done")

    def of(self, kind):
        return [e for e in self.ev if e["type"] == kind]

    def test_speech_start_interrupts_before_transcription(self):
        started, release, finished = Event(), Event(), Event()

        def delayed(req, **kw):
            started.set()
            release.wait(2)
            finished.set()
            yield "过期了"

        self.a.answers.client.stream = delayed
        self.a.submit("左边是什么")
        self.assertTrue(started.wait(1))
        self.a.hearing(True)
        self.assertFalse(self.a.answers.active)
        self.assertTrue(self.of("answer_cancel"))
        release.set()
        self.assertTrue(finished.wait(1))
        self.a.hearing(False)
        self.assertFalse(self.of("answer_end"))
        self.assertFalse(self.a.answers.history)

    def test_latest_wins(self):
        old_started, release, old_returned = Event(), Event(), Event()

        def stream(req, **kw):
            if "左边" in req[-1]["content"]:
                old_started.set()
                release.wait(2)
                old_returned.set()
                yield "过期了"
            else:
                yield "tap 20 30"

        a = self.a
        a.answers.client.stream = stream
        a.submit("左边是什么")
        self.assertTrue(old_started.wait(1))
        a.submit("右边是什么")
        wait_for(lambda: self.of("answer_end"))
        release.set()
        self.assertTrue(old_returned.wait(1))
        self.assertEqual([e["text"] for e in self.of("answer_end")], ["tap 20 30"])
        self.assertEqual(len(a.answers.history), 1)
        self.assertTrue(a.inbox.empty())
        a.input.click.assert_not_called()
        self.assertFalse(self.of("ignored"))

    def test_live_worker_supersedes_blocked_model_and_stops(self):
        a = self.a
        started, release = Event(), Event()

        def blocked(*args, **kwargs):
            started.set()
            release.wait(4)
            yield 'click "付款" #0'

        a.cloud_brain.stream = blocked
        a.answers.client.stream = output("画面里有五个按钮。")
        a._warm_brain = lambda: None
        a.launcher = Mock()
        a._execute = Mock(side_effect=AssertionError("old action must not reach the executor"))
        with patch("localdive.agent.P.Perception", return_value=a.per), patch("localdive.agent.FastPath") as fast:
            fast.return_value.plan.return_value = ([], [], "打开工具")
            try:
                a.start()
                wait_for(lambda: self.of("ready"))
                a.submit("打开工具", source="typed")
                self.assertTrue(started.wait(1))
                a.submit("屏幕上有几个按钮")
                wait_for(lambda: self.of("answer_end"))
                self.assertEqual(a.state, "paused")
                self.assertFalse(a._additions)
                begin = time.monotonic()
                a.submit("停止操作")
                wait_for(lambda: not a.busy, 0.45)
                self.assertLess(time.monotonic() - begin, 0.45)
                self.assertTrue(self.of("task_done"))
                self.assertEqual(self.of("task_done")[-1]["outcome"], "stopped")
                self.assertFalse(a._execute.mock_calls)
                self.assertFalse(a.input.mock_calls)
            finally:
                a.quit()
                release.set()
                a.join(1)
        self.assertFalse(a.is_alive())

    def test_interrupt_while_busy(self):
        a = self.a
        a.busy = True
        a.state = "working"
        a.answers.client.stream = output("317")
        a.submit("你能看到我的屏幕吗")
        wait_for(lambda: self.of("answer_end"))
        self.assertEqual(a.state, "paused")
        self.assertTrue(a._hold.is_set())
        self.assertEqual(a._additions, [])
        self.assertEqual(self.of("answer_end")[0]["pictures"], 1)
        a.submit("还有呢")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(a._hold.is_set())
        self.assertFalse(a._additions)
        a.submit("继续")
        self.assertEqual(a.state, "working")
        a.submit("停")
        self.assertTrue(a._stop_evt.is_set())

    def test_answer_fallback_and_replay(self):
        a = self.a
        a.answers.client.stream = Mock(side_effect=RuntimeError("cloud 503: down"))
        a.answers.fallback.stream = Mock(side_effect=output("317"))
        a.submit("屏幕上的数字是多少")
        wait_for(lambda: self.of("answer_end"))
        self.assertEqual(self.of("answer_end")[-1]["text"], "317")
        self.assertEqual(self.of("answer_end")[-1]["fallback"], 1)
        a.submit("能再说一遍吗")
        self.assertEqual(self.of("say")[-1]["text"], "317")
        a.submit("我刚才问了什么")
        self.assertIn("屏幕上的数字是多少", self.of("say")[-1]["text"])
        a.answers.client.stream.assert_called_once()
        a.answers.fallback.stream.assert_called_once()
        a.answers.scenes.grab.assert_called_once()
        a.answers.client.stream = Mock(side_effect=RuntimeError("cloud 401: denied"))
        a.submit("左边是什么")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(self.of("answer_end")[-1]["failed"])
        a.answers.fallback.stream.assert_called_once()

    def test_chat_is_private_and_has_context(self):
        a = self.a
        seen = []

        def stream(messages, **kw):
            seen.append(messages)
            yield "答案"

        a.answers.client.stream = stream
        a.submit("今天午饭吃什么")
        wait_for(lambda: self.of("answer_end"))
        a.submit("那第二个呢")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertEqual(len(seen[1]), 3)
        a.answers.scenes.grab.assert_not_called()
        self.assertFalse(a.per.mock_calls)
        self.assertFalse(self.of("ignored"))
        a.cfg.brain = "local"
        a.switch_brain()
        self.assertFalse(a.answers.history)
        self.assertFalse(a.answers.route("你看屏幕"))

    def test_no_capture_no_guess(self):
        a = self.a
        a.answers.client.stream = Mock(side_effect=AssertionError("network must stay off"))
        a.submit("我刚才在干什么")
        wait_for(lambda: self.of("answer_end"))
        self.assertIn("没有刚才", self.of("answer_end")[-1]["text"])
        a.answers.scenes.grab.return_value = None
        a.submit("这个是什么")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(self.of("answer_end")[-1]["failed"])
        a.answers.client.stream.assert_not_called()
        self.assertTrue(a.inbox.empty())

    def test_actual_fast_path(self):
        a = self.a
        a._run_task("复制")
        a.per.snapshot.assert_not_called()
        a.per.foreground.assert_called_once()
        a.input.combo.assert_called_once_with("ctrl+c")
        self.assertEqual(self.of("task_done")[-1]["path"], "fast")

    def test_route_reset_and_limit_stale_look(self):
        a = self.a
        for text, brain in [("给第一行加入表头", a.long_brain), ("改个名字", a.cloud_brain)]:
            self.assertEqual(a._model_loop(text), "done")
            self.assertIs(a.brain, brain)
        a._want_see = True
        self.assertEqual(a._model_loop("蓝色图标"), "done")
        self.assertIs(a.brain, a.picture_brain)
        a.cloud_brain.stream = output("look")
        self.assertEqual(a._model_loop("改个名字"), "fail")
        self.assertEqual(a._steps, 2)
        self.assertEqual(a._clock["settle"], 0)

    def test_guide_mode_cannot_act(self):
        a = self.a
        a._run_task("只圈出保存按钮，不要点击")
        self.assertEqual(len(self.of("annotate")), 1)
        self.assertFalse(self.of("thinking"))
        self.assertIsNone(guide_target("右边的保存按钮", a.snap.elements))
        self.assertIsNone(guide_target("保存", a.snap.elements * 2))
        a._view = FRAME.copy()
        for cmd in [Command("click", target=2), Command("tap", xy=(30, 30))]:
            self.assertEqual(a._execute(cmd), "ok")
        for cmd in [Command("key", text="ctrl+a"), Command("type", text="x"), Command("swipe", xy=(1, 2, 3, 4))]:
            self.assertEqual(a._execute(cmd), "stopped")
        self.assertFalse(a.input.mock_calls)
        self.assertFalse(a._journal)

    def test_pixel_payment_and_named_review(self):
        a = self.a
        a._view = FRAME.copy()
        a._ask = Mock(return_value=False)
        self.assertEqual(a._execute(Command("tap", xy=(40, 30))), "stopped")
        self.assertEqual(a._execute(Command("click", target=0)), "stopped")
        a._risk = "支付"
        self.assertEqual(a._execute(Command("tap", xy=(490, 60))), "stopped")
        self.assertEqual(a._ask.call_count, 3)
        a.input.click.assert_not_called()

    def test_payment_by_keyboard_does_not_bypass_review(self):
        a = self.a
        a._risk = "付款"
        a._ask = Mock(return_value=False)
        self.assertEqual(a._execute(Command("key", text="enter")), "stopped")
        a.input.combo.assert_not_called()
        a._ask.assert_called_once()
        a._ask = Mock(return_value=True)
        with patch("localdive.agent.user32.GetForegroundWindow", side_effect=[42, 99, 99]):
            self.assertEqual(a._execute_inner(Command("key", text="enter")), "stale")
        a.input.combo.assert_not_called()

    def test_interrupt_during_glide(self):
        a = self.a
        a._view = FRAME.copy()

        def stop_now(*args):
            a.stop()
            return True

        a._glide_to = stop_now
        self.assertEqual(a._execute(Command("tap", xy=(140, 20))), "stopped")
        a.input.click.assert_not_called()

    def test_stop_during_confirm(self):
        a = self.a
        a.busy = True
        out = []
        job = Thread(target=lambda: out.append(a._ask("支付")), daemon=True)
        job.start()
        wait_for(lambda: a.state == "confirm")
        a.submit("现在屏幕上有什么")
        job.join(0.5)
        self.assertEqual(out, [False])
        wait_for(lambda: self.of("answer_end"))
        self.assertFalse(a._approved)
        a.input.click.assert_not_called()

    def test_new_speech_gates_actions_until_decoded(self):
        a = self.a
        a.busy = True
        a.state = "working"
        a.hearing(True)
        blocked = []
        t = Thread(target=lambda: blocked.append(a._alive()), daemon=True)
        t.start()
        t.join(0.07)
        self.assertTrue(t.is_alive())
        a.submit("先不要点")
        t.join(0.5)
        self.assertEqual(blocked, ["stopped"])
        self.assertFalse(a._speech_gate.is_set())
        self.assertTrue(a.inbox.empty())
        self.assertFalse(a.input.mock_calls)

    def test_negative_phrases_dont_become_positive(self):
        a = self.a
        a.state = "working"
        a.busy = True
        for phrase in ["别发", "别操作了", "先不要点", "先停", "停止操作", "不要发送"]:
            a._stop_evt.clear()
            a.submit(phrase)
            self.assertTrue(a._stop_evt.is_set(), phrase)
            self.assertFalse(a._additions)
        a._stop_evt.clear()
        a.submit("别点保存，点取消")
        self.assertTrue(a._preempt)
        self.assertIn("别点保存", a._additions[-1])

    def test_draft_blocks_send_despite_model_confirm(self):
        a = self.a
        a._view = FRAME.copy()
        a._draft_only = True
        a._approved = True
        a.snap.elements[0].name = "发送"
        a._ask = Mock(return_value=True)
        for cmd in [
            Command("key", text="ctrl+enter"),
            Command("click", target=0),
            Command("tap", xy=(40, 30)),
            Command("confirm", text="发送消息"),
            Command("tap", xy=(530, 70)),
        ]:
            self.assertEqual(a._execute(cmd), "stopped")
        a._ask.assert_not_called()
        self.assertFalse(a.input.mock_calls)

    def test_model_info_does_not_request_cloud_or_screenshot(self):
        a = self.a
        a.answers.client.stream = Mock(side_effect=AssertionError("no cloud"))
        a.submit("你现在用的是什么模型")
        self.assertTrue(all(m in self.of("say")[-1]["text"] for _, m in a.cfg.model_routes()))
        a.answers.client.stream.assert_not_called()
        a.answers.scenes.grab.assert_not_called()

    def test_numeric_trace_only(self):
        sink = SimpleNamespace(_log=None, _timings=io.StringIO())
        self.a.submit("你看一下我的屏幕")
        wait_for(lambda: self.of("answer_end"))
        for e in self.ev:
            App._write(sink, "agent", e)
        rows = [json.loads(l) for l in sink._timings.getvalue().splitlines()]
        self.assertTrue(all("text" not in r and "images" not in r for r in rows))
        self.assertEqual(rows[-1]["pictures"], 1)
        self.assertIn("first_ms", rows[-1])


if __name__ == "__main__":
    unittest.main()
