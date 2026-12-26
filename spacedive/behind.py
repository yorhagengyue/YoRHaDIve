"""A window that lies behind others, without bringing it to the front: what it looks like, and windows that are out of sight altogether.

A copy of the screen would show what lies over it. So the window is asked to draw itself once more (PrintWindow), which nobody sees.
What it lists needs nothing of the sort: UI Automation reads a covered window like any other. One that is minimised or on another
virtual desktop is different: most programs tell only their title bar then.
"""
from __future__ import annotations

import base64
import ctypes
import io
from ctypes import wintypes

from . import perception as P
from .gdi import BITMAPINFOHEADER, gdi32, user32
from .seeing import WindowInfo

_WHOLE = 2                                       # PW_RENDERFULLCONTENT: also what the graphics card has drawn
P.user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]


def out_of_sight() -> list[WindowInfo]:
    """Windows with a title that are on another virtual desktop, or belong to a Store app that Windows has put to sleep."""
    found: list[WindowInfo] = []

    @P.EnumWindowsProc
    def one(hwnd, _):
        if P.user32.IsWindowVisible(hwnd) and P._cloaked(hwnd) and not P.user32.GetWindow(hwnd, P.GW_OWNER):
            style = P.user32.GetWindowLongW(hwnd, P.GWL_EXSTYLE)
            if not style & (P.WS_EX_TOOLWINDOW | P.WS_EX_NOACTIVATE) and (title := P.window_title(hwnd)):
                pid = P.window_pid(hwnd)
                found.append(WindowInfo(hwnd, title, P.process_name(pid), pid, bool(P.user32.IsIconic(hwnd))))
        return True
    P.user32.EnumWindows(one, 0)
    return found


def _bounds(width, height, region):
    if region is None:
        return 0, 0, width, height
    if len(region) != 4 or any(type(v) is not int for v in region):
        raise ValueError("Invalid window region")
    x0, y0, x1, y1 = region
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        raise ValueError("Invalid window region")
    return (x0 * width // 1000, y0 * height // 1000,
            (x1 * width + 999) // 1000, (y1 * height + 999) // 1000)


def _pixels(address, width, height, box):
    """Copy only the selected pixels from a top-down, 32-bit DIB while it is selected."""
    x, y, right, bottom = box
    if not address or not (0 <= x < right <= width and 0 <= y < bottom <= height):
        raise ValueError("Invalid bitmap")
    stride = width * 4
    begin = address + y * stride + x * 4
    row = (right - x) * 4
    if row == stride:
        return ctypes.string_at(begin, row * (bottom - y))
    return b"".join(ctypes.string_at(begin + i * stride, row) for i in range(bottom - y))


def picture(hwnd: int, max_edge: int, *, region: tuple[int, int, int, int] | None = None) -> dict | None:
    """Read one covered window. A blank frame or an unavailable window has no picture."""
    from PIL import Image
    left, top, right, bottom = P.window_rect(hwnd)
    width, height = right - left, bottom - top
    if width < 8 or height < 8 or width * height > 33_554_432 or P.user32.IsIconic(hwnd) or P.user32.IsHungAppWindow(wintypes.HWND(hwnd)):
        return None
    try:
        box = _bounds(width, height, region)
    except ValueError:
        return None
    # PrintWindow must render the full DIB. Only the requested rectangle is
    # transferred to Python, decoded and encoded. Never read screen pixels.
    screen = user32.GetDC(None)
    if not screen:
        return None
    mem = dib = None
    try:
        mem = gdi32.CreateCompatibleDC(screen)
        if not mem:
            return None
        head = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=width, biHeight=-height, biPlanes=1, biBitCount=32)
        bits = ctypes.c_void_p()
        dib = gdi32.CreateDIBSection(screen, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        if not dib or not bits.value:
            return None
        was = gdi32.SelectObject(mem, dib)
        if not was:
            return None
        try:
            if not P.user32.PrintWindow(hwnd, mem, _WHOLE) or not gdi32.GdiFlush():
                return None
            raw = _pixels(bits.value, width, height, box)
        finally:
            gdi32.SelectObject(mem, was)
    finally:
        if dib:
            gdi32.DeleteObject(dib)
        if mem:
            gdi32.DeleteDC(wintypes.HDC(mem))
        user32.ReleaseDC(None, wintypes.HDC(screen))
    left += box[0]
    top += box[1]
    w, h = box[2] - box[0], box[3] - box[1]
    img = Image.frombytes("RGB", (w, h), raw, "raw", "BGRX")
    dark, light = img.convert("L").getextrema()
    if dark == light:
        return None
    if max(w, h) > max_edge:
        scale = max_edge / max(w, h)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS, reducing_gap=2.0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return {"b64": base64.b64encode(buf.getvalue()).decode(), "w": img.width, "h": img.height, "left": left, "top": top, "win_w": w, "win_h": h, "mime": "image/jpeg"}
