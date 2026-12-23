"""Spoken text as it would be written: 改成七十 -> 改成70, code 点 txt -> code.txt.

For recognisers that write down what was said and nothing more. Only what can be read in one way is changed:
in a sentence that is an order, a wrong number is worse than one written in characters."""
from __future__ import annotations

import re

_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "幺": 1, "两": 2}
_UNIT = {"十": 10, "百": 100, "千": 1000}
_BIG = {"万": 10_000, "亿": 100_000_000}
_CJK = "\u4e00-\u9fff"
_RUN = re.compile(r"[零〇幺一二两三四五六七八九十百千万亿]+")
_SETS = re.compile(r"(?:改[成为]|设[成为]|调[成到]|填[成上]?|等于|乘以?|除以|减去?|写[成上]?)$")      # what follows is a value, even if it is one digit
_CLOCK = re.compile(r"(?:早上|上午|中午|下午|晚上|今晚|凌晨|傍晚|[今明后]天)$")
_ENDS = re.compile(r"\s*(?:$|[，。、；！？,.;!?吧啊哦呢])")
_EXTS = r"txt|docx?|xlsx?|pptx?|pdf|csv|md|py|js|ts|json|html?|css|zip|rar|png|jpe?g|gif|mp3|mp4|wav|exe|log|com|cn|org|net|io"
_DOT = re.compile(rf"(?<=[\w{_CJK}])\s*(?:点|\bdot\b)\s*({_EXTS})(?![a-z])", re.I)
_PAIRS = re.compile(r"(.)\1(.)\2|(.)\3")            # 三三两两, 一一: words, not numbers


def number(run: str) -> int | None:
    """The value of 二十五, 三千零五, 一百五 (150); None when it is not a number said in full."""
    total = part = 0                               # part: what has been said since the last 万 or 亿
    digit, unit, zero, last_big = None, 10_000, False, 10 ** 12
    for i, c in enumerate(run):
        if c in _DIGIT:
            if digit is not None:
                return None
            if c in "零〇":
                if zero or not i:
                    return None
                zero = True
            else:
                digit = _DIGIT[c]
        elif c in _UNIT:
            u = _UNIT[c]
            if u >= unit or digit is None and not (u == 10 and (not i or zero)):
                return None
            part, unit, digit, zero = part + (1 if digit is None else digit) * u, u, None, False
        else:
            part += digit or 0
            if not part or _BIG[c] >= last_big:
                return None
            total, part, unit, digit, zero, last_big = total + part * _BIG[c], 0, 10_000, None, False, _BIG[c]
    if digit is not None:
        before = run[-2:-1]
        if before in ("百", "千"):
            digit *= _UNIT[before] // 10             # 一百五, 三千二
        elif before in ("万", "亿"):
            digit *= _BIG[before] // 10
        part += digit
    elif zero:
        return None
    return total + part


def _digits(run: str) -> str:
    return "".join(str(_DIGIT[c]) for c in run)


def _figures(text: str, kept: list[tuple[int, int]]) -> str:
    out, at = [], 0
    for m in _RUN.finditer(text):
        run, a, b = m.group(), m.start(), m.end()
        if a < at or any(x < b and a < y for x, y in kept):
            continue
        before, after, new = text[:a], text[b:], None
        spoken = all(c in _DIGIT for c in run)
        point = re.match(r"点([零〇一二三四五六七八九]+)(?![十百千万亿半分钟几])", after)
        if before.endswith("百分之"):
            v = _DIGIT[run] if len(run) == 1 and spoken else number(run)
            if v is not None:
                out.append(text[at:a - 3] + f"{v}%")
                at = b
            continue
        if after[:1] in ("几", "来") or run[0] in "万亿百千":
            continue                               # 十几个, 三十来岁, 万一, 千万别
        if spoken and len(run) >= 3 and "两" not in run and not _PAIRS.fullmatch(run):
            new = _digits(run)                     # a telephone number, a year, a code
        elif spoken and len(run) == 1:
            if point and not _CLOCK.search(before) and not re.match(r"点[一二三四五六七八九](?:$|[，。])", after) or _SETS.search(before) and _ENDS.match(after):
                new = _digits(run)
        elif run == "十":
            if _ENDS.match(after) and not before.endswith("第") and before.strip():
                new = "10"
        elif not spoken and number(run) is not None:
            new = str(number(run))
        if new is None:
            continue
        if point:
            new, b = new + "." + _digits(point.group(1)), b + point.end()
        out.append(text[at:a] + new)
        at = b
    return "".join(out) + text[at:]


def written(text: str, names=()) -> str:
    """`names`: what stands on the screen. A name with characters for numbers in it stays as it is."""
    text = re.sub(rf"(?<=[{_CJK}，。、；：！？])\s+|\s+(?=[{_CJK}，。、；：！？])", "", text.strip())
    kept = [m.span() for n in names if len(n) > 1 and _RUN.search(n) for m in re.finditer(re.escape(n), text)]
    text = _figures(text, kept)
    return _DOT.sub(lambda m: "." + m.group(1).lower(), text)
