"""Commands that need no model at all: exact phrases mapped straight to actions.

This is where most of the felt speed comes from. Anything that does not match cleanly
returns None and goes to the model instead; a wrong guess here is worse than a slow answer.
"""
from __future__ import annotations

import re
from typing import Callable

import os

from . import selfset
from . import skills
from . import system
from .commands import Command
from .dialogue import dictation, mask
from .skills import Front

# Whole sentences only. YES is what counts when it was typed; routing.py is stricter with a voice.
YES = re.compile(r"^((?:确认|确定)(?:发送|发布|提交|删除|付款|支付|覆盖|执行)?|是|是的|好|好的|可以|继续|对|(?:发送|发|删除?|覆盖|付款|提交)吧|发送|发出去|"
                 r"yes|yeah|ok|okay|confirm|go ahead|do it|continue)$", re.I)
NO = re.compile(r"^(?:(?:好的?|行|嗯|那|就|先|还是|你|哎呀?)[\s,，]*)*(?:(?:取消|不|不要|不用|别|不行|不是的?|不对|留着|no|nope|don't|do not|cancel)[\s,，]*)+"
                r"(?:发[送布出]?|删[除掉]?|付款?|支付|提交|覆盖|确认|确定|同意|执行|send|delete|pay)?(?:了|吧|啊)*$", re.I)

# Where one step of a request ends and the next begins: an explicit "then"; a comma followed by
# "and also" / "when that is done"; or a comma followed by a word that starts a new action.
_VERBS = (r"(?:进入|打开|启动|切到|切换到|切回|点击|点一下|点开|输入|写上|按一?下|关闭|关掉|新建|创建|搜索|搜一下|"
          r"最大化|最小化|把|到|去|在|向下|向上|往下|往上|算|保存|复制|粘贴|全选|刷新|返回|告诉我|看看|看一下|读一下|念一下|找到)")
_CONNECT = re.compile(
    r"\s*(?:[,，。;；]?\s*(?:然后再|然后|接着|之后|再然后|and then|then)\s*"
    r"|[,，;；]\s*(?:再|并且|并|最后|同时|建完|做完|弄完|完成后|好了之后|完了之后|建好后|建好之后)\s*"
    rf"|[,，;；。]\s*(?={_VERBS}))", re.I)
_GOTO = re.compile(r"^(?:请|帮我|please\s+)?(?:去|到|进入|转到|定位到|跳到|go to)\s*(" + system.PATH + r"[^\s,，。；;、]*)\s*(?:这个)?(?:文件夹|目录)?$", re.I)
_CLOSE = re.compile(r"^(?:请|帮我|please\s+)?(?:关闭|关掉|关了|退出|close|quit)\s*(.+?)(?:窗口|应用|程序)?$", re.I)
_TRIM = " \t\r\n,，。.!！?？;；、"

KEYS_ZH = {
    "回车": "enter", "确认键": "enter", "空格": "space", "退格": "backspace", "删除": "delete",
    "上": "up", "下": "down", "左": "left", "右": "right", "制表": "tab", "退出": "esc",
    "控制": "ctrl", "加": "+", "键": "", "换行": "enter", "上箭头": "up", "下箭头": "down",
    "左箭头": "left", "右箭头": "right", "向上": "up", "向下": "down",
    "control": "ctrl", "escape": "esc", "windows": "win", "command": "win", "option": "alt",
    "return": "enter", "page down": "pagedown", "page up": "pageup", **system.SPOKEN_KEYS,
}

# phrase -> list of commands, tried as full-string matches
SIMPLE: list[tuple[re.Pattern, list[Command]]] = []


def _add(pattern: str, *cmds: Command) -> None:
    SIMPLE.append((re.compile(f"^(?:{pattern})$", re.I), list(cmds)))


def K(combo: str) -> Command:
    return Command("key", text=combo)


