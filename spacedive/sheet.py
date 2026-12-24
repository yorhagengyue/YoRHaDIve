"""What stands in a sheet of Excel, asked of Excel's own objects and not of UI Automation.

UI Automation describes every cell one by one, the empty ones too: 230 to 570 ms for the 3,200 that fit on a large screen, on
every look. Excel hands out all of their values in 2 ms. And now and then Excel answers no question of UI Automation for 14 to
50 seconds after a cell was typed into, while it goes on working and its own objects keep answering.

Nothing is written, selected or run here: it only reads. While a cell is open Excel refuses, and so does a window that is not
one of its sheets; then the answer is None and whoever asked does it the old way.
"""
from __future__ import annotations

import ctypes
import math
from ctypes import wintypes
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable
from xml.etree import ElementTree

import comtypes
from comtypes.automation import DISPPARAMS, VARIANT, IDispatch

from .targets import cell_at, place

user32 = ctypes.WinDLL("user32", use_last_error=True)
oleacc = ctypes.OleDLL("oleacc")
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_NATIVE = 0xFFFFFFF0                 # OBJID_NATIVEOM
_GET = 1 | 2                         # a property, or a method that is called like one
_ENGLISH = 1033                      # else the ordinary format of a number is called "G/通用格式" here and something else elsewhere
_CALLS = 260                         # so many questions at most for one look; a sheet that needs more is read the old way
_ERRORS = {2000: "#NULL!", 2007: "#DIV/0!", 2015: "#VALUE!", 2023: "#REF!", 2029: "#NAME?", 2036: "#NUM!", 2042: "#N/A",
           2043: "#GETTING_DATA", 2045: "#SPILL!", 2046: "#CONNECT!", 2047: "#BLOCKED!", 2048: "#UNKNOWN!", 2049: "#FIELD!", 2050: "#CALC!"}
_PLAIN = {"0": (0, False, False), "0.0": (1, False, False), "0.00": (2, False, False), "0%": (0, False, True), "0.0%": (1, False, True),
          "0.00%": (2, False, True), "#,##0": (0, True, False), "#,##0.00": (2, True, False)}

_SS = "{urn:schemas-microsoft-com:office:spreadsheet}"
_NAMED = {"Fixed": "0.00", "Standard": "#,##0.00", "Percent": "0.00%", "General Number": "General"}


class TooMuch(Exception):
    """This sheet takes more questions than it is worth."""


class _Com:
    """One of Excel's objects. Its names are looked up once; a question takes 0.2 to 0.5 ms."""
    _ids: dict[tuple[str, str], int] = {}

    def __init__(self, p, kind: str, count: list[int]) -> None:
        self.p, self.kind, self.count = p, kind, count
        self.corner, self.pane = (0, 0), 0                     # of a window: where on screen the sheet is drawn, and in which small window

    def get(self, name: str, *args, kind: str = "") -> Any:
        self.count[0] += 1
        if self.count[0] > _CALLS:
            raise TooMuch
        n = self._ids.get((self.kind, name))
        if n is None:
            n = self._ids[self.kind, name] = self.p.GetIDsOfNames(name)[0]
        params, got, wrong = DISPPARAMS(), VARIANT(), ctypes.c_uint()
        if args:
            row = (VARIANT * len(args))()
            for i, a in enumerate(reversed(args)):
                row[i].value = a
            params.cArgs, params.rgvarg = len(args), row
        self.p._IDispatch__com_Invoke(n, comtypes.GUID(), _ENGLISH, _GET, params, got, None, wrong)
        if got.vt == 9:                                        # an object
            if not got._.c_void_p:
                return None
            p = ctypes.cast(got._.c_void_p, ctypes.POINTER(IDispatch))
            p.AddRef()                                         # (`got` lets go of it as well)
            return _Com(p, kind or name, self.count)
        return got.value


def _window(top: int) -> _Com | None:
    """The object of the window `top` of Excel: that of the small window the sheet is drawn in."""
    found: list[int] = []

    def each(h, _):
        name = ctypes.create_unicode_buffer(16)
        user32.GetClassNameW(h, name, 16)
        if name.value == "EXCEL7" and user32.IsWindowVisible(h):
            found.append(h)
        return not found
    user32.EnumChildWindows(top, _ENUM(each), 0)
    if not found:
        return None
    p = ctypes.POINTER(IDispatch)()
    oleacc.AccessibleObjectFromWindow(wintypes.HWND(found[0]), wintypes.DWORD(_NATIVE), ctypes.byref(IDispatch._iid_), ctypes.byref(p))
    if not p:
        return None
    win, at = _Com(p, "Window", [0]), wintypes.RECT()
    user32.GetWindowRect(found[0], ctypes.byref(at))
    win.corner, win.pane = (at.left, at.top), found[0]
    return win


