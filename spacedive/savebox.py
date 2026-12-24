"""The Save As dialog of Windows: where it saves to, and as what kind of file.

A name with another ending is not enough: PowerPoint made "town hall.pdf.pptx" out of "town hall.pdf" and was content. The kind has
to be chosen in the list under the name. Whether the names in that list tell their endings depends on a setting of the Explorer
("PDF (*.pdf)", or only "PDF"), and they are in the language of the program.
"""
from __future__ import annotations

import ctypes
import os
import re
from ctypes import wintypes

COUNT, CHOSEN, TEXT, LENGTH, CHOOSE = 0x0146, 0x0147, 0x0148, 0x0149, 0x014E         # CB_GETCOUNT, CB_GETCURSEL, CB_GETLBTEXT, CB_GETLBTEXTLEN, CB_SETCURSEL
_PATTERNS = re.compile(r"\*\.([\w*]+)")
_SAME = {"jpeg": "jpg", "jpe": "jpg", "tiff": "tif", "html": "htm"}
_CALLED = {                                      # what they are called where the list does not tell the endings, and which comes first where several have this one
    "pdf": (r"^PDF\b",), "xps": (r"^XPS\b",), "csv": (r"^CSV UTF-8", r"^CSV\b"),
    "txt": (r"^(?:Plain Text|纯文本)", r"^(?:Unicode Text|Unicode 文本)", r"^(?:Text|文本)"),       # (Excel writes "Text" in the letters of this Windows only: the others become "?")
    "docx": (r"^Word (?:Document|文档)$",), "xlsx": (r"^Excel (?:Workbook|工作簿)$",), "pptx": (r"^PowerPoint (?:Presentation|演示文稿)$",),
    "doc": (r"^Word 97-2003 (?!Template|模板)",), "xls": (r"^Excel 97-2003 (?!Template|模板)",), "ppt": (r"^PowerPoint 97-2003 (?!Template|Show|模板|放映)",),
    "docm": (r"^(?:Word Macro-Enabled Document|(?:Word )?启用宏的 ?(?:Word )?文档)$",), "xlsm": (r"^Excel (?:Macro-Enabled|启用宏的) ?(?:Workbook|工作簿)$",),
    "pptm": (r"^PowerPoint (?:Macro-Enabled|启用宏的) ?(?:Presentation|演示文稿)$",), "xlsb": (r"^Excel (?:Binary Workbook|二进制工作簿)$",),
    "dotx": (r"^Word (?:Template|模板)$",), "xltx": (r"^Excel (?:Template|模板)$",), "potx": (r"^PowerPoint (?:Template|模板)$",),
    "ppsx": (r"^PowerPoint (?:Show|放映)$",), "pps": (r"^PowerPoint 97-2003 (?:Show|放映)",), "xml": (r"^(?:Word XML|XML)\b",), "mht": (r"^(?:Single File Web Page|单个文件网页)",),
    "rtf": (r"^(?:Rich Text|RTF)",), "png": (r"^PNG\b", r"Portable Network|可移植网络"), "jpg": (r"^JPE?G\b", r"JPEG"), "tif": (r"^TIFF?\b", r"Tag Image"),
    "gif": (r"^(?:Animated|动画|动态) ?GIF", r"^GIF\b"), "bmp": (r"^24", r"Bitmap|位图"),            # (Paint has four of these, and the first one is black and white)
    "svg": (r"Scalable Vector|可缩放.{0,2}矢量",), "htm": (r"^(?:Web Page|网页)$",), "mp4": (r"^MPEG-4",), "wmv": (r"^Windows Media",), "heic": (r"^HEI[CF]\b",), "webp": (r"^WebP\b",),
    **{end: () for end in ("md", "json", "epub", "key", "numbers", "pages", "mov", "tex")},
    "odt": (r"OpenDocument",), "ods": (r"OpenDocument",), "odp": (r"OpenDocument",)}
_OWN = {"winword.exe": "docx", "wps.exe": "docx", "excel.exe": "xlsx", "et.exe": "xlsx", "powerpnt.exe": "pptx", "wpp.exe": "pptx", "mspaint.exe": "png"}
MADE = ("pdf", "xps", "mp4", "wmv")              # these are not the document under another name but something made out of it: it can take a while
_NO_TEXT = ("pdf", "xps", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "png", "jpg", "gif", "bmp", "tif", "mp4")


