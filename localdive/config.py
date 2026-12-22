"""Settings. Defaults live here; `config.json` next to the project overrides them."""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DEFAULT_MODEL = "gpt-6.3-astra"
EFFORT = "low"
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


# (pointer glide seconds, pause after an action, seconds between typed chunks,
#  glide and pause for the second and later clicks of a run in the same window)
ACTION_SPEEDS = {
    "deliberate": (0.55, 0.35, 0.03, 0.45, 0.30),
    "balanced": (0.20, 0.10, 0.006, 0.09, 0.05),
    "fast": (0.06, 0.03, 0.0, 0.03, 0.02),
}


@dataclass
class Config:
    # One Codex model for conversation, visual questions and desktop plans.
    codex_model: str = DEFAULT_MODEL
    codex_exe: str = ""               # optional absolute path for Explorer launches
    codex_paused: bool = False        # privacy switch, never redirects a request
    max_steps: int = 20
    answer_edge: int = 1440
    scene_seconds: int = 12           # local RAM only, cleared when listening stops
    vision: str = "auto"             # off | auto | always
    vision_max_edge: int = 1600
    # ears
    stt_python: str = str(ROOT / ".venv-stt" / "Scripts" / "python.exe")
    stt_model: str = str(DATA / "sensevoice" / "model.int8.onnx")
    stt_device: str = "cuda"
    stt_language: str = "zh"          # "" lets Whisper detect per utterance
    stt_hotwords: str = "停, 等一下, 继续, 取消, 确认, Chrome, Edge, 微信, 记事本, 计算器, 标签页, Ctrl, Enter"
    adaptive_endpoint: bool = True   # react sooner to stops and complete questions
    silence_ms: int = 450
    mic_device: str = ""              # empty = system default
    # hands
    action_speed: str = "balanced"    # deliberate | balanced | fast
    pointer: str = "own"              # own = draw our pointer, real one stays put; system = move the real pointer
    review: str = "ask"               # ask = wait for a yes; timed = proceed after review_seconds
    review_seconds: float = 4.0
    # keys
    hotkey_open: str = "ctrl+alt+shift+l"
    hotkey_mode: str = "ctrl+alt+shift+d"
    start_listening: bool = True
    ignore_chatter: bool = False      # treat unclassified speech as addressed to the assistant
    # looks
    text_scale: float = 1.0           # 0.8 .. 1.6
    glass: str = "standard"           # clear | standard | frosted
    glass_tone: str = "auto"          # auto = light over light things, dark over dark things | light | dark
    overlay_in_captures: bool = False  # True: screenshots show the overlay, and its glass can no longer see behind itself
    panel_anchor: str = "center"      # left | center | right
    presets: dict = field(default_factory=dict)     # bundles of settings the person saved under a name
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Config":
        try:
            raw = json.loads((ROOT / "config.json").read_text("utf-8-sig"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        # One-way migration. Keep a prior Codex selection and explicit privacy
        # restrictions. Never reinterpret a different provider's model as Codex.
        if raw.get("cloud_provider") == "codex":
            raw.setdefault("codex_model", raw.get("cloud_model", DEFAULT_MODEL))
        if raw.get("brain") in ("local", "auto"):
            raw.setdefault("codex_paused", True)
        for key in ("vision", "vision_max_edge"):
            if "cloud_" + key in raw:
                raw[key] = raw["cloud_" + key]
        if not isinstance(raw.get("codex_model"), str) or not MODEL_ID.fullmatch(raw["codex_model"]):
            raw.pop("codex_model", None)
        valid = {f.name for f in fields(cls)}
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
        write_json(ROOT / "config.json", asdict(self))

    @property
    def model_label(self) -> str:
        return f"Codex · {self.codex_model} · {EFFORT}" + ("（已暂停）" if self.codex_paused else "")

    @property
    def speeds(self) -> tuple[float, float, float, float, float]:
        return ACTION_SPEEDS.get(self.action_speed, ACTION_SPEEDS["balanced"])
