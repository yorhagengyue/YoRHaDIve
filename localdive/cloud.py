"""The cloud model.

Same contract as `brain.Brain`: give it the conversation, get command lines back one at a
time while the reply is still being written. Claude models are called through the native
Messages API (measured about half a second faster to the first token than the OpenAI-style
endpoint on the same relay, and it is the only way to switch thinking off and to cache the
prompt); every other model goes through the OpenAI-compatible endpoint. The key and the
address come from `.env`.

The Anthropic SDK is not used here only because this project lives under a path so long that
the SDK's files cannot be installed on Windows; the requests below follow its wire format.
"""
from __future__ import annotations

import copy
import json
import queue
import re
import threading
import time
from typing import Iterator

import httpx

from .brain import system_prompt

ANTHROPIC_VERSION = "2023-06-01"


def thinking_off(model: str) -> dict | None:
    """The setting that keeps a Claude model from thinking before it answers, where one exists."""
    if "haiku-5" in model or "opus-5-5" not in model and "opus-5" in model:
        return {"type": "disabled"}                 # accepted at effort high or below
    if "sonnet-5-5" in model:
        return {"type": "between_tools"}            # this model rejects "disabled"
    if "opus-5-5" in model or "fable" in model or "mythos" in model:
        return None                                 # always thinks; effort is the only control
    return {"type": "disabled"}


def visible_line(line: str, hidden: bool) -> tuple[str, bool]:
    """Some relays put reasoning tags in content. Never parse their contents as commands."""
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


