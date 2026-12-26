"""A single confirmed insertion into one new, empty, visible Word document.

The caller supplies a COM-initialized MCP worker thread. This module never
launches, selects, opens, saves, sends, closes, or undoes a document. A failure
after dispatch is never an invitation to retry. No clipboard or input events.
"""
from __future__ import annotations

import ctypes
import struct
import sys
import time
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from pathlib import PureWindowsPath

from . import logbook, rules
from .turns import Turn

WORD = 3
PROGRAM = "winword.exe"
PROMPT_TITLE = "spacedive  ·  Word"
_MAX_TEXT = 2048


class _Refusal(Exception):
    """Only constant, non-sensitive reason codes."""


def _require(ok, reason: str) -> None:
    if not ok:
        raise _Refusal(reason)


def _result(status: str, n: int, reason: str = "") -> dict:
    out = dict(status=status, verified=status == "verified", characters=n, saved=False)
    if reason:
        out["reason"] = reason
    return out


def _plain(s: object, limit: int, *, lines: bool) -> bool:
    return (type(s) is str and 1 <= len(s) <= limit and bool(s.strip()) and
            all((lines and c == "\n") or unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                for c in s))


def validate(args: dict) -> dict:
    """Pure shape/length validation. Does not bind a window or imply consent."""
    if (type(args) is not dict or args.keys() != {"app", "mode", "title", "text"} or
            args["mode"] not in ("preview", "apply") or args["app"] != "winword"):
        return _result("not_run", 0, "invalid_arguments")
    title, text = args["title"], args["text"]
    if not _plain(title, 128, lines=False) or title != title.strip() or any(c in title for c in '<>:"/\\|?*'):
        return _result("not_run", 0, "invalid_title")
    if not _plain(text, _MAX_TEXT, lines=True) or len(text.encode("utf-8")) > 8192:
        return _result("not_run", 0, "invalid_text")
    return _result("ready", len(text))


def _dialog_template(title: str, text: str, zh: bool) -> bytes:
    """Win32 dialog units. Read-only scrolling preview, default Cancel."""
    def wide(s):
        return (s + "\0").encode("utf-16-le")

    # DLGTEMPLATE, DS_CENTER, DS_SETFONT, WS_POPUP, caption and system menu.
    data = bytearray(struct.pack("<IIHhhhh", 0x80C808C0, 8, 5, 0, 0, 320, 224))
    data += b"\0" * 4 + wide(PROMPT_TITLE) + struct.pack("<H", 9) + wide("Segoe UI")

    def item(control, identifier, style, at, label, ex=0):
        data.extend(b"\0" * (-len(data) % 4))
        data.extend(struct.pack("<IIhhhhHHH", 0x50000000 | style, ex, *at, identifier, 0xffff, control))
        data.extend(wide(label) + b"\0\0")

    header = f"向 Word 空白文档「{title}」插入以下 {len(text)} 个字符？" if zh else (
        f'Insert these {len(text)} characters in the new, empty Word document “{title}”?')
    note = ("仅插入纯文本，不保存、不发送。请核对全文。60 秒后自动拒绝。" if zh else
            "Review the entire text. No save or send. Automatically declines in 60 seconds.")
    # First tab stop and the default button are both Cancel.
    item(0x80, 2, 0x10001, (168, 196, 65, 18), "拒绝" if zh else "Cancel")
    item(0x80, 6, 0x10000, (239, 196, 70, 18), "允许一次" if zh else "Allow once")
    item(0x82, 101, 0x80, (11, 9, 298, 36), header)
    item(0x81, 102, 0x210844, (11, 48, 298, 116), text.replace("\n", "\r\n"), ex=0x200)
    item(0x82, 103, 0x80, (11, 170, 298, 24), note)
    return bytes(data)


