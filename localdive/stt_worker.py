"""Microphone -> voice activity detection -> local SenseVoice or Whisper -> one JSON event per line on stdout.

The Windows installer uses a private CPU runtime and bundled SenseVoice and Silero models.

Events:  {"type":"ready"} {"type":"level","v":0.12} {"type":"speech_start"}
         {"type":"partial","text":"..."} {"type":"final","text":"...","ms":123,"audio_s":1.8}
         {"type":"error","text":"..."}
Control (stdin lines): mute | unmute | silence MS | quit
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

SR = 16000
FRAME = 512                    # 32 ms, the window Silero VAD expects
CTX = 64
START_PROB, END_PROB = 0.5, 0.35
PREROLL_FRAMES = 10            # ~320 ms kept from before speech was detected
MIN_SPEECH_S = 0.25
MAX_UTTER_S = 28.0
EARLY_MS = 190                 # start transcribing this far into a pause
PARTIAL_EVERY_S = 0.7
# what Whisper tends to invent on near-silence
HALLUCINATIONS = ("谢谢观看", "感谢观看", "请订阅", "字幕", "点赞", "订阅", "thank you for watching",
                  "thanks for watching", "subtitles by", "amara.org", "明镜", "优优独播剧场")


def out(ev: dict) -> None:
    sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def patch_cuda_path() -> None:
    """ctranslate2 finds cuBLAS/cuDNN through PATH; add the pip-installed nvidia/*/bin folders."""
    for site_dir in map(Path, sys.path):
        root = site_dir / "nvidia"
        if not root.is_dir():
            continue
        for b in sorted(root.glob("*/bin")):
            if str(b) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")
            try:
                os.add_dll_directory(str(b))
            except (OSError, AttributeError):
                pass


class Vad:
    def __init__(self) -> None:
        import onnxruntime
        so = onnxruntime.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 1
        so.log_severity_level = 4
        bundled = Path(__file__).resolve().parents[1] / "models" / "silero_vad_v6.onnx"
        if bundled.is_file():
            path = str(bundled)
        else:
            from faster_whisper.utils import get_assets_path
            path = os.path.join(get_assets_path(), "silero_vad_v6.onnx")
        self.sess = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"], sess_options=so)
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), dtype="float32")
        self.c = np.zeros((1, 1, 128), dtype="float32")
        self.ctx = np.zeros(CTX, dtype="float32")

    def prob(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.ctx, frame]).reshape(1, -1)
        o, self.h, self.c = self.sess.run(None, {"input": x, "h": self.h, "c": self.c})
        self.ctx = frame[-CTX:].copy()
        return float(np.asarray(o).reshape(-1)[0])


def make_transcriber(args):
    """Return text and optional Whisper confidence scores. SenseVoice has its own event classifier."""
    if args.model.lower().endswith(".onnx"):
        import sherpa_onnx
        recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=args.model, tokens=str(Path(args.model).with_name("tokens.txt")),
            language=args.language or "auto", use_itn=True, num_threads=4, provider="cpu")

        def sensevoice(audio):
            stream = recognizer.create_stream()
            stream.accept_waveform(SR, audio)
            recognizer.decode_stream(stream)
            result = stream.result
            text = result.text.strip() if result.event == "<|Speech|>" else ""
            return text, None, None

        return sensevoice

    os.environ.setdefault("HF_HUB_CACHE", r"D:\AI\hf-cache\hub")
    patch_cuda_path()
    from faster_whisper import WhisperModel
    compute = args.compute or ("float16" if args.device == "cuda" else "int8")
    try:
        model = WhisperModel(args.model, device=args.device, compute_type=compute, local_files_only=True)
    except Exception as e:  # noqa: BLE001 - fall back rather than leave the app deaf
        out({"type": "log", "text": f"{args.model} on {args.device} failed ({e}); falling back to small on cpu"})
        model = WhisperModel("small", device="cpu", compute_type="int8", local_files_only=True)
    prompt = "以下是普通话的句子，使用简体中文。" if (args.language or "zh") == "zh" else None

    def transcribe(audio: np.ndarray) -> tuple[str, float, float]:
        segs, _ = model.transcribe(
            audio, language=args.language or None, beam_size=1, temperature=0.0,
            condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
            initial_prompt=prompt, hotwords=args.hotwords or None)
        segs = list(segs)
        text = "".join(s.text for s in segs).strip()
        lp = float(np.mean([s.avg_logprob for s in segs])) if segs else -9.0
        ns = float(np.max([s.no_speech_prob for s in segs])) if segs else 1.0
        return text, lp, ns

    return transcribe


