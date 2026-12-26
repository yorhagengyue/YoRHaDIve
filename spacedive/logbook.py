"""What was done on this computer on somebody's behalf, written down for them to read: one text file a day, on this computer and nowhere else.

They were mostly at something else while it happened. So for each errand there is what was asked for, every step that was taken, the window
it was taken in, how it ended and how long it took; and a line for each window that was only read, as what stands in it went to the model.
Every line is written the moment it is true: when the session is killed in the middle, what was done until then stands there.

A secret is not for a file. What went into a box for one is left out (the executor knows the box: `Executor.hidden`), wherever else it comes
up (`Typed`), and so is whatever looks like one, or was called one in the request, wherever else it comes up. When in doubt it is left out.
"""
from __future__ import annotations

import ctypes
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable

from .commands import Command
from .hant import letters
from .turns import alone

LONGEST = 200                                    # of one text that was typed, or one remark
GONE = "••••"
# What a secret is called. (A box, a page or a mode is none, nor is what is said of passwords in general)
_KIND = r"(?:box|field|mode|page|screen|button|manager|prompt|dialog|window|list|hint|policy|reset|protect\w*)\b"
_THE_WORD = (r"(?:密码|口令(?!红包)|密钥|私钥|金钥|助记词|令牌|权杖|暗号|通行码|存取码|(?:验证|校验|动态|安全|认证|确认|短信|登录|授权|激活|取件|恢复|备用)码|(?<![员生园工禁诊者书分])卡号|身份证|身分证|社保号|护照号)(?!框|栏|页|管理|强度|错误)|"
             r"\b(?:pass ?(?:words?|codes?|phrases?|wd)|pwd|pw|otp|cvv2?|cvc2?|csc|ssn|social security(?: number)?|credentials?|(?:api|access|secret|private)[ _-]?key|secret|token|(?<=my )pin|(?<=your )pin|(?<=the )pin|pin(?=\s?(?:code|number|is\b|[:=(]|\d{4}))|2fa|mfa|"
             r"(?-i:PIN)|(?:verification|security|one-time|auth(?:entication)?|login|recovery|sms|text|digit) code|card (?:number|no\b\.?))(?![a-z])(?! " + _KIND + ")")
_WORD = re.compile(_THE_WORD, re.I)
# Where it is told what it is: ("密码是：…", "the password for my account should be …"), and what stands there when none is told
_END = r"[^.!?。！？\n:：=,，;；]"
_NOTHING = (r"(?!(?:not?|the|an?|my|your|in|on|at|be|to|required|needed|wrong|incorrect|empty|too|asked|under|shown|hidden|called|there|here|still|already|saved|stored|kept|sent|given|typed|entered|only|always|never|for|from|by|"
            r"it|that|this|what|where|when|which|how|optional|masked|visible|found|written|changed|set|reset|filled|valid|invalid|expired|case|longer|shorter|different|same|unknown|missing|blank|ok|fine|right|one|first|second|last|below|"
            r"above|next|inside|after|before|with|out|up|now|again|good|bad|long|short|weak|strong|displayed|accepted|rejected|checked|also|just|very|both|either|all|any|some|as|if|so|then|and|or|of|ctrl|alt|shift|win)(?![-\w]|\.\w)|"
            r"correct(?=\W*(?:$|\n|and\b|now\b|then\b|for\b))|什么|多少|哪|[不没错对空要必第在由从会]|自动|可选|[一二三四五六七八九十\d]+位)")
