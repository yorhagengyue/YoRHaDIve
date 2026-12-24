"""What may leave this machine.

The model is shown the window that is being worked in and nothing else: no picture of the whole screen, no titles of other
windows, nothing of notifications, widgets or the right half of the menu bar. Of the Finder it gets the files in the folder that is
open, as on Windows, also on the desktop: that is where they are working. It does not get the sidebar, the folders around that one
(columns, tabs, path bar), what a search found on this Mac or the recent files. Where it cannot be found out, the answer is no.

A window that came to the front by itself is not the one that is worked in (see `stranger`), and in what is reported other windows
go by the name of their program (see `named`).

Whoever wants to see that this holds can keep it to one folder:
SPACEDIVE_ONLY=FOLDER     of the Finder only what is in there, and of other programs only those that are allowed, with nothing from elsewhere
SPACEDIVE_ALLOWED=FILE    which programs those are: {"pids": [...], "tools": [bundles], "since": time}
SPACEDIVE_FORBID=REGEX    words that must not go out, whatever they stand in
SPACEDIVE_OUTBOX=FOLDER   everything that goes to the model is written there first, text and pictures
SPACEDIVE_HOLD=1          and then it is not sent
"""
from __future__ import annotations

import itertools
import ctypes
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import objc
import Quartz
from Foundation import NSAppleEventDescriptor, NSFileManager

from . import perception as P
from . import system

RECENT = re.compile(r"最近|历史|书签|个人资料|个人档案|标签页$|标签页组|^窗口$|^服务$|recent|history|bookmark|profile|^tabs?$|^window$|^services$", re.I)
# entries of the sidebar and of the menu 前往, by their whole name. A file may well be called "iCloud 说明"
PLACES = re.compile(r"最近使用|iCloud(?:云盘| ?Drive)?|隔空投送|AirDrop|(?:这台|此|本) ?Mac|本机|This Mac|Recents|废纸篓|Trash|Bin", re.I)
# Such a name in the listing. Among the files somebody may have a folder called "bin" or "Trash": there only names that nobody gives to one
_PLACE_LINE = re.compile(r'^(?:(?:new|changed): )?(?:(?!(?:menu|item|row) )[a-z]+ "(?:' + PLACES.pattern + r')"|(?:item|row) "(?:最近使用|iCloud(?:云盘| Drive)|隔空投送)").*$', re.I | re.M)
_REPORT = re.compile(r'(Command \d+ failed: (?:[^"\n]|"(?:\\.|[^"\\\n])*")*?: )(.*)')          # the command as it was written, and why it failed
_SHARE = re.compile(r"^共享|^share", re.I)                                      # lists the programs of this Mac through which something can be sent
_APPS = re.compile(r"^(Open apps: )(.*)$", re.M)
_SEARCHES = re.compile(r'(?:正在搜索|Searching)\s*[“"「]', re.I)             # so a Finder window is called while it searches
# what they point at (pointing.told): the names in it come from the listing, but for the lines about another window
_POINTS = re.compile(r'(?!.* in another window: ")(?:The mouse pointer of the user is on |"[^"]*" is most likely what is selected \(|At (?:the \w+ |a later )?"[^"]*" the (?:mouse )?pointer (?:of the user )?was on )')
_LISTED = re.compile(r'^(?:(?:new|changed): )?[a-z]+ (?:".*" )?#\d+(?= [=\[(]|$)')         # a line of the listing: what stands in the window itself
_WHERE = re.compile(r"^(?:存储)?位置|^where|^location|^$", re.I)          # the button in a panel that says which folder it stands at
_LISTS = ("AXOutline", "AXTable", "AXList", "AXGrid", "AXBrowser", "AXScrollArea")
_SIDE = ("边栏", "sidebar", "Sidebar")
NOTE = ("(What is in this window is not shown to you: a search or the recent files, or it cannot be told which folder it is. The names in it are the user's. "
        'If the task needs them, go to the folder itself: open "/path".)')
OUTSIDE = "(This window is not one of those that are allowed, so what is in it is not shown to you.)"
TOOLS = ("com.apple.TextEdit", "com.apple.Preview", "com.apple.calculator", "com.apple.Terminal")         # hold nothing of the owner's when they are started for it
_DOCUMENTS = ("com.apple.TextEdit", "com.apple.Preview", "com.apple.iWork.Pages", "com.apple.iWork.Numbers", "com.apple.iWork.Keynote", "com.microsoft.Word", "com.microsoft.Excel",
              "com.microsoft.Powerpoint")
_UNTITLED = re.compile(r"未命名|无标题|未标题|untitled|(?:文稿|文档|工作簿|演示文稿|document|book|presentation) ?\d+$", re.I)
ASKS = "(The Finder asks something here. What it says is not shown to you, only its buttons and boxes.)"
STRANGER = ("(This window came to the front by itself, or the user went there. It is none of the task's, so what is in it is not shown to you. "
            "`switch` back to the window you were working in; if the task is about this one, `switch` to it by the name of its program.)")
