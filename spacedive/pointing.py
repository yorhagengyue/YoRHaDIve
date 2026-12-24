"""What they point at with the mouse while they say "this".

People have the mouse on a thing when they say "this", or go there while they speak, and are often somewhere else by the time
the sentence is over. What is done about it can come seconds later, when the list has moved up or another window lies there.
So it is settled at the word: where the mouse rested then, and what lay there. From then on the thing goes by its name and
never by the place."""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field, replace

from . import perception as P
from . import system

# "把这个删了", "点一下这里", "what is this". Not "这样", "这次", "这么". Nor "旁边那个文件夹", "最大的那个", "刚才那张", "另外那个": those say
# themselves which one it is, and the mouse lies wherever it was left. ("我点的那个" is about the mouse.)
_WHERE = ("旁边", "隔壁", "左边", "右边", "左侧", "右侧", "左面", "右面", "上面", "下面", "上边", "下边", "前面", "后面", "前边", "后边", "外面", "里面", "外边", "里边", "上方", "下方",
          "左上角", "左下角", "右上角", "右下角", "中间", "顶上", "底下", "对面", "刚才", "刚刚", "之前", "上次", "昨天", "今天", "另外", "另", "其他", "其它", "其余", "剩下", "最后", "末尾", "开头", "最.")
_ONE = r"(?:个|里|儿|条|行|张|封|份|段|句|一|栏|列|格|块|处|边|几个|两个|些)"
THIS = re.compile(rf"这{_ONE}|{''.join(f'(?<!{w})' for w in _WHERE)}(?<![^指点选停放看]的)那{_ONE}|此处|鼠标|光标|指(?:的|着)|\b(?:this|that|these|those|here|there|pointer|cursor|pointing|(?:the|my) mouse)\b", re.I)
# They say themselves that it is what the mouse is on: the thing it points at ("鼠标停着的", "把鼠标下面这个…"), or that it points at this. (Not "买个鼠标",
# "鼠标放大一点", "打开 Cursor", nor where it is to go or how it lies: "把鼠标放到…", "鼠标放在合同上", "鼠标放错了". Nor what lies beside it, is left out or is denied.)
_MOUSE = r"(?:鼠标|光标)(?:箭头|指针)?(?:现在|正在?|刚才|刚刚)?"
_THE_MOUSE = re.compile(rf"{_MOUSE}(?:(?:指向?|停留?|悬停?|放|搁|所?在|点(?=着)|对(?=[着准]))[着到在准]?的|[这那][里儿边]的|(?:底下|下[面边]?)(?:的|(?=[这那]))|上[面边]?的?[这那])|"
                        rf"(?<!把)(?<!将){_MOUSE}(?:指[着向在]?的?就?是?(?:[这那哪]|什么)|(?:停|放|搁|悬停?)在这|的?[这那](?:个|儿|里|边)?\s*(?:$|[，,。；;]))|指着的?[这那]|(?<![意是])指的[这那]|"
                        r"\b(?:under|beneath) (?:the |my )?(?:mouse|pointer|cursor)\b|\b(?:where|at) (?:the |my )?(?:mouse|pointer)\b|"
                        r"\bwith (?:the |my )?(?:mouse|pointer|cursor) (?:on|over)\b|"
                        r"\b(?:mouse|pointer|cursor)(?: is|'s) (?:pointing|hovering|(?:on|over|at)\b(?! (?:the|an?|my)\b))|\bi(?:'m| am) (?:pointing|hovering)\b", re.I)
# (And these are about the place where they write.)
_CARET = re.compile(r"光标[^，,。；;]{0,3}(?<!现)(?<!正)[在放]|光标[^，,。；;]{0,6}[这那的](?:一|个)?(?:[行段句词字格列页里儿边]|单元格|地方|位置)|"
                    r"\b(?:type|write|insert|paste|words?|lines?|paragraph|sentence|text|cell)\b[^,.;]{0,30}\bcursor\b", re.I)