_ONE = r"""(?:["'“「『《`<*]+(?P<q{0}>[^"'”」』》`>*\n]{{1,80}})["'”」』》`>*]|(?P<t{0}>(?:[^\s"'“”「」，,。；;]|[,;](?=[!-~]))+))"""       # in quotation marks, or up to the next space
_TOLD = re.compile(rf"(?:{_THE_WORD})(?:['’]s\s+|(?:(?!\bis\b|是){_END}){{0,40}}?(?:[:：=→–—]|[-=]>|\b(?:is|was|(?:should|will|must) be)\b|[是为成]))[:：=\s]*{_NOTHING}{_ONE.format(1)}"
                   rf"|\b(?:chang|sett?|reset|updat)\w*\b{_END}{{0,30}}?(?:{_THE_WORD}){_END}{{0,20}}?\b(?:to|as)\b\s*{_NOTHING}{_ONE.format(2)}|(?:{_THE_WORD}){_END}{{0,20}}?\b(?:changed|set|reset|updated) (?:to|as)\b\s*{_NOTHING}{_ONE.format(3)}"
                   rf"|\b(?:use|enter|type|try|with)\s+{_NOTHING}(?P<b>[!-~]{{4,}})\s+(?:as|for)\s+(?:(?:the|my|a|your)\s+)?(?:\w+\s+)?(?:{_THE_WORD})"
                   rf"|用\s*(?P<z>[!-~]{{4,}})\s*(?:当|做|作为?)\s*(?:{_THE_WORD})"
                   rf"|(?:密码|口令|密钥|暗号)(?:[^\S\n]*(?:输入|[填写用敲输])[^\S\n]*|[^\S\n]*)(?!(?:forgot|password|manager|login|sign|field|box|input)\b)(?P<l>[a-z][!#-&(-~]{{4,}})"
                   rf"|\b(?:password|passphrase|passcode)[^\S\n]+{_NOTHING}(?!{_KIND}|(?:please|twice|entry|required|settings?|options?|change|has|have|does|may|can|comes|goes|was|are)\b)(?P<e>[a-z][!#-&(-~]{{5,}}?)(?=[.,;!?]*(?:$|\s(?:$|and|then|to|on|in)))"
                   rf"|\bpass(?:[^\S\n]*[:=][^\S\n]*|[^\S\n]+)(?=[!-~]{{0,40}}\d)(?P<p>[!-~]{{4,}})", re.I)
# A sentence in which such a word stands: whatever is made of letters and digits in it, and each number of four to nine digits, may be the one, before
# the word or after it. It is left out: a word less in this file does no harm
_STOP = re.compile(r"[。！？\n]|[.!?](?=\s|$)")
_MIXED = re.compile(r"(?=[!-~]{0,60}\d)(?=[!-~]{0,60}[a-z@#$%^&*])[^\s\"'“”‘’「」『』《》（）()<>`，。；：！？、\u2e80-\u9fff]{4,}", re.I)
_RUN = re.compile(r"(?<!\d)\d(?:[  -]?\d){3,8}(?!\d)")
_THREE = re.compile(r"(?<!\d)\d{3}(?!\d)")                                             # only of what stands on the back of a card
_LOGIN = re.compile(r"(?:\b(?:log|sign)[ -]?(?:in|on)\b|登[录陆]|\baccounts?\b|账号|帐号|\buser(?: ?name)?\b).{0,60}?(?:\b(?:with|as|using)\b|用|[/:])", re.I)
_LOOSE = re.compile(r"(?<!error )(?<!exit )(?<!status )(?<!return )(?<!product )(?<!item )(?<!zip )(?<!postal )(?<!post )(?<!area )(?<!country )(?<!dialing )(?<!source )(?<!view )(?<!order )(?<!stop )\bcode\b|(?:^|[的个到这那]|[^\u3400-\u9fff])码|短信|\bsms\b|\btext message", re.I)
_SHAPES = re.compile(r"\b(?:sk|pk|rk)[-_][\w-]{12,}|\bgh[pousr]_\w{16,}|\bgithub_pat_\w{16,}|\bxox[abeprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{12,}|\bAIza[\w-]{20,}|\beyJ[\w-]{8,}\.[\w.-]{8,}|"
                     r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)|\b[0-9a-f]{32,}\b", re.S)
_LONG = re.compile(r"(?<![\w+/=\\-])(?=[\w+/=-]{0,99}\d)(?=[\w+/=-]{0,99}[a-z])(?=[\w+/=-]{0,99}[A-Z])[\w+/=-]{28,}(?![\w/\\])")
_PIECE = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|\d+")
_GAP = r"[\s\u00a0.,，·/_\u2010-\u2015-]{0,3}"                                              # how the number of a card may be broken up
_DIGITS = re.compile(rf"(?<!\d)(?<!\d[\s\u00a0.,/_\u2010-\u2015-])\d(?:{_GAP}\d){{12,18}}(?:[ -]?[xX])?(?!\d)")
_CARD = re.compile(r"卡|\b(?:card|visa|mastercard|amex|pay)\b", re.I)
_ID = re.compile(r"(?<!\d)[1-9]\d{5}[ -]?(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[ -]?\d{3}[\dxX](?!\d)")       # an identity card of the mainland


