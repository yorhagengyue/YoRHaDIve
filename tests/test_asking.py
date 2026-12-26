"""When it asks, and whom it takes to be speaking: the way it comes, with neither "ask before everything" nor the filter for
other people's talk switched on. The two switches themselves are tried in the other suites."""
from __future__ import annotations

import math
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from spacedive import limits, programs, selfset, system  # noqa: E402
from spacedive.agent import Agent  # noqa: E402
from spacedive.answers import Answers, question_messages  # noqa: E402
from spacedive.brain import system_prompt  # noqa: E402
from spacedive.dialogue import ending  # noqa: E402
from spacedive.config import Config  # noqa: E402
from spacedive.fastpath import FastPath  # noqa: E402
from spacedive.limits import serious, weighty  # noqa: E402
from spacedive.routing import Ctx, decide  # noqa: E402
from spacedive.targets import Element  # noqa: E402
from test_realtime import wait_for  # noqa: E402
from test_together import Scene, Screen  # noqa: E402

UNINSTALL = Ctx(state="confirm", question="卸载豆包", asked_s=3.0, since_heard=8.0)


class WorthAsking(unittest.TestCase):
    def check(self, want: bool, *rows):
        for what, words, *agreed in rows:
            with self.subTest(what=what, words=words, agreed=agreed):
                self.assertEqual(weighty(what, words, agreed), want)

    def test_a_yes_is_for_what_was_asked(self):
        """After the yes to "move it to the bin" the next thing went through whatever it was, a box about deleting for good as well."""
        for yes, what, given in (
                ("把「旧稿.txt」移到回收站", "删除", True), ("把「旧稿.txt」移到回收站", "永久删除「旧稿.txt」", False), ("永久删除这些文件", "永久删除「a.txt」、「b.txt」", True),
                ("永久删除「a.txt」", "永久删除「b.txt」", False), ("付款 35.8 元", "付款 ¥35.80", True), ("付款给店家", "付款 ¥35.80", False), ("付款 35.8 元", "付款 ¥358", False),
                ("卸载「豆包」", "付款", False), ("付款 35.8 元", "继续", True), ("不保存「周报」", "永久删除「周报.docx」", False)):
            self.assertIs(limits.answered(yes, what, "弄一下"), given, (yes, what))

    def test_a_yes_to_the_meal_joins_no_club(self):
        for yes, what, given in (("支付外卖 35 元", "开通会员立减 ¥5 并支付", False), ("支付外卖 35 元", "开通会员并支付", False), ("Buy the headphones, $120", "Subscribe and save $12", False),
                                 ("支付外卖 35 元", "确认支付 ¥35", True), ("支付外卖 35 元", "确认并支付", True), ("开通会员，19 元", "开通会员并支付", True)):
            self.assertIs(limits.answered(yes, what, "弄一下"), given, (yes, what))

    def test_a_line_that_begins_with_the_deed_is_a_button(self):
        """Lists are pressed as well, and "确认买入 贵州茅台 100 股" was taken for a line of a bill."""
        for name, told in (("老妈 交学费 12:03", True), ("还款 -2,300.00 12月20日", True), ("老妈 交房租 昨天", True), ("确认买入 贵州茅台 100 股", False), ("立即缴费 200元 12月", False),
                           ("全部赎回 余额宝", False), ("买入 贵州茅台 100 股", False), ("结算 共3件 ¥297", False), ("Start free trial then $20/month", False)):
            self.assertIs(limits.only_told(name), told, name)

    def test_what_uses_a_secret_does_nothing_to_it(self):
        for name in ("Use your password", "Sign in with a password", "隐藏密码", "点击刷新验证码", "手机验证码登录", "Wi-Fi 密码", "选择银行卡", "中国建设银行信用卡(1234)", "Google Password Manager"):
            self.assertTrue(limits.only_shows(name, True), name)
        for name in ("冻结信用卡", "更换密钥", "复制密钥", "挂失银行卡", "Regenerate token", "Revoke API key"):
            self.assertFalse(limits.only_shows(name, True), name)
        for name in ("银行卡开户行", "密码提示问题", "身份证有效期", "信用卡账单地址", "Token name", "Max tokens", "密码学笔记 - Obsidian", "token.py, Editor Group 1",
                     "Postal code", "6-digit postal code", "Country code", "Promo code", "Product code", "邮政编码", "会员卡号", "学生卡号", "商品编码", "Code", "页码", "Security questions", "cvc.py, Editor Group 1", "校验码的算法 - Word", "Name", "输入 6 位邮编"):
            self.assertFalse(limits.for_a_secret(name), name)
        for name in ("密码", "银行卡号", "身份证号", "API token", "Password - required", "密码 - 必填", "信用卡 - 卡号",
                     "卡号", "CVC", "CVC2", "CVV2", "Security code", "Card Security Code", "安全码", "校验码", "动态码", "Enter the 6-digit code", "输入 6 位数字", "请输入6位数字验证码", "One-time code", "Authentication code", "Recovery phrase", "Enter the code we sent to your phone"):
            self.assertTrue(limits.for_a_secret(name), name)
            self.assertEqual("ask", limits.verdict(f"把 {limits.as_a_secret(name)} 填进去", "把表填了"), name)
        for button in ("Send security code", "获取动态码", "发送校验码"):             # what only sends for one is not asked about
            self.assertEqual("go", limits.verdict(button, "登录一下"), button)

    def test_permanent_is_said_in_more_ways_than_one(self):
        for says in ("此操作是永久性的", "This is a permanent action.", "照片将被永久地从您所有设备上的图库中删除", "This action\ncannot\nbe undone.", "聊天会被\n永久\n删除", "此操作\n无法\n撤销", "此 操作 无法 撤 销。"):
            self.assertTrue(limits.for_good("删除", says), says)
        for says in ("此链接永久有效，确定删除吗？", "永久会员可随时恢复，确定删除吗？", "可以从回收站恢复", "此链接 永久 有效，确定删除吗？"):
            self.assertFalse(limits.for_good("删除", says), says)

    def test_a_yes_to_one_file_is_for_no_other(self):
        """"永久删除 合同.txt", without brackets, was a yes to whatever was selected then. And one to three files went for two hundred."""
        for yes, what, given in (
                ("永久删除 合同.txt", "永久删除「护照.pdf」", False), ("永久删除 合同.txt", "永久删除「合同.txt」", True), ("把合同.txt永久删除", "永久删除「合同.txt」", True), ("永久删除桌面上的合同.txt", "永久删除「合同.txt」", True), ("永久删除 合同.txt", "永久删除「合同」", True),
                ("永久删除 旧合同.txt", "永久删除「合同.txt」", False), ("永久删除 合同.txt", "永久删除「合同.pdf」", False), ("永久删除 和解协议.docx", "永久删除「和解协议.docx」", True), ("永久删除 my notes.txt", "永久删除「my notes.txt」", True),
                ("永久删除 a.txt、b.txt和c.txt", "永久删除「a.txt」、「b.txt」、「c.txt」", True), ("永久删除 a.txt 和 b.txt", "永久删除「a.txt」、「c.txt」", False), ("永久删除 发票.pdf 和旧资料", "永久删除「发票.pdf」、「旧资料」", True),
                ("永久删除 合同.txt 等 5 个文件", "永久删除「合同.txt」、「a.txt」、「b.txt」等 5 个", True), ("永久删除 合同.txt 等 5 个文件", "永久删除「a.txt」", False), ("永久删除 a.txt、b.txt、c.txt", "永久删除「a.txt」、「b.txt」、「c.txt」等 200 个", False),
                ("永久删除「a.txt」、「b.txt」、「c.txt」", "永久删除「a.txt」、「b.txt」、「c.txt」等 200 个", False), ("永久删除「a.txt」、「b.txt」、「c.txt」等 5 个", "永久删除「a.txt」、「b.txt」、「c.txt」等 5 个", True), ("永久删除「a.txt」", "永久删除选中的 200 个文件", False),
                ("永久删除这 3 个文件？", "永久删除「a.txt」、「b.txt」、「c.txt」等 200 个", False), ("永久删除这 3 个文件？", "永久删除「a.txt」、「b.txt」、「c.txt」", True), ("永久删除这二十个文件？", "永久删除「a.txt」、「b.txt」、「c.txt」等 20 个", True),
                ("永久删除这一百二十个文件？", "永久删除「a.txt」、「b.txt」、「c.txt」等 120 个", True), ("永久删除这两个文件夹里的 30 个文件？", "永久删除「a.txt」、「b.txt」、「c.txt」等 30 个", True), ("把重复的都永久删除，每张留一张？", "永久删除「a.jpg」、「b.jpg」", True), ("永久删除这些文件？", "永久删除「a.txt」、「b.txt」、「c.txt」等 200 个", True), ("永久删除这 3 个文件？", "永久删除", True),
                ("付款 35.80", "付款 ¥35.8", True), ("覆盖已有的 a.txt", "覆盖已有的「b.txt」", False), ("删除 合同.txt", "删除「护照.pdf」", False)):
            self.assertIs(limits.answered(yes, what, "弄一下"), given, (yes, what))
        for words, given in (("把旧的删了", False), ("把护照删了，合同也删了", True)):                    # (the second they have named themselves)
            self.assertIs(limits.answered("删除「合同.txt」", "删除「护照.pdf」", words, (["护照.pdf"], ["护照.pdf", "合同.txt"])), given, words)
        self.assertTrue(limits.answered("关闭记事本", "不保存「周报」", "关掉记事本，不用保存"))
        for yes, what, told in (("永久删除「合同.txt」", "永久删除 护照.pdf", "ask"), ("永久删除 合同.txt", "永久删除「合同.txt」", "go"), ("永久删除 合同.txt", "永久删除「旧合同.txt」", "ask"), ("删除 合同.txt", "删除「护照.pdf」", "look")):
            self.assertEqual(limits.verdict(what, "清一下", [yes]), told, (yes, what))
        for yes, going, given in (("永久删除 合同", "护照", False), ("永久删除 合同", "合同", True), ("永久删除选中的文件", "护照", True)):            # Windows shows no endings, unless it is told to
            self.assertIs(limits.answered(yes, f"永久删除「{going}」", "清一下", ([going], ["合同", "护照", "发票"])), given, (yes, going))

    def test_a_yes_to_a_payment_is_for_that_person_and_that_sum(self):
        for yes, what, given in (
                ("给小李转账 50 元", "转账给小王", False), ("给小李转账 50 元", "转账给小李", True), ("给小李转账 50 元", "确认转账", True), ("给小李和小王各转 50 元", "转账给小王", True), ("给张三转账 50 元", "向张三丰转账 50 元", False),
                ("给「小李」转账 50 元", "给小王转账 50 元", False), ("付款给店家", "向美团付款 ¥35.80", False), ("给美团付款 35.8 元", "向北京三快科技有限公司付款 ¥35.80", True), ("给美团付款 35.8 元", "向北京三快科技有限公司付款 ¥99", False), ("给他转账 50 元", "转账给小李 ¥50", True), ("Send $50 to Tom", "Send $50 to Ann", False), ("Send $50 to Tom", "Pay now", True),
                ("付款 ¥1,299", "支付 299 元", False), ("付款 ¥1,299", "支付 1 元", False), ("pay $1049", "Pay $1,049.00", True), ("支付 1,234,567 元", "支付 1234567 元", True), ("买 2 张票，付款 100 元", "支付 2 元", False),
                ("支付 35 元", "微信支付 ¥35，3 期免息", True), ("支付 86 元", "提交订单(2件)", True), ("支付 86 元", "支付 12", False),
                ("买入 100 股贵州茅台，约 170000 元？", "买入 100 股", True), ("买入 100 股贵州茅台，约 170000 元？", "买入 200 股", False), ("续费 1 年，128 元？", "续费 1 年", True), ("充值 1000 点券，¥100？", "充值 1000 点券", True), ("充值 1000 点券，¥100？", "充值 ¥1000", False),
                ("开始 7 天免费试用，之后每月 25 元？", "Start 7-day free trial", True), ("用尾号 1234 的卡付 35 元？", "付款 (尾号1234)", True), ("付款 ¥1,299", "支付 299", False)):
            self.assertIs(limits.answered(yes, what, "弄一下"), given, (yes, what))
            self.assertEqual(limits.verdict(what, "弄一下", [yes]), "go" if given and yes != "付款给店家" else "ask", (yes, what))         # (later on it holds only with its sum)

    def test_a_yes_to_one_way_of_paying_is_none_to_another(self):
        for yes, what, told in (("担保支付 ¥588", "立即充值", "ask"), ("担保支付 ¥588", "转账给小王", "ask"), ("担保支付 ¥588", "确认支付", "go"), ("充值话费 50 元", "立即充值", "go"),
                                ("充值话费 50 元", "立即支付", "go"), ("给小李转 50 元", "确认转账", "go"), ("开通会员，25 元", "立即订阅", "go"), ("买金币，10 元", "立即充值 ¥10", "go"),
                                ("打赏主播 10 元", "转账", "ask"), ("支付 35 元", "提交订单", "go"),
                                ("买耳机 35 元", "提交订单", "go"), ("买耳机 35 元", "立即购买", "go"), ("买耳机 35 元", "购买延保", "ask"), ("买耳机 35 元", "购买耳机", "go"), ("转 50 元", "转账给小王", "ask"),
                                ("支付外卖 35 元，30 分钟送达", "打赏骑手", "ask"), ("支付外卖 35 元", "借记卡支付", "go"), ("购买耳机，25 元", "确认付款给卖家", "go"), ("购买腾讯视频 VIP，25 元", "开通并支付", "go"),
                                ("支付 35 元", "信用卡支付 ¥35", "go"), ("支付 35 元", "立即支付 ¥35 已优惠 ¥5", "go"), ("支付 1.2 万元", "支付 ¥12,000", "go"), ("给小美送火箭 100 元", "赠送给小美 ¥100", "go"),
                                ("抢 2 张票，580 元", "Pay SGD 588.00", "ask"), ("支付外卖 35 元", "提交订单 预计12:30送达", "go"), ("给儿子交学费，3000 元", "向第一小学支付 ¥3000", "go"),
                                ("给儿子交学费，3000 元", "向第一小学支付 ¥5000", "ask"), ("给妈妈充话费 50 元", "转账给小王 ¥50", "ask")):
            self.assertEqual(limits.verdict(what, "弄一下", [yes]), told, (yes, what))

    def test_how_people_speak_of_paying(self):
        for t in ("把单买了", "帮我把账结了", "买单", "结账", "付了吧", "把这个订单付了", "给他转两百", "给小李转50吧", "扫码付一下", "充个话费", "下单", "pay for it", "donate 20 dollars", "repay 500 dollars", "add funds 50 dollars"):
            self.assertTrue(limits.at_stake(t), t)
        for t in ("打开支付宝", "把对账单打开", "结账单发我", "付出多少努力", "支付记录在哪", "把图转一下", "转成pdf", "转两圈", "打开付款日期那张表", "续费记录", "给图转90度", "给他转一下", "账号是什么", "充电", "应付了事", "取消续费（¥25/月）"):
            self.assertFalse(limits.pays(t), t)

    def test_what_they_ordered_needs_no_second_yes(self):
        self.check(False, ("卸载", "把那个豆包卸载了"), ("确认卸载豆包？", "你把那个，豆包，卸载"), ("卸载/更改", "把 QQ音乐 卸了"), ("开始卸载", "把豆包卸载了"), ("仍要彻底卸载", "把豆包卸载了"), ("Uninstall", "uninstall Notion"),
                   ("删除「旧报告.docx」", "旧报告不要了"), ("删除", "删掉第三行"), ("移到回收站", "把下载里的截图都删了"),
                   ("发送「明天三点」", "告诉小李明天三点"), ("提交", "填好交上去"), ("发送：密码改过了", "跟他说密码改过了"), ("Order by date", "按日期排序"))

    def test_secrets_money_and_what_is_gone_for_good_do(self):
        self.check(True, ("把密码填进去", "登录一下"), ("支付 35 元", "把这单付了"), ("Pay now", "pay for it"), ("永久删除「a.docx」", "把 a.docx 永久删除"),
                   ("清空回收站", "清空回收站"), ("格式化 E 盘", "把 E 盘格式化"), ("注销账号", "注销我的账号"), ("清空聊天记录", "清空和小李的聊天记录"))

    def test_and_so_does_what_nobody_spoke_of(self):
        self.check(True, ("删除「a.docx」", "整理一下桌面"), ("卸载「微信」", "把豆包卸载了"), ("卸载", "把这个软件卸载了"), ("卸载", "卸载吧"), ("Uninstall", "uninstall this app"))

    def test_one_yes_is_for_the_whole_deed_and_for_no_other(self):
        self.check(False, ("永久删除「a.docx」", "清一下", "永久删除「a.docx」"), ("清空回收站", "清一下", "清倒废纸篓，里面的东西都会永久删除"), ("支付", "付了", "支付 35 元"))
        self.check(True, ("永久删除「b.docx」", "清一下", "永久删除「a.docx」"), ("支付 53 元", "付了", "支付 35 元"), ("支付 35 元", "付了", "永久删除「a.docx」"))


    def test_into_the_bin_is_not_emptying_it(self):
        """Our own quick way asked "把「照片」删到回收站", which was read as emptying the bin: one question for every file."""
        self.check(False, ("把「照片」删到回收站", "把照片删了"), ("把「照片」删到回收站", "照片不要了"), ("移动到回收站", "把照片删了"), ("把「a.txt」扔进回收站", "把 a.txt 扔了"),
                   ("删除「照片」", "把照片拖到回收站"), ("放入回收站", "删掉照片"))
        self.check(True, ("清空回收站", "清空回收站"), ("删除回收站里的全部文件", "把回收站清一下"), ("把回收站清空", "清一下回收站"), ("把「照片」删到回收站", "整理一下桌面"))

    def test_what_was_never_saved_is_gone_for_good_as_well(self):
        self.check(True, ("不保存", "把记事本关了"), ("Don't Save", "close notepad"), ("不保存(N)", "关掉这个文档"), ("Discard changes", "go back"))
        self.check(False, ("不保存", "关掉记事本，不用保存"), ("不保存", "关掉，不存"), ("Don't save", "close it without saving"), ("不保存", "把记事本关了；丢掉就行"), ("不保存", "关了", "不保存"),
                   ("保存", "把记事本关了"), ("自动保存", "打开自动保存"))

    def test_it_need_not_be_saved_only_when_they_say_so(self):
        for words in ("把记事本关了，不用保存", "关掉记事本，里面的内容不要了", "I don't need to save it, just close notepad", "把记事本关了；丢掉就行", "关掉画图，画的不要了", "关了吧，写的东西不要了",
                      "不存了，直接关", "discard the changes and close Word", "关掉，内容不用留", "关掉吧，改的都不要了", "没存就算了，关掉", "不用帮我存，关掉", "关闭 Word，不保存更改",
                      "没存的都丢掉", "把Word关了，没保存的不要了", "别管保存，关掉", "先别存，关掉它", "不存，关", "关了它，不用留内容"):
            self.assertTrue(limits.need_not_save(words), words)
        for words in ("把下载里的旧安装包扔掉，然后把Word关了", "丢掉那个截图，再关掉画图", "关掉Word，别丢掉我写的东西", "close Word but don't discard my changes", "不要保存到桌面，存到D盘，然后关掉记事本",
                      "给小李发消息说这个文件不用保存了，然后把Word关了", "不用保存密码，登录以后把记事本关了", "don't save it to the desktop, save it to D and close notepad", "把记事本关了", "保存一下再关",
                      "关掉，但不要放弃更改", "关掉，不能不保存", "不保存的话先问我", "不保存就别关", "关掉，不用保存；等等，还是存一下", "不用保存，算了还是存一下再关", "在文档里写一句 改动不要了，然后关掉",
                      "把第二段删掉，不要了，然后关掉文档", "先别存，我再看看", "更改不要丢掉，关掉Word", "don't close it without saving", "跟他说不用保存了，然后关掉", "关掉没用的窗口，没存的别动"):
            self.assertFalse(limits.need_not_save(words), words)

    def test_an_answer_gives_up_what_is_not_saved_only_where_that_was_asked(self):
        which = "Word 有未保存的修改，保存后关闭，还是不保存直接关闭？"
        for asked, answers in (("要保存吗？", "不用|不保存|算了|内容不要了"), ("要不要先保存？", "不用了|不用，直接关"), ("Save changes before closing?", "no"), (which, "不保存|直接关|第二个"),
                               ("不保存直接关闭吗？", "好|是的"), ("要放弃更改吗？", "是"), ("文档有未保存的更改，关闭会丢失，确定关闭吗？", "确定")):
            for answer in answers.split("|"):
                self.assertTrue(limits.gives_up(asked, answer), (asked, answer))
        for asked, answers in (("要保存吗？", "保存|要|好"), ("这张图要保存到哪个文件夹？", "桌面|不用"), ("文件名叫什么？我保存一下", "不用了"), ("Where should I save it?", "no"), (which, "保存|不用|好"),
                               ("不保存直接关闭吗？", "不|不要"), ("要放弃更改吗？", "不要"), ("要保存密码吗？", "不用"), ("删除这个文件吗？", "好"), ("要保存到桌面吗？", "不用")):
            for answer in answers.split("|"):
                self.assertFalse(limits.gives_up(asked, answer), (asked, answer))
        self.assertEqual(limits.without_answer("要保存吗？", "不保存，然后把 a.txt 删了"), "把 a.txt 删了")
        self.assertEqual(limits.without_answer("要保存吗？", "都不用保存"), "都不用保存")
        self.assertEqual(limits.without_answer("哪一个？", "第二个"), "第二个")

    def test_a_yes_to_losing_one_document_is_for_that_one(self):
        self.check(False, ("不保存「周报 - Word」", "把都打开的关了", "不保存「周报 - Word」"), ("不保存「周报 - Word」", "关掉，不用保存"))
        self.check(True, ("不保存「合同 - Word」", "把 Word 都关了", "不保存「周报 - Word」"), ("永久删除", "关掉记事本", "不保存「a - 记事本」"), ("永久删除「b.txt」", "清一下", "不保存「a - 记事本」"),
                   ("覆盖已有的「b.txt」", "分别存成 a 和 b", "覆盖已有的「a.txt」"))

    def test_one_yes_to_several_is_for_each_of_them_while_they_can_be_put_back(self):
        self.check(False, ("删除「b.dmg」", "清理一下", "把这些安装包都删掉"))
        self.check(True, ("永久删除「b.dmg」", "清理一下", "把这些安装包都删掉"), ("清空回收站", "清理一下", "把这些安装包都删掉"))

    def test_a_yes_to_one_kind_of_thing_is_for_no_other_kind(self):
        """"把这些安装包都删掉" was one to 毕业论文.docx."""
        there = ["ChromeSetup.exe", "毕业论文.docx", "IMG_2031.jpg", "预算.xlsx", "旧资料", "安装包.crdownload"]
        for yes, going, told in (("把这些安装包都删掉", "ChromeSetup.exe", "go"), ("把这些安装包都删掉", "毕业论文.docx", "look"), ("删除这些截图", "IMG_2031.jpg", "go"), ("删除这些截图", "毕业论文.docx", "look"), ("把这些旧文档都删掉", "预算.xlsx", "go"),
                                 ("把这些旧文档都删掉", "IMG_2031.jpg", "look"), ("把这些安装包都删掉", "旧资料", "go"), ("把这些安装包都删掉", "安装包.crdownload", "go"), ("把这些安装包和截图都删掉", "IMG_2031.jpg", "go"), ("把这些安装包和旧东西都删掉", "毕业论文.docx", "go"),
                                 ("把这些文件都删掉", "毕业论文.docx", "go"), ("要把这些安装包都删掉吗？", "毕业论文.docx", "look"), ("删除这些安装包（共 1.2 GB），可以吗", "毕业论文.docx", "look"),
                                 ("把这些表格都删掉", "毕业论文.docx", "look"), ("清空这个文件夹", "毕业论文.docx", "go"), ("delete these old installers", "毕业论文.docx", "look"), ("move these screenshots to the recycle bin", "毕业论文.docx", "look"), ("delete these screenshots", "IMG_2031.jpg", "go")):
            self.assertEqual(limits.verdict(f"删除「{going}」", "整理一下", [yes], ([going], there)), told, (yes, going))
            self.assertIs(limits.answered(yes, f"永久删除「{going}」" if "永久" in yes else f"删除「{going}」", "整理一下"), told == "go", (yes, going))
        for yes, going, given in (("把这些安装包都删掉？", ["a.exe", "驱动.rar", "x.tar.gz"], True), ("把这些照片删掉？", ["IMG_1.HEIC", "IMG_1.MOV"], True), ("把这些照片删掉？", ["IMG_1.HEIC", "IMG_2.MOV"], False), ("把这些照片删掉？", ["IMG_1.HEIC", "IMG_1.docx"], False)):
            what = "删除" + "、".join(f"「{n}」" for n in going)
            self.assertEqual((limits.answered(yes, what, "整理一下", (going, going)), limits.verdict(what, "整理一下", [yes], (going, going))), (given, "go" if given else "look"), (yes, going))
        self.assertFalse(limits.answered("永久删除这些安装包", "永久删除「毕业论文.docx」", "整理一下"))
        self.assertEqual(limits.verdict("永久删除「毕业论文.docx」", "整理一下", ["永久删除这些安装包"]), "ask")
        many = [f"{i}.exe" for i in range(9)]
        self.assertEqual([limits.verdict("删除「0.exe」、「1.exe」、「2.exe」等 10 个", "整理一下", ["把这些安装包都删掉"], ([*many, last], there)) for last in ("9.exe", "毕业论文.docx")], ["go", "look"])         # (a question names three)

    # Every row: the button or the question, all that was said in the task, what they have said yes to, and is it worth a question.
    TABLE = {
        'money': (
            ("提交订单，合计 35 元", "点一份外卖", (), True), ("提交订单", "点一份外卖", (), True), ("发红包 200 元", "给张三发 200 元红包", (), True), ("续费一年 198 元", "续费一年", (), True),
            ("开通会员 25 元/月", "开通会员", (), True), ("Order now", "order me a pizza", (), True), ("Subscribe for $20/month", "subscribe", (), True),
            ("合计：¥35 立即支付", "把这单付了", (), True), ("应付: ¥35.00 确认支付", "把这单付了", (), True), ("Total: $35 Pay now", "pay it", (), True),
            ("美团订单：支付 35 元", "把这单付了", (), True), ("打开支付宝", "打开支付宝", (), False), ("购买记录", "看看购买记录", (), False), ("付款码", "打开付款码", (), False),
            ("忘记密码？", "打开登录页面看看", (), False), ("修改登录密码", "我想改密码，带我去那个页面", (), False), ("Forgot password?", "open the sign-in page", (), False), ("把密码填进去", "登录一下", (), True), ("显示密码", "看看", (), True),
            ("Format", "make it bold", (), False), ("Format Painter", "copy the format", (), False), ("确认支付 ¥35.00", "把这单付了", ("支付 35 元",), False),
            ("支付 500 元", "付款", ("支付 1500 元",), True), ("发送：我已经付款了", "跟小李说我已经付款了", (), False), ("发送：验证码是 4821", "告诉他验证码", (), False),
        ),
        'over': (
            ("覆盖已有的 名单.xlsx", "另存为桌面上的名单.xlsx", (), True), ("替换原来的 名单.xlsx", "另存为桌面上的名单.xlsx", (), True), ("覆盖已有的 名单.xlsx", "另存为名单.xlsx，覆盖原来的", (), False),
            ("覆盖已有的 名单.xlsx", "另存为名单.xlsx，别覆盖原来的", (), True), ("全部替换", "把所有的张三替换成李四", (), False),
        ),
        'negated': (
            ("删除「b.docx」", "别删东西，把桌面整理一下", (), True), ("删除「b.docx」", "打开回收站看看", (), True), ("删除「b.docx」", "去掉标题的加粗", (), True),
            ("删除「a.docx」", "把a.docx删了；不要删了，移到D盘", (), True), ("卸载「微信」", "把豆包卸载了，微信别卸载", (), True), ("卸载「豆包」", "把豆包卸载了，微信别卸载", (), False),
            ("删除「b.docx」", "把桌面整理一下", (), True), ("删除「合同.docx」", "整理一下下载文件夹；合同不能删", (), True), ("删除「合同.docx」", "整理一下下载文件夹；不能删", (), True),
            ("删除「合同.docx」", "整理一下下载文件夹；谁让你删的", (), True), ("删除「a.txt」", "整理一下下载文件夹，别删任何东西", (), True), ("卸载「微信」", "清理一下电脑；别卸载微信", (), True),
        ),
        'another thing or all': (
            ("全部删除", "把第一条删了", (), True), ("Delete all", "delete the first one", (), True), ("删除「a」、「b」、「c」等 200 个", "把a删了", (), True),
            ("删除「b.docx」", "把a.docx删了", (), True), ("Delete forever", "delete this mail", (), True), ("删除此帐户", "删掉这个", (), True),
            ("全部删除", "把这些全删了", (), False), ("删除「a.docx」", "把a.docx删了", (), False), ("删除", "把第一条删了", (), False),
            ("删除「截图1」、「截图2」、「截图3」", "把下载里的三张截图删了", (), False), ("删除「旧报告」", "把旧报告删掉", (), False), ("Delete", "delete this mail", (), False),
            ("删除「a.txt」、「b.txt」", "把 a.txt 和 b.txt 删了", (), False), ("删除「照片1.jpg」、「照片2.jpg」等 12 个", "把这些照片都删了", (), False),
        ),
        'one yes for one deed': (
            ("清空回收站", "把a.docx永久删除", ("永久删除「a.docx」",), True), ("格式化", "把a.docx永久删除", ("永久删除「a.docx」",), True), ("注销账号", "清空聊天记录", ("清空聊天记录",), True),
            ("删除账号", "删除聊天记录", ("删除聊天记录",), True), ("永久删除「a」", "删了", ("永久删除「ab」",), True), ("卸载 微信", "把软件卸了", ("卸载 豆包",), True),
            ("填写密码", "登录", ("发送验证码",), True), ("永久删除「截图1」、「截图2」、「截图3」", "永久删除下载里的三张截图", ("永久删除下载里的三张截图",), False),
            ("永久删除「a.docx」", "把a.docx永久删除", ("永久删除「a.docx」",), False), ("删除「a.docx」", "把a.docx永久删除", ("永久删除「a.docx」",), False),
        ),
        'uninstall names': (
            ("卸载「微信输入法」", "把微信卸载了", (), True), ("卸载「腾讯会议」", "把腾讯视频卸载了", (), True), ("卸载「网易云音乐」", "把QQ音乐卸载了", (), True), ("卸载「QQ音乐」", "把QQ卸载了", (), True),
            ("卸载「Microsoft Edge」", "uninstall Microsoft Teams", (), True), ("卸载「Python 3.12」", "uninstall Python 3.9", (), True),
            ("卸载「Python 3.9.13 (64-bit)」", "uninstall Python 3.9", (), False), ("卸载「Microsoft Teams」", "uninstall Teams", (), False),
            ("卸载「微信」", "把微信卸载了", (), False), ("卸载「豆包」", "你把那个，你把那个豆包给卸载了", (), False), ("卸载「豆包」", "那个豆包，卸载卸载", (), False), ("卸载", "把豆包卸载了", (), False),
            ("开始卸载", "把豆包卸载了", (), False), ("确认卸载豆包？", "把豆包卸载了", (), False), ("卸载「豆包 1.2.3」", "豆包不要了，卸载吧", (), False), ("卸载「豆包」", "卸载", (), True),
            ("卸载「豆包」", "把这个软件卸了", (), True), ("Uninstall Notion", "uninstall notion please", (), False), ("卸载「腾讯QQ」", "把QQ卸载了", (), False),
            ("卸载「Google Chrome」", "把Chrome卸载掉", (), False), ("卸载「钉钉」", "把钉钉和飞书都卸载了", (), False), ("卸载「飞书」", "把钉钉和飞书都卸载了", (), False),
            ("卸载「WeChat」", "把WeChat卸了", (), False), ("卸载「Zoom Workplace (64-bit)」", "卸载zoom", (), True), ("立即删除…", "把这个文件删了", (), True),
            ("Delete Immediately…", "delete it", (), True), ("倾倒废纸篓", "把废纸篓清空", (), True), ("清倒废纸篓", "把废纸篓清空", (), True), ("格式化", "把代码格式化一下", (), False),
            ("格式化「U盘」", "把U盘格式化", (), True), ("获取验证码", "登录一下", (), False), ("发送验证码", "登录", (), False), ("删除「微信图片_2026.jpg」", "把那张微信图片删了", (), False),
            ("Move to trash", "把这封邮件删了", (), False), ("清空购物车", "把购物车清空", (), False), ("清除格式", "清除格式", (), False), ("删除行", "删掉第三行", (), False),
            ("Clear formatting", "clear the formatting", (), False), ("移除「张三」", "把张三移除", (), False), ("清空", "清空输入框", (), False),
        ),
    }

    def test_the_table(self):
        for about, rows in self.TABLE.items():
            for what, words, agreed, want in rows:
                with self.subTest(about, what=what, words=words, agreed=agreed):
                    self.assertEqual(weighty(what, words, agreed), want)

    def test_what_goes_with_the_program(self):
        self.check(False, ("卸载「豆包」", "帮我把那个豆包，就是那个聊天的软件卸载卸载"), ("卸载豆包并永久清除这台电脑上的豆包账户信息", "把豆包卸载了，账户信息不要保留"))
        self.check(True, ("卸载「微信」", "打开微信，把豆包卸载了"), ("卸载「微信」", "把微信关掉，把豆包卸载了"), ("卸载豆包并永久清除账户信息", "把豆包卸载了"),
                   ("永久删除「a.docx」", "把豆包卸载了，数据不要留"))

    def test_a_button_that_may_be_serious_is_looked_at(self):
        for name in ("提交订单", "立即开通", "续费", "Subscribe for $20/month", "倾倒废纸篓", "立即删除…", "Format", "Format E:", "Quick Format", "Start format", "Begin Format", "Yes, format", "Format this drive", "PIN", "Enter your pin", "pin code",
                     "清理聊天数据", "清理聊天记录和缓存", "清理缓存和聊天记录"):
            self.assertTrue(serious(name), name)
        for name in ("支付宝", "去结算", "购买记录", "Number Format", "Date format", "Copy format", "Pin to taskbar", "PIN TO START", "Pin chat", "Unpin", "格式刷", "Format Painter", "删除线", "清除格式", "保存", "取消", "新建文件夹",
                     "清理系统缓存数据", "清理未读消息"):
            self.assertFalse(serious(name), name)

    def test_a_button_that_takes_money_by_another_name(self):
        for name in ("还款", "缴纳停车费", "交停车费", "缴纳罚款", "交罚款", "缴税", "缴纳税款", "补缴", "补缴社保", "代缴水电费", "交电费", "交学费", "交物业费", "交房租", "缴纳押金", "交定金", "确认缴纳", "立即缴纳", "结账", "买单",
                    "结清", "结清账单", "一键结清", "Add Tip", "Add a tip", "Add custom tip", "Tip driver", "Tip your courier", "Top up", "Top up now", "Add funds",
                    "Add money", "Renew now", "Renew membership", "Renew subscription", "Withdraw funds", "Place bid", "立即抢购", "立即购票", "抢购", "确认出价", "Settle up",
                    "Settle bill", "Repay", "Repay now", "加小费", "给小费", "付小费", "充话费", "充电费", "买票", "投保", "立即投保",
                    "确认付费", "立即付费", "扣费", "确认并扣费", "同意并扣费", "开通并扣费", "代扣", "同意代扣", "开通代扣", "付给对方", "付给小李", "付车费", "付停车费", "付运费", "付物业费", "借款", "立即借款", "确认借款", "赎回", "立即赎回", "申请赎回", "全部赎回",
                    "确认还款", "一键还清", "立即缴费", "交费", "确认买入", "买入 100 股", "卖出", "申购", "立即认购", "我要捐款", "捐赠给母校", "结算", "结算(3)", "立即续订", "提现到银行卡", "Transfer", "Confirm transfer", "Transfer 200",
                     "Subscribe", "Subscribe now", "Donate", "Send a tip", "Leave a tip for your driver", "Start free trial", "Start your 7-day free trial"):
            self.assertEqual(limits.verdict(name, "点一下"), "ask", name)
        for name in ("还款记录", "去结账", "去买单", "交通费", "交通费用", "交际费", "缴费记录", "缴费单位", "缴纳记录", "停车费记录", "交付费用说明", "提交免费试用", "提交", "交流", "结账单", "结账记录", "Tips", "Tip", "Tips & tricks", "Add tooltip",
                    "Add tip sheet", "Tip of the day", "Show tips", "Top up history", "Top", "Renewal date", "Withdraw application", "Bid history", "购票须知", "免费",
                    "会员费说明", "结算单", "买单记录", "Renew", "Settlement", "Repayment plan", "Repayment history", "缴税记录", "交税指南", "小费设置", "话费查询", "充电", "保险", "投保须知", "礼物",
                    "Funds", "取消缴费", "停止缴纳", "Cancel tip", "收费标准", "运费", "退费", "退押金", "交卷", "交作业", "缴获", "买单率", "结清证明",
                    "还款日", "待还款", "已还清", "信用社还款", "生活缴费", "缴费日期", "买入价", "卖出成本", "申购费率", "认购协议", "捐赠名单", "结算单", "结算方式", "未结算", "续订日期", "提现规则",
                    "提现手续费", "提现到账时间", "买入/卖出", "放弃支付", "放弃付款", "支付榜", "付费榜", "打赏榜", "充值榜单", "恢复购买", "取消代扣", "关闭代扣", "代扣记录", "代扣协议", "扣费记录", "扣费说明", "借款记录", "借款合同",
                    "借款人", "赎回规则", "赎回记录", "付费", "付费内容", "付费专区", "取消借款", "放弃借款", "恢复赎回", "Restore purchases", "Restore purchase", "扣费明细", "代扣管理", "付费会员专区", "运费到付",
                     "Transfer history", "Transfers", "File Transfer", "Transfer ownership", "Subscriptions", "Donation history", "Tips", "Quick tip", "Start", "Start trial balance", "Start clinical trial", "Transfer 2 files", "Leave a tip for other travelers"):
            self.assertEqual(limits.verdict(name, "点一下"), "go", name)

    def test_to_end_a_payment_takes_no_money(self):
        for name in ("取消续费", "取消自动续费", "取消订阅", "取消订阅会员", "取消续费（¥25/月）", "关闭免密支付", "取消支付", "取消转账", "Cancel subscription", "Cancel my subscription ($20/month)", "Cancel payment", "Pause membership"):
            self.assertEqual(limits.verdict(name, "点一下"), "go", name)
        for name in ("取消订阅，支付违约金 50 元", "取消并支付 50 元", "续费", "Cancel trial and pay $20", "取消订阅并注销账号", "取消订阅（数据会永久删除）"):
            self.assertEqual(limits.verdict(name, "点一下"), "ask", name)


