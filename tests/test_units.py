"""Quick checks that need no model, no screen and no microphone.  python tests/test_units.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from spacedive.actions import parse_combo  # noqa: E402
from spacedive.brain import system_prompt  # noqa: E402
from spacedive.commands import parse  # noqa: E402
from spacedive.fastpath import FastPath, first_clause, split_clauses, to_combo  # noqa: E402

fails = 0


def eq(label, got, want):
    global fails
    if got != want:
        fails += 1
        print(f"FAIL {label}: got {got!r}, want {want!r}")


# --- command parser
c = parse('click "保存" #12')
for line, text in (('confirm pay "抢 2 张票"', "抢 2 张票"), ("confirm pay抢 2 张票", "抢 2 张票"), ("confirm pay 抢 2 张票", "抢 2 张票"), ('confirm pay: "抢 2 张票"', "抢 2 张票"),
                   ('confirm pay"抢 2 张票"', "抢 2 张票"), ("confirm pay：“抢 2 张票”", "抢 2 张票"), ('confirm "pay" "抢 2 张票"', "抢 2 张票"), ('confirm Pay "Subscribe"', "Subscribe")):
    eq(line, (parse(line).mode, parse(line).text), ("pay", text))
for line in ("confirm pay", "confirm pay:", 'confirm "pay"'):
    eq(line, parse(line), None)
for line in ('confirm "Pay 35 to Bob"', "confirm paypal login", 'confirm "付款 35 元"'):
    eq(line, parse(line).mode, "")

eq("click name", (c.op, c.name, c.target), ("click", "保存", 12))
c = parse("click 7")
eq("click bare", (c.op, c.name, c.target), ("click", "", 7))
c = parse('- click "A \\"quoted\\" name" #3')
eq("click escaped", (c.name, c.target), ('A "quoted" name', 3))
c = parse('type "I\'m fine, thanks!"')
eq("type", c.text, "I'm fine, thanks!")
c = parse('type "第一行\\n第二行"')
eq("type newline", c.text, "第一行\n第二行")
eq("key", parse("key Ctrl + L").text, "ctrl+l")
c = parse("scroll down 8")
eq("scroll", (c.direction, c.amount), ("down", 8))
eq("scroll default", parse("scroll up").amount, 5)
c = parse('drag "A" #1 "B" #2')
eq("drag", (c.name, c.target, c.name2, c.target2), ("A", 1, "B", 2))
c = parse("tap 512, 300")
eq("tap", (c.op, c.xy), ("tap", (512.0, 300.0)))
c = parse("swipe 10 20 300 400")
eq("swipe", c.xy, (10.0, 20.0, 300.0, 400.0))
c = parse('point "保存" #6 "点这里保存"')
eq("point", (c.op, c.name, c.target, c.text), ("point", "保存", 6, "点这里保存"))
eq("prose ignored", parse("Sure, I will click the button."), None)
eq("comment ignored", parse("# plan"), None)
eq("done", parse("done").op, "done")
eq("open", parse('open "notepad"').text, "notepad")
eq("say cjk quotes", parse("say “好的”").text, "好的")

# --- keys
eq("combo", parse_combo("ctrl+shift+t"), [0x11, 0x10, ord("T")])
eq("combo bad", parse_combo("ctrl+nonsense"), None)
eq("spoken combo", to_combo("control 加 c"), "ctrl+c")
eq("spoken enter", to_combo("回车"), "enter")

# --- clause splitting
eq("split", split_clauses("打开计算器，然后向下滚动"), ["打开计算器", "向下滚动"])
eq("split type keeps rest", split_clauses("输入你好，然后再见"), ["输入你好，然后再见"])

eq("first clause unfinished", first_clause("打开计算"), None)
eq("first clause whole sentence", first_clause("打开计算器"), None)
eq("first clause ready", first_clause("打开计算器，然后算一下")[0], "打开计算器")
eq("first clause rest", "打开计算器，然后算一下十二乘三十四"[len(first_clause("打开计算器，然后算一下十二乘三十四")[1]):], "算一下十二乘三十四")
eq("first clause typing", first_clause("输入你好然后再见"), None)

# --- fast path
elements = {"保存": 4, "备注": 1}
fp = FastPath(lambda n: elements.get(n), lambda n: n in ("计算器", "notepad", "chrome"),
              lambda n: n in ("计算器",), lambda: "chrome.exe", lambda cmb: parse_combo(cmb) is not None)


def run(text):
    got = fp.match(text)
    return None if got is None else [str(x) for x in got]


eq("fp scroll", run("向下滚动"), ["scroll down 5"])
eq("fp back", run("返回"), ["key alt+left"])
eq("fp open", run("打开计算器"), ['open "计算器"'])
eq("fp open unknown", run("打开星际迷航"), None)
eq("fp settings page", run("打开设置里的蓝牙"), ['open "ms-settings:bluetooth"'])
eq("fp settings page 2", run("打开显示设置"), ['open "ms-settings:display"'])
eq("fp settings joined", run("打开设置，进入蓝牙和其他设备"), ['open "ms-settings:bluetooth"'])
eq("fp click", run("点击保存"), ["click #4"])
eq("fp click missing", run("点击打印"), None)
eq("fp type", run("输入明天下午三点开会"), ['type "明天下午三点开会"'])
eq("fp press", run("按 ctrl 加 s"), ["key ctrl+s"])
eq("fp chain", run("打开计算器，然后向下滚动"), ['open "计算器"', "scroll down 5"])
eq("fp chain click later", run("打开计算器然后点击保存"), None)
eq("fp search in browser", run("搜索东京天气"), ["key ctrl+l", 'type "东京天气"', "key enter"])
eq("fp unknown", run("帮我把这封邮件转发给老王"), None)
eq("fp english", run("scroll down"), ["scroll down 5"])
eq("fp new tab", run("new tab"), ["key ctrl+t"])
eq("fp clear", run("清除标注"), ["clear"])

# --- skills: things done without a model
from spacedive import skills  # noqa: E402
from spacedive.skills import Front  # noqa: E402

eq("sum tokens", skills.tokens("365 乘以 24"), ["365", "*", "24"])
eq("sum tokens symbols", skills.tokens("12x34"), ["12", "*", "34"])
eq("sum tokens words", skills.tokens("100 除以 8 除以 2"), ["100", "/", "8", "/", "2"])
eq("sum tokens junk", skills.tokens("三乘以四"), None)
eq("sum value", skills.evaluate(["365", "*", "24"]), ("8760", True))
eq("sum decimal", skills.evaluate(["3.5", "*", "4"]), ("14", True))
eq("sum division", skills.evaluate(["100", "/", "8"]), ("12.5", True))
eq("sum inexact", skills.evaluate(["1", "/", "3"]), ("0.333333", False))
eq("sum mixed precedence refused", skills.evaluate(["2", "+", "3", "*", "4"]), None)
eq("sum by zero", skills.evaluate(["1", "/", "0"]), None)
import re as _re  # noqa: E402
eq("display pattern", bool(_re.search(skills.display_pattern("8760"), "显示为 8,760")), True)
eq("display pattern exact", bool(_re.search(skills.display_pattern("876"), "显示为 8,760")), False)
calc, expl, other = Front(title="计算器"), Front("explorer.exe", "x", "CabinetWClass"), Front("chrome.exe", "x", "Chrome_WidgetWin_1")
eq("sum no calculator: just answer", [str(c) for c in skills.arithmetic("帮我算一下 1024 除以 8", other)], ['say "1024 ÷ 8 = 128"'])
eq("sum in calculator", [str(c) for c in skills.arithmetic("算一下 365 乘以 24", calc)],
   ['await "等于|Equals"', 'keys "esc num3 num6 num5 multiply num2 num4 enter"',
    'expect ' + skills.Command("expect", text=skills.display_pattern("8760")).__str__()[7:], 'say "365 × 24 = 8760"'])
eq("sum opens calculator", str(skills.arithmetic("打开计算器算 128 加 256", other)[0]), 'open "calculator"')
eq("sum not a sum", skills.arithmetic("算了不要了", other), None)
yes = lambda p: True  # noqa: E731
eq("folder named", [str(c) for c in skills.new_folder("新建一个叫发票的文件夹", expl, yes)], ['folders "发票"'])
eq("folder by hand", [str(c) for c in skills.by_hand("发票")][:4], ["key ctrl+shift+n", "await_edit", 'type "发票"', "key enter"])
eq("folder named after", [str(c) for c in skills.new_folder("新建一个文件夹，名字叫发票", expl, yes)], ['folders "发票"'])
eq("folder needs explorer", skills.new_folder("新建一个叫发票的文件夹", other, yes), None)
many = skills.new_folder(r"到 D:\demo 里新建三个文件夹，分别叫 一月、二月、三月", other, yes)
eq("folders at a path", [(c.op, c.text) for c in many], [("open", "D:" + chr(92) + "demo"), ("folders", "一月\n二月\n三月")])
eq("folder name from elsewhere goes to the model", skills.new_folder("新建一个文件夹，用计算器上显示的结果当名字", expl, yes), None)
eq("folders whose names ran together", skills.new_folder("新建三个文件夹，分别叫归档发票旅行", expl, yes), None)
eq("two of the names ran together", skills.new_folder("新建三个文件夹，分别叫合同归档、菜谱", expl, yes), None)
eq("folders whose names are still to come", skills.new_folder("新建三个文件夹", expl, yes), None)
eq("folders counted in figures", [c.text for c in skills.new_folder("新建2个文件夹，分别叫归档、发票", expl, yes)], ["归档\n发票"])
eq("folder bare", [str(c) for c in skills.new_folder("新建一个文件夹", expl, yes)], ["key ctrl+shift+n"])
eq("rename", [str(c) for c in skills.rename("重命名为 新记录", expl)][:4],
   ["key f2", "await_edit", 'type "新记录"', "key enter"])     # the extension is left alone
eq("snap left", [str(c) for c in skills.window("把这个窗口靠到屏幕左边")], ["key win+left"])
items = {"旧记录": 3, "归档": 5, "a": 7, "草稿": 8}
fi = lambda n: items.get(n.strip())  # noqa: E731
eq("file rename", [str(c) for c in skills.files("把 旧记录 这个文件重命名为 新记录", expl, fi)][:5],
   ["click #3", "key f2", "await_edit", 'type "新记录"', "key enter"])
eq("file rename with extension", [str(c) for c in skills.files("把 旧记录 重命名为 新记录.md", expl, fi)][3], "key ctrl+a")
eq("file move", [str(c) for c in skills.files("把 a 这个文件移到 归档 文件夹里", expl, fi)][:3], ["click #7", "key ctrl+x", "dclick #5"])
eq("file move onto itself refused", skills.files("把 归档 移到 归档 里", expl, fi), None)
eq("file copy", [str(c) for c in skills.files("把 草稿 这个文件复制一份，就放在这个文件夹里", expl, fi)][:3], ["click #8", "key ctrl+c", "key ctrl+v"])
eq("file delete asks first", [c.op for c in skills.files("把 草稿 这个文件删掉", expl, fi)], ["confirm", "click", "key"])
eq("file open", [str(c) for c in skills.files("打开 归档 这个文件夹", expl, fi)], ["dclick #5"])
eq("file unknown item", skills.files("把 不存在 删掉", expl, fi), None)
eq("file skill needs explorer", skills.files("打开 归档 这个文件夹", other, fi), None)
made = {"报告": 4}
eq("name corrected", [str(c) for c in skills.fix_name("新建一个叫 报告 的文件夹", "不对，名字应该是 报告二", expl, lambda n: made.get(n))][:5],
   ["click #4", "key f2", "await_edit", 'type "报告二"', "key enter"])
eq("name corrected, other wording", [str(c) for c in skills.fix_name("新建一个文件夹，名字叫 报告", "错了，叫 报告二", expl, lambda n: made.get(n))][3], 'type "报告二"')
eq("correction about something else goes to the model", skills.fix_name("打开计算器", "不对，是打开画图", expl, lambda n: None), None)
eq("snap right", [str(c) for c in skills.window("窗口放右边")], ["key win+right"])
eq("split comma verb", split_clauses("打开计算器，输入 5"), ["打开计算器", "输入 5"])
eq("split when done", split_clauses("新建文件夹叫 a，建完把这个窗口最大化"), ["新建文件夹叫 a", "把这个窗口最大化"])

fp2 = FastPath(lambda n: None, lambda n: n in ("计算器", "calculator"), lambda n: n in ("计算器",), lambda: "chrome.exe",
               lambda cmb: parse_combo(cmb) is not None, front=lambda: other, path_exists=lambda p: p.startswith("D:"),
               closing=lambda n: "alt+f4" if n == "计算器" else "")
cmds, done, rest = fp2.plan(r"打开计算器算一下 365 乘以 24，然后到 D:\demo 里新建一个文件夹，用计算器上显示的结果当名字")
eq("plan covers the sum", done[:1], ["打开计算器算一下 365 乘以 24"])
eq("plan leaves the naming to the model", rest.endswith("用计算器上显示的结果当名字"), True)
cmds, done, rest = fp2.plan(r"到 D:\demo 里新建三个文件夹，分别叫 一月、二月、三月，建完把这个窗口最大化")
eq("plan whole request", (rest, [str(c) for c in cmds][-1]), ("", "maximize"))
eq("plan close app", [str(c) for c in fp2.plan("关掉计算器")[0]], ['switch "计算器"', "key alt+f4"])
eq("plan nothing known", fp2.plan("帮我把这封邮件转发给老王"), ([], [], "帮我把这封邮件转发给老王"))

# --- what to make of something that was said
from spacedive.dialogue import repair  # noqa: E402
from spacedive.routing import Ctx, decide  # noqa: E402
from spacedive.config import Config as _Config  # noqa: E402


def _heard(text, state="working", **moment):
    got = decide(text, Ctx(state=state, settings=_Config(ignore_chatter=True), **moment))
    return got.kind, got.text


eq("say stop while busy", _heard("停"), ("stop", ""))
eq("say stop while idle is nothing", _heard("停", "listening")[0], "backchannel")
eq("say hold", _heard("等一下"), ("hold", ""))
eq("say replace", _heard("等一下，先打开计算器"), ("replace", "打开计算器"))
eq("say replace 2", _heard("算了，改成打开画图"), ("replace", "打开画图"))
eq("say correct", _heard("不对，名字叫发票二")[0], "correct")
eq("say bare no: rest, they will say what is wrong", _heard("不对")[0], "hold")
eq("say add", _heard("做完之后把窗口最大化"), ("add", "把窗口最大化"))
eq("say request while busy is queued", _heard("打开计算器"), ("add", "打开计算器"))
eq("say request", _heard("打开计算器", "listening"), ("request", "打开计算器"))
eq("say restart mid sentence", _heard("打开计算器，不对，打开画图", "listening"), ("request", "打开画图"))
eq("say cancelled mid sentence", _heard("打开计算器，算了", "listening")[0], "backchannel")
eq("say correction just after a task", _heard("不对，叫发票二", "listening", since_task=5.0)[0], "correct")
eq("a word that only sounds like stop", _heard("听")[0], "not_for_me")
eq("chatter lunch", _heard("今天中午吃什么好呢")[0], "not_for_me")
eq("chatter filler", _heard("嗯嗯好的")[0], "backchannel")
eq("chatter laughing", _heard("哈哈哈哈", "listening")[0], "backchannel")
eq("chatter colleague", _heard("那个报表你昨天发给老王了吗")[0], "not_for_me")
eq("question about the folder", _heard("这个文件夹里有几个文件", "listening")[0], "question")
eq("request url", _heard("github.com", "listening")[0], "request")
eq("repair keeps plain", repair("打开计算器"), "打开计算器")

# --- one sentence cut into pieces by the speaker's pauses
from spacedive.dialogue import announces_more, continues, join  # noqa: E402

eq("announce", announces_more("新建8个文件夹。"), True)
eq("announce not a question", announces_more("这个文件夹里有几个文件"), False)
eq("announce not plain", announces_more("打开计算器"), False)
eq("piece 2 continues", continues("新建8个文件夹。", "分别叫苹果、香蕉、橙子、西瓜。"), True)
s2 = join("新建8个文件夹。", "分别叫苹果、香蕉、橙子、西瓜。")
eq("piece 2 joined", s2, "新建8个文件夹，分别叫苹果、香蕉、橙子、西瓜")
eq("piece 3 continues", continues(s2, "胡桃。"), True)
s3 = join(s2, "胡桃。")
eq("piece 3 joined", s3, "新建8个文件夹，分别叫苹果、香蕉、橙子、西瓜、胡桃")
eq("piece 4 joined", join(s3, "桃子, 芒果, 荔枝。"), "新建8个文件夹，分别叫苹果、香蕉、橙子、西瓜、胡桃、桃子、芒果、荔枝")
eq("stop is not a piece", continues(s3, "停"), False)
eq("chatter is not a piece", continues("打开计算器", "今天中午吃什么"), False)
eq("a new request is not a piece", continues(s3, "打开计算器"), False)
grown = fp2.plan(r"到 D:\\demo 里" + "新建8个文件夹，分别叫苹果、香蕉、橙子、西瓜、胡桃")[0]
first = fp2.plan(r"到 D:\\demo 里" + "新建8个文件夹，分别叫苹果、香蕉、橙子、西瓜")[0]
eq("a grown list is the same commands with more names", ([str(c) for c in grown[:-1]], grown[-1].text), ([str(c) for c in first[:-1]], first[-1].text + "\n胡桃"))

# --- the words shown next to what it is doing
from spacedive.commands import Command as _C  # noqa: E402
from spacedive.phrases import describe  # noqa: E402

eq("words click", describe(_C("click", name="保存")), "点「保存」")
eq("words click by number", describe(_C("click", target=4), "发票"), "点「发票」")
eq("words type", describe(_C("type", text="明天下午三点开会，记得带上合同")), "输入「明天下午三点开会，记得…」")
eq("words shortcut", describe(_C("key", text="ctrl+shift+n")), "新建文件夹")
eq("words folder", describe(_C("folders", text="发票")), "新建文件夹「发票」")
eq("words folders", describe(_C("folders", text="发票\n合同")), "新建 2 个文件夹")
eq("words key", describe(_C("key", text="ctrl+b")), "按 Ctrl+B")
eq("words open app", describe(_C("open", text="calculator")), "打开 计算器")
eq("words open folder", describe(_C("open", text="D:" + chr(92) + "localdive-demo")), "打开 localdive-demo")
eq("words sum", describe(_C("keys", text="esc num1 num2 num8 multiply num3 num6 enter")), "按 128 × 36 =")
eq("words nothing for a look", describe(_C("look")), "")

# --- its own settings: matched from the words, no model
from spacedive import selfset  # noqa: E402
from spacedive.commands import parse as _parse  # noqa: E402
from spacedive.config import Config as _Cfg  # noqa: E402

_c = _Cfg()


def _own(t):
    got = selfset.parse(t, _c)
    return [str(x) for x in got] if got is not None else None


eq("own faster", _own("动作快一点"), ["set action_speed fast"])
eq("own slower, bare", _own("慢一点"), ["set action_speed deliberate"])
eq("own bare word is no setting", _own("快"), None)
eq("own speed word inside a request", _own("快一点打开计算器"), None)
eq("own bigger text", _own("字大一点"), ["set text_scale 1.15"])
eq("own text by number", _own("字号改成1.3"), ["set text_scale 1.3"])
eq("own glass clearer", _own("玻璃再透一点"), ["set glass clear"])
eq("own resume", _own("恢复 Codex"), ["set codex_paused False"])
eq("own pause", _own("只用本地"), ["set codex_paused True"])
eq("no automatic model switching", _own("你自己选模型"), None)
eq("own preset", _own("切到演示模式"), ["preset 演示"])
for t, on in (("打开闲聊过滤", True), ("把闲聊过滤关了吧", False), ("闲聊过滤打开", True), ("关掉闲聊过滤", False)):
    eq("own switch by name: " + t, [c.text for c in selfset.parse(t, _c) or []], [f"ignore_chatter={on}"])
for t in ("打开记事本", "把灯关掉", "打开闲聊过滤的说明"):
    eq("not a setting: " + t, selfset.parse(t, _c), None)
eq("own preset alias", selfset.preset("demo", _c), selfset.PRESETS["演示"])
eq("own system dark mode is not ours", _own("深色模式"), None)
eq("own airplane mode is not ours", _own("飞行模式"), None)
eq("own window snap is not ours", _own("窗口靠左"), None)
eq("own panel left", _own("面板挪到左边"), ["set panel_anchor left"])
eq("own save preset", _own("把现在的设置存成工作"), ["preset save 工作"])
eq("own show", _own("你现在是什么设置"), ["preset show"])
eq("own reset", _own("恢复默认设置"), ["preset reset"])
eq("own by name", _own("把动作速度调到快"), ["set action_speed fast"])
eq("own in captures", _own("录屏里也显示你"), ["set overlay_in_captures True"])
eq("own record", _own("开始录屏"), ["record on"])
eq("own coerce clamps", selfset.coerce("text_scale", "9"), 1.6)
eq("own coerce choice by word", selfset.coerce("action_speed", "快"), "fast")
eq("own coerce bool", selfset.coerce("ignore_chatter", "off"), False)
try:
    selfset.coerce("action_speed", "warp")
    eq("own coerce rejects", True, False)
except ValueError:
    eq("own coerce rejects", True, True)
eq("own model command", str(_parse("set action_speed fast")), "set action_speed fast")
eq("own model command with =", str(_parse("set text_scale=1.3")), "set text_scale 1.3")
eq("own model preset", str(_parse('preset "极速"')), "preset 极速")
eq("own label", selfset.label("action_speed", "fast"), "动作速度 快")
fp2.settings = lambda: _c
eq("own plan: a setting, then a task", [str(c) for c in fp2.plan("动作快一点，然后打开计算器")[0]][:1], ["set action_speed fast"])
eq("own prompt tells the model", "set KEY VALUE" in system_prompt(False), True)

# --- taking things back, slips of the tongue
from spacedive.dialogue import repair as _repair  # noqa: E402
from spacedive.rollback import ROLLBACK as _RB, undo_count as _undo  # noqa: E402

eq("slip: two markers in a row", _repair("把小李的进度改成 70%，不对，说错了，是把小张的进度改成 50%"), "把小张的进度改成 50%")
eq("slip: only the thing is said again", _repair("再写一行 测试进度偏慢，不对，是 测试下周加人"), "再写一行 测试下周加人")
eq("slip: other program", _repair("打开计算器，不对，是画图"), "打开画图")
eq("slip: gives up", _repair("打开计算器，算了"), "")
for _t in ("回退", "刚才那行不要了，回退", "撤销刚才那步", "把刚才加的那行去掉", "恢复原样", "回到之前的样子"):
    eq("rollback heard: " + _t, bool(_RB.match(_t)), True)
for _t in ("撤销", "不要了", "打开计算器", "把第一行加粗"):
    eq("no rollback: " + _t, bool(_RB.match(_t)), False)
eq("undo count: three cells", _undo([("type", "文档\t小陈\t10%\n", "EXCEL.EXE")]), 3)
eq("undo count: going to a cell is no change", _undo([("click", "Name Box", "EXCEL.EXE"), ("key", "ctrl+a", "EXCEL.EXE"), ("type", "A5", "EXCEL.EXE"),
                                                       ("key", "enter", "EXCEL.EXE"), ("type", "文档\t小陈\t10%", "EXCEL.EXE")]), 3)
eq("undo count: one formatting click", _undo([("click", "Name Box", "EXCEL.EXE"), ("type", "A1:C1", "EXCEL.EXE"), ("key", "enter", "EXCEL.EXE"), ("click", "Bold", "EXCEL.EXE")]), 1)
eq("undo count: typing in a word processor is for the model", _undo([("type", "hello", "WINWORD.EXE")]), None)
eq("undo count: a cell picked by pointing", _undo([("tap", "", "EXCEL.EXE"), ("type", "文档\t小陈\t10%\n", "EXCEL.EXE")]), 3)
_MOVED = [("click", "a.txt", "explorer.exe"), ("key", "ctrl+x", "explorer.exe"), ("dclick", "归档", "explorer.exe"), ("key", "ctrl+v", "explorer.exe"), ("key", "alt+left", "explorer.exe")]
eq("undo count: a file that was moved is one change", _undo(_MOVED, guess=True), 1)
eq("undo count: a file that was only cut is none", _undo(_MOVED[1:2]), 0)
eq("undo count: words that were cut", _undo([("key", "ctrl+x", "WINWORD.EXE")]), 1)
eq("undo count: a guess to start from", _undo([("type", "hello", "WINWORD.EXE"), ("click", "Something", "WINWORD.EXE")], guess=True), 1)

# --- prompt variants
eq("prompt text-only has no tap", "tap X Y" in system_prompt(False), False)
eq("prompt vision has tap", "tap X Y" in system_prompt(True), True)
eq("prompt placeholder gone", "{VISION}" in system_prompt(False) + system_prompt(True), False)


class UnitCases(unittest.TestCase):
    def test_command_and_dialogue_examples(self):
        self.assertEqual(fails, 0)


if __name__ == "__main__":
    unittest.main()
