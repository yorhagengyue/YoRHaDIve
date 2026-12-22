"""Run with the speech interpreter. No mic. Files come from tests/make_speech.ps1."""

import argparse
import json
from pathlib import Path
import re
import statistics
import sys
import time
from types import SimpleNamespace
import wave

import numpy as np
import sherpa_onnx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from localdive.stt_worker import Vad, FRAME, SR, END_PROB, make_transcriber

DATA = ROOT / "data"


def normal(text):
    return re.sub(r"[^\w]", "", text.lower()).replace("1", "一").replace("2", "二")


def edit_distance(left, right):
    v = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        q = [i]
        for j, b in enumerate(right, 1):
            q.append(min(q[-1] + 1, v[j] + 1, v[j - 1] + (a != b)))
        v = q
    return v[-1]


def audio(vad, path):
    with wave.open(str(path), "rb") as w:
        assert w.getparams()[:3] == (1, 2, SR)
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768
    signal = np.pad(pcm, (10 * FRAME, SR))
    vad.reset()
    active = [i for i in range(0, len(signal) - FRAME, FRAME) if vad.prob(signal[i : i + FRAME]) > END_PROB]
    if not active:
        return signal
    return signal[max(0, active[0] - 8 * FRAME) : active[-1] + 6 * FRAME]


def recognizer(name, threads):
    if name.startswith("sense"):
        args = SimpleNamespace(
            language="auto" if name.endswith("auto") else "zh", model=str(DATA / "sensevoice" / "model.int8.onnx")
        )
        transcribe = make_transcriber(args)
        return lambda x: transcribe(x)[0]
    base = DATA / "asr-bench" / name
    tokens = str(base / "tokens.txt")
    if name.startswith("streaming"):
        r = sherpa_onnx.OnlineRecognizer.from_paraformer(
            tokens=tokens,
            encoder=str(base / "encoder.int8.onnx"),
            decoder=str(base / "decoder.int8.onnx"),
            num_threads=threads,
        )

        def run(x):
            s = r.create_stream()
            s.accept_waveform(SR, np.concatenate([x, np.zeros(SR, dtype="float32")]))
            s.input_finished()
            while r.is_ready(s):
                r.decode_stream(s)
            return r.get_result(s)

        return run
    if name.startswith("fire-red"):
        r = sherpa_onnx.OfflineRecognizer.from_fire_red_asr_ctc(
            model=str(base / "model.int8.onnx"), tokens=tokens, num_threads=threads
        )
    elif name.startswith("qwen3-asr"):
        r = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(base / "conv_frontend.onnx"),
            encoder=str(base / "encoder.int8.onnx"),
            decoder=str(base / "decoder.int8.onnx"),
            tokenizer=str(base / "tokenizer"),
            num_threads=threads,
            max_new_tokens=64,
        )
    else:
        r = sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(base / "model.int8.onnx"), tokens=tokens, num_threads=threads
        )

    def run(x):
        s = r.create_stream()
        s.accept_waveform(SR, x)
        r.decode_stream(s)
        return s.result.text

    return run


def main():
    p = argparse.ArgumentParser()
    p.add_argument("names", nargs="+")
    p.add_argument("--voices", nargs="+", default=["interactive", "kangkang", "yaoyao"])
    p.add_argument("--corpus", default="interactive")
    p.add_argument("--threads", type=int, default=4)
    args = p.parse_args()
    lines = (ROOT / "tests" / f"speech_{args.corpus}.txt").read_text("utf-8-sig").splitlines()
    vad = Vad()
    prompts = [
        (v, i, q, audio(vad, DATA / f"test_{v}" / f"cmd{i:02}.wav"))
        for v in args.voices
        for i, q in enumerate(lines, 1)
    ]
    for name in args.names:
        f = recognizer(name, args.threads)
        f(prompts[0][-1])
        rows = []
        for v, i, expected, x in prompts:
            start = time.perf_counter()
            heard = f(x)
            ms = round((time.perf_counter() - start) * 1000, 1)
            dist = edit_distance(normal(expected), normal(heard))
            rows.append(dict(voice=v, i=i, expected=expected, heard=heard, ms=ms, dist=dist))
        path = DATA / f"asr-{args.corpus}-{name}.json"
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        ok = sum(r["dist"] == 0 for r in rows)
        cer = sum(r["dist"] for r in rows) / sum(len(normal(r["expected"])) for r in rows)
        print(
            name,
            ok,
            "/",
            len(rows),
            "CER",
            round(cer, 3),
            "median",
            statistics.median(r["ms"] for r in rows),
            "p90",
            sorted(r["ms"] for r in rows)[int(0.90 * len(rows)) - 1],
            flush=True,
        )
        del f


if __name__ == "__main__":
    main()
