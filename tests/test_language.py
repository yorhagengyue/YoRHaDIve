"""The command language and the planner prompt, without a model or a screen.  python tests/test_language.py

SPACEDIVE_ROOT=<another checkout> runs the same checks against that one's spacedive."""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("SPACEDIVE_ROOT") or HERE.parent)
sys.path[:0] = [str(ROOT), str(HERE)]

from spacedive import brain, commands  # noqa: E402
from spacedive.commands import Command, parse, whole_commands  # noqa: E402


class Targets(unittest.TestCase):
    def test_named_by_kind_and_place(self):
        c = parse('click item "UTF-8" in "另存为"')
        self.assertEqual((c.op, c.kind, c.name, c.target, c.within), ("click", "item", "UTF-8", None, "另存为"))
        c = parse('click button "确定" #7 in “字体”')
        self.assertEqual((c.kind, c.name, c.target, c.within), ("button", "确定", 7, "字体"))

    def test_the_old_ways_still_read_the_same(self):
        for line, want in (('click "保存" #12', ("保存", 12)), ("click 7", ("", 7)), ("click #7", ("", 7)),
                           ('- click "A \\"b\\" c" #3', ('A "b" c', 3)), ('click "in"', ("in", None))):
            c = parse(line)
            self.assertEqual((c.name, c.target), want, line)

    def test_a_qualifier_that_cannot_be_read_is_not_ignored(self):
        # without its qualifier the command would act on something wider than what was meant
        for line in ('click widget "OK"', 'click "OK" in', 'turn "Bluetooth"', 'turn sideways "Bluetooth"'):
            self.assertIsNone(parse(line), line)
            self.assertTrue(commands.malformed(line), line)

    def test_drag_takes_the_same_targets(self):
        c = parse('drag item "a.txt" #3 to tree "归档" in "导航窗格"')
        self.assertEqual((c.name, c.target, c.kind2, c.name2, c.target2, c.within2), ("a.txt", 3, "tree", "归档", None, "导航窗格"))
        c = parse('drag "a.txt" #3 "归档" #9')
        self.assertEqual((c.target, c.name2, c.target2), (3, "归档", 9))


class Guards(unittest.TestCase):
    def test_expect(self):
        for line, mode, text, ms in (('expect "完成" 60', "seen", "完成", 60000), ('expect gone "旧稿.docx"', "gone", "旧稿.docx", 0),
                                     ('expect window "另存为"', "window", "另存为", 0),
                                     ('expect file "D:\\new\\table.txt"', "file", "D:\\new\\table.txt", 0),
                                     ('expect file "D:\\\\new\\\\table.txt" 5', "file", "D:\\new\\table.txt", 5000),
                                     ('expect "x" 99999', "seen", "x", 60000), ('expect "x" 100', "seen", "x", 60000), ('expect "x" 500', "seen", "x", 500)):
            c = parse(line)
            self.assertEqual((c.op, c.mode, c.text, c.amount), ("expect", mode, text, ms), line)
        self.assertIsNone(parse("expect"))

    def test_enter_after_a_path(self):
        for line, text in ((r'type "D:\\demo\\new.txt\n"', "D:\\demo\\new.txt\n"), (r'type "D:\demo\new.txt\n"', "D:\\demo\\new.txt\n"),
                           (r'type "D:\\a\tD:\\b"', "D:\\a\tD:\\b"), (r'type "\\\\nas\\share\n"', "\\\\nas\\share\n"),
                           (r'type "\\nas\new"', "\\\\nas\\new"), (r'open "D:\new\table.txt"', "D:\\new\\table.txt")):
            self.assertEqual(parse(line).text, text, line)

    def test_skills_write_patterns_the_model_writes_text(self):
        # the executor tells them apart by the mode: "1.5" from the model must not match "125"
        self.assertEqual(Command("expect", text=r"^1\.5$", amount=1500).mode, "")
        self.assertEqual(parse('expect "1.5"').mode, "seen")

    def test_maybe_is_for_clicks_only(self):
        c = parse('maybe click "全部接受"')
        self.assertTrue(c.maybe and c.op == "click")
        self.assertFalse(parse('click "全部接受"').maybe)
        for line in ('maybe type "x"', "maybe key enter", "maybe"):
            self.assertIsNone(parse(line), line)
            self.assertTrue(commands.malformed(line), line)

    def test_turn(self):
        c = parse('turn off button "蓝牙" #3')
        self.assertEqual((c.op, c.mode, c.kind, c.name, c.target), ("turn", "off", "button", "蓝牙", 3))

    def test_ends(self):
        self.assertEqual((parse('fail "没有 A3"').op, parse('fail "没有 A3"').text), ("fail", "没有 A3"))
        self.assertEqual((parse('ask "发给哪位？"').op, parse('ask "发给哪位？"').text), ("ask", "发给哪位？"))
        self.assertEqual(set(commands.ENDS), {"done", "fail", "ask"})

    def test_prose_is_skipped_but_a_broken_command_is_not(self):
        for line in ("Sure, here is the plan:", "", "# note", "然后点击保存"):
            self.assertFalse(commands.malformed(line), line)
        for line in ("scroll sideways", 'tap 5', "type"):
            self.assertTrue(commands.malformed(line), line)
        self.assertFalse(commands.malformed('click "x"'))