_NOT_THAT = re.compile(r"(?:不是|不要|别|除了?|没有?|\bnot\b|\bexcept\b|\bbut\b|\bnext to\b|\bbeside\b)(?:[^，,。；;]{0,8}|[ a-z']{0,24})$", re.I)
_BUT_NEAR = re.compile(r"^[^，,。；;到]{0,8}(?:旁边|隔壁|[左右上下前后][边面侧]|[上下前后]一|以外|之外|除外|一样|同样|同名|同类)|^(?:位置|地方|[这那]?[个份张条])?(?:就|都|也|可|有点)?(?:不[是对准]|错|偏|歪)", re.I)
_LATE = (0.65, 0.15)         # a word is known so long after it was spoken: at the most, at the least
_JUST = 2.5                  # so long before they begin to speak a movement of the mouse still belongs to it
_LONG = 10.0                 # and after so long it no longer does. In between nobody can tell
_TYPING = 8.0                # (so much longer when they type it, with the hand that was on the mouse)
_FAR = 8                     # pixels: less is a table that was knocked
_NUDGE = 40                  # and so far, a line or two of a list, it may have slid when they let go of it
_REST = 0.12                 # a mouse that stays so long in one place points at something
_WHOLE = ("item", "row", "tree", "tab")                    # a line of a list, whose parts have names of their own (名称)
_WHOLE_TYPES = (50007, 50029, 50024, 50019, 50000, 50005)  # the same as UI Automation calls them, and buttons and links


class Trail:
    """Where the mouse was while they spoke."""

    def __init__(self, cursor) -> None:
        self.cursor = cursor
        self.on = False
        self.path: list[tuple[float, tuple[int, int]]] = []       # since when it was where
        self.words: list[tuple[int, int]] = []                     # where it was at the first "this" of the sentence, at the second, ...
        self._turn = 0
        self._quiet = 0.0                                          # how long the mouse had not been moved when they began
        self._moved: float | None = None                           # when it last was; None: nobody watches
        self._over = threading.Event()

    def watch(self) -> None:
        """From now on it is known when the mouse was last moved. (Windows only tells when anything was last pressed or moved, by
        whom ever: the key that began the sentence, and what we did ourselves, count as well.)"""
        self._moved = time.monotonic() - 60.0
        threading.Thread(target=self._see, daemon=True, name="mouse").start()

    def _see(self) -> None:
        at = self.cursor()
        while not self._over.wait(0.2):
            now = self.cursor()
            if abs(now[0] - at[0]) + abs(now[1] - at[1]) > _FAR:
                at, self._moved = now, time.monotonic()

    def close(self) -> None:
        self._over.set()

    def quiet(self) -> float:
        """For how many seconds has it lain where it is?"""
        return time.monotonic() - self._moved if self._moved is not None else system.untouched()

    def begin(self) -> None:
        self._quiet = self.quiet()
        self.path, self.words, self.on = [(time.monotonic(), self.cursor())], [], True
        self._turn += 1
        threading.Thread(target=self._follow, args=(self._turn,), daemon=True, name="trail").start()

    def end(self) -> None:
        self.on = False

    def _follow(self, turn: int) -> None:
        while self.on and turn == self._turn:
            self.seen(self.cursor())
            time.sleep(0.04)

    def seen(self, at: tuple[int, int]) -> None:
        if at != self.path[-1][1]:
            self.path.append((time.monotonic(), at))
            del self.path[:-500]

    def heard(self, text: str) -> None:
        """The sentence so far."""
        for _ in range(len(THIS.findall(text)) - len(self.words)):
            self.words.append(self._then())

    def _then(self) -> tuple[int, int]:
        """Where it rested when a word was spoken that has just become known, or came to rest right after it."""
        now, path = time.monotonic(), list(self.path)
        ends = [t for t, _ in path[1:]] + [now]
        rests = [(t, end, at) for (t, at), end in zip(path, ends) if end - t >= _REST or end == now]
        then = [at for t, end, at in rests if t <= now - _LATE[1] and end >= now - _LATE[0]]
        return then[-1] if then else rests[-1][2]

    def stirred(self) -> bool | None:
        """Did they use the mouse for this sentence, or did it lie where it was? None: it was moved a while ago."""
        x, y = self.path[0][1] if self.path else (0, 0)
        if self.on and any(abs(a - x) + abs(b - y) > _FAR for _, (a, b) in self.path):
            return True
        quiet, more = (self._quiet, 0.0) if self.on else (self.quiet(), _TYPING)
        return True if quiet < _JUST + more else False if quiet >= _LONG + more else None

    def places(self, text: str) -> list[tuple[str, tuple[int, int]]]:
        """Each "this" of the whole sentence, and where the mouse was. Typed ones are about where it is now."""
        said = THIS.findall(text)
        if said and self.on:
            self.heard(text)
            return list(zip(said, self.words))
        return [(w, self.cursor()) for w in said]


