"""Boxes whose buttons say only yes or no, or "leave": web pages and programs that are made for every system have them. The patterns are those
of Windows (spacedive/system.py), which is not there on a Mac; when they change there, they have to change here."""
from __future__ import annotations

import re

from . import limits

_ACCEL = r"(?:\s*\(?&?[a-z]\)?)?"
_YES = re.compile(rf"(?:是|确定|好的?|继续|仍然?继续|yes|ok|continue){_ACCEL}", re.I)
_NO = re.compile(rf"(?:否|不|no){_ACCEL}", re.I)
_LEAVE = re.compile(rf"(?:仍[要然]?|直接)?(?:退出|离开)|(?:exit|quit|leave)(?: anyway)?{_ACCEL}", re.I)
_FOR_GOOD = re.compile(r"(?=.*(?:删除|delete|remove))(?=.*(?:永久|彻底|(?:不能|无法|不可)(?:恢复|撤[销消]|还原)|permanent|cannot be (?:undone|recovered)))", re.I | re.S)
_SAVE_IT = re.compile(r"(?:是否|要不要|需要|想要?|要|先|吗)[^，,。？?]{0,30}(?<![未不已])(?<!没有)(?<!没)(?:保存|存储)(?!密码|[^，,。？?]{0,6}(?:密码|登录))|(?<![未不已])(?<!没有)(?<!没)(?:保存|存储)(?:对|更改|修改|改动)[^。]{0,60}[吗?？]|"
                      r"\bsave\b(?!.{0,12}password).{0,60}(?:changes|\?)", re.I | re.S)
_LOSES = re.compile(r"(?:未|没有?|不会?|无法)(?:被)?(?:保存|存储)(?![^，,。]{0,6}密码)|(?:更改|修改|改动|编辑|内容|草稿|进度)[^，,。]{0,12}(?:丢失|丢弃|放弃)|(?:放弃|丢弃|丢失)[^，,。]{0,8}(?:更改|修改|改动|编辑|内容|草稿|进度)|"
                    r"\bunsaved\b|\bnot (?:been |be )?saved\b|\bwithout saving\b|\b(?:changes|edits|work|progress|draft)\b.{0,40}\blost\b|\bdiscard\b", re.I | re.S)
_GOES_ON = re.compile(r"退出|关闭|离开|继续|放弃|丢弃|重新(?:加载|打开)|\b(?:exit|quit|close|leave|continue|discard|reload|sure)\b", re.I)
_REPLACES = re.compile(r"(?:已经?存在|已有同名|已包含同名|already (?:exists|contains)).*(?:替换|覆盖|replace|overwrite)|(?:替换|覆盖|replace|overwrite).*(?:已经?存在|已有的|already exists|existing)", re.I | re.S)
_UNINSTALL = re.compile(r"卸载|uninstall", re.I)
_CHANGES = re.compile(r"更改|修改|改动|\bchanges\b", re.I)


def answer(name: str) -> bool:
    return any(r.fullmatch(name.strip()) for r in (_YES, _NO, _LEAVE))


def comes_of(name: str, says: str) -> str:
    """What is lost when this is pressed in a box that says that, or ""."""
    yes, no = _YES.fullmatch(name.strip()), _NO.fullmatch(name.strip())
    offers = _SAVE_IT.search(says)
    if no:
        # (whether to replace an old file, under the title "Confirm Save As": who says No there loses nothing)
        return "不保存" if offers and (not _REPLACES.search(says) or _CHANGES.search(says)) else ""
    if not offers and _LOSES.search(says) and _GOES_ON.search(says):
        return "不保存"
    if yes and (_FOR_GOOD.search(says) and not _UNINSTALL.search(says) or limits.for_good("确定", says)):       # (a 好 or 继续 as well)
        return "永久删除"
    return "覆盖已有的文件" if yes and _REPLACES.search(says) else ""
