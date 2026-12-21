"""Build one wav of spoken commands with pauses between them, using the Windows built-in voice.

    python tests/make_demo_wav.py out.wav GAP_SECONDS "第一句" "第二句" ...
    a line written as "@6" changes the pause that follows the previous sentence to 6 seconds
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import wave
from pathlib import Path

PS = r"""
param([string]$Text, [string]$Out)
Add-Type -AssemblyName System.Speech
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1
if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }
$s.SetOutputToWaveFile($Out, $fmt)
$s.Speak([IO.File]::ReadAllText($Text, [Text.Encoding]::UTF8))
$s.Dispose()
"""


def main() -> int:
    out, gap = Path(sys.argv[1]), float(sys.argv[2])
    lines = sys.argv[3:]
    tmp = Path(tempfile.mkdtemp(prefix="demo_wav_"))
    script = tmp / "say.ps1"
    script.write_text(PS, "ascii")
    frames = bytearray(b"\x00\x00" * int(16000 * 1.0))
    i = 0
    for line in lines:
        if line.startswith("@"):
            if i:   # replace the pause just appended with a custom one
                del frames[-int(16000 * gap) * 2:]
            frames += b"\x00\x00" * int(16000 * float(line[1:]))   # before the first sentence: extra lead-in
            continue
        i += 1
        txt, wav = tmp / f"{i}.txt", tmp / f"{i}.wav"
        txt.write_text(line, "utf-8")
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                        "-Text", str(txt), "-Out", str(wav)], check=True, creationflags=0x08000000)
        with wave.open(str(wav), "rb") as w:
            frames += w.readframes(w.getnframes())
        frames += b"\x00\x00" * int(16000 * gap)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(frames))
    print(out, f"{len(frames) / 32000:.1f}s", f"{i} sentences")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
