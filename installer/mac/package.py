"""Builds the Mac program that can be given to others, and its disk image, from a clean allowlist. See README.md in this folder.

    python3.12 installer/mac/package.py --cache CACHE --out OUT [--app-only | --quick] [--sign "Developer ID Application: ..." --notary PROFILE]

Everything it needs is inside of the .app: Python, the packages, the speech model, Codex. What is downloaded is pinned in assets.json, ../assets.json and
macos-arm64.lock. Without --sign it gets an ad-hoc signature, which macOS makes everybody confirm by hand."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

import build as B

HERE, ROOT = B.HERE, B.ROOT
VERSION = B.VERSION
DMG = "spacedive-mac-arm64.dmg"                              # always the same, for the link to the latest one. The version is in the program and in the name of the volume
COMMON = json.loads((HERE.parent / "assets.json").read_text("utf-8"))
OWN = json.loads((HERE / "assets.json").read_text("utf-8"))
PYTHON, CODEX, _ = OWN
ASSETS = OWN | {k: v for k, v in COMMON.items() if k == "x-asr.tar.bz2" or "dest" in v}
MACHO = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}
QT = ("QtCore", "QtGui", "QtNetwork", "QtWidgets", "QtDBus")          # the last is needed by QtGui
PLUGINS = ("platforms/libqcocoa.dylib", "platforms/libqoffscreen.dylib", "styles/libqmacstyle.dylib", "imageformats/libqjpeg.dylib", "imageformats/libqico.dylib",
           "tls/libqsecuretransportbackend.dylib")
NOT_OF_PYTHON = {"test", "tests", "idlelib", "tkinter", "turtledemo", "lib2to3", "ensurepip", "pydoc_data", "venv", "config-3.12-darwin", "site-packages", "__pycache__"}


def sha(path: Path) -> str:
    with open(path, "rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def acquire(cache: Path, name: str) -> tuple[str, Path]:
    path, spec = cache / name, ASSETS[name]
    if not path.is_file():
        print("Downloading", name, flush=True)
        tmp = path.with_suffix(path.suffix + ".part")
        with urlopen(Request(spec["url"], headers={"User-Agent": f"spacedive-build/{VERSION}"}), timeout=180) as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        tmp.replace(path)
    if sha(path) != spec["sha256"]:
        raise SystemExit(f"Not the file it should be: {path}")
    return name, path


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        dst.symlink_to(os.readlink(src))
    else:
        shutil.copy2(src, dst)


def wanted(rel: Path) -> bool:
    """Of the packages: what runs, and their licences."""
    top, name = rel.parts[0], rel.name
    if set(rel.parts) & {"__pycache__", "test", "tests", "_tests", "testing", "testing_data", "benchmarks", "__pyinstaller", "include"} or top in {"bin", "PyObjCTest"}:
        return False
    if top.endswith(".dist-info"):
        return name in {"METADATA", "WHEEL"} or "licenses" in rel.parts or name.startswith(("LICENSE", "NOTICE", "COPYING"))
    if top == "PySide6":
        if rel.parts[1] == "Qt":
            inner = "/".join(rel.parts[2:])
            return inner.startswith(tuple(f"lib/{q}.framework/" for q in QT)) and "Headers" not in rel.parts or inner.startswith("plugins/") and inner[8:] in PLUGINS
        return "support" in rel.parts and rel.suffix == ".py" or name in {"__init__.py", "_config.py", "_git_pyside_version.py", *(f"{q}.abi3.so" for q in QT[:4])} or name.startswith("libpyside6.")
    if top == "shiboken6":
        return rel.suffix in {".py", ".so", ".dylib"}
    if name.startswith("libsherpa-onnx-c"):                  # for programs in C: ours does not load them
        return False
    if top == "onnxruntime" and len(rel.parts) > 2 and rel.parts[1] != "capi":
        return False
    return rel.suffix in {".py", ".so", ".dylib", ".txt", ".json", ".bridgesupport"} or name.startswith(("LICENSE", "COPYING", "NOTICE", "ThirdParty"))


def binaries(folder: Path) -> list[Path]:
    """Deepest first: what lies inside is signed before what it lies in."""
    found = []
    for p in folder.rglob("*"):
        if p.is_file() and not p.is_symlink():
            with open(p, "rb") as fd:
                if fd.read(4) in MACHO:
                    found.append(p)
    return sorted(found, key=lambda p: -len(p.parts))


def launcher(out: Path, module: str) -> None:
    subprocess.run(["clang", "-O2", "-Wall", "-Werror", "-arch", "arm64", "-mmacosx-version-min=14.0", "-framework", "CoreFoundation", "-DSTANDALONE", f'-DMODULE="{module}"',
                    "-o", str(out), str(HERE / "launcher.c")], check=True)


def shell(app: Path, name: str, ident: str, module: str, more: dict) -> None:
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/Resources").mkdir()
    info = B.info(name, ident) | {"CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION, "LSArchitecturePriority": ["arm64"], "LSRequiresNativeExecution": True}
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info | more))
    B.icon(app / "Contents/Resources/spacedive.icns")
    launcher(app / "Contents/MacOS" / name, module)


def stage(cache: Path, tmp: Path, app: Path) -> None:
    with ThreadPoolExecutor(6) as pool:
        assets = dict(pool.map(lambda n: acquire(cache, n), ASSETS))
    shell(app, "spacedive", B.BUNDLE, "spacedive", B.WHY)
    shell(app / B.WIDGET, "spacedive Widget", B.BUNDLE + ".widget", "spacedive.widget", {})
    res = app / "Contents/Resources"
    root, python = res / "app", res / "python"               # the same tree as a checkout has, so that the code finds all where it looks for it

    with tarfile.open(assets[PYTHON]) as tf:
        tf.extractall(tmp, filter="data")
    lib = "lib/python3.12"
    for p in (tmp / "python").rglob("*"):
        rel = p.relative_to(tmp / "python")
        if p.is_dir() and not p.is_symlink():
            continue
        inner = rel.relative_to(lib).parts if rel.is_relative_to(lib) else ()
        if inner and not set(inner) & NOT_OF_PYTHON and p.suffix != ".a" and "tkinter" not in p.name or str(rel) in {"bin/python3.12", "lib/libpython3.12.dylib"}:
            copy(p, python / rel)
    shutil.rmtree(tmp / "python")

    wheels = tmp / "wheels"
    subprocess.run(["uv", "pip", "install", "-q", "--target", str(wheels), "--python-platform", "aarch64-apple-darwin", "--python-version", "3.12", "--no-deps", "--only-binary", ":all:",
                    "--link-mode", "copy", "--require-hashes", "-r", str(HERE / "macos-arm64.lock")], check=True, env=os.environ | {"MACOSX_DEPLOYMENT_TARGET": "14.0"})
    for p in wheels.rglob("*"):
        rel = p.relative_to(wheels)
        if (p.is_file() or p.is_symlink()) and wanted(rel):
            copy(p, python / lib / "site-packages" / rel)
    shutil.rmtree(wheels)

    for name in subprocess.check_output(["git", "ls-files", "-z", "--", "spacedive"], cwd=ROOT, text=True).split("\0"):
        if name.endswith((".py", ".vocab")):
            copy(ROOT / name, root / name)
    for env in (".venv", ".venv-stt"):
        (root / env / "bin").mkdir(parents=True)
        (root / env / "bin/python").symlink_to("../../../python/bin/python3.12")
    with tarfile.open(assets["x-asr.tar.bz2"]) as tf:
        (root / "models/x-asr").mkdir(parents=True)
        for item in tf:
            name = Path(item.name).name
            if item.isfile() and (name.endswith(".onnx") or name == "tokens.txt"):
                with tf.extractfile(item) as src, (root / "models/x-asr" / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    if len(list((root / "models/x-asr").iterdir())) != 4:
        raise SystemExit("Unexpected speech model archive")
    codex = res / "codex/codex"
    codex.parent.mkdir()
    with tarfile.open(assets[CODEX]) as tf, tf.extractfile(OWN[CODEX]["file"]) as src, codex.open("wb") as dst:
        shutil.copyfileobj(src, dst)
    if sha(codex) != OWN[CODEX]["file_sha256"]:
        raise SystemExit("Unexpected Codex")
    codex.chmod(0o755)
    for name, spec in ASSETS.items():
        if "dest" in spec:
            copy(assets[name], (root if spec["dest"].startswith("models/") else res) / spec["dest"])
    for src, name in ((HERE / "NOTICES.md", "NOTICES.md"), (HERE / "assets.json", "assets-mac.json"), (HERE.parent / "assets.json", "assets.json"), (HERE / "macos-arm64.lock", "macos-arm64.lock")):
        copy(src, res / "licenses" / name)

    for p in binaries(python):                               # one kind of processor is enough
        if "arm64" != (archs := subprocess.check_output(["lipo", "-archs", str(p)], text=True).strip()):
            subprocess.run(["lipo", "-thin", "arm64", str(p), "-output", str(p)], check=True)
            if "arm64" not in archs.split():
                raise SystemExit(f"not for Apple chips: {p}")
    # Nothing is written into a signed program. So what Python would write there is made now, without a word of where it was made.
    for where in (python / lib, root / "spacedive"):
        subprocess.run([str(python / "bin/python3.12"), "-I", "-B", "-m", "compileall", "-q", "-j", "0", "-s", str(res), "-p", "/", "--invalidation-mode", "unchecked-hash", str(where)],
                       check=True, stdout=subprocess.DEVNULL)


def look_through(app: Path) -> None:
    """Nothing of a person, of an account or of this Mac may be in it."""
    import getpass
    name = re.escape(getpass.getuser().encode())             # as a word of its own: the address of the public repository has it in it
    me = re.compile(re.escape(str(Path.home()).encode()) + rb"|(?<![A-Za-z0-9])" + name + rb"(?![A-Za-z0-9])")
    bad = []
    for p in app.rglob("*"):
        if p.is_symlink() and (os.readlink(p).startswith("/") or not p.exists()):
            bad.append(f"{p} -> {os.readlink(p)}")
        elif p.is_file():
            if p.name.lower() in {".env", "config.json", "auth.json", ".ds_store"} or p.suffix in {".log", ".wav", ".mp4", ".jsonl"}:
                bad.append(str(p))
            elif me.search(p.read_bytes()):
                bad.append(f"names this Mac: {p}")
    if bad:
        raise SystemExit("Not to be packed:\n" + "\n".join(bad[:20]))


def sign(app: Path, who: str) -> None:
    """From the inside out. Codex keeps the signature of those who made it."""
    real = who != "-"
    if real and not who.startswith("Developer ID Application:"):
        raise SystemExit("Only a 'Developer ID Application' certificate is for programs that are given to others. Any other would also tell who you are, and not open elsewhere.")
    rights = HERE / "spacedive.entitlements"
    if not real:                                             # an ad-hoc signature has no team, so its parts would be strangers to each other
        rights = app.parent / "adhoc.entitlements"
        rights.write_bytes(plistlib.dumps(plistlib.loads((HERE / "spacedive.entitlements").read_bytes()) | {"com.apple.security.cs.disable-library-validation": True}))
    base = ["codesign", "--force", "--sign", who, "--options", "runtime", "--timestamp" if real else "--timestamp=none"]
    res = app / "Contents/Resources"
    plain, runs = [], []
    for p in binaries(res):
        if p != res / "codex/codex":
            (runs if p.parent.name == "bin" else plain).append(p)
    if plain:
        subprocess.run([*base, *map(str, plain)], check=True, capture_output=True)
    for f in sorted(res.rglob("*.framework")):
        subprocess.run([*base, str(f)], check=True, capture_output=True)
    for p in (*runs, app / B.WIDGET, app):
        subprocess.run([*base, "--entitlements", str(rights), *(["--identifier", B.BUNDLE + ".python"] if p in runs else []), str(p)], check=True, capture_output=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)


def notarize(path: Path, profile: str) -> None:
    """The profile is made once by whoever owns the certificate: xcrun notarytool store-credentials PROFILE"""
    subprocess.run(["xcrun", "notarytool", "submit", str(path), "--keychain-profile", profile, "--wait"], check=True)
    subprocess.run(["xcrun", "stapler", "staple", str(path)], check=True)


def compared(app: Path, dmg: Path) -> list[str]:
    """What is not in the image as it is in the program. (Once three megabytes of Codex were nothing but zeros in it, and its own checksum was right.)"""
    kind = lambda p: os.readlink(p) if p.is_symlink() else p.is_dir() or (p.stat().st_mode, sha(p))  # noqa: E731
    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-mountpoint", t, str(dmg)], check=True)
        try:
            there = Path(t) / app.name
            names = [{p.relative_to(root) for p in root.rglob("*")} for root in (app, there)]
            bad = sorted(str(n) for n in names[0] ^ names[1]) + [str(n) for n in sorted(names[0] & names[1]) if kind(app / n) != kind(there / n)]
            return bad or ["the seal"] * bool(subprocess.run(["codesign", "--verify", "--deep", "--strict", str(there)], capture_output=True).returncode)
        finally:
            subprocess.run(["hdiutil", "detach", "-quiet", "-force", t], check=True)


def image(app: Path, out: Path, who: str, quick: bool) -> Path:
    dmg, folder = out / DMG, app.parent                      # the program lies alone in it
    (folder / "应用程序").symlink_to("/Applications")
    for _ in range(3):
        dmg.unlink(missing_ok=True)
        subprocess.run(["hdiutil", "create", "-quiet", "-volname", f"spacedive {VERSION}", "-srcfolder", str(folder), "-fs", "APFS", "-format", "ULFO" if quick else "ULMO", str(dmg)], check=True)
        if not (bad := compared(app, dmg)):
            break
        print("The disk image is not what was put into it:", *bad[:5], sep="\n  ", flush=True)
    else:
        dmg.unlink()
        raise SystemExit("No disk image came out whole")
    if who != "-":
        subprocess.run(["codesign", "--sign", who, "--timestamp", str(dmg)], check=True)
    return dmg


def size(path: Path) -> float:
    return sum(p.lstat().st_size for p in path.rglob("*") if not p.is_dir()) / 1e6


def told(dmg: Path) -> None:
    digest = f"{sha(dmg)}  {dmg.name}\n"
    dmg.with_suffix(".dmg.sha256").write_text(digest)
    print(f"{dmg} {dmg.stat().st_size / 1e6:.0f} MB\n{digest}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--app-only", action="store_true")
    ap.add_argument("--quick", action="store_true", help="a larger disk image, in a third of the time: for trials here")
    ap.add_argument("--sign", default="-", metavar="IDENTITY", help='"Developer ID Application: ..."; without it the signature is an ad-hoc one')
    ap.add_argument("--notary", default="", metavar="PROFILE", help="a profile of notarytool in the keychain")
    ap.add_argument("--image-only", action="store_true", help="only the disk image, of the spacedive.app that lies in OUT already")
    o = ap.parse_args()
    if bool(o.notary) != (o.sign != "-"):
        ap.error("--sign and --notary go together: signed and not notarized it is refused as well")
    cache, out = o.cache.resolve(), o.out.resolve()
    for d in (cache, out):
        d.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(out).free < 2e9:
        raise SystemExit("It needs 2 GB to work in")
    if o.image_only:
        if o.sign != "-":
            ap.error("--image-only is for a program that is not signed: the other is made in one go")
        with tempfile.TemporaryDirectory(prefix="build-", dir=out) as t:
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(out / "spacedive.app")], check=True)
            subprocess.run(["cp", "-cR", str(out / "spacedive.app"), t], check=True)           # -c: takes no room
            told(image(Path(t) / "spacedive.app", out, o.sign, o.quick))
        return 0
    with tempfile.TemporaryDirectory(prefix="build-", dir=out) as t:
        tmp = Path(t)
        app = tmp / "image/spacedive.app"
        stage(cache, tmp, app)
        look_through(app)
        sign(app, o.sign)
        (app.parent / "adhoc.entitlements").unlink(missing_ok=True)
        print(f"spacedive.app {size(app):.0f} MB", {p.name: round(size(p)) for p in sorted((app / "Contents/Resources").iterdir()) if p.is_dir()}, flush=True)
        if not o.app_only:
            if o.notary:                                     # first the program, so that it opens without a network too
                subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app), str(tmp / "app.zip")], check=True)
                subprocess.run(["xcrun", "notarytool", "submit", str(tmp / "app.zip"), "--keychain-profile", o.notary, "--wait"], check=True)
                (tmp / "app.zip").unlink()
                subprocess.run(["xcrun", "stapler", "staple", str(app)], check=True)
            dmg = image(app, out, o.sign, o.quick)
            if o.notary:
                notarize(dmg, o.notary)
            told(dmg)
        kept = out / "spacedive.app"
        shutil.rmtree(kept, ignore_errors=True)
        app.rename(kept)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
