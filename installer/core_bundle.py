"""Stage a trusted Windows build of spacedive-core and exercise the packaged Python worker."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

HERE = Path(__file__).resolve().parent
EXE = "spacedive-core.exe"


def _precompile(payload: Path):
    """Build relocatable caches with the target Python, not the build machine's interpreter."""
    roots = ("spacedive", "lib")
    expected = {
        p.parent.relative_to(payload) / "__pycache__" / (p.stem + ".cpython-313.pyc")
        for root in roots for p in (payload / root).rglob("*.py") if p.is_file()
    }
    # Relative inputs keep the build directory out of code.co_filename. -B suppresses
    # incidental writes while compileall explicitly creates one cache per shipped source.
    system = Path(os.environ["SystemRoot"])
    subprocess.run([str(payload.resolve() / "runtime/python.exe"), "-I", "-B", "-X", "utf8",
                    "-m", "compileall", "-q", "-f", "--invalidation-mode", "checked-hash", *roots],
                   cwd=payload, env={"SystemRoot": str(system), "PATH": str(system / "System32")},
                   check=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    if not expected or expected != {p.relative_to(payload) for p in payload.rglob("*.pyc")}:
        raise ValueError("Expected exactly one CPython 3.13 cache per bundled source.")
    digests = {}
    for path in sorted(expected):
        data = (payload / path).read_bytes()
        if len(data) <= 16 or data[4:8] != b"\x03\x00\x00\x00":
            raise ValueError(f"Expected a checked-hash cache: {path}")
        digests[path] = hashlib.sha256(data).hexdigest()
    print(f"Precompiled {len(digests)} Python modules with checked hashes.", flush=True)
    return digests


def _probe(exe, tmp):
    """Discovery is deliberately lazy. A real manual call also checks the worker's catalog."""
    messages = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                                     "clientInfo": {"name": "package-check", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "capabilities", "arguments": {}}},
        {"id": 4, "method": "tools/call", "params": {"name": "manual", "arguments": {}}},
    ]
    base = tmp / "check-core"
    base.mkdir(exist_ok=True)
    env = {k: str(base) for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP", "HOME")}
    env.update(SystemRoot=os.environ["SystemRoot"], PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
    # Closing stdin after sending the requests would terminate the lazy worker before its reply.
    with subprocess.Popen([str(exe), "--mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          encoding="utf8", env=env, cwd=base, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                for msg in messages:
                    proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
                proc.stdin.flush()
                replies = {}
                for _ in range(4):
                    line = pool.submit(proc.stdout.readline).result(timeout=25)
                    if not line:
                        raise ValueError("Rust Core stopped before answering.")
                    reply = json.loads(line)
                    replies[reply["id"]] = reply["result"]
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        if proc.returncode:
            raise ValueError(f"Core ended with exit code {proc.returncode}.")
    return replies


def check(replies):
    info = replies[1]["serverInfo"]
    tools = replies[2]["tools"]
    caps = json.loads(replies[3]["content"][0]["text"])
    if info["name"] != "spacedive" or caps.get("runtime") != "rust" or caps.get("platform") != "windows":
        raise ValueError("Expected the Windows spacedive Rust Core.")
    if caps["worker_started"] or not {"look", "do", "manual", "note", "execute", "capabilities", "inspect"} <= {t["name"] for t in tools}:
        raise ValueError("Core discovery is incomplete or started the worker eagerly.")
    if replies[4].get("isError") or "# Commands" not in replies[4]["content"][0]["text"]:
        raise ValueError("The staged worker did not return its manual. Check its dependencies and re-export the Core catalog.")
    return info["version"], tools


def stage_core(core: Path, payload: Path, tmp: Path, *, bytecode=None):
    if core.name.lower() != EXE or not core.is_file():
        raise ValueError("Pass --core PATH to a trusted build of spacedive-core.exe.")
    notices = HERE / "core-NOTICES.txt"
    text = notices.read_text("utf8")
    lock = tomllib.loads((HERE.parent / "core/Cargo.lock").read_text("utf8"))
    for pkg in lock["package"]:
        if pkg.get("source") and f"https://crates.io/crates/{pkg['name']}/{pkg['version']}\n" not in text:
            raise ValueError("Refresh installer/core-NOTICES.txt for " + pkg["name"])
    shutil.copyfile(notices, payload / notices.name)
    # The Windows MSVC build imports this DLL before main. A fresh machine may not
    # have it globally, and runtime/ is not on the Rust executable's DLL search path.
    shutil.copyfile(payload / "runtime/vcruntime140.dll", payload / "vcruntime140.dll")
    shutil.copyfile(core, payload / EXE)
    generated = _precompile(payload)
    version, tools = check(_probe(payload / EXE, tmp))
    (payload / "core-version.txt").write_text(version + "\n", "ascii")
    if bytecode is not None:
        bytecode.update(generated)
    print(f"Rust Core {version}: {len(tools)} tools, packaged worker returned its manual.", flush=True)
    return version, tools