@dataclass
class Cell:
    """A cell, or a letter or a number at the edge (then `text` is None)."""
    name: str
    rect: tuple[int, int, int, int]
    text: str | None = None
    selected: bool = False
    active: bool = False


@dataclass
class Sheet:
    name: str
    pane: int                       # the small window it is drawn in
    cells: list[Cell] = field(default_factory=list)
    heads: list[Cell] = field(default_factory=list)
    plain: bool = True              # False: there are things among the cells that only UI Automation lists (the heads of tables, filters)


def read(top: int) -> Sheet | None:
    """All that can be seen of the sheet in this window. None when Excel refuses, or when it would take too long."""
    try:
        win = _window(top)
        return _read(win, user32.GetDpiForWindow(top) or 96) if win else None
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return None


def _read(win: _Com, dpi: int) -> Sheet:
    sheet = win.get("ActiveSheet", kind="Sheet")
    out = Sheet(sheet.get("Name"), win.pane)
    scale = dpi / 72 * win.get("Zoom") / 100
    active = win.get("ActiveCell", kind="Range").get("Address", False, False)
    chosen = [_span(a) for a in str(win.get("RangeSelection", kind="Range").get("Address", False, False)).split(",")]
    panes = win.get("Panes")
    parts, used = [], _span(sheet.get("UsedRange", kind="Range").get("Address", False, False))
    for i in range(1, int(panes.get("Count")) + 1):
        pane = panes.get("Item", i, kind="Pane")
        seen = pane.get("VisibleRange", kind="Range")
        parts.append((pane.get("PointsToScreenPixelsX", 0), pane.get("PointsToScreenPixelsY", 0), seen, _span(seen.get("Address", False, False))))
    sides: dict[tuple, dict[int, tuple[int, int]]] = {}        # panes beside each other share their rows, and those below each other their columns
    known: set[str] = set()
    for x, y, seen, (top, left, bottom, right) in parts:
        columns = sides.setdefault(("x", x, left, right), {}) or sides["x", x, left, right]
        if not columns:
            columns.update(_edges(sheet, left, right, "x", x, scale))
        rows = sides.setdefault(("y", y, top, bottom), {}) or sides["y", y, top, bottom]
        if not rows:
            rows.update(_edges(sheet, top, bottom, "y", y, scale))
        values = seen.get("Value2")
        values = values if isinstance(values, tuple) else ((values,),)
        filled = {(top + i, left + j): v for i, row in enumerate(values) for j, v in enumerate(row) if v is not None and v != ""}
        forms = seen.get("NumberFormat") if any(isinstance(v, float) for v in filled.values()) else ""
        merged: dict[tuple[int, int], tuple] = {}
        if forms is None or seen.get("MergeCells") is not False:
            merged, each = _spelled(sheet, max(top, used[0]), max(left, used[1]), min(bottom, used[2]), min(right, used[3]))
            forms = each if forms is None else forms
        texts = _texts(sheet, filled, forms)
        for r, (up, down) in rows.items():
            for c, (a, b) in columns.items():
                name = cell_at(r, c)
                if name in known:
                    continue
                known.add(name)
                area = merged.get((r, c))
                if area == ():
                    continue                                   # a part of a larger one, which goes by the name of its first cell
                rect = (a, up, b, down)
                if area:
                    ends = [columns[k][1] for k in range(c, area[1] + 1) if k in columns], [rows[k][1] for k in range(r, area[0] + 1) if k in rows]
                    rect = (a, up, max(ends[0]), max(ends[1]))
                out.cells.append(Cell(name, rect, texts.get((r, c), ""), any(t <= r <= d and l <= c <= e for t, l, d, e in chosen), name == active))
    if win.get("DisplayHeadings"):
        # they stand left of the first column and above the first row, along the edges of the window
        x0 = min((min(a for a, _ in s.values()) for k, s in sides.items() if k[0] == "x" and s), default=0)
        y0 = min((min(a for a, _ in s.values()) for k, s in sides.items() if k[0] == "y" and s), default=0)
        for key, side in sides.items():
            for n, (a, b) in side.items():
                name = cell_at(1, n)[:-1] if key[0] == "x" else str(n)
                if name not in known:
                    known.add(name)
                    out.heads.append(Cell(name, (a, win.corner[1], b, y0) if key[0] == "x" else (win.corner[0], a, x0, b)))
    out.plain = not (sheet.get("ListObjects").get("Count") or sheet.get("AutoFilterMode"))
    return out


