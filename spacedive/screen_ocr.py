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

from . import copying  # noqa: E402

TIME_LIMIT = 6.0        # seconds for one picture; a recogniser that hangs must not hang the assistant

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

    def close(self) -> None:
        """Let go of the recogniser while COM is still there. When it was left to the end of the process, its
        release came after COM had been taken down."""
        self.engine = None
        self._grab.close()
        if not self._loop.is_running():
            self._loop.close()

    def _recognize(self, bgra: bytes, w: int, h: int):
        writer = DataWriter()
        writer.write_bytes(bgra)
        bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                        BitmapAlphaMode.IGNORE)

        async def go():
            return await asyncio.wait_for(self.engine.recognize_async(bitmap), TIME_LIMIT)

        return self._loop.run_until_complete(go())

    def read(self, region: tuple[int, int, int, int] | None = None) -> list[TextHit]:
        """All text in `region` (left, top, right, bottom), or on the whole desktop. Raises when the screen
        cannot be captured or the text not be recognised: "no text" and "could not look" are two answers."""
        t0 = time.perf_counter()
        if self.engine is None:
            raise RuntimeError("the recogniser has been closed")
        whole = self._grab.monitors[0]
        if region is None:
            # screen by screen: the picture of all of them together can be larger than the recogniser takes,
            # and has empty corners when they are not the same size
            boxes = self._grab.monitors[1:] or [whole]
        else:
            l, t = max(region[0], whole["left"]), max(region[1], whole["top"])
            r = min(region[2], whole["left"] + whole["width"])
            b = min(region[3], whole["top"] + whole["height"])
            if r - l < 1 or b - t < 1:
                return []
            boxes = [{"left": l, "top": t, "width": r - l, "height": b - t}]
        hits: list[TextHit] = []
        for box in boxes:
            raw = copying.copy(self._grab, box)
            hits += self._pieces(self._recognize(bytes(raw.bgra), raw.width, raw.height), box["left"], box["top"])
        self.last_ms = (time.perf_counter() - t0) * 1000
        return hits

    def readings(self, picture):
        """All text in a cut-out (rows of BGRA pixels, a numpy array), one reading after another: the recogniser wants letters
        of 20 to 60 pixels. It misses two digits of 14, and makes nothing of a thin title of 120. So small ones are doubled,
        and large ones made smaller in a way that keeps their strokes. 2 to 15 ms each."""
        import numpy as np
        if self.engine is None:
            raise RuntimeError("the recogniser has been closed")
        light = np.median(picture[::4, ::4, 1]) > 127

        def smaller(k: int):
            grey = picture[..., :3].min(axis=2) if light else picture[..., :3].max(axis=2)
            h, w = grey.shape[0] // k, grey.shape[1] // k
            blocks = grey[:h * k, :w * k].reshape(h, k, w, k)
            grey = np.pad(blocks.min(axis=(1, 3)) if light else blocks.max(axis=(1, 3)), 16, mode="edge")
            return np.dstack([grey] * 4)

        low = picture.shape[0] < 110
        for make in ((lambda: picture.repeat(2, axis=0).repeat(2, axis=1), lambda: picture) if low else
                     (lambda: picture, lambda: smaller(3), lambda: smaller(2), lambda: smaller(4))):
            p = make()
            yield "\n".join(hit.text for hit in self._pieces(self._recognize(p.tobytes(), p.shape[1], p.shape[0]), 0, 0))

    @staticmethod
    def _pieces(result, left: int, top: int) -> list[TextHit]:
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
                    hits.append(TextHit(text, (int(left + l), int(top + t), int(left + r), int(top + b))))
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
        return hits
