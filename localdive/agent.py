"""The loop: hear a request, look at the screen, act, look again.

Runs on its own thread and owns all UI Automation objects. Talks to the rest of the app
only through `submit()/stop()/resume()/answer()` and the `emit` callback.
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import threading
import time
from typing import Callable

from . import perception as P
from . import selfset
from .rollback import CHAT_APPS, ROLLBACK, describe as journal_text, is_search_box, undo_count
from .actions import Input, Launcher, parse_combo
from .answers import Answers, guide_only, guide_target, visual_action
from .brain import Brain
from .cloud import CloudBrain
from .commands import CLICKS, Command, parse, whole_commands
from .config import DATA, Config, load_env
from .dialogue import DO_IT, announces_more, classify, continues, join
from .phrases import describe
from .fastpath import NO, RESUME, STOP, YES, BROWSERS, SIMPLE, FastPath, first_clause, split_clauses
from .skills import Front, fix_name

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

RISKY = re.compile(
    r"发送|发布|发表|提交|删除|移除|清空|卸载|格式化|支付|付款|购买|下单|转账|确认订单|永久|"
    r"\b(send|post|publish|submit|delete|remove|erase|uninstall|format|pay|buy|purchase|order|transfer|"
    r"empty|discard|sign out|log out)\b", re.I)
_DRAFT_ONLY = re.compile(r"(?:别|不要|不许|不用|禁止|不准|先不)(?:点[击开]?|直接|真的|再)?(?:发[送布出]?|提交|回复)|只(?:保留|存|保存|写|起草).{0,3}草稿|\b(?:do not send|don.t send|draft only)\b", re.I)
_SEND = re.compile(r"发送|发布|提交|确认回复|\b(?:send|submit|publish|post)\b",re.I)
_TRIM = " \t\r\n,，。.!！?？;；、"
# requests that take reading and judging, or run over many items: the cloud model's kind of work
_DEPTH = re.compile(
    r"总结|概括|归纳|摘要|比较|对比|整理|提取|翻译|根据|按照|参照|分析|统计|汇总|排序|筛选|挑(?:出|选)|"
    r"最(?:便宜|贵|新|旧|高|低|大|小|多|少|近|早|晚|热门|好)的?|每(?:一)?[个行条项封张篇页]|所有|全部|依次|逐(?:个|一|条)|"
    r"填(?:写|表|入|好)|回复|起草|写(?:一)?[篇段封份个首]|改写|润色|画(?:一)?[个只张幅条朵]|"
    r"全?都(?:加|改|换|删|移|设|去|放|存|关|打开)|批量|"
    r"\b(?:summari[sz]e|compare|translate|extract|fill|reply|draft|each|every|all|draw)\b", re.I)
# a local model saying it cannot: the moment to hand the task up, before the person is told so
_GIVE_UP = re.compile(r"找不到|没找到|没有找到|未找到|无法|不能|做不到|看不到|看不见|不知道|不确定|不清楚|缺少|"
                      r"\b(?:cannot|can't|unable|not found|no such|missing|don't know)\b", re.I)
# keys a person might press; mouse buttons included, our own injections are filtered by time
_WATCH = [0x01, 0x02, 0x04] + list(range(0x08, 0x5E)) + list(range(0x60, 0x88)) + list(range(0xBA, 0xE0))


class Inbox(queue.Queue):
    """Wake the worker without holding its stop/dispatch lock during the wait."""
    def __init__(self):
        super().__init__()
        self.ready = threading.Event()

    def put(self, item, *args, **kwargs):
        super().put(item, *args, **kwargs)
        self.ready.set()


class Agent(threading.Thread):
    def __init__(self, cfg: Config, emit: Callable[[dict], None]) -> None:
        super().__init__(daemon=True, name="agent")
        self.cfg = cfg
        self.emit = emit
        self.inbox = Inbox()
        self.state = "starting"
        self.busy = False
        self.input = Input()
        self.launcher = Launcher(DATA)
        self.answers = Answers(cfg, emit)
        self._build_brain()
        self._rebuild = False              # the brain setting changed; swap it once no task is running
        self._from_model = False           # the command being run was written by a model, not matched from the person's words
        self._in_pause = False             # the agent thread is standing still, waiting for "go on"
        self._waiting_model = False        # a model's reply is being waited for; no command is running
        self._waiting_since = 0.0
        self._renaming = False             # F2 was pressed on a file: what is typed next is its new name
        self._journal: list[tuple[str, str, str]] = []     # commands of the running task that changed something
        self._history: list[dict] = []     # the last few tasks: what was asked, what was run, where
        self._typed = ""                   # what this task typed last, and into which window
        self._typed_in = 0
        self._last_cloud = False           # the task that finished last was done by the cloud model
        self._last_front = ""              # the program that was in front when it finished
        self._cloud_at: dict[str, float] = {}      # program -> when the cloud model last worked in it
        self._pre: tuple[str, int, str] = ("", 0, "")     # what the window in front listed before the running task
        self._hard = False                 # this task gets a thinking phase on every step
        self._taskbar_task = False
        self._view: dict | None = None     # geometry of the last picture shown to the model
        self._want_see = False
        self._early = ""                   # first step already started from a half-spoken sentence
        self._early_seen = ""
        self._fg_mark = 0                  # window in front right after our last action
        self._shape_at_click: tuple | None = None   # windows and popups on screen just before our last click
        self._click_t = 0.0
        self._prev_op = ""                 # the command before this one in the same reply
        self._settled = False              # nothing has acted since the last wait for the screen
        self._hold = threading.Event()     # "等一下": pause where we are until told to go on
        self._preempt = False              # a correction came in: drop the commands in flight and listen to it
        self._last_task = ""               # the request that finished last, for "不对，…" said right after it
        self._told: list[tuple[float, str]] = []    # what it reported to the person lately ("128 × 36 = 4608")
        self._guide_only = False
        self._draft_only = False
        self._risk = ""
        self._reading = False              # the request is a question: the answer has to be read off the window
        self._heard: tuple[str, float] | None = None     # the last request that was spoken, and when
        self._waiting: tuple[str, threading.Timer] | None = None   # a request held back because more is clearly coming
        self._speaking = False             # the person is talking right now (speech began, no sentence yet)
        self._ignored: tuple[str, float] | None = None   # the last thing heard and not taken as a request
        self._last_at: list[int] | None = None     # the spot on screen it acted on last
        self._confirm_rect: tuple | None = None    # what a question is about, when the next command says so
        self._progress = ""                # "3/8" while a list of the same step is being worked through
        self._speech_at = 0.0
        self._speech_gate = threading.Event()
        self._nav: tuple[int, str] | None = None    # a browser window that was just sent somewhere, and its old title
        self._last_done_at = 0.0
        self._clock = {"model": 0.0, "exec": 0.0, "settle": 0.0, "snap": 0.0}   # where a task's time went
        self.per: P.Perception | None = None
        self.snap: P.Snapshot | None = None
        self.fast: FastPath | None = None
        self._stop_evt = threading.Event()
        self._quit = threading.Event()
        self._resume = threading.Event()
        self._confirm_evt = threading.Event()
        self._confirm_ans = False
        self._additions: list[str] = []
        self._lock = threading.Lock()
        self._dirty = False
        self._approved = False
        self._note = ""
        self._cursor_ref = (0, 0)
        self._task_started = 0.0
        self._first_action_ms: float | None = None
        self._t0 = 0.0
        self.apply_speed()

    def _build_brain(self) -> None:
        """Both brains are built (building one costs nothing); `_use` puts one in charge."""
        cfg = self.cfg
        env = load_env()
        self.local_brain = Brain(cfg.ollama_host, cfg.model, cfg.num_ctx, vision=cfg.vision != "off",
                                 think=cfg.think == "on", ignore_chatter=cfg.ignore_chatter)
        self.cloud_brain = None
        if cfg.brain == "cloud" or (cfg.brain == "auto" and env.get("LD_CLOUD_KEY") and env.get("LD_CLOUD_BASE")):
            self.cloud_brain = CloudBrain(env.get("LD_CLOUD_BASE", ""), env.get("LD_CLOUD_KEY", ""), cfg.cloud_model,
                                          vision=cfg.cloud_vision != "off", effort=cfg.cloud_effort,
                                          ignore_chatter=cfg.ignore_chatter)
        pool = self.cloud_brain.client if self.cloud_brain else None
        self.answers.configure(env.get("LD_CLOUD_BASE", ""), env.get("LD_CLOUD_KEY", ""),
                               client=pool, google_key=env.get("GEMINI_API_KEY", ""))
        self.picture_brain = None
        if self.cloud_brain and cfg.cloud_picture_model and cfg.cloud_picture_model != cfg.cloud_model:
            self.picture_brain = CloudBrain(self.cloud_brain.base, self.cloud_brain.key, cfg.cloud_picture_model,
                                            vision=True, effort=cfg.cloud_effort, ignore_chatter=cfg.ignore_chatter, client=pool)
        self.long_brain = None
        if self.cloud_brain is not None and cfg.cloud_model_long and cfg.cloud_model_long != cfg.cloud_model:
            self.long_brain = CloudBrain(env.get("LD_CLOUD_BASE", ""), env.get("LD_CLOUD_KEY", ""), cfg.cloud_model_long,
                                         vision=cfg.cloud_vision != "off", effort=cfg.cloud_effort,
                                         ignore_chatter=cfg.ignore_chatter, client=pool)
        self._used_cloud = False
        self._budget = cfg.max_steps
        self._use("cloud" if cfg.brain == "cloud" else "local")

    def _use(self, which: str) -> None:
        """Put the local or the cloud brain in charge of the next model call."""
        cfg = self.cfg
        if which == "cloud" and self.cloud_brain is not None:
            self.cloud, self.brain = True, self.cloud_brain
            self.vision_mode, self.vision_coords, self.vision_edge = cfg.cloud_vision, "pixel", cfg.cloud_vision_max_edge
            self.ctx_tokens = 60000          # the listing of a busy screen is a few thousand; no need to trim early
            self._used_cloud = True
        else:
            self.cloud, self.brain = False, self.local_brain
            self.vision_mode, self.vision_coords, self.vision_edge = cfg.vision, cfg.vision_coords, cfg.vision_max_edge
            self.ctx_tokens = cfg.num_ctx

    def _can_shift(self) -> bool:
        """May it hand a task from the local model up to the cloud one by itself?"""
        if not (self.cfg.brain == "auto" and self.cfg.self_adjust and not self.cloud
                and self.cloud_brain is not None and self.cloud_brain.available()):
            return False
        # a chat or mail window shows other people's words: it does not leave this PC unless the person
        # has chosen the cloud model themselves
        fg = user32.GetForegroundWindow() or 0
        return not (fg and P.process_name(P.window_pid(fg)).lower() in CHAT_APPS)

    def _grounded(self, said: str, task: str) -> bool:
        """Are the figures in an answer on the screen (or in the request) exactly as quoted? Versions,
        times, sizes and long numbers are checked; small whole numbers may be counts it worked out."""
        snap = self.snap
        if snap is None:
            return True
        corpus = " ".join(f"{e.name} {e.value or ''}" for e in snap.elements) + " " + task + " " + " ".join(t for _, t in self._told)
        if snap.hwnd and self._reading:
            corpus += " " + " ".join(self.per.below_the_fold(snap.hwnd))
        corpus = corpus.replace(",", "").replace("，", "")
        for tok in re.findall(r"\d+(?:[.:]\d+)+|\d{4,}", said.replace(",", "")):
            if not re.search(r"(?<![\d.:])" + re.escape(tok) + r"(?![\d]|[.:]\d)", corpus):
                return False
        return True

    @staticmethod
    def _blob(snap) -> str:
        """Everything a window lists, as one piece of text (for "is this still on the screen")."""
        return " ".join(f"{e.name} {e.value or ''}" for e in snap.elements if not e.zone) if snap else ""

    @staticmethod
    def _items(snap) -> int:
        return sum(1 for e in snap.elements if e.kind == "item" and not e.zone) if snap else 0

    def _undo_until_gone(self, h: dict) -> bool:
        """Take a task back by pressing Undo and looking, again and again, until what the task typed is
        no longer on the screen and the window lists no more items (slides, rows) than before it.
        False when this cannot be judged from the listing: nothing new was typed, or the program does
        not list what is typed into it."""
        pre_blob, pre_items, pre_proc = h.get("pre") or ("", 0, "")
        tokens = [t for t in h.get("tokens") or [] if t not in pre_blob]
        snap = self._snapshot()
        if not tokens or not any(t in self._blob(snap) for t in tokens):
            return False
        same = bool(snap.process) and snap.process.lower() == pre_proc
        for n in range(1, 26):
            if self._stop_evt.is_set():
                break
            self.emit({"type": "action", "text": "key ctrl+z", "label": f"撤销 {n}", "progress": "", "at": self._window_top()})
            self.input.combo("ctrl+z")
            self._acted()
            time.sleep(0.3)
            snap = self._snapshot()
            if not any(t in self._blob(snap) for t in tokens) and (not same or self._items(snap) <= pre_items):
                break
        self.snap, self._dirty = snap, False
        self.emit({"type": "log", "text": f"rollback by looking: {n} undo"})
        return True

    def _thin(self) -> bool:
        snap = self.snap
        return bool(snap and snap.hwnd) and sum(1 for e in snap.elements if e.kind != "text" and not e.zone) < 4

    def _shift(self, why: str) -> None:
        self._use("cloud")
        if self.long_brain is not None:
            self.brain = self.long_brain           # it only goes up for hard things: the stronger of the two cloud models
        self._budget = max(self._budget, 2 * self.cfg.max_steps)      # and room to finish
        self.emit({"type": "gear", "to": "cloud", "why": why, "model": self.brain.model})

    def _pick_brain(self, ask: str) -> None:
        """At the start of the part of a task that needs a model: which one. No model is asked, so it costs nothing."""
        if self.cfg.brain == "cloud":
            # A previous long request may have selected long_brain. Re-evaluate every task.
            self._use("cloud")
            return
        if self.cfg.brain != "auto":
            return
        self._use("local")
        if not self._can_shift():
            return
        if len(split_clauses(ask)) >= 3 or len(ask) >= 40 or len(re.findall(r"[，,；;。]", ask)) >= 3:
            self._shift("long")                    # three steps or more left over after the shortcuts, or a long sentence
        elif _DEPTH.search(ask):
            self._shift("judgement")               # reading, comparing, writing, or one thing done to many
        elif self._thin() and self.cfg.vision == "off":
            self._shift("eyes")                    # the window lists nothing to press; it has to be looked at

    def _save_as(self, path: str) -> str:
        """Save the document in front under `path`: open the Save As dialog with the key the program
        uses for it, put the whole path into the file name box, confirm, and wait for the file."""
        path = os.path.normpath(path.strip().strip('"'))
        fg = user32.GetForegroundWindow() or 0
        if not re.match(r"[A-Za-z]:\\", path) or not fg or P.window_pid(fg) == self.per.self_pid:
            self._note = "saveas needs a full path like C:\\folder\\name.ext and a document window in front."
            return "fail"
        old = os.path.getmtime(path) if os.path.exists(path) else 0.0
        if old and not self._approved and not self._ask(f"覆盖已有的 {os.path.basename(path)}"):
            return "stopped"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        proc = P.process_name(P.window_pid(fg)).lower()
        f12 = proc in ("excel.exe", "winword.exe", "powerpnt.exe", "mspaint.exe", "wps.exe", "et.exe", "wpp.exe", "visio.exe")
        if f12:
            self.input.focus_document(fg)          # a side pane may hold the keyboard
            time.sleep(0.1)
        if proc in ("excel.exe", "et.exe") and self.per.focused_type() == 50004:
            self.input.combo("enter")              # a cell still being edited swallows F12: finish the cell first
            time.sleep(0.15)
        self.input.combo("f12" if f12 else "ctrl+shift+s")
        self._acted()
        self._dirty = True
        dlg = 0
        t_key = time.monotonic()
        again = False
        end = t_key + 15.0                         # the first Save As of a session can take many seconds to come up
        while time.monotonic() < end and not dlg:
            if self._stop_evt.is_set() or self._preempt:
                return "stopped" if self._stop_evt.is_set() else "preempted"
            time.sleep(0.08)
            cur = user32.GetForegroundWindow() or 0
            if cur and cur != fg and P.window_class(cur) == "#32770":
                dlg = cur
            elif not again and cur == fg and time.monotonic() - t_key > 4.0:
                again = True                       # nothing at all has happened: the key was swallowed. Once more.
                self.input.combo("esc")
                time.sleep(0.2)
                self.input.combo("f12" if f12 else "ctrl+shift+s")
        if not dlg:
            self._note = "No Save As dialog came up. What is on the screen is listed now."
            return "fail"
        end = time.monotonic() + 6.0               # it is up; now wait until its file name box takes the keyboard
        while time.monotonic() < end and self.per.focused_type() not in (50004, 50003):
            time.sleep(0.08)
        time.sleep(0.25)
        self.input.combo("alt+n")                  # the file name box, whatever had the focus
        time.sleep(0.12)
        self.input.combo("ctrl+a")
        self.input.text(path)
        time.sleep(0.2)
        self.input.combo("enter")
        self._acted()
        end = time.monotonic() + 8.0
        while time.monotonic() < end:
            time.sleep(0.15)
            if os.path.exists(path) and os.path.getmtime(path) > old and (user32.GetForegroundWindow() or 0) != dlg:
                return "ok" if self._sleep(self.pause) else "stopped"
            cur = user32.GetForegroundWindow() or 0
            if old and cur and cur not in (dlg, fg) and P.window_class(cur) == "#32770":
                self.input.combo("alt+y")          # "replace the existing file?": the person already said yes
                time.sleep(0.3)
        self._note = f"{path} was not written. A dialog may be waiting for an answer; the screen is listed now."
        return "fail"

    # ------------------------------------------------------------------ its own settings
    def _self_commands(self, cmds: list[Command], literal: bool) -> None:
        for c in cmds:
            self._self_command(c, literal)

    def _self_command(self, c: Command, literal: bool) -> str:
        """`set`, `preset`, `record`: the agent changing itself. `literal` says the person's own words
        asked for exactly this; otherwise a model came up with it."""
        cfg = self.cfg
        if c.op == "record":
            self.emit({"type": "record", "on": c.text.strip().lower() not in ("off", "stop", "false", "0")})
            return "ok"
        if c.op == "preset":
            word, _, arg = c.text.strip().partition(" ")
            arg = arg.strip()
            if word == "show":
                self.emit({"type": "say", "text": selfset.summary(cfg) + "。预设：" + "、".join(list(selfset.PRESETS) + list(cfg.presets))})
                return "ok"
            if word == "save" and arg:
                cfg.presets[arg] = {k: getattr(cfg, k) for k, knob in selfset.KNOBS.items() if not knob.restart}
                cfg.save()
                self.emit({"type": "setting", "changes": {}, "text": f"存成预设「{arg}」"})
                return "ok"
            if word == "drop" and arg:
                cfg.presets.pop(arg, None)
                cfg.save()
                self.emit({"type": "setting", "changes": {}, "text": f"删掉预设「{arg}」"})
                return "ok"
            if word == "reset":
                fresh = Config()
                return self._apply({k: getattr(fresh, k) for k in selfset.KNOBS}, literal, "默认设置")
            changes = selfset.preset(c.text, cfg)
            if changes is None:
                self._note = f"There is no preset called {c.text}."
                self.emit({"type": "say", "text": f"没有叫「{c.text}」的预设"})
                return "ok" if literal else "fail"
            return self._apply(changes, literal, c.text.strip())
        key, _, raw = c.text.partition("=")
        try:
            return self._apply({key.strip(): selfset.coerce(key.strip(), raw)}, literal, "")
        except ValueError as e:
            self._note = f"Setting not changed: {e}."
            return "fail"

    def _apply(self, changes: dict, literal: bool, title: str) -> str:
        cfg = self.cfg
        changes = {k: v for k, v in changes.items() if hasattr(cfg, k) and getattr(cfg, k) != v}
        widen = {"review": lambda v: v == "timed", "review_seconds": lambda v: True, "brain": lambda v: v != "local",
                 "cloud_vision": lambda v: v != "off", "ollama_host": lambda v: True, "stt_python": lambda v: True,
                 "self_adjust": lambda v: bool(v)}
        risky = [k for k in changes if k in selfset.SENSITIVE and widen[k](changes[k])]
        if risky and not literal:
            # the model thought of this, the person did not say it in so many words: ask
            if not self._ask("把设置改成 " + "，".join(selfset.label(k, changes[k]) for k in risky)):
                for k in risky:
                    changes.pop(k)
        for k, v in changes.items():
            setattr(cfg, k, v)
        if changes:
            cfg.save()
        self.apply_speed()
        if "gemini_answers" in changes:
            self.answers.cancel(clear=True)
            self.answers.warm_google()
        if {"brain", "cloud_model", "cloud_model_long", "cloud_effort", "cloud_vision", "vision", "model",
            "ollama_host", "num_ctx", "ignore_chatter", "cloud_picture_model", "cloud_answer_model",
            "direct_answers", "cloud_answer_fallback"} & set(changes):
            self.switch_brain()                   # takes effect before the next task
        said = "，".join(selfset.label(k, v) for k, v in changes.items())
        text = (f"{title}：{said}" if title and said else title or said) or "已经是这样了"
        self.emit({"type": "setting", "changes": changes, "text": text})
        return "ok"

    def switch_brain(self) -> None:
        """Called from the menu after `cfg.brain` changed. Takes effect before the next task."""
        self.answers.cancel(clear=True)
        if self.cfg.brain != "cloud" or self.cfg.cloud_vision == "off":
            self.answers.scenes.listening(False)
        self._rebuild = True

    def _warm_brain(self) -> None:
        self.answers.warm_google()
        if self.cloud and self.brain.available():
            threading.Thread(target=self.brain.warm, daemon=True, name="cloud-warmup").start()
            return
        if self.brain.available():
            self.emit({"type": "log", "text": f"loading {self.brain.model}…"})
            try:
                secs = self.brain.warm()
                self.emit({"type": "log", "text": f"model ready in {secs:.1f}s"})
            except Exception as e:  # noqa: BLE001
                self.emit({"type": "error", "text": f"model warm-up failed: {e}"})
        elif self.cloud:
            self.emit({"type": "error", "text": "cloud model: no LD_CLOUD_KEY / LD_CLOUD_BASE in .env"})
        else:
            self.emit({"type": "error", "text": f"Ollama model '{self.cfg.model}' not reachable at {self.cfg.ollama_host}"})
        if self.cfg.brain == "auto":
            ok = self.cloud_brain is not None and self.cloud_brain.available()
            self.emit({"type": "log", "text": "auto: local first, cloud when needed" if ok else "auto: no cloud key in .env, local only"})

    def apply_speed(self) -> None:
        self.glide, self.pause, self.input.typing_delay, self.glide_next, self.pause_next = self.cfg.speeds
        self.input.chunk = 1 if self.cfg.action_speed == "deliberate" else 24

    # ------------------------------------------------------------------ API (any thread)
    def submit(self, text: str, source: str = "voice") -> None:
        try:
            self._submit(text, source)
        finally:
            if source == "voice":
                self.hearing(False)

    def _submit(self, text: str, source: str) -> None:
        t = text.strip(_TRIM)
        if not t:
            return
        began = self._speech_at if self._speaking and source == "voice" else time.monotonic()
        if source == "voice":
            self._speaking = False
        answering = self.answers.active
        self.answers.cancel()
        self.emit({"type": "heard", "text": t, "source": source})
        if answering and not self.busy and STOP.match(t):
            self.emit({"type": "stopped", "why": "said"})
            return
        early, self._early, self._early_seen = self._early, "", ""
        if early and source == "voice":
            # the first step already ran while they were speaking; only the rest is left
            got = first_clause(t)
            if got and got[0] == early:
                t = t[len(got[1]):].strip(_TRIM)
                if not t:
                    return
        if self.state == "confirm":
            if YES.match(t):
                self.answer(True)
                return
            if NO.match(t) or STOP.match(t):
                self.answer(False)
                return
            # No stale approval after a correction or an unrelated follow-up. A new
            # question may still be answered, independently of the pending operation.
            self.answer(False)
            self.stop()
        if self.state == "paused" and RESUME.match(t):
            self.resume()
            return
        if ROLLBACK.match(t):
            # take back the last thing it did; said in the middle of a task, that task is stopped first
            self.emit({"type": "log", "text": "heard as rollback" + (" (busy)" if self.busy else "")})
            if self.busy:
                self.stop()
                if self.state == "paused":
                    self.resume()
            self.inbox.put(("rollback", t))
            return
        if re.fullmatch(r"(?:你|咱们|我们)?(?:现在|当前)?(?:你)?(?:正?在)?(?:用的?是?|使用的?是?|跑的?是?|是)?(?:什么|哪个|哪一个|啥)模型(?:啊|呀|呢)?|what model are you(?: using)?", t, re.I):
            self.emit({"type":"say","text":"，".join(f"{label}用 {name}" for label,name in self.cfg.model_routes())+"。"})
            return
        replay = self.answers.recall(t)
        if replay:
            self.emit({"type": "say", "text": replay})
            return
        own = selfset.parse(t, self.cfg)
        if own is not None:
            # about its own settings: takes effect now, whatever else is going on, and no model is asked
            self.emit({"type": "log", "text": "heard as settings" + (" (busy)" if self.busy else "")})
            self._self_commands(own, literal=True)
            if not self.busy:
                self.emit({"type": "task_done", "path": "settings", "outcome": "done", "steps": 0, "ms": 0,
                           "first_action_ms": 0})
            return
        # One sentence often arrives as several pieces, because the recogniser cuts at every pause.
        # A piece that carries on the previous one is joined to it instead of being judged on its own.
        prev = self._heard
        # what counts is how soon after the last sentence they started talking again, not how long the piece is
        carried_out = not self.busy and self._last_done_at > prev[1] if prev else False
        if source == "voice" and prev and began - prev[1] < 2.6 and not carried_out and continues(prev[0], t):
            full = join(prev[0], t)
            self.emit({"type": "log", "text": "heard as the rest of the last sentence"})
            self.emit({"type": "heard", "text": full, "source": "joined"})
            self._heard = (full, time.monotonic())
            self._continue(prev[0], full)
            return
        if DO_IT.match(t) and self._ignored and time.monotonic() - self._ignored[1] < 15:
            self.run_ignored()
            return
        recent = bool(self._last_task) and time.monotonic() - self._last_done_at < 20
        kind, payload = classify(t, self.busy, recent)
        unclassified_voice = kind == "chatter" and source == "voice"
        if unclassified_voice and not payload and not self.cfg.ignore_chatter:
            # Idle stop/cancel or a retracted sentence must not become a new task.
            self._drop_waiting()
            return
        if kind in ("request", "add", "correct") or (kind == "chatter" and (source == "typed" or not self.cfg.ignore_chatter)):
            # An information request never enters the action queue. Explicit "after that"
            # steps still belong to the running task.
            follow_step = (kind == "add" and payload != t and self.busy
                           and not re.fullmatch(r"然后呢|还有呢|还有吗|还有什么呢?", t))
            route = "" if follow_step else self.answers.route(t, conversational=kind == "chatter")
            if route:
                self._drop_waiting()
                self._heard = None
                if self.busy and self.state == "working":
                    self._hold.set()
                    self.emit({"type": "paused", "why": "question", "at": self._last_at})
                    self._set_state("paused")
                self.answers.ask(t, route)
                return
        if kind == "chatter" and (source == "typed" or not self.cfg.ignore_chatter):
            kind, payload = ("add" if self.busy else "request"), t      # typed words are always meant for us
        self.emit({"type": "log", "text": f"heard as {kind}" + (" (busy)" if self.busy else "")})
        if kind == "stop":
            self.stop()
            self.emit({"type": "stopped", "why": "said"})
        elif kind == "hold":
            self._hold.set()                       # no command runs from here on, until "go on"
            if self.busy and self.state == "working":
                # say so at once: it may be waiting for a model or for a window, with no command due for seconds
                self.emit({"type": "paused", "why": "asked", "at": self._last_at})
                self._set_state("paused")
        elif kind == "chatter":
            self._ignored = (t, time.monotonic())
            self.emit({"type": "ignored", "text": t})
        elif kind == "replace":
            self.stop()                            # drop what is running, then do the new thing
            self.emit({"type": "stopped", "why": "replaced", "next": payload})
            self.inbox.put(payload)
        elif kind == "correct":
            if self.busy:
                self._draft_only |= bool(_DRAFT_ONLY.search(t))
                self._guide_only |= guide_only(t)
                with self._lock:
                    self._additions.append("CORRECTION: " + t)
                self._preempt = True               # the commands still in flight are for the wrong thing
                self.brain.cancel()
                if self.state == "paused":
                    self.resume()
            else:
                self.inbox.put((t, self._last_task))   # about the task that has just finished
        elif kind == "add":
            if self.busy:
                self._draft_only |= bool(_DRAFT_ONLY.search(t))
                with self._lock:
                    self._additions.append(payload)
                    waiting = len(self._additions)
                self.emit({"type": "queued", "n": waiting})
                if self.state == "paused" and not unclassified_voice:
                    self.resume()
            else:
                self.inbox.put((payload, self._last_task))
        else:
            if source == "voice":
                self._heard = (payload, time.monotonic())
            self._enqueue(payload, source)

    def run_ignored(self) -> None:
        """The person says the sentence we let pass was meant for us after all."""
        got, self._ignored = self._ignored, None
        if got:
            self.emit({"type": "heard", "text": got[0], "source": "typed"})
            if self.busy:
                with self._lock:
                    self._additions.append(got[0])
            else:
                self.inbox.put(got[0])

    def hearing(self, on: bool = True) -> None:
        """The speech recogniser reports that the person has started to speak (or that it was nothing)."""
        if on and not self._speaking:
            self._speech_at = time.monotonic()
        self._speaking = on
        if on:
            self._speech_gate.set()
            # Stop a stale read-only reply on voice activity, before the first ASR partial.
            if self.answers.active:
                self.answers.cancel()
        else:
            self._speech_gate.clear()

    def _enqueue(self, text: str, source: str = "voice") -> None:
        """Start on a request, unless it announces something that has not been said yet
        ("新建8个文件夹" and the names still to come): then give the speaker a moment."""
        self._drop_waiting()
        if source == "voice" and announces_more(text):
            self.emit({"type": "waiting_more", "text": text})
            timer = threading.Timer(1.7, lambda: self._release(text))
            self._waiting = (text, timer)
            timer.daemon = True
            timer.start()
        else:
            self.inbox.put(text)

    def _release(self, text: str) -> None:
        w = self._waiting
        if not (w and w[0] == text):
            return
        if self._speaking:                         # still talking: what they are saying may be the rest of it
            timer = threading.Timer(0.5, lambda: self._release(text))
            self._waiting = (text, timer)
            timer.daemon = True
            timer.start()
            return
        self._waiting = None
        self.inbox.put(text)

    def _drop_waiting(self) -> None:
        w, self._waiting = self._waiting, None
        if w:
            w[1].cancel()

    def _continue(self, before: str, full: str) -> None:
        """The sentence went on after we had taken its first part for the whole."""
        if self._waiting and self._waiting[0] == before:
            self._enqueue(full)                    # nothing had started yet
            return
        if not self.busy and self.inbox.empty() and time.monotonic() - self._last_done_at > 4:
            self._enqueue(full)
            return
        # The first part is running or just ran. If the whole sentence is the same commands plus some
        # more (a list that grew), only the new ones are still to do; otherwise start over.
        try:
            old, _, old_rest = self.fast.plan(before)
            new, _, new_rest = self.fast.plan(full)
        except Exception:  # noqa: BLE001 - planning reads the screen snapshot from another thread
            old, old_rest, new, new_rest = [], "x", [], "x"
        if old and not old_rest and not new_rest and [str(c) for c in new[:len(old)]] == [str(c) for c in old]:
            if len(new) > len(old):
                self.inbox.put(("cmds", new[len(old):], full))
            return
        self.stop()
        self._enqueue(full)

    def preview(self, partial: str) -> None:
        """Called with the sentence so far while the person is still talking. If its first step is
        already complete and harmless (open or switch to an app), start on it right away."""
        if partial.strip(_TRIM) and self.answers.active:
            self.answers.cancel()
        if self.busy or self.fast is None or self._early:
            return
        got = first_clause(partial)
        if not got:
            return
        head, consumed = got
        if head != self._early_seen:          # wait until two partials in a row agree on it
            self._early_seen = head
            return
        cmds = self.fast.match(head)
        if cmds and all(c.op in ("open", "switch") for c in cmds):
            self._early = head
            self.emit({"type": "log", "text": f"early start: {head}"})
            self.inbox.put(head)

    def stop(self) -> None:
        self.answers.cancel()
        self._drop_waiting()
        with self._lock:
            self._stop_evt.set()
            self._hold.clear()
            self._preempt = False
            self._additions.clear()
            while True:
                try:
                    self.inbox.get_nowait()
                except queue.Empty:
                    break
        self.brain.cancel()
        self._resume.set()
        self._confirm_ans = False
        self._confirm_evt.set()

    def watch(self) -> None:
        """Called by the app a few times a second. While a model's reply is being waited for, no
        command is due for seconds; a person taking the mouse then should see it stop at once."""
        now = time.monotonic()
        if not (self.busy and self._waiting_model and self.state == "working" and not self._hold.is_set()
                and now - self._waiting_since > 0.35 and now - max(self.input.last_mouse, self.input.last_inject) > 0.4):
            return
        touched = self._user_touched()
        # Looked at again after the pointer was read: the agent may have started its next command in
        # between, and then the pointer moved because the agent moved it (seen: its own click on
        # "Heading 1" was taken for the person's hand).
        if touched and self._waiting_model and time.monotonic() - self._waiting_since > 0.35:
            self._hold.set()
            self.emit({"type": "paused", "why": "user", "at": self._last_at})
            self._set_state("paused")

    def resume(self) -> None:
        if self._hold.is_set() and not self._in_pause:
            # "wait" and "go on" both came before the next command was due: nothing has to be woken
            self._hold.clear()
            self._baseline()                       # where the person left the pointer is where it now belongs
            self._waiting_since = time.monotonic()
            if self.busy:
                self._set_state("working")
            return
        self._resume.set()

    def answer(self, yes: bool) -> None:
        self._confirm_ans = yes
        self._confirm_evt.set()

    def quit(self) -> None:
        self.answers.scenes.listening(False)
        self.answers.cancel(clear=True)
        self._quit.set()
        self.stop()

    # ------------------------------------------------------------------ thread
    def run(self) -> None:
        self.per = P.Perception()
        self.launcher.load()
        self.fast = FastPath(self._find_element, self._is_app, self._is_window,
                             lambda: self.snap.process if self.snap else "",
                             lambda c: parse_combo(c) is not None,
                             front=lambda: (Front(self.snap.process, self.snap.title, P.window_class(self.snap.hwnd))
                                            if self.snap and self.snap.hwnd else Front()),
                             find_item=self._find_item, settings=lambda: self.cfg)
        self._warm_brain()
        self._set_state("listening")
        self.emit({"type": "ready"})
        while not self._quit.is_set():
            if self._rebuild:
                self._rebuild = False
                self._build_brain()
                self._warm_brain()
            # Claim work atomically with clearing the previous cancellation. A stop
            # after dequeue can no longer be lost just before _run_task starts.
            with self._lock:
                self.inbox.ready.clear()
                try:
                    text = self.inbox.get_nowait()
                except queue.Empty:
                    text = None
                if text is not None:
                    self.busy = True
                    self._stop_evt.clear()
                    self._preempt = False
                    self._hold.clear()
            if text is None:
                if not self.inbox.ready.wait(0.15):
                    self.per.prewarm(self.per.target_window())
                continue
            prior = ""
            preset = None
            undo = None
            if isinstance(text, tuple) and text[0] == "rollback":
                text = text[1]
                undo = self._history.pop() if self._history else {}
            elif isinstance(text, tuple) and text[0] == "cmds":
                _, preset, text = text             # the extra commands a sentence grew by
            elif isinstance(text, tuple):
                text, prior = text
            try:
                self._run_task(text, prior, preset, undo)
            except Exception as e:  # noqa: BLE001 - one bad task must not kill the loop
                self.emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
            finally:
                if undo is None and (self._journal or self._stop_evt.is_set()):
                    typed = [cell.strip() for op, body, _ in self._journal if op == "type" for cell in re.split(r"[\t\n]", body)]
                    self._history = (self._history + [{"text": text, "journal": list(self._journal), "hwnd": self._fg_mark,
                                                       "cloud": self._used_cloud, "pre": self._pre,
                                                       "tokens": [c for c in typed if len(c) >= 2]}])[-6:]
                self._last_task, self._last_done_at = (f"{prior}；{text}" if prior else text), time.monotonic()
                with self._lock:
                    self.busy = False
                    left, self._additions = self._additions, []
                    for t in left:
                        self.inbox.put((t[12:], self._last_task) if t.startswith("CORRECTION: ") else t)
                self._set_state("listening")

    # ------------------------------------------------------------------ helpers
    def _set_state(self, s: str) -> None:
        if s != self.state:
            self.state = s
            self.emit({"type": "state", "state": s})

    def _find_element(self, name: str) -> int | None:
        if not self.snap:
            return None
        e = self.snap.find(name)
        if e is None and not self.snap.screen_read:
            # not a listed control: look for those words anywhere on the screen
            self.per.add_screen_text(self.snap)
            e = self.snap.find(name)
        return e.id if e else None

    def _find_item(self, name: str) -> int | None:
        """A file or folder in the list in front, by the name a person would say: with or without
        its extension. Only an unambiguous match counts."""
        if not self.snap:
            return None
        q = name.strip().strip("\"'“”「」").casefold()
        if not q:
            return None
        rows = [e for e in self.snap.elements if not e.zone and e.kind in ("item", "row")]
        exact = [e for e in rows if e.name.casefold() == q]
        if len(exact) == 1:
            return exact[0].id
        stems = [e for e in rows if e.name.casefold().rsplit(".", 1)[0] == q]
        return stems[0].id if len(stems) == 1 and not exact else None

    def _windows(self) -> list[P.WindowInfo]:
        return P.list_windows(exclude_pid=self.per.self_pid)

    def _is_app(self, name: str) -> bool:
        L = self.launcher
        n = L.canonical(name)
        from .actions import DIRECT
        return bool(L.is_url(name) or L.site(name) or L.is_uri(name) or os.path.exists(name) or n in DIRECT or L.find_app(name)
                    or L.find_window(name, self._windows()))

    def _is_window(self, name: str) -> bool:
        return self.launcher.find_window(name, self._windows()) is not None

    def _context(self, task: str | None, snap: P.Snapshot, extra: list[str] | None = None) -> str:
        parts = []
        if task:
            parts.append(f"Task: {task}")
        for t in extra or []:
            if t.startswith("CORRECTION: "):
                parts.append(f"The user interrupted to correct you: {t[12:]}  (the commands you had not finished were dropped; "
                             "undo what was wrong if needed and do what they meant)")
            else:
                parts.append(f"The user added: {t}")
        # app names only: window titles carry arbitrary page and chat text, which both
        # derails a small model and has no business steering it
        apps: list[str] = []
        for w in self._windows():
            p = w.process.removesuffix(".exe").removesuffix(".EXE")
            label = w.title[:24] if p.lower() in ("applicationframehost", "") else p
            if label and label not in apps:
                apps.append(label)
        parts.append("Open apps: " + ", ".join(apps[:14]))
        told = [s for t, s in self._told if time.monotonic() - t < 300]
        if told and task:
            parts.append("You told the user a moment ago: " + " | ".join(told[-3:]))
        parts.append(f'Window in front: "{snap.title[:60]}" ({snap.process})')
        parts.append("Elements:\n" + (snap.listing(taskbar=self._taskbar_wanted(snap)) or "(none readable)"))
        return "\n".join(parts)

    def _taskbar_wanted(self, snap: P.Snapshot) -> bool:
        """The taskbar is some forty lines on every screen and almost never what a step needs (apps are
        opened and switched by name). It is listed when there is little else to go on, when the model
        asked to see everything, or when the request is about it."""
        thin = sum(1 for e in snap.elements if e.kind != "text" and not e.zone) < 4
        return thin or self._want_see or self._taskbar_task

    def _user_msg(self, task: str | None, snap: P.Snapshot, extra: list[str] | None = None,
                  note: str = "") -> dict:
        """One user turn: what was asked, what is on screen, and a picture when it helps."""
        # a window that lists next to nothing (a game, a canvas, a self-drawn app), or an explicit
        # `see`: read the text off the whole screen so there is something to act on
        thin = sum(1 for e in snap.elements if e.kind != "text" and not e.zone) < 4
        pictured = self.vision_mode != "off" and (self.vision_mode == "always" or thin or self._want_see)
        if (thin or self._want_see) and not (self.cloud and pictured):
            self.per.add_screen_text(snap)
        text = (note + "\n" if note else "") + self._context(task, snap, extra)
        if self._reading and snap.hwnd:
            more = self.per.below_the_fold(snap.hwnd)
            if more:
                text += ("\nFurther down in this window, out of view (readable; scroll there before clicking any of it):\n"
                         + "\n".join(more))
        msg: dict = {"role": "user", "content": text}
        self._view = None
        mode = self.vision_mode
        if mode != "off" and (mode == "always" or thin or self._want_see):
            # the window in front by default; the whole screen when the model asked to `see`,
            # or when there is no usable window at all
            whole = self._want_see or not snap.hwnd
            shot = self.per.screenshot(0 if whole else snap.hwnd, self.vision_edge, jpeg=self.cloud)
            if shot:
                self._view = shot
                norm = self.vision_coords == "norm1000"
                mx, my = (1000, 1000) if norm else (shot["w"], shot["h"])
                msg["images"] = [shot["b64"]]
                msg["image_mime"] = shot["mime"]
                what = "the whole screen" if whole else "the window in front"
                msg["content"] += (
                    f"\nA picture of {what} is attached. For things that are not in the listing use "
                    f"tap X Y, with X from 0 (left) to {mx} (right) and Y from 0 (top) to {my} (bottom).")
        self._want_see = False
        return msg

    def _to_screen(self, x: float, y: float) -> tuple[int, int] | None:
        v = self._view
        if not v:
            return None
        if self.vision_coords == "norm1000":
            fx, fy = x / 1000.0, y / 1000.0
        else:
            fx, fy = x / v["w"], y / v["h"]
        if not (-0.02 <= fx <= 1.02 and -0.02 <= fy <= 1.02):
            return None
        fx, fy = min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)
        return int(v["left"] + fx * (v["win_w"] - 1)), int(v["top"] + fy * (v["win_h"] - 1))

    def _trim(self, messages: list[dict]) -> None:
        for m in messages[:-1]:
            m.pop("images", None)      # only the newest picture stays in the conversation
        if self.cloud:
            # every token sent adds to the wait for the first token (measured about a quarter of a
            # second per thousand), and nothing is cached on the relay: keep the two newest screens
            screens = [m for m in messages if m["role"] == "user" and "Elements:\n" in m["content"]]
            for m in screens[:-2]:
                m["content"] = m["content"].split("Elements:\n")[0] + "Elements: (older screen omitted)"
        budget = int((self.ctx_tokens - 1500) * 1.6)  # rough characters that fit
        def size() -> int:
            return sum(len(m["content"]) for m in messages)
        i = 0
        while size() > budget and i < len(messages) - 2:
            m = messages[i]
            if m["role"] == "user" and "Elements:\n" in m["content"]:
                m["content"] = m["content"].split("Elements:\n")[0] + "Elements: (older screen omitted)"
            i += 1

    # -- the person always wins ----------------------------------------------
    def _baseline(self) -> None:
        self._cursor_ref = self.input.cursor()

    def _user_touched(self) -> bool:
        now = time.monotonic()
        if now - self._task_started < 0.35:
            self._cursor_ref = self.input.cursor()
            return False
        x, y = self.input.cursor()
        if now - self.input.last_mouse < 0.18:
            self._cursor_ref = (x, y)              # the pointer just moved because we moved it
        elif abs(x - self._cursor_ref[0]) + abs(y - self._cursor_ref[1]) > 16:
            return True                            # while we were only typing, a moving pointer is the person
        if now - self.input.last_inject < 0.18:
            return False                           # keys we pressed ourselves may still read as down
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in _WATCH)

    # ------------------------------------------------------------------ where things are on screen
    def _where(self) -> list[int] | None:
        """The spot a keyboard action applies to: the box with the keyboard, else the top of the window in front."""
        r = self.per.focus_rect()
        fg = user32.GetForegroundWindow() or 0
        if r and fg and 6 < r[2] - r[0] and r[3] - r[1] < 1200:
            l, t, rr, b = P.window_rect(fg)
            inside = l - 4 <= r[0] and r[2] <= rr + 4 and t - 4 <= r[1] and r[3] <= b + 4
            whole = (r[2] - r[0]) > 0.7 * (rr - l) and (r[3] - r[1]) > 0.5 * (b - t)
            if inside and not whole:               # a real box in the window in front, not the window itself
                return [r[0] + min(40, (r[2] - r[0]) // 2), (r[1] + r[3]) // 2]
        return self._window_top()

    def _window_top(self) -> list[int] | None:
        """A spot on the window in front where words about that window can sit: by its title, towards
        the left, clear of the orb that lives at the top centre of the screen."""
        fg = user32.GetForegroundWindow() or 0
        if not fg or P.window_pid(fg) == self.per.self_pid:
            return None
        l, t, r, b = P.window_rect(fg)
        return [max(l, 0) + min(380, (r - l) // 4), max(t, 0) + 52] if r - l > 40 else None

    def _subject(self, text: str) -> dict:
        """What an answer is about: the control that shows the figure it quotes, else the window in front.
        The answer is then displayed next to it instead of somewhere unrelated."""
        tokens = set(re.findall(r"\d+[:：.]\d+|\d{3,}", re.sub(r"(?<=\d)[,\s](?=\d{3})", "", text)))
        best, score = None, 0
        if tokens and self.snap:
            for e in self.snap.elements:
                name = re.sub(r"(?<=\d)[,\u202f](?=\d{3})", "", e.name + " " + (e.value or ""))
                got = sum(len(t) for t in tokens if t in name)
                if got > score:
                    best, score = e, got
        if best is not None and score >= 3 and self.per.still_there(best):
            return {"rect": list(best.rect)}
        # no figure to point at: an answer about a window is most often about its list (files, results, rows)
        rows = [e for e in (self.snap.elements if self.snap else []) if not e.zone and e.kind in ("item", "row")]
        if len(rows) >= 2:
            body = [e for e in rows if e.rect[0] >= sorted(x.rect[0] for x in rows)[len(rows) // 2] - 4] or rows
            l, t = min(e.rect[0] for e in body), min(e.rect[1] for e in body)
            r, b = max(e.rect[2] for e in body), max(e.rect[3] for e in body)
            return {"rect": [l, t, min(r, l + 900), b]}
        top = self._window_top()
        return {"at": top} if top else {}

    def _user_touched_since_pause(self) -> bool:
        x, y = self.input.cursor()
        return abs(x - self._cursor_ref[0]) + abs(y - self._cursor_ref[1]) > 16

    def _alive(self) -> str:
        """'ok', 'stopped', or 'resumed' (the person took over for a while; look again)."""
        if self._stop_evt.is_set():
            return "stopped"
        if self._preempt:
            return "preempted"
        # A new utterance may be a stop or a correction. Do not act while the
        # recognizer is still decoding it. Do not block the GUI or read-only answers.
        while self._speech_gate.is_set() and not self._early:
            if self._stop_evt.wait(.02) or self._quit.is_set():
                return "stopped"
            if self._preempt:
                return "preempted"
            if time.monotonic() - self._speech_at > 32:
                self.emit({"type": "say", "text": "语音还没有结束，已停止操作。"})
                return "stopped"
        if self._preempt:
            return "preempted"
        if self._stop_evt.is_set():
            return "stopped"
        if not self._hold.is_set() and not self._user_touched():
            return "ok"
        if self.state != "paused":                 # (a spoken "wait" has already said so)
            self.emit({"type": "paused", "why": "asked" if self._hold.is_set() else "user", "at": self._last_at})
        self._in_pause = True
        self._hold.clear()
        self._resume.clear()
        was = self.per.fingerprint()               # the window in front and what has the keyboard, as we leave it
        self._set_state("paused")
        try:
            while not self._resume.wait(0.1):
                if self._stop_evt.is_set() or self._quit.is_set():
                    return "stopped"
        finally:
            self._in_pause = False
        if self._stop_evt.is_set():
            return "stopped"
        if self._preempt:
            return "preempted"
        self._task_started = time.monotonic()
        self._baseline()
        self._set_state("working")
        # The same window is in front and the same control has the keyboard as when we stopped (the
        # person said "wait", or only moved the mouse): the next command is still the right one.
        # Anything else, and the screen has to be looked at again.
        return "ok" if self.per.fingerprint() == was else "resumed"

    def _sleep(self, secs: float) -> bool:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self._stop_evt.is_set():
                return False
            time.sleep(min(0.03, max(0.0, end - time.monotonic())))
        return True

    def _ask(self, what: str, rect: tuple | None = None) -> bool:
        if self._stop_evt.is_set() or self._preempt or self._quit.is_set():
            return False
        self._confirm_evt.clear()
        self._confirm_ans = False
        timed = self.cfg.review == "timed"
        self._set_state("confirm")
        where = {"rect": list(rect)} if rect else ({"at": self._window_top()} if self._window_top() else {})
        self.emit({"type": "confirm", "text": what, "seconds": self.cfg.review_seconds if timed else 0, **where})
        if timed:
            if not self._confirm_evt.wait(self.cfg.review_seconds):
                self._confirm_ans = True
        else:
            while not self._confirm_evt.wait(0.1):
                if self._stop_evt.is_set() or self._quit.is_set():
                    break
        ok = self._confirm_ans and not (self._stop_evt.is_set() or self._preempt or self._quit.is_set())
        self.emit({"type": "confirm_end", "ok": ok})
        self._task_started = time.monotonic()
        self._baseline()
        self._set_state("working")
        return ok

    def _settle(self, limit: float = 1.4) -> None:
        """Wait until what is in front has stopped changing (two identical looks 50 ms apart)."""
        t0 = time.perf_counter()
        try:
            if self._nav is not None:
                hwnd, old = self._nav
                self._nav = None
                end = time.monotonic() + (1.6 if self.cfg.action_speed == "fast" else 4.0)
                while time.monotonic() < end and not (self._stop_evt.is_set() or self._preempt or self._hold.is_set()):
                    now = P.window_title(hwnd)
                    if now and now != old and not now.startswith(("新标签页", "New Tab", "无标题", "Untitled", "about:blank")):
                        self._sleep(0.12 if self.cfg.action_speed == "fast" else 0.25)
                        break
                    time.sleep(0.06)
            if not self._sleep(0.06):
                return
            prev = None
            end = time.monotonic() + limit
            while time.monotonic() < end and not self._stop_evt.is_set():
                fp = self.per.fingerprint()
                if fp == prev:
                    return
                prev = fp
                time.sleep(0.05)
        finally:
            self._settled = True
            self._clock["settle"] += time.perf_counter() - t0

    def _acted(self) -> None:
        if self._first_action_ms is None:
            self._first_action_ms = (time.perf_counter() - self._t0) * 1000

    def _glide_to(self, x: int, y: int, glide: float | None = None) -> bool:
        glide = self.glide if glide is None else glide
        self.emit({"type": "cursor", "x": x, "y": y, "ms": int(glide * 1000)})
        if self.cfg.pointer == "system":
            sx, sy = self.input.cursor()
            steps = max(1, int(glide / 0.012))
            for i in range(1, steps + 1):
                if self._stop_evt.is_set() or self._preempt or self._hold.is_set():
                    return False
                t = i / steps
                t = t * t * (3 - 2 * t)
                self.input.move(int(sx + (x - sx) * t), int(sy + (y - sy) * t))
                time.sleep(0.012)
            return not self._stop_evt.is_set()
        return self._sleep(glide)

    def _click_ready(self, snap, element=None):
        # Review and pointer travel take time. Re-check immediately before dispatch.
        state = self._alive()
        if state != "ok":
            return "stale" if state == "resumed" else state
        current = user32.GetForegroundWindow()
        if current and current != snap.hwnd and P.window_pid(current) != self.per.self_pid:
            self._note = "The foreground window changed before clicking. Look again."
            return "stale"
        if element is not None and not self.per.still_there(element):
            self._note = "The target moved before clicking. Look again."
            return "stale"
        return "ok"

    def _front(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        if user32.GetForegroundWindow() == hwnd:
            return True
        return self.input.focus_window(hwnd)

    # ------------------------------------------------------------------ one command
    def _execute(self, c: Command) -> str:
        """Run one command, but never type or press keys into a window that took the focus on its own.

        Keystrokes go to whatever window is in front. If a chat app or a dialog from another
        program popped up since the last action, typing blind could send text to a person. So
        when the window in front belongs to a different program than it did after our previous
        action, stop and look again instead.
        """
        if c.op in ("type", "key") and self._fg_mark:
            cur = user32.GetForegroundWindow() or 0
            if cur and cur != self._fg_mark:
                pid = P.window_pid(cur)
                if pid != self.per.self_pid and pid != P.window_pid(self._fg_mark):
                    self._note = "Another program's window came to the front by itself; nothing was typed."
                    self._fg_mark = 0
                    return "stale"
        t0 = time.perf_counter()
        was_settled, self._settled = self._settled, False
        res = self._guarded(c)
        if c.op in ("open", "switch", "maximize", "minimize") and res == "ok":
            top = self._window_top()               # the words about a window go onto that window
            if top:
                self._last_at = top
                self.emit({"type": "at", "x": top[0], "y": top[1]})
        if c.op in ("open", "switch") and res == "ok":
            pass                                   # these wait for the new window themselves
        elif c.op in ("look", "see", "done", "say", "point", "clear", "await", "await_edit", "expect"):
            self._settled = was_settled            # nothing on screen changed
        else:
            self._settled = False
        self._clock["exec"] += time.perf_counter() - t0
        if res == "ok" and c.op in (*CLICKS, "type", "key", "drag", "saveas", "tap", "dtap", "rtap", "swipe"):
            fg = user32.GetForegroundWindow() or 0
            name = c.text
            if c.op in CLICKS and self.snap:
                el = self.snap.resolve(c.name, c.target)
                name = el.name if el else c.name
            if not self._guide_only:
                self._journal.append((c.op, name, P.process_name(P.window_pid(fg)) if fg else ""))
        self._prev_op = c.op
        self._fg_mark = user32.GetForegroundWindow() or 0
        return res

    def _shape(self) -> tuple:
        """The window in front and the menus or popups hanging off it. A tooltip is no popup: it comes
        up over any button the pointer rests on and takes no keys (seen in Excel: the tip of the Bold
        button made the Ctrl+S after it look as if it were meant for a menu)."""
        fg = user32.GetForegroundWindow() or 0
        if not fg:
            return (0,)
        def menu_like(h: int) -> bool:
            if P.window_class(h) == "#32768":
                return True
            l, t, r, b = P.window_rect(h)
            return r - l >= 110 and b - t >= 80 and not self.per.is_tooltip(h)     # (smaller: a smart tag, a spin button)

        return (fg, *sorted(h for h in self.per._companions(fg) if menu_like(h)))

    def _guarded(self, c: Command) -> str:
        """Two slips a model makes when it writes several steps in one reply, caught here so they cost one
        fresh look and not a wrong action:
        - a click right after `open`/`switch`, aimed at a window it has not been shown yet;
        - keystrokes right after a click that opened a menu, a dialog or another window. The text was
          meant for the old screen (seen for real: click "New", type the name, Enter, without picking
          "Folder" from the menu that had opened)."""
        if c.op in (*CLICKS, "drag") and self._prev_op in ("open", "switch"):
            self._note = "The window you opened is listed now. Nothing after the open was run."
            return "relook"
        if c.op in ("type", "key", "keys") and self._shape_at_click is not None:
            before, self._shape_at_click = self._shape_at_click, None
            end = self._click_t + 0.22             # a menu needs a moment to appear
            while time.monotonic() < end:
                time.sleep(0.02)
            now = self._shape()
            if now[0] != before[0] or set(now[1:]) - set(before[1:]):
                self._note = "Your click opened a menu or a window. It is listed now; the commands after the click were not run."
                return "relook"
        if c.op not in ("type", "key", "keys", "wait"):
            self._shape_at_click = None
        if c.op in CLICKS:
            shape = self._shape()
            res = self._execute_inner(c)
            if res == "ok":
                self._shape_at_click, self._click_t = shape, time.monotonic()
            return res
        return self._execute_inner(c)

    def _execute_inner(self, c: Command) -> str:
        """Returns ok | done | look | stale | fail | stopped."""
        alive = self._alive()
        if alive in ("stopped", "preempted"):
            return alive
        if alive == "resumed":
            self._note = "The user took over for a moment; the screen may have changed."
            return "stale"
        snap = self.snap
        if self._guide_only:
            if c.op in CLICKS:
                c = Command("point", name=c.name, target=c.target)
            elif c.op in ("tap", "dtap", "rtap"):
                pos = self._to_screen(*c.xy)
                if pos is None:
                    return "stale"
                x, y = pos
                self.emit({"type": "annotate", "rect": [x-22, y-18, x+22, y+18], "text": "这里"})
                self._acted()
                return "ok"
            elif c.op not in {"point", "say", "see", "look", "done", "clear"}:
                self.emit({"type": "say", "text": "没定位到目标，已保持画面不动。"})
                return "stopped"
        if self._draft_only:
            # An explicit draft-only constraint outranks a proposed confirmation.
            blocked = ((c.op == "confirm" and _SEND.search(c.text)) or
                       (c.op == "key" and c.text in ("enter", "ctrl+enter", "alt+s")))
            if c.op in (*CLICKS, "drag") and snap:
                el = snap.resolve(c.name,c.target)
                blocked = bool(_SEND.search(el.name if el else c.name))
            if c.op in ("tap","rtap","dtap","swipe"):
                pos = self._to_screen(*c.xy[:2])
                targets = [e for e in snap.elements if pos and e.kind != "text"
                           and e.rect[0] <= pos[0] < e.rect[2] and e.rect[1] <= pos[1] < e.rect[3]] if snap else []
                blocked = not targets or any(_SEND.search(e.name) for e in targets)
            if blocked:
                self.emit({"type":"say","text":"已按要求停在发送前。"})
                return "stopped"
        named = ""
        if c.op in (*CLICKS, "drag") and snap:
            e0 = snap.resolve(c.name, c.target)
            named = e0.name if e0 else ""
        at = None
        if c.op == "keys" and c.name and snap:
            about = next((el for el in snap.elements if re.match(c.name, el.name)), None)
            at = [about.rect[0] + 60, about.rect[3] - 10] if about else self._window_top()
        elif c.op == "key" and re.fullmatch(r"alt\+f4|alt\+tab|win\+(?:up|down|left|right|d)|f11", c.text):
            at = self._window_top()                # keys that act on the window: the words go onto the window
        elif c.op in ("type", "key", "keys", "scroll"):
            at = self._where()                     # the words about a keystroke go where the keystroke goes
        elif c.op in (*CLICKS, "drag") and snap:
            e0 = snap.resolve(c.name, c.target)
            at = list(e0.center) if e0 else None
        if at:
            self._last_at = at
        self.emit({"type": "action", "text": str(c), "label": describe(c, named), "progress": self._progress, "at": at})
        op = c.op
        if op == "done":
            return "done"
        if op == "look":
            return "look"
        if op in ("set", "preset", "record"):
            return self._self_command(c, literal=not self._from_model)
        if op == "saveas":
            return self._save_as(c.text)
        if op == "say":
            self._acted()
            self.emit({"type": "say", "text": c.text, **self._subject(c.text)})
            self._told = [(t, s) for t, s in self._told if time.monotonic() - t < 300][-4:] + [(time.monotonic(), c.text)]
            return "ok"
        if op == "wait":
            return "ok" if self._sleep(c.amount / 1000) else "stopped"
        if op == "confirm":
            if self._ask(c.text, self._confirm_rect):
                self._approved = True
                return "ok"
            self.emit({"type": "say", "text": "已取消"})
            return "stopped"
        if op == "clear":
            self.emit({"type": "clear_annotations"})
            return "ok"
        if op == "keys":
            if not self._dirty and snap:
                self._front(snap.hwnd)
            if not self.input.presses(c.text.split()):
                return "fail"
            self._acted()
            self._dirty = True
            return "ok"
        if op == "blank":
            # A freshly started Office program shows its start screen; Esc there gives an empty document.
            # The window title tells where it is ("Excel" on the start screen, "Book1 - Excel" with a
            # document), so nothing of the start screen has to be read.
            end = time.monotonic() + 14.0
            steady, last, presses = 0.0, "", 0
            while time.monotonic() < end:
                if self._stop_evt.is_set():
                    return "stopped"
                title = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", P.window_title(user32.GetForegroundWindow() or 0))
                if re.search(r".+ - (?:Excel|Word|PowerPoint)\s*$", title):
                    time.sleep(0.7)                # let the new document settle before anything is typed
                    self._acted()
                    self._dirty = True
                    return "ok"
                steady = steady + 0.25 if title == last and title else 0.0
                last = title
                if steady >= 1.0 and re.fullmatch(r"\s*(?:Excel|Word|PowerPoint)\s*", title):
                    # the start screen has stood still for a second: now it takes the key. Esc gives the blank
                    # document; where that does nothing, Enter opens the tile that has the focus, the blank one
                    presses += 1
                    self.input.combo("esc" if presses % 2 else "enter")
                    steady = 0.0
                time.sleep(0.25)
            self._note = "The program's start screen is still showing; pick the blank document yourself."
            return "stale"
        if op in ("await", "expect"):
            # wait for (await) or check (expect) an element whose name matches, in whatever is in front now
            pat = re.compile(c.text, re.I)
            end = time.monotonic() + (c.amount or 2000) / 1000
            while True:
                fresh = self.per.snapshot(with_text=True)
                if any(pat.search(e.name) for e in fresh.elements if not e.zone):
                    self.snap = fresh
                    return "ok"
                if time.monotonic() >= end or self._stop_evt.is_set():
                    break
                if self._hold.is_set():            # "wait" said while a window is coming up: stand still here
                    t_hold = time.monotonic()
                    alive = self._alive()
                    if alive in ("stopped", "preempted"):
                        return alive
                    end += time.monotonic() - t_hold
                time.sleep(0.08)
            self.snap = fresh
            self._note = "The shortcut the app tried did not produce the expected result; do the task step by step."
            return "stale"
        if op == "await_edit":
            end = time.monotonic() + (c.amount or 1500) / 1000
            while time.monotonic() < end and not self._stop_evt.is_set():
                if self.per.focused_type() in (50004, 50030):
                    time.sleep(0.03)
                    return "ok"
                time.sleep(0.03)
            self._note = "No text box took the keyboard; do the task step by step."
            return "stale"
        if op == "see":
            self._want_see = True       # the next listing includes all text on the screen
            return "look"
        if op == "point":
            e = snap.resolve(c.name, c.target) if snap else None
            if e is None or not self.per.still_there(e):
                self._note = f'There is no element "{c.name or c.target}" to point at.'
                return "stale"
            self.emit({"type": "annotate", "rect": list(e.rect), "text": c.text or e.name})
            self._acted()
            return "ok"
        if op in ("tap", "dtap", "rtap", "swipe"):
            pts = [self._to_screen(c.xy[i], c.xy[i + 1]) for i in range(0, len(c.xy), 2)]
            if not self._view or any(p is None for p in pts):
                self._note = "Those coordinates are outside the picture, or no picture was given. Use `see` first."
                return "stale"
            # several taps planned from one picture may run in a row, as long as the same window
            # is still in front; anything that opens another window ends the batch
            cur = user32.GetForegroundWindow()
            if cur and cur != snap.hwnd and P.window_pid(cur) != self.per.self_pid:
                self._note = "A different window is in front now; look again before tapping."
                return "stale"
            if not self._dirty:
                self._front(snap.hwnd)
            x, y = pts[0]
            # A pixel click must not bypass review just because it didn't use an element ID.
            risk = next((e.name for e in snap.elements if e.kind != "text" and RISKY.search(e.name)
                         and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]), self._risk)
            if risk and not self._approved:
                if not self._ask(f"在这里执行「{risk}」", (x-22, y-18, x+22, y+18)):
                    self.emit({"type": "say", "text": "已取消"})
                    return "stopped"
            self._approved = False
            if not self._glide_to(x, y):
                return "preempted" if self._preempt else "stopped"
            checked = self._click_ready(snap)
            if checked != "ok":
                return checked
            own = self.cfg.pointer != "system"
            if op == "swipe":
                self.emit({"type": "cursor", "x": pts[1][0], "y": pts[1][1], "ms": 200})
                self.input.drag(x, y, *pts[1], restore=own)
            else:
                self.input.click(x, y, button="right" if op == "rtap" else "left",
                                 count=2 if op == "dtap" else 1, restore=own, settle=True)
            self.emit({"type": "click", "x": x, "y": y})
            self._baseline()
            self._acted()
            self._dirty = True
            return "ok" if self._sleep(self.pause) else "stopped"

        if op in (*CLICKS, "drag"):
            e = snap.resolve(c.name, c.target) if snap else None
            label = c.name or f"#{c.target}"
            if e is None:
                self._note = f'There is no element "{label}" in the current listing.'
                return "stale"
            cur = user32.GetForegroundWindow()
            if self._dirty and cur and cur != snap.hwnd and P.window_pid(cur) != P.window_pid(snap.hwnd):
                self._note = "A different window is in front now."
                return "stale"
            if not self.per.still_there(e):
                self._note = f'"{label}" is no longer on screen.'
                return "stale"
            if RISKY.search(e.name) and not self._approved:
                if not self._ask(f"{e.name}", e.rect):
                    self.emit({"type": "say", "text": "已取消"})
                    return "stopped"
            self._approved = False
            if not self._dirty:
                self._front(snap.hwnd)
            x, y = e.center
            # the second and later clicks of a run in one window (a row of calculator keys, say) need
            # neither a long glide nor a long pause
            run = self._prev_op in CLICKS and op != "drag"
            if not self._glide_to(x, y, self.glide_next if run else self.glide):
                return "preempted" if self._preempt else "stopped"
            checked = self._click_ready(snap, e)
            if checked != "ok":
                return checked
            own = self.cfg.pointer != "system"
            if op == "drag":
                e2 = snap.resolve(c.name2, c.target2)
                if e2 is None or not self.per.still_there(e2):
                    self._note = f'"{c.name2 or c.target2}" is not on screen.'
                    return "stale"
                self.emit({"type": "cursor", "x": e2.center[0], "y": e2.center[1], "ms": 180})
                self.input.drag(x, y, *e2.center, restore=own)
            else:
                self.input.click(x, y, button="right" if op == "rclick" else "left",
                                 count=2 if op == "dclick" else 1, restore=own,
                                 hold=0x11 if op == "cclick" else 0x10 if op == "sclick" else 0)
            self.emit({"type": "click", "x": x, "y": y})
            self._baseline()
            self._acted()
            self._dirty = True
            return "ok" if self._sleep(self.pause_next if run else self.pause) else "stopped"

        if op == "type":
            if not self._dirty and snap:
                self._front(snap.hwnd)
            if P.window_pid(user32.GetForegroundWindow() or 0) == self.per.self_pid:
                self._note = "No application window has keyboard focus."
                return "fail"
            text = c.text
            if self._renaming and re.search(r"\.\w{1,5}$", text):
                # Renaming a file whose name is shown without its extension: Windows keeps the extension
                # itself, so one typed here would end up doubled (seen for real: 照片.jpg.jpg).
                shown = self.per.focused_value()
                if shown and not re.search(r"\.\w{1,5}$", shown):
                    text = re.sub(r"\.\w{1,5}$", "", text)
            self.input.text(text, stop=lambda: self._stop_evt.is_set() or self._preempt)
            self._typed, self._typed_in = text, user32.GetForegroundWindow() or 0
            self._acted()
            self._dirty = True
            if self._preempt:
                return "preempted"
            return "ok" if self._sleep(self.pause) else "stopped"

        if op == "key":
            if parse_combo(c.text) is None:
                self._note = f"Unknown key '{c.text}'."
                return "stale"
            if not self._dirty and snap:
                self._front(snap.hwnd)
            fg = user32.GetForegroundWindow() or 0
            if not self._approved:
                risk = "永久删除" if c.text == "shift+delete" else ""
                if c.text in ("enter", "ctrl+enter", "alt+s", "delete") and self._risk:
                    risk = risk or self._risk
                if risk:
                    if not self._ask(f"按 {c.text} 执行「{risk}」"):
                        return "stopped"
                    self._approved = True
            if (c.text in ("enter", "ctrl+enter", "alt+s") and fg and self._typed and self._typed_in == fg
                    and P.process_name(P.window_pid(fg)).lower() in CHAT_APPS and not self._approved
                    and not is_search_box(self.per.focused_name())):
                # Enter in a chat or mail program sends what was typed, to a person. Looking someone up
                # in its search box is the one Enter that does not.
                if not self._ask(f"发送「{self._typed[:24]}」"):
                    self.emit({"type": "say", "text": "没有发送，草稿还在输入框里"})
                    return "stopped"
                self._approved = False
            self._approved = False
            if self._stop_evt.is_set() or self._preempt:
                return "preempted" if self._preempt else "stopped"
            if fg and user32.GetForegroundWindow() != fg:
                self._note = "The target changed before the key could be pressed. Look again."
                return "stale"
            if (c.text == "enter" and fg and self._prev_op == "type"
                    and P.process_name(P.window_pid(fg)).lower().removesuffix(".exe") in BROWSERS
                    and (is_search_box(self.per.focused_name()) or re.match(r"^(?:https?://|www\.)", self._typed, re.I))):
                self._nav = (fg, P.window_title(fg))
            self.input.combo(c.text)
            self._acted()
            self._dirty = True
            if c.text == "f2":
                self._renaming = P.window_class(fg) in ("CabinetWClass", "Progman", "WorkerW")
            elif c.text not in ("ctrl+a", "home", "end"):
                self._renaming = False
            return "ok" if self._sleep(max(self.pause, 0.05)) else "stopped"

        if op == "scroll":
            hwnd = user32.GetForegroundWindow() or (snap.hwnd if snap else 0)
            if P.window_pid(hwnd) == self.per.self_pid and snap:
                hwnd = snap.hwnd
                self._front(hwnd)
            n = c.amount if c.direction in ("up", "left") else -c.amount
            self.input.wheel(n, at=self.per.scroll_point(hwnd), restore=self.cfg.pointer != "system")
            self._baseline()
            self._acted()
            self._dirty = True
            return "ok" if self._sleep(self.pause) else "stopped"

        if op in ("minimize", "maximize"):
            hwnd = snap.hwnd if snap else 0
            if hwnd:
                user32.ShowWindow(hwnd, 6 if op == "minimize" else 3)
                self._acted()
                self._dirty = True
            return "ok"

        if op == "switch":
            w = self.launcher.find_window(c.text, self._windows())
            if not w:
                self._note = f'No open window matches "{c.text}".'
                return "stale"
            ok = self.input.focus_window(w.hwnd)
            self._acted()
            self._dirty = True
            self._settle(0.6)
            return "ok" if ok else "fail"

        if op == "open":
            return self._open(c.text)
        return "ok"

    def _open(self, name: str) -> str:
        L = self.launcher
        name = L.site(name) or name            # "B站" is an address, and goes into the browser in front
        wins = self._windows()
        if L.is_uri(name):
            # a page of Settings by its address: goes straight there, and when Settings is already
            # open it reuses that window, so "a new window appeared" is not the test
            before = {w.hwnd for w in wins}
            if not L.launch(name):
                self._note = f'"{name}" could not be opened.'
                return "fail"
            self._acted()
            self._dirty = True
            end = time.monotonic() + 6.0
            while time.monotonic() < end and not self._stop_evt.is_set():
                cur = user32.GetForegroundWindow() or 0
                if cur and P.window_pid(cur) != self.per.self_pid and (
                        cur not in before or P.window_title(cur) in ("设置", "Settings")):
                    break
                time.sleep(0.06)
            self._sleep(0.35)                       # the page inside the window is swapped a moment later
            self._settle(1.5)
            return "ok"
        if L.is_url(name):
            browser = next((w for w in wins if w.process.lower().removesuffix(".exe") in BROWSERS), None)
            if browser:
                self.input.focus_window(browser.hwnd)
                time.sleep(0.12)
                if user32.GetForegroundWindow() == browser.hwnd:
                    self.input.combo("ctrl+t")
                    time.sleep(0.25)
                    self._nav = (browser.hwnd, P.window_title(browser.hwnd))
                    self.input.text(name)
                    time.sleep(0.05)
                    self.input.combo("enter")
                    self._acted()
                    self._dirty = True
                    self._settle(1.5)
                    return "ok"
        else:
            w = L.find_window(name, wins)
            if w:
                ok = self.input.focus_window(w.hwnd)
                self._acted()
                self._dirty = True
                self._settle(0.6)
                return "ok" if ok else "fail"
        before = {w.hwnd for w in wins}
        front = user32.GetForegroundWindow()
        if not L.launch(name):
            L.load(force=True)                     # installed since the list was read?
            if not L.launch(name):
                self._note = f'There is no app, window, folder or site called "{name}" on this PC.'
                return "fail"
        self._acted()
        self._dirty = True
        end = time.monotonic() + 7.0
        while time.monotonic() < end:
            if self._stop_evt.is_set():
                return "stopped"
            new = [w for w in self._windows() if w.hwnd not in before]
            cur = user32.GetForegroundWindow()
            if new:
                if cur != new[0].hwnd and not any(cur == w.hwnd for w in new):
                    self.input.focus_window(new[0].hwnd)
                self._settle(1.2)
                return "ok"
            if cur and cur != front and P.window_pid(cur) != self.per.self_pid and P.window_title(cur):
                self._settle(1.0)
                return "ok"
            time.sleep(0.08)
        self._note = f'"{name}" did not open a window.'
        return "fail"

    # ------------------------------------------------------------------ one task
    def _run_task(self, text: str, prior: str = "", preset: list | None = None, undo: dict | None = None) -> None:
        self._t0 = time.perf_counter()
        self._nav = None
        self._journal = []
        self._typed, self._typed_in = "", 0
        self._task_started = time.monotonic()
        self._first_action_ms = None
        self._dirty = False
        self._approved = False
        self._note = ""
        self._fg_mark = 0
        self._baseline()
        self._set_state("working")
        self._hard = self.cfg.think == "on"
        self._from_model = False
        self._used_cloud = self.cloud
        self._guide_only = guide_only(text) and undo is None
        self._draft_only = bool(_DRAFT_ONLY.search(text)) and undo is None
        hazard = RISKY.search(text)
        self._risk = hazard.group(0) if hazard else ""
        self._want_see = (self.cloud and self.vision_mode != "off"
                          and (self._guide_only or visual_action(text)))
        self._reading = bool(re.search(r"什么|哪|谁|几|多少|怎么样|是否|是不是|有没有|吗|呢|[?？]|告诉我|读一下|念一下|看看|看一下|查一下|"
                                       r"\b(?:what|which|who|when|where|how|tell me|read)\b", text, re.I))
        self._taskbar_task = bool(re.search(r"任务栏|开始菜单|开始按钮|点击开始|托盘|通知|音量|时钟|几点|时间|日期|几号|星期|taskbar|start menu|tray|clock|what time", text, re.I))
        self.emit({"type": "task", "text": text})
        for k in self._clock:
            self._clock[k] = 0.0
        # Only exact, self-contained shortcuts bypass the accessibility scan.
        quick = (undo is None and not prior and preset is None
                 and any(p.match(text) and all(c.op in {"key", "maximize", "minimize"} for c in cmds)
                         for p, cmds in SIMPLE))
        self.snap = self.per.foreground() if quick else self._snapshot()
        self._pre = (self._blob(self.snap), self._items(self.snap), self.snap.process.lower() if self.snap else "")
        self._settled = False
        steps = 0
        path = "fast"
        outcome = "done"

        note_undo = ""
        if undo is not None:
            if not undo:
                cmds, done, rest = [Command("say", text="没有可以回退的了")], [text], ""
            elif not undo["journal"]:
                cmds, done, rest = [Command("say", text="上一步还没动手就停了，没有要回退的")], [text], ""
            else:
                t_pre = time.perf_counter()
                target = undo.get("hwnd") or 0
                mine = bool(target) and P.window_pid(target) == self.per.self_pid
                if target and user32.IsWindow(target) and not mine:
                    self._front(target)            # back to where that task was done
                    self.input.focus_document(target)
                    time.sleep(0.25)
                    self.snap = self._snapshot()
                self.emit({"type": "log", "text": f"rollback: window {'ours' if mine else P.process_name(P.window_pid(target)) if target else 'none'}, "
                                                    f"ready in {time.perf_counter() - t_pre:.1f}s, {len(self.snap.elements) if self.snap else 0} elements"})
                n = undo_count(undo["journal"])
                what = undo["text"][:18] + ("…" if len(undo["text"]) > 18 else "")
                if n:
                    # every change it made is one Undo: no model needed
                    self.emit({"type": "log", "text": f"rollback of: {what} ({n} undo)"})
                    cmds, done, rest = [Command("key", text="ctrl+z") for _ in range(n)] + [Command("say", text="已回退上一步")], [text], ""
                elif self._undo_until_gone(undo):
                    cmds, done, rest = [Command("say", text="已回退上一步")], [text], ""
                else:
                    cmds, done, rest = [], [], text
                    prior = undo["text"]
                    about = undo_count(undo["journal"], guess=True) or 1
                    note_undo = (f"The user wants that request taken back. For it these commands were run: {journal_text(undo['journal'])}. "
                                 f"That was about {about} change(s): start with {about} × `key ctrl+z` in one reply. "
                                 "Undo exactly that and nothing else: `key ctrl+z` once for each change it made, then `look` and check "
                                 "that what it added is gone and the rest is as before; press `key ctrl+z` again if some of it is still "
                                 "there, `key ctrl+y` if you went too far. Then say 已回退上一步 with the `say` command, and `done`.")
                    self._last_cloud = True        # counting undo steps by looking is work for the stronger model
        elif self._guide_only:
            e = guide_target(text, self.snap.elements)
            if e is not None:
                cmds, done, rest = [Command("point", name=e.name, target=e.id)], [text], ""
            else:
                cmds, done, rest = [], [], text
        elif preset is not None:
            cmds, done, rest = preset, [text], ""
        elif prior:
            # a correction or an "and also" about the request that just finished
            fix = fix_name(prior, text, self.fast.front(), self._find_item)
            cmds, done, rest = (fix, [text], "") if fix else ([], [], text)
        else:
            cmds, done, rest = self.fast.plan(text)
        self._prev_op = ""
        self._shape_at_click = None
        said: list[str] = []
        held = True
        typed_total = sum(1 for c in cmds if c.op == "type")
        typed = 0
        for c in cmds:
            if c.op == "type":
                typed += 1
            # a list of the same step ("eight folders"): say how far along it is
            self._progress = f"{typed}/{typed_total}" if typed_total >= 3 and typed else ""
            if c.op == "confirm":
                nxt = next((x for x in cmds[cmds.index(c) + 1:] if x.op in CLICKS), None)
                el = self.snap.resolve(nxt.name, nxt.target) if (nxt and self.snap) else None
                self._confirm_rect = el.rect if el else None
            outcome = self._execute(c)
            self._confirm_rect = None
            if outcome == "relook":                # needs the new screen: take it and try once more
                self._settle()
                self.snap = self._snapshot()
                self._prev_op = ""
                outcome = self._execute(c)
            if outcome != "ok":
                held = False
                break
            if c.op == "say":
                said.append(c.text)
        self._progress = ""
        if self._stop_evt.is_set() or outcome == "stopped":
            outcome = "stopped"
        elif cmds and not held:
            path = "model"                         # the shortcut did not hold; the model takes the whole request
            if quick and not self._dirty:
                self.snap = self._snapshot()
            outcome = self._model_loop(text)
            steps = self._steps
        elif rest:
            path = "mixed" if cmds else "model"    # the model gets only what the shortcuts left over
            outcome = self._model_loop(text, done=done, rest=rest, said=said, prior=prior, extra_note=note_undo)
            steps = self._steps
        else:
            outcome = "done"
            if self._nav is not None:
                self._settle(1.0)                  # the page it was sent to has to arrive first
        total = (time.perf_counter() - self._t0) * 1000
        self._from_model = False
        brain = "cloud" if self._used_cloud else "local"
        self._last_cloud = self._used_cloud
        fg_end = user32.GetForegroundWindow() or 0
        self._last_front = P.process_name(P.window_pid(fg_end)).lower() if fg_end else ""
        if self._used_cloud and self._last_front:
            self._cloud_at[self._last_front] = time.monotonic()
        if self.cfg.brain == "auto":
            self._use("local")                     # the next task starts in the fast gear again
        self.emit({"type": "task_done", "path": path, "outcome": outcome, "steps": steps, "brain": brain,
                   "ms": round(total), "first_action_ms": round(self._first_action_ms or total),
                   **{f"ms_{k}": round(v * 1000) for k, v in self._clock.items()}})

    def _snapshot(self) -> P.Snapshot:
        t0 = time.perf_counter()
        snap = self.per.snapshot()
        self._clock["snap"] += time.perf_counter() - t0
        return snap

    def _model_loop(self, text: str, done: list[str] | None = None, rest: str = "",
                    said: list[str] | None = None, prior: str = "", extra_note: str = "") -> str:
        self._steps = 0
        if self._dirty:
            if not self._settled:
                self._settle()
            self.snap = self._snapshot()
        note = ""
        if done:
            # the app carried out the first part itself; the model is asked only for the remainder
            note = ("The app has already carried out this part of the task: " + "; ".join(done) + "."
                    + (" It reported: " + "; ".join(said) + "." if said else "")
                    + f" Do only what remains: {rest}")
        if prior:
            note = (f'The request before this one was "{prior}" and it has been carried out. '
                    "What the user says now refers to it: fix or extend what was done.")
        if extra_note:
            note = (note + " " if note else "") + extra_note
        self._preempt = False
        with self._lock:                   # anything said while the shortcuts were running
            extra0, self._additions = self._additions, []
        self._budget = self.cfg.max_steps
        self._pick_brain(rest or text)
        fg_now = user32.GetForegroundWindow() or 0
        here = P.process_name(P.window_pid(fg_now)).lower() if fg_now else ""
        warm = time.monotonic() - self._cloud_at.get(here, -1e9) < 300
        if self._can_shift() and ((prior and self._last_cloud) or warm):
            self._shift("follow")                  # the cloud model has been working in this program: same hands
        if self.cfg.brain == "cloud" and self.long_brain is not None and (
                len(split_clauses(rest or text)) >= 3 or len(rest or text) >= 40 or self._risk or prior
                or re.search(r"两列|三列|表头|第[一二三四五六七八九十0-9]+行|跨应用|只保存草稿", rest or text)):
            self.brain = self.long_brain
        if self._guide_only:
            note += " Guide only. Use point, or tap once to indicate the spot on the attached image. No actions."
            self._budget = min(2, self._budget)
        self._from_model = True
        recent: list[str] = []
        messages = [self._user_msg(text, self.snap, extra0, note=note)]
        last_batch = None
        repeats = 0
        blanks = 0
        strikes = 0                        # steps that went wrong so far
        unread = False                     # an answer of the local model has been sent back once for a misread number
        trouble = False                    # the last step went wrong: think before the next one
        handed = "Another, smaller model wrote the replies above and did not get the task done. Look at what is on the screen now and finish the task yourself."
        primary = self.brain
        while self._steps < self._budget:
            self._steps += 1
            self._approved = False
            lines: list[str] = []
            outcome = None
            self._note = ""
            self._prev_op = ""
            self._shape_at_click = None
            if self._stop_evt.is_set():
                return "stopped"
            pictured = bool(messages[-1].get("images"))
            if self.cfg.brain == "cloud":
                self.brain = self.picture_brain if pictured and self.picture_brain else primary
            self.emit({"type": "thinking", "cloud": self.cloud, "step": self._steps,
                       "long_model": int(self.brain is self.long_brain),
                       "picture_model": int(self.brain is self.picture_brain), "picture": int(pictured)})
            think = self._hard or (trouble and self.cfg.think != "off")
            gen = (self.brain.live(messages, think=think,
                                   cancelled=lambda: self._stop_evt.is_set() or self._preempt)
                   if self.cloud else self.brain.stream(messages, think=think))
            waited = time.perf_counter()
            dropped: list[str] = []
            self._waiting_since = time.monotonic()
            self._waiting_model = True
            try:
                for line in whole_commands(gen):
                    self._waiting_model = False
                    self._clock["model"] += time.perf_counter() - waited
                    c = parse(line)
                    if c is None and line.strip():
                        dropped.append(line.strip()[:50])
                    if c is not None:
                        if c.op == "say" and (_GIVE_UP.search(c.text) or re.search(r"[?？]\s*$|请问|哪一个|哪个", c.text)) and self._can_shift():
                            outcome = "shift"      # the local model is about to say it cannot: let the other one try first
                            break
                        if c.op == "say" and not self.cloud and not unread and not self._grounded(c.text, text):
                            # it quotes a figure that is not on the screen as written (seen: 3.12.10 read out as 3.12.1)
                            unread = True
                            if self._can_shift():
                                outcome = "shift"
                            else:
                                outcome = "stale"
                                self._note = "A number in your answer is not on the screen as you wrote it. Copy numbers exactly, digit by digit."
                            break
                        lines.append(str(c))
                        res = self._execute(c)
                        if res != "ok":
                            outcome = res
                            break
                    waited = time.perf_counter()
                    if outcome is None:            # back to waiting for the model's next line
                        self._waiting_since = time.monotonic()
                        self._waiting_model = True
                else:
                    self._clock["model"] += time.perf_counter() - waited
            except Exception as e:  # noqa: BLE001
                if self._stop_evt.is_set():
                    return "stopped"
                if self.cloud and self.cfg.brain == "auto" and not self._preempt:
                    # the relay is down or slow: carry on with the model on this PC
                    self.emit({"type": "log", "text": f"cloud model error, back to local: {e}"})
                    self._use("local")
                    self.emit({"type": "gear", "to": "local", "why": "cloud_down"})
                    self._hard = True
                    continue
                if not self._preempt:              # a correction closes the stream on purpose
                    self.emit({"type": "error", "text": f"model error: {e}"})
                    return "fail"
                outcome = "preempted"
            finally:
                self._waiting_model = False
                gen.close()
            self.emit({"type": "log", "text": f"step {self._steps}: {self.brain.last_stats} -> {lines} [{outcome}]"
                       + (f" (not commands, left out: {dropped[:4]})" if dropped else "")})
            if self._stop_evt.is_set() or outcome == "stopped":
                return "stopped"
            if outcome == "done":
                with self._lock:
                    more = bool(self._additions)
                if not more:
                    return "done"
                outcome = "look"                   # something was said meanwhile: not finished after all
            if outcome == "preempted" or self._preempt:
                self._preempt = False
                self._note = "You were interrupted; the rest of your last reply was not run."
                lines = lines or ["look"]
            if outcome == "shift":
                self._shift("gave_up")
                self._note = handed
                lines = lines or ["look"]
            if lines and not outcome and not self._additions and all(line.startswith(("say ", "point ")) for line in lines):
                return "done"  # a complete answer without a trailing done doesn't need another round-trip
            if not lines:
                # a cloud relay now and then answers with nothing, or with text that is no command
                # at all; the same request usually works the second time
                blanks += 1
                if self.cloud and blanks <= 1 and not self._stop_evt.is_set():
                    continue
                if self._can_shift():
                    self._shift("blank")
                    continue
                self.emit({"type": "say", "text": "没听明白，换个说法试试"})
                return "fail"
            batch = "\n".join(lines)
            # the same reply again, or two replies taking turns (open, close, open, close): going in circles
            # (paging through something says the same thing many times and is no circle)
            paging = batch.startswith(("scroll", "key pagedown", "key pageup", "key down", "key tab", "key ctrl+z", "key ctrl+y"))
            circling = not paging and (batch == last_batch or recent.count(batch) >= 2)
            repeats = repeats + 1 if circling else 0
            recent = (recent + [batch])[-12:]
            last_batch = batch
            trouble = outcome in ("stale", "fail") or repeats > 0
            strikes += 1 if trouble else 0
            if self._can_shift() and (strikes >= 2 or repeats >= 2 or self._steps >= 8):
                # twice wrong, going in circles, or eight steps in: out of the local model's depth
                self._shift("stuck" if strikes >= 2 or repeats >= 2 else "long")
                self._note = (self._note + " " if self._note else "") + handed
                repeats, strikes, last_batch, trouble, recent = 0, 0, None, False, []
            if repeats >= 2 or (self.cloud and repeats and batch in ("see", "look") and not self._additions):
                self.emit({"type": "say", "text": "卡住了，先停在这里"})
                return "fail"
            if self._dirty and not self._settled:
                self._settle()
            self.snap = self._snapshot()
            self._dirty = False
            if self._can_shift() and self._thin() and self.cfg.vision == "off":
                self._shift("eyes")                # it has walked into a window that lists nothing to press
                self._note = (self._note + " " if self._note else "") + handed
            with self._lock:
                extra, self._additions = self._additions, []
            messages.append({"role": "assistant", "content": batch})
            messages.append(self._user_msg(None, self.snap, extra, self._note))
            self._trim(messages)
        self.emit({"type": "say", "text": "步骤太多，先停在这里"})
        return "fail"