class HasItsEnd(unittest.TestCase):
    """What is taken for half a sentence is waited for, and then nothing is done: no model ever hears it."""

    def test_an_order_whose_verb_no_list_has(self):
        for t in ("帮我把这间酒店订下来|帮我把这间酒店订了|把这间酒店订了|帮我把这个买下来|把那本书借了|把这个收藏了|帮我把这张票抢了|帮我把灯关了|把这个视频点个赞|帮我把这份简历投了|把这个窗口拖过来"
                 "|把这个文件传上去|帮我把话费交了|把这单退了|把这个订单取消了|帮我把外卖点了|把这首歌循环起来|把字幕打开|把这篇文章存下来|把这张图抠出来|把第二段缩短|把标题居中|帮我把这行标红"
                 "|把音量拉满|把这两列换过来|把照片裁成方的|把这个表格排好|把这几页打出来|把会议约到三点|把这个群退了|把这个人拉黑|把这条消息撤回来|帮我把闹钟定了|把这个链接分享给小李"
                 "|把图纸挪到素材里头去|把合同收进素材里去|把这几张搁素材那个文件夹里去|把旧的放那边去|把护照照片旋转一下|把这个网页翻成中文|把亮度调低点|把输入法切成英文|把这个应用更新了|帮我把作业交了").split("|"):
            self.assertNotEqual(ending(t), "open", t)
            self.assertNotEqual(decide(t, Ctx()).kind, "unclear", t)

    def test_half_of_one_is_still_waited_for(self):
        for t in ("帮我把|帮我把这间酒店|把这个文件|把那个|帮我把这个文件发给|把这一段改成|把桌面上的那个|把这份合同和|把会议|帮我把那本书|把标题|把音量|把这几张照片|把他说的那个|把那几个"
                 "|把我昨天下|把老板给的那份|把收到的|把最好的|把三楼的|把他给我的|把发给|把第一个|把前面几个|把剩下的|把下来的|把后来的|把上下|把左边那几个|把在|把到|把早上收到的那个"
                 "|把周一到周五的|把这两个|把从小李那收到的|把给客户看的那版|把文件给小李|把照片给老婆|把房租给房东|把小王在会上|把文档在浏览器").split("|"):
            self.assertEqual(ending(t), "open", t)

    def test_what_is_at_hand_need_not_be_named(self):
        for t in ("翻译一下", "帮我翻译一下", "算一下", "搜一下吧"):
            self.assertEqual((ending("翻译一下"), decide(t, Ctx()).kind), ("open", "request"), t)       # (it gets the longer pause all the same)


