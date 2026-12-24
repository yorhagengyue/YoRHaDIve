"""Listening: what a sentence is taken for, when it is over, and what is left of it.

    python tests/test_listening.py            all of it, offline: no microphone, no model
    python tests/test_listening.py --score    the corpus scores and what went wrong in the "dev" part

listening_corpus.jsonl has one utterance per line, with the moment it was said in (fields of routing.Ctx)
and the decisions that would be right. The lines marked "held" were written first and not looked at while
the rules were written. Keep it that way: add what you learn from a miss as new "dev" lines.
"""
from __future__ import annotations

import io
import json
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from math import inf
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spacedive import stt_worker as W  # noqa: E402
from spacedive.config import Config  # noqa: E402
from spacedive.dialogue import (announces_more, continues, dictation, ending, fix_names, is_order, join, patience,  # noqa: E402
                                repair, slip)
from spacedive import routing  # noqa: E402
from spacedive.routing import decide, on_partial  # noqa: E402
from spacedive.stt import Stt  # noqa: E402

ROWS = [json.loads(line) for line in (Path(__file__).with_name("listening_corpus.jsonl")).read_text(encoding="utf-8").splitlines()]
QUIET = {"backchannel", "not_for_me"}
ROOM = Config(ignore_chatter=True)            # the filter for what people say to each other is on; without it: test_asking.py


def Ctx(**moment):  # noqa: N802
    return routing.Ctx(**{"settings": ROOM, **moment})


WORKING = Ctx(state="working")
ASKED = Ctx(state="confirm", question="发送给张三：明天开会", asked_s=2.0)


def moment(fields: dict) -> Ctx:
    fields = dict(fields)
    fields.pop("ignore_chatter", None)
    return Ctx(**{k: tuple(v) if isinstance(v, list) else v for k, v in fields.items()})


def right(row: dict, got) -> bool:
    want = set(row["expect"])
    if want & QUIET:
        want |= QUIET                              # both leave everything alone; they differ in what is shown
    return got.kind in want and row.get("is", got.text) == got.text and row.get("has", "") in got.text


def score(split: str) -> tuple[int, int, list]:
    rows = [r for r in ROWS if r["split"] == split]
    wrong = [(r, got) for r in rows if not right(r, got := decide(r["text"], moment(r["ctx"])))]
    return len(rows) - len(wrong), len(rows), wrong


class Corpus(unittest.TestCase):
    def test_size(self):
        held = sum(r["split"] == "held" for r in ROWS)
        self.assertGreaterEqual(len(ROWS), 250)
        self.assertGreaterEqual(held * 4, len(ROWS))
        self.assertEqual(len({r["id"] for r in ROWS}), len(ROWS))

    def test_dev(self):
        self.assertEqual([(r["text"], r["ctx"], got.kind, got.text) for r, got in score("dev")[2]], [])

    def test_held_out(self):
        good, total, _ = score("held")             # 125 of 130 when it was first scored; the 1.0.1 code got 47
        self.assertGreaterEqual(good / total, 0.94)

    def test_nothing_is_approved_or_stopped_by_mistake(self):
        for r in ROWS:
            got = decide(r["text"], moment(r["ctx"])).kind
            if got in ("confirm_yes", "stop", "rollback") and got not in r["expect"]:
                self.fail(f"{r['id']}: {got}")