class CloudBrain:
    def __init__(self, base: str, key: str, model: str, vision: bool = False, max_tokens: int = 1500,
                 effort: str = "low", think: bool = False, cache: bool = False,
                 ignore_chatter: bool = True, client: httpx.Client | None = None) -> None:
        self.base = base.rstrip("/")
        self.key = key
        self.model = model
        self.vision = vision
        self.native = model.startswith("claude")
        self.system = system_prompt(vision, cloud=True, ignore_chatter=ignore_chatter)
        self.max_tokens = max_tokens
        self.effort = effort
        self.think = think
        self.cache = cache
        # one connection kept open: a fresh TLS handshake costs about a quarter of a second.
        # `read` is the longest silence allowed, which in practice means the wait for the first token:
        # measured, about 1 request in 15 hangs for 13 s on this relay while a fresh one answers in 2.
        always_thinks = self.native and thinking_off(model) is None
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(90.0, connect=6.0, read=30.0 if (always_thinks or think) else 7.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=45))
        self.last_stats: dict = {}
        self.spent = {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
        self._response = None
        self._abort: threading.Event | None = None
        self._slots = threading.BoundedSemaphore(3)
        self._interactive = False
        self._preview = None
        self._drop: set[str] = set()     # optional request fields this relay or model refused

    # ------------------------------------------------------------------ plumbing
    @property
    def configured(self) -> bool:
        return bool(self.key and self.base and self.model)

    def available(self) -> bool:
        return self.configured

    def warm(self) -> float:
        """Open the connection so the first real request does not pay for the handshake."""
        t0 = time.perf_counter()
        try:
            self.client.get(f"{self.base}/v1/models", headers={"Authorization": f"Bearer {self.key}"}, timeout=8.0)
        except httpx.HTTPError:
            return -1.0
        return time.perf_counter() - t0

    def live(self, messages: list[dict], *, timeout: float = 7.0, cancelled=lambda: False,
             think: bool | None = None, preview=None) -> Iterator[str]:
        """Interrupt even a blocked connect/read. Only the calling agent can dispatch output.

        Network workers share the client's connection pool but not response state. A late
        worker has no reference to the next turn's queue. Never replay a partial action.
        """
        abort = threading.Event()
        self._abort = abort
        items = queue.SimpleQueue()
        request = copy.copy(self)
        request._interactive = True
        if preview is not None:
            request._preview = lambda text: items.put((text,))
        request.last_stats = {}
        request._drop = self._drop.copy()
        request._response = None
        started = time.monotonic()
        deadline = started + timeout
        # Freeze the request: the agent trims/mutates its history between steps.
        frozen = [dict(m) for m in messages]

        def read():
            acquired = False
            try:
                while not abort.is_set():
                    if self._slots.acquire(timeout=0.05):
                        acquired = True
                        break
                if abort.is_set():
                    return
                stream = request.stream(frozen, think=think)
                try:
                    for line in stream:
                        if abort.is_set():
                            return
                        items.put(line)
                finally:
                    stream.close()
            except Exception as exc:
                items.put(exc)
            finally:
                if acquired:
                    self._slots.release()
                items.put(None)

        try:
            if cancelled():
                return
            threading.Thread(target=read, daemon=True, name="cloud-request").start()
            while not abort.is_set() and not cancelled():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("等待云端超时，已放弃这次回复")
                try:
                    line = items.get(timeout=min(0.03, remaining))
                except queue.Empty:
                    continue
                if abort.is_set() or cancelled() or line is None:
                    break
                if isinstance(line, Exception):
                    raise line
                if isinstance(line, tuple):
                    preview(line[0])  # text-only feedback, never a command
                    continue
                yield line
                # Time spent executing a command or waiting for confirmation isn't network latency.
                deadline = time.monotonic() + timeout
        finally:
            abort.set()
            if self._abort is abort:
                self._abort = None
            self._drop.update(request._drop)
            if self._abort is None:
                self.last_stats = request.last_stats or {"model": self.model}

    def cancel(self) -> None:
        active = self._abort
        if active is not None:
            active.set()
            return
        r = self._response
        if r is not None:
            try:
                r.close()
            except Exception:  # noqa: BLE001 - closing a stream from another thread may race
                pass

    def _chunks(self, messages, state, t0):
        return self._native(messages, state, t0) if self.native else self._openai(messages, state, t0)

    def stream(self, messages: list[dict], think: bool | None = None) -> Iterator[str]:
        """Yield complete lines as they arrive. Closing the generator cancels the request.
        (`think` is accepted for the same call shape as the local model and not used.)"""
        t0 = time.perf_counter()
        state = {"first": None, "usage": {}}
        buf = ""
        reasoning = False
        first_line = True
        pieces = self._chunks(messages, state, t0)
        try:
            while True:
                try:
                    for chunk in pieces:
                        if self._interactive and self._abort.is_set():
                            return
                        buf += chunk
                        if first_line and self._preview and not reasoning:
                            first = buf.split("\n", 1)[0].strip()
                            if first and "<" not in first:
                                self._preview(first[:160])
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            line, reasoning = visible_line(line, reasoning)
                            if line:
                                first_line = False
                                yield line
                    break
                except httpx.ReadTimeout:
                    if self._interactive or state["first"] is not None or state.get("retried"):
                        raise                      # it had started answering, or this was already the second try
                    state["retried"] = True
                    pieces.close()
                    pieces = self._chunks(messages, state, t0)
            tail, _ = visible_line(buf, reasoning)
            if tail:
                yield tail
        finally:
            # also reached when the caller stops reading early, which it does at `done` and `look`
            pieces.close()
            u = state["usage"]
            self.spent["calls"] += 1
            for k in ("in", "out", "cache_read", "cache_write"):
                self.spent[k] += int(u.get(k) or 0)
            self.last_stats = {"first_token_s": round(state["first"] or 0, 3),
                               "total_s": round(time.perf_counter() - t0, 3),
                               "prompt_tokens": (u.get("in") or 0) + (u.get("cache_read") or 0) + (u.get("cache_write") or 0),
                               "cached_tokens": u.get("cache_read") or 0,
                               "out_tokens": u.get("out"), "model": self.model}

    def _post(self, url: str, headers: dict, build) -> Iterator[httpx.Response]:
        """One streaming POST. A 400 that names an optional field drops that field and tries again."""
        for _ in range(4):
            if self._interactive and self._abort.is_set():
                return
            kwargs = {"timeout": httpx.Timeout(10.0, connect=4.0, read=7.0)} if self._interactive else {}
            with self.client.stream("POST", url, json=build(), headers=headers, **kwargs) as r:
                if r.status_code == 200:
                    self._response = r
                    try:
                        yield r
                    finally:
                        self._response = None
                    return
                err = r.read().decode("utf-8", "replace")[:400]
                low = err.lower()
                hit = next((f for f in ("thinking", "output_config", "effort", "cache_control", "temperature",
                                        "enable_thinking", "stream_options")
                            if f in low and f not in self._drop), None)
                if r.status_code == 400 and hit:
                    self._drop.add("output_config" if hit == "effort" else hit)
                    continue
                raise RuntimeError(f"cloud {r.status_code}: {err}")
        raise RuntimeError("cloud: the request kept being refused")

    # ------------------------------------------------------------------ Claude, native Messages API
    def _native_body(self, messages: list[dict]) -> dict:
        cache = self.cache and "cache_control" not in self._drop
        mark = {"cache_control": {"type": "ephemeral"}} if cache else {}
        out = []
        last = len(messages) - 1
        for i, m in enumerate(messages):
            mime = m.get("image_mime", "image/png")
            parts: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": b}}
                                 for b in m.get("images") or []]
            text = {"type": "text", "text": m["content"]}
            if i == last and m["role"] == "user":
                text.update(mark)          # everything up to here is the same on the next step
            parts.append(text)
            out.append({"role": m["role"], "content": parts})
        body = {"model": self.model, "max_tokens": self.max_tokens, "stream": True,
                "system": [{"type": "text", "text": self.system, **mark}], "messages": out}
        if not self.think and "thinking" not in self._drop:
            off = thinking_off(self.model)
            if off:
                body["thinking"] = off
        if self.effort and "output_config" not in self._drop:
            body["output_config"] = {"effort": self.effort}
        return body

    def _native(self, messages: list[dict], state: dict, t0: float) -> Iterator[str]:
        head = {"x-api-key": self.key, "anthropic-version": ANTHROPIC_VERSION}
        for r in self._post(f"{self.base}/v1/messages", head, lambda: self._native_body(messages)):
            for raw in r.iter_lines():
                if not raw.startswith("data:"):
                    continue
                try:
                    d = json.loads(raw[5:])
                except ValueError:
                    continue
                kind = d.get("type")
                if kind == "message_start":
                    u = (d.get("message") or {}).get("usage") or {}
                    state["usage"].update({"in": u.get("input_tokens"), "cache_read": u.get("cache_read_input_tokens"),
                                           "cache_write": u.get("cache_creation_input_tokens")})
                elif kind == "content_block_delta":
                    delta = d.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        if state["first"] is None:
                            state["first"] = time.perf_counter() - t0
                        yield delta["text"]
                elif kind == "message_delta":
                    u = d.get("usage") or {}
                    if u.get("output_tokens") is not None:
                        state["usage"]["out"] = u["output_tokens"]
                    if (d.get("delta") or {}).get("stop_reason") == "refusal":
                        raise RuntimeError("cloud: the model declined this request")
                elif kind == "error":
                    raise RuntimeError(f"cloud: {str(d.get('error'))[:300]}")

    # ------------------------------------------------------------------ everything else, OpenAI-style
    def _openai_body(self, messages: list[dict]) -> dict:
        out = []
        for m in messages:
            imgs = m.get("images")
            if imgs:
                parts: list[dict] = [{"type": "text", "text": m["content"]}]
                mime = m.get("image_mime", "image/png")
                parts += [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b}"}} for b in imgs]
                out.append({"role": m["role"], "content": parts})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        body = {"model": self.model, "stream": True, "max_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": self.system}, *out]}
        if "stream_options" not in self._drop:
            body["stream_options"] = {"include_usage": True}
        if "temperature" not in self._drop:
            body["temperature"] = 0
        if not self.think and "enable_thinking" not in self._drop and self.model.startswith(("qwen", "glm", "kimi")):
            body["enable_thinking"] = False
        return body

    def _openai(self, messages: list[dict], state: dict, t0: float) -> Iterator[str]:
        head = {"Authorization": f"Bearer {self.key}"}
        for r in self._post(f"{self.base}/v1/chat/completions", head, lambda: self._openai_body(messages)):
            for raw in r.iter_lines():
                if not raw.startswith("data:"):
                    continue
                data = raw[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    d = json.loads(data)
                except ValueError:
                    continue
                if d.get("error"):
                    raise RuntimeError(f"cloud: {str(d['error'])[:300]}")
                u = d.get("usage")
                if u:
                    state["usage"].update({"in": u.get("prompt_tokens"), "out": u.get("completion_tokens")})
                for ch in d.get("choices") or []:
                    chunk = (ch.get("delta") or {}).get("content") or ""
                    if isinstance(chunk, str) and chunk:
                        if state["first"] is None:
                            state["first"] = time.perf_counter() - t0
                        yield chunk
