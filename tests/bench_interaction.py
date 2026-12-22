"""Opt-in cloud smoke test. All screens are generated, the executor is a recorder.
No desktop thread, microphone, accessibility scan or command execution is started.
"""

import argparse
import json
import re
import time
from unittest.mock import patch

from test_realtime import FRAME, fake_agent, wait_for
from bench_answers import dashboard
from localdive.config import DATA, load_env


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--answers", default="")
    ap.add_argument("--repeat", type=int, default=1)
    args = ap.parse_args()
    if not re.fullmatch(r"[\w.-]+", args.name):
        ap.error("bad run name")
    path = DATA / f"interaction-{args.name}.jsonl"
    if path.exists():
        ap.error("choose a new name")
    cfg = load_env()
    if not cfg.get("LD_CLOUD_KEY") or not cfg.get("LD_CLOUD_BASE"):
        ap.error("configure .env first")
    events = []
    a = fake_agent(events.append)
    a.cloud_brain.client.close()
    if args.answers:
        a.cfg.cloud_answer_model = args.answers
    a._build_brain()
    now = dict(FRAME, **{})
    now.update(dashboard(), w=1440, h=900, win_w=1440, win_h=900)
    prev = dashboard(True, width=1080)
    a.answers.scenes.grab.return_value = now
    a.per.screenshot.return_value = now
    a.cloud_brain.warm()

    def record(row):
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(row, flush=True)

    def query(name, query, expected):
        events.clear()
        a.submit(query)
        if not any(e["type"] == "answer_start" for e in events):
            a.stop()
            record(dict(case=name, model="unrouted", ok=False))
            return
        wait_for(lambda: any(e["type"] == "answer_end" for e in events), 11)
        answer = next(e for e in events if e["type"] == "answer_end")
        record(
            dict(
                case=name,
                model=a.answers.client.model,
                ok=bool(not answer["failed"] and re.search(expected, answer["text"])),
                first=answer["first_ms"],
                ms=answer["ms"],
                images=answer["pictures"],
                reply=answer["text"][:90],
            )
        )
        assert not a.input.mock_calls and a.inbox.empty()

    # Never call any action handler, even for a reply that looks like a command.
    commands = []

    def record_only(c):
        commands.append((c, round((time.perf_counter() - start) * 1000)))
        if c.op == "done":
            return "done"
        return "ok"

    a._execute = record_only
    try:
        for i in range(args.repeat):
            a.answers.cancel(clear=True)
            query("two-windows", "左边选中的那行数量和右边会议室号分别是多少？只要这两个值。", r"317.*E-?09")
            query("follow-up", "那右边开会时间呢？只说星期和时间。", r"[四4].*16[:：点]25")
            a.answers.scenes.frames.append((time.monotonic() - 3, prev))
            query("history", "刚才到现在，显示器数量增加了多少？只报差值。", r"(?<!\d)31(?!\d)|三十一")
            query("missing", "画面里显示器的单价多少？看不见就说没显示。", r"没|不见|不清|看不到|无法|未")
            query("chat", "法国的首都是哪里？只说中文名。", r"巴黎")
            a.answers.cancel(clear=True)
            events.clear()
            a.submit("你能看到我的屏幕吗")
            time.sleep(0.20)
            query("interrupt", "右边哪个进度条最长？只说项目名称。", "测试")
            for name, task, want_pic, want_model, check in [
                (
                    "quick",
                    "点击查看",
                    False,
                    a.cloud_brain,
                    lambda c: c.op == "click" and (c.target == 1 or c.name == "查看"),
                ),
                (
                    "complex",
                    "先点查看，然后点设置，最后点保存。",
                    False,
                    a.long_brain,
                    lambda c: c.op == "click" and (c.target == 1 or c.name == "查看"),
                ),
                (
                    "picture",
                    "点击右边窗口中绿色进度条的中间",
                    True,
                    a.picture_brain,
                    lambda c: c.op == "tap" and 865 <= c.xy[0] <= 1255 and 393 <= c.xy[1] <= 432,
                ),
            ]:
                commands.clear()
                a._want_see = want_pic
                a._risk = ""
                a._stop_evt.clear()
                a._budget = a.cfg.max_steps = 1
                with patch("localdive.agent.user32.GetForegroundWindow", return_value=0):
                    start = time.perf_counter()
                    a._model_loop(task)
                record(
                    dict(
                        case=name,
                        model=a.brain.model,
                        ok=bool(commands and a.brain is want_model and check(commands[0][0])),
                        first=commands[0][1] if commands else None,
                        ms=round((time.perf_counter() - start) * 1000),
                        reply=[str(c) for c, _ in commands[:5]],
                    )
                )
            assert not a.input.mock_calls
    finally:
        a.quit()
        a.cloud_brain.client.close()


if __name__ == "__main__":
    main()