def endpoint_frames(text: str, normal: int) -> int:
    """Shorten a clear stop or completed question. Give an unfinished lead-in more time."""
    t=text.strip(" ，。!?！？,.\t\r\n")
    if re.fullmatch(r"(?:先)?(?:停|停止|停下|停一下|等一下|等一等|等等|稍等|别动|别点|别按|不要点|不要发|取消|stop|cancel|pause)",t,re.I):
        return min(normal, 6)  # about 190 ms, including the speculative decode
    if re.search(r"(?:我想知道|我想问(?:一下)?|我想让你|你能不能|帮我|麻烦你|我希望你|请你|然后|接着|如果|关于|比如说|我说的是|第一步|帮我把|^那个)$",t):
        return max(normal, 23)  # about 740 ms to continue the sentence
    if (re.search(r"(?:什么|多少|怎么回事|怎么样|哪[里儿个些]|是谁|干嘛|吗|呢|几[行个列点页次]|星期几|对不对|能不能看见)$",t)
            and not re.search(r"输入|键入|写下|写入|发给|发送|搜索|打开|点击|删除|付款|提交|保存",t)):
        return min(normal, 10)
    return normal


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="large-v3-turbo")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--compute", default="")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--hotwords", default="")
    ap.add_argument("--silence-ms", type=int, default=450)
    ap.add_argument("--adaptive-endpoint",action="store_true")
    ap.add_argument("--mic", default="")
    ap.add_argument("--wav", default="", help="test mode: read this 16 kHz mono wav instead of the microphone")
    ap.add_argument("--start-muted", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    try:
        t0 = time.perf_counter()
        transcribe = make_transcriber(args)
        vad = Vad()
        transcribe(np.zeros(SR, dtype="float32"))
        out({"type": "log", "text": f"speech model ready in {time.perf_counter() - t0:.1f}s"})
    except Exception as e:  # noqa: BLE001
        out({"type": "error", "text": f"speech model failed to load: {e}"})
        return 1

    def plausible(text: str, lp: float | None, ns: float | None) -> bool:
        if not text or len(text.strip(" 。，,.!?！？")) < 1:
            return False
        low = text.lower()
        if lp is None or ns is None:
            # SenseVoice has no Whisper confidence scores. These words can be
            # real commands ("打开字幕", "取消订阅"). Do not filter them out.
            return True
        if any(h in low for h in HALLUCINATIONS) and (lp < -0.45 or ns > 0.4):
            return False
        return not (ns > 0.6 and lp < -0.62) and lp > -1.2

    frames: queue.Queue[tuple[float, np.ndarray] | None] = queue.Queue()
    muted = threading.Event()
    wait_frames = [max(2, int(args.silence_ms / 32))]     # how long a pause ends a sentence; `silence MS` changes it
    if args.start_muted:
        muted.set()
    quit_evt = threading.Event()

    def control() -> None:
        for line in sys.stdin:
            cmd = line.strip().lower()
            if cmd == "mute":
                muted.set()
            elif cmd == "unmute":
                muted.clear()
            elif cmd.startswith("silence "):
                try:
                    wait_frames[0] = max(2, int(int(cmd.split()[1]) / 32))
                except (ValueError, IndexError):
                    pass
            elif cmd == "quit":
                quit_evt.set()
                frames.put(None)
                return
        if not args.wav:   # parent went away
            quit_evt.set()
            frames.put(None)

    threading.Thread(target=control, daemon=True).start()

    stream = None
    if args.wav:
        import wave
        with wave.open(args.wav, "rb") as w:
            if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
                out({"type": "error", "text": "test wav must be 16 kHz mono 16-bit"})
                return 1
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
        pcm = np.concatenate([np.zeros(SR // 2, "float32"), pcm, np.zeros(SR * 2, "float32")])

        def feed() -> None:
            for i in range(0, len(pcm) - FRAME, FRAME):
                frames.put((time.perf_counter(), pcm[i:i + FRAME].copy()))
                time.sleep(FRAME / SR)
            frames.put(None)

        threading.Thread(target=feed, daemon=True).start()
    else:
        try:
            import sounddevice as sd

            def cb(indata, _n, _t, status) -> None:
                frames.put((time.perf_counter(), indata[:, 0].copy()))

            dev = None
            if args.mic:
                dev = int(args.mic) if args.mic.isdigit() else args.mic
            stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=FRAME,
                                    device=dev, callback=cb)
            stream.start()
        except Exception as e:  # noqa: BLE001
            out({"type": "error", "text": f"microphone unavailable: {e}"})
            return 2

    out({"type": "ready"})
    pre: list[np.ndarray] = []
    buf: list[np.ndarray] = []
    speaking = False
    above = 0
    silence = 0
    early: tuple[str, float | None, float | None, int] | None = None  # text, scores, decode ms
    last_partial = 0.0
    last_level = 0.0
    last_voice = 0.0
    partial_every = 0.48 if args.model.lower().endswith(".onnx") else PARTIAL_EVERY_S
    early_frames = max(1, int(EARLY_MS / 32))

    while not quit_evt.is_set():
        item = frames.get()
        if item is None:
            break
        captured, f = item
        if len(f) != FRAME:
            continue
        now = time.perf_counter()
        if now - last_level > 0.066:
            last_level = now
            out({"type": "level", "v": round(float(np.sqrt(np.mean(f * f))), 4)})
        if muted.is_set():
            if speaking:
                speaking, buf, early = False, [], None
                vad.reset()
            pre.clear()
            continue
        p = vad.prob(f)
        if not speaking:
            pre.append(f)
            if len(pre) > PREROLL_FRAMES:
                pre.pop(0)
            above = above + 1 if p >= START_PROB else 0
            if above >= 2:
                speaking, buf, silence, early, above = True, list(pre), 0, None, 0
                pre.clear()
                last_voice = captured
                last_partial = now
                out({"type": "speech_start"})
            continue

        buf.append(f)
        if p < END_PROB:
            silence += 1
        else:
            last_voice = captured
            if silence:
                early = None       # they kept talking; the early pass is stale
            silence = 0
        dur = len(buf) * FRAME / SR
        limit = endpoint_frames(early[0],wait_frames[0]) if early and args.adaptive_endpoint else wait_frames[0]
        finished = silence >= limit or dur >= MAX_UTTER_S
        if not finished and silence == early_frames and dur >= MIN_SPEECH_S:
            t0 = time.perf_counter()
            text, lp, ns = transcribe(np.concatenate(buf))
            ms = round((time.perf_counter() - t0) * 1000)
            early = (text, lp, ns, ms)
            out({"type": "partial", "text": text, "ms": ms})
            if args.adaptive_endpoint and silence >= endpoint_frames(text,wait_frames[0]):
                finished = True
        elif not finished and silence == 0 and now - last_partial > partial_every and frames.qsize() < 3:
            last_partial = now
            text, _, _ = transcribe(np.concatenate(buf))
            if text:
                out({"type": "partial", "text": text})
        if finished:
            speech_s = (len(buf) - silence) * FRAME / SR
            if speech_s >= MIN_SPEECH_S:
                if early is not None:
                    text, lp, ns, ms = early
                else:
                    t0 = time.perf_counter()
                    text, lp, ns = transcribe(np.concatenate(buf))
                    ms = round((time.perf_counter() - t0) * 1000)
                # Include time spent waiting in the audio queue, even during a slow preview.
                endpoint_ms = round((time.perf_counter() - last_voice) * 1000)
                scores = {} if lp is None else {"logprob": round(lp, 2), "no_speech": round(ns, 2)}
                out({"type": "final" if plausible(text, lp, ns) else "dropped", "text": text,
                     "ms": ms, "audio_s": round(speech_s, 2), "endpoint_ms": endpoint_ms, **scores})
            else:
                out({"type": "dropped", "text": ""})
            speaking, buf, silence, early = False, [], 0, None
    if stream is not None:
        stream.stop()
        stream.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