def _is_card(number: str, called: bool, loose: bool) -> bool:
    """By its check digit, or by how it is written: a digit of it may be wrong, and it is still theirs. `called`: a card is spoken of near it."""
    groups = [g for g in re.split(r"\D+", number) if g]
    n = [int(d) for d in "".join(groups)]
    if not 13 <= len(n) <= 19 or number[:2] in ("19", "20"):               # (a date, or some years)
        return False
    right = (sum(n[-1::-2]) + sum(sum(divmod(2 * d, 10)) for d in n[-2::-2])) % 10 == 0
    whole = all(len(g) > 1 for g in groups[:-1])
    return right and (len(groups) == 1 and (len(n) > 13 or n[0] == 4) or len(groups) > 1 and whole and 2 <= n[0] <= 6) or called and whole or loose and len(groups) == 1 and len(n) > 14 or len(groups) > 2 and all(len(g) == 4 for g in groups[:3]) and 2 <= n[0] <= 6


@lru_cache(4000)
def _written(sign: str, digits: bool) -> re.Pattern:
    """One sign of a secret, in the ways a message may write it: in other quotation marks, with a stroke before it, a line break as " / ", a number in groups."""
    return re.compile(r"(?:\s|\\[nt]|/(?=\s))+" if sign.isspace() else r"\\?[\"'“”「」]" if sign in "\"“”「」" else r"\\\\?" if sign == "\\" else
                      re.escape(sign) + "?" if sign in "{}" else (_GAP if digits else "") + re.escape(sign))


class Typed:
    """What went into a box for a secret while an errand lasts, or was about to. It is kept in memory and nowhere else. Whatever leaves this program (a question,
    what the agent is told, the record, a note) goes through `out` last, and there GONE stands in its place, by whatever way it came to be quoted."""

    def __init__(self) -> None:
        self.known: dict[str, tuple] = {}

    def add(self, text: str) -> None:
        """`text` begins with what goes into the box; more of the line may follow it. (Of one or two signs nothing can be found again: every number on the screen would go.)"""
        for one in {re.split(r"[\t\n]", text.strip())[0].strip(), text.strip()}:
            if len(one) > 2 and one not in self.known:
                self.known[one] = self._alone(one) if len(one) < 8 or one.isalpha() and len(one) < 12 else self._long(one)

    def clear(self) -> None:
        self.known = {}

    @staticmethod
    def _alone(one: str) -> tuple:
        """A short one, or one that is a plain word: only where it stands by itself, and not as a part of a sum or as the number of a line in the listing."""
        ends = one[0].isalnum(), one[-1].isalnum()
        return re.compile((r"(?:(?<![A-Za-z0-9_#])|(?<=\\[nt]))" if ends[0] else "") + (r"(?<!\d[.,:])(?<![¥￥$€£])(?<![¥￥$€£] )" if one[0].isdigit() else "")
                          + "".join(_written(x, False).pattern for x in one)
                          + (r"(?![A-Za-z0-9_])" if ends[1] else "") + (r"(?![.,:]\d)(?!\s?(?:%|元|块|[¥￥$€£]))" if one[-1].isdigit() else "")), (), False

    @staticmethod
    def _long(one: str) -> tuple:
        """Any other: wherever it stands, and also when a message has cut it off. What it begins with is looked for, and then how far it goes."""
        digits = _only_digits(one)
        digits = digits if len(digits) > 7 else ""
        signs = list(digits) or [x[0] for x in re.findall(r"\s+|\S", one)]
        first = min(len(signs), 8 if digits or not all(x.isalpha() or x.isspace() for x in signs[:8]) else 12)
        ways = [_written(x, bool(digits)) for x in signs]
        return re.compile((r"(?<!\d)" if digits else "") + re.escape(signs[0]) * bool(digits) + "".join(w.pattern for w in ways[bool(digits):first])), ways[first:], bool(digits)

    def out(self, text: str) -> str:
        spans = []
        for begins, more, digits in list(self.known.values()):
            for m in begins.finditer(text):
                end = m.end()
                for sign in more:
                    if not (one := sign.match(text, end)):
                        break
                    end = one.end()
                if not (digits and text[end:end + 1].isdigit()):             # (that is another number)
                    spans.append((m.start(), end))
        return _without(text, spans)


# what an event of the app says in one of a few words of its own; all else in it was said, written or read
_OWN = {"type", "src", "state", "source", "path", "outcome", "why"}


