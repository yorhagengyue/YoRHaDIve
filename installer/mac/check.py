"""Looks at a finished spacedive.app without the screen, the microphone, a network or an account:

    python3 installer/mac/check.py PATH/spacedive.app [--here]

It is copied into a folder with Chinese and a space in its name first (--here: it lies in one already), and is run from there with an empty home."""
from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

INSIDE = r'''
import os, subprocess, sys
from pathlib import Path
app = Path(os.environ["SPACEDIVE_APP"]).resolve()
from PySide6.QtWidgets import QApplication
qt = QApplication([])
from spacedive import app as a, codex, config, control, desk, onboarding, permissions, screen_ocr, stt_worker, widget
import mss, numpy, onnxruntime, sherpa_onnx, sounddevice, PIL.Image, Vision
from PySide6.QtNetwork import QSslSocket
inside = lambda p: Path(p).resolve().is_relative_to(app)
assert not [p for p in sys.path if p and not inside(p)], sys.path
out = [m for m, v in list(sys.modules.items()) if getattr(v, "__file__", None) and not inside(v.__file__)]
assert not out, out
assert config.INSTALLED and config.DATA.is_relative_to(Path.home()) and not inside(config.DATA)
cfg = config.Config()
assert inside(cfg.stt_model) and (Path(cfg.stt_model) / "tokens.txt").is_file() and inside(cfg.stt_python) and inside(config.GUI_PYTHON)
exe = codex.executable()
assert inside(exe), exe
assert "0.179.0" in subprocess.check_output([exe, "--version"], text=True, timeout=20)
assert QSslSocket.availableBackends()
print("\n@imports, paths, settings and Codex: all from inside of it")
'''


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("app", type=Path)
    ap.add_argument("--here", action="store_true")
    o = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="spacedive-检 查-") as t:
        tmp, app = Path(t), o.app.resolve()
        if not o.here:
            app = tmp / "换个 名字/spacedive.app"
            app.parent.mkdir()
            subprocess.run(["cp", "-cR", str(o.app.resolve()), str(app)], check=True)          # -c: takes no room
        res, home = app / "Contents/Resources", tmp / "home"
        home.mkdir()
        env = {"HOME": str(home), "SPACEDIVE_APP": str(app), "QT_QPA_PLATFORM": "offscreen", "PATH": f"{res / 'codex'}:/usr/bin:/bin", "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        state = lambda: sorted((str(p), p.lstat().st_size, p.lstat().st_mtime) for p in app.rglob("*"))  # noqa: E731
        before = state()

        def run(args, **kw) -> str:
            r = subprocess.run(args, cwd=res / "app", env=env, capture_output=True, text=True, timeout=90, stdin=subprocess.DEVNULL, **kw)
            if r.returncode:
                raise SystemExit(f"{args[0]}: {r.stdout[-800:]}{r.stderr[-1500:]}")
            return r.stdout + r.stderr

        def program() -> str:
            return run([".venv/bin/python", "-B", "-E", "-s", "-X", "utf8", "-c", INSIDE]).split("\n@", 1)[1].splitlines()[0]

        def speech() -> str:
            aiff, wav = tmp / "a.aiff", tmp / "a.wav"
            run(["/usr/bin/say", "-v", "Tingting", "-o", str(aiff), "新建一个文件夹，名字叫合同"])
            run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)])
            got = run([".venv-stt/bin/python", "-B", "-X", "utf8", "-u", "spacedive/stt_worker.py", "--model", "models/x-asr", "--device", "cpu", "--language", "zh", "--wav", str(wav), "--adaptive-endpoint"])
            final = [line for line in got.splitlines() if '"final"' in line]
            assert final and "合同" in final[-1], got[-600:]
            return "speech from a file: " + final[-1][:70]

        def seal() -> str:
            run(["codesign", "--verify", "--deep", "--strict", str(app)])
            info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
            assert all(k in info for k in ("NSMicrophoneUsageDescription", "NSAppleEventsUsageDescription", "NSScreenCaptureUsageDescription"))
            for p in (app, res / "python/bin/python3.12"):
                rights = run(["codesign", "-d", "--entitlements", "-", "--xml", str(p)])
                assert "device.audio-input" in rights and "automation.apple-events" in rights, p
            assert "TeamIdentifier=2DC432GLL2" in run(["codesign", "-dv", str(res / "codex/codex")])
            return "seal, usage texts and entitlements are there; Codex has the signature of OpenAI"

        def licences() -> str:
            """Each package has its text with it, or its project is named in the notices, which say where the text is."""
            texts, packages = res / "licenses", sorted((res / "python/lib/python3.12/site-packages").glob("*.dist-info"))
            notices = (texts / "NOTICES.md").read_text(encoding="utf-8").lower()
            named = {"pyobjc": "pyobjc_framework_cocoa-", "pyside6": "LGPL-3.0", "shiboken6": "LGPL-3.0", "sherpa_onnx_core": "sherpa_onnx-", "onnxruntime": "ThirdPartyNotices.txt"}
            for d in packages:
                if not [f for f in d.rglob("*") if f.is_file() and f.name.upper().startswith(("LICENSE", "COPYING"))]:
                    where = [v for k, v in named.items() if d.name.startswith(k)]
                    assert where and where[0].lower() in notices, f"no licence for {d.name}"
            for name in ("Codex-LICENSE.txt", "Codex-NOTICE.txt", "Ratatui.txt", "X-ASR.txt", "Silero-VAD.txt", "faster-whisper.txt", "PortAudio.txt", "LGPL-3.0.txt", "GPL-3.0.txt", "Python-libraries.rst"):
                assert (texts / name).stat().st_size > 200 and name.lower() in notices, name
            assert (res / "python/lib/python3.12/LICENSE.txt").is_file() and (res / "python/lib/python3.12/site-packages/onnxruntime/ThirdPartyNotices.txt").is_file()
            assert {p.name for p in (res / "python").rglob("Qt*.framework")} <= {f"Qt{n}.framework" for n in ("Core", "DBus", "Gui", "Network", "Widgets")}, "more of Qt than the source archive has"
            return f"licences: {len(packages)} packages, the models, Codex, Python and Qt"

        with ThreadPoolExecutor(4) as pool:
            for line in pool.map(lambda f: f(), (program, speech, seal, licences)):
                print(line)
        assert state() == before, "it writes into itself, which breaks its signature"
        run(["codesign", "--verify", "--deep", "--strict", str(app)])
        print("nothing was written into it")


if __name__ == "__main__":
    main()
