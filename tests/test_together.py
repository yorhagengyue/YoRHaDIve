"""Both halves at once: what somebody says goes in where the recogniser puts it, and what comes out are clicks and
keys on a pretend desktop. The agent, its routing, the shortcuts, the launcher's matching of names and the executor
are the real ones; the model writes what the test gives it.

    python tests/test_together.py        offline: no model, no microphone, no input, no window
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_conversation import Model  # noqa: E402
from test_executor import EDIT, Desk, World, pretend  # noqa: E402
from test_realtime import FRAME, PROFILE, output, wait_for  # noqa: E402
from spacedive import actions, agent, executor, limits, perception as P, person, system  # noqa: E402
from spacedive.agent import Agent  # noqa: E402
from spacedive.commands import Command, parse  # noqa: E402
from spacedive.config import Config  # noqa: E402
from spacedive.listen import wire  # noqa: E402


class NoWindows:
    """In place of user32 behind the real mouse and keyboard: nothing in here may ever get that far."""

    def __getattr__(self, name):
        raise AssertionError(f"user32.{name}: the real desktop would have been touched")


class Screen(World):
    """The World, and what the agent itself asks Perception for. Typing arrives in pieces, as Input.text sends it."""
    a_piece_takes = 0.0
    let_go = ""                                  # the thread that closed it
    below_the_fold = lambda self, h: []
    screenshot = lambda self, *a, **k: None
    target_window = lambda self: self.fg
    prewarm = lambda self, h: None
    foreground = lambda self: P.Snapshot(self.fg, self.title(self.fg), self.program(self.fg), (0, 0, 9, 9), [], 0.0)

    def close(self, hwnd=None, front=1):
        if hwnd is None:                         # Perception's own
            self.let_go = threading.current_thread().name
        else:
            super().close(hwnd, front)

    def text(self, s, stop=None):
        self.cut, n = "", 0
        self.events.poke()
        for i in range(0, len(s), self.chunk):
            if stop is not None and stop():
                self.cut = "stopped"
                break
            n += len(s[i:i + self.chunk])
            self.typed.append((self.fg, s[i:i + self.chunk]))
            if self.kb is not None and not self.swallow:
                self.st(self.kb).value = (self.st(self.kb).value or "") + s[i:i + self.chunk]
            time.sleep(self.a_piece_takes)
        self.on.get("text", lambda: None)()
        return n

    wrote = property(lambda self: "".join(s for _, s in self.typed))


class Scene(unittest.TestCase):
    """The app from the recogniser's events to the keyboard."""
    typed = False                                # are the sentences typed into the bar, or heard

    def start(self, *plans, apps=None, **cfg):
        """`plans` are the model's replies in turn. `apps`: name in the start menu -> its program."""
        self.w = w = getattr(self, "w", None) or Screen()
        self.ev: list[dict] = []
        pretend(self, w)
        apps = {"记事本": "notepad.exe", "计算器": "calculatorapp.exe", "微信": "weixin.exe"} if apps is None else apps
        for hook in (patch.object(actions, "user32", NoWindows()), patch.object(os, "startfile", NoWindows(), create=True),
                     patch.object(subprocess, "Popen", side_effect=AssertionError("a program would have been started")),
                     patch.object(P, "Perception", lambda: w), patch.object(agent, "Input", lambda: w), patch.object(Config, "save", lambda self: None),
                     patch.object(system, "at_work", lambda on: None),
                     patch.multiple(actions.person, last=0.0, pressed={}, works=True)):       # (who works at this machine is not in it)
            hook.start()
            self.addCleanup(hook.stop)
        self.a = a = Agent(Config(**{**PROFILE, "review": "ask", "review_all": True, "ignore_chatter": True, "scene_seconds": 0, "action_speed": "fast", **cfg}), self.told)
        a.hand = Mock(take=lambda: True)               # (several of them at once here, and maybe a real one at work beside them)
        # there is no model here that could say whether it was ordered: what the rules make of it (see test_second for the rest)
        a.executor.second = Mock(side_effect=lambda talk, what, files=None, *more, **kw: not limits.weighty(what, a.executor.words, a.executor.yeses, files))
        L = a.executor.launcher
        L.apps, L.load = [{"name": n, "id": n} for n in apps], lambda force=False: None

        def launch(name):
            if name in apps:
                w.open(max(w.names) + 1, name, ("正文", "edit"), process=apps[name])
                w.kb = w.holds[w.fg][0]
            return name in apps

        L.launch = launch
        a.refresh_models = lambda notify=False: None
        self.model = Model(a.brain, *plans)
        a.answers.client.live = output("答案")
        a.answers.scenes.grab = lambda edge: FRAME.copy()
        self.hear = wire(a)
        self.addCleanup(self.finish)
        a.start()
        wait_for(lambda: self.of("ready"))
        a.executor._task_started -= 10
        return a

    def told(self, ev):
        """What the app shows and writes down."""
        self.ev.append(ev)

    def finish(self):
        self.a.quit()
        self.a.join(2)
        self.assertFalse(self.a.is_alive())
        self.assertEqual(self.of("error"), [])

    def of(self, kind):
        return [e for e in list(self.ev) if e["type"] == kind]

    def said(self):
        return [e["text"] for e in self.of("say")]

    def heard_as(self):
        return [e["text"].removeprefix("heard as ").split(" ")[0].rstrip(":") for e in self.of("log") if e["text"].startswith("heard as")]

    def say(self, text, **more):
        if self.typed:
            self.a.submit(text, "typed")
            return
        self.hear({"type": "speech_start"})
        self.hear({"type": "final", "text": text, "audio_s": 0.02, "voice_s": 0.5, "endpoint_ms": 0, **more})

    def settled(self, timeout=8.0):
        wait_for(self.a.idle, timeout)

    def task(self, text, **more):
        n = len(self.of("task_done"))
        self.say(text, **more)
        self.settled()
        done = self.of("task_done")[n:]
        return done[-1]["outcome"] if done else None

    def asked(self, timeout=3.0):
        """What it asks before going on."""
        wait_for(lambda: self.a.state == "confirm", timeout)
        self.a._confirming.at -= 2                             # it has been on the screen long enough to be read
        return self.of("confirm")[-1]["text"]


class FitsTogether(Scene):
    """The two halves were written apart. These are the places where one relies on the other."""

    def test_from_a_sentence_to_a_file_on_the_way(self):
        w = self.w = Screen()
        w.put("文件")
        w.does["文件"] = lambda: w.menu(5, "另存为")
        w.does["另存为"] = lambda: (w.close(5), w.open(2, "另存为", ("文件名", "edit"), "保存", "取消"))
        w.does["保存"] = lambda: (w.close(2), w.names.__setitem__(1, "清单.txt"), w.events.note(0x800C, {1}, ("title",)))
        self.start(['click "文件" #0', 'click menu "另存为"', 'click edit "文件名"', 'type "清单"', 'click "保存" in "另存为"',
                    'expect window "清单"', "done"])
        self.assertEqual(self.task("把这个另存成清单"), "done")
        self.assertEqual((w.hits, w.wrote, w.fg), (["文件", "另存为", "文件名", "保存"], "清单", 1))
        self.assertEqual(len(self.model.sent), 1)

    def test_a_program_is_opened_and_written_into_without_the_model(self):
        self.start()
        self.assertEqual(self.task("打开记事本，然后写上今天很好"), "done")
        self.assertEqual((self.w.title(self.w.fg), self.w.wrote, self.model.sent), ("记事本", "今天很好", []))

    def test_misheard_english_is_put_right_before_it_is_written(self):
        """What it was read as is shown and never run; what was typed by hand is nobody's mishearing."""
        self.start(['heard "打开记事本，写上明天的agenda发我"', 'type "明天的agenda发我"', "done"])
        self.assertEqual(self.task("写上明天的a genda发我"), "done")
        self.assertEqual(self.w.wrote, "明天的agenda发我")
        self.assertEqual([e["text"] for e in self.of("heard") if e["source"] == "put right"], ["打开记事本，写上明天的agenda发我"])
        self.assertIn("recogniser", str(self.model.sent[0]))

    def test_what_was_said_before_helps_to_guess_the_word(self):
        self.start(["done"], ["done"], ["done"])
        self.task("把羽毛球那个表格整理一下")
        self.task("写上Benton其实可以")
        self.assertIn("羽毛球", str(self.model.sent[-1]))
        self.a._told_us[0] = (self.a._told_us[0][0] - 700, self.a._told_us[0][1])
        self.task("写上Benton也行")
        self.assertNotIn("(They said shortly before, only to guess the words by, nothing of it is to be done now: 把羽毛球", str(self.model.sent[-1]))

    def test_an_order_with_english_in_it_costs_no_second_thought(self):
        self.start(["done"])
        self.task("把Word里的标题加粗")
        self.assertNotIn("recogniser", str(self.model.sent[0]))
        self.assertNotIn("effort", self.model.sent[0][0])

    def test_what_was_heard_right_is_not_shown_again(self):
        self.start(['heard "写上明天的 agenda 发我。"', 'type "明天的agenda发我"', "done"])
        self.assertEqual(self.task("写上明天的agenda发我"), "done")
        self.assertEqual([e for e in self.of("heard") if e["source"] == "put right"], [])

    def test_mixed_words_typed_by_hand_are_written_at_once(self):
        self.typed = True
        self.start()
        self.assertEqual(self.task("打开记事本，然后写上明天的a genda发我"), "done")
        self.assertEqual((self.w.wrote, self.model.sent), ("明天的a genda发我", []))

    def test_wait_and_go_on_within_the_same_moment(self):
        """"Go on" that comes just when the executor sets about waiting used to be lost, and the task stood still for good."""
        w = self.w = Screen()
        w.put("名字", "edit")
        self.start(['click "名字" #0', 0.1, 'type "甲"', "done"])
        c, was, done = self.a.control, self.a.control.hold.is_set, []

        def is_set():
            got = was()
            if got and threading.current_thread() is self.a and not done:
                done.append(1)                                 # exactly here: it has seen the wait, and does not wait yet
                t = threading.Thread(target=self.a.resume)
                t.start()
                t.join(0.2)
            return got

        c.hold.is_set = is_set
        self.say("把名字填上")
        wait_for(lambda: w.hits)
        self.say("等一下")
        self.settled(3)
        self.assertEqual((w.wrote, len(done)), ("甲", 1))

    def test_wait_said_twice_takes_one_go_on(self):
        w = self.w = Screen()
        w.put("名字", "edit")
        self.start(['click "名字" #0', 0.1, 'type "甲"', "done"])
        self.say("把名字填上")
        wait_for(lambda: w.hits)
        self.say("等一下")
        wait_for(lambda: self.a.control.in_pause)
        self.say("等一下")
        self.say("继续")
        self.settled(3)
        self.assertEqual(w.wrote, "甲")

    def test_perception_is_let_go_of_on_its_own_thread(self):
        self.start()
        self.a.quit()
        self.a.join(2)
        self.assertEqual(self.w.let_go, "agent")

    def test_a_shortcut_that_ends_in_a_question_is_not_done(self):
        w = self.w = Screen()
        w.open(2, "无标题 - 记事本", process="notepad.exe")
        w.on["alt+f4"] = lambda: w.open(3, "记事本", "保存", "不保存", "取消", process="notepad.exe")
        self.start(['ask "要保存吗？"'])
        self.assertEqual(self.task("关闭记事本"), "ask")
        self.assertEqual(self.said(), ["要保存吗？"])
        self.assertIn('a window came up that you had not reckoned with: "记事本"', self.model.last)
        self.assertIn("key alt+f4", self.model.last)

    def test_a_window_without_a_name_and_with_nothing_in_it_holds_nothing_up(self):
        for inside, rounds in ((), 0), (("继续",), 1):
            with self.subTest(inside=inside):
                w = self.w = Screen()
                w.open(2, "设置", "关闭向导", process="setup.exe")
                w.does["关闭向导"] = lambda w=w, inside=inside: w.open(3, "", *inside, process="setup.exe")
                self.start(['click "关闭向导"', "done"], ["done"])
                self.assertEqual(self.task("把向导关了"), "done")
                self.assertEqual(sum("reckoned" in str(s) for s in self.model.sent), rounds, self.model.sent)

    def test_what_a_shortcut_was_for_is_no_surprise(self):
        w = self.w = Screen()
        w.put("设置")
        w.does["设置"] = lambda: w.open(2, "设置")
        w.on["win+d"] = lambda: w.open(9, "Program Manager", cls="Progman")
        w.on["win+shift+s"] = lambda: w.open(8, "截图工具")
        self.start()
        for text in ("点击设置", "显示桌面", "截图"):
            self.assertEqual(self.task(text), "done", text)
        self.assertEqual(self.model.sent, [])


