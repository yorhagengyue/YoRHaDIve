"""Read every piece of text visible on the screen, with the recogniser built into Windows.

This is what lets the agent work outside the one window whose controls it can list: other
windows, desktop icons, and apps that draw their own interface (games, chat apps, canvases)
all show text, and any text that can be read can be clicked. Nothing is downloaded and
nothing leaves the machine. Must be used from one thread.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

# the Windows Runtime bindings live in a short folder: their file names are too long for the
# deep project path under Windows' 260-character limit
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "w"))

import mss  # noqa: E402
from winrt.windows.globalization import Language  # noqa: E402
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap  # noqa: E402
from winrt.windows.media.ocr import OcrEngine  # noqa: E402
from winrt.windows.storage.streams import DataWriter  # noqa: E402

_CJK = r"\u3400-\u9fff\u3000-\u303f\uff00-\uffef"
_between_cjk = re.compile(f"(?<=[{_CJK}]) (?=[{_CJK}])")


@dataclass
class TextHit:
    text: str
    rect: tuple[int, int, int, int]      # left, top, right, bottom in screen pixels


class ScreenReader:
    def __init__(self, language: str = "") -> None:
        langs = [l.language_tag for l in OcrEngine.available_recognizer_languages]
        tag = language if language in langs else next((l for l in langs if l.startswith("zh")), langs[0] if langs else "")
        if not tag:
            raise RuntimeError("Windows has no text-recognition language installed")
        self.engine = OcrEngine.try_create_from_language(Language(tag))
        self.language = tag
        self._grab = mss.MSS()
        self._loop = asyncio.new_event_loop()
        self.last_ms = 0.0

    def _recognize(self, bgra: bytes, w: int, h: int):
        writer = DataWriter()
        writer.write_bytes(bgra)
        bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                        BitmapAlphaMode.IGNORE)

        async def go():
            return await self.engine.recognize_async(bitmap)

        return self._loop.run_until_complete(go())

    def read(self, region: tuple[int, int, int, int] | None = None) -> list[TextHit]:
        """All text in `region` (left, top, right, bottom), or on the whole desktop across monitors."""
        t0 = time.perf_counter()
        if region is None:
            mon = self._grab.monitors[0]
            box = {"left": mon["left"], "top": mon["top"], "width": mon["width"], "height": mon["height"]}
        else:
            box = {"left": region[0], "top": region[1], "width": max(1, region[2] - region[0]),
                   "height": max(1, region[3] - region[1])}
        raw = self._grab.grab(box)
        result = self._recognize(bytes(raw.bgra), raw.width, raw.height)
        hits: list[TextHit] = []
        for line in result.lines:
            # one recognised "line" can run across several unrelated labels in a row of buttons:
            # cut it wherever the gap between neighbours is wider than the text is tall
            seg: list = []

            def flush() -> None:
                if not seg:
                    return
                text = _between_cjk.sub("", " ".join(w.text for w in seg)).strip()
                l = min(w.bounding_rect.x for w in seg)
                t = min(w.bounding_rect.y for w in seg)
                r = max(w.bounding_rect.x + w.bounding_rect.width for w in seg)
                b = max(w.bounding_rect.y + w.bounding_rect.height for w in seg)
                if text:
                    hits.append(TextHit(text, (int(box["left"] + l), int(box["top"] + t),
                                               int(box["left"] + r), int(box["top"] + b))))
                seg.clear()

            prev = None
            for word in line.words:
                rc = word.bounding_rect
                if prev is not None:
                    gap = rc.x - (prev.x + prev.width)
                    if gap > max(rc.height, prev.height) * 0.9:
                        flush()
                seg.append(word)
                prev = rc
            flush()
        self.last_ms = (time.perf_counter() - t0) * 1000
        return hits
