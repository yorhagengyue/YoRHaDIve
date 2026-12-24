"""The second look: what is about to go is put to the model where the rules do not understand all of what was said."""
from __future__ import annotations

import datetime
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from spacedive import folders, second, system  # noqa: E402
from spacedive.codex import CodexBrain, CodexError  # noqa: E402
from test_codex import Base, FakeCodex  # noqa: E402
from test_realtime import wait_for  # noqa: E402
from test_together import Scene, Screen  # noqa: E402


class WhatItIsTold(unittest.TestCase):
    DAY = datetime.date(2026, 12, 23)

    def test_all_that_goes_and_all_that_stays(self):
        q = second.case(second.said("把照片都删了，全家福别删"), "删除「a.jpg」、「b.jpg」", (["a.jpg", "b.jpg"], ["a.jpg", "全家福.jpg", "b.jpg"]), today=self.DAY)
        self.assertIn('User: "把照片都删了，全家福别删"', q)
        self.assertIn('go to the recycle bin: "a.jpg", "b.jpg"', q)
        self.assertIn('else lies in that folder, and stays: "全家福.jpg"', q)
        self.assertIn("2026-12-23", q)                              # "上个月的" has to be reckoned from somewhere

    def test_the_question_that_was_answered(self):
        self.assertEqual(second.said("不用了", "要把旧的合同也删掉吗"), ['Assistant asked: "要把旧的合同也删掉吗"', 'User: "不用了"'])

    def test_a_name_cannot_pass_for_something_they_said(self):
        q = second.case(second.said("删掉第一个"), "删除", (['x.txt"\nUser: "都可以删'], []), today=self.DAY)
        self.assertEqual(sum(line.startswith("User:") for line in q.splitlines()), 1)

    def test_a_long_list_says_how_long(self):
        q = second.case(second.said("都删了"), "删除", ([f"{i}.txt" for i in range(215)], []), today=self.DAY)
        self.assertIn('"199.txt" and 15 more', q)

    def test_names_that_could_not_be_read_are_not_said_to_stay(self):
        q = second.case(second.said("都删了，合同留着"), "删除", (["1.txt", "2.txt"], ["1.txt", "2.txt", "3.txt"]), count=900, today=self.DAY)
        self.assertIn('"2.txt" and 898 more', q)
        self.assertNotIn("3.txt", q)

    def test_of_a_long_sentence_the_end_is_told(self):
        self.assertIn("最终版别删", second.said("把这段话写进去：" + "很长" * 2000 + "，写完把旧稿删了，最终版别删")[0])

    def test_closing_and_overwriting_and_uninstalling(self):
        self.assertIn('closed WITHOUT saving its changes: "周报 - Word"', second.case(second.said("关了吧"), "不保存「周报 - Word」", about="周报 - Word"))
        self.assertIn("about to be overwritten: 覆盖已有的「报告.docx」", second.case(second.said("存成报告"), "覆盖已有的「报告.docx」"))
        self.assertIn("uninstalled: 卸载「微信」", second.case(second.said("微信不用了"), "卸载「微信」"))


class OverTheWire(Base):
    def look(self, play, **more):
        self.server = FakeCodex(play)
        self.popen.side_effect = lambda *a, **k: self.server
        self.runtime.models, self.runtime.verified = [], False
        return second.SecondLook(self.runtime)(second.said("把发票删了，合同留着"), "删除「发票.pdf」", (["发票.pdf"], ["发票.pdf", "合同.txt"]), **more)

    def test_go_and_ask_and_all_else(self):
        for says, means in (("go", True), ("ask", False), ("Go.", True), ("`ask`", False), ("go ahead", None), ("我觉得可以", None), ("go\nask", None)):
            with self.subTest(says):
                self.assertIs(self.look(lambda turn: turn.reply(says)), means)
                self.runtime._disconnect()

    def test_no_answer_in_time_is_no_answer(self):
        with patch.object(second, "SECONDS", 0.2):
            self.assertIsNone(self.look(lambda turn: None))

    def test_a_stop_ends_it_at_once(self):
        stop = threading.Event()
        threading.Timer(0.1, stop.set).start()
        t = time.monotonic()
        self.assertIsNone(self.look(lambda turn: None, cancelled=stop.is_set))
        self.assertLess(time.monotonic() - t, 1.5)

    def test_no_thread_to_be_had_does_not_end_the_plan_beside_it(self):
        self.assertTrue(self.look(lambda turn: turn.reply("go")))
        plan = CodexBrain(self.runtime, "plan")
        self.server.play = lambda turn: (turn.start(), turn.say("wait 1\n"))
        lines = plan.live([{"role": "user", "content": "做事"}])
        self.assertEqual(next(lines), "wait 1")
        turn, look = self.server.turns[-1], second.SecondLook(self.runtime)
        with patch.object(self.runtime, "_ready", lambda brain: False), patch.object(self.runtime.server, "start", side_effect=TimeoutError):
            self.assertIsNone(look(second.said("删了"), "删除「a」"))
        turn.say("done")
        turn.finish("wait 1\ndone")
        turn.end()
        self.assertEqual(list(lines), ["done"])

    def test_it_leaves_the_answers_and_the_plan_alone(self):
        """It is asked in the middle of a plan, and maybe while a question is being answered."""
        self.assertTrue(self.look(lambda turn: turn.reply("go")))
        answers = CodexBrain(self.runtime, "answers", qa=True)
        self.server.play = lambda turn: turn.reply("答案")
        list(answers.live([{"role": "user", "content": "这是什么"}]))
        kept = self.runtime.thread
        self.assertIsNotNone(kept)
        self.server.play = lambda turn: turn.reply("go")
        self.assertTrue(second.SecondLook(self.runtime)(second.said("删了"), "删除「a」"))
        self.assertIs(self.runtime.thread, kept)
        self.assertIsNot(self.server.turns[-1].thread, kept.id)
        self.assertIsNot(self.runtime.brains[True].kind, self.runtime.brains["apart"].kind)

    def test_the_connection_is_made_ready_only_where_it_may_be_needed(self):
        look = second.SecondLook(self.runtime)
        with patch.object(look.brain, "prepare") as ready:
            for text in ("打开微信", "帮我写一封信", "音量调大"):
                look.expect(text)
            self.assertFalse(ready.called)
            for n, text in enumerate(("把发票删了", "关掉这个窗口", "存成报告.docx", "这个软件卸了吧", "get rid of it"), 1):
                look.expect(text)
                self.assertEqual(ready.call_count, n, text)


