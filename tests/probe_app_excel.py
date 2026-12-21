"""Is reading Excel slow while the app's overlay is up, and is it the recorder or the overlay?
Runs the real app on a two-sentence script, with or without its recorder, and reports how long the
second sentence waited before the model was first asked (that wait is the window being read).
    python tests/probe_app_excel.py [record] [key=value ...]
"""
import json, subprocess, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
sys.stdout.reconfigure(encoding="utf-8")
from run_real import pids_of

script = ROOT / "data" / "_probe_script.txt"
script.write_text("3.0\tvoice\t打开 Excel 新建一个空白工作簿，第一行写 项目、负责人、进度，下面填三行：界面改版 小王 80%，接口联调 小李 60%，测试 小张 30%\n"
                  "2.0\tvoice@idle\t把小张的进度改成 50%\n2.0\tvoice@idle\t把小王的进度改成 90%\n2.0\tvoice@idle\t你现在是什么设置\n2.0\tquit\t\n", "utf-8")
old = pids_of("EXCEL.EXE")
args = [str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "localdive", "--no-stt", "--log", "--script", str(script)]
if "record" in sys.argv[1:]:
    args += ["--record", str(ROOT / "data" / "recordings" / "_probe.mp4")]
args += [f"--set={a}" for a in sys.argv[1:] if "=" in a]
import os
err = open(ROOT / "data" / "_probe_err.txt", "w", encoding="utf-8")
app = subprocess.Popen(args, cwd=ROOT, stderr=err, env={**os.environ, "LD_TRACE_UIA": "1"})
try:
    app.wait(timeout=75)
except subprocess.TimeoutExpired:
    app.kill()
    print("the app did not finish in 75 s")
for pid in pids_of("EXCEL.EXE") - old:
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
rows = [json.loads(x) for x in open(ROOT / "data" / "session.log", encoding="utf-8")]
start = max(i for i, r in enumerate(rows) if r.get("type") == "ready")
t0, task_at = rows[start]["t"], None
for r in rows[start:]:
    k, t = r.get("type"), r["t"] - t0
    if k == "task":
        task_at = t
    elif k == "thinking" and task_at is not None:
        print(f"  asked at {task_at:5.1f}s, model first asked {t - task_at:5.1f}s later")
        task_at = None
    elif k == "task_done" and r.get("path") != "settings":
        print(f"  done: {r.get('ms', 0) / 1000:5.1f}s  read {r.get('ms_snap', 0) / 1000:4.1f}s  model {r.get('ms_model', 0) / 1000:4.1f}s  act {r.get('ms_exec', 0) / 1000:4.1f}s  {r.get('steps')} steps")