_p = r"(?:请|帮我|麻烦|please\s+)?"
_add(_p + r"(?:向|往)?下(?:滚动?|翻|滑|拉)(?:一下|一点|一些)?|下滑|scroll down|page scroll down",
     Command("scroll", direction="down", amount=5))
_add(_p + r"(?:向|往)?上(?:滚动?|翻|滑|拉)(?:一下|一点|一些)?|上滑|scroll up", Command("scroll", direction="up", amount=5))
_add(_p + r"下一页|下翻一页|翻页|page down|next page", K("pagedown"))
_add(_p + r"上一页|上翻一页|page up|previous page", K("pageup"))
_add(_p + r"(?:滚|翻|拉|滑)?到(?:最)?(?:底部?|下面|最后)|scroll to (?:the )?bottom|go to (?:the )?bottom", K("ctrl+end"))
_add(_p + r"(?:滚|翻|拉|滑|回)?到(?:最)?(?:顶部?|上面|开头)|scroll to (?:the )?top|go to (?:the )?top", K("ctrl+home"))
_add(_p + r"返回|后退|退回去?|回到上一页|返回上一页|go back|back", K("alt+left"))
_add(_p + r"前进|go forward|forward", K("alt+right"))
_add(_p + r"(?:返回|回到?|退回|到|去)?(?:上一级|上一层|上级)(?:文件夹|目录)?|向上一级|go up(?: one level)?|up one level", K("alt+up"))
_add(_p + r"刷新(?:一下|页面)?|重新加载|refresh|reload", K("f5"))
_add(_p + r"(?:打开|开|新建|新开)?(?:一个)?新(?:的)?标签页?|new tab|open (?:a )?new tab", K("ctrl+t"))
_add(_p + r"关(?:闭|掉)(?:这个|当前)?标签页?|close (?:this |the )?tab", K("ctrl+w"))
_add(_p + r"下一?个标签页?|next tab", K("ctrl+tab"))
_add(_p + r"上一?个标签页?|previous tab|last tab", K("ctrl+shift+tab"))
_add(_p + r"(?:恢复|重新打开)(?:刚才)?(?:关闭的|关掉的)?标签页?|reopen (?:closed )?tab", K("ctrl+shift+t"))
_add(_p + r"关(?:闭|掉)(?:这个|当前)?(?:窗口|应用|程序)|close (?:this |the )?window", K("alt+f4"))
_w = r"(?:把)?(?:这个|当前|该|它)?(?:窗口)?"
_add(_p + _w + r"最小化(?:窗口)?|minimi[sz]e(?: window)?", Command("minimize"))
_add(_p + _w + r"最大化(?:窗口)?|" + _p + _w + r"(?:放到|放|铺满|占满)?全屏|maximi[sz]e(?: window)?", Command("maximize"))
_add(_p + r"(?:显示|回到|返回)桌面|show desktop", K("win+d"))
_add(_p + r"复制|拷贝|copy", K("ctrl+c"))
_add(_p + r"粘贴|paste", K("ctrl+v"))
_add(_p + r"剪切|cut", K("ctrl+x"))
_add(_p + r"撤销|撤回|undo", K("ctrl+z"))
_add(_p + r"重做|恢复撤销|redo", K("ctrl+y"))
_add(_p + r"全选|select all", K("ctrl+a"))
_add(_p + r"保存(?:一下)?|存一下|save", K("ctrl+s"))
_add(_p + r"查找|find", K("ctrl+f"))
_add(_p + r"(?:按)?回车|换行|press enter|enter|hit enter", K("enter"))
_add(_p + r"(?:切换|换)(?:一下)?窗口|switch window", K("alt+tab"))
_add(_p + r"(?:打开|开)?开始菜单|(?:open )?start menu", K("win"))
_add(_p + r"截图|截屏|screenshot|take a screenshot", K("win+shift+s"))
_add(_p + r"放大|zoom in", K("ctrl+plus"))
_add(_p + r"缩小|zoom out", K("ctrl+minus"))
_add(_p + r"(?:声音|音量)(?:大|高)(?:一?点)?|volume up|louder", K("volumeup"), K("volumeup"))
_add(_p + r"(?:声音|音量)(?:小|低)(?:一?点)?|volume down|quieter", K("volumedown"), K("volumedown"))
# (a bare "静音" is for its own ears: dialogue.MUTE)
_NOISE = r"(?:这台|这个|那个)?(?:电脑|系统|声音|音量|视频|音乐|喇叭|扬声器|音响|播放器)"
_add(_p + rf"(?:把|将)?{_NOISE}(?:的声音)?(?:也|先|给我|调成|调到|调|设成|设为|开)*(?:静音|取消静音)|(?:取消)?静音{_NOISE}|(?:把|将)?(?:电脑|系统)?(?:的)?声音关(?:掉|了|上)?|"
          r"(?:un)?mute (?:the |my |this )?(?:computer|pc|system|sound|audio|volume|speakers?|video|music|laptop)", K("mute"))
