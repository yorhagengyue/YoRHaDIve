"""Which image treatment lets Windows' recogniser read white text on coloured tiles?

Brings the canvas sandbox to the front, captures ONLY that window, and tries a few
treatments. Prints which of the known sandbox labels each treatment finds.
"""
import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

import mss
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from spacedive import perception as P  # noqa: E402
from spacedive.actions import Input  # noqa: E402
from spacedive.screen_ocr import ScreenReader  # noqa: E402

P.ensure_dpi_aware()
user32 = ctypes.WinDLL("user32")
LABELS = ["红色", "绿色", "蓝色", "黄色", "紫色", "橙色", "重置", "画布试验台"]
state = ROOT / "data" / "sandbox_state.json"
if state.exists():
    state.unlink()
proc = subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), str(ROOT / "tests" / "sandbox_canvas.py")])
try:
    for _ in range(80):
        if state.exists():
            break
        time.sleep(0.1)
    time.sleep(0.8)
    hwnd = next((w.hwnd for w in P.list_windows() if w.title == "画布试验台"), 0)
    if not hwnd or not Input().focus_window(hwnd):
        print("sandbox is not in front; stopping so nothing else gets captured")
        sys.exit(1)
    time.sleep(0.5)
    x, y, w, h = json.loads(state.read_text("utf-8"))["rect"]
    reader = ScreenReader()
    with mss.MSS() as grab:
        raw = grab.grab({"left": x, "top": y, "width": w, "height": h})
    img = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(raw.height, raw.width, 4).copy()

    def run(label: str, arr: np.ndarray) -> None:
        t0 = time.perf_counter()
        res = reader._recognize(arr.tobytes(), arr.shape[1], arr.shape[0])
        text = " ".join(line.text.replace(" ", "") for line in res.lines)
        found = [name for name in LABELS if name in text]
        print(f"{label:28s} {1000 * (time.perf_counter() - t0):4.0f} ms  found {len(found)}/{len(LABELS)}: {found}")
        if "--show" in sys.argv:
            print("      read:", [line.text for line in res.lines])
            from PIL import Image
            Image.fromarray(arr[..., [2, 1, 0]]).save(ROOT / "data" / "shots" / f"ocr_{label.replace(' ', '_')}.png")

    run("original", img)
    inv = img.copy()
    inv[..., :3] = 255 - inv[..., :3]
    run("inverted", inv)
    gray = (0.114 * img[..., 0] + 0.587 * img[..., 1] + 0.299 * img[..., 2]).astype(np.uint8)
    g4 = np.dstack([gray, gray, gray, np.full_like(gray, 255)])
    run("grayscale", g4)
    # saturation removed and inverted where the surroundings are dark or strongly coloured:
    mx = img[..., :3].max(axis=2).astype(np.int16)
    mn = img[..., :3].min(axis=2).astype(np.int16)
    sat = (mx - mn)
    light = np.where(sat > 60, 255 - mx, mx).astype(np.uint8)   # coloured areas become dark-on-light after flip
    l4 = np.dstack([light, light, light, np.full_like(light, 255)])
    run("flip coloured areas", l4)
    mn8 = img[..., :3].min(axis=2)
    m4 = np.dstack([mn8, mn8, mn8, np.full_like(mn8, 255)])
    run("min channel", m4)
    minv = 255 - mn8
    mi4 = np.dstack([minv, minv, minv, np.full_like(minv, 255)])
    run("min channel inverted", mi4)
finally:
    proc.terminate()