def through(ev: dict, out: Callable[[str], str]) -> dict:
    """The same event with every text in it put through `out`."""
    return {k: out(v) if isinstance(v, str) and k not in _OWN else v for k, v in ev.items()}


def _without(text: str, spans: list[tuple[int, int]]) -> str:
    done, kept = 0, []
    for a, b in sorted(spans):
        if b > done:
            kept += [text[done:a], GONE] if a >= done and (a > done or not kept) else []
            done = b
    return "".join(kept) + text[done:]


def _only_digits(text: str) -> str:
    return "" if re.search(r"[^\d\s.,，·/_\u2010-\u2015-]", text) else re.sub(r"\D", "", text)


def _sentences(text: str, word: re.Pattern) -> list[tuple[int, int]]:
    """Where the sentences are in which such a word stands (of a very long one the part around it)."""
    out: list[tuple[int, int]] = []
    ends, at = [0, *(m.end() for m in _STOP.finditer(text)), len(text)], 0
    for m in word.finditer(text):
        while at < len(ends) - 2 and ends[at + 1] <= m.start():
            at += 1
        begin, end = max(ends[at], m.start() - 300), min(ends[at + 1], m.end() + 300)
        if out and begin <= out[-1][1] and ends[at] <= out[-1][0]:
            out[-1] = out[-1][0], max(end, out[-1][1])
        else:
            out.append((begin, end))
    return out


def _in(text: str, begin: int, end: int) -> list[tuple[int, int]]:
    """What may be a secret in this sentence."""
    part = text[begin:end]
    found = []
    for m in _MIXED.finditer(part):
        said = m[0].rstrip(".,;:!?")
        said = said if len(said) > 3 else m[0]
        lead = re.match(r"(?:[\w-]+[:=/])?(?=[^\s]{4,}$)", said)              # ("credentials: anna:hunter2": both of it)
        found.append((m.start(), m.start() + len(said)) if lead is not None else (m.start(), m.end()))
    found += [m.span() for m in _RUN.finditer(part)]
    if re.search(r"\b(?:cv[vc]2?|csc|security code)\b|安全码", part, re.I):
        found += [m.span() for m in _THREE.finditer(part)]
    return [(begin + a, begin + b) for a, b in found]


def _secrets(text: str, loose: bool = True) -> list[tuple[int, int]]:
    """Where in `text` (as hant.letters has it) what is called a secret stands, or may stand. `loose`: also in a sentence that speaks of some code or of
    logging in; that is for what is written down, and not for a note, which is refused for it."""
    found = [(m.start(m.lastgroup), m.end(m.lastgroup)) for m in _TOLD.finditer(text)]
    for a, b in list(found):                       # more than one word: "correct horse battery staple"
        if text[a:b].isascii() and text[a:b].isalpha() and (more := re.match(r"(?:[^\S\n]+(?!(?:and|then|to|in|on|for)\b)[a-z]+){1,7}(?=[.,;!?\n]|$)", text[b:], re.I)):
            found.append((a, b + more.end()))
    for a, b in _sentences(text, _WORD):
        here = _in(text, a, b)
        if not here and not any(a <= x < b for x, _ in found):            # it may stand alone in the next one: "The password is:\nhunter2"
            if m := re.match(r"\s*(?:[^\s\d]+\s+){0,2}([!-~]{4,80})", text[b:b + 200]):
                here = [(x, y) for x, y in _in(text, b, b + m.end()) if y >= b + m.end() - 1 or x <= b + m.start(1) < y]
        found += here
    if loose:
        found += [(a + m.start(), a + m.end()) for a, b in _sentences(text, _LOOSE) for m in _RUN.finditer(text[a:b])]
        found += [(m.end() + x, m.end() + y) for m in _LOGIN.finditer(text) for x, y in _in(text[m.end():m.end() + 80].split("\n")[0], 0, 80) if not re.search(r"\.\w{2,4}$|/", text[m.end() + x:m.end() + y])]
    return found


def _numbers(text: str, loose: bool = True) -> list[tuple[int, int]]:
    """Of cards, and of people."""
    return [m.span() for m in _ID.finditer(text)] + [m.span() for m in _DIGITS.finditer(text) if _is_card(m[0], loose and bool(_CARD.search(text[max(0, m.start() - 60):m.end() + 60])), loose)]


