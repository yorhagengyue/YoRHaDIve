"""Spoken text as it would be written.  python tests/test_written.py"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive.written import number, written


class Numbers(unittest.TestCase):
    def test_values(self):
        for run, want in {"十": 10, "十五": 15, "二十": 20, "四十二": 42, "一百": 100, "一百零五": 105, "一百五": 150, "一百五十": 150, "三千二": 3200,
                          "两千零八": 2008, "三千零五十": 3050, "一万二": 12000, "两万三千四百": 23400, "一亿两千万": 120_000_000, "五十万": 500_000}.items():
            self.assertEqual(number(run), want, run)
        for run in ("九九八十一", "零", "百", "三四", "十十", "一零", "百十", "一千千"):
            self.assertIsNone(number(run), run)


class Sentences(unittest.TestCase):
    def same(self, *texts):
        for t in texts:
            self.assertEqual(written(t), t)

    def test_numbers_become_figures(self):
        for said, want in {
            "嗯， 数学改成十二吧， 然后， 呃， 存一下。": "嗯，数学改成12吧，然后，呃，存一下。",
            "语文改成五十九吧": "语文改成59吧",
            "把王芳的进度改成八十， 不对， 是七十": "把王芳的进度改成80，不对，是70",
            "再加一行，图纸，刘洋，十。": "再加一行，图纸，刘洋，10。",
            "在最下面再加一行菜谱、张敏、十。": "在最下面再加一行菜谱、张敏、10。",
            "把 width 改成四十二， 然后保存。": "把width改成42，然后保存。",
            "电话一三九一七八二九五四九，披萨要大号的": "电话13917829549，披萨要大号的",
            "用计算器算一下二百零一乘以七十一": "用计算器算一下201乘以71",
            "亮度调到百分之八十": "亮度调到80%",
            "音量调到百分之五": "音量调到5%",
            "二零二六年十二月二十五号": "2026年12月25号",
            "三点一四乘以二": "3.14乘以2",
            "行距设成一": "行距设成1",
        }.items():
            self.assertEqual(written(said), want)

    def test_words_stay_words(self):
        self.same("万一打不开就算了", "千万别删", "新建三个文件夹", "再加一行", "等一下", "停一下", "第一个", "十分重要", "三三两两地来", "一一核对",
                  "十几个文件", "下午三点开会", "明天三点五分", "把第一行加粗", "两个都要", "百度一下", "星期二", "四五个人", "上午十点", "十全十美", "一会儿")

    def test_a_clock_time_is_no_decimal(self):
        self.same("下午三点五十开会".replace("五十", "半"), "晚上八点一刻")

    def test_file_names(self):
        for said, want in {"看一下 code 点 txt 这个文件": "看一下code.txt这个文件", "打开报告点docx": "打开报告.docx", "打开 github 点 com": "打开github.com",
                           "看一下 code 点 TXT 这个": "看一下code.txt这个"}.items():
            self.assertEqual(written(said), want)
        self.same("早点发给他", "点击保存", "重点标出来")

    def test_a_name_on_the_screen_stays_as_it_is(self):
        self.assertEqual(written("打开第十二周总结", ["第十二周总结"]), "打开第十二周总结")
        self.assertEqual(written("打开第十二周总结", ["保存"]), "打开第12周总结")

    def test_only_the_spaces_between_latin_words_stay(self):
        self.assertEqual(written("打开 Visual Studio Code ， 然后 新建"), "打开Visual Studio Code，然后新建")


if __name__ == "__main__":
    unittest.main()