_count = itertools.count(1)
_in_sight: dict[str, None] = {}                  # names that stood in a listing for the model, the last ones
_shown: dict[int, str] = {}                      # windows the model has been shown, the last ones, and what they were called then
_folders: dict[int, tuple[str, str]] = {}        # the folder of a Finder window when it was last told, and its title then
_replaced: dict[str, str] = {}                   # titles that gave way to the name of their program, also when they are closed by now


class Held(RuntimeError):
    """Something was about to go out that must not."""


def trusted() -> bool:
    """May we ask other programs anything? Without that every answer is "there is no such thing", which is no answer."""
    return bool(P.AX.AXIsProcessTrusted())


# ---------------------------------------------------------------------------- the Finder
def _is_finder(hwnd: int) -> bool:
    return P.bundle_of(P.window_pid(hwnd)) == P.FINDER


def folder_of(hwnd: int) -> str:
    """The folder a Finder window shows, or "" when it does not say or it is none: a search, the recent files."""
    el = P.element_of(hwnd) if hwnd > 0 else None
    if el is None:
        return os.path.realpath(os.path.expanduser("~/Desktop")) if hwnd < 0 and P.window_class(hwnd) == P.DESKTOP else ""
    try:
        path = next((p for name in ("AXDocument", "AXURL") if (p := _path(P.get(el, name)))), "")
        if not path and P.window_class(hwnd) == P.FOLDER and not _SEARCHES.match(P.window_title(hwnd)):         # (on macOS 26 it has neither)
            path = _by_what_lies_in_it(el, P.window_title(hwnd)) or _asked(hwnd)
    except P.Silent:                               # with a menu or an alert open it answers nobody. It cannot go to another folder without a new title
        was, path = _folders.get(hwnd, ("", ""))
        return path if was and was == _drawn_title(hwnd) else ""
    if re.search(r"\.(?:canned|saved)search(?:/|$)", path, re.I):
        path = ""
    _folders[hwnd] = _drawn_title(hwnd), path
    if len(_folders) > 60:
        del _folders[next(iter(_folders))]
    return path


def _by_what_lies_in_it(el, title: str) -> str:
    """The folder by the files in the window: the one they are all in, if the window is called after it (4 to 7 ms). What a search has found
    lies here and there, and so do the recent files."""
    folders, todo, columns = set(), [el], False
    for _ in range(400):
        if not todo or len(folders) > 40:
            break
        a = P.many(todo.pop(0), ("AXRole", "AXTitle", "AXDescription", "AXURL", "AXChildren")) or {}
        if a.get("AXRole") in ("AXToolbar", "AXMenu") or a.get("AXDescription") in _SIDE or a.get("AXTitle") in _SIDE:
            continue
        columns |= a.get("AXRole") == "AXBrowser"
        url = a.get("AXURL")
        if url is not None and (file := url.filePathURL() if hasattr(url, "filePathURL") else None) is not None:
            folders.add(os.path.dirname(os.path.realpath(str(file.path()))))
        else:
            todo += a.get("AXChildren") or ()
    named = [f for f in folders if title in (f, os.path.basename(f), str(NSFileManager.defaultManager().displayNameAtPath_(f)))]
    return named[0] if len(named) == 1 and (columns or all(_inside(f, named[0]) for f in folders)) else ""


_four = lambda code: int.from_bytes(code.encode(), "big")  # noqa: E731


def _one(want: str, form: str, which, of):
    """A thing of the Finder, the way AppleScript names it."""
    make = NSAppleEventDescriptor
    d = make.recordDescriptor()
    for key, value in (("want", make.descriptorWithTypeCode_(_four(want))), ("form", make.descriptorWithEnumCode_(_four(form))), ("seld", which), ("from", of)):
        d.setDescriptor_forKeyword_(value, _four(key))
    return d.coerceToDescriptorType_(_four("obj "))


_its = lambda name, of: _one("prop", "prop", NSAppleEventDescriptor.descriptorWithTypeCode_(_four(name)), of)  # noqa: E731
_window = lambda hwnd: _one("brow", "ID  ", NSAppleEventDescriptor.descriptorWithInt32_(hwnd), NSAppleEventDescriptor.nullDescriptor())  # noqa: E731


def _every(of):
    everything = NSAppleEventDescriptor.descriptorWithDescriptorType_data_(_four("abso"), _four("all ").to_bytes(4, sys.byteorder))
    return _one("cobj", "indx", everything, of)


_busy = [0.0]                                    # until when the Finder is left alone: it has just not answered in time


