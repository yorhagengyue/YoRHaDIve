"""The talking half: what a sentence does to a running agent, and what the agent makes of a plan.

    python tests/test_conversation.py        offline: no model, no microphone, no input, no window

Everything goes through Agent.submit and the recogniser's events, as it does in the app. The model, the
input device and the screen are fakes; the routing, the inbox, the planner loop and the locks are not.
"""
from __future__ import annotations

import gc
import random
import sys
import threading
import time
import unittest
from collections import namedtuple
from dataclasses import replace
from math import inf
from pathlib import Path
from threading import Timer
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_codex import Base, FakeCodex  # noqa: E402
from test_listening import ROWS, moment, right  # noqa: E402
from test_realtime import FRAME, PROFILE, fake_agent, output, wait_for  # noqa: E402
from spacedive import perception as P  # noqa: E402
from spacedive.agent import Asked  # noqa: E402
from spacedive.commands import ENDS, Command  # noqa: E402
from spacedive.config import Config  # noqa: E402
from spacedive.dialogue import repair  # noqa: E402
from spacedive.executor import OK, Outcome  # noqa: E402
from spacedive.listen import wire  # noqa: E402
from spacedive import routing  # noqa: E402
from spacedive.routing import decide  # noqa: E402
from spacedive.targets import Element  # noqa: E402

# Both switched on here: a question before everything that sends or deletes, and the filter for what people say to each other.
# What happens without them, as it comes, is in test_asking.py.
PROFILE = {**PROFILE, "review_all": True, "ignore_chatter": True}
ROOM = Config(ignore_chatter=True)


def Ctx(**moment):  # noqa: N802
    return routing.Ctx(**{"settings": ROOM, **moment})


Got = namedtuple("Got", "kind text")

QUIET = {"backchannel", "not_for_me"}
IDLE, WORKING, PAUSED = Ctx(), Ctx(state="working"), Ctx(state="paused")
JUST = Ctx(since_task=2.0)
WHICH = Ctx(question="有两个报告，是初稿还是终稿？", asked_s=4.0, since_task=4.0)
ANSWERED = Ctx(state="working", question=WHICH.question, asked_s=6.0, settled="answered", since_heard=6.0)
PASSED = Ctx(question=WHICH.question, asked_s=40.0, settled="passed", since_task=24.0, since_heard=24.0)


class FromTheFirstLiveRuns(unittest.TestCase):
    """Sentences the live benchmark's development tasks were lost over, each with something close to it
    that must stay as it was."""

    def check(self, ctx: Ctx, **kinds):
        for kind, lines in kinds.items():
            for text in lines.split("|"):
                with self.subTest(text=text, state=ctx.state):
                    self.assertIn(decide(text, ctx).kind, QUIET if kind == "ignored" else {kind})

    def test_what_refers_to_the_last_task_goes_to_the_one_that_can_act(self):
        self.check(JUST, correct="不对不对，我说错了，应该叫草稿|我弄错了，是李四", ignored="我说错话了，他生气了|他说错了，应该叫小王来")
        self.check(JUST, rollback="刚才那行不要了，撤回|刚才那行不要了，回退|刚才建的那些都不要了，帮我撤销掉", ignored="那个申请我不要了，让他撤回")
        self.check(Ctx(since_task=300.0), ignored="不对，叫草稿")

    def test_go_ahead_with_what_it_left_ready(self):
        for ctx in (JUST, Ctx(since_task=40.0), WORKING, PAUSED):
            self.check(ctx, add="行，发吧|好，提交吧", ignored="好吧|他说发吧")
        self.check(Ctx(since_task=300.0), ignored="行，发吧")

    def test_an_answer_to_its_own_question(self):
        typed = Ctx(source="typed", question=WHICH.question, asked_s=60.0, since_task=60.0)
        late = Ctx(question=WHICH.question, asked_s=60.0, since_task=60.0)
        self.check(WHICH, add="终稿那个|第二个|哪个都行|不用了", stop="停|算了", rollback="刚才那行不要了，回退")
        self.check(typed, add="终稿那个|就用你觉得合适的那一份吧，我不太挑", stop="停", question="什么意思|现在几点")
        self.check(late, add="终稿那个|第二个", stop="算了", ignored="今天好累啊")

    def test_a_slip_keeps_the_verb_and_the_value(self):
        said = "把李强的进度改成95，不对，说错了，是周涛的，然后把第一行加粗，最后保存"
        got = decide(said, IDLE)
        self.assertEqual((got.kind, got.text, got.careful), ("request", said, True))
        self.assertEqual(repair("把李强的进度改成95，不对，是周涛的"), "把李强的进度改成95，不对，是周涛的")
        self.assertEqual(repair("把李强的进度改成95，不对，80"), "把李强的进度改成80")      # the same sort of thing: safe to swap

    def test_what_is_not_on_the_screen_yet_is_a_task(self):
        self.check(IDLE, request="在这个命令行里看一下code.txt里写的是什么数，告诉我|在设置里帮我看看，这台电脑的 Windows 是哪个版本|"
                                 "在 Excel 里看一下总分是多少|去看看有没有新邮件",
                   question="看看屏幕上的数字是多少|屏幕上这个数字是多少|你在网上看到那个新闻了吗", ignored="我在电脑上看电影呢")

    def test_the_same_for_one_more_program(self):
        self.check(WORKING, add="Word 也保存一下", ignored="他也保存一下|我也搜一下")

    def test_bystanders_do_not_lengthen_a_list(self):
        for ctx in (Ctx(previous="新建三个文件夹，分别叫文案、素材", since_heard=1.0, since_task=0.5),
                    Ctx(state="working", previous="新建三个文件夹，分别叫文案、素材", since_heard=1.0)):
            self.assertNotIn(decide("那个快递到了没有", ctx).kind, ("continue_previous", "add", "request"))


    def test_what_is_said_right_after_a_sentence_is_not_always_the_rest_of_it(self):
        draft = "给小李写一句，明天开会，先别发，我看一眼"
        for gap in (0.5, 1.5, 3.0, 5.0, 30.0):
            for state, over in (("listening", gap), ("working", inf)):
                at = lambda said: Ctx(state=state, since_heard=gap, since_task=over, previous=said)  # noqa: B023, E731
                for text in ("行，发吧", "好，发送", "可以了，发出去吧", "发吧"):
                    with self.subTest(text, state=state, gap=gap):
                        got = decide(text, at(draft))
                        self.assertEqual((got.kind, got.route), ("add", "go"))
                for text in ("撤回", "确认", "确定", "换行"):
                    with self.subTest(text, state=state, gap=gap):
                        self.assertNotEqual(decide(text, at("在记事本里写上你好")).kind, "continue_previous")
                self.check(at("在记事本里写上你好"), rollback="撤回刚才的|撤回上一步")
        self.check(Ctx(since_heard=1.0, since_task=1.0, previous="新建四个文件夹，分别叫一月、二月"), continue_previous="三月、四月")
        self.check(Ctx(since_heard=1.0, previous="在记事本里写上"), continue_previous="撤回|确认")      # what is to be written
        self.check(Ctx(since_heard=1.0, since_task=1.0, previous="把这封信写好，然后"), continue_previous="发送吧")

    def test_the_name_that_is_given_does_not_make_it_a_question(self):
        for text in ("把标题改成年终总结", "把标题改成周报总结", "把第二行改成原因分析", "把文件名改成项目总结", "把那个文件改名叫年终总结", "把文件命名为年终总结"):
            self.assertEqual(decide(text, Ctx(since_task=30.0)).kind, "request", text)
        for text in ("把这个文档总结一下", "把年终总结念给我听"):
            self.assertEqual(decide(text, Ctx(since_task=30.0)).kind, "question", text)

    def test_a_copy_of_it_is_a_whole_order(self):
        for text in ("把报告复制一份", "把第二行复制一份", "把这页打印一份"):
            self.assertEqual(decide(text, Ctx()).kind, "request", text)

    def test_what_somebody_did_is_no_order_to_take_it_back(self):
        for ctx in (JUST, Ctx(since_task=40.0), WORKING, ANSWERED, PASSED):
            self.check(ctx, ignored="老师改的作业退回去了|他写的报告被退回了|小王做的方案退回去了|我昨天写的方案撤回了|客户填的表退回去了",
                       rollback="把第一次改的那个撤掉|第一次改的那个撤掉|我刚才写的撤回吧|把刚才加的那行撤了|最后写的那句退回去|回退")

    def test_a_remark_about_what_was_chosen_is_no_new_choice(self):
        for ctx in (ANSWERED, replace(ANSWERED, state="listening", since_task=3.0), PASSED):
            self.check(ctx, ignored="都挺好的|都可以|都行啊|第二天我就走了|第一次来啊|那个报告写得不错|报告写完了|这份报告真厚|第三季度的报告|终稿写得真好|都是他弄的|全部都卖完了|随便吃点|"
                                    "不，我不去了|不，吃过了")
        self.check(ANSWERED, correct="不，终稿|终稿的那份|还是用终稿吧|就终稿吧|第二个|初稿和终稿都要|两个都要|不对，终稿", add="顺便把标题加粗|再加粗", stop="停", hold="等一下")
        self.check(PASSED, add="终稿|用终稿的那份|就按终稿来吧", ignored="第二个", request="打开计算器|先把终稿打开")

    def test_its_own_settings_are_meant_right_after_a_task_as_well(self):
        for ctx in (JUST, Ctx(since_task=40.0)):
            self.check(ctx, settings="换成terra|换成 gpt-6.1|换成快速模式", correct="改成66|换成可乐吧", add="重来|再试一次")

    def test_it_did_not_work_is_no_small_talk(self):
        self.check(JUST, correct="没加上啊|没成功啊|没变啊|还是没加上|颜色还是原来的|没有啊，还是原来的样子", ignored="还没写完|还是以前那家店|还是老样子", question="还没写好呢|还是原来的价格吗")

    def test_what_is_not_wanted_has_to_be_the_thing_itself(self):
        self.check(JUST, request="这一行不要了|第三页不要了|那张图片不要了|表格里的李四不要了|这个标题不要了",
                   ignored="那个单位的合同不要了|这个时间段的会议室不要了|备注那块地不要了")

    def test_a_yes_that_names_what_it_is_about(self):
        one, three = (Ctx(state="confirm", question=q, asked_s=2.0, since_heard=6.0) for q in ("删除「报告.docx」", "删除 3 个文件"))
        self.check(one, confirm_yes="把它删了吧|嗯，把这个文件删了吧|把报告删了吧|好，把报告.docx删掉", correct="把报告二删了吧|只删报告一|把这三个都删了吧", confirm_no="别删")
        self.check(three, confirm_yes="把这三个都删了吧|全删了吧|把它们都删了吧|把这些文件删了吧", correct="把这两个删了吧|只删第一个")
        send = Ctx(state="confirm", question="发送「明天三点开会」", asked_s=2.0, since_heard=6.0)
        self.check(send, confirm_yes="把它发出去吧|把消息发了吧", unclear="把它删了吧", correct="发给李四|改到四点|往后推一小时|提前半小时|改得客气一点")
        self.check(replace(send, since_heard=1.0, asked_s=1.5), ignored="航班推迟了|往后站一点|提前走了啊|会议推迟到周五了")

    def test_yes_and_then_something_else(self):
        send = Ctx(state="confirm", question="发送「明天三点开会」", asked_s=2.0, since_heard=6.0)
        for text, rest in (("发吧，再加个闹钟", "加个闹钟"), ("发吧，然后把桌面上的草稿删了", "把桌面上的草稿删了"), ("发吧，然后关掉微信", "关掉微信"), ("发吧，然后换个壁纸", "换个壁纸")):
            got = decide(text, send)
            self.assertEqual((got.kind, got.text), ("confirm_yes", rest), text)
        self.check(send, correct="发吧，再加一句谢谢|发吧，再把明天改成后天|发吧，然后把标题改成周报|发吧，然后把三点改成四点", add="还有，把第三列删掉")

    def test_that_should_not_have_been_taken_back(self):
        self.check(Ctx(since_task=3.0, undone=True), correct="撤错了|撤多了|退多了|不该撤的|刚才不该撤|别撤", rollback="撤错了，恢复原样|再回退一步|回退")
        self.check(JUST, unclear="撤错了", ignored="退多了|不该撤的|别撤")

    def test_who_is_it_for_does_not_ask_for_leave_to_send(self):
        for text in ("好的", "可以", "对"):
            self.assertEqual(decide(text, Ctx(question="发给谁？", asked_s=3.0, since_task=3.0, since_heard=9.0)).route, "reply")
            self.assertEqual(decide(text, Ctx(question="写好了，现在发吗？", asked_s=3.0, since_task=3.0, since_heard=9.0)).route, "go")
        self.check(replace(WHICH, asked_s=40.0), ignored="算了一下，大概要三千块", stop="算了", add="算了，就用终稿吧", replace="算了，打开画图")

    def test_an_order_about_something_else_is_no_answer(self):
        ask = lambda q: Ctx(question=q, asked_s=4.0, since_task=4.0, since_heard=9.0)  # noqa: E731
        for q in ("有两个报告，是初稿还是终稿？", "发给谁？", "内容写什么？", "负责人是刘洋吗？"):
            self.check(ask(q), request="打开设置|打开计算器|最大化窗口")
        for q in ("有两个报告，是初稿还是终稿？", "发给谁？", "负责人是刘洋吗？"):
            self.check(ask(q), request="把第三行删了|先把第三行改成合计|新建一个文件夹|声音调小一点")
            self.assertEqual([(d.kind, d.route, d.text) for d in [decide("顺便把标题加粗", ask(q))]], [("add", "", "把标题加粗")])
        for q, answers in (("有两个报告，是初稿还是终稿？", "打开初稿|先把终稿打开|第二个|随便"), ("发给谁？", "发给张三|给张三发|张三"), ("内容写什么？", "提醒大家明天开会|把合同带上|明天三点开会|把时间改成三点|把第三行删了|顺便把标题加粗|新建一个群"),
                           ("要保存还是丢掉？", "先保存|保存"), ("B2 里已经有 80，要盖掉吗？", "把B2改成65|盖掉"), ("要打开哪个文件？", "打开合同")):
            for text in answers.split("|"):
                self.assertEqual(decide(text, ask(q)).route, "reply", (q, text))

    def test_what_to_write_goes_on_after_a_breath(self):
        more = Ctx(state="working", question="内容写什么？", asked_s=2.0, settled="answered", since_heard=1.8)
        self.check(more, add="让他带上合同和发票|后天回来上班", stop="停|不用了", hold="等一下|等一下，我接个电话", replace="算了，打开画图", settings="以后不用问我了",
                   ignored="真好|不是我干的|都可以", correct="别点保存，点取消")
        self.check(replace(more, asked_s=9.0, since_heard=9.0), ignored="让他带上合同和发票|后天回来上班")
        self.check(replace(more, question=WHICH.question), ignored="让他带上合同和发票")


