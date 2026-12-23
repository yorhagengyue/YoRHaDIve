"""Records the screen with the overlay in it.

The overlay is left out of every screen copy (that is how its glass sees behind itself), so no
ordinary recorder shows it. This one copies the primary screen, which gives the desktop without
the overlay, paints the overlay's own pictures on top at the places where they are, adds the
mouse pointer, and pipes frames to Windows Media Foundation (or ffmpeg for source checkouts).
"""
from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from ..config import INSTALLED, ROOT
from . import glass

user32, gdi32 = glass.user32, glass.gdi32
gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT, wintypes.HANDLE, wintypes.UINT]


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT)]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]


class Recorder:
    def __init__(self, path: str | Path, overlays: Callable[[], list], fps: int = 12, width: int = 1920) -> None:
        self.path = Path(path)
        self.overlays = overlays            # the overlay's top-level widgets, asked on the GUI thread
        self.fps = fps
        self.sw, self.sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self.ow = min(width, self.sw) // 2 * 2
        self.oh = int(self.sh * self.ow / self.sw) // 2 * 2
        self.k = self.ow / self.sw
        self._layers: list[tuple[int, int, np.ndarray]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.proc: subprocess.Popen | None = None
        self.frames = 0

    def start(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if INSTALLED:
                self.proc = subprocess.Popen(
                    [str(ROOT / "encoder.exe"), str(self.path), str(self.ow), str(self.oh), str(self.fps)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                if self.proc.stdout.readline().strip() != b"ready":
                    self.stop()
                    return False
                self.proc.stdout.close()
            else:
                self.proc = subprocess.Popen(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr0",
                     "-video_size", f"{self.ow}x{self.oh}", "-use_wallclock_as_timestamps", "1", "-i", "-",
                     "-vf", "fps=24", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                     str(self.path)], stdin=subprocess.PIPE, creationflags=0x08000000)
        except OSError:
            return False
        self._thread = threading.Thread(target=self._run, daemon=True, name="recorder")
        self._thread.start()
        return True

    def snap(self) -> None:
        """GUI thread, on a timer: take the overlay's pictures as they are right now."""
        layers = []
        for w in self.overlays():
            if w is None or not w.isVisible():
                continue
            img = w.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            tw, th = max(1, round(img.width() * self.k)), max(1, round(img.height() * self.k))
            img = img.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            arr = np.frombuffer(img.constBits(), np.uint8).reshape(th, img.bytesPerLine() // 4, 4)[:, :tw].copy()
            x, y, _, _ = glass.window_rect_px(w)
            layers.append((round(x * self.k), round(y * self.k), arr))
        with self._lock:
            self._layers = layers

    def _run(self) -> None:
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        head = glass._BITMAPINFOHEADER(ctypes.sizeof(glass._BITMAPINFOHEADER), self.ow, -self.oh, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(screen, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, bmp)
        gdi32.SetStretchBltMode(mem, 4)                 # HALFTONE: averages, so small text stays readable
        gdi32.SetBrushOrgEx(mem, 0, 0, None)
        frame = np.ctypeslib.as_array((ctypes.c_ubyte * (self.ow * self.oh * 4)).from_address(bits.value)).reshape(self.oh, self.ow, 4)
        period = 1.0 / self.fps
        ci = _CURSORINFO()
        size = max(12, round(32 * self.sw / 3840 * 1.6 * self.k * 2))
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                gdi32.StretchBlt(mem, 0, 0, self.ow, self.oh, screen, 0, 0, self.sw, self.sh, glass.SRCCOPY)
                with self._lock:
                    layers = self._layers
                for x, y, arr in layers:
                    h, w = arr.shape[:2]
                    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, self.ow), min(y + h, self.oh)
                    if x1 <= x0 or y1 <= y0:
                        continue
                    src = arr[y0 - y:y1 - y, x0 - x:x1 - x]
                    dst = frame[y0:y1, x0:x1, :3]
                    inv = 255 - src[..., 3:4].astype(np.uint16)
                    dst[:] = np.minimum(src[..., :3].astype(np.uint16) + (dst.astype(np.uint16) * inv + 127) // 255, 255)
                ci.cbSize = ctypes.sizeof(_CURSORINFO)
                if user32.GetCursorInfo(ctypes.byref(ci)) and ci.flags & 1:
                    user32.DrawIconEx(mem, round(ci.ptScreenPos.x * self.k), round(ci.ptScreenPos.y * self.k), ci.hCursor,
                                      size, size, 0, None, 3)
                try:
                    self.proc.stdin.write(frame.tobytes())
                except (OSError, ValueError):
                    break
                self.frames += 1
                left = period - (time.perf_counter() - t0)
                if left > 0:
                    time.sleep(left)
        finally:
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, screen)

    def stop(self) -> bool:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if self.proc:
            if self.proc.stdout:
                self.proc.stdout.close()
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait()
            return self.proc.returncode == 0 and self.frames > 0
        return False
