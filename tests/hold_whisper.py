"""Keep the speech model loaded on the GPU, the way the running app does, until stdin closes.

Run with the whisper-env interpreter. Lets model benchmarks see the memory they will really have.
"""
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spacedive"))
os.environ.setdefault("HF_HUB_CACHE", r"D:\AI\hf-cache\hub")
import stt_worker  # noqa: E402

stt_worker.patch_cuda_path()
from faster_whisper import WhisperModel  # noqa: E402

model = WhisperModel(sys.argv[1] if len(sys.argv) > 1 else "large-v3-turbo", device="cuda",
                     compute_type="float16", local_files_only=True)
list(model.transcribe(np.zeros(16000 * 3, dtype="float32"), language="zh", beam_size=1)[0])
print("held", flush=True)
sys.stdin.read()
