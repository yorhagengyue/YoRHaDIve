"""Build the hands alone, for Claude and other agents: `spacedive-mcp-x64.mcpb`. No Codex in it, no microphone, no speech model, no window.

An .mcpb is a zip with a manifest. The Claude Code plugin in `plugin/` names it, Claude Desktop opens it, and unpacked anywhere it runs from
there for every other client. Nothing in it needs Python, an installer or an administrator.

    py -3.12 installer/mcpb.py --cache CACHE --out OUT
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from build import HERE, PYTHON, ROOT, VERSION, acquire, agent_icon, copy, libraries, python, sha

NAME = "spacedive-mcp-x64.mcpb"
NEEDS = ("comtypes", "mss", "numpy", "pillow", "typing_extensions", "winrt-")          # of windows-x64.lock
REPO = "https://github.com/yorhagengyue/spacedive"
SAYS = "Works the desktop programs of a Windows PC: reads a window as text from UI Automation, and carries out a whole list of steps in one call, each one checked."

NOTICES = """spacedive, the part that agents use. It comes with these, each under its own licence, which lies where it is said:

- CPython 3.13, embedded: runtime\\LICENSE.txt
"""


def reached(start="mcp"):
    """The modules of spacedive that this one needs, wherever in them the import stands."""
    folder, found, todo = ROOT / "spacedive", set(), ["__init__", "connect_ui", start]
    while todo:
        name = todo.pop()
        path = folder / (name.replace(".", "/") + ".py")
        if name in found or not path.is_file():
            continue
        found.add(name)
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.level == 1 or (node.module or "").split(".")[0] == "spacedive"):
                module = (node.module or "").removeprefix("spacedive").lstrip(".")
                todo += [module] if module else [a.name for a in node.names]
    return sorted(found)


def outside():
    """(module, library) for every library that they ask for, wherever in them the import stands."""
    for name in reached():
        for node in ast.walk(ast.parse((ROOT / "spacedive" / (name.replace(".", "/") + ".py")).read_text("utf-8"))):
            asked = [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [a.name for a in node.names] if isinstance(node, ast.Import) else []
            yield from ((name, top) for top in {a.split(".")[0] for a in asked} if top not in sys.stdlib_module_names and top != "spacedive")


def manifest(tools, core_version=None):
    path = "spacedive-core.exe" if core_version else "runtime/python.exe"
    args = ["--mcp"] if core_version else ["-X", "utf8", "-m", "spacedive.mcp"]
    return {
        "manifest_version": "0.3", "name": "spacedive", "display_name": "spacedive", "version": core_version or VERSION, "description": SAYS,
        "long_description": f"{SAYS}\n\nWindows 11, x64. Nothing else has to be installed. What the agent did is written down in "
                            f"`%LOCALAPPDATA%\\spacedive\\logbook`, on this PC only. What it can do and what it cannot: {REPO}/blob/main/docs/mcp.md",
        "author": {"name": "yorhagengyue", "url": "https://github.com/yorhagengyue"}, "homepage": REPO, "documentation": f"{REPO}/blob/main/docs/mcp.md",
        "support": f"{REPO}/issues", "repository": {"type": "git", "url": f"{REPO}.git"}, "icon": "icon.png",
        "server": {"type": "binary", "entry_point": path,
                   "mcp_config": {"command": "${__dirname}/" + path, "args": args, "env": {}}},
        "tools": tools, "keywords": ["windows", "desktop", "automation", "computer-use", "ui-automation"],
        "compatibility": {"platforms": ["win32"]},
    }


def staged(payload, tmp, *args, said=""):
    """Run the staged interpreter with none of what this PC has installed, and give what it prints."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "APPDATA")}
    env.update(LOCALAPPDATA=str(tmp / "profile"), PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
    return subprocess.run([str(payload / "runtime/python.exe"), "-B", "-X", "utf8", *args], input=said, stdout=subprocess.PIPE, text=True, encoding="utf8",
                          cwd=tmp, env=env, timeout=60, check=True).stdout


def whole(payload, tmp):
    """Every library that a module asks for has to be there, also one that is asked for only inside a function; and the picture of a covered
    window, which needs the most of Windows, has to run (of no window there is none)."""
    names = sorted({lib for _, lib in outside()})
    staged(payload, tmp, "-c", f"import importlib\nfor name in {names}: importlib.import_module(name)\n"
                               "from spacedive import behind\nassert behind.picture(0, 1600) is None")


def listed(payload, tmp):
    """What the staged server says for itself."""
    said = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "build", "version": VERSION}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    got = staged(payload, tmp, "-m", "spacedive.mcp", said="\n".join(map(json.dumps, said)) + "\n")
    first, second = (json.loads(line)["result"] for line in got.splitlines())
    if first["serverInfo"]["version"] != VERSION:
        raise ValueError("The version stands in build.py and in config.py, and the two differ.")
    return second["tools"]