# ------------------------------------------------------------------ a running agent with stand-ins
class Hands:
    """Stands in for Executor.run. Every command takes a while and can be interrupted, as the real ones are;
    `fate` says what becomes of one that does not simply work."""

    def __init__(self, ex, takes: float = 0.0):
        self.ex, self.takes, self.fate, self.did, self.at = ex, takes, {}, [], []

    def __call__(self, c, base=None, upcoming=None) -> Outcome:
        k = self.ex.control
        state = self.ex._alive()
        end = time.monotonic() + (self.takes if state == "ok" else 0)
        while state == "ok" and time.monotonic() < end:
            time.sleep(0.002)
            state = "stopped" if k.stop.is_set() else "preempted" if k.preempt else "ok"
        if state != "ok":
            return Outcome("stale" if state == "resumed" else state)
        if self.ex.draft_only and "发送" in str(c):
            return Outcome("refused", "The user wants a draft, nothing may be sent.")
        fate = self.fate.get(str(c), OK)
        if fate == "ask first":
            if not k.ask("支付 35 元" if "支付" in str(c) else "发送给小李"):
                return Outcome("refused", "The user said no.")
            fate = OK
        if c.op in ENDS:
            return Outcome(c.op, c.text)
        if c.op == "look":
            return Outcome("stale")
        if fate.ok:
            if c.op == "say":
                self.ex.emit({"type": "say", "text": c.text})
            self.did.append(str(c))
            self.at.append(time.monotonic())
            self.ex.dirty = True
        return fate


class Model:
    """Stands in for the planner's link. `plans` are the replies in turn: lines, a pause in seconds, an
    exception to raise, or a function to call. Records what it was sent."""

    def __init__(self, brain, *plans):
        self.plans, self.sent, self.calls, self.new_plan = list(plans), [], [], None
        self.lock, self.writing = threading.Lock(), False
        self.brain, self.steers, self.tasks = brain, [], []
        brain.live, brain.steer = self.live, self.steer
        for name in ("begin_task", "end_task", "prepare"):
            setattr(brain, name, lambda name=name, was=getattr(brain, name): (self.calls.append(name), was())[1])

    def live(self, messages, *, cancelled=lambda: False, **kw):
        self.sent.append([dict(m) for m in messages])
        self.tasks.append(self.brain.task)
        self.abort = self.brain.abort = threading.Event()
        self.brain.last_stats = {}
        self.new_plan, self.writing = None, True
        plan = list(self.plans.pop(0)) if self.plans else ["done"]
        try:
            if kw.get("primed"):
                yield None
            yield from self.write(plan, cancelled)
        finally:
            self.writing = False

    def write(self, plan, cancelled):
        while True:
            with self.lock:
                if not plan and self.new_plan is None:
                    self.writing = False                       # from here on there is nothing to steer
                    return
                plan = plan or ["look"]
            step = plan.pop(0)
            if isinstance(step, Exception):
                raise step
            until = time.monotonic() + (step if isinstance(step, (int, float)) else 0)
            while True:
                if cancelled() or self.abort.is_set():
                    return
                if self.new_plan is not None:                  # as the link does it: the old plan is void from here
                    plan, self.new_plan = list(self.new_plan), None
                    self.brain.last_stats["steered"] = self.brain.last_stats.get("steered", 0) + 1
                    step = None
                if time.monotonic() >= until or step is None:
                    break
                time.sleep(0.002)
            if callable(step):
                step()
            elif isinstance(step, str):
                yield step

    def steer(self, text) -> bool:
        self.steers.append(text)
        answer = self.on_steer(text)
        with self.lock:
            if self.writing:
                self.new_plan = answer or None
            return self.writing and bool(answer)

    def on_steer(self, text):
        return None

    @property
    def last(self) -> str:
        """The newest message it got."""
        return self.sent[-1][-1]["content"]


class Running(unittest.TestCase):
    """An agent on its own thread. Sentences go in as they do from the recogniser."""
    review = "ask"

    def start(self, *plans, takes: float = 0.0, apps=("记事本", "计算器"), link=False, **cfg):
        self.ev: list[dict] = []
        self.a = a = fake_agent(self.ev.append, Config(**{**PROFILE, "review": self.review, "scene_seconds": 0, **cfg}))
        ex = a.executor
        ex.per.fingerprint.return_value = 1
        ex.launcher = Mock(apps=[{"name": n, "id": n} for n in apps])
        ex.is_app = lambda n: n in apps
        ex.is_window = lambda n: False
        ex.settle = lambda limit=1.4: None
        ex.run = self.hands = Hands(ex, takes)
        ex.may_finish = lambda: ""                             # it would look at the real desktop
        self.model = None if link else Model(a.brain, *plans)
        a.answers.client.live = output("答案")
        a.answers.scenes.grab = lambda edge: FRAME.copy()
        a.refresh_models = lambda: None
        for target in (patch("spacedive.agent.P.Perception", return_value=ex.per), patch("spacedive.agent.P.window_class", return_value=""),
                       patch("spacedive.agent.system.at_work"), patch.multiple("spacedive.actions.person", last=0.0, pressed={}, works=True),
                       patch.object(Config, "save")):
            target.start()
            self.addCleanup(target.stop)
        self.addCleanup(self.finish)
        a.start()
        wait_for(lambda: self.of("ready"))
        return a

    def finish(self):
        self.a.quit()
        self.a.join(2)
        self.assertFalse(self.a.is_alive())

    def of(self, kind):
        return [e for e in list(self.ev) if e["type"] == kind]

    def say(self, text, typed=False):
        self.a.submit(text, "typed" if typed else "voice")

    def settled(self, timeout=3.0):
        """Everything said has been dealt with."""
        wait_for(self.a.idle, timeout)

    def task(self, text, **kw):
        self.say(text, **kw)
        self.settled()
        return self.of("task_done")[-1]["outcome"]

    def busy_with(self, n=1):
        wait_for(lambda: len(self.hands.did) >= n)


EIGHT = "新建八个文件夹，分别叫 一月、二月、三月、四月、五月、六月、七月、八月"
STEPS = [f'type "{i}"' for i in range(1, 9)]


class Replay(unittest.TestCase):
    """The listening corpus through Agent.submit: the moment is rebuilt from what a running agent knows and
    from the recogniser's event, and has to lead to the same decision."""

    def acted(self, row) -> tuple[str, str]:
        a, got = self.a, []
        ctx, now = moment(row["ctx"]), time.monotonic()
        voice = ctx.source == "voice"
        heard = {"audio_s": 1.2, "endpoint_ms": 900} if voice else {}
        if ctx.confidence is not None:
            heard["logprob"] = ctx.confidence
        if ctx.duration is not None:
            heard["voice_s"] = ctx.duration
        began = now - (2.1 if voice else 0)
        at = lambda ago: 0.0 if ago == inf else began - ago  # noqa: E731
        a.cfg = ctx.settings
        a.busy, a.state = ctx.busy, ctx.state
        asked = Asked(ctx.question, at(ctx.asked_s)) if ctx.question else None
        a._confirming, a._open = (asked, None) if ctx.state == "confirm" else (None, asked)
        a._last_done_at, a._heard_at, a._previous = at(ctx.since_task), at(ctx.since_heard), ctx.previous
        a._ignored = (ctx.ignored, now) if ctx.ignored else None
        a.answers.active = ctx.answering
        a.answers.last = lambda: ctx.last_answer
        a.names = lambda: list(ctx.names)
        a.executor.launcher.apps = [{"name": n} for n in ctx.apps]
        a._act = lambda d, t, ctx: got.append((d.kind, d.text))
        a.submit(row["text"], ctx.source, heard)
        return got[0]

    def test_the_agent_decides_as_the_corpus_says(self):
        self.a = fake_agent(lambda ev: None, Config(**PROFILE))
        self.addCleanup(self.a.quit)
        self.a.executor.launcher = Mock(apps=[])
        for split in ("dev", "held"):
            rows = [r for r in ROWS if r["split"] == split]
            other = [r["id"] for r in rows if self.acted(r) != (lambda d: (d.kind, d.text))(decide(r["text"].strip(" ,，。.!！?？;；、"), moment(r["ctx"])))]
            self.assertEqual(other, [], split)
        # What the worker's comma or question mark says is lost on the way in; that must not cost anything.
        self.assertGreaterEqual(sum(right(r, Got(*self.acted(r))) for r in ROWS if r["split"] == "held"), 125)
        self.assertEqual([r["id"] for r in ROWS if r["split"] == "dev" and not right(r, Got(*self.acted(r)))], [])


class WhileItWorks(Running):
    def test_a_question_is_answered_and_the_work_goes_on(self):
        self.start([*STEPS, "done"], takes=0.03)
        during = []

        def slow(req, **kw):
            during.append(len(self.hands.did))
            time.sleep(0.1)
            during.append(len(self.hands.did))
            yield "五个"

        self.a.answers.client.live = slow
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.say("屏幕上有几个按钮")
        self.settled()
        self.assertGreater(during[1], during[0])
        self.assertEqual([e["text"] for e in self.of("answer_end")], ["五个"])
        self.assertEqual(self.hands.did, STEPS)
        self.assertFalse(self.of("paused") or self.of("stopped"))
        self.assertEqual(len(self.model.sent), 1)

    def test_other_peoples_talk_and_nods_change_nothing(self):
        self.start([*STEPS, "done"], takes=0.03)
        self.say("把这些都填进表里")
        for i, text in enumerate(("楼下咖啡店又打折了", "嗯嗯", "今天中午吃什么好呢", "好的", "那个快递到了没有"), 1):
            self.busy_with(i)
            self.say(text)
        self.settled()
        self.assertEqual(self.hands.did, STEPS)
        self.assertEqual(len(self.model.sent), 1)
        self.assertFalse(self.of("paused") or self.of("stopped") or self.of("answer_start") or self.of("queued"))

    def test_a_long_story_next_to_it_does_not_hold_the_work_up(self):
        self.start([*STEPS, "done"], takes=0.01)
        hear = wire(self.a)
        self.say("把这些都填进表里")
        self.busy_with()
        hear({"type": "speech_start"})
        for text in ("楼下咖啡店", "楼下咖啡店又打折了，我昨天", "楼下咖啡店又打折了，我昨天去看了一下"):
            hear({"type": "partial", "text": text})
        wait_for(lambda: len(self.hands.did) == 8)             # done while the other person is still talking
        hear({"type": "final", "text": "楼下咖啡店又打折了，我昨天去看了一下，人很多"})
        self.settled()

    def test_words_that_may_be_a_stop_hold_the_next_command_back(self):
        self.start([*STEPS, "done"], takes=0.01)
        hear = wire(self.a)
        self.say("把这些都填进表里")
        self.busy_with()
        hear({"type": "speech_start"})
        time.sleep(0.05)
        n = len(self.hands.did)
        hear({"type": "partial", "text": "停车"})
        time.sleep(0.06)
        self.assertEqual(len(self.hands.did), n)
        hear({"type": "dropped", "text": "", "why": "too_short"})
        self.settled()
        self.assertEqual(self.hands.did, STEPS)

    def test_wait_then_chatter_then_go_on(self):
        self.start([*STEPS, "done"], takes=0.02)
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.say("等一下")
        self.assertEqual(self.a.state, "paused")
        time.sleep(0.05)
        n = len(self.hands.did)
        self.say("楼下咖啡店又打折了")
        self.say("屏幕上有几个按钮")
        wait_for(lambda: self.of("answer_end"))
        time.sleep(0.05)
        self.assertEqual((len(self.hands.did), self.a.state, self.a.idle()), (n, "paused", False))
        self.say("好了，继续")
        self.settled()
        self.assertEqual(self.hands.did, STEPS)

    def test_one_more_thing_is_done_before_it_is_finished(self):
        self.start([0.3, 'type "1"', "done"], ['type "1"', 'key ctrl+s', "done"], takes=0.05)
        self.say("把这些都填进表里")
        wait_for(lambda: self.of("thinking"))
        self.say("然后保存")
        self.settled()
        self.assertEqual(self.hands.did, ['type "1"', "key ctrl+s"])
        self.assertIn("The user said more while you were at it: 保存", self.model.last)
        self.assertEqual(len(self.of("task_done")), 1)

    def test_a_second_sentence_does_not_wait_for_the_first(self):
        """It was read when the first was over: "第二句话很可能是对第一句话的补充"."""
        for then in ("用英文写", "打开计算器", "标题要大一点", "还有明天的也写上", "用红色", "三百字左右", "给老板看的", "字体大一点", "要正式一点"):
            with self.subTest(then):
                self.start([*[f'type "{i}"' for i in range(1, 9)], "done"], ['type "x"', "done"], takes=0.05, ignore_chatter=False)
                self.say("把这些都填进表里")
                self.busy_with(2)
                began = time.monotonic()
                self.say(then)
                wait_for(lambda: len(self.model.sent) == 2)
                self.assertLess(time.monotonic() - began, 0.8)
                self.settled()
                self.assertLess(len(self.hands.did), 6)              # what was left of the first plan is not carried out
                self.assertEqual(self.hands.did[-1], 'type "x"')
                self.assertRegex(self.model.last, "The user said more while you were at it: |the whole request is: ")
                self.assertIn("把这些都填进表里", " ".join(m["content"] for m in self.model.sent[-1]))
                self.assertEqual(len(self.of("task_done")), 1)
                self.finish()

    def test_told_not_to_listen_it_stops_and_does_not_listen(self):
        for said in ("静音", "mute", "Mute.", "你静音", "别听了", "不要再听了", "先别听我说话", "闭麦", "关掉麦克风", "stop listening", "mute yourself",
                     "就是静音", "OK，把自己mute", "把你自己静音", "呃，停，我说的是把你自己静音，就是不要听我说话", "停，我说的是把你自己静音，就是不要听我说话"):
            with self.subTest(said):
                self.start([*[f'type "{i}"' for i in range(1, 9)], "done"], takes=0.05)
                self.say("把这些都填进表里")
                self.busy_with(2)
                self.say(said)
                self.settled()
                self.assertLess(len(self.hands.did), 5)
                self.assertEqual([e["on"] for e in self.of("mute")], [True])
                self.finish()
        for said, kind in (("取消静音", "mute"), ("继续听", "mute"), ("电脑静音", "request"), ("把声音关掉", "request"), ("把视频静音", "request"), ("静音这个标签页", "request"),
                           ("不要静音", "mute"), ("我说的是把电脑静音，不是你", "request")):
            self.assertEqual(decide(said, Ctx()).kind, kind, said)

    def test_what_it_can_do_with_itself(self):
        for said, do in (("别挡着我", "aside"), ("把你自己藏起来", "hide"), ("你挪到右下角", "move bottom right"), ("别消失", "pin")):
            with self.subTest(said):
                self.start(["done"])
                self.say(said)
                wait_for(lambda: self.of("self"))
                self.assertEqual([e["do"] for e in self.of("self")], [do])
                self.finish()

    def test_whether_it_worked_is_answered_from_what_happened(self):
        self.start(['fail "表格没有响应，这一行没有加上"'])
        asked = []
        self.a.answers.client.live = lambda req, **kw: (asked.append(str(req)), iter(["没有"]))[1]
        self.task("在最下面加一行，合同，刘洋，10")
        self.say("做完了吗")
        self.settled()
        wait_for(lambda: self.of("answer_end"))
        self.assertTrue(not asked or "这一行没有加上" in asked[-1] or "在最下面加一行" in asked[-1], asked)

    def test_who_answers_their_questions_knows_how_it_stands(self):
        self.start([*[f'type "{i}"' for i in range(1, 7)], "done"], takes=0.03)
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.assertEqual(self.a._work(), "正在替用户做：把这些都填进表里。")
        self.say("等一下")
        self.assertIn("现在停着", self.a._work())
        self.say("继续")
        self.settled()
        self.assertIn("已经做完", self.a._work())
        self.task("回退")                                   # these hands keep no journal: there is nothing to take back
        self.assertIn("没有什么可做的", self.a._work())
        self.assertNotIn("看不出", self.a._work())


