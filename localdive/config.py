"""Settings. Defaults live here; `config.json` next to the project overrides them."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
GEMINI_ANSWER_MODEL = "gemini-3.1-flash-lite"


def load_env() -> dict[str, str]:
    """Secrets live in `.env` next to the project and nowhere else. Returns what the file holds;
    variables already set in the environment win."""
    import os
    found: dict[str, str] = {}
    try:
        for line in (ROOT / ".env").read_text("utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            found[k.strip()] = os.environ.get(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass
    return found

# (pointer glide seconds, pause after an action, seconds between typed chunks,
#  glide and pause for the second and later clicks of a run in the same window)
ACTION_SPEEDS = {
    "deliberate": (0.55, 0.35, 0.03, 0.45, 0.30),
    "balanced": (0.20, 0.10, 0.006, 0.09, 0.05),
    "fast": (0.06, 0.03, 0.0, 0.03, 0.02),
}


@dataclass
class Config:
    # brain
    ollama_host: str = "http://127.0.0.1:11434"
    model: str = "gemma4:12b-it-q4_K_M"
    # auto = answer straight away, and think first only on a step that follows one that went wrong.
    # Measured on the 21 cases: off 19 right at 0.31 s, on 18 right at 1.4 s. On a real six-step task
    # thinking on every step took 25 s, none 11 s, with the same result.
    think: str = "auto"               # auto | on | off
    num_ctx: int = 8192
    max_steps: int = 20
    # which model does the thinking: local (Ollama on this PC), cloud (the relay in .env), or auto:
    # local for what it does well, cloud when the request is long, asks for reading and judging, needs
    # eyes, or the local model has got stuck twice
    brain: str = "auto"
    self_adjust: bool = True          # it may shift gear by itself in the middle of a task
    cloud_model: str = "qwen3.8-flash"
    cloud_model_long: str = "qwen4-max"   # for requests with many steps; empty = the same model as above
    cloud_answer_model: str = ""       # empty: follow cloud_model
    cloud_answer_fallback: str = ""   # one retry on an empty or unavailable answer service
    cloud_picture_model: str = ""      # coordinate model for plans with a screenshot
    direct_answers: bool = False      # independent, non-executing question channel in cloud mode
    gemini_answers: bool = False      # opt-in Google API for questions only, local transcription
    answer_edge: int = 1440
    scene_seconds: int = 0            # optional memory-only history, wiped when listening stops
    cloud_effort: str = "low"         # Claude models only: how hard to think before answering
    cloud_vision: str = "auto"        # cloud models read pictures well, so they get one when the listing is thin
    cloud_vision_max_edge: int = 2560
    # eyes: UI Automation always; pictures only for models that can see
    vision: str = "off"               # off | auto (when the listing is thin or the model asks) | always
    vision_coords: str = "pixel"      # pixel = picture pixels, norm1000 = 0..1000 on both axes
    vision_max_edge: int = 1280
    # ears
    stt_python: str = r"D:\AI\whisper-env\Scripts\python.exe"
    stt_model: str = "large-v3-turbo"
    stt_device: str = "cuda"
    stt_language: str = "zh"          # "" lets Whisper detect per utterance
    stt_hotwords: str = "停, 等一下, 继续, 取消, 确认, Chrome, Edge, 微信, 记事本, 计算器, 标签页, Ctrl, Enter"
    adaptive_endpoint: bool = False   # react sooner to stops and complete questions
    silence_ms: int = 450
    mic_device: str = ""              # empty = system default
    # hands
    action_speed: str = "balanced"    # deliberate | balanced | fast
    pointer: str = "own"              # own = draw our pointer, real one stays put; system = move the real pointer
    review: str = "ask"               # ask = wait for a yes; timed = proceed after review_seconds
    review_seconds: float = 4.0
    # keys
    hotkey_open: str = "ctrl+space"
    hotkey_mode: str = "ctrl+d"
    start_listening: bool = True
    ignore_chatter: bool = True       # spoken words that are no request (small talk, other people) are ignored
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
        cfg = cls()
        path = ROOT / "config.json"
        if path.exists():
            try:
                for k, v in json.loads(path.read_text("utf-8")).items():
                    if hasattr(cfg, k):
                        setattr(cfg, k, v)
            except (OSError, ValueError):
                pass
        return cfg

    def save(self) -> None:
        (ROOT / "config.json").write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8")

    def model_routes(self) -> list[tuple[str,str]]:
        if self.brain == "local":
            return [("本地模型", self.model)]
        if self.brain == "auto":
            return [("本地优先", self.model), ("云端接手", self.cloud_model)]
        routes=[("常规操作", self.cloud_model), ("复杂操作", self.cloud_model_long or self.cloud_model)]
        if self.direct_answers and self.gemini_answers:
            routes.insert(0, ("问答 · Google 直连", GEMINI_ANSWER_MODEL))
            routes.append(("问答备用 · 中转站", self.cloud_answer_model or self.cloud_model))
        elif self.direct_answers:
            routes.insert(0, ("问答", self.cloud_answer_model or self.cloud_model))
        if self.direct_answers and not self.gemini_answers and self.cloud_answer_fallback:
            routes.append(("问答备用", self.cloud_answer_fallback))
        if self.cloud_vision != "off":
            routes.append(("看图定位", self.cloud_picture_model or self.cloud_model))
        return routes

    @property
    def speeds(self) -> tuple[float, float, float, float, float]:
        return ACTION_SPEEDS.get(self.action_speed, ACTION_SPEEDS["balanced"])
