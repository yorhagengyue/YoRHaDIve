"""Things people ask a computer for all day that need no model: a sum, a new folder, a rename,
a window to one side, a page of Settings.

Each function looks at one clause of a request and either returns the exact commands for it or
None. They only fire on wording they fully understand; anything else falls through to the model.
The commands may use five steps the model cannot write itself:
    keys "a b c"      several key presses in a row (names as in `key`)
    await "regex"     wait until an element with such a name is on screen
    await_edit        wait until a text box has the keyboard (a rename box, for example)
    expect "regex"    check that an element with such a name is on screen; if not, the model takes over
    folders "a\\nb"    new folders in the folder in front, all at once where Windows lets us, else one by one: by_hand()
Nothing waits for a fixed time: every flow ends with a look at what it was to bring about.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation, getcontext

from . import system
from .commands import Command
from .written import number

getcontext().prec = 28


@dataclass
class Front:
    """The window the person is working in."""
    process: str = ""
    title: str = ""
    cls: str = ""

    @property
    def is_explorer(self) -> bool:
        return self.process.lower() == "explorer.exe" and self.cls in ("CabinetWClass", "ExploreWClass")

    @property
    def is_desktop(self) -> bool:
        return self.process.lower() == "explorer.exe" and self.cls in ("Progman", "WorkerW")

    @property
    def is_calculator(self) -> bool:
        return self.title.strip() in ("计算器", "Calculator")


_P = r"(?:请|帮我|麻烦你?|please\s+)?"
_TRIM = " \t\r\n,，。.!！?？;；、"
_QUOTES = " \"'“”「」"

# ---------------------------------------------------------------------------- sums
_CALC = re.compile(
    _P + r"(?:再)?(?:(打开|用|在|拿)(?:一下)?计算器(?:里|上|来)?\s*[,，]?\s*)?(?:帮我)?(?:再)?"
    r"(?:算一下|算一算|算算|计算一下|计算|算|calculate|compute|what is|what's)\s*(.+?)\s*"
    r"(?:等于多少|等于几|是多少|得多少|等于|=|\?|？)*$", re.I)
_SYMBOL = {"*": "×", "/": "÷", "+": "+", "-": "−"}
_KEY = {"*": "multiply", "/": "divide", "+": "add", "-": "subtract", ".": "decimal"}


def tokens(expr: str) -> list[str] | None:
    """'365 乘以 24' -> ['365', '*', '24']; None unless it is numbers joined by + - * /."""
    t = expr.strip()
    t = re.sub(r"乘以|乘上|乘|×|\*|(?<=\d)\s*[xX]\s*(?=\d)|times|multiplied by", " * ", t, flags=re.I)
    t = re.sub(r"除以|除|÷|/|divided by", " / ", t, flags=re.I)
    t = re.sub(r"加上|加|\+|plus", " + ", t, flags=re.I)
    t = re.sub(r"减去|减|−|(?<=\d)\s*-\s*(?=\d)|minus", " - ", t, flags=re.I)
    toks = t.replace(",", "").split()
    if len(toks) < 3 or len(toks) % 2 == 0:
        return None
    for i, tok in enumerate(toks):
        if i % 2 == 0:
            if not re.fullmatch(r"\d+(?:\.\d+)?", tok):
                return None
        elif tok not in "*/+-" or len(tok) != 1:
            return None
    return toks


def evaluate(toks: list[str]) -> tuple[str, bool] | None:
    """(result as text, exact?) for a chain of one kind of operator, worked left to right the way
    the Windows calculator does it. A chain that mixes + - with * / is refused: the calculator's
    answer would differ from the arithmetic one."""
    kinds = {("md" if op in "*/" else "as") for op in toks[1::2]}
    if len(kinds) > 1:
        return None
    try:
        acc = Decimal(toks[0])
        for op, num in zip(toks[1::2], toks[2::2]):
            n = Decimal(num)
            acc = acc * n if op == "*" else acc / n if op == "/" else acc + n if op == "+" else acc - n
    except (InvalidOperation, DivisionByZero, ZeroDivisionError):
        return None
    text = format(acc.normalize(), "f") if acc != acc.to_integral_value() else str(acc.to_integral_value())
    if "." in text and len(text.split(".")[1]) > 10:
        return format(acc.quantize(Decimal("0.000001")).normalize(), "f"), False
    return text, True


def display_pattern(result: str) -> str:
    """Regex for how the calculator shows a number: 8760 appears as 8,760."""
    whole, _, frac = result.lstrip("-").partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    pat = "[,\u202f ]?".join(groups) + (r"\." + frac if frac else "")
    return r"(?<![\d.,])" + ("-" if result.startswith("-") else "") + pat + r"(?![\d])"


def arithmetic(clause: str, front: Front) -> list[Command] | None:
    m = _CALC.match(clause.strip(_TRIM))
    if not m:
        return None
    toks = tokens(m.group(2))
    if not toks:
        return None
    got = evaluate(toks)
    if got is None:
        return None
    result, exact = got
    pretty = " ".join(_SYMBOL.get(t, t) for t in toks)
    answer = Command("say", text=f"{pretty} = {result}")
    if not (m.group(1) or front.is_calculator):
        return [answer]                      # nobody asked for the calculator: just answer
    seq = ["esc"]
    for t in toks:
        seq += [_KEY[t]] if t in _KEY else [(_KEY["."] if ch == "." else f"num{ch}") for ch in t]
    seq.append("enter")
    cmds: list[Command] = [] if front.is_calculator else [Command("open", text="calculator")]
    # `name` on the key presses says what they are about: the calculator's display (the words go there)
    cmds += [Command("await", text="等于|Equals", amount=5000),
             Command("keys", text=" ".join(seq), name=r"^(?:显示为|Display is)")]
    if exact:
        cmds.append(Command("expect", text=display_pattern(result), amount=1500))
    cmds.append(answer)
    return cmds


# ---------------------------------------------------------------------------- folders
_PATH = system.PATH + r"[^\s,，。；;、]*"
_NAME_OK = re.compile(r"^[\w\u4e00-\u9fff .()（）\-+&@#]{1,40}$")
_NAME_BAD = re.compile(r"[一后]个叫|把|然后|窗口|文件夹|并且|之后|名字|结果|内容|刚才|上面|里面|显示")
_NEWDIR = re.compile(
    _P + rf"(?:(?:到|在|去|进入?)\s*({_PATH})\s*(?:里面?|下面?|中|目录下?|文件夹里?)?\s*[,，]?\s*)?"
    r"(?:在这里|在这儿|在当前(?:文件夹|目录)里?)?\s*(?:新建|创建|建立|建)\s*(.+)$", re.I)
_ONE_A = re.compile(r"^(?:一个|个)?(?:名为|叫做|叫|名字是|名字叫|名叫)\s*(.+?)\s*的?(?:新)?文件夹$")
_ONE_B = re.compile(r"^(?:一个|个)?(?:新的?)?文件夹\s*[,，]?\s*(?:名字|名称|取名|命名|起名)?(?:为|叫做|叫|是|成)?\s*[:：]?\s*(.+)$")
_MANY = re.compile(r"^(?:[一二两三四五六七八九十\d]+个)?(?:新的?)?文件夹\s*[,，]?\s*(?:分别|依次|各自)?(?:名字|名称)?"
                   r"(?:叫做|叫|命名为|名为|为|是)\s*[:：]?\s*(.+)$")
_BARE = re.compile(r"^(?:一个|个)?(?:新的?)?文件夹$")


def _names(raw: str) -> list[str] | None:
    parts = [p.strip(_TRIM + "\"'“”「」") for p in re.split(r"[、,，]|以及|(?:还有|再加上?)(?:一?个)?(?:叫做?)?|和|及", raw)]
    parts = [p for p in parts if p]
    if not parts or any(not _NAME_OK.match(p) or _NAME_BAD.search(p) for p in parts):
        return None
    return parts


_HOW_MANY = re.compile(r"(\d+|[一二两三四五六七八九十]+)\s*个\s*(?:新的?|空的?)?\s*(?:文件夹|目录)")
_FEW = {c: i for i, c in enumerate("一二三四五六七八九", 1)} | {"两": 2}


def new_folder(clause: str, front: Front, exists) -> list[Command] | None:
    m = _NEWDIR.match(clause.strip(_TRIM))
    if not m:
        return None
    path, tail = m.group(1), m.group(2).strip(_TRIM)
    names: list[str] | None
    if _BARE.match(tail):
        names = []
    else:
        mm = _ONE_A.match(tail)
        if mm:
            names = _names(mm.group(1))
            if names and len(names) != 1:
                names = None
        else:
            mm = _MANY.match(tail) if re.search(r"分别|依次|各自|[、]", tail) else None
            mm = mm or _ONE_B.match(tail)
            names = _names(mm.group(1)) if mm else None
    if names is None:
        return None
    said = _HOW_MANY.search(clause)
    count = said and (int(said.group(1)) if said.group(1).isdigit() else number(said.group(1)) or _FEW.get(said.group(1), 0))
    if count and count != max(1, len(names)):
        # Fewer names than were announced: the rest is still to come (苹果、香蕉 of eight), or some ran together
        # (归档发票旅行 of three, 合同归档、菜谱 of three), and then only their sense tells where one ends.
        sizes = [len(n) for n in names]
        if count < len(names) or len(names) < 2 or max(sizes) >= 2 * min(sizes):
            return None
    if path:
        if not exists(path):
            return None
    elif not front.is_explorer:
        return None
    cmds = [Command("open", text=path)] if path else []
    if not names:
        return cmds + [Command("key", text="ctrl+shift+n")]
    return cmds + [Command("folders", text="\n".join(names))]


def by_hand(name: str) -> list[Command]:
    """A new folder with the keyboard."""
    return [Command("key", text="ctrl+shift+n"), Command("await_edit", amount=2000), Command("type", text=name), Command("key", text="enter"), _listed(name)]


def _listed(name: str, more: str = "", ms: int = 1500) -> Command:
    """The folder in front lists this file, with or without its extension. A question that came up instead
    (there is one of that name already) is another window, and fails it."""
    return Command("expect", text=rf"^{re.escape(_HAS_EXT.sub('', name))}{more}(?:\.\w{{1,5}})?$", amount=ms)


_RENAME = re.compile(_P + r"(?:把(?:它|这个|选中的(?:文件|文件夹)?)?\s*)?(?:重命名|改名字?|改个名字?)\s*(?:为|成|叫|做)\s*[:：]?\s*(.+)$", re.I)
_HAS_EXT = re.compile(r"\.\w{1,5}$")


def _retype(new: str) -> list[Command]:
    """Type a new name into a rename box. The box opens with only the part before the extension
    selected, so plain typing keeps the extension; a name that brings its own replaces everything."""
    return ([Command("key", text="f2"), Command("await_edit", amount=2000)]
            + ([Command("key", text="ctrl+a")] if _HAS_EXT.search(new) else [])
            + [Command("type", text=new), Command("key", text="enter"), _listed(new)])


def rename(clause: str, front: Front) -> list[Command] | None:
    m = _RENAME.match(clause.strip(_TRIM))
    if not m or not front.is_explorer:
        return None
    names = _names(m.group(1))
    if not names or len(names) != 1:
        return None
    return _retype(names[0])


POINTED = {"这个", "那个", "这里", "那里", "这儿", "那儿", "这边", "那边", "这一个", "那一个", "鼠标指的", "鼠标指着的", "我指的", "我指着的", "this", "that", "this one", "here", "there"}        # not "它": that is the last one spoken of
# one named file or folder in the File Explorer window in front
_IT = r"\s*(.+?)\s*(?:这个|那个)?(?:文件夹|文件|目录)?\s*"
_F_RENAME = re.compile(_P + r"把" + _IT + r"(?:重命名|改名字?|改个名字?)\s*(?:为|成|叫|做)\s*[:：]?\s*(.+)$")
_F_MOVE = re.compile(_P + r"把" + _IT + r"(?:移动?|挪|放|拖|剪切)(?:到|进|去)\s*(.+?)\s*(?:这个)?(?:文件夹|目录)?(?:里面?|中|下)?$")
_F_COPY = re.compile(_P + r"把" + _IT + r"(?:复制|拷贝)(?:一份|一个副本|个副本)?(?:\s*[,，]?\s*(?:就)?(?:放|留)?在(?:这里|这儿|这个文件夹里?|当前文件夹里?|原地))?$")
_F_DELETE = re.compile(_P + r"(?:把" + _IT + r"(?:删掉|删除|删了|移到回收站|扔进回收站|丢进回收站)|(?:删掉|删除)" + _IT + r")$")
_F_OPEN = re.compile(_P + r"(?:打开|点开|进入|进到|双击)" + _IT + r"$")


def files(clause: str, front: Front, find_item, item_name=lambda item: "") -> list[Command] | None:
    """Rename, move, copy, delete or open one item that is listed in the File Explorer window in front.
    `find_item(name)` gives the number of that item in the current listing, or None; `item_name(number)` its name there, which
    counts when it was only pointed at ("把这个删掉")."""
    def called(said: str, item: int) -> str:
        said = said.strip(_QUOTES)
        return item_name(item) or said if said.casefold() in POINTED else said
    if not front.is_explorer:
        return None
    s = clause.strip(_TRIM)
    m = _F_RENAME.match(s)
    if m:
        item, new = find_item(m.group(1)), _names(m.group(2))
        if item is None or not new or len(new) != 1:
            return None
        return [Command("click", target=item)] + _retype(new[0])
    m = _F_MOVE.match(s)
    if m:
        item, dest = find_item(m.group(1)), find_item(m.group(2))
        name, folder = m.group(1).strip(_QUOTES), m.group(2).strip(_QUOTES)
        if item is None or dest is None or item == dest or folder.casefold() in front.title.casefold():
            return None                      # (the title could not tell then that it is in the other folder)
        name, folder = called(name, item), called(folder, dest)
        return [Command("click", target=item), Command("key", text="ctrl+x"), Command("dclick", target=dest),
                Command("expect", mode="window", text=folder, amount=3000), Command("key", text="ctrl+v"), _listed(name, ms=4000),
                Command("key", text="alt+left")]
    m = _F_COPY.match(s)
    if m:
        item = find_item(m.group(1))
        return None if item is None else [Command("click", target=item), Command("key", text="ctrl+c"), Command("key", text="ctrl+v"),
                                          _listed(called(m.group(1), item), system.COPY_NAME, 4000)]
    m = _F_DELETE.match(s)
    if m:
        name = (m.group(1) or m.group(2) or "").strip()
        item = find_item(name)
        if item is None:
            return None
        # (one that is pointed at was not called by its name: the key itself is looked at, as ever)
        ask = [] if name.casefold() in POINTED else [Command("confirm", text=f"把「{name}」删到回收站")]
        return [*ask, Command("click", target=item), Command("key", text="delete")]
    m = _F_OPEN.match(s)
    if m:
        item = find_item(m.group(1))
        return None if item is None else [Command("dclick", target=item)]
    return None


# "不对，名字应该是 报告二" said right after something was named: rename that thing
_FIX_NAME = re.compile(r"^(?:不对|不是|错了|说错了|弄错了|搞错了)?[\s,，。]*(?:名字|名称|文件夹名|文件名)?\s*(?:应该|应当)?\s*"
                       r"(?:是|叫做?|改成|改为|换成)\s*[:：]?\s*(.+)$")
_MADE = re.compile(r"(?:新建|创建|建立|建|重命名|改名)[^。]*?(?:叫做?|名为|名字是|名字叫|为|成)\s*[:：]?\s*([^\s,，。]+?)\s*(?:的)?(?:新)?(?:文件夹)?$")


def fix_name(prior: str, text: str, front: Front, find_item) -> list[Command] | None:
    """The request before this one gave something a name; now the person says the name was wrong."""
    if not front.is_explorer:
        return None
    m, made = _FIX_NAME.match(text.strip(_TRIM)), _MADE.search(prior.split("；")[-1].strip(_TRIM))
    if not m or not made:
        return None
    new = _names(m.group(1))
    item = find_item(made.group(1))
    if not new or len(new) != 1 or item is None:
        return None
    return [Command("click", target=item)] + _retype(new[0])


# ---------------------------------------------------------------------------- windows
_SNAP = re.compile(_P + r"(?:把)?(?:这个|当前|该)?(?:窗口)?\s*(?:靠|贴|放|移|拖|停|摆|挪)(?:到|在|向|去)?(?:屏幕)?的?\s*(左|右)"
                   r"(?:边|侧|半边|半屏|半|面)?(?:去|来)?$|^(?:snap|dock) (?:to the |to )?(left|right)$", re.I)
_RESTORE = re.compile(_P + r"(?:把)?(?:这个|当前)?(?:窗口)?(?:还原|恢复(?:窗口)?大小|向下还原)$|^restore(?: window)?$", re.I)


def window(clause: str) -> list[Command] | None:
    s = clause.strip(_TRIM)
    m = _SNAP.match(s)
    if m:
        side = (m.group(1) or m.group(2) or "").lower()
        return [Command("key", text="win+left" if side in ("左", "left") else "win+right")]
    if _RESTORE.match(s):
        return [Command("key", text="win+down")]
    return None


# ---------------------------------------------------------------------------- Settings pages
# spoken name -> the page's own address; opening it goes straight there, no clicking through
SETTINGS = {
    "蓝牙和其他设备": "bluetooth", "蓝牙": "bluetooth", "显示器": "display", "显示": "display", "屏幕": "display",
    "分辨率": "display", "亮度": "display", "声音": "sound", "音量": "sound", "网络和internet": "network-status",
    "网络": "network-status", "wifi": "network-wifi", "wi-fi": "network-wifi", "无线网络": "network-wifi",
    "无线": "network-wifi", "系统信息": "about", "关于": "about", "个性化": "personalization",
    "壁纸": "personalization-background", "背景": "personalization-background", "颜色": "colors", "主题": "themes",
    "已安装的应用": "appsfeatures", "应用": "appsfeatures", "默认应用": "defaultapps", "windows更新": "windowsupdate",
    "系统更新": "windowsupdate", "更新": "windowsupdate", "存储": "storagesense", "电源": "powersleep",
    "电池": "batterysaver", "日期和时间": "dateandtime", "时间和语言": "dateandtime", "时间": "dateandtime",
    "语言": "regionlanguage", "输入法": "regionlanguage", "鼠标": "mousetouchpad", "触摸板": "devices-touchpad",
    "键盘": "typing", "通知": "notifications", "夜间模式": "nightlight", "任务栏": "taskbar",
    "开始菜单": "personalization-start", "锁屏": "lockscreen", "隐私": "privacy", "账户": "yourinfo",
    "帐户": "yourinfo", "打印机": "printers", "辅助功能": "easeofaccess", "系统": "system",
    "bluetooth": "bluetooth", "display": "display", "sound": "sound", "network": "network-status",
    "about": "about", "personalization": "personalization", "apps": "appsfeatures", "update": "windowsupdate",
    "storage": "storagesense", "notifications": "notifications", "mouse": "mousetouchpad",
}
SETTINGS = system.SETTINGS or SETTINGS
_KEYS = "|".join(sorted((re.escape(k) for k in SETTINGS), key=len, reverse=True))
_SET_A = re.compile(_P + rf"(?:打开|进入|去|到|看看|看一下|open|go to)?\s*(?:系统|windows|电脑)?\s*设置\s*(?:里面?|中)?的?\s*({_KEYS})\s*"
                    r"(?:设置|页面?|选项|那一页)?$", re.I)
_SET_B = re.compile(_P + rf"(?:打开|进入|去|open)\s*({_KEYS})\s*(?:的)?(?:设置|settings)(?:页面?)?$", re.I)
_SET_JOIN = re.compile(rf"(?:打开|进入)(?:系统)?设置\s*[,，]?\s*(?:然后)?\s*(?:再)?(?:进入|打开|点开|点击|去|找到|切到)\s*({_KEYS})", re.I)


def join_settings(text: str) -> str:
    """'打开设置，进入蓝牙和其他设备' is one destination, not two steps."""
    return _SET_JOIN.sub(lambda m: f"打开设置里的{m.group(1)}", text)


def settings(clause: str) -> list[Command] | None:
    s = clause.strip(_TRIM)
    m = _SET_A.match(s) or _SET_B.match(s)
    if not m:
        return None
    return [Command("open", text=system.SETTINGS_PAGE + SETTINGS[m.group(1).lower().replace(" ", "")])]