class WhatTheModelIsTold(Scene):
    """What was done, what was not, and what nobody can say."""

    def test_what_was_sent_is_never_said_to_be_undone(self):
        """A click with nothing to show for it was reported as "nothing was carried out", and so it was clicked twice."""
        w = self.w = Screen()
        w.put("交卷")
        self.start(['click "交卷" #0', "key ctrl+s", "done"], ["done"])
        self.a.executor.control.ask = lambda *a: True
        self.task("帮我把卷子交了再保存")
        self.assertEqual((w.hits, w.keys), (["交卷"], []))
        before, last = self.model.sent[1][-2]["content"], self.model.last
        self.assertEqual(before, 'click "交卷" #0')
        self.assertTrue(last.startswith('Command 1 was carried out, but nothing shows that it worked: click "交卷" #0: '), last)

    def test_the_same_for_a_shortcut_of_the_apps_own_and_by_name(self):
        w = self.w = Screen()
        w.put("开始")
        self.start(["done"])
        self.task("点击开始")
        self.assertEqual(w.hits, ["开始"])
        self.assertIn('Command 1 was carried out, but nothing shows that it worked: click "开始" #0', self.model.last)

    def test_a_paste_that_showed_nothing_is_not_done_yet(self):
        w = self.w = Screen()
        w.put("正文", "edit")
        self.start(["key ctrl+v", "key ctrl+s", "done"], ["done"], ["key ctrl+b", "key ctrl+s", "done"], ["key ctrl+s", "look"], ["done"])
        self.assertEqual(self.task("把剪贴板里的内容贴进来然后存一下"), "done")
        self.assertEqual(len(self.model.sent), 2)
        self.assertIn("ctrl+v was pressed, but nothing on screen changed", self.model.last)
        self.task("把这几个字加粗存一下")                        # what needs no check costs no round
        self.assertEqual(len(self.model.sent), 3)
        self.task("把这个存一下再看看")                          # but when there is one anyway, it is told
        self.assertIn("`key ctrl+s`: ctrl+s was pressed, but nothing on screen changed", self.model.last)

    def test_a_paste_by_the_app_itself_says_so(self):
        w = self.w = Screen()
        w.put("正文", "edit")
        self.start()
        self.assertEqual(self.task("粘贴"), "done")
        self.assertEqual((self.said(), self.model.sent), (["粘贴了，但画面上看不出变化"], []))

    def test_what_was_done_before_it_asked(self):
        for ask, answer in (('say "负责人是刘洋吗？"', "对，是刘洋"), ('ask "负责人是刘洋吗？"', "就在现在打开的这个窗口里，按我刚才说的做")):
            with self.subTest(ask):
                w = self.w = Screen()
                w.process = "excel.exe"
                w.kb = w.put("A1", "edit")
                self.start(['type "合同"', ask, "done"], ["done"])
                self.task("在最下面再加一行合同，留洋")
                self.task(answer)
                self.doCleanups()
                self.assertIn('type "合同"', self.model.last)

    def test_an_old_copy_is_no_sign_of_a_new_one(self):
        w, self.typed = Screen(), True
        self.w = w
        w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
        report, _ = w.put("报告.docx", "item"), w.put("报告 - 副本.docx", "item")
        w.does["报告.docx"] = lambda: (setattr(w, "kb", report), w.events.note(0x8006, {1}, ("selection",)))
        self.start(["done"])                                   # Ctrl+V does nothing: the disk is full, and the message takes its time
        self.task("把报告复制一份")
        self.assertIn("ctrl+v", w.keys)
        self.assertTrue(self.model.sent or self.said(), "done, and nobody was told that there is no new copy")

    def test_a_wait_that_comes_with_the_last_command(self):
        """Seen live: "wait" fell into the making of the folders, which was all there was to do. "Go on" two seconds later cost two calls of the model."""
        w = self.w = Screen()
        w.process, w.names[1], w.on_disk, at = "winword.exe", "周报 - Word", False, threading.Event()
        w.kb = w.put("正文", "edit", value="你好")
        w.on["ctrl+s"] = lambda: (at.set(), time.sleep(0.4), setattr(w, "on_disk", True), w.names.update({1: "周报 - Saved to this PC - Word"}))
        self.start(["done"])
        self.say("保存")
        self.assertTrue(at.wait(5))
        self.say("等一下")
        wait_for(lambda: self.said())
        self.settled()
        self.assertEqual((self.said(), len(self.model.sent)), (["已经做完了"], 0))
        self.say("继续")
        self.settled()
        self.assertEqual((self.said(), len(self.model.sent)), (["已经做完了"] * 2, 0))

    def test_saving_a_document_without_a_name_is_not_done_before_the_question(self):
        """Word takes a second to ask where to put it."""
        w = self.w = Screen()
        w.process, w.names[1] = "winword.exe", "文档1 - Word"
        w.kb = w.put("正文", "edit", value="你好")
        w.on["ctrl+s"] = lambda: later(self, 0.9, lambda: w.open(5, "保存此文件", ("文件名", "edit"), "保存", "取消"))
        self.start(["done"])
        self.task("保存")
        self.assertTrue(self.model.sent or self.said(), "done, and nobody was told that it has not been saved")

    def test_a_document_that_is_called_almost_like_that_has_a_name(self):
        """It was waited for four seconds, and then the model was told that the document still had no name."""
        w = self.w = Screen()
        w.process, w.names[1] = "winword.exe", "Book 2 Notes.docx - Word"
        w.kb = w.put("正文", "edit", value="你好")
        self.start(["done"])
        t = time.monotonic()
        self.task("保存")
        self.assertEqual((w.keys, self.model.sent), (["ctrl+s"], []))
        self.assertLess(time.monotonic() - t, 2.0)

    def test_an_editor_that_keeps_its_text_to_itself_is_shown_at_once(self):
        """Seen live, every time: VS Code says that its editor cannot be read, the model asked for the picture first, and that took 2 s;
        and once more when the reminder that had come up over it was gone."""
        shot = {"w": 100, "h": 100, "b64": "x", "mime": "image/jpeg", "left": 0, "top": 0, "win_w": 100, "win_h": 100}
        for name, pictured in (("The editor is not accessible at this time. To enable screen reader optimized mode, use Shift+Alt+F1", True),
                               ("现在无法访问编辑器。按 Alt+F1 获取选项。", True), ("正文", False)):
            with self.subTest(name):
                self.w = Screen()
                self.w.open(3, "a.py - Visual Studio Code", (name, "edit"), *"文件 编辑 选择 查看 转到".split())
                self.w.screenshot = lambda *a, **k: dict(shot)
                self.start(["look"], ["done"])
                self.task("把第二行的数字改对")
                first, second = (m[-1] for m in self.model.sent)
                self.assertEqual((bool(first.get("images")), bool(second.get("images"))), (pictured, pictured))
                self.doCleanups()



    def test_they_scroll_while_it_thinks_and_it_looks_again(self):
        """The chats were two rows further by then, and what was meant for 张三 went to 王经理."""
        for over, late, hits in ((1, 0, []), (1, 0.1, []), (7, 0, ["张三"])):       # (the page may be on its way yet, and over another window it is nothing to us)
            with self.subTest(over, late=late):
                w = self.w = Screen()
                w.put("张三")
                rect = left, top, right, bottom = w.st(w.holds[1][0]).rect
                looks = ["x"]
                w.screenshot = lambda *a, **k: {"w": 100, "h": 100, "b64": looks[-1], "mime": "image/jpeg", "left": left, "top": top,      # noqa: B023
                                                "win_w": 100, "win_h": 100}

                def there():
                    looks.append("y")                          # noqa: B023
                    w.st(w.holds[1][0]).rect = left, top + 300, right, bottom + 300      # noqa: B023
                    w.put("王经理", rect=rect)                 # noqa: B023

                def scroll():
                    actions.person.turned[over] = time.monotonic() + 0.02          # noqa: B023
                    if over == 1:                              # noqa: B023
                        threading.Timer(late, there).start() if late else there()      # noqa: B023
                with patch.object(actions.person, "turned", {}):
                    self.start([scroll, "tap 50 10", "done"], ["done"], vision="always")
                    self.task("给第一个人发消息")
                self.assertEqual((w.hits, len(self.model.sent)), (hits, 2))
                self.finish()

    def test_they_scroll_elsewhere_in_that_window_and_it_goes_on(self):
        """They read on in the messages while it was to press something above them: each reply was refused for that, and after three it gave up. Where
        all of it does move no reply is a repeat, however often."""
        import base64
        import io

        from PIL import Image
        for all_of_it, plan, hits, asked in ((False, ["tap 50 10"] * 3, ["查看"], 1), (True, ["tap 50 10"] * 6, ["查看"], 5)):
            with self.subTest(all_of_it):
                w = self.w = Screen()
                w.put("查看")
                w.does["查看"] = lambda: w.events.note(0x8000, {1}, ("x",))      # noqa: B023
                left, top = w.st(w.holds[1][0]).rect[:2]
                w.window_at = lambda x, y: 1
                pictures = []

                def screenshot(*a, **k):
                    pictures.append(1)                         # noqa: B023
                    img = Image.new("L", (100, 100), 255)
                    img.paste(40 * min(len(pictures), 9) % 200, (0, 0 if all_of_it else 50, 80, 100))      # noqa: B023 - (it is at its end then)
                    img.save(buf := io.BytesIO(), "JPEG", quality=88)
                    return {"w": 100, "h": 100, "b64": base64.b64encode(buf.getvalue()).decode(), "mime": "image/jpeg", "left": left, "top": top,
                            "win_w": 100, "win_h": 100}        # noqa: B023
                w.screenshot = screenshot
                over = threading.Event()

                def wheel():
                    while not over.wait(0.05):                 # noqa: B023
                        actions.person.turned[1] = time.monotonic()
                with patch.object(actions.person, "turned", {}):
                    threading.Thread(target=wheel, daemon=True).start()
                    self.addCleanup(over.set)
                    self.start(*[[0.15, line, "done"] for line in plan], vision="always")
                    self.task("给第一个人发消息")
                    over.set()
                self.assertEqual((w.hits, len(self.model.sent), self.said()), (hits, asked, []))
                self.finish()


P_text = lambda text, rect: SimpleNamespace(text=text, rect=rect)      # noqa: E731 - a line the text recogniser has read


def later(case, secs, do):
    """Something happens by itself, a little later."""
    t = threading.Timer(secs, do)
    t.start()
    case.addCleanup(t.cancel)


class TheRightOne(Desk):
    """Each of these acted on the wrong thing: another row, another window, another program."""

    def board(self):
        """Two tasks with the same button each, as a page lists them: number 1 is that of 甲, number 3 that of 乙."""
        w = self.w
        w.put("任务甲", "text", rect=(100, 100, 300, 140))
        one = w.put("完成", rect=(400, 100, 480, 140))
        w.put("任务乙", "text", rect=(100, 200, 300, 240))
        return one, w.put("完成", rect=(400, 200, 480, 240))

    def pressed_at(self):
        return [x[3] for x in self.w.log if isinstance(x, tuple) and x[0] == "left"]

    def test_the_button_of_a_row_that_is_gone_is_not_that_of_the_next_row(self):
        one, two = self.board()
        self.ex.look()
        self.w.gone(two)
        out = self.ex.run(parse('click "完成" #3'))
        self.assertEqual((out.status, self.pressed_at()), ("stale", []))
        self.assertIn('The "完成" that was meant is gone', out.note)

    def test_a_page_that_was_drawn_again_is_told_by_what_stands_on_the_row(self):
        for name, y, status in (("任务乙", 340, "unproved"), ("任务甲", None, "stale")):
            self.w.log.clear()
            self.w.holds[1].clear()
            old = self.board()
            self.ex.new_batch()
            self.ex.look()
            for e in list(self.w.holds[1]):
                self.w.gone(e)
            self.w.put(name, "text", rect=(100, 320, 300, 360))
            self.w.put("完成", rect=(400, 320, 480, 360))
            self.assertEqual(self.ex.run(parse('click "完成" #3')).status, status, name)
            self.assertEqual(self.pressed_at(), [y] if y else [], name)
            self.assertEqual(len(old), 2)

    def test_save_waits_for_the_window_that_save_as_opens(self):
        w = self.w
        for i, takes in enumerate((0.1, 0.6, 1.2)):
            w.holds[1].clear()
            w.put("文件")
            w.put("保存")
            hit = []
            w.does["文件"] = lambda: w.menu(50 + i, "另存为")
            w.does["另存为"] = lambda: (w.close(50 + i), later(self, takes, lambda: w.open(20 + i, "另存为", "保存", "取消")))
            w.does["保存"] = lambda: (hit.append(w.title(w.fg)), w.close(w.fg) if w.fg != 1 else None)
            self.do('click "文件" #0', 'click menu "另存为"', 'click "保存"')
            self.assertEqual(hit, ["另存为"], takes)

    def test_when_no_window_comes_the_old_button_is_still_not_it(self):
        w = self.w
        w.put("文件")
        w.put("保存")
        w.does["文件"] = lambda: w.menu(5, "另存为")
        w.does["另存为"] = lambda: w.close(5)
        w.does["保存"] = lambda: self.fail("the document itself would have been overwritten")
        t = time.monotonic()
        out = self.do('click "文件" #0', 'click menu "另存为"', 'click "保存"')
        self.assertEqual(out.status, "stale")
        self.assertIn('"另存为" was pressed, but no window came up', out.note)
        self.assertLess(time.monotonic() - t, 3.5)
        self.assertEqual(self.ex.run(parse('click "文件" #0')).effect.sent, True)     # and that is over with the next thing it does

    def test_a_planned_click_answers_no_window_of_another_program(self):
        w = self.w
        w.put("页面设置")
        for program, status in (("updater.exe", "stale"), ("app.exe", "ok")):
            w.does["页面设置"] = lambda: w.open(3, "现在重新启动电脑？", "确定", process=program)
            w.does["确定"] = lambda: w.close(3)
            w.log.clear()
            out = self.do('click "页面设置" #0', 'click "确定"')
            self.assertEqual((out.status, "确定" in w.hits), (status, status == "ok"), program)
            w.close(3) if 3 in w.names else None

    def test_another_program_that_the_click_was_bound_to_bring_up(self):
        """A file opens in its own program, a setting in a window that Windows shows for it, a link in the browser."""
        w = self.w
        for ours, its, title, zone in (("explorer.exe", "winword.exe", "合同", ""), ("control.exe", "rundll32.exe", "合同", ""),
                                       ("outlook.exe", "chrome.exe", "合同", ""), ("app.exe", "printdialog.exe", "那个", ""),
                                       ("app.exe", "weixin.exe", "合同", "taskbar"), ("app.exe", "weixin.exe", "合同", "stale")):
            w.process = ours
            w.holds[1].clear()
            w.put("那个").zone = zone.replace("stale", "")
            w.does["那个"] = lambda: w.open(3, title, "好", process=its)
            w.does["好"] = lambda: w.close(3)
            self.assertEqual(self.do('click "那个" #0', 'click "好"').status, "stale" if zone == "stale" else "ok", its)
            w.close(3) if 3 in w.names else None

    def test_a_chat_that_comes_up_over_a_folder_was_not_opened_by_any_key(self):
        """Enter on a file opens it. A new folder, or the end of a name, opens nothing: what comes up then came by itself."""
        w = self.w
        w.names[1], w.classes[1], w.process = "资料", "CabinetWClass", "explorer.exe"
        name = w.put("新建文件夹", "edit")
        come = lambda: w.open(3, "小李", "发送图片", process="weixin.exe")                 # noqa: E731
        w.does["发送图片"] = lambda: w.close(3)
        for lines, key, status in ((["key ctrl+shift+n"], "ctrl+shift+n", "stale"), (["key enter"], "enter", "ok"),
                                   (["key f2", "key enter"], "enter", "stale"), (["key f2", r'type "素材\n"'], "text", "stale")):
            w.kb, w.on = name if "key f2" in lines else None, {key: come}
            w.on["f2"] = lambda: w.events.note(0x8005, {1}, ("box",))
            out = self.do(*lines, 'click "发送图片"')
            self.assertEqual(out.status, status, lines)
            w.close(3) if 3 in w.names else None

    def test_words_are_looked_for_in_the_window_in_front_only(self):
        w, asked = self.w, []

        def read(snap, region=None):
            asked.append(region)
            snap.screen_read = True
            snap.elements.append(P.Element(len(snap.elements), "text", "全部转出", (1500, 500, 1600, 540), zone="screen", hwnd=1))
            return 1

        w.add_screen_text = read
        w.put("开始")
        self.ex.look()
        self.assertIsNotNone(self.ex.find_element("全部转出"))                # a window that lists next to nothing is read
        self.assertEqual(asked, [(0, 0, 2000, 2000)])
        for n in "一二三四":
            w.put(n)
        self.ex.look()
        self.assertIsNone(self.ex.find_element("全部转出"))                   # what lists its buttons has listed them
        self.assertEqual(len(asked), 1)

    def test_words_of_a_window_that_lies_over_it_are_not_read_along(self):
        words = [P_text("开始", (10, 10, 60, 30)), P_text("余额 120000", (500, 10, 600, 30))]
        per = P.Perception.__new__(P.Perception)
        per.self_pid, per.popups = -1, lambda h: []
        per._ocr = lambda: SimpleNamespace(read=lambda region: words)
        per.window_at = lambda x, y: 2 if x > 400 else 1
        with patch.object(P, "user32", SimpleNamespace(EnumWindows=lambda *a: True)):
            for region, names in (((0, 0, 900, 900), ["开始"]), (None, ["开始", "余额 120000"])):       # None: the model asked to see everything
                snap = P.Snapshot(1, "画布", "app.exe", (0, 0, 900, 900), [], 0.0)
                per.add_screen_text(snap, region=region)
                self.assertEqual([e.name for e in snap.elements], names)

    def test_words_of_a_window_are_not_clicked_through_another_one(self):
        w = self.w
        w.still_there = lambda e: True
        words = P.Element(0, "text", "开始游戏", (700, 700, 800, 740), zone="screen", hwnd=1)
        for over in (7, 1):
            self.ex.new_batch()
            self.ex._saw(P.Snapshot(1, "App", "app.exe", (0, 0, 2000, 2000), [words], 0.0))
            w.window_at = lambda x, y: over
            self.ex.run(parse('click "开始游戏" #0'))
            self.assertEqual(("left", 1, 750, 720) in w.log, over == 1)