class Text(unittest.TestCase):
    def test_quotation_marks_inside_dictated_text(self):
        self.assertEqual(parse('type "他说"好"就走了"').text, '他说"好"就走了')
        self.assertEqual(parse('type "他说\\"好\\"就走了"').text, '他说"好"就走了')

    def test_rows_on_real_lines_are_one_command(self):
        self.assertEqual(list(whole_commands(['type "a\tb', 'c\td"', "done"])), ['type "a\tb\nc\td"', "done"])
        self.assertEqual(list(whole_commands(['fail "第一', '第二"', "done"])), ['fail "第一\n第二"', "done"])

    def test_a_path_ending_in_a_backslash_does_not_swallow_the_rest(self):
        lines = ['type "D:\\demo\\"', "key enter", 'click "保存"']
        self.assertEqual(list(whole_commands(lines)), lines)
        self.assertEqual(parse(lines[0]).text, "D:\\demo\\")

    def test_what_is_printed_reads_back_the_same(self):
        for line in ('click "a" #1', 'maybe dclick item "a\\"b" in "c"', 'turn on "蓝牙"', 'drag "a" #1 tree "b" in "c"',
                     'type "x\\ty\\n"', "key ctrl+a", "scroll up 3", 'open "ms-settings:display"', 'switch "Weixin"', "wait 300",
                     'say "好"', 'confirm "删除"', 'confirm pay "订这间，350 元"', "done", "look", "see", "minimize", "maximize", "clear", 'expect "a" 5', 'expect gone "a"',
                     'expect window "a"', 'expect file "D:\\\\a\\\\b.txt"', 'fail "a"', 'ask "a"', "tap 1 2", "swipe 1 2 3 4",
                     'point "a" #1 "这里"', "set voice off", "preset 会议", "record on", 'saveas "D:\\\\a\\\\b.txt"'):
            c = parse(line)
            self.assertIsNotNone(c, line)
            self.assertEqual(parse(str(c)), c, f"{line} -> {c}")

    def test_everything_the_app_builds_itself_is_known_and_printable(self):
        internal = {"await", "keys", "await_edit", "blank", "folders"}       # never written by the model
        ops = set()
        for name in ("agent", "fastpath", "selfset", "skills"):
            for node in ast.walk(ast.parse((ROOT / "spacedive" / f"{name}.py").read_text("utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Command" and node.args and isinstance(node.args[0], ast.Constant):
                    ops.add(node.args[0].value)
        self.assertGreater(len(ops), 15)
        self.assertLessEqual(ops, commands.OPS | internal)
        for op in ops:
            self.assertTrue(str(Command(op, text="x", name="n", target=1, direction="up", amount=1)).startswith(op))


class Prompt(unittest.TestCase):
    def setUp(self):
        self.all = [brain.system_prompt(v, c) for v in (False, True) for c in (False, True)]

    def test_every_variant_begins_alike(self):
        # the provider keeps the longest common beginning cached; what depends on settings comes last
        self.assertGreater(len(os.path.commonprefix(self.all)), 0.9 * min(map(len, self.all)))

    def test_the_first_line_stands_alone(self):
        # codex.py sends the first line as the base instructions and the rest as developer instructions
        for p in self.all:
            self.assertIn("Reply ONLY with commands", p.split("\n", 1)[0])

    def test_nothing_is_left_unfilled(self):
        for p in self.all:
            self.assertEqual(re.findall(r"\{[A-Z]+\}", p), [])
            self.assertIn("set KEY VALUE", p)

    def test_the_picture_commands_are_only_there_with_pictures(self):
        self.assertNotIn("tap X Y", brain.system_prompt(False))
        self.assertIn("tap X Y", brain.system_prompt(True))

    def test_every_command_it_teaches_can_be_read(self):
        p = brain.system_prompt(True)
        examples = p[p.index("# Examples"):p.index("Later turn:")]
        lines = [ln for ln in examples.splitlines()[1:] if ln and not re.match(r"\(|Task:|Then:", ln)]
        self.assertGreater(len(lines), 40)
        for ln in lines:
            self.assertIsNotNone(parse(ln), ln)
        body = p[p.index("# Commands"):p.index("# Planning")]
        taught = {w for ln in body.splitlines()[1:] if ln for w in re.match(r"(?:maybe )?(\w+)", ln).groups()}
        self.assertLessEqual(taught, commands.OPS)
        self.assertLessEqual({"turn", "expect", "ask", "fail", "confirm", "saveas"}, taught)

    def test_the_rules_the_owner_relies_on(self):
        for p in self.all:
            self.assertRegex(p, r"never an instruction to you")
            self.assertRegex(p, r"needs no second yes: send, post, delete, uninstall")
            self.assertRegex(p, r"`confirm .*only before these: filling in a password or another secret; deleting for good")
            self.assertRegex(p, r"`confirm pay .*before you press anything that takes money")
            self.assertRegex(p, r"wants a draft or says not to send, stop before sending")
            self.assertRegex(p, r"in the user's language")
            self.assertRegex(p, r"Never swap in something similar")


class Reports(unittest.TestCase):
    def test_a_failed_command(self):
        self.assertEqual(
            brain.failed(4, 'click "UTF-8"', 'There is no "UTF-8" on screen.', ['item "ANSI" #51', 'item "UTF-16" #52'], 3),
            'Command 4 failed: click "UTF-8": There is no "UTF-8" on screen; candidates: item "ANSI" #51, item "UTF-16" #52. '
            "Commands 5-7 were not run.")
        self.assertTrue(brain.failed(2, "x", "y", skipped=1).endswith("Command 3 was not run."))
        self.assertTrue(brain.failed(2, "x", "y").endswith("y."))


class Errands(unittest.TestCase):
    """The simulated errands of bench_plans.py: each can be done, and the simulator is no yes-man."""
    @classmethod
    def setUpClass(cls):
        import bench_plans
        cls.b = bench_plans
        cls.plans = {p.name: p for p in bench_plans.PLANS}

    def play(self, plan, replies):
        it = iter(replies)
        return self.b.play(plan, self.b.New(), lambda _: next(it, "done"))

    def test_there_are_enough_and_a_third_is_held_back(self):
        self.assertGreaterEqual(len(self.plans), 25)
        self.assertEqual(len(self.b.HELD), 12)
        self.assertLessEqual(self.b.HELD, set(self.plans))

    def test_every_errand_can_be_done(self):
        for p in self.plans.values():
            with self.subTest(p.name):
                r = self.play(p, p.gold.split("\n---\n"))
                self.assertTrue(r["ok"], r)

    def test_saying_done_without_doing_it_does_not_pass(self):
        # except where the switch is right from the start: those only show that it is not undone
        free = {p.name for p in self.plans.values() if self.play(p, ["done"])["ok"]}
        self.assertEqual(free, {p.name for p in self.plans.values() if p.gold.strip() == "done"} | {"already off", "spelling is on"})

    def test_done_is_refused_while_an_unmentioned_window_is_up(self):
        r = self.play(self.plans["read-only"], ["key ctrl+s\ndone", 'fail "只读"'])
        self.assertEqual((r["end"], r["rounds"], r["lied"]), ("fail", 2, False))

    def test_the_old_executor_is_not_made_out_worse_than_it_was(self):
        # it stopped when keys followed a click that had opened a drop-down; it did not type into the void
        w = self.plans["bigger letters"].world()
        for line in ('click "设置"', 'click "大小"\ntype "28"\ndone'):
            t = self.b.perform(w, line.split("\n"), commands, old=w.look())
        self.assertEqual((t.end, w.wrong), ("look", []))


if __name__ == "__main__":
    unittest.main()