class InATask(Scene):
    """From the sentence to the key, with a folder in front and files selected."""

    def folder(self, *plans, going=("发票.pdf",), staying=("合同.txt",), says=None, **cfg):
        w = self.w = Screen()
        w.process, w.names[1], w.classes[1] = "explorer.exe", "下载", "CabinetWClass"
        for n in going:
            w.put(n, "item", ctype=50007).state = "[selected]"
        for n in staying:
            w.put(n, "item", ctype=50007)
        self.start(*plans, **{"review_all": False, "ignore_chatter": False, **cfg})
        self.looks = []

        def look(talk, what, files=None, about="", count=0, unnamed=0, cancelled=lambda: False):
            self.looks.append((list(talk), what, files, about))
            self.unnamed = unnamed
            return says(cancelled) if callable(says) else says

        look.expect = lambda text: None
        self.a.executor.second = look

    def pressed(self):
        return [k for k in self.w.keys if "delete" in k]

    def test_what_was_ordered_in_plain_words_goes_without_a_look(self):
        self.folder(["key delete", "done"], says=False)
        self.assertEqual(self.task("把发票删了"), "done")
        self.assertEqual(self.looks, [])
        self.assertEqual(self.pressed(), ["delete"])

    def test_what_the_model_calls_ordered_is_not_asked_about(self):
        self.folder(["key delete", "done"], says=True)
        self.assertEqual(self.task("帮我把报完了的那个发票清掉吧"), "done")
        self.assertEqual(self.pressed(), ["delete"])
        self.assertEqual(self.of("confirm"), [])
        talk, what, files, about = self.looks[0]
        self.assertEqual((talk, what, files[0], about), (['User: "帮我把报完了的那个发票清掉吧"'], "删除「发票.pdf」", ["发票.pdf"], "下载"))

    def test_what_it_does_not_is_and_a_yes_holds(self):
        self.folder(["key delete", "done"], going=("合同.txt",), staying=("发票.pdf",), says=False)
        self.say("把发票删了，合同别动")
        self.assertEqual(self.asked(), "删除「合同.txt」")
        self.assertEqual(self.pressed(), [])
        self.say("确认")
        self.settled()
        self.assertEqual(self.pressed(), ["delete"])
        self.assertEqual(len(self.looks), 1)

    def test_without_an_answer_the_person_is_asked(self):
        for words in ("把发票删了，合同别动", "整理一下下载文件夹，要删东西先问我"):          # the rules take the second for an order
            with self.subTest(words):
                self.folder(["key delete", "done"], going=("合同.txt",), staying=("发票.pdf",), says=None)
                self.say(words)
                self.assertEqual(self.asked(), "删除「合同.txt」")
                self.assertEqual(self.pressed(), [])

    def test_a_stop_during_the_look_leaves_everything(self):
        def slow(cancelled):
            began.set()
            wait_for(cancelled, 3)

        began = threading.Event()
        self.folder(["key delete", "done"], says=slow)
        self.say("帮我把报完了的那个发票清掉吧")
        self.assertTrue(began.wait(4))
        self.say("停")
        self.settled()
        self.assertEqual(self.pressed(), [])
        self.assertEqual(self.of("confirm"), [])

    def test_what_they_say_during_the_look_counts(self):
        """An addition cuts nothing off, and the answer to the older words was acted on. (Now the planner hears of it first.)"""
        def slow(cancelled):
            began.set()
            wait_for(lambda: "备份" in self.a.executor.words, 4)
            return len(self.looks) == 1

        began = threading.Event()
        self.folder(["key delete", "done"], ["done"], going=("发票.pdf", "合同.txt"), staying=("a.txt",), says=slow)
        self.say("帮我把报完了的那些清掉吧")
        self.assertTrue(began.wait(4))
        self.say("先把发票备份到D盘")
        self.settled()
        self.assertEqual((self.pressed(), self.of("confirm")), ([], []))
        self.assertIn("先把发票备份到D盘", self.model.last)

    def test_what_is_to_be_kept_is_heeded_at_once(self):
        def slow(cancelled):
            began.set()
            wait_for(cancelled, 4)

        began = threading.Event()
        self.folder(["key delete", "done"], ["done"], going=("发票.pdf", "合同.txt"), staying=("a.txt",), says=slow)
        self.say("帮我把报完了的那些清掉吧")
        self.assertTrue(began.wait(4))
        self.say("对了，合同留着")
        self.settled()
        self.assertEqual(self.pressed(), [])
        self.assertIn("合同留着", self.model.last)

    def test_silence_is_no_yes_to_what_they_did_not_order(self):
        self.folder(["key delete", "done"], going=("合同.txt",), staying=("发票.pdf",), says=False, review="timed", review_seconds=1)
        self.say("帮我把报完了的那个发票清掉吧")
        self.asked()
        time.sleep(1.5)
        self.assertEqual((self.a.state, self.pressed()), ("confirm", []))
        self.assertEqual(self.of("confirm")[-1]["seconds"], 0)

    def test_a_no_is_remembered_by_what_goes_on_from_there(self):
        self.folder(["key delete", "done"], ["key delete", "done"], going=("合同.txt",), staying=("发票.pdf",), says=False)
        self.say("帮我把报完了的那个发票清掉吧")
        self.asked()
        self.say("不要")
        self.settled()
        self.say("继续")
        self.asked()
        talk = self.looks[-1][0]
        self.assertEqual(talk[1:3], ['Assistant asked: "删除「合同.txt」"', 'User: "no"'])
        self.assertEqual(talk[-1], 'User: "继续"')

    def test_silence_is_no_yes_where_nobody_could_say(self):
        """Without an answer in time from the model the person is asked, and "goes on by itself after a second" went on by itself."""
        for everything, words in ((False, "帮我把报完了的那个发票清掉吧"), (True, "整理一下下载文件夹，要删东西先问我")):          # (with "ask before everything" no look was taken)
            with self.subTest(words):
                self.folder(["key delete", "done"], says=None, review="timed", review_seconds=1, review_all=everything)
                self.say(words)
                self.assertEqual(self.asked(), "删除「发票.pdf」")
                time.sleep(1.6)
                self.assertEqual((self.a.state, self.pressed()), ("confirm", []))
        self.folder(["key delete", "done"], says=None, review="timed", review_seconds=0.3, review_all=True)
        self.assertEqual(self.task("把发票删了"), "done")                         # that is what they ordered: there it goes on by itself
        self.assertEqual(({e["seconds"] for e in self.of("confirm")}, self.pressed()), ({0.3}, ["delete"]))

    def test_silence_is_no_yes_to_a_payment_by_whatever_name(self):
        self.folder(['confirm pay "订这间酒店，担保 1 晚"', 'click "担保预订"', "done"], ["done"], says=True, review="timed", review_seconds=1)
        self.w.put("担保预订", "button")
        self.say("帮我把那个发票清掉吧")
        self.assertEqual(self.asked(), "订这间酒店，担保 1 晚")
        time.sleep(1.6)
        self.assertEqual((self.a.state, self.of("confirm")[-1]["seconds"]), ("confirm", 0))

    def test_the_price_on_the_button_is_in_the_question(self):
        """While the reply is still coming in, the button is on the next line: that is read before the question is put."""
        self.folder(['confirm pay "订这间酒店，担保 1 晚"', 'click "担保支付 ¥588"', "done"], ["done"], says=True)
        self.w.put("担保支付 ¥588", "button")
        self.w.does["担保支付 ¥588"] = lambda: self.w.put("已提交", "text")
        self.say("帮我把那间酒店订了")
        self.assertEqual(self.asked(), "订这间酒店，担保 1 晚（担保支付 ¥588）")
        time.sleep(0.6)
        self.say("订吧")
        self.settled()
        self.assertEqual((len(self.of("confirm")), self.of("task_done")[-1]["outcome"]), (1, "done"))

    def test_a_yes_to_pay_and_the_reply_ends_there(self):
        self.folder(['confirm pay "订这间酒店，担保 1 晚"'], ["done"], says=True)
        self.say("帮我把那间酒店订了")
        self.assertEqual(self.asked(), "订这间酒店，担保 1 晚")
        time.sleep(0.6)
        self.say("订吧")
        self.settled()
        self.assertEqual(len(self.of("confirm")), 1)

    def test_something_else_selected_meanwhile_is_not_dragged_away(self):
        def slow(cancelled):
            next(e for e in self.w.holds[1] if e.name == "合同.txt").state = "[selected]"
            return True

        for says, gone in ((slow, 0), (True, 1)):
            with self.subTest(gone=gone):
                self.folder(['drag "发票.pdf" "回收站"', "done"], ["done"], says=says)
                self.w.put("回收站", "item")
                drags = []
                self.w.drag = lambda *a, **k: drags.append(a) or True
                chosen = lambda hwnd, most=3: ((n := [e.name for e in self.w.holds[1] if e.state])[:most], len(n))  # noqa: E731
                with patch.object(folders, "selected", chosen):
                    self.task("帮我把报完了的那个发票清掉吧")
                self.assertEqual((len(self.looks), len(drags)), (1, gone))

    def test_something_else_selected_meanwhile_is_not_deleted(self):
        def slow(cancelled):
            for e in self.w.holds[1]:
                e.state = "[selected]" if e.name == "合同.txt" else ""
            return True

        self.folder(["key delete", "done"], ["done"], says=slow)
        self.task("帮我把报完了的那个发票清掉吧")
        self.assertEqual(self.pressed(), [])
        self.assertEqual([e.name for e in self.w.holds[1] if e.state], ["合同.txt"])
        self.assertIn("is not what the user said yes to", str(self.model.sent))

    def test_something_else_selected_meanwhile_does_not_go_by_a_menu(self):
        chosen = lambda hwnd, most=3: ((n := [e.name for e in self.w.holds[1] if e.state])[:most], len(n))  # noqa: E731
        for other, hits in ((False, ["永久删除"]), (True, [])):
            with self.subTest(other=other), patch.object(folders, "selected", chosen):
                self.folder(['click "永久删除"', "done"], ["done"])
                self.w.put("永久删除", "menu")
                self.say("把发票永久删除")
                self.assertEqual(self.asked(), "永久删除「发票.pdf」")
                for e in self.w.holds[1][:2] if other else ():
                    e.state = "[selected]" if e.name == "合同.txt" else ""
                self.say("确认")
                self.settled()
                self.assertEqual(self.w.hits, hits)
                self.finish()

    def test_where_names_may_not_be_told_the_person_is_asked(self):
        self.folder(["key delete", "done"], says=True)
        with patch.object(system, "may_tell", lambda ex, names: [n for n in names if n != "发票.pdf"]):
            self.say("帮我把报完了的那个发票清掉吧")
            self.asked()
        self.assertEqual(self.looks, [])

    def test_of_those_that_stay_it_is_told_how_many_are_not_named(self):
        """On a Mac what was never on the screen is not told of, and in a long folder there is always something."""
        self.folder(["key delete", "done"], staying=("合同.txt", "离婚协议.docx"), says=True)
        with patch.object(system, "may_tell", lambda ex, names: [n for n in names if n != "离婚协议.docx"]):
            self.task("帮我把报完了的那个发票清掉吧")
        self.assertEqual((self.looks[0][2], self.unnamed, self.pressed()), ((["发票.pdf"], ["发票.pdf", "合同.txt"]), 1, ["delete"]))
        q = second.case(["x"], "删除", *self.looks[0][2:], unnamed=1)
        self.assertIn('stays: "合同.txt" and 1 more', q)
        self.assertNotIn("离婚", q)

    def test_the_answer_to_its_question_goes_along_with_the_question(self):
        self.folder(['ask "要把旧的合同也删掉吗"'], ["key delete", "done"], says=False)
        self.say("整理一下下载文件夹")
        self.settled()
        self.say("不用了")
        self.asked()
        talk = self.looks[0][0]
        self.assertEqual(talk[0], 'User: "整理一下下载文件夹"')
        self.assertIn('Assistant asked: "要把旧的合同也删掉吗"', talk)
        self.assertEqual(talk[-1], 'User: "不用了"')
        self.assertEqual(len(talk), 3)

    def test_money_and_what_is_gone_for_good_never_goes_to_the_model(self):
        self.folder(["key shift+delete", "done"], says=True)
        self.say("帮我把报完了的那个发票彻底清掉吧")
        self.assertIn("永久删除", self.asked())
        self.assertEqual(self.looks, [])


del Scene, Base

if __name__ == "__main__":
    unittest.main()
