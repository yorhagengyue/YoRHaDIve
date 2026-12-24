"""Makes spacedive.app for this Mac out of this checkout:

    .venv/bin/python installer/mac/build.py [--to ~/Applications]

The program is small: it starts the Python and the code of this folder, which has to stay where it is. Needed beside the
code are .venv (requirements-mac.txt), .venv-stt (requirements-stt-mac.txt) and models/ (see `MODELS`).
Built again with nothing changed in installer/mac it stays the same to the byte, and keeps what was allowed to it.
"""
from __future__ import annotations

import argparse
import filecmp
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUNDLE = "dev.spacedive.mac"
WIDGET = "Contents/Library/LoginItems/spacedive Widget.app"
VERSION = re.search(r'(?m)^VERSION = "([\d.]+)"', (HERE.parent / "build.py").read_text("utf-8"))[1]          # the one of Windows: both come out together
MODELS = ("models/silero_vad_v6.onnx", "models/x-asr/tokens.txt")
WHY = {
    "NSMicrophoneUsageDescription": "用来听你说的话。识别只在这台电脑上做，声音不上传，也不保存。",
    "NSAppleEventsUsageDescription": "用来问访达现在打开的是哪个文件夹、选中了哪些文件，好把事情做在对的地方。",
    "NSScreenCaptureUsageDescription": "用来看你要它操作的那个窗口。",
}


def info(name: str, ident: str) -> dict:
    return {"CFBundleName": name, "CFBundleDisplayName": name, "CFBundleIdentifier": ident, "CFBundleExecutable": name, "CFBundlePackageType": "APPL",
            "CFBundleIconFile": "spacedive", "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION, "CFBundleDevelopmentRegion": "zh_CN",
            "CFBundleInfoDictionaryVersion": "6.0", "LSMinimumSystemVersion": "14.0", "LSUIElement": True, "NSHighResolutionCapable": True}


def icon(out: Path) -> None:
    """The orb, as it is on the screen."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT))
    from PySide6.QtWidgets import QApplication
    from spacedive.ui.widgets import orb_pixmap
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
        for size in (16, 32, 128, 256, 512):
            for k in (1, 2):
                orb_pixmap(size * k).save(f"{folder}/icon_{size}x{size}{'@2x' if k == 2 else ''}.png")
        subprocess.run(["iconutil", "-c", "icns", "-o", str(out), folder], check=True)
    del app


def bundle(app: Path, name: str, ident: str, module: str, more: dict) -> None:
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/Resources").mkdir()
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info(name, ident) | more))
    icon(app / "Contents/Resources/spacedive.icns")
    python = (ROOT / ".venv/bin/python").resolve()
    library = python.parents[1] / f"lib/libpython{sys.version_info.major}.{sys.version_info.minor}.dylib"
    if not library.is_file():
        raise SystemExit(f"no {library}")
    text = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    subprocess.run(["clang", "-O2", "-Wall", "-Werror", "-mmacosx-version-min=14.0", "-framework", "CoreFoundation", f"-DROOT={text(ROOT)}",
                    f"-DLIBPYTHON={text(library)}", f"-DMODULE={text(module)}", "-o", str(app / "Contents/MacOS" / name), str(HERE / "launcher.c")], check=True)


def sign(app: Path) -> None:
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", str(app)], check=True, capture_output=True)


def build(app: Path, module: str = "spacedive") -> Path:
    bundle(app, "spacedive", BUNDLE, module, WHY)
    bundle(app / WIDGET, "spacedive Widget", BUNDLE + ".widget", "spacedive.widget", {})
    sign(app / WIDGET)
    sign(app)
    return app


def same(a: Path, b: Path) -> bool:
    files = lambda r: sorted(p.relative_to(r) for p in r.rglob("*") if p.is_file())  # noqa: E731
    return files(a) == files(b) and all(filecmp.cmp(a / f, b / f, shallow=False) for f in files(a))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", type=Path, default=Path.home() / "Applications")
    args = ap.parse_args()
    missing = [m for m in (*MODELS, ".venv-stt/bin/python") if not (ROOT / m).exists()]
    app = args.to.expanduser().resolve() / "spacedive.app"
    with tempfile.TemporaryDirectory() as folder:
        new = build(Path(folder) / "spacedive.app")
        if app.exists() and same(new, app):
            print(f"没有变化：{app}")
        else:
            again = app.exists()
            if again:
                if plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("CFBundleIdentifier") != BUNDLE:
                    raise SystemExit(f"{app} 不是这个程序，没有动它")
                shutil.rmtree(app)
            app.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(new, app, symlinks=True)
            print(f"做好了：{app}" + ("\n启动器变了，系统会要求重新给一次权限。" if again else ""))
    if missing:
        print("还缺（没有它们只能打字）：" + "、".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