class StopNow(Running):
    """A stop acts within 50 ms, wherever it finds the agent, and nothing is sent to the desktop after it."""

    def stopped_within(self, limit=0.05, by=None):
        n = len(self.hands.did)
        began = time.perf_counter()
        (by or (lambda: self.say("停")))()
        said = time.perf_counter() - began
        wait_for(lambda: not self.a.busy)
        took = time.perf_counter() - began
        self.assertLess(took, limit)
        self.assertLess(said, 0.02)                            # the caller never waits for the task
        time.sleep(0.05)
        self.assertEqual(len(self.hands.did), n)
        self.assertEqual(self.of("task_done")[-1]["outcome"], "stopped")

    def test_in_a_command(self):
        self.start([*STEPS, "done"], takes=0.4)
        self.say("把这些都填进表里")
        time.sleep(0.1)
        self.stopped_within()

    def test_while_the_model_is_thinking(self):
        self.start([5.0, "done"])
        self.say("把这些都填进表里")
        wait_for(lambda: self.model.sent)
        self.stopped_within()

    def test_between_two_lines_of_the_plan(self):
        self.start(['type "1"', 5.0, 'type "2"', "done"])
        self.say("把这些都填进表里")
        self.busy_with()
        self.stopped_within()

    def test_while_it_asks(self):
        for review in ("ask", "timed"):
            with self.subTest(review):
                self.start(['click "发送"', 'type "1"', "done"], review=review)
                self.hands.fate['click "发送"'] = "ask first"
                self.say("把这些都填进表里")
                wait_for(lambda: self.a.state == "confirm")
                self.stopped_within()
                self.finish()

    def test_while_it_is_paused(self):
        self.start([*STEPS, "done"], takes=0.01)
        self.say("把这些都填进表里")
        self.busy_with()
        self.say("等一下")
        wait_for(lambda: self.a.control.in_pause)
        self.stopped_within()

    def test_while_a_correction_is_on_its_way(self):
        self.start([5.0, "done"])
        free = threading.Event()
        self.addCleanup(free.set)
        self.model.on_steer = lambda text: free.wait(1) and None
        self.say("把这些都填进表里")
        wait_for(lambda: self.model.sent)
        began = time.perf_counter()
        self.say("不对，是第二张表")
        self.assertLess(time.perf_counter() - began, 0.02)     # the steer takes up to a second, not the caller
        wait_for(lambda: self.model.steers)
        self.stopped_within()
        free.set()
        time.sleep(0.05)                                       # the correction does not come back as a task of its own
        self.assertEqual((len(self.of("task")), self.a.idle()), (1, True))
        self.assertEqual(self.task("把这些都填进表里"), "done")

    def test_while_it_waits_for_the_rest_of_a_list(self):
        self.start()
        self.say("新建8个文件夹")
        self.assertFalse(self.a.idle())
        self.say("停")
        self.assertTrue(self.a.idle())
        time.sleep(1.0)
        self.assertFalse(self.of("task") or self.hands.did)

    def test_while_the_pointer_is_moving_and_in_a_wait(self):
        """The real executor, with a device that only takes notes."""
        for line in ('click "保存" #2', "wait 1500"):
            with self.subTest(line):
                self.start([line, "key ctrl+s", "done"], pointer="system", action_speed="deliberate")
                ex = self.a.executor
                del ex.run
                moves = []
                ex.input.cursor.return_value = (0, 0)
                ex.input.move.side_effect = lambda x, y: moves.append(time.perf_counter())
                ex.glide = ex.glide_next = 0.6
                for target, value in [("user32.GetForegroundWindow", 42), ("P.window_pid", 4), ("P.process_name", "mock.exe")]:
                    hook = patch("spacedive.executor." + target, return_value=value)
                    hook.start()
                    self.addCleanup(hook.stop)
                self.say("把这些都填进表里")
                wait_for(lambda: len(moves) > 5 if "click" in line else self.model.sent)
                time.sleep(0.05)
                stop = time.perf_counter()
                self.stopped_within()
                self.assertFalse([m for m in moves if m > stop + 0.03])
                ex.input.click.assert_not_called()
                ex.input.combo.assert_not_called()
                self.finish()

    def test_said_while_still_speaking(self):
        self.start([*STEPS, "done"], takes=0.02)
        hear = wire(self.a)
        self.say("把这些都填进表里")
        self.busy_with()
        hear({"type": "speech_start"})
        self.stopped_within(by=lambda: hear({"type": "partial", "text": "停", "stable": True, "ending": "now"}))
        hear({"type": "final", "text": "停。", "ms": 120, "audio_s": 0.4, "endpoint_ms": 300, "why": "now"})
        self.settled()
        self.assertEqual(len(self.of("stopped")), 1)           # the second time it was already done
        self.assertEqual(self.task("把这些都填进表里"), "done")  # and what comes next is not swallowed

    def test_wait_said_while_still_speaking(self):
        self.start([*STEPS, "done"], takes=0.02)
        hear = wire(self.a)
        self.say("把这些都填进表里")
        self.busy_with()
        hear({"type": "speech_start"})
        hear({"type": "partial", "text": "等一下", "stable": True})
        self.assertEqual(self.a.state, "paused")
        hear({"type": "final", "text": "等一下。", "audio_s": 0.6, "endpoint_ms": 300})
        self.assertEqual((self.a.state, len(self.of("paused"))), ("paused", 1))
        self.say("继续")
        self.settled()
        self.assertEqual(self.hands.did, STEPS)


class Asking(Running):
    """Before something that cannot be undone."""

    def ask(self, review="ask", seconds=0.3, plans=(['click "发送"', 'type "1"', "done"],)):
        self.start(*plans, review=review, review_seconds=seconds)
        self.hands.fate['click "发送"'] = "ask first"
        self.say("把周报发给小李")
        wait_for(lambda: self.a.state == "confirm")
        self.a._confirming.at -= 2                             # it has been on the screen long enough to be read

    def test_only_an_answer_closes_the_question(self):
        self.ask()
        for text in ("屏幕上有几个按钮", "嗯嗯", "楼下咖啡店又打折了", "然后关掉微信"):
            self.say(text)
        wait_for(lambda: self.of("answer_end"))
        time.sleep(0.05)
        self.assertEqual((self.a.state, self.hands.did), ("confirm", []))
        self.say("确认发送")
        self.settled()
        self.assertEqual(self.hands.did[0], 'click "发送"')
        self.assertIn("The user added: 关掉微信", self.model.last)

    def test_no_means_no(self):
        self.ask()
        self.say("先别发")
        self.settled()
        self.assertEqual((self.hands.did, self.of("task_done")[-1]["outcome"]), ([], "stopped"))

    def test_a_correction_is_no_approval_and_no_end(self):
        self.ask(plans=(['click "发送"', "done"], ['type "后天"', "done"]))
        self.say("不对，内容改成后天开会")
        self.settled()
        self.assertEqual(self.hands.did, ['type "后天"'])
        self.assertIn("said neither yes nor no but: 不对，内容改成后天开会", self.model.last)
        self.assertEqual(self.of("task_done")[-1]["outcome"], "done")

    def test_silence_is_a_yes_only_where_that_was_agreed(self):
        self.ask("timed", 0.15)
        self.settled()
        self.assertEqual(self.hands.did[0], 'click "发送"')

    def test_silence_is_never_a_yes_to_money(self):
        self.start(['click "支付"', "done"], review="timed", review_seconds=0.15)
        self.hands.fate['click "支付"'] = "ask first"
        self.say("打开订单页面，点支付")
        wait_for(lambda: self.a.state == "confirm")
        time.sleep(0.5)
        self.assertEqual((self.a.state, self.hands.did, self.of("confirm")[-1]["seconds"]), ("confirm", [], 0))

    def test_wait_stops_the_countdown(self):
        self.ask("timed", 0.15)
        self.say("等一下")
        time.sleep(0.4)
        self.assertEqual((self.a.state, self.hands.did), ("confirm", []))
        self.assertTrue(self.of("confirm_hold"))
        self.say("发吧")
        self.settled()
        self.assertEqual(self.hands.did[0], 'click "发送"')

    def test_the_countdown_does_not_run_out_while_they_are_speaking(self):
        self.ask("timed", 0.15)
        self.a.hearing(True)
        time.sleep(0.4)
        self.assertEqual((self.a.state, self.hands.did), ("confirm", []))
        self.say("不要发")
        self.settled()
        self.assertEqual(self.hands.did, [])


class OneSentenceInPieces(Running):
    def names(self):
        return [d.removeprefix('type "').removesuffix('"') for d in self.hands.did if d.startswith("type")]

    def setUp(self):
        self.start()
        self.a.fast = fast = Mock()

        def plan(text):
            if text.startswith("打开"):
                first, _, rest = text.partition("，然后")
                return [Command("open", text=first.removeprefix("打开"))], [first], rest
            if "文件夹" not in text or "叫" not in text:
                return [], [], text
            names = [n for n in text.split("叫")[1].strip().split("，")[0].split("、") if n]
            return [Command("type", text=n) for n in names], [text], ""

        fast.plan.side_effect = plan
        fast.match.side_effect = lambda head: [Command("open", text=head.removeprefix("打开"))] if head.startswith("打开") else None
        fast.front.return_value = None

    def test_the_names_come_after_a_pause(self):
        self.say("新建两个文件夹")
        time.sleep(0.2)
        self.say("分别叫文案、素材")
        self.settled()
        self.assertEqual(self.names(), ["文案", "素材"])
        self.assertEqual(len(self.of("task")), 1)

    def test_a_list_that_grows_while_it_is_worked_on(self):
        self.hands.takes = 0.05
        self.say("新建四个文件夹，分别叫一月、二月")
        self.busy_with()
        self.say("那个快递到了没有")
        self.say("三月、四月")
        self.settled()
        self.assertEqual(self.names(), ["一月", "二月", "三月", "四月"])
        self.assertFalse(self.of("stopped") or self.model.sent)

    def test_a_list_that_grows_right_after_it_was_done(self):
        self.say("新建四个文件夹，分别叫一月、二月")
        self.settled()
        self.say("三月、四月")
        self.settled()
        self.assertEqual(self.names(), ["一月", "二月", "三月", "四月"])

    def test_a_program_is_opened_before_the_sentence_is_over(self):
        self.model.plans = [['type "你好"', "done"]]
        hear = wire(self.a)
        hear({"type": "speech_start"})
        for _ in range(2):
            hear({"type": "partial", "text": "打开记事本，然后写上"})
        self.busy_with()
        self.assertEqual(self.hands.did, ['open "记事本"'])
        hear({"type": "final", "text": "打开记事本，然后写上你好", "audio_s": 2.0, "endpoint_ms": 300})
        self.settled()
        self.assertEqual(len(self.hands.did), 2)
        self.assertEqual(self.hands.did[0], 'open "记事本"')         # once, not again with the whole sentence
        self.assertIn("Task: 打开记事本，然后写上你好", self.model.last)
        self.assertIn("carried out already", self.model.last)

    def test_a_first_part_that_failed_has_not_been_carried_out(self):
        self.start(['fail "没有打开的表格"'], ["done"])
        self.say("在表格里加几个月份，分别是一月、二月")
        self.settled()
        self.assertEqual(self.of("task_done")[-1]["outcome"], "fail")
        self.say("三月、四月")
        self.settled()
        self.assertIn("一月、二月、三月、四月", self.model.last)
        self.assertNotIn("has been carried out already", self.model.last)


class Planning(Running):
    def test_a_command_runs_while_the_plan_is_still_being_written(self):
        seen = []
        self.start(['type "1"', 0.05, lambda: seen.append(list(self.hands.did)), 'type "2"', "done"])
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertEqual(seen, [['type "1"']])
        self.assertEqual(self.of("task_done")[-1]["steps"], 1)

    def test_one_conversation_from_the_first_step_to_the_last(self):
        self.start(['type "1"', "look"], ['type "2"', "done"])
        self.task("把这些都填进表里")
        self.assertIsNotNone(self.model.tasks[0])
        self.assertIs(self.model.tasks[0], self.model.tasks[1])
        self.assertIsNone(self.a.brain.task)
        first, second = self.model.sent
        self.assertEqual(second[:len(first)], first)
        self.assertEqual(second[-2], {"role": "assistant", "content": 'type "1"'})
        self.assertIn("Changed since last time:\n", second[-1]["content"])
        self.assertNotIn("Task:", second[-1]["content"])

    def test_the_language_of_office_is_told_before_it_is_in_front(self):
        for title, told in (("Book1 - Excel", True), ("无标题", False)):
            with self.subTest(title):
                self.start(["done"])
                self.a.executor.windows = lambda: [P.WindowInfo(7, title, "EXCEL.EXE" if told else "notepad.exe", 7, False)]  # noqa: B023
                with patch("spacedive.ahead.office_language", lambda: "en-us"):
                    self.task("把这些都填进表里")
                self.assertEqual("The menus of Office are in en-us." in self.model.last, told)
                self.doCleanups()

    def test_a_failure_is_reported_and_not_taken_for_done(self):
        self.start(['type "1"', 'click "打印"', 'type "3"', "done"], ["done"])
        self.hands.fate['click "打印"'] = Outcome("missing", "nothing here is called 打印", ('[button] "打印预览"',))
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertEqual(self.hands.did, ['type "1"'])
        self.assertEqual(self.model.sent[1][-2]["content"], 'type "1"')              # only what was carried out
        self.assertTrue(self.model.last.startswith(
            'Command 2 failed: click "打印": nothing here is called 打印; candidates: [button] "打印预览".\nChanged since last time:\n'), self.model.last)

    def test_a_line_that_cannot_be_read_stops_the_plan(self):
        self.start(['type "1"', "click", 'type "3"', "done"], ["done"])
        self.task("把这些都填进表里")
        self.assertEqual(self.hands.did, ['type "1"'])
        self.assertIn("Command 2 failed: click: this line could not be read as a command.", self.model.last)

    def test_done_counts_only_when_nothing_is_unproved(self):
        self.start(['type "1"', "done"], ["key ctrl+s", "done"])
        why = ["The file is not on the disk yet.", ""]
        self.a.executor.may_finish = lambda: why.pop(0)
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertIn("Command 2 failed: done: The file is not on the disk yet.", self.model.last)
        self.assertEqual(self.hands.did, ['type "1"', "key ctrl+s"])

    def test_it_does_not_insist_forever(self):
        self.start(*[["done"]] * 9)
        self.a.executor.may_finish = lambda: "The file is not on the disk yet."
        self.assertEqual(self.task("把这些都填进表里"), "fail")
        self.assertLessEqual(len(self.model.sent), 3)

    def test_it_says_so_when_it_cannot(self):
        self.start(['fail "这里没有叫合同的文件"'])
        self.assertEqual(self.task("把合同改成草稿"), "fail")
        self.assertEqual([e["text"] for e in self.of("say")], ["这里没有叫合同的文件"])
        self.assertEqual(len(self.model.sent), 1)

    def test_silence_before_the_first_line_is_asked_about_once_more(self):
        self.start([TimeoutError()], ['type "1"', "done"])
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertEqual((self.hands.did, len(self.model.sent)), (['type "1"'], 2))
        self.assertEqual(self.model.sent[0], self.model.sent[1])
        self.assertFalse(self.of("error"))

    def test_a_dead_link_is_no_done(self):
        self.start([TimeoutError()], [TimeoutError()])
        self.assertEqual(self.task("把这些都填进表里"), "fail")
        self.assertEqual((len(self.model.sent), len(self.of("error"))), (2, 1))

    def test_a_plan_that_breaks_off_is_finished_not_repeated(self):
        self.start(['type "1"', TimeoutError()], ['type "2"', "done"])
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertEqual(self.hands.did, ['type "1"', 'type "2"'])
        self.assertEqual(self.model.sent[1][-2]["content"], 'type "1"')
        self.assertIn("connection was lost", self.model.last)

    def test_a_forbidden_command_is_reported_and_a_refused_one_ends_it(self):
        self.start(['type "明天开会"', 'click "发送"', "done"], ["done"])
        self.assertEqual(self.task("给小李写一句，明天开会，先别发"), "done")
        self.assertIn("nothing may be sent", self.model.last)


