"""Exercise the actual Qt widget, project-local control pipe and assistant with a silent WAV.

Run while LocalDive is off. Does not open the microphone, call a cloud provider or execute actions.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from localdive import control
from localdive.app import MODS, parse_combo, user32
from localdive.config import Config, DATA, ROOT
from localdive.instance import request
from localdive.widget import DesktopSwitch


def hotkey_free(combo):
    mods = 0x4000
    vk = 0
    for key in parse_combo(combo):
        if key in MODS:
            mods |= MODS[key]
        else:
            vk = key
    if not vk or not user32.RegisterHotKey(None, 0x3271, mods, vk):
        return False
    user32.UnregisterHotKey(None, 0x3271)
    return True


def main():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    assert request() == "off", "Close the assistant before running this test"
    DATA.mkdir(exist_ok=True)
    cfg = Config.load()
    combos = (cfg.hotkey_open, cfg.hotkey_mode)
    assert all(map(hotkey_free, combos)), "A configured hotkey is already in use"
    children = []
    original_launch = control.launch
    popen = subprocess.Popen

    def wait(condition, timeout=18):
        deadline = time.monotonic() + timeout
        while not condition():
            app.processEvents()
            if time.monotonic() >= deadline:
                raise AssertionError(f"Timeout, status={request()}")
            time.sleep(0.03)

    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        wav = Path(folder) / "silence.wav"
        with wave.open(str(wav), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(bytes(16000 * 2 * 40))
        # Replace only the assistant's input and model for this isolated run.
        args = ["--set", "brain=local", "--set", "ollama_host=http://127.0.0.1:1",
                "--set", "scene_seconds=0", "--wav", str(wav)]
        settings = QSettings(str(Path(folder) / "position.ini"), QSettings.Format.IniFormat)

        def start_silently():
            def start(command, **kwargs):
                assert command[1:] == ["-m", "localdive", "--timings"]
                assert Path(kwargs["cwd"]) == ROOT
                process = popen(command[:3] + args, **kwargs)
                children.append(process)
                return process

            with patch.object(subprocess, "Popen", start):
                return original_launch()

        with patch.object(control, "launch", start_silently):
            widget = DesktopSwitch(settings)
            widget.show()
            app.processEvents()
            point = widget.rect().center()
            left = Qt.MouseButton.LeftButton
            try:
                assert widget.power.display == "off"
                old = widget.pos()
                QTest.mousePress(widget, left, pos=point)
                QTest.mouseMove(widget, point + QPoint(42, 32))
                QTest.mouseRelease(widget, left, pos=point)
                assert widget.pos() != old and not children, "dragging should not launch"
                previous = widget.pos()
                widget.place()
                assert previous == widget.pos()
                widget.reset_position()
                assert widget.pos() == old
                print("Drag, saved position and reset OK", flush=True)
                for i in range(2):
                    QTest.mouseClick(widget, left, pos=point)
                    QTest.mouseClick(widget, left, pos=point)
                    assert len(children) == i + 1 and widget.power.display == "starting"
                    wait(lambda: widget.power.display == "running")
                    assert request() == "running" and all(not hotkey_free(c) for c in combos)
                    duplicate = control.Switch("start")
                    assert not duplicate.controller.pending and len(children) == i + 1
                    duplicate.close()
                    assert request() == "running"
                    print("Start, repeated click and both hotkeys OK", flush=True)
                    if i == 0:
                        duplicate_process = popen([sys.executable, "-m", "localdive", *args], cwd=ROOT,
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        assert duplicate_process.wait(timeout=12) == 1, "single-instance lock failed"
                        assert request() == "running"
                        QTest.mouseClick(widget, left, pos=point)
                    else:
                        other = control.Switch("stop")
                        wait(lambda: not other.controller.pending)
                        other.close()
                    wait(lambda: widget.power.display == "off")
                    assert children[-1].wait(timeout=6) == 0
                    assert all(map(hotkey_free, combos))
                    assert not (DATA / "localdive.lock").exists() and widget.isVisible()
                    print("Shutdown, lock cleanup and hotkey release OK", flush=True)
                idle = control.Switch("stop")
                assert not idle.controller.pending and not idle.controller.error and request() == "off"
                idle.close()
                assert len(children) == 2
            finally:
                widget.close()
                if any(child.poll() is None for child in children):
                    request("stop", 900)
                    for child in children:
                        child.wait(timeout=10)


if __name__ == "__main__":
    main()
