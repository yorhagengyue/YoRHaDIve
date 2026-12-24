"""Taking back the last thing it did ("回退", "刚才那行不要了").

Every task leaves a journal of the commands that changed something. To take a task back, the
program it was done in is brought forward and Undo is pressed once for every change the task made.
How many that is can be counted exactly in the plain cases (cells typed into a spreadsheet, a
formatting button, a file operation in Explorer); otherwise the count is left to a model, which is
told what was done and checks the result on the screen.

The chat application list is also used to ask for confirmation before sending a message.
"""
from __future__ import annotations

import re

from . import system

# what a person says to take the last thing back (a bare "撤销" stays one Ctrl+Z)
ROLLBACK = re.compile(
    r"^(?:请|帮我)?(?:把)?(?:(?:刚才|刚刚|上一步|上一个|上一条|这一步|那一步|最后(?=[一做加写改输添]+[步次的]))(?:做的|加的|写的|改的|输入的|添加的)?(?:那|这)?(?:[行个步条句段张页]|一[行个步条句段])?"
    r"(?:的|做的|加的|写的|改的|输入的|添加的)?(?:操作|修改|改动|内容|东西)?(?:都|全)?"
    r"(?:撤销|撤回|回退|退回去?|不要了?|不算|去掉|取消|作废)(?:掉|吧|了)?(?:[,，。\s]*(?:回退|撤销|退回去|恢复原样))?"
    r"|(?:(?:再|继续|接着)(?:往[回前])?(?:回退|撤回|撤销|退)一?(?:步|次|下)|回退一?[步次下]|回退|退回去|退回上一步|回到上一步|(?:撤[销消回]|取消|还原)(?:掉|一下)?你?(?:刚才|刚刚|上一?[步次])(?:你|给我|让你|叫你)?(?:那[步次些]|[做改写加填弄]的|的?(?:操作|修改|改动|更改|动作|步骤))?|恢复原样|(?:恢复|还原)[成到]?(?:原来|之前)的?(?:样子?|状态)?|还原回去|"
    r"回到(?:刚才|之前|原来)(?:的样子|的状态)?|roll ?back|(?:undo|revert|take back) (?:that|(?:the|your) (?:(?:last|previous) )?(?:change|edit|step|action)s?|what you(?:'ve)?(?: just)? (?:did|done))|take that back)(?:吧|一下)?)$", re.I)

JUST_UNDO = re.compile(r"^(?:请|帮我|麻烦)?(?:撤销|撤回|undo)(?:一下|吧|掉)?$", re.I)

SHEETS = {"excel.exe", "et.exe", "soffice.bin", "scalc.exe"}
_NAME_BOX = re.compile(r"name box|名称框", re.I)
_FORMAT = re.compile(r"^(?:bold|italic|underline|加粗|倾斜|斜体|下划线|居中|center|align .*|左对齐|右对齐|"
                     r"increase font size|decrease font size|增大字号|减小字号)$", re.I)
_EDIT_KEYS = {"ctrl+b", "ctrl+i", "ctrl+u", "delete", "backspace", "ctrl+v", "ctrl+x", "ctrl+d", "ctrl+shift+n"}
_WORDS = {"winword.exe", "wps.exe"}                      # there a new paragraph is a step of its own for Undo
_QUIET_KEYS = re.compile(r"^(?:enter|tab|esc|home|end|up|down|left|right|pageup|pagedown|f2|ctrl\+(?:home|end|a|c|s|up|down|left|right)|"
                         r"shift\+(?:up|down|left|right|tab))$")

# Saving puts the change into the file, and Undo does not get it out of there again
_SAVES = re.compile(r"^key ctrl\+(?:shift\+)?s$|^saveas\b|(?<!不)(?:保存|另存)|\b(?<!don't )save\b", re.I)
# the words that only say "that last thing, take it back". What a sentence has besides these names something
_LAST_THING = re.compile(r"刚才|刚刚|上一|最后|不要了?|不用|不对|不行|不算|作废|取消|算了|错|撤销|撤回|回退|退回去?|退|恢复原样|还原|去掉|内容|东西|操作|修改|改动|输入|文字|数字|数据|一下|"
                         r"[这那一些个行步次条句段张页都也全再又我你它的了吧掉啊把将请帮给加写改填做弄添打敲字哎呀嗯呃话\s,，。;；!！]")