LETTER = "打开记事本，给老师写一封请假条"


class ThinkingAhead(Running):
    """The program is opened by the app itself, and the model begins with the rest at the same moment."""
    opening = 'open "记事本"'

    def slowly(self, *then):
        """The program takes a while to open; `then` happens meanwhile. The model's first request is there before it is open."""
        def run(c, base=None, upcoming=None):
            if str(c) == self.opening:
                wait_for(lambda: self.model.sent)
                for step in then:
                    step()
            return self.hands(c, base, upcoming)
        self.a.executor.run = run

    def start(self, *plans, **more):
        a = super().start(*plans, **more)
        self.windows()
        return a

    def windows(self, writing=("", "", ""), process="notepad.exe", **more):
        """What is in front from now on: an empty editor, unless told otherwise."""
        self.a.executor.per.snapshot.return_value = replace(self.a.executor.per.snapshot.return_value, writing=writing, process=process, **more)

    def test_the_model_is_asked_while_the_program_still_opens(self):
        self.start(['type "老师您好"', "done"])
        early = []
        self.slowly(lambda: early.append((list(self.hands.did), len(self.model.sent))))
        self.assertEqual(self.task(LETTER), "done")
        self.assertEqual(early, [([], 1)])
        self.assertEqual((self.hands.did, len(self.model.sent)), ([self.opening, 'type "老师您好"'], 1))
        said = self.model.sent[0][0]["content"]
        self.assertIn("Do only what remains: 给老师写一封请假条", said)
        self.assertIn("not on the screen yet", said)
        self.assertNotIn("Elements:", said)                    # nothing is claimed about a window that is not there

    def test_nothing_of_it_is_done_before_the_program_is_there(self):
        self.start(['type "老师您好"', "done"])
        self.slowly(lambda: time.sleep(0.15), lambda: self.assertEqual(self.hands.did, []))
        self.task(LETTER)
        self.assertEqual(self.hands.did, [self.opening, 'type "老师您好"'])

    def again(self, *what, said=1):
        """The first reply was thrown away, and the second one was made from the screen."""
        first, second = self.model.sent
        self.assertEqual(len(second), said)
        for text in ("Elements:", *what):
            self.assertIn(text, second[-1]["content"])
        self.assertIsNot(*self.model.tasks)                    # another conversation: nothing in it was "carried out"
        self.assertNotIn("not on the screen yet", second[-1]["content"])

    def test_when_it_does_not_open_the_model_is_asked_again(self):
        self.start(['type "老师您好"', "done"], ["done"])
        self.slowly()
        self.hands.fate[self.opening] = Outcome("failed", "It does not start.")
        self.assertEqual(self.task(LETTER), "done")
        self.assertEqual(self.hands.did, [])
        self.again("Task: " + LETTER, "It does not start.")

    def test_when_something_is_in_it_already_the_model_is_asked_again(self):
        """The editor of Windows brings back what was open in it the last time. When it does not say, that is no "empty" either."""
        for more in ({"writing": ("买菜", "", "")}, {"writing": None}):
            with self.subTest(more):
                self.start(['type "老师您好"', "done"], ['type "看过了"', "done"])
                self.slowly(lambda: self.windows(**more))  # noqa: B023
                self.task(LETTER)
                self.assertEqual(self.hands.did, [self.opening, 'type "看过了"'])
                self.again("has already carried out this part of the task: 打开记事本", "Do only what remains")
                self.doCleanups()

    def test_a_menu_or_a_question_over_it_has_to_be_seen(self):
        self.start(['type "老师您好"', "done"], ["done"])
        els = self.a.executor.snap.elements
        self.slowly(lambda: self.windows(elements=[*els, replace(els[0], id=9, popup=True)]))
        self.task(LETTER)
        self.assertEqual(self.hands.did, [self.opening])
        self.again()

    def test_stop_while_it_opens(self):
        self.start(['type "老师您好"', "done"])
        self.slowly(lambda: self.say("停"), lambda: wait_for(self.a.control.stop.is_set))
        self.say(LETTER)
        self.settled()
        self.assertEqual((self.hands.did, len(self.model.sent)), ([], 1))
        self.assertIsNone(self.a._ahead)
        self.assertIsNone(self.a.brain.task)

    def test_what_is_said_while_it_opens_counts(self):
        self.start(['type "老师您好"', "done"], ['type "看过了"', "done"])
        self.slowly(lambda: self.say("顺便把标题加粗"), lambda: wait_for(lambda: self.a._additions or self.a._grown))
        self.say(LETTER)
        self.settled()
        self.assertEqual(self.hands.did, [self.opening, 'type "看过了"'])
        self.again("标题加粗")

    def test_what_it_has_to_see_first_it_is_shown(self):
        self.start(["look"], ['type "老师您好"', "done"])
        self.slowly()
        self.assertEqual(self.task(LETTER), "done")
        second = self.model.sent[1]
        self.assertIs(*self.model.tasks)                       # the same conversation goes on
        self.assertIn("Elements:", second[-1]["content"])
        self.assertNotIn("Changed since last time", second[-1]["content"])        # it had not seen anything yet
        self.assertEqual(self.hands.did, [self.opening, 'type "老师您好"'])

    def test_when_the_link_fails_it_is_asked_again_with_the_screen(self):
        for bad in (TimeoutError(), RuntimeError("no link")):
            with self.subTest(bad):
                self.start([bad], ['type "老师您好"', "done"])
                self.slowly()
                self.assertEqual(self.task(LETTER), "done")
                self.assertEqual(self.hands.did, [self.opening, 'type "老师您好"'])
                self.assertIn("Elements:", self.model.last)
                self.assertFalse(self.of("error"))
                self.doCleanups()

    def test_what_has_to_be_seen_first_is_not_thought_out_ahead(self):
        for text, open_already in ((LETTER, True), ("打开记事本，看看里面写了什么", False), ("打开记事本，点一下左上角的图标", False)):
            with self.subTest(text, open_already=open_already):
                self.start(["done"])
                self.a.executor.is_window = lambda n: open_already  # noqa: B023
                self.a.fast.is_window = lambda n: open_already  # noqa: B023
                self.task(text)
                self.assertEqual(len(self.model.sent), 1)
                self.assertIn("Elements:", self.model.last)
                self.doCleanups()

    def test_a_look_at_what_it_was_not_shown_yet_is_no_circle(self):
        """The window may still be loading when it is seen for the first time."""
        self.start(["look"], ["look"], ['type "老师您好"', "done"])
        self.slowly()
        self.assertEqual(self.task(LETTER), "done")

    def test_a_window_that_is_still_loading_may_be_looked_at_again(self):
        """Steam needs a while. The same window looked at twice is another matter."""
        for changes, outcome in ((True, "done"), (False, "fail")):
            with self.subTest(changes):
                self.start(["look"], ["look"], ["look"], ["done"])
                titles = iter(range(100))
                shown = self.a.executor.per.snapshot.return_value
                self.a.executor.per.snapshot = lambda *a, **k: replace(shown, title=f"正在载入 {next(titles)}" if changes else "正在载入")  # noqa: B023
                self.assertEqual(self.task("把这些都填进表里"), outcome)
                self.doCleanups()

    def test_going_through_things_is_no_circle(self):
        """Four receipts, one after another in the picture viewer: three times "the next one" was called being stuck. Opened, closed, opened and closed is."""
        new = lambda: iter(f"小票 {n}" for n in range(100))  # noqa: E731
        for says, titles, outcome in ((['key right'], new(), "done"), (['key right', 'wait 300'], iter(["照片"] * 100), "done"), (['click "下一张"'], new(), "done"),
                                      (['click "下一张"'], iter(["照片"] * 100), "fail"), (['click "菜单"'], iter(["开", "关"] * 50), "fail"),
                                      (['type "你好"'], new(), "fail")):
            with self.subTest(says):
                self.start(*[says] * 6, ["done"])
                shown = self.a.executor.per.snapshot.return_value
                self.a.executor.per.snapshot = lambda *a, **k: replace(shown, title=next(titles))  # noqa: B023
                self.assertEqual(self.task("把这几张都看一遍，填进表里"), outcome)
                self.doCleanups()

    def test_a_list_that_gets_shorter_and_a_figure_that_goes_up_are_no_circle(self):
        """Eight notices closed one by one, five chats deleted with two clicks each, a copy that is waited for, a page made larger, fifteen pictures under a counter."""
        row = lambda n, name: Element(n, "text", name, (10, 90 + 30 * n, 300, 110 + 30 * n))  # noqa: E731
        some = lambda n: [row(i, f"通知 {i}") for i in range(n)]  # noqa: E731
        for says, faces, outcome in (([['click "关闭"']] * 8, [some(8 - n) for n in range(12)], "done"),
                                     ([['click "更多"'], ['click "删除"']] * 5, [some(6 - n // 2) + ([row(9, "删除"), row(10, "置顶")] if n % 2 else []) for n in range(14)], "done"),
                                     ([["wait 3000"]] * 6, [[row(0, f"已完成 {15 * n} %")] for n in range(12)], "done"),
                                     ([['click "放大"']] * 5, [[row(0, f"缩放 {100 + 10 * n} %")] for n in range(12)], "done"),
                                     ([['click "下一张"']] * 15, [[row(0, f"第{n + 1}张，共16张")] for n in range(20)], "done"),
                                     ([['click "更多"']] * 9, [[row(0, "a")] + ([row(9, "删除"), row(10, "置顶")] if n % 2 else []) for n in range(14)], "fail"),       # open, shut, open, shut
                                     ([['click "播放"']] * 9, [[row(0, f"00:{n:02} / 02:10")] for n in range(14)], "fail")):
            with self.subTest(says=says[0]):
                self.start(*says, ["done"])
                shown, left = self.a.executor.per.snapshot.return_value, iter(faces)
                self.a.executor.per.snapshot = lambda *a, **k: replace(shown, elements=[*shown.elements, *next(left)])  # noqa: B023
                self.assertEqual(self.task("把这几张都看一遍，填进表里"), outcome)
                self.doCleanups()

    def test_many_things_are_gone_through_and_a_clock_hides_no_circle(self):
        """Fifteen pictures are no circle either. A menu opened and closed is one, whatever time it is meanwhile."""
        every = lambda text: (text.format(n) for n in range(100))  # noqa: E731
        for says, titles, rounds, outcome in (([['click "下一张"']] * 15, every("小票 {}"), 16, "done"),
                                              ([['click "菜单"'], ['key esc']] * 9, every("歌单 03:{:02}"), 8, "fail"), ([['click "菜单"'], ['key esc']] * 9, every("已下载 {} %"), 8, "fail"),
                                              ([['key space']] * 15, iter(["视频"] * 100), 4, "fail"), ([['key right', 'type "0"']] * 15, iter(["表"] * 100), 4, "fail")):
            with self.subTest(says=says[0], outcome=outcome):
                self.start(*says, ["done"])
                shown = self.a.executor.per.snapshot.return_value
                self.a.executor.per.snapshot = lambda *a, **k: replace(shown, title=next(titles))  # noqa: B023
                self.assertEqual(self.task("把这几张都看一遍，填进表里"), outcome)
                self.assertLessEqual(len(self.model.sent), rounds)
                self.doCleanups()

    def test_a_program_that_may_bring_something_back_is_looked_at_first(self):
        """Obsidian and VS Code open what was open the last time, Office a list of files, a chat has to be found, Steam wants a sign-in."""
        for app in ("Obsidian", "VS Code", "ppt", "PowerPoint", "Word", "WPS", "微信", "Steam", "邮件"):
            with self.subTest(app):
                self.start(["done"], apps=(app, app.lower()))
                self.task(f"打开 {app}，记一句明天交作业")
                self.assertEqual(len(self.model.sent), 1)
                self.assertIn("Elements:", self.model.last)
                self.doCleanups()

    def test_a_browser_is_ready_when_its_tab_is_empty(self):
        for title, ahead in (("新标签页 - Google Chrome", True), ("New Tab - Google Chrome", True), ("我的作业 - Google Chrome", False), ("Google Chrome", False)):
            with self.subTest(title):
                self.opening = 'open "浏览器"'
                self.start(["key ctrl+l", "done"], ["done"], apps=("浏览器",))
                self.slowly(lambda: self.windows(None, "chrome.exe", title=title))  # noqa: B023
                self.task("打开浏览器，去B站搜一下原神")
                self.assertEqual((len(self.model.sent), "key ctrl+l" in self.hands.did), (1, True) if ahead else (2, False))
                self.doCleanups()

    def test_the_date_is_read_off_the_taskbar_first(self):
        self.start(["done"])
        self.task("打开记事本，第一行写今天的日期，第二行写待办事项")
        self.assertIn("Elements:", self.model.sent[0][-1]["content"])

    def test_another_thread_is_made_ready_for_the_next_request(self):
        self.start(['type "老师您好"', "done"])
        self.slowly(lambda: wait_for(lambda: self.model.calls[-1:] == ["prepare"]))
        self.assertEqual(self.task(LETTER), "done")

    def test_another_window_in_front_is_not_the_one_it_was_told_of(self):
        """A ticket system with a reply box came up meanwhile, or Office wants somebody to sign in."""
        self.start(['type "老师您好"', "done"], ["done"])
        self.slowly(lambda: self.windows(process="crm.exe", title="工单 1024"))
        self.assertEqual(self.task(LETTER), "done")
        self.assertEqual(self.hands.did, [self.opening])
        self.again("Task: " + LETTER)

    def test_words_that_are_no_commands_do_not_count_before_it_has_seen_anything(self):
        self.start(["好的，我来写"], ["好的"], ['type "老师您好"', "done"])
        self.slowly()
        self.assertEqual(self.task(LETTER), "done")

    def test_a_sentence_that_goes_on_is_thought_about_while_its_first_step_is_done(self):
        """Spoken, with a "然后" in it: the program is started from the first half."""
        self.start(['type "老师您好"', "done"])
        whole = "打开记事本，然后给老师写一封请假条"

        def rest():
            self.a._go_on("打开记事本", decide(whole, Ctx()))
            wait_for(lambda: self.model.sent)
            self.assertEqual(self.hands.did, [])
        self.during(rest)
        self.assertEqual(self.task("打开记事本"), "done")
        self.assertEqual((self.hands.did, len(self.model.sent)), ([self.opening, 'type "老师您好"'], 1))
        self.assertIn("Do only what remains: 给老师写一封请假条", self.model.sent[0][0]["content"])

    def test_a_sentence_that_goes_on_with_a_program_that_was_open(self):
        self.start(["done"])
        self.a.fast.is_window = lambda n: n == "记事本"
        self.during(lambda: self.a._go_on("打开记事本", decide("打开记事本，然后给老师写一封请假条", Ctx())), lambda: time.sleep(0.1))
        self.assertEqual(self.task("打开记事本"), "done")
        self.assertIn("Elements:", self.model.sent[0][-1]["content"])

    def during(self, *steps):
        def run(c, base=None, upcoming=None):
            if str(c) == self.opening:
                for step in steps:
                    step()
            return self.hands(c, base, upcoming)
        self.a.executor.run = run

    def test_a_new_document_of_office(self):
        self.opening = "blank"
        for text, there in (("打开 Excel 新建空白工作簿，做一个三个同学的成绩表", True), ("打开 Excel，做一个课程表", False)):
            with self.subTest(text):
                self.start(['type "姓名"', "done"], apps=("excel", "Excel"))
                self.slowly()
                self.task(text)
                said = self.model.sent[0][0]["content"]
                self.assertEqual(("a new, empty workbook" in said, "Elements:" in said), (there, not there))
                self.doCleanups()


class Correcting(Running):
    def test_the_plan_is_changed_while_it_is_written(self):
        self.start(['type "1"', 0.5, 'type "2"', "done"])
        self.model.on_steer = lambda text: ['type "二"', "done"]
        self.say("把这些都填进表里")
        self.busy_with()
        self.say("不对，是第二张表")
        self.settled()
        self.assertEqual(self.hands.did, ['type "1"', 'type "二"'])
        self.assertEqual(len(self.model.sent), 1)              # no second request, no new look
        self.assertTrue(self.model.steers[0].startswith("The user interrupted to correct you: 不对，是第二张表"))
        self.assertEqual(self.of("task_done")[-1]["outcome"], "done")

    def test_what_was_cut_off_is_mentioned_and_the_record_stays_true(self):
        self.start(['type "1"', 'type "2"', 0.5, "done"], ["done"], takes=0.08)
        self.model.on_steer = lambda text: ['type "二"', "look"]
        self.say("把这些都填进表里")
        self.busy_with()
        time.sleep(0.02)
        self.say("不对，是第二张表")
        self.settled()
        self.assertIn('`type "2"` was cut off', self.model.steers[0])
        self.assertEqual(self.hands.did, ['type "1"', 'type "二"'])
        self.assertEqual([m["content"].splitlines()[0] for m in self.model.sent[1][1:4]],
                         ['type "1"', self.model.sent[1][2]["content"], 'type "二"'])
        self.assertIn("不对，是第二张表", self.model.sent[1][2]["content"])

    def test_with_nothing_to_steer_it_comes_with_the_next_look(self):
        self.start(['type "1"', 'type "2"', "done"], ['type "二"', "done"], takes=0.08)
        self.say("把这些都填进表里")
        self.busy_with()
        time.sleep(0.02)
        self.say("不对，是第二张表")
        self.settled()
        self.assertEqual(self.hands.did, ['type "1"', 'type "二"'])
        self.assertIn("The user interrupted to correct you: 不对，是第二张表", self.model.last)
        self.assertEqual(len(self.of("task_done")), 1)

    def test_after_no_wrong_it_waits_for_what_is_right(self):
        self.start([*STEPS, "done"], ['type "二"', "done"], takes=0.03)
        self.say("把这些都填进表里")
        self.busy_with()
        self.say("不对")
        self.assertEqual(self.a.state, "paused")
        self.say("应该是第二张表")
        self.settled()
        self.assertEqual(self.hands.did[-1], 'type "二"')
        self.assertLess(len(self.hands.did), 8)

    def test_right_after_the_task_it_is_about_that_task(self):
        self.start(['type "终稿"', "done"], ['type "草稿"', "done"])
        self.task("把合同这个文件重命名成终稿")
        self.assertEqual(self.task("不对不对，我说错了，应该叫草稿"), "done")
        self.assertIn('The request before this one was "把合同这个文件重命名成终稿" and it has been carried out.', self.model.last)
        self.assertIn("应该叫草稿", self.model.last)
        self.assertFalse(self.of("answer_start"))

    def test_the_request_before_is_told_to_the_model(self):
        """"里面再放个文档" after "新建一个文件夹叫素材": inside what? Words the app has no list for, so the model is told."""
        self.start(['type "素材"', "done"], ['type "备忘"', "done"], ['type "五"', "done"], ['type "三"', "done"])
        self.task("把那个文件夹的名字写成素材")
        self.assertNotIn("Just before this", self.model.last)
        self.a._last_done_at -= 10                # (sooner than that it would be the same sentence still)
        self.a._heard_at -= 10
        self.task("里面放个文档，叫备忘")
        self.assertIn('Just before this the user said "把那个文件夹的名字写成素材" and it has been carried out.', self.model.last)
        self.assertIn("do not do it again", self.model.last)
        self.a._last_done_at -= 10
        self.a._heard_at -= 10
        self.task("在表格里写上五")
        self.assertIn('Just before this the user said "里面放个文档，叫备忘" and it has been carried out; earlier: "把那个文件夹的名字写成素材".', self.model.last)
        self.a._last["at"] -= 301                 # that long ago it is over
        self.a._last_done_at -= 301
        self.task("在表格里写上三")
        self.assertNotIn("Just before this", self.model.last)

    def test_what_they_were_just_told_is_known_to_who_does_the_work(self):
        """"谁的金额最高", "张敏", "把他那一行删掉": and it asked who "he" is."""
        self.start(['type "五"', "done"], ['type "三"', "done"])
        self.a.answers.history.append((time.monotonic(), "visual", "这张表里谁的金额最高", "张敏的金额最高，是780元。"))
        self.task("在他那一行后面写上五")
        self.assertIn('the user asked "这张表里谁的金额最高" and you answered "张敏的金额最高，是780元。"', self.model.last)
        self.a.answers.history[-1] = (time.monotonic() - 200, *self.a.answers.history[-1][1:])
        self.a._last_done_at -= 10
        self.a._heard_at -= 10
        self.task("在表格里写上三")
        self.assertNotIn("A moment ago", self.model.last)

    def test_leave_to_send_the_draft(self):
        self.start(['type "明天开会"', "done"], ['click "发送"', "done"])
        self.task("给小李写一句，明天开会，先别发，我看一眼")
        self.assertTrue(self.a.executor.draft_only)
        self.task("行，发吧")
        self.assertFalse(self.a.executor.draft_only)
        self.assertEqual(self.hands.did[-1], 'click "发送"')

    def test_leave_to_send_it_while_it_is_still_writing(self):
        self.start([*STEPS, "done"], ['click "发送"', "done"], takes=0.03)
        self.say("给小李写八句，先别发，我看一眼")
        self.busy_with(2)
        self.assertTrue(self.a.executor.draft_only)
        self.say("行，发吧")
        self.assertFalse(self.a.executor.draft_only)
        self.settled()
        self.assertIn("The user added: 发吧", self.model.last)
        self.assertEqual(self.hands.did, [*STEPS, 'click "发送"'])

    def test_wait_that_comes_when_it_is_done(self):
        """They are told so at once, and "go on" after it asks no model what there is to go on with."""
        self.start(['type "合同"', "done"], ["done"])
        self.task("写上合同")
        self.a._last["journal"] = [("type", "合同", "WINWORD.EXE")]      # (these hands keep none)
        n = len(self.model.sent)
        self.say("等一下")
        self.assertEqual([e["text"] for e in self.of("say")], ["已经做完了"])
        self.say("下午的会改到三点了")                      # not for it
        self.say("继续")
        self.settled()
        self.assertEqual(([e["text"] for e in self.of("say")], len(self.model.sent)), (["已经做完了"] * 2, n))
        self.task("再写一行，发票")                          # that was about something else: from here on it is as ever
        self.a._last_done_at -= 10
        self.say("等一下")
        self.assertEqual(len(self.of("say")), 2, "said long after, it is for somebody else")
        self.task("继续")
        self.assertEqual(len(self.model.sent), n + 2)

    def test_go_on_after_all_of_it_was_done_makes_nothing_new(self):
        """Eight folders, January to August, were there. "Go on" made September to December."""
        self.start(['type "合同"', "done"], ['say "已经做完了"', "done"])
        self.task("写上合同")
        self.a._last["journal"] = [("type", "合同", "WINWORD.EXE")]
        self.a._last_done_at -= 20
        self.task("继续")
        self.assertIn("Make nothing they have not asked for", self.model.last)
        self.assertNotIn("fix, extend or finish", self.model.last)

    def test_go_on_long_after_the_wait_or_after_scrolling_is_a_request(self):
        self.start(["done"], ["done"], ["done"])
        self.task("往下翻一点看看")                          # nothing was changed: "go on" is for more of it
        self.say("等一下")
        self.assertEqual(self.of("say"), [])
        self.task("继续")
        self.assertEqual(len(self.model.sent), 2)
        self.a._last["journal"] = [("type", "合同", "WINWORD.EXE")]
        self.say("等一下")
        self.a._too_late -= 20
        self.task("继续")
        self.assertEqual(len(self.model.sent), 3)

    def test_wait_after_what_did_not_get_done_is_no_good_news(self):
        self.start([*STEPS, "done"], ["done"], takes=0.03)
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.say("停")
        self.settled()
        self.say("等一下")
        self.assertEqual(self.of("say"), [])
        self.task("继续")
        self.assertIn("it was stopped before it was finished", self.model.last)

    def test_go_on_after_a_stop_says_that_it_was_not_finished(self):
        self.start([*STEPS, "done"], ["done"], takes=0.03)
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.say("停")
        self.settled()
        self.task("继续")
        self.assertIn("it was stopped before it was finished", self.model.last)

    def test_taking_it_back(self):
        self.start()
        self.a._history = [{"text": "加一行", "journal": [("type", "甲\t乙", "EXCEL.EXE")], "hwnd": 0, "pre": ("", 0, ""), "tokens": []}]
        self.a._last_task, self.a._last_done_at = "加一行", time.monotonic()
        times = []
        self.a.executor.return_to = lambda hwnd, theirs=False: True
        self.a.executor.undo = lambda h, n: times.append(n) or "done"
        self.task("刚才那行不要了，撤回")
        self.assertEqual((times, self.hands.did), ([2], ['say "已回退上一步"']))

    def test_nothing_is_taken_back_while_an_agent_has_the_keyboard(self):
        """Undo presses keys, before the task has done anything else: it has to have them first, like everything that is done."""
        self.start()
        self.a._history = [{"text": "加一行", "journal": [("type", "甲\t乙", "EXCEL.EXE")], "hwnd": 0, "pre": ("", 0, ""), "tokens": []}]
        self.a._last_task, self.a._last_done_at = "加一行", time.monotonic()
        did = []
        self.a.executor.return_to = lambda hwnd, theirs=False: did.append("front") or True
        self.a.executor.undo = lambda h, n: did.append(n) or "done"
        self.a.hand = SimpleNamespace(take=lambda: False, leave=lambda: None)
        self.task("刚才那行不要了，撤回")
        self.assertEqual([], did)
        self.assertIn("Claude", self.of("say")[-1]["text"])

    def test_leave_to_send_given_as_the_answer(self):
        for ask in ('ask "写好了，要现在发吗？"', 'say "写好了，要现在发吗？"'):
            with self.subTest(ask):
                self.start(['type "明天开会"', ask, "done"], ['click "发送"', "done"])
                self.task("给小李写一句，明天开会，先别发，我看一眼")
                self.task("行，发吧")
                self.finish()
                self.assertEqual(self.hands.did[-1], 'click "发送"')

    def test_words_that_say_nothing_by_themselves_come_with_what_they_are_about(self):
        for first, words in (('fail "没有找到张三这一行"', "重来"), ('fail "没有找到张三这一行"', "再试一次"), ("done", "改成66"), ("done", "改回来")):
            with self.subTest(words):
                self.start([first], ["done"])
                self.task("把张三的进度改成65")
                self.task(words)
                self.assertIn("把张三的进度改成65", self.model.last)
                self.finish()

    def test_an_earlier_request_than_the_last_is_told_as_well(self):
        for words in ("不对，B2应该是66", "把第一次改的那个撤掉"):
            with self.subTest(words):
                self.start(["done"], ["done"], ["done"])
                self.task("把B2改成65")
                self.task("把C3改成80")
                self.task(words)
                self.assertIn("把B2改成65", self.model.last)
                self.finish()

    def test_what_was_put_right_or_added_while_it_worked_is_part_of_the_request(self):
        """"把标题改成红色", "不对，是蓝色", and then "然后把副标题也改成一样的颜色": that is blue."""
        self.start(['type "红色"', 0.4, "done"], ["done"])
        self.model.on_steer = lambda text: ['type "蓝色"', "done"]
        self.say("把标题改成红色")
        self.busy_with()
        self.say("不对，是蓝色")
        self.settled()
        self.assertEqual(self.hands.did, ['type "红色"', 'type "蓝色"'])
        self.task("然后把副标题也改成一样的颜色")
        self.assertIn("蓝色", self.model.last)

    def test_and_what_was_added(self):
        self.start(['type "李四"', 0.3, "done"], ['type "王五"', "done"], ["done"])
        self.say("把第一行的负责人改成李四")
        self.busy_with()
        self.say("再把第二行的负责人改成王五")
        self.settled()
        self.task("不对，第二行应该是赵六")
        self.assertIn("第二行的负责人改成王五", self.model.last)

    def test_a_task_that_broke_down_was_not_carried_out(self):
        self.start(['type "65"', "done"], ["done"])
        self.assertEqual(self.task("把这个数字改成65"), "done")
        ex = self.a.executor
        look = ex.look

        def broken():
            ex.look = look
            raise OSError("COM")

        ex.look = broken
        self.say("把标题改成周报")
        self.settled()
        self.assertTrue(self.of("error"))
        self.task("继续")
        self.assertIn("把标题改成周报", self.model.last)
        self.assertNotIn("has been carried out", self.model.last)

    def test_that_it_did_not_work_is_said_to_the_assistant(self):
        for words in ("没加上啊", "没有啊，还是原来的", "没变啊", "没保存上"):
            self.start(['type "合同"', "done"], ["done"])
            self.task("在最下面加一行，合同，刘洋，10")
            self.task(words)
            self.assertEqual(len(self.model.sent), 2, words)
            self.assertIn("在最下面加一行，合同，刘洋，10", self.model.last)
            self.finish()

    def test_once_more_is_about_what_was_not_done(self):
        for words in ("再试一次", "再来一次", "重试一下"):
            self.start(['fail "表格没有响应，这一行没有加上"'], ["done"])
            self.assertEqual(self.task("在最下面加一行，合同，刘洋，10"), "fail")
            self.task(words)
            self.assertIn("在最下面加一行，合同，刘洋，10", self.model.last, words)
            self.finish()


class ItsOwnQuestion(Running):
    ASK = ['type "1"', 'ask "有两个报告，是初稿还是终稿"']

    def test_the_answer_continues_the_same_task(self):
        self.start(self.ASK, ['type "终稿"', "done"])
        self.assertEqual(self.task("把那个报告重命名成定稿"), "ask")
        self.assertEqual([e["text"] for e in self.of("say")], ["有两个报告，是初稿还是终稿"])
        self.assertTrue(self.a.idle())                         # it is the person's turn
        self.assertEqual(self.task("终稿那个"), "done")
        self.assertIsNotNone(self.model.tasks[0])
        self.assertIs(self.model.tasks[0], self.model.tasks[1])
        self.assertIsNone(self.a.brain.task)
        self.assertTrue(self.model.last.startswith("The user answered: 终稿那个\nChanged since last time:\n"), self.model.last)
        self.assertIn("Task: 把那个报告重命名成定稿", self.model.sent[1][0]["content"])

    def test_typed_and_after_a_while(self):
        self.start(self.ASK, ["done"])
        self.task("把那个报告重命名成定稿")
        self.a._open.at -= 60
        self.task("终稿那个", typed=True)
        self.assertIn("The user answered: 终稿那个", self.model.last)

    def test_something_else_instead_drops_it(self):
        for text in ("算了", "帮我把这两张表合并成一张，然后按日期排好顺序"):
            with self.subTest(text):
                self.start(self.ASK, ["done"], ["done"])
                self.task("把那个报告重命名成定稿")
                self.say(text)
                self.settled()
                wait_for(lambda: self.a.brain.task is None)
                self.assertIsNone(self.a._parked)
                if len(self.model.sent) > 1:
                    self.assertIn("Task: " + text, self.model.last)
                    self.assertNotIn("answered", self.model.last)
                self.finish()

    def test_a_question_it_said_before_it_was_done(self):
        self.start(['say "有两个报告，是初稿还是终稿？"', "done"], ["done"])
        self.assertEqual(self.task("把那个报告重命名成定稿"), "done")
        self.task("终稿那个")
        self.assertIn("Task: 把那个报告重命名成定稿", self.model.last)
        self.assertIn('asked: "有两个报告，是初稿还是终稿？"', self.model.last)
        self.assertIn("The user answered: 终稿那个", self.model.last)

    def test_what_it_asked_about_is_not_forgotten_when_the_next_words_are_no_plain_answer(self):
        """Seen live: "负责人是刘洋吗？", "按我刚才说的做", and it asked what it was to do."""
        for plan in (['say "负责人是刘洋吗？"', "done"], ['ask "负责人是刘洋吗"']):
            self.start(plan, ["done"], ["done"])
            self.task("在最下面再加一行合同留洋10")
            self.task("就在现在打开的这个窗口里，按我刚才说的做")
            self.assertIn("在最下面再加一行合同留洋10", self.model.last)
            self.assertIn("负责人是刘洋吗", self.model.last)
            self.task("把这两张表合并成一张，然后按日期排好顺序")          # nothing is open any more
            self.assertNotIn("Before this the user said", self.model.last)          # (that would ask it to go on with the row)
            self.assertNotIn("You worked on this and asked", self.model.last)
            self.finish()

    def test_taking_it_back_is_about_the_one_that_was_only_asked_about(self):
        """Seen live: "刚才那行不要了" took back the change before it, for the line had never been added."""
        for plan in (['say "负责人是刘洋吗？"', "done"], ['ask "负责人是刘洋吗"'], ['fail "找不到这张表"']):
            self.start(['type "65"', "done"], plan)
            times = []
            self.a.executor.return_to = lambda hwnd, theirs=False: True
            self.a.executor.undo = lambda h, n: times.append(h["text"]) or "done"
            self.task("把那个数字改成65，谢谢")
            self.a.executor.journal[:] = []
            self.a._history = [{"text": "改成65", "journal": [("type", "65", "EXCEL.EXE")], "hwnd": 0, "pre": ("", 0, ""), "tokens": []}]
            self.task("在最下面再加一行合同留洋10")
            self.task("刚才那行不要了，回退")
            self.assertEqual((times, self.of("say")[-1]["text"]), ([], "刚才那句还没有动手，没有要回退的"), plan)
            self.task("撤销刚才的操作")                                  # and now it is about the change
            self.assertEqual(times, ["改成65"], plan)
            self.finish()

    def test_once_answered_it_is_one_task_to_take_back(self):
        self.start(['say "负责人是刘洋吗？"', "done"], ['type "合同"', "done"])
        self.task("在最下面再加一行合同留洋10")
        self.assertEqual([h["journal"] for h in self.a._history], [[]])
        self.task("对，是刘洋")
        self.assertLessEqual(len(self.a._history), 1)

    def test_the_answer_may_be_changed_right_after_it_was_given(self):
        for first, then in (("初稿", "不，终稿"), ("就是那个", "终稿的那份"), ("马上就好", "终稿那个")):     # the third: to a colleague
            with self.subTest(first):
                self.start(['ask "有两个报告，是初稿还是终稿"'], [0.3, 'type "x"', "done"], ["done"])
                self.task("把那个报告重命名成定稿")
                self.say(first)
                wait_for(lambda: len(self.model.sent) == 2)
                self.say(then)
                self.settled()
                self.finish()
                told = " ".join([m["content"] for m in self.model.sent[-1] if m["role"] == "user"] + self.model.steers)
                self.assertIn(then, told)

    def test_a_correction_stops_the_work_also_right_after_a_question(self):
        self.start(['say "先填第一张表，可以吗？"', *[f'type "{i}"' for i in range(1, 9)], "done"], ['type "二"', "done"], takes=0.05)
        self.say("把这些都填进表里")
        self.busy_with(3)
        self.say("不对，是第二张表")
        self.settled()
        self.assertNotIn('type "8"', self.hands.did)

    def test_a_yes_that_began_before_the_question_is_no_answer(self):
        self.start([0.15, 'ask "负责人是刘洋吗？"'], ["done"])
        hear = wire(self.a)
        self.say("在最下面再加一行合同留洋10")
        wait_for(lambda: self.model.sent)
        hear({"type": "speech_start"})                         # on the telephone
        for _ in range(3):
            hear({"type": "partial", "text": "好的好的"})
        wait_for(lambda: self.a._open)
        time.sleep(0.05)
        hear({"type": "final", "text": "好的好的", "audio_s": 1.2, "endpoint_ms": 200})
        self.settled()
        self.assertEqual(len(self.model.sent), 1)
        self.assertIsNotNone(self.a._open)

    def test_what_it_only_asked_about_has_not_been_carried_out(self):
        for question, answer in (("负责人是刘洋吗？", "不对，是刘杨，木易杨的那个杨，别写错了"), ("一共两百行，要继续吗？", "继续")):
            with self.subTest(answer):
                self.start([f'say "{question}"', "done"], ["done"])
                self.task("把这些都填进表里")
                self.task(answer)
                self.finish()
                self.assertIn(answer, self.model.last)
                self.assertNotIn("has been carried out", self.model.last)

    def test_the_answer_to_what_to_write_is_not_the_rest_of_the_request(self):
        self.start(['ask "发什么内容？"'], ["done"], ["done"])
        self.task("给小李发一条消息")
        self.task("说明天下午三点开会，让他带上合同和发票")
        self.assertNotIn("has been carried out already", self.model.last)
        self.assertIsNone(self.a._open)

    def test_the_next_request_is_told_what_they_answered(self):
        """"Ethics or Marketing?" stood there as if it were still open, and the next request went looking in the other one."""
        self.start(['ask "有两个报告，是初稿还是终稿？"'], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("初稿")
        self.task("把这些都填进表里")
        self.assertIn("有两个报告，是初稿还是终稿？ (They answered: 初稿)", self.model.last)

    def test_an_answer_that_was_put_right_and_a_question_that_came_twice(self):
        self.start(['ask "有两个报告，是初稿还是终稿？"'], ["done"], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("初稿")
        self.task("不对，是终稿")
        self.task("把这些都填进表里")
        self.assertIn("(They answered: 初稿; then: 不对，是终稿)", self.model.last)
        self.doCleanups()
        self.start(['ask "要保存吗？"'], ["done"], ['ask "要保存吗？"'], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("别保存")
        time.sleep(0.03)                                       # (asked at another time, as the clock of Windows sees it)
        self.task("把另一个也弄好关上")
        self.a._drop_question()                                # (they never came back to it)
        self.task("把这些都填进表里")
        self.assertIn("要保存吗？ (They answered: 别保存) | 要保存吗？", self.model.last)
        self.assertEqual(self.model.last.count("They answered"), 1)

    def test_an_order_begun_early_does_not_cost_the_request_it_asked_about(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.a._open.at -= 20                                  # twenty seconds later
        hear = wire(self.a)
        hear({"type": "speech_start"})
        for _ in range(2):
            hear({"type": "partial", "text": "打开计算器，然后算一下"})
        wait_for(lambda: 'open "计算器"' in self.hands.did)
        hear({"type": "final", "text": "打开计算器，然后算一下三百乘以五", "audio_s": 2.0, "endpoint_ms": 300})
        self.settled()
        self.task("终稿那个")
        self.assertIn("终稿那个", self.model.last)
        self.assertIn("把那个报告重命名成定稿", self.model.last)

    def test_go_on_closes_the_question(self):
        self.start(['ask "已经填到第二十行了，要继续吗？"'], ['type "21"', "done"], ["done"])
        self.task("把这些都填进表里")
        self.task("继续")
        self.task("把标题也加粗")
        self.assertNotIn("The user answered", self.model.last)
        self.assertIn("Task: 把标题也加粗", self.model.last)

    def test_every_answer_belongs_to_the_request(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ['ask "改成什么名字？"'], ["done"], ["done"])
        self.task("把那个报告重命名")
        self.task("终稿那个")
        self.task("定稿")
        self.task("不对，应该叫最终版")
        self.assertIn("终稿那个", self.model.last)

    def test_a_plain_answer_is_not_somebody_elses_talk(self):
        for question, answer in (("负责人是刘洋吗？", "按我刚才说的做"), ("负责人叫什么？", "他叫刘洋"), ("发给谁？", "老板"),
                                 ("是初稿还是终稿？", "我觉得终稿比较好"), ("内容写什么？", "明天下午三点在二楼会议室开会，记得带合同")):
            with self.subTest(answer):
                self.start([f'ask "{question}"'], ["done"])
                self.task("把那个报告弄一下发出去")
                self.a._last_done_at -= 8                      # they look at it for a while
                self.a._open.at -= 8
                self.task(answer)
                self.finish()
                self.assertEqual([e["text"] for e in self.of("ignored")], [])
                self.assertIn("The user answered: " + answer, self.model.last)

    def test_what_people_say_to_each_other_is_no_answer(self):
        which, who = "有两个报告，是初稿还是终稿？", "发给谁？"
        for question, text in ((which, "老板来了"), (which, "我昨天已经把终稿发了"), (which, "终稿你发我一下"), (who, "他刚走"), (who, "老板在吗")):
            got = decide(text, Ctx(question=question, asked_s=4.0, since_task=4.0, since_heard=9.0))
            self.assertEqual(got.kind, "not_for_me", text)
        passed = Ctx(question=which, asked_s=40.0, settled="passed", since_task=14.0, since_heard=14.0)
        self.assertEqual([decide(t, passed).route for t in ("终稿那个", "第二个", "都挺好的")], ["reply", "", ""])

    def test_do_not_and_never_mind_can_be_the_answer(self):
        for request, question, answer in (("帮我把记事本关了", "要保存吗？", "别保存"), ("把这些照片都整理到归档里", "原来的文件要删掉吗？", "别删"),
                                          ("把那个报告重命名成定稿", "有两个报告，是初稿还是终稿？", "算了，就用终稿吧")):
            with self.subTest(answer):
                self.start([f'ask "{question}"'], ["done"])
                self.task(request)
                self.task(answer)
                self.finish()
                self.assertEqual(self.of("stopped"), [])
                self.assertIn("The user answered: " + answer, self.model.last)

    def test_they_can_come_back_to_what_it_asked_about(self):
        for back in ("回到刚才那个报告，用终稿", "刚才那个报告继续弄，用终稿"):
            with self.subTest(back):
                self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
                self.task("把那个报告重命名成定稿")
                self.task("先帮我把计算器打开，算一下三百乘以五是多少")
                self.task(back)
                self.finish()
                self.assertIn(back, self.model.last)
                self.assertIn("把那个报告重命名成定稿", self.model.last)

    def test_its_question_waits_while_it_answers_theirs(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"])
        self.task("把那个报告重命名成定稿")
        self.a._open.at -= 10
        self.say("哪个新一点")
        wait_for(lambda: self.of("answer_end"))
        self.a._open.at -= 6                                   # six seconds after that answer
        self.task("好，那就用它")
        self.assertIn("那就用它", self.model.last)

    def test_stopping_an_answer_leaves_its_own_question_open(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"])

        def slow(req, **kw):
            for _ in range(200):
                time.sleep(0.01)
                yield "很"

        self.a.answers.client.live = slow
        self.task("把那个报告重命名成定稿")
        self.say("这两个有什么区别")
        wait_for(lambda: self.a.answers.active)
        self.say("停")
        self.settled()
        self.task("终稿那个")
        self.assertIn("The user answered: 终稿那个", self.model.last)

    def test_go_on_after_a_question_it_only_said_is_not_after_something_finished(self):
        self.start(['say "负责人是刘洋吗？"', "done"], ["done"])
        self.task("在最下面再加一行合同留洋10")
        self.task("继续")
        self.assertIn("在最下面再加一行合同留洋10", self.model.last)
        self.assertNotIn("it has been carried out", self.model.last)

    def test_never_mind_and_something_else_is_not_only_a_never_mind(self):
        for text, did in (("算了，打开计算器", 'open "计算器"'), ("算了，就用终稿那个", "")):
            with self.subTest(text):
                self.start(self.ASK, ["done"])
                self.task("把那个报告重命名成定稿")
                self.say(text)
                self.settled()
                self.assertTrue(did in self.hands.did if did else len(self.model.sent) > 1, self.of("stopped"))
                self.finish()

    def test_what_it_asked_about_is_not_done_when_they_put_it_right_at_length(self):
        for words in ("不对，是海洋的洋，数量也不是十是二十", "然后再把上面那行的数量改成二十五个"):
            self.start(['say "负责人是刘阳吗？"', "done"], ["done"])
            self.task("在最下面再加一行，合同，刘洋，10")
            self.task(words)
            before = self.model.last.split("Task:")[0]
            self.assertNotIn("has been carried out", before, words)
            self.assertIn("负责人是刘阳吗", before, words)
            self.finish()

    def test_go_on_is_an_answer_and_closes_the_question(self):
        self.start(['type "定稿"', 'ask "已经有一个定稿了，要覆盖吗"'], ["key enter", "done"], ["done"], ["done"])
        self.assertEqual(self.task("把那个报告重命名成定稿"), "ask")
        self.assertEqual(self.task("继续吧"), "done")
        self.assertEqual(self.hands.did[-1], "key enter")
        self.say("好的")                                       # a nod; there is nothing to answer any more
        self.settled()
        self.assertEqual(len(self.model.sent), 2, self.model.last)

    def test_nor_is_it_said_to_be_unfinished_then(self):
        self.start(['type "定稿"', 'ask "已经有一个定稿了，要覆盖吗"'], ["key enter", "done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.assertEqual(self.task("继续吧"), "done")
        self.task("帮我把第二行的背景颜色换成浅黄色，字体再加粗一点")
        self.assertNotIn("it is not finished", self.model.last)

    def test_a_correction_is_about_what_was_done_since_and_not_about_the_question_before(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("先帮我把表格里B2那一格的数字改成65，再加粗")
        self.task("不对，应该是66")
        self.assertIn('The request before this one was "先帮我把表格里B2', self.model.last)

    def test_the_choice_is_changed_when_it_is_done_already(self):
        for text in ("不，终稿", "终稿的那份", "第二个"):
            with self.subTest(text):
                self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
                self.task("把那个报告重命名成定稿")
                self.task("初稿")
                self.task(text)
                self.assertIn('was "把那个报告重命名成定稿；初稿" and it has been carried out', self.model.last)
                self.assertIn("Task: " + text, self.model.last)
                self.finish()

    def test_and_what_was_asked_then_is_no_longer_open_for_the_next_request(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("初稿")
        self.task("把终稿那个报告移到桌面上")
        self.assertNotIn("have no answer yet", self.model.last)
        self.assertIn("Task: 把终稿那个报告移到桌面上", self.model.last)

    def test_a_new_request_right_after_its_question_does_not_close_it(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("打开设置")
        self.assertEqual((len(self.model.sent), self.of("task_done")[-1]["path"]), (1, "fast"))
        self.task("终稿")
        self.assertIn('Task: 把那个报告重命名成定稿\nThe user answered: 终稿', self.model.last)
        self.assertNotIn("打开设置", self.model.last)

    def test_nor_does_one_more_thing(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"], ["done"])
        self.task("把那个报告重命名成定稿")
        self.task("顺便把标题加粗")
        self.assertIn("The user added: 把标题加粗", self.model.last)
        self.assertEqual(self.a._last["asked"], "有两个报告，是初稿还是终稿")
        self.task("初稿")
        self.assertIn('Task: 把那个报告重命名成定稿；把标题加粗\nThe user answered: 初稿', self.model.last)
        self.assertEqual(self.a._last["asked"], "")

    def test_an_answer_in_two_breaths(self):
        for request, question, first, then in (("给小李发一条消息", "发什么内容？", "明天下午三点开会", "让他带上合同和发票"),
                                               ("把周报发出去", "发给谁？", "张三", "还有李四")):
            with self.subTest(first):
                self.start([f'ask "{question}"'], [0.3, 'type "x"', "done"], ["done"])
                self.task(request)
                self.say(first)
                wait_for(lambda: len(self.model.sent) == 2)
                self.say(then)
                self.settled()
                self.assertIn("The user said more while you were at it: " + then, self.model.last)
                self.assertIn("The user answered: " + first, " ".join(m["content"] for m in self.model.sent[-1]))
                self.finish()

    def test_never_mind_is_heard_to_the_end(self):
        self.start(['ask "有两个报告，是初稿还是终稿"'], ["done"])
        self.task("把那个报告重命名成定稿")
        hear = wire(self.a)
        hear({"type": "speech_start"})
        hear({"type": "partial", "text": "算了", "stable": True})
        self.assertTrue(self.a._open)
        hear({"type": "final", "text": "算了，就用终稿吧", "audio_s": 0.02, "endpoint_ms": 0})
        self.settled()
        self.assertIn("The user answered: 算了，就用终稿吧", self.model.last)

    def test_remarks_after_an_answer_do_not_break_into_the_work(self):
        for text in ("都挺好的", "报告写完了", "第一次来啊"):
            with self.subTest(text):
                self.start(['ask "有两个报告，是初稿还是终稿"'], [*[f'type "{i}"' for i in range(1, 7)], "done"], takes=0.03)
                self.task("把那个报告重命名成定稿")
                self.say("初稿")
                self.busy_with(2)
                self.say(text)
                self.settled()
                self.assertEqual((len(self.model.sent), sum(x.startswith("type") for x in self.hands.did)), (2, 6))
                self.finish()


class SaidInTheRoom(Running):
    """Orders come in words no list has, and so does what people say to each other. Where the words do not settle it a channel that
    can do nothing is asked what they are, and the planner may still find that nobody spoke to us."""
    ORDERS = ("圆角再大一点，按钮看着太硬了", "投到会议室那个大屏上", "打两份出来，双面的")
    ROOM = ("汤盛出来凉一凉", "第三排往后挪一点")

    def judge(self, *verdicts, wait=0.0):
        self.asked, left = [], list(verdicts)

        def live(req, **kw):
            self.asked.append(req[-1])
            time.sleep(wait)
            yield left.pop(0) if len(left) > 1 else left[0]
        self.a.answers.client.live = live

    def test_what_is_typed_is_done_unless_it_only_asks(self):
        for text in ("B列和D列对调，对调完把表头加粗", "能不能让这张表打印出来刚好一页", "右边那堆图标排整齐", "刚下的安装包在哪 帮我点开装上", "全英文看着头疼", "任务栏能挪到左对齐吗"):
            self.assertEqual(decide(text, Ctx(source="typed")).kind, "request", text)
        for text in ("怎么在 Excel 里冻结表头？", "这个#REF!是什么意思", "mp4 和 mov 有什么不一样", "你能帮我做哪些事", "你好", "讲个笑话"):
            self.assertEqual(decide(text, Ctx(source="typed")).kind, "question", text)

    def test_an_order_in_unknown_words_is_done(self):
        for text in self.ORDERS:
            self.assertEqual(decide(text, Ctx()).route, "doubt", text)
            self.start(['type "1"', "done"])
            self.judge("ACT")
            self.assertEqual(self.task(text), "done")
            self.assertTrue(self.asked[0]["content"].startswith("【旁听】" + text))
            self.assertNotIn("images", self.asked[0])          # what is on the screen stays here until it is known to be for us
            self.assertTrue(self.model.last.startswith("(heard)"), self.model.last)
            self.assertEqual((self.of("answer_start"), self.of("answer_end"), self.of("ignored")), ([], [], []))
            self.finish()

    def test_what_they_say_to_each_other_does_nothing(self):
        for text in self.ROOM:
            self.start(['type "1"', "done"])
            self.judge("PASS")
            self.say(text)
            self.settled()
            self.assertEqual((self.hands.did, self.model.sent, self.of("answer_start")), ([], [], []))
            self.assertEqual([e["text"] for e in self.of("ignored")], [text])
            self.a.run_ignored()                               # 照做: it was for us after all
            self.settled()
            self.assertEqual(self.hands.did, ['type "1"'])
            self.assertNotIn("(heard)", self.model.last)
            self.finish()

    def test_no_link_is_no_order(self):
        self.start(["done"])

        def broken(req, **kw):
            raise TimeoutError
            yield
        self.a.answers.client.live = broken
        self.say(self.ORDERS[0])
        self.settled()
        self.assertEqual((len(self.of("ignored")), self.model.sent, self.of("answer_end")), (1, [], []))

    def test_one_sentence_after_the_other(self):
        self.start(['type "1"', "done"])
        self.judge("PASS", "ACT", wait=0.1)
        self.say(self.ROOM[0])
        self.say(self.ORDERS[0])
        self.settled()
        self.assertEqual([m["content"].splitlines()[0].removeprefix("【旁听】") for m in self.asked], [self.ROOM[0], self.ORDERS[0]])
        self.assertEqual(self.hands.did, ['type "1"'])

    def half(self, *plans, secs=0.25, wait=0.0, says="ACT", **cfg):
        p = patch("spacedive.agent.HALF_S", secs)
        p.start()
        self.addCleanup(p.stop)
        self.start(*plans, **cfg)
        self.judge(says, wait=wait)

    def test_what_sounded_like_half_a_sentence_is_not_left_lying(self):
        """The lists of words are often wrong about where a sentence ends, and "……" was the end of it: no model ever heard those."""
        for chatter in (False, True):
            self.half(['type "1"', "done"], ignore_chatter=chatter)
            self.say("把那几张发票合到一个")
            self.assertEqual((self.of("unclear")[0]["text"], self.asked, self.a.idle()), ("把那几张发票合到一个……", [], False))
            self.settled()
            self.assertEqual([m["content"].splitlines()[0].removeprefix("【旁听】") for m in self.asked], ["把那几张发票合到一个"])
            self.assertEqual((self.hands.did, self.of("task_done")[-1]["outcome"]), (['type "1"'], "done"))
            self.finish()

    def test_and_when_it_was_half_they_are_asked_for_the_rest(self):
        self.half(['type "1"', "done"], says="要改成什么样？")
        self.say("把标题改成")
        self.settled()
        self.assertEqual((self.of("answer_end")[-1]["text"], self.model.sent), ("要改成什么样？", []))
        self.assertEqual(self.task("红色的"), "done")
        self.assertIn("把标题改成红色的", self.model.last)

    def test_the_rest_comes_while_it_is_waited_for(self):
        self.half(['type "1"', "done"])
        self.say("把标题改成")
        self.a.hearing(True)
        time.sleep(0.4)                                        # they speak: that will be the rest
        self.assertEqual(self.asked, [])
        self.assertEqual(self.task("红色的"), "done")
        time.sleep(0.4)
        self.assertEqual((self.asked, len(self.model.sent), self.hands.did), ([], 1, ['type "1"']))
        self.assertIn("把标题改成红色的", self.model.last)

    def test_the_rest_comes_while_the_first_half_is_looked_at(self):
        self.half(['type "1"', "done"], secs=0.05, wait=0.4)
        self.say("把标题改成")
        wait_for(lambda: self.asked)
        self.assertEqual(self.task("红色的"), "done")
        time.sleep(0.5)
        self.assertEqual((len(self.model.sent), self.hands.did), (1, ['type "1"']))
        self.assertIn("把标题改成红色的", self.model.last)

    def test_what_takes_it_back_while_it_is_looked_at(self):
        """"算了，打开计算器": the calculator came up, and then the invoices were merged all the same."""
        for then in ("算了，打开计算器", "不对，把副标题改成红色", "没事"):
            self.half(["done"], ["done"], secs=0.05, wait=0.4)
            self.say("把那几张发票合到一个")
            wait_for(lambda: self.asked)
            self.say(then)
            time.sleep(0.5)
            self.settled()
            self.assertFalse(any("发票" in m[-1]["content"] for m in self.model.sent), then)
            self.finish()

    def test_another_order_or_a_question_does_not_lose_it(self):
        """What somebody else says does not either, nor a question that has to be answered first."""
        self.half(["done"], ["done"], ignore_chatter=False)
        self.say("帮我新建一个")
        self.say("音量调大一点")
        self.settled()
        self.assertEqual([next(x for x in m[-1]["content"].split("\n") if x.startswith("Task:")) for m in self.model.sent], ["Task: 音量调大一点", "Task: 帮我新建一个"])
        self.finish()
        self.half(["done"], ignore_chatter=True)
        self.say("把那几张发票合到一个")
        self.say("楼下咖啡店又打折了")
        self.settled()
        self.assertEqual(self.of("task_done")[-1]["outcome"], "done")
        self.finish()
        self.half([*STEPS, "done"], ["done"], ["done"])
        self.a.control.set_state("confirm")
        self.a._half = "帮我新建一个", []
        self.a._no_rest(self.a._half)
        self.assertEqual((self.asked, bool(self.a._half)), ([], True))
        self.a.control.set_state("listening")
        self.settled()
        self.assertEqual(len(self.asked), 1)

    def test_wait_still_holds_when_it_turns_out_to_be_an_order(self):
        self.half([*STEPS, "done"], ["done"], secs=0.05, wait=0.4, takes=0.05)
        self.say("把这些都填进表里")
        self.busy_with(1)
        self.say("把那几张发票合到一个")
        wait_for(lambda: self.asked)
        self.say("等一下")
        time.sleep(0.6)
        self.assertEqual(self.a.state, "paused")
        self.say("继续")
        self.settled()
        self.assertIn("把那几张发票合到一个", self.model.last)

    def test_the_answer_to_its_question_is_the_rest(self):
        """It asked back five seconds after the half, and by then "红色的" was a sentence of its own."""
        self.half(['type "1"', "done"], secs=0.05, says="要改成什么样？")
        with patch("spacedive.routing.continues", side_effect=lambda prev, new, gap=0.0: gap < 0.3):
            self.say("把标题改成")
            wait_for(lambda: self.of("answer_end"))
            time.sleep(0.1)
            self.assertEqual(self.task("红色的"), "done")
        self.assertIn("把标题改成红色的", self.model.last)

    def test_what_is_no_answer_to_its_question_is_not_the_rest(self):
        """"现在几点了" and "打开计算器" became the title, and so did the "上海" of three minutes later."""
        for then, tasks in (("打开计算器", ["打开计算器"]), ("音量调大一点", ["音量调大一点"]), ("现在几点了", []), ("不改了", [])):
            with self.subTest(then):
                self.half(["done"], ["done"], secs=0.05, says="要改成什么样？")
                self.say("把标题改成")
                wait_for(lambda: self.of("answer_end"))
                time.sleep(0.1)
                self.say(then)
                self.settled()
                self.say("上海")
                time.sleep(0.3)
                self.settled()
                self.assertEqual([e["text"] for e in self.of("task")], tasks)

    def test_what_comes_afterwards_does_not_hold_up_what_comes_before(self):
        """"然后把草稿删了", said while the mail was about to go: the step was held for it, and the draft was gone before it was sent."""
        for said, holds in (("然后把草稿删了", False), ("最后把电脑关了", False), ("顺便把音量调大一点", True)):
            with self.subTest(said):
                self.start(["done"])
                self.a.busy, self.a.state = True, "working"
                self.a._current = "把这封信发了"
                self.say(said)
                self.assertEqual((len(self.a._additions), self.a.executor.unheard()), (1, holds))
                self.a._additions.clear()
                self.a.busy, self.a.state = False, "listening"

    def test_the_second_step_waits_for_the_first(self):
        """They heard "然后发给小李" as all there was to do, and sent what had not been put together."""
        self.half(['type "1"', "done"])
        self.say("把那几张发票合到一个")
        self.assertEqual(self.task("然后发给小李"), "done")
        self.assertIn("把那几张发票合到一个，然后发给小李", self.model.last)
        self.assertEqual((self.asked, len(self.model.sent)), ([], 1))

    def test_what_they_let_go_of_is_the_sentence_and_not_the_task_before(self):
        for then in ("刚才那句不算", "刚才那个不要了", "还是不弄了", "当我没说", "我在跟他说话", "不是跟你说的"):
            with self.subTest(then):
                self.half(['type "报告正文"', "done"], secs=0.2)
                self.assertEqual(self.task("写一段报告正文"), "done")
                self.say("把那几张发票合到一个")
                self.say(then)
                time.sleep(0.4)
                self.settled()
                self.assertEqual([e["text"] for e in self.of("task") if "发票" in e["text"] or e["text"] == then], [])
                self.assertEqual(self.of("rolled_back"), [])
                self.assertEqual(self.hands.did, ['type "报告正文"'])

    def test_what_puts_it_right_goes_with_it(self):
        self.half(["done"])
        self.say("把那几张发票合到一个")
        self.say("不对，是合同")
        wait_for(lambda: self.of("task"))
        self.settled()
        self.assertEqual([e["text"] for e in self.of("task")], ["把那几张发票合到一个，不对，是合同"])

    def test_to_be_quick_is_no_reason_to_forget_it(self):
        for then in ("快点", "不用问我"):
            with self.subTest(then):
                self.half(["done"], secs=0.1)
                self.say("把那几张发票合到一个")
                self.say(then)
                wait_for(lambda: self.of("task"))
                self.settled()
                self.assertEqual([e["text"].removesuffix(then) for e in self.of("task")], ["把那几张发票合到一个"])

    def test_the_rest_comes_while_the_half_waits_its_turn(self):
        self.half(['type "1"', "done"], secs=0.05, wait=0.4, says="PASS")
        self.say("大家的名单按姓排一下")
        self.say("把标题改成")
        time.sleep(0.2)
        self.assertEqual(self.task("红色的"), "done")
        time.sleep(0.5)
        self.settled()
        self.assertEqual((len(self.asked), len(self.model.sent)), (1, 1))

    def test_who_takes_it_back_is_not_asked(self):
        for then, asked in (("停", 0), ("算了", 0), ("没事", 0), ("等一下", 0), ("", 0), ("嗯", 1)):
            self.half(["done"])
            self.say("把标题改成")
            self.say(then) if then else self.a.stop()          # (by the key)
            time.sleep(0.4)
            self.settled()
            self.assertEqual(len(self.asked), asked, then)
            self.finish()

    def test_stop_before_it_is_settled(self):
        self.start(['type "1"', "done"])
        self.judge("ACT", wait=0.3)
        self.say(self.ORDERS[0])
        self.say("停")
        time.sleep(0.4)
        self.settled()
        self.assertEqual((self.hands.did, self.model.sent), ([], []))

    def test_the_planner_finds_that_nobody_spoke_to_us(self):
        self.start(['type "1"', "done"], ["pass"], ["pass"])
        self.assertEqual(self.task("第一行写上标题", typed=True), "done")
        last = self.a._last
        self.assertEqual(self.task("把书翻到第四十七页"), "pass")
        self.assertIn("(heard)", self.model.last)
        self.assertIs(self.a._last, last)                      # "撤销" is still about what was done
        self.assertEqual((len(self.of("ignored")), self.of("say"), self.hands.did), (1, [], ['type "1"']))
        self.task("把书翻到第四十七页", typed=True)             # what is typed is for us, whatever it says
        self.assertNotIn("(heard)", self.model.last)
        self.assertEqual(len(self.of("ignored")), 1)

    def test_a_question_that_is_an_order_is_done(self):
        for typed in (True, False):
            self.start(['type "1"', "done"])
            self.judge("ACT")
            self.say("这几页的标题位置怎么都对不齐", typed=typed)
            self.settled()
            self.assertEqual(self.hands.did, ['type "1"'])
            self.assertEqual((len(self.of("answer_start")), len(self.of("answer_cancel")), self.of("answer_end")), (1, 1, []))
            self.finish()


class ManyThreads(Running):
    def test_everybody_talks_at_once(self):
        """Sentences, clicks and timers come from threads of their own. Nothing may hang, and after the last
        stop nothing may run."""
        self.start(*[[*STEPS, "done"]] * 400, takes=0.001)
        words = ["把这些都填进表里", "停", "等一下", "继续", "不对，是第二张表", "然后保存", "屏幕上有几个按钮", "嗯嗯", "新建8个文件夹", "算了，打开记事本",
                 "刚才那行不要了，回退", "终稿那个", "动作快一点", "楼下咖啡店又打折了"]
        self.model.on_steer = lambda text: random.choice((None, ['type "二"', "done"]))
        slowest = []

        def person(seed):
            r = random.Random(seed)
            hear = wire(self.a)
            for _ in range(60):
                began = time.perf_counter()
                r.choice((lambda: self.say(r.choice(words)), lambda: self.say(r.choice(words)), self.a.resume, self.a.stop, lambda: self.a.answer(True),
                          self.a.watch, lambda: hear({"type": "partial", "text": r.choice(words), "stable": True}), lambda: self.a.hearing(r.random() < 0.5)))()
                slowest.append(time.perf_counter() - began)
                time.sleep(r.random() * 0.004)

        people = [threading.Thread(target=person, args=(i,), daemon=True) for i in range(6)]
        for p in people:
            p.start()
        for p in people:
            p.join(20)
            self.assertFalse(p.is_alive())
        self.a.hearing(False)
        self.say("停")
        self.a.stop()
        self.settled()
        n = len(self.hands.did)
        time.sleep(0.1)
        self.assertEqual(len(self.hands.did), n)
        self.assertEqual([e["text"] for e in self.of("error")], [])
        self.assertLess(sorted(slowest)[len(slowest) * 99 // 100], 0.05)
        self.assertEqual(self.task("把这些都填进表里"), "done")


class OverTheLink(Running, Base):
    """The same with the real link to the planner, and a Codex that is played."""

    def setUp(self):
        Base.setUp(self)
        self.play, self.codex = None, []
        self.popen.side_effect = self.launch
        self.start(link=True, takes=0.02)

    def launch(self, *args, **kwargs):
        self.codex.append(FakeCodex(lambda turn: self.play(turn) if self.play else turn.reply("done")))
        return self.codex[-1]

    def writes(self, text):
        """The next reply begins with `text` and is not finished."""
        self.play = lambda turn: (turn.start(), turn.say(text))

    def test_stop_while_it_is_writing(self):
        self.writes('type "1"\ntype "2')
        self.say("把这些都填进表里")
        self.busy_with()
        began = time.perf_counter()
        self.say("停")
        wait_for(self.a.idle)
        self.assertLess(time.perf_counter() - began, 0.1)      # the link looks up every 40 ms
        self.play = None
        self.assertEqual(self.task("把这些都填进表里"), "done")
        self.assertEqual((self.hands.did, len(self.codex)), (['type "1"'], 1))

    def test_a_correction_while_it_is_writing(self):
        self.writes('type "1"\ntype "2')
        self.say("把这些都填进表里")
        self.busy_with()
        self.say("不对，是第二张表")
        codex = self.codex[0]
        wait_for(lambda: codex.asked("turn/steer"))
        turn = codex.turns[0]
        turn.start("m2")
        turn.say('type "二"\ndone', item="m2")
        turn.finish('type "二"\ndone', "m2")
        turn.end()
        self.settled()
        self.assertEqual(self.hands.did, ['type "1"', 'type "二"'])
        self.assertEqual((len(codex.turns), self.of("task_done")[-1]["outcome"]), (1, "done"))

    def test_a_correction_after_it_was_written(self):
        """The usual case: a plan is there within a second, and carried out for many."""
        self.play = lambda turn: turn.reply("\n".join([*STEPS, "done"]))
        self.say("把这些都填进表里")
        self.busy_with(2)
        self.play = lambda turn: turn.reply('type "二"\ndone')
        self.codex[0].steers = False                           # that turn is over
        self.say("不对，是第二张表")
        self.settled()
        did, codex = self.hands.did, self.codex[0]
        self.assertEqual(did, [*STEPS[:len(did) - 1], 'type "二"'])
        self.assertLess(len(did), 6)
        first, second = codex.turns
        self.assertEqual(first.thread, second.thread)          # it knows what went before
        self.assertIn("The user interrupted to correct you: 不对，是第二张表", second.text)
        self.assertNotIn("Task:", second.text)

    def opening(self, *then, fate=OK):
        """The program opens once the model has been asked, and `then` happens before."""
        def run(c, base=None, upcoming=None):
            if c.op == "open":
                wait_for(lambda: self.codex and self.codex[0].turns)
                for step in then:
                    step()
                if not fate.ok:
                    return fate
            return self.hands(c, base, upcoming)
        self.a.executor.run = run
        per = self.a.executor.per
        per.snapshot.return_value = replace(per.snapshot.return_value, writing=("", "", ""), process="notepad.exe")         # an empty editor comes up

    def test_a_reply_that_came_ahead_waits_for_the_program(self):
        self.play = lambda turn: turn.reply('type "老师您好"\ndone')
        self.opening(lambda: time.sleep(0.1), lambda: self.assertEqual(self.hands.did, []))
        self.assertEqual(self.task(LETTER), "done")
        self.assertEqual((self.hands.did, len(self.codex[0].turns)), (['open "记事本"', 'type "老师您好"'], 1))
        self.assertIsNone(self.a.brain.task)

    def test_a_reply_that_came_ahead_and_is_of_no_use_leaves_nothing_behind(self):
        """Or the model would be told that lines were carried out which nobody has run."""
        for end in (lambda turn: turn.reply('type "老师您好"\ndone'), lambda turn: (turn.start(), turn.say('type "老师您好"\ntype "'))):
            with self.subTest(end):
                self.hands.did.clear()
                self.play = end
                self.opening(lambda: setattr(self, "play", lambda turn: turn.reply('type "看过了"\ndone')), fate=Outcome("failed", "It does not start."))
                before = len(self.codex[0].turns) if self.codex else 0
                self.assertEqual(self.task(LETTER), "done")
                first, second = self.codex[0].turns[before:]
                self.assertNotEqual(first.thread, second.thread)
                self.assertNotIn("老师您好", second.text)
                self.assertIn("It does not start.", second.text)
                self.assertEqual(self.hands.did, ['type "看过了"'])
                wait_for(lambda: first.thread in [p["threadId"] for p in self.codex[0].asked("thread/unsubscribe")])      # noqa: B023

    def test_what_came_ahead_and_does_not_end_when_told_to(self):
        """The reply that takes its place comes over the same link, which must not be cut under it."""
        self.play = lambda turn: (turn.start(), turn.say('type "老师您好"\ntype "'))

        def then():
            self.codex[0].confirms = False
            self.play = lambda turn: Timer(0.8, lambda: turn.reply('type "看过了"\ndone')).start()
        self.opening(then, fate=Outcome("failed", "It does not start."))
        self.assertEqual(self.task(LETTER), "done")
        self.assertEqual((self.hands.did, len(self.codex), self.of("error")), (['type "看过了"'], 1, []))

    def test_stopped_before_anybody_read_what_came_ahead(self):
        gc.disable()                                           # it must not depend on when Python cleans up
        self.addCleanup(gc.enable)
        self.writes('type "老师您好"\ntype "')
        self.opening()
        use = self.a._use_ahead
        self.a._use_ahead = lambda text: (use(text), self.a.stop())[0]
        self.say(LETTER)
        wait_for(lambda: self.codex and self.codex[0].asked("turn/interrupt"))
        wait_for(self.a.idle)
        self.assertIsNone(self.a.brain.turn)

    def test_a_correction_of_what_came_ahead(self):
        """Once its lines are being carried out it is a reply like any other."""
        self.writes('type "老师您好"\ntype "')
        self.opening()
        self.say(LETTER)
        self.busy_with(2)
        self.say("不对，是给班主任")
        codex = self.codex[0]
        wait_for(lambda: codex.asked("turn/steer"))
        turn = codex.turns[0]
        turn.start("m2")
        turn.say('type "班主任您好"\ndone', item="m2")
        turn.finish('type "班主任您好"\ndone', "m2")
        turn.end()
        self.settled()
        self.assertEqual(self.hands.did, ['open "记事本"', 'type "老师您好"', 'type "班主任您好"'])

    def test_what_was_done_before_it_asked_is_known_when_the_thread_is_lost(self):
        self.play = lambda turn: turn.reply('type "合同"\nask "负责人是刘洋吗？"')
        self.task("在最下面再加一行合同，留洋")
        self.play = None
        self.codex[0].terminate()                              # or its thread was full, or another model was chosen
        self.task("对，是刘洋")
        self.assertRegex(self.codex[-1].turns[-1].text, r'type \\*"合同')


class Ears(unittest.TestCase):
    """listen.wire: the recogniser's events on their way to the agent."""

    def setUp(self):
        self.a, self.stt, self.on = Mock(), Mock(), True
        self.hear = wire(self.a, self.stt, lambda: self.on)

    def test_a_sentence(self):
        for ev in ({"type": "ready"}, {"type": "level", "v": 1}, {"type": "speech_start"}, {"type": "partial", "text": "停", "stable": True}):
            self.hear(ev)
        last = {"type": "final", "text": "停", "audio_s": 0.4, "endpoint_ms": 200}
        self.hear(last)
        self.assertEqual(self.a.mock_calls, [call.hearing(True), call.preview("停", True), call.submit("停", "voice", last)])

    def test_noise_and_a_dead_worker_let_the_commands_go_on(self):
        for kind in ("dropped", "error", "closed"):
            self.a.reset_mock()
            self.hear({"type": "speech_start"})
            self.hear({"type": kind, "text": "x"})
            self.assertEqual(self.a.mock_calls, [call.hearing(True), call.hearing(False)])

    def test_nothing_is_taken_while_it_does_not_listen(self):
        self.on = False
        for ev in ({"type": "speech_start"}, {"type": "partial", "text": "停", "stable": True}, {"type": "final", "text": "停"}):
            self.hear(ev)
        self.assertEqual(self.a.mock_calls, [call.hearing(False)])

    def test_a_sentence_too_long_for_one_piece(self):
        self.hear({"type": "final", "text": "把第一行写成标题，第二行", "cut": True, "audio_s": 28.0})
        self.a.submit.assert_not_called()
        self.hear({"type": "speech_start"})
        self.hear({"type": "final", "text": "写成正文", "audio_s": 2.0, "endpoint_ms": 300})
        (text, source, heard), _ = self.a.submit.call_args
        self.assertIn("第二行", text)
        self.assertIn("写成正文", text)
        self.assertEqual(heard["audio_s"], 30.0)               # it began when the first piece began
        self.hear({"type": "final", "text": "把第一行加粗", "cut": True, "audio_s": 28.0})
        self.hear({"type": "dropped", "text": "", "why": "noise"})
        self.assertEqual(self.a.submit.call_args[0][0], "把第一行加粗")

    def test_the_recogniser_learns_what_is_on_the_screen(self):
        self.assertIs(self.a.on_names, self.stt.set_names)


class AtTheFirstSound(Running):
    def test_it_gets_ready_while_the_sentence_is_being_said(self):
        a = self.start()
        names = []
        a.on_names = names.append
        self.model.calls.clear()
        a.hearing(True)
        wait_for(lambda: names)
        self.assertIn("保存", names[0])
        self.assertIn("prepare", self.model.calls)
        a.hearing(False)

    def test_a_new_model_or_prompt_is_got_ready_too(self):
        a = self.start()
        a._codex.models = ("gpt-6.1-terra", "gpt-6.3-astra")
        for change in (lambda: a.select_model("gpt-6.1-terra"), lambda: self.say("只听指令，别理闲聊") or a._apply({"ignore_chatter": not a.cfg.ignore_chatter}, True, "")):
            self.model.calls.clear()
            change()
            self.assertIn("prepare", self.model.calls)


if __name__ == "__main__":
    unittest.main(verbosity=1)