def stage_worker(cache, tmp, payload):
    """The same tested Python worker is shared by MCPB and the standalone Agent."""
    payload.mkdir()
    python(acquire(cache, PYTHON)[1], payload)
    lock = tmp / "mcp.lock"
    lock.write_text("\n".join(line for line in (HERE / "windows-x64.lock").read_text("utf-8").splitlines() if line.lower().startswith(NEEDS)) + "\n", "utf-8")
    libraries(tmp, payload, lock)
    agent_icon(payload)
    (payload / "NOTICES.txt").write_text(NOTICES + "".join(
        f"- {line.split(' ')[0]}: lib\\*.dist-info\n" for line in lock.read_text("utf-8").splitlines()), "utf-8", newline="\r\n")
    copy(ROOT / "plugin/.claude-plugin/icon.png", payload / "icon.png")
    copy(ROOT / "plugin/skills/desktop/SKILL.md", payload / "plugin/skills/desktop/SKILL.md")
    copy(HERE / "Connect-agents.cmd", payload / "Connect-agents.cmd")
    for name in reached():
        rel = "spacedive/" + name.replace(".", "/") + ".py"
        copy(ROOT / rel, payload / rel)
    for extra in ROOT.glob("spacedive/*.vocab"):
        copy(extra, payload / "spacedive" / extra.name)
    whole(payload, tmp)
    return listed(payload, tmp)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--core", type=Path, help="Bundle a trusted spacedive-core.exe and verify its packaged worker")
    args = parser.parse_args()
    cache, output = args.cache.resolve(), args.out.resolve()
    for directory in (cache, output):
        directory.mkdir(exist_ok=True, parents=True)
    tmp = Path(tempfile.mkdtemp(prefix="mcpb-", dir=output))
    print("Staging in", tmp, flush=True)
    payload = tmp / "payload"
    catalog = stage_worker(cache, tmp, payload)
    core_version = None
    if args.core:
        from core_bundle import stage_core
        core_version, catalog = stage_core(args.core.resolve(), payload, tmp)
    tools = [{"name": t["name"], "description": t["description"].split(". ")[0].rstrip(".") + "."} for t in catalog]
    (payload / "manifest.json").write_text(json.dumps(manifest(tools, core_version), indent=2, ensure_ascii=False) + "\n", "utf-8")
    files = sorted(p for p in payload.rglob("*") if p.is_file())
    out = output / NAME
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in files:
            z.write(path, path.relative_to(payload).as_posix())
    digest = sha(out) + "  " + NAME + "\n"
    out.with_suffix(".mcpb.sha256").write_bytes(digest.encode("ascii"))
    print(f"{len(files)} files, {sum(p.stat().st_size for p in files) / 2**20:.1f} MiB, packed {out.stat().st_size / 2**20:.1f} MiB")
    print(digest, flush=True)


if __name__ == "__main__":
    main()
