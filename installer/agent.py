"""Build a per-user Windows x64 Agent installer from a trusted release of Rust Core.

    python installer/agent.py --cache CACHE --out OUT --core core/target/release/spacedive-core.exe

This shares the standalone MCP worker. It never includes the personal voice assistant,
a model, the Codex binary or any existing agent profile.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from build import HERE, ROOT, acquire, sha
from core_bundle import stage_core
import mcpb


def companions(payload):
    # Claude Desktop has no general local skill directory. Make an optional import
    # archive, never upload it or modify the Claude account during installation.
    skill = (payload / "plugin/skills/desktop/SKILL.md").read_text("utf-8-sig")
    skill, n = re.subn(r"(?m)^name: .*", "name: spacedive-desktop", skill, count=1)
    if n != 1:
        raise ValueError("Invalid desktop skill")
    with zipfile.ZipFile(payload / "spacedive-desktop.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("spacedive-desktop/SKILL.md", skill.encode())
    # Python can import the ZIP directly. This keeps developer-side __pycache__
    # files out of the installer's verified inventory.
    with zipfile.ZipFile(payload / "sdk.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("spacedive_client.py", "README.md"):
            z.write(ROOT / "sdk" / name, name)


def setup_icon(tmp, payload):
    # The installer's PE resources are outside the LZMA stream. Losslessly
    # encode each original size as PNG there, keeping the installed icon intact.
    subprocess.run([str(payload / "runtime/python.exe"), "-I", "-B", "-X", "utf8", "-c", """
from PIL import Image
import sys
with Image.open('Agent.ico') as source:
    frames = [source.ico.getimage(size) for size in sorted(source.ico.sizes(), reverse=True)]
    frames[0].save(sys.argv[1], format='ICO', sizes=[f.size for f in frames], append_images=frames[1:])
    with Image.open(sys.argv[1]) as packed:
        if packed.ico.sizes() != source.ico.sizes() or any(
                packed.ico.getimage(f.size).tobytes() != f.tobytes() for f in frames):
            raise ValueError("Setup icon round-trip failed")
""", str(tmp / "Setup.ico")], check=True, cwd=payload, timeout=30)


def package(tmp, payload, output, version, caches, *, quick=False):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or tuple(map(int, version.split("."))) < (2, 3, 0):
        raise ValueError("Use a stable 2.3.0 or later Core to build the Windows Agent.")
    files = sorted(p.relative_to(payload) for p in payload.rglob("*") if p.is_file())
    if {p for p in files if p.suffix.lower() == ".pyc"} != set(caches):
        raise ValueError("Unexpected Python cache in Agent payload")
    for p in files:
        if (p.name.lower() in {".env", "config.json", "auth.json"} or p.suffix.lower() in {".log", ".wav"}
                or any(c in str(p) for c in '"$*?') or len(str(p)) > 180):
            raise ValueError("Unexpected payload path: " + str(p))

    # The NSIS bootstrap includes CPython only once. The remaining files are a
    # solid LZMA2 stream. Rebuild the checked caches before activating the staged
    # copy on the destination, so users do not download both source and bytecode.
    sources = [p for p in files if p not in caches]
    manifest = {
        "product": "spacedive-agent", "version": version,
        "files": {p.as_posix(): sha(payload / p) for p in sources},
        "caches": sorted(p.as_posix() for p in caches),
    }
    with tarfile.open(tmp / "agent.tar.xz", "w:xz", preset=1 if quick else 8) as archive:
        for rel in sources:
            if rel.parts[0] != "runtime":
                archive.add(payload / rel, arcname=rel.as_posix(), recursive=False)
    manifest_path = tmp / "agent.json"
    manifest_path.write_text(json.dumps(manifest, separators=(",", ":")), "utf8")

    setup_icon(tmp, payload)
    exe = output / f"spacedive-Agent-{version}-x64.exe"
    size = sum((payload / p).stat().st_size for p in files)
    subprocess.run([str(tmp / "tools/nsis-3.11/makensis.exe"), "/INPUTCHARSET", "UTF8", "/V2", "/WX",
                    f"/DVERSION={version}", f"/DBUILD={tmp}", f"/DOUT={exe}", f"/DMANIFEST={sha(manifest_path)}",
                    str(HERE / "agent.nsi")], check=True)
    digest = sha(exe)
    exe.with_suffix(".exe.sha256").write_bytes(f"{digest}  {exe.name}\n".encode("ascii"))
    print(f"{exe.name}: {exe.stat().st_size:,} bytes ({exe.stat().st_size / 2**20:.2f} MiB), "
          f"{size / 2**20:.2f} MiB payload, {len(caches)} caches rebuilt at install", flush=True)
    print(digest, flush=True)
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--core", type=Path, required=True, help="Trusted Windows x64 release of spacedive-core.exe.")
    parser.add_argument("--quick", action="store_true", help="Use lower LZMA2 compression for test packages.")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Requires Windows x64")
    cache, output = args.cache.resolve(), args.out.resolve()
    for directory in (cache, output):
        directory.mkdir(exist_ok=True, parents=True)
    tmp = Path(tempfile.mkdtemp(prefix="agent-", dir=output))
    print("Staging in", tmp, flush=True)
    with zipfile.ZipFile(acquire(cache, "nsis-src.bin")[1]) as z:
        z.extractall(tmp / "tools")
    payload = tmp / "payload"
    mcpb.stage_worker(cache, tmp, payload)
    companions(payload)
    caches = {}
    version, _ = stage_core(args.core.resolve(), payload, tmp, bytecode=caches)
    package(tmp, payload, output, version, caches, quick=args.quick)


if __name__ == "__main__":
    main()
