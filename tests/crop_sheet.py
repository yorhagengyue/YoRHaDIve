"""Cut tiles out of data/panel_states.png at full size, side by side, for a close look.
    python tests/crop_sheet.py OUT.png N [N ...]      (tile numbers as printed on the sheet)
"""
import sys
from pathlib import Path
from PIL import Image
ROOT = Path(__file__).resolve().parents[1]
im = Image.open(ROOT / "data" / "panel_states.png")
cols, cw, ch = 3, im.width // 3, round(250 * im.width / 3 / 780)
nums = [int(a) for a in sys.argv[2:]]
out = Image.new("RGB", (cw * min(len(nums), 2), ch * ((len(nums) + 1) // 2)))
for k, n in enumerate(nums):
    i = n - 1
    out.paste(im.crop(((i % cols) * cw, (i // cols) * ch, (i % cols + 1) * cw, (i // cols + 1) * ch)), ((k % 2) * cw, (k // 2) * ch))
out.save(ROOT / "data" / sys.argv[1])
print(out.size)