def _get(what, secs: float, as_text: bool = False) -> list[str] | None:
    """The Finder's own answer. None as long as nobody has allowed us to ask: this never brings up the question. With a menu or an alert
    open it does not answer. What it has to look up on the disk it looks up itself: we open nothing, and nobody is asked about their Downloads."""
    make = NSAppleEventDescriptor
    try:
        if secs < 0.05 or not _may_ask():          # (what is shorter than a tick of its clock is no limit at all)
            return None
        with objc.autorelease_pool():
            finder = make.descriptorWithBundleIdentifier_("com.apple.finder")
            event = make.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(_four("core"), _four("getd"), finder, -1, 0)
            event.setParamDescriptor_forKeyword_(what, _four("----"))
            if as_text:
                event.setParamDescriptor_forKeyword_(make.descriptorWithTypeCode_(_four("utxt")), _four("rtyp"))
            began = time.monotonic()
            reply, _ = event.sendEventWithOptions_timeout_error_(0x3 | 0x10, secs, None)         # wait for the answer, and never show anything
            said = reply.paramDescriptorForKeyword_(_four("----")) if reply is not None else None
            if said is None:
                if time.monotonic() - began > 0.9 * secs:
                    _busy[0] = time.monotonic() + 2.0            # one question asks several times, and is not to wait each time
                return None
            if said.descriptorType() != _four("list"):
                return [str(said.stringValue() or "")]
            return [str(said.descriptorAtIndex_(i).stringValue() or "") for i in range(1, said.numberOfItems() + 1)]
    except Exception:
        return None


def _asked(hwnd: int) -> str:
    """The folder of one window (30 ms), also where nothing lies in it."""
    return _path((_get(_its("pURL", _its("fvtg", _window(hwnd))), 1.0) or [""])[0])


def chosen(hwnd: int, secs: float = 0.5) -> list[str] | None:
    """What is selected in this window, in view or not (300 files: 0.12 s). It tells of the window in front only, so where they lie has to be this one's folder."""
    end = time.monotonic() + secs
    if time.monotonic() < _busy[0]:
        return None
    at = (_get(_its("fvtg", _window(hwnd)), secs, True) or [""])[0]
    all_ = _get(_its("sele", NSAppleEventDescriptor.nullDescriptor()), end - time.monotonic(), True) if at else None
    if all_ is None or any(not f.startswith(at) for f in all_):
        return None
    return [f[len(at):].rstrip(":").rsplit(":", 1)[-1] for f in all_]


def lying(hwnd: int, secs: float = 0.5) -> list[str] | None:
    """All that lies in the folder of this window, the way the Finder shows it (300 files: 0.26 s), a program with its ending."""
    end, all_ = time.monotonic() + secs, _every(_its("fvtg", _window(hwnd)))
    names = _get(_its("pnam", all_), secs) if time.monotonic() >= _busy[0] else None
    shown = _get(_its("dnam", all_), end - time.monotonic()) if names else None
    if names is None or shown is None or len(shown) != len(names):
        return names
    return [s + ".app" if n.endswith(".app") and not s.endswith(".app") else s for n, s in zip(names, shown)]


