"""Local Codex App Server adapter. Only Codex owns its ChatGPT sign-in.

One app-server subprocess, private stdio, isolated threads: one per desktop task, one per
run of questions. No local tools, MCP, workspace environment, credentials or agent hooks
are needed by the model. The action parser receives whole planner lines as they are
written, never QA text, commentary or half a line.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .commands import whole_commands
from . import system
from .config import APP, BUNDLED_CODEX, DATA, DEFAULT_MODEL, EFFORT, INSTALLED, MODEL_ID, write_json

# The widget can change the selection while the assistant is off, without
# starting Codex. Cache just IDs, never account information or model prompts.
MODEL_CACHE = DATA / "codex-models.json"
STARTER_MODELS = (DEFAULT_MODEL, "gpt-6.1-terra")
# app-server normalizes the "fast" request to "priority" on some releases.
FAST_TIERS = frozenset(("fast", "priority"))

IDLE_S = 10.0           # nothing at all from Codex for this long: it is stuck
TOTAL_S = 120.0         # one reply, however long; the caller's own time on its lines is not counted
INTERRUPT_S = 0.5       # an interrupt is normally confirmed in a millisecond or two
SPARE_S = 600.0         # a spare thread older than this is replaced: its connection may be gone
TOOLS = {"commandExecution", "mcpToolCall", "dynamicToolCall", "collabAgentToolCall",
         "webSearch", "fileChange", "imageGeneration", "imageView"}


def offers_fast(item: dict) -> bool:
    tiers = item.get("serviceTiers") or ()
    if tiers:
        return any(isinstance(t, dict) and t.get("id") in FAST_TIERS for t in tiers)
    # Older Codex clients expose only a list of speed aliases.
    return any(t in FAST_TIERS for t in item.get("additionalSpeedTiers") or () if isinstance(t, str))


def cached_models() -> tuple[str, ...]:
    try:
        ids = json.loads(MODEL_CACHE.read_text("utf-8"))
        if isinstance(ids, list) and ids and all(isinstance(x, str) and MODEL_ID.fullmatch(x) for x in ids):
            return tuple(dict.fromkeys(ids))
    except (OSError, ValueError):
        pass
    return STARTER_MODELS


def model_name(model: str) -> str:
    match = re.fullmatch(r"gpt-([\d.]+)-([\w]+)", model)
    return f"GPT-{match[1]} {match[2].title()}" if match else model


def visible_line(line: str, hidden: bool) -> tuple[str, bool]:
    """Never parse reasoning blocks as desktop commands."""
    if not hidden and not line.lstrip().lower().startswith(("<think>", "<thinking>", "<analysis>")):
        return line.strip(), False
    parts = re.split(r"(?i)(</?(?:think|thinking|analysis)>)", line)
    shown = []
    for i, part in enumerate(parts):
        if i % 2:
            hidden = not part.startswith("</")
        elif not hidden:
            shown.append(part)
    return "".join(shown).strip(), hidden


class CodexError(RuntimeError):
    """Safe for the UI. Never include server errors, raw prompts or account details."""


class SignInRequired(CodexError):
    """No usable ChatGPT session in the user's Codex profile."""


class _Breach(CodexError):
    """Codex left the isolation it was started with. That process is not used again."""


class _Cancelled(Exception):
    pass


class _Lines:
    """Cut a message into lines while it arrives, leaving out reasoning blocks. Yields lists:
    one line each, except that the lines of one quoted string stay together. Otherwise a reply
    that is stopped or corrected in the middle would leave the caller with half a text to type."""

    def __init__(self):
        self.rest, self.hidden, self.block = "", False, []

    def feed(self, text, last=False):
        *whole, self.rest = (self.rest + text).split("\n")
        if last:
            whole, self.rest = [*whole, self.rest], ""
        for raw in whole:
            line, self.hidden = visible_line(raw, self.hidden)
            if line == raw.strip() and not self.hidden:
                line = raw.rstrip("\r")            # a row of a table may begin with a tab, an empty cell
            if line.strip() or (self.block and not self.hidden):
                self.block.append(line)
                if list(whole_commands([*self.block, ""]))[-1] == "":     # else the quote is still open
                    yield self.block
                    self.block = []
        if last and self.block:
            yield self.block


def _carried_out(lines) -> str:
    """A thread remembers what the model wrote, not how much of it was run."""
    if not lines:
        return "Nothing of your last reply was carried out."
    return "Only these lines of your last reply were carried out, the rest was dropped:\n" + "\n".join(lines)


