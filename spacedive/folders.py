"""New folders in the folder that is open, all of them in one go.

With the keyboard each takes 0.8 s: the key, the box for its name, the name, Enter, and Explorer sorts its list again. Windows' own
file operation makes any number of them in some hundredths of a second, and writes it down as one step, which Ctrl+Z in the folder
takes back.

Nothing that is there is touched. Where the folder in front is not one on a disk, a name is taken or Windows says no, nothing is made
and the answer is None or False: then it is done with the keyboard, and Windows asks the person what it has to ask.
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from ctypes import POINTER, c_void_p, c_wchar_p, wintypes
from typing import Sequence

import comtypes
import comtypes.client
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown, STDMETHOD

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
shell32 = ctypes.WinDLL("shell32")

_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]|[. ]$|^\s|^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)', re.I)       # what Windows takes in no name, or changes
_DIRECTORY = 0x10
# no window of its own, no question; and one step for Undo
_FLAGS = 0x4 | 0x10 | 0x400 | 0x20000000        # FOF_SILENT, FOF_NOCONFIRMATION, FOF_NOERRORUI, FOFX_ADDUNDORECORD


class _Provider(IUnknown):                       # IServiceProvider
    _iid_ = GUID("{6D5140C1-7436-11CE-8034-00AA006009FA}")
    _methods_ = [COMMETHOD([], HRESULT, "QueryService", (["in"], POINTER(GUID)), (["in"], POINTER(GUID)), (["in"], POINTER(c_void_p)))]


class _Browser(IUnknown):                        # IShellBrowser, as far as it is needed
    _iid_ = GUID("{000214E2-0000-0000-C000-000000000046}")
    _methods_ = [COMMETHOD([], HRESULT, "GetWindow", (["in"], POINTER(wintypes.HWND)))]


class _Operation(IUnknown):                      # IFileOperation: the order counts, what is not used has no arguments
    _iid_ = GUID("{947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8}")
    _methods_ = [
        STDMETHOD(HRESULT, "Advise"), STDMETHOD(HRESULT, "Unadvise"),
        STDMETHOD(HRESULT, "SetOperationFlags", [wintypes.DWORD]),
        *(STDMETHOD(HRESULT, name) for name in ("SetProgressMessage", "SetProgressDialog", "SetProperties", "SetOwnerWindow", "ApplyPropertiesToItem",
                                                "ApplyPropertiesToItems", "RenameItem", "RenameItems", "MoveItem", "MoveItems", "CopyItem", "CopyItems",
                                                "DeleteItem", "DeleteItems")),
        STDMETHOD(HRESULT, "NewItem", [c_void_p, wintypes.DWORD, c_wchar_p, c_wchar_p, c_void_p]),
        STDMETHOD(HRESULT, "PerformOperations"),
        STDMETHOD(HRESULT, "GetAnyOperationsAborted", [POINTER(wintypes.BOOL)]),
    ]


_ITEM = GUID("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")            # IShellItem
_TOP = GUID("{4C96BE40-915C-11CF-99D3-00AA004AE837}")             # SID_STopLevelBrowser
_shell_item = shell32.SHCreateItemFromParsingName
_shell_item.argtypes = [c_wchar_p, c_void_p, POINTER(GUID), POINTER(POINTER(IUnknown))]
_shell_item.restype = HRESULT


def _tab(window) -> int:
    """The small window in which this entry of the list of open folders is shown. Folders in tabs share the large one."""
    raw, at = c_void_p(), wintypes.HWND()
    window._comobj.QueryInterface(_Provider).QueryService(ctypes.byref(_TOP), ctypes.byref(_Browser._iid_), ctypes.byref(raw))
    browser = ctypes.cast(raw, POINTER(_Browser))                 # (it came with a reference of its own, which goes with `browser`)
    browser.GetWindow(ctypes.byref(at))
    return at.value or 0


def _view(hwnd: int):
    """What this window of Explorer shows, or None."""
    shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
    windows = shell.Windows()
    found = [w for w in (windows.Item(i) for i in range(windows.Count)) if w is not None and int(w.HWND) == hwnd]
    if len(found) > 1:
        front = user32.FindWindowExW(hwnd, None, "ShellTabWindowClass", None) or 0            # the one on top is the one that is seen
        found = [w for w in found if _tab(w) == front]
    return found[0].Document if len(found) == 1 else None


def where(hwnd: int) -> str | None:
    """The path of the folder that this window of Explorer shows, or None: "This PC", a search and the like have none."""
    view = _view(hwnd)
    path = view.Folder.Self.Path if view is not None else ""
    return path if path and os.path.isdir(path) else None


def show(hwnd: int, name: str, secs: float = 0.8) -> bool:
    """Select it, as Explorer does with a folder it has just made: "call it something else" is about this one."""
    view, end = _view(hwnd), time.monotonic() + secs
    item = view.Folder.ParseName(name) if view is not None else None
    while item is not None:
        view.SelectItem(item, 0x1 | 0x4 | 0x8 | 0x10)              # and nothing else, in view, with the keyboard on it
        chosen = view.SelectedItems()
        if chosen.Count == 1 and chosen.Item(0).Path == item.Path:
            return True
        if time.monotonic() > end:
            break
        time.sleep(0.02)                          # (the view hears of a new folder a moment later)
    return False


def _aside(fn, secs: float):
    """What `fn` says, asked in a thread with the kind of COM that windows use; None when it takes too long."""
    said: list = []

    def run() -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
        try:
            said.append(fn())
        except (OSError, comtypes.COMError, AttributeError, ValueError):
            pass
        finally:
            comtypes.CoUninitialize()

    t = threading.Thread(target=run, daemon=True, name="folder")
    t.start()
    t.join(secs)
    return said[0] if said else None


def place(hwnd: int, secs: float = 1.0) -> str | None:
    """`where`, for a thread that is busy with other things."""
    return _aside(lambda: where(hwnd), secs)


def names(path: str) -> frozenset[str] | None:
    """What is in this folder on the disk. A window of Explorer may tell of it seconds later."""
    try:
        return frozenset(os.listdir(path))
    except OSError:
        return None


def selected(hwnd: int, most: int = 3, secs: float = 1.5) -> tuple[list[str], int] | None:
    """What is selected in this window of Explorer: the names (of a great many the first), and how many there are. None: it cannot be told.
    Each name takes a millisecond, and more when the computer is busy: how many there are is known before, and is told whatever becomes of them."""
    names, count = [], []

    def ask() -> None:
        view = _view(hwnd)
        chosen = view.SelectedItems() if view is not None else None
        if chosen:
            count.append(chosen.Count)
            for i in range(min(count[0], most)):
                names.append(chosen.Item(i).Name)
    _aside(ask, secs)
    return (names[:], count[0]) if count else None


def chosen(hwnd: int, most: int = 200, secs: float = 0.6) -> list[str]:
    """Where the files lie that are selected in this window of Explorer. [] when it cannot be told in time, or when they are too many to look after."""
    paths, whole = [], []

    def ask() -> None:
        view = _view(hwnd)
        items = view.SelectedItems() if view is not None else None
        if items and items.Count <= most:
            paths.extend(items.Item(i).Path for i in range(items.Count))
            whole.append(True)
    _aside(ask, secs)
    return [p for p in paths if os.path.lexists(p)] if whole else []


class _Holder(ctypes.Structure):                 # RM_PROCESS_INFO
    _fields_ = [("pid", wintypes.DWORD), ("started", wintypes.FILETIME), ("name", wintypes.WCHAR * 256), ("service", wintypes.WCHAR * 64),
                ("kind", ctypes.c_int), ("status", wintypes.ULONG), ("session", wintypes.DWORD), ("restartable", wintypes.BOOL)]


def held_by(path: str, secs: float = 1.0) -> list[str]:
    """The programs that have this file open, by the names Windows gives them. It is what Explorer asks as well before it says "the file is open in Excel"."""
    names = []

    def ask() -> None:
        rm = ctypes.WinDLL("rstrtmgr")
        session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return
        try:
            if rm.RmRegisterResources(session, 1, (wintypes.LPCWSTR * 1)(path), 0, None, 0, None):
                return
            need, count, why, got = wintypes.UINT(), wintypes.UINT(8), wintypes.DWORD(), (_Holder * 8)()
            if not rm.RmGetList(session, ctypes.byref(need), ctypes.byref(count), got, ctypes.byref(why)):
                names.extend(dict.fromkeys(h.name for h in got[:count.value] if h.name))
        finally:
            rm.RmEndSession(session)
    _aside(ask, secs)
    return names


def free(path: str, names: Sequence[str]) -> bool:
    """Can all of these be made there, just as they are called?"""
    return (len({n.casefold() for n in names}) == len(names) and not any(_BAD.search(n) for n in names)
            and not any(os.path.lexists(os.path.join(path, n)) for n in names))


def make(path: str, names: Sequence[str]) -> bool:
    """All of them? Its thread has to have the kind of COM that windows use."""
    item = POINTER(IUnknown)()
    _shell_item(path, None, ctypes.byref(_ITEM), ctypes.byref(item))
    op = comtypes.CoCreateInstance(GUID("{3AD05575-8857-4850-9277-11B85BDB8E09}"), _Operation, comtypes.CLSCTX_ALL)
    op.SetOperationFlags(_FLAGS)
    for n in names:
        op.NewItem(ctypes.cast(item, c_void_p), _DIRECTORY, n, None, None)
    op.PerformOperations()
    return there(path, names)


def there(path: str, names: Sequence[str]) -> bool:
    return all(os.path.isdir(os.path.join(path, n)) for n in names)


def new(hwnd: int, names: Sequence[str], secs: float = 4.0) -> bool | None:
    """Make these in the folder that window `hwnd` shows. True: they are there. None: nothing was made, it takes the keyboard.
    False: only some of them, or it is still at it (a drive somewhere in the network)."""
    path: list[str] = []
    begun, late = threading.Lock(), []            # what has not begun when the time is up must not begin any more

    def run() -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
        try:
            at = where(hwnd)
            if at and free(at, names):
                with begun:
                    if late:
                        return
                    path.append(at)
                if make(at, names):
                    show(hwnd, names[-1])
        except (OSError, comtypes.COMError, AttributeError, ValueError):      # COMError is none of the others
            pass
        finally:
            comtypes.CoUninitialize()

    t = threading.Thread(target=run, daemon=True, name="folders")
    t.start()
    t.join(secs)
    with begun:
        if not path:
            late.append(True)
            return None
    if there(path[0], names):
        return True
    return False if t.is_alive() or any(os.path.isdir(os.path.join(path[0], n)) for n in names) else None