_add(_p + r"暂停(?:播放)?|播放|pause|play", K("playpause"))
_add(_p + r"(?:清除|清掉|去掉|擦掉)(?:这些|所有)?(?:标注|标记|圈|圈圈|提示)|clear(?: the)?(?: annotations| drawings| marks)?",
     Command("clear"))

_OPEN = re.compile(r"^(?:请|帮我|please\s+)?(?:打开|启动|运行|开一下|开|open|launch|start)\s*(.+)$", re.I)
_SWITCH = re.compile(r"^(?:请|帮我|please\s+)?(?:切换到|切到|切回|回到|跳到|switch to|go to|focus)\s*(.+)$", re.I)
_TYPE = re.compile(r"^(?:请|帮我|please\s+)?(?:输入|打字|键入|写上|写下|打上|type|write(?: down)?|enter text|dictate)\s*[:：,，]?\s*(.+)$", re.I | re.S)
_CLICK = re.compile(r"^(?:请|帮我|please\s+)?(?:点击|点一下|点开|点|单击|选择|选中|click(?: on)?|tap|select|choose)\s*(.+?)(?:按钮|这个按钮|button)?$", re.I)
_DCLICK = re.compile(r"^(?:请|帮我|please\s+)?(?:双击|double[- ]?click(?: on)?)\s*(.+?)$", re.I)
_RCLICK = re.compile(r"^(?:请|帮我|please\s+)?(?:右键(?:点击|单击)?|右击|right[- ]?click(?: on)?)\s*(.+?)$", re.I)
_PRESS = re.compile(r"^(?:请|帮我|please\s+)?(?:按一?下?|按下|press|hit)\s*(.+?)(?:键)?$", re.I)
_SEARCH = re.compile(r"^(?:请|帮我|please\s+)?(?:搜索|搜一下|搜|查一下|查查|百度一下|谷歌一下|search(?: for)?|google|look up)\s*(.+)$", re.I)
_SCROLL_N = re.compile(r"^(?:向|往)?(上|下)(?:滚动?|翻|滑)\s*(\d+)\s*(?:下|格|次)?$|^scroll (up|down) (\d+)$", re.I)
_WAIT = re.compile(r"^(?:等|等待|wait)\s*(\d+)\s*(秒|毫秒|s|ms|seconds?)?$", re.I)

BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", *system.BROWSERS)


def first_clause(partial: str) -> tuple[str, str] | None:
    """For a sentence still being spoken: (finished first step, connector that followed), or None.

    Only a step that is already followed by a connector counts as finished, so "打开计算" is never
    taken for the whole of "打开计算器".
    """
    text = partial.strip()
    m = _CONNECT.search(mask(text))
    if not m or not m.group(0).strip(_TRIM):
        return None
    head = text[:m.start()].strip(_TRIM)
    return (head, text[:m.end()]) if head else None


