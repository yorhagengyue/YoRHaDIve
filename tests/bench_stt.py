"""Replay tests/make_speech.ps1 output through the configured worker, without running any actions."""

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spacedive.config import Config, DATA  # noqa: E402
from spacedive.stt import WORKER  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("--silence", type=int)
    args = parser.parse_args()
    cfg = Config.load()
    if args.silence:
        cfg.silence_ms = args.silence
    files = sorted((DATA / ("test_interactive" if args.interactive else "test_audio")).glob("cmd*.wav"))
    if not files:
        raise SystemExit("Run tests/make_speech.ps1 first")
    with tempfile.TemporaryDirectory() as folder:
        wav = Path(folder) / "commands.wav"
        with wave.open(str(wav), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", ""))
            for f in files:
                with wave.open(str(f), "rb") as source:
                    if source.getparams()[:3] != (1, 2, 16000):
                        raise ValueError(f"Expected 16 kHz mono PCM16 in {f}")
                    target.writeframes(source.readframes(source.getnframes()))
                    target.writeframes(bytes(24000))
        command = [
            cfg.stt_python,
            "-u",
            str(WORKER),
            "--model",
            cfg.stt_model,
            "--device",
            cfg.stt_device,
            "--language",
            cfg.stt_language,
            "--hotwords",
            cfg.stt_hotwords,
            "--silence-ms",
            str(cfg.silence_ms),
            "--wav",
            str(wav),
        ]
        if cfg.adaptive_endpoint:
            command.append("--adaptive-endpoint")
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, encoding="utf-8", timeout=180
        )
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    finals = [e for e in events if e["type"] == "final"]
    for e in events:
        if e["type"] in ("final", "dropped", "error"):
            print(e)
    if result.returncode or len(finals) != len(files) or any(e["type"] == "dropped" for e in events):
        raise SystemExit(f"Expected one final per clip, got {len(finals)} for {len(files)} clips")
    if args.interactive:
        import re

        lines = (Path(__file__).with_name("speech_interactive.txt")).read_text("utf-8-sig").splitlines()
        for i, (text, ev) in enumerate(zip(lines, finals), 1):
            heard = re.sub(r"[^\w]", "", ev["text"]).replace("1", "一").replace("2", "二")
            if heard != text:
                print("mismatch", i, text, heard)
    for key in ("ms", "endpoint_ms"):
        print(f"{key} median = {statistics.median(e[key] for e in finals)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
