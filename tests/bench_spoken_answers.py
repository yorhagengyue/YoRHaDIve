"""Synthetic WAV -> actual live STT -> isolated agent -> real text-only cloud answers.
Uses only test_e2e and PIL-generated images. The agent desktop worker never starts.
"""

import argparse
import json
import queue
import re
import statistics
import tempfile
import time
import wave
from pathlib import Path

from test_realtime import fake_agent
from localdive.config import Config, DATA, load_env
from localdive.stt import Stt
from bench_answers import dashboard
from bench_scenes import sheet


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--model")
    p.add_argument("--google", action="store_true", help="Use direct Gemini with the configured relay as backup")
    args = p.parse_args()
    if not re.fullmatch(r"[\w.-]+", args.name):
        p.error("invalid run name")
    path = DATA / f"spoken-{args.name}.jsonl"
    if path.exists():
        p.error("choose a new name")
    assert load_env().get("LD_CLOUD_KEY")
    if args.google and not load_env().get("GEMINI_API_KEY"):
        p.error("GEMINI_API_KEY required in the ignored .env")
    clips = sorted((DATA / "test_e2e").glob("cmd*.wav"))
    targets = [r"(?<!\d)317(?!\d)", r"E[- ]?09", r"(?<!\d)31(?!\d)|三十一", r"刘琴", r"R7Q[- ]?41",
               r"没|无法|未|不见|看不到", "巴黎"]
    assert len(clips) == len(targets)
    q = queue.Queue()

    def send(ev):
        if ev["type"] in (
            "speech_start",
            "partial",
            "final",
            "dropped",
            "answer_preview",
            "answer_end",
            "closed",
            "error",
        ):
            q.put((time.perf_counter(), ev))

    agent = fake_agent(send)
    agent.fast = None
    agent.cloud_brain.client.close()
    if args.model:
        agent.cfg.cloud_answer_model = args.model
    agent.cfg.gemini_answers = args.google
    agent._build_brain()
    now = dashboard()
    before = dashboard(True, 1080)
    dense = sheet(2, 1440)
    agent.answers.scenes.grab.side_effect = lambda edge: now if turn < 3 else dense
    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        file = Path(folder) / "spoken.wav"
        with wave.open(str(file), "wb") as joined:
            joined.setparams((1, 2, 16000, 0, "NONE", ""))
            for clip in clips:
                with wave.open(str(clip), "rb") as source:
                    assert source.getparams()[:3] == (1, 2, 16000)
                    joined.writeframes(source.readframes(source.getnframes()))
                joined.writeframes(bytes(16000 * 2 * 5))
        worker = Stt(Config.load(), send, str(file))
        worker.muted = False
        worker.start()
        agent.answers.warm_google()
        agent.cloud_brain.warm()
        turn = 0
        result = []

        def save(item):
            result.append(item)
            with path.open("a", encoding="utf8") as out:
                out.write(json.dumps(item, ensure_ascii=False) + "\n")
            print(item, flush=True)

        try:
            row = None
            while turn < len(clips):
                stamp, ev = q.get(timeout=32)
                kind = ev["type"]
                if kind.startswith("answer_") and ev["turn"] != agent.answers.epoch:
                    continue
                if kind == "speech_start":
                    agent.hearing()
                    if row:
                        row.update(interrupted=True, waited_ms=round((stamp - origin) * 1000), ok=False)
                        save(row)
                        row = None
                        turn += 1
                elif kind == "partial":
                    agent.preview(ev["text"])
                elif kind == "final":
                    if turn in (0, 3, 6):
                        agent.answers.cancel(clear=True)
                    if turn == 2:
                        agent.answers.scenes.frames.append((time.monotonic() - 4, before))
                    origin = stamp - ev["endpoint_ms"] / 1000
                    row = dict(
                        i=turn + 1, model=agent.answers.select()[0].model, heard=ev["text"], endpoint=ev["endpoint_ms"]
                    )
                    agent.submit(ev["text"])
                    assert agent.inbox.empty(), ("unrouted", turn + 1, ev["text"])
                elif kind == "answer_preview" and row:
                    row.setdefault("first", round((stamp - origin) * 1000))
                elif kind == "answer_end" and row:
                    ms = round((stamp - origin) * 1000)
                    row.setdefault("first", ms)
                    row.update(
                        ms=ms,
                        pictures=ev["pictures"],
                        google=ev["google"],
                        fallback=ev["fallback"],
                        failed=ev["failed"],
                        model=(agent.answers.google.model if ev["google"] else
                               agent.answers.fallback.model if ev["fallback"] and not args.google else
                               agent.answers.client.model),
                        reply=ev["text"][:120],
                        ok=bool(not ev["failed"] and re.search(targets[turn], ev["text"], re.I)),
                    )
                    save(row)
                    turn += 1
                    row = None
                elif kind in ("closed", "error", "dropped"):
                    raise RuntimeError(f"STT {kind}, turn {turn + 1}")
            assert not agent.input.mock_calls
            answered = [r for r in result if "ms" in r and not r.get("failed")]
            print(
                sum(r["ok"] for r in result),
                "/",
                turn,
                "interrupted", sum(bool(r.get("interrupted")) for r in result),
                "failed", sum(bool(r.get("failed")) for r in result),
                "first",
                statistics.median(r["first"] for r in answered) if answered else None,
                "total",
                statistics.median(r["ms"] for r in answered) if answered else None,
            )
        finally:
            agent.quit()
            worker.close()
            agent.cloud_brain.client.close()


if __name__ == "__main__":
    main()