def split_clauses(text: str) -> list[str]:
    """Split on explicit connectors only. Words to be written down stay in one piece, with their punctuation."""
    out: list[str] = []
    rest = text.lstrip(_TRIM)
    while m := _CONNECT.search(mask(rest)):
        out.append(rest[:m.start()].strip(_TRIM))
        rest = rest[m.end():].lstrip(_TRIM)
    out.append(rest.strip(_TRIM) if dictation(rest) is None else rest.strip())
    return [c for c in out if c]


def to_combo(spoken: str) -> str | None:
    s = spoken.strip().lower()
    for zh, en in sorted(KEYS_ZH.items(), key=lambda kv: -len(kv[0])):
        s = s.replace(zh, f" {en} " if en != "+" else "+")
    parts = [p for p in re.split(r"[\s+＋]+", s) if p]
    return "+".join(parts) if parts else None


# "输入你好，然后按回车": the end is more likely meant for us than for the page. A model has to read it.
_THEN_DO = re.compile(r"(?:然后|接着|之后|最后|再|并且?|\bthen)\s*(?:再|帮我)?\s*(?:按|点|保存|存|发送?|回车|换行|关闭|关掉|打开|新建|全选|"
                      r"press|click|save|send|close|open)", re.I)
# "写上你好，先别保存": what comes after the comma is meant for us
_NOT_WORDS = re.compile(r"[，,。;；]\s*(?:(?:但是?|不过|先|千万|记得)\s*)*(?:别|不要|不用|不必|无需)\s*先?\s*(?:保存|存|发|提交|回车|关|动)|"
                        r"[,.;]\s*(?:but |and )?(?:don'?t|do not|without|never)\s+(?:sav|send|submit|clos|press)", re.I)
# "写上一首诗", "write a cover letter", "输入今天的日期": this is what it is about, not the words themselves. A model has to write it,
# or to say that these are the words after all
_DESCRIBED = re.compile(
    r"(?:[一两二三四五六七八九十几\d]+\s*(?:[首段句条封篇份行个](?!人)|点(?=建议|意见|理由|原因|要求|想法|计划|注意))|(?:一?些|若干)|"
    r"(?:(?:今天|明天|昨天|后天|现在|当前|此刻|目前)的?(?:日期|时间|几点|几号|星期几|周几|天气)|"
    r"(?:我|你|他|她|咱|我们)的?(?:邮箱|名字|姓名|电话|手机号?|地址|学号|生日|签名))(?=$|[，,。和跟以])|(?:刚才|刚刚|上面|前面|剪贴板|桌面上?)[^，,。]{0,8}的)|"
    r"(?:an?|some|another|the|my|our|\d+|two|three|four|five|several|a few)\s+(?:[\w-]+\s+){0,4}?"
    r"(?:letters?|e-?mails?|notes?|poems?|essays?|stor(?:y|ies)|paragraphs?|lists?|messages?|repl(?:y|ies)|summar(?:y|ies)|reports?|speech(?:es)?|sentences?|lines?|"
    r"haikus?|jokes?|introductions?|invitations?|functions?|scripts?|programs?|reviews?|posts?|captions?|date|time)\b|today'?s date", re.I)
_COUNTED = re.compile(r"(.+?)这?([一两二三四五六七八九十几\d]+)个大?字")            # "生日快乐四个字"
_COUNT = {c: i for i, c in enumerate("零一二三四五六七八九十")} | {"两": 2}
_IN_QUOTES = re.compile(r"“([^“”]+)”|\"([^\"]+)\"|「([^「」]+)」|『([^『』]+)』")


