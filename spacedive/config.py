"""Defaults plus per-user settings for installed copies or config.json in a checkout."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import MAC

ROOT = Path(__file__).resolve().parents[1]
# Only the private, signed embedded interpreter uses the installed layout.
# Keep all user state out of the program directory, including during upgrades.
INSTALLED = (Path(sys.executable).resolve().parent == ROOT / "runtime"
             and (ROOT / "runtime" / "python313._pth").is_file())
# On a Mac: opened as the program that installer/mac/build.py makes, whose launcher says where it is.
APP = Path(os.environ["SPACEDIVE_APP"]) if MAC and os.environ.get("SPACEDIVE_APP") else None
VERSION = "2.2.2"                  # (installer/build.py has it too)
INSTALLED = INSTALLED or APP is not None


def state_dir() -> Path:
    if APP:
        return Path.home() / "Library/Application Support/spacedive"
    return Path(os.environ["LOCALAPPDATA"]) / "spacedive" if INSTALLED else ROOT


def adopt() -> None:
    """Up to 1.0.2 the program was called YoRHaDIve. What was set there is taken over; the old files stay as they are."""
    if not INSTALLED or APP:
        return
    old, new = Path(os.environ["LOCALAPPDATA"]) / "YoRHaDIve", state_dir()
    for name in ("config.json", "data/widget.ini"):
        if (old / name).is_file() and not (new / name).exists():
            # The widget and the assistant start at the same time after an upgrade: neither may read half a file
            part = (new / name).with_suffix(f".{os.getpid()}")
            try:
                part.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old / name, part)
                for wait in (0.05, 0.1, 0.2, 0.4, 0):
                    try:
                        os.replace(part, new / name)
                        break
                    except PermissionError:        # a virus scanner is still reading the new file
                        time.sleep(wait)
            except OSError:
                pass                               # then it starts with the usual settings
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)


DATA = state_dir() / "data"
GUI_PYTHON = ROOT / "runtime/pythonw.exe" if INSTALLED and not APP else ROOT / (".venv/bin/python" if MAC else ".venv/Scripts/pythonw.exe")
SPEECH_PYTHON = ROOT / "runtime/python.exe" if INSTALLED and not APP else ROOT / (".venv-stt/bin/python" if MAC else ".venv-stt/Scripts/python.exe")
SPEECH_MODELS = ROOT / "models" if INSTALLED or MAC else DATA
SPEECH_MODEL = SPEECH_MODELS / "x-asr"
if not SPEECH_MODEL.is_dir():
    SPEECH_MODEL = SPEECH_MODELS / "sensevoice/model.int8.onnx"      # what the first version came with
BUNDLED_CODEX = ROOT / "codex/codex.exe"

DEFAULT_MODEL = "gpt-6.3-astra"
EFFORT = "low"
CAREFUL = "medium"                               # for what is written, where the model offers it
MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}")


def write_json(path: Path, data) -> None:
    """Keep concurrent readers (including the desktop switch) off partial files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, encoding="utf-8", mode="w")
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


# (pointer glide seconds, pause after an action ("deliberate" only), seconds between typed chunks,
#  glide for the second and later clicks of a run in the same window)
ACTION_SPEEDS = {
    "deliberate": (0.55, 0.35, 0.03, 0.45),
    "balanced": (0.20, 0.0, 0.006, 0.09),
    "fast": (0.06, 0.0, 0.0, 0.03),
}