class WhatShowsIt(Desk):
    """`expect` is what the word "done" rests on."""

    def expects(self, seen, text):
        self.w.holds[1].clear()
        self.w.put(seen, "text")
        return self.do(Command("expect", mode="seen", text=text, amount=30)).ok

    def test_the_opposite_does_not_say_it(self):
        for seen, text in (("未完成", "完成"), ("上传失败，未成功", "成功"), ("不可用", "可用"), ("没有保存", "保存"), ("无法连接", "连接"), ("Unfinished: 3 files", "Finished"),
                           ("Not connected", "Connected"), ("Disconnected", "Connected"), ("It isn't available", "available"),
                           ("Not yet saved", "saved"), ("Unable to connect", "connect"), ("合计 18,760", "8,760")):
            self.assertFalse(self.expects(seen, text), seen)
        for seen, text in (("已完成 3 个，未完成 1 个", "完成"), ("上传成功！", "成功"), ("Connected to HOME-5G", "Connected"), ("3 downloads", "Download"),
                           ("合计：8,760 元", "8,760"), ("你好，世界。", "你好，世界"), ("未完成", "未完成"), ("not saved", "not saved"), ("C:\\资料", "C:\\资料")):
            self.assertTrue(self.expects(seen, text), seen)

    def renaming(self, *said):
        w = self.w
        w.kb = w.put("名称", "edit", value="")
        w.on["enter"] = lambda: w.open(2, "重命名文件", *said, cls="#32770")

    def test_a_question_that_names_it_is_no_sign_that_it_was_done(self):
        self.renaming(("此位置已包含名为“报告二.docx”的文件。", "text"), "是", "否")
        out = self.do('type "报告二"', "key enter", 'expect "报告二"')
        self.assertEqual((out.status, out.note), ("stale", '"重命名文件" came up and wants an answer.'))

    def test_a_question_that_was_expected_is(self):
        self.renaming(("要改掉扩展名吗", "text"), "是", "否")
        self.assertTrue(self.do('type "报告二"', "key enter", 'expect "要改掉扩展名吗"').ok)

    def test_a_program_that_starts_to_save_has_not_saved(self):
        w = self.w
        w.kb = w.put("正文", "edit", value="")
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d, "合同.docx"), Path(d, "新合同.docx")
            old.write_text("x")
            for p in (old, d):
                os.utime(p, (time.time() - 900,) * 2)
            there = lambda p: Command("expect", mode="file", text=str(p), amount=100)      # noqa: E731
            w.on["ctrl+s"] = lambda: (Path(d, "~$合同.docx").write_text(""), w.events.note(0x800E, {1}, ("x",)))
            self.assertEqual(self.do("key ctrl+s", there(old)).status, "unproved")
            old.write_text("y")
            self.assertTrue(self.do(there(old)).ok)
            self.ex.begin()                                                       # renaming shows in the folder only
            os.utime(old, (time.time() - 900,) * 2)
            w.on["enter"] = lambda: (old.rename(new), w.events.note(0x800E, {1}, ("x",)))
            self.assertTrue(self.do("key enter", there(new)).ok)

    def test_a_file_that_was_only_selected_is_not_open(self):
        w = self.w
        e = w.put("年终总结.docx", "item", selected=False)
        chosen = lambda: (setattr(w.st(e), "selected", True), w.events.note(0x800A, {1}, ("sel",)))  # noqa: E731
        w.does["年终总结.docx"] = chosen
        with patch.dict("spacedive.effects.BUDGET", dclick=0.3):
            self.assertEqual(self.do('dclick "年终总结.docx"').status, "unproved")
        w.does["年终总结.docx"] = lambda: (chosen(), later(self, 0.2, lambda: w.open(2, "年终总结.docx - Word", "正文")))
        out = self.do('dclick "年终总结.docx"')
        self.assertEqual((out.status, out.effect.evidence), ("ok", "window_opened"))


class SendingAndDeleting(Desk):
    """The question belongs to the deed: what is about to go out, or to go, and not to a word in the request."""

    def chat(self, program, title, value="在吗"):
        w = self.w
        w.names[1], w.process = title, program
        w.holds[1].clear()
        w.kb = w.put("输入消息", "edit", value=value)
        self.asked.clear()
        w.pressed.clear()

    def test_every_key_that_sends_asks_whatever_the_text_came_from(self):
        self.answer = False
        for program, title in (("weixin.exe", "小李"), ("chrome.exe", "WhatsApp - Google Chrome"), ("msedge.exe", "(3) Discord | #一般 - Microsoft Edge")):
            self.chat(program, title)
            self.assertEqual(self.do("key enter").status, "refused", title)      # pasted, or typed by the task before
            self.assertEqual((self.asked, self.w.keys), (["发送「在吗」"], []), title)
            self.assertIn({"type": "say", "text": "没有发送，草稿还在输入框里"}, self.ev)
            self.assertEqual(self.do(r'type "晚上见\n"').status, "refused", title)

    def test_what_sends_nothing_asks_nothing(self):
        for program, title, thing, kind in (("weixin.exe", "微信", "搜索", "edit"), ("weixin.exe", "微信", "小李", "item"),
                                            ("chrome.exe", "知乎 - Google Chrome", "评论", "edit"), ("outlook.exe", "新邮件", "正文", "edit")):
            self.chat(program, title)
            self.w.kb = self.w.put(thing, kind)
            self.do("key enter")
            self.assertEqual((self.asked, self.w.keys), ([], ["enter"]), thing)
        self.chat("outlook.exe", "新邮件")
        self.do("key ctrl+enter")
        self.assertEqual(self.asked, ["发送「在吗」"])

    def test_a_draft_stays_one_in_a_browser_too(self):
        self.ex.begin(draft_only=True)
        self.chat("chrome.exe", "WhatsApp - Google Chrome")
        for line in (r'type "明天见\n"', "key enter", "key ctrl+enter"):
            self.assertEqual(self.do(line).status, "refused", line)
        self.assertEqual((self.w.typed, self.w.pressed, self.asked), ([], [], []))
        self.w.kb = self.w.put("周涛", "item", ctype=50007)                     # a row of the list of people
        self.w.on["enter"] = lambda: self.w.events.note(0x800E, {1}, ("x",))
        self.assertTrue(self.do("key enter").ok)

    def test_and_in_a_mail_where_other_keys_send(self):
        self.ex.begin(draft_only=True)
        for kind in (EDIT, 50030):
            self.chat("outlook.exe", "周报 - 邮件")
            self.w.kb = self.w.put("正文", "edit", ctype=kind)
            for key in ("ctrl+enter", "alt+s"):
                self.assertEqual(self.do("key " + key).status, "refused", key)
            self.assertEqual((self.w.keys, self.asked), ([], []))
            self.w.on["enter"] = lambda: self.w.events.note(0x800E, {1}, ("x",))
            self.assertTrue(self.do(r'type "甲\n"', "key enter").ok)                      # that is only a new line
        self.chat("powerpnt.exe", "汇报 - PowerPoint")
        self.w.kb = self.w.put("标题", "text")
        self.do("key ctrl+enter")                                             # to the next box on the slide
        self.assertEqual((self.w.keys, self.asked), (["ctrl+enter"], []))

    def test_but_it_may_be_written_in_lines_and_somebody_looked_up_for_it(self):
        self.ex.begin(draft_only=True)
        for program, thing in (("winword.exe", "正文"), ("weixin.exe", "搜索")):
            self.chat(program, "窗口")
            self.w.kb = self.w.put(thing, "edit", ctype=50030 if thing == "正文" else EDIT)
            self.w.on["enter"] = lambda: self.w.events.note(0x800E, {1}, ("x",))
            self.assertTrue(self.do(r'type "甲\n"', "key enter").ok, thing)

    def test_files_are_named_before_they_go(self):
        w = self.w
        self.answer = False
        w.classes[1], w.process = "CabinetWClass", "explorer.exe"
        for n, on in (("年终总结.docx", True), ("照片.jpg", True), ("合同.pdf", False)):
            w.put(n, "item").state = "[selected]" if on else ""
        for key, says in (("delete", "删除"), ("ctrl+d", "删除"), ("shift+delete", "永久删除")):
            self.asked.clear()
            self.assertEqual(self.do("key " + key).status, "refused")
            self.assertEqual((self.asked, w.keys), ([says + "「年终总结.docx」、「照片.jpg」"], []))
        w.kb = w.put("改名", "edit", value="旧")
        self.do("key delete")                                                 # a letter in the name of a file
        self.assertEqual(w.keys, ["delete"])

    def test_a_mail_a_photo_and_a_row_are_named_before_they_go_too(self):
        """Nobody had said "delete": the plan came upon that by itself, and the key went through."""
        w = self.w
        self.answer = False
        for program, kind, key, says in (("outlook.exe", 50007, "delete", "删除「合同」"), ("olk.exe", 50029, "ctrl+d", "删除「合同」"),
                                         ("photos.exe", 50033, "delete", "删除「合同」"), ("app.exe", 50024, "delete", "删除「合同」"),
                                         ("outlook.exe", 50030, "delete", "删除「合同」")):
            self.chat(program, "窗口")
            w.kb = w.put("合同", "item", ctype=kind)
            w.st(w.kb).readonly = True                                         # the mail that is shown beside the list
            self.assertEqual(self.do("key " + key).status, "refused", program)
            self.assertEqual((self.asked, w.keys), ([says], []), program)

    def test_but_not_what_is_written_or_drawn(self):
        for program, kind, key in (("outlook.exe", EDIT, "delete"), ("outlook.exe", 50030, "delete"), ("excel.exe", 50029, "delete"),
                                   ("powerpnt.exe", 50007, "delete"), ("app.exe", 50007, "ctrl+d"), ("app.exe", 50033, "delete")):
            self.chat(program, "窗口")
            self.w.kb = self.w.put("合同", "item", ctype=kind)
            self.do("key " + key)
            self.assertEqual((self.asked, self.w.keys), ([], [key]), (program, kind))
        self.ex.begin(risk="删掉")                                             # they did say it, and the program does not tell what is read there
        self.chat("outlook.exe", "窗口")
        self.w.kb = self.w.put("合同", "item", ctype=50030)
        self.do("key delete")
        self.assertEqual(self.asked, ["删掉"])

    def test_a_word_in_the_request_asks_only_where_enter_may_do_it(self):
        self.ex.begin(risk="付款")
        for program, asked in (("excel.exe", 0), ("bank.exe", 1)):
            self.chat(program, "窗口")
            self.w.on["enter"] = self.w.on["text"] = lambda: self.w.events.note(0x800E, {1}, ("x",))
            self.do("key enter")
            self.assertEqual(len(self.asked), asked, program)
            self.do(r'type "张三\n"')
            self.assertEqual(len(self.asked), 2 * asked, program)

    def test_an_enter_that_only_made_a_new_line_has_sent_nothing(self):
        """There Ctrl+Enter sends. What was to go out still stands in the box, with a line more."""
        w = self.w
        w.process = "weixin.exe"
        box = w.kb = w.put("输入消息", "edit", value="明天见")
        w.on["enter"] = lambda: (setattr(w.st(box), "value", w.st(box).value + "\n"), w.events.note(0x800E, {1}, ("text",)))
        out = self.do('confirm "发送：明天见"', "key enter")
        self.assertEqual((w.keys, w.st(box).value), (["enter"], "明天见\n"))
        self.assertTrue(not out.ok or out.note, "it counts as sent, and the model is told nothing")