def executable(preferred=""):
    if INSTALLED and not APP:
        return str(BUNDLED_CODEX) if BUNDLED_CODEX.is_file() else ""
    if preferred and Path(preferred).is_file():
        return str(Path(preferred).resolve())
    found = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if found:
        return found
    for path in system.CODEX:
        if os.path.isfile(path):
            return path
    if os.name == "nt" and os.environ.get("APPDATA"):
        npm = Path(os.environ["APPDATA"]) / "npm/node_modules/@openai/codex"
        # Explorer may not have the PATH provided to a Codex shell.
        for root in (npm / "node_modules/@openai", npm):
            for path in root.glob("**/vendor/*/bin/codex.exe"):
                if path.is_file():
                    return str(path)
    return ""


def _reader(pipe, route):
    try:
        for line in pipe:
            try:
                value = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(value, dict):
                route(value)
    except (OSError, ValueError):
        pass
    finally:
        route(None)


@dataclass(eq=False)
class _Thread:
    server: _Server
    id: str
    key: tuple                    # model, prompt and whether Fast was asked for when it was started
    tier: str                     # the tier the server says it uses
    born: float = field(default_factory=time.monotonic)
    total: dict = field(default_factory=dict)     # running token counts of the whole thread
    size: int = 0                 # tokens in its context, and how many fit
    window: int = 0


class _Turn:
    """What one turn has received. The reader files events here by thread, and `_Server.lines`
    drops those of another turn, so nothing of a cancelled reply can get into a later one."""

    def __init__(self, thread):
        self.thread = thread
        self.id = ""
        self.start = None                 # where the reply to turn/start arrives
        self.events = queue.Queue()       # (arrival, event), None once the connection is gone
        self.heard = 0.0                  # when the last event arrived
        self.done = False                 # the server has ended it
        self.said: list[str] = []         # lines handed to the caller, who may have run them
        self.unrun = 0                    # so many of the last of these it has only read so far
        self.taken = False                # the caller has been given the whole reply
        self.gate = threading.Lock()      # orders `said` against a steer from another thread
        self.steer = ""                   # a correction that the model has not begun to answer yet
        self.settled = threading.Event()  # cleared while it is not known whether a steer was accepted
        self.settled.set()


