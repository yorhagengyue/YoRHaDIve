"""The desktop app: wires ears, brain, hands and the on-screen pieces together."""
from __future__ import annotations

import argparse
import ctypes
import json
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import selfset
from .actions import parse_combo
from .agent import Agent
from .config import DATA, INSTALLED, Config
from .instance import ControlServer, instance_lock, request
from .stt import Stt
from .ui import glass
from .ui.models import fast_action, model_menu
from .ui import widgets as W
from .ui.recorder import Recorder
from .ui.widgets import Annotation, Callout, InputBar, Panel, Pointer, orb_pixmap

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]

WM_HOTKEY = 0x0312
MODS = {0x11: 0x2, 0x12: 0x1, 0x10: 0x4, 0x5B: 0x8}
HK_OPEN, HK_MODE, HK_YES, HK_NO = 1, 2, 3, 4


class Bridge(QObject):
    agent = Signal(dict)
    stt = Signal(dict)


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey) -> None:
        super().__init__()
        self.on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.on_hotkey(int(msg.wParam))
                return True, 0
        return False, 0


class App(QObject):
    def __init__(self, qt: QApplication, cfg: Config, args: argparse.Namespace, *, runtime=None) -> None:
        super().__init__()
        self.qt, self.cfg, self.args = qt, cfg, args
        self.closing = False
        self.bridge = Bridge()
        self.bridge.agent.connect(self.on_agent)
        self.bridge.stt.connect(self.on_stt)
        self.agent = Agent(cfg, self.bridge.agent.emit, runtime=runtime)
        self.stt = Stt(cfg, self.bridge.stt.emit, wav=args.wav or "")
        glass.set_style(cfg.glass, cfg.glass_tone, cfg.overlay_in_captures)
        W.set_scale(cfg.text_scale)
        self.panel = Panel()
        self.panel.muted = args.muted or not cfg.start_listening or (INSTALLED and args.no_stt)
        self.stt.muted = self.panel.muted
        self.panel.rescale()
        self.panel.anchor = cfg.panel_anchor
        self.recorder: Recorder | None = None
        self._rec_timer = QTimer(self)
        self._rec_timer.timeout.connect(lambda: self.recorder.snap() if self.recorder else None)
        self.pointer = Pointer()
        self.bar = InputBar()
        self.notes: list[Annotation] = []
        self.open = False
        self._registered: set[int] = set()
        self._esc_down = False
        self._esc_at = 0.0
        self._log = open(DATA / "session.log", "a", encoding="utf-8") if args.log else None  # noqa: SIM115

        self._timings = (DATA / "timings.log").open("w", encoding="utf-8") if args.timings else None
        self.panel.stop_clicked.connect(self.on_stop_clicked)
        self.panel.chip_clicked.connect(self.on_chip)
        self.callouts: dict[str, Callout] = {}     # at most one of each kind: say, confirm, paused
        self._ring: Annotation | None = None       # the ring around what a question is about
        self._heard_text = ""
        self._beat = 0                 # moves on whenever something happens, so a delayed note can tell it is stale
        self.panel.orb_clicked.connect(self.on_orb)
        self.panel.minimize_clicked.connect(lambda: self.set_open(False))
        self.panel.quit_clicked.connect(self.quit)
        self.bar.submitted.connect(lambda t: self.agent.submit(t, "typed"))
        self.bar.closed.connect(lambda: self.set_typing(False))

        self.filter = HotkeyFilter(self.on_hotkey)
        qt.installNativeEventFilter(self.filter)
        self._hotkey(HK_OPEN, cfg.hotkey_open)

        self.tray = QSystemTrayIcon(QIcon(orb_pixmap(64)), self)
        self.tray.setToolTip(f"YoRHaDIve · {self.agent.model_label}")
        self.tray.setContextMenu(self._menu())
        self.tray.activated.connect(lambda reason: self.set_open(not self.open)
                                    if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

        self._poll = QTimer(self)
        self._poll.timeout.connect(self._tick)
        self._poll.start(25)

        self.agent.start()
        if not args.no_stt:
            self.stt.start()
        self.set_open(True)
        if args.typing:
            QTimer.singleShot(120 if INSTALLED else 1200, lambda: self.set_typing(True) if self.open else None)
        if args.record:
            self.record(True, args.record)

    # -- menu -----------------------------------------------------------------
    def _menu(self) -> QMenu:
        m = QMenu()
        act = QAction(f"展开或收起面板  ({self.cfg.hotkey_open})", m)
        act.triggered.connect(lambda: self.set_open(not self.open))
        m.addAction(act)
        m.addSeparator()
        model_menu(m, self.cfg, lambda: self.agent.models, self.agent.select_model,
                   lambda: self.agent.refresh_models(notify=True))
        fast_action(m, self.cfg, self.agent.select_fast, self.agent.fast_supported)
        if INSTALLED:
            voice = m.addAction("启用麦克风")
            voice.setCheckable(True)
            voice.setChecked(not self.args.no_stt)
            voice.triggered.connect(self._voice)
        paused = m.addAction("暂停 Codex 请求")
        paused.setCheckable(True)
        paused.setChecked(self.cfg.codex_paused)
        paused.triggered.connect(lambda enabled: self._set("codex_paused", enabled))
        m.addSeparator()
        for key in ("action_speed", "pointer", "review", "vision"):
            knob = selfset.KNOBS[key]
            sub = m.addMenu(knob.name)
            group = QActionGroup(sub)
            for opt, word in zip(knob.choices, knob.words):
                a = QAction(word, sub, checkable=True)
                a.setChecked(getattr(self.cfg, key) == opt)
                a.triggered.connect(lambda _=False, k=key, o=opt: self._set(k, o))
                group.addAction(a)
                sub.addAction(a)
        if self.cfg.vision != "off" and not self.cfg.codex_paused:
            memory = QAction("聆听时保留最近 12 秒画面（仅内存）", m, checkable=True)
            memory.setChecked(bool(self.cfg.scene_seconds))
            memory.triggered.connect(lambda enabled: self._set("scene_seconds", 12 if enabled else 0))
            m.addAction(memory)
        m.addSeparator()
        q = QAction("彻底退出 YoRHaDIve", m)
        q.triggered.connect(self.quit)
        m.addAction(q)
        self._menu_ref = m
        return m

    def _voice(self, enabled: bool) -> None:
        """Keyboard-only mode owns no microphone handle."""
        self.args.no_stt = self.cfg.keyboard_only = not enabled
        self.cfg.save()
        self.panel.muted = not enabled
        if enabled:
            self.set_typing(False)
            self.stt.start()
        else:
            self.agent.answers.cancel(clear=True)
            self.sync_scenes()
            self.stt.close()
            if self.open:
                self.set_typing(True)
        self.panel.update()

    def _set(self, key: str, value: str) -> None:
        self.agent._apply({key: value}, True, "")      # the same road a spoken "动作快一点" takes

    def _overlays(self) -> list:
        return [self.panel, self.bar, *self.callouts.values(), *self.notes, self._ring, self.pointer]

    def _on_setting(self, ev: dict) -> None:
        """The agent changed one of its own settings: make the parts that live here follow."""
        ch = ev.get("changes") or {}
        if {"vision", "codex_paused", "overlay_in_captures", "scene_seconds"} & set(ch):
            self.agent.answers.cancel(clear=True)
            self.sync_scenes()
        if {"codex_model", "codex_fast"} & ch.keys():
            self.sync_scenes()
        if "text_scale" in ch:
            W.set_scale(ch["text_scale"])
            self.panel.rescale()
        if {"glass", "glass_tone", "overlay_in_captures"} & set(ch):
            glass.set_style(ch.get("glass"), ch.get("glass_tone"), ch.get("overlay_in_captures"))
            if "overlay_in_captures" in ch:
                for w in self._overlays():
                    if w is not None:
                        glass.hide_from_captures(w)
        if "panel_anchor" in ch:
            self.panel.place(ch["panel_anchor"])
        if "hotkey_open" in ch:
            self._hotkey(HK_OPEN, "", on=False)
            self._hotkey(HK_OPEN, ch["hotkey_open"])
        if "hotkey_mode" in ch and self.open:
            self._hotkey(HK_MODE, "", on=False)
            self._hotkey(HK_MODE, ch["hotkey_mode"])
        if "silence_ms" in ch:
            self.stt.set_silence(ch["silence_ms"])
        kinds = {selfset.KNOBS[k].restart for k in ch if k in selfset.KNOBS}
        if "stt" in kinds and not self.args.no_stt:
            self.stt.restart()
        note = ev.get("text", "")
        if "scene_seconds" in ch:
            note = (f"已开启最近 {ch['scene_seconds']} 秒画面回看" if ch["scene_seconds"] else "已关闭回看并清空画面")
        if "codex_paused" in ch:
            note = "已暂停 Codex 请求" if ch["codex_paused"] else "已恢复 " + self.agent.model_label
        if ch.get("overlay_in_captures") is True:
            note += "  ·  玻璃改为从四周取色"
        if note:
            self.panel.set_line(note, "hint", seconds=4.5)
        self.tray.setToolTip(f"YoRHaDIve · {self.agent.model_label}")
        self.tray.setContextMenu(self._menu())

    def record(self, on: bool, path: str = "") -> None:
        """Record the screen with the overlay in it (other recorders cannot see the overlay)."""
        if on and self.recorder is None:
            from pathlib import Path
            out = Path(path) if path else Path.home() / "Videos" / time.strftime("localdive-%Y%m%d-%H%M%S.mp4")
            rec = Recorder(out, self._overlays)
            if rec.start():
                self.recorder = rec
                self._rec_timer.start(80)
                if not path:
                    self.panel.set_line("开始录屏，说「停止录屏」结束", "hint", seconds=3.0)
            else:
                msg = "无法启动录屏，请检查 Windows 媒体功能和保存目录" if INSTALLED else "录屏需要 ffmpeg，没有找到"
                self.panel.set_line(msg, "error", seconds=6.0)
        elif not on and self.recorder is not None:
            rec, self.recorder = self.recorder, None
            self._rec_timer.stop()
            if not rec.stop():
                self.panel.set_line("未能保存录屏，请检查磁盘空间和系统媒体功能", "error", seconds=6.0)
                return
            self.panel.set_line(f"录好了：{rec.path.name}（在 {rec.path.parent.name} 文件夹）", "hint", seconds=6.0)

    # -- hotkeys --------------------------------------------------------------
    def _hotkey(self, ident: int, combo: str, on: bool = True) -> None:
        if not on:
            if ident in self._registered:
                user32.UnregisterHotKey(None, ident)
                self._registered.discard(ident)
            return
        if ident in self._registered:
            return
        codes = parse_combo(combo) or []
        mods = 0x4000  # no auto-repeat
        vk = 0
        for c in codes:
            if c in MODS:
                mods |= MODS[c]
            else:
                vk = c
        if vk and user32.RegisterHotKey(None, ident, mods, vk):
            self._registered.add(ident)
        elif ident in (HK_OPEN, HK_MODE):
            self.panel.set_line(f"快捷键 {combo} 被别的程序占用了", "error", seconds=8)

    def on_hotkey(self, ident: int) -> None:
        if ident == HK_OPEN:
            self.set_open(not self.open)
        elif ident == HK_MODE:
            if self.agent.state == "paused":
                self.agent.resume()
            else:
                self.set_typing(not self.bar.isVisible())
        elif ident == HK_YES:
            self.agent.answer(True)
        elif ident == HK_NO:
            self.agent.answer(False)

    def _tick(self) -> None:
        # Esc twice within a second stops the current task (and never eats the key)
        down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)
        if down and not self._esc_down and self.open:
            now = time.monotonic()
            if now - self._esc_at < 1.0 and (self.agent.busy or self.agent.answers.active) and self.agent.state != "confirm":
                self.agent.stop()
                self.agent.resume()
                self._stopped_note()
            self._esc_at = now
        self._esc_down = down
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 4 == 0:
            self.agent.watch()

    # -- open / minimise / typing ---------------------------------------------
    def sync_scenes(self) -> None:
        listening = self.open and not self.panel.muted and not self.bar.isVisible()
        if not listening:
            self.agent.hearing(False)
        self.agent.answers.scenes.listening(listening and not self.args.no_stt and not self.args.wav)

    def set_open(self, on: bool) -> None:
        self.open = on
        if on:
            self.panel.place()
            self.panel.show()
            self._hotkey(HK_MODE, self.cfg.hotkey_mode)
            self.stt.set_muted(self.panel.muted)
        else:
            self.bar.hide()
            self.panel.hide()
            self._hotkey(HK_MODE, "", on=False)
            self.stt.set_muted(True)
            self.agent.stop()
            self.agent.answers.cancel(clear=True)
            for kind in ("say", "paused", "confirm"):
                self._close_callout(kind, fade=False)
            for note in list(self.notes):
                note.close()
            self.notes.clear()
        self.sync_scenes()

    def set_typing(self, on: bool) -> None:
        self.panel.typing_open = on
        if on:
            self.bar.open_under(self.panel)
            self.stt.set_muted(True)
        else:
            self.bar.hide()
            self.stt.set_muted(self.panel.muted)
        self.sync_scenes()
        self.panel.update()

    def on_orb(self) -> None:
        if INSTALLED and self.args.no_stt and self.agent.state != "paused":
            self.set_typing(not self.bar.isVisible())
            return
        if self.agent.state == "paused":
            self.agent.resume()
            return
        self.panel.muted = not self.panel.muted
        if self.panel.muted:
            self.agent.answers.cancel(clear=True)
        if not self.bar.isVisible():
            self.stt.set_muted(self.panel.muted)
        self.sync_scenes()
        self.panel.update()

    # -- events ---------------------------------------------------------------
    def _write(self, source: str, ev: dict) -> None:
        if self._log and ev.get("type") not in ("level", "cursor", "answer_preview"):
            self._log.write(json.dumps({"t": round(time.time(), 3), "src": source, **ev}, ensure_ascii=False) + "\n")
            self._log.flush()
        if self._timings and ev.get("type") in {
            "ready", "speech_start", "partial", "final", "dropped", "waiting_more",
            "ignored", "task", "task_done", "error", "closed", "thinking", "say", "queued",
            "paused", "state", "confirm", "confirm_end", "stopped", "answer_start", "answer_end", "answer_cancel",
        }:
            # Keep the timing trace useful without logging transcripts, commands or screen text.
            keys = ("ms", "audio_s", "endpoint_ms", "first_action_ms", "ms_model", "ms_exec",
                    "ms_settle", "ms_snap", "n", "step", "steps", "picture", "turn",
                    "visual", "capture_ms", "first_ms", "pictures", "failed", "reused")
            metrics = {k: ev[k] for k in keys if type(ev.get(k)) in (int, float)}
            if ev["type"] == "state":
                metrics["paused"] = int(ev.get("state") == "paused")
            row = {"t": round(time.time(), 3), "src": source, "type": ev["type"], **metrics}
            self._timings.write(json.dumps(row) + "\n")
            self._timings.flush()

    # -- words on screen ---------------------------------------------------------
    # Where they go: next to what they are about. What the agent is doing travels with its pointer;
    # an answer sits by the control that shows the figure it quotes, or on the window that was asked
    # about; a question sits by the thing about to be changed; "stopped here" sits where it stopped.
    # The line under the orb is only for what has no place of its own.
    def _physical(self, x: float, y: float) -> tuple[int, int]:
        scr = QGuiApplication.primaryScreen()
        g, dpr = scr.geometry(), scr.devicePixelRatio()
        return int(g.x() + (x - g.x()) * dpr), int(g.y() + (y - g.y()) * dpr)

    def _anchor(self, ev: dict, below_tag: bool = False) -> tuple[int, int, int, int]:
        if ev.get("rect"):
            l, t, r, b = ev["rect"]
            return int(l), int(t), int(r), int(b)
        if ev.get("at"):
            x, y = ev["at"]
            return (int(x) - 8, int(y) - 8, int(x) + 8, int(y) + (86 if below_tag else 8))
        if ev.get("win"):
            l, t, r, b = ev["win"]
            cx = (l + r) // 2
            return cx - 6, t + 40, cx + 6, t + 52
        if self.pointer.isVisible() and not ev.get("under_panel"):
            px, py = self._physical(self.pointer.tip_global().x(), self.pointer.tip_global().y())
            return px - 8, py - 8, px + 8, py + (86 if below_tag else 8)
        # nothing it is about: under the panel, below the place of the one line so the two never cover each other
        p = self.panel
        px, py = self._physical(p.x() + p.W / 2, p.y() + p.ORB_Y + p.ORB_R + 6 + p.PILL_H + 8 + p.LINE_H)
        return px - 6, py - 6, px + 6, py + 6

    def _callout(self, kind: str, text: str, anchor: tuple[int, int, int, int], chips=(), hint: str = "",
                 seconds: float | None = None) -> None:
        if not self.open:
            return
        self._close_callout(kind, fade=False)
        box = Callout(text, anchor, chips=chips, hint=hint, seconds=seconds, kind=kind)
        box.chip_clicked.connect(self.on_chip)
        box.destroyed.connect(lambda _=None, k=kind, bx=box: self.callouts.pop(k, None) if self.callouts.get(k) is bx else None)
        self.callouts[kind] = box
        box.show()

    def _close_callout(self, kind: str, fade: bool = True) -> None:
        old = self.callouts.pop(kind, None)
        if old is not None:
            old.dismiss() if fade else old.close()
        if kind == "confirm" and self._ring is not None:
            ring, self._ring = self._ring, None
            ring.close()

    def on_stop_clicked(self) -> None:
        if self.agent.busy or self.agent.answers.active:
            self.agent.stop()
            self.agent.resume()                    # a paused task only notices the stop once it wakes
            self._stopped_note()

    def _stopped_note(self) -> None:
        if self.pointer.isVisible():
            self.pointer.set_label("已停止")
        else:
            self.panel.set_line("已停止", "hint", seconds=1.6)

    def on_chip(self, what: str) -> None:
        if what == "yes":
            self.agent.answer(True)
        elif what == "no":
            self.agent.answer(False)
        elif what == "resume":
            self.agent.resume()
        elif what == "stop":
            self.on_stop_clicked()
        elif what == "do_it":
            self.panel.clear_line()
            self.agent.run_ignored()

    def _late(self, token: int, what: str) -> None:
        """Things only worth saying when the wait has become long enough to wonder."""
        if token != self._beat or not self.agent.busy or self.agent.state != "working":
            return
        if what == "heard" and self._heard_text:
            self.panel.set_line(self._heard_text, "heard", seconds=8.0)
        elif what == "thinking":
            self.panel.set_activity("Codex 在想")

    def _show_answer(self, text: str, ev: dict) -> None:
        if self.agent.busy and self.agent.state == "paused":
            # A question must not cover the only controls that let the user
            # resume or stop the underlying task.
            self._close_callout("say", fade=False)
            self._callout("paused", text, self._anchor({"under_panel": True}),
                          chips=[("继续", "resume"), ("停止", "stop")], hint="上一步已暂停")
        else:
            self._callout("say", text, self._anchor(ev))

    def on_agent(self, ev: dict) -> None:
        if self.closing:
            return
        kind = ev["type"]
        if kind.startswith("answer_") and ev["turn"] != self.agent.answers.epoch:
            return
        self._write("agent", ev)
        if kind == "answer_start":
            self._beat += 1
            self._close_callout("say", fade=False)
            if not self.agent.busy:
                self.panel.set_state("working")
                self.panel.set_activity("在看屏幕" if ev["visual"] else "在想")
            self.panel.set_line(self._heard_text, "heard", seconds=8.0)
        elif kind == "answer_preview":
            self.panel.set_line(ev["text"], "heard", seconds=8.0)
        elif kind in ("answer_end", "answer_cancel"):
            self._beat += 1
            self.panel.clear_line(("heard",))
            if not self.agent.busy:
                self.panel.set_activity("")
                self.panel.set_state("listening")
            if kind == "answer_end":
                self._show_answer(ev["text"], {"under_panel": True})
                if self.args.exit_after:
                    self._done = getattr(self, "_done", 0) + 1
                    if self._done >= self.args.exit_after:
                        QTimer.singleShot(1500, self.quit)
        elif kind == "state":
            state = ev["state"]
            self.panel.set_state(state)
            confirming = state == "confirm"
            self._hotkey(HK_YES, "enter", on=confirming)
            self._hotkey(HK_NO, "esc", on=confirming)
            if not confirming:
                self._close_callout("confirm")
            if state != "paused":
                self._close_callout("paused")
                self.pointer.release()
        elif kind == "heard":
            if not self.agent.busy and not self.agent.answers.active and self.panel.state == "working":
                self.panel.set_activity("")
                self.panel.set_state("listening")
            self._close_callout("say", fade=False)
            self._heard_text = ev["text"]
            if ev.get("source") == "joined":       # the sentence went on: show all of it so far
                self.panel.set_line(ev["text"], "heard", seconds=2.5)
            else:
                # words that are acted on at once need no echo; show them only if nothing has happened shortly
                self._beat += 1
                QTimer.singleShot(450, lambda t=self._beat: self._late(t, "heard"))
        elif kind == "task":
            self._beat += 1
        elif kind == "action":
            self._beat += 1                        # it is acting: nothing "late" is due any more
            self.panel.clear_line(("heard",))
            self.panel.set_activity("")
            if ev.get("label"):
                self.pointer.set_label(ev["label"] + (f"   {ev['progress']}" if ev.get("progress") else ""))
            head = str(ev.get("text", "")).split(" ", 1)[0]
            if ev.get("at") and head not in ("click", "dclick", "rclick", "cclick", "sclick", "drag"):
                # typing and keys: the pointer goes to the box that takes them, and the words with it
                self.pointer.glide(int(ev["at"][0]), int(ev["at"][1]), 160, origin=self.panel.orb_center_global())
        elif kind == "at":
            self.pointer.glide(int(ev["x"]), int(ev["y"]), 200, origin=self.panel.orb_center_global())
        elif kind == "thinking":
            self._beat += 1
            QTimer.singleShot(650, lambda t=self._beat: self._late(t, "thinking"))
            QTimer.singleShot(650, lambda t=self._beat: self._late(t, "heard"))
        elif kind == "cursor":
            self.pointer.glide(ev["x"], ev["y"], ev["ms"], origin=self.panel.orb_center_global())
        elif kind == "click":
            self.pointer.ripple()
        elif kind == "say":
            self._beat += 1
            self.panel.clear_line(("heard",))
            self.pointer.set_label("")             # the answer takes the place of "what I am doing"
            self._show_answer(ev["text"], ev)
        elif kind == "confirm":
            self._beat += 1
            self.panel.clear_line(("heard",))
            if ev.get("rect"):                     # ring the thing the question is about
                self._ring = Annotation(tuple(ev["rect"]), "")
                self._ring.show()
            secs = ev.get("seconds", 0)
            self._callout("confirm", ev["text"] + "？", self._anchor(ev), chips=[("确认", "yes"), ("取消", "no")],
                          hint=(f"{secs:.0f} 秒后自动继续 · " if secs else "") + "直接说也行，或按 Enter / Esc")
            if self.args.auto_answer:
                QTimer.singleShot(2200, lambda: self.agent.answer(self.args.auto_answer == "yes"))
        elif kind == "paused":
            self.pointer.hold()
            reason = {"user": "你在操作，我先停在这里", "question": "上一步已暂停"}.get(ev.get("why"), "好，停在这里等你")
            self._callout("paused", reason,
                          self._anchor({"at": ev.get("at")} if ev.get("at") else {}, below_tag=True),
                          chips=[("继续", "resume"), ("停止", "stop")], hint="说出来也行")
        elif kind == "ignored":
            # heard, but it did not sound like a request: say so quietly, and offer a way to overrule
            self.panel.set_line(ev["text"], "faint", chip=("照做", "do_it"), seconds=4.0)
        elif kind == "waiting_more":
            self.panel.set_line(ev["text"] + " …", "heard", seconds=4.0)
        elif kind == "stopped":
            if ev.get("why") == "said":
                self._stopped_note()
        elif kind == "queued":
            self.panel.queue = int(ev.get("n") or 0)
            self.panel.update()
        elif kind == "annotate":
            note = Annotation(tuple(ev["rect"]), ev.get("text", ""))
            note.destroyed.connect(lambda _=None, n=note: self.notes.remove(n) if n in self.notes else None)
            self.notes.append(note)
            note.show()
        elif kind == "clear_annotations":
            for n in list(self.notes):
                n.close()
            self.notes.clear()
        elif kind == "setting":
            self._on_setting(ev)
        elif kind == "record":
            self.record(bool(ev.get("on")))
        elif kind == "error":
            self.panel.set_line(ev["text"], "error", seconds=9.0)
        elif kind == "ready":
            hint = "仅用键盘  ·  可在托盘启用麦克风" if self.args.no_stt else f"说话就行  ·  {self.cfg.hotkey_mode.title()} 打字  ·  连按两下 Esc 停"
            self.panel.set_line(hint, "hint", seconds=7.0)
        elif kind == "task_done":
            self._beat += 1
            self.panel.set_activity("")
            self.panel.clear_line(("heard",))
            if self.args.exit_after:
                self._done = getattr(self, "_done", 0) + 1
                if self._done >= self.args.exit_after:
                    QTimer.singleShot(1500, self.quit)

    def on_stt(self, ev: dict) -> None:
        if self.closing:
            return
        self._write("stt", ev)
        kind = ev["type"]
        if kind == "level":
            self.panel.level = ev["v"]
        elif kind == "speech_start":
            if not self.open or self.panel.muted or self.bar.isVisible():
                return
            self.agent.hearing(True)
            self.agent._early = self.agent._early_seen = ""     # a new sentence starts clean
        elif kind == "partial":
            if ev.get("text") and self.open and not self.panel.muted and not self.bar.isVisible():
                self.panel.set_line(ev["text"], "heard", seconds=3.0)   # so the speaker sees it is being heard
                self.agent.preview(ev["text"])
        elif kind == "final":
            if not self.open or self.panel.muted or self.bar.isVisible():
                self.agent.hearing(False)
                return
            self.panel.clear_line(("heard",))
            self.agent.submit(ev["text"], "voice")
        elif kind == "dropped":
            self.agent.hearing(False)
            self.panel.clear_line(("heard",))
        elif kind in ("error", "closed"):
            self.agent.hearing(False)
            if INSTALLED and not self.args.no_stt and (kind == "error" or ev.get("code")):
                self.args.no_stt = self.args.typing = self.panel.muted = True
                self.sync_scenes()
                self.stt.close()
                self.tray.setContextMenu(self._menu())
                if self.open:
                    self.set_typing(True)
                self.panel.set_line("语音暂不可用，已切到打字。请检查麦克风权限后在托盘重试。", "error", seconds=10)
            elif kind == "error":
                self.panel.set_line(ev["text"], "error", seconds=10.0)

    def shutdown(self) -> None:
        if self.closing:
            return
        self.closing = True
        self._poll.stop()
        self.open = False
        self.qt.removeNativeEventFilter(self.filter)
        for ident in list(self._registered):
            self._hotkey(ident, "", on=False)
        self.tray.hide()
        for window in self._overlays():
            if window is not None:
                window.hide()
        self.stt.set_muted(True)
        self.agent.quit()
        self.stt.close()
        if self.recorder is not None:
            self.record(False)
        for log in (self._log, self._timings):
            if log:
                log.close()

    def quit(self) -> None:
        self.shutdown()
        self.qt.quit()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="localdive")
    ap.add_argument("--wav", default="", help="test: feed this wav to the speech worker instead of the microphone")
    ap.add_argument("--say", action="append", default=[], help="test: submit this typed request after start-up")
    ap.add_argument("--exit-after", type=int, default=0, help="test: quit after this many finished tasks")
    ap.add_argument("--auto-answer", default="", help="test: answer review prompts with yes | no after 2 s")
    ap.add_argument("--muted", action="store_true", help="start with the microphone muted")
    ap.add_argument("--no-stt", action="store_true", help="test: do not start the speech worker at all")
    ap.add_argument("--typing", action="store_true", help="test: open the text field at start-up")
    ap.add_argument("--set", action="append", default=[], help="override a setting for this run: key=value")
    ap.add_argument("--anchor", default="", help="left | center | right")
    ap.add_argument("--log", action="store_true", help="append events to data/session.log")
    ap.add_argument("--timings", action="store_true", help="write timings only for this run to data/timings.log")
    ap.add_argument("--script", default="", help="test: a file of timed things a person says and does")
    ap.add_argument("--record", default="", help="record the screen, overlay included, to this mp4 until the app quits")
    args = ap.parse_args(argv)
    DATA.mkdir(parents=True, exist_ok=True)
    qt = QApplication(sys.argv[:1])
    qt.setQuitOnLastWindowClosed(False)
    # Never let a double launch register the hotkeys twice or compete for the mic.
    lock = instance_lock()
    if not lock.tryLock(0):
        if INSTALLED:
            request("show", timeout=600)
            return 0
        print("YoRHaDIve 已在运行，或无法取得启动锁。", file=sys.stderr)
        return 1
    cfg = Config.load()
    for item in args.set:
        key, _, value = item.partition("=")
        if key in vars(cfg):
            cur = getattr(cfg, key)
            setattr(cfg, key, value.lower() == "true" if isinstance(cur, bool) else type(cur)(value))
    runtime = None
    if INSTALLED:
        if not cfg.codex_paused:
            from .onboarding import connect
            runtime = connect(cfg)
            if runtime is None:
                lock.unlock()
                return 0
        if cfg.keyboard_only:
            args.no_stt = args.typing = True
    app = App(qt, cfg, args, runtime=runtime)
    qt.aboutToQuit.connect(app.shutdown)
    control = ControlServer(app)
    if args.anchor:
        app.panel.place(args.anchor)
    if args.script:
        steps = []
        for line in open(args.script, encoding="utf-8").read().splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and not line.startswith("#"):
                steps.append((float(parts[0]), parts[1].strip(), parts[2].strip() if len(parts) > 2 else ""))

        def act(kind: str, text: str) -> None:
            if kind in ("voice", "typed"):
                app.agent.submit(text, kind)
            elif kind == "chip":
                app.on_chip(text)
            elif kind == "touch":                 # the person nudges the mouse
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetCursorPos(pt.x + 240, pt.y + 120)
            elif kind == "quit":
                app.quit()

        def step(i: int) -> None:
            """One line of the script: wait its seconds; a kind ending in @idle then also waits until the
            agent has nothing left to do, the way a person waits for it to finish before going on."""
            if i >= len(steps):
                return
            delay, kind, text = steps[i]
            waited = [0]

            def fire() -> None:
                idle = (not app.agent.busy and not app.agent.answers.active and app.agent.inbox.empty()
                        and app.agent.state == "listening")
                if kind.endswith("@paused") and app.agent.state != "paused":
                    waited[0] += 1
                    if waited[0] > 60:             # it never stopped: nothing to say "go on" to
                        app._write("script", {"type": "said", "kind": kind, "text": "（它没有停，这句没说）"})
                        step(i + 1)
                        return
                    QTimer.singleShot(150, fire)
                    return
                if kind.endswith("@idle") and not idle:
                    QTimer.singleShot(150, fire)   # a person waits until it has finished
                    return
                app._write("script", {"type": "said", "kind": kind, "text": text})
                act(kind.removesuffix("@idle").removesuffix("@paused"), text)
                step(i + 1)

            QTimer.singleShot(int(delay * 1000), fire)

        started = []

        def play(ev: dict) -> None:
            if ev["type"] != "ready" or started:
                return
            started.append(1)
            step(0)

        app.bridge.agent.connect(play)
    if args.say:
        pending = list(args.say)

        def feed(ev: dict) -> None:
            if ev["type"] in ("ready", "task_done") and pending:
                QTimer.singleShot(900, lambda: app.agent.submit(pending.pop(0), "typed") if pending else None)

        app.bridge.agent.connect(feed)
    try:
        return qt.exec()
    finally:
        app.shutdown()
        control.close()
        lock.unlock()
