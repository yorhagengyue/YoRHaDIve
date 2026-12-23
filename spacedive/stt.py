"""Starts the speech worker process and relays its events."""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Callable

from .config import DATA, Config

WORKER = Path(__file__).with_name("stt_worker.py")


class Stt:
    def __init__(self, cfg: Config, emit: Callable[[dict], None], wav: str = "") -> None:
        self.cfg = cfg
        self.emit = emit
        self.wav = wav
        self.proc: subprocess.Popen | None = None
        self.muted = not cfg.start_listening
        self.names: list[str] = []

    def start(self) -> None:
        if not Path(self.cfg.stt_python).exists():
            self.emit({"type": "error", "text": f"speech interpreter not found: {self.cfg.stt_python}"})
            return
        args = [self.cfg.stt_python, "-B", "-X", "utf8", "-u", str(WORKER), "--model", self.cfg.stt_model,
                "--device", self.cfg.stt_device, "--language", self.cfg.stt_language,
                "--hotwords", self.cfg.stt_hotwords, "--silence-ms", str(self.cfg.silence_ms)]
        if self.cfg.adaptive_endpoint:
            args.append("--adaptive-endpoint")
        if self.cfg.mic_device:
            args += ["--mic", self.cfg.mic_device]
        if self.wav:
            args += ["--wav", self.wav]
        if self.muted:
            args.append("--start-muted")
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            with open(DATA / "stt_stderr.log", "w", encoding="utf-8") as err:
                self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), text=True, encoding="utf-8", bufsize=1)
        except OSError:
            self.emit({"type": "error", "text": "无法启动本地语音识别。"})
            return
        if self.names:
            self._send("names " + json.dumps(self.names, ensure_ascii=False))
        threading.Thread(target=self._read, args=(self.proc,), daemon=True, name="stt-reader").start()

    def _read(self, proc) -> None:
        assert proc.stdout
        speaking = False
        for line in proc.stdout:
            if self.proc is not proc:
                break
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") in ("speech_start", "final", "dropped"):
                speaking = ev["type"] == "speech_start"
            self.emit(ev)
        if speaking:                               # it ended in the middle of a sentence: say so, or the app goes on waiting
            self.emit({"type": "dropped", "text": "", "why": "restart"})
        if self.proc is proc:
            # The pipe may reach EOF just before Windows publishes the exit code.
            code = proc.wait()
            if self.proc is proc:
                self.emit({"type": "closed", "code": code})

    def _send(self, word: str) -> None:
        if self.proc and self.proc.stdin and self.proc.poll() is None:
            try:
                self.proc.stdin.write(word + "\n")
                self.proc.stdin.flush()
            except OSError:
                pass

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        self._send("mute" if muted else "unmute")

    def set_silence(self, ms: int) -> None:
        """How long a pause ends a sentence. Takes effect on the sentence being spoken."""
        self._send(f"silence {int(ms)}")

    def set_names(self, names) -> None:
        """What the screen shows now, most likely to be said first. It helps to hear these words right.
        They are what the person has open, so they are not written to any log."""
        names = [n for n in dict.fromkeys(str(n).strip() for n in names) if 2 <= len(n) <= 24 and "\n" not in n][:200]
        if names != self.names:
            self.names = names
            self._send("names " + json.dumps(names, ensure_ascii=False))

    def restart(self) -> None:
        """For settings the worker only reads when it starts (language, microphone, model)."""
        self.close()
        self.proc = None
        self.start()

    def close(self) -> None:
        self._send("quit")
        proc = self.proc
        if proc:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            self.proc = None
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