def ending(path: str) -> str:
    """The ending of a name, "" where what stands behind the last dot is none ("v1.2 终稿", "2026.12.24 会议", "Mr. Smith")."""
    end = os.path.splitext(path)[1].lower().lstrip(".")
    return _SAME.get(end, end) if re.fullmatch(r"(?=.*[a-z])[a-z0-9_]{1,8}", end) else ""


def _told(kinds: list[str]) -> list[list[str]]:
    """The endings that each kind tells. (That it is for all files it tells even where the Explorer hides the endings: then it is called no more than that.)"""
    return [[_SAME.get(p.lower(), p.lower()) for p in _PATTERNS.findall(k)] or (["*"] if re.fullmatch(r"\s*(?:All files|所有文件)\s*", k, re.I) else []) for k in kinds]


def own(kinds: list[str], at: int, program: str) -> str:
    """The ending that a name without one gets, "" when that is not known."""
    told = _told(kinds)[at] if 0 <= at < len(kinds) else []
    return told[0] if told and told != ["*"] else _OWN.get(program, "")


def pick(kinds: list[str], end: str) -> int | None:
    """Which of these kinds of file has this ending? None: none of them, as far as their names tell."""
    end = _SAME.get(end, end)
    told = _told(kinds)
    tell = any(t not in ([], ["*"]) for t in told)
    fits = [i for i, t in enumerate(told) if end in t] if tell else [i for i, t in enumerate(told) if not t]
    called = [re.sub(r"\s*[(（]\s*\*\..*$", "", k.strip()) for k in kinds]
    first = next((i for want in _CALLED.get(end, ()) for i in fits if re.search(want, called[i], re.I)), None)
    if first is not None:
        return first
    fits = fits if tell else []
    # one that is for this ending alone comes before one that takes it among others ("All pictures")
    return next((i for i in fits if told[i][0] == end), fits[0] if fits else next((i for i, t in enumerate(told) if t == ["*"]), None))


def cannot(kinds: list[str], end: str, program: str) -> bool:
    """Would this program make something else of a file with this ending, "图.pdf.png" or a text that is only called .pdf?"""
    at = pick(kinds, end)
    if at is None:                               # (that the list can be read is known from its finding the program's own kind in it)
        return end in _CALLED and pick(kinds, _OWN.get(program, "")) is not None
    told = _told(kinds)
    return told[at] == ["*"] and end in _NO_TEXT and any("txt" in t for t in told)


def lies_there(file: str, more: bool) -> dict[str, float]:
    """The file, if there is one, and how old it is. `more`: the program puts an ending of its own behind the name, so with any behind it."""
    out = {}
    try:
        names = [e.path for e in os.scandir(os.path.dirname(file)) if e.name.lower().startswith(os.path.basename(file).lower() + ".")] if more else []
    except OSError:
        names = []
    for f in (file, *names):
        try:
            out[f] = os.path.getmtime(f)
        except OSError:
            pass
    return out


def finished(file: str) -> bool:
    """Is it all there, and nobody writes to it any more? (It may be open in a program that shows it.)"""
    k = ctypes.windll.kernel32
    k.CreateFileW.restype = ctypes.c_void_p
    h = k.CreateFileW(wintypes.LPCWSTR(file), 0x80000000, 1, None, 3, 0, None)         # to read, and others may do no more than that
    if h in (None, ctypes.c_void_p(-1).value):
        return False
    k.CloseHandle(ctypes.c_void_p(h))
    return os.path.getsize(file) > 0


def _ask(h: int, msg: int, w: int = 0, l=0) -> int:  # noqa: E741
    got = ctypes.c_size_t()
    ok = ctypes.windll.user32.SendMessageTimeoutW(wintypes.HWND(h), msg, wintypes.WPARAM(w), l if not isinstance(l, int) else wintypes.LPARAM(l), 2, 500, ctypes.byref(got))
    return ctypes.c_ssize_t(got.value).value if ok else -1


def _children(h: int) -> list[tuple[int, str]]:
    """All that is in the dialog: window and class."""
    out: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def one(w, _):
        name = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(wintypes.HWND(w), name, 64)
        out.append((w, name.value))
        return len(out) < 400

    ctypes.windll.user32.EnumChildWindows(wintypes.HWND(h), one, 0)
    return out


def kinds_box(dlg: int) -> int:
    """The list of the kinds of file. (The other one of its sort is the name box, which can be written in.)"""
    u = ctypes.windll.user32
    return next((h for h, cls in _children(dlg) if cls == "ComboBox" and u.IsWindowVisible(wintypes.HWND(h))
                 and not u.FindWindowExW(wintypes.HWND(h), None, "Edit", None) and _ask(h, COUNT) > 0), 0)


