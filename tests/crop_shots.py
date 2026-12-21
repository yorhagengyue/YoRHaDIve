"""Cut regions out of stage screenshots for a closer look.  crop_shots.py NAME:x,y,w,h[:scale] ..."""
import sys
from pathlib import Path

from PIL import Image

SHOTS = Path(__file__).resolve().parents[1] / "data" / "shots"
for spec in sys.argv[1:]:
    parts = spec.split(":")
    name, box = parts[0], [int(v) for v in parts[1].split(",")]
    scale = float(parts[2]) if len(parts) > 2 else 1.0
    im = Image.open(SHOTS / f"{name}.png").crop((box[0], box[1], box[0] + box[2], box[1] + box[3]))
    if scale != 1.0:
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    out = SHOTS / f"crop_{name}_{box[0]}_{box[1]}.png"
    im.save(out)
    print(out)
