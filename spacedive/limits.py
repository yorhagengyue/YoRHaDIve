"""What a sentence rules out and what it puts at stake: leave it unsent, show and do not touch, do something
that cannot be taken back. Only what is ordered counts. "给小李发消息说不用回复了" is to be sent, and a folder that
is to be called 已付款 has nothing to do with paying.
"""
from __future__ import annotations

import re

from . import system
from .answers import guide_only
from .dialogue import dictation, mask

_NOT = r"(?:别|不要|不许|不用|禁止|不准|先不)"
_SENDING = r"(?:点[击开]?|直接|真的|再|急着)?(?:发(?![票烧货呆火现生言]|快递)[送布出]?|提交|回复)"
_DRAFT = re.compile(rf"{_NOT}{_SENDING}|只(?:保留|存|保存|写|起草).{{0,3}}草稿|\b(?:(?:do not|don.t) send|draft only)\b", re.I)
# the same said after the message: it has to be all of a clause, or it may be part of what is to be written
_NOT_YET = re.compile(rf"(?:但是?|不过|可是?|记得|千万|先|你)*{_NOT}{_SENDING}(?:出?去|给(?:他|她|对方|人家))?(?:了|啊|哦|哈|掉)*|"
                      r"只?(?:存|保存|留)(?:成|为|个|一?份)?草稿(?:就行|就好)?|(?:but )?(?:do not|don.t) send(?: it)?(?: yet)?", re.I)
# "别点取消，点保存", "别发给张三，发给李四": this one not, but that one
_INSTEAD = re.compile(r"[\s,，。;；](?:而?是|改成?|要|直接|去|再)*(?:点|按|单击|双击|选|勾|发(?=[送给到])|click|press|send)", re.I)
_CALLED = re.compile(r"((?:叫做?|名为|命名为?|名字(?:是|写)?|标题(?:是|写)?|改成|改为|called|named)\s*)[^，,。;；]+", re.I)
_THING = r"(?!日期|时间|日|记录|状态|方式|情况|页|表(?![单格])|单(?!元)|列|栏|文件夹|人(?![员物们])|金额|账户|成功|失败|的|键|按钮)"
_STAKE = re.compile(
    r"(?<![已未待被刚])(?:发送|发布|发表|提交|删除|删[掉了]|删(?=[这那第所全选旧])|移除|清空|清除|清掉|卸载|格式化|支付|付款|购买|下单|转账|"
    rf"确认订单|永久|[扔丢](?:掉|了|[进到])){_THING}|"
    r"(?:^|\b(?:please|and|then|to|now|it)\s+)(?:send|post|publish|submit|buy|purchase|order|pay|transfer)\b(?!\s+(?:date|number|by))|"
    r"\b(?:delete|remove|erase|uninstall|empty|discard|sign out|log out)\b|\bformat (?:the |my )?(?:disk|drive|usb|card|[a-z]:)" + (f"|{system.STAKES}" if system.STAKES else ""), re.I)


def draft_only(text: str) -> bool:
    """Is what gets written to stay unsent?"""
    at, shown = dictation(text), mask(text)
    m = _DRAFT.search(shown)
    if m and not _INSTEAD.search(shown, m.end()):
        return True
    said = re.split(r"[,，。;；！!]|(?=\bbut\b)", text[at:])[1:] if at is not None else ()
    return any(_NOT_YET.fullmatch(s.strip()) for s in said)


def show_only(text: str) -> bool:
    """Is it to point at something and press nothing?"""
    shown = mask(text)
    m = re.search(r"别|不要|don.t|do not", shown, re.I)
    return guide_only(shown) and not (m and _INSTEAD.search(shown, m.end()))


def at_stake(text: str) -> str:
    """The word for what cannot be taken back, or ""."""
    m = _STAKE.search(_CALLED.sub(r"\1", mask(text)))
    return m.group(0).strip() if m else ""
