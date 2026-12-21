"""Turn tests/demo_lines.txt into data/test_audio/demo.wav (one spoken command per line, '@N' = pause seconds)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
lines = [ln.strip() for ln in (ROOT / "tests" / (sys.argv[1] if len(sys.argv) > 1 else "demo_lines.txt")).read_text("utf-8").splitlines() if ln.strip()]
out = ROOT / "data" / "test_audio" / (sys.argv[2] if len(sys.argv) > 2 else "demo.wav")
raise SystemExit(subprocess.call([sys.executable, str(ROOT / "tests" / "make_demo_wav.py"), str(out), "4.5", *lines]))
