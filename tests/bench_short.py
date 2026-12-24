"""What short sounds are taken for: is 停 heard, and what else is taken for it.

    python tests/bench_short.py SOUNDS --model FOLDER [--out rows.jsonl] [--gain 1.0] [--shifts 2]

SOUNDS holds one folder for each thing that was said or made, with its sounds in it (wav, 16 bit): 停/a.wav, 等一下/b.wav,
咳嗽/c.wav. A folder whose name is a word that acts at once must stop the work, every other must not. No microphone, no
window and no waiting: the sound goes through the worker's own voice detector, `Ears` and recogniser on a clock of its own,
and a reading takes on that clock what it took to compute. Every sound is judged five times: as before, with the second
reading (a), with the shortest sounds read too (b), with Team and its like taken for 停 while it works (c), and with all three.
b.names.txt beside b.wav: what was on the screen, a name on each line. Run it with the Python of the speech worker, and by
itself if the times are to mean something.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from spacedive import stt_worker as W  # noqa: E402
from spacedive.config import Config  # noqa: E402
from spacedive.dialogue import ending  # noqa: E402
from spacedive.routing import Ctx, decide, on_partial  # noqa: E402

MODES = {"before": (0, 9, False), "a": (W.AGAIN_S, 9, False), "b": (0, 2, False), "c": (0, 9, True), "abc": (W.AGAIN_S, 2, True)}


def sound(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise SystemExit(f"{path}: not 16 bit")
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32").reshape(-1, w.getnchannels()).mean(1) / 32768
        rate = w.getframerate()
    if rate != W.SR and len(x):
        n, spec = round(len(x) * W.SR / rate), np.fft.rfft(x)
        full = np.zeros(n // 2 + 1, spec.dtype)
        k = min(len(full), len(spec))
        full[:k] = spec[:k]
        x = (np.fft.irfft(full, n) * n / len(x)).astype("float32")
    return x


def room(n: int, level: float, seed: int) -> np.ndarray:
    if not level:
        return np.zeros(n, "float32")
    spec = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    x = np.fft.irfft(spec / np.maximum(np.fft.rfftfreq(n, 1 / W.SR), 40) ** 0.8, n)
    return (x / np.sqrt(np.mean(x * x)) * level).astype("float32")


class Reader:
    """The recogniser, which reads the same sound once only."""

    def __init__(self, transcribe) -> None:
        self.transcribe, self.known, self.spent = transcribe, {}, 0.0

    def __call__(self, audio):
        key = audio.tobytes()
        if key not in self.known:
            t = time.perf_counter()
            got = self.transcribe(audio)
            self.known[key] = got, time.perf_counter() - t
        got, took = self.known[key]
        self.spent += took
        return got


def hear(x: np.ndarray, probs: list[float], reader: Reader, again: float, scraps: int, sounds_like: bool) -> dict:
    """One sound, from the first frame to the last word about it."""
    W.AGAIN_S, W.SCRAP_FRAMES = again, scraps
    t, jobs, running, events = 0.0, [], None, []
    offline = W.Offline(reader)
    reads = first = 0

    def ask(job):
        jobs[:] = [j for j in jobs if j.final is not None] + [job]

    ears = W.Ears(ask, lambda ev: events.append((t, ev)), now=lambda: t)
    for i, p in enumerate(probs):
        end = (i + 1) * W.FRAME / W.SR
        while True:                                          # readings that come back before this frame is there
            if running is None and jobs:
                job, reader.spent = jobs.pop(0), 0.0
                got = offline.read(job)
                running = max(t, job.at) + reader.spent, job, got, reader.spent
                reads += 1
                first += reader.spent
            if running is None or running[0] > end:
                break
            (t, job, got, took), running = running, None
            ears.read(job, *got, round(took * 1000))
        t = end
        ears.frame(t, x[i * W.FRAME:(i + 1) * W.FRAME], p)
    row = {"heard": [ev["text"] for _, ev in events if ev["type"] == "final"], "dropped": [ev["why"] for _, ev in events if ev["type"] == "dropped"],
           "reads": reads, "read_ms": round(first * 1000), "acts": "", "at": None,
           "voice_s": [ev["voice_s"] for _, ev in events if ev["type"] == "final"],
           "finals": [round(at, 3) for at, ev in events if ev["type"] == "final"]}
    for at, ev in events:                                    # what the app makes of it while it works
        if ev["type"] not in ("partial", "final"):
            continue
        ctx = Ctx(state="working", duration=ev.get("voice_s") if sounds_like else None)
        d = on_partial(ev["text"], ev.get("stable", False), ctx) if ev["type"] == "partial" else decide(ev["text"], ctx)
        if d and d.kind in ("stop", "hold"):
            row.update(acts=d.kind, at=round(at, 3), by=ev["text"])
            break
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("sounds", type=Path)
    ap.add_argument("--model", default=str(ROOT / "models" / "x-asr"))
    ap.add_argument("--vad", default="", help="the folder that holds models/, if this tree has none")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--noise", type=float, default=0.0, help="a room laid under it, mostly a low rumble; 0.004 is an ordinary one")
    ap.add_argument("--lead", type=float, default=0.5, help="seconds before the sound; after a long silence the detector takes longer to notice a voice")
    ap.add_argument("--shifts", type=int, default=1, help="how often each sound, every time cut into frames elsewhere")
    ap.add_argument("--part", default="0/1", help="i/n: only every n-th sound, to run several at once")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.vad:
        W.__file__ = str(Path(args.vad).resolve() / "spacedive" / "stt_worker.py")
    vad = W.Vad()
    W.__file__ = str(ROOT / "spacedive" / "stt_worker.py")
    args.hotwords, args.names, args.language, args.device, args.compute = Config().stt_hotwords, (), "zh", "cpu", ""
    reader = Reader(W.make_transcriber(args))
    reader(np.zeros(W.SR, "float32"))
    i, n = map(int, args.part.split("/"))
    files = [(d.name, f, k) for d in sorted(args.sounds.iterdir()) if d.is_dir() for f in sorted(d.glob("*.wav")) for k in range(args.shifts)][i::n]
    out = args.out.open("w", encoding="utf-8") if args.out else None
    rows = []
    for name, f, k in files:
        x = sound(f) * args.gain
        loud = np.flatnonzero(np.abs(x) > 0.02 * max(1e-9, np.abs(x).max()))
        lead = round(args.lead * W.SR) + k * W.FRAME // args.shifts
        ends = (lead + (int(loud[-1]) if len(loud) else 0)) / W.SR
        x = np.concatenate([np.zeros(lead, "float32"), x, np.zeros(W.SR * 5 // 2, "float32")])
        x += room(len(x), args.noise, len(rows))
        vad.reset()
        probs = [vad.prob(x[j:j + W.FRAME]) for j in range(0, len(x) - W.FRAME, W.FRAME)]
        reader.known.clear()
        beside = f.with_suffix(".names.txt")
        args.names = tuple(beside.read_text("utf-8").split("\n")) if beside.is_file() else ()
        row = {"said": name, "file": f.name, "shift": k, "ends": round(ends, 3), **{m: hear(x, probs, reader, *how) for m, how in MODES.items()}}
        rows.append(row)
        if out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    if out:
        out.close()
    show(rows)
    return 0


def show(rows: list[dict]) -> None:
    by = defaultdict(list)
    for r in rows:
        by[r["said"]].append(r)
    for order in (True, False):
        print("\nmust stop the work" if order else "\nmust not stop it")
        for name, some in by.items():
            if (ending(name) == "now") != order:
                continue
            hits = "  ".join(f"{m} {sum(bool(r[m]['acts']) for r in some):3d}" for m in MODES)
            late = sorted(r["abc"]["at"] - r["ends"] for r in some if r["abc"]["acts"])
            more = sum(r["abc"]["read_ms"] - r["before"]["read_ms"] for r in some) / len(some)
            print(f"  {name:12s} of {len(some):4d}: {hits}   +{more:.0f} ms reading" +
                  (f"   {late[len(late) // 2]:.2f} s, at most {late[-1]:.2f} s" if late and order else ""))
            wrong = Counter(r["abc"].get("by") or "/".join(r["abc"]["heard"]) or "nothing" for r in some if bool(r["abc"]["acts"]) != order)
            if wrong:
                print("      " + ", ".join(f"{w} {n}" for w, n in wrong.most_common(8)))
    changed = [(r["said"], r["before"]["heard"], r["abc"]["heard"]) for r in rows if ending(r["said"]) != "now" and r["before"]["heard"] != r["abc"]["heard"]]
    print(f"\nother words than before, where no order was given: {len(changed)}")
    for c in changed[:20]:
        print("  ", *c)


if __name__ == "__main__":
    raise SystemExit(main())