@dataclass
class Config:
    # One Codex model for conversation, visual questions and desktop plans.
    codex_model: str = DEFAULT_MODEL
    codex_fast: bool = True            # prefer Codex Fast when offered for this model
    codex_exe: str = ""               # optional absolute path for Explorer launches
    codex_paused: bool = False        # privacy switch, never redirects a request
    max_steps: int = 20
    answer_edge: int = 1440
    scene_seconds: int = 12           # local RAM only, cleared when listening stops
    vision: str = "auto"             # off | auto | always
    vision_max_edge: int = 1600
    # ears
    stt_python: str = str(SPEECH_PYTHON)
    stt_model: str = str(SPEECH_MODEL)
    stt_device: str = "cpu" if INSTALLED or MAC else "cuda"
    stt_language: str = "zh"          # "" lets Whisper detect per utterance
    stt_hotwords: str = "停, 等一下, 继续, 取消, 确认, Chrome, Edge, 微信, 记事本, 计算器, 标签页, Ctrl, Enter"
    adaptive_endpoint: bool = True   # react sooner to stops and complete questions
    silence_ms: int = 450
    mic_device: str = ""              # empty = system default
    # hands
    action_speed: str = "balanced"    # deliberate | balanced | fast
    pointer: str = "own"              # own = draw our pointer, real one stays put; system = move the real pointer
    review: str = "ask"               # ask = wait for a yes; timed = proceed after review_seconds
    review_all: bool = False          # False: asks only about secrets, money and what is gone for good; True: before all that sends or deletes
    review_seconds: float = 4.0
    # keys
    hotkey_open: str = "ctrl+alt+shift+l"
    hotkey_mode: str = "ctrl+alt+shift+d"
    start_listening: bool = True
    keyboard_only: bool = False       # do not launch the microphone worker
    setup_complete: bool = False      # the installed app has an explicit input choice
    ignore_chatter: bool = False      # False: whatever is said is meant for the assistant; True: it finds out who is spoken to, and lets the rest pass
    # looks
    words_at: str = "auto"            # where the words come up: next to what they are about, or always at one place of the screen
    words_time: float = 1.0           # how much longer than usual they stay
    text_scale: float = 1.0           # 0.8 .. 1.6
    glass: str = "standard"           # clear | standard | frosted
    glass_tone: str = "auto"          # auto = light over light things, dark over dark things | light | dark
    overlay_in_captures: bool = False  # True: screenshots show the overlay, and its glass can no longer see behind itself
    panel_anchor: str = "center"      # left | center | right
    keep_log: bool = False            # what was said and done goes into data/session.log on this computer, and nowhere else
    panel_at: list = field(default_factory=list)    # where they have dragged it (x, y); empty: at the top, see panel_anchor
    presets: dict = field(default_factory=dict)     # bundles of settings the person saved under a name
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Config":
        adopt()
        try:
            raw = json.loads((state_dir() / "config.json").read_text("utf-8-sig"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        # One-way migration. Keep a prior Codex selection and explicit privacy
        # restrictions. Never reinterpret a different provider's model as Codex.
        if raw.get("cloud_provider") == "codex":
            raw.setdefault("codex_model", raw.get("cloud_model", DEFAULT_MODEL))
        if str(raw.get("stt_model", "")).replace("\\", "/").endswith("sensevoice/model.int8.onnx") and SPEECH_MODEL.is_dir():
            raw.pop("stt_model")                   # it was saved as the default of its day, not chosen
        if raw.get("brain") in ("local", "auto"):
            raw.setdefault("codex_paused", True)
        for key in ("vision", "vision_max_edge"):
            if "cloud_" + key in raw:
                raw[key] = raw["cloud_" + key]
        if not isinstance(raw.get("codex_model"), str) or not MODEL_ID.fullmatch(raw["codex_model"]):
            raw.pop("codex_model", None)
        if "codex_fast" in raw and not isinstance(raw["codex_fast"], bool):
            raw.pop("codex_fast")
        valid = {f.name for f in fields(cls)}
        if INSTALLED:
            valid.difference_update({"codex_exe", "stt_python", "stt_model", "stt_device"})
        presets = raw.get("presets")
        if not isinstance(presets, dict):
            raw.pop("presets", None)
        else:
            raw["presets"] = {
                name: {k: v for k, v in settings.items() if k in valid and not k.startswith("codex_")}
                for name, settings in presets.items() if isinstance(settings, dict)
            }
        return cls(**{k: v for k, v in raw.items() if k in valid})

    def save(self) -> None:
        values = asdict(self)
        if INSTALLED:
            for key in ("codex_exe", "stt_python", "stt_model", "stt_device"):
                values.pop(key)
        write_json(state_dir() / "config.json", values)

    def describe_model(self, fast_supported: bool | None = None) -> str:
        speed = "标准"
        if self.codex_fast:
            speed = {True: "Fast", False: "标准（Fast 不可用）", None: "优先 Fast"}[fast_supported]
        label = f"Codex · {self.codex_model} · {EFFORT} · {speed}"
        return label + ("（已暂停）" if self.codex_paused else "")

    @property
    def model_label(self) -> str:
        return self.describe_model()

    @property
    def speeds(self) -> tuple[float, float, float, float]:
        return ACTION_SPEEDS.get(self.action_speed, ACTION_SPEEDS["balanced"])