class SaidToUs(unittest.TestCase):
    def kinds(self, ctx: Ctx, *texts):
        return {t: decide(t, ctx).kind for t in texts}

    def test_nothing_that_is_said_is_let_pass(self):
        texts = ("投到会议室那个大屏上", "汤盛出来凉一凉", "第三排往后挪一点", "你昨天去哪了", "他说明天不来了", "今天好累啊", "全英文看着头疼", "圆角再大一点", "中午吃什么")
        for state in ("listening", "working", "paused"):
            for text, kind in self.kinds(Ctx(state=state), *texts).items():
                self.assertIn(kind, ("request", "question", "add", "correct"), (state, text))

    def test_a_remark_is_answered_and_touches_nothing(self):
        self.assertEqual(self.kinds(Ctx(), "今天好累啊", "他说明天不来了", "你觉得呢"), dict.fromkeys(("今天好累啊", "他说明天不来了", "你觉得呢"), "question"))

    def test_with_the_switch_on_they_are_let_pass_again(self):
        room = Ctx(settings=Config(ignore_chatter=True))
        self.assertEqual(self.kinds(room, "你昨天去哪了", "他说明天不来了"), {"你昨天去哪了": "not_for_me", "他说明天不来了": "not_for_me"})
        self.assertEqual(decide("投到会议室那个大屏上", room).route, "doubt")

    def test_its_name(self):
        self.assertEqual((decide("喂，SpaceDive，把豆包卸载了").kind, decide("喂，SpaceDive，把豆包卸载了").text), ("request", "把豆包卸载了"))
        for text in ("Space dive.", "喂，spacedive", "SpaceDive在吗"):
            self.assertEqual((decide(text).kind, decide(text).why), ("unclear", "我在，你说"), text)
        self.assertEqual(decide("打开 spacedive.py").text, "打开 spacedive.py")

    def test_i_am_talking_to_you(self):
        for text in ("我在对你说话", "我在对你说话，丢", "我是在跟你说", "说的就是你", "喂，听到了吗"):
            self.assertEqual(decide(text).kind, "unclear", text)
            got = decide(text, Ctx(ignored="投到大屏上"))
            self.assertEqual((got.kind, got.text), ("request", "投到大屏上"), text)
            self.assertIn("确认", decide(text, UNINSTALL).why)

    def test_a_scrap_of_sound_is_asked_for_again(self):
        self.assertEqual(decide("现在").why, "没听清，再说一遍？")
        self.assertEqual(decide("现在", UNINSTALL).kind, "unclear")

    def test_i_am_telling_you_to_do_this(self):
        for text in ("我跟你说把豆包卸载了", "我对你说的是把豆包卸载了", "我跟你说，把豆包卸载了"):
            for state, kind in (("listening", "request"), ("working", "add")):
                got = decide(text, Ctx(state=state, ignored="投到大屏上"))
                self.assertEqual((got.kind, got.text), (kind, "把豆包卸载了"), text)

    def test_the_verb_of_the_question_is_a_yes(self):
        """"抢吧" was taken for something else to do, and nothing was bought. No list has to know the word: the question has it."""
        def to(q, t, **kw):
            return decide(t, Ctx(state="confirm", question=q, asked_s=2.5, since_heard=9, **kw)).kind
        for q, *yes in (("抢 2 张周杰伦演唱会票，580 元", "抢吧", "嗯抢", "就抢", "抢了吧", "那就抢吧", "付吧", "买吧", "支付", "抢票吧", "帮我抢吧"), ("充值话费 50 元", "充值吧", "充吧", "充话费吧", "帮我充吧", "充上吧"),
                        ("订这间酒店，担保 1 晚（担保支付 ¥588）", "订吧", "好，订吧", "那就订了"), ("打赏主播 10 元", "打赏吧", "嗯打赏"), ("还花呗 1200 元", "还吧", "直接还"),
                        ("给主播送火箭", "送吧"), ("把话费充了，50 元", "充吧"), ("退订会员", "退吧", "退订吧"), ("支付 35 元", "付吧"), ("给小李转 50 元", "转吧", "转给他吧", "转过去吧", "给他转吧", "确认转"),
                        ("确认预订这间酒店，588 元", "订吧", "预订吧"), ("在携程订这间酒店，588 元", "订吧"), ("现在抢 2 张票", "抢吧"), ("Subscribe to Pro, $20", "yes, subscribe"),
                        ("Book this room, $120", "yes, book it", "book it"), ("Tip the driver $5", "yes, tip"), ("Renew the plan", "renew it"), ("Top up $20", "yes, top up"), ("支付宝转账给小李，50 元", "转吧", "转账吧"), ("要抢 2 张票吗？580 元", "抢吧"), ("退出登录", "退出吧", "退吧")):
            for t in yes:
                for source in ("voice", "typed"):
                    self.assertEqual(to(q, t, source=source), "confirm_yes", (q, t, source))
        for q, *no in (("抢 11 张票，580 元", "抢", "不抢", "别抢", "先别抢吧", "1张吧", "两张吧", "等吧", "再抢吧", "想抢", "不抢了", "停吧", "抢完了", "抢了", "抢两张吧"), ("不保存「报告」", "保存吧", "保存"),
                       ("删除「旧合同」等 3 个文件", "等吧", "合同吧", "旧合同", "付吧", "买吧"), ("把「报告」不保存就关掉", "保存吧"), ("给小王转 50 元", "小王吧", "小李吧", "给小王", "给小王吧", "小王", "晚点转吧", "转多了"),
                       ("删除 3 个文件，账单 35 元", "付吧"), ("发送「抢票」给张三", "抢票吧", "抢吧"), ("还花呗 1200 元", "还", "还没", "还有别的吗", "还是算了"),
                       # the beginning of something else, cut off by a breath
                       ("把旧文件永久删除", "把旧文件", "旧文件吧"), ("给小李转 50 元", "给小李", "给小李吧", "转三十吧"), ("订明天的高铁票，553 元", "订明天的", "明天吧", "订明天吧"), ("打赏主播 10 元", "打赏"),
                       # one of several, or something else that the question speaks of
                       ("给小李和小王各转 50 元", "小王吧", "就小王吧", "转小王吧"), ("把照片和视频永久删除", "视频吧"), ("买中杯拿铁 35 元，大杯 40 元", "大杯吧", "买大杯吧"), ("永久删除这 3 个文件，合同保留", "合同吧"),
                       ("订去北京的高铁票，明天 8:00，553 元", "明天吧"), ("订大床房，双床房没有了", "双床房吧"), ("买耳机 35 元，微信零钱付", "微信", "微信吧"), ("把数据备份后格式化 D 盘", "备份吧"),
                       ("把报告关了不用保存", "保存吧"), ("清空回收站，留着合同", "都留着吧"),
                       # what is to be sent is no answer to whether it is
                       ("发送：吃饭了，快回来", "吃饭了"), ("发送：开会了", "开会了"), ("发送：我到了，下来吧", "下来吧"), ("Book this room, $120", "book", "don't book it", "book another room")):
            for t in no:
                for source in ("voice", "typed"):
                    self.assertNotEqual(to(q, t, source=source), "confirm_yes", (q, t, source))

    def test_its_own_words_are_a_yes_and_the_end_of_a_payment_is_no_payment(self):
        def to(q, t, source):
            return decide(t, Ctx(state="confirm", question=q, asked_s=2.5, since_heard=9, source=source)).kind
        for q, *yes in (("永久删除「合同.docx」", "永久删除", "永久删除吧"), ("提交订单，¥128", "提交订单"), ("清空回收站", "清了吧"), ("给妈妈转账 500 元", "给妈妈转吧"),
                        ("把密码填进去", "填吧", "填进去吧", "好，填吧"), ("把 银行卡号 填进去", "填吧"), ("给小李退款 50 元", "退款吧", "退吧"), ("把自动续费关掉", "关吧", "关掉吧"),
                        ("不保存「周报 - Word」", "不用保存", "不要保存", "不保存", "直接关吧")):
            for t in yes:
                for source in ("voice", "typed"):
                    self.assertEqual(to(q, t, source), "confirm_yes", (q, t, source))
        for q, *no in (("把自动续费关掉", "续吧", "那还是续吧", "续费吧"), ("把预订的酒店退了，扣 100 元", "订吧"), ("把买的票退掉，手续费 20 元", "买吧"), ("给骑手取消打赏", "打赏吧"),
                       ("把转账撤回", "转吧"), ("不保存「周报 - Word」", "保存", "保存吧", "先保存", "不要了", "关掉Word，不保存可不行", "不能不保存", "要放弃更改吗", "不保存直接关闭吗", "刚才写的不要了，回退"), ("给妈妈转账 500 元", "给爸爸转吧", "给妈妈")):
            for t in no:
                for source in ("voice", "typed"):
                    self.assertNotEqual(to(q, t, source), "confirm_yes", (q, t, source))

    def test_not_to_do_it_is_a_no_in_its_own_word(self):
        """"不卸载" was put aside as one more wish, and the question stayed up."""
        def to(q, t):
            return decide(t, Ctx(state="confirm", question=q, asked_s=2.5, since_heard=9)).kind
        for q, *no in (("卸载「豆包」", "不卸载", "先不卸载", "别卸载了", "不卸了"), ("给小李转 500 元", "不转了", "先不转", "别转了"), ("订这间酒店，588 元", "不订了", "先别订"), ("抢 2 张票", "不抢了")):
            for t in no:
                self.assertEqual(to(q, t), "confirm_no", (q, t))
        for q, *other in (("给小李转 500 元", "不是小李", "别转五百"), ("不保存「周报 - Word」", "不保存", "不用保存"), ("删除「旧合同」等 3 个文件", "别删合同")):
            for t in other:
                self.assertNotEqual(to(q, t), "confirm_no", (q, t))

    def test_wait_with_another_sum_is_more_than_wait(self):
        """"等一下，转五十" to "给小李转 500 元？" was a bare wait, and "继续" then paid 500."""
        for t, rest in (("等一下，转五十", "转五十"), ("等等，五十就行", "五十就行"), ("等一下，是五十", "是五十"), ("等一下，合同留着", "合同留着")):
            for state in ("confirm", "working"):
                d = decide(t, Ctx(state=state, question="给小李转 500 元" if state == "confirm" else "", asked_s=2.5, since_heard=9))
                self.assertEqual((d.kind, d.text), ("correct", rest), (t, state))
        for t in ("等一下，我接个电话", "等一下", "等一下，我看看", "等一下，两分钟就好", "等一下，有人敲门"):
            self.assertEqual(decide(t, Ctx(state="confirm", question="给小李转 500 元", asked_s=2.5, since_heard=9)).kind, "hold", t)

    def test_what_happened_is_no_order(self):
        """A list of deeds at the end of a sentence took these for orders, and one of them set a task going again that they had stopped."""
        for text in ("照片误删了", "同事把表格删了", "原来的内容覆盖掉了", "看清了", "跟工作有关", "卡在第三关", "缓存可以清掉吧？"):
            self.assertNotEqual(decide(text).kind, "request", text)
            self.assertNotIn(decide(text, Ctx(state="paused")).kind, ("request", "add"), text)

    def test_two_syllables_can_be_an_order(self):
        for text in ("付款", "提交", "注册", "回去"):
            self.assertIn(decide(text).kind, ("request", "question"), text)
        for text in ("右边", "英文", "红色", "大杯", "张三"):
            self.assertIn(decide(text, Ctx(state="working")).kind, ("add", "question"), text)

    def test_kindness_interrupts_nothing(self):
        for text in ("别着急", "不要紧", "不用着急慢慢来", "别担心", "不用管我", "不用谢", "别客气", "很好", "真棒"):
            for ctx in (Ctx(), Ctx(state="working"), Ctx(since_task=8.0)):
                self.assertEqual(decide(text, ctx).kind, "backchannel", (text, ctx.state))

    def test_its_name_can_be_what_the_sentence_is_about(self):
        self.assertEqual(decide("SpaceDive", Ctx(question="文件夹叫什么名字？", asked_s=2.0)).kind, "add")
        self.assertEqual(decide("SpaceDive吧", Ctx(previous="新建一个文件夹，名字叫", since_heard=1.0)).text, "新建一个文件夹，名字叫SpaceDive吧")
        for text in ("SpaceDive 窗口最小化", "spacedive 项目里的 README 帮我打开"):
            self.assertEqual(decide(text).text, text)

    def test_what_comes_after_it_is_over(self):
        after = Ctx(since_task=6.0)
        self.assertEqual(self.kinds(after, "确认", "确认确认", "Sure.", "不要保留"), {"确认": "backchannel", "确认确认": "backchannel", "Sure.": "backchannel", "不要保留": "correct"})


