"""A small client for spacedive.mcp, to try it by hand on real programs: it speaks to the server as Claude does, over its standard streams.

    with Client() as c:
        print(c.look("notepad"))
        print(c.do("在记事本里写你好", 'open "notepad"\\ntype "你好"\\ndone'))

`command` is another copy than this one: ["…/spacedive.exe", "--mcp"], or the interpreter of the unpacked bundle with "-m spacedive.mcp".
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Client:
    def __init__(self, protocol: str = "2025-06-18", command: list[str] | None = None, **env: str) -> None:
        self.p = subprocess.Popen(command or [sys.executable, "-X", "utf8", "-m", "spacedive.mcp"], cwd=os.environ["TEMP"],
                                  env={**os.environ, **({} if command else {"PYTHONPATH": str(ROOT)}), **env},
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.n, self.took, self.images, self.failed = 0, 0.0, [], False
        self.hello = self.ask("initialize", protocolVersion=protocol, capabilities={}, clientInfo={"name": "try", "version": "0"})
        self.tell("notifications/initialized")

    def tell(self, method: str, **params) -> None:
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        self.p.stdin.flush()

    def send(self, method: str, **params) -> int:
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        return self.n

    def ask(self, method: str, **params):
        t = time.perf_counter()
        n = self.send(method, **params)
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("the server is gone")
            msg = json.loads(line)
            if msg.get("id") == n:
                self.took = time.perf_counter() - t
                return msg.get("result") or msg

    def call(self, tool: str, **given) -> str:
        got = self.ask("tools/call", name=tool, arguments=given)
        self.failed = got.get("isError", False)
        self.images = [x for x in got["content"] if x["type"] == "image"]
        return "\n".join(x["text"] for x in got["content"] if x["type"] == "text")

    def look(self, app: str = "", **given) -> str:
        return self.call("look", app=app, **given)

    def do(self, request: str, commands: str, yes: str = "") -> str:
        return self.call("do", request=request, commands=commands, yes=yes)

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *_) -> None:
        self.p.stdin.close()
        try:
            self.p.wait(6)
        except subprocess.TimeoutExpired:
            self.p.kill()