# "写上三号楼二单元，存到素材里面，叫地址": all of it was typed. Whether what follows a comma is more of the words ("把钥匙放前台") or an order
# ("放桌面上") no list of words can tell: only a short thing said in one go is typed at once, the rest a model reads. Of 35 orders tacked on
# without a comma, by somebody who had not seen the list below, nine got past it; none of them was as short as this
_FURTHER = re.compile(r"[，,；;。！!？?\n]\s*\w|\.\s+\w")
# the same without a comma, where the recogniser left it out: "写上你好保存到桌面", "输入收到发出去"
_ORDER_TOO = re.compile(r"(?:保存|另存|存)(?:到|成|为|进|一下|盘)|(?:文件名|标题|名字)就?(?:叫|是|为|用)|(?:另起|换)一?[行页]|下一行|[写打]上|写下|输入|"
                        r"\S(?:顺便|顺手|完了|完[以之]?后|好了|之后|以后|接着|然后|最后|[给帮]我|麻烦|直接|整个|全部|后面|下面|底下|前面)|"
                        r"\S(?:发[给到]|打印|导出|翻译?成|复制|粘贴|加[个上]|删[掉了]|弄成|改成|变成|调[大小成]|放[到在进])|"
                        r"\S(?:加粗|居中|标红|斜体|下划线|保存|存[了上]?|发送|发出去|发[了掉]|换行|回车|关掉|关闭)(?:一下|就行|吧|了)*$|"
                        r"\S\s*\b(?:and|then)\s+(?:then |please )?(?:save|send|close|print|make|press|hit|call|put|add|bold|cent(?:er|re)|start|go)\b|"
                        r"\b(?:save (?:it|this|that)|(?:send|print|email|close|copy) (?:it|this|that)|in bold|for me|please)\b", re.I)
_SHORT = 8                        # characters of Chinese; a word of English counts for one and a half


def _length(words: str) -> float:
    return len(re.findall(r"[\u4e00-\u9fff]", words)) + 1.5 * len(re.findall(r"[a-z']+|\d+", words, re.I))


def to_write(words: str) -> str | None:
    """What stands behind "写上": the very words, or None when it only says what they are about."""
    m = _IN_QUOTES.fullmatch(words)
    if m:
        return next(g for g in m.groups() if g)
    if _FURTHER.search(words) or _ORDER_TOO.search(words) or _length(words) > _SHORT or _THEN_DO.search(words) or _NOT_WORDS.search(words) or _DESCRIBED.match(words):
        return None
    m = _COUNTED.fullmatch(words)
    if m and m.group(1) in ("这", "那"):
        return None
    if m:
        n = int(m.group(2)) if m.group(2).isdigit() else _COUNT.get(m.group(2))
        if m.group(2) == "几" or n == len(re.sub(r"\W", "", m.group(1))):
            return m.group(1)
    return words


# one phrase and a full stop: the stop comes from the recogniser, not from the person
_LONE_STOP = re.compile(r"^([^，。！？；、,.!?;\n]+)[。.]$")
_OFFICE_JOIN = re.compile(r"(打开|启动)\s*(excel|word|powerpoint|ppt)\s*[,，]\s*(新建|创建|建)", re.I)
_OFFICE_NEW = re.compile(r"^(?:打开|启动|开)\s*(excel|word|powerpoint|ppt)\s*(?:并|然后|再)?\s*(?:新建|创建|建|开)(?:一个|一份|个)?(?:新的?)?(?:空白)?(?:的)?"
                         r"(?:工作簿|工作表|表格|文档|演示文稿|幻灯片|ppt|文件)?$", re.I)
# the same as people say it: "空白的 Excel 表来一张", "给我来个新的 Word 文档", "a blank Word document"
_OFFICE_WANTED = re.compile(r"^(?:你|请|麻烦|帮我|给我|先|再)*(?:(?P<make>新建|创建|建|打开|开|来|弄|搞|整|我?想?要)(?:上|出)?)?\s*(?:一)?(?:张|个|份)?\s*(?P<new>(?:全?新|空白?)的?)?\s*(?P<app>excel|word|powerpoint|ppt)\s*"
                            r"(?P<what>表格?|工作簿|工作表|文档|演示文稿|幻灯片|文件)?\s*(?P<end>(?:给我)?(?:来|开|建|弄|搞|整|要)(?:上|出)?(?:一)?(?:张|个|份))?(?:吧|呗|啊)?$|"
                            r"^(?:please\s+)?(?:(?:open|create|start|make|give me|get me)\s+)?(?:me\s+)?(?:a|an)\s+(?:new|blank|empty|new blank|new empty)\s+(?P<en>excel|word|powerpoint)\s*(?:document|workbook|spreadsheet|sheet|presentation|file)?$", re.I)