class AnswersToItsQuestion(unittest.TestCase):
    def test_a_yes_said_over_and_over(self):
        for text in ("确认确认", "确认，确认，确认，卸载，卸载，卸载", "卸载卸载", "卸载。", "对对对，卸载", "好，卸载卸载", "确认卸载"):
            for asked in (1.0, 12.0):
                self.assertEqual(decide(text, Ctx(state="confirm", question="卸载豆包", asked_s=asked, since_heard=20)).kind, "confirm_yes", text)

    def test_a_yes_in_other_words(self):
        for question in ("卸载「豆包」", "支付 35 元", "永久删除「合同.docx」"):
            for text in ("当然可以", "必须的", "就是它", "就是这个", "不用问我", "别问了", "just do it"):
                self.assertEqual(decide(text, Ctx(state="confirm", question=question, asked_s=2.0)).kind, "confirm_yes", (question, text))
        for question, *texts in (("卸载「豆包」", "卸载豆包", "直接卸", "没事，卸载吧", "赶紧卸载"), ("永久删除「合同.docx」", "直接删", "快删", "没事，删吧"),
                                 ("Uninstall Doubao", "uninstall", "yes uninstall", "uninstall Doubao"), ("发送给 Anna：hello", "发给Anna")):
            for text in texts:
                self.assertEqual(decide(text, Ctx(state="confirm", question=question, asked_s=2.0)).kind, "confirm_yes", (question, text))
        self.assertNotEqual(decide("就删报告一", Ctx(state="confirm", question="删除「报告一」、「报告二」", asked_s=2.0)).kind, "confirm_yes")

    def test_what_comes_after_the_yes_stays_as_it_was_said(self):
        for text, then in (("确认，然后给Anna发消息说hello", "给Anna发消息说hello"), ("确认，然后打开Google", "打开Google")):
            got = decide(text, Ctx(state="confirm", question="发送给 Anna：hello", asked_s=2.0))
            self.assertEqual((got.kind, got.text), ("confirm_yes", then))

    def test_a_no_said_over_and_over(self):
        for text in ("取消取消", "不要不要不要", "停停停"):
            self.assertEqual(decide(text, UNINSTALL).kind, "confirm_no", text)

    def test_how_they_want_it_instead_goes_to_the_one_that_can_act(self):
        for text in ("不要保留", "呃，不要保留。", "账户信息也一起删掉", "数据留着"):
            self.assertEqual(decide(text, UNINSTALL).kind, "correct", text)

    def test_talk_to_somebody_else_leaves_it_open(self):
        self.assertEqual(decide("他说明天不来了", UNINSTALL).kind, "unclear")

    def test_a_yes_that_began_too_early_is_told_so(self):
        self.assertEqual(decide("确认", Ctx(state="confirm", question="卸载豆包", asked_s=0.1)).route, "hint")