class _Address(ctypes.Structure):
    _pack_ = 2
    _fields_ = [("kind", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _may_ask(bring_up: bool = False) -> bool:
    """Has it been allowed already (Automation in the settings)? With `bring_up` the system asks the person, and this waits for the answer."""
    ae, to, name = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"), _Address(), b"com.apple.finder"
    if ae.AECreateDesc(_four("bund"), name, ctypes.c_long(len(name)), ctypes.byref(to)):
        return False
    try:
        return ae.AEDeterminePermissionToAutomateTarget(ctypes.byref(to), _four("****"), _four("****"), bring_up) == 0
    finally:
        ae.AEDisposeDesc(ctypes.byref(to))


def _path(said) -> str:
    """The file or folder an address names, "" when it is of another kind."""
    url = urlsplit(str(said or ""))
    return os.path.realpath(unquote(url.path)) if url.scheme in ("", "file") and url.path.startswith("/") and "/.file/id=" not in url.path else ""


def _drawn_title(hwnd: int) -> str:
    """What the window server calls it: that is known also while its program is busy."""
    return str((P._described(hwnd) or {}).get("kCGWindowName") or "")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def may_show(path: str) -> bool:
    if not path:
        return False
    if only := os.environ.get("SPACEDIVE_ONLY"):
        return _inside(path, os.path.realpath(os.path.expanduser(only)))
    return True


def withheld(hwnd: int) -> bool:
    """Is what is in this window the user's own business?"""
    cls = P.window_class(hwnd)
    if cls in (P.DESKTOP, P.FOLDER):
        return not may_show(folder_of(hwnd))
    if hwnd > 0 and not P.bundle_of(P.window_pid(hwnd)):
        return True                                # whose it is cannot be told: it may be the Finder's
    if _is_finder(hwnd):
        return cls not in (P.DIALOG, P.MENU)       # it did not answer, or is something that nobody has looked at yet
    return bool(os.environ.get("SPACEDIVE_ONLY")) and not _allowed(hwnd)


def _allowed(hwnd: int) -> bool:
    """Kept to one folder: a window of a program that is allowed, and with no file from elsewhere in it. TextEdit opens what was open last."""
    pid, allowed = P.window_pid(hwnd), {}
    bundle = P.bundle_of(pid)
    try:
        if file := os.environ.get("SPACEDIVE_ALLOWED"):
            allowed = json.loads(Path(file).read_text("utf-8"))
        if pid not in allowed.get("pids", ()):
            if bundle not in allowed.get("tools", TOOLS) or P.launched(pid) < allowed.get("since", 0):
                return False
        if hwnd < 0:
            return True                            # a program without a window
        el = P.element_of(P.window_owner(hwnd) or hwnd)
        said = P.get(el, "AXDocument") if el is not None else None
    except (OSError, ValueError, P.Silent):
        return False
    if path := _path(said):
        return may_show(path)
    return bundle not in _DOCUMENTS or bool(said) or P.window_class(hwnd) == P.DIALOG or is_panel(hwnd) or bool(_UNTITLED.search(P.window_title(hwnd)))


def asks(hwnd: int) -> bool:
    """A box of the Finder's own: "delete 离婚协议.docx?", or 前往文件夹 with all the paths that were gone to."""
    return P.window_class(hwnd) == P.DIALOG and _is_finder(hwnd)


def is_panel(hwnd: int) -> bool:
    """The system's own panel for opening and saving, or the box for a path that hangs on it. Its lists show whatever folder was used
    last. A program that does not answer may just be showing one."""
    return _on_a_panel(P.element_of(hwnd) if hwnd > 0 else None)


def surely_a_panel(hwnd: int) -> bool:
    """The same, where silence is no yes."""
    return _on_a_panel(P.element_of(hwnd) if hwnd > 0 else None, False)


def _on_a_panel(el, silent: bool = True) -> bool:
    try:
        for _ in range(12):
            if el is None or (role := P.get(el, "AXRole")) == "AXApplication":
                return False
            if role in ("AXSheet", "AXWindow") and re.search(r"(?:open|save)-?panel", str(P.get(el, "AXIdentifier") or ""), re.I):
                return True
            el = P.get(el, "AXParent")
    except P.Silent:
        return silent
    return False


def _sought(hwnd: int) -> str:
    """Is a Finder window searching? "yes", "no", or "" when that cannot be told. Its results stand where the files do."""
    if _SEARCHES.match(P.window_title(hwnd)):
        return "yes"
    try:
        el = P.element_of(hwnd)
        todo = [c for c in (P.get(el, "AXChildren") or () if el is not None else ()) if P.get(c, "AXRole") == "AXToolbar"]
        if not todo:
            return ""
        for _ in range(60):
            if not todo:
                return "no"
            one = todo.pop(0)
            if P.get(one, "AXSubrole") == "AXSearchField":
                return "yes" if str(P.get(one, "AXValue") or "").strip() else "no"
            todo += P.get(one, "AXChildren") or ()
    except P.Silent:
        pass
    return ""


def state(hwnd: int) -> tuple:
    """What decides about what may be told of a window. Asked before it is read and after: a panel may close meanwhile, a folder give way to
    another one. (its kind, does it still answer, a panel?, the folder, is it searching)"""
    cls = P.window_class(hwnd)
    el = P.element_of(hwnd) if hwnd > 0 else None
    try:
        there = el is None or P.get(el, "AXRole") is not None
    except P.Silent:
        there = True
    if cls == P.MENU:
        return cls, there, False, "", ""
    return cls, there, is_panel(hwnd), folder_of(hwnd) if cls == P.FOLDER else "", _sought(hwnd) if cls == P.FOLDER else ""


def _middle(r: tuple) -> tuple:
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def _covers(box: tuple, r: tuple) -> bool:
    x, y = _middle(r)
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _parts(hwnd: int, rows: list) -> tuple[tuple | None, list]:
    """Where in a Finder window the files are, and where its sidebar is. The sidebar goes by its name, or, where that is another one,
    by its place: an outline with a list to the right of it. A narrow one at the left edge with none beside it may be either."""
    size = lambda r: (r.rect[2] - r.rect[0]) * (r.rect[3] - r.rect[1])  # noqa: E731
    role = lambda r: r.a.get("AXRole")  # noqa: E731
    lists = [r for r in rows if role(r) in _LISTS and not P._empty(r.rect)]
    real = [r for r in lists if role(r) != "AXScrollArea"]
    side = [r.rect for r in lists if r.name in _SIDE or system.is_sidebar(r.path)]
    if not side:
        side = [o.rect for o in real if role(o) == "AXOutline" and any(o.rect[2] <= x.rect[0] + 4 for x in real)]
    columns = {r.column for r in rows if r.column}
    if not side and not columns:
        l, _, r_, _ = P.window_rect(hwnd)
        if unsure := [o.rect for o in real if role(o) == "AXOutline" and o.rect[0] <= l + 12 and o.rect[2] - o.rect[0] < 0.4 * (r_ - l)]:
            return None, unsure
    beside = lambda many: [r for r in many if not any(r.rect[0] <= s[0] + 2 and r.rect[2] >= s[0] + 2 for s in side)]  # noqa: E731
    files = beside(real) or beside(lists)
    if columns:                                    # each but the last shows a folder further up, with all that is beside it
        return (None if os.environ.get("SPACEDIVE_ONLY") else max(columns)), side
    return (max(files, key=size).rect if files else None), side


def _searching(rows: list) -> bool:
    return any(r.a.get("AXSubrole") == "AXSearchField" and str(r.a.get("AXValue") or "").strip() for r in rows)


def _results(hwnd: int, rows: list, partial: bool) -> bool:
    """Are these what a search has found, or may they be? Where the reading broke off it may have been before the search field."""
    sought = _sought(hwnd)
    return sought == "yes" or _searching(rows) or partial and sought != "no" and not any(r.a.get("AXSubrole") == "AXSearchField" for r in rows)


def _of_the_folder(hwnd: int, rows: list, partial: bool = False) -> list:
    """What belongs to the folder that is open: the files, and the buttons above them."""
    if _results(hwnd, rows, partial):
        return []
    files, side = _parts(hwnd, rows)
    if files is None:
        return [r for r in rows if not r.item and r.a.get("AXRole") == "AXButton" and r.a.get("AXSubrole") != "AXTabButton" and not r.column
                and not system.is_sidebar(r.path) and not any(_covers(s, r.rect) for s in side)]
    keep = []
    for r in rows:
        if system.is_sidebar(r.path) or any(_covers(s, r.rect) for s in side) or r.a.get("AXSubrole") == "AXTabButton":
            continue
        if r.column and r.column != files or r.rect[1] >= files[3] - 2 and not r.out:       # another column; the path bar
            continue
        keep.append(r)
    return keep


def _of_a_menu(hwnd: int, rows: list) -> list:
    el, front = P.element_of(hwnd), P.front_window()
    up = P.ask(el, "AXParent") if el is not None else None
    if up is None or withheld(front) and P.window_class(front) not in (P.FOLDER, P.DESKTOP):
        return []
    if lists_theirs(str(P.ask(up, "AXTitle") or "")) or P.ask(up, "AXRole") == "AXPopUpButton" and _WHERE.search(_label(up)) and (_on_a_panel(up) or is_panel(front)):
        return []
    return [r for r in rows if not PLACES.fullmatch(r.name)]


def _of_a_panel(rows: list) -> list:
    """The buttons and boxes of a panel for opening and saving, without its lists and what is shown beside them of the file that is selected."""
    lists = [r.rect for r in rows if r.a.get("AXRole") in _LISTS and r.a.get("AXRole") != "AXScrollArea" and not P._empty(r.rect)]
    beside = lambda r: any(b[1] <= _middle(r.rect)[1] < b[3] for b in lists)  # noqa: E731
    return [r for r in rows if not (
        r.item or system.is_sidebar(r.path) or r.column or r.a.get("AXSubrole") == "AXTabButton" or r.a.get("AXRole") not in ("AXButton", "AXTextField", "AXCheckBox") and beside(r)
        or r.a.get("AXRole") == "AXPopUpButton" and (_WHERE.search(r.name) or PLACES.fullmatch(str(r.a.get("AXValue") or ""))))]


def tellable(hwnd: int, rows: list, was: tuple | None = None, partial: bool = False) -> list | None:
    """Of the rows of a window those that may be told. `was`: its `state` before they were read, `partial`: not all of it was. None when it
    has closed or become another one since: then it is not known what the rows are of."""
    now = state(hwnd)
    if not now[1] or was is not None and was != now:
        return None
    cls = now[0]
    if cls == P.MENU:
        return _of_a_menu(hwnd, rows)
    if withheld(hwnd):
        return []
    if cls == P.DESKTOP:
        return rows
    if cls == P.FOLDER:
        return _of_the_folder(hwnd, rows, partial)
    if asks(hwnd):
        return [_emptied(r) for r in rows if not r.item and r.a.get("AXRole") in ("AXButton", "AXTextField", "AXComboBox", "AXCheckBox")]
    return _of_a_panel(rows) if now[2] else rows


def note(hwnd: int, rows: list, partial: bool = False) -> str:
    """What the model is told in place of what was left out, or ""."""
    cls = P.window_class(hwnd)
    if asks(hwnd):
        return ASKS
    if withheld(hwnd):
        return NOTE if cls in (P.FOLDER, P.DESKTOP) or _is_finder(hwnd) else OUTSIDE
    return NOTE if cls == P.FOLDER and (_results(hwnd, rows, partial) or _parts(hwnd, rows)[0] is None) else ""


_SECRET = re.compile(r"密码|口令|密钥|验证码|卡号|安全码|身份证|\b(?:password|passcode|passphrase|pin|otp|cvv|cvc|token|secret|api.?key|card number|ssn)\b", re.I)


def box_may_go(hwnd: int, r) -> bool:
    """May all that stands in this box go to the model (perception._in_the_box), and be written over there (choose)? It goes with its window, whose other
    contents are told as well: what they have just written to somebody is what they want put more kindly. Not a secret, not a command line, and not the
    browser's own box, where an address or a search stands."""
    pid = P.window_pid(hwnd)
    if r.a.get("AXSubrole") == "AXSecureTextField" or withheld(hwnd) or asks(hwnd) or is_panel(hwnd) or P.window_class(hwnd) in (P.FOLDER, P.DESKTOP, P.MENU):
        return False
    if system.keys_only(P.process_name(pid)) or _SECRET.search(f"{r.name} {_label(r.el)} {P.ask(r.el, 'AXPlaceholderValue') or ''}"):
        return False
    return r.web or not (system.shows_pages(P.bundle_of(pid)) or system.is_chromium(P.bundle_of(pid)))


def _label(el) -> str:
    beside = P.ask(el, "AXTitleUIElement")
    return str(P.ask(el, "AXTitle") or P.ask(el, "AXDescription") or beside is not None and P.ask(beside, "AXValue") or "")


def _emptied(r):
    from dataclasses import replace
    return replace(r, a={**r.a, "AXValue": ""}) if r.a.get("AXRole") in ("AXTextField", "AXComboBox") else r


def title(hwnd: int) -> str:
    """What a window is called where the model hears of it. A folder is called after itself, and a search after what was searched for."""
    if hwnd and (withheld(hwnd) or asks(hwnd) or P.window_class(hwnd) == P.FOLDER and _sought(hwnd) == "yes"):
        return "Finder" if P.window_class(hwnd) in (P.FOLDER, P.DESKTOP) or _is_finder(hwnd) else system.app_name(P.process_name(P.window_pid(hwnd))) or "another program"
    return P.window_title(hwnd)


# ---------------------------------------------------------------------------- which windows it knows
def showing(hwnd: int) -> None:
    """The model is about to be shown this window."""
    _shown.pop(hwnd, None)
    _shown[hwnd] = title(hwnd)
    if len(_shown) > 60:
        del _shown[next(iter(_shown))]


def named(hwnd: int, said: str = "") -> str:
    """A window in a report. One that has been shown goes by its title, as long as it still is called that (a browser shows another page by
    now), and so does a question of the program that is worked in; everything else by the name of its program."""
    if not hwnd:
        return said
    pid = P.window_pid(hwnd)
    if _shown.get(hwnd) == said or P.window_class(hwnd) == P.DIALOG and any(P.window_pid(h) == pid for h in list(_shown)[-1:]):
        return title(hwnd) if withheld(hwnd) or asks(hwnd) else said
    return system.app_name(P.process_name(pid)) or "another program"


def stranger(snap):
    """The look at a window that is none of the task's, without what is in it."""
    from .targets import Element, Snapshot
    out = Snapshot(snap.hwnd, system.app_name(snap.process), snap.process, snap.rect, [], snap.took_ms, strange=True)
    out.elements.append(Element(0, "text", STRANGER, (*snap.rect[:2], *snap.rect[:2]), hwnd=snap.hwnd, frame=P.NATIVE))
    return out


# ---------------------------------------------------------------------------- which names it knows
_flat = lambda name: re.sub(r"\s+", " ", name).strip()[:80]  # noqa: E731


def seen(names) -> None:
    """These stand in a listing that the model may have."""
    for n in map(_flat, names):
        if n:
            _in_sight.pop(n, None)
            _in_sight[n] = None
    while len(_in_sight) > 5000:
        del _in_sight[next(iter(_in_sight))]


def in_sight(per, hwnd: int, names: list[str]) -> list[str]:
    """Those of these files that stand in the listing of this window right now. The Finder knows of more: what is out of view, what a search has found."""
    if not names or not hwnd or withheld(hwnd):
        return []
    here = {e.name for e in per.snapshot(hwnd, taskbar=False).elements if e.hwnd == hwnd and e.listed and e.kind in ("item", "row", "tree")}
    out = [n for n in names if P._clean(n) in here or P._clean(n.removesuffix(".app")) in here]
    seen(out)
    return out


# ---------------------------------------------------------------------------- pictures
def _files_part(hwnd: int) -> tuple | None:
    """Where in a Finder window the files are: right of the sidebar and below the toolbar."""
    reader = P._Reader(time.monotonic() + 1.0)
    reader.read(P.element_of(hwnd), P.window_rect(hwnd))
    return None if reader.partial or _results(hwnd, reader.rows, False) else _parts(hwnd, reader.rows)[0]


def _pictured(hwnd: int) -> tuple | None:
    """The `state` of a window that may be shown in a picture, else None."""
    if hwnd <= 0 or not trusted() or withheld(hwnd) or asks(hwnd) or is_panel(hwnd):
        return None
    # Some programs tell nothing of themselves. One that is only busy may be showing a panel, and one that tells of others but not of this one
    # has a panel that is just coming up, or fading away
    if P.element_of(hwnd) is None and P.get(P.app_of(P.window_pid(hwnd)), "AXWindows"):
        return None
    was = state(hwnd)
    return was if was[1] else None


def as_pictured(hwnd: int, rows: list, was: tuple, partial: bool = False) -> tuple[str, list] | None:
    """A question about what is on the screen has the words of the window beside its picture. They tell of nothing that the picture does not
    show: (the title, those of the rows that may go along). `was`: what `_pictured` said before the rows were read."""
    if partial and was[0] == P.FOLDER or _pictured(hwnd) != was or (told := tellable(hwnd, rows, was, partial)) is None or note(hwnd, rows, partial):
        return None
    if was[0] != P.FOLDER:
        return title(hwnd), told
    files = _parts(hwnd, rows)[0]                  # all around them is painted over in the picture, also what the folder is called
    return ("Finder", [r for r in told if _covers(files, r.rect)]) if files is not None else None


def picture(hwnd: int):
    """The window by itself, whatever lies over or under it: (rows of BGRA pixels, its place on the screen), or None when there is none
    or it may not be shown."""
    import numpy as np
    if (was := _pictured(hwnd)) is None:
        return None
    l, t, r, b = P.window_rect(hwnd)
    if r - l < 8 or b - t < 8:
        return None
    keep = None
    if P.window_class(hwnd) == P.FOLDER and (keep := _files_part(hwnd)) is None:
        return None
    image = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, hwnd,
                                           Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageNominalResolution)
    if image is None or state(hwnd) != was or withheld(hwnd):                        # it went to another folder meanwhile, or closed
        return None
    w, h = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
    if w < 8 or h < 8:
        return None
    out = np.zeros((h, w, 4), np.uint8)
    ctx = Quartz.CGBitmapContextCreate(out, w, h, 8, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaNoneSkipFirst | Quartz.kCGBitmapByteOrder32Little)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), image)
    if keep is not None:
        kx, ky = w / (r - l), h / (b - t)
        x0, y0, x1, y1 = round((keep[0] - l) * kx), round((keep[1] - t) * ky), round((keep[2] - l) * kx), round((keep[3] - t) * ky)
        clean = np.full_like(out, 128)
        clean[max(0, y0):y1, max(0, x0):x1] = out[max(0, y0):y1, max(0, x0):x1]
        out = clean
    return out, (l, t, r, b)


