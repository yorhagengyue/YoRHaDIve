"""No network, secrets, microphone, or real screen. Exercise both transports in one pool."""
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from localdive.answers import Answers
from localdive.config import Config, GEMINI_ANSWER_MODEL


GOOGLE = "generativelanguage.googleapis.com"


def sse(*events):
    return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))


class DirectQuestions(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.events = []
        self.done = threading.Event()
        self.pool = httpx.Client(transport=httpx.MockTransport(self.dispatch), follow_redirects=True)
        self.cfg = Config(brain="cloud", direct_answers=True, gemini_answers=True, cloud_answer_model="relay",
                          cloud_answer_fallback="second")
        self.answers = Answers(self.cfg, self.event, grab=Mock(return_value={"b64": "ZmFrZQ=="}))
        self.answers.configure("https://relay.invalid", "relay-test", client=self.pool, google_key="google-test")
        self.default = sse({"candidates": [{"content": {"parts": [
            {"thought": True, "text": "hidden"}, {"text": "测试文字"}, {"functionCall": {"name": "click"}}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "回答"}]}}],
             "usageMetadata": {"promptTokenCount": 150, "cachedContentTokenCount": 10, "candidatesTokenCount": 6}})

    def tearDown(self):
        self.answers.cancel(clear=True)
        self.pool.close()

    def event(self, ev):
        self.events.append(ev)
        if ev["type"] == "answer_end":
            self.done.set()

    def dispatch(self, request):
        self.requests.append(request)
        if request.url.host == GOOGLE:
            return self.default
        return sse({"choices": [{"delta": {"content": "中转回答"}}]})

    def ask(self, text="左边有什么", kind="visual"):
        self.done.clear()
        self.answers.ask(text, kind)
        self.assertTrue(self.done.wait(2))
        return self.events[-1]

    def test_google_stream_and_images(self):
        a = self.answers
        self.assertGreaterEqual(a.google.warm(), 0)
        event = self.ask()
        self.assertEqual((event["text"], event["google"], event["fallback"]), ("测试文字回答", 1, 0))
        self.assertEqual(a.google.last_stats["prompt_tokens"], 150)
        self.assertNotIn("hidden", str(self.events))
        self.assertTrue(any(ev["type"] == "answer_preview" for ev in self.events))
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertEqual(request.url.host, GOOGLE)
            self.assertEqual(request.headers["x-goog-api-key"], "google-test")
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("test", str(request.url))
        content = json.loads(self.requests[-1].content)["contents"][0]["parts"]
        self.assertEqual(content[0]["inlineData"]["data"], "ZmFrZQ==")
        self.assertIn("左边", content[-1]["text"])
        self.ask("法国首都", "chat")
        content = json.loads(self.requests[-1].content)["contents"]
        self.assertEqual([row["role"] for row in content], ["user", "model", "user"])
        self.assertNotIn("inlineData", str(content))
        a.scenes.grab.assert_called_once()

    def test_rate_limit_skips_google_for_next_turn(self):
        self.default = httpx.Response(429, text="sensitive server response")
        for _ in range(2):
            event = self.ask()
            self.assertEqual((event["text"], event["fallback"], event["google"]), ("中转回答", 1, 0))
        self.assertEqual([r.url.host for r in self.requests], [GOOGLE, "relay.invalid", "relay.invalid"])
        for req in self.requests[1:]:
            self.assertNotIn("x-goog-api-key", req.headers)
            self.assertEqual(req.headers["authorization"], "Bearer relay-test")
            self.assertEqual(json.loads(req.content)["model"], "relay")
        self.assertNotIn("sensitive", str(self.events))

    def test_no_cross_provider_redirect_or_refusal_replay(self):
        for response in [httpx.Response(307, headers={"location": "https://example.invalid"}),
                         httpx.Response(401), sse({"promptFeedback": {"blockReason": "SAFETY"}}),
                         sse({"candidates": [{"finishReason": "SAFETY"}]})]:
            self.default = response
            self.assertEqual(self.ask()["failed"], 1)
        self.assertEqual([r.url.host for r in self.requests], [GOOGLE] * 4)
        self.assertFalse(self.answers.history)

    def test_disabled_and_local_modes(self):
        self.cfg.gemini_answers = False
        self.assertEqual(self.ask()["google"], 0)
        self.assertEqual([r.url.host for r in self.requests], ["relay.invalid"])
        self.cfg.brain = "local"
        self.cfg.gemini_answers = True
        self.answers.warm_google()
        self.assertFalse(self.answers.route("屏幕是什么"))
        self.assertNotIn(GEMINI_ANSWER_MODEL, str(self.cfg.model_routes()))
        self.assertEqual(len(self.requests), 1)

    def test_no_relay_key_is_needed_for_direct_questions(self):
        self.answers.configure("", "", client=self.pool, google_key="google-test")
        self.assertEqual(self.answers.route("屏幕有什么"), "visual")
        self.assertEqual(self.ask()["text"], "测试文字回答")
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
