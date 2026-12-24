"""Copies of the screen that nobody feels. While Windows makes one, nothing else is drawn, and a copy of a whole 4K screen is one long
stop: 50 ms on a laptop with two graphics chips, every time, and whoever moves the mouse sees it. In six pieces with a breath between
them it takes as long, and nothing stood still for more than 20 ms (measured there)."""
from __future__ import annotations

import time

PIECE = 1_400_000       # pixels
BREATH = 0.004


def copy(grab, box: dict):
    """What `grab.grab(box)` gives (mss)."""
    w, h = box["width"], box["height"]
    n = -(-w * h // PIECE)
    if n < 2:
        return grab.grab(box)
    rows, raw = -(-h // n), bytearray()
    for y in range(0, h, rows):
        if y:
            time.sleep(BREATH)
        raw += grab.grab({"left": box["left"], "top": box["top"] + y, "width": w, "height": min(rows, h - y)}).raw
    return grab.cls_image(raw, box)