class Decisions(unittest.TestCase):
    def check(self, ctx: Ctx, **kinds):
        for kind, lines in kinds.items():
            for text in lines.split("|"):
                with self.subTest(text=text, state=ctx.state):
                    self.assertIn(decide(text, ctx).kind, QUIET if kind == "ignored" else {kind})

    def test_other_people_cannot_approve(self):
        self.check(ASKED, confirm_yes="确认|确认发送|发吧|发送|好，发吧|好|可以|嗯，确认",
                   confirm_no="不发|取消|先别发|不要发送|别别别",
                   ignored="嗯|好的老师|好，我知道了，回头再说|对对对，我也这么觉得|他说好|他还没确认|吃饭了吗你们",
                   hold="等一下|等等，发给谁", correct="内容改成后天开会|发给李四", question="发给谁")
        late = Ctx(state="confirm", question=ASKED.question, asked_s=9.0)
        self.check(late, ignored="好|对|可以|嗯", confirm_yes="确认|发吧")
        between = Ctx(state="confirm", question=ASKED.question, asked_s=4.0, since_heard=1.0)
        self.check(between, ignored="好|对", confirm_yes="确认发送")        # somebody has been talking since the question
        long = Ctx(state="confirm", question=ASKED.question, asked_s=2.0, duration=3.2)
        self.check(long, ignored="好")
        faint = Ctx(state="confirm", question=ASKED.question, asked_s=2.0, confidence=-1.0)
        self.check(faint, unclear="确认|好")
        early = Ctx(state="confirm", question=ASKED.question, asked_s=0.1)
        self.check(early, ignored="好|确认")                               # said before anybody could have read it

    def test_the_action_named_has_to_be_the_one_asked_about(self):
        delete = Ctx(state="confirm", question="把 3 个文件移到回收站", asked_s=2.0)
        self.check(delete, confirm_yes="删吧|确认删除|确认", unclear="发吧|发送")
        self.assertEqual(decide("发吧，然后关掉微信", ASKED).text, "关掉微信")

    def test_a_nod_does_not_disturb_the_task(self):
        self.check(WORKING, ignored="嗯|嗯嗯|好的|对|谢谢|哦这样|停车场在哪里|停电了|听一下这个歌|定个时间吧|不要紧|别闹了|帮我接杯水",
                   stop="停|停停停|停下|算了|别弄了|不用了|够了|stop|please stop|你先停下来别动",
                   hold="等一下|等等|暂停|别别别|等一下，我接个电话|你点错地方了")

    def test_near_misses_of_a_stop_word_while_it_is_still_being_said(self):
        self.assertEqual(on_partial("停", True, WORKING).kind, "stop")
        self.assertEqual(on_partial("等一下", True, WORKING).kind, "hold")
        self.assertIsNone(on_partial("停", False, WORKING))
        for text in ("停车场", "停用", "听", "定", "停止共享屏幕", "取消订阅", "不要", "好"):
            self.assertIsNone(on_partial(text, True, WORKING), text)

    def test_changes_to_the_task(self):
        self.check(WORKING, replace="算了，还是打开计算器", correct="不对，是李四|不是左边，是右边|别点广告",
                   add="然后保存到桌面|再把字体调大|记得保存|名字叫周报", ignored="然后他就走了|不是，我没说你")
        self.assertEqual(decide("算了，还是打开计算器", WORKING).text, "打开计算器")
        self.assertEqual(decide("不对，是桌面", Ctx(since_task=5)).kind, "correct")

    def test_what_was_let_pass_can_still_be_done(self):
        got = decide("照做", Ctx(ignored="把会议改到三点"))
        self.assertEqual((got.kind, got.text), ("request", "把会议改到三点"))

    def test_the_other_half(self):
        ctx = Ctx(previous="打开记事本写上", since_heard=2.0, since_task=2.0)
        got = decide("今天天气很好", ctx)
        self.assertEqual((got.kind, got.text), ("continue_previous", "打开记事本写上今天天气很好"))
        self.assertEqual(decide("打开计算器", Ctx(previous="打开微信", since_heard=1.0)).kind, "request")

    def test_one_folder_does_not_wait_for_a_list(self):
        self.assertEqual(decide("新建一个文件夹").wait, 0)
        self.assertEqual(decide("打开第二个标签页").wait, 0)
        self.assertGreater(decide("新建八个文件夹").wait, 0)

    def test_a_settings_word_between_people(self):
        self.check(Ctx(), ignored="别问我", settings="以后别问我")