def clean(text: str, also: set[str] | frozenset[str] = frozenset(), loose: bool = True) -> str:
    """`text` without what looks like a secret. `also`: those that were named as one before. `loose`: see `_secrets`."""
    plain = letters(text)
    out = _secrets(plain, loose) + _numbers(plain, loose)
    for one in also:
        if digits := _only_digits(one):            # (in whatever groups it is written this time)
            if len(digits) > 2:
                out += [m.span() for m in re.finditer(rf"(?<!\d){_GAP.join(digits)}(?!\d)", plain)]
        elif one:
            out += [m.span() for m in re.finditer(re.escape(one), text)]
    out += [m.span() for m in _SHAPES.finditer(plain)]
    # a long string of which no words can be made. (The name of a file is long as well)
    out += [m.span() for m in _LONG.finditer(plain) if len(m[0]) < 3.3 * len(_PIECE.findall(m[0]))]
    return _without(text, out)


def named(text: str) -> set[str]:
    """What is called a secret in `text`: they said it to have it typed somewhere, and there it may stand alone. Where it ends cannot always be
    told ("the password is hunter2.", "密码是hunter2然后登录"), so each way to read it counts."""
    plain, out = letters(text), set()
    for a, b in _secrets(plain) + _numbers(plain):
        whole = text[a:b]
        head = re.match(r"[!-~]+", whole)
        for one in (whole, *([head[0]] if head else []), *(x for x in re.split(r"[/|&=:]", whole) if len(x) > 3), *re.findall(r"\d{4,}", whole)):       # ("账号密码：anna/hunter2")
            out |= {one, one.rstrip(".!?,;:。！？，；："), one.strip("`'\"*<>()[]{}"), re.sub(r"^[A-Z]-(?=\d+$)", "", one), _only_digits(one)}
    return {v for v in out if len(v) > 2 and GONE not in v}


def speaks_of_one(text: str) -> bool:
    return bool(_WORD.search(letters(text)))


CHINESE, ENGLISH = 0x04, 0x09


def language() -> int:
    """The one Windows shows itself in to this user, by the number Windows gives it."""
    try:
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    except (AttributeError, OSError):
        return ENGLISH


def chinese() -> bool:
    return language() == CHINESE


def home() -> Path:
    return Path(os.environ.get("SPACEDIVE_LOGBOOK") or Path(os.environ["LOCALAPPDATA"]) / "spacedive" / "logbook")