def kinds(box: int) -> tuple[list[str], int]:
    """What stands in the list, and the place of the one that is chosen."""
    out = []
    for i in range(max(0, min(_ask(box, COUNT), 80))):
        n = _ask(box, LENGTH, i)
        text = ctypes.create_unicode_buffer(max(n, 0) + 2)
        out.append(text.value if n > 0 and _ask(box, TEXT, i, text) >= 0 else "")
    return out, _ask(box, CHOSEN)


def _known() -> dict[str, str]:
    """What the dialog calls the folders that it does not give a path for ("文档"), and where they are."""
    out: dict[str, str] = {}
    shell = ctypes.windll.shell32
    for guid in ("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "374DE290-123F-4565-9164-39C4925E467B",
                 "33E28130-4E1E-4676-835A-98395C3BC3BB", "18989B1D-99B5-455B-841C-AB7C74E4DDFC", "4BD8D571-6D19-48D3-BE97-422220080E43",
                 "A52BBA46-E9E1-435F-B3D9-28DAA648C0F6"):
        ident, path = (ctypes.c_byte * 16)(), ctypes.c_wchar_p()
        ctypes.windll.ole32.CLSIDFromString("{" + guid + "}", ctypes.byref(ident))
        if shell.SHGetKnownFolderPath(ctypes.byref(ident), 0, None, ctypes.byref(path)) == 0 and path.value:
            info = ctypes.create_unicode_buffer(8 + 260 + 80)                       # SHFILEINFOW: the name it is shown under begins after an icon and two numbers
            shell.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.UINT, wintypes.UINT]
            if shell.SHGetFileInfoW(path.value, 0, info, ctypes.sizeof(info), 0x200):
                shown = ctypes.wstring_at(ctypes.addressof(info) + ctypes.sizeof(ctypes.c_void_p) + 8)
                out[shown] = path.value
            it, name = ctypes.c_void_p(), ctypes.c_wchar_p()                        # and under the name an address has, which for OneDrive is another ("OneDrive - Personal")
            if shell.SHParseDisplayName(path, None, ctypes.byref(it), 0, None) == 0:
                if shell.SHGetNameFromIDList(it, ctypes.c_int(0x8004C000 - (1 << 32)), ctypes.byref(name)) == 0 and name.value:
                    out[name.value] = path.value
                    ctypes.windll.ole32.CoTaskMemFree(name)
                ctypes.windll.ole32.CoTaskMemFree(it)
            ctypes.windll.ole32.CoTaskMemFree(path)
    return out


def chosen(box: int) -> int:
    """The place in the list of the kind that is chosen."""
    return _ask(box, CHOSEN)


def choose(box: int, at: int) -> None:
    """Choose this kind of file, and let the dialog know as the list does after a click. It is the first of the two that counts: with CBN_SELCHANGE
    alone the list showed "PDF", and the file was one of PowerPoint, or a PNG that was called .bmp. (The arrow keys do nothing at all in Paint.)"""
    u = ctypes.windll.user32
    _ask(box, CHOOSE, at)
    for what in (9, 1):                          # CBN_SELENDOK, CBN_SELCHANGE. Put in its queue: what is typed after it comes after it there
        u.PostMessageW(wintypes.HWND(u.GetParent(wintypes.HWND(box))), 0x0111, wintypes.WPARAM(what << 16 | u.GetDlgCtrlID(wintypes.HWND(box))), wintypes.LPARAM(box))


def is_open(win: int, title: str) -> bool:
    """Is this window a dialog that asks for a name to save under: of a printer that makes PDFs, of a download?"""
    name = ctypes.create_unicode_buffer(16)
    ctypes.windll.user32.GetClassNameW(wintypes.HWND(win), name, 16)
    return name.value == "#32770" and bool(re.search(r"另存|保存|save", title, re.I)) and bool(kinds_box(win))


def folder(dlg: int) -> str:
    """The folder that is open in the dialog, "" when that cannot be told."""
    text = ctypes.create_unicode_buffer(1024)
    for h, cls in _children(dlg):
        if cls == "ToolbarWindow32" and _ask(h, 0x000D, 1024, text) > 0 and (m := re.match(r"[^:：\\]{1,20}[:：]\s*(\S.*)$", text.value)):       # "Address: D:\work"
            at = m.group(1).strip()
            at = at if re.match(r"(?:[A-Za-z]:\\|\\\\)", at) else _known().get(at, "")
            if at and os.path.isdir(at):
                return at
    return ""