@dataclass
class Pointed:
    word: str
    at: tuple[int, int]
    hwnd: int = 0                                  # the window there
    title: str = ""
    program: str = ""
    name: str | None = None                        # of the thing; None: not settled yet, "": nothing that has a name
    kind: str = ""
    key: tuple = ()
    asked: object = field(default=None, repr=False)          # the question to the program what lies there
    anew: bool | None = True                       # was the mouse brought there for this, or did it just happen to lie there? None: who knows
    nth: int = 0                                   # which "this" of the sentence, from 0

    def settle(self, snap: P.Snapshot, per) -> None:
        """What is it? `snap` was taken just now."""
        if self.name is not None:
            return
        self.name = ""
        if self.asked is not None:
            self.asked.wait(0.4)
            there, self.asked = self.asked.answer or [], None
            e = _whole([e for name, _, key in there for e in snap.elements if e.name and (e.name, e.key) == (name, key)])
            if e is None:                          # not in this window, or not any more
                kinds = [t for t in there if t[0] and t[1] in _WHOLE_TYPES] or [t for t in there if t[0]]
                self.name, self.key = (kinds[0][0], kinds[0][2]) if kinds else ("", ())
                return
        elif per.window_at(*self.at) == self.hwnd and (self.hwnd == snap.hwnd or any(e.hwnd == self.hwnd for e in snap.elements)):
            x, y = self.at
            under = [e for e in snap.elements if e.name and e.rect[0] <= x < e.rect[2] and e.rect[1] <= y < e.rect[3]]
            e = _whole(sorted(under, key=lambda e: (e.rect[2] - e.rect[0]) * (e.rect[3] - e.rect[1])))
        else:
            e = None
        if e is not None:
            self.name, self.kind, self.key = e.name, e.kind, e.key

    def find(self, snap: P.Snapshot) -> P.Element | None:
        """The same thing in a later look at the window."""
        if not self.name or snap.hwnd != self.hwnd and not any(e.hwnd == self.hwnd for e in snap.elements):
            return None
        same = [e for e in snap.elements if e.name == self.name and self.kind in ("", e.kind)]
        exact = [e for e in same if e.key == self.key and self.key]
        return exact[0] if exact else same[0] if len(same) == 1 else None


def _whole(under: list[P.Element]) -> P.Element | None:
    """The smallest, but the line of a list and not the box in it in which its name stands."""
    if under and under[0].kind in ("edit", "text"):
        return next((e for e in under if e.kind in _WHOLE), under[0])
    return under[0] if under else None


def note(places: list[tuple[str, tuple[int, int]]], per, waits: bool, lay: tuple[int, int] | None = None, stirred: bool | None = True) -> list[Pointed]:
    """At the end of the sentence, on any thread. `waits`: it may take a while until somebody looks; then the program is asked now.
    `lay`: where the mouse was when the last order was done; `stirred`: has it been used for this one?"""
    out = []
    for nth, (word, at) in enumerate(places):
        top = per.window_at(*at)
        if not top or per.own(top):
            continue
        gone = abs(at[0] - lay[0]) + abs(at[1] - lay[1]) if lay is not None else _NUDGE + 1
        p = Pointed(word, at, top, system.pointed(top, P.window_title(top))[:60], P.process_name(P.window_pid(top)),
                    anew=False if gone <= _FAR else stirred if gone > _NUDGE or not stirred else None, nth=nth)
        ask = getattr(per, "things_at", None)
        if ask is not None and (waits or top != per.front()):
            p.asked = out[-1].asked if out and out[-1].at == at else ask(*at)
        out.append(p)
    return out


def kept(points: list[Pointed], raw: str, final: str) -> list[Pointed]:
    """Those that are left when a sentence was put right: "把这个，不对，把这个删掉" is "把这个删掉", and means the second. What the two
    have in common at the end is the same words, and then what they have in common at the start."""
    a, b = raw.rstrip(" ，,。.!！?？").casefold(), final.rstrip(" ，,。.!！?？").casefold()
    was, now = [m.start() for m in THIS.finditer(a)], [m.start() for m in THIS.finditer(b)]
    if not points or not was or a == b:
        return points
    tail = len(os.path.commonprefix([a[::-1], b[::-1]]))
    head = len(os.path.commonprefix([a, b]))
    to = {}
    for i, at in enumerate(now):
        old = at - len(b) + len(a) if at >= len(b) - tail else at if at < head else None
        if old in was and was.index(old) not in to:
            to[was.index(old)] = i
        elif len(was) == len(now):
            to.setdefault(i, i)
    return sorted((replace(p, nth=to[p.nth]) for p in points if p.nth in to), key=lambda p: p.nth)


def selected(snap: P.Snapshot) -> list[P.Element]:
    return [e for e in snap.elements if not e.zone and e.kind in ("item", "row") and "[selected]" in e.state]


def bare(name: str) -> str:
    """A file with or without its extension is the same one here."""
    return re.sub(r"\.\w{1,5}$", "", name.strip()).casefold()