def _prompt(title: str, text: str, cancelled) -> bool:
    """The only allow path is a click on this dialog's own Allow control."""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    dialog = user.DialogBoxIndirectParamW
    dialog.argtypes = (w.HINSTANCE, ctypes.c_void_p, w.HWND, callback, w.LPARAM)
    dialog.restype = ctypes.c_ssize_t
    user.SetTimer.argtypes = (w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p)
    user.SetTimer.restype = ctypes.c_size_t
    user.EndDialog.argtypes = (w.HWND, ctypes.c_ssize_t)
    user.GetDlgItem.argtypes = (w.HWND, ctypes.c_int)
    user.GetDlgItem.restype = w.HWND
    user.GetWindowTextLengthW.argtypes = (w.HWND,)
    user.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, ctypes.c_int)
    template = ctypes.create_string_buffer(_dialog_template(title, text, logbook.chinese()))
    expires = time.monotonic() + 60
    rendered = False
    decision = False

    @callback
    def handle(hwnd, message, command, source):
        nonlocal rendered, decision
        try:
            if message == 0x110:  # WM_INITDIALOG
                edit = user.GetDlgItem(hwnd, 102)
                preview = text.replace("\n", "\r\n")
                length = len(preview.encode("utf-16-le")) // 2
                seen = ctypes.create_unicode_buffer(length + 1)
                rendered = bool(edit and user.GetWindowTextLengthW(edit) == length and
                                user.GetWindowTextW(edit, seen, length + 1) == length and seen.value == preview)
                if not rendered or not user.SetTimer(hwnd, 1, 200, None):
                    user.EndDialog(hwnd, 2)
                return 1
            if message in (0x111, 0x113, 0x10):  # WM_COMMAND, WM_TIMER, WM_CLOSE
                if message == 0x10 or command == 2 or time.monotonic() >= expires or cancelled():
                    user.EndDialog(hwnd, 2)
                    return 1
                if message == 0x111 and command == 6 and source and source == user.GetDlgItem(hwnd, 6):
                    decision = rendered
                    user.EndDialog(hwnd, 6 if rendered else 2)
                    return 1
        except Exception:
            decision = False
            user.EndDialog(hwnd, 2)
            return 1
        return 0

    return dialog(None, template, None, handle, 0) == 6 and decision


@dataclass(frozen=True)
class _Target:
    hwnd: int
    pid: int
    app: object
    doc: object


def _trusted_word(p, pid: int) -> bool:
    """Require a standard Office binary under a system Program Files folder."""
    from ctypes import wintypes as w

    if not pid or p.process_name(pid).casefold() != PROGRAM:
        return False
    handle = p.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(32768)
        size = w.DWORD(len(name))
        if not p.kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return False
        exe = PureWindowsPath(name.value)
    finally:
        p.kernel32.CloseHandle(handle)
    folder = ctypes.WinDLL("shell32").SHGetFolderPathW
    folder.argtypes = (w.HWND, ctypes.c_int, w.HANDLE, w.DWORD, w.LPWSTR)
    for kind in (0x26, 0x2a):  # CSIDL_PROGRAM_FILES, CSIDL_PROGRAM_FILESX86
        path = ctypes.create_unicode_buffer(260)
        if folder(None, kind, None, 0, path) == 0:
            office = PureWindowsPath(path.value) / "Microsoft Office"
            if exe in {base / "Office16" / PROGRAM for base in (office, office / "root")}:
                return True
    return False


def _indicator(p, handle, name) -> bool:
    # The Windows input indicator creates a pair of non-activating, unowned
    # 50px overlay windows in the Office process even on a private desktop.
    if name not in ("UAC_InputIndicatorOverlayWnd", "UAC Input Indicator"):
        return False
    left, top, right, bottom = p.window_rect(handle)
    return (not p.user32.GetWindow(handle, 4) and
            bool(p.user32.GetWindowLongW(handle, -20) & 0x08000000) and
            0 < right - left <= 128 and 0 < bottom - top <= 128)


def _top(p) -> tuple[int, int]:
    """Require one Word frame, no visible peer or pending modal/popup."""
    api = p.user32
    visible = []

    @p.EnumWindowsProc
    def visit(handle, _):
        try:
            if api.IsWindowVisible(handle):
                visible.append((handle, p.window_pid(handle), p.window_class(handle)))
            return True
        except Exception:
            return False

    _require(api.EnumWindows(visit, 0), "enumeration_failed")
    frames = [(h, pid) for h, pid, kind in visible if kind == "OpusApp"]
    _require(len(frames) == 1, "no_unique_word_window")
    hwnd, pid = frames[0]
    _require(_trusted_word(p, pid), "untrusted_word")
    _require(not api.IsIconic(hwnd) and not p._cloaked(hwnd), "window_unavailable")
    # GW_ENABLEDPOPUP can be NULL on a non-input desktop even for a valid
    # enabled frame. Also require a complete peer enumeration.
    _require(api.IsWindowEnabled(hwnd) and api.GetWindow(hwnd, 6) in (None, 0, hwnd) and
             not any(h != hwnd and proc == pid and not _indicator(p, h, name)
                     for h, proc, name in visible), "word_not_idle")
    return hwnd, pid


