"""The conversation and the planner loop: what was heard becomes work, the model plans it, the executor does it.

Runs on its own thread, which also owns the executor and all UI Automation objects. Talks to the rest
of the app only through `submit()/preview()/stop()/resume()/answer()` and the `emit` callback; those come
from other threads at any moment, and none of them waits for a model, the screen or a running command.
What a sentence means is decided in routing.py. Whatever touches the screen is in executor.py.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from math import inf
from typing import Callable

from . import perception as P
from . import ahead, limits, pointing, programs, second, selfset
from .rollback import JUST_UNDO, changed, describe as journal_text, lost, may_take_back, names_another, only_undid, saved, undo_count, written
from .actions import Input, Launcher, parse_combo
from .ahead import Ahead
from .answers import Answers, guide_target, question_kind, visual_action
from .brain import MIXED, failed, system_prompt, unproved
from .codex import CodexBrain, CodexError, CodexRuntime, model_name
from .commands import CLICKS, Command, malformed, parse, whole_commands
from .config import CAREFUL, DATA, Config
from .dialogue import RESUME, dictation, ending, is_order, mixed, people_talk, repair, slip
from .effects import drawn
from .executor import OK, UNNAMED, Control, Executor, Outcome, shut, thin, unnamed
from .fastpath import SIMPLE, FastPath, first_clause
from .logbook import Typed, clean, named, through
from .routing import ABOUT_IT, AFTERWARDS, AS_SAID, UNPLACED, WAITING_S, Ctx, Decision, decide, on_partial, drops, fills, not_to_you, only_looks, only_puts_right, takes_back, to_us, touches
from .skills import Front, fix_name
from .turns import HAND, Turn
from . import system

_TRIM = " \t\r\n,，。.!！?？;；、"
# a question: its answer has to be read off the window
_READING = re.compile(r"什么|哪|谁|几|多少|怎么样|是否|是不是|有没有|吗|呢|[?？]|告诉我|读一下|念一下|看看|看一下|查一下|"
                      r"\b(?:what|which|who|when|where|how|tell me|read)\b", re.I)
_TASKBAR = re.compile(r"任务栏|开始菜单|开始按钮|点击开始|托盘|通知|音量|时钟|几点|时间|日期|几号|星期|taskbar|start menu|tray|clock|what time", re.I)
_STARTS_APP = re.compile(r"打开|启动|运行|切[到换回]|\b(?:open|launch|start|switch)\b", re.I)
# something it said that wants an answer
_ASKS = re.compile(r"[?？]\W*$|(?:吗|呢|什么|哪[个一]?[个份]?|(?:是|要|用|选|想)[^，,。]{1,16}还是[^，,。]{1,12})[。.]?$")
_QUIET = ("backchannel", "not_for_me")
# a request for good words: the model is given more time to think about it
_COMPOSES = re.compile(r"润色|改写|重写|翻译|译[成为]|总结|概括|归纳|摘要|缩写|精简|扩写|续写|[接往]着?[下]?写|语气|通顺|措辞|病句|错别?字|校对|正式|口语|委婉|礼貌|客气|写(?:一|几)?[段封篇份首句]|[写改]得|改(?:短|长|通|好)|"
                       r"(?:这|那|上|下|第.{1,3}|最后|开头|结尾)[一两]?[段句行](?!.{0,8}(?:加粗|居中|标红|下划线|斜体|字号|颜色|字体))|回复(?:他|她|它|一下|这)|"
                       r"\b(?:rewrite|rephrase|reword|polish|proofread|translat|summar|shorten|tone|grammar|draft|paragraph|sentence|formal|wording)", re.I)
_LETTERS = re.compile(r"[\W_]+")                 # (all that is no letter)
_ABOUT_LAST = ("add", "correct", "answer")     # words about a task that may be over by now
HALF_S = 2.0                                   # so long what sounds like half a sentence waits for the rest, after the long pause it was given
_URGENT = ("correct", "grown", "more")         # words that the plan being carried out knows nothing of: it is made anew at once
CUT_S = 0.6                                    # so long the command that is running just then gets to finish, when they have only said more
# Going through something says the same thing many times and is no circle
_PAGING = re.compile(r"scroll|key (?:pagedown|pageup|down|tab|ctrl\+[zy])\b")
_STEPS = re.compile(r"key (?:(?:shift|ctrl)\+)?(?:pagedown|pageup|down|up|left|right|tab)\b")          # one further, for as long as something new comes of it
_TICKS = re.compile(r"\d+:\d\d(?::\d\d)?|\d+(?:\.\d+)? ?%")                # a clock, how far a song is
_CLOCK = re.compile(r"\d+:\d\d(?::\d\d)?")
_WAITS = re.compile(r"(?:(?:look|see|wait \d+)\n?)+")
_NEXT = re.compile(r"click .*(?:下一|后一|next)", re.I)
_PUTS_IN = re.compile(r"^(?:type|folders|saveas|drag)\b|^key ctrl\+(?:shift\+)?v\b", re.M)
# "撤错了", "刚才不该撤": it is the taking back that was wrong
_FURTHER = re.compile(r"再|继续|接着|往前")       # one step more
_UNDID_WRONG = re.compile(r"[撤退回]\w?(?:错|多|过头)|(?:不该|不要(?!了)|不用(?!了)|别|没让你|没叫你)\w{0,2}[撤退回]")


def _mixed_dictation(text: str) -> bool:
    at = dictation(text)
    return at is not None and mixed(text[at:])


@dataclass
class Job:
    """Something to do, or something said about what is being done."""
    text: str
    how: str = ""              # "" a request of its own | add | correct | answer | grown | more | rollback
    prior: str = ""            # grown: the part of the sentence that was taken for all of it
    asked: str = ""            # answer: the question
    of: dict | None = None     # the record of the request that question was about, when it is not the last one
    careful: bool = False      # the model has to read the whole sentence: no shortcuts
    heard: bool = False        # by the microphone, which hears everybody in the room, while the chatter filter is on
    over: str = ""             # what they were asked to say yes or no to, when they said this instead
    after: bool = False        # to be done when the rest is: "然后把草稿删了"
    pointed: list[pointing.Pointed] = field(default_factory=list)      # what the mouse was on at each "this" in it

    def line(self) -> str:
        """For the model, which takes orders from `Task:` and `The user ...:` only."""
        return {"correct": f'The user was asked "{self.over}" and said neither yes nor no but: ' if self.over else "The user interrupted to correct you: ", "answer": "The user answered: ",
                "grown": "The user went on speaking, the whole request is: ", "more": "The user said more while you were at it: "}.get(self.how, "The user added: ") + self.text + {
                "correct": "  (the commands you had not finished were dropped; undo what was wrong if needed and do what they meant)",
                "more": "  (Take it together with what they said before, as one request in several sentences: mostly it says more closely what they want, or changes it, "
                        "and sometimes it is one more thing to do. The commands you had not finished were dropped. What was done stays, unless this makes it wrong: "
                        "then put it right. Do all that is still to be done, of the first part too.)"}.get(self.how, "")


@dataclass
class Asked:
    """A question the person has been asked."""
    text: str
    at: float
    of: dict | None = None     # the record of the request it was asked about, once that task is over
    settled: str = ""          # "" open | "answered" and that may still be changed | "passed" over for something else


def record(text: str, **what) -> dict:
    """What there is to know about a request that is over. Each one leaves such a record, whatever came of it, and all that is
    said about it later, to the person or to the model, is read from there."""
    return {"text": text,              # all of it: with the answers, corrections and additions that belong to it
            "prior": "",               # the requests it refers to
            "outcome": "stopped", "proved": True,      # False: it was done, and nothing on the screen showed that it worked; None: nothing to do
            "asked": "",               # it asked this, and has no answer yet
            "read": False,             # it was to tell what is there, and to change nothing
            "said": "",                # what it told the person last
            "journal": [], "again": 0, "hwnd": 0, "places": [], "pre": ("", 0, ""), "caret": (0, None), "tokens": [],      # for Executor.undo
            "was": {},                 # what stood before in the cells it wrote in
            "sent": False, "talk": None, "undone": None,       # undone: the record it took back
            "spoken": [],              # what was said and what they were asked, see second.py
            "began": time.monotonic(),         # the first part of it, however often it was asked about or gone on with
            "draft_only": False, "guide_only": False, "risk": "", "at": time.monotonic(), **what}


def _whole(rec: dict) -> str:
    return "；".join(t for t in (rec["prior"], rec["text"]) if t)


_OFFICE = {r"excel": "excel", r"\bword\b|word\s*(?=[\u4e00-\u9fff])": "word", r"ppt|powerpoint": "powerpoint"}


def _hands_on(text: str) -> bool:
    """After "先别点", is this leave to do it: "直接帮我点吧"?"""
    return not limits.show_only(text) and any(is_order(c) for c in re.split(r"[，,。；;]", text))


def _undone(rec: dict | None) -> dict | None:
    """The request that was taken back with this one, if it was."""
    return rec["undone"] if rec and rec["outcome"] != "fail" and rec["proved"] is not None else None


_DONE = "it has been carried out"
_LOST = (" What was deleted for good, or run as a command, no Undo gets back: `key ctrl+z` pressed for that takes back something older, which has to stay. "
         "Say that it cannot be brought back, and press nothing for it.")
_THEIRS = (" The user has used mouse or keyboard themselves since that request began. What they changed has to stay, and `key ctrl+z` takes back the newest "
           "change first, whoever made it: press it one at a time, with a `look` after each. When something of theirs went, `key ctrl+y` at once, and put the "
           "rest right by hand.")


_BY_HAND = (" The user has changed something there themselves since, and that has to stay. So press no `key ctrl+z`: go to those cells, write into them what stood "
            "there, and `key delete` where there was nothing. A cell that does not read what you wrote is theirs by now: leave it, and all the rest.")


def _stood(rec: dict) -> tuple[str, bool]:
    """What was in the cells before that request wrote in them, for the model, and whether that is all it changed."""
    was = rec["was"]
    if not was or len({h for h, _, _ in was}) > 1:
        return "", False
    many = len({s for _, s, _ in was}) > 1
    cell = lambda s, n: f"{s}!{n}" if many else n  # noqa: E731
    had, none = [f'{cell(s, n)}="{v}"' for (_, s, n), v in was.items() if v], [cell(s, n) for (_, s, n), v in was.items() if not v]
    text = "; ".join(t for t in ("  ".join(had), f"nothing in {', '.join(none)}" if none else "") if t)
    # (a cell that was written in twice counts twice)
    whole = undo_count(rec["journal"]) == len(was) and not lost(rec["journal"])
    return f" What stood there before{'' if many else f' (sheet {next(iter(was))[1]!r})'}: {text}.", whole


def _ended(rec: dict) -> str:
    """What became of a request, for the model."""
    how = (f'you asked "{rec["asked"]}" about it and have no answer yet' if rec["asked"] else
           "it could not be finished" if rec["outcome"] == "fail" else
           "it was stopped before it was finished" if rec["outcome"] != "done" else
           _DONE if rec["proved"] else "there was nothing that Undo takes back" if rec["proved"] is None else
           "it was done, but nothing on the screen showed that it worked")
    return how if how == _DONE else how + _after(rec)


def _wrote(rec: dict) -> str:
    """The words that request put down, for "再短一点" said about them."""
    words = "\n".join(what for op, what, _ in rec["journal"] if op == "type").strip() if _ended(rec) == _DONE else ""
    return f' (for it this was written: "{words if len(words) <= 1200 else words[:800] + " … " + words[-300:]}")' if len(words) > 12 else ""


def _after(rec: dict) -> str:
    return f", after these commands: {journal_text(rec['journal'])}" if rec["journal"] else ""


@dataclass
class Talk:
    """A task in the planner's hands. It is kept while a question about it is open."""
    task: str
    messages: list[dict]
    seen: P.Snapshot           # what the last message showed
    broken: bool = False       # the connection was lost once already
    note: str = ""             # what the first message began with
    ahead: Ahead | None = None         # the first reply, begun before there was anything to show
    blind: bool = False        # the model has not been shown the screen yet


@dataclass
class Reply:
    """What became of one reply of the planner."""
    ran: list[str] = field(default_factory=list)       # commands that were carried out
    status: str = ""           # what ended it early: an Outcome's status, or malformed, broken, error
    cmd: str = ""              # the command it ended at
    note: str = ""             # what the model is told about that
    remarks: list[str] = field(default_factory=list)   # about commands that were carried out; they go along with the next message
    prose: list[str] = field(default_factory=list)
    read: int = 0              # lines that arrived


class Inbox(queue.Queue):
    """Wake the worker without holding its stop/dispatch lock during the wait."""
    def __init__(self):
        super().__init__()
        self.ready = threading.Event()

    def put(self, item, *args, **kwargs):
        super().put(item, *args, **kwargs)
        self.ready.set()


