"""Which program, window or address a name stands for. What is installed and how it is started is in `actions`, one for each system.
"""
from __future__ import annotations

import ctypes
import os
import re

from . import system
from .seeing import WindowInfo
from .targets import LOOSE, fold, grade

_WEB = re.compile(r"^(?:https?://|www\.)\S+$|^(?:localhost|(?:\d{1,3}\.){3}\d{1,3})(?::\d{1,5})?(?:/\S*)?$", re.I)
_HOST = re.compile(r"^(?:[\w-]+\.)+([a-z]{2,24})(?::\d{1,5})?(?:[/?#]\S*)?$", re.I)
# What a bare name.ending must end in to be an address. Everything else is a file (report.docx) or a number (v1.2).
_TLDS = set("""com net org edu gov mil int info biz app dev xyz online site store shop tech cloud blog wiki page top club vip pro mobi
    live news group design art space fun today world email link games game media studio academy agency center chat city company digital
    education events finance health life plus press run social software solutions support systems team tools video zone work""".split())
_FILES = set("py md sh rs pl ps so js ts cs rb gz xz db hs ml mm vb".split())       # two letters, but no country anyone means
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "360se", "360chrome", "qqbrowser", *system.BROWSERS}
_AFFIX = {"ms", "microsoft", "app", "win", "desktop", "client", "x64", "x86", "64", "32"}
_VARIANT = {"insiders", "beta", "dev", "canary", "preview", "nightly", "helper", "webview"}


def _web(target: str) -> bool:
    t = target.strip()
    if _WEB.match(t):
        return True
    m = _HOST.match(t)
    if not m:
        return False
    end = m.group(1).lower()
    return end in _TLDS or (len(end) == 2 and (end not in _FILES or "/" in t))


def _runs(hint: str, process: str) -> bool:
    """Is this the program that was named? Whole names only: notepad is not notepad++, and what draws the web
    pages inside other programs (msedgewebview2) is not Edge."""
    stem = process.lower().removesuffix(".exe")
    if stem == hint:
        return True
    bare = "".join(re.sub(r"(?:64|32)$", "", w) for w in re.split(r"[\s._-]+", stem) if w not in _AFFIX)
    return bare == hint


def _opens(ending: str) -> str:
    """The program that Windows opens a file of this kind with, or "" when it does not tell."""
    size = ctypes.c_ulong(1024)
    name = ctypes.create_unicode_buffer(size.value)
    try:
        return "" if ctypes.windll.shlwapi.AssocQueryStringW(0, 2, ending, None, name, ctypes.byref(size)) else name.value
    except (AttributeError, OSError):
        return ""


def runs(ending: str) -> bool:
    """Is a script of this kind carried out when it is opened? Most who write them have them open in an editor, and Windows does so with a .ps1."""
    program = "" if ending.lower() in (".bat", ".cmd") else _opens(ending)
    return not program or re.split(r"[\\/]", program)[-1].lower().removesuffix(".exe") in ("wscript", "cscript", "powershell", "pwsh", "cmd", "mshta")