class Words(unittest.TestCase):
    def test_dictated_words_are_kept(self):
        for text in ("打开记事本写上我很抱歉，不是故意的", "给张三发消息，说我很抱歉，不是故意的", "输入这样做不对，错了要改",
                     "写上停，算了，不要了", "给老板发邮件说价格不含税，不是含税", "搜索怎么取消订阅", "把标题改成“不对，算了”"):
            with self.subTest(text=text):
                self.assertEqual(repair(text), text)
                got = decide(text)
                self.assertEqual((got.kind, got.text), ("request", text))
                self.assertEqual(decide(text, WORKING).kind, "add")
        self.assertEqual("我很抱歉，不是故意的", (t := "打开记事本写上我很抱歉，不是故意的")[dictation(t):])
        self.assertTrue(slip("告诉他我不去了，不对，是晚点去"))              # kept, and flagged for the model to read

    def test_restarts_outside_of_it_are_repaired(self):
        for said, meant in {"打开计算器，不对，打开画图": "打开画图", "把标题改成蓝色，不对，红色": "把标题改成红色",
                            "打开微信，哦不对，打开钉钉": "打开钉钉", "打开计算器，算了": "", "打开微，微信": "打开微信",
                            "打开，打开，打开微信": "打开微信", "要左边的，不是右边的": "要左边的，不是右边的"}.items():
            self.assertEqual(repair(said), meant, said)

    def test_a_value_is_an_order(self):
        """Seen live: "数学改成12吧，然后存一下" was let pass as talk, and so was a list with a dish in it."""
        for text in ("嗯，数学改成12吧，然后，呃，存一下", "赵磊的数学改成12", "进度设为80%", "状态改成完成，最后保存", "新建两个文件夹，分别叫合同、菜谱"):
            self.assertTrue(is_order(text), text)
        for text in ("他说改成12了", "会议改成3点吧", "我们改成12号吧", "把门打开", "今天的菜不错"):
            self.assertFalse(is_order(text), text)

    def test_the_last_clause_closes_a_request(self):
        for text in ("名字填张敏，备注写不要香菜，填好就提交", "给陈静写一句，明天我不在，先别发，我看一眼", "看一下code.txt里写的是什么数，告诉我"):
            self.assertEqual(ending(text), "done", text)
        self.assertEqual(ending("呃，就是那个赵磊的。"), "open")

    def test_is_the_sentence_over(self):
        for kind, lines in {
            "now": "停|停停停|算了|等一下|stop|hold on",
            "done": "打开记事本|新建一个文件夹|发给张三|把这个文件发给张三|今天星期几|继续|确认|确认，|好的|帮我订一张明天去上海的机票",
            "unsure": "停车场|他昨天说不想干了|搜索苹果|听|定",
            "more": "新建八个文件夹|打开记事本写上今天天气很好|给张三发一封邮件|分别叫苹果、香蕉",
            "open": "帮我把|发给|打开记事本写上|帮我订一张明天去|打开|把桌面上的|打开那个，呃|搜索|open the",
        }.items():
            for text in lines.split("|"):
                self.assertEqual(ending(text), kind, text)
        waits = [patience(t, 450) for t in ("停", "打开记事本", "他昨天说不想干了", "新建八个文件夹", "帮我把")]
        self.assertEqual(waits, [0, 315, 450, 900, 1400])
        # an audio end-of-turn model settles what the words leave open, and only that
        self.assertEqual([patience("搜索苹果", 450, p) for p in (0.95, 0.5, 0.05)], [315, 450, 1400])
        self.assertEqual(patience("停", 450, 0.05), 0)

    def test_joining_uses_the_same_judgement(self):
        for a, b, whole in (("帮我把", "桌面上的图片放到一个文件夹", "帮我把桌面上的图片放到一个文件夹"),
                            ("帮我订一张明天去", "上海的机票", "帮我订一张明天去上海的机票"),
                            ("给张三发消息", "说我晚点到", "给张三发消息，说我晚点到"),
                            ("把菜谱改名叫", "总结", "把菜谱改名叫总结"),
                            ("把合同移到", "新建的文件夹里", "把合同移到新建的文件夹里"),
                            ("把那个文件", "删了", "把那个文件删了"),
                            ("把文件名改成", "删除清单", "把文件名改成删除清单"), ("把文件夹改名叫", "新建文件夹", "把文件夹改名叫新建文件夹"),       # names as good as any
                            ("把标题改成", "红色加粗", "把标题改成红色加粗"), ("把这一项命名为", "打开方式", "把这一项命名为打开方式"),
                            ("把这句翻译成", "英文", "把这句翻译成英文"),
                            ("新建三个文件夹", "一月、二月", "新建三个文件夹，一月、二月")):
            self.assertTrue(continues(a, b, 1.5), a)
            self.assertEqual(join(a, b), whole)
        for a, b in (("打开微信", "打开计算器"), ("打开记事本写上", "打开计算器"), ("发给", "他说晚点到"), ("搜索", "他是谁"),
                     ("打开微信", "中午吃什么"), ("新建一个文件夹", "谢谢"),
                     ("把菜谱改名叫", "新建一个文件夹叫春天"), ("把合同移到", "打开计算器"), ("把音量调到", "关掉记事本")):      # (it was called 新建一个文件夹叫春天)
            self.assertFalse(continues(a, b, 1.5), (a, b))
        self.assertFalse(announces_more("新建一个文件夹"))

    def test_names_on_the_screen(self):
        names = ["微信", "微博", "保存", "不保存", "计算器", "记事本", "拾光相册", "第二页", "买家中心", "Visual Studio Code"]
        for said, meant in {"点击威信": "点击微信", "打开计事本": "打开记事本", "点击时光相册。": "点击拾光相册。",
                            "打开 visual studio code": "打开 Visual Studio Code"}.items():
            self.assertEqual(fix_names(said, names), meant)
        for said in ("点击计算机", "点击第一页", "点击卖家中心", "打开网易云", "点击保存", "写上威信扫地", "威信是什么"):
            self.assertEqual(fix_names(said, names), said)


