"""Read every piece of text visible on the screen, with the recogniser built into macOS (Vision). Nothing leaves the machine."""
from __future__ import annotations

import time
from dataclasses import dataclass

import objc
import Quartz
import Vision


@dataclass
class TextHit:
    text: str
    rect: tuple[int, int, int, int]      # left, top, right, bottom in screen points


class ScreenReader:
    def __init__(self, language: str = "") -> None:
        self.languages = [language or "zh-Hans", "en-US"]
        self.last_ms = 0.0

    def close(self) -> None:
        self.languages = []

    def _recognize(self, image, left: float, top: float, width: float, height: float) -> list[TextHit]:
        """`image` covers that rectangle of the screen. Two labels in one line come as two pieces."""
        if not self.languages:
            raise RuntimeError("the recogniser has been closed")
        with objc.autorelease_pool():
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLanguages_(self.languages)
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setUsesLanguageCorrection_(False)         # a name is to be read as it stands there
            handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None)
            ok, error = handler.performRequests_error_([request], None)
            if not ok:
                raise RuntimeError(str(error) if error else "the text could not be recognised")
            hits = []
            for seen in request.results() or ():
                best = seen.topCandidates_(1)
                text = best[0].string().strip() if best else ""
                if text:
                    b = seen.boundingBox()       # in parts of the picture, from its lower left corner
                    x, y = left + b.origin.x * width, top + (1 - b.origin.y - b.size.height) * height
                    hits.append(TextHit(text, (int(x), int(y), int(x + b.size.width * width), int(y + b.size.height * height))))
            return hits

    def read(self, region: tuple[int, int, int, int] | None = None) -> list[TextHit]:
        """All text in `region` (left, top, right, bottom), or on every screen. Raises when the screen cannot be captured."""
        t0 = time.perf_counter()
        _, displays, n = Quartz.CGGetActiveDisplayList(16, None, None)
        bounds = [Quartz.CGDisplayBounds(d) for d in displays[:n]]
        screens = [(b.origin.x, b.origin.y, b.origin.x + b.size.width, b.origin.y + b.size.height) for b in bounds]
        if region is not None:
            screens = [(max(region[0], l), max(region[1], t), min(region[2], r), min(region[3], b)) for l, t, r, b in screens]
        hits: list[TextHit] = []
        for l, t, r, b in screens:
            if r - l < 1 or b - t < 1:
                continue
            image = Quartz.CGWindowListCreateImage(Quartz.CGRectMake(l, t, r - l, b - t), Quartz.kCGWindowListOptionOnScreenOnly,
                                                   Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault)
            if image is None:
                raise RuntimeError("the screen cannot be captured (is screen recording allowed?)")
            hits += self._recognize(image, l, t, r - l, b - t)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return hits

    def in_picture(self, pixels, rect: tuple[int, int, int, int]) -> list[TextHit]:
        """All text in the picture of a window that stands at `rect` on the screen."""
        t0 = time.perf_counter()
        hits = self._recognize(self._image(pixels), rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
        self.last_ms = (time.perf_counter() - t0) * 1000
        return hits

    @staticmethod
    def _image(p):
        h, w = p.shape[:2]
        return Quartz.CGImageCreate(w, h, 8, 32, 4 * w, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaNoneSkipFirst | Quartz.kCGBitmapByteOrder32Little,
                                    Quartz.CGDataProviderCreateWithCFData(p.tobytes()), None, False, Quartz.kCGRenderingIntentDefault)

    def readings(self, picture):
        """All text in a cut-out (rows of BGRA pixels, a numpy array), as it is and, when it is small, at twice the size."""
        for k in (2, 1) if picture.shape[0] < 110 else (1,):
            p = picture.repeat(k, axis=0).repeat(k, axis=1).copy()
            h, w = p.shape[:2]
            yield "\n".join(hit.text for hit in self._recognize(self._image(p), 0, 0, w, h))
