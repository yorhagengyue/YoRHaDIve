"""How long does reading Excel's window take as the session goes on, and what comes back?
Starts its own Excel with an empty workbook, types a small table, reads the window every ten
seconds for a minute, ends its Excel again. Prints counts and timings only."""
import subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")
from localdive import perception as P
from localdive.actions import Input, Launcher
from localdive.config import DATA
from run_real import pids_of

old = pids_of("EXCEL.EXE")
before = {w.hwnd for w in P.list_windows()}
la = Launcher(DATA)
la.load()
la.launch("excel")
h = 0
t0 = time.time()
while time.time() - t0 < 25 and not h:
    h = next((w.hwnd for w in P.list_windows() if w.hwnd not in before and w.process.lower() == "excel.exe"), 0)
    time.sleep(0.3)
per, inp = P.Perception(), Input()
time.sleep(4)
inp.focus_window(h)
if "readstart" in sys.argv:
    s0 = per.snapshot(h)
    print("start screen read first:", len([e for e in s0.elements if not e.zone]), "elements; title", repr(P.window_title(h)))
inp.combo("esc")
time.sleep(2)
h = next((w.hwnd for w in P.list_windows() if w.hwnd not in before and w.process.lower() == "excel.exe"), h)
inp.focus_window(h)
inp.text("项目\t负责人\t进度\n界面改版\t小王\t80%\n接口联调\t小李\t60%\n测试\t小张\t30%\n")
start = time.time()
for at in (2, 14):
    while time.time() - start < at:
        time.sleep(0.2)
    fg = P.user32.GetForegroundWindow()
    tops = [(w.hwnd, P.window_class(w.hwnd), P.window_rect(w.hwnd)) for w in P.list_windows() if w.process.lower() == "excel.exe"]
    print(f"t+{at}s  foreground is our Excel window: {fg == h}; Excel top-level windows: {[(c, r[2] - r[0], r[3] - r[1]) for _, c, r in tops]}")
    print("   companions:", [(P.window_class(c), P.window_rect(c)[2] - P.window_rect(c)[0], P.window_rect(c)[3] - P.window_rect(c)[1]) for c in per._companions(fg)])
    t = time.perf_counter()
    snap = per.snapshot(fg)
    names = [e.name for e in snap.elements if not e.zone]
    print(f"   read in {time.perf_counter() - t:.2f}s, {len(names)} elements, name box {'yes' if any('Name Box' in n for n in names) else 'no'}; first: {names[:14]}")
    if at == 2:
        inp.click(700, 900)          # a click in the sheet, as a tap would do
        inp.text("50%\n")
for pid in pids_of("EXCEL.EXE") - old:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
