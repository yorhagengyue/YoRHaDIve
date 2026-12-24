"""Offline checks for speech routing, model selection, screenshot scope and timing privacy."""

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive.agent import Agent
from spacedive.app import App
from spacedive.config import Config
from spacedive.executor import Outcome
from spacedive.perception import Element, Snapshot


def main():
    events = []
    a = Agent(Config(ignore_chatter=False), events.append)
    assert "small talk" not in a.brain.system
    assert "Only operate the computer" in a.brain.system
    a.brain.live = lambda *args, **kwargs: (line for line in ["done"])
    a.answers.ask = Mock()
    a.submit("你觉得怎么样？")
    assert a.answers.ask.call_count == 1
    assert a.inbox.empty()
    a.busy = True
    a.state = "working"
    a.submit("屏幕上有几个按钮")
    assert a.answers.ask.call_count == 2 and a.state == "working" and not a._additions
    a.submit("今天中午吃什么")
    assert a.answers.ask.call_count == 3 and a.state == "working" and not a._additions
    a.cfg.ignore_chatter = True
    a.submit("你昨天去哪了")
    assert a.answers.ask.call_count == 3 and a.state == "working"          # said to somebody else
    a.cfg.ignore_chatter = False
    a.submit("等一下")
    assert a.state == "paused"
    a.submit("继续")
    assert a.state == "working"
    a.submit("停")
    assert not a._additions and a.control.stop.is_set()
    a.control.stop.clear()
    a.state = "confirm"
    a.submit("取消")
    assert a._confirm_evt.is_set() and not a._confirm_ans
    assert [e["text"] for e in events if e["type"] == "ignored"] == ["你昨天去哪了"]

    a.busy = False
    a.state = "listening"
    a.executor.per = Mock()
    a.executor.windows = lambda: []
    a._execute = lambda c, *_: Outcome("done")
    a.executor.per.screenshot.return_value = dict(w=640, h=480, b64="dummy", mime="image/jpeg")
    buttons = [Element(i, "button", "mock", (0, 0, 10, 10)) for i in range(6)]
    a.executor.snap = Snapshot(42, "mock", "mock", (0, 0, 640, 480), buttons, 1)
    assert "images" not in a._user_msg("整个画面有什么", a.executor.snap)
    a.executor.want_see = True
    assert a._user_msg("整个画面有什么", a.executor.snap)["images"]
    assert a.executor.per.screenshot.call_args.args[0] == 0
    a.executor.snap.elements = buttons[:3]
    assert a._user_msg("当前窗口", a.executor.snap)["images"]
    assert a.executor.per.screenshot.call_args.args[0] == 42
    with patch("spacedive.executor.user32.GetForegroundWindow", return_value=0):
        for task in ("短问题", "长问题" * 15, "短问题"):
            assert a._model_loop(task) == "done"
            assert a.brain.model == a.answers.client.model == a.cfg.codex_model
    sink = SimpleNamespace(_log=None, _timings=io.StringIO())
    for event in events:
        App._write(sink, "agent", event)
    rows = [json.loads(line) for line in sink._timings.getvalue().splitlines()]
    assert [e["picture"] for e in rows if e["type"] == "thinking"] == [1, 1, 1]
    assert all("text" not in e and "images" not in e for e in rows)
    print("Offline interaction checks passed")


if __name__ == "__main__":
    main()