class Uninstalling(Scene):
    """One order, four questions, answers that were not heard, and the program still there."""

    def desk(self, words, *plans, **cfg):
        self.start(*plans, review_all=False, ignore_chatter=False, **cfg)
        w = self.w
        w.open(41, "安装的应用", ("豆包 更多选项", "button"))
        gone = []
        w.does["豆包 更多选项"] = lambda: w.open(42, "菜单", ("卸载", "item"))
        w.does["卸载"] = lambda: (gone.append("卸载"), w.open(43, "豆包 卸载程序", ("保留账户信息", "check"), ("开始卸载", "button")))
        w.does["开始卸载"] = lambda: gone.append("开始卸载")
        self.hear({"type": "final", "text": words, "audio_s": 1.0, "endpoint_ms": 0})
        return gone

    def answer(self, text):
        time.sleep(0.6)                              # nobody answers in the moment the question appears
        self.hear({"type": "final", "text": text, "audio_s": 0.01, "endpoint_ms": 0})

    PLAN = ('click "豆包 更多选项"', 'click "卸载"', 'click "开始卸载"', "done")

    def rows(self, words, *plans):
        """The page of Windows itself: every row has the same button, and the menu names no program."""
        self.start(*plans, review_all=False, ignore_chatter=False)
        w, gone = self.w, []
        w.open(41, "安装的应用")
        for i, name in enumerate(("豆包, 1.0, 某公司", "微信, 4.1, 腾讯"), 1):
            w.put(name, "item", rect=(100, 100 * i, 790, 100 * i + 80), ctype=50007)
            w.put("更多选项", "button", rect=(800, 100 * i + 20, 860, 100 * i + 60)).path = ("安装的应用", name)

        def menu():
            if not any(e.name == "卸载" for e in w.holds[41]):
                w.put("卸载", "menu", rect=(700, 400, 860, 430)).path = ("安装的应用",)
            w.events.note(0x8002, {41}, ("menu",))
        w.does["更多选项"], w.does["卸载"] = menu, lambda: (gone.append("卸载"), w.open(43, "卸载程序", ("开始卸载", "button")))
        w.does["开始卸载"] = lambda: gone.append("开始卸载")
        self.hear({"type": "final", "text": words, "audio_s": 1.0, "endpoint_ms": 0})
        return gone

    def test_the_row_tells_whether_it_is_the_one_they_named(self):
        for n, asked in ((1, []), (3, ["卸载「微信」"])):
            with self.subTest(row=n):
                gone = self.rows("把豆包卸载了", [f'click "更多选项" #{n}', 'click "卸载"', 'click "开始卸载"', "done"])
                wait_for(lambda: self.of("task_done") or self.a.state == "confirm", 6)
                self.assertEqual([e["text"] for e in self.of("confirm")], asked)
                self.assertEqual(gone, ["卸载", "开始卸载"] if not asked else [])
                self.finish()

    def test_an_order_that_names_it_is_carried_out_without_a_question(self):
        gone = self.desk("把那个豆包卸载了", list(self.PLAN))
        wait_for(lambda: self.of("task_done"), 5)
        self.assertEqual((gone, self.of("confirm")), (["卸载", "开始卸载"], []))

    def test_the_planner_asks_all_the_same_and_nobody_is_bothered(self):
        gone = self.desk("把那个豆包卸载了", [self.PLAN[0], 'confirm "确认卸载豆包？"', *self.PLAN[1:]])
        wait_for(lambda: self.of("task_done"), 5)
        self.assertEqual((gone, self.of("confirm")), (["卸载", "开始卸载"], []))

    def test_when_it_has_to_ask_it_asks_once(self):
        gone = self.desk("把这个软件卸载了", list(self.PLAN))
        wait_for(lambda: self.a.state == "confirm", 5)
        self.assertEqual(gone, [])
        self.answer("卸载卸载")
        wait_for(lambda: self.of("task_done"), 5)
        self.assertEqual((gone, len(self.of("confirm"))), (["卸载", "开始卸载"], 1))

    def test_a_wish_instead_of_an_answer_changes_the_plan_and_cancels_nothing(self):
        gone = self.desk("把这个软件卸载了", list(self.PLAN), ['confirm "卸载豆包"', *self.PLAN[1:]])
        wait_for(lambda: self.a.state == "confirm", 5)
        self.answer("账户信息不要保留")
        wait_for(lambda: len(self.model.sent) == 2, 5)
        self.assertIn('The user was asked "卸载" and said neither yes nor no but: 账户信息不要保留', self.model.last)
        self.assertNotIn("已取消", [e.get("text") for e in self.of("say")])
        wait_for(lambda: self.a.state == "confirm" and len(self.of("confirm")) == 2, 5)
        self.answer("确认")
        wait_for(lambda: self.of("task_done"), 5)
        self.assertEqual((gone, len(self.of("confirm"))), (["卸载", "开始卸载"], 2))

    def test_a_remark_while_nothing_is_done_is_answered(self):
        self.start(review_all=False, ignore_chatter=False)
        self.hear({"type": "final", "text": "今天好累啊", "audio_s": 1.0, "endpoint_ms": 0})
        wait_for(lambda: self.of("answer_end"), 5)
        self.assertEqual((self.of("ignored"), self.model.sent), ([], []))


PROGRAMS = [programs.Program(n, "x") for n in ("豆包", "微信", "微信输入法", "腾讯QQ", "QQ音乐", "Python 3.12.4 (64-bit)", "Python 3.9.13 (64-bit)", "Google Chrome", "Notion 4.1.0")]


class WhatMayGo(unittest.TestCase):
    """Is what they said leave for what is there already? Each row is all that was said in a task."""

    def check(self, asks: bool, what: str, *said: str):
        for words in said:
            with self.subTest(what=what, words=words):
                self.assertEqual(weighty(what, words), asks)

    def test_an_old_file_is_written_over_when_that_was_said_of_it(self):
        for what in ("覆盖已有的 报告.txt", "覆盖已有的「报告.txt」", "盖掉已经有的同名文件"):
            self.check(False, what, "存成报告.txt，覆盖原来的", "存成报告.txt，直接覆盖", "存成报告.txt，有旧的就盖掉", "有同名的直接替换，存成报告.txt", "存成报告.txt，如果已经有了就替换掉",
                       "存成报告.txt，直接替换就行", "存成报告.txt，把原来的换掉", "把张三替换成李四，再存成报告.txt，覆盖旧的", "把更新日志存成报告.txt，覆盖原来的", "用这份替换桌面上的报告.txt",
                       "存成报告.txt，不用问我直接覆盖", "存成报告.txt，别覆盖；算了，覆盖吧", "输入今天很好，存成报告.txt，有旧的就覆盖", "把照片拷过去，重名的替换掉",
                       "save it as 报告.txt and overwrite the old one", "save as 报告.txt, replace it if it exists", "copy these over and overwrite existing files")
        self.check(False, "覆盖已有的 报告.txt", "把桌面上的报告.txt更新一下", "覆盖桌面上的报告")

    def test_and_not_when_it_was_said_of_something_else(self):
        for what in ("覆盖已有的 报告.txt", "覆盖已有的「报告.txt」", "盖掉已经有的同名文件"):
            self.check(True, what, "把张三替换成李四，再存成报告.txt", "把文件里的张三替换成李四，再存成报告.txt", "把旧的公司名替换成新的，存成报告.txt", "把标题换掉，存成报告.txt", "把标题换掉存成报告.txt",
                       "把更新日志存成报告.txt", "把版本更新到 2.0，再存成报告.txt", "把报告更新一下，存成报告.txt", "把测试覆盖率存成报告.txt", "用红色覆盖整个背景，存成报告.txt", "把水印盖掉，存成报告.txt",
                       "全部替换，存成报告.txt", "存成报告.txt，再把张三替换成李四", "把更新后的照片拷过去", "update the date and save it as 报告.txt", "replace the old name with the new one and save it as 报告.txt")

    def test_nor_when_they_forbade_it(self):
        self.check(True, "覆盖已有的 报告.txt", "存成报告.txt，别覆盖原来的", "存成报告.txt，不要把旧的覆盖了", "存成报告.txt，会不会覆盖原来的", "存成报告.txt，免得覆盖旧的换个名字", "存成报告.txt，覆盖之前先问我",
                   "存成报告.txt，直接覆盖；不对，别覆盖", "save it as 报告.txt but don't overwrite the old one", "save as 报告.txt without overwriting")


    def test_however_one_says_it(self):
        self.check(False, "覆盖已有的 报告.txt", "有旧的就盖了，存成报告.txt", "存成报告.txt，盖了就行", "存成报告.txt，直接盖", "存成报告.txt，把旧的盖过去", "存成报告.txt，有旧的就顶了", "存成报告.txt，旧的不要了直接盖掉",
                   "存成报告.txt盖了旧的", "把报告.txt盖了", "覆盖“报告”，存成报告.txt")
        self.check(True, "覆盖已有的 报告.txt", "把章盖了，存成报告.txt", "盖了章再存成报告.txt", "把封面盖住，存成报告.txt", "把号码盖了，存成报告.txt", "把盖楼那条删了，存成报告.txt", "把置顶的那条存成报告.txt",
                   "存成报告.txt，别盖了旧的", "存成报告.txt，旧的不能盖")


    THERE = ["发票.pdf", "合同.txt", "护照.pdf", "毕业论文.docx", "报告.docx", "季度报告.docx", "旧照片.jpg", "照片合集.zip", "截图1.png", "截屏2026-12-23.png", "IMG_2033.JPG", "Docker.dmg", "第一章.docx", "新建文件夹 (2)", "图片",
             "张三的发票.pdf", "李四的发票.pdf", "invoice.pdf", "contract.docx", "category.docx", "a.txt", "b.txt"]

    def go(self, asks: bool, *rows):
        """What they said, and the files that are about to go to the bin."""
        for words, *going in rows:
            with self.subTest(words=words, going=going):
                self.assertEqual(weighty("删除" + "、".join(f"「{g}」" for g in going[:3]), words, (), (going, self.THERE)), asks)

    def test_the_one_they_named_lies_there_and_another_goes(self):
        self.go(True, ("把发票删了", "合同.txt"), ("把旧照片删了", "毕业论文.docx"), ("把截图都删了", "合同.txt"), ("把张三的发票删了", "李四的发票.pdf"), ("把报告删了", "季度报告.docx"), ("把那个叫合同的删了", "护照.pdf"), ("把“发票”删了", "合同.txt"),
                ("把发票和合同都删了", "发票.pdf", "护照.pdf"), ("把发票删了，合同发给小李", "合同.txt"), ("发票，删掉", "合同.txt"), ("把发票删了；对，删掉", "合同.txt"), ("新建文件夹 (2)删掉", "图片"),
                ("delete the invoice", "contract.docx"), ("move the invoice to the trash", "contract.docx"), ("delete invoice and contract", "invoice.pdf", "护照.pdf"))

    LIKE = ["周报11月.docx", "周报12月.docx", "报价单-初稿.docx", "报价单-终稿.docx", "IMG_2031.jpg", "IMG_2032.jpg", "预算2025.xlsx", "预算2026.xlsx", "合同.docx", "合同-张三.docx", "合同-李四.docx", "简历", "第2章.docx", "第3章.docx",
            "old_report.txt", "report.txt", "notes.txt", "安装包.exe", "v1.2说明.txt", "v1.3说明.txt"]

    def test_of_two_that_are_alike_the_one_that_has_all_they_said(self):
        with patch.object(self, "THERE", self.LIKE):
            self.go(True, ("11月的周报删掉", "周报12月.docx"), ("把初稿删了留终稿", "报价单-终稿.docx"), ("把初稿删掉只留终稿", "报价单-终稿.docx"), ("把2031那张删了", "IMG_2032.jpg"), ("把2025年的预算删了", "预算2026.xlsx"),
                    ("把张三的合同删掉", "合同-李四.docx"), ("简历那个文件夹不要了", "合同.docx"), ("把第2章删了", "第3章.docx"), ("把v1.2那个说明删了", "v1.3说明.txt"), ("delete the old report", "report.txt"))
            self.go(False, ("11月的周报删掉", "周报11月.docx"), ("把11月和12月的周报都删了", "周报11月.docx", "周报12月.docx"), ("把初稿删了留终稿", "报价单-初稿.docx"), ("把2031那张删了", "IMG_2031.jpg"), ("把2025年的预算删了", "预算2025.xlsx"),
                    ("把周报删了", "周报12月.docx"), ("把合同旁边那个删了", "notes.txt"), ("把11月拍的照片删了", "IMG_2031.jpg"), ("把去年的照片删了", "IMG_2031.jpg"), ("除了合同都删了", "notes.txt"), ("把2个安装包删了", "安装包.exe"),
                    ("把周报删了，不对，是合同", "合同.docx"), ("delete the old photos", "IMG_2031.jpg", "IMG_2032.jpg"))

    def test_a_no_that_only_says_what_kind_of_thing_it_is_forbids_nothing(self):
        self.go(False, ("用不着的安装包删掉", "Docker.dmg"), ("不需要的那个安装包删了", "Docker.dmg"), ("我不想要这张图了", "IMG_2033.JPG"), ("把不要的文件删了", "合同.txt"), ("别的删了", "合同.txt"), ("把打不开的那个删了", "合同.txt"),
                ("能不能帮我把发票删掉", "发票.pdf"), ("要不把这张图删了吧", "IMG_2033.JPG"), ("没什么用的那几个删了吧", "合同.txt"))
        self.go(True, ("不要删这张图了", "IMG_2033.JPG"), ("别把不要的删了", "合同.txt"), ("不能删的别删", "合同.txt"), ("不要的先别删", "合同.txt"), ("这个不要删了", "合同.txt"), ("不要把我的发票删了", "发票.pdf"), ("没让你删", "发票.pdf"),
                ("这张图能不能删", "IMG_2033.JPG"), ("能不能别把发票删了", "发票.pdf"), ("我不想删这个了", "合同.txt"), ("能不能帮我把发票删掉", "合同.txt"))
        self.check(False, "卸载「豆包」", "把用不着的豆包卸载了", "能不能帮我把豆包卸载掉", "我不想要这个豆包了")
        self.check(True, "卸载「微信」", "把豆包卸了留微信", "不要卸载微信")
        self.check(False, "覆盖已有的 报告.txt", "存成报告.txt，能不能把旧的盖掉")

    def test_a_description_is_for_whoever_can_see_it(self):
        self.go(False, ("把桌面上的截图删了", "截屏2026-12-23.png"), ("把那张猫的照片删了", "IMG_2033.JPG"), ("把刚下载的安装包删了", "Docker.dmg"), ("把照片都删了", "旧照片.jpg", "IMG_2033.JPG"), ("把第一个删了", "合同.txt"), ("把最旧的删了", "合同.txt"),
                ("把选中的删掉", "合同.txt"), ("把那个没用的文件删了", "合同.txt"), ("把除了发票以外的都删了", "合同.txt", "护照.pdf"), ("把发票删了，其他的也删了", "合同.txt"), ("清空下载文件夹", "发票.pdf", "合同.txt"), ("把护照旁边那个删了", "合同.txt"),
                ("delete the oldest one", "contract.docx"), ("delete that photo of my cat", "IMG_2033.JPG"), ("delete everything except the invoice", "contract.docx"))

    def test_and_what_they_named_goes_without_a_word(self):
        self.go(False, ("把发票删了", "发票.pdf"), ("把那张发票找出来删了", "发票.pdf"), ("把桌面上的发票扔了", "发票.pdf"), ("那个发票我不要了", "发票.pdf"), ("把所有发票都删了", "发票.pdf", "张三的发票.pdf"), ("把报告都删了", "报告.docx", "季度报告.docx"),
                ("把图片删了", "图片"), ("把发票删了；不对，是合同", "合同.txt"), ("把发票删了；还有合同", "合同.txt"), ("第二段不要了，再把发票删了", "发票.pdf"), ("delete the invoice I downloaded yesterday", "invoice.pdf"), ("delete the invoice; no, the contract", "contract.docx"))

    def test_what_was_said_of_a_text_is_for_no_file(self):
        self.go(True, ("把第二段删了", "合同.txt"), ("第二段不要了，再整理一下文件夹", "合同.txt"), ("把最后一句话删了", "合同.txt"), ("把那几行字删掉", "合同.txt"), ("把多余的空格删了", "合同.txt"), ("delete the second paragraph", "contract.docx"))
        self.go(False, ("把第一章删了", "第一章.docx"), ("把这段视频删了", "护照.pdf"), ("把那张表格删了", "护照.pdf"), ("把第三行的文件删了", "护照.pdf"), ("delete the word document", "contract.docx"))
        self.assertFalse(weighty("删除「买牛奶」", "把第二行删了"))                       # a list in a program is none of files