# ---------------------------------------------------------------------------- the door
# What is written in the window in front, beside a question about it (answers.question_messages): which program, and the lines
_WRITTEN = re.compile(r"^最前面那个窗口（([^，）\n]*)[^\n]*里写着的[^\n]*\n<<<\n(.*)\n>>>$", re.M | re.S)
_SIDEBAR = re.compile(r"最近使用|iCloud(?:云盘| Drive)|隔空投送|AirDrop|Recents", re.I)


# What they said before, in a line that goes with the next request (agent._just_before): their words stay as they are, and not what was pressed for them
_BEFORE = re.compile(r'(\s*(?:Just before|Before) this the user said ".*?" and )(.*?)((?:; earlier: ".*)?)')


def _elsewhere(text: str, own: tuple = ("Task:", "The user")) -> str:
    """Titles of other windows, which a report may have named after all, give way to the name of the program."""
    if m := _WRITTEN.search(text):                 # (what stands in the window itself is left as it stands there, as in a listing)
        return _elsewhere(text[:m.start(2)], own) + m[2] + _elsewhere(text[m.end(2):], own)
    for w in P._drawn():
        said = P._plain(str(w.get("kCGWindowName") or ""))
        pid, n = w["kCGWindowOwnerPID"], w["kCGWindowNumber"]
        if pid != os.getpid() and len(said) > 1 and _shown.get(n) != said:
            _replaced[said] = system.app_name(P.process_name(pid)) or "another program"
            if len(_replaced) > 500:
                del _replaced[next(iter(_replaced))]
    now = set(_shown.values())
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if '"' in line and not _LISTED.match(line) and not _POINTS.match(line) and not line.startswith(own):
            m = _REPORT.fullmatch(line)            # (what the model wrote itself is left as it is)
            head, line, tail = (*m.groups(), "") if m else b.groups() if (b := _BEFORE.fullmatch(line)) else ("", line, "")
            for said, app in _replaced.items():
                if said not in now:
                    for cut in {said[:60], said[:40]}:
                        line = line.replace(f'"{cut}"', f'"{app}"')
            lines[i] = head + line + tail
    return "\n".join(lines)


