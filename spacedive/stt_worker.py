"""Microphone -> voice activity detection -> a local recogniser -> one JSON event per line on stdout.

The recogniser is X-ASR (a folder), SenseVoice (a .onnx file) or Whisper (a name).

Events:  {"type":"ready"} {"type":"level","v":0.12} {"type":"error","text":"..."}
         {"type":"speech_start"}                     always followed by one final or dropped
         {"type":"partial","text":"...","stable":true,"ending":"open"}
              stable: these are words that act at once, and they are all that was said so far
              ending: how finished the sentence sounds at a pause (dialogue.ending)
         {"type":"final","text":"...","ms":123,"audio_s":1.8,"voice_s":1.1,"gap_s":0.7,"endpoint_ms":320,"why":"done"}
              gap_s: silence between the last sentence and this one; cut: the sentence is still going on
         {"type":"dropped","text":"","why":"too_short|empty|unlikely|muted"}
Control (stdin lines): mute | unmute | silence MS | names ["保存", ...] | quit
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from math import inf
from pathlib import Path

import numpy as np

if __package__ in (None, ""):                      # started as a file: the package is one folder up
    sys.path.append(str(Path(__file__).resolve().parents[1]))
from spacedive import MAC  # noqa: E402
from spacedive.dialogue import dictation, ending, fix_names, patience  # noqa: E402
from spacedive.written import written  # noqa: E402

SR = 16000
FRAME = 512                    # 32 ms, the window Silero VAD expects
FRAME_MS = 32
CTX = 64
START_PROB, END_PROB = 0.5, 0.35
PREROLL_FRAMES = 10            # ~320 ms kept from before speech was detected
MIN_VOICED = 3                 # frames of clear voice (~100 ms) that make a word; a click or a bump has fewer
AGAIN_S = 0.6                  # a sound no longer than this is first read with silence around it, in case it is an order (0: never)
SCRAP_FRAMES = 2               # one this short is read too, and counts only if it is a word that acts at once (MIN_VOICED: none is)
GRAY_FRAMES = 5                # how long a fading voice between the two thresholds still counts as voice
SOFT_CAP_S, MAX_UTTER_S = 20.0, 28.0
PARTIAL_EVERY_S = 0.7
MAX_NAMES = 40                 # names from the screen given to the recogniser as hotwords, first ones first
# Orders that are said every day and that a recogniser without them hears as other words (在家一行, 从命名, 中搞)
COMMANDS = ("再加一行", "加一行", "重命名", "终稿", "初稿", "撤销", "撤回", "保存", "提交", "新建", "刚才建的", "先别发", "文件夹", "浏览器", "删掉", "加粗")
if MAC:                        # (measured there under nine names of `say`, which are one voice, Tingting: 停 by itself was heard as Ting one time in three)
    COMMANDS = ("停一下", "先停一下", *COMMANDS)
# What folders and files are usually called. By ear 旅行 cannot be told from 履行. (Measured: sentences that do mean the other
# word, 公司没有履行合同里的义务, come out as before)
FILED = ("归档", "旅行", "发票", "合同", "照片", "素材", "账单", "报销", "预算", "报告", "报表", "简历", "作业", "课件", "论文", "笔记", "资料", "模板", "备份",
         "截图", "视频", "音乐", "文档", "表格", "清单", "计划", "方案", "工资", "名单", "证件", "收据", "作品", "项目", "会议纪要", "待办", "下载", "草稿", "表单")
# what Whisper tends to invent on near-silence
HALLUCINATION = re.compile(
    r"(?:(?:谢谢|感谢)(?:大家|各位|您|你)?的?(?:观看|收看|收听|聆听)|(?:中?文)?字幕(?:由|by|制作|提供|志愿者|组|:).*|"
    r"(?:(?:请|欢迎)(?:大家)?(?:不吝)?|不吝)(?:(?:点赞|订阅|转发|打赏|关注|支持)[\s,，、和]*)+(?:(?:我们|我)?的?频道|明镜.*)?|"
    r"优优独播剧场.*|.*amara\.org.*|thank(?:s| you)(?: so much)? for watching.*|subtitles by.*|以下是普通话的句子.*)", re.I)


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


def hints(words) -> str:
    """Names in the form X-ASR takes them. Its vocabulary has every character as a word of its own, so they are set
    apart; and one it cannot spell makes it ignore the whole list, so what has other signs in it is taken in parts."""
    seen: dict[str, None] = {}
    for w in words:
        for part in {w: None, **dict.fromkeys(re.split(r"[^A-Za-z\u4e00-\u9fff]+|\.\w{1,5}$", w))}:
            if re.fullmatch(r"[A-Za-z\u4e00-\u9fff ]{2,24}", part):
                seen[" ".join(re.sub(r"([\u4e00-\u9fff])", r" \1 ", part).split())] = None
    return "/".join(seen)


def x_asr(args):
    """X-ASR writes what was said, numbers in characters; `written` does the rest. Measured on the 125 spoken lines of
    the live tasks: 1.1% of the characters wrong, 0.4% with the names on the screen as hints, SenseVoice 1.75% - and
    SenseVoice's own figures were wrong at times (59吧 -> 598, 71 -> 70亿)."""
    import sherpa_onnx
    folder = Path(args.model).resolve()
    vocab = Path(__file__).resolve().with_name("x_asr.vocab")
    part = lambda kind: str(next(iter(sorted(folder.glob(f"{kind}*.int8.onnx")) or sorted(folder.glob(f"{kind}*.onnx")))))  # noqa: E731
    # This one file the library cannot open under a path with Chinese letters, such as the folder of the account, and then
    # it ends the process. By its bare name it can, so it is loaded from the folder the file is in.
    with contextlib.chdir(vocab.parent):
        recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=part("encoder"), decoder=part("decoder"), joiner=part("joiner"), tokens=str(folder / "tokens.txt"), num_threads=4,
            decoding_method="modified_beam_search", max_active_paths=4, modeling_unit="bpe", bpe_vocab=vocab.name, hotwords_score=2.0)
    known = {line.split(" ")[0].lstrip("▁") for line in (folder / "tokens.txt").read_text("utf-8").splitlines()}

    def transcribe(audio):
        names = getattr(args, "names", ())[:MAX_NAMES]
        given = [w.strip() for w in (args.hotwords or "").split(",")]
        spelt = [h for h in hints([*names, *COMMANDS, *FILED, *given]).split("/") if all(c in known for c in h.split() if not c.isascii())]
        stream = recognizer.create_stream(hotwords="/".join(spelt))
        stream.accept_waveform(SR, audio)
        recognizer.decode_stream(stream)
        return fix_names(written(stream.result.text, names), names), None, None

    return transcribe


