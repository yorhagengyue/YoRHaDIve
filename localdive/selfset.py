"""Its own settings, which it may change itself.

Three ways in, one way out. A person says it ("动作快一点", "切到演示模式"): the words are matched
here, without a model, and take effect at once. The model writes `set key value` or `preset name`,
for wordings this file does not know or because the task at hand needs it. Or the agent shifts
gear on its own in the middle of a task (see agent.py). All three end in `apply()`.

Every field of Config can be set. The handful listed in SENSITIVE widen what it does without
asking or send what is on the screen off this PC; those go through when the person's own words
asked for them, and are put to the person first when the model came up with them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields

from .commands import Command
from .config import Config

_TRIM = " \t\r\n,，。.!！?？;；、"


@dataclass(frozen=True)
class Knob:
    key: str
    name: str                       # what it is called on screen
    choices: tuple = ()             # allowed values, in order from less to more where that makes sense
    words: tuple = ()               # how each choice reads on screen
    lo: float = 0.0
    hi: float = 0.0
    restart: str = ""               # "" takes effect at once; "stt" restarts the ears; "app" needs a restart


KNOBS = {k.key: k for k in (
    Knob("action_speed", "动作速度", ("deliberate", "balanced", "fast"), ("慢", "中", "快")),
    Knob("brain", "大脑", ("local", "auto", "cloud"), ("本地", "自动", "云端")),
    Knob("think", "思考", ("off", "auto", "on"), ("关", "自动", "开")),
    Knob("cloud_model", "云端模型"),
    Knob("cloud_model_long", "云端长任务模型"),
    Knob("cloud_effort", "云端思考强度", ("low", "medium", "high"), ("低", "中", "高")),
    Knob("vision", "本地看图", ("off", "auto", "always"), ("关", "需要时", "总是")),
    Knob("cloud_vision", "云端看图", ("off", "auto", "always"), ("关", "需要时", "总是")),
    Knob("max_steps", "最多步数", lo=5, hi=80),
    Knob("self_adjust", "自己换档", (False, True), ("关", "开")),
    Knob("review", "动手前确认", ("ask", "timed"), ("等我点头", "倒数后自动继续")),
    Knob("review_seconds", "倒数秒数", lo=1, hi=30),
    Knob("ignore_chatter", "闲聊过滤", (False, True), ("关", "开")),
    Knob("pointer", "光标", ("own", "system"), ("自己的", "系统的")),
    Knob("text_scale", "字号", lo=0.8, hi=1.6),
    Knob("glass", "玻璃", ("clear", "standard", "frosted"), ("通透", "标准", "磨砂")),
    Knob("glass_tone", "玻璃深浅", ("auto", "light", "dark"), ("跟随背景", "浅色", "深色")),
    Knob("overlay_in_captures", "截图里可见", (False, True), ("否", "是")),
    Knob("panel_anchor", "位置", ("left", "center", "right"), ("左", "中", "右")),
    Knob("silence_ms", "说完等多久", lo=200, hi=1500),
    Knob("stt_language", "听写语言", restart="stt"),
    Knob("stt_hotwords", "听写热词", restart="stt"),
    Knob("mic_device", "麦克风", restart="stt"),
    Knob("start_listening", "启动就听", (False, True), ("否", "是")),
    Knob("hotkey_open", "开关快捷键"),
    Knob("hotkey_mode", "打字快捷键"),
    Knob("model", "本地模型", restart="app"),
    Knob("num_ctx", "本地上下文", lo=2048, hi=32768, restart="app"),
    Knob("ollama_host", "Ollama 地址", restart="app"),
    Knob("stt_model", "听写模型", restart="stt"),
    Knob("stt_device", "听写设备", restart="stt"),
    Knob("stt_python", "听写解释器", restart="stt"),
    Knob("vision_coords", "看图坐标", ("pixel", "norm1000")),
    Knob("vision_max_edge", "本地图片边长", lo=640, hi=3840),
    Knob("cloud_vision_max_edge", "云端图片边长", lo=640, hi=3840),
)}
# widen what it does unasked, or send the screen off this PC, or point it at other programs
SENSITIVE = {"review", "review_seconds", "brain", "cloud_vision", "ollama_host", "stt_python", "self_adjust"}

PRESETS: dict[str, dict] = {
    "极速": {"action_speed": "fast", "think": "off", "silence_ms": 350},
    "均衡": {"action_speed": "balanced", "think": "auto", "silence_ms": 450},
    "稳妥": {"action_speed": "deliberate", "think": "on", "review": "ask"},
    "演示": {"action_speed": "deliberate", "text_scale": 1.2, "overlay_in_captures": True},
    "隐私": {"brain": "local", "cloud_vision": "off"},
    "云端": {"brain": "cloud"},
    "自动": {"brain": "auto", "self_adjust": True},
}
_ALIAS = {"fast": "极速", "turbo": "极速", "快速": "极速", "最快": "极速", "balanced": "均衡", "默认": "均衡", "标准": "均衡",
          "正常": "均衡", "careful": "稳妥", "稳": "稳妥", "仔细": "稳妥", "demo": "演示", "录屏": "演示", "展示": "演示",
          "private": "隐私", "本地": "隐私", "离线": "隐私", "cloud": "云端", "auto": "自动", "智能": "自动"}


def preset(name: str, cfg: Config) -> dict | None:
    name = name.strip(_TRIM).strip("「」\"'“”")
    for suffix in ("预设", "模式", "档"):
        name = name.removesuffix(suffix)
    if name in cfg.presets:
        return dict(cfg.presets[name])
    name = _ALIAS.get(name.lower(), name)
    return dict(PRESETS[name]) if name in PRESETS else None


def coerce(key: str, value) -> object:
    """A value as written by a person or a model -> the value the setting takes. ValueError if it cannot be."""
    if key not in {f.name for f in fields(Config)} or key in ("extra", "presets"):
        raise ValueError(f"no setting called {key}")
    cur = getattr(Config(), key)
    knob = KNOBS.get(key)
    text = str(value).strip().strip("\"'“”「」")
    if isinstance(cur, bool):
        low = text.lower()
        if low in ("true", "on", "yes", "1", "开", "是", "打开", "开启"):
            return True
        if low in ("false", "off", "no", "0", "关", "否", "关闭"):
            return False
        raise ValueError(f"{key} is on or off")
    if isinstance(cur, (int, float)):
        num = float(re.sub(r"[^\d.\-]", "", text) or "nan")
        if num != num:
            raise ValueError(f"{key} is a number")
        if knob and knob.hi:
            num = min(max(num, knob.lo), knob.hi)
        return int(round(num)) if isinstance(cur, int) else round(num, 2)
    if knob and knob.choices:
        low = text.lower()
        for c, w in zip(knob.choices, knob.words):
            if low == str(c) or text == w:
                return c
        raise ValueError(f"{key} is one of " + ", ".join(map(str, knob.choices)))
    return text


def label(key: str, value) -> str:
    """How a change reads on screen: 动作速度 快."""
    knob = KNOBS.get(key)
    if knob is None:
        return f"{key} {value}"
    if knob.choices and value in knob.choices:
        return f"{knob.name} {knob.words[knob.choices.index(value)]}"
    return f"{knob.name} {value:g}" if isinstance(value, float) else f"{knob.name} {value}"


def summary(cfg: Config) -> str:
    keys = ("brain", "action_speed", "think", "review", "ignore_chatter", "text_scale", "glass", "self_adjust")
    own = "；自存预设：" + "、".join(cfg.presets) if cfg.presets else ""
    return "，".join(label(k, getattr(cfg, k)) for k in keys) + own


def _step(cfg: Config, key: str, by: int):
    order = KNOBS[key].choices
    i = order.index(getattr(cfg, key)) if getattr(cfg, key) in order else 1
    return order[min(max(i + by, 0), len(order) - 1)]


def _set(key: str, value) -> Command:
    return Command("set", text=f"{key}={value}")


# what people say -> what changes. Each pattern has to cover the whole clause, so that
# "快一点打开计算器" is still a request about the calculator and not about speed.
_A = r"(?:请|帮我|麻烦)?(?:你)?(?:把)?"
_BIT = r"(?:一?点儿?|一些|些)?"
_RULES: list[tuple[re.Pattern, object]] = [(re.compile(p, re.I), f) for p, f in (
    # how fast it moves
    (_A + r"(?:动作|操作|速度|手)(?:再|放|调)?(快|慢)" + _BIT + r"(?:吧|啊)?|" + _A + r"(?:再|放)?(快|慢)(?:一?点儿?|一些|些)(?:吧|啊)?",
     lambda m, c: [_set("action_speed", _step(c, "action_speed", 1 if (m.group(1) or m.group(2)) == "快" else -1))]),
    (_A + r"(?:动作|操作|速度)?(?:用)?(?:最快|全速|飞快)(?:的?速度)?(?:来|做)?", lambda m, c: [_set("action_speed", "fast")]),
    (_A + r"(?:动作|操作|速度)?(?:最慢|慢慢来|慢慢做|一步一步来)", lambda m, c: [_set("action_speed", "deliberate")]),
    (_A + r"(?:动作|操作)?速度(?:恢复)?(?:正常|中等|默认)|正常速度", lambda m, c: [_set("action_speed", "balanced")]),
    # which model thinks
    (_A + r"(?:只|就)(?:用|许用)本地(?:的)?(?:模型|大脑)?|(?:不要|别|不许)(?:再)?(?:用|上)?(?:云端|云)(?:模型|大脑)?|(?:不要|别)联网", lambda m, c: [_set("brain", "local")]),
    (_A + r"(?:只|就|都)(?:用|许用)云端(?:的)?(?:模型|大脑)?", lambda m, c: [_set("brain", "cloud")]),
    (_A + r"(?:用|换成?|换到|切到?|切换到?|改用|改成)(云端|本地|自动)(?:的)?(?:模型|大脑)?", lambda m, c: [_set("brain", {"云端": "cloud", "本地": "local", "自动": "auto"}[m.group(1)])]),
    (_A + r"(?:模型|大脑)?(?:你)?自己(?:选|挑|决定|看着办)(?:用)?(?:哪个)?(?:模型|大脑)?|(?:模型|大脑)自动(?:选|切换)?", lambda m, c: [_set("brain", "auto")]),
    (_A + r"云端模型(?:换成|改成|用|设成|设为)\s*([\w.\-:/]+)", lambda m, c: [_set("cloud_model", m.group(1))]),
    (_A + r"(?:想清楚(?:了)?再(?:做|动手)|多想(?:一?想|想)|(?:打开|开启|开)思考)", lambda m, c: [_set("think", "on")]),
    (_A + r"(?:别想(?:了|那么多)?|不用(?:思考|想)|(?:关闭|关掉|关)思考)", lambda m, c: [_set("think", "off")]),
    (_A + r"思考(?:恢复)?(?:自动|默认)", lambda m, c: [_set("think", "auto")]),
    # may it shift by itself
    (_A + r"(?:可以|允许你?)?自己(?:调|改|换)(?:整)?(?:自己的?)?(?:设置|档|档位)", lambda m, c: [_set("self_adjust", True)]),
    (_A + r"(?:别|不要|不许|不准)自己(?:调|改|换)(?:整)?(?:自己的?)?(?:设置|档|档位)", lambda m, c: [_set("self_adjust", False)]),
    # words on screen
    (_A + r"字(?:体|号)?(?:再|调|放|弄|改)?(大|小)" + _BIT, lambda m, c: [_set("text_scale", round(min(1.6, max(0.8, c.text_scale + (0.15 if m.group(1) == "大" else -0.15))), 2))]),
    (_A + r"字(?:体|号)?(?:调到|用)?(?:最大|特大)", lambda m, c: [_set("text_scale", 1.6)]),
    (_A + r"字(?:体|号)?(?:调到|用)?最小", lambda m, c: [_set("text_scale", 0.8)]),
    (_A + r"字(?:体|号)?(?:恢复)?(?:正常|默认|原来的?大小)", lambda m, c: [_set("text_scale", 1.0)]),
    # the glass
    (_A + r"玻璃(?:再|调|弄|改)?(?:得)?(?:更)?(?:透|通透|透明|清楚|清晰)" + _BIT, lambda m, c: [_set("glass", _step(c, "glass", -1))]),
    (_A + r"玻璃(?:再|调|弄|改)?(?:得)?(?:更)?(?:糊|模糊|磨砂|朦胧|雾)" + _BIT, lambda m, c: [_set("glass", _step(c, "glass", 1))]),
    (_A + r"玻璃(?:恢复)?(?:标准|正常|默认)", lambda m, c: [_set("glass", "standard")]),
    (_A + r"(?:玻璃|你的界面)(?:用|换成?|切到?|改成|调成)?(深色|暗色|黑色|浅色|亮色|白色)(?:的)?|" + _A + r"(?:用|换成?|切到?|改成)?(深色|暗色|黑色|浅色|亮色|白色)(?:的)?玻璃",
     lambda m, c: [_set("glass_tone", "dark" if (m.group(1) or m.group(2)) in ("深色", "暗色", "黑色") else "light")]),
    (_A + r"(?:玻璃|界面|主题)?(?:深浅|颜色)?(?:跟随|跟着)(?:背景|系统|屏幕)", lambda m, c: [_set("glass_tone", "auto")]),
    (_A + r"(?:截图|截屏|录屏|录像)(?:里|中|的时候|时)?(?:也)?(?:要)?(?:显示|看得见|看得到|能看到|拍到|可见|带上)(?:你|界面|自己|你自己)?", lambda m, c: [_set("overlay_in_captures", True)]),
    (_A + r"(?:截图|截屏|录屏|录像)(?:里|中|的时候|时)?(?:不要?|别)(?:显示|出现|拍到)(?:你|界面|自己|你自己)?", lambda m, c: [_set("overlay_in_captures", False)]),
    (_A + r"(?:面板|球|图标|你自己|你)(?:挪|移|放|靠|去|搬)(?:到|在)?(左|右|中)(?:边|侧|间|上角)?(?:去)?", lambda m, c: [_set("panel_anchor", {"左": "left", "右": "right", "中": "center"}[m.group(1)])]),
    # who it listens to, and whether it asks
    (_A + r"(?:别|不要)(?:理|管|听)(?:闲聊|别人|旁人|其他人|旁边的?人)(?:说话|讲话|说的话?)?", lambda m, c: [_set("ignore_chatter", True)]),
    (_A + r"(?:我说的?)?(?:什么|所有的?话?|每句话?)都(?:听|照做|当成?指令)", lambda m, c: [_set("ignore_chatter", False)]),
    (_A + r"(?:危险的?|重要的?)?(?:操作|事情?|动手)?(?:之?前)?(?:都)?(?:要)?先(?:问我|确认|等我点头)(?:再做|再动手)?", lambda m, c: [_set("review", "ask")]),
    (_A + r"(?:以后)?(?:不用|别|不要)(?:再)?(?:每次)?(?:都)?(?:问我|确认|等我)了?|直接做(?:不用问|别问)(?:我)?", lambda m, c: [_set("review", "timed")]),
    (_A + r"(?:用|换成?)(?:系统|真的?|我的)(?:鼠标|光标)", lambda m, c: [_set("pointer", "system")]),
    (_A + r"(?:用|换成?)(?:你)?自己的(?:鼠标|光标)", lambda m, c: [_set("pointer", "own")]),
    # presets
    (_A + r"(?:现在的?|当前的?|这套)(?:设置)?(?:存|保存|记)(?:成|为|作|下来叫)\s*[「“\"']?(.+?)[」”\"']?(?:预设|模式)?", lambda m, c: [Command("preset", text="save " + m.group(1).strip(_TRIM))]),
    (_A + r"删(?:除|掉)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:预设|模式)", lambda m, c: [Command("preset", text="drop " + m.group(1).strip(_TRIM))] if m.group(1).strip(_TRIM) in c.presets else None),
    (_A + r"(?:切到?|切换到?|换成?|换到|用|开启?|进入|改成)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:预设|模式|档)", lambda m, c: [Command("preset", text=m.group(1).strip(_TRIM))] if preset(m.group(1), c) is not None else None),
    (_A + r"(?:设置)?(?:恢复|重置|还原)(?:成|到)?(?:默认|出厂|原来的?)(?:设置)?", lambda m, c: [Command("preset", text="reset")]),
    (_A + r"(?:现在|当前)?(?:是|用的?是?)?(?:什么|哪些|啥)(?:设置|预设|档位?)|(?:看看|看一下|显示|列出|说说)(?:你的?)?(?:设置|预设)|(?:你)?有(?:哪些|什么)预设", lambda m, c: [Command("preset", text="show")]),
    # recording itself (other programs cannot capture the overlay)
    (_A + r"(?:开始|开启)?(?:录屏|录像|录一段|录下来)", lambda m, c: [Command("record", text="on")]),
    (_A + r"(?:停止|结束|别|不要|关掉|停)(?:再)?(?:录屏|录像|录了?)", lambda m, c: [Command("record", text="off")]),
)]
_BY_NAME = re.compile(_A + r"(.+?)\s*(?:改成|改为|设成|设为|调到|调成|换成|=)\s*(.+)")


def parse(text: str, cfg: Config) -> list[Command] | None:
    """Commands for a clause that is about its own settings, or None when it is about something else."""
    s = text.strip(_TRIM)
    if not s or len(s) > 40:
        return None
    for pat, make in _RULES:
        m = pat.fullmatch(s)
        if m:
            got = make(m, cfg)
            if got is not None:
                return got
    m = _BY_NAME.fullmatch(s)                      # "把动作速度调到快", "字号改成 1.3"
    if m:
        name = m.group(1).strip(_TRIM)
        for knob in KNOBS.values():
            if name in (knob.name, knob.key):
                try:
                    return [_set(knob.key, coerce(knob.key, m.group(2)))]
                except ValueError:
                    return None
    return None


def for_model() -> str:
    """The lines of the system prompt that tell the model about its own settings."""
    return ("- You can change your own settings: `set KEY VALUE`, or `preset NAME` for a bundle. Do it when the user asks "
            "(faster, bigger text, other model, stop asking...), then `done`. "
            "Keys: action_speed deliberate|balanced|fast, brain local|auto|cloud, think off|auto|on, text_scale 0.8-1.6, "
            "glass clear|standard|frosted, glass_tone auto|light|dark, review ask|timed, ignore_chatter true|false, "
            "overlay_in_captures true|false, panel_anchor left|center|right, max_steps 5-80, silence_ms 200-1500. "
            "Presets: " + ", ".join(PRESETS) + ".\n")