def _seen(text: str) -> tuple[str, str]:
    """A message up to the listing of a Finder window in it, and that."""
    at = text.rfind("\nWindow in front: ") + 1 or (0 if text.startswith("Window in front: ") else len(text))
    first, _, rest = text[at:].partition("\n")
    return (text[:len(text) - len(rest)], rest) if re.match(r'.*\((?:Finder|explorer\.exe)\)', first) else (text, "")


def lists_theirs(menu: str) -> bool:
    """Does what lies in this menu tell of the user: files, pages, windows? Kept to one folder, the programs they have, too."""
    return bool(RECENT.search(menu) or os.environ.get("SPACEDIVE_ONLY") and _SHARE.search(menu))


def _apps_allowed(text: str) -> str:
    """Kept to one folder, the line of open programs names only those that are allowed."""
    if not os.environ.get("SPACEDIVE_ONLY") or not _APPS.search(text):
        return text
    pids = {w["kCGWindowOwnerPID"] for w in P._drawn(all_of_them=True) if w["kCGWindowLayer"] == 0}
    ours = {system.app_name(P.process_name(p)) for p in pids if P.bundle_of(p) == P.FINDER or _allowed(-p)}
    return _APPS.sub(lambda m: m[1] + (", ".join(a for a in m[2].split(", ") if a in ours) or "(none)"), text)