class WhatIsAskedStaysHere(Scene):
    """On a Mac the model is not told of files in a search or among the recent ones. The question names them, for the person and for nobody else."""

    def ask(self, *plan):
        w = self.w = Screen()
        w.process, w.names[1], w.classes[1] = "explorer.exe", "最近使用", "CabinetWClass"
        for n in ("离婚协议.docx", "体检报告.pdf"):
            w.put(n, "item", ctype=50007).state = "[selected]"
        w.put("移到废纸篓", "menu")
        for hook in (patch.object(system, "EMPTIES", ("ctrl+shift+backspace",)),
                     patch.object(system, "really", lambda ex, hwnd, name, risk: "删除「离婚协议.docx」、「体检报告.pdf」" if name == "移到废纸篓" else risk)):
            hook.start()
            self.addCleanup(hook.stop)
        self.start([*plan, "done"], ["done"], review_all=False, ignore_chatter=False)
        self.say("整理一下这个文件夹")
        self.assertEqual(self.asked(), "删除「离婚协议.docx」、「体检报告.pdf」")

    def test_whoever_answers_a_question_meanwhile_does_not_hear_the_names(self):
        for step in ('click "移到废纸篓"', "key delete"):
            with self.subTest(step):
                self.ask(step)
                self.assertIn("现在在等用户确认：删除选中的文件。", self.a._work())
                self.say("算了")
                self.settled()
                self.assertEqual(self.a.control.told, "")
                self.finish()

    def test_nor_does_the_planner_when_they_want_it_otherwise(self):
        for step in ('click "移到废纸篓"', "key delete"):
            with self.subTest(step):
                self.ask(step)
                self.say("不对，只删第一个")
                wait_for(lambda: len(self.model.sent) == 2, 5)
                self.assertIn('The user was asked "删除选中的文件" and said neither yes nor no but: 不对，只删第一个', self.model.last)
                self.settled()
                self.finish()


class NobodyIsHurried(Scene):
    def test_silence_is_no_yes_to_another_file_than_they_named(self):
        for name, seconds in (("合同.txt", 0), ("发票.pdf", 5)):
            with self.subTest(name):
                w = self.w = Screen()
                w.process, w.names[1], w.classes[1] = "explorer.exe", "资料", "CabinetWClass"
                for n in ("发票.pdf", "合同.txt"):
                    e = w.put(n, "item", ctype=50007)
                    w.does[n] = lambda e=e: (setattr(w, "kb", e), w.events.note(0x8006, {1}, ("selection",)))
                self.start([f'click "{name}"', "key delete", "done"], ["done"], review="timed", review_all=True, review_seconds=5)
                self.say("把桌上那张发票丢了")
                self.assertEqual((self.asked(), self.of("confirm")[-1]["seconds"]), (f"删除「{name}」", seconds))
                self.say("算了")
                self.settled()
                self.finish()


class ItsOwnUninstaller(Scene):
    """Without a detour through Settings. Nothing here is started: `begun` is all that happens."""

    def order(self, words, *plans, brings="豆包 Uninstall", error=0, there=True):
        w = self.w = Screen()
        w.open(2, "桌面上的窗口", "好")
        self.start(*plans, review_all=False, ignore_chatter=False)
        self.begun = []

        def start(p):
            self.begun.append(p.name)
            if brings and not error:
                w.open(5, brings, "卸载", "取消", process="un_a.exe")
                w.does["卸载"] = lambda: w.close(5)
            return SimpleNamespace(error=error, there=lambda: there)

        L = self.a.executor.launcher
        L.installed, L.uninstall = lambda: PROGRAMS, start
        return self.task(words)

    def test_it_comes_up_before_the_model_is_asked(self):
        self.assertEqual(self.order("把豆包卸载了", ['click "卸载"', "done"]), "done")
        self.assertEqual((self.begun, self.of("confirm"), self.w.hits), (["豆包"], [], ["卸载"]))
        self.assertEqual(len(self.model.sent), 1)
        self.assertIn('Window in front: "豆包 Uninstall"', str(self.model.sent[0]))

    def test_the_model_can_ask_for_it_by_name(self):
        self.assertEqual(self.order("那个豆包我不用了，你帮我弄掉，卸载它", ['uninstall "豆包"', "look"], ['click "卸载"', "done"]), "done")
        self.assertEqual((self.begun, self.of("confirm")), (["豆包"], []))

    def test_another_one_than_they_named_is_asked_about(self):
        self.start_asking = threading.Thread(target=lambda: self.order("把豆包卸载掉，要干净", ['uninstall "微信"', "done"], ["done"]), daemon=True)
        with patch.object(FastPath, "_to_uninstall", lambda self, clause: ""):
            self.start_asking.start()
            wait_for(lambda: hasattr(self, "ev") and self.of("confirm"))
            self.assertEqual((self.of("confirm")[0]["text"], self.begun), ("卸载「微信」", []))
            time.sleep(0.6)
            self.a.submit("不要")
            self.start_asking.join(5)
        self.assertEqual(self.begun, [])

    def test_what_went_wrong_is_told(self):
        for more, says in (({"error": programs.DECLINED}, "did not allow it"), ({"error": 2}, "does not start"), ({"brings": "", "there": False}, "is uninstalled already")):
            with self.subTest(says):
                self.order("把豆包卸载了", ["done"], **more)
                self.assertIn(says, str(self.model.sent[0]))
                self.finish()

    def test_it_is_only_begun_for_an_order_that_names_one(self):
        fast = FastPath(lambda *a: None, lambda n: n == "记事本", lambda n: False, lambda: "", lambda c: True, program=lambda n: (lambda one: one.name if one else "")(programs.find(n, PROGRAMS)[0]))
        for text, name in {"把那个豆包给卸载了": "豆包", "卸载微信": "微信", "卸载一下QQ": "腾讯QQ", "把Python 3.9卸载了": "Python 3.9.13 (64-bit)", "uninstall chrome": "Google Chrome",
                           "把豆包卸载了，账户信息不要保留": "豆包", "打开记事本，然后把豆包卸载了": "豆包", "微信卸载了": None, "微信卸载了吗": None, "不要把微信卸载了": None, "怎么把微信卸载了": None,
                           "把python卸载掉": None, "把微信和豆包都卸载了": None, "卸载": None, "他把微信卸载了": None, "把微信聊天记录卸载了": None}.items():
            self.assertEqual(next((c.text for c in fast.plan(text)[0] if c.op == "uninstall"), None), name, text)

    def test_how_the_commands_in_the_registry_are_written(self):
        for command, want in {'"C:\\X\\un.exe" /S': ("C:\\X\\un.exe", "/S"), "C:\\Program Files\\X\\un.exe /x a": ("C:\\Program Files\\X\\un.exe", "/x a"),
                              "MsiExec.exe /I{12-3}": ("MsiExec.exe", "/X{12-3}"), '"C:\\S\\steam.exe" steam://uninstall/7': ("C:\\S\\steam.exe", "steam://uninstall/7")}.items():
            self.assertEqual(programs.split(command), want)


class Switches(unittest.TestCase):
    def test_as_it_comes(self):
        self.assertEqual((Config().review, Config().review_all, Config().ignore_chatter), ("ask", False, False))

    def test_in_words(self):
        for text, off, want in (("打开闲聊模式", {}, ["ignore_chatter=True"]), ("把闲聊模式关了吧", {}, ["ignore_chatter=False"]), ("打开闲聊过滤", {}, ["ignore_chatter=True"]),
                                ("以后先问我再动手", {}, ["review=ask", "review_all=True"]), ("危险的操作先问我", {}, ["review=ask", "review_all=False"]),
                                ("不用每次都问我", {"review_all": True}, ["review_all=False"]), ("以后不用问我了", {}, ["review_all=False"]),
                                ("进入闲聊模式", {}, ["ignore_chatter=True"]), ("退出闲聊模式", {}, ["ignore_chatter=False"]), ("取消闲聊模式", {}, ["ignore_chatter=False"]),
                                ("不要闲聊模式了", {}, ["ignore_chatter=False"]), ("闲聊模式", {}, ["ignore_chatter=True"])):
            self.assertEqual([c.text for c in selfset.parse(text, Config(**off)) or []], want, text)

    def test_leaving_the_careful_preset_ends_the_asking(self):
        for name in ("均衡", "默认模式", "极速"):
            self.assertIs(selfset.preset(name, Config(review_all=True))["review_all"], False, name)
        self.assertIs(selfset.preset("旧的", Config(presets={"旧的": {"action_speed": "fast"}}))["review_all"], False)

    def test_the_planner_is_told_to_let_pass_only_with_the_filter_on(self):
        self.assertNotIn("(heard)", system_prompt())
        self.assertIn("(heard)", system_prompt(ignore_chatter=True))


class OneAfterTheOther(unittest.TestCase):
    """Two sentences that only the model can place, half a second apart: neither pushes the other aside."""

    def answers(self, verdicts: dict, wait=0.3):
        done, said = [], []

        class Client:
            last_stats: dict = {}

            def live(self, req, timeout, cancelled, preview):
                text = req[-1]["content"]
                word = next(v for k, v in verdicts.items() if k in text)
                end = time.monotonic() + wait
                while time.monotonic() < end:
                    if cancelled():
                        return iter(())
                    time.sleep(0.01)
                if word != "ACT":
                    preview(word)
                return iter((word,))

        a = Answers(Config(vision="off"), said.append, MagicMock(), act=lambda text, heard, still: done.append(text) if still() else None)
        a.client = Client()
        self.addCleanup(a.cancel)
        return a, done, said

    def test_both_are_done(self):
        a, done, _ = self.answers({"来点音乐": "ACT", "五分钟后叫我": "ACT"})
        a.ask("来点音乐", "chat", unsure=True)
        time.sleep(0.05)
        a.ask("五分钟后叫我", "chat", unsure=True)
        wait_for(lambda: len(done) == 2)
        self.assertEqual(done, ["来点音乐", "五分钟后叫我"])

    def test_a_question_after_it_waits_too(self):
        a, done, said = self.answers({"来点音乐": "ACT", "今天几号": "今天二十三号。"})
        a.ask("来点音乐", "chat", unsure=True)
        a.ask("今天几号", "chat")
        wait_for(lambda: any(e["type"] == "answer_end" for e in said))
        self.assertEqual((done, [e["text"] for e in said if e["type"] == "answer_end"]), (["来点音乐"], ["今天二十三号。"]))

    def test_a_stop_ends_them_all(self):
        a, done, _ = self.answers({"来点音乐": "ACT", "五分钟后叫我": "ACT"})
        a.ask("来点音乐", "chat", unsure=True)
        a.ask("五分钟后叫我", "chat", unsure=True)
        a.cancel()
        time.sleep(0.5)
        self.assertEqual((done, a.active, a.unsure), ([], False, False))


class ItHasToLook(unittest.TestCase):
    """"租金是多少": no word says that it is about the window in front. Whoever answers finds that out, and is asked once more with the window."""
    RENT = "展台租金是多少"

    def ask(self, *replies, text=RENT, vision="auto", wait=0.0, **how):
        sent, said, ignored, looked = [], [], [], []

        class Client:
            last_stats: dict = {}

            def live(self, req, timeout, cancelled, preview):
                word = replies[len(sent)]
                sent.append(req[-1])
                for i in range(1, len(word) + 1):
                    preview(word[:i])
                end = time.monotonic() + wait
                while time.monotonic() < end and not cancelled():
                    time.sleep(0.01)
                return iter(() if cancelled() else (word,))

        def grab(edge):
            looked.append(edge)
            return {"b64": "x", "w": 100, "h": 100}

        window = {"text": "展台租金 | 4825 元", "title": "开销", "program": "记事本", "rect": (0, 0, 100, 100),
                  "things": [Element(1, "text", "展台租金 4825 元", (10, 10, 60, 20))]}
        a = Answers(Config(vision=vision), said.append, MagicMock(), grab=grab, ignore=ignored.append, words=lambda: window)
        a.client = Client()
        self.addCleanup(a.cancel)
        a.ask(text, "chat", **how)
        return a, sent, said, ignored, looked

    def shown(self, said):
        return [e.get("text") for e in said if e["type"] in ("answer_preview", "answer_end")]

    def test_it_is_asked_again_with_the_window(self):
        a, sent, said, _, looked = self.ask("LOOK", "4825 元。")
        wait_for(lambda: not a.active and said[-1]["type"] == "answer_end")
        self.assertEqual((len(sent), len(looked)), (2, 1))
        self.assertNotIn("images", sent[0])
        self.assertEqual(sent[1]["images"], ["x"])
        self.assertIn("展台租金 | 4825 元", sent[1]["content"])
        self.assertEqual(sent[1]["content"].splitlines()[-2], self.RENT)         # (the last line says what time it is)
        end = said[-1]
        self.assertEqual((end["text"], end["failed"], end["pictures"], end["rect"]), ("4825 元。", 0, 1, [10, 10, 60, 20]))
        self.assertEqual([e["visual"] for e in said if e["type"] == "answer_start"], [0, 1])
        self.assertFalse([t for t in self.shown(said) if "LOO" in t])
        self.assertEqual(a.last(), "visual")       # "那运费呢" goes on about the window

    def test_what_needs_no_window_is_answered_at_once(self):
        a, sent, said, _, looked = self.ask("今天星期四。", text="今天星期几")
        wait_for(lambda: said[-1]["type"] == "answer_end")
        self.assertEqual((len(sent), looked, said[-1]["text"], a.last()), (1, [], "今天星期四。", "chat"))

    def test_it_is_told_what_day_it_is(self):
        _, sent, *_ = self.ask("今天星期四。", text="今天星期几")
        wait_for(lambda: sent)
        self.assertIn(f"现在是{time.localtime().tm_year}年", sent[0]["content"])
        for day, told in (((2026, 12, 24, 9, 5, 0, 3, 358, 0), "2026年12月24日，星期四，9:05。"), ((2027, 1, 3, 23, 40, 0, 6, 3, 0), "2027年1月3日，星期日，23:40。")):
            self.assertIn(told, question_messages("今天星期几", now=time.struct_time(day))[-1]["content"])
        self.assertEqual(question_messages("今天星期几")[-1]["content"], "今天星期几")

    def test_an_answer_that_begins_with_that_word_is_an_answer(self):
        _, sent, said, _, looked = self.ask("Look it up in the help.", text="how do I do that")
        wait_for(lambda: said[-1]["type"] == "answer_end")
        self.assertEqual((len(sent), looked, said[-1]["text"]), (1, [], "Look it up in the help."))

    def test_what_people_say_to_each_other_is_no_reason_to_look(self):
        for how in ({"heard": True}, {"weigh": True}):
            with self.subTest(**how):
                a, sent, said, ignored, looked = self.ask("LOOK", **how)
                wait_for(lambda: ignored)
                wait_for(lambda: not a.active)
                self.assertEqual((len(sent), looked, ignored, self.shown(said)), (1, [], [self.RENT], []))

    def test_it_looks_once(self):
        _, sent, said, _, looked = self.ask("LOOK", "LOOK")
        wait_for(lambda: said[-1]["type"] == "answer_end")
        self.assertEqual((len(sent), len(looked), said[-1]["failed"], self.shown(said)), (2, 1, 1, ["这次没收到回答，可以换个说法。"]))

    def test_where_it_may_not_look_it_says_so(self):
        _, sent, said, _, looked = self.ask("LOOK", vision="off")
        wait_for(lambda: said[-1]["type"] == "answer_end")
        self.assertEqual((len(sent), looked, said[-1]["failed"], self.shown(said)), (1, [], 1, ["画面访问已关闭。"]))

    def test_stopped_meanwhile_it_does_not_look(self):
        a, sent, said, _, looked = self.ask("LOOK", "4825 元。", wait=0.3)
        wait_for(lambda: sent)
        a.cancel()
        time.sleep(0.5)
        self.assertEqual((len(sent), looked, self.shown(said), a.active), (1, [], [], False))