# ---------------------------------------------------------------------- the ear, on a clock of its own
class Room:
    """Plays a script into the worker's `Ears`: (chance of a voice, seconds, words said in it). The
    recogniser reads as much of the words as the sound it is given holds, and takes `decode_ms`."""

    def __init__(self, script, decode_ms=90, scores=(-0.2, 0.0), text=None, **kw):
        self.events, self.t, self.jobs, self.running, self.reads = [], 0.0, [], None, 0
        self.decode, self.scores = decode_ms / 1000, scores
        self.parts = [(p, max(1, round(s * 1000 / W.FRAME_MS)), words) for p, s, words in ((*row, "")[:3] for row in script)]
        self.text = text or self.words
        self.ears = W.Ears(self.ask, lambda ev: self.events.append((round(self.t, 3), ev)), now=lambda: self.t, **kw)
        self.voice_end = 0.0
        for n, (p, frames, words) in enumerate(self.parts, 1):
            for _ in range(frames):
                self.t += W.FRAME / W.SR
                self.tick()
                if words:
                    self.voice_end = self.t
                self.ears.frame(self.t, np.full(W.FRAME, n, "float32"), p)

    def words(self, audio):
        out = ""
        for n, (_, frames, words) in enumerate(self.parts, 1):
            heard = np.count_nonzero(audio == n) / W.FRAME
            out += words[:int(len(words) * min(1.0, heard / frames) + 0.5)]
        return out

    def ask(self, job):
        self.jobs = [j for j in self.jobs if j.final is not None] + [job]
        self.start()

    def start(self):
        if self.running is None and self.jobs:
            self.running = (self.t + self.decode, self.jobs.pop(0))
            self.reads += 1

    def tick(self):
        if self.running and self.running[0] <= self.t:
            job, self.running = self.running[1], None
            self.ears.read(job, self.text(job.audio), *self.scores, round(self.decode * 1000))
            self.start()

    def ends(self):
        return [ev for _, ev in self.events if ev["type"] in ("final", "dropped")]

    def finals(self):
        return [ev["text"] for ev in self.ends() if ev["type"] == "final"]

    def delay(self):
        """From the end of the last words to the event, in ms."""
        return round((next(t for t, ev in reversed(self.events) if ev["type"] == "final") - self.voice_end) * 1000)


QUIET_1S = (0.02, 1.0)
END = (0.02, 3.0)


