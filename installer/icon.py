"""Render the actual desktop orb as a multi-resolution Windows icon."""
from pathlib import Path
import struct
import sys

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from localdive.config import INSTALLED
from localdive.ui.widgets import orb_pixmap

if not INSTALLED:
    raise RuntimeError("Use the staged interpreter")
app = QApplication([])
sizes = (16, 24, 32, 48, 64, 128, 256)
directory = struct.pack("<HHH", 0, 1, len(sizes))
data = b""
for size in sizes:
    img = orb_pixmap(size).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    pixels = bytes(img.constBits())
    stride = size * 4
    bgr = b"".join(pixels[i:i+stride] for i in range(len(pixels)-stride, -1, -stride))
    mask = bytes(((size + 31) // 32) * 4 * size)
    dib = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(bgr), 0, 0, 0, 0) + bgr + mask
    directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                             len(dib), 6 + 16 * len(sizes) + len(data))
    data += dib
Path(sys.argv[1]).write_bytes(directory + data)
