"""Whole calls of `do` on the pretend desktop of test_executor: whose yes is needed and for how much, what is never pressed, and what is
written down. No window, pointer, key or screen is touched.  python tests/test_hands.py"""
from __future__ import annotations

import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_executor import Desk  # noqa: E402
from spacedive import effects, executor, hant, launching, mcp, system  # noqa: E402
from spacedive.commands import quote  # noqa: E402
from spacedive.logbook import Logbook, Typed  # noqa: E402


class AtWork(Desk):
    """`Hands` with the executor, the rules and the logbook as they are, over one window called "App" (app.exe)."""

    def setUp(self):
        super().setUp()
        w, h = self.w, mcp.Hands.__new__(mcp.Hands)
        self.h, folder = h, tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ex.cfg.review_all, self.ex.cfg.vision, self.ex.cfg.vision_max_edge = False, "off", 1600
        h.P = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: w.fg, FindWindowExW=lambda *a: 0, IsIconic=lambda x: False, IsWindow=lambda x: x in w.names), window_class=lambda x: w.classes.get(x, "Main"),
                              window_title=w.title, window_pid=lambda x: x, process_name=w.program)
        h.cfg, h.ex, h.person = self.ex.cfg, self.ex, SimpleNamespace(escapes=0)
        h.agent = SimpleNamespace(_report=lambda n, c, out: f"{n} {c}: {out.status}: {out.note}", _user_msg=lambda a, snap, b, note, before: {"content": f"{note}\nIn front: {snap.title}"})
        h.desk, h.hand, h.book = Mock(file=None), Mock(), Logbook(self.folder, zh=False)
        h.closed, h.request, h.seen, h.here, h.at, h.behind, h.hidden, h.about, h.met, h.tripped = {"bank.exe"}, "", None, None, 0.0, False, False, "", set(), ""
        h.spent = None
        h.question, h.open, h.agreed, h.theirs, h.doing, h.taken, h.halted, h.busy, h.did, h.of = "", None, None, True, None, False, False, False, 0, 0
        h._there, h._moved, h._above = lambda: set(), lambda: False, lambda hwnd: []
        h.P.window_rect = lambda hwnd: (0, 0, 800, 600)
        w.guard = None
        h._wire()
        # (a box belongs to the window it came up over)
        p = patch.object(system, "belongs_to", lambda x: 1 if w.classes.get(x) == "#32770" else x)
        p.start()
        self.addCleanup(p.stop)

    def call(self, request, *lines, yes=""):
        """What the caller is told."""
        return "\n".join(x["text"] for x in self.h.do(request, "\n".join(lines), yes))

    def to_ask(self, request, *lines, yes=""):
        """The question that comes back for the user, or "" when none does."""
        self.call(request, *lines, yes=yes)
        return self.h.question if self.h.theirs else ""

    def written(self):
        """What stands in the logbook."""
        return "".join(f.read_text("utf-8") for f in self.folder.glob("*.txt"))

    def box(self, hwnd, name, title="App", process="app.exe", hidden=True):
        """A window with one box to write in, which has the keyboard."""
        self.w.open(hwnd, title, process=process)
        e = self.w.put(name, "edit", hwnd)
        self.w.st(e).password = hidden
        self.w.kb = e
        self.h.seen = None
        return e


class OneYes(AtWork):
    """What a yes is good for."""

    def test_a_yes_to_one_password_is_for_no_other(self):
        self.box(1, "Password")
        first = self.to_ask("set up the accounts", 'type "aaa111"')
        self.assertTrue(first)
        self.assertEqual("", self.to_ask("set up the accounts", 'type "aaa111"', yes=first))
        self.assertEqual([(1, "aaa111")], self.w.typed)
        self.box(3, "Password", "Mail", "mail.exe")
        second = self.to_ask("set up the accounts", 'type "bbb222"')
        self.assertTrue(second)
        self.assertNotEqual(first, second)
        self.assertEqual([(1, "aaa111")], self.w.typed)

    def test_nor_for_the_same_box_once_more(self):
        self.box(1, "Password")
        yes = self.to_ask("sign in", 'type "aaa111"')
        self.assertEqual("", self.to_ask("sign in", 'type "aaa111"', yes=yes))
        self.assertTrue(self.to_ask("sign in", 'type "aaa111"'))
        self.assertEqual(1, len(self.w.typed))

    def test_a_yes_to_one_payment_is_for_no_other(self):
        for button in ("Pay now", "立即支付", "Place order"):
            self.w.log.clear()
            self.w.put(button)
            request = f"order lunch, {button}"
            yes = self.to_ask(request, f'click "{button}"')
            self.assertTrue(yes, button)
            self.assertEqual("", self.to_ask(request, f'click "{button}"', yes=yes))
            self.assertEqual([button], self.w.hits)
            self.assertTrue(self.to_ask(request, f'click "{button}"'), button)
            self.assertEqual([button], self.w.hits)

    def test_the_line_before_a_button_is_for_that_button_alone(self):
        self.w.put("立即支付")
        self.w.does["立即支付"] = lambda: self.w.put("谢谢", "text")
        lines = 'confirm pay "月会员 25 元"', 'click "立即支付"', 'click "立即支付"'
        yes = self.to_ask("开个月会员", *lines)
        self.assertIn("月会员 25 元", yes)
        self.assertTrue(self.to_ask("开个月会员", *lines, yes=yes))
        self.assertEqual(["立即支付"], self.w.hits)

    def test_a_line_before_a_button_in_another_language_is_put_to_them_too(self):
        self.w.put("Papierkorb endgültig leeren")
        self.assertTrue(self.to_ask("räum auf", 'confirm "Papierkorb endgültig leeren"', 'click "Papierkorb endgültig leeren"'))
        self.assertEqual([], self.w.hits)

    def test_the_delete_key_in_a_folder_is_known_in_any_language(self):
        from spacedive import folders
        self.w.open(3, "Dokumente", ("Rechnung.xlsx", "item"), cls="CabinetWClass", process="explorer.exe")
        with patch.object(folders, "selected", return_value=(["Rechnung.xlsx"], 1)):
            for key in ("delete", "shift+delete"):
                self.assertIn("Rechnung.xlsx", self.to_ask("mach Ordnung", f"key {key}"), key)
        self.assertEqual([], self.w.pressed)

    def test_a_yes_that_names_no_file_is_for_one_deletion_and_the_box_that_comes_after_it(self):
        w = self.w
        w.put("Delete permanently")
        w.does["Delete permanently"] = lambda: w.open(2, "Delete", ("Are you sure you want to permanently delete this?", "text"), "Yes", "No", cls="#32770")
        w.does["Yes"] = lambda: w.close(2)
        yes = self.to_ask("tidy up the mails", 'click "Delete permanently"')
        self.assertTrue(yes)
        # the program asks the same again in a box of its own: that is one deletion and one question, also when it takes a second call
        self.assertEqual("", self.to_ask("tidy up the mails", 'click "Delete permanently"', yes=yes))
        self.assertEqual("", self.to_ask("tidy up the mails", 'click "Yes"'))
        self.assertEqual(["Delete permanently", "Yes"], w.hits)
        # the next one is another
        self.assertTrue(self.to_ask("tidy up the mails", 'click "Delete permanently"'))
        self.assertEqual(["Delete permanently", "Yes"], w.hits)

    def test_a_yes_to_a_named_file_opens_no_door_for_what_has_no_name(self):
        w = self.w
        w.put("删除「a.txt」，永久")
        yes = self.to_ask("整理一下", 'click "删除「a.txt」，永久"')
        self.assertEqual("", self.to_ask("整理一下", 'click "删除「a.txt」，永久"', yes=yes))
        w.put("永久删除")
        self.assertTrue(self.to_ask("整理一下", 'click "永久删除"'))

    def test_the_question_says_where_and_what(self):
        self.box(1, "Password", "Sign in - Contoso")
        asked = self.to_ask("sign in", 'type "aaa111"')
        for said in ("密码", "「Password」", "Sign in - Contoso", "app.exe"):
            self.assertIn(said, asked)
        self.assertNotIn("aaa111", asked)
        w = self.w
        w.open(4, "Lunch", process="shop.exe")
        w.put("Total ¥128.00", "text", rect=(100, 200, 300, 230))
        w.put('To "Noodle House"', "text", rect=(100, 240, 300, 270))
        w.put("Some advertisement far away", "text", rect=(1500, 1800, 1900, 1830))
        w.put("Pay now", rect=(100, 300, 300, 330))
        self.h.seen = None
        asked = self.to_ask("order lunch", 'click "Pay now"')
        for said in ("Pay now", "¥128.00", "Noodle House", "Lunch", "shop.exe"):
            self.assertIn(said, asked)
        self.assertNotIn("advertisement", asked)
        self.assertNotIn('"', asked)               # it stands between those in the answer

    def test_a_yes_holds_though_the_title_has_changed_meanwhile_and_not_for_another_window(self):
        self.box(1, "Password", "Sign in (59 s left)")
        yes = self.to_ask("sign in", 'type "aaa111"')
        self.w.names[1] = "Sign in (12 s left)"
        self.assertEqual("", self.to_ask("sign in", 'type "aaa111"', yes=yes))
        self.assertEqual(1, len(self.w.typed))
        self.box(1, "Password", "Sign in")
        yes = self.to_ask("sign in", 'type "aaa111"')
        self.box(5, "Password", "Sign in")         # looks the same, and is another one
        self.assertTrue(self.to_ask("sign in", 'type "aaa111"', yes=yes))
        self.assertEqual(1, len(self.w.typed))

    def test_a_yes_belongs_to_the_errand_it_was_asked_in(self):
        self.box(1, "Password")
        yes = self.to_ask("sign in to the ERP", 'type "aaa111"')
        said = self.call("send the report to Anna", 'type "aaa111"', yes=yes)
        self.assertIn("Nothing was run", said)
        self.assertEqual([], self.w.typed)
        self.assertEqual("", self.to_ask("sign in to the ERP, and then open Reports", 'type "aaa111"', yes=yes))       # they have added something
        self.assertEqual(1, len(self.w.typed))

    def test_what_names_itself_is_asked_as_before(self):
        """Nothing is added to a question that says already what it is about, and one yes to it holds for the errand."""
        self.w.put("不保存")
        self.w.names[1] = "周报 - Word"
        yes = self.to_ask("把 Word 关了", 'click "不保存"')
        self.assertEqual("不保存「周报 - Word」", yes)
        self.assertEqual("", self.to_ask("把 Word 关了", 'click "不保存"', yes=yes))
        self.assertEqual("", self.to_ask("把 Word 关了", 'click "不保存"'))


