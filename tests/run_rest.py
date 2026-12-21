"""The things that had not been tried: the second monitor, a real microphone, chat programs.

    python tests/run_rest.py [monitor2] [mic] [chat]

monitor2  moves this run's own Calculator onto the second monitor and has the agent press its keys
          there; also checks where the overlay would put its words on that monitor.
mic       plays synthesised sentences through the speakers and listens with the real microphone
          (the path a voice takes; still not a human voice).
chat      only opens WeChat and QQ and reports whether a window came up and whether it is a log-in
          screen. Local model only; nothing is read out, nothing is typed, nothing is sent.
Prints pass/fail lines; no window titles or screen text of anything that is not this run's own.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")

from localdive import perception as P  # noqa: E402
from localdive.config import Config  # noqa: E402
from run_real import Real, pids_of, user32  # noqa: E402

user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]


def line(ok: bool, name: str, detail: str) -> None:
    print(("ok   " if ok else "FAIL ") + name + "   " + detail, flush=True)


def monitor2(r: Real) -> None:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    screens = app.screens()
    if len(screens) < 2:
        line(False, "副屏", "只接了一块屏")
        return
    second = next(s for s in screens if s != app.primaryScreen())
    g, dpr = second.geometry(), second.devicePixelRatio()
    left, top, w, h = g.x(), g.y(), round(g.width() * dpr), round(g.height() * dpr)
    r.do("打开计算器", 30)
    calc = r.calc()
    if not calc:
        line(False, "副屏：把计算器挪过去", "计算器没开")
        return
    user32.ShowWindow(calc, 9)                                # out of a maximised state first
    time.sleep(0.5)
    user32.SetWindowPos(calc, None, left + 120, top + 300, 640, 1000, 0x0004)        # a normal size, wholly on the second monitor
    time.sleep(1.0)
    r.agent.input.focus_window(calc)
    time.sleep(0.5)
    x0, y0, x1, y1 = P.window_rect(calc)
    on_second = left <= (x0 + x1) // 2 < left + w
    line(on_second, "副屏：计算器在副屏上", f"副屏 {w}x{h}，缩放 {dpr:g}；窗口中心横坐标 {(x0 + x1) // 2}")
    r.step("副屏", "按名字点四个键", "先按一下 C 清零，然后依次点 7、加号、8、等于", lambda rr: ("15" in rr.calc_display(), f"显示：{rr.calc_display()!r}"), 90)
    # where the overlay would put its words: an anchor on the second monitor must come back to the same pixel
    from localdive.ui.widgets import Callout, to_logical
    snap = r.per.snapshot(calc)
    el = next((e for e in snap.elements if e.name.startswith(("显示为", "Display is"))), None)
    if el:
        box = Callout("7 + 8 = 15", el.rect, seconds=3)
        box.show()
        app.processEvents()
        time.sleep(0.3)
        app.processEvents()
        bx0, by0, bx1, by1 = P.window_rect(int(box.winId()))
        tip_x = bx0 + round(box._tip.x() * dpr)
        inside = left <= bx0 and bx1 <= left + w and top <= by0 and by1 <= top + h
        near = abs(tip_x - (el.rect[0] + el.rect[2]) // 2) <= 40 and 0 <= by0 + round(box._tip.y() * dpr) - el.rect[3] <= 60
        line(inside and near, "副屏：方框贴在显示屏下面", f"方框整个在副屏内：{inside}；小尖对着显示屏正下方：{near}")
        lg = to_logical(*el.center)
        back = (round(g.x() + (lg.x() - g.x()) * dpr), round(g.y() + (lg.y() - g.y()) * dpr))
        line(abs(back[0] - el.center[0]) <= 2 and abs(back[1] - el.center[1]) <= 2, "副屏：光标落点换算", f"偏差 {back[0] - el.center[0]}, {back[1] - el.center[1]} 像素")
        box.close()
    r.close_mine()


def mic() -> None:
    import json
    import threading
    import winsound
    from localdive.stt import Stt
    wavs = sorted((ROOT / "data" / "talk_audio").glob("*.wav"))[:4]
    if not wavs:
        line(False, "真麦克风", "没有可播放的句子")
        return
    cfg = Config()
    cfg.start_listening = True
    got: list[dict] = []
    stt = Stt(cfg, lambda ev: got.append(ev))
    stt.start()
    end = time.time() + 60
    while time.time() < end and not any(e.get("type") in ("ready", "listening") for e in got):
        time.sleep(0.3)
    time.sleep(1.5)
    lines = {}
    lf = ROOT / "tests" / "talk_lines.txt"
    if lf.exists():
        for row in lf.read_text("utf-8").splitlines():
            if "\t" in row:
                k, v = row.split("\t", 1)
                lines[k.strip()] = v.strip()
    heard_any = 0
    for wav in wavs:
        n0 = len(got)
        winsound.PlaySound(str(wav), winsound.SND_FILENAME)
        time.sleep(3.5)
        finals = [e.get("text", "") for e in got[n0:] if e.get("type") == "final"]
        level = max((e.get("v", 0) for e in got[n0:] if e.get("type") == "level"), default=0)
        want = lines.get(wav.stem, "")
        heard = " ".join(finals)
        same = bool(heard) and (not want or sum(1 for ch in want if ch in heard) >= 0.7 * len(want))
        heard_any += bool(heard)
        line(same, f"真麦克风：{wav.stem}", f"放的是 {want[:16]!r}，麦克风听成 {heard[:24]!r}，音量峰值 {level:.3f}")
    if not heard_any:
        print("     （一句都没收到：扬声器静音、音量太低，或麦克风没开）")
    stt.close()


def chat(r: Real) -> None:
    for name, image in (("微信", "Weixin.exe"), ("QQ", "QQ.exe")):
        was = pids_of(image) | pids_of("WeChat.exe")
        before = {w.hwnd for w in P.list_windows()}
        r.do("打开" + name, 30)
        time.sleep(4.0)
        keys = ("weixin", "wechat") if name == "微信" else ("qq.exe",)
        wins = [w for w in P.list_windows() if w.hwnd not in before and any(k in w.process.lower() for k in keys)]
        if not wins:
            print(f"     （{name}：它做的是 {[a[:30] for a in r.actions][-3:]}，它说 {r.said()[:30]!r}）")
        login = False
        if wins:
            snap = r.per.snapshot(wins[0].hwnd)
            r.per.add_screen_text(snap)
            login = any(k in e.name for e in snap.elements for k in ("登录", "扫码", "进入微信", "Log In", "切换账号"))
        line(bool(wins), f"聊天软件：打开{name}", f"窗口{'开了' if wins else '没开'}" + ("，停在登录界面，没有继续" if login else "，没有读里面的内容" if wins else ""))
        if not was:
            for pid in pids_of(image) | pids_of("WeChat.exe") if name == "微信" else pids_of(image):
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        else:
            for w in wins:
                user32.ShowWindow(w.hwnd, 6)        # it was running: just put the window away again


def main() -> int:
    parts = [a for a in sys.argv[1:] if not a.startswith("--")] or ["monitor2", "mic", "chat"]
    if "mic" in parts:
        mic()
    if {"monitor2", "chat"} & set(parts):
        cfg = Config()
        cfg.brain = "local"
        cfg.save = lambda: None
        r = Real(cfg)
        r.agent.start()
        try:
            if not r.ready.wait(180):
                print("agent not ready")
                return 1
            if "monitor2" in parts:
                monitor2(r)
            if "chat" in parts:
                chat(r)
        finally:
            r.agent.stop()
            r.agent.quit()
            r.close_mine()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
