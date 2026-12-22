"""Offline checks for speech routing, model selection, screenshot scope and timing privacy."""

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from localdive.agent import Agent
from localdive.app import App
from localdive.config import Config
from localdive.perception import Element, Snapshot


def main():
    events = []
    with patch("localdive.agent.load_env", return_value={}):
        a = Agent(Config(brain="cloud", ignore_chatter=False), events.append)
    for brain in (a.local_brain, a.cloud_brain, a.long_brain):
        assert "small talk" not in brain.system
        assert "Only operate the computer" in brain.system
        brain.stream = lambda *args, **kwargs: (line for line in ["done"])
    a.submit("你觉得怎么样？")
    assert a.inbox.get_nowait() == "你觉得怎么样"
    a.submit("取消")
    assert a.inbox.empty()
    a.busy = True
    a.submit("为什么会这样")
    assert a._additions == ["为什么会这样"]
    a.state = "paused"
    a.submit("今天中午吃什么")
    assert len(a._additions) == 2 and not a._resume.is_set()
    a.submit("继续")
    assert a._resume.is_set()
    a.submit("停")
    assert not a._additions and a._stop_evt.is_set()
    a._stop_evt.clear()
    a.state = "confirm"
    a.submit("取消")
    assert a._confirm_evt.is_set() and not a._confirm_ans
    assert not any(e["type"] == "ignored" for e in events)

    a.busy = False
    a.state = "listening"
    a.per = Mock()
    a._windows = lambda: []
    a._execute = lambda c: "done"
    a.per.screenshot.return_value = dict(w=640, h=480, b64="dummy", mime="image/jpeg")
    buttons = [Element(i, "button", "mock", (0, 0, 10, 10)) for i in range(6)]
    a.snap = Snapshot(42, "mock", "mock", (0, 0, 640, 480), buttons, 1)
    assert "images" not in a._user_msg("整个画面有什么", a.snap)
    a._want_see = True
    assert a._user_msg("整个画面有什么", a.snap)["images"]
    assert a.per.screenshot.call_args.args[0] == 0
    a.snap.elements = buttons[:3]
    assert a._user_msg("当前窗口", a.snap)["images"]
    assert a.per.screenshot.call_args.args[0] == 42
    with patch("localdive.agent.user32.GetForegroundWindow", return_value=0):
        for task, model in (("短问题", a.cloud_brain), ("长问题" * 15, a.long_brain), ("短问题", a.cloud_brain)):
            assert a._model_loop(task) == "done"
            assert a.brain is model
    sink = SimpleNamespace(_log=None, _timings=io.StringIO())
    for event in events:
        App._write(sink, "agent", event)
    rows = [json.loads(line) for line in sink._timings.getvalue().splitlines()]
    assert [e["long_model"] for e in rows if e["type"] == "thinking"] == [0, 1, 0]
    assert all("text" not in e and "images" not in e for e in rows)
    print("Offline interaction checks passed")


if __name__ == "__main__":
    main()