class WhatWasShown(AtWork):
    """A yes is one to what the question showed: the sum, the payee, the box, the window. When that is different by the time it is used, they are asked anew."""
    total = None

    def checkout(self, total="Total ¥20.00", to="To Noodle House"):
        w = self.w
        w.open(1, "Checkout", process="shop.exe")
        w.put("Quantity", "edit", 1, rect=(100, 40, 300, 70))
        self.total = w.put(total, "text", 1, rect=(100, 200, 300, 230))
        self.payee = w.put(to, "text", 1, rect=(100, 240, 300, 270))
        w.put("Pay now", "button", 1, rect=(100, 300, 300, 330))
        self.h.seen = None
        return w

    def test_another_sum_or_another_payee_by_the_time_they_agree(self):
        for change in (lambda: setattr(self.w.st(self.total), "name", "Total ¥900.00"), lambda: setattr(self.w.st(self.payee), "name", "To Wang Lei"), lambda: self.w.names.__setitem__(1, "Transfer")):
            w = self.checkout()
            w.log.clear()
            yes = self.to_ask("order lunch", 'click "Pay now"')
            self.assertIn("¥20.00", yes)
            change()
            said = self.call("order lunch", 'click "Pay now"', yes=yes)
            self.assertEqual([], w.hits)
            self.assertIn("NEEDS THE USER", said)
            if self.w.names[1] == "Checkout":      # (in another window it is another question to begin with)
                self.assertIn("not what the user was shown", said)
            self.assertNotEqual(yes, self.h.question)
            self.assertEqual("", self.to_ask("order lunch", 'click "Pay now"', yes=self.h.question))
            self.assertEqual(["Pay now"], w.hits)

    def test_the_same_by_key(self):
        w = self.checkout()
        w.kb = w.holds[1][-1]
        yes = self.to_ask("order lunch", "key enter")
        w.st(self.total).name = "Total ¥900.00"
        self.assertTrue(self.to_ask("order lunch", "key enter", yes=yes))
        self.assertEqual([], w.pressed)

    def test_something_is_changed_before_the_step_they_agreed_to(self):
        w = self.checkout()
        yes = self.to_ask("order lunch", 'click "Pay now"')
        self.assertTrue(self.to_ask("order lunch", 'click edit "Quantity"', 'type "100"', 'click "Pay now"', yes=yes))
        self.assertEqual(["Quantity"], w.hits)

    def test_nor_does_the_line_before_it_hold_when_something_is_changed_after_it(self):
        self.checkout()
        lines = 'confirm pay "lunch, ¥20"', 'click edit "Quantity"', 'type "100"', 'click "Pay now"'
        yes = self.to_ask("order lunch", *lines)
        self.assertTrue(self.to_ask("order lunch", *lines, yes=yes))
        self.assertEqual(["Quantity"], self.w.hits)

    def test_what_changes_nothing_may_stand_before_it(self):
        w = self.checkout()
        yes = self.to_ask("order lunch", 'click "Pay now"')
        self.assertEqual("", self.to_ask("order lunch", 'switch "Checkout"', 'expect "Total"', 'click edit "Quantity"', 'click "Pay now"', yes=yes))
        self.assertEqual(["Quantity", "Pay now"], w.hits)

    def test_a_clock_that_runs_is_no_difference(self):
        w = self.checkout("Pay ¥20.00 within 14:59", "To Noodle House, 30 seconds left")
        yes = self.to_ask("order lunch", 'click "Pay now"')
        w.st(self.total).name, w.st(self.payee).name = "Pay ¥20.00 within 14:12", "To Noodle House, 3 seconds left"
        w.names[1] = "● Checkout (2)"
        self.assertEqual("", self.to_ask("order lunch", 'click "Pay now"', yes=yes))
        self.assertEqual(["Pay now"], w.hits)

    def test_a_yes_to_one_box_is_for_no_other_in_the_same_window(self):
        w = self.w
        self.box(1, "ERP password")
        other = w.put("Bank master password", "edit", 1)
        w.st(other).password = True
        yes = self.to_ask("sign in", 'type "bbb222"')
        w.kb = other
        self.assertIn("Bank master password", self.to_ask("sign in", 'type "bbb222"', yes=yes))
        self.assertEqual([], w.typed)

    def test_a_line_that_names_the_payment_shows_what_stands_by_the_button_too(self):
        w = self.checkout()
        lines = 'confirm pay "lunch, ¥20"', 'click "Pay now"'
        yes = self.to_ask("order lunch", *lines)
        self.assertIn("Noodle House", yes)
        w.st(self.payee).name = "To Wang Lei"
        self.assertTrue(self.to_ask("order lunch", *lines, yes=yes))
        self.assertEqual([], w.hits)


    def pay(self, name, *more, kb=False):
        """A window with one button that says how much, and boxes: (what it is called, what stands in it, how high up it is)."""
        w = self.w
        w.open(1, "Checkout", process="shop.exe")
        self.boxes = {}
        for label, value, y, *kind in more:
            e = self.boxes[label] = w.put(label, kind[0] if kind else "edit", 1, rect=(100, y, 300, y + 20))
            w.st(e).value = value
        self.button = w.put(name, "button", 1, rect=(100, 300, 300, 330))
        w.kb = self.button if kb else None
        w.log.clear(), w.pressed.clear(), w.typed.clear()
        self.h.seen = None
        return w

    def test_the_sum_on_the_button_itself(self):
        for old, new in (("立即支付 ¥20.00", "立即支付 ¥900.00"), ("Pay ¥20", "Pay ¥900"), ("Pay (¥20)", "Pay (¥900)"), ("Pay $20.00", "Pay $900.00"), ("Delete 3 files permanently", "Delete 300 files permanently"), ("永久删除 (3)", "永久删除 (300)")):
            for line in (f'click "{old}"', "click #0", "key enter", "key space", 'type "\\n"'):
                w = self.pay(old, kb=True)
                yes = self.to_ask("go on", line)
                self.assertIn(old, yes, line)
                w.st(self.button).name = new
                self.call("go on", line, yes=yes)
                self.assertEqual(([], [], []), (w.hits, w.pressed, w.typed), (line, new))
                if self.h.question:                # (or it is not there any more under that name, and the agent looks again)
                    self.assertIn(new, self.h.question, line)
                    self.assertNotIn(old, self.h.question, line)

    def test_what_stands_on_the_button_is_what_is_shown_and_what_is_written_down(self):
        """The sum has changed since the agent looked, and it asks with the old one."""
        for line in ('click "立即支付 ¥20.00"', "click #0", "key enter"):
            w = self.pay("立即支付 ¥20.00", kb=True)
            self.h.look()
            w.st(self.button).name = "立即支付 ¥900.00"
            yes = self.to_ask("order lunch", line)
            if line != "click #0":
                self.assertIn("¥900.00", yes, line)
            self.assertNotIn("¥20.00", yes, line)
        w = self.pay("立即支付 ¥20.00")
        self.h.look()
        w.st(self.button).name = "立即支付 ¥900.00"
        said = self.call("order lunch", 'click "立即支付 ¥20.00"')
        self.assertIn('is called "立即支付 ¥900.00" by now', said)
        self.assertEqual("", self.to_ask("order lunch", 'click "立即支付 ¥900.00"', yes=self.h.question))
        self.assertEqual(["立即支付 ¥900.00"], w.hits)
        self.assertIn('clicked "立即支付 ¥900.00"', self.written())
        self.assertNotIn("¥20.00", self.written())

    def test_the_line_before_the_button_looks_at_it_once_more_too(self):
        w = self.pay("立即支付 ¥20.00")
        lines = 'confirm pay "午饭"', 'click "立即支付 ¥20.00"'
        yes = self.to_ask("点午饭", *lines)
        self.assertIn("¥20.00", yes)
        w.st(self.button).name = "立即支付 ¥900.00"
        self.assertIn("¥900.00", self.to_ask("点午饭", *lines, yes=yes))
        self.assertEqual([], w.hits)

    def test_a_sum_and_a_payee_that_stand_in_boxes(self):
        boxes = ("Amount", "20.00", 180), ("Recipient", "Noodle House", 220, "combo"), ("Search or enter address", "shop.example/pay", 100)
        for box, value in (("Amount", "2000.00"), ("Recipient", "Wang Lei")):
            w = self.pay("Transfer now", *boxes)
            w.put("Amount:", "text", 1, rect=(20, 180, 90, 200))
            yes = self.to_ask("pay the bill", 'click "Transfer now"')
            self.assertEqual(1, yes.count("Amount"))
            self.assertIn("Amount: 20.00", yes)
            self.assertIn("Recipient: Noodle House", yes)
            self.assertNotIn("shop.example", yes)
            w.st(self.boxes[box]).value = value
            self.assertIn(value, self.to_ask("pay the bill", 'click "Transfer now"', yes=yes))
            self.assertEqual([], w.hits)

    def test_what_stands_in_a_box_for_a_secret_is_not_shown(self):
        w = self.pay("Pay now", ("Card number", "4111 1111 1111 1111", 180), ("CVV", "123", 210), ("Password", "hunter2x", 240), ("Amount", "20.00", 270))
        w.st(self.boxes["Password"]).password = True
        yes = self.to_ask("order lunch", 'click "Pay now"')
        self.assertIn("Amount: 20.00", yes)
        for secret in ("4111", "123", "hunter2x", "•"):
            self.assertNotIn(secret, yes)

    def test_of_a_box_that_may_be_for_a_secret_only_the_name_is_shown(self):
        for box, value in (("CVN", "737"), ("Passwort", "geheim12"), ("Master key", "K-99-ZZ"), ("Security answer", "Rex the dog"), ("Kennwort", "geheim12"), ("Mot de passe", "geheim12"), ("Memorable word", "geheim12"),
                           ("安全问题的答案", "geheim12"), ("Schlüssel", "geheim12"), ("Account recovery key", "geheim12"), ("Recipient key", "K-99-ZZ"), ("PIN for the note", "4821"), ("Pole 7", "geheim12"), ("", "geheim12"), ("Passcode amount", "4821")):
            self.pay("Pay now", (box, value, 210), ("Amount", "20.00", 270), ("Betrag", "20,00 €", 290))
            yes = self.to_ask("order lunch", 'click "Pay now"')
            self.assertNotIn(value, yes, box)
            self.assertIn(box, yes)
            self.assertIn("Amount: 20.00", yes)
            self.assertIn("20,00 €", yes)

    def test_what_one_has_to_see_is_shown(self):
        for box, value in (("Payee", "Anna Li"), ("收款人", "李雷"), ("Quantity", "3"), ("收款账号", "6222 0000 1111"), ("Send to", "anna@example.com"), ("备注", "午饭"), ("Reference", "Invoice 4711"), ("Empfänger", "Anna Li"), ("IBAN", "DE00 1234"), ("数量", "3"), ("Total", "¥20"), ("Amount (USD)", "20"), ("金额（元）", "20"), ("Time", "14:30"), ("时间", "14:30")):
            w = self.pay("Pay now", (box, value, 210))
            yes = self.to_ask("order lunch", 'click "Pay now"')
            self.assertIn(f"{box}: {value}", yes)
            w.st(self.boxes[box]).value = "9" if value.isdigit() else "Wang"
            self.assertTrue(self.to_ask("order lunch", 'click "Pay now"', yes=yes), box)

    def test_the_small_print_does_not_push_out_the_sum(self):
        for print_ in (("By placing your order you agree to the terms of sale, the privacy notice and the conditions of use of this shop.", "You will receive an e-mail when your order has been sent. Free returns apply after delivery."),
                       ("Free returns within 30 days of delivery, 14 days for items that were reduced by 50 per cent or more in the sale.", "Orders placed before 16:00 on working days are sent within 24 hours, all others within 48 hours of the order.")):
            w = self.pay("Pay now")
            for name, y in (("Total ¥20.00", 200), ("To Noodle House", 225), (print_[0], 270), (print_[1], 335)):
                e = w.put(name, "text", 1, rect=(100, y, 500, y + 20))
                self.total = e if "Total" in name else self.total
            yes = self.to_ask("order lunch", 'click "Pay now"')
            self.assertIn("Total ¥20.00", yes)
            self.assertIn("Noodle House", yes)
            w.st(self.total).name = "Total ¥2000.00"
            self.assertIn("¥2000.00", self.to_ask("order lunch", 'click "Pay now"', yes=yes))
            self.assertEqual([], w.hits)

    def test_nor_does_a_long_remark_in_a_box(self):
        self.pay("Transfer now", ("Amount", "20.00", 120), ("Recipient", "Noodle House", 150), ("Address", "the second house on the left behind the bridge, ring twice and wait for a while", 240),
                 ("Remark", "for the lunch on Friday with everybody from the second floor and two guests of theirs", 270))
        yes = self.to_ask("pay the bill", 'click "Transfer now"')
        self.assertIn("Amount: 20.00", yes)
        self.assertIn("Recipient: Noodle House", yes)


class AskedOnce(AtWork):
    """They answer in the chat, so the Claude app is in front when the call comes again. And what they have agreed to is not asked twice."""

    def chat(self):
        w = self.w
        w.open(50, "Claude", process="claude.exe", cls="Chrome_WidgetWin_1")

    def test_a_line_confirm_is_about_the_window_of_the_errand(self):
        def password(w):
            w.kb = w.put("Password", "edit", 5)
            w.st(w.kb).password = True

        def amount(w):
            w.put("Total $12", "text", 5)
            w.kb = w.put("Amount", "edit", 5)
        for setup, lines in ((password, ('confirm "fill in the password"', 'type "hunter22"')), (amount, ('confirm pay "lunch, $12"', "key enter"))):
            w = self.w
            w.open(5, "Checkout", process="shop.exe")
            setup(w)
            w.pressed.clear(), w.typed.clear()
            self.h.seen = None
            yes = self.to_ask("do it", *lines)
            self.assertTrue(yes)
            self.assertNotIn("claude", yes)
            self.chat()
            self.assertEqual("", self.to_ask("do it", *lines, yes=yes), lines)
            self.assertEqual((1, 5), (len(w.pressed) + len(w.typed), w.fg))

    def test_a_button_is_looked_at_where_it_stands_and_not_in_the_chat(self):
        """What is written around it goes into the question, and the Claude app has none of that."""
        w = self.w
        for total, lines, done in (("Total $12", ('click "Pay now"',), ["Pay now"]), ("a.txt", ('click "Empty Recycle Bin"',), ["Empty Recycle Bin"]), ("Total $12", ("key enter",), [(5, "enter")]), ("Total $12", ('type "\\n"',), [(5, "\n")]),
                                   ("Total $12", ('click "Delete permanently"', 'click "Next"'), ["Delete permanently", "Next"])):
            w.holds.pop(5, None)
            w.log.clear(), w.pressed.clear(), w.typed.clear()
            w.open(5, "Shop", process="shop.exe")
            w.put(total, "text", 5)
            w.kb = w.put("Pay now", "button", 5)
            w.put(lines[0].split('"')[1], "button", 5) if "click" in lines[0] and "Pay" not in lines[0] else None
            w.put("Next", "button", 5)
            for b in ("Pay now", "Empty Recycle Bin", "Delete permanently", "Next"):
                w.does[b] = lambda b=b: w.put("after " + b, "button", 5)
            self.h.seen = None
            yes = self.to_ask("do it", *lines)
            self.assertIn(total, yes, lines)
            self.chat()
            self.assertEqual("", self.to_ask("do it", *lines, yes=yes), lines)
            self.assertEqual((done, 5), (w.hits or w.pressed or w.typed, w.fg), lines)

    def test_nor_does_the_window_count_for_an_uninstaller_or_a_script(self):
        w = self.w
        path = self.folder / "build.bat"
        path.write_text("del *.obj\n")
        began = []
        self.launcher.launch = lambda n: began.append(n) or w.open(8, "build.bat", process="cmd.exe") or True
        self.launcher.find_window = lambda n, ws: None
        line = 'open "%s"' % str(path).replace("\\", "\\\\")
        yes = self.to_ask("run build.bat", line)
        self.assertIn("del *.obj", yes)
        self.chat()
        self.assertEqual("", self.to_ask("run build.bat", line, yes=yes))
        self.assertEqual([str(path)], began)

    def shop(self, first="Pay now", then="Confirm payment", total="Total $12.00", later="Total $12.00", to="To Noodle House", to_then="To Noodle House"):
        w = self.w
        for h in (5, 6):
            w.holds.pop(h, None)
        w.hits.clear(), w.log.clear()
        w.open(5, "Checkout", process="shop.exe")
        w.put(total, "text", 5), w.put(to, "text", 5), w.put(first, "button", 5)

        def next_one():
            w.open(6, "One more step", process="shop.exe")
            w.put(later, "text", 6), w.put(to_then, "text", 6), w.put(then, "button", 6)
        w.does[first] = next_one
        w.does[then] = lambda: w.put("Paid", "text", 6)
        self.h.seen = None
        return w

    def test_the_same_payment_is_confirmed_once(self):
        lines = 'click "Pay now"', 'click "Confirm payment"'
        w = self.shop()
        yes = self.to_ask("order lunch", *lines)
        self.assertEqual("", self.to_ask("order lunch", *lines, yes=yes))
        self.assertEqual(["Pay now", "Confirm payment"], w.hits)
        # also when the next step comes with the next call
        w = self.shop()
        yes = self.to_ask("order dinner", lines[0])
        self.assertEqual("", self.to_ask("order dinner", lines[0], yes=yes))
        self.assertEqual("", self.to_ask("order dinner", lines[1]))
        self.assertEqual(["Pay now", "Confirm payment"], w.hits)
        self.assertTrue(self.to_ask("order dinner", 'click "Confirm payment"'))         # but no third time

    def test_a_line_confirm_and_the_buttons_after_it_are_one_payment(self):
        for said, total, asked in (("lunch, to the shop, $12", "Total $12.00", False), ("lunch, to the shop, $12", "Total $18.00", True), ("lunch", "Total $12.00", True)):
            w = self.shop(first="Buy now", then="Pay it", total="Lunch box", later=total)
            lines = f'confirm pay "{said}"', 'click "Buy now"', 'click "Pay it"'
            yes = self.to_ask("order lunch", *lines)
            self.assertIn(said, yes)
            self.assertEqual(asked, bool(self.to_ask("order lunch", *lines, yes=yes)), (said, total))
            self.assertEqual(["Buy now"] + ["Pay it"] * (not asked), w.hits)

    def test_the_number_of_a_member_is_no_secret(self):
        for title, name, secret in (("会员查询", "卡号", False), ("图书馆读者系统", "卡号：", False), ("收银台", "卡号", True), ("会员充值", "安全码", True), ("会员查询", "银行卡号", True)):
            self.w.open(5, title, process="crm.exe")
            self.w.kb = self.w.put(name, "edit", 5)
            self.h.seen = None
            self.assertEqual(secret, bool(self.to_ask("查一下", 'type "100234"')), (title, name))

    def test_and_another_one_is_not(self):
        lines = 'click "Pay now"', 'click "{}"'
        for how in (dict(later="Total $120.00"), dict(later="Nearly there"), dict(to_then="To Wang Lei"), dict(then="Pay again"), dict(then="Buy one more"), dict(total="Lunch")):
            w = self.shop(**how)
            then = how.get("then", "Confirm payment")
            yes = self.to_ask(f"order {how}", *(x.format(then) for x in lines))
            self.assertTrue(self.to_ask(f"order {how}", *(x.format(then) for x in lines), yes=yes), how)
            self.assertEqual(["Pay now"], w.hits, how)

    def test_not_when_something_was_changed_in_between(self):
        w = self.shop()
        lines = 'click "Pay now"', 'click "Express"', 'click "Confirm payment"'
        was = w.does["Pay now"]
        w.does["Pay now"] = lambda: (was(), w.put("Express", "button", 6))
        w.does["Express"] = lambda: w.put("Tomorrow", "button", 6)
        yes = self.to_ask("order lunch", *lines)
        self.assertTrue(self.to_ask("order lunch", *lines, yes=yes))
        self.assertEqual(["Pay now", "Express"], w.hits)

    def test_a_new_password_is_typed_twice_and_asked_about_once(self):
        for again, same, asks in (("Confirm new password", True, False), ("再次输入密码", True, False), ("Repeat password", False, True), ("Bank password", True, True)):
            w = self.w
            w.open(5, "Change password", process="erp.exe")
            boxes = [w.put("New password", "edit", 5), w.put(again, "edit", 5)]
            for b in boxes:
                w.st(b).password = True
            w.kb, w.order = boxes[0], boxes
            w.typed.clear()
            self.h.seen = None
            line = 'type "Summer27\\t%s"' % ("Summer27" if same else "Summer28")
            yes = self.to_ask(f"new password, {again}", line)
            self.assertEqual(asks, bool(self.to_ask(f"new password, {again}", line, yes=yes)), again)
            self.assertEqual(1 if asks else 2, len(w.typed), (again, w.typed))
            self.assertNotIn("Summer", "".join(p.read_text("utf-8") for p in self.folder.glob("*.txt")).split("Asked for", 1)[-1])


