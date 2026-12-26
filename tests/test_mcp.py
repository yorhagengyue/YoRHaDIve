"""spacedive.mcp without a desktop: what the caller is told, what is not touched, whose yes is needed, and the protocol."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive import limits, mcp  # noqa: E402
from spacedive.commands import parse  # noqa: E402
from spacedive.logbook import Typed  # noqa: E402
from spacedive.notes import LONGEST, Notes  # noqa: E402
from spacedive.turns import ERRAND, HAND, Turn  # noqa: E402


class Manual(unittest.TestCase):
    def setUp(self):
        self.text = mcp.manual()

    def test_every_command_it_names_can_be_read(self):
        lines = self.text.split("# Commands\n")[1].split("\n# ")[0].splitlines()
        ops = {x.split()[0] for x in lines if x and not x.startswith(" ")}
        self.assertLessEqual({"click", "type", "open", "saveas", "expect", "look", "done"}, ops)
        self.assertFalse(ops & mcp.NOT_HERE)

    def test_nothing_about_being_spoken_to_or_about_pages(self):
        for word in ("recogniser", "heard", "`say`", "`fail`", "microphone", "Codex", "set KEY", "ctrl+t", "{"):
            self.assertNotIn(word, self.text)

    def test_examples_are_plans_that_would_run(self):
        found = re.findall(r"^(?:commands:|Task: [^\n]*)\n(.*?\ndone)$", self.text.split("# Examples\n")[1], re.S | re.M)
        self.assertGreaterEqual(len(found), 6)
        for part in found:
            plan, wrong = mcp.read(part)
            self.assertEqual("", wrong, part)
            self.assertEqual("done", plan[-1].op)
            self.assertEqual(len(part.splitlines()), len(plan))

    def test_it_speaks_of_itself_by_name(self):
        self.assertNotIn("The app ", self.text)          # which of all the programs would that be?


class Plans(unittest.TestCase):
    def test_all_of_it_is_read_before_anything_is_run(self):
        self.assertIn("Line 2", mcp.read('open "notepad"\nfrobnicate\ndone')[1])
        self.assertIn("in the chat", mcp.read('say "fertig"')[1])
        self.assertIn("no command", mcp.read(" \n")[1])

    def test_a_new_document_of_office_is_a_step_of_its_own(self):
        plan, wrong = mcp.read('new "Excel"\ntype "1"\ndone')
        self.assertEqual(("", ["new", "type", "done"], "Excel"), (wrong, [c.op for c in plan], plan[0].text))
        self.assertTrue(mcp.read('new "notepad"')[1])
        self.assertIn('\nnew "excel" ', mcp.manual())

    def test_text_over_several_lines_is_one_command(self):
        plan, wrong = mcp.read('type "a\nb"\nkey ctrl+s\ndone\ntype "never"')
        self.assertEqual(("", ["type", "key", "done"], "a\nb"), (wrong, [c.op for c in plan], plan[0].text))


    def test_a_line_with_several_commands_is_not_read_as_the_first_of_them(self):
        for line in ('open "notepad" / type "hello" / done', 'click "A"; click "B"', "key ctrl+s then done", 'type "a" && key enter'):
            plan, wrong = mcp.read(line)
            self.assertEqual([], plan, line)
            self.assertIn("more than one command", wrong)
        for line in ('type "a / done; click b"', "open D:/notes/done.txt", 'expect "x" 20', 'type "salt; then type more"'):
            self.assertEqual("", mcp.read(line)[1], line)

    def test_what_is_wrong_with_a_line_and_how_it_is_written(self):
        self.assertIn('click "…"', mcp.read("click Save")[1])
        self.assertIn("`manual` explains them", mcp.read("press enter")[1])
        self.assertEqual(2, len(mcp.read('# write it down\nopen "notepad"\n\n# that is all\ndone')[0]))
        for verb in mcp._VERBS:                          # what it lists there exists
            self.assertTrue(any(mcp.read(f"{verb}{rest}")[0] for rest in ("", ' "a"', ' "excel"', ' "a" "b"', " enter", " up 3", " on \"a\"", " 5", " 5 5", " 5 5 9 9")), verb)


class Package(unittest.TestCase):
    """What a stranger installs with one line: the plugin, the bundle it names, and the skill."""
    ROOT = Path(__file__).resolve().parents[1]

    def setUp(self):
        self.plugin = json.loads((self.ROOT / "plugin/.claude-plugin/plugin.json").read_text("utf-8"))

    def test_one_version_everywhere(self):
        from spacedive.config import VERSION
        self.assertIn(f'VERSION = "{VERSION}"', (self.ROOT / "installer/build.py").read_text("utf-8"))
        self.assertEqual(VERSION, self.plugin["version"])
        self.assertIn(f"/releases/download/v{VERSION}/", self.plugin["mcpServers"])      # the bundle of this very release

    def test_the_marketplace_names_the_plugin_and_the_bundle_is_the_one_that_is_built(self):
        market = json.loads((self.ROOT / ".claude-plugin/marketplace.json").read_text("utf-8"))
        self.assertEqual([(self.plugin["name"], "./plugin")], [(p["name"], p["source"]) for p in market["plugins"]])
        name = re.search(r'^NAME = "(.+)"', (self.ROOT / "installer/mcpb.py").read_text("utf-8"), re.M)[1]
        self.assertTrue(self.plugin["mcpServers"].endswith("/" + name))
        for guide in ("docs/mcp.md", "docs/mcp.zh.md"):
            text = (self.ROOT / guide).read_text("utf-8")
            self.assertIn(name, text)
            self.assertIn(f"claude plugin install {self.plugin['name']} --marketplace yorhagengyue/spacedive", text)

    def test_the_bundle_holds_every_library_that_its_modules_ask_for(self):
        """One of them asked for Qt inside a function: it was missed at the first look at a covered window, on the PC of whoever had installed it."""
        with patch.object(sys, "path", [str(self.ROOT / "installer"), *sys.path]):
            import mcpb
        self.assertEqual([], [(m, lib) for m, lib in mcpb.outside() if lib not in ("comtypes", "mss", "numpy", "PIL", "winrt")])

    def test_a_window_draws_itself_without_qt(self):
        """In a process of its own where Qt cannot be loaded, with a window that nobody sees."""
        code = ("import sys; sys.modules['PySide6'] = None\nimport ctypes\nfrom spacedive import behind\nassert behind.picture(0, 1600) is None\n"
                "make = ctypes.windll.user32.CreateWindowExW; make.restype = ctypes.c_void_p\n"
                "w = make(0x08000080, 'STATIC', 'something is written here', 0x80000000, -4000, -4000, 300, 200, None, None, None, None)\n"
                "ctypes.windll.user32.ShowWindow(ctypes.c_void_p(w), 4)\n"          # (off the screen, and it does not take the front)
                "import time\nfor _ in range(60):\n    ctypes.windll.user32.UpdateWindow(ctypes.c_void_p(w))\n    if got := behind.picture(w, 150): break\n    time.sleep(0.05)\n"
                "assert got and (got['w'], got['h'], got['win_w'], got['win_h']) == (150, 100, 300, 200) and len(got['b64']) > 500, got\n"
                "ctypes.windll.user32.DestroyWindow(ctypes.c_void_p(w))")
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=self.ROOT, capture_output=True, text=True, encoding="utf8", timeout=60)
        self.assertEqual("", done.stderr)

    def test_the_skill_can_be_found_and_its_commands_can_be_read(self):
        text = (self.ROOT / "plugin/skills/desktop/SKILL.md").read_text("utf-8")
        head, body = text.split("---\n", 2)[1:]
        described = re.search(r"^description: (.+)$", head, re.M)[1]
        self.assertLess(len(described), 1024)              # (what the standard for skills allows)
        self.assertIn("name: desktop", head)
        for file in ("SKILL.md", "SKILL.zh.md"):
            body = (self.ROOT / "plugin/skills/desktop" / file).read_text("utf-8")
            for part in re.findall(r"^```\n(.*?)^```", body, re.S | re.M):
                self.assertEqual("", mcp.read(part)[1], part)
            for said in ("NEEDS THE USER", "CHECK", "STOPPED"):             # as the results have it
                self.assertIn(said, body)


class Barred(unittest.TestCase):
    def test_as_computer_use_has_it(self):
        for op, program, free in (("click", "claude.exe", False), ("key", "claude.exe", False), ("click", "chrome.exe", False), ("type", "MSEDGE.EXE", False),
                                  ("scroll", "chrome.exe", True), ("click", "WindowsTerminal.exe", True), ("type", "WindowsTerminal.exe", False),
                                  ("rclick", "Code.exe", False), ("type", "notepad.exe", True), ("saveas", "winword.exe", True),
                                  ("switch", "chrome.exe", True), ("look", "claude.exe", True), ("expect", "chrome.exe", True)):
            self.assertEqual(free, not mcp.barred(op, program), (op, program))

    def test_what_holds_their_secrets_is_closed_and_what_they_close_themselves(self):
        for op in ("click", "type", "key", "tap", "scroll"):
            self.assertIn("closed to agents", mcp.barred(op, "KeePassXC.exe"))
            self.assertIn("closed to agents", mcp.barred(op, "Bank.exe", {"bank.exe"}))
        self.assertEqual("", mcp.barred("click", "bank.exe"))
        h = mcp.Hands.__new__(mcp.Hands)
        h.closed, h.about = {"bank.exe"}, ""
        open_ones = [SimpleNamespace(hwnd=8, title="My bank", process="Bank.exe", minimized=False), SimpleNamespace(hwnd=9, title="Notes", process="notepad.exe", minimized=False)]
        h._remember, h._windows = lambda: None, lambda: ""
        for front, picture, see, told in (("Bank.exe", "none", False, False), ("Bank.exe", "window", False, False), ("notepad.exe", "screen", False, False), ("notepad.exe", "none", True, False),
                                          ("notepad.exe", "none", False, True)):
            h.ex = SimpleNamespace(snap=SimpleNamespace(hwnd=1, title="account 1234", process=front, screen_read=False, elements=[]), want_see=see, windows=lambda: open_ones)
            h.cfg = SimpleNamespace(vision="auto")
            h._program = lambda w: front if w == 1 else ("Bank.exe" if w == 8 else "notepad.exe")
            h._there = lambda: set()
            h.P, h._over = SimpleNamespace(window_class=lambda w: "Any", window_title=lambda w: "Any"), lambda w, pages: ""
            h.agent = SimpleNamespace(_user_msg=lambda *a: {"content": "all that is in it"})
            text = h._screen("", picture=picture)[0]["text"]
            self.assertEqual(told, "all that is in it" in text, (front, picture, see))
            self.assertEqual(not told, "closed to agents" in text)
        del h._windows
        self.assertNotIn("My bank", h._windows())
        self.assertIn('"Notes"', h._windows())

    def test_what_windows_asks_the_user_answers(self):
        """A firewall prompt stood in front one evening: it takes the keys that are meant for a program, and Enter in it is a yes."""
        h = mcp.Hands.__new__(mcp.Hands)
        h.question, h.halted, h.about, h.book = "", False, "pickerhost.exe", SimpleNamespace(typed=Typed())
        front = {"class": mcp.CONSENT}
        h.P = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda: 7), window_class=lambda w: front["class"] if w == 7 else "XLMAIN",
                              window_title=lambda w: "Windows Security", window_pid=lambda w: w, process_name=lambda p: "PickerHost.exe" if p == 7 else "excel.exe")
        h.desk = Mock()
        got = h.do("write a list", 'new "excel"\ntype "a\\n"\ndone')[0]
        self.assertTrue(got["_failed"])
        self.assertIn('"Windows Security"', got["text"])
        self.assertIn("Tell them", got["text"])
        h.desk.take.assert_not_called()
        # it was looked at by its name, or came up in the middle of an errand
        h.ex = SimpleNamespace(dirty=False, launcher=SimpleNamespace(is_url=lambda t: False), _front_window=lambda: 7)
        h.seen = SimpleNamespace(hwnd=7, by_id=lambda n: SimpleNamespace(hwnd=7))
        for line in ('click "Allow" #7', "key enter", 'type "a"', "tap 5 5"):
            self.assertIn("only they answer it", h._barred(mcp.read(line)[0][0]), line)
        h.ex.dirty, h.seen = True, SimpleNamespace(hwnd=1, by_id=lambda n: None)
        self.assertIn("only they answer it", h._barred(mcp.read("key enter")[0][0]))
        h.ex._front_window = lambda: 1
        self.assertEqual("", h._barred(mcp.read("key enter")[0][0]))

    def test_a_page_is_no_program(self):
        launcher = SimpleNamespace(is_url=lambda t: t.startswith("http") or t.endswith(".com"))
        self.assertTrue(mcp._is_page(launcher, "https://example.com"))
        self.assertFalse(mcp._is_page(launcher, "ms-settings:display"))
        self.assertFalse(mcp._is_page(launcher, "notepad"))


class Yes(unittest.TestCase):
    """Whose word is needed. `Hands` without its screen."""

    def hands(self, words, going=None, there=()):
        h = mcp.Hands.__new__(mcp.Hands)
        h.ex = SimpleNamespace(words=words, filled="", _agreed_for=lambda what: [], files_of=lambda what: (going, list(there)) if going else None, control=SimpleNamespace(about=(1, "", "")))
        h.P = SimpleNamespace(window_title=lambda w: "Any", window_pid=lambda w: w, process_name=lambda p: "any.exe")
        h.agreed, h.spent, h.question, h.book = None, None, "", SimpleNamespace(typed=Typed())
        h.doing, h.theirs = parse("key delete"), True
        return h

    def test_no_yes_unless_it_was_given_to_this_very_question(self):
        h = self.hands("清空回收站")
        h.agreed = mcp.Open("删除「甲」", 1, "any.exe", "Any")
        self.assertFalse(h._ask("清空回收站"))
        h.agreed = h.open
        self.assertTrue(h._ask("清空回收站"))
        self.assertFalse(h._ask("清空回收站"))             # and only once

    def test_what_they_ordered_the_caller_checks_the_rest_they_are_asked(self):
        there = ("旧账单.txt", "报告.txt")
        for words, what, going, theirs in (("把旧账单删了，报告留着", "删除「旧账单」", ["旧账单.txt"], False),
                                           ("把报告改名叫定稿", "删除「报告」", ["报告.txt"], True),
                                           ("清空回收站", "清空回收站", None, True)):
            h = self.hands(words, going, there)
            self.assertFalse(h._ask(what))
            self.assertEqual(theirs, h.theirs, words)

    def test_a_line_confirm_is_always_for_them(self):
        h = self.hands("把那个办了")
        h.doing = parse('confirm pay "月会员"')
        self.assertFalse(limits.weighty("月会员", h.ex.words))
        h._ask("月会员")
        self.assertTrue(h.theirs)


class Underneath(unittest.TestCase):
    """A window that was read under others: `do` brings it to the front, and only when it is about that window."""

    def hands(self, comes=True, hidden=False):
        h, self.did = mcp.Hands.__new__(mcp.Hands), []
        out = mcp.Outcome("ok") if comes else mcp.Outcome("failed", "does not come to the front")
        h.ex = SimpleNamespace(_planned_on=lambda s: self.did.append(("base", s)), _bring=lambda w: self.did.append(("front", w)) or out, _front_window=lambda: 7, fg_mark=0)
        h.seen, h.behind, h.hidden = SimpleNamespace(hwnd=7), True, hidden
        return h

    def test_it_comes_before_the_first_command_and_the_numbers_hold(self):
        h = self.hands()
        self.assertIsNone(h._fetch(parse('type "x"')))
        self.assertEqual([("base", h.seen), ("front", 7)], self.did)

    def test_not_for_another_window_nor_when_it_was_in_front(self):
        h = self.hands()
        for line in ('open "notepad"', 'switch "notepad"'):
            self.assertIsNone(h._fetch(parse(line)))
        h.behind = False
        self.assertIsNone(h._fetch(parse('type "x"')))
        self.assertEqual([], self.did)

    def test_when_it_does_not_come_nothing_goes_on(self):
        self.assertFalse(self.hands(comes=False)._fetch(parse('type "x"')).ok)
        out = self.hands(hidden=True)._fetch(parse('type "x"'))
        self.assertFalse(out.ok)
        self.assertEqual([], self.did)             # and nobody is taken to another desktop


class Notebook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "sub" / "notes.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_kept_for_the_next_session_and_told_once(self):
        a, b = Notes(self.path), Notes(self.path)
        self.assertEqual("", a.on("excel.exe") + a.everything())
        self.assertIn("Kept for excel.exe", a.write("excel.exe", " Save  is called\n保存 here. "))
        self.assertEqual("", a.on("excel.exe"))    # who wrote it knows
        self.assertIn("- Save is called 保存 here.", b.on("excel.exe"))
        self.assertEqual("", b.on("excel.exe"))
        self.assertEqual("", b.on("word.exe"))
        a.write("excel.exe", "Second.")            # by another session, while this one goes on
        self.assertNotIn("Save", b.on("excel.exe"))

    def test_with_the_manual_all_of_them_come_or_their_names(self):
        a, b = Notes(self.path), Notes(self.path)
        a.write("excel.exe", "One.")
        self.assertIn("One.", b.everything())
        self.assertEqual("", b.on("excel.exe"))
        for i in range(30):
            a.write("word.exe", f"{i} " + "x" * 200)
        c = Notes(self.path)
        self.assertNotIn("xxx", c.everything())
        self.assertIn("word.exe", c.everything())
        self.assertIn("One.", c.on("excel.exe"))

    def test_put_right_and_taken_away(self):
        a = Notes(self.path)
        a.write("excel.exe", "Wrong.")
        a.write("excel.exe", "Wrong.")
        self.assertEqual(1, len(a.all()["excel.exe"]))
        self.assertTrue(a.write("excel.exe", "x", "never said").startswith("Not kept"))
        a.write("excel.exe", "Right.", "Wrong.")
        self.assertEqual(["Right."], [x["text"] for x in a.all()["excel.exe"]])
        a.write("excel.exe", "", "Right.")
        self.assertEqual({}, a.all())
        self.assertTrue(a.write("excel.exe", "x" * (LONGEST + 1)).startswith("Not kept"))

    def test_a_secret_is_no_note(self):
        a = Notes(self.path)
        for text in ("The login window needs the password: hunter2abc", "卡号是 4111 1111 1111 1111", "登录要用 482913，这是您的验证码: 482913"):
            said = a.write("erp.exe", text)
            self.assertTrue(said.startswith("Not kept"), text)
            self.assertNotRegex(said, "hunter2abc|4111|482913")
        self.assertEqual({}, a.all())
        self.assertTrue(a.write("erp.exe", "The password box takes the keyboard only after a click on it.").startswith("Kept"))

    def test_two_sessions_leave_a_note_at_the_same_moment(self):
        def write(n):
            for i in range(10):
                Notes(self.path).write("excel.exe", f"note {n}-{i}")
        both = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for t in both:
            t.start()
        for t in both:
            t.join()
        self.assertEqual(40, len(Notes(self.path).all()["excel.exe"]))

    def test_a_file_broken_by_hand_stops_nothing_and_is_not_written_over(self):
        self.path.parent.mkdir()
        self.path.write_text("{ broken", "utf-8")
        a = Notes(self.path)
        self.assertEqual("", a.on("excel.exe") + a.everything())
        with self.assertRaises(ValueError):
            a.write("excel.exe", "x")
        self.assertEqual("{ broken", self.path.read_text("utf-8"))


class OneMouse(unittest.TestCase):
    def test_one_session_at_a_time(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = (Turn(ERRAND, Path(d) / "lock") for _ in range(2))
            self.assertTrue(a.take() and a.take())
            self.assertFalse(b.take())
            a.leave()
            self.assertTrue(b.take())
            b.leave()

    def test_the_app_waits_for_what_is_being_done_and_not_for_what_is_thought_about(self):
        with tempfile.TemporaryDirectory() as d:
            errand, hand, app = Turn(ERRAND, Path(d) / "lock"), Turn(HAND, Path(d) / "lock"), Turn(HAND, Path(d) / "lock")
            self.assertTrue(errand.take() and hand.take())
            self.assertFalse(app.take())
            hand.leave()
            self.assertTrue(app.take())            # the session thinks about its next step
            self.assertFalse(hand.take())
            app.leave()
            errand.leave()


    def test_the_app_leaves_the_mouse_to_an_agent_at_work_and_says_so(self):
        from spacedive.agent import Agent
        for free in (True, False):
            told, stop = [], threading.Event()
            app = SimpleNamespace(hand=SimpleNamespace(take=lambda: free), emit=told.append, control=SimpleNamespace(stop=stop))
            self.assertEqual(free, Agent._mine(app))
            self.assertEqual((not free, 0 if free else 1), (stop.is_set(), len(told)))

    def test_who_is_not_allowed_to_see_whether_they_have_gone_does_not_say_that_they_have(self):
        from spacedive import leaving
        for error, gone in ((2, True), (5, False)):
            with patch.object(leaving, "_kernel", lambda: SimpleNamespace(OpenEventW=lambda *a: 0)), patch.object(leaving.ctypes, "get_last_error", lambda: error):  # noqa: B023
                self.assertEqual(gone, leaving.end_all(0.1), error)


class Protocol(unittest.TestCase):
    def talk(self, *messages, make=None, kept={}):  # noqa: B006
        out = []
        with tempfile.TemporaryDirectory() as d:
            notes = Notes(Path(d) / "notes.json")
            for program, text in kept.items():
                notes.write(program, text)
            notes.told.clear()
            server = mcp.Server([json.dumps(m) if isinstance(m, dict) else m for m in messages], lambda s: out.append(json.loads(s)), make or self.fail, notes)
            server.serve()
            self.kept = notes.all()
        return out

    def test_notes_go_with_the_manual_and_are_only_on_what_was_seen(self):
        call = lambda n, tool, **a: {"id": n, "method": "tools/call", "params": {"name": tool, "arguments": a}}  # noqa: E731
        hands = SimpleNamespace(look=lambda **_: mcp._text("seen"), stop=lambda: None, close=lambda: None, about="excel.exe", met={"excel.exe"})
        got = self.talk(call(1, "note", text="too early", program="excel"), call(2, "look"), call(3, "note", text="A.", program="Excel"), call(4, "note", text="B.", program="Word"),
                        call(5, "note", text="C."), call(6, "look"), call(7, "manual"), make=lambda: hands, kept={"word.exe": "Old."})
        got = {m["id"]: m["result"] for m in got}
        self.assertEqual([True, False, False, False, True, False], [got[n]["isError"] for n in range(1, 7)])
        self.assertNotIn("Old.", str(got[2]))
        self.assertIn("Old.", str(got[7]))
        self.assertNotIn("The manual, once", str(got[2]))
        self.assertEqual(1, len(got[6]["content"]))
        self.assertEqual({"excel.exe": ["A."], "word.exe": ["Old.", "B."]}, {k: [x["text"] for x in v] for k, v in self.kept.items()})

    def test_hello_and_what_is_there(self):
        got = self.talk({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, {"method": "notifications/initialized"},
                        {"id": 2, "method": "tools/list"}, {"id": 3, "method": "ping"}, {"id": 4, "method": "resources/list"}, "no json")
        self.assertEqual("2025-03-26", got[0]["result"]["protocolVersion"])
        self.assertEqual(["look", "do", "note", "manual", "execute", "capabilities", "inspect", "write_text", "excel_info"], [t["name"] for t in got[1]["result"]["tools"]])
        self.assertEqual({}, got[2]["result"])
        self.assertEqual([-32601, -32700], [m["error"]["code"] for m in got[3:]])

    def test_what_is_told_fits(self):
        """Claude Code cuts what is longer than 2 KB."""
        for text in (mcp.SHORT, *(t["description"] for t in mcp.TOOLS)):
            self.assertLess(len(text.encode()), 2000)

    def test_short_help_once_manual_on_demand_and_errors_are_recoverable(self):
        def look(app="", picture="none"):
            if app == "bad":
                raise OSError("gone")
            return mcp._text("seen")
        call = lambda n, **a: {"id": n, "method": "tools/call", "params": {"name": "look", "arguments": a}}  # noqa: E731
        stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
        try:
            got = self.talk(call(1), call(2, app="bad"), call(3), {"id": 4, "method": "tools/call", "params": {"name": "manual"}}, make=lambda: SimpleNamespace(look=look, stop=lambda: None, close=lambda: None))
        finally:
            sys.stderr.close()
            sys.stderr = stderr
        got = {m["id"]: m["result"] for m in got}
        self.assertLess(len(str(got[1]).encode()), 1200)
        self.assertIn("# Commands", str(got[4]))
        self.assertEqual([2, 1, 1], [len(got[n]["content"]) for n in (1, 2, 3)])
        self.assertEqual([False, True, False], [got[n]["isError"] for n in (1, 2, 3)])
        self.assertNotIn("_failed", json.dumps(got))

    def test_on_a_windows_in_another_language_it_says_what_does_not_work_there(self):
        from spacedive import logbook
        call = {"id": 1, "method": "tools/call", "params": {"name": "look", "arguments": {}}}
        for language, told in ((0x0407, True), (0x0411, True), (0x0409, False), (0x0809, False), (0x0804, False), (0x0404, False)):
            with patch.object(logbook, "language", lambda: language & 0x3FF):  # noqa: B023
                got = self.talk(call, make=lambda: SimpleNamespace(look=lambda **_: mcp._text("seen"), stop=lambda: None, close=lambda: None))
            self.assertEqual(told, "neither in Chinese nor in English" in json.dumps(got), hex(language))

    def test_half_an_emoji_and_whatever_else_goes_wrong_is_answered(self):
        """A chat program cuts a title in the middle of one. The answer could not be written then, the thread that works was gone, and no call after it
        was ever answered."""
        got, out = [], []

        def look(app="", picture="none"):
            got.append(app)
            if app == "numbers":
                return [{"type": "text", "text": {1, 2}}]           # what cannot be written down at all
            return mcp._text("chat \ud83d \U0001f600")

        def write(line):
            line.encode("utf-8")
            out.append(json.loads(line))
        call = lambda n, **a: json.dumps({"id": n, "method": "tools/call", "params": {"name": "look", "arguments": a}})  # noqa: E731
        with patch("sys.stderr", io.StringIO()):
            server = mcp.Server([call(1), call(2, app="half \ud83d"), call(3, app="numbers"), json.dumps({"id": 4, "method": "tools/call", "params": [1]}), json.dumps({"method": "notifications/cancelled", "params": {"requestId": [1]}}), call(5)],
                                write, lambda: SimpleNamespace(look=look, stop=lambda: None, close=lambda: None), SimpleNamespace(on=lambda p: "", everything=lambda: ""))
            server.serve()
        self.assertEqual([1, 2, 3, 4, 5], sorted(m["id"] for m in out))
        self.assertTrue(all("error" in m for m in out if m["id"] in (3, 4)))
        self.assertIn("\U0001f600", next(m for m in out if m["id"] == 1)["result"]["content"][0]["text"])
        "".join(got).encode("utf-8")

    def test_a_cancelled_call_is_stopped_and_not_answered(self):
        stopped, begun = threading.Event(), threading.Event()

        def do(**_):
            begun.set()
            stopped.wait(5)
            return mcp._text("stopped")

        def lines():
            yield json.dumps({"id": 1, "method": "tools/call", "params": {"name": "do", "arguments": {"request": "x", "commands": "done"}}})
            begun.wait(5)
            yield json.dumps({"method": "notifications/cancelled", "params": {"requestId": 1}})
            self.assertTrue(stopped.wait(1))
        out = []
        mcp.Server(lines(), out.append, lambda: SimpleNamespace(do=do, stop=stopped.set, close=lambda: None)).serve()
        self.assertEqual([], out)


if __name__ == "__main__":
    unittest.main()