# programs through which words reach other people
CHAT_APPS = {"weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "tim.exe", "discord.exe", "slack.exe", "whatsapp.exe",
             "whatsapp.root.exe", "ms-teams.exe", "teams.exe", "telegram.exe", "dingtalk.exe", "feishu.exe", "lark.exe",
             "kook.exe", "wemeetapp.exe", "olk.exe", "outlook.exe", "thunderbird.exe", "skype.exe", "lync.exe", "oopz.exe", *system.CHATS}
MAIL_APPS = {"olk.exe", "outlook.exe", "thunderbird.exe", *system.MAILS}       # those of them in which Enter is a new line
_SEARCH_BOX = re.compile(r"搜索|查找|search|find", re.I)


def is_search_box(name: str) -> bool:
    return bool(name and _SEARCH_BOX.search(name))


def _edits(key: str, proc: str) -> bool:
    """In a folder a cut changes nothing until something is pasted. One Undo too many would take back what the user did before."""
    return key in _EDIT_KEYS and not (key == "ctrl+x" and proc.lower() == "explorer.exe")


def undoable(op: str, text: str, proc: str) -> bool:
    """Is this command by itself a change that Undo takes back?"""
    return op in ("type", "replace", "folders") or op == "key" and _edits(text, proc) or op.endswith("click") and bool(_FORMAT.match(text.strip()))


def undo_count(journal: list[tuple[str, str, str]], guess: bool = False) -> int | None:
    """How many presses of Undo take back what these commands did, or None when that cannot be
    told from the commands alone. Each entry is (op, text or element name, program). With `guess`,
    commands whose effect is unknown are skipped and the rest is counted: a number to start from."""
    total = 0
    places = _places(journal)
    for i, (op, text, proc) in enumerate(journal):
        proc = proc.lower()
        nxt = journal[i + 1][0] if i + 1 < len(journal) else ""
        if _empties_name(journal, i):
            continue
        if op in ("tap", "dtap") and proc in SHEETS and nxt in ("type", "key"):
            continue                               # picking a cell by pointing at it: changes nothing
        if op in ("click", "dclick", "cclick", "sclick"):
            if _FORMAT.match(text.strip()):
                total += 1
            elif guess and _moves(op, text, proc):
                total += 1
            elif not _NAME_BOX.search(text) and not guess:       # (going to a cell changes nothing)
                return None
        elif op == "key":
            if _edits(text, proc):
                total += 1
            elif text == "ctrl+x":
                continue
            elif not _QUIET_KEYS.match(text) and not guess:
                return None
            elif guess and (text == "enter" and nxt == "type" and proc in _WORDS or _moves(op, text, proc) and nxt != "type"):
                total += 1
        elif op == "folders":
            total += 1                             # however many: Windows wrote them down as one step
        elif op == "type":
            if i in places:
                continue
            if proc in SHEETS:
                total += sum(1 for cell in re.split(r"[\t\n]", text) if cell.strip())
            elif proc == "explorer.exe":
                total += 1                         # a rename or a new folder's name
            elif guess:
                total += 1
            else:
                return None                        # how a word processor groups typing into undo steps varies
        elif op == "replace":
            if not guess:
                return None
            total += 1
        elif op in ("saveas", "wait", "look", "see", "say", "done", "switch", "await", "expect", "scroll"):
            continue
        elif not guess:
            return None
        elif _moves(op, text, proc):
            total += 1
    return total


_MOVES = re.compile(r"(?:删除|粘贴|移[到至入](?:回收站|废纸篓)|delete|paste(?: item)?|move to (?:the )?(?:recycle )?(?:bin|trash))(?: ?[(（].*)?$", re.I)


def _empties_name(journal: list[tuple[str, str, str]], i: int) -> bool:
    """Delete, and then a name is typed: that was in the box of the old name, and no file."""
    op, text, proc = journal[i]
    return proc.lower() == "explorer.exe" and (op, text) in (("key", "delete"), ("key", "backspace")) and i + 1 < len(journal) and journal[i + 1][0] == "type"


def cuts_first(journal: list[tuple[str, str, str]]) -> bool:
    """Was something deleted, cut or pasted before the first word was written? What stood before the caret then is not what stood there at first."""
    first = next((i for i, (op, what, _) in enumerate(journal) if op == "type" or (op, what) == ("key", "enter")), 0)
    return any(op == "key" and what in ("delete", "backspace", "ctrl+x", "ctrl+v") for op, what, _ in journal[:first])


def _moves(op: str, text: str, proc: str) -> bool:
    """In a folder: a file was dragged somewhere, pasted, or put into the bin, by a key or from the menu."""
    return proc.lower() == "explorer.exe" and (op == "drag" or op == "key" and text in ("ctrl+v", "delete") or op.endswith("click") and bool(_MOVES.match(text.strip()) or system.MOVES.fullmatch(text.strip())))


