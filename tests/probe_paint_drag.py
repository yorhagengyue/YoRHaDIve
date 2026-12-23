"""Does a drag draw in the real Paint, with the pencil and with a shape tool, fast and slow?
Opens Paint (this probe's own window), drags inside the canvas, counts the coloured pixels that
appeared, ends its Paint again. Prints counts only."""
import base64, io, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")
import numpy as np
from PIL import Image
from spacedive import perception as P
from spacedive.actions import Input, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MOVE
from run_real import pids_of

old = pids_of("mspaint.exe")
before = {w.hwnd for w in P.list_windows()}
subprocess.Popen(["mspaint.exe"])
h = 0
t0 = time.time()
while time.time() - t0 < 15 and not h:
    h = next((w.hwnd for w in P.list_windows() if w.hwnd not in before and w.process.lower() == "mspaint.exe"), 0)
    time.sleep(0.2)
time.sleep(2.0)
per, inp = P.Perception(), Input()
inp.focus_window(h)
time.sleep(0.5)
l, t, r, b = P.window_rect(h)


def ink() -> int:
    shot = per.screenshot(h, 2400)
    a = np.asarray(Image.open(io.BytesIO(base64.b64decode(shot["b64"]))).convert("RGB")).astype(int)
    body = a[a.shape[0] // 4:, a.shape[1] // 3: 2 * a.shape[1] // 3]
    return int((body.min(axis=2) < 120).sum())


def slow_drag(x1, y1, x2, y2, steps=30, gap=0.02, hold=0.15):
    inp.move(x1, y1)
    time.sleep(0.05)
    inp._send([inp._mouse(MOUSEEVENTF_LEFTDOWN)])
    time.sleep(hold)
    for i in range(1, steps + 1):
        inp.move(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
        inp._send([inp._mouse(MOUSEEVENTF_MOVE, 0, 0)])
        time.sleep(gap)
    time.sleep(hold)
    inp._send([inp._mouse(MOUSEEVENTF_LEFTUP)])


cx, cy = (l + r) // 2, t + (b - t) * 6 // 10
print("ink before:", ink())
snap = per.snapshot(h)
el = next((e for e in snap.elements if e.name in ("椭圆", "椭圆形", "Oval", "Ellipse")), None)
print("ellipse tool listed:", bool(el))
if el:
    inp.click(*el.center)
    time.sleep(0.5)
    order = sys.argv[1] if len(sys.argv) > 1 else "fast,fast,slow"
    x = cx - 420
    for kind in order.split(","):
        if kind == "fast":
            inp.drag(x, cy - 200, x + 200, cy + 40, restore=True)
        elif kind == "wiggle":
            inp.move(x - 4, cy - 204)
            inp._send([inp._mouse(MOUSEEVENTF_MOVE, 0, 0)])
            time.sleep(0.06)
            inp.move(x, cy - 200)
            inp._send([inp._mouse(MOUSEEVENTF_MOVE, 1, 1)])
            time.sleep(0.10)
            inp.drag(x, cy - 200, x + 200, cy + 40, restore=True)
        elif kind == "norestore":
            inp.drag(x, cy - 200, x + 200, cy + 40, restore=False)
        else:
            slow_drag(x, cy - 200, x + 200, cy + 40, *[float(v) if "." in v else int(v) for v in kind.split(":")[1:]])
        time.sleep(0.7)
        print(f"  after {kind}: {ink()}")
        x += 260
for pid in pids_of("mspaint.exe") - old:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