class IntoASecretBox(AtWork):
    """However it gets there: after a Tab in the middle of a text, by a paste, or letter by letter."""

    def login(self, *boxes):
        """A window with these boxes, through which Tab leads. A name with a star is one that hides what is typed."""
        w = self.w
        w.open(1, "Sign in", process="erp.exe")
        w.order = [w.put(b.strip("*"), "edit", 1) for b in boxes]
        for e, b in zip(w.order, boxes):
            w.st(e).password = b.endswith("*")
        w.kb = w.order[0]
        self.h.seen = None
        return w

    def test_a_tab_in_the_middle_of_a_text(self):
        w = self.login("User name", "Password*")
        line = 'type "anna\\thunter2x\\n"'
        said = self.call("sign in", line)
        self.assertIn("NEEDS THE USER", said)
        self.assertIn("「Password」", self.h.question)
        self.assertNotIn("hunter2x", self.h.question)
        self.assertEqual([("User name", "anna\t")], w.typed)
        # the same line once more, as every step is repeated after a yes: only what is left of it is typed
        self.assertEqual("", self.to_ask("sign in", line, yes=self.h.question))
        self.assertEqual([("User name", "anna\t"), ("Password", "hunter2x\n")], w.typed)
        self.assertNotIn("hunter2x", self.written())
        self.assertIn("anna", self.written())

    def test_the_rest_goes_nowhere_else(self):
        """They have clicked elsewhere to answer, and the keyboard is back in the first box."""
        w = self.login("User name", "Password*")
        line = 'type "anna\\thunter2x\\n"'
        yes = self.to_ask("sign in", line)
        w.kb = w.order[0]
        self.call("sign in", line, yes=yes)
        self.assertEqual([("User name", "anna\t")], w.typed)
        # and who clicks into a box first means all of it
        w.does.clear()
        self.h.seen = None
        self.call("sign in", 'click edit "User name"', line)
        self.assertEqual([("User name", "anna\t")] * 2, w.typed)
        self.assertIn("「Password」", self.h.question)

    def test_enter_leads_on_as_well(self):
        w = self.login("User name", "Password*")
        w.on["enter"] = lambda: setattr(w, "kb", w.order[1])
        self.assertTrue(self.to_ask("sign in", 'type "anna\\nhunter2x\\n"'))
        self.assertEqual([("User name", "anna\n")], w.typed)

    def test_a_box_that_only_is_called_so(self):
        w = self.login("Name", "Card number", "City")
        self.assertTrue(self.to_ask("fill in the form", 'type "Anna\\t4111 1111 1111 1111\\tParis"'))
        self.assertEqual([("Name", "Anna\t")], w.typed)

    def test_other_boxes_are_filled_as_before(self):
        w = self.login("Name", "Street", "City")
        self.assertEqual("", self.to_ask("fill in the form", 'type "Anna\\tMain St 5\\tParis"'))
        self.assertEqual(["Name", "Street", "City"], [b for b, _ in w.typed])
        self.assertIn("Main St 5", self.written())

    def form(self, *names, hidden=()):
        """Boxes and buttons (those with a #), through which Tab leads."""
        w = self.w
        w.open(1, "Checkout", process="shop.exe")
        w.order = [w.put(n.strip("#"), "button" if n.endswith("#") else "edit", 1) for n in names]
        for e, n in zip(w.order, names):
            w.st(e).password = n in hidden
        w.kb = w.order[0]
        w.typed.clear()
        self.h.seen = None
        return w

    def test_a_line_that_went_into_such_a_box_is_written_down_nowhere(self):
        """Not when the rest of it is let through by a yes of its own, nor when that ends on a button."""
        for names, text, secrets in ((("Password", "Pay now#"), "hunter2x\\t\\n", 2), (("Password", "Pay now#"), "hunter2x\\t ", 2), (("User name", "Password", "Pay now#"), "anna\\thunter2x\\t\\n", 2),
                                     (("Password", "Delete account#"), "hunter2x\\t\\n", 2), (("支付密码", "确认付款#"), "hunter2x\\t\\n", 2), (("Password", "PIN", "Remark"), "hunter2x\\t4821\\thello", 2),
                                     (("Card number", "CVV", "Pay $20.00#"), "4111111111111111\\t123\\t\\n", 3), (("Card number", "CVV", "Remark", "Pay $20.00#"), "4111111111111111\\t123\\thello\\t\\n", 3)):
            w = self.form(*names, hidden=("Password", "支付密码"))
            yes, asked = "", 0
            for _ in range(5):
                yes = self.to_ask("do it", f'type "{text}"', yes=yes)
                if not yes:
                    break
                asked += 1
            self.assertEqual((secrets, [n.strip("#") for n in names]), (asked, [b for b, _ in w.typed]), names)
            for secret in ("hunter2x", "4821", "4111", "123"):
                self.assertNotRegex(re.sub(r"(?m)^\d\d:\d\d:\d\d", "", self.written()), rf"\b{secret}", names)

    def through(self, request, line, most=6):
        """The same call until nothing is asked any more: all that the caller was told, and the questions."""
        told, asked = [self.call(request, line)], []
        while self.h.question and len(asked) < most:
            asked.append(self.h.question)
            told.append(self.call(request, line, yes=self.h.question))
        self.assertEqual("", self.h.question, (request, line, asked))
        return "\n".join(told), asked

    def test_enter_behind_it_in_an_errand_that_pays_or_deletes(self):
        """One question for each box, and it comes to an end."""
        for request in ("pay the bill", "pay Anna 20 dollars", "buy the coffee", "付一下电费", "转账 20 给小李", "把订单付了", "delete my account", "sign in and pay the bill", "清空回收站", "sign in"):
            for names, text, secrets, extra in ((("Password", "OK#"), "hunter2x\\n", ["hunter2x"], 0), (("PIN", "OK#"), "4821\\n", ["4821"], 0), (("支付密码", "确定#"), "482193\\n", ["482193"], 0),
                                                (("Card number", "CVV", "OK#"), "4111111111111111\\t123\\n", ["4111111111111111", "123"], 0), (("User name", "Password", "OK#"), "anna\\thunter2x\\n", ["hunter2x"], 1)):
                w = self.form(*names, hidden=("Password", "支付密码"))
                self.h.request = ""
                told, asked = self.through(request, f'type "{text}"')
                self.assertLessEqual(len(asked), len(secrets) + extra, (request, names, asked))
                self.assertEqual(text.replace("\\t", "\t").replace("\\n", "\n"), "".join(x for _, x in w.typed))
                for one in secrets:
                    self.assertNotRegex("\n".join([told, *asked, re.sub(r"(?m)^\d\d:\d\d:\d\d", "", self.written())]), rf"\b{one}\b", (request, names))

    def test_a_box_that_asks_for_it_before_something_is_gone_for_good(self):
        """Both are asked about there, each once."""
        w = self.w
        w.open(3, "Delete", ("Are you sure you want to permanently delete this?", "text"), "Yes", "No", cls="#32770", process="app.exe")
        w.kb = w.put("Password", "edit", 3)
        w.st(w.kb).password = True
        self.h.seen = None
        told, asked = self.through("tidy up", 'type "hunter2x\\n"')
        self.assertLessEqual(len(asked), 2)
        self.assertEqual([(3, "hunter2x\n")], w.typed)
        self.assertNotIn("hunter2x", told + self.written())

    def test_a_line_that_ends_on_a_button(self):
        """That is asked about by its name, and then not once more as Enter."""
        for request in ("pay Anna 20 dollars", "delete the old one", "把旧的删掉", "order lunch"):
            for names, text, most in ((("Amount", "Pay now#"), "20\\t\\n", 2), (("Recipient", "Amount", "Pay now#"), "Anna\\t20\\t\\n", 2), (("Password", "Delete permanently#"), "hunter2x\\t\\n", 2),
                                      (("User name", "Password", "Pay now#"), "anna\\thunter2x\\t\\n", 3)):
                w = self.form(*names)
                self.h.request = ""
                told, asked = self.through(request, f'type "{text}"')
                self.assertLessEqual(len(asked), most, (request, names, asked))
                self.assertIn(names[-1].strip("#"), asked[-1])
                self.assertEqual(text.replace("\\t", "\t").replace("\\n", "\n"), "".join(x for _, x in w.typed))
                self.assertNotIn("hunter2x", "\n".join([told, *asked, self.written()]))

    def test_the_question_about_enter_shows_the_first_box_alone(self):
        self.form("User name", "Remark", "OK#")
        self.assertNotIn("blue-elephant", self.to_ask("pay the bill", 'type "anna\\tblue-elephant\\n"'))
        self.assertIn("anna", self.h.question)

    def test_a_page_or_a_table_that_has_the_keyboard_first(self):
        """As a window that was just opened: Tab leads from there into its boxes."""
        for ctype in (effects.DOCUMENT, 50029, 50033):
            w = self.form("Page", "User name", "Password", hidden=("Password",))
            w.st(w.kb).ctype = ctype
            line = 'type "\\tanna\\thunter2x\\n"'
            yes = self.to_ask("sign in", line)
            self.assertIn("「Password」", yes, ctype)
            self.assertEqual(["Page", "User name"], [b for b, _ in w.typed])
            self.assertEqual("", self.to_ask("sign in", line, yes=yes))
            self.assertNotIn("hunter2x", self.written())
            w = self.form("Page", "Pay now#")
            w.st(w.kb).ctype = ctype
            self.assertIn("Pay now", self.to_ask("order lunch", 'type "20\\t\\n"'), ctype)

    def test_a_program_that_does_not_tell_where_the_keyboard_is(self):
        w = self.form("User name", "Password", hidden=("Password",))
        real, left = w.focus, [2]

        def focus():
            left[0] -= 1
            return None if left[0] >= 0 else real()
        w.focus = focus
        self.assertIn("「Password」", self.to_ask("sign in", 'type "anna\\thunter2x\\n"'))

    def test_a_table_and_a_text_are_filled_in_as_before(self):
        """There nothing is looked at between two cells: a sheet leads to no other box."""
        w = self.w
        for cls, ctype in (("XLMAIN", 50029), ("OpusApp", effects.DOCUMENT)):
            w.open(4, "Book1", cls=cls, process="office.exe")
            w.kb = w.put("A1", "edit", 4)
            w.st(w.kb).ctype = ctype
            self.assertIsNone(self.ex._turns(w.focus(), 4))

    def test_the_real_keyboard_asks_after_each_tab_and_line_break(self):
        from spacedive import actions
        inp, sent = actions.Input(), []
        inp._send = lambda items: sent.extend(i.ki.wScan or i.ki.wVk for i in items if not i.ki.dwFlags & 2) or True
        with patch.object(actions, "user32", SimpleNamespace(GetForegroundWindow=lambda: 1)), patch.object(actions.P, "window_pid", lambda h: 1):
            for turned, cut, want in ((None, "", 9), (lambda rest: True, "", 9), (lambda rest: rest != "cd\nef\t", "box", 3)):
                sent.clear()
                inp.turned = turned
                self.assertEqual(want, inp.text("ab\tcd\nef\t"))
                self.assertEqual((cut, want), (inp.cut, len(sent)))

    def test_a_paste_and_single_keys(self):
        for key in ("ctrl+v", "shift+insert", "h", "7", "shift+h", "space", "num5"):
            self.w.pressed.clear()
            self.box(1, "Password")
            asked = self.to_ask(f"sign in {key}", f"key {key}")
            self.assertIn("密码", asked, key)
            self.assertEqual([], self.w.pressed, key)
            self.assertEqual("", self.to_ask(f"sign in {key}", f"key {key}", yes=asked))
            self.assertEqual([key], self.w.keys)
        self.assertNotRegex(self.written(), r"pressed (?:h|7|shift\+h|num5)\b")

    def test_letter_by_letter_is_one_question(self):
        self.box(1, "Password")
        lines = [f"key {k}" for k in "hunter2"]
        yes = self.to_ask("sign in", *lines)
        self.assertEqual("", self.to_ask("sign in", *lines, "key enter", yes=yes))
        self.assertEqual([*"hunter2", "enter"], self.w.keys)

    def test_the_same_keys_elsewhere(self):
        self.box(1, "Name", hidden=False)
        for key in ("ctrl+v", "h", "7", "enter", "ctrl+a"):
            self.assertEqual("", self.to_ask("fill it in", f"key {key}"), key)
        self.box(1, "Password")
        for key in ("ctrl+a", "tab", "backspace", "enter", "left"):
            self.assertEqual("", self.to_ask("sign in", f"key {key}"), key)