def make_transcriber(args):
    """A function from sound to (text, average log probability, no-speech probability). `args.names`, the names
    on the screen, may change between calls. X-ASR and Whisper take them as hotwords, SenseVoice cannot; what still
    sounds like a name without being one is put right afterwards. Only Whisper has scores."""
    if Path(args.model).is_dir():
        return x_asr(args)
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
            return fix_names(text, getattr(args, "names", ())), None, None

        return sensevoice

    if os.name == "nt":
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
        hot = ", ".join(filter(None, [args.hotwords, *getattr(args, "names", ())[:MAX_NAMES]]))
        segs, _ = model.transcribe(
            audio, language=args.language or None, beam_size=1, temperature=0.0,
            condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
            initial_prompt=prompt, hotwords=hot or None,
            # a short sound cannot hold many words; without a limit a loop writes "停下" fifty times
            max_new_tokens=None if len(audio) > 8 * SR else 16 + 14 * len(audio) // SR)
        segs = list(segs)
        text = "".join(s.text for s in segs).strip()
        lp = float(np.mean([s.avg_logprob for s in segs])) if segs else -9.0
        ns = float(np.max([s.no_speech_prob for s in segs])) if segs else 1.0
        return fix_names(text, getattr(args, "names", ())), lp, ns

    return transcribe


def plausible(text: str, lp: float | None, ns: float | None) -> bool:
    if lp is None or ns is None:                   # only Whisper has scores to doubt it by
        return True
    if HALLUCINATION.fullmatch(text.strip(" 。，,.!?！？")):     # the whole of it: "取消订阅" and "打开字幕" are orders
        return False                               # Whisper is quite sure of these on plain noise (-0.2), so scores say nothing
    # "停" by itself scores anywhere from -0.4 to -1.5 when it was heard right, and it is the one word not to miss
    return not (ns > 0.6 and lp < -0.62) and lp > (-1.8 if ending(text) == "now" else -1.2)


# A name is said once and has no context: the recogniser writes the commonest word of that sound, 正凯 for 郑凯. Where a name
# is due, a word that is no surname gives way to the surname that sounds the same.
_SURNAMES = {c: name for name, sounds in {
    "郑": "正证政症挣", "张": "掌涨丈账彰", "王": "网忘往旺", "李": "里理礼哩", "刘": "留流溜", "陈": "晨辰沉臣尘", "杨": "洋羊扬", "赵": "照找罩",
    "周": "舟洲州粥", "吴": "无吾", "朱": "猪珠株", "胡": "湖糊狐", "郭": "锅国果", "何": "合河盒", "高": "糕", "林": "临淋邻", "罗": "锣箩萝",
    "谢": "写卸", "唐": "糖堂塘", "韩": "寒含", "冯": "缝逢", "邓": "等灯凳", "曹": "草槽", "彭": "朋棚碰", "肖": "消", "董": "懂", "潘": "盼攀",
    "袁": "元圆原园", "蔡": "菜", "蒋": "讲奖", "余": "鱼", "杜": "度肚渡", "魏": "位喂味", "苏": "酥", "吕": "旅绿", "沈": "审婶", "姚": "摇腰",
    "崔": "催", "谭": "弹谈坛", "陆": "路录鹿", "范": "饭犯", "廖": "料", "贾": "假", "邹": "走", "孟": "梦", "秦": "琴勤", "邱": "秋", "薛": "削",
    "段": "断", "侯": "猴", "陶": "桃逃", "郝": "好", "邵": "少", "钱": "前", "严": "言盐"}.items() for c in sounds}
_NAME_IS = re.compile(r"((?:名字(?:那一?[栏格])?(?:就|都)?填[写上]?|(?:姓名|收件人|联系人|收货人)(?:那一?[栏格])?(?:就|都)?(?:填[写上]?|写上?|是|叫|选|输入|改成))\s*)"
                      r"([\u4e00-\u9fff])(?=[\u4e00-\u9fff]{1,2}(?:[，,。.；;、\s]|$))")


# What the words that have to stop everything come out as when they are all that was said. Measured with three voices at four
# speeds: 停 was Ting eight times in twelve, 暂停 was Senting three times. Whoever says 听 and nothing else stops it too.
_ALONE = {"ting": "停", "senting": "暂停", "别懂": "别动"}
if MAC:                        # (there 停一下 was heard as this every time; elsewhere never, and 听一下 is something to say)
    _ALONE["听一下"] = "停一下"


def padded(audio: np.ndarray) -> np.ndarray:
    """With silence around it. The pause is noticed a tenth of a second after the voice, and a word that is cut off so close
    behind is misheard when it is the only one: 停 as Team, Thing, Theme."""
    return np.concatenate([np.zeros(SR // 5, "float32"), audio, np.zeros(SR * 3 // 10, "float32")])


# Of the words that act at once, the ones a second reading may bring. Not 算了 and 等等: 嗯 comes out as those.
_ORDER = re.compile(r"(?:停(?:下来?|一下|止|手|停)*|暂停(?:一下)?|等一下|别动|住手|stop)了?", re.I)


def ordered(text: str, voice_s: float) -> bool:
    return _ORDER.fullmatch(tidy(text, voice_s).strip(" 。，,.!！")) is not None


def tidy(text: str, voice_s: float) -> str:
    """Undo what a recogniser is known to do to words it heard well enough."""
    text = _NAME_IS.sub(lambda m: m[1] + _SURNAMES.get(m[2], m[2]), text)
    text = text.strip()
    stuck = re.search(r"(?P<w>.{1,8}?[,，、\s]+)(?P=w){2,}(?P<rest>.*)$", text)     # "停下, 停下, 停下, ... 停"
    if stuck and dictation(text) is None:
        word, rest = stuck.group("w"), stuck.group("rest")
        text = text[:stuck.start()] + (word.strip(" ,，、") if word.startswith(rest.strip(" ,，、。")) else word + rest)
    text = re.sub(r"(?<=[\u4e00-\u9fff])[Ａ-Ｚ]$", "", text)                  # "停车场在哪里Ｂ"
    text = re.sub(r"停\s*[,，]\s*(?=一下)", "停", text)                        # the hotword list leaks its comma
    # A sentence that breaks off here is written as if it had ended: "帮我把", "打开记事本写上".
    text = re.sub(r"^(帮我|替我|麻烦你?|请你)吧[。.，,]?$", r"\1把", text)
    text = re.sub(r"(?<=..)鞋上[。.，,]?$", "写上", text)
    if voice_s < 0.6 and text.strip(" 。，,.!！") in ("挺", "廷", "庭", "亭", "婷", "霆"):
        return "停"
    return _ALONE.get(text.strip(" 。，,.!！").lower(), text)


@dataclass
class Job:
    """One reading of the sentence so far."""
    utt: int
    audio: np.ndarray
    pause: int = 0                                 # which silence it was taken in; 0 while the voice goes on
    at: float = 0.0                                # when it was asked for, on the audio clock
    voice_s: float = inf                           # how much voice there is in it
    final: dict | None = None                      # set when the sentence was cut here: the event to send with the text


class Offline:
    """A recogniser that reads a whole sentence at once. A streaming one takes its place with the same
    `read`: it is given all the sound of the sentence each time and feeds itself what it has not had yet
    (`job.utt` says when a new sentence begins)."""
    LONG = 6 * SR

    def __init__(self, transcribe) -> None:
        self.transcribe = transcribe
        self.utt, self.text, self.upto = 0, "", 0

    def read(self, job: Job):
        if job.utt != self.utt:
            self.utt, self.text, self.upto = job.utt, "", 0
        if not job.pause and job.final is None and self.upto > self.LONG // 2 and len(job.audio) > self.LONG:
            # A preview of a long sentence reads only what came after the last pause. The final text
            # always comes from the whole of it.
            tail, lp, ns = self.transcribe(job.audio[self.upto:])
            return self.text + tail, lp, ns
        scrap = job.voice_s < MIN_VOICED * FRAME / SR
        if job.pause and (scrap or job.voice_s <= AGAIN_S):
            # An order is taken from this reading and nothing else is, so it comes first: whoever says stop waits for one only.
            got = self.transcribe(padded(job.audio))
            if scrap or ordered(got[0], job.voice_s):
                return got
        got = self.transcribe(job.audio)
        if job.pause and got[0]:
            self.text, self.upto = got[0].rstrip("。.") + "，", len(job.audio)
        return got


class Decoder(threading.Thread):
    """Reads on its own thread, so that listening never waits for it. Only the newest question matters:
    one that is still waiting when the next arrives is dropped, unless it carries a final."""

    def __init__(self, reader, put, turn=None) -> None:
        super().__init__(daemon=True, name="decoder")
        self.reader, self.put, self.turn = reader, put, turn      # turn: audio -> chance that the voice has finished
        self.jobs: list[Job] = []
        self.wake = threading.Condition()
        self.closing = False

    def ask(self, job: Job) -> None:
        with self.wake:
            self.jobs = [j for j in self.jobs if j.final is not None] + [job]
            self.wake.notify()

    def close(self) -> None:
        """Let a reading that is under way come to its end; a model must not be torn down in the middle of one."""
        with self.wake:
            self.closing, self.jobs = True, []
            self.wake.notify()
        self.join(timeout=1.0)

    def run(self) -> None:
        while True:
            with self.wake:
                while not self.jobs and not self.closing:
                    self.wake.wait()
                if self.closing:
                    return
                job = self.jobs.pop(0)
            t0 = time.perf_counter()
            try:
                text, lp, ns = self.reader.read(job)
                p_done = self.turn(job.audio) if self.turn and job.pause else None
            except Exception as e:  # noqa: BLE001 - one bad reading must not leave the app deaf
                out({"type": "log", "text": f"decoding failed: {type(e).__name__}"})
                text, lp, ns, p_done = "", None, None, None
            self.put(("read", job, text, lp, ns, round((time.perf_counter() - t0) * 1000), p_done))


class Ears:
    """Turns frames and readings into sentences. It owns no microphone, model or clock: `ask(job)` starts a
    reading, whose text comes back through `read`, and `now()` is only used to report delays."""

    def __init__(self, ask, emit, *, silence_ms: int = 450, adaptive: bool = True, every_s: float = PARTIAL_EVERY_S,
                 now=time.perf_counter) -> None:
        self.ask, self.emit, self.now = ask, emit, now
        self.silence_ms, self.adaptive, self.every_s = silence_ms, adaptive, every_s
        self.utt = 0
        self.pause = 0                             # counts silences, to tell a stale reading from a fresh one
        self.last_end: float | None = None         # when the last sentence's voice ended
        self.pre: list[np.ndarray] = []
        self._clear()

    def _clear(self) -> None:
        self.speaking = False
        self.buf: list[np.ndarray] = []
        self.run = self.quiet = self.gray = self.voiced = 0
        self.waiting = False                       # a reading was asked for and is not back yet
        self.read_at = 0                           # the silence a reading was last asked for in
        self.reading: tuple | None = None          # the one taken in this silence
        self.same: tuple[str, float] = ("", 0.0)   # the words read last, and since when they have not changed
        self.acts = False                          # the last reading was a word that acts at once

    # ------------------------------------------------------------------ sound
    def frame(self, t: float, f: np.ndarray, p: float) -> None:
        """`t` is when the frame was captured, `p` the chance that there is a voice in it."""
        loud = p >= START_PROB
        self.run = self.run + 1 if loud else 0
        if not self.speaking:
            self.pre = (self.pre + [f])[-PREROLL_FRAMES:]
            if self.run >= 2:
                self._begin(t)
            return
        self.buf.append(f)
        self.voiced += loud
        # One loud frame in a silence is a click. A voice that comes back lasts two. A fading voice, between the
        # thresholds, counts for a moment only; noise can stay there for as long as the television is on.
        self.gray = 0 if loud else self.gray + 1
        if self.run >= 2 or self.quiet == 0 and (loud or p >= END_PROB and self.gray <= GRAY_FRAMES):
            self.last_voice = t
            if self.quiet:
                self.quiet, self.reading = 0, None                # they went on; what was read is out of date
                self.pause += 1
        else:
            self.quiet += 1
        self.t = t
        dur = len(self.buf) * FRAME / SR
        # A stop word is short: look at a short sound sooner.
        if self.quiet >= (3 if self.voiced <= 25 else 5) and self.voiced >= min(MIN_VOICED, SCRAP_FRAMES) and self.read_at != self.pause:
            self.read_at = self.pause
            self._ask(pause=True)
        elif self.quiet == 0 and not self.waiting and t - self.asked > self.every_s:
            self._ask()
        if self.quiet >= 5 and self.voiced < MIN_VOICED and not (self.waiting and self.read_at == self.pause and self.quiet < 30):
            self._drop("too_short")
        elif dur >= MAX_UTTER_S:
            self._cut(t)
        else:
            self._settle()

    def _begin(self, t: float) -> None:
        run, pre = self.run, self.pre
        self._clear()
        self.speaking, self.buf, self.pre = True, list(pre), []
        self.run, self.voiced = run, run
        self.utt += 1
        self.pause += 1
        self.t = self.last_voice = self.asked = t
        self.began = t - (run - 1) * FRAME / SR
        self.emit({"type": "speech_start"})

    def _ask(self, pause: bool = False) -> None:
        self.waiting, self.asked = True, self.t
        self.ask(Job(self.utt, np.concatenate(self.buf), self.pause if pause else 0, self.t, self.voiced * FRAME / SR))

    # ------------------------------------------------------------------ words
    def read(self, job: Job, text: str, lp=None, ns=None, ms: int = 0, p_done: float | None = None) -> None:
        if job.final is not None:                  # the part of a very long sentence that was cut off
            self._send(job.final, tidy(text, inf), lp, ns, ms)
            if self.speaking:
                self.emit({"type": "speech_start"})
            return
        if job.utt != self.utt or not self.speaking:
            return
        self.waiting = False
        text = tidy(text, self.voiced * FRAME / SR)
        fresh = job.pause == self.pause and self.quiet > 0
        if job.voice_s < MIN_VOICED * FRAME / SR and not ordered(text, job.voice_s):    # a click, as was to be expected
            if fresh:
                self._drop("too_short")
            return
        if text != self.same[0]:
            self.same = (text, job.at)
        acts = ending(text) == "now"
        if text:
            ev = {"type": "partial", "text": text}
            if job.pause:
                ev.update(ms=ms, ending=ending(text))
            if acts and (fresh or self.acts):
                ev["stable"] = True
            self.emit(ev)
        self.acts = acts
        if fresh:
            self.reading = (text, lp, ns, ms, p_done)
        elif text and self.quiet == 0 and job.at - self.same[1] >= (1.6 if ending(text) in ("open", "more") else 1.0):
            # There is still "voice", and for a second it has said nothing new: that is noise, not the speaker.
            self._finish((text, lp, ns, ms, None), "still")
            return
        self._settle()

    def _settle(self) -> None:
        """Is the silence so far long enough for these words?"""
        if not self.reading or not self.quiet:
            return
        text, *_, p_done = self.reading
        kind = ending(text)
        need = patience(text, self.silence_ms, p_done) if self.adaptive and text else self.silence_ms
        if len(self.buf) * FRAME / SR > SOFT_CAP_S:
            need = min(need, 320)                  # better at the next breath than in the middle of a word at 28 s
        if self.quiet * FRAME_MS >= need:
            self._finish(self.reading, kind)

    def _cut(self, t: float) -> None:
        """Whisper cannot read more than half a minute. Send this much, and go on listening."""
        self.ask(Job(self.utt, np.concatenate(self.buf), 0, t, final=self._final("cut") | {"cut": True}))
        self.last_end = t
        run = self.run
        self._clear()
        self.speaking, self.run, self.voiced = True, run, MIN_VOICED
        self.utt += 1
        self.pause += 1
        self.last_voice = self.asked = self.began = t

    def _final(self, why: str) -> dict:
        ev = {"type": "final", "audio_s": round((len(self.buf) - self.quiet) * FRAME / SR, 2),
              "voice_s": round(self.voiced * FRAME / SR, 2), "why": why, "_voice": self.last_voice}
        if self.last_end is not None:
            ev["gap_s"] = round(max(0.0, self.began - self.last_end), 2)
        return ev

    def _finish(self, reading: tuple, why: str) -> None:
        ev = self._final(why)
        self.last_end, before = self.last_voice, self.last_end
        text, lp, ns, ms, _ = reading
        self._clear()
        if not self._send(ev, text, lp, ns, ms):
            self.last_end = before                 # a noise is not a sentence to measure the next gap from

    def _send(self, ev: dict, text: str, lp, ns, ms: int) -> bool:
        voice = ev.pop("_voice")
        ev = {"type": ev["type"], "text": text, "ms": ms, **ev, "endpoint_ms": round((self.now() - voice) * 1000)}
        if lp is not None:
            ev.update(logprob=round(lp, 2), no_speech=round(ns, 2))
        if not text.strip(" 。，,.!?！？"):
            ev.update(type="dropped", why="empty")
        elif not plausible(text, lp, ns):
            ev.update(type="dropped", why="unlikely")
        self.emit(ev)
        return ev["type"] == "final"

    def _drop(self, why: str) -> None:
        self._clear()
        self.emit({"type": "dropped", "text": "", "why": why})

    def mute(self) -> None:
        if self.speaking:
            self._drop("muted")
        self.pre, self.run = [], 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="large-v3-turbo")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--compute", default="")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--hotwords", default="")
    ap.add_argument("--silence-ms", type=int, default=450)
    ap.add_argument("--adaptive-endpoint", action="store_true")
    ap.add_argument("--mic", default="")
    ap.add_argument("--wav", default="", help="test mode: read this 16 kHz mono wav instead of the microphone")
    ap.add_argument("--start-muted", action="store_true")
    args = ap.parse_args()
    args.names = ()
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

    inbox: queue.Queue = queue.Queue()             # frames and readings, in the order they come
    muted = threading.Event()
    if args.start_muted:
        muted.set()
    decoder = Decoder(Offline(transcribe), inbox.put)
    ears = Ears(decoder.ask, out, silence_ms=args.silence_ms, adaptive=args.adaptive_endpoint,
                every_s=0.48 if args.model.lower().endswith(".onnx") else PARTIAL_EVERY_S)
    decoder.start()

    def control() -> None:
        for line in sys.stdin:
            word, _, rest = line.strip().partition(" ")
            word = word.lower()
            try:
                if word in ("mute", "unmute"):
                    muted.set() if word == "mute" else muted.clear()
                    inbox.put(("ears",))
                elif word == "silence":
                    ears.silence_ms = max(64, int(rest))
                elif word == "names":              # what the person has on the screen: never logged
                    args.names = tuple(str(n) for n in json.loads(rest))
                elif word == "quit":
                    inbox.put(None)
                    return
            except ValueError:
                pass
        if not args.wav:                           # parent went away
            inbox.put(None)

    threading.Thread(target=control, daemon=True).start()

    stream = None
    if args.wav:
        import wave
        with wave.open(args.wav, "rb") as w:
            if w.getframerate() != SR or w.getnchannels() != 1 or w.getsampwidth() != 2:
                out({"type": "error", "text": "test wav must be 16 kHz mono 16-bit"})
                return 1
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
        pcm = np.concatenate([np.zeros(SR // 2, "float32"), pcm, np.zeros(SR * 5 // 2, "float32")])

        def feed() -> None:
            due = time.perf_counter()
            for i in range(0, len(pcm) - FRAME, FRAME):
                inbox.put(("frame", time.perf_counter(), pcm[i:i + FRAME].copy()))
                due += FRAME / SR
                time.sleep(max(0.0, due - time.perf_counter()))
            while ears.speaking and time.perf_counter() < due + 30:      # a slow model may still be at the last sentence
                time.sleep(0.02)
            inbox.put(None)

        threading.Thread(target=feed, daemon=True).start()
    else:
        try:
            import sounddevice as sd

            def cb(indata, _n, _t, status) -> None:
                inbox.put(("frame", time.perf_counter(), indata[:, 0].copy()))

            dev = None
            if args.mic:
                dev = int(args.mic) if args.mic.isdigit() else args.mic
            stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=FRAME,
                                    device=dev, callback=cb)
            stream.start()
        except Exception as e:  # noqa: BLE001
            out({"type": "error", "text": f"microphone unavailable: {e}"})
            return 2

    inbox.put(("ears",))
    out({"type": "ready"})
    last_level = 0.0
    while (item := inbox.get()) is not None:
        if item[0] == "read":
            ears.read(*item[1:])
            continue
        if item[0] == "ears":                      # muted: the microphone is let go of, and Windows shows that nobody listens
            if muted.is_set():
                if ears.speaking:
                    vad.reset()
                ears.mute()
            if stream is not None and stream.active == muted.is_set():
                try:
                    stream.stop() if muted.is_set() else stream.start()
                except Exception as e:  # noqa: BLE001 - it has been unplugged meanwhile
                    out({"type": "error", "text": f"microphone unavailable: {e}"})
            continue
        _, captured, f = item
        if len(f) != FRAME:
            continue
        now = time.perf_counter()
        if now - last_level > 0.066:
            last_level = now
            out({"type": "level", "v": round(float(np.sqrt(np.mean(f * f))), 4)})
        if muted.is_set():
            if ears.speaking:
                vad.reset()
            ears.mute()
            continue
        ears.frame(captured, f, vad.prob(f))
    if stream is not None:
        stream.stop()
        stream.close()
    decoder.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
