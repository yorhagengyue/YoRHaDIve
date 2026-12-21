"""Long tasks in the programs that are really installed on this PC, on the real desktop.

    python tests/run_apps.py [--brain=auto|local|cloud] [--part=excel,word,ppt,files,paint,taskmgr,web,form,code,music]

Every task is one spoken request with many steps in it, as a person would give it. The result is
checked from what is left behind: the saved workbook, document or deck is opened as a zip and its
cells and text are read; files are looked for on disk. Nothing of the person's own is opened:
documents are new, they are saved into D:\\localdive-demo, browsers run as guest windows, and
only windows this run opened are closed. Chat programs are left alone on purpose.

Results: data/apps_<brain>.json
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from localdive import perception as P  # noqa: E402
from localdive.config import Config  # noqa: E402
from run_real import DATA, DEMO, Real, pids_of, said_has, title_has, user32  # noqa: E402

OFFICE = {"excel.exe", "winword.exe", "powerpnt.exe"}
OURS = OFFICE | {"taskmgr.exe", "code.exe", "qqmusic.exe", "mspaint.exe", "windowsterminal.exe"}


# ---------------------------------------------------------------------------- reading what was saved
def xlsx_cells(path: Path) -> dict[str, tuple[str, str]]:
    """{'A1': (value, formula)} of the first sheet."""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.S):
                shared.append("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
        sheet = z.read(sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]).decode("utf-8")
    cells = {}
    for attrs, body in re.findall(r"<c ([^>]*?)(?:/>|>(.*?)</c>)", sheet, re.S):
        ref = re.search(r'r="([A-Z]+\d+)"', attrs)
        if not ref:
            continue
        v = re.search(r"<v>(.*?)</v>", body or "", re.S)
        f = re.search(r"<f[^>]*>(.*?)</f>", body or "", re.S)
        inline = re.search(r"<t[^>]*>(.*?)</t>", body or "", re.S)
        val = v.group(1) if v else (inline.group(1) if inline else "")
        if 't="s"' in attrs and val.isdigit():
            val = shared[int(val)]
        cells[ref.group(1)] = (val, f.group(1) if f else "")
    return cells


def xlsx_bold_row1(path: Path) -> bool:
    with zipfile.ZipFile(path) as z:
        styles = z.read("xl/styles.xml").decode("utf-8")
        sheet = z.read(sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]).decode("utf-8")
    fonts = re.findall(r"<font>(.*?)</font>|<font/>", re.search(r"<fonts[^>]*>(.*?)</fonts>", styles, re.S).group(1), re.S)
    xfs = re.findall(r"<xf ([^>]*?)/?>", re.search(r"<cellXfs[^>]*>(.*?)</cellXfs>", styles, re.S).group(1), re.S)
    m = re.search(r'<c r="A1"[^>]*?s="(\d+)"', sheet)
    if not m:
        return False
    font_id = re.search(r'fontId="(\d+)"', xfs[int(m.group(1))])
    return bool(font_id) and "<b/>" in (fonts[int(font_id.group(1))] or "") or "<b " in (fonts[int(font_id.group(1))] or "")


def docx_paras(path: Path) -> list[tuple[str, str]]:
    """[(style id, text)] for every paragraph that has text."""
    with zipfile.ZipFile(path) as z:
        doc = z.read("word/document.xml").decode("utf-8")
    out = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", doc, re.S):
        text = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", p, re.S))
        style = re.search(r'<w:pStyle w:val="([^"]+)"', p)
        if text.strip():
            out.append((style.group(1) if style else "", text))
    return out


def pptx_slides(path: Path) -> list[list[str]]:
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                       key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        return [re.findall(r"<a:t>(.*?)</a:t>", z.read(n).decode("utf-8"), re.S) for n in names]


# ---------------------------------------------------------------------------- housekeeping
def adopt(r: Real) -> None:
    """Windows that appeared during this run in the programs it drives are its own."""
    for w in r.new():
        if w.process.lower() in OURS:
            r.mine.add(w.hwnd)


def close_ours(r: Real) -> None:
    """Close this run's own program windows; a "save changes?" box is answered with No. A program
    this run started that still has not gone after that is ended, so the next task starts clean."""
    for _ in range(4):
        adopt(r)
        live = [h for h in r.mine if user32.IsWindow(h)]
        if not live:
            break
        for h in live:
            user32.PostMessageW(h, 0x0010, 0, 0)
        time.sleep(1.3)
        fg = user32.GetForegroundWindow()
        if fg and fg not in r.before and P.process_name(P.window_pid(fg)).lower() in OURS:
            r.agent.input.focus_window(fg)             # "save your changes?": No
            r.agent.input.presses(["n"])
            time.sleep(0.9)
    old = getattr(r, "old_pids", {})
    for image in OURS:
        for pid in pids_of(image) - old.get(image, set()):
            if image in OFFICE or image == "taskmgr.exe":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    r.close_mine()


def file_check(name: str, read, test):
    """Wait for a saved file, read it, test it. `test` returns (ok, what was found)."""
    def check(r: Real):
        path = DEMO / name
        if not path.exists():
            return False, f"没有存出 {name}；文件夹里有 {r.folders()}"
        try:
            got = read(path)
        except (zipfile.BadZipFile, KeyError, PermissionError, AttributeError) as e:
            return False, f"{name} 读不出来：{type(e).__name__}"
        return test(got)
    return check


def has_all(text: str, *words: str) -> bool:
    return all(w in text for w in words)


# ---------------------------------------------------------------------------- the tasks
def excel(r: Real) -> None:
    part = "Excel"
    r.fresh_demo()

    def sheet_ok(c):
        head = [c.get(k, ("", ""))[0] for k in ("A1", "B1", "C1", "D1")]
        rows = {c.get(f"A{i}", ("", ""))[0]: i for i in range(2, 8)}
        ok = head == ["姓名", "语文", "数学", "总分"] and {"张三", "李四", "王五"} <= set(rows)
        sums = {}
        for name, want in (("张三", 175), ("李四", 170), ("王五", 164)):
            i = rows.get(name)
            v, f = c.get(f"D{i}", ("", "")) if i else ("", "")
            sums[name] = (v, bool(f))
            ok = ok and v.split(".")[0] == str(want)
        formulas = sum(1 for v in sums.values() if v[1])
        return ok and formulas == 3, f"表头 {head}，总分 {{{', '.join(f'{k}:{v[0]}' for k, v in sums.items())}}}，{formulas} 个是公式"

    r.step(part, "建表、填数、公式、另存",
           r"打开 Excel 新建一个空白工作簿，第一行写 姓名、语文、数学、总分，下面填三个学生：张三 90 85，李四 78 92，王五 88 76，"
           r"总分那一列用公式算出来，然后另存为 D:\localdive-demo\成绩.xlsx",
           file_check("成绩.xlsx", xlsx_cells, sheet_ok), 300, answer=True)
    adopt(r)

    def edited(c):
        rows = {c.get(f"A{i}", ("", ""))[0]: i for i in range(2, 8)}
        i = rows.get("李四")
        math, total = (c.get(f"C{i}", ("", ""))[0], c.get(f"D{i}", ("", ""))[0]) if i else ("", "")
        bold = xlsx_bold_row1(DEMO / "成绩.xlsx")
        return math.split(".")[0] == "95" and total.split(".")[0] == "173" and bold, f"李四 数学 {math} 总分 {total}，第一行加粗：{bold}"

    r.step(part, "改一个数、加粗表头、保存", "把李四的数学改成 95，再把第一行加粗，然后保存",
           file_check("成绩.xlsx", xlsx_cells, edited), 240, answer=True)
    close_ours(r)


def word(r: Real) -> None:
    part = "Word"
    r.fresh_demo()

    def doc_ok(paras):
        text = "\n".join(t for _, t in paras)
        first_style = paras[0][0] if paras else ""
        heading = paras and "本周周报" in paras[0][1] and first_style.lower() in ("1", "heading1", "标题1", "2")
        return bool(heading) and has_all(text, "完成了界面改版", "修了五个问题", "下周做测试"), \
            f"{len(paras)} 段，首段样式 {first_style!r}：{[t[:10] for _, t in paras][:5]}"

    r.step(part, "写标题和三行、设样式、另存",
           r"打开 Word 新建空白文档，第一行写 本周周报 并设成标题 1 样式，下面写三行：完成了界面改版、修了五个问题、下周做测试，"
           r"然后另存为 D:\localdive-demo\周报.docx",
           file_check("周报.docx", docx_paras, doc_ok), 300, answer=True)
    close_ours(r)


def ppt(r: Real) -> None:
    part = "PowerPoint"
    r.fresh_demo()

    def deck_ok(slides):
        flat = [" ".join(s) for s in slides]
        # PowerPoint itself capitalises the first letter of a line as it is typed, for a person too
        ok = len(slides) == 2 and "localdive" in flat[0].lower() and "演示" in flat[0] and "12" in flat[0] and "三个要点" in flat[1]
        return ok, f"{len(slides)} 页：{[f[:34] for f in flat]}"

    r.step(part, "两页幻灯片、另存",
           r"打开 PowerPoint 新建空白演示文稿，标题写 localdive 演示，副标题写 2026 年 12 月，再加一页，标题写 三个要点，"
           r"然后另存为 D:\localdive-demo\演示.pptx",
           file_check("演示.pptx", pptx_slides, deck_ok), 300, answer=True)
    close_ours(r)


def files(r: Real) -> None:
    part = "文件"
    r.fresh_demo(("会议.txt", "清单.txt", "草稿.txt", "照片一.jpg", "照片二.jpg", "表.csv"))
    r.open_demo()

    def moved(rr: Real):
        inside = sorted(p.name for p in (DEMO / "文本").iterdir()) if (DEMO / "文本").is_dir() else []
        left = sorted(p.name for p in DEMO.iterdir() if p.is_file())
        ok = inside == ["会议.txt", "清单.txt", "草稿.txt"] and left == ["照片一.jpg", "照片二.jpg", "表.csv"]
        return ok, f"文本 里有 {inside}；外面还剩 {left}"

    r.step(part, "挑出一类文件，移进新文件夹", "把这个文件夹里所有的 txt 文件移到一个新建的叫 文本 的文件夹里", moved, 240, answer=True)

    def renamed(rr: Real):
        names = sorted(p.name for p in DEMO.iterdir() if p.is_file())
        return names == ["2026-照片一.jpg", "2026-照片二.jpg", "表.csv"], f"外面的文件：{names}"

    r.step(part, "给一类文件都加前缀", "把两张 jpg 照片的名字前面都加上 2026-", renamed, 240, answer=True)
    r.close_mine()


def paint(r: Real) -> None:
    part = "画图"
    r.fresh_demo()

    def drawn(rr: Real):
        h = rr.paint()
        if not h:
            return False, "没有画图窗口"
        shot = rr.per.screenshot(h, 2400)
        if not shot:
            return False, "截不到画图窗口"
        import base64
        import io

        import numpy as np
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(shot["b64"]))).convert("RGB")
        img.save(DATA / "_paint.png")                       # this run's own Paint window, for a look afterwards
        a = np.asarray(img).astype(int)
        body = a[a.shape[0] // 4:, :]                     # below the ribbon
        red = ((body[..., 0] > 190) & (body[..., 1] < 80) & (body[..., 2] < 80)).sum()
        return red > 400, f"画布上有 {int(red)} 个红色像素"

    r.step(part, "选颜色、选形状、画出来", "打开画图，选红色，画一个圆", drawn, 300, answer=True)
    close_ours(r)


def taskmgr(r: Real) -> None:
    part = "任务管理器"
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=0x08000000).stdout
    mem: dict[str, int] = {}
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) >= 5:
            mem[cols[0]] = mem.get(cols[0], 0) + int(re.sub(r"\D", "", cols[4]) or 0)
    top = [n for n, _ in sorted(mem.items(), key=lambda kv: -kv[1])[:6]]

    def named(rr: Real):
        said = rr.said().lower()
        hit = [n for n in top if n.lower().removesuffix(".exe") in said]
        return bool(hit), f"它说：{rr.said()[:60]!r}；按进程名合计内存最多的几个：{[n.removesuffix('.exe') for n in top[:4]]}"

    r.step(part, "打开、按内存排序、读出第一名", "打开任务管理器，按内存从高到低排，告诉我占内存最多的是哪个程序", named, 240, answer=True)
    close_ours(r)


def web(r: Real) -> None:
    part = "Chrome"
    h = r.guest("chrome")
    if not h:
        r.row(part, "打开访客窗口", False, "没有出现新的浏览器窗口", 0)
        return

    def read_answer(rr: Real):
        said = rr.said()
        return bool(re.search(r"3\.\d+", said)) and "python" in P.window_title(h).lower(), f"它说：{said[:70]!r}；页面：{P.window_title(h)[:30]!r}"

    r.step(part, "开网站、找到下载页、读版本号", "打开 python.org，进到下载页面，告诉我现在最新的 Python 版本号是多少", read_answer, 240)
    r.step(part, "站内搜索、进词条、读一段回答",
           "打开中文维基百科，搜索 清华大学，进入词条，告诉我它的校训是什么", said_has("自强不息"), 240)
    r.close_mine()


def form(r: Real) -> None:
    part = "网页表单"
    h = r.guest("chrome")
    if not h:
        r.row(part, "打开访客窗口", False, "没有出现新的浏览器窗口", 0)
        return

    def sent(rr: Real):
        # the site answers with the order as plain text, which is not in the control listing: ask the
        # browser for the text of the page itself (this run's own guest window)
        text = ""
        try:
            U = P.U
            root = rr.per.uia.ElementFromHandle(h)
            doc = root.FindFirst(U.TreeScope_Descendants,
                                 rr.per.uia.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_DocumentControlTypeId))
            pat = doc.GetCurrentPattern(U.UIA_TextPatternId).QueryInterface(U.IUIAutomationTextPattern)
            text = pat.DocumentRange.GetText(20000) or ""
        except Exception as e:  # noqa: BLE001
            text = f"<page text not readable: {type(e).__name__}>"
        text = text.replace(" ", "")
        ok = P.window_title(h).startswith("httpbin.org/post") and has_all(text, "13800000000", "large", "bacon")
        found = [w for w in ("13800000000", "large", "bacon", "custname") if w in text]
        return ok, f"提交后到了 {P.window_title(h)[:16]!r}，页面上认出 {found}；动手前问过：{rr.asked[:1]}；它说：{rr.said()[:30]!r}"

    r.step(part, "填五项、提交前先问",
           "打开 httpbin.org/forms/post，顾客名字填 张三，电话填 13800000000，披萨尺寸选大号，配料加培根，然后提交",
           sent, 300, answer=True)
    r.close_mine()


def code(r: Real) -> None:
    part = "VS Code"
    r.fresh_demo()
    (DEMO / "code").mkdir()

    def saved(rr: Real):
        f = DEMO / "code" / "hello.py"
        if not f.exists():
            return False, f"没有 hello.py；code 里有 {sorted(p.name for p in (DEMO / 'code').iterdir())}"
        text = f.read_text("utf-8", errors="replace")
        return "print" in text and "hello" in text.lower(), f"hello.py 内容：{text.strip()[:50]!r}"

    r.step(part, "新建文件、写一行、另存到指定位置",
           r"打开 VS Code，新建一个文件，写一行 print('hello')，然后另存为 D:\localdive-demo\code\hello.py",
           saved, 300, answer=True)
    close_ours(r)


def music(r: Real) -> None:
    part = "QQ音乐"
    was = pids_of("QQMusic.exe")

    def searched(rr: Real):
        typed = [a for a in rr.actions if a.startswith("type")]
        opened = any(w.process.lower() == "qqmusic.exe" for w in P.list_windows())
        return opened and any("晴天" in a for a in typed), f"窗口{'开了' if opened else '没开'}；输入过：{[a[5:25] for a in typed][:3]}；它说：{rr.said()[:40]!r}"

    r.step(part, "打开、找到搜索框、搜一首歌", "打开 QQ 音乐，搜索 周杰伦 晴天", searched, 240, answer=False)
    if not was:                                           # it was not running before: this run started it
        for pid in pids_of("QQMusic.exe"):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)   # closing its window only sends it to the tray


def cross(r: Real) -> None:
    part = "跨软件"
    # 1. read a figure on a web page, carry it into a spreadsheet, save
    r.fresh_demo()
    h = r.guest("chrome")

    def carried(c):
        a1, b1 = c.get("A1", ("", ""))[0], c.get("B1", ("", ""))[0]
        return a1 == "Python" and bool(re.fullmatch(r"3\.\d+(?:\.\d+)?", b1)), f"A1 {a1!r}，B1 {b1!r}"

    if h:
        r.step(part, "网页上读一个数，写进表格，存盘",
               r"在这个浏览器里打开 python.org 的下载页，看最新的 Python 版本号，然后打开 Excel 新建空白工作簿，A1 写 Python，B1 写那个版本号，"
               r"另存为 D:\localdive-demo\版本.xlsx", file_check("版本.xlsx", xlsx_cells, carried), 300, answer=True)
    close_ours(r)

    # 2. work something out in one program, write it up in another
    def written(paras):
        text = "".join(t for _, t in paras).replace(",", "").replace(" ", "")
        return "7006652" in text, f"文档内容：{[t[:20] for _, t in paras][:3]}"

    r.step(part, "计算器算完，写进文档，存盘",
           r"打开计算器算 1234 乘以 5678，然后打开 Word 新建空白文档，写一句 结果是 再加上算出来的数，另存为 D:\localdive-demo\结果.docx",
           file_check("结果.docx", docx_paras, written), 300, answer=True)
    close_ours(r)

    # 3. a command line: run something and read the answer back
    want = subprocess.run(["python", "--version"], capture_output=True, text=True, creationflags=0x08000000)
    version = (want.stdout or want.stderr).strip().replace("Python ", "")
    if pids_of("WindowsTerminal.exe"):
        # a terminal of the person's own is open; "打开终端" would bring it forward and type into their session
        print("skip [跨软件] 开终端、跑一条命令：已经有终端窗口开着，不往别人的会话里打字", flush=True)
    else:
        r.step(part, "开终端、跑一条命令、读回结果", "打开终端，运行 python --version，告诉我输出的版本号",
               lambda rr: (bool(version) and version in rr.said(), f"它说：{rr.said()[:40]!r}，实际 {version}"), 240, answer=True)
        close_ours(r)


def interrupt(r: Real) -> None:
    """A long task in a real program, with a person who cuts in, lets it go on, and corrects it afterwards."""
    part = "长任务里插话"
    r.fresh_demo()
    r.clear()
    r.answer = True
    t0 = time.perf_counter()
    r.voice(r"打开 Excel 新建一个空白工作簿，第一行写 姓名、语文、数学、总分，下面填三个学生：张三 90 85，李四 78 92，王五 88 76，"
            r"总分那一列用公式算出来，然后另存为 D:\localdive-demo\成绩.xlsx")
    r.until(lambda: any(w.process.lower() == "excel.exe" for w in r.new()), 20)
    time.sleep(0.6)
    r.voice("等一下")
    paused = r.until(lambda: r.agent.state == "paused", 6)
    time.sleep(2.0)
    still = r.agent.state == "paused"
    r.voice("继续")
    r.idle(240)
    first = (DEMO / "成绩.xlsx").exists()
    r.row(part, "做到一半说「等一下」，再说「继续」", paused >= 0 and still and first,
          f"{paused * 1000:.0f} 毫秒后停住，等了 2 秒没动，说继续后{'做完并存出了文件' if first else '没存出文件'}", time.perf_counter() - t0)
    adopt(r)

    def fixed(c):
        rows = {c.get(f"A{i}", ("", ""))[0]: i for i in range(2, 8)}
        i = rows.get("王五")
        chinese, total = (c.get(f"B{i}", ("", ""))[0], c.get(f"D{i}", ("", ""))[0]) if i else ("", "")
        return chinese.split(".")[0] == "98" and total.split(".")[0] == "174", f"王五 语文 {chinese} 总分 {total}"

    r.step(part, "做完后纠正一个数，并让它保存", "不对，王五的语文是 98，改过来再保存",
           file_check("成绩.xlsx", xlsx_cells, fixed), 240, answer=True)
    shot = next((r.per.screenshot(w.hwnd, 2000) for w in r.new() if w.process.lower() == "excel.exe"), None)
    if shot:                                              # this run's own workbook, for a look afterwards
        import base64
        (DATA / "_excel.jpg").write_bytes(base64.b64decode(shot["b64"]))
    close_ours(r)


PARTS = {"cross": cross, "interrupt": interrupt, "excel": excel, "word": word, "ppt": ppt, "files": files, "paint": paint, "taskmgr": taskmgr,
         "web": web, "form": form, "code": code, "music": music}


def main() -> int:
    brain = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--brain=")), "auto")
    parts = next((a.split("=", 1)[1].split(",") for a in sys.argv[1:] if a.startswith("--part=")), list(PARTS))
    cfg = Config()                                        # the defaults, whatever config.json says
    cfg.brain = brain
    cfg.save = lambda: None                               # a test run leaves the person's settings alone
    for a in sys.argv[1:]:
        if a.startswith("--set="):
            k, _, v = a[6:].partition("=")
            cur = getattr(cfg, k)
            setattr(cfg, k, v.lower() == "true" if isinstance(cur, bool) else type(cur)(v))
    r = Real(cfg)
    r.old_pids = {image: pids_of(image) for image in OURS}      # what was running before: never ended by this run
    gears: list[str] = []
    inner = r.emit

    trace = open(DATA / "apps_trace.log", "a", encoding="utf-8")  # noqa: SIM115 - every step of every task, for reading afterwards

    def emit(ev: dict) -> None:
        if ev["type"] == "gear":
            gears.append(f"{ev.get('to')}:{ev.get('why')}")
        if ev["type"] in ("task", "log", "say", "gear", "confirm", "error", "task_done", "setting"):
            trace.write(time.strftime("%H:%M:%S ") + json.dumps(ev, ensure_ascii=False) + "\n")
            trace.flush()
        inner(ev)

    r.agent.emit = emit
    row = r.row

    def row_with_gear(part, name, ok, detail, secs=None):
        row(part, name, ok, detail, secs)
        r.rows[-1]["brain"], r.rows[-1]["gear"] = r.last.get("brain"), list(gears)
        print(f"       大脑 {r.last.get('brain')}，换档 {gears or '无'}，{r.last.get('steps')} 步，模型 {round((r.last.get('ms_model') or 0) / 1000, 1)}s", flush=True)
        gears.clear()

    r.row = row_with_gear
    r.agent.start()
    try:
        if not r.ready.wait(180):
            print("agent not ready")
            return 1
        for p in parts:
            try:
                PARTS[p](r)
            except Exception as e:  # noqa: BLE001 - one part failing must not stop the others
                r.row(p, "跑这一部分时出错", False, f"{type(e).__name__}: {e}", 0)
            finally:
                r.agent.stop()
                r.idle(8)
                close_ours(r)
    finally:
        r.agent.stop()
        r.agent.quit()
        r.close_mine()
    out = DATA / f"apps_{brain}.json"
    prev = {}
    if out.exists():
        try:
            prev = {(x["part"], x["name"]): x for x in json.loads(out.read_text("utf-8")).get("rows", [])}
        except (ValueError, KeyError):
            prev = {}
    for x in r.rows:
        prev[(x["part"], x["name"])] = x
    spent = {b.model: b.spent for b in (r.agent.cloud_brain, r.agent.long_brain) if b is not None and getattr(b, "spent", None)}
    out.write_text(json.dumps({"brain": brain, "when": time.strftime("%Y-%m-%d %H:%M"), "rows": list(prev.values()),
                               "tokens": spent}, ensure_ascii=False, indent=1), "utf-8")
    ok = sum(x["ok"] for x in r.rows)
    print(f"\n{brain}: {ok}/{len(r.rows)}" + (f"  cloud tokens {spent}" if spent else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