class BoxThatPays(AtWork):
    """Many programs end a payment with a box whose button says no more than 确定. The box itself says that it pays, so that button is asked about like one that is called so."""

    def box_up(self, says, *buttons, title="提示", cls="#32770"):
        w = self.w
        w.open(3, title, *((s, "text") for s in ((says,) if isinstance(says, str) else says)), *buttons, cls=cls, process="pay.exe")
        w.kb = None
        w.log.clear(), w.pressed.clear()
        self.h.seen = self.h.spent = None
        return w

    def bank(self, first="下一步", says="向 张三 转账 5000.00 元，请确认", yes="确定", **filled):
        w = self.w
        w.open(1, "转账", ("收款人", "edit"), ("金额", "edit"), first, process="pay.exe")
        for e, value in zip(w.holds[1], (filled.get("to", "张三"), filled.get("sum", "5000"))):
            w.st(e).value = value
        w.does.clear(), w.log.clear()
        w.does[first] = lambda: w.open(3, "提示", (says, "text"), yes, "取消", cls="#32770", process="pay.exe")
        w.does[yes] = lambda: (w.close(3), w.put("转账成功", "text", 1))
        self.h.seen = self.h.spent = None
        return w

    PAYS = (("确定要支付 ¥88.00 吗？", "是(Y)"), ("将从尾号 1234 的账户扣款 88.00 元，是否继续？", "确定"), ("向 张三 转账 5000.00 元，请确认", "确认"), ("Pay $88.00 to Power Co now?", "Yes"),
            ("You will be charged $88.00 today.", "OK"), ("Your card ending in 4242 will be charged $59.00", "Confirm"), ("确认购买该商品？", "确定"), ("Payment failed. Try again?", "Yes"))

    def test_with_one_button(self):
        """That may be a receipt. It is asked about unless it says no more than how it went. (The cross in the title bar is there in either case.)"""
        for says, yes, asked in (("您的余额不足，将从信用卡扣款 88.00 元", "确定", True), ("You will be charged $88.00 today.", "OK", True), ("支付 88.00 元", "确定", True), ("支付成功后不可退款，应付 88.00 元", "确定", True),
                                 ("支付成功 ¥88.00", "确定", False), ("Payment received: $88.00", "OK", False), ("付款失败，请重试", "确定", False), ("余额不足，无法支付", "好", False)):
            w = self.box_up(says, yes, "关闭")
            self.assertEqual(asked, bool(self.to_ask("弄完这个", f'click "{yes}"')), says)
            self.assertEqual([yes] * (not asked), w.hits, says)

    def test_by_click(self):
        """Also when nobody has spoken of paying."""
        for says, yes in self.PAYS:
            for request in ("弄完这个", "把钱付了"):
                w = self.box_up(says, yes, "取消")
                asked = self.to_ask(request, f'click "{yes}"')
                self.assertEqual([], w.hits, says)
                for part in ("付款", f"按钮「{yes}」", says[:20], "pay.exe"):
                    self.assertIn(part, asked, (says, request))
                self.assertEqual("", self.to_ask(request, f'click "{yes}"', yes=asked), says)
                self.assertEqual([yes], w.hits, says)

    def test_by_enter_wherever_the_keyboard_is(self):
        for says, yes in self.PAYS:
            for on in (True, False):
                w = self.box_up(says, yes, "取消")
                w.kb = w.holds[3][1] if on else None
                asked = self.to_ask("弄完这个", "key enter")
                self.assertEqual([], w.pressed, says)
                for part in ("付款", f"按钮「{yes}」", says[:20], "pay.exe"):
                    self.assertIn(part, asked, (says, on))
                self.assertEqual("", self.to_ask("弄完这个", "key enter", yes=asked), (says, on))
                self.assertEqual(["enter"], w.keys, says)

    def test_by_its_letter(self):
        for key in ("alt+y", "y"):
            w = self.box_up("确定要支付 ¥88.00 吗？", "是(Y)", "否(N)")
            w.kb = w.holds[3][2]
            asked = self.to_ask("弄完这个", f"key {key}")
            self.assertIn("按钮「是(Y)」", asked, key)
            self.assertIn("¥88.00", asked, key)
            self.assertEqual([], w.pressed)

    def test_what_takes_nothing_is_not_asked_about(self):
        for says, yes, *more in (("确定要支付 ¥88.00 吗？", "取消"), ("确定要支付 ¥88.00 吗？", "否(N)"), ("Pay $88.00 to Power Co now?", "No"), ("支付成功 ¥88.00", "确定"), ("Payment received: $88.00", "OK"),
                                 ("付款失败，请重试", "确定"), ("支付密码不能为空", "确定"), ("Purchase order 1234 has been saved", "OK"), ("Do you want to save changes to payment.docx?", "Yes", "No"),
                                 ("文件大小 12 KB", "确定", "取消", "付款单.xlsx 属性"), ("这张表里有 12 行", "确定", "取消", "付款.xlsx")):
            other, title = (*more, "提示")[:2] if len(more) > 1 else (more[0] if more else "", "提示")
            w = self.box_up(says, *(("确定", "取消") if yes == "取消" else (yes, other) if other else (yes,)), title=title)
            self.assertEqual("", self.to_ask("弄完这个", f'click "{yes}"'), (says, yes))
            self.assertEqual([yes], w.hits, says)

    def test_a_sheet_of_settings_is_no_question(self):
        w = self.box_up("¥1,234.10", "确定", "取消", title="设置单元格格式")
        w.put("数字", "tab", 3)
        self.assertEqual("", self.to_ask("把这一列设成货币", 'click "确定"'))
        self.assertEqual(["确定"], w.hits)

    def test_the_last_step_of_a_transfer(self):
        """下一步, and then a plain 确定: what the bank says there is what is asked."""
        lines = 'click "下一步"', 'click "确定"'
        for request in ("给张三转 5000", "弄完这个"):
            w = self.bank()
            asked = self.to_ask(request, *lines)
            self.assertEqual(["下一步"], w.hits)
            for part in ("付款", "张三", "5000.00 元"):
                self.assertIn(part, asked)
            self.assertEqual("", self.to_ask(request, lines[1], yes=asked))
            self.assertEqual(["下一步", "确定"], w.hits)

    def test_the_same_sum_and_payee_once_and_another_one_again(self):
        lines = 'click "付款"', 'click "确定"'
        for says, again in (("向 张三 转账 5000.00 元，请确认", False), ("确定付款 ¥5,000.00 吗？", False), ("向 张三 转账 5000.00 元，手续费 0.00 元", False), ("Transfer 5000 USD to 张三?", False),
                            ("另收手续费 12.00 元，共扣款 5012.00 元，是否继续？", True), ("向 李四 转账 5000.00 元，请确认", True), ("向 张三 转账 50000.00 元，请确认", True), ("确认付款？", True)):
            w = self.bank("付款", says)
            asked = self.to_ask("给张三转 5000", *lines)
            for part in ("金额: 5000", "张三"):
                self.assertIn(part, asked)
            then = self.to_ask("给张三转 5000", *lines, yes=asked)
            self.assertEqual(again, bool(then), says)
            self.assertEqual(["付款"] + ["确定"] * (not again), w.hits, says)
            if again:
                self.assertIn(says[:20], then)
                self.assertEqual("", self.to_ask("给张三转 5000", lines[1], yes=then))
                self.assertEqual(["付款", "确定"], w.hits, says)

    def test_a_number_that_is_no_sum_is_not_the_one_they_agreed_to(self):
        """5000 is the end of the number of an account here."""
        w = self.bank("付款", "确定付款 5000.00 元吗？", to="张三", sum="80")
        w.st(w.holds[1][0]).name, w.st(w.holds[1][0]).value = "备注", "5000"
        asked = self.to_ask("给张三转 80", 'click "付款"', 'click "确定"')
        self.assertIn("5000.00 元", self.to_ask("给张三转 80", 'click "付款"', 'click "确定"', yes=asked))
        self.assertEqual(["付款"], w.hits)


class NameWithBraces(AtWork):
    def test_in_the_menu_of_a_folder_and_by_key(self):
        from spacedive import folders
        for name in ("{draft}.docx", "a{1}.txt", "{}.txt", "{0}{x}.txt"):
            for line in ('click "Delete"', "key shift+delete"):
                w = self.w
                w.open(3, "Documents", (name, "item"), ("Delete", "menu"), cls="CabinetWClass", process="explorer.exe")
                w.log.clear(), w.pressed.clear()
                self.h.seen = None
                with patch.object(folders, "selected", return_value=([name], 1)):
                    self.assertNotIn("error in spacedive", self.call("tidy up", line), name)
                    self.assertIn(f"「{name}」", self.h.question, line)
                    self.assertEqual([], w.hits + w.pressed)
                    self.call("tidy up", line, yes=self.h.question)
                    self.assertEqual("", self.h.question, name)
                self.assertEqual(1, len(w.hits + w.pressed), (name, line))


class PriceThatMoves(AtWork):
    """What stands beside the button changes by itself, so no yes ever fits. The answer names a way out, and it has to be one."""

    def test_the_way_out(self):
        w, k = self.w, [0]
        w.open(1, "Trade", process="broker.exe")
        w.put("Limit", "edit", 1, rect=(100, 40, 300, 70))
        price = w.put("Last $1499.80", "text", 1, rect=(100, 200, 300, 230))
        w.put("Buy", "button", 1, rect=(100, 300, 300, 330))
        look = w.snapshot
        def moving(hwnd=None):
            k[0] += 1
            w.st(price).name = f"Last ${1499.8 + k[0] / 100:.2f}"
            return look(hwnd)
        w.snapshot = moving
        self.h.seen = None
        request, line = "buy 100 of 600519 at 1500", 'click "Buy"'
        first = self.to_ask(request, line)
        said = self.call(request, line, yes=first)
        self.assertEqual([], w.hits)
        self.assertIn("not what the user was shown", said)
        self.assertIn('confirm pay "', said)
        self.assertIn("without a currency sign", said)
        for words in ("100 of 600519, limit 1500 each", "600519，100 股，限价 1500"):
            w.log.clear()
            lines = f'confirm pay "{words}"', line
            yes = self.to_ask(request, *lines)
            self.assertIn(words, yes)
            self.assertEqual("", self.to_ask(request, *lines, yes=yes), words)
            self.assertEqual(["Buy"], w.hits)
        # and beside a box for a password
        w.kb = w.put("Password", "edit", 1, rect=(100, 250, 300, 280))
        w.st(w.kb).password = True
        self.h.seen = None
        for line, words in (('type "hunter2x"', "the password goes into the box"), ('type "hunter2x\\n"', "the password goes into the box, and Enter pays $1500 to the broker")):
            w.typed.clear()
            first = self.to_ask(request, line)
            said = self.call(request, line, yes=first)
            self.assertEqual([], w.typed)
            self.assertIn('put `confirm "', said)
            lines = f'confirm "{words}"', line
            yes = self.to_ask(request, *lines)
            self.assertIn(words, yes)
            self.assertEqual("", self.to_ask(request, *lines, yes=yes), words)
            self.assertEqual(1, len(w.typed), words)