_SAYS = {
    "head": ("What was done on this computer through spacedive on {}. This file is on this computer only.\n"
             "Passwords, codes and card numbers are left out where they can be told for such ({}). That is a guess, and one can get through: read this before you\n"
             "show it to anybody. What was typed stands here, messages to people too. It stays until you delete it, which you can at any time.\n\n",
             "{} 经由 spacedive 在这台电脑上做过的事。这个文件只在这台电脑上。\n密码、验证码、卡号认得出来的都不写（显示成 {}）。认不认得出靠猜，偶尔会漏，给别人看之前先自己看一眼。\n"
             "输入过的文字都记在这里，发给别人的消息也在内。它一直留着，直到你删掉它，随时可以删。\n\n"),
    "read": ("Read, and nothing else: {}{}", "只看了一眼：{}{}"),
    "picture": (", with a picture", "，带图"),
    "asked": ("Asked for, as {} passed it on: {}", "要办的事（{} 转述）：{}"),
    "on": ("Goes on with the same errand", "接着办同一件事"),
    "agreed": ("  {} says you agreed to this in the chat: {}", "  {} 说你在聊天里答应了：{}"),
    "checked": ("  {} compared this with what you had asked for, and went on: {}", "  {} 对照你的原话核过，接着做：{}"),
    "in": ("   in {}", "   在 {}"),
    "unsure": ("   (it cannot be told whether it did anything)", "   （看不出有没有起作用）"),
    "failed": ("   did not work", "   没成"),
    "cut": ("   (cut short)", "   （中途断了）"),
    "so": ("   (it was so already)", "   （本来就是这样）"),
    "secret": ("(not written down)", "（不记）"),
    "more": ("… ({} characters in all)", "……（一共 {} 个字）"),
    "done": ("  Done: {} steps, {:.1f} s.", "  办完了：{} 步，{:.1f} 秒。"),
    "ask": ("  Held back until you say yes in the chat: {}. {} of {} steps were done.", "  停下来等你在聊天里点头：{}。做了 {} 步，一共 {} 步。"),
    "check": ("  Held back until {} has compared it with what you asked for: {}. {} of {} steps were done.", "  停下来让 {} 对照你的原话再核一遍：{}。做了 {} 步，一共 {} 步。"),
    "taken": ("  Stopped, because you clicked or pressed a key. {} of {} steps were done.", "  你动了鼠标或键盘，停了。做了 {} 步，一共 {} 步。"),
    "halted": ("  Stopped by you (Esc twice, or in the chat). {} of {} steps were done.", "  你叫停了（连按两次 Esc，或在聊天里）。做了 {} 步，一共 {} 步。"),
    "open": ("  Not finished. {} of {} steps were done.", "  没做完。做了 {} 步，一共 {} 步。"),
    "nothing": ("  Nothing was done.", "  什么都没做。"),
    "so far": ("  {} steps were done so far.", "  到这里做了 {} 步，还没说办完。"),
}
# What was done, as one would tell it. {0} is what it was done to, {1} what goes with it. A step that is not in here is written as the command it was
_DID = {
    "open": ('opened "{0}"', "打开「{0}」"), "new": ("new document in {0}", "新建一份 {0} 文档"), "switch": ('brought "{0}" to the front', "把「{0}」切到前面"),
    "click": ('clicked "{0}"', "点击「{0}」"), "dclick": ('double-clicked "{0}"', "双击「{0}」"), "rclick": ('right-clicked "{0}"', "右键点「{0}」"),
    "cclick": ('added "{0}" to the selection, or took it out', "加选或去掉「{0}」"), "sclick": ('selected everything up to "{0}"', "一直选到「{0}」"),
    "on": ('turned on "{0}"', "打开开关「{0}」"), "off": ('turned off "{0}"', "关掉开关「{0}」"), "type": ('typed "{0}"', "输入「{0}」"),
    "replace": ('replaced "{0}" with "{1}"', "把「{0}」改成「{1}」"), "cut": ('deleted the words "{0}"', "删掉文字「{0}」"), "key": ("pressed {0}", "按 {0}"),
    "saveas": ("saved as {0}", "另存为 {0}"), "drag": ('dragged "{0}" onto "{1}"', "把「{0}」拖到「{1}」"), "uninstall": ('started the uninstaller of "{0}"', "打开「{0}」的卸载程序"),
    "scroll": ("scrolled {0}", "滚动（{0}）"), "tap": ("clicked at a point in the picture", "在图上点了一下"), "dtap": ("double-clicked at a point in the picture", "在图上双击"),
    "rtap": ("right-clicked at a point in the picture", "在图上点右键"), "swipe": ("dragged in the picture", "在图上拖动"), "maximize": ("maximised the window", "最大化窗口"),
    "minimize": ("minimised the window", "最小化窗口"), "expect": ('waited for "{0}"', "等「{0}」出现"),
}
WHO = {"claude-code": "Claude Code", "claude-ai": "Claude", "claude-desktop": "Claude", "codex-mcp-client": "Codex", "cursor-vscode": "Cursor"}


