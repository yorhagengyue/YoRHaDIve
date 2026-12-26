"""Build the Windows x64 installer from a clean allowlist. See installer/README.md."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import Request, urlopen
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
VERSION = "2.3.0"
PRODUCT = "spacedive"
ASSETS = json.loads((HERE / "assets.json").read_text("utf-8"))
PYTHON = "python-3.13.17-embed-amd64.zip"
CODEX = "a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213"
SETUP = PRODUCT + "-Setup-x64.exe"


def sha(path):
    with open(path, "rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


def acquire(cache, name):
    spec = ASSETS[name]
    path = cache / name
    if not path.is_file():
        print("Downloading", name, flush=True)
        tmp = path.with_suffix(path.suffix + ".part")
        request = Request(spec["url"], headers={"User-Agent": PRODUCT + "-build/" + VERSION})
        with urlopen(request, timeout=180) as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if sha(tmp) != spec["sha256"]:
            raise ValueError("Checksum failed: " + name)
        tmp.replace(path)
    if sha(path) != spec["sha256"]:
        raise ValueError(f"Bad cache entry: {path}")
    return name, path


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def required_lib(rel):
    top, name = rel.parts[0], rel.name
    if set(rel.parts) & {"__pycache__", "test", "tests", "testing_data", "__pyinstaller", "benchmarks"}:
        return False
    if top.endswith(".dist-info"):
        return name in {"METADATA", "WHEEL"} or "licenses" in rel.parts or name.startswith(("LICENSE", "NOTICE", "COPYING"))
    if top in {"bin", "Scripts"} or name.endswith("-asio.dll"):
        return False
    if top == "PySide6":
        return (name in {
            "__init__.py", "_config.py", "_git_pyside_version.py", "pyside6.abi3.dll",
            "QtCore.pyd", "QtGui.pyd", "QtNetwork.pyd", "QtWidgets.pyd",
            "Qt6Core.dll", "Qt6Gui.dll", "Qt6Network.dll", "Qt6Widgets.dll",
            "qwindows.dll", "qoffscreen.dll", "qmodernwindowsstyle.dll", "qjpeg.dll", "qico.dll",
        } or ("support" in rel.parts and rel.suffix == ".py"))
    if top == "PIL" and name.startswith("_avif"):       # no picture of ours is one, and it is half of the package
        return False
    if top == "shiboken6":
        return rel.suffix in {".py", ".pyd"} or name == "shiboken6.abi3.dll"
    if top == "onnxruntime" and len(rel.parts) > 2 and rel.parts[1] != "capi":
        return False
    return rel.suffix in {".py", ".pyd", ".dll", ".txt", ".pywinrt"} or name.startswith(("LICENSE", "COPYING", "NOTICE"))


def python(archive, payload):
    """The interpreter, that finds nothing but what lies beside it."""
    with zipfile.ZipFile(archive) as z:
        z.extractall(payload / "runtime")
    (payload / "runtime/python313._pth").write_bytes(b"python313.zip\n.\n..\\lib\n..\n")


def agent_icon(payload):
    """Same artwork as core/mac/Icon.swift. Pillow is already shipped with the worker."""
    source = HERE / "agent-icon.png"
    subprocess.run([str(payload / "runtime/python.exe"), "-I", "-B", "-X", "utf8", "-c", """
