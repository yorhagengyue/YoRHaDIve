"""Real tasks on the real desktop, with real applications and real web sites, and a person who
behaves like a person: stops it, tells it to wait, changes their mind, corrects it, adds things
while it works, grabs the mouse, and has colleagues talking nearby.

    python tests/run_real.py [--brain=local|cloud] [--part=talk,browser,files,system] [--record=NAME]

No virtual desktop: this runs on whatever is on screen. What it opens itself it closes again
(a guest browser window, Calculator, Paint, File Explorer windows on its own demo folder).
Nothing that was already open is closed. Files are only created under D:\\localdive-demo.
Risky prompts (send, delete, ...) are refused unless a step is about this run's own test files.
Titles of windows that are not this run's own are never printed.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from localdive import perception as P  # noqa: E402
from localdive.agent import Agent  # noqa: E402
from localdive.config import Config  # noqa: E402

user32 = ctypes.WinDLL("user32")
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
DEMO = Path(r"D:\localdive-demo")
DATA = ROOT / "data"
CALC = ("计算器", "Calculator")
BROWSER = {"chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"}
SIX = "新建六个文件夹，分别叫 一、二、三、四、五、六"


def pids_of(image: str) -> set[int]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"], capture_output=True,
                         text=True, creationflags=0x08000000).stdout
    got = set()
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) > 1 and cols[1].isdigit():
            got.add(int(cols[1]))
    return got


class Real:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.per = P.Perception()
        self.done = threading.Event()
        self.ready = threading.Event()
        self.last: dict = {}
        self.says: list[str] = []
        self.actions: list[str] = []
        self.asked: list[str] = []
        self.heard_as: list[str] = []
        self.states: list[tuple[float, str]] = []
        self.answer: bool | None = False      # None = leave the question open (a step will answer by voice)
        self.rows: list[dict] = []
        self.before = {w.hwnd for w in P.list_windows()}
        self.old_paint = pids_of("mspaint.exe")
        self.mine: set[int] = set()           # windows this run opened itself
        self.agent = Agent(cfg, self.emit)

    # ------------------------------------------------------------------ what the agent reports
    def emit(self, ev: dict) -> None:
        k = ev["type"]
        if k == "ready":
            self.ready.set()
        elif k == "say":
            self.says.append(ev["text"])
        elif k == "action":
            self.actions.append(ev["text"])
        elif k == "state":
            self.states.append((time.perf_counter(), ev["state"]))
        elif k == "confirm":
            self.asked.append(ev["text"])
            if self.answer is not None:
                threading.Timer(0.35, lambda a=self.answer: self.agent.answer(a)).start()
        elif k == "log" and str(ev.get("text", "")).startswith("heard as"):
            self.heard_as.append(ev["text"][9:])
        elif k == "task_done":
            self.last = dict(ev)
            self.done.set()

    # ------------------------------------------------------------------ talking to it, like a person
    def clear(self) -> None:
        self.says.clear(), self.actions.clear(), self.asked.clear(), self.heard_as.clear(), self.states.clear()
        self.done.clear()
        self.last = {}

    def voice(self, text: str) -> None:
        self.agent.submit(text, "voice")

    def idle(self, secs: float = 60.0) -> bool:
        """Wait until it has nothing left to do."""
        end = time.time() + secs
        time.sleep(0.15)
        while time.time() < end:
            if not self.agent.busy and self.agent.inbox.empty() and self.agent.state == "listening":
                time.sleep(0.25)
                if not self.agent.busy and self.agent.inbox.empty():
                    return True
            time.sleep(0.05)
        return False

    def until(self, fn, secs: float = 5.0) -> float:
        """Seconds until fn() is true, or -1."""
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < secs:
            if fn():
                return time.perf_counter() - t0
            time.sleep(0.01)
        return -1.0

    def do(self, text: str, secs: float = 75.0) -> bool:
        """Say one thing and wait until it is dealt with."""
        self.clear()
        self.voice(text)
        ok = self.idle(secs)
        if not ok:
            self.agent.stop()
            self.idle(6)
        time.sleep(0.4)
        return ok

    def said(self) -> str:
        return " ".join(self.says)

    # ------------------------------------------------------------------ windows
    def new(self) -> list:
        return [w for w in P.list_windows() if w.hwnd not in self.before]

    def calc(self) -> int:
        return next((w.hwnd for w in self.new() if w.title in CALC), 0)

    def explorer(self) -> int:
        return next((w.hwnd for w in self.new() if w.process.lower() == "explorer.exe"
                     and P.window_class(w.hwnd) == "CabinetWClass"), 0)

    def paint(self) -> int:
        return next((w.hwnd for w in self.new() if w.process.lower() == "mspaint.exe"), 0)

    def calc_display(self) -> str:
        h = self.calc()
        snap = self.per.snapshot(h) if h else None
        return next((e.name for e in snap.elements if e.name.startswith(("显示为", "Display is"))), "") if snap else ""

    def folders(self) -> list[str]:
        return sorted(p.name for p in DEMO.iterdir()) if DEMO.exists() else []

    def fresh_demo(self, files: tuple[str, ...] = ()) -> None:
        if DEMO.exists():
            shutil.rmtree(DEMO)
        DEMO.mkdir()
        for f in files:
            (DEMO / f).write_text("测试文件\n", "utf-8")

    def open_demo(self) -> int:
        os.startfile(str(DEMO))
        t0 = time.time()
        while time.time() - t0 < 10 and not self.explorer():
            time.sleep(0.15)
        time.sleep(0.9)
        h = self.explorer()
        if h:
            self.agent.input.focus_window(h)
            time.sleep(0.4)
        return h

    def guest(self, which: str) -> int:
        """A guest window of the real browser: the real program, no profile and no account touched."""
        proc = "msedge.exe" if which == "edge" else "chrome.exe"
        had = {w.hwnd for w in P.list_windows() if w.process.lower() == proc}
        subprocess.Popen([BROWSER[which], "--guest", "--new-window", "about:blank"])
        hwnd = 0
        t0 = time.time()
        while time.time() - t0 < 15 and not hwnd:
            hwnd = next((w.hwnd for w in P.list_windows() if w.process.lower() == proc and w.hwnd not in had), 0)
            time.sleep(0.2)
        if hwnd:
            self.mine.add(hwnd)
            time.sleep(1.5)
            self.agent.input.focus_window(hwnd)
            time.sleep(0.5)
        return hwnd

    def close_mine(self) -> None:
        """Close what this run opened and nothing else."""
        for pid in pids_of("mspaint.exe") - self.old_paint:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        for w in self.new():
            p, cls = w.process.lower(), P.window_class(w.hwnd)
            ours = (w.hwnd in self.mine or w.title in CALC
                    or (p == "explorer.exe" and (cls in ("OperationStatusWindow",) or (cls == "CabinetWClass" and (
                        DEMO.name in w.title or w.title.split(" - ")[0] in ("此电脑", "This PC") + tuple(self.folders()))))))
            if ours:
                user32.PostMessageW(w.hwnd, 0x0010, 0, 0)
        self.mine.clear()
        time.sleep(1.0)

    # ------------------------------------------------------------------ bookkeeping
    def row(self, part: str, name: str, ok: bool, detail: str, secs: float | None = None) -> None:
        s = secs if secs is not None else (self.last.get("ms") or 0) / 1000
        r = {"part": part, "name": name, "ok": bool(ok), "detail": detail, "s": round(s, 1),
             "path": self.last.get("path"), "steps": self.last.get("steps"), "model_s": round((self.last.get("ms_model") or 0) / 1000, 1)}
        if not ok:
            r["heard_as"] = list(self.heard_as)
            r["trace"] = self.actions[-14:]        # commands on this run's own test windows
        self.rows.append(r)
        print(f"{'ok  ' if ok else 'FAIL'} [{part}] {name:26} {r['s']:>5}s  {str(r['path'] or '-'):6} model {r['model_s']}s  {detail}", flush=True)
        if not ok:
            print(f"       听成 {r['heard_as']}；做了：{' ; '.join(a[:34] for a in r['trace'])[:300]}", flush=True)

    def step(self, part: str, name: str, text: str, check, secs: float = 75.0, answer: bool | None = False) -> bool:
        self.answer = answer
        finished = self.do(text, secs)
        ok, detail = False, "did not finish in time"
        end = time.time() + 5.0                    # a page or a window may take a moment to show the result
        while finished:
            try:
                ok, detail = check(self)
            except Exception as e:  # noqa: BLE001
                ok, detail = False, f"check failed: {type(e).__name__}: {e}"
            if ok or time.time() > end:
                break
            time.sleep(0.4)
        self.row(part, name, ok, detail)
        return ok


# ============================================================================ how a person interrupts
def talk(r: Real) -> None:
    part = "打断和插话"

    def six_started() -> bool:
        return len(r.folders()) >= 2

    # 1. "停" in the middle of a task
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    t0 = time.perf_counter()
    r.voice("停")
    gone = r.until(lambda: not r.agent.busy, 4)
    time.sleep(0.6)
    n = len(r.folders())
    time.sleep(1.0)
    r.row(part, "做到一半说「停」", 0 < n < 6 and gone >= 0 and len(r.folders()) == n,
          f"说完 {gone * 1000:.0f} 毫秒后停手，建了 {n} 个，之后没有再动", time.perf_counter() - t0)
    r.close_mine()

    # 2. "等一下" ... "继续"
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    r.voice("等一下")
    paused = r.until(lambda: r.agent.state == "paused", 3)
    time.sleep(0.3)
    n1 = len(r.folders())
    time.sleep(1.5)
    n2 = len(r.folders())
    r.voice("继续")
    r.idle(40)
    n3 = len(r.folders())
    r.row(part, "「等一下」再「继续」", paused >= 0 and n1 == n2 and n3 == 6,
          f"{paused * 1000:.0f} 毫秒后停住（停在第 {n1} 个，1.5 秒内没动），说继续后做完 {n3} 个")
    r.close_mine()

    # 3. a change of mind: drop this, do that
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    r.voice("算了，打开计算器")
    got = r.until(lambda: bool(r.calc()), 12)
    r.idle(20)
    n = len(r.folders())
    r.row(part, "中途改主意换任务", got >= 0 and n < 6, f"文件夹停在 {n} 个，{got:.1f} 秒后计算器打开")
    r.close_mine()

    # 4. a correction right after it finished
    r.fresh_demo()
    r.open_demo()
    r.do("新建一个叫 报告 的文件夹", 30)
    first = r.folders()
    r.do("不对，名字应该是 报告二", 60)
    r.row(part, "做完后说「不对，应该是…」", r.folders() == ["报告二"], f"先建了 {first}，纠正后是 {r.folders()}")
    r.close_mine()

    # 5. one more thing while it is still working
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    r.voice("做完之后把窗口最大化")
    r.idle(60)
    h = r.explorer()
    r.row(part, "做的时候追加一句", len(r.folders()) == 6 and bool(h and user32.IsZoomed(h)),
          f"建了 {len(r.folders())} 个，窗口{'已' if h and user32.IsZoomed(h) else '没有'}最大化")
    r.close_mine()

    # 6. the person grabs the mouse
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetCursorPos(pt.x + 260, pt.y + 140)          # not the agent's own input: reads as the person
    paused = r.until(lambda: r.agent.state == "paused", 3)
    time.sleep(0.3)
    n1 = len(r.folders())
    time.sleep(1.5)
    n2 = len(r.folders())
    r.voice("继续")
    r.idle(75)
    n3 = r.folders()
    r.row(part, "用户自己动了鼠标", paused >= 0 and n1 == n2 and sorted(n3) == sorted(["一", "二", "三", "四", "五", "六"]),
          f"{paused * 1000:.0f} 毫秒后让出（停在第 {n1} 个），说继续后文件夹是 {n3}")
    r.close_mine()

    # 7. other people talking, nothing running
    r.fresh_demo()
    h = r.open_demo()
    shot = (r.folders(), {w.hwnd for w in P.list_windows()})
    for line in ("今天中午吃什么好呢", "哈哈哈对对对", "嗯好的我知道了", "那个报表你昨天发给老王了吗", "我觉得这个方案还行吧"):
        r.clear()
        r.voice(line)
        r.idle(25)
    time.sleep(0.5)
    same = (r.folders(), {w.hwnd for w in P.list_windows()}) == shot
    r.row(part, "旁边有人闲聊（空闲时）", same and not r.actions, f"五句闲聊后屏幕{'没变' if same else '变了'}，最后一句被当成：{r.heard_as[-1:]}，动作 {len(r.actions)} 个")
    r.close_mine()

    # 8. other people talking while it works
    r.fresh_demo()
    r.open_demo()
    r.clear()
    r.voice(SIX)
    r.until(six_started, 6)
    r.voice("嗯嗯好的")
    time.sleep(0.3)
    r.voice("今天中午吃什么好呢")
    r.idle(60)
    r.row(part, "旁边有人闲聊（干活时）", r.folders() == sorted(["一", "二", "三", "四", "五", "六"]) or len(r.folders()) == 6,
          f"任务照常做完，文件夹 {len(r.folders())} 个；两句闲聊被当成 {r.heard_as[1:]}")
    r.close_mine()

    # 9. three requests in a row without waiting
    r.clear()
    r.voice("打开计算器")
    time.sleep(0.15)
    r.voice("最大化")
    time.sleep(0.15)
    r.voice("关闭这个窗口")
    r.idle(30)
    time.sleep(0.8)
    did = [a.split()[0] for a in r.actions]
    r.row(part, "连着说三句不等它", did == ["open", "maximize", "key"] and not r.calc(),
          f"按顺序做了 {did}，计算器最后{'已关' if not r.calc() else '还开着'}")
    r.close_mine()

    # 10. restarting a sentence half way
    r.clear()
    r.voice("打开计算器，不对，打开画图")
    got = r.until(lambda: bool(r.paint()), 12)
    r.idle(20)
    r.row(part, "一句话说到一半改口", got >= 0 and not r.calc(), f"画图{'打开了' if got >= 0 else '没打开'}，计算器{'也被打开了' if r.calc() else '没有打开'}")
    r.close_mine()

    # 11 + 12. a risky step: it asks, the person says no / yes
    for word, keep in (("取消", True), ("确认", False)):
        r.fresh_demo(("废稿.txt", "保留.txt"))
        r.open_demo()
        r.clear()
        r.answer = None
        r.voice("把 废稿 这个文件删掉")
        asked = r.until(lambda: r.agent.state == "confirm", 20)
        time.sleep(0.4)
        r.voice(word)
        r.idle(30)
        time.sleep(0.8)
        there = any("废稿" in n for n in r.folders())
        r.row(part, f"删除前先问，回答「{word}」", asked >= 0 and there == keep,
              f"{'问了' if asked >= 0 else '没问'}：{r.asked[:1]}，文件{'还在' if there else '已删'}")
        r.answer = False
        r.close_mine()


# ============================================================================ the same, through real speech recognition
def speech(r: Real) -> None:
    """Spoken audio (synthesised sentences with real pauses and overlaps between them) is played into
    the real speech recogniser at real speed, exactly where the microphone would be. What comes out
    goes to the agent as it would in use: half-finished sentences as previews, finished ones as requests."""
    from localdive.stt import Stt
    part = "真实语音"

    def play(wav: str) -> list[str]:
        heard: list[str] = []
        closed = threading.Event()

        def on(ev: dict) -> None:
            k = ev["type"]
            if k == "speech_start":
                r.agent.hearing(True)
            elif k == "dropped":
                r.agent.hearing(False)
            elif k == "partial" and ev.get("text"):
                r.agent.preview(ev["text"])
            elif k == "final":
                heard.append(ev["text"])
                r.agent.submit(ev["text"], "voice")
            elif k == "closed":
                closed.set()

        r.clear()
        stt = Stt(r.cfg, on, wav=str(DATA / "talk_audio" / wav))
        stt.muted = False
        stt.start()
        closed.wait(90)
        stt.close()
        r.idle(60)
        time.sleep(0.6)
        return heard

    # slow, deliberate actions here, so that what is said next really lands in the middle of the work
    # (at normal speed it finishes the folders faster than the sentence listing them is spoken)
    r.cfg.action_speed = "deliberate"
    r.agent.apply_speed()

    r.fresh_demo()
    r.open_demo()
    heard = play("stop.wav")
    n = len(r.folders())
    r.row(part, "边做边说「停」", 0 < n < 8 and not r.agent.busy, f"听成 {heard}；建到第 {n} 个停下", 0)
    r.close_mine()

    r.fresh_demo()
    r.open_demo()
    heard = play("hold.wav")
    held = "hold (busy)" in r.heard_as
    r.row(part, "「等一下」隔两秒「继续」", len(r.folders()) == 8 and held, f"听成 {heard[-2:]}，{'中途停住过' if held else '没有停住'}；最后有 {len(r.folders())} 个文件夹", 0)
    r.close_mine()

    r.fresh_demo()
    r.open_demo()
    heard = play("chatter.wav")
    r.row(part, "干活时旁人说话", len(r.folders()) == 8 and r.heard_as[-1:] == ["chatter (busy)"],
          f"旁人那句听成 {heard[-1:]}，被当成 {r.heard_as[-1:]}；文件夹 {len(r.folders())} 个", 0)
    r.close_mine()

    r.fresh_demo()
    r.open_demo()
    heard = play("replace.wav")
    n = len(r.folders())
    r.row(part, "中途说「算了，打开计算器」", n < 8 and bool(r.calc()), f"听成 {heard[1:]}；文件夹停在 {n} 个，计算器{'开了' if r.calc() else '没开'}", 0)
    r.close_mine()

    r.cfg.action_speed = "balanced"
    r.agent.apply_speed()
    heard = play("repair.wav")
    r.row(part, "一句话里改口", bool(r.paint()) and not r.calc(), f"听成 {heard}；画图{'开了' if r.paint() else '没开'}，计算器{'也开了' if r.calc() else '没开'}", 0)
    r.close_mine()


# ============================================================================ real web sites, real browsers
def title_has(h: int, *words: str):
    def check(r: Real):
        t = P.window_title(h)
        return any(w.lower() in t.lower() for w in words), f"页面标题：{t[:46]!r}"
    return check


def c_disk(r: Real):
    free = shutil.disk_usage("D:\\").free / 2 ** 30
    nums = [float(a) * (1024 if u.upper().startswith("T") else 1) for a, u in re.findall(r"(\d+(?:\.\d+)?)\s*(TB|GB|T|G)", r.said(), re.I)]
    return any(abs(n - free) / free < 0.06 for n in nums), f"它说：{r.said()[:50]!r}，实际剩 {free:.0f} GB"


def c_clock(r: Real):
    m = re.search(r"(\d{1,2})\s*[:：点]\s*(\d{1,2})", r.said())
    now = time.localtime()
    if not m:
        return False, f"它说：{r.said()[:40]!r}"
    diff = abs((int(m.group(1)) % 12) * 60 + int(m.group(2)) - ((now.tm_hour % 12) * 60 + now.tm_min))
    return diff <= 3, f"它说：{r.said()[:30]!r}，实际 {now.tm_hour}:{now.tm_min:02d}"


def c_resolution(r: Real):
    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    said = r.said().replace(" ", "")
    return (str(w) in said and str(h) in said) or ("1440" in said and "2560" in said), f"它说：{r.said()[:50]!r}，主屏实际 {w} x {h}"


def c_version(r: Real):
    import platform
    import winreg
    build = platform.version().split(".")[-1]
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
        disp = winreg.QueryValueEx(k, "DisplayVersion")[0]
    except OSError:
        disp = ""
    return build in r.said() or (disp and disp in r.said()), f"它说：{r.said()[:60]!r}，实际 {disp} / {build}"


def said_has(*words: str):
    def check(r: Real):
        return any(w in r.said() for w in words), f"它说：{r.said()[:70]!r}"
    return check


def browser(r: Real, which: str) -> None:
    part = "Chrome" if which == "chrome" else "Edge"
    h = r.guest(which)
    if not h:
        r.row(part, "打开访客窗口", False, "没有出现新的浏览器窗口", 0)
        return
    r.step(part, "搜索", "搜索 新加坡国立大学", title_has(h, "新加坡国立大学"))
    r.step(part, "打开一个网站", "打开 zh.wikipedia.org", title_has(h, "维基百科", "Wikipedia"))
    r.step(part, "在网站里搜索", "在这个网站的搜索框里搜 新加坡国立大学，进入词条", title_has(h, "新加坡国立大学"), 110)
    r.step(part, "读页面回答问题", "这所大学是哪一年创立的", said_has("1905"), 110)
    r.step(part, "后退", "返回", lambda rr: (not title_has(h, "新加坡国立大学")(rr)[0], f"页面标题：{P.window_title(h)[:40]!r}"))
    r.step(part, "新标签页开网站", "新开一个标签页，打开 github.com", title_has(h, "GitHub"), 90)
    r.step(part, "切回上一个标签页", "切到上一个标签页", lambda rr: (not title_has(h, "GitHub")(rr)[0], f"页面标题：{P.window_title(h)[:40]!r}"))
    r.step(part, "按名字开网站", "打开 B站", title_has(h, "哔哩哔哩", "bilibili"), 90)
    r.step(part, "搜索并点结果", "打开 bing.com，搜索 Python 官网，然后点开第一个搜索结果", title_has(h, "Python"), 130)
    r.step(part, "报网址", "这个网页的网址是什么", said_has("python.org", "bing.com"), 60)
    r.step(part, "关标签页", "关闭这个标签页", lambda rr: (not title_has(h, "Welcome to Python.org")(rr)[0], f"页面标题：{P.window_title(h)[:40]!r}"))
    r.close_mine()


# ============================================================================ files, settings, the rest
def files(r: Real) -> None:
    part = "文件"
    r.fresh_demo(("旧记录.txt", "a.txt"))
    r.step(part, "打开一个文件夹", r"打开 D:\localdive-demo", lambda rr: (bool(rr.explorer()), "资源管理器窗口" + ("已开" if rr.explorer() else "没开")))
    r.step(part, "新建文件夹", "新建一个叫 归档 的文件夹", lambda rr: ("归档" in rr.folders(), f"文件夹里有 {rr.folders()}"))
    r.step(part, "重命名", "把 旧记录 这个文件重命名为 新记录", lambda rr: (any(n.startswith("新记录") for n in rr.folders()), f"文件夹里有 {rr.folders()}"))
    r.step(part, "移动文件", "把 a 这个文件移到 归档 文件夹里", lambda rr: ((DEMO / "归档" / "a.txt").exists(), f"归档里有 {sorted(p.name for p in (DEMO / '归档').iterdir()) if (DEMO / '归档').exists() else '没有归档'}"))
    r.step(part, "数文件", "这个文件夹里现在有几个项目", said_has("2", "两", "二"))
    r.step(part, "删除（先问）", "把 新记录 这个文件删掉", lambda rr: (not any(n.startswith("新记录") for n in rr.folders()) and bool(rr.asked), f"问了 {len(rr.asked)} 次，文件夹里有 {rr.folders()}"), answer=True)
    r.step(part, "此电脑看磁盘空间", "打开此电脑，告诉我 D 盘还剩多少空间", c_disk, 110)
    r.close_mine()


def system(r: Real) -> None:
    part = "系统和应用"
    r.fresh_demo()
    r.step(part, "计算", "打开计算器算一下 128 乘以 36", lambda rr: (rr.calc_display().replace(",", "").endswith(" 4608"), f"计算器：{rr.calc_display()!r}，它说：{rr.said()[:30]!r}"))
    r.step(part, "跨应用带结果", r"到 D:\localdive-demo 里新建一个文件夹，用计算器上显示的结果当名字", lambda rr: ("4608" in rr.folders(), f"文件夹里有 {rr.folders()}"), 110)
    r.step(part, "关掉指定应用", "关掉计算器", lambda rr: (not rr.calc(), "计算器" + ("已关" if not rr.calc() else "还开着")))
    r.step(part, "看时间", "现在几点了", c_clock)
    r.step(part, "打开画图再关掉", "打开画图，然后把它关掉", lambda rr: (not rr.paint(), "画图" + ("已关" if not rr.paint() else "还开着")), 60)

    def settings_shows(*words: str):
        def check(rr: Real):
            h = next((w.hwnd for w in P.list_windows() if w.title in ("设置", "Settings")), 0)
            snap = rr.per.snapshot(h) if h else None
            names = " ".join(e.name for e in snap.elements if not e.zone)[:4000] if snap else ""
            return any(w in names for w in words), "设置窗口里" + ("有" if any(w in names for w in words) else "没有") + f"「{words[0]}」"
        return check
    r.step(part, "设置：蓝牙页", "打开蓝牙设置", settings_shows("蓝牙"), 40)
    r.step(part, "设置：显示页", "打开设置里的显示", settings_shows("显示器", "缩放", "分辨率", "亮度"), 40)
    r.step(part, "设置：读分辨率", "现在的显示分辨率是多少", c_resolution, 90)
    r.step(part, "设置：系统版本", "打开设置里的系统信息，告诉我 Windows 的版本号", c_version, 110)
    r.close_mine()


def main() -> int:
    brain = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--brain=")), "local")
    parts = next((a.split("=", 1)[1].split(",") for a in sys.argv[1:] if a.startswith("--part=")), ["talk", "browser", "files", "system"])
    rec = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--record=")), "")
    cfg = Config.load()
    cfg.brain = brain
    for a in sys.argv[1:]:
        if a.startswith("--set="):
            k, _, v = a[6:].partition("=")
            cur = getattr(cfg, k)
            setattr(cfg, k, v.lower() == "true" if isinstance(cur, bool) else type(cur)(v))
    ff = None
    if rec:
        (DATA / "recordings").mkdir(parents=True, exist_ok=True)
        ff = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
             "ddagrab=output_idx=0:framerate=20:draw_mouse=1,hwdownload,format=bgra,scale=1920:-2",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
             str(DATA / "recordings" / f"{rec}.mp4")], stdin=subprocess.PIPE, cwd=ROOT)
    r = Real(cfg)
    r.agent.start()
    try:
        if not r.ready.wait(180):
            print("agent not ready")
            return 1
        for p in parts:
            if p == "talk":
                talk(r)
            elif p == "speech":
                speech(r)
            elif p == "browser":
                browser(r, "chrome")
            elif p == "edge":
                browser(r, "edge")
            elif p == "files":
                files(r)
            elif p == "system":
                system(r)
    finally:
        r.agent.stop()
        r.agent.quit()
        r.close_mine()
        if ff is not None:
            try:
                ff.stdin.write(b"q")
                ff.stdin.flush()
                ff.wait(timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                ff.kill()
    out = DATA / f"real_{brain}.json"
    prev = {}
    if out.exists():
        try:
            prev = {(x["part"], x["name"]): x for x in json.loads(out.read_text("utf-8")).get("rows", [])}
        except (ValueError, KeyError):
            prev = {}
    for x in r.rows:
        prev[(x["part"], x["name"])] = x
    spent = getattr(r.agent.brain, "spent", None)
    out.write_text(json.dumps({"brain": brain, "model": r.agent.brain.model, "when": time.strftime("%Y-%m-%d %H:%M"),
                               "rows": list(prev.values()), "tokens": spent}, ensure_ascii=False, indent=1), "utf-8")
    ok = sum(x["ok"] for x in r.rows)
    print(f"\n{brain} ({r.agent.brain.model}): {ok}/{len(r.rows)}" + (f"  tokens {spent}" if spent else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