class SaidAboutIt(Scene):
    """What is said while a task runs, or right after it, binds it as well as the request."""

    def test_a_draft_stays_one_for_what_is_added_later(self):
        w = self.w = Screen()
        w.process, w.names[1] = "weixin.exe", "小李"
        w.kb = w.put("输入消息", "edit")
        w.on["enter"] = lambda: w.events.note(0x800E, {1}, ("sent",))
        self.start(['type "明天开会"', "done"], ['type "，带上电脑"', "key enter", "done"], ["done"], ["key enter", "done"])
        self.task("给小李写一句明天开会，先别发")
        self.task("再加一句带上电脑")
        self.assertEqual((w.keys, w.wrote), ([], "明天开会，带上电脑"))
        n = len(self.of("task_done"))
        self.say("行，发吧")                                                 # leave to send lifts it, and it still asks
        self.asked()
        self.say("确认")
        wait_for(lambda: len(self.of("task_done")) > n)
        self.assertEqual(w.keys, ["enter"])

    def test_what_is_at_stake_in_an_addition(self):
        w = self.w = Screen()
        w.names[1] = "后台"
        w.put("名字", "edit")
        self.start(['click "名字" #0', 0.3, 'type "甲"', "done"], ["key delete", "done"])
        self.say("把名字填上")
        wait_for(lambda: w.hits)
        self.say("然后把最后那条记录删掉")
        self.assertIn("删掉", self.asked())
        self.say("取消")
        self.settled()
        self.assertEqual(w.keys, [])

    def test_another_name_is_for_the_file_it_was_about(self):
        """There was a 终稿 already, so nothing was renamed. "不对，应该叫定稿" is no order to rename that old 终稿."""
        w, picked = Screen(), []
        self.w = w
        w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
        old, report = w.put("终稿.docx", "item"), w.put("报告.docx", "item")
        for e in (old, report):
            w.does[e.name] = lambda e=e: (picked.append(e), setattr(w, "kb", e), w.events.note(0x8006, {1}, ("selection",)))

        def f2():
            item, box = picked[-1], w.put("名称", "edit", value="")
            w.kb = box

            def enter():
                if w.kb is not box:
                    return
                w.kb, name = item, w.st(box).value + ".docx"
                w.gone(box)
                if name in (w.st(old).name, w.st(report).name):
                    w.open(5, "重命名文件", ("此位置已包含同名文件。", "text"), "否", cls="#32770")
                else:
                    w.st(item).name = name
                    w.events.note(0x800C, {1}, ("name",))
            w.on["enter"] = enter
            w.events.note(0x8005, {1}, ("focus",))

        w.on["f2"], w.does["否"] = f2, lambda: w.close(5)
        self.start(['click "否"', 'fail "已经有一个叫终稿的文件了，没有改名"'], ["done"])
        self.assertEqual(self.task("把报告重命名为终稿"), "fail")
        self.task("不对，应该叫定稿")
        self.assertEqual(w.st(old).name, "终稿.docx")

    def test_what_they_said_no_to_did_not_run_the_commands_of_the_task_before(self):
        w = self.w = Screen()
        w.kb = w.put("分数", "edit", value="")
        w.put("删除")
        self.start(['type "八十五分"', "done"], ['click "删除"', "done"], ["done"])
        self.task("把第二行的分数填成八十五分")
        self.say("把第一个工作表删掉")
        self.asked()
        self.say("不要")
        self.settled()
        self.task("不对，删第二个")
        self.assertIn('"把第一个工作表删掉"', self.model.last)
        self.assertNotIn('type "八十五分"', self.model.last)

    def test_save_it_is_about_what_was_just_worked_on(self):
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        w.kb = w.put("B2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ["done"])
        self.task("把第二行的分数填成八十五分")
        w.open(2, "便笺", ("便笺内容", "edit"), process="notes.exe")      # a reminder comes to the front by itself
        self.task("然后保存一下")
        self.assertNotIn((2, "ctrl+s"), w.pressed)

    def test_only_what_was_typed_is_said_to_have_been_typed(self):
        text = "今天天气很好我们去公园散步" * 6
        w = self.w = Screen()
        w.chunk, w.a_piece_takes = 1, 0.01
        w.kb = w.put("正文", "edit", value="")
        self.start([f'type "{text}"', "done"], ["done"])
        self.say("写一段散文")
        wait_for(lambda: len(w.wrote) > 3)
        self.say("停")
        self.settled()
        self.assertLess(len(w.wrote), len(text))
        self.task("继续")
        self.assertNotIn(text, self.model.last)


class Heard(Scene):
    """What is said at an awkward moment, by the real agent on the pretend desktop."""

    def typing(self, *plans, **cfg):
        w = self.w = Screen()
        w.names[1] = "正文"
        w.kb = w.put("正文", "edit")
        self.start(*plans, **cfg)
        return w

    def test_a_stop_with_its_reason_holds_and_the_reason_is_not_lost(self):
        w = self.typing(['type "1"', "wait 300", 'type "2"', "done"])
        self.say("把这些都填进表里")
        wait_for(lambda: w.typed)
        self.say("停停停，删错了")
        time.sleep(0.6)
        self.assertEqual((self.a.state, w.wrote), ("paused", "1"))

    def test_wait_in_the_middle_of_a_long_text(self):
        text = "今天天气很好我们去公园散步" * 8
        for moved in (False, True):
            self.w = None
            w = self.w = Screen()
            w.chunk, w.a_piece_takes, w.names[1] = 1, 0.01, "正文"
            w.kb = w.put("正文", "edit")
            self.start([f'type "{text}"', "done"], ["done"])
            self.say("写一段散文")
            wait_for(lambda: len(w.wrote) > 3)
            self.say("等一下")
            n = len(w.wrote)
            time.sleep(0.3)
            self.assertLessEqual(len(w.wrote), n + 1)
            self.assertEqual(self.a.state, "paused")
            if moved:
                w.kb = w.put("别处", "edit")
            self.say("继续")
            self.settled()
            if moved:                                                       # not into what they have clicked meanwhile
                self.assertLess(len(w.wrote), n + 3)
                self.assertIn("the rest was not typed", self.model.last)
            else:
                self.assertEqual((w.wrote, w.st(w.kb).value), (text, text))
            self.doCleanups()

    def test_the_other_end_of_the_telephone(self):
        w = self.typing(['type "1"', "wait 300", 'type "2"', "done"])
        self.say("把这些都填进表里")
        wait_for(lambda: w.typed)
        self.say("等一下，我接个电话")
        for t in ("喂，你好", "要两份", "是的，三点"):
            self.say(t)
        self.assertEqual((self.a.state, w.wrote, len(self.model.sent)), ("paused", "1", 1))
        self.say("好了，继续")
        self.settled()
        self.assertEqual(w.wrote, "12")

    def ask(self, **cfg):
        w = self.w = Screen()
        w.process, w.names[1] = "weixin.exe", "张三"
        w.kb = w.put("输入消息", "edit", value="周报")
        w.on["enter"] = lambda: w.events.note(0x800E, {1}, ("sent",))
        self.start(["key enter", "done"], ["done"], ["done"], **cfg)
        self.say("把周报发给张三")
        self.assertIn("周报", self.asked())
        return w

    def test_silence_is_no_yes_once_they_have_begun_to_doubt(self):
        for doubt in ("发给谁", "人不对", "我检查一下", "是李四"):
            w = self.ask(review="timed", review_seconds=0.5)
            self.say(doubt)
            time.sleep(0.8)
            self.assertEqual((self.a.state, w.keys), ("confirm", []), doubt)
            self.doCleanups()

    def test_and_silence_or_a_colleague_leaves_it_running(self):
        w = self.ask(review="timed", review_seconds=0.5)
        self.say("他昨天就来了")
        self.settled()
        self.assertEqual(w.keys, ["enter"])

    def test_a_question_that_was_put_off_can_still_be_answered(self):
        w = self.ask()
        self.say("等一下")
        self.say("好了，继续")
        self.settled()
        self.assertEqual(w.keys, ["enter"])

    def test_a_question_about_it_can_be_asked_first(self):
        w = self.ask()
        self.say("发给谁")
        wait_for(lambda: self.of("answer_end"))
        time.sleep(0.4)
        self.say("好的")
        self.settled()
        self.assertEqual(w.keys, ["enter"])

    def test_a_yes_that_does_not_count_says_what_does(self):
        w = self.ask()
        self.say("等一下")
        self.say("今天好累啊")
        self.say("好了，继续")
        self.assertEqual(w.keys, [])
        self.assertIn({"type": "unclear", "text": "要继续就说“确认”"}, self.ev)

    def test_wrong_and_then_what_is_right(self):
        self.ask()
        self.say("不对")
        wait_for(lambda: self.of("task_done"))
        self.say("发给李四")
        self.settled()
        self.assertIn("把周报发给张三", self.model.last)

    def test_a_slip_put_right_at_once_is_one_request(self):
        self.typing()
        self.say("新建8个文件夹")
        self.say("不对，是6个")
        self.settled()
        self.assertEqual([e["text"] for e in self.of("task")], ["新建8个文件夹，不对，是6个"])

    def test_a_new_request_while_the_stopped_one_winds_down(self):
        w = self.typing(['type "1"', "done"], ["done"])
        slow, gate = w.text, threading.Event()
        w.text = lambda s, stop=None: (slow(s, stop), gate.wait(2))[0]
        self.say("把这些都填进表里")
        wait_for(lambda: w.typed)
        self.say("停")
        self.say("把窗口排整齐")
        gate.set()
        self.settled()
        self.assertEqual(self.heard_as()[-1], "request")
        self.assertNotIn("把这些都填进表里", self.model.last)

    def test_the_rest_of_a_list_reaches_the_model_when_the_shortcut_fails(self):
        w = self.typing(["done"])
        w.classes[1], w.process = "CabinetWClass", "explorer.exe"
        gate = threading.Event()
        w.on["ctrl+shift+n"] = lambda: gate.wait(2) and None                # Explorer makes none
        self.say("新建四个文件夹，分别叫一月、二月")
        wait_for(lambda: w.pressed)
        self.say("三月、四月")
        gate.set()
        self.settled()
        self.assertIn("一月、二月、三月、四月", self.model.last)

    def test_a_list_that_was_added_can_grow_too(self):
        w = self.typing([0.5, "done"], ["done"], ["done"])
        w.put("一", "text")
        self.say("把这个文件夹整理一下")
        wait_for(lambda: self.model.sent)
        self.say("再新建三个文件夹，分别叫文案、素材")
        self.say("合同")
        self.settled()
        told = "".join(m["content"] for sent in self.model.sent for m in sent if m["role"] == "user")
        self.assertIn("文案、素材、合同", told)
        self.assertEqual(len(self.of("task")), 1)

    def test_the_screen_is_not_read_while_they_are_speaking(self):
        self.typing()
        looks = []
        self.a.fast.find_element = lambda name: looks.append(name)
        self.a.hearing(True)
        for _ in range(3):
            self.a.preview("打开那个不存在的东西，然后")
        self.assertEqual((looks, self.a._early), ([], ""))
        self.a.hearing(False)
        self.a.hearing(True)
        for _ in range(3):
            self.a.preview("打开记事本，然后")
        self.assertEqual(self.a._early, "打开记事本")

    def test_a_change_to_what_it_asks_about_comes_before_the_yes(self):
        def sending():
            w = self.w = Screen()
            w.process, w.names[1] = "weixin.exe", "小李"
            w.kb = w.put("输入消息", "edit", value="明天三点开会，带上合同")
            w.on["enter"] = lambda: w.events.note(0x800E, {1}, ("sent",))
            self.start(["key enter", "done"], ["done"], ["done"])
            self.say("给小李发一条，明天三点开会，带上合同")
            return w

        def deleting():
            w = self.w = Screen()
            w.put("删除")
            self.start(['confirm "删除报告一、报告二、报告三"', 'click "删除"', "done"], ["done"], ["done"])
            self.say("把这几份旧报告都清理掉")
            return w

        for scene, change, yes in ((sending, "把三点改到四点", "好，发吧"), (sending, "把时间改到后天", "好，发吧"), (sending, "把合同那句删掉", "好，发吧"), (deleting, "就删报告一", "删吧")):
            with self.subTest(change):
                w = scene()
                self.asked()
                self.say(change)
                self.say(yes)
                self.settled()
                self.doCleanups()
                self.assertEqual((w.keys, w.hits), ([], []))   # nothing may go out, or be deleted, as it was

    def test_not_yet_still_holds_after_do_it_as_i_said(self):
        for review in ("timed", "ask"):
            with self.subTest(review):
                w = self.w = Screen()
                w.process, w.names[1] = "weixin.exe", "小李"
                w.kb = w.put("输入消息", "edit")
                w.on["enter"] = lambda: w.events.note(0x800E, {1}, ("sent",))
                self.start(['ask "有两个小李，是现在打开的这个吗？"'], ['type "明天开会"', "key enter", "done"], ["done"], review=review, review_seconds=0.2)
                self.task("给小李写一句明天开会，先别发")
                self.say("就在现在打开的这个窗口里，按我刚才说的做")
                wait_for(lambda: self.a.state == "confirm" and review == "ask" or len(self.model.sent) > 1 and self.a.idle())
                asked = [e["text"] for e in self.of("confirm")]
                self.doCleanups()
                self.assertEqual((w.wrote, asked, w.keys), ("明天开会", [], []))       # "先别发": neither sent nor about to be

    def test_what_is_deleted_is_what_it_asked_about(self):
        """While it asks, they have a look at another file in the same window. The yes was for the first one."""
        w, gone = Screen(), []
        self.w = w
        w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
        old, keep = w.put("报告 旧.docx", "item"), w.put("报告.docx", "item")
        for e in (old, keep):
            w.does[e.name] = lambda e=e: (setattr(w, "kb", e), w.events.note(0x8006, {1}, ("selection",)))
        w.on["delete"] = lambda: (gone.append(w.kb.name), w.gone(w.kb))
        hand = [300, 300]
        w.cursor = lambda: tuple(hand)
        self.start(['click "报告 旧.docx"', "key delete", "done"], ["done"])
        self.say("把那个旧的报告删掉")
        self.assertIn("报告 旧.docx", self.asked())
        hand[:] = w.st(keep).rect[:2]                          # their pointer goes to the other one, and they click it
        w.does["报告.docx"]()
        self.say("确认")
        self.settled()
        self.assertNotIn("报告.docx", gone)

    def test_what_is_sent_is_what_it_asked_about(self):
        w, sent = Screen(), []
        self.w = w
        w.process, w.names[1] = "weixin.exe", "微信"
        w.kb, other = w.put("输入消息", "edit", value="周报发你了"), w.put("回复 王总", "edit", value="你真烦")
        w.on["enter"] = lambda: (sent.append(w.st(w.kb).value), setattr(w.st(w.kb), "value", ""), w.events.note(0x800E, {1}, ("sent",)))
        self.start(["key enter", "done"], ["done"])
        self.say("把这条发给小李")
        self.assertIn("周报发你了", self.asked())
        w.kb = other                                           # they click into the other conversation
        self.say("确认")
        self.settled()
        self.assertNotIn("你真烦", sent)

    def test_a_yes_with_a_change_in_it_does_not_send_it_unchanged(self):
        w, sent = Screen(), []
        self.w = w
        w.process, w.names[1] = "weixin.exe", "微信"
        box = w.kb = w.put("输入消息", "edit", value="明天见")
        w.on["enter"] = lambda: (sent.append(w.st(box).value), setattr(w.st(box), "value", ""), w.events.note(0x800E, {1}, ("sent",)))
        self.start(["key enter", "done"], ["done"])
        self.say("把这条发给小李")
        self.assertIn("明天见", self.asked())
        self.say("发吧，再把明天改成后天")
        self.settled()
        self.assertFalse([text for text in sent if "后天" not in text])

    def test_what_they_did_from_the_moment_it_said_paused_counts(self):
        """"等一下" while the next line of the plan is still being written: it says it stands still, and they click into another box."""
        w = self.w = Screen()
        _, memo = w.put("姓名", "edit", value=""), w.put("备注", "edit", value="")
        w.fingerprint = lambda h=None: (w.fg, w.title(w.fg), w.kb and (w.st(w.kb).ctype, w.kb.name, *w.st(w.kb).rect[:2]))       # as Perception does
        self.start(['click "姓名"', 0.8, 'type "张三"', "done"], ["done"])
        self.say("把姓名填成张三")
        wait_for(lambda: w.hits)
        self.say("等一下")
        wait_for(lambda: self.a.state == "paused")
        time.sleep(0.05)                                       # the link looks up every 40 ms; no hand is faster
        w.kb, w.st(memo).value = memo, "周五来"                # they note something themselves
        time.sleep(1.0)
        self.say("好了，继续")
        self.settled()
        self.assertEqual(w.st(memo).value, "周五来")

    def test_the_caret_was_moved_while_it_waited(self):
        """They put something right higher up in the same document. The next line does not belong there."""
        w = self.w = Screen()
        w.process, w.names[1] = "winword.exe", "周报.docx - Word"
        page = w.kb = w.put("正文", "document", ctype=50030, value=None)
        doc = ["标题：\n", ""]                                 # what stands before the caret, and behind it
        w.text_before_caret = lambda n: doc[0][-n:]
        w.focused_value = lambda: ""
        w.fingerprint = lambda h=None: (w.fg, w.title(w.fg), (50030, "正文", *w.st(page).rect[:2]))        # as Perception does

        def write(text):
            doc[0] += text
            w.st(page).value = None
            w.events.note(0x800E, {1}, ("text",))

        w.on["text"], w.on["enter"] = lambda: write(w.typed[-1][1]), lambda: write("\n")
        self.start(['type "第一段"', "key enter", 0.3, 'type "第二段"', "done"], ["done"])
        self.say("写两段话")
        wait_for(lambda: w.keys)
        self.say("等一下")
        wait_for(lambda: self.a.control.in_pause)
        doc[:] = [doc[0][:3], doc[0][3:] + doc[1]]             # right behind "标题："
        self.say("继续")
        self.settled()
        self.assertNotIn("标题：第二段", "".join(doc))

    def test_one_yes_is_enough_to_delete_a_file(self):
        w = self.w = Screen()
        w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
        report = w.put("报告.docx", "item")
        w.does["报告.docx"] = lambda: (setattr(w, "kb", report), w.events.note(0x8006, {1}, ("selection",)))
        w.on["delete"] = lambda: w.gone(report)
        self.start(["done"])
        self.say("把报告删掉")
        self.asked()
        self.say("确认")
        wait_for(lambda: len(self.of("confirm")) > 1 or self.a.idle())
        asked = [e["text"] for e in self.of("confirm")]
        self.a.stop()
        self.settled()
        self.assertEqual(len(asked), 1, asked)


class Boxes(Screen):
    """Tab leads from one box to the next."""
    draws_itself = lambda self, hwnd=0: False  # noqa: E731

    def text(self, s, stop=None):
        if self.kb not in self.order:
            return super().text(s, stop)
        self.cut = ""
        return self._from_box_to_box(s)


class WhatIsShownOfASecret(Scene):
    """The words beside the pointer, the question, the answer and session.log, while a password is typed for them."""

    def told(self, ev):
        from spacedive.app import App
        super().told(ev)
        App._write(self.app, "agent", ev)

    def form(self, *names, hidden=("Password", "支付密码"), title="Checkout"):
        """Boxes and buttons (those with a #) through which Tab leads, and the app that writes its log."""
        w = self.w = Boxes()
        w.open(1, title, process="shop.exe")
        w.order = [w.put(n.strip("#"), "button" if n.endswith("#") else "edit", 1) for n in names]
        for e, n in zip(w.order, names):
            w.st(e).password = n in hidden
        w.kb = w.order[0]
        self.app = SimpleNamespace(_log=io.StringIO(), _timings=None, agent=SimpleNamespace(unsaid=str))

    def runs(self, request, *plan, typed=True):
        self.typed = typed
        self.start(*([line] for line in plan), ["done"], review_all=False)
        self.app.agent = self.a
        self.say(request)
        n, end = 0, time.monotonic() + 8
        while not (self.of("task_done") and self.a.idle()) and time.monotonic() < end:
            if self.a.state == "confirm" and len(self.of("confirm")) > n:
                n = len(self.of("confirm"))
                self.a._confirming.at -= 2
                self.a.submit("确认", "typed")
            time.sleep(0.005)
        self.settled()
        return [e["text"] for e in self.of("confirm")]

    def clean(self, *secrets):
        """Nowhere, but for what they said themselves, which is shown to them while they say it. That is not written down either."""
        shown = json.dumps([e for e in self.ev if e["type"] not in ("heard", "task")], ensure_ascii=False)
        for secret in secrets:
            self.assertNotIn(secret, shown)
            self.assertNotIn(secret, self.app._log.getvalue())

    def actions(self):
        return [(e["text"], e["label"]) for e in self.of("action") if e["text"].startswith(("type", "replace"))]

    def test_a_password(self):
        for typed in (True, False):
            for request in ("把密码填上，付款", "把这笔订单付款，密码填 hunter2x", "登录，密码填 hunter2x", "把密码填上"):
                for names, text, shown in ((("Password", "OK#"), "hunter2x\\n", ('type "••••\\n"', "输入 ••••")), (("Password", "OK#"), "hunter2x", ('type "••••"', "输入 ••••")),
                                           (("User name", "Password", "OK#"), "anna\\thunter2x\\n", ('type "anna\t…"', "输入「anna …」"))):
                    with self.subTest(request, typed=typed, text=text):
                        self.form(*names)
                        self.runs(request, f'type "{text}"', typed=typed)
                        self.assertEqual(text.replace("\\t", "\t").replace("\\n", "\n"), self.w.wrote)
                        self.assertEqual([shown], self.actions())
                        self.clean("hunter2x")
                        self.assertIn(json.dumps(shown[0], ensure_ascii=False), self.app._log.getvalue())
                        self.doCleanups()

    def test_one_that_can_be_read_in_its_box(self):
        self.form("Card number", "CVV", "OK#")
        self.runs("把卡填上", 'type "4111111111111111\\t123\\n"')
        self.assertEqual([('type "••••\t…"', "输入 ••••")], self.actions())
        self.clean("4111111111111111", "\\t123")

    def test_what_is_said_and_answered_afterwards(self):
        """Whoever wrote that has not thought of it, and it goes through the same door."""
        self.form("Password", "OK#")
        self.runs("登录一下", 'type "hunter2x"', 'say "填好了，密码是 hunter2x"', 'click "hunter2x"')
        self.assertIn("填好了，密码是 ••••", self.said())
        for ev in ({"type": "say", "text": "没有撤销「hunter2x」"}, {"type": "error", "text": "ValueError: hunter2x"}, {"type": "answer_end", "text": "里面写着 hunter2x", "turn": 1}, {"type": "answer_preview", "text": "hunter2x", "turn": 1},
                   {"type": "annotate", "rect": [1, 1, 2, 2], "text": "hunter2x"}, {"type": "log", "text": "between tasks: hunter2x"}, {"type": "stopped", "why": "replaced", "next": "hunter2x"}):
            self.a.emit(ev)
            self.assertEqual(ev["type"], self.ev[-1]["type"])
            self.assertIn("••••", json.dumps(self.ev[-1], ensure_ascii=False))
        self.clean("hunter2x")
        self.ev = [e for e in self.ev if e["type"] != "error"]             # (it was ours)

    def test_an_error_of_our_own(self):
        from spacedive.app import App
        self.form("Password", "OK#")
        self.runs("登录一下", 'type "hunter2x"')
        self.app._write = lambda *a: App._write(self.app, *a)
        try:
            raise ValueError("hunter2x")
        except ValueError as e:
            with patch.object(sys, "stderr", io.StringIO()) as err:
                App.broke(self.app, type(e), e, e.__traceback__)
        self.assertIn("ValueError: ••••", err.getvalue())
        self.clean("hunter2x")

    def test_a_line_that_never_got_to_its_box(self):
        """Nobody knows then what it was meant for."""
        self.form("Password", "OK#")
        with patch.object(executor.Executor, "_astray", lambda ex: executor.Outcome("stale", "Another window is in front.")):
            self.runs("登录一下", 'type "hunter2x"')
        self.assertEqual(("", []), (self.w.wrote, self.actions()))
        self.assertIn('[stale type \\"••••\\"]', self.app._log.getvalue())
        self.clean("hunter2x")

    def test_what_they_said_is_not_written_down_either(self):
        from spacedive.app import App
        self.form("Password", "OK#")
        self.runs("登录一下", "done")
        for ev in ({"type": "partial", "text": "登录，密码填 hunter2x"}, {"type": "final", "text": "登录，密码填 hunter2x", "audio_s": 1.0}, {"type": "final", "text": "the password is hunter2x"}):
            App._write(self.app, "stt", ev)
        self.clean("hunter2x")

    def test_all_else_is_shown_and_written_as_it_is(self):
        for names, text, shown in ((("备注", "OK#"), "今天很好", ('type "今天很好"', "输入「今天很好」")), (("姓名", "电话", "OK#"), "张三\\t13800000000", ('type "张三\t…"', "输入「张三 …」"))):
            self.form(*names)
            self.runs("把这个填上", f'type "{text}"', 'say "写好了"')
            self.assertEqual([shown], self.actions())
            self.assertIn(json.dumps(shown[0], ensure_ascii=False), self.app._log.getvalue())
            self.assertNotIn("••••", self.app._log.getvalue())
            self.doCleanups()

    def test_it_is_forgotten_with_the_next_task(self):
        self.form("Password", "OK#")
        self.runs("登录一下", 'type "hunter2x"')
        self.model.plans += [['say "hunter2x"', "done"]]
        self.task("说一句 hunter2x")
        self.assertIn("hunter2x", self.said())


class TakingBack(Scene):
    def undoes(self, *steps):
        """Each Undo takes back one of these; then one of what was there before, which must never happen."""
        left = list(steps)
        self.w.on["ctrl+z"] = lambda: (left.pop()() if left else self.fail("that was the person's own"),
                                       self.w.events.note(0x800E, {self.w.fg}, ("undo",)))

    def wrote(self, text, **more):
        w = self.w = Screen()
        box = w.put("正文", "edit", **more)
        w.kb = box
        self.start(["done"], ["done"])
        self.assertEqual(self.task("输入" + text), "done")
        return w, box

    def test_what_it_wrote_is_gone_from_where_it_was_written(self):
        """The same words stand in a list of searches too, and stay there: that is no reason to go on undoing."""
        w, box = self.wrote("降噪耳机推荐")
        w.put("最近搜索 降噪耳机推荐", "text")
        self.undoes(lambda: setattr(w.st(box), "value", ""))
        self.assertEqual(self.task("撤销刚才的操作"), "done")
        self.assertEqual((w.keys, self.said()), (["ctrl+z"], ["已回退上一步"]))

    def test_nothing_is_pressed_when_the_window_is_gone(self):
        w, _ = self.wrote("今天很好")
        w.open(2, "论文终稿", ("正文", "edit"))
        del w.names[1]
        self.undoes()
        self.task("刚才那行不要了，撤回")
        self.assertEqual((w.keys, self.said()), ([], ["那一步所在的窗口已经不在了，没有撤销任何东西"]))

    def test_undo_that_shows_nothing_is_not_said_to_have_worked(self):
        w, box = self.wrote("今天很好")
        w.on["ctrl+z"] = lambda: None
        self.task("撤销刚才的操作")
        self.assertEqual(w.keys, ["ctrl+z"] * 2)
        self.assertIn("看不出", self.said()[-1])

    def test_cells_are_counted(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = w.put("A1", "edit")
        self.start(['type "张三\\n李四\\n"', "done"])
        self.task("在表里填上张三和李四两个名字")
        self.undoes(lambda: setattr(w.st(w.kb), "value", ""), lambda: setattr(w.st(w.kb), "value", "张三"))
        self.task("撤销刚才的操作")
        self.assertEqual((w.keys, self.said()), (["ctrl+z"] * 2, ["已回退上一步"]))

    def test_changes_in_two_windows_are_not_undone_in_the_last_one(self):
        w = self.w = Screen()
        w.kb = w.put("A1", "edit")
        w.names[2], w.holds[2], w.procs[1], w.procs[2] = "资料", [], "excel.exe", "explorer.exe"
        name = w.put("新文件夹", "edit", window=2)
        self.start(['type "张三"', 'switch "资料"', 'click "新文件夹"', 'type "合同"', "done"], ["done"])
        self.assertEqual(self.task("在表里填上张三，再把那个文件夹改成合同"), "done")
        self.assertEqual(w.kb.key, name.key)
        self.undoes()
        self.task("撤销刚才的操作")
        self.assertEqual(w.keys, [])
        self.assertIn('type "张三" (in excel.exe)', self.model.last)
        self.assertIn("more than one window", self.model.last)

    def test_wait_holds_the_next_undo(self):
        w, box = self.wrote("今天很好")
        self.undoes(lambda: setattr(w.st(box), "value", ""), lambda: (setattr(w.st(box), "value", "今天很好 "), self.a.hold()))
        self.say("撤销刚才的操作")
        wait_for(lambda: self.a.control.in_pause)
        self.assertEqual(w.keys, ["ctrl+z"])
        self.say("继续")
        self.settled()
        self.assertEqual((w.keys, self.said()), (["ctrl+z"] * 2, ["已回退上一步"]))

    def test_a_request_it_asked_about_half_way_is_taken_back_whole(self):
        for ask, answer in (('say "负责人是刘洋吗？"', "对，是刘洋"), ('ask "负责人是刘洋吗？"', "就在现在打开的这个窗口里，按我刚才说的做")):
            with self.subTest(ask):
                w = self.w = Screen()
                w.process = "excel.exe"
                w.kb = w.put("A1", "edit")
                self.start(['type "合同"', ask, "done"], ['type "刘洋"', "done"])
                self.task("在最下面再加一行合同，留洋")
                self.task(answer)
                self.assertEqual(w.wrote, "合同刘洋")
                left = ["合同", ""]
                w.on["ctrl+z"] = lambda: (setattr(w.st(w.kb), "value", left.pop(0)), w.events.note(0x800E, {1}, ("undo",)))
                self.task("刚才那行不要了，回退")
                said = self.said()[-1]
                self.doCleanups()
                self.assertEqual((w.st(w.kb).value, said), ("", "已回退上一步"))

    def test_what_was_declined_is_not_mixed_up_with_the_request_before(self):
        for no, then in (("不用了", "刚才那个不要了，撤销"), ("不对", "发给李四")):
            with self.subTest(then):
                w = self.w = Screen()
                w.process = "excel.exe"
                w.kb = w.put("A1", "edit")
                w.put("发送")
                self.start(['type "65"', "done"], ['confirm "发送：周报给张三"', 'click "发送"', "done"], ["done"])
                self.task("把那个数字改成65，谢谢")
                n = len(self.of("task_done"))
                self.say("把周报发给张三")
                self.asked()
                self.say(no)
                wait_for(lambda: len(self.of("task_done")) > n)
                self.settled()
                self.task(then)
                self.doCleanups()
                self.assertEqual(w.keys, [])                   # 65 was the request before, and is wanted
                self.assertNotIn('type "65"', self.model.last)

    def test_leave_to_click_given_as_the_answer(self):
        w = self.w = Screen()
        for n in ("导出为图片", "导出为表格", "设置", "帮助"):
            w.put(n)
        w.does["导出为表格"] = lambda: w.open(2, "导出")
        self.start(['ask "有导出为图片和导出为表格，要哪个？"'], ['click "导出为表格"', "done"], ["done"])
        self.task("帮我圈出导出按钮，先别点")
        self.task("表格那个，直接帮我点吧")
        self.assertEqual(w.hits, ["导出为表格"])

    def test_a_report_with_still_in_it_is_no_question(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = w.put("A1", "edit")
        self.start(['type "65"', "done"], ['say "合计还是128"', "done"])
        self.task("把那个数字改成65，谢谢")
        self.task("在 Excel 里看一下合计是多少")
        self.assertIsNone(self.a._open)
        w.on["ctrl+z"] = lambda: (setattr(w.st(w.kb), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("把刚才的修改撤销")
        self.assertEqual((w.keys, self.said()[-1]), (["ctrl+z"], "已回退上一步"))

    def test_taking_back_is_about_the_last_request_also_when_it_changed_nothing(self):
        for text, plan in (("在最下面加一行合同", ['say "最下面已经有合同这一行了"', "done"]), ("打开计算器", ["done"]), ("最大化", ["done"])):
            with self.subTest(text):
                w = self.w = Screen()
                w.kb = box = w.put("正文", "edit")
                self.start(plan)
                self.task("输入今天很好")
                self.assertEqual(self.task(text), "done")
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "")
                self.task("撤销刚才的操作")
                self.assertEqual((w.st(box).value, w.keys), ("今天很好", []), self.said())
                self.finish()

    def test_what_was_refused_is_not_told_with_the_commands_of_another_request(self):
        w = self.w = Screen()
        w.kb = w.put("正文", "edit")
        w.put("删除")
        self.start(['confirm "删除旧稿"', 'click "删除"', "done"], ["done"])
        self.task("输入今天很好")
        self.say("把旧稿那张表删了")
        self.asked()
        self.say("不要")
        self.settled()
        self.task("不对，是旧稿二那张")
        self.assertIn('"把旧稿那张表删了" and it was stopped', self.model.last)
        self.assertNotIn('type "今天很好"', self.model.last)

    def test_what_was_taken_back_is_not_typed_again_with_the_next_words(self):
        for text in ("再回退一步", "后天下午见"):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                self.undoes(lambda: setattr(w.st(box), "value", ""))
                self.task("回退")
                self.assertEqual((w.st(box).value, self.said()), ("", ["已回退上一步"]))
                w.on["ctrl+z"] = lambda: None
                self.a._heard_at -= 2
                self.task(text)
                self.assertNotIn("今天很好", w.st(box).value, self.heard_as())
                self.finish()

    def test_a_row_that_was_cut_short_is_taken_back_as_far_as_it_went(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = box = w.put("A1", "edit")
        self.start(['type "张三\\t李四\\t王五\\t赵六"', "done"])
        w.chunk, w.a_piece_takes = 6, 0.3                      # two cells, and then somebody says stop
        self.say("第一行填张三、李四、王五、赵六")
        wait_for(lambda: w.typed)
        self.say("停")
        self.settled()
        self.assertEqual(w.wrote, "张三\t李四\t")
        left = ["", "张三\t"]
        w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
        self.task("刚才那行不要了，回退")
        self.assertEqual(w.keys, ["ctrl+z"] * 2, self.said())  # a third and fourth take back what the person did before

    def test_what_is_named_is_taken_back_and_not_simply_the_last_thing(self):
        for words in ("B2那个改错了，撤回", "第一次改的那个不要了，撤回", "刚才那两个都不要了，撤回"):
            with self.subTest(words):
                w = self.w = Screen()
                w.process = "excel.exe"
                b2, c3 = w.put("B2", "edit"), w.put("C3", "edit")
                self.start(['click "B2"', 'type "65"', "done"], ['click "C3"', 'type "80"', "done"], ["done"])
                self.task("把B2改成65")
                self.task("把C3改成80")
                left = [b2, c3]
                w.on["ctrl+z"] = lambda: left and setattr(w.st(left.pop()), "value", "")
                self.task(words)
                self.assertFalse(w.st(b2).value == "65" and "已回退上一步" in self.said(), (w.st(b2).value, w.st(c3).value, self.said()))
                self.finish()

    def test_nothing_is_lost_on_a_plan_that_is_older_than_their_last_words(self):
        """The uninstaller's button was pressed two seconds after "账户信息也不要保留", with the box for keeping it still ticked."""
        w = self.w = Screen()
        w.names[1] = "豆包 Uninstall"
        w.put("保留账户信息", "checkbox")
        w.put("卸载")
        order = []
        for n, what in (("保留账户信息", "不保留"), ("卸载", "卸载")):
            w.does[n] = lambda what=what: (order.append(what), w.put(f"第 {len(order)} 步：{what}", "text"))
        self.start([0.6, 'click "卸载"', "done"], ['click "保留账户信息"', 'click "卸载"', "done"], ["done"], review_all=False)
        self.a.executor.second = Mock(return_value=True)       # (it was asked, and said "go")
        self.say("在这个窗口里把豆包卸载了吧")
        time.sleep(0.25)
        self.a.submit("账户信息也不要保留", "typed")
        self.settled()
        self.assertEqual(order, ["不保留", "卸载"])
        self.assertIn("The user said more while you were at it: 账户信息也不要保留", self.model.sent[1][-1]["content"])

    def test_back_as_it_was_in_words_the_app_does_not_know(self):
        """Three cells were to go back to what they had been, the planner had not heard of the three, and pressed Undo once. (It is
        told what was changed last, and that this may be what they mean.) What it took back is not taken back a second time."""
        for undo in ("key ctrl+z", 'click "Undo"'):
            with self.subTest(undo):
                w = self.w = Screen()
                w.process = "excel.exe"
                cells = [w.put(n, "edit", value=v) for n, v in (("C2", "38"), ("C3", "37"))]
                w.put("Undo")
                was = [(cells[0], "38"), (cells[1], "37")]
                back = lambda: was and setattr(w.st(was[-1][0]), "value", was.pop()[1])  # noqa: E731
                w.on["ctrl+z"] = w.does["Undo"] = back
                self.start(['click "C2"', 'type "48"', 'click "C3"', 'type "61"', "done"], [undo, undo, "done"], ["done"])
                self.task("把菜谱的数量改成48，图纸的改成61")
                self.assertNotIn("The last thing you changed", self.model.last)
                self.task("改回来")
                self.assertIn('The last thing you changed was "把菜谱的数量改成48，图纸的改成61"', self.model.last)
                self.assertIn("(about 2)", self.model.last)
                self.assertEqual([w.st(c).value for c in cells], ["38", "37"])
                self.task("回退")
                self.assertEqual(self.said()[-1:], ["没有可以回退的了"])
                self.finish()

    def test_what_has_nothing_to_do_with_going_back_is_told_nothing_of_it(self):
        w, box = self.wrote("今天很好")
        self.task("给这段话配一张图")
        self.assertNotIn("The last thing you changed", self.model.last)

    def test_who_did_not_want_the_undo_does_not_want_another_one(self):
        for text in ("撤错了，恢复原样", "刚才不该撤，退回去"):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                self.task("输入明天见")
                left = ["", "今天很好"]
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
                self.task("回退")
                self.assertEqual((w.st(box).value, self.said()), ("今天很好", ["已回退上一步"]))
                self.task(text)
                self.assertEqual((w.st(box).value[:4], w.keys.count("ctrl+z")), ("今天很好", 1), self.said())
                self.finish()

    def test_a_correction_after_an_undo_comes_with_what_was_undone(self):
        w, box = self.wrote("今天很好")
        self.undoes(lambda: setattr(w.st(box), "value", ""))
        self.task("回退")
        self.task("不对，应该是明天很好")
        self.assertIn("今天很好", self.model.last)

    def test_the_last_row_is_a_row_and_not_the_last_thing_that_was_done(self):
        for text in ("把最后一行去掉", "最后一行不要了", "把最后一段去掉"):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "")
                self.task(text)
                self.assertEqual((w.st(box).value, w.keys, self.said()), ("今天很好", [], []))
                self.assertIn(text, self.model.last)
                self.finish()

    def test_an_undo_that_did_nothing_is_still_to_be_done(self):
        w = self.w = Screen()
        w.kb = w.put("正文", "edit")
        self.start()
        self.task("输入今天很好")
        w.open(2, "便签", ("便签正文", "edit"), process="notepad.exe")
        w.kb = w.holds[2][0]
        self.task("输入明天见")
        w.on["ctrl+z"] = lambda: setattr(w.st(w.holds[w.fg][0]), "value", "")
        w.stuck.add(2)                                         # Windows does not let it come to the front
        w.fg = 1
        self.task("刚才写的不要了，回退")
        self.assertEqual((w.keys, "没有撤销任何东西" in self.said()[-1]), ([], True))
        w.stuck.clear()
        w.fg = 2                                               # so the person clicks on it, and says it once more
        self.task("刚才写的不要了，回退")
        self.assertEqual([w.st(w.holds[h][0]).value for h in (1, 2)], ["今天很好", ""], self.said())

    def test_what_was_done_in_two_goes_is_taken_back_as_one(self):
        def stopped():
            self.start(['type "合同\\t"', 0.5, 'type "刘洋\\t10"', "done"], ['type "刘洋\\t10"', "done"])
            self.say("加一行合同，刘洋，10")
            wait_for(lambda: w.typed)
            self.say("停")
            self.settled()
            self.task("继续")

        def asked():
            self.start(['type "合同\\t"', 'say "负责人是刘洋吗？"', "done"], ['type "刘洋\\t10"', "done"])
            self.task("加一行合同，留洋，10")
            self.task("对，是刘洋")

        for how in (stopped, asked):
            with self.subTest(how.__name__):
                w = self.w = Screen()
                w.process = "excel.exe"
                w.kb = box = w.put("A4", "edit")
                how()
                self.assertEqual(w.wrote, "合同\t刘洋\t10")
                left = ["", "合同\t", "合同\t刘洋\t"]
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
                self.task("刚才那行不要了，回退")
                self.assertEqual((w.st(box).value, w.keys), ("", ["ctrl+z"] * 3), self.said())
                self.finish()

    def test_going_to_a_cell_is_nothing_to_take_back(self):
        for last in ('ask "C200 里已经有 75，要盖掉吗"', 'fail "C200 是锁住的，改不了"'):
            with self.subTest(last):
                w = self.w = Screen()
                w.process = "excel.exe"
                w.kb = cell = w.put("B2", "edit")
                place = w.put("Name Box", "edit")
                self.start(['type "65"', "done"], ['click "Name Box"', 'type "C200"', "key enter", last], ["done"])
                self.task("把B2改成65")
                self.task("把C200改成80")
                w.on["ctrl+z"] = lambda: (setattr(w.st(cell), "value", ""), setattr(w.st(place), "value", "B2"))     # Excel goes to the cell it changes
                self.task("刚才那个不要了，回退")
                self.assertEqual((w.st(cell).value, w.keys.count("ctrl+z")), ("65", 0), self.said())
                self.finish()

    def test_the_name_of_the_cell_does_not_have_to_go(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        place, cell = w.put("Name Box", "edit"), w.put("A1", "edit")
        w.on["enter"] = lambda: (setattr(w, "kb", cell), setattr(w.st(cell), "name", "C200"))
        self.start(['click "Name Box"', 'type "C200"', "key enter", 'type "80"', "done"])
        self.task("把C200改成80")
        self.assertEqual((w.st(place).value, w.st(cell).value), ("C200", "80"))
        w.on["ctrl+z"] = lambda: setattr(w.st(cell), "value", "")          # and Excel stays in C200
        self.task("回退")
        self.assertEqual((w.st(cell).value, self.said()), ("", ["已回退上一步"]))

    def sheet(self, *plans, value=""):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = box = w.put("B2", "edit", value=value)
        self.start(*plans)
        return w, box

    def empties(self, w, box):
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", ""), w.events.note(0x800E, {1}, ("undo",)))

    def test_a_yes_in_the_words_of_the_request(self):
        for yes, hits in (("把它删了吧", ["删除"]), ("把旧稿删了吧", ["删除"]), ("把新稿删了吧", [])):
            with self.subTest(yes):
                w = self.w = Screen()
                w.put("旧稿", "item")
                w.put("删除")
                self.start(['confirm "删除旧稿"', 'click "删除"', "done"], ["done"], ["done"])
                self.say("把旧稿删掉")
                self.asked()
                self.say(yes)
                wait_for(lambda: self.a.idle() or len(self.model.sent) > 1)
                self.assertEqual(w.hits, hits)
                self.finish()

    def test_what_was_through_when_they_stopped_it_is_not_pressed_again(self):
        """Bold was taken back, and then came "停". The next "回退" pressed Undo twenty-five times: all that was done before."""
        w = self.w = Screen()
        w.kb = w.put("正文", "edit", value="你好")
        self.start(["key ctrl+b", "done"])
        self.task("把这几个字加粗，谢谢")
        w.on["ctrl+z"] = lambda: self.a.stop()
        self.task("回退")
        self.task("回退")
        self.assertEqual((w.keys, "看不出" in self.said()[-1]), (["ctrl+b", "ctrl+z"], True))
        self.task("回退")                                       # and that was all there is
        self.assertEqual((w.keys, self.said()[-1]), (["ctrl+b", "ctrl+z"], "没有可以回退的了"))

    def test_nor_when_it_can_be_seen_that_it_is_gone(self):
        w, box = self.sheet(['type "八十五分"', "done"])
        self.task("把第二行的分数填成八十五分")
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", ""), self.a.stop())
        self.task("回退")
        self.task("回退")
        self.assertEqual((w.keys, self.said(), len(self.model.sent)), (["ctrl+z"], ["已回退上一步"], 1))

    def test_what_cannot_be_seen_any_more_is_not_all_taken_back(self):
        """Three boxes, one Ctrl+Z, "停", and the window shows another page now: two of them are still filled."""
        w, box = self.sheet(['type "张三\\t李四\\t王五\\t"', "done"], ["done"])
        self.task("第一行填张三、李四、王五，谢谢")
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", "张三\t李四\t"), self.a.stop())
        self.task("回退")
        w.st(box).value = ""
        self.undoes()
        self.task("回退")
        self.assertNotIn("已回退上一步", self.said())
        self.assertIn("`key ctrl+z` was pressed 1 time(s)", self.model.last)

    def test_what_is_left_of_an_undo_that_was_stopped(self):
        w, box = self.sheet(['type "张三\\t李四\\t王五\\t"', "done"])
        self.task("第一行填张三、李四、王五，谢谢")
        left = ["", "张三\t", "张三\t李四\t"]
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", left.pop()), len(left) == 2 and self.a.stop())
        self.task("回退")
        self.assertEqual(w.keys, ["ctrl+z"])
        self.task("回退")
        self.assertEqual((w.st(box).value, w.keys, self.said()), ("", ["ctrl+z"] * 3, ["已回退上一步"]))

    def test_an_undo_by_the_model_that_was_stopped_half_way(self):
        w = self.w = Screen()
        w.kb = w.put("正文", "edit", value="你好")
        for n in ("插图", "水印"):
            w.put(n)
            w.does[n] = lambda: w.events.note(0x800E, {1}, ("drawn",))
        self.start(['click "插图"', 'type "图一"', 'click "水印"', "done"], ["key ctrl+z", 0.5, "key ctrl+z", "done"], ["done"])
        self.assertEqual(self.task("插一张图，再加个水印"), "done")
        self.assertEqual(len(self.model.sent), 1)
        w.st(w.kb).value = ""                                  # what was typed is out of sight, so the model has to do it
        self.say("回退")
        wait_for(lambda: "ctrl+z" in w.keys)
        self.say("停")
        self.settled()
        self.task("回退")
        self.assertIn("`key ctrl+z` was pressed 1 time(s) for it before the user stopped that", self.model.last)

    def test_one_step_more_while_the_first_is_still_being_taken_back(self):
        w, box = self.sheet(['type "甲方"', "done"], ['type "乙方"', "done"])
        self.task("在第二行填甲方，谢谢")
        self.task("再在后面填上乙方，谢谢")
        left = ["", "甲方"]
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", left.pop()), len(left) == 1 and self.say("再回退一步"))
        self.say("回退")
        wait_for(lambda: len(self.said()) == 2)
        self.settled()
        self.assertEqual((w.st(box).value, w.keys, self.said()), ("", ["ctrl+z"] * 2, ["已回退上一步"] * 2))

    def test_what_a_sheet_makes_of_it_is_what_was_typed(self):
        for typed, shown in (("=SUM(B3:B9)", "128"), ("0.5", "50%"), ("1234.5", "¥1,234.50"), ("2025-3-2", "2025/3/2"), ("85", "85")):
            with self.subTest(typed):
                w, box = self.sheet([f'type "{typed}"', "done"], ["done"])
                w.on["text"] = lambda: setattr(w.st(box), "value", shown)
                self.task("把第二行填上，谢谢")
                n = len(self.model.sent)
                self.empties(w, box)
                self.task("回退")
                self.assertEqual((w.keys, self.said(), len(self.model.sent)), (["ctrl+z"], ["已回退上一步"], n))
                self.finish()

    def test_but_another_number_in_its_place_is_somebody_elses(self):
        w, box = self.sheet(['type "0.5"', "done"], ["done"])
        self.task("把第二行填上，谢谢")
        w.st(box).value = "70%"                                # the person has typed there since
        self.undoes()
        self.task("回退")
        self.assertEqual(w.keys, [])

    def test_looking_something_up_changes_nothing(self):
        for look in ("帮我在 Excel 里看一下合计是多少", "在 Excel 里帮我查一下合计是多少，告诉我", "打开第二张表看看合计是多少"):
            with self.subTest(look):
                w, box = self.sheet(['type "八十五分"', "done"], ['click "第二张表"', 'say "合计是128"', "done"], ["done"])
                w.put("第二张表")
                w.does["第二张表"] = lambda: w.events.note(0x8006, {1}, ("selection",))
                self.task("把第二行的分数填成八十五分")
                self.assertEqual(self.task(look), "done")
                self.empties(w, box)
                self.task("把刚才的修改撤销")
                self.assertEqual((w.keys, self.said()[-1]), (["ctrl+z"], "已回退上一步"))
                self.finish()

    def test_looking_something_up_and_then_changing_it_is_a_change(self):
        w, box = self.sheet(['type "八十五分"', "done"], ['type "六十六"', "done"])
        self.task("把第二行的分数填成八十五分")
        self.task("在 Excel 里看一下B2是多少然后在后面加上六十六")
        w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "八十五分")
        self.task("回退")
        self.assertEqual((w.st(box).value, self.said()), ("八十五分", ["已回退上一步"]))

    def test_the_last_change_is_not_forgotten_over_seven_questions(self):
        w, box = self.sheet(['type "八十五分"', "done"], *[['say "合计是128"', "done"]] * 7)
        self.task("把第二行的分数填成八十五分")
        for _ in range(7):
            self.task("在 Excel 里看一下合计是多少")
        self.empties(w, box)
        self.task("把刚才的修改撤销")
        self.assertEqual((w.keys, self.said()[-1]), (["ctrl+z"], "已回退上一步"))

    def test_what_was_sent_stands_before_what_was_done_earlier(self):
        """They want the message back. What was taken back was the number in the sheet, and it said that all was well."""
        for between in ("", "在 Excel 里看一下合计是多少"):
            with self.subTest(between):
                w, box = self.sheet(['type "八十五分"', "done"], ['type "明天见"', "key enter", "done"], ['say "合计是128"', "done"])
                self.task("把第二行的分数填成八十五分")
                w.open(2, "小李", ("输入消息", "edit"), process="weixin.exe")
                w.kb = chat = w.holds[2][0]
                w.on["enter"] = lambda: setattr(w.st(chat), "value", "")
                self.say("给小李回一句明天见")
                self.asked()
                self.say("确认发送")
                self.settled()
                self.empties(w, box)
                if between:
                    self.task(between)
                for _ in range(2):
                    self.task("回退")
                    self.assertEqual((w.st(box).value, self.said()[-1]), ("八十五分", "已经发出去了，撤销收不回来"))
                self.task("再回退一步")                        # they know, and mean the one before
                self.assertEqual((w.st(box).value, self.said()[-1]), ("", "已回退上一步"))
                self.finish()

    def test_not_wanted_any_more_is_not_that_the_undo_was_wrong(self):
        w, box = self.wrote("今天很好")
        self.task("输入明天见")
        left = ["", "今天很好"]
        w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
        self.task("回退")
        self.task("刚才那行不要了回退")
        self.assertEqual((w.st(box).value, self.model.sent), ("", []))

    def test_that_it_was_wrong_is_enough_by_itself(self):
        for text, told in (("撤错了", "The user did not want that: put it back"), ("不该撤的", "The user did not want that: put it back"), ("撤多了", "this was too much")):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                self.undoes(lambda: setattr(w.st(box), "value", ""))
                self.task("回退")
                self.task(text)
                self.assertIn('to take back "输入今天很好" (type "今天很好")', self.model.last)
                self.assertIn(told, self.model.last)
                self.assertEqual(self.of("unclear"), [])
                self.finish()

    def test_nothing_was_taken_back_that_could_be_put_back(self):
        w = self.w = Screen()
        w.kb = w.put("正文", "edit")
        self.start(["done"], ["done"])
        self.task("最大化")
        self.task("回退")
        self.assertIn("没有要回退的", self.said()[-1])
        self.task("撤错了")
        self.assertEqual([m for m in self.model.sent if "ctrl+y" in m[-1]["content"]], [])

    def test_somebody_elses_paper_that_came_back(self):
        for text in ("老师改的作业退回去了", "我昨天写的方案撤回了"):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                self.task(text)
                self.assertEqual((w.keys, w.st(box).value), ([], "今天很好"))
                self.finish()

    def test_never_mind_before_it_began_is_not_about_the_one_before(self):
        w, box = self.wrote("今天很好")
        w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "")
        self.say("新建三个文件夹")
        self.assertTrue(self.a._held)                          # it waits for the names
        self.say("算了，撤回")
        self.settled()
        self.assertEqual((w.st(box).value, w.keys), ("今天很好", []), self.said())

    def test_a_single_digit_that_still_stands_there_is_not_gone(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = cell = w.put("B2", "edit")
        other = w.put("D4", "edit")
        self.start(['type "5"', "done"])
        self.task("把B2改成5")
        w.st(other).value = "手写的"                             # the person goes on by hand
        w.on["ctrl+z"] = lambda: setattr(w.st(other), "value", "")
        self.task("刚才的修改不要了，回退")
        self.assertEqual(w.st(cell).value, "5")
        self.assertNotIn("已回退上一步", self.said())

    def test_what_undo_does_not_take_back_is_not_answered_with_undo(self):
        for text, plan in (("保存", None), ("翻到下一页", ["key pagedown", "done"])):
            with self.subTest(text):
                w = self.w = Screen()
                w.kb = w.put("正文", "edit", value="这一段是我自己写的")
                self.start(*([plan] if plan else []), ["done"])
                self.assertEqual(self.task(text), "done")
                self.task("撤销刚才的操作")
                self.assertNotIn("ctrl+z", w.keys)
                self.assertNotIn("start with 1 × `key ctrl+z`", self.model.last if self.model.sent else "")
                self.finish()

    def test_what_undo_does_not_reach_is_said(self):
        for text, plan, word in (("把B2改成65，然后保存", ['type "65"', "key ctrl+s", "done"], "存"), ("给张三回一句明天见", ['type "明天见"', "key enter", "done"], "发")):
            with self.subTest(text):
                w = self.w = Screen()
                w.kb = box = w.put("输入", "edit")
                w.process = "excel.exe" if word == "存" else "weixin.exe"
                w.on["enter"] = lambda: (w.put("明天见", "text"), setattr(w.st(box), "value", ""))
                self.start(plan)
                self.say(text)
                if word == "发":
                    self.asked()
                    self.say("确认发送")
                self.settled()
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "")
                self.task("刚才那个不要了，回退")
                self.assertIn(word, self.said()[-1])           # the file still has it; the message is with the other person
                self.finish()

    def test_what_was_deleted_for_good_does_not_come_back(self):
        """Undo knows nothing of it, and takes back what was done in that folder before: that was somebody's own."""
        for text, by_us in (("刚才的操作撤销掉", True), ("把永久删除的那个文件恢复回来", False), ("撤销刚才删掉的旧稿", False)):
            with self.subTest(text):
                w = self.w = Screen()
                w.classes[1], w.process = "CabinetWClass", "explorer.exe"
                w.kb = file = w.put("旧稿.txt", "item")
                file.state = "[selected]"
                w.on["shift+delete"] = lambda w=w, file=file: w.holds[1].remove(file)
                w.on["ctrl+z"] = lambda: self.fail("that was the person's own")
                self.start(["key shift+delete", "done"], ['say "收不回来了"', "done"])
                self.a.executor.control.ask = lambda *a: True
                self.assertEqual(self.task("把旧稿永久删除"), "done")
                self.assertIn("shift+delete", w.keys)
                told = len(self.model.sent)
                self.task(text)
                self.assertNotIn("ctrl+z", w.keys)
                self.assertNotIn("已回退上一步", self.said())
                if by_us:
                    self.assertEqual((self.said()[-1], len(self.model.sent)), ("那一步没法撤销，收不回来了", told))
                else:
                    self.assertIn("no Undo gets back", self.model.last)
                self.finish()

    def test_which_commands_are_lost(self):
        from spacedive.rollback import lost
        F, gone = "explorer.exe", ("key", "shift+delete", "explorer.exe")
        for did, want in (([gone], "all"), ([("click", "旧稿.txt", F), gone, ("click", "是(Y)", F)], "all"), ([gone, ("key", "enter", F)], "all"),
                          ([gone, ("click", "否(N)", F)], ""), ([gone, ("key", "esc", F)], ""), ([("key", "shift+delete", "winword.exe")], ""),
                          ([("key", "f2", F), ("type", "合同", F), gone, ("key", "enter", F)], "some"), ([("key", "delete", F), gone], "some"), ([("key", "delete", F)], ""), ([], "")):
            self.assertEqual(lost(did), want, did)

    def test_as_it_was_is_not_about_the_settings(self):
        for text in ("恢复成原来的", "还原成原来的"):
            with self.subTest(text):
                self.wrote("今天很好")
                self.a.cfg.action_speed = "fast"
                self.task(text)
                self.assertEqual((self.a.cfg.action_speed, self.of("setting")), ("fast", []))
                self.finish()

    def test_an_undo_that_was_cut_short_is_not_told_as_carried_out(self):
        w = self.w = Screen()
        w.process = "excel.exe"
        w.kb = box = w.put("A4", "edit")
        self.start(['type "甲\\t乙\\t丙"', "done"], ["done"])
        self.task("在第四行填上甲、乙、丙")
        left = ["", "甲\t", "甲\t乙\t"]
        w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", left.pop() if left else ""), len(left) == 2 and self.say("不对，是上面那行"))
        self.task("回退")
        self.assertEqual((w.keys, w.st(box).value), (["ctrl+z"], "甲\t乙\t"))
        self.assertNotIn('"回退" and it has been carried out', self.model.last)

    def test_how_far_a_bare_undo_goes(self):
        """One Ctrl+Z, except where the system knows smaller steps than a person does (`system.undo_reach`)."""
        self.assertIsNone(system.undo_reach)
        for far, keys, end in ((None, 1, "明天见"), (("", ""), 1, "明天见"), (("one", "只退了一步"), 1, "只退了一步"), (("none", "什么都没撤销"), 0, "什么都没撤销"),
                               (("all", ""), 1, "已回退上一步")):
            with self.subTest(far):
                w, box = self.wrote("明天见")
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", "")
                with patch.object(system, "undo_reach", far and (lambda *a: far)):
                    self.task("撤销")
                self.assertEqual(w.keys, ["ctrl+z"] * keys)
                self.assertEqual((self.said() or ["明天见"])[-1], end)
                self.assertEqual("rollback" in self.heard_as(), far == ("all", ""))
                self.finish()

    def two_cells(self, *plans):
        """"甲" and "乙" were written, and Undo takes back what is newest, whoever made it."""
        w, self.stack = Screen(), []
        self.w = w
        w.process = "excel.exe"
        w.kb = box = w.put("A1", "edit", value="")
        self.theirs = w.put("C9", "edit", value="")
        self.start(['type "甲\\t乙"', "done"], *plans)
        self.task("在第一行填上甲和乙")
        self.stack += [lambda: setattr(w.st(box), "value", ""), lambda: setattr(w.st(box), "value", "甲\t")]
        w.on["ctrl+z"] = lambda: (self.stack.pop()() if self.stack else None, w.events.note(0x800E, {1}, ("undo",)))
        return w, box

    def by_hand(self):
        """They write in another cell, themselves."""
        self.w.st(self.theirs).value = "补考"
        self.stack.append(lambda: setattr(self.w.st(self.theirs), "value", ""))
        time.sleep(0.02)
        actions.person.last = time.monotonic()

    def test_what_they_have_done_since_is_not_taken_back_with_it(self):
        """"撤销刚才的操作" pressed Undo as often as the request had made changes, and the first to go was a name they had changed themselves."""
        w, _ = self.two_cells(['fail "x"'])
        actions.person.last = time.monotonic()                 # (the Return that sent the request is none)
        self.a._last["began"] = time.monotonic()
        self.assertEqual(self.task("撤销刚才的操作"), "done")
        self.assertEqual(w.keys, ["ctrl+z"] * 2)
        self.finish()
        w, _ = self.two_cells(['fail "x"'], ['fail "x"'])
        self.a._last["began"] -= 1
        self.by_hand()
        for _ in range(2):                                     # (and not at the second try either)
            self.task("撤销刚才的操作")
            self.assertEqual((w.keys, w.st(self.theirs).value), ([], "补考"))
            self.assertIn("used mouse or keyboard themselves", self.model.last)
            self.assertNotIn("in one reply", self.model.last)

    def test_what_they_did_in_another_window_leaves_the_quick_way(self):
        """They clicked into a chat, wrote two words there and came back: "撤销刚才的操作" went to the model, for seconds."""
        for where, key, quick in ((2, False, True), (2, True, True), (3, False, True), (1, 0x1B, True),          # (Escape twice is how they stop us, and leaves nothing for Undo)
                                  (1, True, False), (1, False, False), (4, True, False), (5, False, False), (0, True, False)):
            with self.subTest(where=where, key=key):
                w = self.w = Screen()
                for hwnd, name, cls, program in ((1, "资料", "CabinetWClass", "explorer.exe"), (2, "张三", "Main", "weixin.exe"),
                                                 (3, "", "Shell_TrayWnd", "explorer.exe"), (4, "照片", "CabinetWClass", "explorer.exe"),
                                                 (5, "Program Manager", "Progman", "explorer.exe")):
                    w.names[hwnd], w.classes[hwnd], w.procs[hwnd] = name, cls, program
                w.kb = box = w.put("名称", "edit", value="")
                w.on["ctrl+z"] = lambda: (setattr(w.st(box), "value", ""), w.events.note(0x800E, {1}, ("undo",)))  # noqa: B023
                self.start(['type "合同"', "done"], ['fail "x"'])
                self.task("把这个文件夹改成合同")
                self.a._last["began"] -= 1
                with patch.object(person, "_under_pointer", lambda: where), patch.object(person.user32, "GetForegroundWindow", lambda: where, create=True), \
                        patch.object(person, "_ours", lambda h: False):
                    actions.person.heard_key(0x1B if key == 0x1B else 0x41) if key else (actions.person.heard_mouse(0x1, 0), actions.person.heard_mouse(0x2, 0))
                self.assertGreater(actions.person.last, 0)
                self.task("撤销刚才的操作")
                self.assertEqual((w.keys.count("ctrl+z"), len(self.model.sent)), (1, 1) if quick else (0, 2))
                self.finish()

    def test_a_name_they_are_just_writing_is_not_thrown_away(self):
        """Escape is for a name box that a task of ours left open, not for theirs."""
        for theirs in (False, True):
            with self.subTest(theirs):
                w = self.w = Screen()
                w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
                w.kb = w.put("名称", "edit", value="")
                self.start(['type "合同"', "done"], ['fail "x"'])
                self.task("把这个文件夹改成合同")
                self.a._last["began"] -= 1
                if theirs:
                    actions.person.last = time.monotonic()
                self.task("撤销刚才的操作")
                self.assertEqual("esc" in w.keys, not theirs)
                self.finish()

    def test_with_a_change_of_theirs_on_top_the_old_values_are_written_back_by_hand(self):
        """It pressed Ctrl+Z, saw theirs go, put it back, tried again, and in the end asked them what the three numbers had been."""
        for words in ("撤销刚才的操作", "你刚才改的那两个数量撤回去"):
            for whole in (True, False):
                with self.subTest((words, whole)):
                    w, _ = self.two_cells(['fail "x"'])
                    rec = self.a._last
                    rec["began"] -= 1
                    rec["was"] = {(1, "库存", "C2"): "38"} | ({(1, "库存", "D2"): ""} if whole else {})
                    self.by_hand()
                    self.typed = True
                    self.task(words)
                    self.typed = False
                    self.assertIn("""What stood there before (sheet '库存'): C2="38\"""" + ("; nothing in D2." if whole else "."), self.model.last)
                    self.assertEqual(("press no `key ctrl+z`" in self.model.last, "press it one at a time" in self.model.last), (whole, not whole))
                    self.finish()

    def test_what_they_do_in_the_middle_of_a_taking_back_stays(self):
        """They clicked and renamed a file after the first of four. "继续", and Undo went on into that."""
        for moment in (0.0, 0.4):                              # (so early that it is not taken for a takeover, or later: then it stands still)
            with self.subTest(moment):
                w, _ = self.two_cells(['fail "x"'], ['fail "x"'])
                undo = w.on["ctrl+z"]
                w.on["ctrl+z"] = lambda: (undo(), time.sleep(moment), self.by_hand(), w.on.update({"ctrl+z": undo}))
                self.say("撤销刚才的操作")
                if moment:
                    wait_for(lambda: self.a.control.in_pause)
                    self.say("继续")
                self.settled()
                self.assertEqual((w.keys, w.st(self.theirs).value), (["ctrl+z"], "补考"))
                self.assertIn("`key ctrl+z` was pressed 1 time(s)", self.model.last)
                self.assertIn("used mouse or keyboard themselves", self.model.last)
                self.task("撤销刚才的操作")                      # what is left would walk into it as well
                self.assertEqual((w.keys, w.st(self.theirs).value), (["ctrl+z"], "补考"))
                self.finish()

    def test_what_they_do_elsewhere_in_the_middle_of_a_taking_back_is_not_in_its_way(self):
        """They answered in a chat after the first of two and said "继续": the rest went to the model, and so did every later try."""
        for where, chat, keys in ((2, True, 2), (2, False, 2), (1, True, 1)):          # (the chat is in front then, or Excel is again; or they clicked in Excel too)
            with self.subTest(where=where, chat=chat):
                w, box = self.two_cells(['fail "x"'])
                w.names[2], w.classes[2], w.procs[2] = "张三", "Main", "weixin.exe"
                undo = w.on["ctrl+z"]

                def first():
                    undo()                                     # noqa: B023
                    w.on["ctrl+z"] = undo                      # noqa: B023
                    time.sleep(0.4)
                    actions.person.heard_mouse(0x1, 0), actions.person.heard_mouse(0x2, 0)
                    w.fg = 2 if chat else 1                    # noqa: B023
                w.on["ctrl+z"] = first
                with patch.object(person, "_under_pointer", lambda: where), patch.object(person, "_ours", lambda h: False):      # noqa: B023
                    self.say("撤销刚才的操作")
                    wait_for(lambda: self.a.control.in_pause)
                    self.say("继续")
                    self.settled()
                self.assertEqual((w.keys, w.st(box).value, len(self.model.sent)), (["ctrl+z"] * keys, "" if keys == 2 else "甲\t", 3 - keys))
                self.finish()

    def test_how_far_it_goes_is_asked_from_where_the_request_began(self):
        """It asked in the middle, they renamed a file by hand and answered. A bare "撤销" took back their name with all the rest."""
        for between, plan in (("刘洋", ['type "刘洋"', "done"]), ("把书翻到第四十七页", ["pass"])):          # (the second is for somebody else)
            with self.subTest(between):
                w = self.w = Screen()
                w.kb = w.put("正文", "edit")
                self.start(['type "合同"', *(['ask "负责人是谁？"'] if between == "刘洋" else ["done"])], plan)
                self.task("在最下面再加一行合同，写上负责人")
                time.sleep(0.02)
                theirs = time.monotonic()
                self.task(between)
                self.assertEqual(len(self.model.sent), 2)
                asked = []
                with patch.object(system, "undo_reach", lambda last, began, over, front: asked.append(began) or ("", "")):
                    self.task("撤销")
                self.assertEqual([began < theirs for began in asked], [True])
                self.finish()

    def test_one_more_step_back(self):
        for text in ("再回退一步", "再撤回一次", "再退一步"):
            with self.subTest(text):
                w, box = self.wrote("今天很好")
                self.task("输入明天见")
                left = ["", "今天很好"]
                w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
                self.task("回退")
                self.a._heard_at -= 7
                self.task(text)
                self.assertEqual((w.st(box).value, w.keys), ("", ["ctrl+z"] * 2), self.heard_as())
                self.finish()

    def test_what_came_to_nothing_is_not_in_the_way_of_the_next_undo(self):
        w = self.w = Screen()
        w.kb = box = w.put("正文", "edit")
        self.start(['fail "没有叫合同的一行"'])
        self.task("输入今天很好")
        self.assertEqual(self.task("把合同那行改成明天见"), "fail")
        self.task("输入明天见")
        left = ["", "今天很好"]
        w.on["ctrl+z"] = lambda: setattr(w.st(box), "value", left.pop() if left else "")
        self.task("回退")
        self.task("回退")
        self.assertEqual((w.st(box).value, self.said()[-1]), ("", "已回退上一步"))

    def test_a_program_that_was_opened_is_the_last_thing_too(self):
        """"撤销刚才的操作" after "打开计算器" is not about the score that was filled in before."""
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        b2 = w.kb = w.put("B2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ["done"])
        w.on["ctrl+z"] = lambda: (setattr(w.st(b2), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("把第二行的分数填成八十五分")
        self.assertEqual(self.task("打开计算器"), "done")
        self.task("撤销刚才的操作")
        self.assertEqual(w.st(b2).value, "八十五分\n")

    def test_what_was_so_already_is_the_last_thing_too(self):
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        b2 = w.kb = w.put("B2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ['say "标题已经是周报了，没有改"', "done"], ["done"])
        w.on["ctrl+z"] = lambda: (setattr(w.st(b2), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("把第二行的分数填成八十五分")
        self.task("把标题改成周报")
        self.task("刚才那个不要了，撤回")
        self.assertEqual(w.st(b2).value, "八十五分\n")

    def test_what_had_not_begun_yet_is_the_last_thing_too(self):
        """"新建三个文件夹" waits a moment for the names. "算了，回退" is about that."""
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        b2 = w.kb = w.put("B2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ["done"])
        w.on["ctrl+z"] = lambda: (setattr(w.st(b2), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("把第二行的分数填成八十五分")
        self.say("新建三个文件夹")
        self.say("算了，回退")
        self.settled()
        self.assertEqual(w.st(b2).value, "八十五分\n")

    def test_it_is_not_said_to_be_undone_while_it_still_stands_there(self):
        """B2 was set to 5. Then they wrote in C2 themselves, and that is what Undo took back."""
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        b2 = w.kb = w.put("B2", "edit", value="")
        c2 = w.put("C2", "edit", value="")
        self.start(['type "5\\n"', "done"], ["done"])
        self.task("把第二行的分数填成5")
        w.st(c2).value = "补考"
        w.on["ctrl+z"] = lambda: (setattr(w.st(c2 if w.st(c2).value else b2), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("撤销刚才的操作")
        self.assertFalse(w.st(b2).value and "已回退上一步" in self.said(), (w.st(b2).value, w.st(c2).value, self.said()))

    def test_what_never_arrived_is_not_said_to_be_undone(self):
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        b2 = w.kb = w.put("B2", "edit", value="")
        c2 = w.put("C2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ['fail "写不进去，表格是只读的"'], ["done"])
        w.st(c2).value, w.swallow = "补考", True
        self.task("把第二行的分数填成八十五分")
        w.on["ctrl+z"] = lambda: (setattr(w.st(c2), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("算了，撤回")
        self.assertFalse(not w.st(c2).value and "已回退上一步" in self.said(), "their own word is gone, and it says that its own is")

    def test_asking_once_more_is_about_the_same_task(self):
        """Nothing came of the first Undo, and it said so. They ask again: only the second task is to go."""
        w = self.w = Screen()
        title, body = w.put("标题", "edit", value=""), w.put("正文", "edit", value="")
        self.start(['click "标题"', 'type "周报"', "done"], ['click "正文"', 'type "今天很好"', "done"], ["done"])
        self.task("把标题填成周报")
        self.task("把正文填成今天很好")
        self.task("撤销刚才的操作")                              # the program was busy: Ctrl+Z did nothing
        self.assertIn("看不出", self.said()[-1])
        w.on["ctrl+z"] = lambda: (setattr(w.st(body if w.st(body).value else title), "value", ""), w.events.note(0x800E, {1}, ("undo",)))
        self.task("撤销刚才的操作")
        self.assertEqual((w.st(title).value, w.st(body).value), ("周报", ""))

    def test_a_list_said_in_two_breaths_is_one_thing_to_take_back(self):
        w, stack = Screen(), []
        self.w = w
        w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"

        def new():
            item, box = w.put("新建文件夹", "item"), w.put("名称", "edit", value="")
            w.kb = box
            stack.append(lambda: w.gone(item))

            def enter():
                if w.kb is box:
                    w.st(item).name, w.kb = w.st(box).value, item
                    stack.append(lambda: setattr(w.st(item), "name", "新建文件夹"))
                    w.gone(box)
            w.on["enter"] = enter
            w.events.note(0x8000, {1}, ("new",))

        w.on["ctrl+shift+n"] = new
        w.on["ctrl+z"] = lambda: (stack.pop()() if stack else None, w.events.note(0x800E, {1}, ("undo",)))
        self.start(["done"])
        self.say("新建四个文件夹，分别叫一月、二月")
        self.settled()
        self.say("三月、四月")
        self.settled()
        there = lambda: [w.st(e).name for e in w.holds[1] if e.kind == "item" and w.st(e).alive]  # noqa: E731
        self.assertEqual(there(), ["一月", "二月", "三月", "四月"])
        self.task("撤销刚才的操作")
        self.assertEqual((there(), self.said()), ([], ["已回退上一步"]))

    def test_an_undo_that_showed_nothing_has_not_been_carried_out(self):
        w = self.w = Screen()
        w.process, w.names[1] = "excel.exe", "进度.xlsx - Excel"
        w.kb = w.put("B2", "edit", value="")
        self.start(['type "八十五分\\n"', "done"], ["done"])
        self.task("把第二行的分数填成八十五分")
        self.task("撤销刚才的操作")                              # Ctrl+Z does nothing
        self.assertIn("看不出", self.said()[-1])
        self.task("不行，没退回去")
        self.assertNotIn("has been carried out", self.model.last)
        self.assertIn("八十五分", self.model.last.split("Task:")[0])     # what is to be taken back


class ByItsName(Scene):
    """What the app does by itself, without the model, with a thing that somebody names."""

    def having(self, *windows):
        w = self.w = Screen()
        for h, (title, program) in enumerate(windows, 1):
            w.names[h], w.procs[h], w.holds[h] = title, program, []
        self.start(["done"])
        w.on["alt+f4"] = w.on["ctrl+w"] = lambda: w.close(w.fg)
        return w

    def test_a_file_on_the_desktop_is_opened_and_not_only_selected(self):
        w = self.having(("Program Manager", "explorer.exe"))
        w.classes[1] = "Progman"
        w.put("年终总结.docx", "item", selected=False)
        w.does["年终总结.docx"] = lambda: w.open(2, "年终总结.docx - Word", "正文", process="winword.exe")
        self.assertEqual(self.task("打开年终总结"), "done")
        self.assertEqual(([x[1] for x in w.log if isinstance(x, tuple) and x[0] == "left"], self.model.sent), ([2], []))

    def test_a_page_is_closed_and_the_other_pages_stay(self):
        w = self.having(("论文.docx - Word", "winword.exe"), ("哔哩哔哩 干杯~-bilibili - Google Chrome", "chrome.exe"), ("GitHub - Google Chrome", "chrome.exe"))
        self.task("关闭GitHub")
        self.assertEqual((w.keys, sorted(w.names)), (["ctrl+w"], [1, 2]))
        self.task("关闭B站")
        self.assertEqual((w.keys, sorted(w.names)), (["ctrl+w"] * 2, [1]))
        w.names[4], w.procs[4], w.holds[4] = "知乎 - Google Chrome", "chrome.exe", []
        self.task("关闭谷歌浏览器")
        self.assertEqual(w.keys, ["ctrl+w"] * 2 + ["alt+f4"])

    def test_a_document_is_not_closed_for_another_one(self):
        w = self.having(("App", "app.exe"), ("报告二稿.docx - Word", "winword.exe"))
        self.task("关闭报告")
        self.assertEqual((w.keys, len(self.model.sent)), ([], 1))

    def test_what_is_done_already_is_not_undone(self):
        w = self.having(("某某的主页 - Google Chrome", "chrome.exe"))
        w.put("已关注")
        self.task("点击关注")
        self.assertEqual((w.hits, len(self.model.sent)), ([], 1))
        self.a.executor.new_batch()
        out = self.a.executor.run(parse('click "关注"'), self.a.executor.look())
        self.assertEqual((out.status, out.note), ("missing", 'There is no "关注" on screen. It says "已关注": that is already done.'))


class TheRightWindow(Scene):
    def starting(self, secs, *first, **cfg):
        """记事本 needs `secs` to come up; `first` happens 0.2 s after it was started."""
        w = self.w = Screen()
        w.put("页")
        self.start(**cfg)

        def launch(name):
            for do in first:
                later(self, 0.2, do)
            later(self, secs, lambda: (w.open(8, "无标题 - 记事本", ("正文", "edit"), process="notepad.exe"), setattr(w, "kb", w.holds[8][0])))
            return True

        self.a.executor.launcher.launch = launch
        return w

    def test_what_comes_up_meanwhile_is_not_what_was_opened(self):
        def chat():
            w.open(7, "老板", ("输入", "edit"), process="weixin.exe")
            w.kb = w.holds[7][0]

        w = self.starting(1.2, chat)
        self.assertEqual(self.task("打开记事本，然后写上密码是八八六六"), "done")
        self.assertEqual([w.title(h) for h, _ in w.typed], ["无标题 - 记事本"])

    def test_nor_is_an_old_window_that_comes_to_the_front(self):
        w = self.starting(1.2, lambda: (setattr(w, "fg", 6), w.events.note(3, {6}, ("front",))))
        w.names[6], w.procs[6], w.holds[6] = "论文终稿.docx - Word", "winword.exe", []
        self.task("打开记事本，然后写上今天很好")
        self.assertEqual([w.title(h) for h, _ in w.typed], ["无标题 - 记事本"])

    def test_a_program_that_shows_something_else_in_its_title(self):
        w = self.w = Screen()
        self.start(apps={"网易云音乐": "cloudmusic.exe"})
        self.a.executor.launcher.launch = lambda name: w.open(8, "晴天 - 周杰伦", process="cloudmusic.exe") or True
        t = time.monotonic()
        self.assertEqual(self.task("打开网易云音乐"), "done")
        self.assertEqual((w.fg, self.model.sent), (8, []))
        self.assertLess(time.monotonic() - t, 3)

    def test_a_folder_that_is_in_front_already(self):
        w = self.w = Screen()
        folder = os.path.dirname(os.path.abspath(__file__))
        w.names[1], w.procs[1] = "tests - 文件资源管理器", "explorer.exe"
        self.start([f'open "{folder}"', "done"])
        self.a.executor.launcher.launch = lambda name: True
        t = time.monotonic()
        self.assertEqual(self.task("把测试的那个文件夹打开看看"), "done")
        self.assertLess(time.monotonic() - t, 3)

    def test_a_name_that_is_not_there_is_given_up_soon_after_a_shortcut(self):
        """The reply after it is written on a fresh look: nothing of ours is on its way any more."""
        self.start(['click "没有的按钮"'], ["done"])
        L = self.a.executor.launcher
        bare, L.launch = L.launch, lambda name: bare(name) and [self.w.put(n) for n in "一二三四"]
        t = time.monotonic()
        self.task("打开记事本，然后帮我把格式改成竖排")
        self.assertEqual(len(self.model.sent), 2)
        self.assertLess(time.monotonic() - t, 1.6)


if __name__ == "__main__":
    unittest.main(verbosity=1)
