"""Interaction tests without a microphone, a desktop capture, a real key or network access."""

from __future__ import annotations

import io
import json
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spacedive import pointing
from spacedive.agent import Agent, Job
from spacedive.answers import Scenes, guide_only, guide_target, question_kind
from spacedive.app import App
from spacedive.codex import CodexError, STARTER_MODELS, visible_line
from spacedive.commands import Command
from spacedive.config import Config
from spacedive.executor import Outcome
from spacedive.fastpath import FastPath, Front
from spacedive.perception import Element, Events, Snapshot
from spacedive.routing import Decision


PROFILE = json.loads((ROOT / "profiles" / "codex-astra.json").read_text(encoding="utf-8"))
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


def fake_agent(emit, cfg=None):
    a = Agent(cfg or Config(**PROFILE), emit)
    a.hand = Mock(take=lambda: True)               # (several of them at once here, and maybe a real one at work beside them)
    if cfg is None:
        a._codex.models = STARTER_MODELS
    ex = a.executor
    ex.per = Mock(self_pid=-1, events=Events(hook=False))
    ex.per.own.return_value = False
    ex.per.focused_name.return_value, ex.per.focused_type.return_value = "", 0
    ex.per.popups.return_value = []
    ex.per.below_the_fold.return_value = []
    ex.per.screenshot.return_value = FRAME.copy()
    ex.per.still_there.return_value = True
    ex.input = Mock(their_place=None)
    ex.input.cursor.return_value, ex.per.window_at.return_value = (0, 0), 0
    ex.windows = lambda: []
    ex.user_touched = lambda: False
    ex.window_top = lambda: None
    ex._where = lambda: None
    ex.place, ex.front = lambda *a, **kw: {}, lambda: None
    ex._front = lambda hwnd: True
    ex._shape = lambda: (42,)
    a.answers.scenes.grab = Mock(return_value=FRAME.copy())
    els = [
        Element(i, "button", name, (10 + 100 * i, 10, 80 + 100 * i, 60))
        for i, name in enumerate(["付款", "查看", "保存", "设置", "退出"])
    ]
    ex.snap = Snapshot(42, "test", "mock.exe", (0, 0, 640, 480), els, 0)
    ex.per.snapshot.return_value = ex.snap
    a._eyes = Mock(snapshot=Mock(return_value=ex.snap))
    ex.per.foreground.return_value = Snapshot(42, "test", "mock.exe", (0, 0, 640, 480), [], 0)
    a.fast = FastPath(ex.find_element, lambda _: False, lambda _: False, lambda: "mock.exe", lambda _: True)
    a.state = "listening"
    return a


