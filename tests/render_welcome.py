"""The two pictures of the first-run window in the README, painted from the window itself: no window opens,
nobody is signed in and nothing is saved.

    python tests/render_welcome.py [folder]  ->  docs/sign-in.png, docs/first-run.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import Mock

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="1.5")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from spacedive.config import Config, DEFAULT_MODEL  # noqa: E402
from spacedive.onboarding import Welcome  # noqa: E402

FONTS = Path(os.environ["SystemRoot"]) / "Fonts"


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs"
    app = QApplication(sys.argv[:1])
    app.setStyle("windows11")                      # only now: without a real screen it crashes while the app is set up
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf", "segoeuib.ttf", "SegoeIcons.ttf"):
        QFontDatabase.addApplicationFont(str(FONTS / name))        # off the screen Qt knows no fonts of its own
    for name, state in (("sign-in", "login"), ("first-run", "ready")):
        runtime = Mock(models=(DEFAULT_MODEL, "gpt-6.1-terra"))
        runtime.supports_fast.return_value = True
        w = Welcome(Config(), runtime)
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        w._result(state, runtime.models if state == "ready" else "")
        w.resize(w.sizeHint())                   # the pretended screen is too low for it
        app.processEvents()
        picture = w.grab()
        picture.save(str(out / f"{name}.png"))
        print("wrote", f"{name}.png", f"{picture.width()}x{picture.height()}")
        w.finish()
        w.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
