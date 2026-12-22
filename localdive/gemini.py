"""Direct, read-only Gemini questions. The Google key never follows a configured relay URL."""
from __future__ import annotations

import json
import time

import httpx

from .cloud import CloudBrain
from .config import GEMINI_ANSWER_MODEL

_MODEL = "https://generativelanguage.googleapis.com/v1beta/models/" + GEMINI_ANSWER_MODEL


class GeminiAnswers(CloudBrain):
    """Use the existing cancellable stream and keep all outputs out of the action parser."""

    def __init__(self, key, system, *, client=None):
        super().__init__(_MODEL, key, GEMINI_ANSWER_MODEL, vision=True, max_tokens=256, client=client)
        self.system = system + " 对数字、姓名和代码只报答案，保留原始字符。注意高亮背景，按时间逐图核对。"

    def warm(self):
        started = time.monotonic()
        try:
            response = self.client.get(_MODEL, headers={"x-goog-api-key": self.key},
                                       follow_redirects=False, timeout=5.0)
            return time.monotonic() - started if response.is_success else -1.0
        except httpx.HTTPError:
            return -1.0

    def _body(self, messages):
        contents = []
        for message in messages:
            parts = [{"inlineData": {"mimeType": message.get("image_mime", "image/jpeg"), "data": image}}
                     for image in message.get("images", ())]
            parts.append({"text": message["content"]})
            contents.append({"role": "model" if message["role"] == "assistant" else "user", "parts": parts})
        return {
            "systemInstruction": {"parts": [{"text": self.system}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": self.max_tokens, "thinkingConfig": {"thinkingLevel": "MINIMAL"}},
        }

    def _chunks(self, messages, state, t0):
        if self._interactive and self._abort.is_set():
            return
        with self.client.stream("POST", _MODEL + ":streamGenerateContent?alt=sse",
                                headers={"x-goog-api-key": self.key}, follow_redirects=False,
                                json=self._body(messages), timeout=httpx.Timeout(6, connect=3)) as response:
            if response.status_code != 200:
                # Never echo server error details, request content, URLs or headers into logs.
                raise RuntimeError(f"cloud {response.status_code}: Google API")
            self._response = response
            try:
                for line in response.iter_lines():
                    if self._interactive and self._abort.is_set():
                        return
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:])
                    if "error" in event:
                        raise RuntimeError("cloud 502: Google stream")
                    usage = event.get("usageMetadata")
                    if usage:
                        cached = usage.get("cachedContentTokenCount", 0)
                        state["usage"].update({"in": usage.get("promptTokenCount", 0) - cached,
                                               "cache_read": cached, "out": usage.get("candidatesTokenCount", 0)})
                    for candidate in event.get("candidates", [])[:1]:
                        if candidate.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
                            raise RuntimeError("cloud 403: Google declined")
                        for part in candidate.get("content", {}).get("parts", []):
                            if part.get("thought") or not part.get("text"):
                                continue
                            if state["first"] is None:
                                state["first"] = time.perf_counter() - t0
                            yield part["text"]
                    if event.get("promptFeedback", {}).get("blockReason"):
                        raise RuntimeError("cloud 403: Google declined")
            finally:
                self._response = None
