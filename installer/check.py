"""Smoke-test an installed or staged copy with its private runtime and an empty profile."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--wav", type=Path, help="Optional 16 kHz mono 16-bit speech fixture")
    args = ap.parse_args()
    exe = Path(sys.executable).resolve()
    root = exe.parents[1]
    if not (root / "runtime/python313._pth").is_file() or not (root / "spacedive.exe").is_file():
        ap.error("Run with <install folder>\\runtime\\python.exe -B -X utf8")
    # The official CLI does not create its helper aliases under the system temp tree.
    profiles = Path(os.environ["LOCALAPPDATA"])
    profiles.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix="spacedive-test-", dir=profiles) as tmp:
        base = Path(tmp)
        account = base / "clean"
        account.mkdir()
        system = Path(os.environ["SystemRoot"])
        os.environ.update(LOCALAPPDATA=str(base), CODEX_HOME=str(account), QT_QPA_PLATFORM="offscreen",
                          PATH=f"{system / 'System32'};{system}")
        from PySide6.QtCore import QCoreApplication
        from spacedive.config import BUNDLED_CODEX, DATA, INSTALLED, Config
        from spacedive.instance import request
        from spacedive import app, onboarding, screen_ocr, widget
        import sounddevice

        assert INSTALLED and DATA.is_relative_to(base)
        assert all(Path(p).is_relative_to(root) for p in sys.path)
        assert app.App and onboarding.Welcome and widget.DesktopSwitch and screen_ocr.ScreenReader
        assert sounddevice.InputStream
        version = subprocess.check_output([str(BUNDLED_CODEX), "--version"], text=True, timeout=12)
        assert "0.179.0" in version
        q = QCoreApplication([])
        cfg = Config()
        assert cfg.stt_device == "cpu" and (Path(cfg.stt_model) / "tokens.txt").is_file()
        assert cfg.stt_python == str(exe) and cfg.codex_model == "gpt-6.3-astra" and cfg.codex_fast

        def wait_for(want, *, switch=False):
            until = time.monotonic() + 20
            while time.monotonic() < until:
                actual = request(widget=switch, timeout=400)
                if actual == want:
                    return
                q.processEvents()
                time.sleep(0.1)
            raise TimeoutError(f"Expected {want}, received {actual}")

        if request(widget=True) != "off" or request() != "off":
            raise RuntimeError("Close this copy of the widget and app before the isolated startup test.")
        launcher = str(root / "spacedive.exe")
        # The entrance for agents: it answers without a login and a microphone, and it goes when this copy is to be replaced
        with subprocess.Popen([launcher, "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8", cwd=base) as hands:
            for at, method in enumerate(("initialize", "tools/list")):
                hands.stdin.write(json.dumps({"jsonrpc": "2.0", "id": at, "method": method, "params": {"protocolVersion": "2025-11-25"}}) + "\n")
                hands.stdin.flush()
                got = json.loads(hands.stdout.readline())["result"]
            tools = {t["name"] for t in got["tools"]}
            assert {"look", "do"} <= tools
            if (root / "core-version.txt").is_file():
                assert {"excel_preview", "write_text", "excel_info", "observe", "workflow", "status", "cancel"} <= tools
                hands.stdin.close()
            else:
                subprocess.run([str(exe), "-B", "-X", "utf8", "-m", "spacedive.shutdown"], timeout=45, check=True)
            assert hands.wait(10) == 0
        try:
            subprocess.run([launcher, "--widget"], check=True, timeout=10)
            wait_for("running", switch=True)
            assert request() == "off"
            subprocess.run([launcher], check=True, timeout=10)
            wait_for("setup")
            subprocess.run([launcher], check=True, timeout=10)
            time.sleep(1)
            wait_for("setup")
            assert not (DATA / "stt_stderr.log").exists()
            assert not (DATA.parent / "config.json").exists()
        finally:
            subprocess.run([str(exe), "-B", "-X", "utf8", "-m", "spacedive.shutdown"], timeout=45, check=True)
        wait_for("off", switch=True)
        wait_for("off")
        if args.wav:
            result = subprocess.run([str(exe), "-B", "-X", "utf8", "-m", "spacedive.stt_worker",
                                     "--model", cfg.stt_model, "--device", "cpu", "--language", "zh",
                                     "--wav", str(args.wav.resolve()), "--adaptive-endpoint"],
                                    check=True, capture_output=True, input=b"", timeout=90)
            events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith(b"{")]
            assert any(e["type"] == "final" and e["text"] for e in events)
            print("Speech fixture transcribed")
        print("Entrance for agents, runtime, bundled Codex, UI imports, widget-only launch, setup, duplicate launch and shutdown passed")


if __name__ == "__main__":
    main()