def more_than_names(journal: list[tuple[str, str, str]]) -> bool:
    """Files were moved or deleted as well: that a new name is gone again does not show that these are back."""
    return any(_moves(*j) and not _empties_name(journal, i) for i, j in enumerate(journal))


_BACK = re.compile(r"撤[销消回]|回退|退[回掉]|还原|复原|恢复|[改变弄换放移搬挪]回|原样|原来|(?:之前|刚才)的?样|\b(?:undo|revert|restore|back)\b|\bas (?:it|they) (?:was|were)\b", re.I)
_UNDO_BUTTON = re.compile(r"^(?:undo\b|撤[销消])", re.I)


def may_take_back(text: str) -> bool:
    """Can this mean that something is to be as it was ("都改回原来的数字")? There are more ways to say so than a pattern holds, so
    the planner is told what was done, and it decides."""
    return bool(_BACK.search(text))


def only_undid(journal: list[tuple[str, str, str]]) -> bool:
    """Were these commands nothing but Undo, by its key or its button?"""
    return bool(journal) and all((op, what) == ("key", "ctrl+z") or op.endswith("click") and _UNDO_BUTTON.match(what.strip()) for op, what, _ in journal)


def changed(rec: dict) -> bool:
    """Did this request change something that Undo can take back? One that was to tell what is there clicks its way to it, and that is no change."""
    return bool(rec["journal"]) and undo_count(rec["journal"], guess=bool(rec.get("read"))) != 0 and not rec.get("sent")


_NOT_AFTER_ALL = re.compile(r"(?:否|不|取消|no|cancel|don['’]?t .*)(?: ?[(（].*)?$", re.I)


def lost(journal: list[tuple[str, str, str]]) -> str:
    """Did these commands do something that no Undo gets back? "all" when they changed nothing else, "some", or ""."""
    gone, rest = False, []
    for i, (op, text, proc) in enumerate(journal):
        nxt = journal[i + 1][:2] if i + 1 < len(journal) else ("", "")
        if system.for_good(op, text, proc) and nxt != ("key", "esc") and not (nxt[0].endswith("click") and _NOT_AFTER_ALL.match(nxt[1].strip())):
            gone = True
        else:
            rest.append((op, text, proc))
    return "" if not gone else "some" if any(undoable(*j) or _moves(*j) for j in rest) else "all"


def _places(journal) -> set[int]:
    """Which of these commands typed a cell's address into the name box: that goes somewhere and writes nothing."""
    got, inside = set(), False
    for i, (op, text, _) in enumerate(journal):
        if op.endswith("click") or op.endswith("tap"):
            inside = bool(_NAME_BOX.search(text))
        elif op == "type" and inside:
            got.add(i)
            inside = "\n" not in text
        elif op == "key" and text == "enter":
            inside = False
    return got


def written(journal: list[tuple[str, str, str]]) -> list[str]:
    """The pieces of text these commands left behind: when they are taken back, that is what has to go."""
    places = _places(journal)
    return [piece.strip() for i, (op, text, _) in enumerate(journal) if op in ("type", "folders") and i not in places
            for piece in re.split(r"[\t\n]", text) if piece.strip()]


def saved(journal: list[tuple[str, str, str]]) -> bool:
    """Was a file saved after the first of these changes?"""
    first = next((i for i, entry in enumerate(journal) if undoable(*entry)), len(journal))
    return any(_SAVES.search(f"{op} {text}") for op, text, _ in journal[first + 1:] if op not in ("type", "folders"))


def names_another(text: str, last: str) -> bool:
    """Does a sentence that takes something back name anything ("B2那个", "第一次改的", "那两个") that the last request, `last`,
    does not speak of?"""
    return not ROLLBACK.match(text) and any(w and w.casefold() not in last.casefold() for w in _LAST_THING.split(text))


def describe(journal: list[tuple[str, str, str]], limit: int = 14) -> str:
    """The journal as command lines, for telling a model what was done, and in which program when there were several."""
    several = len({proc.lower() for _, _, proc in journal}) > 1
    lines = [(f'{op} "{text}"' if op in ("type", "saveas") or op.endswith("click") else
              "new folders " + ", ".join(f'"{n}"' for n in text.split("\n")) if op == "folders" else f"{op} {text}") + (f" (in {proc})" if several else "")
             for op, text, proc in journal]
    return "; ".join(lines[-limit:])
