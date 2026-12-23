"""The planner thinks about the rest of a request while the app still does its first part.

"Open Word with a new document, write ..., save it as ...": the app starts Word by itself, which takes four seconds, and only
then used to ask the model, which takes two more. What a new, empty document looks like is no secret, so both begin at once.
The lines wait here until the document is really there. When it is not, or something else was said meanwhile, they are thrown
away unread and the model is asked again, with what is on the screen.

This is only for what is known to come up empty. Most programs bring back what was open in them the last time, begin with a list
of files or want somebody to sign in, and what is planned for them without a look goes into yesterday's note.
"""
from __future__ import annotations

import re
import threading
from functools import lru_cache
from typing import Callable, Iterator

from .targets import Snapshot

_NEW_TAB = re.compile(r"(?:新标签页|新建标签页|New [Tt]ab|about:blank)(?: |$)")
_tab = lambda snap: bool(_NEW_TAB.match(snap.title))  # noqa: E731
_any = lambda snap: True  # noqa: E731
_CONSOLE = ("windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe")
# program -> (what it shows when it has just been started, the programs it runs as, and whether that is what is there)
STARTS: dict[str, tuple[str, tuple[str, ...], Callable[[Snapshot], bool]]] = {
    "notepad": ("a new, empty text file, with the caret in it", ("notepad.exe",),
                lambda snap: snap.writing is not None and not any(s.strip() for s in snap.writing)),
    "calculator": ("the calculator, which shows 0 and takes what is typed", ("calculatorapp.exe", "applicationframehost.exe"), _any),
    "terminal": ("a command line that waits for input", _CONSOLE, _any),
    "command prompt": ("a command line that waits for input", _CONSOLE, _any),
    "chrome": ("the browser, with a new, empty tab", ("chrome.exe",), _tab),
    "edge": ("the browser, with a new, empty tab", ("msedge.exe",), _tab),
    "firefox": ("the browser, with a new, empty tab", ("firefox.exe",), _tab),
}
EMPTY = {"excel": "a new, empty workbook, with A1 selected", "word": "a new, empty document, with the caret in it",
         "powerpoint": "a new presentation, with an empty title slide and nothing selected"}


class Ahead:
    """One reply that is being written before it can be used. `live` is the planner's; `text` is the request as it was then;
    `fits`: is this what it was written for; `stopped` says that the task is over; `sent()` is called once it is on its way."""

    def __init__(self, live: Callable, message: dict, text: str, fits: Callable[[Snapshot], bool], stopped: Callable[[], bool],
                 sent: Callable[[], None] = lambda: None) -> None:
        self.message, self.text, self.fits, self._then = message, text, fits, sent
        self.dropped, self._unwanted = False, stopped
        self._first: list[str] = []
        self._error: Exception | None = None
        self._gen = live([message], cancelled=lambda: self.dropped or self._unwanted(), primed=True)
        self._sent = threading.Thread(target=self._send, daemon=True, name="ahead")       # connecting may take a moment
        self._sent.start()

    def _send(self) -> None:
        if self.dropped:
            return
        try:
            line = next(self._gen, None)           # None: it has been sent, and what comes back is kept by the link
            if line is not None:
                self._first.append(line)
            self._then()
        except Exception as e:  # noqa: BLE001 - told to whoever wants the lines
            self._error = e

    def lines(self, unwanted: Callable[[], bool]) -> Iterator[str]:
        """The reply from its beginning. From here on `unwanted` ends it."""
        self._unwanted = unwanted
        self._sent.join()
        try:
            if self._error is not None:
                raise self._error
            yield from self._first
            yield from self._gen
        finally:
            self._gen.close()

    def drop(self) -> None:
        """Nobody will read it. Telling the other side can take a second, so that is not waited for."""
        self.dropped = True
        threading.Thread(target=self._close, daemon=True, name="ahead-drop").start()

    def _close(self) -> None:
        self._sent.join()
        try:
            self._gen.close()
        except Exception:  # noqa: BLE001 - it is over either way
            pass


@lru_cache(1)
def office_language() -> str:
    """The language of Office's own menus ("en-us"), which need not be that of Windows. "" when it does not say."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Office\16.0\Common\LanguageResources") as key:
            for name in ("UILanguageTag", "HelpLanguageTag"):
                try:
                    return str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return ""
