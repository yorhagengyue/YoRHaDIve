"""Replay synthetic Mandarin audio and generated screens over Gemini Live.

Optional, billable test. No microphone, desktop capture, speaker or command execution.
Install websockets in the app venv for this benchmark only.
"""
import argparse
import base64
import json
import statistics
import sys
import time
import wave
from pathlib import Path

import numpy as np
from websockets.sync.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench_answers import dashboard
from bench_scenes import sheet
from localdive.answers import ANSWER_SYSTEM, pointer_detail
from localdive.config import DATA, load_env

WS = ("wss://generativelanguage.googleapis.com/ws/"
      "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
PROMPT = (ANSWER_SYSTEM + "只用普通话报答案，不复述问题。数字用阿拉伯数字，编号逐字符准确读出。"
          "遇到选中行，核对蓝色高亮背景。按时间从旧到新看图，当前以最后一张为准。"
          "红色十字图是当前鼠标附近的放大图，十字中心是指针。")


def clip(index):
    with wave.open(str(DATA / "test_e2e" / f"cmd{index:02}.wav"), "rb") as src:
        if src.getparams()[:3] != (1, 2, 16000):
            raise ValueError("expected mono PCM16 at 16 kHz")
        samples = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2")
    active = np.where(np.abs(samples.astype(float)) > 260)[0]
    start, end = max(0, active[0] - 1800), active[-1]
    return samples[start:end + 1100], (end - start) / 16000


def turn(ws, index, images):
    def send(kind, value):
        ws.send(json.dumps({"realtimeInput": {kind: value}}))

    pcm, duration = clip(index)
    send("activityStart", {})
    t0 = time.perf_counter()
    for n in range(0, len(pcm), 800):
        if n % 16000 == 0 and n // 16000 < len(images):
            send("video", {"data": images[n // 16000], "mimeType": "image/jpeg"})
        data = base64.b64encode(pcm[n:n + 800]).decode()
        send("audio", {"data": data, "mimeType": "audio/pcm;rate=16000"})
        time.sleep(max(0, t0 + min(n + 800, len(pcm)) / 16000 - time.perf_counter()))
    send("activityEnd", {})
    row = {"i": index, "heard": "", "reply": ""}
    while True:
        msg = json.loads(ws.recv(timeout=10))
        ms = round((time.perf_counter() - t0 - duration) * 1000)
        if "error" in msg or "goAway" in msg:
            raise RuntimeError("live session stopped")
        content = msg.get("serverContent", {})
        row["heard"] += content.get("inputTranscription", {}).get("text", "")
        output = content.get("outputTranscription", {}).get("text", "")
        if output:
            row["reply"] += output
            row.setdefault("first", ms)
            row["last"] = ms
        if content.get("modelTurn"):
            row.setdefault("audio", ms)
        if content.get("turnComplete"):
            row["done"] = ms
            return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=("gemini-live-1", "gemini-4-live"))
    model = parser.parse_args().model
    key = load_env().get("GEMINI_API_KEY")
    if not key:
        parser.error("GEMINI_API_KEY missing")
    now, prev = dashboard()["b64"], dashboard(True, 1080)["b64"]
    frame = sheet(2, 1440)
    dense = frame["b64"]
    cases = [[now], [now], [prev, now], [dense, pointer_detail(frame)], [dense], [dense], []]
    setup = {
        "model": "models/" + model,
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "outputAudioTranscription": {}, "inputAudioTranscription": {},
        "systemInstruction": {"parts": [{"text": PROMPT}]},
        "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
    }
    rows = []
    start = time.perf_counter()
    with connect(WS, additional_headers={"x-goog-api-key": key}, open_timeout=10, close_timeout=1,
                 compression=None) as ws:
        ws.send(json.dumps({"setup": setup}))
        if "setupComplete" not in json.loads(ws.recv(timeout=10)):
            raise RuntimeError("live setup failed")
        print("ready ms", round((time.perf_counter() - start) * 1000))
        for i, images in enumerate(cases, 1):
            row = turn(ws, i, images)
            print(row, flush=True)
            rows.append(row)
    for field in ("first", "last", "done"):
        values = [row[field] for row in rows if field in row]
        print(field, len(values), "turns, median ms", statistics.median(values) if values else None)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except Exception as exc:
        # Do not print remote status text or connection details.
        sys.exit(f"Live replay failed ({type(exc).__name__})")