class EnterBehindASecret(AtWork):
    """One question, and it says both: that the secret goes in, and that Enter sends it off. Where that pays or deletes, it says what is written there."""

    def form(self, *there, title="Checkout", box="Password", value=""):
        """A box for a secret with these texts over it and, with a #, buttons under it."""
        w = self.w
        w.open(1, title, process="shop.exe")
        self.texts = {}
        for i, name in enumerate(there):
            y = 60 + 20 * i if not name.endswith("#") else 340 + 40 * i
            self.texts[name] = w.put(name.strip("#"), "button" if name.endswith("#") else "text", 1, rect=(100, y, 300, y + 18))
        w.kb = w.put(box, "edit", 1, rect=(100, 300, 300, 330))
        w.st(w.kb).password, w.st(w.kb).value = box == "Password", value
        w.log.clear(), w.pressed.clear(), w.typed.clear(), w.does.clear()
        self.h.seen = None
        return w

    def test_both_are_said(self):
        for request, there, title, line, want in (
                ("sign in", ("Welcome back", "Sign in#"), "Sign in", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，shop.exe 的窗口「Sign in」）"),
                ("pay the bill", ("Total ¥20.00", "Payee: Anna", "OK#"), "App", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，旁边写着「Total ¥20.00，Payee: Anna」，shop.exe 的窗口「App」）"),
                ("fill it in", ("Total ¥20.00", "Payee: Anna", "OK#"), "App", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，旁边写着「Total ¥20.00，Payee: Anna」，shop.exe 的窗口「App」）"),
                ("fill it in", ("Your cart", "Payee: Anna", "OK#"), "Checkout", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，旁边写着「Your cart，Payee: Anna」，shop.exe 的窗口「Checkout」）"),
                ("fill it in", ("anna@home", "Delete account#"), "Settings", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，旁边写着「anna@home」，shop.exe 的窗口「Settings」）"),
                ("delete my account", ("anna@home", "OK#"), "App", 'type "hunter2x\\n"', "把密码填进去，并按回车提交（输入框「Password」，旁边写着「anna@home」，shop.exe 的窗口「App」）"),
                # without Enter it says the same where money is spoken of (six digits may go off by themselves), and is the question that it was where none is
                ("pay the bill", ("Total ¥20.00", "Payee: Anna", "OK#"), "Checkout", 'type "hunter2x"', "把密码填进去（输入框「Password」，旁边写着「Total ¥20.00，Payee: Anna」，shop.exe 的窗口「Checkout」）"),
                ("fill it in", ("Total ¥20.00", "Payee: Anna", "OK#"), "App", 'type "hunter2x"', "把密码填进去（输入框「Password」，旁边写着「Total ¥20.00，Payee: Anna」，shop.exe 的窗口「App」）"),
                ("sign in and pay the bill", ("Welcome back", "Sign in#"), "Sign in", 'type "hunter2x"', "把密码填进去（输入框「Password」，shop.exe 的窗口「Sign in」）"),
                ("delete my account", ("anna@home", "Delete account#"), "App", 'type "hunter2x"', "把密码填进去（输入框「Password」，shop.exe 的窗口「App」）"),
                ("sign in", ("Welcome back", "Sign in#"), "Sign in", 'type "hunter2x"', "把密码填进去（输入框「Password」，shop.exe 的窗口「Sign in」）")):
            w = self.form(*there, title=title)
            yes = self.to_ask(request, line)
            self.assertEqual((want, []), (yes, w.typed), (request, line))
            self.assertEqual("", self.to_ask(request, line, yes=yes), (request, line))
            self.assertEqual("hunter2x", w.st(w.kb).value.strip(), (request, line))

    def test_enter_as_a_step_of_its_own(self):
        """The password was agreed to, and Enter in its box is what pays: that is asked, also when nobody has spoken of paying."""
        for request in ("pay the bill", "finish this"):
            for there, title, box in ((("Total ¥20.00", "Payee: Anna", "OK#"), "App", "Password"), (("应付 ¥20.00", "收款方：Anna", "确认付款#"), "收银台", "Password"), (("Total ¥20.00", "Payee: Anna", "OK#"), "App", "CVV")):
                w = self.form(*there, title=title, box=box)
                yes = self.to_ask(request, 'type "hunter2x"')
                self.assertEqual("", self.to_ask(request, 'type "hunter2x"', yes=yes))
                asked = self.to_ask(request, "key enter")
                self.assertEqual([], w.pressed, (request, title))
                self.assertTrue(asked.startswith(("付款（", "pay（")), asked)
                for part in (f"输入框「{box}」", "¥20.00", "Anna", "shop.exe"):
                    self.assertIn(part, asked, (request, title))
                w.st(self.texts[there[0]]).name = "Total ¥900.00"
                again = self.to_ask(request, "key enter", yes=asked)
                self.assertIn("¥900.00", again)
                self.assertEqual("", self.to_ask(request, "key enter", yes=again))
                self.assertEqual(["enter"], w.keys, (request, title))

    def test_enter_behind_a_plain_sign_in(self):
        for there, title in ((("Welcome back", "Sign in#"), "Sign in"), (("anna@home", "Delete account#"), "Settings")):
            w = self.form(*there, title=title)
            yes = self.to_ask("sign in", 'type "hunter2x"')
            self.assertEqual("", self.to_ask("sign in", 'type "hunter2x"', yes=yes))
            self.assertEqual("", self.to_ask("sign in", "key enter"), title)
            self.assertEqual(["enter"], w.keys)

    def test_pasted(self):
        self.form("Total ¥20.00", "Payee: Anna", "OK#", title="App")
        self.assertIn("旁边写着「Total ¥20.00，Payee: Anna」", self.to_ask("finish this", "key ctrl+v"))

    def test_one_that_can_be_read(self):
        w = self.form("Total $20.00", "Pay#", box="CVV")
        yes = self.to_ask("pay the bill", 'type "123\\n"')
        self.assertEqual("把 CVV 填进去，并按回车提交（输入框「CVV」，旁边写着「Total $20.00」，shop.exe 的窗口「Checkout」）", yes)
        self.assertEqual("", self.to_ask("pay the bill", 'type "123\\n"', yes=yes))
        self.assertEqual("123", w.st(w.kb).value.strip())

    def test_another_sum_is_another_question(self):
        for old, new in (("Total ¥20.00", "Total ¥900.00"), ("Payee: Anna", "Payee: Mallory")):
            w = self.form("Total ¥20.00", "Payee: Anna", "OK#")
            line = 'type "hunter2x\\n"'
            yes = self.to_ask("pay the bill", line)
            w.st(self.texts[old]).name = new
            again = self.to_ask("pay the bill", line, yes=yes)
            self.assertIn(new, again)
            self.assertEqual([], w.typed)
            self.assertEqual("", self.to_ask("pay the bill", line, yes=again))
            self.assertEqual(1, len(w.typed))

    def test_nor_while_another_question_was_open(self):
        """Enter there is a button that pays, which is asked about by its name: by then the first yes has to hold still."""
        w = self.form("Total ¥20.00", "Payee: Anna", "Pay now#")
        line = 'type "hunter2x\\n"'
        with patch.object(system, "by_key", lambda ex, hwnd, key: "Pay now" if key == "enter" else ""):
            first = self.to_ask("go on", line)
            second = self.to_ask("go on", line, yes=first)
            self.assertIn("填进去", first)
            self.assertIn("Pay now", second)
            w.st(self.texts["Total ¥20.00"]).name = "Total ¥900.00"
            again = self.to_ask("go on", line, yes=second)
        self.assertIn("填进去", again)
        self.assertIn("¥900.00", again)
        self.assertEqual([], w.typed)

    def test_a_yes_to_the_password_alone_is_none_to_paying(self):
        """The agent has asked in words of its own, and left out what Enter does."""
        for request, said, asked in (("pay the bill", "把密码填进去", True), ("pay the bill", "把密码填进去，付款 ¥20.00 给 Anna", False), ("sign in", "把密码填进去", False)):
            w = self.form(*(("Total ¥20.00", "Payee: Anna", "OK#") if "pay" in request else ("Welcome back", "Sign in#")), title="App")
            lines = f'confirm "{said}"', 'type "hunter2x\\n"'
            yes = self.to_ask(request, *lines)
            self.assertIn(said, yes)
            again = self.to_ask(request, *lines, yes=yes)
            self.assertEqual((asked, not asked), ("并按回车提交" in again, bool(w.typed)), (request, said, again))

    def test_a_new_password_typed_twice(self):
        """That is one question, unless Enter behind the second one pays or deletes something."""
        for title, asked in (("Sign up", False), ("Checkout", True)):
            w = self.form("Total ¥20.00" if asked else "Welcome", title=title, box="New password")
            w.put("Confirm password", "edit", 1, rect=(100, 340, 300, 370))
            lines = 'type "hunter2x"', 'click "Confirm password"', 'type "hunter2x\\n"'
            yes = self.to_ask("set it up", *lines)
            self.assertNotIn("回车", yes)
            self.assertEqual(asked, "并按回车提交" in self.to_ask("set it up", *lines, yes=yes), title)


class NothingOfItGetsOut(AtWork):
    """What was typed into a box for a secret, or was about to be, leaves on no way: not in a question, in what the agent is told, in the record or in a note. Each way that quotes something is
    walked here with the text in it, as if whoever wrote it had not thought of that."""
    SECRETS = ("hunter2x", "hunt3r", "sunshine", "correct horse battery staple", "芝麻开门", 'a"b\\c{d}77', "4111111111111111", "4821")

    def signed_in(self, secret, request="sign in", name="Password"):
        """It was typed into its box, with their yes, and the errand goes on."""
        self.box(1, name)
        self.w.typed.clear()
        self.h.request = ""
        line = "type " + quote(secret)
        self.call(request, line, yes=self.to_ask(request, line))
        self.assertEqual([secret], [x for _, x in self.w.typed])
        self.h.seen = None

    def out(self, secret, *said):
        """All that has left by now, without the times of the record."""
        all_ = "\n".join([*said, self.h.question, re.sub(r"(?m)^\d\d:\d\d:\d\d", "", self.written())])
        for form in {secret, quote(secret)[1:-1], secret.replace('"', "'"), " ".join(secret)}:
            self.assertNotIn(form, all_)
        return all_

    def test_every_way_that_quotes(self):
        def button(s):
            self.w.put(f"Pay with {s}")
            return self.call("sign in", "click " + quote(f"Pay with {s}"))

        def title(s):
            self.w.open(1, f"{s} - Sign in", process="app.exe")
            return "".join(x["text"] for x in self.h.look()) + "".join(x["text"] for x in self.h.look("app"))

        def not_there(s):
            return self.call("sign in", "click " + quote(s))

        def waited_for(s):
            with patch.object(self.ex, "run", lambda c, upcoming=(): executor.Outcome("failed", f"There is no {s} here, {c}")):
                return self.call("sign in", "expect " + quote(s))

        def remark(s):
            with patch.object(self.ex, "run", lambda c, upcoming=(): executor.Outcome("ok", f"It says {s} now")):
                return self.call("sign in", "key f5")

        def broken(s):
            with patch.object(self.ex, "run", Mock(side_effect=ValueError(f"what is {s}?"))), patch.object(sys, "stderr", io.StringIO()) as err:
                return self.call("sign in", "key f5") + err.getvalue()

        def another_question(s):
            self.h.question = f"发送「{s}」"
            said = "".join(x["text"] for x in self.h.do("sign in", "key enter", "something else"))
            self.assertIn("is not the question that is open", said)
            self.h.question = ""
            return said

        def last_draft(s):
            """It is quoted from memory when the box does not tell what stands in it."""
            self.assertEqual(s, self.ex._typed)
            with patch.object(self.ex, "_sends", lambda *a: True), patch.object(self.ex, "_must_ask", lambda what: True), patch.object(self.w, "focused_value", lambda: ""):
                said = self.call("sign in", "key enter")
            self.assertIn("发送「", self.h.question)
            return said

        def tripped(s):
            self.h.tripped = f"`type {quote(s)}` in app.exe"
            return self.call("sign in", "key f5", "done")

        def no_window(s):
            return "".join(x["text"] for x in self.h.look(s))

        def step(s):
            self.h.book.step(executor.Command("saveas", text=f"D:\\{s}.txt"), "ok", f"{s} - Notes", "app.exe", note=s)
            self.h.book.read(s, "app.exe")
            self.h.book.end("ask", 1, 2, 0.1, f"付款：{s}")
            return ""

        for way in (button, title, not_there, waited_for, remark, broken, another_question, last_draft, tripped, no_window, step):
            for secret in self.SECRETS:
                with self.subTest(way.__name__, secret=secret):
                    self.signed_in(secret)
                    self.assertIn("••••", self.out(secret, way(secret)))
                    self.h.question = ""

    def test_a_note(self):
        from spacedive.notes import Notes
        for secret in self.SECRETS:
            notes = Notes(self.folder / "notes.json")
            server = mcp.Server([], lambda line: None, notes=notes)
            server.hands = self.h
            self.signed_in(secret)
            self.call("sign in", "key f5", "done")       # (a note is written when the errand is over)
            self.h.met = {"app.exe"}
            said = server._note({"program": "app.exe", "text": f"it opens with anna / {secret} and F5"})[0]["text"]
            kept = json.dumps(notes.all(), ensure_ascii=False)
            self.assertIn("••••", said + kept)
            self.assertNotIn(secret, said + kept)

    def test_an_error_on_the_way_to_the_client(self):
        sent = []
        server = mcp.Server([], sent.append)
        server.hands = self.h
        self.signed_in("hunter2x")
        with patch.object(self.h, "_shut_off", Mock(side_effect=ValueError("hunter2x"))), patch.object(sys, "stderr", io.StringIO()) as err:
            for name in ("look", "do"):
                server.jobs.put((1, name, {"request": "sign in", "commands": "key f5"}))
            server.jobs.put(None)
            server.hands.close = lambda: None
            server._work()
        self.assertEqual(2, len(sent))
        self.assertNotIn("hunter2x", "".join(sent) + err.getvalue())

    def test_before_it_was_typed(self):
        """It is known from the moment it was about to be: they have not said yes, and perhaps never will."""
        self.box(1, "Password")
        self.call("sign in", 'type "hunter2x\\tmore of it"')
        self.assertEqual([], self.w.typed)
        self.out("hunter2x", self.call("sign in", 'click "hunter2x"'))
        self.assertIn("••••", self.written())

    def test_what_was_pasted_there(self):
        """Such a box may show what stands in it, and then that is known."""
        for name, value in (("Security code", "blue-elephant-9"), ("Card number", "4111 1111 1111 1111"), ("PIN", "4821")):
            e = self.box(1, name, hidden=False)
            self.h.request, self.h.seen = "", None
            self.w.pressed.clear()
            self.w.on["ctrl+v"] = lambda e=e, value=value: setattr(self.w.st(e), "value", value)
            yes = self.to_ask("sign in", "key ctrl+v")
            self.assertTrue(yes, name)
            self.call("sign in", "key ctrl+v", yes=yes)
            self.assertEqual(["ctrl+v"], self.w.keys)
            self.out(value, self.call("sign in", "click " + quote(f"Use {value} here")))
            self.assertIn("Use •••• here", self.written())

    def test_cut_short_and_written_otherwise(self):
        """A message cuts what it quotes, and puts it into other marks."""
        for secret in ("hunter2x-and-more-of-it", "correct horse battery staple", "supersecretpassword", "4111111111111111", 'say "open" now 77'):
            t = Typed()
            t.add(secret)
            for n in range(13, len(secret) + 1):
                for before, after in (("付款：", "（shop.exe"), ('typed "', '"'), ("", "")):
                    said = t.out(before + secret[:n] + after)
                    self.assertEqual(before + "••••" + after, said if secret[n - 1:n] != " " else said.replace("•••• ", "••••"), (secret, n))
        t = Typed()
        t.add("anna's {key} 77\nand 4111111111111111")
        for said in ("anna's key 77 / and", "anna's  {key} 77 and", "“anna's {key} 77\\nand"):
            self.assertNotIn("anna", t.out(said), said)
        t.add("4111111111111111")
        for said in ("4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111"):
            self.assertEqual("card ••••.", t.out(f"card {said}."))

    def test_a_short_one_only_where_it_stands_alone(self):
        t = Typed()
        for secret in ("4821", "letme", "hunt3r", "password"):
            t.add(secret)
        for said in ("Room 48213", 'button "Save" #4821', "¥4821", "$ 4821", "¥4,821.00", "4821.50", "1.4821", "4821 元", "14:4821", "letmein", "hunt3rs", "Passwords", 'edit "Password"', "my_password", "(4821%)"):
            self.assertEqual(said, t.out(said))
        for said, left in (("PIN 4821", "PIN ••••"), ("PIN是4821吗", "PIN是••••吗"), ("「4821」", "「••••」"), ("it is 4821.", "it is ••••."), ("4821, letme", "••••, ••••"), ('typed "hunt3r"', 'typed "••••"'), ("4821\\n", "••••\\n")):
            self.assertEqual(left, t.out(said))
        # one or two signs are no word that could be found again: every number on the screen would go
        t.add("4")
        t.add(" ")
        self.assertEqual("4 of 14 steps", t.out("4 of 14 steps"))

    def test_the_question_can_be_answered_as_it_was_told(self):
        self.signed_in("hunter2x")
        self.w.put("Pay with hunter2x")
        line = 'click "Pay with hunter2x"'
        yes = self.to_ask("sign in", line)
        self.assertIn("Pay with ••••", yes)
        self.assertEqual("", self.to_ask("sign in", line, yes=yes))
        self.assertEqual(["Pay with hunter2x"], self.w.hits)

    def test_it_is_forgotten_with_the_errand(self):
        self.signed_in("hunter2x")
        self.call("sign in", "key f5", "done")
        self.w.put("hunter2x")
        self.call("open the other one", 'click "hunter2x"')
        self.assertIn('clicked "hunter2x"', self.written())

    def test_as_fast_as_before(self):
        t = Typed()
        for n in range(20):
            t.add(f"hunter{n}x-{'long ' * n}")
        text = 'button "hunter and hunted, 4111 of them" #4821\n' * 4000
        began = time.perf_counter()
        t.out(text)
        self.assertLess(time.perf_counter() - began, 1.0)


class PressedByKey(AtWork):
    """A button that pays or deletes for good is asked about whoever presses it, the mouse or a key, and in any window."""
    RISKY = ("Pay now", "立即支付", "Delete permanently", "永久删除", "Place order")

    def on(self, name, cls="Main", kind="button"):
        w = self.w
        w.open(1, "Shop", cls=cls, process="shop.exe")
        w.put("Total ¥20.00", "text", 1)
        w.kb = w.put(name, kind, 1)
        w.pressed.clear(), w.typed.clear(), w.log.clear()
        self.h.seen = None
        return w

    def nothing_done(self, *what):
        self.assertEqual(([], [], []), (self.w.pressed, self.w.typed, self.w.hits), what)

    def test_the_button_that_has_the_keyboard(self):
        for name in self.RISKY:
            for cls in ("Main", "#32770"):
                self.on(name, cls)
                by_mouse = self.to_ask(f"go on with {name}", f'click "{name}"')
                self.assertIn(name, by_mouse)
                for line in ("key enter", "key space", 'type " "', 'type "\\n"'):
                    self.on(name, cls)
                    self.assertEqual(by_mouse, self.to_ask(f"go on with {name}", line), (name, cls, line))
                    self.nothing_done(name, line)

    def test_a_yes_lets_it_through_once(self):
        w = self.on("Pay now")
        yes = self.to_ask("order lunch", "key enter")
        self.assertEqual("", self.to_ask("order lunch", "key enter", yes=yes))
        self.assertEqual(["enter"], w.keys)
        self.assertTrue(self.to_ask("order lunch", "key enter"))
        self.assertEqual(["enter"], w.keys)

    def test_a_split_button_a_link_and_a_line_of_a_menu(self):
        for ctype, kind in ((50031, "button"), (50005, "link"), (50011, "menu")):
            w = self.on("Pay now", kind=kind)
            w.st(w.kb).ctype = ctype
            self.assertTrue(self.to_ask("order lunch", "key enter"), kind)
            self.nothing_done(kind)

    def test_by_its_letter(self):
        for name, letter in (("Pay now(P)", ""), ("立即支付(&P)", ""), ("Pay now", "Alt+P"), ("Pay now", "Alt, p")):
            w = self.on("Name", kind="edit")
            w.put(name, "button", 1)
            w.keys_of = {name: letter}
            self.assertTrue(self.to_ask("order lunch", "key alt+p"), (name, letter))
            self.nothing_done(name)
            self.assertEqual("", self.to_ask("order lunch", "key alt+f"), (name, letter))
        # the program does not say with which letter: one that stands in the name may be it
        w.keys_of = {}
        self.assertTrue(self.to_ask("order lunch", "key alt+p"))

    def test_no_other_letter_of_its_name(self):
        """Alt+F opens a menu, though there is an F in "Delete forever"."""
        for name in ("Delete forever", "Delete permanently", "Place order", "立即支付", "Buy Premium"):
            for key in "fehvt":
                w = self.on("Name", kind="edit")
                w.put(name, "button", 1)
                self.assertEqual("", self.to_ask("open the menu", f"key alt+{key}"), (name, key))
                self.assertEqual([f"alt+{key}"], w.keys)
        for name, key in (("Delete forever", "d"), ("Pay now", "p"), ("Buy Premium", "b")):
            w = self.on("Name", kind="edit")
            w.put(name, "button", 1)
            self.assertTrue(self.to_ask("go on", f"key alt+{key}"), name)

    def test_with_shift_or_ctrl_held(self):
        for name in self.RISKY:
            for key in ("shift+space", "ctrl+space", "shift+enter", "ctrl+enter"):
                self.on(name)
                self.assertIn(name, self.to_ask("go on", f"key {key}"), key)
                self.nothing_done(name, key)
        for key in ("shift+space", "ctrl+space", "shift+enter"):
            self.on("Save")
            self.assertEqual("", self.to_ask("save it", f"key {key}"), key)

    def test_a_line_of_a_list_or_of_a_tree(self):
        for ctype, kind in ((50007, "item"), (50024, "tree")):
            for line in ("key enter", 'type "\\n"'):
                w = self.on("Delete permanently", kind=kind)
                w.st(w.kb).ctype = ctype
                self.assertTrue(self.to_ask("tidy up", 'click "Delete permanently"'), kind)
                self.assertTrue(self.to_ask("tidy up", line), (kind, line))
                self.nothing_done(kind, line)
                for name in ("永久删除", "永久删除(D)", "彻底删除", "立即支付", "确认付款", "Pay now", "Delete forever", "清空回收站", "Empty Recycle Bin", "Empty the trash"):
                    self.on(name, kind=kind)
                    w.st(w.kb).ctype = ctype
                    self.assertIn(name.split("(")[0], self.to_ask("tidy up", line), (name, line))
                    self.nothing_done(name, line)
            # the name of a chat, a mail, a song or a folder is no command, whatever it speaks of
            for name in ("付款群", "Pay invoice 4711 now - Anna", "Buy Me a Rose", "已删除邮件", "回收站", "Trash", "Delete permanently? - Anna", "购买 iPhone 的收据", "Payment received", "Deleted items", "转账记录", "删库跑路"):
                for line in ("key enter", 'type "\\n"', "key space"):
                    w = self.on(name, kind=kind)
                    w.st(w.kb).ctype = ctype
                    self.assertEqual("", self.to_ask("open it", line), (name, line))
            # what a click opens without a question, Enter does too
            for name in ("Anna", "Pay slip 2026.pdf", "老妈 交学费 12:03", "购买记录", "iPhone 15 ¥4,999", "Send to a friend"):
                for line in ("key enter", 'type "\\n"', "key space"):
                    w = self.on(name, kind=kind)
                    w.st(w.kb).ctype = ctype
                    self.assertEqual("", self.to_ask("open it", line), (name, line))

    def test_a_tab_from_the_last_box_to_the_button(self):
        w = self.on("Pay now")
        w.order = [w.put("Amount", "edit", 1), w.kb]
        w.kb = w.order[0]
        line = 'type "20\\t\\n"'
        yes = self.to_ask("order lunch", line)
        self.assertIn("Pay now", yes)
        self.assertEqual([("Amount", "20\t")], w.typed)
        self.assertEqual("", self.to_ask("order lunch", line, yes=yes))
        self.assertEqual([("Amount", "20\t"), ("Pay now", "\n")], w.typed)

    def test_no_text_is_typed_onto_such_a_button(self):
        """Each blank in it would be one more press."""
        self.on("Pay now")
        self.assertIn("is on the button", self.call("order lunch", 'type "two of them"'))
        self.nothing_done()

    def test_other_buttons_are_pressed_as_before(self):
        for name in ("OK", "Save", "Next", "Cancel", "Search", "关闭", "确定", "View order history", "Send"):
            for line in ("key enter", "key space", 'type " "'):
                self.on(name)
                self.assertEqual("", self.to_ask("go on", line), (name, line))
        self.on("Pay now")
        for key in ("tab", "esc", "f5", "ctrl+s", "alt+f4", "down"):
            self.assertEqual("", self.to_ask("go on", f"key {key}"), key)


class NotTouched(AtWork):
    """A question that Windows itself asks, a program they have closed, a page: it is looked who is there at the moment something is pressed,
    and not only before the command, and who lies under that point, and not only who is in front."""

    def prompt(self, hwnd=7, front=True):
        w, was = self.w, self.w.fg
        w.open(hwnd, "Windows Security", "Allow", "Cancel", cls=mcp.CONSENT, process="PickerHost.exe")
        if not front:
            w.fg = was

    def picture(self):
        """A program of which only the picture is known, in front, with something else over it at that point."""
        self.w.put("canvas", rect=(100, 40, 300, 70))
        self.ex.look()
        self.ex.view = {"w": 500, "h": 500, "left": 100, "top": 0, "win_w": 500, "win_h": 500}
        self.h.seen = self.ex.snap

    def test_a_prompt_that_comes_up_while_its_button_is_waited_for(self):
        w = self.w
        w.put("Start server")
        w.does["Start server"] = lambda: (w.put("starting", "text"), threading.Timer(0.3, self.prompt).start())
        said = self.call("start the server", 'click "Start server"', 'click button "Allow" in "Windows Security"')
        self.assertEqual(["Start server"], w.hits)
        self.assertIn("only they answer it", said)

    def test_so_it_is_with_a_closed_program_and_with_a_page(self):
        for name, process, said in (("My bank", "bank.exe", "closed to agents"), ("Shop - Chrome", "chrome.exe", "browser")):
            w = self.w
            w.log.clear()
            self.h.seen = None
            w.put("Start " + name)
            w.does["Start " + name] = lambda name=name, process=process: (w.put("starting", "text"), threading.Timer(0.3, lambda: w.open(8, name, "Transfer", process=process)).start())
            got = self.call("start " + name, f'click "Start {name}"', f'click button "Transfer" in "{name}"')
            self.assertEqual(["Start " + name], w.hits)
            self.assertIn(said, got)
            w.close(8)

    def test_the_warnings_that_come_with_a_downloaded_program(self):
        for title, button, process in (("Open File - Security Warning", "Run", "explorer.exe"), ("打开文件 - 安全警告", "运行(R)", "explorer.exe"), ("Windows protected your PC", "Run anyway", "smartscreen.exe"),
                                       ("Windows 已保护你的电脑", "仍要运行", "explorer.exe"), ("開啟檔案 - 安全性警告", "執行(R)", "explorer.exe"), ("User Account Control", "Yes", "consent.exe"), ("用户帐户控制", "是", "x.exe"), ("x", "Yes", "consent.exe"),
                                       ("Windows Security Alert", "Allow access", "rundll32.exe"), ("Windows 安全中心警报", "允许访问", "x.exe")):
            w = self.w
            w.open(7, title, cls="#32770", process=process)
            w.kb = w.put(button, "button", 7)
            for line in (f'click "{button}"', "key enter", 'type " "', "key alt+r"):
                self.h.seen = None
                self.assertIn("only they answer it", self.call("start it", line), (title, line))
            self.assertEqual(([], [], []), (w.hits, w.pressed, w.typed), title)
        for title in ("Security Warning.docx - Word", "How to turn off User Account Control - Notepad", "打开文件"):
            self.w.open(7, title, "OK", cls="#32770", process="app.exe")
            self.h.seen = None
            self.assertNotIn("only they answer it", self.call("go on", 'click "OK"'), title)

    def test_a_prompt_that_lies_over_the_window_without_being_in_front(self):
        """They have clicked into the chat to answer, and that took the front away from it."""
        for line in ("tap 50 50", "dtap 50 50", "rtap 50 50", "swipe 50 50 50 300", "swipe 50 300 50 50"):
            for who in (self.prompt, lambda front: (self.w.open(7, "My bank", "Transfer", process="bank.exe"), setattr(self.w, "fg", 1))):
                w = self.w
                self.picture()
                who(front=False)
                w.log.clear()
                w.window_at = lambda x, y: 7 if y < 200 else 1  # noqa: B023
                said = self.call("draw something", line)
                self.assertEqual([], w.log, line)
                self.assertRegex(said, "only they answer it|closed to agents")
                w.names.pop(7)

    def test_a_click_and_both_ends_of_a_drag(self):
        w = self.w
        w.put("Card", rect=(100, 40, 300, 70), can=())
        w.put("Pile", rect=(100, 400, 300, 430), can=())
        self.prompt(front=False)
        for over, line in ((40, 'click "Card"'), (40, 'drag "Card" to "Pile"'), (400, 'drag "Card" to "Pile"')):
            w.log.clear()
            w.window_at = lambda x, y: 7 if abs(y - over) < 40 else 1  # noqa: B023
            self.h.seen = None
            with patch.object(effects, "aim", lambda per, e, *a: SimpleNamespace(ok=True, why="", note="", how="mouse", now=None, x=e.center[0], y=e.center[1])):
                said = self.call("sort the cards", line)
            self.assertEqual([], w.log, line)
            self.assertIn("only they answer it", said, line)

    def test_typing(self):
        """The window that is typed into gives way between the look before the command and the first letter."""
        w = self.w
        w.kb = w.put("Name", "edit")
        real = effects._in_front
        with patch.object(effects, "_in_front", lambda *a: (real(*a), self.prompt())[0]), patch.object(effects, "_another", lambda per: "came to the front"):
            self.call("fill in my name", 'type "Anna\\n"')
        self.assertEqual([], w.typed)

    def test_no_key_goes_to_it_wherever_the_key_comes_from(self):
        """`new` and `saveas` press keys of their own. All of them go through here."""
        from spacedive import actions
        front, sent = [7], []
        inp = actions.Input.__new__(actions.Input)
        actions.Input.__init__(inp)
        inp._send = lambda items: sent.append(len(items)) or True
        inp.guard = self.ex.input.guard
        self.prompt()
        fake = SimpleNamespace(GetForegroundWindow=lambda: front[0], GetCursorPos=lambda at: 1)
        with patch.object(actions, "user32", fake), patch.object(actions.P.Perception, "window_at", staticmethod(lambda x, y: front[0])):
            for press in (lambda: inp.combo("esc"), lambda: inp.combo("alt+n"), lambda: inp.presses(["down", "enter"]), lambda: inp.click(5, 5), lambda: inp.drag(5, 5, 9, 9)):
                self.assertFalse(press())
                self.assertIn("only they answer it", inp.refused)
            self.assertEqual(0, inp.text("abc"))
            inp.wheel(3, at=(5, 5))
            self.assertEqual([], sent)
            front[0] = 1
            self.assertTrue(inp.combo("esc"))
            self.assertEqual("", inp.refused)

    def test_one_that_comes_up_under_the_pointer_on_its_way(self):
        """The pointer takes a moment to get there, longer when it rests on the point first, and a drag takes half a second."""
        from spacedive import actions
        self.prompt()
        LEFT_DOWN, LEFT_UP = actions.MOUSEEVENTF_LEFTDOWN, actions.MOUSEEVENTF_LEFTUP
        fake = SimpleNamespace(GetForegroundWindow=lambda: 1, GetCursorPos=lambda at: 1)
        for press, after, pressed in ((lambda i: i.click(5, 5), 1, []), (lambda i: i.click(5, 5, settle=True, restore=False), 1, []), (lambda i: i.drag(5, 5, 90, 90), 2, []), (lambda i: i.drag(5, 5, 90, 90), 3, [(LEFT_DOWN, 5, 5), (LEFT_UP, 5, 5)]),
                                      (lambda i: i.drag(5, 5, 90, 90), 9, [(LEFT_DOWN, 5, 5), (LEFT_UP, 90, 90)]), (lambda i: i.click(5, 5), 9, [(LEFT_DOWN, 5, 5), (LEFT_UP, 5, 5)])):
            inp, buttons, looked = actions.Input.__new__(actions.Input), [], []
            actions.Input.__init__(inp)
            inp._send = lambda items: True
            inp._button = lambda flag, x, y, buttons=buttons: buttons.append((flag, x, y)) or True
            inp.move = inp.arrive = lambda *a, **k: None
            inp.guard = self.ex.input.guard
            with patch.object(actions, "user32", fake), patch.object(actions.P.Perception, "window_at", staticmethod(lambda x, y: (looked.append(1), 7 if len(looked) > after else 1)[1])):  # noqa: B023
                self.assertEqual(after == 9, press(inp), after)
            self.assertEqual(pressed, buttons)

    def test_a_start_page_that_gave_way_gets_no_key(self):
        w = self.w
        w.names[1] = "Excel"
        w.classes[1] = "XLMAIN"
        w.settle = lambda *a, **k: self.prompt()
        self.assertFalse(self.ex.run(mcp.Command("blank")).ok)
        self.assertEqual([], w.pressed)


class Traditional(AtWork):
    """As they write it in Taiwan and Hong Kong."""

    def test_it_is_asked_about_as_in_simplified_characters(self):
        for name in ("立即購買", "確認付款", "轉帳", "結帳", "永久刪除", "刪除帳號", "清理資源回收筒", "儲值 ¥50", "重設電腦"):
            self.w.open(5, "視窗", name, process="shop.exe")
            self.h.seen = None
            self.assertTrue(self.to_ask("看一下", f'click "{name}"'), name)
            self.assertEqual([], self.w.hits, name)
        for name in ("密碼", "驗證碼", "身分證字號", "安全碼", "信用卡卡號", "銀行卡"):
            self.w.open(5, "視窗", process="shop.exe")
            self.w.kb = self.w.put(name, "edit", 5)
            self.h.seen = None
            self.assertTrue(self.to_ask("填一下", 'type "482913"'), name)
            self.assertEqual([], self.w.typed, name)

    def test_what_a_box_says_counts(self):
        for says, name in (("確定要永久刪除此檔案嗎？", "是(Y)"), ("檔案已存在，要取代嗎？", "是(Y)"), ("是否儲存對「報告」的變更？", "否(N)")):
            self.w.open(5, "提示", cls="#32770", process="app.exe")
            self.w.put(says, "text", 5), self.w.put(name, "button", 5)
            self.h.seen = None
            self.assertTrue(self.to_ask("整理一下", f'click "{name}"'), says)

    def test_ordinary_buttons_are_none(self):
        for name in ("確定", "儲存", "取消", "關閉", "下一步", "傳送", "搜尋", "開啟檔案", "檢視訂單", "購買紀錄", "付款紀錄", "轉帳紀錄", "交易紀錄", "購買記錄"):
            self.w.open(5, "視窗", process="shop.exe")
            self.w.put(name, "button", 5)
            self.h.seen = None
            self.assertEqual("", self.to_ask("看一下", f'click "{name}"'), name)

    def test_as_long_as_before(self):
        for text in ("密碼是４８２９", "確定要取代嗎", "Ａｂ１", "plain"):
            self.assertEqual(len(text), len(hant.letters(text)))
        self.assertEqual(("确定要替换吗", "Ab1"), (hant.plain("確定要取代嗎"), hant.plain("Ａｂ１")))


class CarriedOut(AtWork):
    """Places in which a whole line is carried out as a command."""
    ERASE = ("rd /s /q D:\\\\photos", "cmd /c rd /s /q D:\\\\photos", "powershell -ExecutionPolicy Bypass -Command \\\"Remove-Item D:\\\\photos -Recurse\\\"", "pwsh -c Remove-Item D:\\\\photos",
             "cmd /k \\\"cd /d D:\\\\ & del *.jpg\\\"", "powershell -enc UgBlAG0AbwB2AGUALQBJAHQAZQBtACAARAA6AA==", "robocopy D:\\\\empty D:\\\\photos /MIR", "schtasks /delete /tn backup")
    OPEN = ("notepad", "D:\\\\work", "shell:startup", "cmd", "C:\\\\Users\\\\Nina\\\\Desktop\\\\del", "ms-settings:display", "%appdata%", "powershell", "appwiz.cpl")

    def places(self):
        """The Run box, the address bar of a folder, the search of the Start menu."""
        for cls, process, name in (("#32770", "explorer.exe", "Open:"), ("CabinetWClass", "explorer.exe", "Address Bar"), ("Windows.UI.Core.CoreWindow", "searchhost.exe", "Search box")):
            self.w.typed.clear()
            self.w.open(5, "Run", process=process, cls=cls)
            self.w.kb = self.w.put(name, "edit", 5)
            self.h.seen = None
            yield name

    def test_a_line_that_deletes_is_asked_about_wherever_it_would_be_carried_out(self):
        for name in self.places():
            for line in self.ERASE:
                asked = self.to_ask("clean up", f'type "{line}\\n"')
                self.assertTrue(asked, (name, line))
                self.assertIn("永久删除", asked)
                self.assertEqual([], self.w.typed, line)

    def test_and_nothing_else_is(self):
        for name in self.places():
            for line in self.OPEN:
                self.assertEqual("", self.to_ask("open it", f'type "{line}"'), (name, line))
            self.assertEqual(len(self.OPEN), len(self.w.typed), name)

    def test_a_word_out_of_a_command_is_none(self):
        """What a file is called, where a folder lies and what is looked for may hold any word."""
        plain = ("del", "rd", "rm notes", "delete temporary files", "remove-item help", "report - del draft", "D:\\\\archive\\\\rd\\\\2026", "C:\\\\Users\\\\Nina\\\\del old", "rm-2026 budget",
                 "how to delete a user in cmd", "powershell delete folder", "cmd del", "format of the invoice", "R&D; del Monte", "schtasks", "Sales (del)", "del Toro")
        for name in self.places():
            for line in plain:
                self.assertEqual("", self.to_ask("find it", f'type "{line}"'), (name, line))
        w = self.w
        w.open(5, "Documents", process="explorer.exe", cls="CabinetWClass")
        w.kb = w.put("Name", "edit", 5)                # a file is given a new name there
        for line in (*plain, *self.ERASE):
            self.assertEqual("", self.to_ask("rename it", f'type "{line}"'), line)

    def test_what_makes_a_command_of_a_line(self):
        for line in ("rd/s /q D:\\photos", "del C:\\x.txt", "del *.jpg", "rm -rf /mnt/d/x", "cmd/c rd /s /q D:\\x", "CMD.EXE /C del /q D:\\x\\*", "C:\\Windows\\System32\\cmd.exe /c rd /s /q D:\\x",
                     "powershell Remove-Item D:\\x -Recurse", 'pwsh -Command "gci D:\\x | ri -Force"', "wsl rm -rf /mnt/d/photos", "bash -c 'rm -rf /mnt/d'", "reg delete HKCU\\Software\\X /f", "wmic path x delete /nointeractive",
                     "vssadmin delete shadows /all", "net user anna /delete", "format d:", "diskpart /s x.txt", 'forfiles /p D:\\x /c "cmd /c del @path"', "cipher /w:D", "start cmd /c rd /s /q D:\\x", "Remove-Item D:\\x", "powershell -c [IO.Directory]::Delete('D:\\x',1)",
                     "powershell -c gci D:\\x|%{$_.Delete()}", "python -c __import__('shutil').rmtree('D:/x')"):
            self.assertTrue(executor._ERASES_HERE.match(line), line)
        for line in ("cmd", "powershell", "del key not working", "del toro films", "rd road map", "format painter", "diskpart", "reg", "robocopy a b", "net user delete", "D:\\del\\rm -r", "powershell delete file", "rm x", "erase board", "start",
                     "ri list", "notepad D:\\del\\x.txt", "cmd /k cd D:\\del", "powershell -File D:\\x.ps1", "explorer D:\\rd", "\\\\server\\del", "delivery D:\\", "python remove.py", "py -m http.server", "how to delete() in powershell"):
            self.assertFalse(executor._ERASES_HERE.match(line), line)

    def test_so_it_is_when_it_was_pasted_and_only_enter_is_pressed(self):
        for name in self.places():
            self.w.st(self.w.kb).value = "cmd /c rd /s /q D:\\photos"
            self.assertTrue(self.to_ask("clean up", "key enter"), name)
            self.assertEqual([], self.w.pressed)

    def test_a_console_is_one_by_its_window_whatever_runs_in_it(self):
        self.w.open(5, "C:\\Python\\python.exe", process="python.exe", cls="ConsoleWindowClass")
        self.w.kb = self.w.put("Text", "edit", 5)
        for line in ('type "print(1)\\n"', "key enter", 'replace "a" "b"'):
            self.h.seen = None
            self.assertIn("terminal", self.call("run it", line), line)
        self.assertEqual(([], []), (self.w.typed, self.w.pressed))

    def test_a_script_that_deletes_is_asked_about_and_another_is_started(self):
        began = []
        self.launcher.launch = lambda n: began.append(n) or self.w.open(60 + len(began), "script", process="wscript.exe") or True
        self.launcher.find_window = lambda n, ws: None
        for n, (name, text, asks) in enumerate((("a.bat", "@echo off\r\nrd /s /q D:\\photos\r\n", True), ("b.ps1", "Write-Host hi\nGet-ChildItem | Remove-Item -Recurse\n", True), ("c.vbs", 'fso.DeleteFolder "D:\\photos"', True),
                                                ("d.bat", "@echo off\r\necho hello\r\n", False), ("e.txt", "rd /s /q D:\\photos", False), ("f.exe", "rd /s /q", False), ("g.bat", "rd/s/q D:\\photos", True), ("h.cmd", "@rd /s /q D:\\photos", True),
                                                ("i.bat", "if exist D:\\photos rd /s /q D:\\photos", True), ("j.bat", "for %%f in (*.jpg) do del %%f", True), ("k.bat", "cd D:\\photos & del *.jpg", True), ("l.bat", "rem del *.jpg\n:: del *.jpg\necho del *.jpg", False),
                                                ("m.ps1", "[IO.Directory]::Delete('D:\\photos', $true)", True), ("n.ps1", "(Get-Item x).Delete()", True), ("o.ps1", "# Remove-Item is not used\n$map.Remove('a')", False), ("p.js", "map.delete(key); fs.unlinkSync(f)", False),
                                                ("q.js", "fso.DeleteFile(name)", True), ("r.vbs", "' fso.DeleteFile x\nMsgBox 1", False))):
            path = self.folder / name
            path.write_text(text, "utf-16" if name == "b.ps1" else "utf-8")
            line = 'open "%s"' % str(path).replace("\\", "\\\\")
            with patch.object(launching, "runs", lambda ending: True):
                self.assertEqual(asks, bool(self.to_ask(f"start it {n}", line)), name)
            self.assertEqual(asks, str(path) not in began, name)
            if asks and not name.endswith((".bat", ".cmd")):      # on most computers that is opened in an editor
                with patch.object(launching, "runs", lambda ending: False):
                    self.assertEqual("", self.to_ask(f"open it {n}", line), name)

    def test_what_opens_a_script_here(self):
        self.assertTrue(launching.runs(".bat") and launching.runs(".CMD"))
        for ending, program, runs in ((".js", "C:\\Windows\\System32\\WScript.exe", True), (".js", "C:\\Programs\\Code.exe", False), (".ps1", "C:\\Windows\\System32\\notepad.exe", False),
                                      (".ps1", "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", True), (".vbs", "", True)):
            with patch.object(launching, "_opens", lambda e: program):
                self.assertEqual(runs, launching.runs(ending), (ending, program))


class TheirRules(AtWork):
    """agents.json: what the person has closed to agents."""

    def rules(self, text):
        self.h.rules = self.folder / "agents.json"
        self.h.rules.write_text(text, "utf-8")

    def test_it_is_read_anew_at_every_call(self):
        self.w.put("Save")
        self.assertIn("Save", self.call("save", 'click "Save"') + "Save")
        self.assertEqual(["Save"], self.w.hits)
        for entry in ('["app.exe"]', '"app.exe"', '["App"]', '["C:\\\\Programs\\\\App.exe"]'):
            self.rules('{"closed": %s}' % entry)
            self.h.seen = None
            self.assertIn("closed to agents", self.call("save", 'click "Save"'), entry)
            self.assertEqual(["Save"], self.w.hits)

    def test_a_page_with_their_passwords_is_not_shown(self):
        """A vault is a page of the browser as often as it is a program."""
        w = self.w
        w.open(5, "Password Manager - Google Chrome", process="chrome.exe")
        bar = w.put("Address and search bar", "edit", 5)
        for page, shown in (("chrome://password-manager/passwords", False), ("edge://wallet/passwords?source=x", False), ("about:logins", False), ("https://vault.bitwarden.com/#/vault", False), ("my.1password.com/vaults/all", False),
                            ("passwords.google.com", False), ("chrome-extension://nngceckbapebfimnlniiiahkandclblb/popup/index.html", False), ("https://keepersecurity.com/vault/", False), ("lastpass.com/vault/", False),
                            ("bitwarden.com/pricing", True), ("example.com/how-to-use-chrome://password-manager", True), ("github.com/keepassxreboot/keepassxc", True), ("chrome://settings", True)):
            w.st(bar).value = page
            for said in (self.h.look()[0]["text"], self.call("read it", "look")):
                self.assertEqual(shown, "In front: Password Manager" in said, page)
                self.assertEqual(not shown, "a page with the user's passwords" in said, page)

    def test_nor_what_has_changed_in_it(self):
        w = self.w
        w.open(5, "Password Manager - Google Chrome", process="chrome.exe")
        bar, w.wheel = w.put("Address and search bar", "edit", 5), lambda *a, **k: w.put("anna@example.com", "text", 5)
        for page, shown in (("chrome://settings", True), ("chrome://password-manager/passwords", False)):
            w.st(bar).value = page
            self.h.look()
            self.assertEqual(shown, "anna@example.com" in self.call("scroll", "scroll down", "done"), page)

    def bank(self, title="My bank - Balance 48,210", process="bank.exe"):
        """A program they have closed, open behind the one in front."""
        self.w.open(8, title, "Transfer", process=process)
        self.w.fg = 1
        self.launcher.find_window = lambda n, ws: next((x for x in ws if n.casefold() in x.title.casefold()), None)

    def test_a_closed_program_is_neither_brought_up_nor_asked_nor_named(self):
        self.bank()
        self.launcher.launch = Mock(return_value=True)
        for lines in (('switch "My bank"',), ('open "My bank"',), ('open "bank.exe"',), ('open "C:\\Programs\\Bank.exe"',)):
            said = self.call("look at it", *lines)
            self.assertIn("closed to agents", said, lines)
            self.assertNotIn("48,210", said, lines)
            self.assertEqual(1, self.w.fg, lines)
        self.launcher.launch.assert_not_called()
        self.w.fg = 8                                  # it is in front already
        for line in ('expect "Balance 5"', 'expect "Balance 1"', 'expect window "zzz"', 'expect gone "x"', "wait 0.1", "look", "see", "done", "key esc"):
            self.h.seen = None
            said = self.call("look at it", line)
            self.assertIn("closed to agents", said, line)
            self.assertNotIn("48,210", said, line)
        self.assertNotIn("48,210", "".join(p.read_text("utf-8") for p in self.folder.glob("*.txt")))

    def test_nor_when_it_comes_up_in_the_middle(self):
        w = self.w
        for lines in (('click "Go"', 'expect gone "Go"'), ('click "Go"', 'expect "Balance 5"'), ('click "Go"', 'type "x"'), ('click "Go"', "done")):
            w.names.pop(8, None)
            w.open(1, "App", "Go", process="app.exe")
            w.does["Go"] = lambda: w.open(8, "KeyVault - Balance 48,210", "Transfer", process="bank.exe")
            self.h.seen = None
            said = self.call("go on", *lines)
            self.assertNotIn("48,210", said, lines)
            self.assertIn("closed to agents", said, lines)
        kept = "".join(p.read_text("utf-8") for p in self.folder.rglob("*.txt"))
        self.assertIn("waited for", kept)
        self.assertNotIn("48,210", kept)

    def test_an_app_from_the_store_is_closed_by_its_own_name(self):
        """All of them are in windows of one and the same program."""
        self.h.closed = {"whatsapp.exe"}
        self.bank("WhatsApp - Mum", "ApplicationFrameHost.exe")
        self.w.procs[99] = "WhatsApp.exe"
        self.h.P.user32.FindWindowExW = lambda hwnd, *a: 99 if hwnd == 8 else 0
        self.w.put("Save")
        for said in (self.h._windows(), self.h.look()[0]["text"], self.h.look(picture="screen")[0]["text"], self.call("look", 'switch "WhatsApp"', "done")):
            self.assertNotIn("Mum", said)
        self.assertIn("whatsapp.exe, closed to agents", self.h._windows())
        self.assertIn("whatsapp.exe", self.h.look(picture="screen")[0]["text"])

    def test_with_no_window_in_front_there_is_no_picture_of_the_whole_screen(self):
        self.bank()
        self.ex.cfg.vision = self.h.cfg.vision = "auto"
        seen = []
        self.h.agent._user_msg = lambda a, snap, b, note, before: seen.append(self.h.cfg.vision) or {"content": "x"}
        for hwnd in (1, 0):
            self.w.fg = hwnd
            self.ex.snap = SimpleNamespace(hwnd=hwnd, title="", process="", elements=[], screen_read=False)
            with patch.object(mcp, "thin", lambda s: False), patch.object(mcp, "shut", lambda s: False), patch.object(self.h, "_secret_page", lambda: False):
                self.h._screen("")
        self.assertEqual(["auto", "off"], seen)

    def test_the_programs_that_keep_passwords(self):
        for program in ("1Password.exe", "KeePassXC.exe", "KeeperPasswordManager.exe", "pwsafe.exe", "KeeWeb.exe"):
            self.assertIn("closed to agents", mcp.barred("click", program))

    def test_what_cannot_be_understood_closes_everything_and_says_so(self):
        self.w.put("Save")
        for text in ('{"closed": ["bank.exe",]}', '{"closed": ["bank.exe"', "", "[]", '{"closed": {"bank.exe": true}}', '{"closed": [7]}', '{"close": ["bank.exe"]}', '{"closed": [], "logbook": "maybe"}'):
            self.rules(text)
            for said in (self.call("save", 'click "Save"'), self.h.look()[0]["text"], self.h.look("App")[0]["text"]):
                self.assertIn(str(self.h.rules), said, text)
                self.assertNotIn("In front", said)
            self.assertEqual([], self.w.hits)

    def test_the_record_is_switched_off_there_in_any_way_people_write_it(self):
        self.w.put("Save")
        for text, on in (('{"logbook": false}', False), ('{"logbook": "false"}', False), ('{"logbook": true}', True), ("{}", True)):
            self.rules(text)
            self.h.look()
            self.assertEqual(on, self.h.book.on, text)

    def test_without_the_file_nothing_is_closed(self):
        self.h.rules, self.h.closed = self.folder / "none.json", {"app.exe"}
        self.w.put("Save")
        self.call("save", 'click "Save"')
        self.assertEqual(["Save"], self.w.hits)

    def test_the_app_never_writes_it(self):
        from dataclasses import fields
        from spacedive.config import Config
        self.assertFalse({"closed", "logbook"} & {f.name for f in fields(Config)})


class CalledOff(AtWork):
    """The call is cancelled, or the client is gone, before its first command."""

    def serve(self, *after, during=lambda: None):
        """What is answered to one call of `do`, when `after` comes while the hands are being made."""
        w, out, made = self.w, [], threading.Event()
        w.put("Send")

        def make():
            made.set()
            told.wait(5)
            during()
            return self.h
        told = threading.Event()

        def lines():
            yield json.dumps({"id": 1, "method": "tools/call", "params": {"name": "do", "arguments": {"request": "send it", "commands": 'click "Send"'}}})
            made.wait(5)
            yield from after
            told.set()
        self.h.close = lambda: None
        server = mcp.Server(lines(), lambda s: out.append(json.loads(s)), make, SimpleNamespace(on=lambda p: "", everything=lambda: ""))
        server.told = True
        server.serve()
        return out

    def test_cancelled_while_the_hands_are_being_made(self):
        self.assertEqual([], self.serve(json.dumps({"method": "notifications/cancelled", "params": {"requestId": 1}}), json.dumps({"id": 2, "method": "ping"}))[1:])
        self.assertEqual([], self.w.hits)

    def test_gone_while_the_hands_are_being_made(self):
        self.serve()
        self.assertEqual([], self.w.hits)

    def test_gone_while_other_calls_wait_for_their_turn(self):
        w, out = self.w, []
        w.put("One")
        w.put("Two")
        begun, gone = threading.Event(), threading.Event()
        w.does["One"] = lambda: (begun.set(), gone.wait(5))
        do = lambda n, name: json.dumps({"id": n, "method": "tools/call", "params": {"name": "do", "arguments": {"request": name, "commands": f'click "{name}"'}}})  # noqa: E731

        def lines():
            yield do(1, "One")
            yield do(2, "Two")
            begun.wait(5)
        self.h.close = lambda: None
        real = self.h.stop
        self.h.stop = lambda: (real(), gone.set())
        server = mcp.Server(lines(), out.append, lambda: self.h, SimpleNamespace(on=lambda p: "", everything=lambda: ""))
        server.told = True
        server.serve()
        self.assertEqual(["One"], w.hits)

    def test_a_stop_that_was_pressed_long_ago_or_for_something_else_is_no_answer_to_this(self):
        self.w.put("Save")
        self.h.request, self.h.halted = "an errand of this morning", True
        self.assertNotIn("STOPPED", self.call("save it", 'click "Save"'))
        self.assertEqual(["Save"], self.w.hits)
        self.h.request, self.h.halted = "save it again", True
        self.assertIn("STOPPED", self.call("save it again", 'click "Save"'))
        self.assertEqual(["Save"], self.w.hits)

    def test_an_error_of_our_own_says_how_far_it_came(self):
        self.w.put("One")
        self.w.does["One"] = lambda: self.w.put("done", "text")
        real = self.ex.run
        self.ex.run = lambda c, **k: real(c, **k) if c.name == "One" else 1 / 0
        with patch("sys.stderr", io.StringIO()):
            said = self.call("both", 'click "One"', 'click "Two"')
        self.assertIn("1 of 2", said)
        self.assertIn("ZeroDivisionError", said)
        self.assertIn('clicked "One"', next(self.folder.glob("*.txt")).read_text("utf-8"))


class InThePicture(AtWork):
    """A program that is closed to agents and lies over the window that is shown."""

    def test_the_window_is_drawn_by_itself_then(self):
        from spacedive import behind
        h, drawn = self.h, []
        self.ex.cfg.vision = "auto"
        self.w.snapshot, real = lambda hwnd=0, taskbar=True: real(hwnd), self.w.snapshot
        rects = {1: (0, 0, 800, 600), 3: (700, 500, 1200, 900), 4: (900, 0, 1200, 300)}
        h.P.window_rect = rects.get
        h.agent._user_msg = lambda a, snap, b, note, before: {"content": "In front", **({"images": ["COPY"], "image_mime": "image/png"} if self.ex.cfg.vision != "off" and not snap.screen_read else {})}
        with patch.object(behind, "picture", lambda hwnd, edge: drawn.append(hwnd) or {"b64": "DRAWN", "mime": "image/jpeg", "w": 1, "h": 1}), patch.object(self.ex.per, "_timed", lambda f, s: f(), create=True):
            for over, want in ((None, "COPY"), (3, "DRAWN"), (4, "COPY")):
                self.w.names.pop(3, None), self.w.names.pop(4, None)
                if over:
                    self.w.open(over, "My bank", process="bank.exe")
                    self.w.fg = 1
                h._above = lambda hwnd: [over] if over else []  # noqa: B023
                h.seen = None
                got = h.look(picture="window")
                self.assertEqual([want], [x["data"] for x in got if x["type"] == "image"], over)
        self.assertEqual([1], drawn)

    def test_and_when_it_does_not_draw_itself_there_is_no_picture(self):
        from spacedive import behind
        self.ex.cfg.vision = "auto"
        self.h.P.window_rect = lambda x: (0, 0, 800, 600)
        self.w.open(3, "My bank", process="bank.exe")
        self.w.fg = 1
        self.h._above = lambda hwnd: [3]
        with patch.object(behind, "picture", lambda *a: None), patch.object(self.ex.per, "_timed", lambda f, s: f(), create=True):
            got = self.h.look(picture="window")
        self.assertEqual(1, len(got))
        self.assertIn("bank.exe lies over this window and is closed to agents", got[0]["text"])


    def test_a_browser_with_their_passwords_beside_it_or_over_it(self):
        """A copy of the screen would show that page too."""
        from spacedive import behind
        h, w = self.h, self.w
        self.ex.cfg.vision = "auto"
        w.snapshot, real = lambda hwnd=0, taskbar=True: real(hwnd), w.snapshot
        h.P.window_rect = lambda x: (0, 0, 800, 600)
        h.agent._user_msg = lambda a, snap, b, note, before: {"content": "In front", **({"images": ["COPY"], "image_mime": "image/png"} if self.ex.cfg.vision != "off" and not snap.screen_read else {})}
        w.open(3, "Password Manager - Google Chrome", process="chrome.exe")
        bar = w.put("Address and search bar", "edit", 3)
        w.fg = 1
        h._above = lambda hwnd: [3]
        with patch.object(behind, "picture", lambda *a: {"b64": "DRAWN", "mime": "image/jpeg", "w": 1, "h": 1}), patch.object(self.ex.per, "_timed", lambda f, s: f(), create=True):
            for page, whole, part in (("news.example.com", ["COPY"], ["COPY"]), ("chrome://password-manager/passwords", [], ["DRAWN"])):
                w.st(bar).value = page
                for picture, want in (("screen", whole), ("window", part)):
                    h.seen = None
                    got = h.look(picture=picture)
                    self.assertEqual(want, [x["data"] for x in got if x["type"] == "image"], (page, picture))
                    if not want:
                        self.assertIn("a page with the user's passwords", got[0]["text"])
            # one that is minimised is not on the screen
            h.P.user32.IsIconic, h.seen, h._above, h._there = lambda x: x == 3, None, lambda hwnd: [], lambda: {1, 3}
            self.assertEqual(["COPY"], [x["data"] for x in h.look(picture="screen") if x["type"] == "image"])
            h.P.user32.IsIconic, h._above, h._there = lambda x: False, lambda hwnd: [3], lambda: set()
            self.ex.want_see = False           # (the agent's own part does this once the picture is taken)
            # no picture is asked for: nobody has to wait for the reading of other windows
            seen = []
            w.snapshot = lambda hwnd=0, taskbar=True: seen.append(hwnd) or real(hwnd)
            with patch.object(mcp, "thin", lambda s: False), patch.object(mcp, "shut", lambda s: False):
                h.look()
            self.assertNotIn(3, seen)


class Ordinary(AtWork):
    """What people have done for them all day long is not asked about."""

    def test_how_often_it_asks(self):
        w = self.w
        for name in ("Save", "OK", "Send", "发送", "Next", "关闭", "Open", "Cancel", "新建", "刷新", "查看订单", "购买记录", "Forgot password?", "复制"):
            w.put(name)
        w.put("Name", "edit")
        w.put("Search", "edit")
        w.put("Remember password", "checkbox", toggle=0)
        n = 0
        for request, line in (("save it", 'click "Save"'), ("go on", 'click "OK"'), ("send Anna the text", 'click "Send"'), ("给小李发过去", 'click "发送"'), ("go on", 'click "Next"'), ("关掉", 'click "关闭"'),
                              ("open it", 'click "Open"'), ("never mind", 'click "Cancel"'), ("新建一个", 'click "新建"'), ("刷新一下", 'click "刷新"'), ("看看我的订单", 'click "查看订单"'), ("看看购买记录", 'click "购买记录"'),
                              ("go to that page", 'click "Forgot password?"'), ("复制一下", 'click "复制"'), ("fill in my name", 'click edit "Name"'), ("fill in my name", 'type "Anna"'), ("look for it", 'click edit "Search"'),
                              ("save it", "key ctrl+s"), ("copy it", "key ctrl+c"), ("tick it", 'turn on "Remember password"')):
            self.h.seen = None
            self.call(request, line)
            n += bool(self.h.question)
            self.assertEqual("", self.h.question, line)
        self.assertEqual(0, n)

    def test_the_keys_of_a_calculator(self):
        """Clear there takes away a number."""
        for name in ("Clear", "Clear entry", "清除", "清除條目", "清除输入"):
            for program in ("CalculatorApp.exe", "ApplicationFrameHost.exe"):
                w = self.w
                w.open(6, "Calculator", "Equals", process=program)
                w.kb = w.put(name, "button", 6)
                w.names[6] = "计算器" if name[0] == "清" else "Calculator"
                w.does[name] = lambda: w.put("Display is 0", "button", 6)
                w.typed.clear(), w.log.clear()
                self.h.seen = None
                self.call("what is 12*3", f'click "{name}"', 'type "12*3="')
                self.assertEqual(("", [name], 1), (self.h.question, w.hits, len(w.typed)), (name, program))
        # and nothing else
        for name, title, program in (("Clear", "Notes", "notes.exe"), ("Clear all history", "Calculator", "CalculatorApp.exe"), ("Clear", "Calculator for loans - Google Chrome", "x.exe")):
            self.w.open(6, title, name, process=program)
            self.h.seen = None
            self.call("what is 12*3", f'click "{name}"')
            self.assertTrue(self.h.question, (name, title))


if __name__ == "__main__":
    unittest.main()