def _span(address: str) -> tuple[int, int, int, int]:
    """First row, first column, last row, last column of "B2:C9", "C:C", "3:4" or "B2"."""
    a, _, b = address.replace("$", "").partition(":")
    b = b or a
    if a.isdigit():
        return int(a), 1, int(b), 16384
    if a.isalpha():
        return 1, place(a + "1")[1], 1048576, place(b + "1")[1]
    return (*place(a), *place(b))


def _edges(sheet: _Com, first: int, last: int, side: str, origin: int, scale: float) -> Iterable[tuple[int, tuple[int, int]]]:
    """Where each column (or row) begins and ends on screen. Most are as wide as the ones beside them, and those are asked for
    together. Excel rounds each to whole pixels. (Its own answer to "how wide are these" is the width of the first of them.)"""
    start, whole = ("Left", "Width") if side == "x" else ("Top", "Height")

    def part(a: int, b: int) -> _Com:
        return sheet.get("Range", f"{cell_at(1, a)}:{cell_at(1, b)}" if side == "x" else f"A{a}:A{b}")

    todo = [(first, last, part(first, last).get(whole))]
    at = origin + part(first, first).get(start) * scale
    while todo:
        a, b, total = todo.pop()
        n = b - a + 1
        if n > 1 and total > 0.01 and any(abs(total - n * part(k, k).get(whole)) > 0.01 for k in (a, b)):
            half = (a + b) // 2
            left = part(a, half).get(whole)
            todo += [(half + 1, b, total - left), (a, half, left)]
            continue
        wide = round(total / n * scale)
        for k in range(a, b + 1) if total > 0.01 else ():             # (nothing: they are hidden)
            yield k, (round(at), round(at + wide))
            at += wide


def _spelled(sheet: _Com, top: int, left: int, bottom: int, right: int) -> tuple[dict[tuple[int, int], tuple], dict[tuple[int, int], str]]:
    """What the values alone do not tell: cells that were made one (the first with the last row and column of it, the others with ()), and the
    formats of the numbers. Excel writes a part of a sheet out as XML: 9 ms, where asking for every merged title took 100."""
    merged: dict[tuple[int, int], tuple] = {}
    forms: dict[tuple[int, int], str] = {}
    if top > bottom or left > right:
        return merged, forms
    book = ElementTree.fromstring(sheet.get("Range", f"{cell_at(top, left)}:{cell_at(bottom, right)}").get("Value", 11))
    styles = {}
    for style in book.iter(_SS + "Style"):
        form = style.find(_SS + "NumberFormat")
        styles[style.get(_SS + "ID")] = form.get(_SS + "Format", "General") if form is not None else "General"
    whole, c = {}, left - 1                                    # a format that was given to a whole column or row
    for column in book.iter(_SS + "Column"):
        c = left + int(column.get(_SS + "Index")) - 1 if column.get(_SS + "Index") else c + 1
        for _ in range(int(column.get(_SS + "Span", 0)) + 1):
            whole[c] = column.get(_SS + "StyleID")
            c += 1
        c -= 1
    r = top - 1
    for row in book.iter(_SS + "Row"):
        r = top + int(row.get(_SS + "Index")) - 1 if row.get(_SS + "Index") else r + 1
        c = left - 1
        for cell in row.iter(_SS + "Cell"):
            c = left + int(cell.get(_SS + "Index")) - 1 if cell.get(_SS + "Index") else c + 1
            forms[r, c] = _NAMED.get(form := styles.get(cell.get(_SS + "StyleID") or row.get(_SS + "StyleID") or whole.get(c), "General"), form)
            down, across = int(cell.get(_SS + "MergeDown", 0)), int(cell.get(_SS + "MergeAcross", 0))
            if down or across:
                merged.update({(y, x): () for y in range(r, r + down + 1) for x in range(c, c + across + 1)})
                merged[r, c] = (r + down, c + across)
                c += across
    return merged, forms