class Ear(unittest.TestCase):
    def test_a_stop_is_heard_at_once(self):
        room = Room([QUIET_1S, (0.9, 0.35, "停"), END])
        self.assertEqual(room.finals(), ["停"])
        self.assertLess(room.delay(), 230)
        self.assertTrue(any(ev.get("stable") for _, ev in room.events if ev["type"] == "partial"))

    def test_a_whole_order_waits_less_and_half_of_one_waits_longer(self):
        self.assertLess(Room([QUIET_1S, (0.9, 1.2, "打开记事本"), END]).delay(), 360)
        self.assertLess(Room([QUIET_1S, (0.9, 1.2, "他昨天说不想干了"), END]).delay(), 520)
        half = Room([QUIET_1S, (0.9, 0.6, "帮我把"), END])
        self.assertTrue(1350 < half.delay() < 1480, half.delay())
        fixed = Room([QUIET_1S, (0.9, 1.2, "打开记事本"), END], adaptive=False, silence_ms=800)
        self.assertTrue(780 < fixed.delay() < 850, fixed.delay())

    def test_thinking_does_not_split_a_sentence(self):
        for first, pause, then in (("帮我把", 0.6, "这个文件删掉"), ("打开记事本写上", 1.0, "今天天气很好"), ("帮我订一张明天去", 1.2, "上海的机票")):
            room = Room([QUIET_1S, (0.9, 0.9, first), (0.02, pause), (0.9, 1.0, then), END])
            self.assertEqual(room.finals(), [first + then])

    def test_speaking_on_while_it_reads(self):
        """The reading of the first half comes back when the second is already being said."""
        room = Room([QUIET_1S, (0.9, 0.9, "打开微信"), (0.02, 0.3), (0.9, 0.9, "发给张三"), END], decode_ms=600)
        self.assertEqual(room.finals(), ["打开微信发给张三"])

    def test_noise_does_not_hold_a_sentence_open(self):
        for name, noise in (("a hum between the thresholds", [(0.42, 6.0)]), ("a click every 300 ms", [(0.02, 0.29), (0.9, 0.032)] * 15)):
            with self.subTest(name):
                room = Room([QUIET_1S, (0.9, 1.2, "打开记事本"), *noise, END])
                self.assertEqual(room.finals(), ["打开记事本"])
                self.assertLess(room.delay(), 700)
        # something that sounds like a voice all the time but says nothing: a fan, music, a far television
        room = Room([QUIET_1S, (0.9, 1.2, "打开记事本"), (0.7, 12.0), END])
        self.assertEqual(room.finals()[0], "打开记事本")
        first = next(t for t, ev in room.events if ev["type"] == "final")
        self.assertLess(first - room.voice_end, 3.0)

    def test_every_silence_has_a_reason(self):
        for script, kw, why, reads in (([QUIET_1S, (0.9, 0.064), END], {}, "too_short", 1),
                                       ([QUIET_1S, (0.9, 0.5), END], {}, "empty", None),
                                       ([QUIET_1S, (0.9, 0.5, "谢谢观看"), END], {}, "unlikely", None)):
            room = Room(script, **kw)
            self.assertEqual([(ev["type"], ev["why"]) for ev in room.ends()], [("dropped", why)])
            if reads is not None:
                self.assertEqual(room.reads, reads)          # a click is read once, in case it is an order
        room = Room([QUIET_1S, (0.9, 0.6, "打开")])
        room.ears.mute()
        self.assertEqual(room.ends()[-1]["why"], "muted")

    def test_the_shortest_sound_counts_only_as_an_order(self):
        for said, ends in (("停", ("final", "停")), ("停下", ("final", "停下")), ("好", ("dropped", "")), ("算了", ("dropped", "")), ("Two", ("dropped", ""))):
            for decode_ms in (40, 90, 400):
                with self.subTest(said, decode_ms=decode_ms):
                    room = Room([QUIET_1S, (0.9, 0.064, said), END], decode_ms=decode_ms)
                    self.assertEqual([(ev["type"], ev["text"]) for ev in room.ends()], [ends])
        self.assertEqual(Room([QUIET_1S, (0.9, 0.064, "停"), (0.02, 0.128), (0.9, 0.9, "车场在哪里"), END], decode_ms=200).finals(), ["停车场在哪里"])

    def test_a_click_inside_a_short_silence_cannot_leave_it_hanging(self):
        room = Room([QUIET_1S, (0.9, 0.064), (0.02, 0.128), (0.9, 0.032), END])
        self.assertEqual(len(room.ends()), 1)

    def test_a_very_long_sentence_is_cut_and_nothing_is_lost(self):
        text = "".join(chr(0x4e00 + i) for i in range(300))
        room = Room([QUIET_1S, (0.9, 60.0, text), END], adaptive=False)
        self.assertTrue(room.ends()[0].get("cut"))
        self.assertNotIn("cut", room.ends()[-1])
        self.assertGreaterEqual(sum(ev["audio_s"] for ev in room.ends()), 60.0)
        breath = Room([QUIET_1S, (0.9, 21.0, "写上" + text[:100]), (0.02, 0.4), (0.9, 3.0, text[100:120]), END])
        self.assertEqual(len(breath.finals()), 2)            # past 20 s the next breath will do

    def test_start_and_end_come_in_pairs(self):
        rng = random.Random(7)
        for n in range(150):
            script = [QUIET_1S] + [(rng.choice((0.02, 0.02, 0.4, 0.9, 0.9)), rng.choice((0.032, 0.064, 0.1, 0.3, 0.8, 2.0, 9.0)),
                                    rng.choice(("", "停", "帮我把", "打开微信", "好"))) for _ in range(25)] + [END]
            room = Room(script, decode_ms=rng.choice((20, 90, 400, 1200)))
            kinds = [ev["type"] for _, ev in room.events if ev["type"] != "partial"]
            with self.subTest(n=n):
                self.assertEqual(kinds[::2], ["speech_start"] * len(kinds[::2]))
                self.assertNotIn("speech_start", kinds[1::2])
                self.assertEqual(len(kinds) % 2, 0)

    def test_gap_is_measured_from_voice_to_voice(self):
        room = Room([QUIET_1S, (0.9, 0.9, "打开微信"), (0.02, 1.5), (0.9, 0.9, "发给张三"), END])
        self.assertNotIn("gap_s", room.ends()[0])
        self.assertAlmostEqual(room.ends()[1]["gap_s"], 1.5, delta=0.1)