class Names:
    """The part of a Launcher that only thinks. `ALIASES`: what people call it -> what we call it; `HINTS`: that -> the program it
    runs as; `DIRECT`: that -> how it is started without looking it up."""
    installed = staticmethod(lambda: [])           # programs.installed, once the real ones are loaded: a test never gets to see what is on this PC
    uninstall = None

    ALIASES: dict[str, str] = {}
    HINTS: dict[str, str] = {}
    DIRECT: dict[str, str] = {}
    apps: list[dict]

    @classmethod
    def canonical(cls, name: str) -> str:
        n = name.strip().strip("\"'“”").lower()
        return cls.ALIASES.get(n) or cls.ALIASES.get(n.removesuffix(".exe")) or n.removesuffix(".exe")

    @classmethod
    def site(cls, name: str) -> str:
        """The address behind a site's everyday name ("B站" -> bilibili.com), or ""."""
        got = cls.ALIASES.get(name.strip().strip("\"'“”").lower(), "")
        return got if _web(got) else ""

    def is_url(self, target: str) -> bool:
        """Is this a web address? What exists as a file or folder is that, whatever it looks like."""
        return _web(target) and not os.path.exists(target.strip())

    def runs_as(self, name: str) -> str:
        """The process an installed program runs as, where its name does not tell."""
        return ""

    def _by_title(self, name: str, windows: list[WindowInfo], strict: bool) -> tuple[bool, WindowInfo | None]:
        """For a name that is a title, document and program: "一月 - Excel". Does that settle it, and which window is it? Only the program was read out of it,
        and with 二月 in front that was the window: the rows went into the wrong table, and it was saved under the new name."""
        full = fold(name.strip().strip("\"'“”"))
        parts = [x.strip() for x in re.split(r"\s[-–—|]\s", full) if x.strip()]
        if len(parts) < 2:
            return False, None
        for w in windows:
            if fold(w.title) == full:
                return True, w
        app = self.canonical(parts[-1])
        hint, same = self.HINTS.get(app, app.replace(" ", "")), []
        for w in windows:
            shown = [x.strip() for x in re.split(r"\s[-–—|]\s", fold(w.title)) if x.strip()]
            if shown and (shown[-1] == parts[-1] or _runs(hint, w.process)) and w.process.lower().removesuffix(".exe") not in BROWSERS:       # (the title of a page changes all the time)
                same.append(w)
                if {parts[0], os.path.splitext(parts[0])[0]} & {shown[0].lstrip("*● "), os.path.splitext(shown[0].lstrip("*● "))[0]}:
                    return True, w
        return len(same) > 1 or bool(same) and strict, None

    def find_window(self, name: str, windows: list[WindowInfo], strict: bool = False) -> WindowInfo | None:
        """An open window by the name of its program or, for something that is no program, by its document.
        A title that merely mentions the name does not count: a web page about calculators is no calculator.
        `strict`, for closing one: "报告" is not "报告二稿" then, and when two documents are called that, neither is taken."""
        known, w = self._by_title(name, windows, strict)
        if known:
            return w
        n = self.canonical(name)
        hint = self.HINTS.get(n, n.replace(" ", ""))
        for w in windows:
            if _runs(hint, w.process):
                return w
        process = self.runs_as(name).lower()
        for w in windows if process else ():
            if w.process.lower() == process:
                return w
        said = {w for w in n.split() if len(w) > 2}
        for w in windows:                          # "premiere" for "Adobe Premiere Pro.exe"
            words = set(w.process.lower().removesuffix(".exe").split())
            if said and said <= words and not words & _VARIANT:
                return w
        # the same app under any of its spoken names (计算器 / calculator / calc)
        names = {n, name.strip().strip("\"'“”").lower()} | {k for k, v in self.ALIASES.items() if v == n}
        names = {fold(x) for x in names if len(x) >= 2}
        program = n in self.HINTS or n in self.DIRECT or self.find_app(name) is not None
        best: tuple[int, WindowInfo] | None = None
        equals = 0
        for w in windows:
            parts = [x for x in re.split(r"\s[-–—|]\s", w.title) if x.strip()]
            if not parts:
                continue
            proc = w.process.lower().removesuffix(".exe")
            score = None
            if fold(w.title) in names or fold(parts[-1]) in names:
                score = 0                          # "计算器", "报告.docx - Word"
            elif proc == "explorer" and fold(parts[0]) in names:
                score = 0                          # a folder: "下载 - 文件资源管理器"
            elif not program:
                enough = LOOSE if proc in BROWSERS else 2 if strict else 9
                got = [g for x in names if (g := grade(x, parts[0])) is not None and g <= enough]
                score = 1 + min(got) if got else None
            if score is not None and (best is None or score < best[0]):
                best, equals = (score, w), 0
            equals += best is not None and score == best[0]
        return best[1] if best and not (strict and equals > 1) else None

    def find_app(self, name: str) -> dict | None:
        """An installed program by its name or by whole words of it ("code" for Visual Studio Code), the
        shortest one when several fit. Never what the name is only a part of, nor its uninstaller."""
        n = self.canonical(name)
        best: tuple[tuple[bool, int], dict] | None = None
        for a in self.apps:
            g = grade(n, a["name"], cover=0.0 if n.isascii() else 0.5) if len(n) > 1 else None
            if g is None:
                continue
            if g <= 1:
                return a
            key = (g > LOOSE, len(a["name"]))
            if best is None or key < best[0]:
                best = (key, a)
        return best[1] if best else None
