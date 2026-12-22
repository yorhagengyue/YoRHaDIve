"""Create the companion Qt library sources archive for GitHub Releases."""
from __future__ import annotations

import argparse
from pathlib import Path
from zipfile import ZipFile

import build

SOURCES = {
    "qtbase-everywhere-src-6.12.1.tar.xz": {
        "url": "https://download.qt.io/archive/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz",
        "sha256": "cd837bb9fd631e20439a04eaa0c2f252f19ad92fdf5adf10229d0fbc2fab2d53",
    },
    "pyside-setup-everywhere-src-6.12.1.tar.xz": {
        "url": ("https://download.qt.io/official_releases/QtForPython/pyside6/"
                "PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz"),
        "sha256": "0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300",
    },
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    for folder in (args.cache, args.out):
        folder.mkdir(parents=True, exist_ok=True)
    build.ASSETS.update(SOURCES)
    archive = args.out / "YoRHaDIve-ThirdParty-QtSource-6.12.1.zip"
    with ZipFile(archive, "w") as z:
        for name in SOURCES:
            _, path = build.acquire(args.cache, name)
            z.write(path, name)
        for name in ("LGPL-3.0.txt", "GPL-3.0.txt"):
            _, path = build.acquire(args.cache, name)
            z.write(path, name)
        z.write(build.HERE / "NOTICES.md", "NOTICES.md")
    print(build.sha(archive), archive.name)


if __name__ == "__main__":
    main()