class Pointing(unittest.TestCase):
    """The person's wish: "what I am looking at, it can see too"."""
    FILES = ("合同.txt", "课件.txt", "图纸.txt")

    def setUp(self):
        self.a = a = fake_agent(lambda e: None)
        self.ex, self.per = a.executor, a.executor.per
        self.per.front.return_value = 42
        self.mouse((0, 0))
        idle = patch("spacedive.system.untouched", lambda: 0.3)              # (not how long nobody has been at this computer)
        idle.start()
        self.addCleanup(idle.stop)

    def mouse(self, at, top=42, on=None):
        """It is there, over that window; `on`: what the program says lies there."""
        self.ex.input.cursor.return_value, self.per.window_at.return_value = at, top
        self.per.things_at.return_value = SimpleNamespace(wait=lambda secs: True, answer=on)

    def files(self, *names, selected=()):
        snap = self.ex.snap
        rows = [Element(i, "item", n, (0, 20 * i, 90, 20 * i + 20), key=(9, i), state="[selected]" if n in selected else "") for i, n in enumerate(names)]
        return replace(snap, elements=[*rows, Element(90, "edit", "名称", (5, 22, 80, 38))])

    def said(self, text, at, top=42):
        self.mouse(at, top)
        self.a._take = lambda *x: None
        self.a.submit(text)
        self.ex.pointing = self.a._points
        return self.a._context(text, self.ex.snap)

    def later(self, *words):
        """What the model is told of the things that were said meanwhile."""
        return self.a._context(None, self.ex.snap, [j for j in self.a._additions if not words or j.text in words])

    def test_this_is_what_the_pointer_was_on(self):
        self.assertIn('on button "保存" #2', self.said("把这个点了", (250, 30)))
        self.assertIn('on button "查看" #1', self.said("what is this", (120, 30)))
        self.assertIn('means what the mouse pointer is on: button "设置" #3', self.said("是鼠标指的那个", (350, 30)))

    def test_this_is_not_what_we_are_just_clicking(self):
        """They pointed at a file and said "把这个改成红色", while the pointer stood on 发送 for a click of ours."""
        self.ex.input.their_place = (250, 30)
        for hearing in (False, True):
            self.a.hearing(hearing)
            self.assertIn('on button "保存" #2', self.said("把这个点了", (120, 30)))

    def test_what_is_described_is_not_pointed_at(self):
        """Asked for a new folder "in the folder next to it", with the mouse left on "Downloads" in the pane at the side: it was made in Downloads."""
        for t in ("旁边那个文件夹里再建个文件夹", "右边的那个窗口", "把最大的那个删了", "刚才那张图", "另外那个", "另一个", "打开右下角那个图标", "剩下那些都删了", "最大那个", "最后那行"):
            self.assertEqual(pointing.THIS.findall(t), [], t)
        for t, n in (("把那个删了", 1), ("我点的那个", 1), ("旁边这个", 1), ("把这个移到那个文件夹", 2), ("把这个文件夹旁边那个删了", 1), ("那边是什么", 1)):
            self.assertEqual(len(pointing.THIS.findall(t)), n, t)
        self.assertNotIn("mouse", self.said("把旁边那个点了", (250, 30)))

    def test_a_mouse_that_was_left_in_another_window_is_no_answer(self):
        e = SimpleNamespace(wait=lambda secs: True, answer=[("下载", 50007, (4, 4))])
        for anew, has, no in ((False, "It was not brought there for these words", "the mouse pointer of the user was on"), (True, "the mouse pointer of the user was on", "not brought")):
            p = pointing.Pointed("那个", (5, 5), 77, "资料", "explorer.exe", asked=e, anew=anew)
            says = pointing.told([p], self.ex.snap, self.per)
            self.assertIn(has, says)
            self.assertNotIn(no, says)

    def test_a_mouse_that_was_left_there_does_not_choose_between_two(self):
        """"把那个清单报告重命名成课件": there was a draft and a final one, the mouse had been left on the final one, and that was renamed unasked."""
        snap = self.files("清单报告-初稿.txt", "清单报告-终稿.txt")
        for anew, asks in ((True, False), (None, True), (False, True)):
            p = pointing.Pointed("那个", (50, 30), 42, "资料", "explorer.exe", name="清单报告-终稿.txt", kind="item", key=(9, 1), anew=anew)
            says = pointing.told([p], snap, self.per)
            self.assertIn('on item "清单报告-终稿.txt" #1', says)
            self.assertIs("`ask` which" in says, asks, anew)
            self.assertIs('no more than "那个", go by the mouse' in says, asks, anew)      # (asked what is in "this one" it asked back which)
        p = pointing.Pointed("鼠标", (50, 30), 42, "资料", "explorer.exe", name="清单报告-终稿.txt", kind="item", key=(9, 1), anew=False)
        both = self.files("清单报告-初稿.txt", "清单报告-终稿.txt", selected=("清单报告-初稿.txt",))
        self.assertEqual(pointing.told([p], both, self.per, (), "把那个清单报告重命名成课件；鼠标指着的那个"), 'The user means what the mouse pointer is on: item "清单报告-终稿.txt" #1.')

    def test_a_mouse_that_was_wrong_is_no_answer_either(self):
        """"鼠标放错了，把旁边那个删了", with a file still selected from before: what the mouse was on "is what 鼠标 means"."""
        both = self.files("清单报告-初稿.txt", "清单报告-终稿.txt", selected=("清单报告-初稿.txt",))
        for word, said, sure in (("鼠标", "鼠标放错了，把旁边那个删了", False), ("这个", "把这个删了", True)):
            p = pointing.Pointed(word, (50, 30), 42, "资料", "explorer.exe", name="清单报告-终稿.txt", kind="item", key=(9, 1))
            with patch.object(pointing, "rival", lambda *a: None):
                says = pointing.told([p], both, self.per, (), said)
            self.assertIs(f'is what "{word}" means' in says or "The user means" in says, sure, says)
            self.assertIn("#1", says)

    def test_a_mouse_that_is_only_talked_about_is_no_answer(self):
        for t in ("是鼠标指的那个", "鼠标指着的那个", "鼠标停着的这个文件删了", "鼠标下面那个", "鼠标上这个", "鼠标那个", "我指着的这个", "我指的那个", "手指的那个", "就我鼠标现在放的地方", "不是初稿，是鼠标指着的那个",
                  "把鼠标下面这个文件删了", "把鼠标下面的那个文件改名成课件", "把鼠标停着的那个文件删了", "把鼠标放着的那个文件删了", "把鼠标上这个文件删了", "把鼠标所在的这个文件删了",
                  "将鼠标下的那个文件删了", "把光标下面这个文件删了", "鼠标底下的文件删了", "把鼠标点着的那个删了", "把鼠标对着的那个删了", "把鼠标在的那个文件删了", "把鼠标指针下面那个删了",
                  "把鼠标这里的文件删了", "鼠标现在指着这个，删掉它", "鼠标停在这个文件上，把它删了", "鼠标指的是什么", "把鼠标指着的这个文件名字不对的地方改了", "鼠标指着的那个不要了", "把鼠标下面这个文件移到右边的文件夹", "把鼠标指向的那个删了",
                  "the one under my mouse", "the one the mouse is on", "where the pointer is", "the file i'm pointing at",
                  "delete the file under my cursor", "delete the file under my mouse", "rename the one my cursor is on", "rename the one my cursor is on to notes",
                  "the one with the mouse on it"):
            self.assertTrue(pointing._means_the_mouse(t), t)
            self.assertTrue(pointing.THIS.search(t), t)                       # (else it is not even looked where the mouse is)
        for t in ("网上搜一个无线鼠标", "打开 Cursor", "open cursor", "把光标移到最后一行", "打开鼠标设置", "把鼠标放到右上角", "把鼠标驱动那个安装包删了", "我指的是合同", "意思是指的那种", "鼠标垫那份报价", "这个指标是什么",
                  "不是鼠标指着的那个", "除了鼠标指着的这个，其他都删了", "鼠标指着的那个旁边的文件", "鼠标指着的那个下面一个", "鼠标指着的这个以外都删", "not the one under the mouse", "the one next to where the mouse is",
                  "type hello where the cursor is", "指着名单念一遍", "买个鼠标，再买个键盘", "鼠标放大一点", "鼠标指针换大一号", "鼠标停用",
                  "鼠标指的不是这个，是旁边那个，把它删了", "鼠标放错了，把旁边那个删了", "鼠标放在合同上，先别点", "鼠标悬停在合同上看看", "鼠标指的那个不对，删旁边那个", "鼠标放的位置不对",
                  "把鼠标放在这个文件上", "鼠标放到那个按钮上看看提示", "把鼠标停在那里别动", "把鼠标上的灯关了", "把光标所在的这一行删了", "把光标下面那一段加粗", "光标停着的地方写上你好",
                  "put the mouse on the contract", "my mouse is on the wrong one, delete the one next to it", "delete the line my cursor is on",
                  "the word under the cursor"):
            self.assertFalse(pointing._means_the_mouse(t), t)

    def test_a_file_that_is_pointed_at_needs_no_model(self):
        ex = self.ex
        front = Front("explorer.exe", "w", "CabinetWClass")
        fast = FastPath(ex.find_item, lambda _: False, lambda _: False, lambda: "explorer.exe", lambda _: True, lambda: front, find_item=ex.find_item, item_name=ex.item_name, torn=ex.torn)

        def said(text, at=(50, 30), top=42, selected=()):
            ex.snap = self.files(*self.FILES, selected=selected)
            self.said(text, at, top)
            return [str(c) for c in fast.plan(text)[0]][:2]
        self.assertEqual(said("把这个改名叫账单"), ["click #1", "key f2"])
        self.assertEqual(said("把这个文件重命名为账单"), ["click #1", "key f2"])
        self.assertEqual(said("把这个删掉"), ["click #1", "key delete"])
        self.assertEqual(said("把这个改名叫账单", selected=["课件.txt"])[0], "key f2")
        self.assertEqual(said("把这个改名叫账单", (500, 500), selected=["图纸.txt"])[0], "key f2")       # it is on nothing: what is selected
        self.assertEqual(said("把这个改名叫账单", (500, 500))[0], "key f2")
        self.assertEqual(said("把课件改名叫账单", (50, 50))[0], "click #1")

    def test_what_we_left_selected_ourselves_is_no_other_file_they_could_mean(self):
        """Eight folders were made, the last one is still selected, and they point at a file: that was asked about. And the other way
        round: one was made, "call this one …", and the mouse just happened to lie on another."""
        ex = self.ex
        fast = FastPath(ex.find_item, lambda _: False, lambda _: False, lambda: "explorer.exe", lambda _: True, lambda: Front("explorer.exe", "w", "CabinetWClass"),
                        find_item=ex.find_item, item_name=ex.item_name, torn=ex.torn)
        ex.snap = self.files(*self.FILES, selected=["图纸.txt"])
        ex.ours.extend(["一月", "图纸"])
        for lay, plan, told in (((400, 400), ["click #1", "key delete"], 'that is what "这个" means'), ((50, 30), None, "was not brought anywhere")):
            ex.lay = lay
            self.assertIn(told, self.said("把这个删掉", (50, 30)))
            cmds = [str(c) for c in fast.plan("把这个删掉")[0]]
            self.assertEqual(cmds[:2], plan) if plan else self.assertNotIn("click #1", cmds)
        ex.lay = (400, 400)                                                  # it has gone there some time ago, and lies there
        self.a._trail.cursor = lambda: (50, 30)
        with patch("spacedive.system.untouched", lambda: 30.0):
            self.a.hearing(True)
            self.assertIn("was not brought anywhere", self.said("把这个删掉", (50, 30)))
        with patch("spacedive.system.untouched", lambda: 0.3):
            self.a.hearing(True)
            self.assertIn('that is what "这个" means', self.said("把这个删掉", (50, 30)))
        ex.ours.clear()                                                      # their own doing: that has to be asked
        self.a.hearing(False)
        self.assertIn("`ask` before you delete", self.said("把这个删掉", (50, 30)))

    def test_where_nobody_can_tell_it_is_not_guessed(self):
        """It was moved a while ago, or only slid a line down when they let go of it: either can be meant."""
        ex = self.ex
        ex.snap = self.files(*self.FILES, selected=["图纸.txt"])
        ex.ours.extend(["图纸"])
        for lay, idle, says in (((400, 400), 5.0, "`ask` before"), ((50, 15), 0.3, "`ask` before"), ((400, 400), 0.3, 'that is what "这个" means'), ((400, 400), 30.0, "was not brought anywhere"), ((52, 31), 0.3, "was not brought anywhere")):
            ex.lay = lay
            with patch("spacedive.system.untouched", lambda idle=idle: idle):
                self.a.hearing(True)
                self.assertIn(says, self.said("把这个删掉", (50, 30)), (lay, idle))
                self.a.hearing(False)

    def test_what_an_earlier_request_made_is_no_longer_just_now(self):
        ex = self.ex
        ex.ours.extend(["旧的"])
        ex.input.cursor.return_value = (1, 1)
        ex.begin()
        self.assertEqual(list(ex.ours), ["旧的"])                     # nothing was done yet: "this" may still be that one
        ex._execute_inner = lambda c, upcoming=(): Outcome("ok")
        ex._execute(Command("type", text="新的"), ())
        ex._execute(Command("type", text="再一个"), ())
        self.assertEqual([n for n in dict.fromkeys(ex.ours) if n], ["新的", "再一个"])

    def test_what_they_took_back_does_not_count(self):
        def points(text):
            return [pointing.Pointed(w, (i, i), 1, name=str(i), nth=i) for i, w in enumerate(pointing.THIS.findall(text))]
        for raw, final, left in (("把这个，不对，把这个删掉", "把这个删掉", [1]), ("把这个移到那个文件夹", "把这个移到那个文件夹", [0, 1]), ("把这个改名叫账单，不对，叫发票", "把这个改名叫发票", [0]),
                                 ("好的，把这个删掉。", "把这个删掉", [0]), ("嗯，那个，把这个删掉", "把这个删掉", [1]), ("把这个复制到这里，不对，移到这里", "把这个移到这里", [0, 2])):
            self.assertEqual([int(p.name) for p in pointing.kept(points(raw), raw, final)], left, (raw, final))
            self.assertEqual([p.nth for p in pointing.kept(points(raw), raw, final)], list(range(len(left))), raw)

    def test_two_that_were_pointed_at_are_told_alike(self):
        ex = self.ex
        ex.snap = self.files(*self.FILES)
        p, q = (pointing.Pointed("这个", at, 42, nth=i) for i, at in enumerate(((50, 10), (50, 50))))
        self.per.things_at.return_value = SimpleNamespace(wait=lambda secs: True, answer=None)
        told = pointing.told([p, q], ex.snap, self.per, (), "把这个，不对，把这个删掉")
        self.assertIn('At the first "这个" the pointer was on item "合同.txt"', told)
        self.assertIn('At the second "这个" the pointer was on item "图纸.txt"', told)
        self.assertNotIn("means", told)
        self.assertIn("took back", told)

    def test_a_file_in_another_window_is_not_the_one_that_is_selected_here(self):
        """"Rename this to …" with the mouse on a file of the folder behind: F2 went to what was selected in front."""
        ex = self.ex
        fast = FastPath(ex.find_item, lambda _: False, lambda _: False, lambda: "explorer.exe", lambda _: True, lambda: Front("explorer.exe", "w", "CabinetWClass"),
                        find_item=ex.find_item, item_name=ex.item_name, torn=ex.torn)
        ex.snap = self.files(*self.FILES, selected=["图纸.txt"])
        ex.pointing = [pointing.Pointed("这个", (900, 30), 77, name="别处.txt")]
        for text in ("把这个改名叫账单", "把这个删掉"):
            self.assertEqual(fast.plan(text)[0], [], text)
        ex.pointing = [pointing.Pointed("这个", (900, 30), 77, name="别处.txt", anew=False)]      # it only lies there
        self.assertEqual([str(c) for c in fast.plan("把这个改名叫账单")[0]][:1], ["key f2"])

    def test_the_rest_of_a_sentence_brings_its_own_points_and_no_others(self):
        """The first half had been begun already, and the whole came with what was pointed at in the sentence before it as well."""
        a = self.a
        old, new = (pointing.Pointed("这个", (1, 1), 42, name=n) for n in ("上一句的", "这一句的"))
        a._before, a._points = [old], [new]
        a._begin = lambda job, wait=0.0: got.append(job.pointed)
        got = []
        a._go_on("打开记事本", Decision("request", "打开记事本，把这个写进去"), whole=True)
        self.assertEqual(got, [[new]])
        a._go_on("把这个", Decision("continue_previous", "把这个和这个删了"))
        self.assertEqual(got[1:], [[old, new]])

    def test_one_is_selected_and_the_mouse_is_on_another(self):
        ex = self.ex
        fast = FastPath(ex.find_item, lambda _: False, lambda _: False, lambda: "explorer.exe", lambda _: True, lambda: Front("explorer.exe", "w", "CabinetWClass"),
                        find_item=ex.find_item, item_name=ex.item_name, torn=ex.torn)
        ex.snap = self.files(*self.FILES, selected=["图纸.txt"])
        for text in ("把这个改名叫账单", "把这个删掉"):
            told = self.said(text, (50, 30))
            self.assertEqual(fast.plan(text)[0], [])
            self.assertIn('on item "课件.txt" #1', told)
            self.assertIn('what is selected ("图纸.txt")', told)
        self.assertEqual([str(c) for c in fast.plan("把合同改名叫账单")[0]][:1], ["click #0"])

    def test_it_is_not_mentioned_where_nobody_points(self):
        for text, at in (("保存一下", (250, 30)), ("这样不行，再来一次", (250, 30)), ("这次存到桌面", (250, 30)), ("把这个点了", (600, 400))):
            self.assertNotIn("pointer", self.said(text, at), text)
        self.per.own.return_value = True
        self.assertNotIn("pointer", self.said("把这个点了", (250, 30)))              # over our own bar

    def test_the_list_has_moved_up_by_the_time_it_is_done(self):
        """"Delete this one too" while another is being deleted: at that place lay the next file when its turn came."""
        a, ex = self.a, self.ex
        a.busy, a.state, ex.snap = True, "working", self.files(*self.FILES)
        self.mouse((50, 30), on=[("名称", 50004, (9, 1, 1)), ("课件.txt", 50007, (9, 1)), ("项目视图", 50008, (9,))])
        a.submit("把这个文件也删掉")
        self.mouse((400, 400))                               # and has gone on
        a.submit("那个文件夹里面有什么")                          # neither a later "that" nor what somebody else says changes it
        ex.snap = self.files("课件.txt", "图纸.txt")             # numbered anew: 图纸 has the key now that 课件 had
        self.assertIn('on item "课件.txt" #0', self.later("把这个文件也删掉"))
        ex.snap = self.files("图纸.txt")
        self.assertIn('called "课件.txt", which is not listed any more', self.later("把这个文件也删掉"))

    def test_another_window_has_come_to_the_front_since(self):
        ex = self.ex
        ex.snap = self.files(*self.FILES)
        with patch("spacedive.pointing.P.window_title", lambda h: "作业"), patch("spacedive.pointing.P.process_name", lambda p: "explorer.exe"), \
                patch("spacedive.pointing.P.window_pid", lambda h: 5):
            self.said("打开记事本，把这个写进去", (50, 30))
        for p in ex.pointing:
            p.settle(ex.snap, ex.per)                        # (at the first look of the task)
        ex.snap = Snapshot(77, "无标题 - 记事本", "notepad.exe", (0, 0, 640, 480), [Element(0, "edit", "文本编辑器", (0, 0, 640, 480), hwnd=77)], 0)
        with patch("spacedive.agent.programs.beyond_us", lambda p: False):
            told = self.a._context("打开记事本，把这个写进去", ex.snap)
        self.assertIn('on item "课件.txt" in another window: "作业" (explorer.exe)', told)
        self.assertNotIn("文本编辑器\" #0: that may be", told)

    def test_the_mouse_moves_on_while_they_speak(self):
        """"把这个移到那个文件夹": on the file at the first word, on the folder at the second, back at their work when it is over."""
        a, ex = self.a, self.ex
        ex.snap = self.files(*self.FILES)
        self.mouse((50, 10))
        with patch("spacedive.pointing._LATE", (0.1, 0.0)):
            a.hearing(True)
            time.sleep(0.2)
            a.preview("把这个")
            self.mouse((50, 50))
            time.sleep(0.2)
            a.preview("把这个移到那个文件夹")
            self.mouse((600, 400))
            time.sleep(0.2)
            a.submit("把这个移到那个文件夹")
        job = a.inbox.get_nowait()
        told = a._context(None, ex.snap, [job])
        self.assertIn('on item "合同.txt" #0', told)
        self.assertIn('At "那个" the pointer was on item "图纸.txt" #2', told)

    def test_a_question_about_this_shows_what_the_pointer_is_on(self):
        import base64
        from PIL import Image
        from spacedive.answers import question_messages
        out = io.BytesIO()
        Image.new("RGB", (800, 600), "white").save(out, "JPEG")
        frame = {"b64": base64.b64encode(out.getvalue()).decode(), "w": 800, "h": 600, "pointer": (300, 200)}
        for text, pictures in (("这是什么", 2), ("这个怎么用", 2), ("what is this", 2), ("鼠标指的是谁", 2), ("这个页面讲了什么", 1), ("这周有几节课", 1),
                               ("what is this page about", 1), ("右边写了什么", 1)):
            msg = question_messages(text, [frame])[-1]
            self.assertEqual((len(msg["images"]), "(300,200)" in msg["content"]), (pictures, pictures == 2), text)
        self.assertIn("以十字中心所在行作答", question_messages("鼠标指的是谁", [frame])[-1]["content"])
        self.assertIn("多半就是那里", question_messages("这是什么", [frame])[-1]["content"])

    def test_a_question_has_the_words_of_the_window(self):
        """In the picture of a large screen 593 was read as 793."""
        import base64
        from PIL import Image
        from spacedive.answers import Answers, question_messages
        from spacedive.config import Config
        out = io.BytesIO()
        Image.new("RGB", (800, 600), "white").save(out, "JPEG")
        frame = {"b64": base64.b64encode(out.getvalue()).decode(), "w": 800, "h": 600, "left": 100, "top": 0, "win_w": 1600, "win_h": 1200}
        sheet = {"text": 'A5="Transport"  G5="593"', "title": "预算 - Excel", "program": "EXCEL.EXE", "rect": (900, 0, 1700, 1200)}
        said = question_messages("六月花了多少", [frame], words=sheet)[-1]["content"]
        for part in ('A5="Transport"  G5="593"', "标题：预算 - Excel", "EXCEL.EXE，在图里从(400,0)到(800,600)"):
            self.assertIn(part, said)
        for rect, where in (((100, 0, 1700, 1200), "占满整张图"), ((5000, 0, 5800, 600), "不在图里")):
            self.assertIn(where, question_messages("六月花了多少", [frame], words=sheet | {"rect": rect})[-1]["content"])
        self.assertNotIn("<<<", question_messages("六月花了多少", [frame])[-1]["content"])

        def broken():
            raise OSError("no answer")

        for words, kind, told in ((lambda: sheet, "visual", True), (lambda: sheet, "chat", False), (broken, "visual", False), (lambda: time.sleep(3) or sheet, "visual", False)):
            a = Answers(Config(), lambda ev: None, Mock(brains={}), grab=lambda edge: frame, words=words)
            a.client = Mock(last_stats={})
            a.client.live.return_value = iter(["593"])
            t0 = time.monotonic()
            a._run(a.epoch, "六月花了多少", kind, [])
            self.assertEqual("593" in a.client.live.call_args[0][0][-1]["content"], told)
            self.assertLess(time.monotonic() - t0, 1.5)

    def test_another_window_is_called_by_its_name(self):
        with patch("spacedive.agent.P.window_title", lambda h: "预算 - Excel"), patch("spacedive.agent.P.process_name", lambda p: "EXCEL.EXE"), \
                patch("spacedive.agent.P.window_pid", lambda h: 5), patch("spacedive.agent.programs.beyond_us", lambda p: False):          # (one module for all of them)
            self.assertIn('over another window: "预算 - Excel" (EXCEL.EXE)', self.said("把这个窗口关了", (900, 30), top=77))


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
        cfg.codex_paused = True
        s.listening(True)
        self.assertIsNone(s.stop)
        self.assertEqual(s.frames_for("visual"), [])
        cfg.codex_paused = False
        cfg.vision = "off"
        s.listening(True)
        self.assertIsNone(s.stop)
        cfg.vision = "auto"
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


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.ev = []
        self.a = fake_agent(self.ev.append)
        for target, value in [
            ("spacedive.executor.user32.GetForegroundWindow", 42),
            ("spacedive.executor.P.window_pid", 4),
            ("spacedive.executor.P.process_name", "mock.exe"),
            ("spacedive.executor.P.window_class", "unit"),
        ]:
            hook = patch(target, return_value=value)
            hook.start()
            self.addCleanup(hook.stop)
        self.addCleanup(self.a.quit)
        self.assertIs(self.a.brain.runtime, self.a.answers.client.runtime)
        self.a.brain.live = output("done")
        self.a.answers.client.live = output("done")

    def of(self, kind):
        return [e for e in self.ev if e["type"] == kind]

    def test_only_a_stop_cuts_an_answer_short(self):
        started, release, finished = Event(), Event(), Event()

        def delayed(req, **kw):
            started.set()
            release.wait(2)
            finished.set()
            yield "过期了"

        self.a.answers.client.live = delayed
        self.a.submit("左边是什么")
        self.assertTrue(started.wait(1))
        self.a.hearing(True)                       # a cough, or somebody else begins to speak
        self.a.hearing(False)
        self.a.submit("我昨天看那个电影还不错")
        self.assertTrue(self.a.answers.active)
        self.a.submit("停")
        self.assertFalse(self.a.answers.active)
        self.assertTrue(self.of("answer_cancel"))
        release.set()
        self.assertTrue(finished.wait(1))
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
        a.answers.client.live = stream
        a.submit("左边是什么")
        self.assertTrue(old_started.wait(1))
        a.submit("右边是什么")
        wait_for(lambda: self.of("answer_end"))
        release.set()
        self.assertTrue(old_returned.wait(1))
        self.assertEqual([e["text"] for e in self.of("answer_end")], ["tap 20 30"])
        self.assertEqual(len(a.answers.history), 1)
        self.assertTrue(a.inbox.empty())
        a.executor.input.click.assert_not_called()
        self.assertFalse(self.of("ignored"))

    def test_live_worker_supersedes_blocked_model_and_stops(self):
        a = self.a
        started, release = Event(), Event()

        def blocked(*args, **kwargs):
            started.set()
            while not release.wait(0.01):
                if kwargs["cancelled"]():
                    return
            yield 'click "付款" #0'

        a.brain.live = blocked
        a.answers.client.live = output("画面里有五个按钮。")
        a.refresh_models = lambda: None
        a.executor.launcher = Mock(apps=[])
        a._execute = Mock(side_effect=AssertionError("old action must not reach the executor"))
        with patch("spacedive.agent.P.Perception", return_value=a.executor.per), patch("spacedive.agent.FastPath") as fast:
            fast.return_value.plan.return_value = ([], [], "打开工具")
            try:
                a.start()
                wait_for(lambda: self.of("ready"))
                a.submit("打开工具", source="typed")
                self.assertTrue(started.wait(1))
                a.submit("屏幕上有几个按钮")
                wait_for(lambda: self.of("answer_end"))
                self.assertEqual(a.state, "working")          # the question is answered, the task goes on
                self.assertFalse(self.of("paused") or a._additions)
                begin = time.monotonic()
                a.submit("停止操作")
                wait_for(lambda: not a.busy, 0.45)
                self.assertLess(time.monotonic() - begin, 0.45)
                self.assertTrue(self.of("task_done"))
                self.assertEqual(self.of("task_done")[-1]["outcome"], "stopped")
                self.assertFalse(a._execute.mock_calls)
                self.assertFalse([c for c in a.executor.input.mock_calls if c[0] != "cursor"])
            finally:
                a.quit()
                release.set()
                a.join(1)
        self.assertFalse(a.is_alive())

    def test_interrupt_while_busy(self):
        a = self.a
        a.busy = True
        a.state = "working"
        a.answers.client.live = output("317")
        a.submit("你能看到我的屏幕吗")
        wait_for(lambda: self.of("answer_end"))
        self.assertEqual(a.state, "working")
        self.assertFalse(a.control.hold.is_set())
        self.assertEqual(a._additions, [])
        self.assertEqual(self.of("answer_end")[0]["pictures"], 1)
        a.submit("等一下")
        self.assertEqual(a.state, "paused")
        a.submit("还有呢")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(a.control.hold.is_set())
        self.assertFalse(a._additions)
        a.submit("继续")
        self.assertEqual(a.state, "working")
        a.submit("停")
        self.assertTrue(a.control.stop.is_set())

    def test_answer_replay_and_failure_stays_read_only(self):
        a = self.a
        a.answers.client.live = Mock(side_effect=output("317"))
        a.submit("屏幕上的数字是多少")
        wait_for(lambda: self.of("answer_end"))
        self.assertEqual(self.of("answer_end")[-1]["text"], "317")
        a.submit("能再说一遍吗")
        self.assertEqual(self.of("say")[-1]["text"], "317")
        a.submit("我刚才问了什么")
        self.assertIn("屏幕上的数字是多少", self.of("say")[-1]["text"])
        a.answers.client.live.assert_called_once()
        a.answers.scenes.grab.assert_called_once()
        a.answers.client.live = Mock(side_effect=CodexError("未登录"))
        a.submit("左边是什么")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(self.of("answer_end")[-1]["failed"])
        a.answers.client.live.assert_called_once()
        self.assertTrue(a.inbox.empty())
        self.assertFalse([c for c in a.executor.input.mock_calls if c[0] != "cursor"])

    def test_chat_is_private_and_has_context(self):
        a = self.a
        seen = []

        def stream(messages, **kw):
            seen.append(messages)
            yield "答案"

        a.answers.client.live = stream
        a.submit("今天午饭吃什么")
        wait_for(lambda: self.of("answer_end"))
        a.submit("那第二个呢")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertEqual(len(seen[1]), 3)
        a.answers.scenes.grab.assert_not_called()
        self.assertFalse(a.executor.per.mock_calls)
        self.assertFalse(self.of("ignored"))
        with patch.object(Config, "save"):
            a.submit("暂停 Codex")
        self.assertFalse(a.answers.history)
        a.submit("你看屏幕")
        wait_for(lambda: len(self.of("answer_end")) == 3)
        self.assertIn("已暂停", self.of("answer_end")[-1]["text"])
        a.answers.scenes.grab.assert_not_called()

    def test_no_capture_no_guess(self):
        a = self.a
        a.answers.client.live = Mock(side_effect=AssertionError("network must stay off"))
        a.submit("我刚才在干什么")
        wait_for(lambda: self.of("answer_end"))
        self.assertIn("没有刚才", self.of("answer_end")[-1]["text"])
        a.answers.scenes.grab.return_value = None
        a.submit("这个是什么")
        wait_for(lambda: len(self.of("answer_end")) == 2)
        self.assertTrue(self.of("answer_end")[-1]["failed"])
        a.answers.client.live.assert_not_called()
        self.assertTrue(a.inbox.empty())

    def test_actual_fast_path(self):
        a = self.a
        with patch("spacedive.executor.user32.GetClipboardSequenceNumber", side_effect=[1] + [2] * 99), \
                patch("spacedive.executor.user32.CountClipboardFormats", return_value=1):
            a._run_task(Job("复制"))
        a.executor.per.snapshot.assert_not_called()
        a.executor.per.foreground.assert_called_once()
        a.executor.input.combo.assert_called_once_with("ctrl+c")
        self.assertEqual(self.of("task_done")[-1]["path"], "fast")

    def test_same_model_for_all_tasks_and_limit_stale_look(self):
        a = self.a
        planner = a.brain
        for text in ["给第一行加入表头", "改个名字", "蓝色图标"]:
            a.executor.want_see = text == "蓝色图标"
            self.assertEqual(a._model_loop(text), "done")
            self.assertIs(a.brain, planner)
            self.assertEqual(a.brain.model, a.answers.client.model)
        a.brain.live = output("look")
        self.assertEqual(a._model_loop("改个名字"), "fail")
        self.assertEqual(a._steps, 2)
        self.assertEqual(a.executor.clock["settle"], 0)

    def test_guide_mode_cannot_act(self):
        a = self.a
        a._run_task(Job("只圈出保存按钮，不要点击"))
        self.assertEqual(len(self.of("annotate")), 1)
        self.assertFalse(self.of("thinking"))
        self.assertIsNone(guide_target("右边的保存按钮", a.executor.snap.elements))
        self.assertIsNone(guide_target("保存", a.executor.snap.elements * 2))
        a.executor.view = FRAME.copy()
        for cmd in [Command("click", target=2), Command("tap", xy=(30, 30))]:
            self.assertEqual(a._execute(cmd).status, "ok")
        for cmd in [Command("key", text="ctrl+a"), Command("type", text="x"), Command("swipe", xy=(1, 2, 3, 4))]:
            self.assertEqual(a._execute(cmd).status, "refused")
        self.assertFalse([c for c in a.executor.input.mock_calls if c[0] != "cursor"])
        self.assertFalse(a.executor.journal)

    def test_pixel_payment_and_named_review(self):
        a = self.a
        a.executor.view = FRAME.copy()
        a._ask = Mock(return_value=False)
        self.assertEqual(a._execute(Command("tap", xy=(40, 30))).status, "refused")
        self.assertEqual(a._execute(Command("click", target=0)).status, "refused")
        a.executor.risk = "支付"
        self.assertEqual(a._execute(Command("tap", xy=(490, 60))).status, "refused")
        self.assertEqual(a._ask.call_count, 3)
        a.executor.input.click.assert_not_called()

    def test_payment_by_keyboard_does_not_bypass_review(self):
        a = self.a
        a.executor.risk = "付款"
        a._ask = Mock(return_value=False)
        self.assertEqual(a._execute(Command("key", text="enter")).status, "refused")
        a.executor.input.combo.assert_not_called()
        a._ask.assert_called_once()
        front = [42]
        a._ask = Mock(side_effect=lambda *_: front.append(99) or True)      # another window comes up while it asks
        with patch("spacedive.executor.user32.GetForegroundWindow", side_effect=lambda: front[-1]):
            self.assertEqual(a.executor._execute_inner(Command("key", text="enter"), ()).status, "stale")
        a.executor.input.combo.assert_not_called()

    def test_interrupt_during_glide(self):
        a = self.a
        a.executor.view = FRAME.copy()

        def stop_now(*args):
            a.stop()
            return True

        a.executor._glide_to = stop_now
        self.assertEqual(a._execute(Command("tap", xy=(140, 20))).status, "stopped")
        a.executor.input.click.assert_not_called()

    def test_stop_during_confirm(self):
        a = self.a
        a.busy = True
        out = []
        job = Thread(target=lambda: out.append(a._ask("支付")), daemon=True)
        job.start()
        wait_for(lambda: a.state == "confirm")
        a.submit("现在屏幕上有什么")
        wait_for(lambda: self.of("answer_end"))
        self.assertEqual((a.state, out), ("confirm", []))         # answered, and no answer to what it had asked
        a.submit("停")
        job.join(0.5)
        self.assertEqual(out, [False])
        self.assertFalse(a.executor.approved)
        a.executor.input.click.assert_not_called()

    def test_new_speech_gates_actions_until_decoded(self):
        a = self.a
        a.busy = True
        a.state = "working"
        a.hearing(True)
        blocked = []
        t = Thread(target=lambda: blocked.append(a.executor._alive()), daemon=True)
        t.start()
        t.join(0.07)
        self.assertTrue(t.is_alive())
        a.submit("先不要点")
        t.join(0.5)
        self.assertEqual(blocked, ["stopped"])
        self.assertFalse(a._speech_gate.is_set())
        self.assertTrue(a.inbox.empty())
        self.assertEqual({c[0] for c in a.executor.input.mock_calls} - {"cursor"}, set())           # (it looks where the mouse is while they speak)

    def test_negative_phrases_dont_become_positive(self):
        a = self.a
        a.state = "working"
        a.busy = True
        for phrase in ["别发", "别操作了", "先不要点", "先停", "停止操作", "不要发送"]:
            a.control.stop.clear()
            a.submit(phrase)
            self.assertTrue(a.control.stop.is_set(), phrase)
            self.assertFalse(a._additions)
        a.control.stop.clear()
        a.submit("别点保存，点取消")
        self.assertTrue(a.control.preempt)
        self.assertIn("别点保存", a._additions[-1].text)

    def test_draft_blocks_send_despite_model_confirm(self):
        a = self.a
        a.executor.view = FRAME.copy()
        a.executor.draft_only = True
        a.executor.approved = True
        a.executor.snap.elements[0].name = "发送"
        a._ask = Mock(return_value=True)
        for cmd in [
            Command("key", text="ctrl+enter"),
            Command("click", target=0),
            Command("tap", xy=(40, 30)),
            Command("confirm", text="发送消息"),
            Command("tap", xy=(530, 70)),
        ]:
            self.assertEqual(a._execute(cmd).status, "refused")
        a._ask.assert_not_called()
        self.assertFalse([c for c in a.executor.input.mock_calls if c[0] != "cursor"])

    def test_switch_discards_stale_answers_without_starting_actions(self):
        a = self.a
        started, release, finished = Event(), Event(), Event()

        def delayed(*args, **kw):
            started.set()
            release.wait(2)
            yield "过期的回答"
            finished.set()

        a.answers.client.live = delayed
        a.submit("左边是什么")
        self.assertTrue(started.wait(1))
        with patch.object(Config, "save") as save:
            a.submit("切换到 Terra")
            save.assert_called_once()
        release.set()
        self.assertTrue(finished.wait(1))
        self.assertFalse(self.of("answer_end"))
        self.assertFalse(a.answers.history)
        self.assertEqual(a.brain.model, "gpt-6.1-terra")
        self.assertEqual(a.answers.client.model, a.brain.model)
        self.assertFalse(a.select_model("not-in-catalog"))
        self.assertEqual(a.brain.model, "gpt-6.1-terra")
        self.assertTrue(a.inbox.empty())

    def test_model_info_does_not_request_codex_or_screenshot(self):
        a = self.a
        a.answers.client.live = Mock(side_effect=AssertionError("no requests"))
        a.submit("你现在用的是什么模型")
        self.assertIn(a.cfg.model_label, self.of("say")[-1]["text"])
        a.answers.client.live.assert_not_called()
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