def _of_the_finder(m) -> bool:
    return m[1].strip().lower() in ("finder", "访达", "explorer.exe", "file explorer")


def _without_places(text: str) -> str:
    """The sidebar once more, should it have been taken for something else. Kept to one folder, that ends it all, so that it is found (`_wrong`)."""
    if (m := _WRITTEN.search(text)) and _of_the_finder(m) and not os.environ.get("SPACEDIVE_ONLY"):
        lines = ["  |  ".join("(left out)" if _SIDEBAR.fullmatch(x.strip()) else x for x in line.split("  |  ")) for line in m[2].split("\n")]
        text = text[:m.start(2)] + "\n".join(lines) + text[m.end(2):]
    before, listing = _seen(text)
    return text if os.environ.get("SPACEDIVE_ONLY") else before + _PLACE_LINE.sub("(left out)", listing)


# A question of ours names the document or the files for the person, who may ask back or answer something else while it is open
_ASKED = re.compile(r'(?<=现在在等用户确认：).*|(?<=The user was asked ").*(?=" and said neither yes nor no but: )')
_ITS_NAMES = re.compile(r"(不保存|删除|覆盖(?:已有的)?)「.*」")


def _nameless(text: str) -> str:
    return _ASKED.sub(lambda m: _ITS_NAMES.sub(r"\1（名字只给用户看）", m[0]), text)