def rival(p: Pointed, e: P.Element, snap: P.Snapshot, ours=()) -> P.Element | None:
    """What else "this" could be: another thing that is selected. When we left it so, after the last order, there is nothing to ask:
    the mouse says it if it was brought there since (then None), and else it is what has just been made (`lies`)."""
    others = [x for x in selected(snap) if x.id != e.id] if e.kind in ("item", "row") and "[selected]" not in e.state else []
    if others and p.anew and all(bare(x.name) in ours for x in others):
        return None
    return others[0] if others else None


def lies(p: Pointed, other: P.Element | None, ours=()) -> bool:
    """The mouse just happens to lie there, and "this" is what the last order left selected."""
    return other is not None and p.anew is False and bare(other.name) in ours


def _means_the_mouse(said: str) -> bool:
    said = _CARET.sub(" ", said)
    return any(not _NOT_THAT.search(said[:m.start()]) and not _BUT_NEAR.search(said[m.end():]) for m in _THE_MOUSE.finditer(said))


def told(points: list[Pointed], snap: P.Snapshot, per, ours=(), said: str = "") -> str:
    """For the model: what "this" may be. `ours`: the names of what we have just made or used. `said`: the whole request."""
    lines, had = [], set()
    for p in points:
        p.settle(snap, per)
    several = len({(p.hwnd, p.name, p.key) for p in points if p.name or p.title}) > 1       # then none of them is "the" one
    words = [p.word.casefold() for p in points]
    seen: list[str] = []
    for p in points:
        word = p.word.casefold()
        seen.append(word)
        which = _NTH[min(seen.count(word), 6) - 1] if several and words.count(word) > 1 else ""
        thing = (p.hwnd, p.name, p.key)
        if thing in had or not (p.name or p.title):
            continue
        e = p.find(snap)
        here = p.hwnd == snap.hwnd or any(x.hwnd == p.hwnd for x in snap.elements)
        if here and not p.name:
            continue
        first = not had
        had.add(thing)
        if e is not None and several:
            lines.append(f'At {which}"{p.word}" the pointer was on {e.kind} "{e.name[:60]}" #{e.id}.')
        elif e is not None and first and _means_the_mouse(said):
            lines.append(f'The user means what the mouse pointer is on: {e.kind} "{e.name[:60]}" #{e.id}.')
        elif e is not None and first:
            other = rival(p, e, snap, ours)
            if lies(p, other, ours):
                lines.append(f'"{p.word}" is most likely what is selected ("{other.name[:60]}"): that is what was just done. The mouse was not brought anywhere for these words.')
                continue
            left = next((x for x in selected(snap) if x.id != e.id), None) if other is None else None
            itself = re.search("标|mouse|cursor|pointer", word)     # ("鼠标放错了": what they say of the mouse itself need not be about what it is on)
            lines.append(f'The mouse pointer of the user is on {e.kind} "{e.name[:60]}" #{e.id}: that ' + (
                f'may be what "{p.word}" means, or else what is selected ("{other.name[:60]}"' + (f" and {n} more" if (n := len(selected(snap)) - 1) else "") + "). If their words do not tell which, "
                "`ask` before you delete or change one." if other else
                f'is what "{p.word}" means. ("{left.name[:60]}" is only still selected from what was done before.)' if left and e.kind in ("item", "row") and p.anew and not itself else
                f'may be what "{p.word}" means, unless something is selected.' if p.anew else
                f'may be what "{p.word}" means, though it was not brought there for these words. When they say what it is and more than one thing here fits that, `ask` which. When they say no more than "{p.word}", go by the mouse.'))
        elif p.name and p.anew is False and not here:
            lines.append(f'Before they said "{p.word}" the mouse had been lying for a while on "{p.name[:60]}" in another window: "{p.title}" ({p.program}). It was not brought there for these words: '
                         "go by it only if nothing else can be meant.")
        elif p.name:
            lines.append(f'At {which}"{p.word}" the mouse pointer of the user was on {p.kind or "something called"} "{p.name[:60]}"' + (
                ", which is not listed any more. Do not take another one for it." if here else f' in another window: "{p.title}" ({p.program}).'))
        else:
            lines.append(f'The mouse pointer of the user is over another window: "{p.title}" ({p.program}).')
    if several and len(lines) > 1 and re.search(r"不对|不是|错了|\b(?:no|sorry|wait)\b", said, re.I):
        lines.append("(One that they took back while they spoke does not count.)")
    return "\n".join(lines)


_NTH = ("the first ", "the second ", "the third ", "the fourth ", "the fifth ", "a later ")