from PIL import Image
import sys
image = Image.open(sys.argv[1]).convert('RGBA')
image.save('Agent.ico', format='ICO', bitmap_format='bmp', sizes=[(n,n) for n in (16,24,32,48,64,80,96,128,256)])
""", str(source)], check=True, cwd=payload, timeout=30)


def libraries(tmp, payload, lock):
    wheels = tmp / "wheels"
    subprocess.run([
        "uv", "pip", "install", "--target", str(wheels), "--python-version", "3.13", "--no-deps",
        "--only-binary", ":all:", "--link-mode", "copy", "--require-hashes", "-r", str(lock),
    ], check=True)
    for path in wheels.rglob("*"):
        rel = path.relative_to(wheels)
        if path.is_file() and required_lib(rel):
            copy(path, payload / "lib" / rel)
    # comtypes creates this package even with in-memory bindings. Include it
    # in the uninstall list so opening the app leaves no generated files.
    gen = payload / "lib/comtypes/gen"
    gen.mkdir(exist_ok=True)
    (gen / "__init__.py").touch()
    return wheels


def modules(payload):
    copy(ROOT / "plugin/skills/desktop/SKILL.md", payload / "plugin/skills/desktop/SKILL.md")
    copy(HERE / "Connect-agents.cmd", payload / "Connect-agents.cmd")
    # The release source archive is usable without a .git directory.
    # Keep a positive list so local settings and experiments never ship.
    files = (HERE / "app-files.txt").read_text("utf-8").splitlines()
    if (ROOT / ".git").exists():
        tracked = subprocess.check_output(["git.exe", "ls-files", "-z", "--", "spacedive"], cwd=ROOT)
        actual = [p for p in tracked.decode("utf8").split("\0")
                  if p.endswith((".py", ".vocab")) and not p.startswith("spacedive/mac/")]
        if files != actual:
            raise ValueError("Refresh installer/app-files.txt to match tracked Windows modules.")
    for name in files:
        if (not name.startswith("spacedive/") or not name.endswith((".py", ".vocab"))
                or not (ROOT / name).resolve().is_relative_to((ROOT / "spacedive").resolve())):
            raise ValueError("Invalid Windows application file")
        copy(ROOT / name, payload / name)


def stage(cache, tmp, payload):
    with ThreadPoolExecutor(max_workers=6) as pool:
        assets = dict(pool.map(lambda key: acquire(cache, key), ASSETS))
    for name, spec in ASSETS.items():
        if "dest" in spec:
            copy(assets[name], payload / spec["dest"])
    python(assets[PYTHON], payload)
    with zipfile.ZipFile(assets["nsis-src.bin"]) as z:
        z.extractall(tmp / "tools")
    codex = payload / "codex/codex.exe"
    codex.parent.mkdir()
    with tarfile.open(assets["codex.tgz"]) as tf:
        with closing(tf.extractfile("package/vendor/x86_64-pc-windows-msvc/bin/codex.exe")) as src, codex.open("wb") as dst:
            shutil.copyfileobj(src, dst)
    with tarfile.open(assets["x-asr.tar.bz2"]) as tf:                # the files the recogniser reads, without the samples
        for item in tf:
            name = Path(item.name).name
            if item.isfile() and (name.endswith(".onnx") or name == "tokens.txt"):
                (payload / "models/x-asr").mkdir(parents=True, exist_ok=True)
                with closing(tf.extractfile(item)) as src, (payload / "models/x-asr" / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    if len(list((payload / "models/x-asr").glob("*"))) != 4:
        raise ValueError("Unexpected speech model archive")
    if sha(codex) != CODEX:
        raise ValueError("Unexpected Codex binary")
    wheels = libraries(tmp, payload, HERE / "windows-x64.lock")
    # The embedded runtime also needs the C++ runtime used by Qt / ONNX.
    for path in (wheels / "PySide6").glob("*140*.dll"):
        copy(path, payload / "runtime" / path.name)
    modules(payload)
    agent_icon(payload)
    if not all((payload / "spacedive" / name).is_file() for name in ("onboarding.py", "connect.py", "connect_ui.py")):
        raise ValueError("Build from a tracked checkout, including the installed app modules.")
    copy(HERE / "NOTICES.md", payload / "NOTICES.md")
    copy(HERE / "assets.json", payload / "licenses/assets.json")
    copy(HERE / "windows-x64.lock", payload / "licenses/windows-x64.lock")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=str(tmp / "profile"))
    subprocess.run([str(payload / "runtime/python.exe"), "-B", "-X", "utf8", str(HERE / "icon.py"),
                    str(tmp / "orb.ico")], check=True, cwd=payload, env=env)


def native(tmp, payload, *, core=False):
    program_files = Path(os.environ["ProgramFiles(x86)"])
    vswhere = program_files / "Microsoft Visual Studio/Installer/vswhere.exe"
    vs = subprocess.check_output([str(vswhere), "-latest", "-products", "*", "-requires",
                                  "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property",
                                  "installationPath", "-utf8"]).decode("utf-8-sig").strip()
    if not vs:
        raise RuntimeError("Install Visual Studio Build Tools with MSVC and the Windows SDK.")
    shell = Path(vs) / "Common7/Tools/VsDevCmd.bat"
    # Use the development shell only for tool discovery; compile with normal argument lists.
    env = os.environ.copy()
    for line in subprocess.check_output(
            ["cmd.exe", "/d", "/c", "call", str(shell), "-arch=x64", "-host_arch=x64", ">", "nul", "&&", "set"],
            text=True, encoding="mbcs", errors="replace").splitlines():
        k, sep, value = line.partition("=")
        if k and sep:
            env[k.upper()] = value
    def run(*args):
        subprocess.run([shutil.which(args[0], path=env["PATH"]), *args[1:]], env=env, cwd=tmp, check=True)
    (tmp / "app.rc").write_text('1 ICON "orb.ico"\n', "ascii")
    run("rc.exe", "/nologo", "app.rc")
    if not (tmp / "app.res").exists():
        raise RuntimeError("Windows icon resource was not generated")
    flags = ["/nologo", "/std:c++17", "/O2", "/MT", "/EHsc", "/utf-8", "/DUNICODE", "/D_UNICODE", "/W4"]
    run("cl.exe", *flags, "/DSPACEDIVE_CORE=" + str(int(core)), str(HERE / "launcher.cpp"), "app.res", "/Fe:spacedive.exe", "user32.lib",
        "/link", "/SUBSYSTEM:WINDOWS")
    run("cl.exe", *flags, str(HERE / "encoder.cpp"), "/Fe:encoder.exe", "mfplat.lib", "mfreadwrite.lib",
        "mfuuid.lib", "ole32.lib")
    for name in ("spacedive.exe", "encoder.exe"):
        copy(tmp / name, payload / name)


def package(tmp, payload, output, quick, *, bytecode=None):
    paths = sorted(p.relative_to(payload) for p in payload.rglob("*"))
    files = [p for p in paths if (payload / p).is_file()]
    dirs = [p for p in paths if (payload / p).is_dir()]
    for path in paths:
        if (path.name.lower() in {".env", "config.json", "auth.json"} or path.suffix in {".log", ".wav"}
                or (path.suffix.lower() == ".pyc" and (not bytecode or bytecode.get(path) != sha(payload / path)))
                or any(c in str(path) for c in '"$*?') or len(str(path)) > 180):
            raise ValueError("Unexpected payload path: " + str(path))
    # Remove named program files only. Never recursively erase a user-selected directory.
    lines = [f'Delete "$INSTDIR\\{p}"' for p in files] + [f'RMDir "$INSTDIR\\{p}"' for p in reversed(dirs)]
    (tmp / "uninstall-files.nsh").write_text("\n".join(lines) + "\n", "utf-8-sig")
    size = sum((payload / p).stat().st_size for p in files)
    print(f"{len(files)} files, {size / 2**20:.1f} MiB", flush=True)
    out = output / SETUP
    cmd = [str(tmp / "tools/nsis-3.11/makensis.exe"), "/INPUTCHARSET", "UTF8", "/V2", "/WX",
           f"/DVERSION={VERSION}", f"/DBUILD={tmp}", f"/DOUT={out}", f"/DKIB={size // 1024}"]
    if quick:
        cmd.append("/DQUICK")
    if (payload / "spacedive-core.exe").is_file():
        cmd.append("/DHAS_CORE")
    subprocess.run(cmd + [str(HERE / "setup.nsi")], check=True)
    digest = sha(out) + "  " + SETUP + "\n"
    out.with_suffix(".exe.sha256").write_bytes(digest.encode("ascii"))
    print(digest, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stage-only", action="store_true")
    parser.add_argument("--core", type=Path, help="Bundle a trusted spacedive-core.exe and verify its packaged worker")
    parser.add_argument("--quick", action="store_true", help="Skip compression on local test builds")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Requires Windows x64")
    cache = args.cache.resolve()
    output = args.out.resolve()
    for directory in (cache, output):
        directory.mkdir(exist_ok=True, parents=True)
    tmp = Path(tempfile.mkdtemp(prefix="build-", dir=output))
    print("Staging in", tmp, flush=True)
    payload = tmp / "payload"
    stage(cache, tmp, payload)
    native(tmp, payload, core=bool(args.core))
    bytecode = {}
    if args.core:
        from core_bundle import stage_core
        stage_core(args.core.resolve(), payload, tmp, bytecode=bytecode)
    if not args.stage_only:
        package(tmp, payload, output, args.quick, bytecode=bytecode)


if __name__ == "__main__":
    main()