class Agent(threading.Thread):
    def __init__(self, cfg: Config, emit: Callable[[dict], None], *, runtime=None) -> None:
        super().__init__(daemon=True, name="agent")
        self.cfg = cfg
        self.typed = Typed()               # what went into a box for a secret in this task. Whatever is shown or written down passes here first
        self.emit = lambda ev: emit(through(ev, self.typed.out))
        self.on_names: Callable[[list[str]], None] = lambda names: None      # hears what the screen calls things, see listen.py
        self.inbox = Inbox()
        self.busy = False
        # `emit` is looked up at each call: whoever wraps it later still hears everything
        say = lambda ev: self.emit(ev)  # noqa: E731
        self.control = Control(say, ask=lambda *a: self._consent(*a), speaking_since=self._speaking_since,
                               settings=lambda c: self._self_command(c, literal=not self._from_model))
        self.hand = Turn(HAND)                     # an agent may be using mouse and keyboard through mcp.py
        self.executor = Executor(cfg, say, None, Input(), Launcher(DATA), self.control)
        self.executor.unsaid = self.typed.add
        self._codex = runtime or CodexRuntime(cfg)
        self._refresh_lock = threading.Lock()
        self.brain = CodexBrain(self._codex, system_prompt(cfg.vision != "off", cfg.ignore_chatter))
        self.executor.second = second.SecondLook(self._codex)
        self.executor.unheard = lambda: bool(self._grown or any(not j.after for j in list(self._additions)))
        self.answers = Answers(cfg, self._answer_event, self._codex, act=self._to_do, ignore=self._not_us, words=self._written_there)
        self.fast: FastPath | None = None
        self._talk = threading.RLock()     # one sentence is dealt with at a time; never held while waiting for anything
        self._lock = threading.Lock()      # the inbox and what is said about the running task. Taken last, let go at once

        # what was heard
        self._speaking = False             # the person is talking right now (speech began, no sentence yet)
        self._speech_at = 0.0
        self._speech_gate = threading.Event()      # commands wait: these words may be a stop
        self._onset = False                # speech has just begun
        self._others = 0                   # so many readings in a row of this sentence were not meant for us
        self._acted = False                # "stop" or "wait" was acted on before the sentence was over
        self._early = ""                   # first step already started from a half-spoken sentence
        self._early_seen = ""
        self._previous = ""                # the last sentence taken as a request, or left half finished
        self._heard_at = 0.0               # when the last sentence ended that was more than a nod
        self._ignored: tuple[str, float] | None = None     # the last sentence let pass
        self._away = False                 # it was paused because they turned to somebody else
        self._asked = False                # or because they said "wait"
        self._waited = False               # "wait" was the last thing they said about the open confirmation
        self._too_late = 0.0               # or about a task that was done by then
        self._wrong = False                # "that is wrong" was the last thing they said, and not what
        self._half: tuple[str, list] | None = None     # what sounded like half a sentence and still waits for the rest, and what they pointed at
        self._asked_half = ""              # the one that the listening model was given
        self._asks_rest = False            # and it has asked for what is missing
        self._held_at = 0.0                # when they last said "wait"
        self._held: tuple[Job, threading.Timer] | None = None      # a request held back because more is clearly coming

        # the task
        self._current = ""                 # the request being worked on
        self._prior = ""                   # the one it refers to
        self._trail = pointing.Trail(lambda: getattr(self.executor.input, "their_place", None) or self.executor.input.cursor())        # (not where we are just clicking)
        self._points: list[pointing.Pointed] = []      # what the mouse was on at each "this" of the last sentence
        self._before = self._doubted = self._points     # the same for the last order, and for what was taken for a question or for nothing
        self._additions: list[Job] = []    # said about it, and not yet passed on
        self._added: list[str] = []        # everything that has been said about it
        self._grown: Job | None = None     # its sentence went on while the app's own commands were running
        self._own: list[Command] | None = None     # what the last task ran without a model, if it needed none
        self._doing: list[Command] | None = None   # its own commands for this task, while they are being carried out
        self._fresh = False                        # the program they start was not running before, and is known to come up empty
        self._left = 0                     # commands of the app's own plan not yet done, the failed one included
        self._last: dict | None = None     # the record of the request that finished last, for "不对，…" said right after it
        self._last_task = ""               # the same in words, with what it refers to
        self._last_done_at = 0.0
        self._history: list[dict] = []     # the records of the last few that can be taken back
        self._on: dict | None = None       # the running task goes on with this one, and takes its place
        self._undoing: dict | None = None  # and this one is being taken back
        self._may_undo: dict | None = None # or it may be: the planner was told of it, and decides
        self._undo_note = ""               # why a bare "撤销" did not take back all of it
        self._outcome, self._proved = "", True     # what came of it, as in its record
        self._began = 0.0
        self._told: list[tuple[float, str]] = []    # what it reported to the person lately ("128 × 36 = 4608")
        self._answers_to: dict[float, str] = {}     # and what they said to it, by when it was asked: without that the next request reads as if it were still open
        self._pre: tuple[str, int, str] = ("", 0, "")     # what the window in front listed before the running task
        self._taskbar_task = False
        self._reading = False              # the request is a question: the answer has to be read off the window

        # questions to the person
        self._open: Asked | None = None    # one it said, and the reply has not come yet
        self._lately: Asked | None = None  # the one before, answered or passed over
        self._parked: Talk | None = None   # the task that waits for that reply
        self._eyes: P.Perception | None = None     # (see _written_there)
        self._looking = threading.Lock()
        self._ahead: Ahead | None = None   # what the planner is writing while the app still opens the program
        self._confirming: Asked | None = None
        self._about_it = False             # an answer is being given to what they asked about it
        self._confirm_evt = threading.Event()
        self._confirm_ans = False
        self._no_hurry = threading.Event()     # "wait": the countdown stands still
        self._declined = False             # the person said no to the command that was just refused

        # the planner
        self._steps = 0
        self._heard_only = False
        self._told_us = deque(maxlen=6)     # (when, words): what they said to us, by which a misheard word can be guessed
        self._typed = False                # was the last thing they said typed, and not heard?
        self._from_model = False           # the command being run was written by a model, not matched from the person's words
        self._waiting_model = False        # a model's line is being waited for; no command is running
        self._waiting_since = 0.0
        self._planning = False             # the model has the task: what is said about it goes to the model
        self._streaming = False            # its reply is being written
        self._running = ""                 # the command of that reply being carried out
        self._steering: Job | None = None  # a correction on its way into that reply
        self._undecided: Job | None = None         # the same, until it is known whether that works

    @property
    def state(self) -> str:
        return self.control.state

    @state.setter
    def state(self, s: str) -> None:
        self.control.state = s

    @property
    def models(self) -> tuple[str, ...]:
        return self._codex.models

    @property
    def fast_supported(self) -> bool | None:
        return self._codex.supports_fast(self.cfg.codex_model)

    @property
    def model_label(self) -> str:
        return self.cfg.describe_model(self.fast_supported)

    def select_model(self, model: str) -> bool:
        """Only a menu click or a literal user request can select a model."""
        if model not in self.models:
            self.emit({"type": "error", "text": "模型不在 Codex 列表中，请在托盘刷新。"})
            return False
        return self._select_codex("codex_model", model)

    def select_fast(self, enabled: bool) -> bool:
        if not isinstance(enabled, bool):
            return False
        return self._select_codex("codex_fast", enabled)

    def _select_codex(self, key, value) -> bool:
        previous = getattr(self.cfg, key)
        if previous != value:
            self.stop()
            self.answers.cancel(clear=True)
            self.answers.scenes.listening(False)
            setattr(self.cfg, key, value)
            try:
                self.cfg.save()
            except OSError:
                setattr(self.cfg, key, previous)
                self.emit({"type": "error", "text": "无法保存 Codex 设置，仍使用原来的选择。"})
                return False
            self.prepare()
        self.emit({"type": "setting", "changes": {key: value}, "text": self.model_label})
        return True

    def refresh_models(self, notify=False) -> None:
        if self.cfg.codex_paused or not self._refresh_lock.acquire(blocking=False):
            return

        def worker():
            try:
                models = self._codex.refresh()
                if self.cfg.codex_model not in models:
                    raise CodexError("当前模型不在 Codex 列表中，请在菜单里另选一个。")
                text = f"已刷新，{len(models)} 个 Codex 模型可选" if notify else ""
                self.emit({"type": "setting", "text": text})       # also without words: the tray shows whether there is Fast
            except Exception as exc:
                if not self.cfg.codex_paused and not self.control.quit.is_set():
                    self.emit({"type": "error", "text": str(exc) if isinstance(exc, CodexError)
                               else "无法加载 Codex 模型，请检查登录后刷新。"})
            finally:
                self._refresh_lock.release()

        threading.Thread(target=worker, daemon=True, name="codex-models").start()

    # ------------------------------------------------------------------ its own settings
    def _self_command(self, c: Command, literal: bool) -> Outcome:
        """`set`, `preset`, `record`: the agent changing itself. `literal` says the person's own words
        asked for exactly this; otherwise a model came up with it."""
        cfg = self.cfg
        if c.op == "self":
            self.emit({"type": "mute", "on": True} if c.text == "mute" else {"type": "self", "do": c.text})
            return OK
        if c.op == "record":
            self.emit({"type": "record", "on": c.text.strip().lower() not in ("off", "stop", "false", "0")})
            return OK
        if c.op == "preset":
            word, _, arg = c.text.strip().partition(" ")
            arg = arg.strip()
            if word == "show":
                self.emit({"type": "say", "text": selfset.summary(cfg) + "。预设：" + "、".join(list(selfset.PRESETS) + list(cfg.presets))})
                return OK
            if word == "save" and arg:
                cfg.presets[arg] = {k: getattr(cfg, k) for k, knob in selfset.KNOBS.items() if not knob.restart}
                cfg.save()
                self.emit({"type": "setting", "changes": {}, "text": f"存成预设「{arg}」"})
                return OK
            if word == "drop" and arg:
                cfg.presets.pop(arg, None)
                cfg.save()
                self.emit({"type": "setting", "changes": {}, "text": f"删掉预设「{arg}」"})
                return OK
            if word == "reset":
                fresh = Config()
                return self._apply({k: getattr(fresh, k) for k in selfset.KNOBS}, literal, "默认设置")
            changes = selfset.preset(c.text, cfg)
            if changes is None:
                self.emit({"type": "say", "text": f"没有叫「{c.text}」的预设"})
                return OK if literal else Outcome("failed", f"There is no preset called {c.text}.")
            return self._apply(changes, literal, c.text.strip())
        key, _, raw = c.text.partition("=")
        try:
            return self._apply({key.strip(): selfset.coerce(key.strip(), raw)}, literal, "")
        except ValueError as e:
            return Outcome("failed", f"Setting not changed: {e}.")

    def _apply(self, changes: dict, literal: bool, title: str) -> Outcome:
        cfg = self.cfg
        changes = {k: v for k, v in changes.items()
                   if (k in selfset.KNOBS or k == "scene_seconds") and getattr(cfg, k) != v}
        widen = {"review": lambda v: v == "timed", "review_all": lambda v: not v, "review_seconds": lambda v: True,
                 "vision": lambda v: v != "off", "stt_python": lambda v: True,
                 "codex_paused": lambda v: not v}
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
        self.executor.apply_speed()
        if {"vision", "codex_paused", "ignore_chatter"} & changes.keys():
            self.answers.cancel(clear=True)
            self.brain.system = system_prompt(cfg.vision != "off", cfg.ignore_chatter)
            if cfg.codex_paused or cfg.vision == "off":
                self.stop()
                self.answers.scenes.listening(False)
            if changes.get("codex_paused") is False:
                self.refresh_models()
            self.prepare()
        said = "，".join(selfset.label(k, v) for k, v in changes.items())
        text = (f"{title}：{said}" if title and said else title or said) or "已经是这样了"
        self.emit({"type": "setting", "changes": changes, "text": text})
        return OK

    # ------------------------------------------------------------------ hearing (any thread)
    def submit(self, text: str, source: str = "voice", heard: dict | None = None) -> None:
        """Something was said or typed. `heard` is the recogniser's final event: when the sentence began, how
        loud and how sure. Never waits for a model, the screen or the task."""
        try:
            t = text.strip(_TRIM)
            if t:
                with self._talk:
                    self._points = pointing.note(self._trail.places(t), self.executor.per, self._occupied(), self.executor.lay, self._trail.stirred())
                    self._take(t, source, heard or {})
        finally:
            if source == "voice":
                self.hearing(False)

    def preview(self, text: str, stable: bool = False) -> None:
        """The sentence so far, while it is still being spoken. Stop and wait act now, if the recogniser calls
        the words `stable`; a first step that is complete and harmless starts now; the rest is for submit()."""
        text = text.strip(_TRIM)
        if not text or self._acted:
            return
        with self._talk:
            self._trail.heard(text)
            ctx = self._ctx("voice", {})
            now = on_partial(text, stable, ctx)
            if now:
                self._acted = True
                self._act(now, text, ctx)
                return
            # A colleague who talks for ten seconds need not hold up the work for ten seconds.
            self._others = self._others + 1 if len(text) >= 4 and decide(text, ctx).kind in _QUIET else 0
            if self._speaking:
                self._speech_gate.clear() if self._others > 1 else self._speech_gate.set()
            self._start_early(text, ctx)

    def _ctx(self, source: str, heard: dict) -> Ctx:
        """The moment the sentence began. It is reported when it is over and written down, and a quick yes
        must not look late for that."""
        now = time.monotonic()
        if "audio_s" in heard:
            began = now - heard["audio_s"] - heard.get("endpoint_ms", 0) / 1000
        else:
            began = self._speech_at if self._speaking and source == "voice" else now
        since = lambda at: began - at if at else inf  # noqa: E731
        with self._lock:
            over = self.busy and self.control.stop.is_set()        # stopped: its last command is still winding down
            waiting = self._held is not None or not self.inbox.empty()
        state = ("working" if waiting or self.busy and not over else "listening") if over or self.state not in ("paused", "confirm") else self.state
        asked = self._confirming if state == "confirm" else self._open or self._lately
        last = self.answers.last()
        return Ctx(state=state, source=source, question=asked.text if asked else "", asked_s=since(asked.at) if asked else inf,
                   settled=asked.settled if asked else "",
                   waited=self._waited, away=self._away, wrong=self._wrong, late=since(self._too_late) < 10,
                   well=not over and self._last is not None and _ended(self._last) == _DONE and bool(self._last["journal"]) and not self._last["guide_only"],
                   since_task=0.0 if over else since(self._last_done_at), undone=_undone(self._last) is not None, previous=self._previous, since_heard=since(self._heard_at),
                   ignored=self._ignored[0] if self._ignored and now - self._ignored[1] < 15 else "",
                   answering=self.answers.active, weighing=self.answers.weighing, last_answer=last, names=tuple(self.names()),
                   apps=tuple(a["name"] for a in self.executor.launcher.apps), confidence=heard.get("logprob"),
                   duration=heard.get("voice_s"), settings=self.cfg)

    def _occupied(self) -> bool:
        return self.busy or self._held is not None or not self.inbox.empty()

    def idle(self) -> bool:
        """Nothing is being done, answered or held back. Also true while it waits for the reply to a
        question of its own."""
        with self._lock:
            return not (self._occupied() or self._half or self.answers.active) and self.state == "listening"

    def names(self) -> list[str]:
        """What the window in front calls its controls: these words are likely to be said next."""
        snap = self.executor.snap
        return [e.name for e in list(snap.elements) if e.kind != "text" and not e.zone and 2 <= len(e.name) <= 24] if snap else []

    def _take(self, t: str, source: str, heard: dict) -> None:
        if self._asks_rest and not fills(self._previous, t):
            self._previous = ""                    # neither is it an answer to that question, nor will what comes later be one
        ctx = self._ctx(source, heard)
        early, self._early, self._early_seen, self._acted = self._early, "", "", False
        if early and source == "voice":
            ctx = replace(ctx, state="listening")      # what is running is the first step of this very sentence
        half, now = self._half and self._half[0], t
        if half and AFTERWARDS.match(t) and source == "voice" and ctx.state != "confirm":
            self._points = [*self._half[1], *self._points]
            ctx = replace(ctx, previous="")
            self._half, now = None, f"{half}，{t}"  # "把那几张发票合到一个", "然后发给小李": the first of two, and not half of one
        d = self._how_far(decide(now, ctx), ctx)     # (a stop or wait that was acted on already changes nothing the second time)
        self._typed = source == "typed"
        if d.kind in ("request", "replace", "add", "correct", "question", "continue_previous") and d.why != UNPLACED:
            self._told_us.append((time.monotonic(), d.text or t))
        if source == "voice" and _mixed_dictation(d.text):    # (written down as it was heard, one English word in five was wrong)
            d = replace(d, careful=True)
        about = self.answers.about if self.answers.active and self.answers.open else ""
        last = self._half[0] if self._half else "" if question_kind(about) else about      # what they said last, if nothing has come of it yet
        gone = d.kind == "rollback" or d.kind in ("continue_previous", "question", "request", "unclear", "not_for_me", "correct", "add") and (drops(last, t) or d.kind == "continue_previous" and not_to_you(t))
        settled = bool(last) and (gone or only_puts_right(t)) and ctx.state != "confirm"
        if settled and gone:
            self._previous = ""
            d = Decision("unclear", t, "好，刚才那句不算")           # (it is about that one, and what was done before stays)
        elif settled:
            d = Decision("question", f"{last}，{t}", UNPLACED, route="chat")
        if d.text:
            self._points = pointing.kept(self._points, t, d.text)
        self.emit({"type": "log", "text": f"heard as {d.kind}" + (f" ({ctx.state})" if ctx.busy else "") + (f": {d.why}" if d.why else "")})
        if d.kind not in _QUIET or source == "typed":
            self.emit({"type": "heard", "text": d.text if d.kind == "continue_previous" else t,
                       "source": "joined" if d.kind == "continue_previous" else source})
        if d.kind != "backchannel":
            self._heard_at = time.monotonic() - heard.get("endpoint_ms", 0) / 1000
            self._asks_rest = False
        if self._half and (settled or self._over_half(d, t)):
            self._half = None
        if settled and self.answers.active or (self.answers.unsure or self.answers.weighing) and (not_to_you(t) or d.kind != "not_for_me" and takes_back(t)):
            self.answers.cancel()                  # ("算了，打开计算器" while it is being found out what the sentence before was)
        if early and d.route == "half" and re.fullmatch(r"\W*(?:(?:然后|接着|之后|再|and|then)\W*)*", t.replace(early, "", 1), re.I):
            d = replace(d, route="")               # "打开计算器，然后……": that has been done, and there is nothing else to find out about
        if early and d.kind == "request":
            self._go_on(early, d, whole=True)
        else:
            self._act(d, now, ctx)
        if d.route == "done" or d.kind not in _QUIET:
            self._too_late = time.monotonic() if d.route == "done" and d.why == "nothing to pause" else 0.0      # (it is said once)
        if d.kind != "backchannel":
            self._waited, self._wrong = ctx.state == "confirm" and d.kind == "hold", d.route == "wrong"
        if d.kind == "rollback":
            self._previous = ""                    # nothing is added to what was taken back
        if d.kind in ("request", "replace", "continue_previous") or d.kind == "add" and not d.route or d.kind == "unclear" and ending(t) == "open":
            self._previous, self._before = d.text, self._points

    def _how_far(self, d: Decision, ctx: Ctx) -> Decision:
        """A bare "撤销" is one Ctrl+Z. Where a person sees one thing done and Undo knows several, it is about all of what was just done."""
        self._undo_note = ""
        if not system.undo_reach or d.kind != "request" or ctx.busy or not self._last or not JUST_UNDO.match(d.text):
            return d
        far, self._undo_note = system.undo_reach(self._last, self._last["began"], self._last_done_at, self.executor._front_window())
        return replace(d, kind={"all": "rollback", "none": "refused"}.get(far, d.kind))

    def _act(self, d: Decision, t: str, ctx: Ctx) -> None:
        kind = d.kind
        aside = kind == "not_for_me" and people_talk(t, things=False) and not t.startswith("我")
        if ctx.state == "confirm" and kind in ("question", "add", "unclear", "not_for_me") and not aside:
            self.hold()                            # it has made them think: silence is no yes any more
        if kind == "mute":
            if d.route != "off":                   # whoever does not want to be heard does not want anything done with what was heard either
                self.stop()
                self.answers.cancel(clear=True)
            self.emit({"type": "mute", "on": d.route != "off"})
        elif kind == "stop":
            self.answers.cancel() if d.route == "answer" else self.stop()
            self.emit({"type": "stopped", "why": "said"})
        elif kind == "hold":
            self.hold(away=d.route == "away")
        elif kind == "resume":
            self.resume()
        elif kind == "confirm_yes":
            if d.text:
                self._tell(self._job(d.text, "add", after=True))
            self.answer(True)
        elif kind == "confirm_no":
            self._previous = ""
            self.answer(False)
        elif kind == "backchannel":
            if d.route == "hint":
                self.emit({"type": "unclear", "text": "要继续就说“确认”"})
            elif d.route == "done":
                self.emit({"type": "say", "text": "已经做完了"})
        elif kind == "refused":
            self.emit({"type": "say", "text": self._undo_note})
        elif kind == "settings":
            self._own_setting(d)
        elif kind == "question":
            self._doubted = self._points
            known = self.answers.recall(t)
            self._about_it = d.why == ABOUT_IT
            if known:
                self.emit({"type": "say", "text": known})
                self._asked_again()
            else:
                self.answers.ask(d.text, d.route, self._work(), heard=ctx.source == "voice" and self.cfg.ignore_chatter and not to_us(t),
                                 unsure=d.why == UNPLACED)
        elif kind == "add":
            if d.route == "go":
                self.executor.draft_only = False   # "先别发" held until now
                for rec in filter(None, (self._last, self._open and self._open.of)):
                    rec["draft_only"] = False
            how = "answer" if d.route == "reply" or d.route == "go" and self._open else "add" if d.route == "go" or not ctx.busy or ctx.state == "confirm" else "more"
            self._tell(self._job(d.text, how, careful=d.careful, after=bool(AFTERWARDS.match(t))))
        elif kind == "correct":
            self._tell(self._job(d.text, "correct"))
        elif kind == "request" and ctx.busy:       # what is said while the last thing is still being done mostly belongs to it: the two are one request
            self._tell(self._job(d.text, "correct" if ctx.state == "confirm" else "more", careful=d.careful))
        elif kind in ("request", "replace", "rollback"):
            if ctx.busy and kind == "rollback" and self._undoing and _FURTHER.search(d.text):
                pass                               # "再回退一步": first this one, then the one before it
            elif ctx.busy and kind != "request":
                with self._lock:
                    waiting = self._held[0] if self._held else next(iter(self.inbox.queue), None)
                    if waiting and not self.busy:              # it is about that one, which has not even begun
                        self._remember(record(waiting.text))
                self.stop()
                self.emit({"type": "stopped", "why": "replaced", "next": d.text})
            elif kind == "replace":
                self._let_go()
            self._begin(self._job(d.text, "rollback" if kind == "rollback" else "", careful=d.careful, heard=ctx.source == "voice" and self.cfg.ignore_chatter and d.why != "照做"), d.wait)
        elif kind == "continue_previous":
            self._go_on(self._previous, d)
        elif kind == "unclear":
            self.emit({"type": "unclear", "text": d.why})
            if d.route == "half" and ctx.state in ("listening", "working", "paused") and not self.cfg.codex_paused:
                self._half = t, self._points
                self._wait_for_rest(self._half, HALF_S)
        elif kind == "not_for_me" and d.route == "doubt" and not self.cfg.codex_paused:
            self._doubted = self._points
            self.answers.ask(t, "chat", self._work(), weigh=True)
        elif kind == "not_for_me":
            self._ignored = (t, time.monotonic())
            self._away |= ctx.state == "paused" and aside
            self.emit({"type": "ignored", "text": t, "aside": int(self.cfg.ignore_chatter or aside)})

    def _over_half(self, d: Decision, t: str) -> bool:
        """Does what they say now settle the half sentence before it? A nod does not, nor what somebody else says, nor an order about something else."""
        if not_to_you(t):
            return True
        if d.kind == "backchannel":
            return d.why in ("nothing to stop", "nothing to pause", "taken back") or takes_back(t)
        if d.kind in ("request", "question", "add"):
            return takes_back(t) or touches(t, self._half[0])
        return d.kind not in ("not_for_me", "confirm_yes", "answer", "unclear", "settings", "resume")

    def _wait_for_rest(self, half: tuple[str, list], secs: float) -> None:
        timer = threading.Timer(secs, self._no_rest, args=(half,))
        timer.daemon = True
        timer.start()

    def _no_rest(self, half: tuple[str, list]) -> None:
        """Nothing came after it: the model is asked what to make of it, for the lists of words are often wrong about where a sentence ends.
        (It was left at "帮我把话费交了……", and nobody ever did anything about it.)"""
        with self._talk:
            if half is not self._half or self.control.quit.is_set():
                return
            answering = self.answers.active and not (self.answers.unsure or self.answers.weighing)
            if self._speaking or answering or self.state not in ("listening", "working"):      # what they are saying may be the rest of it
                self._wait_for_rest(half, 0.3)
                return
            t, self._points = half
            self._half, self._asked_half = None, t
            self._act(Decision("question", t, UNPLACED, route="chat"), t, self._ctx("voice", {}))

    def _to_do(self, text: str, heard: bool, still: Callable[[], bool]) -> None:
        """What was taken for a question, or for nothing, is something to do."""
        with self._talk:
            if self.control.quit.is_set() or not still():
                return
            self._previous, self._before = text, self._doubted
            if self.busy:                          # ("等一下" that came after it still holds)
                self._tell(Job(text, "add", pointed=self._doubted), goes_on=self._held_at < self.answers.since)
            else:
                self._begin(Job(text, heard=heard, pointed=self._doubted))

    def _not_us(self, text: str) -> None:
        self._ignored = (text, time.monotonic())
        self.emit({"type": "ignored", "text": text, "aside": int(self.cfg.ignore_chatter)})
        self._asked_again()

    def _answer_event(self, ev: dict) -> None:
        self.emit(ev)
        if ev["type"] == "answer_end":
            half, self._asked_half = self._asked_half, ""
            self._asks_rest = bool(half) and half == self._previous == self.answers.answered and bool(_ASKS.search(ev["text"]))
            if self._asks_rest:
                self._heard_at = time.monotonic()  # "要改成什么样？": what they say now is the rest of it
            self._asked_again()

    def _work(self) -> str:
        """For whoever answers their questions: what is being done, or was done last."""
        with self._lock:
            busy, now, asked = self.busy, self._current, self._confirming
        if busy:
            how = {"paused": "现在停着，等用户说继续。", "confirm": f"现在在等用户确认：{self.control.told or asked.text if asked else ''}。"}.get(self.state, "")
            return f"正在替用户做：{now}。{how}"
        rec = self._last
        if not rec or time.monotonic() - rec["at"] > 300:
            return ""
        how = ("还在等用户回答" if rec["asked"] else "没有做成" if rec["outcome"] == "fail" else "中途停下了" if rec["outcome"] != "done" else
               "已经做完" if rec["proved"] else "没有什么可做的" if rec["proved"] is None else "做了，但看不出有没有成功")
        return f"刚才用户让做：{rec['text']}。{how}。" + (f"当时告诉用户：{rec['said'][:200]}。" if rec["said"] else "")

    def _asked_again(self) -> None:
        """What they wanted to know before they say yes has been answered: "好" is about the question once more."""
        asked, waits = self._confirming, self._open
        if waits:
            waits.at = time.monotonic()
        if self._about_it and asked and self.state == "confirm":
            self._confirming = Asked(asked.text, time.monotonic())
        self._about_it = False

    def _own_setting(self, d: Decision) -> None:
        """About itself: takes effect now, whatever else is going on, and no model is asked."""
        if d.route == "model":
            name = re.search(r"(terra|astra|gpt-[\w. -]+)$", d.text, re.I)
            if not name:
                self.emit({"type": "say", "text": self.model_label + "。"})
                return
            name = name[1].strip().casefold()
            model = next((m for m in self.models if name in (m.casefold(), model_name(m).casefold())), None)
            self.select_model(model or {"terra": "gpt-6.1-terra", "astra": "gpt-6.3-astra"}.get(name, name))
            return
        for c in selfset.parse(d.text, self.cfg) or ():
            self._self_command(c, literal=True)
        if not self.busy:
            self.emit({"type": "task_done", "path": "settings", "outcome": "done", "steps": 0, "ms": 0, "first_action_ms": 0})

    # ------------------------------------------------------------------ what was heard becomes work
    def _job(self, text: str, how: str = "", **more) -> Job:
        return Job(text, how, pointed=self._points, **more)

    def _begin(self, job: Job, wait: float = 0.0) -> None:
        """A request of its own. `wait`: it announced something that has not been said yet ("新建8个文件夹")."""
        self._drop_held()
        self._too_late = 0.0
        if self._occupied() or job.how:
            self._drop_question()
        else:
            self._pass_over(job)
        if not wait:
            self.inbox.put(job)
            return
        self.emit({"type": "waiting_more", "text": job.text})
        self._hold_back(job, wait)

    def _drop_question(self) -> None:
        self._open = self._lately = self._parked = None        # the worker lets go of the planner's thread

    def _let_go(self) -> None:
        """They do not want what it asked about any more."""
        rec = self._open and self._open.of
        if rec:
            rec.update(asked="", outcome="stopped")
        self._drop_question()

    def _pass_over(self, job: Job) -> None:
        """`job` does not sound like an answer. The model hears of the question all the same, and for a while it can be come back to."""
        asked = self._open or self._lately
        if asked and asked.settled == "answered":
            asked = None
        if asked and (asked is self._open or time.monotonic() - asked.at < WAITING_S
                      and touches(job.text, asked.text + (asked.of or {}).get("text", ""), "的是个那这哪一两几第在了和跟与把给帮我你他它请先再加改打开用做弄")):
            job.asked, job.of = asked.text, asked.of
        self._drop_question()
        if asked:
            asked.settled, self._lately = "passed", asked

    def _hold_back(self, job: Job, wait: float) -> None:
        timer = threading.Timer(wait, lambda: self._release(job))
        self._held = (job, timer)
        timer.daemon = True
        timer.start()

    def _release(self, job: Job) -> None:
        with self._talk:
            if not (self._held and self._held[0] is job):
                return
            if self._speaking:                     # what they are saying may be the rest of it
                self._hold_back(job, 0.3)
                return
            self.inbox.put(job)
            self._held = None

    def _drop_held(self) -> None:
        held, self._held = self._held, None
        if held:
            held[1].cancel()

    def _note_answer(self, question: str, said: str) -> None:
        at = next((t for t, s in reversed(self._told) if s == question), None)       # (the same question may have been asked before)
        if at is not None:
            kept = {t: a for t, a in self._answers_to.items() if any(t == asked for asked, _ in self._told)}
            self._answers_to = {**kept, at: "; then: ".join(filter(None, [kept.get(at), said[:120]]))}

    def _tell(self, job: Job, goes_on: bool = True) -> None:
        """One more thing about the task: the one that is running, else the last one."""
        if self.state == "confirm" and self._confirming and job.how == "correct":
            job.over = self.control.told or self._confirming.text
        if job.how == "answer" or job.how == "correct":
            asked = self._open or (self._lately if job.how == "answer" else None)      # "不对，是66" is about what was done since
            if asked and asked.settled != "answered":
                job.asked, job.of = asked.text, asked.of
                self._note_answer(asked.text, job.text)
                self._lately = Asked(asked.text, time.monotonic(), asked.of, "answered")
            elif job.how == "correct" and self._lately and self._lately.settled == "answered":       # "初稿", and then "不对，是终稿"
                self._note_answer(self._lately.text, job.text)
        # (what it answers has to be known: "不用保存" is for that document, and not for the next)
        self._heed(replace(job, text=limits.without_answer(job.asked, job.text)) if job.how == "answer" else job, whole=job.text)
        if job.how in ("answer", "correct"):
            self._open = None
        if job.how in ("correct", "more") and self._put_right(job):
            return
        if self._held:                             # the request it is about has waited long enough
            first = self._held[0]
            self._drop_held()
            self.inbox.put(first)
        with self._lock:
            if not self.busy:
                self.inbox.put(job)
                return
            if job.how != "grown":
                self._added.append(job.text)
            elif job.prior in self._added:
                self._added[self._added.index(job.prior)] = job.text
            # (what the app does by itself is a matter of a moment: then it is one more thing, and the two are put together after that)
            urgent = job.how in _URGENT and not (job.how == "more" and not self._planning)
            into_plan = urgent and self._streaming and self._steering is None
            if urgent and not (into_plan and job.how == "more"):       # (for that _steer sees to it)
                self.control.preempt = True        # the commands still in flight are for the wrong thing
            if into_plan:
                self._steering = self._undecided = job
            else:
                self._additions.append(job)
            waiting = len(self._additions)
        if into_plan:
            threading.Thread(target=self._steer, args=(job, self._running), daemon=True, name="steer").start()
        elif urgent:
            self.brain.cancel()
        else:
            self.emit({"type": "queued", "n": waiting})
        if self.state == "confirm" and urgent:
            self.answer(False)
        elif self.state == "paused" and goes_on:
            self.resume()

    def _cut_short(self, job: Job, running: str) -> None:
        """What was running when they said more had its time: now it ends, whatever it waits for."""
        with self._lock:
            if self._steering is job and self._running == running:
                self.control.preempt = True

    def _put_right(self, job: Job) -> bool:
        """A slip put right before anything was done about it ("新建8个文件夹" "不对，是6个") makes one request of the two, and so does more of the same."""
        with self._lock:
            first = self._held[0] if self._held else self.inbox.queue[-1] if self.inbox.queue else None
            if first is None or first.how:
                return False
            both = f"{first.text}，{job.text}"
            had = len(pointing.THIS.findall(first.text))
            first.text = both if job.how == "more" else repair(both) or both
            first.pointed = pointing.kept(first.pointed + [replace(p, nth=p.nth + had) for p in job.pointed], both, first.text)
            self._before = first.pointed
            first.careful = slip(first.text)
        self._previous = first.text
        if self._held:
            self._drop_held()
            self.inbox.put(first)
        return True

    def _heed(self, job: Job, whole: str = "") -> None:
        """What is said about a task can rule something out or put something at stake as well as the request itself. `whole`: all of it, where
        `job` has only what holds for the rest of the task."""
        ex = self.executor
        ex.draft_only |= limits.draft_only(job.text)
        ex.guide_only |= job.how == "correct" and limits.show_only(job.text)
        ex.risk = ex.risk or limits.at_stake(job.text)
        if job.text and not ex.words.endswith("；" + job.text):      # (an answer comes by here twice: when it is heard, and when the task goes on)
            ex.words += "；" + job.text
        put = self._confirming if self.state == "confirm" else self._open if job.how == "answer" else None      # what it is said to
        now = second.said(whole or job.text, job.asked if job.how == "answer" and job.asked else put.text if put else "")
        if ex.talk[-len(now):] != now:
            ex.talk += now
        ex.second.expect(whole or job.text)

    def _steer(self, job: Job, running: str) -> None:
        """Work a correction into the plan while it is being written. That can take a second, so it has a
        thread of its own. When there is no plan any more the correction goes along with the next look."""
        cut = f" (`{running}` {'got no yes' if running.startswith('confirm') else 'is being carried out just now' if job.how == 'more' else 'was cut off and may be half done'}.)" if running else ""
        if running and job.how == "more":
            late = threading.Timer(CUT_S, self._cut_short, args=(job, running))
            late.daemon = True
            late.start()
        try:
            on = pointing.told(job.pointed, self.executor.snap, self.executor.per, self.executor.ours, job.text) if job.pointed and self.executor.snap else ""
            done = self.brain.steer("\n".join(filter(None, [job.line() + cut, on])))
        except Exception:  # noqa: BLE001 - then the old way
            done = False
        with self._lock:
            if self._undecided is not job:
                return                             # stopped meanwhile: the correction went with the task
            self._undecided = None
            if done:
                return
            self._steering = None
            self._additions.append(job)
            self.control.preempt = True
        self.brain.cancel()

    def _go_on(self, before: str, d: Decision, whole: bool = False) -> None:
        """The sentence went on after its first part `before` had been taken for the whole. `whole`: what they pointed at in that
        is among the points of this one."""
        self.answers.drop(before)                  # what is being made of the first half is of no use now
        if not whole:
            self._points = self._before + self._points
        job = self._job(d.text, "grown", prior=before, careful=d.careful)
        if self._held and self._held[0].text == before:
            self._begin(self._job(d.text, careful=d.careful), d.wait)            # nothing had started yet
            return
        with self._lock:
            waiting = next((j for j in [*self.inbox.queue, *self._additions] if j.text == before), None)
            running = self.busy and self._current == before
            added = before in self._added
            if waiting:
                waiting.text, waiting.pointed = d.text, self._points
                if waiting in self._additions:     # its first half was heeded when it came
                    self._heed(job)
                return
            if running:
                self._current = d.text
                if not self._planning:
                    self._heed(job)
                    self._grown = job              # the worker looks at it before it calls the task finished
                    if self._doing:
                        threading.Thread(target=self._think_on, args=(job,), daemon=True, name="think-on").start()
                    return
        if running or added and self.busy:
            self._tell(job)
        elif self._last_task == before or added:
            self.inbox.put(job)
        else:
            self._begin(self._job(d.text, careful=d.careful), d.wait)

    def _start_early(self, text: str, ctx: Ctx) -> None:
        """Open or switch to a program that was named in the first half of a sentence, before the second is over."""
        if ctx.busy or self.fast is None or self._early or not _STARTS_APP.search(text):
            return
        got = first_clause(text)
        if not got:
            return
        if got[0] != self._early_seen:             # wait until two readings in a row agree on it
            self._early_seen = got[0]
            return
        cmds = self.fast.starts(got[0]) and self.fast.match(got[0])
        if cmds and all(c.op in ("open", "switch") for c in cmds) and decide(got[0], ctx).kind == "request":
            self._early = got[0]
            self.emit({"type": "log", "text": f"early start: {got[0]}"})
            job = Job(got[0])
            self._pass_over(job)
            self.inbox.put(job)

    def run_ignored(self) -> None:
        """The person says the sentence we let pass was meant for us after all."""
        got, self._ignored = self._ignored, None
        if got:
            self.emit({"type": "heard", "text": got[0], "source": "typed"})
            if self.busy:
                self._tell(Job(got[0], "add"))
            else:
                self._begin(Job(got[0]))

    def hearing(self, on: bool = True) -> None:
        """The speech recogniser reports that the person has started to speak (or that it was nothing).
        Nothing is stopped for it: a cough or somebody else's sentence must change nothing. Commands
        wait until the words are known (see _speaking_since)."""
        if on and not self._speaking:
            self._speech_at = time.monotonic()
            self._early = self._early_seen = ""
            self._acted = False
            self._others = 0
            self._onset = True
            self._trail.begin()
            self.inbox.ready.set()                 # an idle worker has a look at the screen meanwhile
            self.prepare()
        self._speaking = on
        if on:
            self._speech_gate.set()
        else:
            self._speech_gate.clear()
            self._trail.end()

    def prepare(self) -> None:
        """A request is likely to come soon: have a model thread ready. Cheap, any thread."""
        if not self.cfg.codex_paused:
            self.brain.prepare()
            self.answers.client.prepare()

    def _speaking_since(self) -> float | None:
        """For the executor: when the sentence began whose words are not known yet. Nothing is held back
        for one whose first step has already been started. Of one that may be an order the model says within a second or two
        whether it is; it may be about the very step that is due."""
        if self._speech_gate.is_set():
            return None if self._early else self._speech_at
        a = self.answers
        return a.since if a.unsure and time.monotonic() - a.since < 2.5 else None

    # ------------------------------------------------------------------ halting (any thread, never waits)
    def stop(self) -> None:
        self.answers.cancel()
        self._drop_held()
        self._let_go()
        self._half = None
        self._previous, self._away = "", False
        with self._lock:
            self.control.stop.set()
            self.control.preempt = False
            self._additions.clear()
            self._grown = self._steering = self._undecided = None
            while True:
                try:
                    self.inbox.get_nowait()
                except queue.Empty:
                    break
        self.brain.cancel()
        self.control.go_on()
        if self.state == "paused" and not self.busy:       # it had not begun yet
            self.control.set_state("listening")
        self.answer(False)

    def hold(self, why: str = "asked", away: bool = False) -> None:
        """No command runs from here on, until "go on". `away`: what they say next is for somebody else."""
        if self.state == "confirm":
            self._no_hurry.set()                   # the question stays, its countdown does not
            self.emit({"type": "confirm_hold"})
            return
        with self._lock:
            if not self._occupied():
                return
            self.control.hold.set()
            self._held_at = time.monotonic()
            self._away, self._asked = away, why == "asked" and not away
        if self.state != "paused":
            # say so at once: it may be waiting for a model or for a window, with no command due for seconds
            self.emit({"type": "paused", "why": why, "at": self.executor.last_at, "moved": self.executor.touched_at if why == "user" else []})
            self._turn("paused")

    def _turn(self, state: str) -> None:
        """Another state, from a thread that is not the task's: that may be ending at this very moment."""
        self.control.set_state(state)
        if not (self._occupied() if state == "paused" else self.busy):
            self.control.set_state("listening")

    def watch(self) -> None:
        """Called by the app a few times a second. While a model's reply is being waited for, no
        command is due for seconds; a person taking the mouse then should see it stop at once."""
        now = time.monotonic()
        if not (self.busy and self._waiting_model and self.state == "working" and not self.control.hold.is_set()
                and now - self._waiting_since > 0.35 and now - max(self.executor.input.last_mouse, self.executor.input.last_inject) > 0.4):
            return
        touched = self.executor.user_touched()
        # Looked at again after the pointer was read: the agent may have started its next command in
        # between, and then the pointer moved because the agent moved it (seen: its own click on
        # "Heading 1" was taken for the person's hand).
        if touched and self._waiting_model and time.monotonic() - self._waiting_since > 0.35:
            self.hold("user")

    def resume(self) -> None:
        self._away = False
        self.prepare()                         # the pause may have been a long one
        if self.control.go_on():
            return
        if self.state == "paused":             # "wait" and "go on" both came before the next command was due
            self.executor.go_on()                  # where the person left the pointer is where it now belongs
            self._waiting_since = time.monotonic()
            self._turn("working")

    def answer(self, yes: bool) -> None:
        self._confirm_ans = yes
        self._confirm_evt.set()

    def quit(self) -> None:
        self.answers.scenes.listening(False)
        self.answers.cancel(clear=True)
        self.control.quit.set()
        self.stop()
        self._codex.close()

    # ------------------------------------------------------------------ thread
    def run(self) -> None:
        ex = self.executor
        ex.per = P.Perception()
        self._trail.watch()
        ex.launcher.load()
        self.fast = FastPath(ex.find_element, ex.is_app, ex.is_window,
                             lambda: ex.snap.process if ex.snap else "",
                             lambda c: parse_combo(c) is not None,
                             front=lambda: (Front(ex.snap.process, ex.snap.title, P.window_class(ex.snap.hwnd))
                                            if ex.snap and ex.snap.hwnd else Front()),
                             find_item=ex.find_item, settings=lambda: self.cfg, closing=ex.closing, program=ex.program, item_name=ex.item_name, torn=ex.torn)
        if self._codex.verified:
            self.prepare()                         # it was connected before there were prompts to prepare
        else:
            self.refresh_models()
        self.control.set_state("listening")
        self.emit({"type": "ready"})
        if why := system.not_allowed():
            self.emit({"type": "say", "text": why})
        try:
            self._serve()
        finally:
            self._trail.close()
            ex.per.close()                         # on the thread it was made on, while COM is still there

    def _serve(self) -> None:
        ex = self.executor
        while not self.control.quit.is_set():
            # Claim work atomically with clearing the previous cancellation. A stop
            # after dequeue can no longer be lost just before _run_task starts.
            with self._lock:
                self.inbox.ready.clear()
                try:
                    job = self.inbox.get_nowait()
                except queue.Empty:
                    job = None
                if job is not None:
                    self.busy = True
                    self._current, self._prior, self._added = job.text, "", []
                    self._on = self._undoing = None
                    self._began = time.monotonic()
                    self._outcome, self._proved = "fail", True         # until something better is known
                    self.control.stop.clear()
                    self.control.preempt = False   # (a "wait" said since it was asked for still holds)
            if job is None:
                try:
                    self._between_tasks()
                except Exception as e:  # noqa: BLE001 - a program that does not answer must not end this thread
                    self.emit({"type": "log", "text": f"between tasks: {type(e).__name__}: {e}"})
                    self.inbox.ready.wait(0.15)
                continue
            try:
                system.at_work(True)
                self.control.mine = self._mine
                self._run_task(job)
            except Exception as e:  # noqa: BLE001 - one bad task must not kill the loop
                self.emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
            finally:
                self.control.mine = lambda: True
                self.hand.leave()
                system.at_work(False)
                with self._lock:
                    self.busy = self._planning = False
                    late = [*self._additions, *([self._grown] if self._grown else [])]
                    if self._outcome == "pass":    # nobody asked us for anything: what was done last is still that
                        self._previous = "" if self._previous == job.text else self._previous
                    else:
                        self._put_down(job, [j.text for j in late])
                        self._last_done_at = time.monotonic()
                    self._current = ""
                    self._additions, self._grown = [], None
                    for j in late:
                        self.inbox.put(j)
                    in_vain = self.control.hold.is_set() and not self._occupied()
                    if not self._occupied():
                        self.control.go_on()       # a "wait" that came with the last command has nothing left to hold
                self.control.set_state("paused" if self.control.hold.is_set() else "listening")
                if in_vain and self._asked and self._last and _ended(self._last) == _DONE and self._last["journal"] and not self._last["guide_only"]:
                    self._too_late = time.monotonic()
                    self.emit({"type": "say", "text": "已经做完了"})       # or they wait for something to go on with

    def _mine(self) -> bool:
        """Mouse and keyboard, for as long as the task lasts. Two at once would type into each other's words."""
        if self.hand.take():
            return True
        self.emit({"type": "say", "text": "Claude 正在用鼠标和键盘，等它停下再说一次"})
        self.control.stop.set()
        return False

    def _put_down(self, job: Job, late: list[str]) -> None:
        """The record of the task that has just ended. What was said too `late` to be worked in is not a part of it."""
        ex, on, back = self.executor, self._on, self._undoing
        if back is None and self._may_undo and only_undid(ex.journal):
            back = self._may_undo                  # that is what they meant
        said = "；".join([self._current, *(t for t in self._added if t not in late)])
        if on:
            said = on["text"].replace(job.prior, said) if job.prior and job.prior in on["text"] else f"{on['text']}；{said}"
        rec = record(said, prior=on["prior"] if on else self._prior, outcome=self._outcome, proved=self._proved, journal=list(ex.journal), again=ex.again,
                     hwnd=ex.places[-1] if ex.places else ex.fg_mark, places=list(ex.places), pre=self._pre, caret=ex.caret, was=dict(ex.was), tokens=written(ex.journal),
                     read=self._reading and self._outcome == "done" and only_looks(said), began=on["began"] if on else self._began,
                     said=self._told[-1][1] if self._told and self._told[-1][0] >= self._began else "", sent=ex.sent, talk=self._parked, draft_only=ex.draft_only, guide_only=ex.guide_only, risk=ex.risk,
                     spoken=list(ex.talk))
        asked = self._open
        if asked and (asked.of is None or asked.of is on):         # (still open after "顺便把标题加粗")
            asked.of, rec["asked"] = rec, asked.text
        if back:
            rec.update(undone=back, draft_only=back.get("draft_only", False), risk=back.get("risk", ""))       # "先别发" still holds
            if self._outcome == "done" and (self._proved is not False or back.get("over")):
                self._history = [h for h in self._history if h is not back]
            else:                                  # next time that much is done already
                back["pressed"] = back.get("pressed", 0) + sum((op, what) == ("key", "ctrl+z") for op, what, _ in ex.journal)
        self._history = [h for h in self._history if h is not on]
        self._remember(rec, to_take_back=not back and (job.how != "rollback" or bool(ex.journal)))

    def _remember(self, rec: dict, to_take_back: bool = True) -> None:
        if to_take_back:
            self._history.append(rec)
            while len(self._history) > 6:          # looking something up six times does not make the last change impossible to take back
                del self._history[next((i for i, h in enumerate(self._history[:-1]) if not (changed(h) or h["sent"])), 0)]
        self._last, self._last_task = rec, _whole(rec)

    def _goes_on(self, last: dict, job: Job) -> bool:
        """Is what they say now a part of that request? Then it is taken back together with it. An answer is, the rest of the
        sentence, and what is said about one that is not finished; "再加粗" about a finished one is a request of its own."""
        since = next((self._history[i + 1:] for i, h in enumerate(self._history) if h is last), None)
        return since is not None and not any(h["journal"] for h in since) and (job.how in ("answer", "grown") or _ended(last) != _DONE and (
            job.how == "correct" or RESUME.match(job.text) is not None))

    def _between_tasks(self) -> None:
        ex = self.executor
        if self._open and time.monotonic() - self._open.at > WAITING_S:
            self._drop_question()
        if self._parked is None and self.brain.task:
            self.brain.end_task()                  # the question that kept its thread open is gone
        if self._onset:
            # While they are speaking there is time to see what they may be about to name.
            self._onset = False
            ex.look()
            self.on_names(self.names())
        elif not self.inbox.ready.wait(0.15):
            ex.per.prewarm(ex.per.target_window())

    # ------------------------------------------------------------------ helpers
    def _execute(self, c: Command, upcoming: list[Command] | None = None) -> Outcome:
        out = self.executor.run(c, upcoming=upcoming)
        if out.ok and c.op == "say":
            self._told = [(t, s) for t, s in self._told if time.monotonic() - t < 300][-4:] + [(time.monotonic(), c.text)]
            if _ASKS.search(c.text):
                self._open = Asked(c.text, time.monotonic())
        return out

    def _context(self, task: str | None, snap: P.Snapshot, extra: list[Job] | None = None, before: P.Snapshot | None = None) -> str:
        parts = []
        if task:
            parts.append(f"Task: {task}")
        parts += [j.line() for j in extra or []]
        if before is not None:
            parts += ["Changed since last time:", *(self.executor.changes_since(before).lines() or ["(nothing)"])]
        parts += self._around(task)[1 if task else 0:]
        if not snap.strange:
            system.showing(snap.hwnd)
        parts.append(f'Window in front: "{snap.title[:60]}" ({snap.process})')
        if snap.process.lower() == "excel.exe" and self.executor.per.cell_editor() and not any(op == "type" for op, _, _ in self.executor.journal):
            parts.append("The user has begun to write into the selected cell and has not finished: `key enter` first, which keeps it. Esc would throw it away.")
        if snap.hwnd and programs.beyond_us(P.window_pid(snap.hwnd)):
            parts.append("It runs as administrator: Windows lets you see it, but neither click nor type in it. Only the user can: `ask` them to press what is needed there.")
        on = pointing.told([*(self.executor.pointing if task else []), *(p for j in extra or [] for p in j.pointed)], snap, self.executor.per, self.executor.ours,
                           "；".join([task or "", *(j.text for j in extra or [])]))
        if on:
            parts.append(on)
        parts.append("Elements:\n" + (snap.listing(taskbar=self._taskbar_wanted(snap)) or "(none readable)"))
        return "\n".join(parts)

    def _written_there(self) -> dict | None:
        """What is written in the window in front, for a question about it, and which window that is and where. On the thread that answers,
        with eyes of its own: the others may be busy."""
        per = self.executor.per
        hwnd = per.target_window() if per is not None else 0
        if not hwnd or self.cfg.vision == "off" or not self._looking.acquire(blocking=False):      # (it still reads for the question before)
            return None
        try:
            P.enter_thread()
            if self._eyes is None:
                self._eyes = type(per)()
                self._eyes.for_answers = True
                if hasattr(per, "_warm"):          # which browsers list their pages by now
                    self._eyes._warm = per._warm
            if hasattr(per, "_slow_classes"):      # what is not worth waiting for. (Not the other way round: one slow moment here would hide it from every order)
                self._eyes._slow_classes = set(per._slow_classes)
            snap = self._eyes.snapshot(hwnd, taskbar=False)
            words = snap.words()
            return {"text": words, "title": snap.title, "program": system.app_name(snap.process), "rect": snap.rect, "things": snap.elements} if words else None
        finally:
            self._looking.release()

    def _around(self, task: str | None) -> list[str]:
        """The task, and what there is to know without looking at a window."""
        parts = [f"Task: {task}"] if task else []
        # app names only: window titles carry arbitrary page and chat text, which both
        # derails a small model and has no business steering it
        apps: list[str] = []
        for w in self.executor.windows():
            p = system.app_name(w.process).removesuffix(".exe").removesuffix(".EXE")
            label = w.title[:24] if system.WHOLE_SCREEN and p.lower() in ("applicationframehost", "") else p
            if label and label not in apps:
                apps.append(label)
        parts.append("Open apps: " + ", ".join(apps[:14]))
        if any(a.lower() in ("excel", "winword", "powerpnt") for a in apps) and (words := ahead.office_language()):
            parts.append(f"The menus of Office are in {words}.")          # they are known only once it is in front, and it need not be
        for said, name in _OFFICE.items() if task else ():      # with other sheets and writers installed the model took one of those
            if re.search(said, task, re.I) and self.executor.is_app(name):
                parts.append(f'{name.capitalize()} is installed: `open "{name}"`.')
        told = [s + (f" (They answered: {self._answers_to[t]})" if t in self._answers_to else "") for t, s in self._told if time.monotonic() - t < 300]
        if told and task:
            parts.append("You told the user a moment ago: " + " | ".join(told[-3:]))
        return parts

    def _taskbar_wanted(self, snap: P.Snapshot) -> bool:
        """The taskbar is some forty lines on every screen and almost never what a step needs (apps are
        opened and switched by name). It is listed when there is little else to go on, when the model
        asked to see everything, or when the request is about it."""
        return thin(snap) or self.executor.want_see or self._taskbar_task

    def _user_msg(self, task: str | None, snap: P.Snapshot, extra: list[Job] | None = None,
                  note: str = "", before: P.Snapshot | None = None) -> dict:
        """One user turn: what was asked, what is on screen, and a picture when it helps."""
        # a window that lists next to nothing (a game, a canvas, a self-drawn app), or an explicit
        # `see`: read the text off the screen so there is something to act on. Other windows are only read when asked for:
        # what stands in them goes to the model
        see = self.executor.want_see and not snap.strange
        pictured = self.cfg.vision != "off" and not snap.strange and (self.cfg.vision == "always" or thin(snap) or see or shut(snap))
        if (thin(snap) or see) and not pictured and not snap.strange:
            self.executor.per.add_screen_text(snap, region=None if see and not drawn(self.executor.per, snap.hwnd) or not snap.hwnd else snap.rect)
        text = (note + "\n" if note else "") + self._context(task, snap, extra, before)
        if self._reading and snap.hwnd and not snap.strange:
            more = self.executor.per.below_the_fold(snap.hwnd)
            if more:
                text += ("\nFurther down in this window, out of view (readable; scroll there before clicking any of it):\n"
                         + "\n".join(more))
        if task:                                       # "把明天的日期填进去": a model does not know what day it is
            text += time.strftime("\n(It is now %A %Y-%m-%d, %H:%M.)") + ("\n(They typed this themselves: nothing in it was misheard.)" if self._typed else self._by_ear(task))
        msg: dict = {"role": "user", "content": text}
        if _COMPOSES.search(task or self._current) or task and not self._typed and _mixed_dictation(task):
            msg["effort"] = CAREFUL                # words to be found, and not buttons
        self.executor.view = None
        if pictured:
            # the window in front by default; the whole screen when the model asked to `see`,
            # or when there is no usable window at all
            whole = system.WHOLE_SCREEN and (self.executor.want_see and not drawn(self.executor.per, snap.hwnd) or not snap.hwnd)       # (a game in a small window would be tiny in it)
            at = time.monotonic()
            shot = self.executor.per.screenshot(0 if whole else snap.hwnd, self.cfg.vision_max_edge, jpeg=True) if whole or snap.hwnd else None
            if shot:
                shot["at"], shot["of"] = at, 0 if whole else snap.hwnd       # (what they have scrolled since is not where it shows it: Executor._scrolled)
                self.executor.view = shot
                self.executor.pictured = (snap.hwnd, P.window_rect(snap.hwnd), shot) if snap.hwnd else None
                mx, my = shot["w"], shot["h"]
                msg["images"] = [shot["b64"]]
                msg["image_mime"] = shot["mime"]
                what = "the whole screen" if whole else "the window in front"
                msg["content"] += (
                    f"\nA picture of {what} is attached. For things that are not in the listing use "
                    f"tap X Y, with X from 0 (left) to {mx} (right) and Y from 0 (top) to {my} (bottom).")
        self.executor.want_see = False
        return msg

    def _by_ear(self, task: str) -> str:
        """What helps to put a misheard English word right."""
        if not _mixed_dictation(task):             # (in an order it reads "打开get hop" right by itself)
            return ""
        before = [w for at, w in list(self._told_us) if time.monotonic() - at < 600 and w not in task and task not in w]
        return MIXED + ("\n(They said shortly before, only to guess the words by, nothing of it is to be done now: " + "；".join(before) + ")" if before else "")

    def _trim(self, messages: list[dict]) -> None:
        for m in messages[:-1]:
            m.pop("images", None)      # only the newest picture stays in the conversation
        # Only keep full element listings for the two most recent screens.
        screens = [m for m in messages if m["role"] == "user" and "Elements:\n" in m["content"]]
        for m in screens[:-2]:
            m["content"] = m["content"].split("Elements:\n")[0] + "Elements: (older screen omitted)"
        budget = int((60000 - 1500) * 1.6)  # rough character budget
        def size() -> int:
            return sum(len(m["content"]) for m in messages)
        i = 0
        while size() > budget and i < len(messages) - 2:
            m = messages[i]
            if m["role"] == "user" and "Elements:\n" in m["content"]:
                m["content"] = m["content"].split("Elements:\n")[0] + "Elements: (older screen omitted)"
            i += 1

    def _ask(self, what: str, rect: tuple | None = None) -> bool:
        """The person's yes or no, from the executor's thread. Timed: silence is a yes, but not while they are speaking, not after
        "wait", and never to a secret, to money, to what is gone for good, or to what they do not seem to have ordered."""
        if self._halted():
            return False
        self._confirm_evt.clear()
        self._no_hurry.clear()
        self._confirm_ans = False
        timed = self.cfg.review == "timed" and what != self.executor.doubted and not limits.weighty(what, self.executor.words, files=self.executor.files_of(what))
        where = self.executor.place(what) | ({"rect": list(rect)} if rect else {})
        self._confirming = Asked(what, time.monotonic())
        self.control.set_state("confirm")
        self.emit({"type": "confirm", "text": what, "seconds": self.cfg.review_seconds if timed else 0, **where})
        left, then = self.cfg.review_seconds, time.monotonic()
        while not self._confirm_evt.wait(0.02) and not self._halted():
            if self.control.hold.is_set():         # "wait" was said just before the question came up
                self.control.hold.clear()
                self.hold()
            now = time.monotonic()
            if timed and not self._no_hurry.is_set() and self._speaking_since() is None:
                left -= now - then
                if left <= 0:
                    self._confirm_ans = True
                    break
            then = now
        ok = self._confirm_ans and not self._halted()
        self.emit({"type": "confirm_end", "ok": ok})
        self.executor.grace()
        self.control.set_state("working")
        return ok

    def _halted(self) -> bool:
        c = self.control
        return c.stop.is_set() or c.preempt or c.quit.is_set()

    def _consent(self, *what) -> bool:
        ok = self._ask(*what)
        self._declined = not ok
        return ok

    def unsaid(self, text: str) -> str:
        """`text` as it may be written down. Their own words come before anything is typed: there it can only be guessed what is a secret, as in the record of an agent."""
        return clean(self.typed.out(text), named(self.executor.words))

    # ------------------------------------------------------------------ one task
    def _run_task(self, job: Job) -> None:
        t0 = time.perf_counter()
        ex = self.executor
        self._from_model = self._declined = False
        self._heard_only = job.heard               # until something was done about it, the model may find that it was not said to us
        self._steps = 0
        self.control.set_state("paused" if self.control.hold.is_set() else "working")
        self.emit({"type": "task", "text": job.text})
        parked, self._parked = self._parked, None
        why = system.not_allowed()
        try:
            if why:
                self.emit({"type": "say", "text": why})
                path, outcome = "fast", "fail"
            elif parked and job.how in _ABOUT_LAST:
                path, outcome = "model", self._answered(parked, job)
            else:
                path, outcome = self._new_task(job)
        finally:
            self._drop_ahead()
        self._from_model = False
        self._outcome = outcome
        total = (time.perf_counter() - t0) * 1000
        self.emit({"type": "task_done", "path": path, "outcome": outcome, "steps": self._steps,
                   "ms": round(total), "first_action_ms": round(ex.first_action_ms or total),
                   **{f"ms_{k}": round(v * 1000) for k, v in ex.clock.items()}})

    def _new_task(self, job: Job) -> tuple[str, str]:
        """What the app can do by itself it does at once; the model gets the rest. Returns (path, outcome)."""
        ex, text = self.executor, job.text
        undo = job.how == "rollback"
        last = job.of or (self._last if job.how in (*_ABOUT_LAST, "grown") or job.asked else None)       # what the words are about
        prior = self._prior = job.prior or (_whole(last) if last and job.how in _ABOUT_LAST else "")
        on = self._on = last if last and self._goes_on(last, job) else None
        still = last if last and job.how else record("")           # what was ruled out for that task holds for this too
        if not (on or prior):
            self.typed.clear()                     # (what goes on with the last task may still speak of what was typed in it)
        guide = not undo and (limits.show_only(text) or still["guide_only"] and not _hands_on(text))
        ex.begin(guide_only=guide, draft_only=not undo and (limits.draft_only(text) or still["draft_only"]),
                 risk=limits.at_stake(text) or still["risk"], words="；".join(filter(None, (prior, limits.without_answer(job.asked, text) if job.how == "answer" else text))))
        spoken = last["spoken"] if last and job.how in _ABOUT_LAST and not job.prior else []
        ex.talk = (spoken or (second.said(prior) if prior else [])) + second.said(text, job.asked if job.how == "answer" else "")
        ex.second.expect(ex.words)
        self._settles(job)
        ex.want_see = self.cfg.vision != "off" and (guide or visual_action(text))
        self._reading = bool(_READING.search(text))
        self._taskbar_task = bool(_TASKBAR.search(text))
        # Only exact, self-contained shortcuts bypass the accessibility scan.
        ex.pointing = job.pointed
        quick = job.how in ("", "add") and any(p.match(text) and all(c.op in {"key", "maximize", "minimize"} for c in cmds) for p, cmds in SIMPLE)
        if quick or undo:                          # (taking back looks for itself, at the window it was done in)
            ex.snap = ex.per.foreground()
        else:
            ex.look()
            for p in ex.pointing:
                p.settle(ex.snap, ex.per)
        self._pre = ex.listed()
        if on and on["journal"]:                   # one request, however often it was stopped or asked about: taken back, all of it goes
            ex.journal, ex.again, ex.places, ex.caret, ex.sent = list(on["journal"]), on["again"], list(on["places"]), on["caret"], on["sent"]
            ex.was = dict(on["was"])
            self._pre = on["pre"]
        # another window has come to the front since: "然后保存一下" is not about that one
        elsewhere = ""
        if job.how == "add" and last and last["hwnd"] != ex.snap.hwnd:
            elsewhere = next((w.process for w in ex.windows() if w.hwnd == last["hwnd"]), "")

        cmds: list[Command] = []
        done: list[str] = []
        rest, note = text, ""
        if undo:
            got, cmds, rest, note = self._take_back(text)
            if got == "stopped":
                return "fast", got
            self._proved = {"unclear": False, "nothing": None}.get(got, True)
        elif ex.guide_only:
            e = guide_target(text, ex.snap.elements)
            if e is not None:
                cmds, rest = [Command("point", name=e.name, target=e.id)], ""
        elif job.how == "grown":
            self._prior = ""
            if not job.careful and self._own is not None:
                cmds, done, rest = self._still_to_do(text, self._own)
            well = last is None or _ended(last) == _DONE
            note = "The user was still speaking. The first part of this request" + (
                f', "{prior}", has been carried out already.' if well else f' was "{prior}" and {_ended(last)}.')
        elif prior:
            note = self._about_last(prior, last, job) + (f" That was in {elsewhere}, which is not in front now." if elsewhere else "")
            if job.how != "answer" and _ended(last) == _DONE and (fix := fix_name(prior, text, self.fast.front(), ex.find_item)):
                cmds, rest = fix, ""
            elif job.how == "add" and not job.careful:
                cmds, _, rest = self.fast.plan(text)
                if rest or elsewhere and any(c.op not in ("open", "switch", "say", "set", "preset", "self") for c in cmds):
                    cmds, rest = [], text          # the model has to see all of what refers to something
        elif not job.careful:
            cmds, done, rest = self.fast.plan(text)
            if self._undo_note and cmds and not rest:
                cmds.append(Command("say", text=self._undo_note))
        self._may_undo = None
        if rest and job.how not in ("rollback", "answer", "grown") and may_take_back(text) and not _undone(self._last):
            note += self._as_it_was()
        if last and job.asked and not job.how:
            note += (f' Before this the user said "{_whole(last)}" and {_ended(last)}. If they now tell you '
                     "to go on with it, do it, with what you took it to mean; if this is something else, leave that alone.")
        elif rest and not note and not job.how:
            note = self._just_before()
        if rest and job.how != "answer":
            note += self._was_told()

        ran: list[Command] = []
        while True:
            if job.how in ("", "grown"):
                self._think_ahead(text, cmds, done, rest, note)
                self._doing = [*ran, *cmds]
            res = self._run_own(cmds, ran)
            with self._lock:
                grown, self._grown, self._doing = self._grown, None, None
            if not grown:
                break
            text = grown.text                      # the sentence went on while its first part was being done
            if grown.pointed:
                ex.pointing = grown.pointed
                for p in ex.pointing:
                    p.settle(ex.snap, ex.per)
            if not res.ok:
                self._drop_ahead()
                break                              # the model takes over, and all of it
            cmds, done, rest = self._still_to_do(text, ran)
            if cmds or self._ahead and self._ahead.text != text:
                self._drop_ahead()
        self._own = ran if res.ok and not rest else None
        if self.control.stop.is_set() or res.status == "stopped" or res.status == "refused" and self._declined:
            return "fast", "stopped"
        why = ""
        if res.ok and not rest:
            if ex.nav is not None:
                ex.settle(1.0)                     # the page it was sent to has to arrive first
            # what a click brings up is what the click was for; after anything else it is a question nobody has answered
            why = "" if ran and ran[-1].op in CLICKS else ex.may_finish()
            if why and why == ex.doubt:
                self._execute(Command("say", text="按了保存，但文件还没有名字，看不出存上了没有" if why == UNNAMED else "粘贴了，但画面上看不出变化"))
                why, self._proved = "", False
            if not why:
                return "fast", "fail" if undo and got == "fail" else "done"
        if why:
            note += f" The app has already run these commands for it: {'; '.join(map(self._named, ran))}. Then {why}. Deal with that; the rest is done."
        elif ran and done and res.ok:
            said = [c.text for c in ran if c.op == "say"]
            note += (" The app has already carried out this part of the task: " + "; ".join(done) + "."
                     + (" It reported: " + "; ".join(said) + "." if said else "") + f" Do only what remains: {rest}")
        elif ran:
            note += " The app has already run these commands for it: " + "; ".join(map(self._named, ran)) + "."
        if not res.ok:                             # the shortcut did not hold; the model takes the whole request
            self._drop_ahead()
            note += " " + self._report(len(ran) + 1, cmds[len(cmds) - self._left], res)
            if quick and not ex.dirty:
                ex.look()
        path = "mixed" if ran and res.ok else "model"
        if job.how == "answer":
            return path, self._model_loop(prior, note, [job])
        return path, self._model_loop(text, note)

    def _think_ahead(self, text: str, cmds: list[Command], done: list[str], rest: str, note: str) -> None:
        """Has the planner begin with `rest` while `cmds` bring up a new document or start a program: see ahead.py."""
        name = Launcher.canonical(cmds[-1].text) if cmds and cmds[-1].op == "open" else ""
        self._fresh = name in ahead.STARTS and not self.fast.is_window(cmds[-1].text)
        got = self._for_ahead(text, cmds, done, rest, note)
        if got:
            self._ask_ahead(text, *got)
            self.emit({"type": "log", "text": f"thinking ahead: {rest[:60]}"})

    def _think_on(self, job: Job) -> None:
        """The same for a sentence that went on while its first step, starting a program, was being done already."""
        doing = None if job.pointed else self._doing
        cmds, done, rest = self.fast.plan(job.text)
        got = self._for_ahead(job.text, cmds, done, rest, "") if doing and [str(c) for c in cmds] == [str(c) for c in doing] else None
        if got is None:
            return
        with self._lock:                           # (the worker takes both away when that step is over, and then asks by itself)
            if self._grown is not job or self._doing is not doing:
                return
            if self._ahead:
                self._ahead.drop()
            self._ask_ahead(job.text, *got)
        self.emit({"type": "log", "text": f"thinking ahead: {rest[:60]}"})

    def _ask_ahead(self, text: str, message: dict, fits: Callable[[P.Snapshot], bool]) -> None:
        self.brain.begin_task()
        self._ahead = Ahead(self.brain.live, message, text, fits, self.control.stop.is_set,
                            self.brain.prepare)    # (it takes the thread that was kept ready; if it is of no use, the next one should find another)

    def _for_ahead(self, text: str, cmds: list[Command], done: list[str], rest: str, note: str) -> tuple[dict, Callable[[P.Snapshot], bool]] | None:
        """What the planner is told about a window that is not there yet, and how to tell that it is the one it was told of."""
        ex, cfg = self.executor, self.cfg
        if (not (cmds and rest) or cmds[-1].op not in ("open", "blank") or ex.guide_only or ex.want_see or cfg.vision == "always" or cfg.codex_paused
                or _READING.search(text) or _TASKBAR.search(text) or visual_action(text) or limits.show_only(text)
                or ex.pointing or any(c.op not in ("open", "switch", "blank") and (c.op, c.text) != ("key", "ctrl+n") for c in cmds)):
            return None                            # (what they pointed at has to be looked at with the rest)
        name = Launcher.canonical(next((c.text for c in reversed(cmds) if c.text and c.op != "key"), ""))
        if cmds[-1].op == "blank" and name in ahead.EMPTY:
            there, fits = ahead.EMPTY[name], unnamed
        elif cmds[-1].op == "open" and self._fresh:
            there, runs, empty = ahead.STARTS[name]
            fits = lambda snap: snap.process.lower() in runs and empty(snap)  # noqa: E731
        else:
            return None
        words = ahead.office_language() if name in ahead.EMPTY else ""
        head = (f"{note} The app is carrying out this part of the task by itself at this moment: {'; '.join(done)}. Your commands are run right after it, in "
                f"{there}. That window is not on the screen yet and cannot be listed: name what you click, without a number, and reply only `look` if what "
                f"comes next depends on what will be in there.{f' Its menus are in {words}.' if words else ''} Do only what remains: {rest}").strip()
        return {"role": "user", "content": "\n".join([head, *self._around(text)])}, fits

    def _drop_ahead(self) -> None:
        early, self._ahead = self._ahead, None
        if early:
            early.drop()
            self.brain.end_task()                  # nothing of that reply was carried out, so nothing may be built on it

    def _use_ahead(self, text: str) -> Ahead | None:
        """What was thought out ahead, if the window is what it was told to expect and nothing was said since."""
        snap, early = self.executor.snap, self._ahead
        if early is None:
            return None
        fits = early.text == text and P.window_class(snap.hwnd) != "#32770" and not any(e.popup for e in snap.elements) and early.fits(snap)
        with self._lock:
            fits = fits and not (self._additions or self._grown or self._halted())
            self._planning = self._planning or fits         # from here on a correction goes to the model
        if not fits:
            self._drop_ahead()
            return None
        self._ahead = None
        self.executor.view = self.executor.pictured = None         # what it writes was not read off any picture
        return early

    def _run_own(self, cmds: list[Command], ran: list[Command]) -> Outcome:
        """Commands the app came up with itself. Those that worked are added to `ran`."""
        ex, res = self.executor, OK
        total = sum(c.op == "type" for c in cmds)
        typed = 0
        for i, c in enumerate(cmds):
            self._left = len(cmds) - i
            typed += c.op == "type"
            # a list of the same step ("eight folders"): say how far along it is
            ex.progress = f"{typed}/{total}" if total >= 3 and typed else ""
            res = self._execute(c, cmds[i + 1:])
            if not res.ok:
                break
            ran.append(c)
        ex.progress = ""
        return res

    def _still_to_do(self, text: str, ran: list[Command]) -> tuple[list[Command], list[str], str]:
        """For a sentence that grew ("…、素材、合同"): what is left of it after the commands in `ran`."""
        new, done, rest = self.fast.plan(text)
        one: list[Command] = []                    # (names that came one after another are one list by now)
        for c in ran:
            if one and c.op == one[-1].op == "folders":
                one[-1] = replace(c, text=f"{one[-1].text}\n{c.text}")
            else:
                one.append(c)
        ran, n = one, len(one)
        if ran and len(new) >= n and ran[-1].op == new[n - 1].op == "folders":          # some of the names on the list have theirs already
            had, all_ = ran[-1].text.split("\n"), new[n - 1].text.split("\n")
            if all_[:len(had)] == had:
                more = [replace(new[n - 1], text="\n".join(all_[len(had):]))] if len(all_) > len(had) else []
                new = [*new[:n - 1], ran[-1], *more, *new[n:]]
        if [str(c) for c in new[:n]] == [str(c) for c in ran]:
            return new[n:], done, rest
        return [], [], text

    def _about_last(self, prior: str, last: dict, job: Job) -> str:
        """For the model: what the words now refer to."""
        if job.how == "answer":
            return f'You worked on this and asked: "{job.asked}"{_after(last)}'
        back = last["undone"]
        if _undone(last) and _UNDID_WRONG.search(job.text):
            return self._put_back(back, job.text)
        what = f', to take back "{back["text"]}" ({journal_text(back["journal"])}),' if back else ""
        older = [f'"{h["text"]}"' for h in self._history if h is not last and h is not back and time.monotonic() - h.get("at", 0) < 300][-2:]
        if RESUME.match(job.text) and _ended(last) == _DONE and not back:
            return (f'The request before this one was "{prior}" and {_ended(last)}. Now the user says "go on", perhaps without having seen that it is finished. '
                    'Go on only if a piece of it is missing, or if it is of the kind that has a next piece (the next page, more of a text). '
                    'Make nothing they have not asked for: if nothing is missing reply only `say "已经做完了"`, in their language.')
        return (f'The request before this one was "{prior}"{what} and {_ended(last)}{_wrote(last)}. What the user says now refers to it'
                + (f" (or to an earlier one: {', '.join(older)})" if older else "") + ": fix, extend or finish what was done.")

    def _was_told(self) -> str:
        """The question they had answered a moment ago. The answers are given by another model call, and the one that does the work knew nothing of them: "谁的金额最高",
        "张敏", "把他那一行删掉", and it asked who that was."""
        qa = self.answers.told()
        return (f' A moment ago the user asked "{qa[0][:120]}" and you answered "{qa[1][:200]}". "he", "that one", "that number", "there" in the new task may mean what was named there: '
                "then take it from there and do not ask who or which is meant.") if qa else ""

    def _just_before(self) -> str:
        """For a request that stands by itself as far as the app can tell: the one before it. "新建一个文件夹叫素材", and then "里面再放个文档": without this
        the model saw a folder that is selected, and put it beside that one or asked which was meant. (Without the word about the window in front
        it asked at every second request that had nothing to do with the one before: "是当前的 Excel，还是刚才的记事本？")"""
        was = self._last
        if was is None or time.monotonic() - was["at"] > 300 or was["outcome"] != "done" or was["asked"] or _undone(was):
            return ""                              # (one that was stopped is not to come to life again by being spoken of)
        older = [f'"{h["text"]}"' for h in self._history if h is not was and h["outcome"] == "done" and not _undone(h) and time.monotonic() - h.get("at", 0) < 300][-2:]
        return (f' Just before this the user said "{_whole(was)}" and {_ended(was)}{_wrote(was)}' + (f"; earlier: {', '.join(older)}" if older else "")
                + '. Where the words of the new task point back to that ("in it", "that one", "the same"), they mean that. All others are about the window in front '
                  '("save it as X", "close it"): do not ask which of the two is meant. It is over all the same: do not do it again and do not finish it.')

    def _as_it_was(self) -> str:
        """For a sentence that may want the last change taken back, in words the app does not know: what that change was."""
        was = self._may_undo = next((h for h in reversed(self._history) if changed(h) and time.monotonic() - h["at"] < 600), None)
        if was is None:
            return ""
        if lost(was["journal"]) == "all":
            return f' The last thing you changed was "{was["text"]}", with these commands: {journal_text(was["journal"])}.{_LOST}'
        n = undo_count(was["journal"], guess=True)
        away = f" It was done in {P.window_title(was['hwnd'])!r}: `switch` there first." if was["hwnd"] and was["hwnd"] != self.executor.snap.hwnd and P.window_title(was["hwnd"]) else ""
        stood, whole = _stood(was)
        if whole and self._theirs(was):
            return (f' The last thing you changed was "{was["text"]}", with these commands: {journal_text(was["journal"])}.{stood} If the user wants that taken back:{away}{_BY_HAND} '
                    "If they mean something else, leave that alone.")
        return (f' The last thing you changed was "{was["text"]}", with these commands: {journal_text(was["journal"])}.{stood} If the user wants that taken back: `key ctrl+z` once '
                f"for each change it made{f' (about {n})' if n else ''}, then `look` and check that all of it is as it was before and nothing else went; `key ctrl+y` if you went "
                f"too far.{away}{_LOST if lost(was["journal"]) else ''}{_THEIRS if self._theirs(was) else ''} If they mean something else, leave that alone.")

    def _put_back(self, back: dict, text: str) -> str:
        return (f'The last thing you did was to take back "{back["text"]}" ({journal_text(back["journal"]) or "nothing was done"}). ' + (
                "The user says that this was too much: put back what should have stayed, with `key ctrl+y`, one at a time and with a `look` after each."
                if re.search(r"多|过头", text) else
                "The user did not want that: put it back, with `key ctrl+y` once for each change that was undone, then `look` and check that it is there again."))

    @staticmethod
    def _theirs(rec: dict) -> bool:
        """Has the person changed something there themselves since that request began?"""
        return bool(rec.get("mixed") or system.pressed_since(rec.get("began", inf) + system.STILL_ASKING, rec.get("places") or [0]))

    def _take_back(self, text: str) -> tuple[str, list[Command], str, str]:
        """Undo the last request: ("done", "unclear", "stopped", "fail", "nothing", or "" for the model to do it; commands; what is left
        for the model; what to tell it)."""
        ex, last = self.executor, self._last
        say = lambda got, t: (got, [Command("say", text=t)], "", "")  # noqa: E731
        ran = lambda h: f'"{h["text"]}" ({journal_text(h["journal"]) or "nothing was done"})'  # noqa: E731
        if _undone(last) and _UNDID_WRONG.search(text):
            return "", [], text, self._put_back(last["undone"], text)
        # One that changed nothing is what they mean while it is the last thing they said, unless it only was to tell them something.
        # What was sent stands before all that was done earlier, until they have heard so and ask for one step more.
        if _FURTHER.search(text):
            self._history = [h for h in self._history if not h.get("told")]
        undo = next((h for h in reversed(self._history) if h is last and not (h["read"] and not h["asked"]) or changed(h) or h["sent"]), None)
        if undo is None:
            return say("nothing", "没有可以回退的了")
        others = [h for h in self._history if h is not undo]
        if others and names_another(text, " ".join([undo["text"], journal_text(undo["journal"])])):
            return "", [], text, ("The user wants something taken back, and these words say what. The last requests, the newest at the end: "
                                  + "; ".join(map(ran, [*others, undo])) + ". `key ctrl+z` takes back the newest change first: if an older one is meant, put it "
                                  "right by hand and leave the others as they are. Then say what you took back." + (_LOST if any(lost(h["journal"]) for h in self._history) else ""))
        self._undoing = undo
        several = len(set(undo.get("places") or ())) > 1       # Undo only works on the window in front: each has to be gone to
        if undo.get("sent") and not several:
            undo["told"] = True
            return say("fail", "已经发出去了，撤销收不回来")
        gone = lost(undo["journal"])
        if gone == "all" and not several:
            undo["told"] = True
            return say("fail", "那一步没法撤销，收不回来了")
        if not changed(undo) and not undo.get("sent"):
            return say("nothing", "刚才那句没有改动什么，没有要回退的" if undo.get("outcome") == "done" and not undo["asked"] else "刚才那句还没有动手，没有要回退的")
        # (what they did in other programs since is none of what Undo finds there)
        theirs = lambda: self._theirs(undo)  # noqa: E731
        if not self._mine():
            return "stopped", [], "", ""
        if not ex.return_to(undo.get("hwnd") or 0, theirs()):
            return say("fail", "那一步所在的窗口已经不在了，没有撤销任何东西")
        n = undo_count(undo["journal"])
        got = "" if several or gone or theirs() else ex.undo(undo, n and n + undo.get("again", 0))
        if got == "stopped":
            return got, [], "", ""
        if got == "done":
            return say(got, "已回退上一步" + ("，但文件已经存过了，要再存一次" if saved(undo["journal"]) else ""))
        if got:
            return say(got, "按了撤销，但看不出是不是都退回去了，请看一眼")
        about, pressed = undo_count(undo["journal"], guess=True), undo.get("pressed", 0)
        stood, whole = _stood(undo)
        if whole and theirs() and not several:
            return "", [], text, (f'The request before this one was "{undo["text"]}". The user wants that request taken back. For it these commands were run: '
                                  f"{journal_text(undo['journal'])}.{stood}{_BY_HAND} Then say 已回退上一步 with the `say` command, and `done`.")
        return "", [], text, (
            f'The request before this one was "{undo["text"]}". '
            f"The user wants that request taken back. For it these commands were run: {journal_text(undo['journal'])}.{stood} "
            + ("What was sent stays sent: say so. " if undo.get("sent") else "")
            + (_LOST.lstrip() + " " if gone else "")
            + ("They were made in more than one window: `switch` to each and undo there only what was done there. " if several else
               f"That was about {about} change(s), and `key ctrl+z` was pressed {pressed} time(s) for it before the user stopped that: look first how much is left. "
               if about and pressed else f"That was about {about} change(s)" + (". " if theirs() else f": start with {about} × `key ctrl+z` in one reply. ") if about else
               "The app cannot tell whether any of them is a change that Undo takes back. ") +
            (_THEIRS.lstrip() + " " if theirs() else "") +
            "Undo exactly that and nothing else: `key ctrl+z` once for each change it made, then `look` and check "
            "that what it added is gone and the rest is as before; press `key ctrl+z` again if some of it is still "
            "there, `key ctrl+y` if you went too far. Then say 已回退上一步 with the `say` command, and `done`.")

    # ------------------------------------------------------------------ the planner
    def _model_loop(self, text: str, note: str = "", said: list[Job] | None = None) -> str:
        """The model plans and the executor acts until the task is over: done, fail, ask or stopped."""
        ex = self.executor
        if self.cfg.codex_paused:
            self.emit({"type": "say", "text": "Codex 已暂停，可说“恢复 Codex”。"})
            return "fail"
        if ex.dirty:
            if not ex.settled:
                ex.settle()
            ex.look()
        if ex.guide_only:
            note += " Guide only. Use point, or tap once to indicate the spot on the attached image. No actions."
        self._heard_only = self._heard_only and not ex.journal and not said
        if self._heard_only:
            note = "(heard)\n" + note.strip()
        early = self._use_ahead(text)
        if early:
            return self._plan(Talk(text, [early.message], ex.snap, note=note.strip(), ahead=early, blind=True))
        self.brain.begin_task()
        talk = Talk(text, [], ex.snap)
        talk.messages.append(self._user_msg(text, ex.snap, [*(said or []), *self._news()], note.strip()))
        return self._plan(talk)

    def _settles(self, job: Job) -> None:
        """Asked whether to save they have said what they want: not to save this one is not asked about once more."""
        if job.how == "answer" and limits.gives_up(job.asked, job.text):
            self.executor.yeses += [f"不保存「{name}」" for name in self.executor.unsaved(job.asked)]

    def _answered(self, talk: Talk, job: Job) -> str:
        """The reply to its question: the same task goes on, in the same conversation."""
        ex = self.executor
        ex.grace()
        ex.guide_only &= not _hands_on(job.text)
        self._heed(replace(job, text=limits.without_answer(job.asked, job.text)), whole=job.text)
        self._settles(job)
        was = next((h for h in [*self._history, self._last] if h and h.get("talk") is talk), None)
        self._on, self._undoing = was, was and was["undone"]       # its journal goes on, and is kept again when it ends
        if not self.brain.task:
            self.brain.begin_task()
        ex.look()
        note = f'You asked "{job.asked}" about "{_whole(was)}"{_after(was)}.' if was and AS_SAID.search(job.text) else ""
        talk.messages.append(self._user_msg(None, ex.snap, [job, *self._news()], note, before=None if talk.blind else talk.seen))
        talk.blind = False
        return self._plan(talk)

    def _news(self) -> list[Job]:
        """What was said since the last message to the model. From here on a correction goes to the model."""
        with self._lock:
            self._planning = True
            self.control.preempt = False
            said = [*self._additions, *([self._grown] if self._grown else [])]
            self._additions, self._grown = [], None
        return said

    def _plan(self, talk: Talk) -> str:
        outcome = "fail"
        self._from_model = True
        self._steps = 0
        try:
            outcome = self._rounds(talk)
        finally:
            if talk.ahead:                         # stopped before anybody read it
                talk.ahead.drop()
            if outcome == "ask":
                self._parked = talk
            else:
                self.brain.end_task()
        return outcome

    def _rounds(self, talk: Talk) -> str:
        ex = self.executor
        budget = min(2, self.cfg.max_steps) if ex.guide_only else self.cfg.max_steps
        recent: list[str] = []
        repeats = blanks = 0
        face: tuple = ()                           # what the window showed before its last reply
        known: set[str] = set()                    # and all that it showed before any of them
        spared = 0
        shown: set[tuple] = set()
        fewest: dict[str, int] = {}                # how little there was when it said this
        while self._steps < budget:
            if self.control.stop.is_set():
                return "stopped"
            talk.seen = ex.snap
            self._steps += 1
            self._declined = False
            ex.new_batch()
            self.emit({"type": "thinking", "step": self._steps, "picture": int(bool(talk.messages[-1].get("images")))})
            r = self._reply(talk)
            self.emit({"type": "log", "text": f"step {self._steps}: {self.brain.last_stats} -> {[*map(ex.as_shown, r.ran)]} [{r.status} {ex.as_shown(r.cmd)}]"
                       + (f" (not commands, left out: {r.prose[:4]})" if r.prose else "")})
            if self.control.stop.is_set() or r.status == "stopped" or r.status == "refused" and self._declined and not self.control.preempt:
                return "stopped"
            if r.status == "error":
                return "fail"
            with self._lock:
                more = bool(self._additions)       # something was said meanwhile: not finished after all
            if r.status == "pass" and not more:
                self._not_us(talk.task)
                return "pass"
            if r.status in ("fail", "ask") and not more:
                there = parse(r.cmd)
                self._execute(replace(there, op="say", text=r.note) if there and there.op == r.status else Command("say", text=r.note))
                if r.status == "ask":
                    self._open = Asked(r.note, time.monotonic())
                    # (should the thread be lost before the answer comes, the next one is told from here)
                    talk.messages.append({"role": "assistant", "content": "\n".join([*r.ran, r.cmd])})
                return r.status
            # a complete answer without a trailing done doesn't need another round-trip
            told = r.ran and not r.status and all(line.startswith(("say ", "point ")) for line in r.ran)
            if (r.status == "done" or told) and not more:
                why = ex.may_finish()
                if not why:
                    return "done"
                r.cmd, r.note = "done", failed(len(r.ran) + 1, "done", why)
            if not r.ran and not r.status and not more:
                blanks += not talk.blind           # nothing in it could be read: ask once more
                if blanks <= 1:
                    continue
                self.emit({"type": "say", "text": "没听明白，换个说法试试"})
                return "fail"
            # the same reply again, or two replies taking turns (open, close, open, close): going in circles
            # (paging through something says the same thing many times and is no circle)
            batch = "\n".join([*r.ran, *([r.cmd] if r.cmd else [])])
            before, face = face, (talk.seen.title, *((e.name, e.value) for e in talk.seen.elements if e.zone != "taskbar"))
            title, *rest = (_TICKS.sub("", str(x)) for x in face)
            new = {title, *rest} - known
            paging = _PAGING.match(batch) or _STEPS.match(batch) and (new or not _PUTS_IN.search(batch))
            loading = batch == "look" and face != before and recent.count(batch) < 4       # (to look again at what is still coming is none either)
            circling = not paging and not more and not loading and (batch in recent[-1:] or recent.count(batch) >= 2)
            # ("the next one", said for each of twenty pictures: every time there was something it had not seen before. What puts something in is
            # there twice all the same, and where next to nothing is new, a number that counts, a circle is hidden only for so long)
            fewer = len(face) < fewest.setdefault(batch, len(face))        # one by one they are closed, deleted: that comes to an end by itself
            fewest[batch] = min(fewest[batch], len(face))
            still = face if _WAITS.fullmatch(batch) else tuple(_CLOCK.sub("", str(x)) for x in face)
            goes_on = batch in recent[-1:] and still not in shown         # a figure goes up: it waits for a copy, makes the page larger
            shown |= {face, still}
            much = title in new or len(new) > 2 or fewer or bool(new and _NEXT.match(batch))
            if circling and (new or fewer or goes_on) and not _PUTS_IN.search(batch) and (much or spared < 8):
                circling, spared = False, spared + (not much)
            known |= new
            if not ex.scrolled:                    # (else it is their scrolling that it has to say so again for)
                repeats = repeats + 1 if circling else 0
                recent = (recent + [batch])[-12:] if not talk.blind else []        # (a first look at what it has not been shown yet is no step in a circle)
            if repeats >= 2 or repeats and batch in ("see", "look"):
                self.emit({"type": "say", "text": "卡住了，先停在这里"})
                return "fail"
            if ex.dirty and not ex.settled:
                ex.settle()
            ex.look()
            news = self._news()
            if system.stranger and ex.uninvited(talk.seen) and not news:       # (said since: in the window that is in front)
                ex.snap = system.stranger(ex.snap)
            talk.messages.append({"role": "assistant", "content": "\n".join(r.ran)})
            talk.messages.append(self._user_msg(None, ex.snap, news, "\n".join([*r.remarks, *([r.note] if r.note else [])]),
                                                before=None if talk.blind else talk.seen))
            talk.blind = False
            self._trim(talk.messages)
        self.emit({"type": "say", "text": "步骤太多，先停在这里"})
        return "fail"

    def _reply(self, talk: Talk) -> Reply:
        """One reply of the model, carried out while it is still being written."""
        r = Reply()
        for again in (True, False):
            try:
                self._read(talk, r)
            except Exception as e:  # noqa: BLE001
                if self.control.stop.is_set():
                    r.status = "stopped"
                elif self.control.preempt:         # a correction closes the stream on purpose
                    r.status = "preempted"
                elif again and not r.read and (isinstance(e, TimeoutError) or talk.blind):
                    self.emit({"type": "log", "text": "no reply in time, asking once more"})
                    continue                       # nothing was run, so nothing can happen twice
                elif r.read and not talk.broken:
                    talk.broken = True             # half a plan was run: the rest has to be made from what is there now
                    r.status, r.note = "broken", "The connection was lost there. Go on from what is on the screen now."
                else:
                    self.emit({"type": "error", "text": str(e) if isinstance(e, CodexError) else "模型没有回应，先停在这里。" if isinstance(e, TimeoutError)
                               else f"model error: {e}"})
                    r.status = "error"
            break
        while self._undecided:                     # a stop clears it
            time.sleep(0.01)
        with self._lock:
            if self._steering:                     # accepted, but the reply was over before the new plan came
                self._additions.insert(0, self._steering)
                self._steering = None
        return r

    def _read(self, talk: Talk, r: Reply) -> None:
        plan = 0                                   # how often this reply has been corrected
        early, talk.ahead = talk.ahead, None
        if talk.blind and early is None:           # nothing came of what was asked ahead: now with the screen
            talk.messages[:] = [self._user_msg(talk.task, self.executor.snap, None, talk.note)]
            talk.blind = False
        gen = early.lines(self._unwanted) if early else self.brain.live(talk.messages, cancelled=self._unwanted)
        lines = whole_commands(gen)
        with self._lock:
            self._streaming = True
        ahead: list[str] = []                      # lines that were read before their turn
        try:
            while not r.status:
                line = ahead.pop(0) if ahead else self._next_line(lines)
                if line is None:
                    break
                r.read += 1
                self.brain.not_run(len(ahead))
                if self.brain.last_stats.get("steered", 0) != plan:
                    plan += 1
                    self._new_plan(talk, r)
                c = parse(system.heard(line))
                if c is None and self._heard_only and not r.ran and self._steps == 1 and line.strip().lower().strip("`.") == "pass":
                    r.status = r.cmd = "pass"
                    break
                if c is None:
                    if malformed(line):            # to go on would run the plan with a step missing
                        r.status, r.cmd = "malformed", line.strip()
                        r.note = failed(len(r.ran) + 1, r.cmd, "this line could not be read as a command")
                    elif line.strip():
                        r.prose.append(line.strip()[:50])
                    continue
                if c.op == "heard":                # shown, and no more: what they allowed is judged by their own words (Executor.words)
                    if not r.ran and _LETTERS.sub("", c.text).lower() not in _LETTERS.sub("", talk.task or "").lower():
                        self.emit({"type": "heard", "text": c.text.strip(), "source": "put right"})
                    continue
                if c.op == "confirm" and c.mode == "pay" and not self._see_ahead(ahead, lines, plan):
                    continue                       # they have put it right meanwhile
                self._running = str(c)
                out = self._execute(c, [x for x in (parse(system.heard(line)) for line in ahead) if x])
                self._running = ""
                if out.ok:
                    r.ran.append(str(c))
                    if out.note:
                        r.remarks.append(f"`{c}`: {out.note}")
                else:
                    r.note = r.note or self._report(len(r.ran) + 1, c, out)
                    if out.status == "unproved":   # it was run, and the model must not think that it was not
                        r.ran.append(str(c))
                    if out.status == "stopped" or self._steering is None:
                        r.status, r.cmd = out.status, str(c)
                    # else a correction is on its way into this plan: the next line belongs to the new one
        finally:
            with self._lock:
                self._streaming = False
            gen.close()

    def _see_ahead(self, ahead: list[str], lines, plan: int) -> bool:
        """Read on to the button that a payment is about: the price on it belongs into the question. False: the plan is another one by now."""
        while len(ahead) < 4 and not any(x and x.op in (*CLICKS, "turn", "key", "drag") and not x.maybe for x in (parse(system.heard(line)) for line in ahead)):
            self.brain.not_run(1 + len(ahead))     # (a correction that comes now has to know that nobody has been asked)
            line = self._next_line(lines)
            if self.brain.last_stats.get("steered", 0) != plan:
                ahead[:] = [line] if line is not None else []
                return False
            if line is None:
                break
            ahead.append(line)
        self.brain.not_run(1 + len(ahead))
        return True

    def _next_line(self, lines) -> str | None:
        waited = time.perf_counter()
        self._waiting_since = time.monotonic()
        self._waiting_model = True
        try:
            return next(lines, None)
        finally:
            self._waiting_model = False
            self.executor.clock["model"] += time.perf_counter() - waited

    def _unwanted(self) -> bool:
        self.executor.mark_hold()
        return self.control.stop.is_set() or self.control.preempt and self._steering is None

    def _new_plan(self, talk: Talk, r: Reply) -> None:
        """The model has taken up a correction: from here on its lines are the new plan."""
        with self._lock:
            job, self._steering = self._steering, None
            self.control.preempt = any(j.how in _URGENT for j in self._additions)      # one more has come since
        talk.messages += [{"role": "assistant", "content": "\n".join(r.ran)},
                          {"role": "user", "content": job.line() if job else ""}]
        r.ran, r.prose, r.remarks, r.note = [], [], [], ""

    def _report(self, n: int, c: Command, out: Outcome) -> str:
        """For the model: why its reply was not carried out to the end."""
        if out.status in ("done", "fail", "ask"):
            return out.note
        if out.status == "preempted":
            return f"`{c}` was cut off and may be half done."
        if out.status == "stale":
            return out.note or ("" if c.op in ("look", "see") else f"`{c}` was not run: the user has been using the computer. This is how it looks now.")
        if out.status == "unproved":
            return unproved(n, self._named(c), out.note)
        return failed(n, self._named(c), out.note or out.status, [x if isinstance(x, str) else x.line() for x in out.candidates])

    def _named(self, c: Command) -> str:
        """The app's own commands often have only a number, which says nothing to the model."""
        e = self.executor.base.by_id(c.target) if self.executor.base and c.target is not None and not c.name else None
        return str(replace(c, name=e.name) if e else c)