_SAVE_AS = re.compile(r"^(?:把(?:它|这个文件|这个文档|文档|表格|这个表格?)?)?(?:另存为|另存到|保存到|保存为|保存成|存到|存成|存为)\s*[\"'“「]?(" + (r"[A-Za-z]:[\\/]" if system.SETTINGS is None else system.PATH) + r".+?)[\"'”」]?$")


_UNINSTALL = re.compile(r"^(?:你|就|先|那个|这个)*(?:(?P<to>请|麻烦|帮我|给我|把|将|我(?:想|要))(?:你|请|麻烦|帮我|给我|把|将|那个|这个|就|先)*)?(?P<name>[^，,。]{2,30}?)(?:这个|那个)?(?:软件|程序|应用)?(?:给我?|都|直接)*(?:卸载|卸)(?:了|掉|一下|卸载)*(?:吧|啊|呗)?$|"
                        r"^(?:你|请|麻烦|帮我|给我|就|先|直接)*卸载(?:一下|掉)?(?P<it>[^，,。]{2,30}?)(?:这个|那个)?(?:软件|程序|应用)?(?:吧|啊|呗)?$|^(?:please\s+)?uninstall\s+(?P<en>.{2,40}?)(?:\s+please)?$", re.I)


class FastPath:
    """`resolve` callbacks let matching depend on what is really on screen / installed."""

    def __init__(self, find_element: Callable[[str], int | None], is_app: Callable[[str], bool],
                 is_window: Callable[[str], bool], foreground_process: Callable[[], str],
                 valid_combo: Callable[[str], bool], front: Callable[[], Front] | None = None,
                 path_exists: Callable[[str], bool] = os.path.isdir,
                 find_item: Callable[[str], int | None] = lambda name: None,
                 settings: Callable[[], object] | None = None, closing: Callable[[str], str] = lambda name: "",
                 program: Callable[[str], str] = lambda name: "", item_name: Callable[[int], str] = lambda item: "",
                 torn: Callable[[str], bool] = lambda clause: False) -> None:
        self.closing = closing
        self.program = program                     # the full name of an installed program, if exactly one is called so
        self.settings = settings
        self.find_item, self.item_name, self.torn = find_item, item_name, torn
        self.find_element = find_element
        self.is_app = is_app
        self.is_window = is_window
        self.foreground_process = foreground_process
        self.valid_combo = valid_combo
        self.front = front or (lambda: Front(process=foreground_process()))
        self.path_exists = path_exists

    def plan(self, text: str) -> tuple[list[Command], list[str], str]:
        """(commands, the steps of the request they cover, what is left for the model).

        The request is cut into steps and as many leading steps as possible are turned into exact
        commands. "Open the calculator, work out 365 × 24, then make a folder named after the result"
        loses its first two steps here, and the model is only asked about the third."""
        # "打开 Excel，新建一个空白工作簿" is one step: the start screen and the blank document belong together.
        # What is to be written down is not touched
        at = dictation(text)
        at = len(text) if at is None else at
        text = skills.join_settings(_OFFICE_JOIN.sub(r"\1 \2 \3", text[:at])) + text[at:]
        # "打开 Excel，第一行写……": starting a program is a step of its own, whatever the rest looks like
        clauses = None
        head = re.match(r"^\s*([^，,；;。]+?)\s*[，,；;。]\s*(.+)$", text, re.S)
        if head:
            first = head.group(1).strip(_TRIM)
            m = _OPEN.match(first)
            if self._office_wanted(first) or (m and self.is_app(m.group(1).strip(_TRIM))) or self._to_uninstall(first):
                clauses = [first] + split_clauses(head.group(2))
        if clauses is None:
            clauses = split_clauses(text)
        # the same further along: "……，然后打开 Word 新建空白文档，写一句……"
        spread: list[str] = []
        for clause in clauses:
            head = re.match(r"^\s*([^，,；;。]+?)\s*[，,；;。]\s*(.+)$", clause, re.S)
            first = head.group(1).strip(_TRIM) if head else ""
            m = _OPEN.match(first) if first else None
            if first and (self._office_wanted(first) or (m and self.is_app(m.group(1).strip(_TRIM))) or self._to_uninstall(first)):
                spread += [first, head.group(2)]
            else:
                spread.append(clause)
        clauses = spread
        if not clauses or len(clauses) > 8:
            return [], [], text
        cmds: list[Command] = []
        done: list[str] = []
        front = self.front()
        for i, clause in enumerate(clauses):
            name = self._to_uninstall(clause)
            if name:                               # its uninstaller comes up at once, and the model goes through with it
                return ([*cmds, Command("uninstall", text=name)], [*done, clause],
                        "，然后".join([f"go through with it in the uninstaller of {name}, which is in front now", *clauses[i + 1:]]))
            got = self._one(clause, first=(i == 0), front=front)
            if got is None:
                break
            cmds += got
            done.append(clause)
            for c in got:                      # what will be in front once these have run
                if c.op == "open":
                    low = c.text.strip().lower()
                    if self.path_exists(c.text):
                        front = Front("explorer.exe", "", "CabinetWClass")
                    elif low in ("calculator", "calc", "计算器"):
                        front = Front(title="计算器")
                    else:
                        front = Front()
                elif c.op == "switch" or (c.op == "key" and c.text in ("alt+tab", "alt+f4", "win+d")):
                    front = Front()
        return cmds, done, "，然后".join(clauses[len(done):])

    @staticmethod
    def _office_wanted(s: str, front: Front | None = None) -> str:
        """The program of Office a new document is wanted in, or ""."""
        m = _OFFICE_NEW.match(s)
        app = m.group(1) if m else ""
        m = None if app else _OFFICE_WANTED.match(s)
        if m and (m.group("en") or (m.group("make") or m.group("end")) and (m.group("new") or m.group("make") not in ("打开", "开", "要", "我要", "想要", "我想要", None) or m.group("end"))):
            in_folder = front is not None and front.process.lower() == "explorer.exe" and front.cls == "CabinetWClass"
            if not (in_folder and m.group("make") in ("新建", "创建", "建")):        # (there it may be to be a file in that folder)
                app = m.group("en") or m.group("app")
        return {"ppt": "powerpoint"}.get(app.lower(), app.lower())

    def _to_uninstall(self, clause: str) -> str:
        m = _UNINSTALL.match(clause.strip(_TRIM))
        if not m or m.group("name") and not m.group("to") and re.search(r"了$", clause.strip(_TRIM)):      # "微信卸载了" tells, it does not order
            return ""
        return self.program((m.group("name") or m.group("it") or m.group("en")).strip(_TRIM))

    def starts(self, clause: str) -> bool:
        """Is this step to open or go to a program? Told by the name alone, without a look at the screen: it is asked while
        they are still speaking, on the thread that hears them."""
        m = _OPEN.match(clause) or _SWITCH.match(clause)
        return bool(m) and self.is_app(m.group(1).strip(_TRIM))

    def match(self, text: str) -> list[Command] | None:
        """Commands for the whole request, or None when any part of it needs the model."""
        cmds, done, rest = self.plan(text)
        return cmds if done and not rest else None

    def _one(self, s: str, first: bool, front: Front | None = None) -> list[Command] | None:
        said, s = s.strip(), s.strip(_TRIM)
        if not s:
            return []
        for pat, cmds in SIMPLE:
            if pat.match(s):
                return [Command(**vars(c)) for c in cmds]
        if first and self.torn(s):
            return None
        if self.settings is not None:              # about its own settings: no screen and no model needed
            got = selfset.parse(s, self.settings())
            if got and not first and any(c.text.startswith("text_scale") for c in got):
                return None                        # "打开 Word，把字体改大一点" is about the letters in there
            if got is not None:
                return got
        app = self._office_wanted(s, front or self.front())
        if app:
            if self.is_window(app):                # already running: a new document next to what is open
                return [Command("switch", text=app), Command("key", text="ctrl+n"), Command("blank")]
            # freshly started Office shows its start screen; Esc there gives a blank document
            return [Command("open", text=app), Command("blank")]
        m = _SAVE_AS.match(s)
        if m:
            return [Command("saveas", text=m.group(1).strip().strip("\"'“”「」"))]
        front = front or self.front()
        for skill in (lambda: skills.arithmetic(s, front), lambda: skills.new_folder(s, front, self.path_exists),
                      lambda: skills.files(s, front, self.find_item, self.item_name) if first else None,
                      lambda: skills.rename(s, front), lambda: skills.window(s), lambda: skills.settings(s)):
            got = skill()
            if got is not None:
                return got
        m = _GOTO.match(s)
        if m and self.path_exists(m.group(1)):
            return [Command("open", text=m.group(1))]
        m = _CLOSE.match(s)
        keys = self.closing(m.group(1).strip(_TRIM)) if m else ""
        if keys and system.QUIT and keys == "alt+f4" and re.match(r"(?:请|帮我|please\s+)?(?:退出|quit)", s, re.I) and not re.search(
                r"\.\w{1,5}$", m.group(1).strip(_TRIM)):         # (of a document only its window)
            keys = system.QUIT
        if keys:
            return [Command("switch", text=m.group(1).strip(_TRIM)), Command("key", text=keys)]
        m = _SCROLL_N.match(s)
        if m:
            d = m.group(1) or m.group(3)
            n = int(m.group(2) or m.group(4))
            return [Command("scroll", direction="down" if d in ("下", "down") else "up", amount=min(n, 40))]
        m = _WAIT.match(s)
        if m:
            unit = (m.group(2) or "秒").lower()
            ms = int(m.group(1)) * (1 if unit in ("毫秒", "ms") else 1000)
            return [Command("wait", amount=min(ms, 5000))]
        m = _TYPE.match(said)
        if m:
            words = to_write(_LONE_STOP.sub(r"\1", m.group(1).strip()))
            return None if words is None else [Command("type", text=words)]
        m = _OPEN.match(s)
        if m:
            name = m.group(1).strip(_TRIM)
            if self.is_app(name):
                return [Command("open", text=name)]
            if first:
                file = self.find_item(name) if front.is_desktop else None
                if file is not None:
                    return [Command("dclick", target=file)]
                eid = self.find_element(name)
                if eid is not None:
                    return [Command("click", target=eid)]
            return None
        m = _SWITCH.match(s)
        if m:
            name = m.group(1).strip(_TRIM)
            if self.is_window(name):
                return [Command("switch", text=name)]
            if self.is_app(name):
                return [Command("open", text=name)]
            return None
        m = _SEARCH.match(s)
        if m and not _FURTHER.search(m.group(1)) and self.foreground_process().lower().removesuffix(".exe") in BROWSERS:
            return [Command("key", text="ctrl+l"), Command("type", text=m.group(1).strip()), Command("key", text="enter")]
        for pat, op in ((_DCLICK, "dclick"), (_RCLICK, "rclick"), (_CLICK, "click")):
            m = pat.match(s)
            if m:
                if not first:
                    return None  # the screen will have changed by then; let the model look
                eid = self.find_element(m.group(1).strip(_TRIM))
                return [Command(op, target=eid)] if eid is not None else None
        m = _PRESS.match(s)
        if m:
            combo = to_combo(m.group(1))
            combo = combo and system.said_keys(combo, self.foreground_process())
            if combo and self.valid_combo(combo):
                return [Command("key", text=combo)]
            if first:
                eid = self.find_element(m.group(1).strip(_TRIM))
                if eid is not None:
                    return [Command("click", target=eid)]
        return None