class Worker(unittest.TestCase):
    def test_a_name_starts_with_a_surname(self):
        for said, kept in {"帮我填一下这个表，名字填正凯，电话13800138002": "帮我填一下这个表，名字填郑凯，电话13800138002", "收件人选网芳。": "收件人选王芳。",
                           "姓名写李强，备注写放门口": "姓名写李强，备注写放门口", "名字填正大集团有限公司": "名字填正大集团有限公司",      # too long for a person
                           "把名字改成讲义": "把名字改成讲义", "文件名写成好的": "文件名写成好的", "名字叫前端笔记": "名字叫前端笔记", "名字叫菜单": "名字叫菜单"}.items():
            self.assertEqual(W.tidy(said, 4.0), kept)

    def test_what_whisper_makes_of_it(self):
        for said, kept in {"停下, 停下, 停下, 停下, 停下, 停": "停下", "停, 一下,": "停一下,", "停车场在哪里Ｂ": "停车场在哪里", "挺": "停",
                           "帮我吧。": "帮我把", "打开记事本鞋上。": "打开记事本写上", "不对，不对，不对，打开画图": "不对，打开画图",
                           "输入一，一，一，一，二": "输入一，一，一，一，二", "挺好": "挺好"}.items():
            self.assertEqual(W.tidy(said, 0.4), kept)
        # the words that have to stop everything, as X-ASR hears them when they are said alone
        for said, kept in {"Ting.": "停", "ting": "停", "Senting": "暂停", "别懂。": "别动", "Ting Ting 是谁": "Ting Ting 是谁", "听一下这首歌": "听一下这首歌", "别懂装懂": "别懂装懂"}.items():
            self.assertEqual(W.tidy(said, 1.2), kept)
        for text, lp, ok in (("取消订阅", -0.5, True), ("打开字幕", -0.5, True), ("订阅", -0.3, True), ("请不吝点赞 订阅 转发 打赏支持明镜与点点栏目", -0.2, False),
                             ("字幕志愿者 杨栋梁", -0.2, False), ("停", -1.5, True), ("对", -1.5, False)):
            self.assertEqual(W.plausible(text, lp, 0.0), ok, text)
        self.assertTrue(W.plausible("谢谢观看", None, None))

    def test_a_short_order_is_read_with_silence_around_it(self):
        read = []

        def transcribe(audio, plain="Team,", again="停。"):
            read.append(len(audio))
            return (again if len(audio) > 8000 else plain), None, None
        short = np.ones(8000, "float32")
        job = lambda **kw: W.Job(1, short, **{"pause": 1, "voice_s": 0.3, **kw})  # noqa: E731
        self.assertEqual(W.Offline(transcribe).read(job())[0], "停。")
        self.assertEqual(len(read), 1)                       # whoever says stop waits for one reading only
        for plain, again in (("好。", "行。"), ("嗯。", "算了。"), ("Team,", "Teen."), ("部队", "等等")):
            got = W.Offline(lambda a: transcribe(a, plain, again)).read(job())      # noqa: B023
            self.assertEqual(got[0], plain)                  # nothing else is taken from it
        for longer in ({"voice_s": 0.7}, {"pause": 0}):
            read.clear()
            self.assertEqual(W.Offline(transcribe).read(job(**longer))[0], "Team,")
            self.assertEqual(read, [8000])

    def test_the_newest_question_wins_and_a_final_is_never_lost(self):
        decoder = W.Decoder(None, None)
        first, last = W.Job(1, None, final={}), W.Job(2, None)
        for job in (first, W.Job(2, None), last):
            decoder.ask(job)
        self.assertEqual(decoder.jobs, [first, last])

    def test_a_long_preview_reads_only_what_is_new(self):
        sizes = []
        reader = W.Offline(lambda a: sizes.append(len(a) // W.SR) or ("你好。", -0.1, 0.0))
        sound = lambda s: np.zeros(s * W.SR, "float32")  # noqa: E731
        reader.read(W.Job(1, sound(5), pause=3))
        self.assertEqual(reader.read(W.Job(1, sound(9)))[0], "你好，你好。")
        reader.read(W.Job(1, sound(10), pause=4))                 # what is acted on is always read whole
        reader.read(W.Job(2, sound(8)))
        self.assertEqual(sizes, [5, 4, 10, 8])

    def run_main(self, probs, texts, slow):
        """`main` with a slow model and a scripted voice, in real time: its events, and the names each reading had.
        `texts` gives the words for the number of the last frame that was read."""
        seen, events = [], []

        class Vad:
            def prob(self, f):
                i = round(float(f[-1]) * 32768) - 1
                return probs[i] if i >= 0 else 0.0

            def reset(self):
                pass

        def model(args):
            def read(audio):
                if not audio.any():
                    return "", None, None
                seen.append(tuple(args.names))
                time.sleep(slow)
                return texts(round(float(audio.max()) * 32768)), None, None
            return read

        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "script.wav")
            pcm = np.repeat(np.arange(1, len(probs) + 1, dtype="<i2"), W.FRAME)
            with wave.open(path, "wb") as w:
                w.setparams((1, 2, W.SR, 0, "NONE", ""))
                w.writeframes(pcm.tobytes())
            with (patch.object(W, "Vad", Vad), patch.object(W, "make_transcriber", model),
                  patch.object(W, "out", lambda ev: events.append((time.perf_counter(), ev))),
                  patch.object(sys, "stdin", io.StringIO('names ["溯源报表"]\n')), patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())),
                  patch.object(sys, "argv", ["stt_worker", "--wav", path, "--adaptive-endpoint"])):
                self.assertEqual(W.main(), 0)
        return events, seen

    def test_the_real_loop_keeps_listening_while_it_reads(self):
        whole = "帮我把这个文件删掉"
        events, seen = self.run_main([0.0] * 5 + [0.9] * 20 + [0.0] * 19 + [0.9] * 20, lambda n: whole if n > 44 else "帮我把", 0.45)
        self.assertEqual([ev["text"] for _, ev in events if ev["type"] == "final"], [whole])
        levels = [t for t, ev in events if ev["type"] == "level"]
        self.assertLess(max(b - a for a, b in zip(levels, levels[1:])), 0.35)      # 0.45 s of reading did not stop the ear
        self.assertIn(("溯源报表",), seen)
        self.assertNotIn("溯源报表", json.dumps([ev for _, ev in events], ensure_ascii=False))

    def test_a_recording_is_read_to_its_end_by_a_model_slower_than_its_last_silence(self):
        events, _ = self.run_main([0.0] * 5 + [0.9] * 20, lambda n: "打开记事本", 2.8)
        self.assertEqual([ev["text"] for _, ev in events if ev["type"] == "final"], ["打开记事本"])

    def test_sensevoice_branch(self):
        """The bundled model takes no hotwords, so a name on the screen is put right afterwards. (The engine is a stand-in.)"""
        stream = SimpleNamespace(accept_waveform=lambda rate, audio: None, result=SimpleNamespace(text="点击威信。", event="<|Speech|>"))
        engine = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda s: None)
        module = SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_sense_voice=lambda **kw: engine))
        args = SimpleNamespace(model="model.int8.onnx", language="zh", names=("微信",))
        with patch.dict(sys.modules, {"sherpa_onnx": module}):
            read = W.make_transcriber(args)
            self.assertEqual(read(np.zeros(W.SR, "float32")), ("点击微信。", None, None))
            args.names = ()
            self.assertEqual(read(np.zeros(W.SR, "float32"))[0], "点击威信。")
            stream.result.event = "<|BGM|>"
            self.assertEqual(read(np.zeros(W.SR, "float32"))[0], "")

    def test_x_asr_loads_from_a_folder_with_chinese_letters(self):
        """The real library and the real model, both where a Chinese account name puts them."""
        homes = (ROOT, Path(sys.prefix).parent)    # a worktree has neither of them, the checkout whose Python runs this may
        python = next((p for h in homes if (p := h / ".venv-stt/Scripts/python.exe").is_file()), None)
        model = next((p for h in homes if (p := h / "data/x-asr").is_dir()), None)
        if not (python and model):
            self.skipTest("the speech environment or the model is not here")
        code = ("import os, numpy, types\n"
                "from spacedive import stt_worker as W\n"
                "here = os.getcwd()\n"
                "read = W.make_transcriber(types.SimpleNamespace(model='models/x-asr', hotwords='停, 继续', names=('保存',)))\n"
                "assert os.getcwd() == here\n"
                "read(numpy.zeros(W.SR, 'float32'))\n"
                "print('loaded and read')")
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "用户" / "程序"
            shutil.copytree(ROOT / "spacedive", app / "spacedive", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(model, app / "models/x-asr")
            done = subprocess.run([str(python), "-B", "-X", "utf8", "-c", code], cwd=app, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual((done.returncode, done.stdout.decode().strip()), (0, "loaded and read"), done.stderr[-400:])

    def test_it_starts_from_anywhere(self):
        file = str(ROOT / "spacedive" / "stt_worker.py")
        with tempfile.TemporaryDirectory() as away:
            for args, cwd in (([file, "--help"], away), (["-m", "spacedive.stt_worker", "--help"], str(ROOT))):
                done = subprocess.run([sys.executable, "-B", *args], cwd=cwd, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
                self.assertEqual(done.returncode, 0, done.stderr[-400:])


class Client(unittest.TestCase):
    def test_names_are_sent_once_and_cleaned(self):
        pipe = io.StringIO()
        stt = Stt(Config(), lambda ev: None)
        stt.proc = SimpleNamespace(stdin=pipe, poll=lambda: None)
        for _ in range(2):
            stt.set_names(["保存", " 保存 ", "x", "字" * 60, "两\n行", "另存为"])
        self.assertEqual(pipe.getvalue(), 'names ["保存", "另存为"]\n')

    def test_a_worker_that_dies_in_a_sentence_says_so(self):
        got = []
        stt = Stt(Config(), got.append)
        lines = ['{"type": "speech_start"}\n', '{"type": "final", "text": "好"}\n', '{"type": "speech_start"}\n', '{"type": "partial", "text": "打开"}\n']
        stt.proc = SimpleNamespace(stdout=iter(lines), wait=lambda: 1)
        stt._read(stt.proc)
        self.assertEqual([(ev["type"], ev.get("why")) for ev in got[-2:]], [("dropped", "restart"), ("closed", None)])
        got.clear()
        stt.proc = SimpleNamespace(stdout=iter(lines[:2]), wait=lambda: 0)
        stt._read(stt.proc)
        self.assertEqual([ev["type"] for ev in got], ["speech_start", "final", "closed"])


if __name__ == "__main__":
    if "--score" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        for name in ("dev", "held"):
            good, total, wrong = score(name)
            print(f"{name}: {good}/{total} = {good / total:.1%}")
            for r, got in wrong if name == "dev" else ():
                print("  ", r["id"], r["text"], r["ctx"], "->", got.kind, got.text, "| want", r["expect"])
        t0 = time.perf_counter()
        for r in ROWS:
            decide(r["text"], moment(r["ctx"]))
        print(f"{(time.perf_counter() - t0) / len(ROWS) * 1e6:.0f} us each")
    else:
        unittest.main()
