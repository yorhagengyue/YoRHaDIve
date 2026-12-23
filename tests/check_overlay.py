"""Run the Qt overlay on an offscreen platform with a synthetic backdrop and no OS hooks."""

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"
import time
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_realtime import Config, PROFILE, App, output
from spacedive.app import QApplication
from spacedive.ui import glass


def main():
    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    assert qt.platformName() == "offscreen"
    cfg = Config(**PROFILE)
    args = SimpleNamespace(
        wav="",
        log=False,
        timings=False,
        muted=False,
        no_stt=True,
        typing=False,
        record=False,
        exit_after=0,
        auto_answer="",
        say=[],
    )

    def pump(test):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            qt.processEvents()
            if test():
                return
            time.sleep(0.005)
        raise AssertionError("signal did not arrive")

    def blank(x, y, w, h):
        return np.full((h, w, 4), 210, dtype=np.uint8)

    with (
        patch.object(glass, "SOURCE", blank),
        patch.object(glass, "hide_from_captures"),
        patch.object(App, "_hotkey"),
        patch.object(App, "_tick"),
        patch("spacedive.app.QSystemTrayIcon.show"),
        patch("spacedive.app.Agent.start"),
        patch("spacedive.app.Stt.start"),
        patch("spacedive.app.Config.save"),
    ):
        app = App(qt, cfg, args)
        a = app.agent
        try:
            a.control.set_state("listening")
            a.answers.client.live = output("测试回答")
            a.answers.scenes.grab = lambda edge: dict(b64="fake", mime="image/jpeg")
            assert not a.answers.scenes.stop
            assert app.open
            app.hear({"type": "speech_start"})
            app.hear({"type": "final", "text": "你看到的屏幕是什么"})
            pump(lambda: "say" in app.callouts)
            assert app.callouts["say"].text == "测试回答" and app.panel.state == "listening"
            def speed(enabled):
                action = next(x for x in app._menu_ref.actions() if "Codex Fast" in x.text())
                assert action.isChecked() is not enabled
                action.trigger()
                pump(lambda: cfg.codex_fast is enabled)
                assert not a.answers.history

            speed(False)
            speed(True)

            def pick(model):
                menu = next(act.menu() for act in app._menu_ref.actions() if act.text().startswith("Codex 模型"))
                menu.aboutToShow.emit()
                pick = next(act for act in menu.actions() if act.data() == model)
                assert not pick.isChecked()
                pick.trigger()
                pump(lambda: cfg.codex_model == model)
                assert not a.answers.history
                assert a.brain.model == a.answers.client.model == model

            a._codex.models = ("gpt-6.1-terra", "gpt-6.3-astra")
            pick("gpt-6.1-terra")
            a.answers.client.live = output("切换测试")
            app.hear({"type": "final", "text": "你看到的屏幕是什么"})
            pump(lambda: "say" in app.callouts and app.callouts["say"].text == "切换测试")
            pick("gpt-6.3-astra")
            a.answers.client.live = output("测试回答")
            app.on_agent({"type": "answer_end", "turn": a.answers.epoch - 1, "text": "迟到的旧回答"})
            assert app.callouts["say"].text == "切换测试"
            app.hear({"type": "final", "text": "你现在用的什么模型"})
            assert cfg.model_label in app.callouts["say"].text
            a.busy = True
            a.control.stop.clear()                 # as when a task is taken on; choosing a model had set it
            a.control.set_state("working")
            app.hear({"type": "final", "text": "这个按钮是什么意思"})
            pump(lambda: app.callouts.get("say") and app.callouts["say"].text == "测试回答")
            assert a.state == "working" and "paused" not in app.callouts        # the task goes on meanwhile
            app.hear({"type": "final", "text": "等一下"})
            assert a.state == "paused" and "paused" in app.callouts
            app.hear({"type": "final", "text": "这个按钮是什么意思"})
            pump(lambda: app.callouts["paused"].text == "测试回答")
            assert "say" not in app.callouts
            assert app.callouts["paused"].chips == [("继续", "resume"), ("停止", "stop")]
            a.busy = False
            a.control.hold.clear()
            a.control.set_state("listening")
            assert "paused" not in app.callouts
            app.on_orb()
            assert app.stt.muted
            old = a.answers.epoch
            app.hear({"type": "speech_start"})
            app.hear({"type": "final", "text": "打开记事本"})
            assert not a._speaking and a.inbox.empty() and a.answers.epoch == old
            app.on_orb()
            app.args.no_stt = False
            app.sync_scenes()
            pump(lambda: bool(a.answers.scenes.frames))
            app.set_typing(True)
            assert app.stt.muted and not a.answers.scenes.frames
            app.set_typing(False)
            pump(lambda: bool(a.answers.scenes.frames))
            app._set("scene_seconds", 0)
            assert not a.answers.scenes.frames and a.answers.scenes.stop is None
            app.panel.hover = True
            QTest.mouseClick(app.panel, Qt.MouseButton.LeftButton, pos=app.panel._minimize_rect().center().toPoint())
            assert not app.callouts.get("say") and app.stt.muted and not a.answers.active
            assert not app._registered and a.inbox.empty() and not app.open and not app.closing
            app.set_open(True)
            app.panel.hover = True
            close = app.panel._close_rect().center().toPoint()
            QTest.mouseClick(app.panel, Qt.MouseButton.RightButton, pos=close)
            assert not app.closing and app.open
            QTest.mouseClick(app.panel, Qt.MouseButton.LeftButton, pos=close)
            assert app.closing and a.control.quit.is_set() and not app.open and not app.panel.isVisible()
            print("Offscreen panel, voice, menu, history, stale replies, minimize and quit checks passed")
        finally:
            app.quit()


if __name__ == "__main__":
    main()