def _native_window(p, hwnd, pid):
    """Bind a specific document pane via OBJID_NATIVEOM. No ROT/active fallbacks."""
    from ctypes import wintypes as w
    from comtypes.automation import IDispatch
    from .sheet import _Com

    panes = []
    failed = False

    @p.EnumWindowsProc
    def child(h, _):
        nonlocal failed
        try:
            if p.window_class(h) == "_WwG" and p.user32.IsWindowVisible(h) and p.window_pid(h) == pid:
                panes.append(h)
            return True
        except Exception:
            failed = True
            return False

    p.user32.EnumChildWindows(hwnd, child, 0)
    _require(not failed and len(panes) == 1 and p.user32.GetAncestor(panes[0], 2) == hwnd,
             "no_unique_document_pane")
    dispatch = ctypes.POINTER(IDispatch)()
    ole = ctypes.OleDLL("oleacc")
    ole.AccessibleObjectFromWindow(w.HWND(panes[0]), w.DWORD(-16),
                                   ctypes.byref(IDispatch._iid_), ctypes.byref(dispatch))
    _require(dispatch and p.window_pid(hwnd) == pid, "word_unavailable")
    return _Com(dispatch, "Word.Window", [0])


def _obj(parent, name, *args):
    # sheet._Com caches dispatch IDs by kind. Office apps have different IDs.
    return parent.get(name, *args, kind="Word." + name)


def _resolve(p) -> _Target:
    _require(sys.platform == "win32", "windows_only")
    hwnd, pid = _top(p)
    window = _native_window(p, hwnd, pid)
    _require(window.get("Hwnd") & 0xffffffff == hwnd and _obj(window, "Panes").get("Count") == 1,
             "window_changed")
    doc = _obj(window, "Document")
    app = _obj(window, "Application")
    _require(app.get("Visible") is True and _obj(app, "Windows").get("Count") == 1 and
             _obj(doc, "Windows").get("Count") == 1, "no_unique_word_window")
    return _Target(hwnd, pid, app, doc)


def _same_document(a, b) -> bool:
    from comtypes import IUnknown
    # COM identity is the canonical IUnknown, not the display name or PID.
    first = a.p.QueryInterface(IUnknown)
    second = b.p.QueryInterface(IUnknown)
    return ctypes.cast(first, ctypes.c_void_p).value == ctypes.cast(second, ctypes.c_void_p).value


def _check(target: _Target, title: str, expected: str = "") -> None:
    doc, app = target.doc, target.app
    _require(doc.get("Name") == title and doc.get("Path") == "", "not_new_document")
    _require(_obj(app, "Documents").get("Count") == 1 and
             _obj(app, "ProtectedViewWindows").get("Count") == 0 and
             app.get("BackgroundSavingStatus") == 0, "word_not_idle")
    _require(doc.get("Type") == 0 and doc.get("SaveFormat") in (12, 16, 24) and
             doc.get("HasVBProject") is False and doc.get("IsMasterDocument") is False and
             _obj(doc, "AttachedTemplate").get("FullName") == _obj(app, "NormalTemplate").get("FullName"),
             "unsupported_document")
    _require(doc.get("ReadOnly") is False and doc.get("ProtectionType") == -1 and
             doc.get("TrackRevisions") is False, "protected_or_tracking")
    _require(_obj(app, "UndoRecord").get("IsRecordingCustomRecord") is False, "word_not_idle")
    _require(_obj(doc, "StoryRanges").get("Count") == 1 and _obj(doc, "Sections").get("Count") == 1,
             "extra_stories")
    for name in ("Tables", "Shapes", "InlineShapes", "Fields", "ContentControls", "Comments", "Revisions",
                 "Footnotes", "Endnotes", "Hyperlinks", "Bookmarks"):
        _require(_obj(doc, name).get("Count") == 0, "non_plain_document")
    content = _obj(doc, "Content")
    # Inspect length first. Do not read existing non-empty user text on refusal.
    _require(content.get("Start") == 0 and content.get("End") == len(expected.encode("utf-16-le")) // 2 + 1
             and content.get("Text") == expected + "\r", "text_mismatch" if expected else "not_empty")
    _require(doc.get("Saved") is (not expected), "unexpected_edit_state")


