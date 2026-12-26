"""What an agent did is written down for the person, and no secret with it."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import logbook, mcp  # noqa: E402
from spacedive.commands import parse  # noqa: E402
from spacedive.executor import Outcome  # noqa: E402
from spacedive.logbook import GONE, Logbook, clean, named  # noqa: E402

CARD = "4111 1111 1111 1111"


class Secrets(unittest.TestCase):
    def test_what_is_called_one_is_left_out(self):
        for text, value in (("登录那个网站，密码是 hunter2abc", "hunter2abc"), ("the password is Tr0ub4dor&3, then press Enter", "Tr0ub4dor&3"), ("password: letmein", "letmein"),
                            ("验证码 482913 填进去", "482913"), ("PIN 4821", "4821"), ("set the passcode to 220011", "220011"), ("api key = abcd-efgh-1", "abcd-efgh-1"),
                            ("口令：芝麻开门", "芝麻开门"), ('密码"a1b2c3d4"', "a1b2c3d4"), ("cvv 123, 有效期 12/29", "")):
            if value:
                self.assertNotIn(value, clean(text), text)
                self.assertIn(GONE, clean(text), text)
                self.assertIn(value, named(text), text)

    # How people really put it, and what is typed afterwards
    SAID = (
        ("The password is: hunter2abc", "hunter2abc"), ("我的密码是: hunter2abc", "hunter2abc"), ("密码是：hunter2abc", "hunter2abc"), ("The password is hunter2abc. Then open Reports", "hunter2abc"),
        ("Sign in, the password is hunter2abc.", "hunter2abc"), ("密码是hunter2abc然后点登录", "hunter2abc"), ("password: Ab,cd;12xy", "Ab,cd;12xy"), ("password is my-dog-rex9", "my-dog-rex9"),
        ("密码改成 Hunter2abc", "Hunter2abc"), ("密码就是 hunterabc", "hunterabc"), ("new password should be Hunter2abc", "Hunter2abc"), ("482913 is your one-time code", "482913"), ("482913 是您的验证码", "482913"),
        ("登录公司系统，账号 anna，密码是：hunter2abc", "hunter2abc"), ("Is the password hunter2abc!?", "hunter2abc!"), ("密码应该是 hunter2abc！", "hunter2abc"), ("用户名 anna 密码 hunterabc", "hunterabc"),
        ("G-482913 is your Google verification code", "482913"), ("the code is 482913", "482913"), ("短信码 482913", "482913"), ("密码填 hunter2abc", "hunter2abc"), ('the password is "two words 9"', "two words 9"),
        ("cvv 123", "123"), ("安全码：123", "123"), ("PIN is 4821.", "4821"), ("password = hunter2abc; user = anna", "hunter2abc"), ("把口令换成「芝麻开门」", "芝麻开门"), ("设置新密码为Hunter2abc，确认一次", "Hunter2abc"),
        ("hunter2abc is the password", "hunter2abc"), ("账号密码：anna/hunter2abc", "hunter2abc"), ("wifi password -> hunter2abc", "hunter2abc"), ("我的银行卡密码是 482913", "482913"), ("Passwort egal, password:hunter2abc", "hunter2abc"),
        # what readers of this file came up with
        ("The password is: hunter2abc", "hunter2abc"), ("我的密码是: hunter2abc", "hunter2abc"), ("登录，密码是：hunter2abc", "hunter2abc"), ("Sign in, the password is hunter2abc. Then open Reports", "hunter2abc"),
        ("密码是hunter2abc然后点登录", "hunter2abc"), ("password: Ab,cd;12xy", "Ab,cd;12xy"), ("password is my-dog-rex9", "my-dog-rex9"), ("密码改成 Hunter2abc", "Hunter2abc"), ("密码就是 hunterabc", "hunterabc"),
        ("new password should be Hunter2abc", "Hunter2abc"), ("482913 is your one-time code", "482913"), ("482913 是您的验证码", "482913"), ("Log in as anna with hunter2abc as the password", "hunter2abc"),
        ("Log in with anna / hunter2abc", "hunter2abc"), ("Use hunter2abc for the password", "hunter2abc"), ("Sign in with username anna and password hunter2abc", "hunter2abc"),
        ("Sign in with username anna and password correcthorse", "correcthorse"), ("the password's hunter2abc", "hunter2abc"), ("the password’s hunter2abc", "hunter2abc"), ("password = hunter2abc", "hunter2abc"),
        ("My password here is hunter2abc", "hunter2abc"), ("password for the ERP is hunter2abc", "hunter2abc"), ("the password for my work account is Sunflower", "Sunflower"),
        ("The password to the portal: hunter2abc", "hunter2abc"), ("The password is correct horse battery staple", "correct horse battery staple"), ("Password (case sensitive): hunter2abc", "hunter2abc"), ("PIN 4821", "4821"),
        ("my pin is 4821", "4821"), ("the code I got is 482913", "482913"), ("code 482 913", "482 913"), ("type the 6 digit code 482913", "482913"), ("OTP: 482-913", "482-913"),
        ("Enter 482913 when it asks for the code", "482913"), ("The WiFi password is Tulip!2024", "Tulip!2024"), ("login anna, pw hunter2abc", "hunter2abc"), ("pass: hunter2abc", "hunter2abc"), ("passwd hunter2abc", "hunter2abc"),
        ("credentials: anna:hunter2abc", "hunter2abc"), ("user anna pass hunter2abc", "hunter2abc"), ("change the password to Summer2027!", "Summer2027!"), ("set my new password as Summer2027!", "Summer2027!"),
        ("password should be changed to Summer2027!", "Summer2027!"), ("The password is\nhunter2abc", "hunter2abc"), ("password:\nhunter2abc", "hunter2abc"), ("Password – hunter2abc", "hunter2abc"),
        ("Password — hunter2abc", "hunter2abc"), ("password `hunter2abc`", "hunter2abc"), ("password is `hunter2abc`", "hunter2abc"), ("password is **hunter2abc**", "hunter2abc"), ("password is <hunter2abc>", "hunter2abc"),
        ("CVV is 123", "123"), ("the security code on the back is 123", "123"), ("cvv 123, exp 09/28", "123"), ("my SSN is 536-90-4399", "536-90-4399"), ("密码用 hunter2abc", "hunter2abc"), ("用hunter2abc当密码登录", "hunter2abc"),
        ("用 hunter2abc 登录，这是密码", "hunter2abc"), ("账号anna，密码hunter2abc", "hunter2abc"), ("账号 anna 密码 hunterabc", "hunterabc"), ("账号anna密码hunterabc", "hunterabc"), ("密码：我爱北京1949", "我爱北京1949"), ("密码是我爱北京", "我爱北京"),
        ("密碼是hunter2abc", "hunter2abc"), ("密碼：hunter2abc", "hunter2abc"), ("驗證碼 482913", "482913"), ("帮我登录erp，账号anna，密码的话是hunter2abc", "hunter2abc"), ("密码呢是hunter2abc", "hunter2abc"), ("登录密码为hunter2abc", "hunter2abc"),
        ("密码填hunter2abc", "hunter2abc"), ("密码写 hunterabc", "hunterabc"), ("密码是 hunter2abc 哦", "hunter2abc"), ("密码（区分大小写）：hunter2abc", "hunter2abc"), ("密码是「hunter2abc」", "hunter2abc"), ("密码是『hunter2abc』", "hunter2abc"),
        ("密码是《hunter2abc》", "hunter2abc"), ("验证码收到了，482913", "482913"), ("验证码 是 482 913", "482 913"), ("短信里的数字是482913", "482913"), ("动态密码482913", "482913"), ("取款密码 123456", "123456"), ("支付密码六个8", "888888"),
        ("支付密码是六个八，888888", "888888"), ("密码是我生日19900101", "19900101"), ("密码是我的生日 19900101", "19900101"), ("密码 = hunter2abc", "hunter2abc"), ("密码是不变的 hunter2abc", "hunter2abc"), ("密码没变，还是hunter2abc", "hunter2abc"),
        ("密码还是老的那个hunter2abc", "hunter2abc"), ("密码是对的 hunter2abc", "hunter2abc"), ("wifi密码：88888888", "88888888"), ("暗号 hunter2abc", "hunter2abc"), ("把密码改为Summer2027", "Summer2027"), ("把密码重置成Summer2027", "Summer2027"),
        ("把密码换成Summer", "Summer"), ("新密码Summer2027!", "Summer2027!"), ("密码是no1boss99", "no1boss99"), ("password is no1boss99", "no1boss99"), ("password is the1boss99", "the1boss99"), ("password is my_dog_rex", "my_dog_rex"),
        ("password is in2deep99", "in2deep99"), ("password is to.be.99", "to.be.99"), ("My login is anna and the password is Blue!Moon", "Blue!Moon"), ("Unlock the vault using passphrase tr4il-m1x", "tr4il-m1x"),
        ("unlock it, password blueberry", "blueberry"), ("Password=Xy9$kk", "Xy9$kk"), ("Here's the password you need: q7w8e9", "q7w8e9"), ("Anna's password? It's Winter2026", "Winter2026"),
        ("q7w8e9 is what you type when it wants a password", "q7w8e9"), ("They texted me 771204, that's the verification code", "771204"), ("the PIN for the door lock is 9081", "9081"), ("Enter my pin (9081)", "9081"),
        ("I changed it: the new passcode is 66 77 88", "66 77 88"), ("type q7w8e9 into Password", "q7w8e9"), ("user: anna\npassword: q7w8e9\nthen press Enter", "q7w8e9"), ("anna/q7w8e9 are the credentials", "q7w8e9"),
        ("API key: abcdefgh12345678", "abcdefgh12345678"), ("Use token tk_live_998877", "tk_live_998877"), ("Password is P@$$w0rd, don't write it down", "P@$$w0rd"), ("Security code: 0042", "0042"), ("cvc 0042", "0042"),
        ("OTP 5521 90", "5521 90"), ("我把密码改了，现在是 q7w8e9", "q7w8e9"), ("密码我发你：q7w8e9", "q7w8e9"), ("登录密码跟用户名一样都是 anna2026", "anna2026"), ("帮我填 q7w8e9，那是密码", "q7w8e9"), ("验证码刚到，是 5521 90", "5521 90"), ("手机收到的码是 552190", "552190"),
        ("解锁口令 q7w8e9", "q7w8e9"), ("新的支付密码设成 908172", "908172"), ("U盾密码九零八一七二，也就是908172", "908172"), ("用户名 anna，密码 Sunshine", "Sunshine"), ("密码是sunshine", "sunshine"), ("wifi 密码 sunshine88", "sunshine88"),
        ("金鑰是 q7w8e9", "q7w8e9"), ("動態密碼 552190", "552190"), ("Login: anna. Password: sunshine.", "sunshine"), ("The admin password was sunshine until May", "sunshine"), ("password -> sunshine", "sunshine"),
        ("Reset the password to sunshine and log in", "sunshine"), ("I set the password to sunshine", "sunshine"), ("Try sunshine as the password", "sunshine"), ("The code from the app is 5521 90", "5521 90"),
        ("Your 6-digit code: 552190", "552190"), ("2FA 552190", "552190"), ("one time password 552190", "552190"), ("the last 3 digits on the back are 731, that is the security code", "731"),
        *((f"{name}4111{gap}1111{gap}1111{gap}1111{after}", f"4111{typed}1111{typed}1111{typed}1111") for name in ("card number: ", "卡号是 ", "卡号：", "card number ", "Card no. ", "用这张卡 ") for after in ("", "，有效期 12/29", " and then Pay.")
          for gap in (" ", "-", "") for typed in (" ", "-", "")),
        *((f"{name}6222{gap}0212{gap}3456{gap}7890", f"6222{typed}0212{typed}3456{typed}7890") for name in ("card number: ", "卡号是 ", "卡号：", "card number ", "") for gap in (" ", "-", "") for typed in (" ", "-", "")),        # (its last digit is wrong)
    )

    def test_however_it_is_said_it_is_neither_in_the_request_nor_in_the_step(self):
        for request, value in self.SAID:
            with tempfile.TemporaryDirectory() as d:
                book = Logbook(Path(d), zh=False)
                book.begin(request, True)
                book.step(parse(f'type "{value}"'), "ok", "Sign in", "erp.exe")
                book.step(parse(f'type "{value}\\n"'), "ok", "Sign in", "erp.exe")
                text = next(Path(d).glob("*.txt")).read_text("utf-8").split("\n\n", 1)[1]
            self.assertNotIn(value, text, request)
            self.assertNotIn(value, clean(request), request)
            digits = "".join(c for c in value if c.isdigit())
            if len(digits) > 12:                       # of a card nothing stays but the last four, at most
                self.assertNotRegex(text, r"\d{4}[ -]?\d{4}|4111|6222|0212", request)

    def test_the_number_of_a_card_in_whatever_groups(self):
        for number in ("4111 1111 1111 1111", "4111  1111  1111  1111", "41 11 11 11 11 11 11 11", "4111 111111 11111", "411111 1111111111", "4111.1111.1111.1111", "4111/1111/1111/1111", "4111 1111 1111 1112", "4111\u00a01111\u00a01111\u00a01111",
                       "４１１１１１１１１１１１１１１１", "4111 - 1111 - 1111 - 1111", "4111\t1111\t1111\t1111", "4111\n1111\n1111\n1111", "4111, 1111, 1111, 1111", "4111–1111–1111–1111", "4111_1111_1111_1111", "3782 822463 10005", "378282246310005",
                       "3782 822463 10004", "6222 0212 3456 7890 123", "6222021234567890123", "6222 0212 3456 7890124", "4111111111111111.", "41111 11111 11111 1", "4111 1111 1111 11 11"):
            for before in ("Pay with ", "card number: ", "卡号是", "我的卡 ", "my card is ", "信用卡 ", "card "):
                self.assertLess(sum(c.isdigit() for c in clean(before + number + " ok")), 5, before + number)

    def test_a_note_on_how_a_program_behaves_is_kept(self):
        for text in ("The password box is the second one, Tab gets there from User name", "Error code 1045 comes up when the sheet is protected: click OK and go on", "Exit code 3221225477 means it has crashed: start it again",
                     "PIN is asked for after 5 minutes: leave it to the user", "The token field shows after Advanced is clicked", "密码框在第2页，先点下一步", "提示代码 10061 时重连一次", "提示错误码 40013 时等一分钟再点", "报错码1045 就点确定",
                     "The list of card numbers starts in row 5", "Password is asked twice; Tab goes to the second box", "Secret mode is Ctrl+Shift+N", "API key is under Settings, Developer", "The security code is on the second page", "口令红包要点两次",
                     "Set the zoom to 100% with ctrl+0; the code window is F7", "The login code comes by text message, the box is called Code", "Product code 88213 is in column C", "The postcode 238801 goes into the second box", "邮政编码 100080 填在第二个框",
                     "条形码 6901234567892 扫完要按回车", "Invoice 2026-12-25-000123456789 is the pattern of the names", "The export folder is D:/Exports2026/Q4-Report_Final_Version2", "Order no. 4500012345678901 is in the title", "密码是必填的，空着不能保存"):
            self.assertEqual(text, clean(text, loose=False))

    def test_a_word_typed_in_an_errand_with_a_password_is_left_out(self):
        """How it is meant cannot always be told: "支付密码六个8"."""
        with tempfile.TemporaryDirectory() as d:
            book = Logbook(Path(d), zh=False)
            book.begin("付一下，支付密码六个8", True)
            for text in ("888888", "anna\\tq7w8e9\\n", "Dear Anna, see you in room 4021"):
                book.step(parse(f'type "{text}"'), "ok", "Pay", "shop.exe")
            book.begin("write down 888888", True)
            book.step(parse('type "888888"'), "ok", "Untitled", "notepad.exe")
            text = next(Path(d).glob("*.txt")).read_text("utf-8")
        self.assertNotIn("q7w8e9", text)
        self.assertIn("Dear Anna", text)
        self.assertEqual(2, text.count("888888"))

    def test_a_long_text_takes_no_time(self):
        for text in ("a-" * 60000, "-" * 60000, "1 " * 50000, "密码是" * 30000, "482913 is " * 15000, "password " + " " * 20000 + "x", "password is " * 9000, "password " * 12000, "log in with " * 9000, "a1" * 60000, "card 4111 1111 " * 9000,
                     "A1b" * 40000, "用" * 50000, "密码" + "，" * 50000, "use abcd " * 12000, "4111." * 20000):
            began = time.monotonic()
            clean(text, named(text))
            self.assertLess(time.monotonic() - began, 2, text[:20])

    def test_a_card_in_four_boxes(self):
        with tempfile.TemporaryDirectory() as d:
            book = Logbook(Path(d), zh=False)
            book.begin("pay with card number 6222 0212 3456 7890", True)
            for part in ("6222", "0212", "3456", "7890"):
                book.step(parse(f'type "{part}"'), "ok", "Pay", "shop.exe")
            text = next(Path(d).glob("*.txt")).read_text("utf-8")
        self.assertNotRegex(text, "6222|0212|3456|7890")

    def test_what_looks_like_one_is_left_out(self):
        for value in ("s" + "k-ant-" + "x1Y2" * 6, "gh" + "p_" + "a1B2" * 9, "AK" + "IA" + "Q7Z8" * 4, CARD, "4111111111111111",
                      "11010519491231002X", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.dozjgNryP4J3jVmNHl0w5N", "d41d8cd98f00b204e9800998ecf8427e"):
            self.assertEqual(f"a {GONE} b", clean(f"a {value} b"), value)

    def test_everyday_words_stay(self):
        for text in ("忘记密码怎么办", "the password is required", "密码是什么", "tokens: a chapter about language models", "把 token.py 打开", r"saveas D:\work\2026\Report_Final_Version_12.docx",
                     "电话 13800138000", "2026-12-25 21:14:02", "姓名 / 年龄 / 小王 / 31", "合计 1234567.89", "pass the salt to Anna", "2024 2025 2026 2027", "100 200 300 400 500 600", "forgot my password",
                     "邮政编码 200000", "打开 token 那一章", "What is the password?", "error code 0x80070005", "页码 1024", "the code is in main.py", "密码 / 确认密码", "显示密码", "订单号 20261225001", "条码 6901234"):
            self.assertEqual(text, clean(text))


class Written(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "book"

    def tearDown(self):
        self.dir.cleanup()

    def text(self) -> str:
        return "\n".join(p.read_text("utf-8") for p in sorted(self.path.glob("*.txt")))

    def test_an_errand_from_beginning_to_end(self):
        for zh, words in ((False, ("Asked for, as Claude Code passed it on: 记一下", "Done: 2 steps", 'in "Untitled" (notepad.exe)', "on this computer only")),
                          (True, ("要办的事（Claude Code 转述）：记一下", "办完了：2 步", '在 "Untitled" (notepad.exe)', "只在这台电脑上"))):
            path = self.path / str(zh)
            book = Logbook(path, zh=zh)
            book.who = "Claude Code"
            book.begin("记一下", True)
            book.step(parse('open "notepad"'), "ok", "Untitled", "notepad.exe")
            book.step(parse('type "牛奶\\n鸡蛋"'), "ok", "*Untitled", "notepad.exe")
            book.end("done", 2, 2, 1.25)
            text = next(path.glob("*.txt")).read_text("utf-8")
            for w in (*words, *(("打开「notepad」", "输入「牛奶 / 鸡蛋」") if zh else ('opened "notepad"', 'typed "牛奶 / 鸡蛋"'))):
                self.assertIn(w, text)

    def test_a_secret_is_nowhere_in_it(self):
        book = Logbook(self.path, zh=False)
        book.begin("sign in for me, the password is hunter2abc", True)
        book.step(parse('type "anna"'), "ok", "Sign in", "app.exe")
        book.step(parse('type "hunter2abc"'), "ok", "Sign in", "app.exe")                       # a box that does not say that it is for one
        book.step(parse('type "other-Secret"'), "ok", "Sign in", "app.exe", hidden=True)        # one that does
        book.step(parse('type "third-Secret"'), "failed", "Sign in", "app.exe", note="not in front")
        book.step(parse(f'type "{CARD}"'), "ok", "Pay", "app.exe")
        book.step(parse('click "hunter2abc" #4'), "ok", "hunter2abc - Pay", "app.exe")
        book.end("ask", 5, 6, 1.0, "把 hunter2abc 填进去")
        text = self.text()
        for secret in ("hunter2abc", "other-Secret", "third-Secret", CARD):
            self.assertNotIn(secret, text)
        self.assertIn('typed "anna"', text)
        self.assertIn("typed (not written down)", text)
        self.assertNotIn("#4", text)
        book.begin("something else", True)         # what was a secret there is a word like any other now
        book.step(parse('type "hunter2abc"'), "ok", "x", "app.exe")
        self.assertIn("hunter2abc", self.text())

    def test_a_password_that_comes_with_a_later_call_is_one_from_then_on(self):
        for later, yes in (("sign in to the ERP, the password is hunter2abc", ""), ("sign in to the ERP", "使用密码 hunter2abc 登录")):
            book = Logbook(self.path, zh=False)
            book.begin("sign in to the ERP", True)
            book.begin(later, False, yes)
            book.step(parse('type "hunter2abc"'), "ok", "Sign in", "erp.exe")
            self.assertNotIn("hunter2abc", self.text())

    def test_half_an_emoji_stops_nothing(self):
        """A chat program cuts a title in the middle of one, and Windows passes that on."""
        book = Logbook(self.path, zh=False)
        book.read("chat \ud83d", "wechat.exe")
        book.begin("write \ud83d", True)
        book.step(parse('type "a"'), "ok", "chat \ud83d", "wechat.exe")
        self.assertIn('typed "a"', self.text())
        self.assertEqual("", book.trouble)

    def test_the_head_promises_no_more_than_is_true(self):
        for zh, word in ((False, "guess"), (True, "猜")):
            self.assertIn(word, logbook._SAYS["head"][zh])

    def test_two_sessions_write_at_once(self):
        def write(n):
            book = Logbook(self.path, zh=False)
            for i in range(60):
                book._write(f"line {n}-{i} end")
        both = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for t in both:
            t.start()
        for t in both:
            t.join()
        self.assertEqual({f"line {n}-{i} end" for n in range(4) for i in range(60)}, {x.split("  ", 1)[1] for x in self.text().splitlines() if "line " in x})

    def test_long_text_is_cut_and_counted(self):
        book = Logbook(self.path, zh=False)
        book.begin("write", True)
        book.step(parse(f'type "{"word " * 300}"'), "ok", "x", "app.exe")
        self.assertIn("(1499 characters in all)", self.text())
        self.assertLess(len(self.text()), 1000)

    def test_every_step_reads_like_something_that_was_done(self):
        for line, en, zh in (('click "Save" #12', 'clicked "Save"', "点击「Save」"), ("click #3", 'clicked "Send"', "点击「Send」"), ('turn off "Wi-Fi" #2', 'turned off "Wi-Fi"', "关掉开关「Wi-Fi」"),
                             ('saveas "D:\\\\work\\\\a.txt"', "saved as D:\\work\\a.txt", "另存为 D:\\work\\a.txt"), ("key ctrl+s", "pressed ctrl+s", "按 ctrl+s"),
                             ('replace "old" "new"', 'replaced "old" with "new"', "把「old」改成「new」"), ('replace "old" ""', 'deleted the words "old"', "删掉文字「old」"),
                             ('drag "a" #1 "b" #2', 'dragged "a" onto "b"', "把「a」拖到「b」"), ("scroll down 3", "scrolled down", "滚动（down）"), ("tap 10 20", "clicked at a point", "在图上点了一下")):
            c = parse(line)
            for is_zh, want in ((False, en), (True, zh)):
                self.assertIn(want, Logbook(self.path, zh=is_zh)._told(c, "Send" if line == "click #3" else c.name, False), line)

    def test_only_read_and_read_again(self):
        book = Logbook(self.path, zh=False)
        for _ in range(3):
            book.read("Mail", "mail.exe")
        book.read("Mail", "mail.exe", picture=True)
        self.assertEqual(2, self.text().count("Read, and nothing else"))

    def test_switched_off_there_is_none_and_a_folder_that_cannot_be_written_stops_nothing(self):
        Logbook(self.path, on=False).begin("x", True)
        self.assertFalse(self.path.exists())
        self.path.write_text("a file where the folder should be")
        book = Logbook(self.path, zh=False)
        book.begin("x", True)
        self.assertTrue(book.trouble)

    def test_the_language_of_windows(self):
        self.assertIsInstance(logbook.chinese(), bool)
        self.assertTrue(all(len(v) == 2 for v in logbook._SAYS.values()))


class Called(unittest.TestCase):
    """`Hands.do` on a screen that is not there: every way a call can end is written down."""

    def run_it(self, outs, commands, theirs=True, question=""):
        with tempfile.TemporaryDirectory() as d:
            h = mcp.Hands.__new__(mcp.Hands)
            snap = SimpleNamespace(hwnd=7, title="Untitled", process="notepad.exe", by_id=lambda n: None)
            outs = iter(outs)

            def run(c, upcoming=()):
                out = next(outs)
                if question and not out.ok:
                    h.question, h.theirs = question, theirs
                return out
            flag = SimpleNamespace(clear=lambda: None)
            h.ex = SimpleNamespace(windows=lambda: [], launcher=SimpleNamespace(is_url=lambda t: False, find_window=lambda n, ws: None, canonical=str.lower, HINTS={}), control=SimpleNamespace(stop=flag), snap=snap, dirty=False, settled=True, hidden=False, half=None, part="", _in_box=False, filled="", alters=lambda c: c.op != "scroll", words="", talk=[], yeses=[], begin=lambda **k: None, new_batch=lambda: None,
                                   grace=lambda: None, may_finish=lambda: "", run=run, _front_window=lambda: 7, changes_since=lambda b: SimpleNamespace(lines=lambda: []), look=lambda: None, _here=lambda: None)
            h.P = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 1), window_class=lambda w: "Notepad", window_title=lambda w: "Untitled", process_name=lambda p: "notepad.exe", window_pid=lambda w: 1)
            h.agent = SimpleNamespace(_report=lambda n, c, out: "that did not work")
            h.desk = h.hand = SimpleNamespace(take=lambda: True, leave=lambda: None)
            h.book = Logbook(Path(d), zh=False)
            h.request = h.question = h.agreed = h.tripped = h.about = ""
            h.seen, h.met, h.at = snap, set(), 0.0
            h.halted = h.taken = h.busy = h.behind = h.hidden = False
            h.theirs, h.spent = True, None
            h._there, h._moved, h._screen = set, lambda: False, lambda note, before=None: mcp._text(note)
            got = h.do("write it down", commands)
            return got[0]["text"], next(Path(d).glob("*.txt")).read_text("utf-8")

    def test_done(self):
        said, book = self.run_it([Outcome("ok")] * 3, 'open "notepad"\nexpect "x"\ntype "hello"\ndone')
        self.assertIn("Done", said)
        self.assertIn("Done: 2 steps", book)
        self.assertNotIn("expect", book)

    def test_not_done(self):
        said, book = self.run_it([Outcome("ok"), Outcome("missing", "no such thing")], 'open "notepad"\nclick "Save"\ndone')
        self.assertIn('clicked "Save"   did not work: no such thing', book)
        self.assertIn("Not finished. 1 of 2 steps", book)

    def test_asked(self):
        said, book = self.run_it([Outcome("ok"), Outcome("refused")], 'open "notepad"\nclick "Delete"\ndone', question="删除「a」")
        self.assertIn("NEEDS THE USER", said)
        self.assertIn("Held back until you say yes in the chat: 删除「a」. 1 of 2", book)
        said, book = self.run_it([Outcome("ok"), Outcome("refused")], 'open "notepad"\nclick "Delete"\ndone', question="删除「a」", theirs=False)
        self.assertIn("CHECK", said)
        self.assertIn("compared it with what you asked for: 删除「a」", book)

    def test_stopped(self):
        said, book = self.run_it([Outcome("ok"), Outcome("stopped")], 'open "notepad"\ntype "x"\ndone')
        self.assertIn("STOPPED", said)
        self.assertIn("Stopped by you", book)
        self.assertIn("(not written down)   (cut short)", book)

    def test_not_yet_said_to_be_done(self):
        self.assertIn("2 steps were done so far", self.run_it([Outcome("ok")] * 2, 'open "notepad"\ntype "x"')[1])


if __name__ == "__main__":
    unittest.main()