class Logbook:
    def __init__(self, folder: Path | None = None, on: bool = True, zh: bool | None = None) -> None:
        self.folder, self.on, self.zh = folder or home(), on, chinese() if zh is None else zh
        self.who = "the agent"
        self.trouble = ""                        # why it could not be written, until that was told
        self.secrets: set[str] = set()           # of this errand
        self.typed = Typed()                     # and those that were typed into a box for one
        self.wary = False                        # does it speak of one? Then a word that could be one is left out wherever it is typed
        self.place = ""                          # the window that was written down last
        self.last = ("", 0.0)                    # what was only read last, and when: to look again right away is the same look

    def _says(self, what: str, *given) -> str:
        return _SAYS[what][self.zh].format(*given)

    def _write(self, line: str) -> None:
        if not self.on:
            return
        line = self.typed.out(line)
        path = self.folder / f"{time.strftime('%Y-%m-%d')}.txt"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with alone(self.folder / ".lock"):     # another session may be writing too
                new = not path.exists()
                with open(path, "a", encoding="utf-8", errors="replace", newline="\r\n") as f:       # (a title can end in the middle of an emoji)
                    f.write((self._says("head", path.stem, GONE) if new else "") + f"{time.strftime('%H:%M:%S')}  {line}\n")
        except (OSError, ValueError) as e:
            self.trouble = f"{type(e).__name__}: {e}"

    def _short(self, text: str) -> str:
        text = re.sub(r"[\r\n]+", " / ", clean(self.typed.out(text), self.secrets).strip())
        return text if len(text) <= LONGEST else text[:LONGEST] + self._says("more", len(text))

    def _window(self, title: str, program: str) -> str:
        return f'"{self._short(title)[:80]}" ({program})' if title else program

    # ---- what there is to tell
    def read(self, title: str, program: str, picture: bool = False) -> None:
        said, (was, when), now = self._says("read", self._window(title, program), self._says("picture") if picture else ""), self.last, time.monotonic()
        self.last = said, now
        if said != was or now - when > 60:
            self._write(said)

    def begin(self, request: str, new: bool, yes: str = "", theirs: bool = True) -> None:
        self.last = ("", 0.0)
        said = named(request) | named(yes)
        self.secrets = said if new else self.secrets | said          # (they may add the password only when they are asked for it)
        self.wary = speaks_of_one(request) or not new and self.wary
        if new:
            self.place = ""
        self._write(self._says("asked", self.who, self._short(request)) if new else self._says("on"))
        if yes:
            self._write(self._says("agreed" if theirs else "checked", self.who, self._short(yes)))

    def step(self, c: Command, how: str, title: str, program: str, hidden: bool = False, note: str = "", name: str = "") -> None:
        """`name`: of what it was done to, where the command has only its number. `how`: ok, so (there was nothing to be done), unproved (it was done, and nothing shows it), stopped (in the middle of it), or anything else: then it was not done.
        `hidden`: it went into a box for a secret."""
        said = self._told(c, name or c.name, hidden or c.op != "key" and how not in ("ok", "so", "unproved"))       # (what never got into its box may have been meant for one that hides it)
        place = self._window(title, program)
        tail = self._says("in", place) if place != self.place and program else ""
        self.place = place
        tail += {"unproved": self._says("unsure"), "stopped": self._says("cut"), "so": self._says("so")}.get(how) or (
            "" if how == "ok" else self._says("failed") + (f": {self._short(note)}" if note else ""))
        self._write(f"    {said}{tail}")

    def _told(self, c: Command, name: str, hidden: bool) -> str:
        what, more = {"type": (c.text, ""), "replace": (c.name, c.text), "drag": (name, c.name2), "scroll": (c.direction, "")}.get(c.op, (name or c.text, ""))
        kind = c.mode if c.op == "turn" else "cut" if c.op == "replace" and not c.text else c.op
        if c.op == "key" and hidden:               # (one letter of it, or a paste)
            return _DID["key"][self.zh].format(self._says("secret"))
        if c.op in ("type", "replace"):
            if hidden:
                return _DID["type"][self.zh].split(self.zh and "「" or ' "')[0] + " " + self._says("secret")
            if self._of_one(c.text):
                what, more = (GONE, "") if c.op == "type" else (what, GONE)
        if kind not in _DID or c.op in ("click", "dclick", "rclick", "cclick", "sclick", "turn", "drag") and not what:
            return self._short(str(c))
        return _DID[kind][self.zh].format(self._short(what), self._short(more))

    def _of_one(self, text: str) -> bool:
        """A secret of this errand, or a part of one: the number of a card goes into four boxes."""
        text, digits = text.strip(), _only_digits(text.strip())
        if self.wary and any(3 < len(one) < 41 and not re.search(r"\s", one) and _in(one, 0, len(one)) for one in re.split(r"[\t\n]", letters(text))):
            return True
        return text in self.secrets or len(digits) > 2 and any(digits in re.sub(r"\D", "", x) for x in self.secrets)

    def end(self, how: str, did: int, of: int, took: float, question: str = "") -> None:
        """`how`: done, ask, check, taken, halted, or open."""
        if how == "done":
            self._write(self._says(how, did, took))
        elif how == "ask":
            self._write(self._says(how, self._short(question), did, of))
        elif how == "check":
            self._write(self._says(how, self.who, self._short(question), did, of))
        elif how == "open" and not did:
            self._write(self._says("nothing"))
        elif how == "open" and did == of:
            self._write(self._says("so far", did))
        else:
            self._write(self._says(how, did, of))
