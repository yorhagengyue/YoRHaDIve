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

import json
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


class CloudBrain:
    def __init__(self, base: str, key: str, model: str, vision: bool = False, max_tokens: int = 1500,
                 effort: str = "low", think: bool = False, cache: bool = False) -> None:
        self.base = base.rstrip("/")
        self.key = key
        self.model = model
        self.vision = vision
        self.native = model.startswith("claude")
        self.system = system_prompt(vision, cloud=True)
        self.max_tokens = max_tokens
        self.effort = effort
        self.think = think
        self.cache = cache
        # one connection kept open: a fresh TLS handshake costs about a quarter of a second.
        # `read` is the longest silence allowed, which in practice means the wait for the first token:
        # measured, about 1 request in 15 hangs for 13 s on this relay while a fresh one answers in 2.
        always_thinks = self.native and thinking_off(model) is None
        self.client = httpx.Client(timeout=httpx.Timeout(90.0, connect=6.0, read=30.0 if (always_thinks or think) else 7.0))
        self.last_stats: dict = {}
        self.spent = {"calls": 0, "in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
        self._response = None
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

    def cancel(self) -> None:
        r = self._response
        if r is not None:
            try:
                r.close()
            except Exception:  # noqa: BLE001 - closing a stream from another thread may race
                pass

    def stream(self, messages: list[dict], think: bool | None = None) -> Iterator[str]:
        """Yield complete lines as they arrive. Closing the generator cancels the request.
        (`think` is accepted for the same call shape as the local model and not used.)"""
        t0 = time.perf_counter()
        state = {"first": None, "usage": {}}
        buf = ""
        pieces = self._native(messages, state, t0) if self.native else self._openai(messages, state, t0)
        try:
            while True:
                try:
                    for chunk in pieces:
                        buf += chunk
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            if line.strip():
                                yield line.strip()
                    break
                except httpx.ReadTimeout:
                    if state["first"] is not None or state.get("retried"):
                        raise                      # it had started answering, or this was already the second try
                    state["retried"] = True
                    pieces.close()
                    pieces = self._native(messages, state, t0) if self.native else self._openai(messages, state, t0)
            if buf.strip():
                yield buf.strip()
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
            with self.client.stream("POST", url, json=build(), headers=headers) as r:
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
