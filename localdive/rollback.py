"""Taking back the last thing it did ("回退", "刚才那行不要了").

Every task leaves a journal of the commands that changed something. To take a task back, the
program it was done in is brought forward and Undo is pressed once for every change the task made.
How many that is can be counted exactly in the plain cases (cells typed into a spreadsheet, a
formatting button, a file operation in Explorer); otherwise the count is left to a model, which is
told what was done and checks the result on the screen.

Also here: which programs talk to other people, so that a message is never sent, and their
windows never go to a cloud model, without the person's say-so.
"""
from __future__ import annotations

import re

# what a person says to take the last thing back (a bare "撤销" stays one Ctrl+Z)
ROLLBACK = re.compile(
    r"^(?:请|帮我)?(?:把)?(?:(?:刚才|刚刚|上一步|上一个|上一条|这一步|那一步|最后)(?:做的|加的|写的|改的|输入的|添加的)?(?:那|这)?(?:[行个步条句段张页]|一[行个步条句段])?"
    r"(?:的|做的|加的|写的|改的|输入的|添加的)?(?:操作|修改|改动|内容|东西)?(?:都|全)?"
    r"(?:撤销|撤回|回退|退回去?|不要了?|不算|去掉|取消|作废)(?:掉|吧|了)?(?:[,，。\s]*(?:回退|撤销|退回去|恢复原样))?"
    r"|(?:回退|退回去|退回上一步|回到上一步|撤销上一步|撤销刚才(?:那步|的操作|做的)?|恢复原样|恢复成原来的?样子?|还原回去|"
    r"回到(?:刚才|之前|原来)(?:的样子|的状态)?|roll ?back|undo that|take that back)(?:吧|一下)?)$", re.I)

SHEETS = {"excel.exe", "et.exe", "soffice.bin", "scalc.exe"}
_NAME_BOX = re.compile(r"name box|名称框", re.I)
_FORMAT = re.compile(r"^(?:bold|italic|underline|加粗|倾斜|斜体|下划线|居中|center|align .*|左对齐|右对齐|"
                     r"increase font size|decrease font size|增大字号|减小字号)$", re.I)
_EDIT_KEYS = {"ctrl+b", "ctrl+i", "ctrl+u", "delete", "backspace", "ctrl+v", "ctrl+x", "ctrl+d", "ctrl+shift+n"}
_QUIET_KEYS = re.compile(r"^(?:enter|tab|esc|home|end|up|down|left|right|pageup|pagedown|f2|ctrl\+(?:home|end|a|c|s|up|down|left|right)|"
                         r"shift\+(?:up|down|left|right|tab))$")

# programs through which words reach other people
CHAT_APPS = {"weixin.exe", "wechat.exe", "wechatappex.exe", "qq.exe", "tim.exe", "discord.exe", "slack.exe", "whatsapp.exe",
             "whatsapp.root.exe", "ms-teams.exe", "teams.exe", "telegram.exe", "dingtalk.exe", "feishu.exe", "lark.exe",
             "kook.exe", "wemeetapp.exe", "olk.exe", "outlook.exe", "thunderbird.exe", "skype.exe", "lync.exe", "oopz.exe"}
_SEARCH_BOX = re.compile(r"搜索|查找|search|find", re.I)


def is_search_box(name: str) -> bool:
    return bool(name and _SEARCH_BOX.search(name))


def undo_count(journal: list[tuple[str, str, str]], guess: bool = False) -> int | None:
    """How many presses of Undo take back what these commands did, or None when that cannot be
    told from the commands alone. Each entry is (op, text or element name, program). With `guess`,
    commands whose effect is unknown are skipped and the rest is counted: a number to start from."""
    total = 0
    in_name_box = False
    for i, (op, text, proc) in enumerate(journal):
        proc = proc.lower()
        nxt = journal[i + 1][0] if i + 1 < len(journal) else ""
        if op in ("tap", "dtap") and proc in SHEETS and nxt in ("type", "key"):
            continue                               # picking a cell by pointing at it: changes nothing
        if op in ("click", "dclick", "cclick", "sclick"):
            if _NAME_BOX.search(text):
                in_name_box = True                 # going to a cell: changes nothing
            elif _FORMAT.match(text.strip()):
                total += 1
                in_name_box = False
            elif not guess:
                return None
        elif op == "key":
            if text in _EDIT_KEYS:
                total += 1
            elif not _QUIET_KEYS.match(text) and not guess:
                return None
            if text == "enter":
                in_name_box = False
        elif op == "type":
            if in_name_box:
                continue                           # a cell address typed into the name box
            if proc in SHEETS:
                total += sum(1 for cell in re.split(r"[\t\n]", text) if cell.strip())
            elif proc == "explorer.exe":
                total += 1                         # a rename or a new folder's name
            elif guess:
                total += 1
            else:
                return None                        # how a word processor groups typing into undo steps varies
        elif op in ("saveas", "wait", "look", "see", "say", "done", "switch", "await", "expect", "scroll"):
            continue
        elif not guess:
            return None
    return total or None


def describe(journal: list[tuple[str, str, str]], limit: int = 14) -> str:
    """The journal as command lines, for telling a model what was done."""
    lines = [f'{op} "{text}"' if op in ("type", "saveas") or op.endswith("click") else f"{op} {text}" for op, text, _ in journal]
    return "; ".join(lines[-limit:])