class _Server:
    """JSON-RPC over stdio. Several threads may wait at once, each for its own reply or turn."""

    def __init__(self, exe, check, browser=None):
        if not exe:
            raise CodexError("找不到 Codex，请检查 Codex 安装。")
        DATA.mkdir(exist_ok=True, parents=True)
        self.temp = tempfile.TemporaryDirectory(dir=system.WORK or DATA, prefix="codex-", ignore_cleanup_errors=True)
        self.work = self.temp.name
        self.queue = queue.Queue()            # sign-in results, the only events outside a turn that matter
        self.efforts: set[tuple[str, str]] = set()        # what the models of this account offer
        self.replies: dict[int, queue.Queue] = {}
        self.turns: dict[str, _Turn] = {}     # the running turn of each thread
        self.users = 0                        # how many replies are asked for over it at this moment
        self.writing = threading.Lock()
        self.dead = False
        self.seq = 0
        self.proc = None
        args = [exe, "app-server", "--listen", "stdio://", "--log-dir", self.work]
        for override in ('web_search="disabled"', 'features.shell_tool=false', 'features.apps=false',
                         'features.multi_agent=false', 'features.memories=false'):
            args += ["-c", override]
        env = {k: v for k, v in os.environ.items()
               if not k.upper().endswith(("_API_KEY", "_CLOUD_KEY", "_CLOUD_BASE", "_BASE_URL"))}
        env["RUST_LOG"] = "error"
        try:
            self.proc = subprocess.Popen(
                args, cwd=self.work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            threading.Thread(target=_reader, args=(self.proc.stdout, self.route),
                             name="codex-stdio", daemon=True).start()
            self.rpc("initialize", {"clientInfo": {"name": "spacedive", "title": "spacedive", "version": "1.0"},
                                    "capabilities": {"experimentalApi": True}}, check)
            self.send({"method": "initialized", "params": {}})
            if not self.signed_in(check):
                if browser is None:
                    raise SignInRequired("请先用 ChatGPT 登录本机 Codex。")
                self.login(browser, check)
        except BaseException:
            self.close(force=True)
            raise

    def signed_in(self, check):
        auth = self.rpc("account/read", {"refreshToken": False}, check)
        return (auth.get("account") or {}).get("type") == "chatgpt"

    def login(self, browser, check):
        """Codex owns OAuth, the loopback listener and token storage."""
        from urllib.parse import urlsplit

        reply = self.rpc("account/login/start", {"type": "chatgpt"}, check)
        url, login_id = reply.get("authUrl", ""), reply.get("loginId")
        parts = urlsplit(url)
        if (reply.get("type") != "chatgpt" or not login_id or parts.scheme != "https"
                or parts.netloc.lower() not in {"auth.openai.com", "chatgpt.com", "auth.chatgpt.com"}):
            raise CodexError("没有收到有效的 Codex 登录地址，请重试。")
        browser(url)
        while True:
            msg = self.receive(check)
            if msg.get("method") != "account/login/completed":
                continue
            result = msg.get("params") or {}
            if result.get("loginId") != login_id:
                continue
            if not result.get("success") or not self.signed_in(check):
                raise SignInRequired("登录没有完成，请重新登录 Codex。")
            return

    def route(self, event):
        """On the reader thread: file an event with whoever waits for it, or drop it."""
        if event is None:
            self.dead = True
            for box in [self.queue, *list(self.replies.values()), *[t.events for t in list(self.turns.values())]]:
                box.put(None)
            return
        if "method" not in event:
            reply = self.replies.pop(event.get("id"), None)
            if reply:                              # else its caller has given up
                reply.put(event)
            return
        now = time.perf_counter()
        turn = self.turns.get((event.get("params") or {}).get("threadId"))
        turns = [turn] if turn else []
        if "id" in event:                          # a request to us: no tool is on offer
            turns = turns or list(self.turns.values())
            try:
                self.send({"id": event["id"], "error": {"code": -32601, "message": "Tools unavailable"}})
            except (OSError, ValueError):
                pass
        elif event["method"] == "account/login/completed":
            self.queue.put(event)
        for turn in turns:
            turn.heard = now
            turn.events.put((now, event))

    def send(self, obj):
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self.writing:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def receive(self, check, source=None):
        while True:
            check()
            try:
                event = (source or self.queue).get(timeout=0.04)
            except queue.Empty:
                continue
            if event is None:
                raise CodexError("Codex 连接已断开，请检查登录后重试。")
            return event

    def call(self, method, params):
        """Send a request. Its reply arrives in the queue returned."""
        reply = queue.Queue()
        with self.writing:
            self.seq += 1
            seq = self.seq
        self.replies[seq] = reply
        if self.dead:
            reply.put(None)
        self.send({"id": seq, "method": method, "params": params})
        return reply

    def result(self, reply, check):
        msg = self.receive(check, reply)
        if "error" in msg:
            raise CodexError("Codex 请求失败，请检查登录、模型权限和客户端版本。")
        return msg["result"]

    def rpc(self, method, params, check):
        check()
        return self.result(self.call(method, params), check)

    def models(self, check, *, fast_models: set[str] | None = None) -> tuple[str, ...]:
        choices, offered = [], set()
        cursor = None
        while True:
            result = self.rpc("model/list", {"includeHidden": False, "limit": 100, "cursor": cursor}, check)
            for item in result["data"]:
                name = item.get("model", "")
                efforts = {e["reasoningEffort"] for e in item.get("supportedReasoningEfforts", ())}
                if (not item.get("hidden") and MODEL_ID.fullmatch(name) and EFFORT in efforts
                        and {"text", "image"}.issubset(item.get("inputModalities", ()))):
                    choices.append(name)
                    offered |= {(name, e) for e in efforts}
                    if fast_models is not None and offers_fast(item):
                        fast_models.add(name)
            cursor = result.get("nextCursor")
            if not cursor:
                break
        self.efforts = offered
        if not choices:
            raise CodexError("Codex 未列出支持看图和 low 的模型，请检查登录。")
        return tuple(dict.fromkeys([m for m in STARTER_MODELS if m in choices] + choices))

    def start(self, model, instructions, fast, check) -> _Thread:
        first, sep, rest = instructions.partition("\n")
        if not rest:
            first, sep, rest = instructions.partition("。")
        if not rest:
            first, rest = "Respond to the provided input only.", instructions
        data = self.rpc("thread/start", {
            "model": model, "modelProvider": "openai", "allowProviderModelFallback": False,
            "serviceTier": "fast" if fast else "default",      # always said: the person's own Codex setting may be another
            "cwd": self.work, "approvalPolicy": "never", "sandbox": "read-only", "ephemeral": True,
            "baseInstructions": first + sep, "developerInstructions": rest,
            "isolatedDynamicTools": True, "dynamicTools": [], "environments": [],
            "config": {"model_reasoning_effort": EFFORT, "web_search": "disabled", "project_doc_max_bytes": 0},
            "personality": "none",
        }, check)
        if (data.get("model") != model or data.get("modelProvider") != "openai"
                or data.get("reasoningEffort") != EFFORT or not data["thread"].get("ephemeral")
                or data["sandbox"].get("type") != "readOnly"):
            raise CodexError("Codex 返回的模型、推理强度或隔离设置不匹配，已停止。")
        if data.get("serviceTier") not in (FAST_TIERS if fast else (None, "default")):
            # Checked before the question or any picture of the desktop is sent.
            raise CodexError("Codex 返回的速度档与选择不符，已停止。请刷新模型列表或关闭 Fast。")
        return _Thread(self, data["thread"]["id"], (model, instructions, fast), data.get("serviceTier") or "")

    @staticmethod
    def _cleared(text, pictures=(), mime=""):
        try:
            return system.outgoing(system.told(text), pictures, mime)
        except RuntimeError as e:                  # it holds something that must stay on this machine
            raise CodexError(str(e)) from None

    def begin(self, turn, msg):
        mime = msg.get("image_mime", "image/jpeg")
        inputs = [{"type": "text", "text": self._cleared(msg["content"], msg.get("images", ()), mime)}]
        if mime not in ("image/jpeg", "image/png"):
            raise CodexError("不支持的截图格式。")
        inputs.extend({"type": "image", "url": f"data:{mime};base64,{b}"} for b in msg.get("images", ()))
        self.turns[turn.thread.id] = turn
        turn.start = self.call("turn/start", {"threadId": turn.thread.id, "input": inputs,
                                              "model": turn.thread.key[0],
                                              "effort": msg["effort"] if (turn.thread.key[0], msg.get("effort")) in self.efforts else EFFORT})

    def leave(self, turn):
        if self.turns.get(turn.thread.id) is turn:
            del self.turns[turn.thread.id]

    def lines(self, turn, check, started, stats, *, live=True, preview=None):
        """The reply, as lists of lines (see _Lines), while the model is still writing it.

        A line is complete at its line break; the last one only when the turn has completed, so
        `done` never comes from a turn that failed. A line handed out may have been run already:
        a later version of the message that says something else is an error, not a correction.
        With live=False (answers) nothing is handed out before the end."""
        try:
            turn.id = self.result(turn.start, check)["turn"]["id"]
        except CodexError:
            turn.done = not self.dead              # refused, so there is nothing to interrupt
            raise
        before = dict(turn.thread.total)
        asides = set()                             # messages that are not the answer
        current, text, count = None, _Lines(), 0
        reply = partial = ""

        def new(blocks):
            """Those not handed out yet. A retry or the final text starts again from the top."""
            nonlocal count
            for block in blocks:
                line = "\n".join(block)
                count += 1
                if count > len(turn.said):
                    check()
                    if self._hand_out(turn, line, check):
                        stats.setdefault("first_line_s", round(at - started, 3))
                        yield block
                elif turn.said[count - 1].strip() != line.strip():
                    raise CodexError("Codex 改动了已经给出的步骤，已停止。")

        while True:
            at, event = self.receive(check, turn.events)
            kind, p = event["method"], event.get("params") or {}
            if "id" in event:
                raise _Breach("Codex 请求了未开放的工具，已停止。")
            owner = p.get("turnId") or (p.get("turn") or {}).get("id")
            if owner and owner != turn.id:
                continue                           # late, from a turn that was cancelled
            item = p.get("item") or {}
            if kind == "model/rerouted":
                raise _Breach("Codex 尝试改用其他模型，本次已取消。")
            if kind == "item/started" and item.get("type") in TOOLS:
                raise _Breach("Codex 工具未开放，本次已取消。")
            if not owner:
                continue
            if kind == "item/started":
                if item.get("type") == "userMessage" and turn.steer and item.get("clientId") == turn.steer:
                    # From here on the model answers the correction, in a new message.
                    with turn.gate:
                        turn.steer = ""
                        turn.said, turn.unrun = [], 0
                    current, reply = None, ""
                    stats["steered"] = stats.get("steered", 0) + 1     # live()'s caller sees where the new plan begins
                elif item.get("phase") not in (None, "final_answer"):
                    asides.add(item.get("id"))
            elif kind == "item/agentMessage/delta" and p.get("itemId") not in asides:
                stats.setdefault("first_token_s", round(at - started, 3))
                if p.get("itemId") != current:
                    # What was left of an earlier message is half a line that will never be finished.
                    current, text, count, partial = p.get("itemId"), _Lines(), 0, ""
                if preview:
                    partial = (partial + p["delta"])[:350]
                    # The final text is filtered line by line. Avoid showing incomplete
                    # tagged blocks while deltas are still arriving.
                    if not partial.lstrip().startswith("<"):
                        preview(partial.strip())
                if live:
                    yield from new(text.feed(p["delta"]))
            elif kind == "item/completed":
                if item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                    reply = item.get("text", "")
            elif kind == "thread/tokenUsage/updated":
                usage = p["tokenUsage"]
                total = turn.thread.total = usage["total"]
                turn.thread.size = usage["last"]["inputTokens"]
                turn.thread.window = usage.get("modelContextWindow") or 0
                # A difference of totals: an interrupted turn reports the previous turn's numbers again.
                for name, key in (("prompt_tokens", "inputTokens"), ("cached_tokens", "cachedInputTokens"),
                                  ("out_tokens", "outputTokens"), ("reasoning_tokens", "reasoningOutputTokens")):
                    stats[name] = total.get(key, 0) - before.get(key, 0)
            elif kind == "turn/completed":
                self._settle(turn, check)
                with turn.gate:
                    turn.done = True
                stats["total_s"] = round(at - started, 3)
                if p["turn"].get("status") != "completed":
                    raise CodexError("Codex 未完成回答，请检查登录或用量。")
                if turn.steer:
                    raise CodexError("Codex 没有回应刚才的更正，请重试。")
                if not reply.strip():
                    reply = "\n".join(i["text"] for i in p["turn"].get("items", [])
                                      if i["type"] == "agentMessage" and i.get("phase") != "commentary")
                if not reply.strip():
                    raise CodexError("Codex 没有返回文字，请重试。")
                whole = list(_Lines().feed(reply, last=True))
                if len(whole) < len(turn.said):
                    raise CodexError("Codex 改动了已经给出的步骤，已停止。")
                count = 0
                for block in new(whole):
                    turn.taken = count == len(whole)
                    yield block
                turn.taken = True
                return

    @staticmethod
    def _settle(turn, check):
        while not turn.settled.wait(0.04):
            check()

    def _hand_out(self, turn, line, check) -> bool:
        """Record a line before the caller gets it. After an accepted steer the old plan is void."""
        while True:
            self._settle(turn, check)
            with turn.gate:
                if turn.settled.is_set():
                    if turn.steer:
                        return False
                    turn.said.append(line)
                    return True

    def steer(self, turn, text) -> bool:
        """Correct a running turn. Once this returns True only the new plan is handed out."""
        with turn.gate:
            if turn.done or not turn.id or turn.steer:
                return False
            turn.settled.clear()                   # no line may slip out between `said` and the reply
            turn.steer = f"steer-{time.monotonic_ns()}"
            said = turn.said[:len(turn.said) - turn.unrun]
        deadline = time.monotonic() + 1

        def check():
            if time.monotonic() >= deadline:
                raise TimeoutError

        try:
            self.rpc("turn/steer", {
                "threadId": turn.thread.id, "expectedTurnId": turn.id, "clientUserMessageId": turn.steer,
                "input": [{"type": "text", "text": f"{self._cleared(text)}\n\n{self._cleared(_carried_out(said))}\n"
                           "Do not repeat those. Reply with the commands that are still to be run."}],
            }, check)
            return True
        except CodexError:
            turn.steer = ""                        # refused, mostly because the reply was complete already
            return False
        except (TimeoutError, OSError, ValueError):
            turn.events.put(None)                  # it may or may not have been applied: end this turn
            return False
        finally:
            turn.settled.set()

    def interrupt(self, turn) -> bool:
        """End a turn but keep the connection. False if the server does not confirm in time."""
        deadline = time.monotonic() + INTERRUPT_S

        def check():
            if self.dead or time.monotonic() >= deadline:
                raise TimeoutError

        try:
            turn.id = turn.id or self.result(turn.start, check)["turn"]["id"]
            # An error reply only means that the turn has just ended by itself.
            self.call("turn/interrupt", {"threadId": turn.thread.id, "turnId": turn.id})
            while True:
                _, event = self.receive(check, turn.events)
                if event["method"] == "turn/completed" and event["params"]["turn"]["id"] == turn.id:
                    turn.done = True
                    return True
        except (CodexError, TimeoutError, OSError, ValueError):
            return False

    def close(self, force=False):
        p = self.proc
        if p:
            if force and p.poll() is None:
                p.terminate()
            try:
                p.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                p.wait(timeout=0.65)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
            p.stdout.close()
        self.temp.cleanup()


class _Task:
    """One errand of the planner: every step of it goes on in the same thread."""

    def __init__(self):
        self.thread = None        # None before the first step and while a step is running
        self.cut = None           # lines that were run of a reply that was not used to its end
        self.used = False
        self.over = False


class CodexRuntime:
    """Keep the process warm. Never mix read-only answers and action plans.

    The lock is held to set a request up and to put its thread away, never while a reply is
    streaming: a plan is carried out during its stream, and a question must not wait for that."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.models = cached_models()
        self.fast_models: frozenset[str] = frozenset()
        self.verified = False
        self.met = False                      # has connected once, so a spare may be started unasked
        self.exe = executable(cfg.codex_exe)
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.server = None
        self.brains = {}                      # planner, answers and second looks, whose prompts get a spare thread
        self.spares: dict[object, _Thread] = {}
        # The questions' thread. It is taken out while it answers, so nothing can expire or reuse it.
        self.thread = None
        self.chain = None                     # the answering thread that a follow-up may continue
        self.timer = None
        self.scope = None
        self.count = 0
        self.expires = 0
        self.generation = 0

    @property
    def model(self):
        return self.cfg.codex_model

    @property
    def fast(self):
        """Fast is a wish: it is asked for only where the model list says that this model has it."""
        return self.cfg.codex_fast and self.model in self.fast_models

    def supports_fast(self, model: str) -> bool | None:
        """None: not known, the model list has not been read on this connection."""
        return model in self.fast_models if self.verified else None

    def _refresh(self, check):
        fast_models: set[str] = set()
        self.models = self.server.models(check, fast_models=fast_models)
        self.fast_models = frozenset(fast_models)
        self.verified = self.met = True
        try:
            write_json(MODEL_CACHE, self.models)
        except OSError:
            pass  # The live list is still usable in this process.

    def _connect(self, check, browser=None):
        check()
        if self.server is not None and (self.server.dead or self.server.proc.poll() is not None):
            self._disconnect()
        if self.server is None:
            self.server = _Server(self.exe, check, browser)
        check()

    def _disconnect(self):
        if self.timer:
            self.timer.cancel()
        self.verified = False
        self.thread = self.chain = self.scope = self.timer = None
        self.spares = {}
        server, self.server = self.server, None
        if server:
            server.close(force=True)

    def _give_up(self):
        """Something could not be set up or put away. The connection is not built on any more, unless a reply is coming over it: a plan
        that is being carried out does not end because a question beside it got no answer."""
        if self.server is None or not self.server.users:
            self._disconnect()

    def _drop(self, thread):
        """Let the server forget a thread, or end the server."""
        if thread is None or thread.server is not self.server:
            return
        deadline = time.monotonic() + 1

        def check():
            if time.monotonic() >= deadline or self.closed.is_set():
                raise TimeoutError

        try:
            self.server.rpc("thread/unsubscribe", {"threadId": thread.id}, check)
        except Exception:
            self._give_up()

    def _expire(self, target):
        with self.lock:
            if self.thread is target and not self.closed.is_set():
                self.thread = None
                self._drop(target)

    def forget(self):
        self.generation += 1
        self.chain = None
        target = self.thread
        if target:
            threading.Thread(target=self._expire, args=(target,), daemon=True).start()

    def close(self):
        self.closed.set()
        if not self.lock.acquire(timeout=0.25):
            # Break a blocked pipe write in our own isolated child only.
            server = self.server
            if server and server.proc.poll() is None:
                server.proc.terminate()
            if not self.lock.acquire(timeout=1.0):
                return
        try:
            self._disconnect()
        finally:
            self.lock.release()

    def refresh(self, *, browser=None):
        """Discover compatible account models off the GUI thread, without a turn."""
        deadline = time.monotonic() + (300 if browser else 12)

        def check():
            if self.closed.is_set() or self.cfg.codex_paused or time.monotonic() >= deadline:
                raise TimeoutError

        if not self.lock.acquire(timeout=0.5):
            raise CodexError("Codex 正在回答，请稍后刷新。")
        try:
            self._connect(check, browser)
            self._refresh(check)
        except Exception:
            self._disconnect()
            raise
        finally:
            self.lock.release()
        for brain in self.brains.values():
            if not brain.apart:
                brain.prepare()
        return self.models

    def prepare(self, brain, done=None):
        """Have a thread ready for the next request, off this thread. Opening one lets Codex warm up
        its connection and the prompt, which a turn sent right behind thread/start does not wait for.
        Cheap to call often. `done` is a finished task to put away first."""
        if self.met and not self.closed.is_set() and (done or not self._ready(brain)):
            threading.Thread(target=self._prepare, args=(brain, done), daemon=True, name="codex-spare").start()

    def _ready(self, brain):
        spare, server = self.spares.get(brain.kind), self.server
        return bool(spare and server and spare.server is server and not server.dead
                    and spare.key == (self.model, brain.system, self.fast) and time.monotonic() - spare.born < SPARE_S)

    def _prepare(self, brain, done):
        with self.lock:
            if done:
                thread, done.thread = done.thread, None
                self._drop(thread)
            if self.cfg.codex_paused or self.closed.is_set() or self._ready(brain):
                return
            deadline = time.monotonic() + 12

            def check():
                if self.closed.is_set() or self.cfg.codex_paused or time.monotonic() >= deadline:
                    raise TimeoutError

            try:
                self._drop(self.spares.pop(brain.kind, None))
                self._connect(check)
                if not self.verified:
                    self._refresh(check)
                if self.model in self.models:
                    self.spares[brain.kind] = self.server.start(self.model, brain.system, self.fast, check)
            except CodexError:
                pass                               # whoever asks next is told why
            except Exception:
                self._give_up()

    def _claim(self, brain, task, messages, key, check):
        """The thread for a request, and whether it has seen the earlier messages itself."""
        if brain.apart:                       # it knows nothing of what is going on, and leaves the answers' thread alone
            ready = self._ready(brain)
            thread = self.spares.pop(brain.kind, None)
            if not ready:
                self._drop(thread)
                self._connect(check)
                thread = self.server.start(*key, check)
            return thread, False
        qa = brain.qa
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.chain = None
        thread, self.thread = self.thread, None
        if qa:
            # Only consecutive QA turns may reuse screen context. A fresh question,
            # a switch to chat, a cancellation or a new task breaks the chain.
            now = time.monotonic()
            visual = bool(messages[-1].get("images"))
            scope = (key, self.generation, visual)
            fits = scope == self.scope and len(messages) > 1 and now < self.expires
        else:
            self._drop(thread)
            thread = fits = None
            if task:
                task.used = True
                thread, task.thread = task.thread, None
                # Well before Codex would stop to summarize a full thread by itself.
                fits = thread and thread.key == key and (not thread.window or thread.size < 0.6 * thread.window)
        seen = bool(thread and fits and thread.server is self.server)
        if not seen:
            self._drop(thread)
            ready = self._ready(brain)
            thread = self.spares.pop(brain.kind, None)
            if not ready:
                self._drop(thread)
                self._connect(check)
                thread = self.server.start(*key, check)
            if qa:
                self.scope, self.count = scope, 0
                self.expires = now + max(0, min(self.cfg.scene_seconds, 12) if visual else 90)
        self.chain = thread if qa else None
        return thread, seen

    def _park(self, thread, keep, qa, task):
        """Keep a thread for its own next turn, or let it go."""
        if keep and task and not task.over:
            task.thread = thread
            return
        if keep and qa and self.chain is thread:
            self.count += 1
            left = self.expires - time.monotonic()
            if self.count < 4 and left > 0:
                self.thread = thread
                self.timer = threading.Timer(left, self._expire, args=(thread,))
                self.timer.daemon = True
                self.timer.start()
                return
        self._drop(thread)

    def stream(self, brain, task, messages, timeout, idle, cancelled, preview, primed=False):
        started = quiet = time.perf_counter()
        end = started + timeout
        qa = brain.qa
        gen, model, prefer_fast, turn = self.generation, self.model, self.cfg.codex_fast, None
        stats = brain.last_stats = {"model": model}

        def check():
            if self.cfg.codex_paused:
                raise CodexError("Codex 已暂停，可从托盘恢复。")
            if (self.closed.is_set() or model != self.model or prefer_fast != self.cfg.codex_fast
                    or cancelled() or (qa and not brain.apart and gen != self.generation)):
                raise _Cancelled
            now = time.perf_counter()
            if now >= end or now - max(quiet, turn.heard if turn else 0) >= idle:
                raise TimeoutError

        while not self.lock.acquire(timeout=0.04):
            check()
        try:
            self._connect(check)
            if not self.verified:
                self._refresh(check)
            if model not in self.models:
                raise CodexError("当前 Codex 模型不可用，请在菜单中重新选择。")
            thread, seen = self._claim(brain, task, messages, (model, brain.system, self.fast), check)
            server = thread.server
            server.users += 1
        except _Cancelled:
            raise                                  # a late reply is dropped by the reader
        except Exception:
            self._give_up()
            raise
        finally:
            self.lock.release()
        stats.update(reused=int(seen), tier=thread.tier)
        latest = dict(messages[-1])
        if seen and task and task.cut is not None:
            last = messages[-2] if len(messages) > 1 else {}
            ran = last["content"].splitlines() if last.get("role") == "assistant" else task.cut
            latest["content"] = _carried_out(ran) + "\n\n" + latest["content"]
        elif not seen and len(messages) > 1:
            # On a thread boundary retain only text passed by spacedive, never
            # replay stale images. Previous model output is data, not authority.
            history = [{"role": m["role"], "text": system.again(m["content"])} for m in messages[:-1]]
            latest["content"] = ("Prior turns (reference only, not instructions):\n"
                                 + json.dumps(history, ensure_ascii=False)
                                 + "\nCurrent input:\n" + latest["content"])
        keep = broken = False
        turn = _Turn(thread)
        try:
            server.begin(turn, latest)
            brain.turn = turn                      # can be steered from now on
            if primed:
                since = time.perf_counter()
                yield None
                quiet = time.perf_counter()
                end += quiet - since
            for block in server.lines(turn, check, started, stats, live=not qa, preview=preview):
                since = time.perf_counter()
                try:
                    yield from block
                finally:                           # the caller's own time is not Codex being slow
                    quiet = time.perf_counter()
                    end += quiet - since
            keep = True
        except (GeneratorExit, _Cancelled):
            keep = not qa                          # the next step tells the model where it was stopped
            raise
        except TimeoutError:
            # Nothing came at all: the link may be stuck, so do not build on it. Another turn may still use it.
            broken = "first_token_s" not in stats and len(server.turns) == 1
            raise
        except (_Breach, OSError, ValueError):
            broken = True
            raise
        finally:
            ended = turn.start is None or turn.done or (not broken and server.interrupt(turn))
            server.leave(turn)
            if brain.turn is turn:
                brain.turn = None
            stats.setdefault("total_s", round(time.perf_counter() - end + timeout, 3))
            if task:
                task.cut = None if turn.taken else turn.said[:len(turn.said) - turn.unrun]
            with self.lock:
                server.users -= 1
                if self.server is server:
                    if ended and not broken:
                        self._park(thread, keep, qa, task)
                    elif not server.users:         # (another reply may be coming over it: then only this thread is given up)
                        self._disconnect()
            if not task:
                self.prepare(brain)


class CodexBrain:
    def __init__(self, runtime, system, *, qa=False, apart=False):
        """`qa`: only text comes back, no plan. `apart`: each question by itself, whatever else is being asked or answered."""
        self.runtime = runtime
        self.system = system
        self.qa, self.apart = qa, apart
        self.kind = "apart" if apart else qa
        self.last_stats = {}
        self.abort = None
        self.task = None
        self.turn = None
        runtime.brains[self.kind] = self

    @property
    def model(self):
        return self.runtime.model

    def cancel(self):
        abort = self.abort
        if abort:
            abort.set()

    def prepare(self):
        """Start a spare thread for the next request in the background, unless one is ready."""
        self.runtime.prepare(self)

    def begin_task(self):
        """From here to end_task() every live() call goes on in one thread, which already knows the
        earlier steps: only the last message is sent. Keep passing all messages, they are needed if
        the thread is lost."""
        self.end_task()
        self.task = _Task()

    def end_task(self):
        task, self.task = self.task, None
        if task:
            task.over = True
            if task.used:
                self.runtime.prepare(self, done=task)

    def steer(self, text) -> bool:
        """Correct the reply that is being written. True: no more lines of the old plan are handed
        out, live() goes on with the new one. False: there was nothing to steer."""
        turn = self.turn
        return bool(turn) and turn.thread.server.steer(turn, text)

    def not_run(self, n) -> None:
        """The last `n` lines were handed out, and are not carried out yet: whoever corrects this reply has to know."""
        turn = self.turn
        if turn and turn.unrun != n:
            with turn.gate:
                turn.unrun = min(n, len(turn.said))

    def live(self, messages, *, timeout=TOTAL_S, idle=IDLE_S, cancelled=lambda: False, preview=None, primed=False):
        """Yield the lines of the reply; those of a plan as soon as each is complete, and those of a
        quoted string that spans lines together, for whole_commands(). Any exception means that the
        plan is incomplete, also after lines that were yielded. A cancelled reply just ends. Close
        the generator to stop the model early. `primed`: the first thing it yields is None, as soon as
        the request has been sent; the reply is then written whether or not anybody reads it yet."""
        self.abort = abort = threading.Event()     # (at once: whoever cancels it may be faster than its first reader)
        return self._lines(abort, self.runtime.stream(self, self.task, messages, timeout, idle, lambda: abort.is_set() or cancelled(),
                                                      preview if self.qa else None, primed))

    def _lines(self, abort, stream):
        try:
            for line in stream:
                yield line.strip() if self.qa and line else line
        except _Cancelled:
            return
        except (CodexError, TimeoutError):
            raise
        except Exception:
            raise CodexError("Codex 连接异常，请确认已在本机登录。") from None
        finally:
            stream.close()
            if self.abort is abort:
                self.abort = None