# The second look (second.py): what was said and asked, and then what is about to go. It is no part of a conversation in which the model was shown anything
_LOOK = re.compile(r"Today is [\d-]+\.\nWhat was said, in this order:\n")
_FILES = ("About to go to the recycle bin", "What else lies in that folder")
_SAID = 'User: "'
_WINDOW = re.compile(r'(?: in the window|WITHOUT saving its changes:) ".*"$')         # (that name has been through `named`)


def _looked(text: str) -> tuple[str, str]:
    """That question with no name in it that the model could not see for itself or has not heard from the person, and the first that may not
    be left out: without it the answer would be about something else."""
    said, bad, out = " ".join(line for line in text.split("\n") if line.startswith(_SAID)), "", []

    def known(name: str) -> bool:
        stem = os.path.splitext(name)[0]
        return name in _in_sight or len(stem) > 1 and stem in said or len(name) > 1 and any(n.startswith(name) for n in list(_in_sight))       # (a question has 24 letters of it)
    for line in text.split("\n"):
        if line.startswith("Assistant asked: "):
            line = re.sub(r"「([^」]*)」", lambda m: m[0] if known(m[1]) else "「（名字只给用户看）」", line)
        elif not line.startswith(_SAID):           # whatever the words around them are
            rest = _WINDOW.sub("", line)
            files = rest[rest.index('"') + 1:rest.rindex('"')].split('", "') if rest.count('"') > 1 else rest.split('"')[1:]
            bad = bad or next((n for n in files if n not in _in_sight), "") or next((n for n in re.findall(r"「([^」]*)」", rest) if not known(n)), "")
        out.append(line)
    return "\n".join(out), bad


def _wrong(text: str) -> str:
    """What in it must not go out, or ""."""
    if (forbid := os.environ.get("SPACEDIVE_FORBID")) and (m := re.search(forbid, text)):
        return m[0]
    if (m := _WRITTEN.search(text)) and _of_the_finder(m) and (name := next((x for x in re.split(r"\n|  \|  ", m[2]) if _SIDEBAR.fullmatch(x.strip())), "")):
        return name
    m = _PLACE_LINE.search(_seen(text)[1])
    return m[0] if m else ""


def again(text: str) -> str:
    """A message that was sent before and goes out once more as a part of another one, where nothing in it can be recognised any more."""
    text = _nameless(_apps_allowed(_without_places(_elsewhere(text))))
    return "(left out)" if _wrong(text) else text


def outgoing(text: str, pictures=(), mime: str = "") -> str:
    """The one door to the model. What comes back is what is sent."""
    look = bool(_LOOK.match(text))
    text = _nameless(_apps_allowed(_without_places(_elsewhere(text, (_SAID, *_FILES)) if look else _elsewhere(text))))
    text, bad = _looked(text) if look else (text, "")
    bad = _wrong(text) or bad
    if box := os.environ.get("SPACEDIVE_OUTBOX"):
        import base64
        folder = Path(box)
        folder.mkdir(parents=True, exist_ok=True)
        stem = folder / f"{time.strftime('%H%M%S')}-{os.getpid()}-{next(_count):03d}"
        stem.with_suffix(".txt").write_text(text + (f"\n\n[HELD BACK: {bad}]" if bad else ""), "utf-8")
        for i, p in enumerate(pictures):
            Path(f"{stem}-{i}.{'png' if 'png' in mime else 'jpg'}").write_bytes(base64.b64decode(p))
        stem.with_suffix(".json").write_text(json.dumps({"at": time.time(), "chars": len(text), "pictures": len(pictures), "held": bad}), "utf-8")
    if bad:
        raise Held("要发给模型的内容里有不该发的名字，这一次没有发。")
    if os.environ.get("SPACEDIVE_HOLD"):
        only = Held("只核对，不发送。")
        only.text = text                           # what would have been sent
        raise only
    return text
