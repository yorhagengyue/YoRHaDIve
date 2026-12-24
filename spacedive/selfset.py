"""Local speech shortcuts and the explicitly permitted desktop settings.

Codex model selection belongs to the user. Plans and presets cannot change it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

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
    Knob("codex_paused", "暂停 Codex", (False, True), ("否", "是")),
    Knob("vision", "看图", ("off", "auto", "always"), ("关", "需要时", "总是")),
    Knob("max_steps", "最多步数", lo=5, hi=80),
    Knob("review", "动手前确认", ("ask", "timed"), ("等我点头", "倒数后自动继续")),
    Knob("review_all", "删除发送都问", (False, True), ("只问要紧的", "是")),
    Knob("review_seconds", "倒数秒数", lo=1, hi=30),
    Knob("ignore_chatter", "闲聊模式", (False, True), ("关", "开")),
    Knob("pointer", "光标", ("own", "system"), ("自己的", "系统的")),
    Knob("text_scale", "字号", lo=0.8, hi=1.6),
    Knob("glass", "玻璃", ("clear", "standard", "frosted"), ("通透", "标准", "磨砂")),
    Knob("glass_tone", "玻璃深浅", ("auto", "light", "dark"), ("跟随背景", "浅色", "深色")),
    Knob("overlay_in_captures", "截图里可见", (False, True), ("否", "是")),
    Knob("words_at", "文字位置", ("auto", "orb", "mouse", "top left", "top", "top right", "left", "middle", "right", "bottom left", "bottom", "bottom right"),
         ("自动", "圆球下面", "鼠标旁边", "左上角", "上面", "右上角", "左边", "中间", "右边", "左下角", "下面", "右下角")),
    Knob("words_time", "文字停留", lo=0.5, hi=5.0),
    Knob("panel_anchor", "位置", ("left", "center", "right"), ("左", "中", "右")),
    Knob("silence_ms", "说完等多久", lo=200, hi=1500),
    Knob("stt_language", "听写语言", restart="stt"),
    Knob("stt_hotwords", "听写热词", restart="stt"),
    Knob("mic_device", "麦克风", restart="stt"),
    Knob("start_listening", "启动就听", (False, True), ("否", "是")),
    Knob("hotkey_open", "开关快捷键"),
    Knob("hotkey_mode", "打字快捷键"),
    Knob("stt_model", "听写模型", restart="stt"),
    Knob("stt_device", "听写设备", restart="stt"),
    Knob("stt_python", "听写解释器", restart="stt"),
    Knob("vision_max_edge", "图片边长", lo=640, hi=3840),
)}
# widen what it does unasked, or send the screen off this PC, or point it at other programs
SENSITIVE = {"review", "review_all", "review_seconds", "vision", "stt_python", "codex_paused"}

PRESETS: dict[str, dict] = {
    "极速": {"action_speed": "fast", "silence_ms": 350, "review_all": False},
    "均衡": {"action_speed": "balanced", "silence_ms": 450, "review_all": False},
    "稳妥": {"action_speed": "deliberate", "review": "ask", "review_all": True},
    "演示": {"action_speed": "deliberate", "text_scale": 1.2, "overlay_in_captures": True},
    "隐私": {"codex_paused": True},
}
_ALIAS = {"fast": "极速", "turbo": "极速", "快速": "极速", "最快": "极速", "balanced": "均衡", "默认": "均衡", "标准": "均衡",
          "正常": "均衡", "careful": "稳妥", "稳": "稳妥", "仔细": "稳妥", "demo": "演示", "录屏": "演示", "展示": "演示",
          "private": "隐私", "本地": "隐私", "离线": "隐私"}


def preset(name: str, cfg: Config) -> dict | None:
    name = name.strip(_TRIM).strip("「」\"'“”")
    for suffix in ("预设", "模式", "档"):
        name = name.removesuffix(suffix)
    if name in cfg.presets:
        return {"review_all": False, **cfg.presets[name]}      # (one that was saved before there was such a setting)
    name = _ALIAS.get(name.lower(), name)
    return dict(PRESETS[name]) if name in PRESETS else None


def coerce(key: str, value) -> object:
    """A value as written by a person or a model -> the value the setting takes. ValueError if it cannot be."""
    if key not in KNOBS:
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
    keys = ("action_speed", "review", "review_all", "ignore_chatter", "text_scale", "glass", "vision")
    own = "；自存预设：" + "、".join(cfg.presets) if cfg.presets else ""
    return cfg.model_label + "，" + "，".join(label(k, getattr(cfg, k)) for k in keys) + own


def _step(cfg: Config, key: str, by: int):
    order = KNOBS[key].choices
    i = order.index(getattr(cfg, key)) if getattr(cfg, key) in order else 1
    return order[min(max(i + by, 0), len(order) - 1)]


def _set(key: str, value) -> Command:
    return Command("set", text=f"{key}={value}")


def _self(what: str) -> Command:
    return Command("self", text=what)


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
    # Pause all Codex requests without enabling any alternative connection.
    (_A + r"(?:(?:只|就)(?:用|许用)本地(?:的)?(?:模型|大脑)?|(?:不要|别|不许)(?:再)?(?:用|上)?(?:云端|云)(?:模型|大脑)?|(?:不要|别)联网|暂停\s*Codex)", lambda m, c: [_set("codex_paused", True)]),
    (_A + r"(?:恢复|启用|开启)\s*Codex", lambda m, c: [_set("codex_paused", False)]),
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
    # where its words come up, and for how long
    (_A + r"(?:以后|都|就)*(?:你的(?:文字|字|话|框|回答|提示)|回答|提示框?)(?:以后|都|就)*(?:显示|放|出现|弹|写)?(?:到|在)(?:屏幕)?的?(圆球下面|鼠标旁边|左上角|右上角|左下角|右下角|上面|下面|左边|右边|中间)(?:显示|出现)?",
     lambda m, c: [_set("words_at", coerce("words_at", m.group(1)))]),
    (_A + r"(?:你的(?:文字|字|话|框|回答|提示)|回答|提示框?)(?:的)?位置(?:恢复)?(?:自动|你自己(?:选|定|挑)|随便|默认)", lambda m, c: [_set("words_at", "auto")]),
    (_A + r"(?:你的(?:文字|字|话|框|回答|提示)|回答|提示框?)(?:多)?(?:停留?|显示|留)(?:得)?(久|长|短)" + _BIT, lambda m, c: [_set("words_time", round(min(5.0, max(0.5, c.words_time * (0.67 if m.group(1) == "短" else 1.5))), 2))]),
    # itself
    (_A + r"(?:你自己|自己|圆球)(?:先)?(?:隐藏|藏|收)(?:一下|起来|了)?|(?:隐藏|藏起来?|收起)(?:你自己|圆球)|你?先?退下(?:吧)?", lambda m, c: [_self("hide")]),
    (r"(?:你)?(?:别|不要)挡(?:着|住|到)?(?:我|这里|这儿)?(?:了)?|(?:你)?(?:让开|闪开|挪开|走开)(?:一?点儿?|一下)?", lambda m, c: [_self("aside")]),
    (_A + r"(?:面板|球|圆球|图标|你自己|你)(?:挪|移|放|靠|去|搬)(?:动)?(?:到|在)?(?:屏幕)?的?(左上|右上|左下|右下)角?(?:去)?", lambda m, c: [_self("move " + {"左上": "top left", "右上": "top right", "左下": "bottom left", "右下": "bottom right"}[m.group(1)])]),
    (r"(?:你)?(?:刚才|刚刚)(?:你)?(?:说的?|写的?|显示的?)(?:那句|那个|什么|话)?(?:再(?:显示|说|给我看)(?:一次|一遍|一下)?)|(?:再(?:显示|给我看)(?:一次|一遍|一下)(?:刚才的?(?:回答|话|字))?)", lambda m, c: [_self("again")]),
    (r"(?:回答|提示)?(?:先)?(?:别|不要)消失|(?:把)?(?:回答|提示|你这句话?)(?:给我)?(?:钉住|留着|固定(?:住)?)", lambda m, c: [_self("pin")]),
    (_A + r"(?:你自己)?重启(?:一下)?(?:你自己|spacedive)|" + _A + r"(?:你自己|spacedive)重启(?:一下)?", lambda m, c: [_self("restart")]),
    (_A + r"(?:你自己|spacedive)(?:关掉|关闭|关了|退出)|(?:关掉|关闭|退出)(?:你自己|spacedive)", lambda m, c: [_self("quit")]),
    # who it listens to, and whether it asks
    (_A + r"(?:别|不要)(?:理|管|听)(?:闲聊|别人|旁人|其他人|旁边的?人)(?:说话|讲话|说的话?)?", lambda m, c: [_set("ignore_chatter", True)]),
    (_A + r"(?:我说的?)?(?:什么|所有的?话?|每句话?)都(?:听|照做|当成?指令)", lambda m, c: [_set("ignore_chatter", False)]),
    (_A + r"(?:以后|只有|就)*(危险的?|重要的?|要紧的?)?(?:操作|事情?|动手)?(?:之?前)?(?:才|都)?(?:要)?先?(?:问我|确认|等我点头)(?:再做|再动手)?", lambda m, c: [_set("review", "ask"), _set("review_all", not m.group(1))] if m.group(1) or "先" in m.group(0) else None),
    (_A + r"(?:以后)?(?:不用|别|不要)(?:再)?(?:每次)?(?:都)?(?:问我|确认|等我)了?|直接做(?:不用问|别问)(?:我)?", lambda m, c: [_set("review_all", False)]),      # (what they are asked then is worth it)
    (_A + r"(?:用|换成?)(?:系统|真的?|我的)(?:鼠标|光标)", lambda m, c: [_set("pointer", "system")]),
    (_A + r"(?:用|换成?)(?:你)?自己的(?:鼠标|光标)", lambda m, c: [_set("pointer", "own")]),
    # presets
    (_A + r"(?:现在的?|当前的?|这套)(?:设置)?(?:存|保存|记)(?:成|为|作|下来叫)\s*[「“\"']?(.+?)[」”\"']?(?:预设|模式)?", lambda m, c: [Command("preset", text="save " + m.group(1).strip(_TRIM))]),
    (_A + r"删(?:除|掉)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:预设|模式)", lambda m, c: [Command("preset", text="drop " + m.group(1).strip(_TRIM))] if m.group(1).strip(_TRIM) in c.presets else None),
    (_A + r"(?:切到?|切换到?|换成?|换到|用|开启?|进入|改成)?\s*[「“\"']?(.+?)[」”\"']?\s*(?:预设|模式|档)", lambda m, c: [Command("preset", text=m.group(1).strip(_TRIM))] if preset(m.group(1), c) is not None else None),
    (_A + r"(?:设置)?(?:恢复|重置|还原)(?:成|到)?(?:默认|出厂|原来的?(?=设置))(?:设置)?|设置(?:恢复|还原)(?:成|到)?原来的?", lambda m, c: [Command("preset", text="reset")]),
    (_A + r"(?:现在|当前)?(?:是|用的?是?)?(?:什么|哪些|啥)(?:设置|预设|档位?)|(?:看看|看一下|显示|列出|说说)(?:你的?)?(?:设置|预设)|(?:你)?有(?:哪些|什么)预设", lambda m, c: [Command("preset", text="show")]),
    # recording itself (other programs cannot capture the overlay)
    (_A + r"(?:开始|开启)?(?:录屏|录像|录一段|录下来)", lambda m, c: [Command("record", text="on")]),
    (_A + r"(?:停止|结束|别|不要|关掉|停)(?:再)?(?:录屏|录像|录了?)", lambda m, c: [Command("record", text="off")]),
)]
# "打开闲聊过滤", "把闲聊过滤关了吧": a setting that is on or off, by its name
_SWITCH = re.compile(_A + r"(?:(打开|开启|启用|开|进入|切换?到|换到)|(关闭|关掉|关上|关了|停用|关|退出|取消|停止|不要))(?:一下)?(.+?)(?:吧|啊|了)?|"
                     + _A + r"(.+?)(?:给我)?(?:(打开|开启|启用|开开|开)|(关闭|关掉|关上|停用|关))(?:一下|了)?(?:吧|啊)?")
_ALSO = {"闲聊过滤": "闲聊模式", "闲聊": "闲聊模式", "过滤闲聊": "闲聊模式"}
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
    if s == "闲聊模式":
        return [_set("ignore_chatter", True)]
    m = _SWITCH.fullmatch(s)
    if m:
        name = (m.group(3) or m.group(4)).strip(_TRIM)
        name = _ALSO.get(name, name)
        for knob in KNOBS.values():
            if name in (knob.name, knob.key) and isinstance(getattr(cfg, knob.key), bool):
                return [_set(knob.key, bool(m.group(1) or m.group(5)))]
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
            "(faster, bigger text, stop asking...), then `done`. "
            "Keys: action_speed deliberate|balanced|fast, text_scale 0.8-1.6, "
            "glass clear|standard|frosted, glass_tone auto|light|dark, review ask|timed, review_all true|false (false: asks only about secrets, money and what is gone for good), ignore_chatter true|false (闲聊模式; true: people are talking in the room, let pass what is not said to you; false: all you hear is meant for you), "
            "overlay_in_captures true|false, words_at auto|orb|mouse|top left|top|top right|left|middle|right|bottom left|bottom|bottom right (where all your words come up from now on), words_time 0.5-5 (how much longer they stay), panel_anchor left|center|right, max_steps 5-80, silence_ms 200-1500. "
            "Presets: " + ", ".join(PRESETS) + ".\n")