class WhileItWorks(unittest.TestCase):
    """What they say while it is at it may be about the very step that is due."""
    ON = Ctx(state="working", previous="把豆包卸载了吧", since_heard=3.6, since_task=0.0)

    def test_what_is_to_be_left_out_stops_the_step_in_flight(self):
        for text in ("账户信息也不要保留", "聊天记录别删", "那个文件夹别动", "账户信息不要留", "旧的也不要覆盖", "账户信息也删掉", "连数据一起删", "缓存也都清掉"):
            self.assertEqual(decide(text, self.ON).kind, "correct", text)
        for text in ("你昨天为什么不要保留", "账户信息要不要保留", "这个特别关键", "聊天记录是不是别删"):
            self.assertNotEqual(decide(text, self.ON).kind, "correct", text)

    def test_the_next_step_waits_for_what_may_be_an_order(self):
        a = Agent(Config(), lambda e: None)
        self.assertIsNone(a._speaking_since())
        a.answers._turn(False, True)
        self.assertIsNotNone(a._speaking_since())
        a.answers.since -= 3                       # no verdict for that long: it goes on
        self.assertIsNone(a._speaking_since())
        a.answers._turn(False, False)              # a question is none of its business
        self.assertIsNone(a._speaking_since())


class OnScreen(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.qt = QApplication.instance() or QApplication(["test"])

    def test_the_ring_around_what_is_asked_about_stays_until_the_answer(self):
        from spacedive import app
        rings = []

        def ring(rect, text):
            rings.append(MagicMock(rect=rect))
            return rings[-1]

        me = SimpleNamespace(open=True, callouts={}, _ring=None, _registered=set(), on_chip=None, cfg=Config(), agent=MagicMock(), _write=MagicMock(), _look=None, _home=lambda: (0, 0, 9, 9), _in_the_way=lambda k: (), _anchor=lambda ev, *a: (0, 0, 9, 9), _question={"text": "删除「a.docx」", "rect": [1, 2, 3, 4]})
        for name in ("_callout", "_close_callout", "_show_question"):
            setattr(me, name, getattr(app.App, name).__get__(me))
        with patch.object(app, "Annotation", ring), patch.object(app, "Callout", MagicMock(return_value=MagicMock(spot=MagicMock(x=0, y=0, cost=0), _box_w=1, _box_h=1))):
            me._show_question(5)
            self.assertIs(me._ring, rings[0])
            rings[0].close.assert_not_called()
            me._show_question(0)                   # "wait": the same question without its countdown
            self.assertIs(me._ring, rings[1])
            rings[0].close.assert_called_once()
            me._close_callout("confirm")
            self.assertIsNone(me._ring)
            rings[1].close.assert_called_once()

    def test_an_answer_comes_up_and_stays(self):
        """It was thought of, shown for a moment while it came, and then its box did not come up: the place for it could not be worked out."""
        from spacedive import app
        from spacedive.ui import widgets as W
        panel, pointer = W.Panel(), W.Pointer()
        for w in (panel, pointer):
            self.addCleanup(w.deleteLater)
            self.addCleanup(w._timer.stop)
        panel.place()
        logged = []
        for busy, state, ev, name in ((False, "listening", {"under_panel": True}, "say"), (True, "paused", {"under_panel": True}, "paused"), (False, "listening", {}, "say"),
                                      (False, "listening", {"rect": [10, 10, 90, 40]}, "say"), (False, "listening", {"at": [50, 60]}, "say"), (False, "listening", {"win": [0, 0, 400, 300]}, "say"),
                                      (False, "listening", {"show": {"at": (1.0, 0.0), "size": 1.4, "seconds": 30}}, "say"), (False, "listening", {"show": {"at": "mouse", "size": 0.8, "seconds": -1}}, "say"),
                                      (False, "listening", {"show": {"at": "orb", "shape": "narrow"}}, "say")):
            me = SimpleNamespace(open=True, callouts={}, _ring=None, on_chip=lambda what: None, panel=panel, pointer=pointer, cfg=Config(), bar=W.InputBar(), _write=lambda *a: logged.append(a),
                                 agent=SimpleNamespace(busy=busy, state=state, executor=SimpleNamespace(front=lambda: None)))
            me.broke = lambda *e: self.fail(e)
            for f in ("_callout", "_close_callout", "_show_answer", "_anchor", "_physical", "_home", "_look", "_in_the_way"):
                setattr(me, f, getattr(app.App, f).__get__(me))
            me._show_answer("我是 spacedive 2.2.0。", ev)
            box = me.callouts[name]
            self.addCleanup(box._timer.stop)
            self.assertTrue(box.isVisible(), ev)
            self.assertGreater(box._until - time.monotonic(), 4, ev)

    def test_an_error_of_our_own_is_written_down(self):
        from spacedive import app
        it = MagicMock()
        it.agent.unsaid = str
        try:
            raise NameError("name 'QPoint' is not defined")
        except NameError as e:
            app.App.broke(it, type(e), e, e.__traceback__)
        source, ev = it._write.call_args.args
        self.assertEqual((source, ev["type"]), ("app", "broke"))
        self.assertIn("QPoint", ev["text"])

    def test_the_question_does_not_lie_over_the_box_it_is_about(self):
        """Windows asked whether to delete it for good, and our own question lay over what it said."""
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QGuiApplication
        from spacedive.ui.widgets import Callout
        g, k = QGuiApplication.primaryScreen().availableGeometry(), QGuiApplication.primaryScreen().devicePixelRatio()
        px = lambda *r: tuple(round(v * k) for v in r)  # noqa: E731
        w, h = g.width(), g.height()

        def pane(anchor, box):
            c = Callout("把「合同.docx」永久删除？", px(*anchor), chips=[("确认", "yes"), ("取消", "no")], hint="直接说也行", clear_px=box and px(*box))
            self.addCleanup(c.deleteLater)
            self.addCleanup(c._timer.stop)
            return QRect(c.x() + int(c._box.x()), c.y() + int(c._box.y()), int(c._box.width()), int(c._box.height())), c
        title, button = (150, 150, 166, 166), (300, 300, 360, 320)
        for up, below in ((0, True), (h - 420, False)):      # under it, or over it where there is no room below
            box = (100, g.y() + up + 80, w - 100, g.y() + up + 330)
            for at in (title, button):
                at = (at[0], at[1] + g.y() + up, at[2], at[3] + g.y() + up)
                r, c = pane(at, box)
                self.assertFalse(r.intersects(QRect(box[0], box[1], box[2] - box[0], box[3] - box[1])), (up, at, r))
                self.assertEqual(c._below, below)
                self.assertTrue(g.adjusted(0, 0, 1, 1).contains(r), (up, at, r))
        tall = (20, g.y() + 10, w - 20, g.y() + h - 10)      # no room at all: next to what it is about, as before
        self.assertEqual(pane(button, tall)[0], pane(button, None)[0])

    def test_only_a_box_that_asks_is_kept_clear(self):
        from spacedive import perception as P, system
        for cls, kept in (("#32770", True), ("OperationStatusWindow", True), ("CabinetWClass", False), ("XLMAIN", False)):
            with patch.object(system, "user32", MagicMock(GetForegroundWindow=lambda: 7)), patch.object(P, "window_class", lambda h, c=cls: c), \
                    patch.object(P, "window_rect", lambda h: (1, 2, 3, 4)):
                self.assertEqual(system.box_in_front(), (1, 2, 3, 4) if kept else None, cls)

    def test_a_no_whose_word_was_not_chosen(self):
        for text in ("quxiao", "qu'xiao", "bu yao", "bu'yao", "buyong", "suan'le", "no"):
            self.assertEqual(decide(text, Ctx(state="confirm", question="覆盖已有的「终稿.docx」？", source="typed")).kind, "confirm_no", text)

    def test_return_sends_what_is_in_the_bar_and_is_no_yes(self):
        """取消 was typed under a question, Return came as the shortcut for yes, and the old file was gone."""
        from PySide6.QtGui import QInputMethodEvent
        from spacedive import app as A
        from spacedive.ui.widgets import InputBar
        bar, sent = InputBar(), []
        self.addCleanup(bar.deleteLater)
        bar.submitted.connect(sent.append)
        it = MagicMock(bar=bar, _asked_at=time.monotonic())
        press = lambda key: A.App.on_hotkey(it, key)  # noqa: E731
        bar.show()
        bar.edit.setText("取消")
        press(A.HK_YES)
        self.assertEqual((it.agent.answer.called, sent, bar.edit.text()), (False, ["取消"], ""))
        bar.edit.inputMethodEvent(QInputMethodEvent("quxiao", []))            # and no word of it chosen yet
        for _ in range(3):                                                     # (the first Return keeps the letters, the second one sends: a habit)
            press(A.HK_YES)
            self.assertEqual((it.agent.answer.called, sent), (False, ["取消"]))
        bar.edit.inputMethodEvent(QInputMethodEvent("", []))
        press(A.HK_YES)
        it.agent.answer.assert_called_once_with(True)
        bar.edit.setText("等等")
        press(A.HK_NO)
        it.agent.answer.assert_called_with(False)
        bar.hide()
        press(A.HK_YES)
        it.agent.answer.assert_called_with(True)

    def test_the_bar_goes_where_the_panel_goes(self):
        """The panel was told to go to the left, off a button, and the bar stayed on the button."""
        from spacedive.ui.widgets import InputBar, Panel
        panel, bar = Panel(), InputBar()
        self.addCleanup(panel.deleteLater)
        self.addCleanup(bar.deleteLater)
        panel.moved.connect(lambda: bar.go_under(panel))
        at = {}
        for side in ("center", "left", "right"):
            panel.place(side)
            at[side] = bar.x() + bar.width() / 2 - panel.x() - panel.W / 2, bar.x(), bar.isVisible()
        self.assertTrue(at["left"][1] < at["center"][1] < at["right"][1], at)
        self.assertLess(abs(at["center"][0]), 2)
        self.assertFalse(any(seen for *_, seen in at.values()), "it is not opened by that")

    def test_two_short_escapes_are_two_however_late_we_look(self):
        """They came and went between two looks at the key, and the task was paused and not stopped."""
        from spacedive import desk
        from spacedive.person import Person
        them = Person()
        them.works = True
        with patch.object(desk, "person", them), patch.object(desk, "_esc", [0, False]):
            self.assertFalse(desk.esc_down())
            for up in (0, 1, 0, 1):
                them.heard_escape(up)
            self.assertEqual([desk.esc_down() for _ in range(5)], [True, False, True, False, False])
            for up in (0, 0, 0, 0, 1):                       # held down it comes again and again, and is one press
                them.heard_escape(up)
            self.assertEqual([desk.esc_down() for _ in range(3)], [True, False, False])

    def test_return_is_no_yes_while_they_write_somewhere_else(self):
        """The question came up while they wrote to somebody: the Return that sends their message is not for us."""
        from spacedive import app as A, desk
        it = MagicMock(_registered={A.HK_YES, A.HK_NO}, _asked_at=100.0, _ours_at=100.0, _ticks=0, _esc_down=False, open=True)
        for wrote, last, given in ((90.0, 99.0, False), (99.0, 99.0, True), (103.0, 103.0, True),          # long before it, just before it, under it
                                   (90.0, 103.0, True)):                           # they clicked at the end of a line, on a file: the Return after it is for that too
            it._hotkey.reset_mock()
            with patch.object(desk.person, "wrote", wrote), patch.object(desk.person, "last", last), patch.object(desk, "esc_down", lambda: False):
                A.App._tick(it)
            self.assertEqual([c.args[0] for c in it._hotkey.call_args_list if not c.kwargs["on"]], [A.HK_YES] if given else [], (wrote, last))

    def test_nor_in_the_moment_the_question_comes_up(self):
        """The shortcut was put on first and taken off at the next tick: a Return in between was a yes."""
        from spacedive import app as A, desk
        for ago, theirs in ((10.0, False), (0.3, True)):
            it = MagicMock(_registered=set(), closing=False, bar=MagicMock(takes_return=lambda: False))
            with patch.object(desk.person, "wrote", time.monotonic() - ago):
                A.App.on_agent(it, {"type": "state", "state": "confirm"})
                self.assertEqual({c.args[0]: c.kwargs["on"] for c in it._hotkey.call_args_list}, {A.HK_YES: not theirs, A.HK_NO: True})
                A.App.on_hotkey(it, A.HK_YES)                 # (a key that was on its way already)
            self.assertEqual(it.agent.answer.called, not theirs, ago)

    def test_the_return_that_is_the_yes_is_no_work_in_another_program(self):
        """Who listens to their hand hears it before the shortcut has come, and a tick in between takes that off: it is on its way and is the yes."""
        from spacedive import app as A, desk
        it = MagicMock(_registered={A.HK_YES, A.HK_NO}, _asked_at=100.0, _ours_at=100.0, _ticks=0, _esc_down=False, open=True, bar=MagicMock(takes_return=lambda: False))
        with patch.object(desk.person, "wrote", 90.0), patch.object(desk.person, "last", 103.0), patch.object(desk, "esc_down", lambda: False):
            A.App._tick(it)
            A.App.on_hotkey(it, A.HK_YES)
        it.agent.answer.assert_called_once_with(True)

    def test_with_the_keyboard_only_it_does_not_say_that_it_listens(self):
        """There is no speech recognition running then: "取消静音" was answered with "我在听"."""
        from spacedive import app as A
        for no_stt, muted, on, line, now in ((True, True, False, "没在听", None), (True, True, True, "没在听", None), (True, False, False, "没在听", None),
                                             (False, True, False, "我在听", False), (False, False, True, "不听了", True), (False, False, False, "我在听", None)):
            with self.subTest(no_stt=no_stt, muted=muted, on=on):
                it = MagicMock(closing=False, args=MagicMock(no_stt=no_stt), panel=MagicMock(muted=muted))
                A.App.on_agent(it, {"type": "mute", "on": on})
                self.assertIn(line, it.panel.set_line.call_args.args[0])
                self.assertEqual([c.args[0] for c in it.mute.call_args_list], [] if now is None else [now])

    def test_what_was_put_right_can_be_read(self):
        """It was gone after 0.04 to 0.36 seconds: what is done next comes right behind it, and took it away with what was heard."""
        from spacedive import app as A
        from spacedive.ui.widgets import Panel
        panel = MagicMock(line="", line_kind="", _line_until=0.0)
        panel.set_line = lambda *a, **k: Panel.set_line(panel, *a, **k)
        panel.clear_line = lambda *a: Panel.clear_line(panel, *a)
        it = MagicMock(closing=False, panel=panel, _heard_text="写上call request", _beat=1, args=MagicMock(exit_after=0))
        it.agent.state = "working"
        A.App._late(it, 1, "heard")
        self.assertEqual(panel.line, "写上call request")
        A.App.on_agent(it, {"type": "heard", "text": "写上 pull request", "source": "put right"})
        until = panel._line_until
        A.App._late(it, it._beat, "heard")
        for ev in ({"type": "action", "text": 'type "pull request"'}, {"type": "say", "text": "好了"}, {"type": "task_done"}):
            A.App.on_agent(it, ev)
            self.assertEqual((panel.line, panel._line_until), ("写上 pull request", until), ev)
        A.App.on_stt(it, {"type": "partial", "text": "再写"})
        A.App.on_stt(it, {"type": "final", "text": "再写"})
        self.assertEqual(panel.line, "", "they said something else")

    def test_the_icon_is_told_whether_anything_is_heard_only_where_it_can_show_it(self):
        from spacedive import app as A, desk
        for no_stt, muted, shown in ((False, True, True), (False, False, False), (True, True, False)):
            it = MagicMock(args=MagicMock(no_stt=no_stt), panel=MagicMock(muted=muted))
            with patch.object(desk, "ears", create=True) as ears:
                A.App._ears(it)
            ears.assert_called_once_with(it.tray, shown)
        with patch.object(A, "desk", MagicMock(spec=[])):
            A.App._ears(MagicMock())                      # (Windows has none: nothing happens)

    def test_the_question_names_return_only_while_it_is_the_yes(self):
        from spacedive import app as A
        for keys, hint in (({A.HK_YES, A.HK_NO}, "Enter / Esc"), ({A.HK_NO}, "按 Esc")):
            it = MagicMock(_registered=keys, open=False, _question={"text": "覆盖？"})
            A.App._show_question(it, 0)
            self.assertIn(hint, it._callout.call_args.kwargs["hint"])
        it = MagicMock(_registered={A.HK_NO}, callouts={"confirm": 1}, _question={"text": "覆盖？"}, _asked_at=1.0)            # they come back to us and open the bar
        it._with_us_again = lambda: A.App._with_us_again(it)
        A.App.set_typing(it, True)
        it._hotkey.assert_called_once_with(A.HK_YES, "enter")
        self.assertGreater(it._asked_at, time.monotonic())
        self.assertLessEqual(it._ours_at, time.monotonic())

    def test_a_click_into_the_bar_brings_return_back(self):
        """It had been open all the time. They clicked elsewhere and came back to it, and Return was nobody's."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from spacedive import app as A
        from spacedive.ui.widgets import InputBar
        bar, clicks = InputBar(), []
        self.addCleanup(bar.deleteLater)
        bar.clicked.connect(lambda: clicks.append(1))
        bar.show()
        bar.edit.setFocus()                                   # (that the keyboard comes back by itself is not them)
        self.assertEqual(clicks, [])
        QTest.mouseClick(bar.edit, Qt.MouseButton.LeftButton)
        self.assertEqual(clicks, [1])
        for keys, callouts, again in (({A.HK_NO}, {"confirm": 1}, True), ({A.HK_YES, A.HK_NO}, {"confirm": 1}, False), (set(), {}, False)):
            it = MagicMock(_registered=keys, callouts=callouts, _question={"text": "覆盖？", "seconds": 0})
            A.App._with_us_again(it)
            self.assertEqual((it._hotkey.called, it._show_question.called), (again, again), callouts)

    @unittest.skipUnless(sys.platform == "win32", "how Windows hands out the keys")
    def test_return_goes_to_the_program_and_not_to_the_question_that_was_just_answered(self):
        from spacedive import actions, desk
        own, sent = desk.Hotkeys(MagicMock(), None), []
        api = MagicMock(RegisterHotKey=lambda *a: 1, SendInput=lambda n, *a: sent.append((n, set(desk.person.taken))) or n, GetForegroundWindow=lambda: 7)
        with patch.object(desk, "user32", api), patch.object(actions, "user32", api), patch.object(actions.P.Events, "poke", lambda: None):
            inp = actions.Input()
            for press in (lambda: inp.combo("enter"), lambda: inp.presses(["enter"]), lambda: inp.text("\n")):
                own.put_on(3, [0x0D])
                own.put_on(1, [0x11, 0x20])                                         # with Ctrl it is another key
                self.assertEqual(desk.person.taken, {0x0D})
                late = threading.Timer(0.06, lambda: own.take_off(3))
                late.start()
                press()
                late.join()
                self.assertEqual(sent.pop()[1], set())
            own.put_on(3, [0x0D])
            began = time.monotonic()
            inp.combo("ctrl+enter")                                                 # nothing of ours: it does not wait
            self.assertLess(time.monotonic() - began, 0.2)
            own.take_off(3)

    def test_written_to_as_soon_as_it_is_started(self):
        """Our bar has the keyboard and no other window was ever seen in front: what lies behind the bar is meant, and not nothing."""
        if sys.platform != "win32":
            self.skipTest("the Mac has its own")
        from spacedive import perception as P
        per = P.Perception.__new__(P.Perception)
        per.self_pid, per.last_target, per._guessed = 1, 0, False
        front, behind = [50], [MagicMock(hwnd=8, minimized=True), MagicMock(hwnd=9, minimized=False)]
        with patch.object(P, "user32", MagicMock(GetForegroundWindow=lambda: front[0])), patch.object(P, "window_pid", lambda h: 1 if h == 50 else 2), \
                patch.object(P, "list_windows", lambda pid: behind):
            self.assertEqual(per.target_window(), 9)
            behind.insert(0, MagicMock(hwnd=11, minimized=False))
            self.assertEqual(per.target_window(), 11)                               # still only guessed
            front[0] = 12
            self.assertEqual(per.target_window(), 12)
            front[0] = 50
            self.assertEqual(per.target_window(), 12)                               # seen: that one is kept

    def test_the_bar_stays_on_the_screen(self):
        from PySide6.QtGui import QGuiApplication
        from spacedive.ui.widgets import InputBar, Panel
        p, bar = Panel(), InputBar()
        self.addCleanup(p.deleteLater)
        self.addCleanup(bar.deleteLater)
        self.addCleanup(p._timer.stop)
        g = QGuiApplication.primaryScreen().availableGeometry()
        for x in (g.left() - p.W // 2 + 40, g.right() - p.W // 2 - 40):
            p.move(x, 20)
            bar.open_under(p)
            self.assertGreaterEqual(bar.x() + bar.M, g.left())
            self.assertLessEqual(bar.x() + bar.M + bar.W, g.right() + 1)
            bar.hide()


class CloseButton(unittest.TestCase):
    def test_a_click_on_the_orb_beside_the_button_is_for_the_orb(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPointF
        from PySide6.QtWidgets import QApplication
        self.qt = QApplication.instance() or QApplication(["test"])
        from spacedive.ui.widgets import Panel
        p = Panel()
        self.addCleanup(p.deleteLater)
        self.addCleanup(p._timer.stop)
        for rect in (p._close_rect(), p._minimize_rect()):
            c = rect.center()
            for x in range(int(c.x()) - 20, int(c.x()) + 21):
                for y in range(int(c.y()) - 20, int(c.y()) + 21):
                    if math.hypot(x - c.x(), y - c.y()) > 12 and p._orb_hit(QPointF(x, y)):
                        self.assertFalse(p._on(rect, QPointF(x, y)), (x, y))
            self.assertTrue(p._on(rect, c))
        r = p._reach()                             # and beside the buttons it is for the window behind
        for x, y in ((r.right() - 3, r.bottom() - 3), (r.left() + 3, r.bottom() - 3), (p.W / 2, r.top() + 1)):
            self.assertFalse(p._way().contains(QPointF(x, y)), (x, y))

    def test_the_way_from_the_orb_to_the_small_buttons_is_ours(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPointF
        from PySide6.QtWidgets import QApplication
        self.qt = QApplication.instance() or QApplication(["test"])
        from spacedive.ui.widgets import Panel
        p = Panel()
        self.addCleanup(p.deleteLater)
        self.addCleanup(p._timer.stop)
        p.hover = True
        p.settle()
        seen = p.grab().toImage()
        ratio = seen.width() / p.W
        for rect in (p._close_rect(), p._minimize_rect()):
            for i in range(101):
                x, y = (a + (b - a) * i / 100 for a, b in ((p.W / 2, rect.center().x()), (p.ORB_Y, rect.center().y())))
                self.assertTrue(p._reach().contains(QPointF(x, y)))
                self.assertGreater(seen.pixelColor(math.floor(x * ratio), math.floor(y * ratio)).alpha(), 0, (x, y))      # Windows lets the mouse through where it is 0


class DownToTheLastWord(unittest.TestCase):
    """People word things in more ways than a rule can hold. What is not understood as a whole is never acted on for sure."""
    THERE = ["发票.pdf", "合同.txt", "报告.docx", "周报.docx", "周报12月.docx", "旅行计划.docx", "全家福.jpg", "a.txt"]

    def files(self, words, *going):
        return limits.verdict("删除" + "、".join(f"「{g}」" for g in going[:3]), words, (), (list(going), self.THERE))

    def test_a_plain_order_goes_at_once(self):
        for words, *going in (("把发票删了", "发票.pdf"), ("帮我把发票.pdf删掉吧", "发票.pdf"), ("发票不要了", "发票.pdf"), ("这个删了", "发票.pdf"), ("删掉它", "发票.pdf"), ("把发票拖到回收站里", "发票.pdf"),
                              ("把周报12月删了", "周报12月.docx"), ("把发票和合同删了", "发票.pdf", "合同.txt"), ("把这两个删了", "发票.pdf", "合同.txt"), ("这些都删了", "发票.pdf", "合同.txt", "报告.docx"),
                              ("delete a.txt please", "a.txt"), ("delete these", "a.txt", "合同.txt")):
            self.assertEqual(self.files(words, *going), "go", words)
        for what, words in (("卸载「豆包」", "把豆包这个软件卸了吧"), ("卸载「微信 3.9.12」", "把微信卸了"), ("覆盖已有的「报告.docx」", "存成报告.docx，有旧的就盖了"), ("不保存「周报 - Word」", "关掉Word，不用保存"),
                            ("不保存「周报 - Word」", "close word without saving"), ("打开「报告」", "整理一下")):
            self.assertEqual(limits.verdict(what, words), "go", words)

    def test_one_word_more_and_it_is_looked_at(self):
        for words, *going in (("把发票删了，算了你别删了", "发票.pdf"), ("把发票删了；不用了", "发票.pdf"), ("整理一下下载文件夹，要删东西先问我", "旅行计划.docx"), ("整理一下下载文件夹；不用了", "合同.txt"),
                              ("都删了，合同留着", "发票.pdf", "合同.txt", "报告.docx"), ("把11月周报删了", "周报12月.docx"), ("发票可以删吗", "发票.pdf"), ("把发票以外的都删了", "发票.pdf"), ("把发票旁边那个删了", "发票.pdf"),
                              ("整理一下；不要了", "发票.pdf"), ("把发票里的第二段删了", "发票.pdf"), ("delete everything except a.txt", "a.txt")):
            self.assertEqual(self.files(words, *going), "look", words)
        for what, words in (("卸载「微信输入法」", "把微信卸了"), ("卸载「豆包」", "把豆包卸了，算了还是别卸了"), ("卸载", "把这个软件卸了"), ("覆盖已有的「报告.docx」", "存成报告.docx，不要把原来的覆盖了"),
                            ("覆盖已有的「报告.docx」", "存成报告.docx，要覆盖的话问我"), ("不保存「周报 - Word」", "把Word关了；不关了"), ("不保存「周报 - Word」", "关掉Word，不保存可不行")):
            self.assertEqual(limits.verdict(what, words), "look", words)

    def test_they_said_it_plainly_and_other_things_go(self):
        for words, *going in (("把发票删了", "合同.txt"), ("把发票删了", "发票.pdf", "合同.txt"), ("这个删了", "发票.pdf", "合同.txt"), ("把这两个删了", "发票.pdf", "合同.txt", "报告.docx"), ("把周报删了", "周报12月.docx"), ("删了", "发票.pdf")):
            self.assertEqual(self.files(words, *going), "look", words)
        self.assertEqual(limits.verdict("删除「发票.pdf」", "把发票删了", (), ([], self.THERE)), "look")          # which ones go cannot be read
        self.assertEqual(limits.verdict("删除「发票.pdf」", "把发票删了", (), (["发票.pdf"], ["发票.pdf", "发票.docx"])), "look")

    def test_money_and_what_is_gone_for_good_is_theirs_to_say(self):
        for what, words in (("永久删除「发票.pdf」", "把发票删了"), ("清空回收站", "清空回收站"), ("支付 35 元", "把单买了"), ("密码", "登录一下")):
            self.assertEqual(limits.verdict(what, words), "ask", what)
        self.assertEqual(limits.verdict("支付 35 元", "把单买了", ["支付 35 元"]), "go")


class NeedNotBeSaved(Scene):
    def test_an_answer_about_one_document_is_not_for_the_next(self):
        """The answer was noted twice: as it was heard, before it was known what it answers, and again without what holds for that one only."""
        for answer in ("不用保存", "不保存", "不用"):
            with self.subTest(answer):
                w = self.w = Screen()
                w.open(41, "周报 - Word", ("不保存", "button"), ("取消", "button"), process="WINWORD.EXE")
                self.start(['ask "周报还没保存，要保存吗？"'], ['click "不保存"', "done"], review_all=False, ignore_chatter=False)
                w.does["不保存"] = lambda w=w: w.open(42, "合同 - Word", ("不保存", "button"), ("取消", "button"), process="WINWORD.EXE")
                self.task("把周报和合同都关了")
                w.hits.clear()
                self.task(answer)
                self.assertFalse(limits.need_not_save(self.a.executor.words), self.a.executor.words)
                self.assertEqual(self.a.executor.words.count(answer), 0, self.a.executor.words)
                self.assertEqual(limits.verdict("不保存「周报 - Word」", self.a.executor.words, self.a.executor.yeses), "go")
                self.assertEqual(limits.verdict("不保存「合同 - Word」", self.a.executor.words, self.a.executor.yeses), "look")


if __name__ == "__main__":
    unittest.main()