def _insert(point, value: str) -> None:
    from comtypes.automation import VARIANT, VT_BSTR, _SysAllocStringLen

    # comtypes' Python string adapter counts Unicode scalars instead of UTF-16
    # units. Pass an owning BSTR explicitly, including any non-BMP characters.
    literal = VARIANT()
    literal._.c_void_p = _SysAllocStringLen(value, len(value.encode("utf-16-le")) // 2)
    if not literal._.c_void_p:
        raise MemoryError()
    literal.vt = VT_BSTR
    point.p.Invoke(point.p.GetIDsOfNames("InsertBefore")[0], literal, _lcid=1033)


def execute(hands, args: dict) -> dict:
    """Run on the MCP worker thread. Only a local decision can allow a write."""
    plan = validate(args)
    if plan["status"] != "ready" or args["mode"] == "preview":
        return plan
    title, text = args["title"], args["text"]
    word_text = text.replace("\n", "\r")
    n = len(text)
    started = time.monotonic()
    lock = Turn(WORD)
    owns_hand = running = dispatched = logged = False
    outcome = _result("not_run", n, "unavailable")

    def policy():
        if not rules.host_allowed("write_text", "winword.exe", writing=True):
            return False
        local = rules.load(hands.rules)
        return not local.wrong and PROGRAM not in local.closed

    def cancelled():
        return (hands.unwanted() or hands.halted or hands.ex.control.stop.is_set() or not policy() or
                lock.file is None or not owns_hand or hands.hand.file is None)

    def current():
        if cancelled() or hands._consent(hands.P.user32.GetForegroundWindow() or 0):
            return False
        return _top(hands.P) == (initial.hwnd, initial.pid)

    def fresh():
        _require(current(), "stopped")
        now = _resolve(hands.P)
        _require((initial.hwnd, initial.pid) == (now.hwnd, now.pid) and
                 _same_document(initial.doc, now.doc), "target_changed")
        return now

    try:
        _require(not (hands.busy or hands.halted or hands.unwanted() or hands.request or hands.open or
                      hands.hand.file is not None or hands.ex.control.stop.is_set()), "finish_previous_task")
        _require(policy() and not hands._shut_off() and not hands._shut(PROGRAM), "permission_denied")
        _require(not hands._consent(hands.P.user32.GetForegroundWindow() or 0), "system_prompt")
        _require(lock.take() and lock.file is not None, "busy")
        owns_hand = hands.hand.take() and hands.hand.file is not None
        _require(owns_hand, "busy")
        hands.busy, hands.request, running = True, "Word", True
        _require(not cancelled(), "stopped")
        initial = _resolve(hands.P)
        _check(initial, title)
        _require(current(), "stopped")
        _require(_prompt(title, text, cancelled) is True, "declined_or_stopped")
        target = fresh()
        hands.book.begin(f"Word ({n})", True)
        logged = True
        # A zero-length insertion, never a Text property assignment or an
        # overwrite of Word's live selection. No built-in or scripted action.
        point = _obj(target.doc, "Range", 0, 0)
        _check(target, title)
        _require(point.get("Start") == 0 and point.get("End") == 0 and point.get("StoryType") == 1,
                 "range_changed")
        _require(current(), "stopped")
        dispatched = True
        _insert(point, word_text)
        observed = fresh()
        _check(observed, title, word_text)
        _require(current(), "stopped")
        outcome = _result("verified", n)
    except _Refusal as error:
        outcome = _result("uncertain" if dispatched else "not_run", n, str(error))
    except Exception:
        outcome = (_result("uncertain", n, "inspect_before_retry") if dispatched else
                   _result("not_run", n, "word_unavailable"))
    finally:
        if logged:
            ok = outcome["verified"]
            try:
                hands.book.end("done" if ok else "open", int(ok), 1, time.monotonic() - started)
                if hands.book.trouble:
                    outcome["warning"] = "local_log_unavailable"
            except Exception:
                outcome["warning"] = "local_log_unavailable"
        if running:
            hands.at = time.monotonic()
            hands.busy, hands.request, hands.seen = False, "", None
        if owns_hand:
            with suppress(OSError):
                hands.hand.leave()
        if lock.file is not None:
            with suppress(OSError):
                lock.leave()
    return outcome