def _texts(sheet: _Com, filled: dict[tuple[int, int], Any], forms) -> dict[tuple[int, int], str]:
    """What the cells show, by row and column. `forms`: the format of each number, or the one they all have."""
    out: dict[tuple[int, int], str] = {}
    for (r, c), v in filled.items():
        if isinstance(v, bool):
            out[r, c] = str(v).upper()
        elif isinstance(v, str):
            out[r, c] = v
        elif not isinstance(v, float):                         # the number of what is wrong with it
            out[r, c] = _ERRORS.get(v._.VT_I4 & 0xFFFF, "#ERROR!")
        else:
            form = forms if isinstance(forms, str) else forms.get((r, c), "General")
            shown = _shown(v, form)
            if shown is None:
                shown = str(sheet.get("Range", cell_at(r, c)).get("Text"))
                if shown.strip("#") == "":                     # too narrow to show it
                    shown = _shown(v, "General") or shown
            out[r, c] = shown
    return out


def _shown(v: float, form: str) -> str | None:
    """A number the way Excel writes it when there is room. None: ask."""
    if not math.isfinite(v):
        return None
    if form == "General":                                      # eleven places at most, the point among them
        size = abs(v)
        if v == int(v) and size < 1e11:
            return str(int(v))
        if size < 1e11:
            places = 10 - len(str(int(size)))
            d = Decimal(repr(v)).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
            if size >= 1e-4 or d == Decimal(repr(v)):
                text = f"{d:f}".rstrip("0").rstrip(".")
                return "0" if text in ("-0", "") else text
        digits, power = f"{Decimal(repr(v)):.5E}".split("E")
        return f"{digits.rstrip('0').rstrip('.')}E{power[0]}{power[1:].zfill(2)}"
    if form not in _PLAIN:
        return None
    digits, commas, percent = _PLAIN[form]
    d = (Decimal(repr(v)) * (100 if percent else 1)).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)
    return f"{d:{',' if commas else ''}f}" + ("%" if percent else "")


def _of_each(top: int, names: list[str], *what: str) -> dict[str, tuple[str, ...]] | None:
    """These properties of each cell. None when Excel does not say."""
    out, lot = {}, (_CALLS - 20) // (1 + len(what))            # (so many questions at a time are allowed)
    try:
        for i in range(0, len(names), lot):
            win = _window(top)
            sheet = win.get("ActiveSheet", kind="Sheet") if win else None
            if sheet is None:
                return None
            for n in names[i:i + lot]:
                cell = sheet.get("Range", n, kind="Range")
                out[n] = tuple(str(cell.get(w) or "") for w in what)
        return out
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return None


def texts(top: int, names: list[str]) -> dict[str, str] | None:
    """What these cells show now."""
    got = _of_each(top, names, "Text")
    return got and {n: t for n, (t,) in got.items()}


def formulas(top: int, names: list[str]) -> dict[str, tuple[str, str]] | None:
    """What was written into these cells, not what comes of it: in English, and in the language of this Excel (=SUMME(B2;1,5))."""
    return _of_each(top, names, "Formula", "FormulaLocal")


def called(top: int) -> str:
    """The name of the sheet in this window."""
    try:
        win = _window(top)
        return str(win.get("ActiveSheet", kind="Sheet").get("Name") or "") if win else ""
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return ""


def active(top: int) -> tuple[int, Cell] | None:
    """The small window of the sheet and the cell that has the keyboard, with what it shows. Where that is on screen is not asked for."""
    try:
        win = _window(top)
        if win is None:
            return None
        cell = win.get("ActiveCell", kind="Range")
        return win.pane, Cell(cell.get("Address", False, False), (0, 0, 0, 0), str(cell.get("Text") or ""), True, True)
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return None


def font(top: int) -> dict[str, bool | None] | None:
    """Are the selected cells bold, italic, underlined? None for one of these: some are. None for all: Excel does not say."""
    try:
        win = _window(top)
        own = win.get("RangeSelection", kind="Range").get("Font", kind="Font") if win else None
        if own is None:
            return None
        bold, italic, line = own.get("Bold"), own.get("Italic"), own.get("Underline")
        return {"bold": bold, "italic": italic, "underline": None if line is None else line != -4142}
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return None


def saved(top: int) -> bool | None:
    """Is all that is in this workbook in its file? None when Excel does not say."""
    try:
        win = _window(top)
        book = win.get("Parent", kind="Book") if win else None
        return bool(book.get("Saved") and book.get("Path")) if book else None
    except (comtypes.COMError, OSError, TooMuch, ValueError, TypeError, AttributeError):
        return None
