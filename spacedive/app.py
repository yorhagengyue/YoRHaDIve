"""The desktop app: wires ears, brain, hands and the on-screen pieces together."""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable

from PySide6.QtCore import QObject, QPoint, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import desk, listen, selfset, system
from .actions import parse_combo
from .agent import Agent
from .commands import place_on_screen
from .config import APP, DATA, INSTALLED, Config
from .instance import ControlServer, instance_lock, request
from .logbook import through
from .stt import Stt
from .ui import glass, placing
from .ui.models import agent_action, fast_action, model_menu
from .ui import widgets as W
from .ui.recorder import Recorder
from .ui.widgets import Annotation, Callout, InputBar, Panel, Pointer, orb_pixmap

HK_OPEN, HK_MODE, HK_YES, HK_NO = 1, 2, 3, 4


def _they_write(asked_at: float) -> bool:
    """They write in another program, under the question or right before it came up."""
    return desk.person.wrote > asked_at - 2


def _rect(w) -> tuple[int, int, int, int]:
    """The glass of a box, without the room around it for its shadow."""
    return w.x() + w.M, w.y() + w.M, w.x() + w.width() - w.M, w.y() + w.height() - w.M


class Bridge(QObject):
    agent = Signal(dict)
    stt = Signal(dict)


class App(QObject):
    def __init__(self, qt: QApplication, cfg: Config, args: argparse.Namespace, *, runtime=None) -> None:
        super().__init__()
        self.qt, self.cfg, self.args = qt, cfg, args
        self.closing = False
        self.bridge = Bridge()
        self.bridge.agent.connect(self.on_agent)
        self.bridge.stt.connect(self.on_stt)
        self.agent = Agent(cfg, self.bridge.agent.emit, runtime=runtime)
        self.stt = Stt(cfg, self.hear, wav=args.wav or "")
        self.listening = False                     # the person is heard now: open, not muted, not typing
        self._to_agent = listen.wire(self.agent, self.stt, lambda: self.listening)
        glass.set_style(cfg.glass, cfg.glass_tone, cfg.overlay_in_captures)
        W.set_scale(cfg.text_scale)
        self.panel = Panel()
        self.panel.muted = args.muted or not cfg.start_listening or (INSTALLED and args.no_stt)
        self.stt.muted = self.panel.muted
        self.panel.rescale()
        self.panel.anchor = cfg.panel_anchor
        self.panel.spot = tuple(cfg.panel_at) if len(cfg.panel_at) == 2 else None
        self.panel.dropped.connect(self._dropped)
        self.recorder: Recorder | None = None
        self._rec_timer = QTimer(self)
        self._rec_timer.timeout.connect(lambda: self.recorder.snap() if self.recorder else None)
        self.pointer = Pointer()
        self.bar = InputBar()
        self.notes: list[Annotation] = []
        self.open = False
        self._registered: set[int] = set()
        self._ours_at = 0.0            # and since when Return has been the yes to it
        self._asked_at = 0.0           # when the question that is open came up
        self._esc_down = False
        self._esc_at = 0.0
        log = DATA / "session.log"
        if cfg.keep_log and log.exists() and log.stat().st_size > 20_000_000:
            log.replace(DATA / "session.old.log")
        self._log = open(log, "a", encoding="utf-8") if args.log or cfg.keep_log else None  # noqa: SIM115

        self._timings = (DATA / "timings.log").open("w", encoding="utf-8") if args.timings else None
        self.panel.stop_clicked.connect(self.on_stop_clicked)
        self.panel.moved.connect(lambda: self.bar.go_under(self.panel))        # (left behind, it lay on what the panel was moved away from)
        self.panel.chip_clicked.connect(self.on_chip)
        self.again = False             # told to start anew: main does it
        self._last_words: tuple | None = None
        self.callouts: dict[str, Callout] = {}     # at most one of each kind: say, confirm, paused
        self._ring: Annotation | None = None       # the ring around what a question is about
        self._heard_text = ""
        self._beat = 0                 # moves on whenever something happens, so a delayed note can tell it is stale
        self.panel.orb_clicked.connect(self.on_orb)
        self.panel.minimize_clicked.connect(lambda: self.set_open(False))
        self.panel.quit_clicked.connect(self.quit)
        self.bar.submitted.connect(lambda t: self.agent.submit(t, "typed"))
        self.bar.closed.connect(lambda: self.set_typing(False))
        self.bar.clicked.connect(self._with_us_again)

        self.keys = desk.Hotkeys(qt, self.on_hotkey)
        self._hotkey(HK_OPEN, cfg.hotkey_open)

        self.tray = QSystemTrayIcon(QIcon(orb_pixmap(64)), self)
        self.tray.setToolTip(f"spacedive · {self.agent.model_label}")
        self.tray.setContextMenu(self._menu())
        if not desk.TRAY_OPENS_MENU:               # else one click would do both
            self.tray.activated.connect(lambda reason: self.set_open(not self.open)
                                        if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()
        desk.opened_again(qt, lambda: self.open or self.closing or self.set_open(True))

        self._poll = QTimer(self)
        self._poll.timeout.connect(self._tick)
        self._poll.start(25)

        self.agent.start()
        if not args.no_stt:
            self._listen()
        self.set_open(True)
        if args.typing:
            QTimer.singleShot(120 if INSTALLED else 1200, lambda: self.set_typing(True) if self.open else None)
        if args.record:
            self.record(True, args.record)

    # -- menu -----------------------------------------------------------------
    def _menu(self) -> QMenu:
        m = QMenu()
        act = QAction(f"展开或收起面板  ({system.keys_shown(self.cfg.hotkey_open, False)})", m)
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
        agent_action(m)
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
        every = m.addAction("删除、发送前每次都问")
        every.setCheckable(True)
        every.setChecked(self.cfg.review_all)
        every.triggered.connect(lambda enabled: self._set("review_all", enabled))
        chatter = m.addAction("闲聊模式（旁边有人说话时打开，不像对它说的就不理）")
        chatter.setCheckable(True)
        chatter.setChecked(self.cfg.ignore_chatter)
        chatter.triggered.connect(lambda enabled: self._set("ignore_chatter", enabled))
        if self.cfg.vision != "off" and not self.cfg.codex_paused:
            memory = QAction("聆听时保留最近 12 秒画面（仅内存）", m, checkable=True)
            memory.setChecked(bool(self.cfg.scene_seconds))
            memory.triggered.connect(lambda enabled: self._set("scene_seconds", 12 if enabled else 0))
            m.addAction(memory)
        if APP: desk.at_login(m)  # noqa: E701
        m.addSeparator()
        q = QAction("彻底退出 spacedive", m)
        q.triggered.connect(self.quit)
        m.addAction(q)
        self._menu_ref = m
        return m

    def _listen(self) -> None:
        start = lambda: self.closing or self.args.no_stt or self.stt.start()  # noqa: E731
        if self.args.wav:
            start()
        else:
            desk.microphone(start, lambda: self.closing or self.args.no_stt or self.hear({"type": "error", "text": "没有麦克风权限，听不到你说话。"}))

    def _voice(self, enabled: bool) -> None:
        """Keyboard-only mode owns no microphone handle."""
        self.args.no_stt = self.cfg.keyboard_only = not enabled
        self.cfg.save()
        self.panel.muted = not enabled
        if enabled:
            self.set_typing(False)
            self._listen()
        else:
            self.agent.answers.cancel(clear=True)
            self.sync_scenes()
            self.stt.close()
            if self.open:
                self.set_typing(True)
        self.panel.update()

    def _dropped(self, *at: int) -> None:
        """They have put the panel somewhere: there it is the next time too. Without a place: one of the three at the top again."""
        self.cfg.panel_at = list(at)
        self.panel.spot = at or None
        try:
            self.cfg.save()
        except OSError:
            pass                                   # (it stays there until the app is closed)

    def _set(self, key: str, value: str) -> None:
        self.agent._apply({key: value}, True, "")      # the same road a spoken "动作快一点" takes

    def _overlays(self) -> list:
        return [self.panel, *(w for x in (self.bar, *self.callouts.values()) for w in (x.shade, x)), *self.notes, self._ring, self.pointer]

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
            self._dropped()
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
        self.tray.setToolTip(f"spacedive · {self.agent.model_label}")
        self.tray.setContextMenu(self._menu())
        self._ears()

    def record(self, on: bool, path: str = "") -> None:
        """Record the screen with the overlay in it (other recorders cannot see the overlay)."""
        if on and self.recorder is None:
            from pathlib import Path
            out = Path(path) if path else Path.home() / desk.FILMS / time.strftime("spacedive-%Y%m%d-%H%M%S.mp4")
            rec = Recorder(out, self._overlays)
            if rec.start():
                self.recorder = rec
                self._rec_timer.start(80)
                if not path:
                    self.panel.set_line("开始录屏，说「停止录屏」结束", "hint", seconds=3.0)
            else:
                msg = "无法启动录屏，请检查 Windows 媒体功能和保存目录" if INSTALLED and not APP else "录屏需要 ffmpeg，没有找到"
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
                self.keys.take_off(ident)
                self._registered.discard(ident)
            return
        if ident in self._registered:
            return
        codes = parse_combo(combo) or []
        if codes and self.keys.put_on(ident, codes):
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
            if not self.bar.takes_return() and not _they_write(self._asked_at):       # "取消" and Return is not a yes, nor is the Return of their own message
                self.agent.answer(True)
        elif ident == HK_NO:
            self.agent.answer(False)

    def _tick(self) -> None:
        # Esc twice within a second stops the current task (and never eats the key)
        down = desk.esc_down()
        if down and not self._esc_down and self.open:
            now = time.monotonic()
            if now - self._esc_at < 1.0 and not self.agent.idle() and self.agent.state != "confirm":
                self.agent.stop()
                self._stopped_note()
            self._esc_at = now
        self._esc_down = down
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._ticks % 4 == 0:
            self.agent.watch()
        if HK_YES in self._registered and (_they_write(self._asked_at) or desk.person.last > self._ours_at):
            self._hotkey(HK_YES, "enter", on=False)            # they write in another program, or clicked there: Return is for that, and is no yes
            if "confirm" in self.callouts:
                self._show_question(self._question.get("seconds", 0))

    # -- open / minimise / typing ---------------------------------------------
    def sync_scenes(self) -> None:
        self.listening = self.open and not self.panel.muted and not self.bar.isVisible()
        if not self.listening:
            self.agent.hearing(False)
        self.agent.answers.scenes.listening(self.listening and not self.args.no_stt and not self.args.wav)
        self._ears()

    def _ears(self) -> None:
        """Where our icon can say that nothing is listened to (the Mac's menu bar), it does."""
        if hasattr(desk, "ears"):
            desk.ears(self.tray, self.panel.muted and not self.args.no_stt)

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

    def _with_us_again(self) -> None:
        """They opened the bar, or clicked into the one that was open all the time, and Return is the yes again."""
        if "confirm" in self.callouts and HK_YES not in self._registered:
            self._ours_at = time.monotonic()
            self._asked_at = self._ours_at + 2
            self._hotkey(HK_YES, "enter")
            self._show_question(self._question.get("seconds", 0))

    def set_typing(self, on: bool) -> None:
        self.panel.typing_open = on
        if on:
            self.bar.open_under(self.panel)
            self._with_us_again()
            self.agent.prepare()
            self.stt.set_muted(True)
        else:
            self.bar.hide()
            self.stt.set_muted(self.panel.muted)
        self.sync_scenes()
        self.panel.update()

    def mute(self, on: bool) -> None:
        """Its ears, by word, by the orb or by the menu. What was heard already is not acted on either (Stt.set_muted)."""
        self.panel.muted = on
        if on:
            self.agent.answers.cancel(clear=True)
        if not self.bar.isVisible():
            self.stt.set_muted(on)
        self.sync_scenes()
        self.panel.update()

    def on_orb(self) -> None:
        if INSTALLED and self.args.no_stt and self.agent.state != "paused":
            self.set_typing(not self.bar.isVisible())
            return
        if self.agent.state == "paused":
            self.agent.resume()
            return
        self.mute(not self.panel.muted)

    # -- events ---------------------------------------------------------------
    def broke(self, kind, e, tb) -> None:
        """An error of our own that nobody caught. Without a console it was seen by nobody: what should have come up did not, and the log said nothing."""
        text = self.agent.unsaid("".join(traceback.format_exception(kind, e, tb)))
        if sys.stderr:
            sys.stderr.write(text)
        try:
            self._write("app", {"type": "broke", "text": text[-3000:]})
        except (OSError, ValueError):
            pass                                   # (the log is closed already)

    def _write(self, source: str, ev: dict) -> None:
        if self._log and ev.get("type") not in ("level", "cursor", "answer_preview"):
            self._log.write(json.dumps({"t": round(time.time(), 3), "src": source, **through(ev, self.agent.unsaid)}, ensure_ascii=False) + "\n")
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
    # an answer sits by the control that shows the figure it quotes, or by what was just written in; a
    # question sits by the thing about to be changed; "stopped here" sits where it stopped. What is about
    # nothing on the screen belongs to the orb. On which side of it, or where else, placing.py finds out.
    def _physical(self, x: float, y: float) -> tuple[int, int]:
        scr = QGuiApplication.screenAt(QPoint(int(x), int(y))) or QGuiApplication.primaryScreen()       # (the panel may be on another screen)
        g, dpr = scr.geometry(), desk.per_point(scr)
        return int(g.x() + (x - g.x()) * dpr), int(g.y() + (y - g.y()) * dpr)

    def _anchor(self, ev: dict, below_tag: bool = False) -> tuple[int, int, int, int] | None:
        """What the words are about, None when that is nothing on the screen."""
        if ev.get("rect"):
            l, t, r, b = ev["rect"]
            return int(l), int(t), int(r), int(b)
        if ev.get("at"):
            x, y = ev["at"]
            return (int(x) - 8, int(y) - 8, int(x) + 8, int(y) + (86 if below_tag else 8))
        return None

    def _home(self) -> tuple[float, float, float, float]:
        """Our orb and the line under it: where the words stand that are about nothing on the screen."""
        p = self.panel
        x, y = p.x() + p.W / 2, p.y() + p.ORB_Y
        return x - 6, y - p.ORB_R - 6, x + 6, y + p.ORB_R + 6 + p.PILL_H + 8 + p.LINE_H

    def _look(self, r: tuple[float, float, float, float]) -> Callable:
        """How much there is to see at each place in this part of the screen."""
        try:
            scr = QGuiApplication.screenAt(QPoint(int(r[0]), int(r[1]))) or QGuiApplication.primaryScreen()
            k = scr.devicePixelRatio()             # a picture counts in pixels. On a Mac nothing else does (see desk.per_point there)
            x, y = (round(v * k / desk.per_point(scr)) for v in self._physical(r[0], r[1]))
            return placing.Seen(placing.copied(glass.grab, x, y, int((r[2] - r[0]) * k), int((r[3] - r[1]) * k)), r[0], r[1], k)
        except Exception:  # noqa: BLE001 - the words come up all the same
            self.broke(*sys.exc_info())
            return lambda r: 0.0

    def _in_the_way(self, kind: str) -> list[tuple]:
        """What a box had better not lie on: the orb, the other boxes, what they type to us, their mouse."""
        l, t, r, b = self._home()
        mouse = QCursor.pos()
        out = [((l - 90, t, r + 90, b), 1.0), ((mouse.x() - 14, mouse.y() - 14, mouse.x() + 14, mouse.y() + 22), 0.3)]
        if self.bar.isVisible():
            out.append((_rect(self.bar), 2.0))
        return out + [(_rect(c), 1.5) for k, c in self.callouts.items() if k != kind]

    def _callout(self, kind: str, text: str, ev: dict, chips=(), hint: str = "", seconds: float | None = None,
                 clear: tuple[int, int, int, int] | None = None, below_tag: bool = False) -> None:
        if not self.open:
            return
        self._close_callout(kind, fade=False)
        show = ev.get("show") or {}
        at = show.get("at") or (self.cfg.words_at if kind == "say" else "auto")
        if at == "mouse":
            m = QCursor.pos()
            x, y = self._physical(m.x(), m.y())
            ev = {"rect": (x - 8, y - 8, x + 16, y + 24)}
        elif at == "orb":
            ev = {}
        if isinstance(at, str):
            at = place_on_screen(at)
        if kind == "say":
            self._last_words = text, ev, chips, hint
            seconds = show.get("seconds") or min(22.0, 4.0 + 0.12 * len(text)) * self.cfg.words_time
            seconds = float("inf") if seconds < 0 else seconds
        box = Callout(text, self._anchor(ev, below_tag), chips=chips, hint=hint, seconds=seconds, kind=kind, clear_px=clear,
                      home=self._home(), window_px=ev.get("win") or self.agent.executor.front(), keep=self._in_the_way(kind), look=self._look,
                      size=show.get("size", 1.0), shape=show.get("shape", ""), at=at)
        box.chip_clicked.connect(self.on_chip)
        box.destroyed.connect(lambda _=None, k=kind, bx=box: self.callouts.pop(k, None) if self.callouts.get(k) is bx else None)
        self.callouts[kind] = box
        box.show()
        s = box.spot
        self._write("app", {"type": "box", "kind": kind, "side": s.side, "at": [round(v) for v in (s.x, s.y, box._box_w, box._box_h)], "cost": round(s.cost, 2)})

    def _do_with_itself(self, what: str) -> None:
        """What it was told to do with itself: commands.SELF."""
        word, _, where = what.partition(" ")
        box = self.callouts.get("say")
        if word == "hide":
            self.set_open(False)
        elif word == "type":
            self.set_typing(True)
        elif word in ("move", "aside"):
            p = self.panel
            g = (p.screen() or QGuiApplication.primaryScreen()).availableGeometry()
            w, h = 2 * p.ORB_R + 180, 2 * p.ORB_R + p.PILL_H + 30       # the orb with the word under it
            old = self._home()
            spot = placing.choose([(w, h, 0.0)], (g.x(), g.y(), g.x() + g.width(), g.y() + g.height()), window=self._front(), look=self._look, home=None,
                                  keep=[((old[0] - 90, old[1], old[2] + 90, old[3]), 3.0)] if word == "aside" else (), at=place_on_screen(where.removeprefix("to ")) if where else None)
            at = p._in_reach(QPoint(int(spot.x + w / 2 - p.W / 2), int(spot.y + p.ORB_R - p.ORB_Y)))
            p.spot = (at.x(), at.y())
            p.place()
            self._dropped(at.x(), at.y())
        elif word == "again" and self._last_words:
            text, ev, chips, hint = self._last_words
            self._callout("say", text, ev, chips=chips, hint=hint)
        elif word == "pin":
            if box is None and self._last_words:
                self._do_with_itself("again")
                box = self.callouts.get("say")
            if box is not None:
                box.pin()
        elif word in ("quit", "restart"):
            if word == "restart":
                self.again = True                  # main starts the next one when this one has let go of everything
            QTimer.singleShot(200, self.quit)

    def _front(self) -> tuple | None:
        """The window in front, in logical pixels."""
        r = self.agent.executor.front()
        return W._logical_rect(r) if r else None

    def _close_callout(self, kind: str, fade: bool = True) -> None:
        old = self.callouts.pop(kind, None)
        if old is not None:
            old.dismiss() if fade else old.close()
        if kind == "confirm" and self._ring is not None:
            ring, self._ring = self._ring, None
            ring.close()

    def on_stop_clicked(self) -> None:
        if not self.agent.idle():
            self.agent.stop()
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
            if not (self.panel.line and self.panel.line_kind == "right"):      # (put right, it stands there still)
                self.panel.set_line(self._heard_text, "heard", seconds=8.0)
        elif what == "thinking":
            self.panel.set_activity("Codex 在想")

    def _show_question(self, secs: float) -> None:
        ev = self._question
        self._callout("confirm", re.sub(r"[\s?？。.]+$", "", ev["text"]) + "？", ev, chips=[("确认", "yes"), ("取消", "no")],
                      hint=(f"{secs:.0f} 秒后自动继续 · " if secs else "") + "直接说也行，或按 " + ("Enter / Esc" if HK_YES in self._registered else "Esc"),
                      clear=system.box_in_front())
        if ev.get("rect") and self.open:           # ring the thing the question is about (the question before it took its own along)
            self._ring = Annotation(tuple(ev["rect"]), "")
            self._ring.show()

    def _show_answer(self, text: str, ev: dict) -> None:
        if self.agent.busy and self.agent.state == "paused":
            # A question must not cover the only controls that let the user
            # resume or stop the underlying task.
            self._close_callout("say", fade=False)
            self._callout("paused", text, {},
                          chips=[("继续", "resume"), ("停止", "stop")], hint="上一步已暂停")
        else:
            self._callout("say", text, ev)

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
                self._show_answer(ev["text"], ev)
                if self.args.exit_after:
                    self._done = getattr(self, "_done", 0) + 1
                    if self._done >= self.args.exit_after:
                        QTimer.singleShot(1500, self.quit)
        elif kind == "state":
            state = ev["state"]
            self.panel.set_state(state)
            confirming = state == "confirm"
            self._asked_at = self._ours_at = time.monotonic()
            self._hotkey(HK_YES, "enter", on=confirming and not _they_write(self._asked_at))
            self._hotkey(HK_NO, "esc", on=confirming)
            if not confirming:
                self._close_callout("confirm")
            if state != "paused":
                self._close_callout("paused")
                self.pointer.release()
        elif kind == "heard":
            if ev.get("source") == "put right":    # a word was misheard, and the model has read it right
                self._heard_text = ev["text"]
                self.panel.set_line(ev["text"], "right", seconds=4.0)      # no "heard": what it does next comes at once, and takes that away
                return
            if not self.agent.busy and not self.agent.answers.active and self.panel.state == "working":
                self.panel.set_activity("")
                self.panel.set_state("listening")
            if (box := self.callouts.get("say")) is None or box._until != float("inf"):       # (told to keep it)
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
            self._question = ev
            self._show_question(ev.get("seconds", 0))
            if self.args.auto_answer:
                QTimer.singleShot(2200, lambda: self.agent.answer(self.args.auto_answer == "yes"))
        elif kind == "confirm_hold":               # "wait": the question stays, the countdown is off
            self._question = {**self._question, "seconds": 0}
            self._show_question(0)
        elif kind == "paused":
            self.pointer.hold()
            reason = "你在操作，我先停在这里" if ev.get("why") == "user" else "好，停在这里等你"
            tip = self.pointer.tip_global()
            self._callout("paused", reason, {"at": ev.get("at") or self.pointer.isVisible() and self._physical(tip.x(), tip.y())}, below_tag=True,
                          chips=[("继续", "resume"), ("停止", "stop")], hint="说出来也行")
        elif kind == "ignored":
            # heard, but it did not sound like a request: say so quietly, and offer a way to overrule
            self.panel.set_line(ev["text"], "faint", chip=("照做", "do_it"), seconds=4.0, tail="没当成对我说的" if ev.get("aside") else "没听懂")
        elif kind == "waiting_more":
            self.panel.set_line(ev["text"] + " …", "heard", seconds=4.0)
        elif kind == "unclear":
            self.panel.set_line(ev["text"], "hint", seconds=4.0)
        elif kind == "mute":
            if self.args.no_stt:                             # there are no ears to open or close: that is the other switch, in our icon's menu
                self.panel.set_line("现在只用键盘，没在听" + ("。可在托盘启用麦克风" if INSTALLED and not ev["on"] else ""), "hint", seconds=5.0)
            elif ev["on"]:
                self.mute(True)
                self.panel.set_line("不听了。点一下圆球再叫我", "hint", seconds=5.0)
            elif self.panel.muted:
                self.mute(False)
                self.panel.set_line("我在听", "hint", seconds=2.5)
            else:
                self.panel.set_line("我在听。电脑的声音要说“电脑取消静音”", "hint", seconds=4.0)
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
            self._close_callout("say")
            for n in list(self.notes):
                n.close()
            self.notes.clear()
        elif kind == "setting":
            self._on_setting(ev)
        elif kind == "self":
            self._do_with_itself(ev["do"])
        elif kind == "record":
            self.record(bool(ev.get("on")))
        elif kind == "error":
            self.panel.set_line(ev["text"], "error", seconds=9.0)
        elif kind == "ready":
            hint = "仅用键盘  ·  可在托盘启用麦克风" if self.args.no_stt else f"说话就行  ·  {system.keys_shown(self.cfg.hotkey_mode)} 打字  ·  连按两下 Esc 停"
            self.panel.set_line(hint, "hint", seconds=7.0)
        elif kind == "task_done":
            self._beat += 1
            self.panel.set_activity("")
            self.panel.clear_line(("heard",))
            if self.args.exit_after:
                self._done = getattr(self, "_done", 0) + 1
                if self._done >= self.args.exit_after:
                    QTimer.singleShot(1500, self.quit)

    def hear(self, ev: dict) -> None:
        """From the recogniser's thread: the agent first, the picture of it after."""
        if not self.closing:
            self._to_agent(ev)
            self.bridge.stt.emit(ev)

    def on_stt(self, ev: dict) -> None:
        if self.closing:
            return
        self._write("stt", ev)
        kind = ev["type"]
        if kind == "level":
            self.panel.level = ev["v"]
        elif kind == "partial":
            if ev.get("text") and self.listening:
                self.panel.set_line(ev["text"], "heard", seconds=3.0)   # so the speaker sees it is being heard
        elif kind in ("final", "dropped"):
            self.panel.clear_line(("heard",))
        elif kind in ("error", "closed"):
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
        for ident in list(self._registered):
            self._hotkey(ident, "", on=False)
        self.keys.close()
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
    ap = argparse.ArgumentParser(prog="spacedive")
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
    desk.ready()
    # Never let a double launch register the hotkeys twice or compete for the mic.
    lock = instance_lock()
    if not lock.tryLock(0):
        if INSTALLED:
            request("show", timeout=600)
            return 0
        print("spacedive 已在运行，或无法取得启动锁。", file=sys.stderr)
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
        if not desk.permissions(cfg):
            if runtime:
                runtime.close()
            lock.unlock()
            return 0
    app = App(qt, cfg, args, runtime=runtime)
    qt.aboutToQuit.connect(app.shutdown)
    sys.excepthook = app.broke
    threading.excepthook = lambda a: app.broke(a.exc_type, a.exc_value, a.exc_traceback)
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
                desk.nudge(240, 120)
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
                if kind.endswith("@paused") and app.agent.state != "paused":
                    waited[0] += 1
                    if waited[0] > 60:             # it never stopped: nothing to say "go on" to
                        app._write("script", {"type": "said", "kind": kind, "text": "（它没有停，这句没说）"})
                        step(i + 1)
                        return
                    QTimer.singleShot(150, fire)
                    return
                if kind.endswith("@idle") and not app.agent.idle():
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
        if app.again:
            from .control import launch
            launch(again=True)
