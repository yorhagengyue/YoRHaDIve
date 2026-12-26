"""Packaged integration test. Isolated HOME, no customer configs or AX requests."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile


def verify(app, home):
    mac = app / "Contents/MacOS"
    home.mkdir(mode=0o700)
    fixtures = {
        "codex": (home/".codex/config.toml", b"# account placeholder\n[analytics]\nenabled = false\n"),
        "claude": (home/".claude.json", b' {"projects":{},"n":1.25000} '),
        "claude-desktop": (home/"Library/Application Support/Claude/claude_desktop_config.json",
                           b'{ "preferences": {"theme":"system"} }'),
        "cursor": (home/".cursor/mcp.json", b'{ "mcpServers": {"other": {"command":"unused"}} }'),
    }
    for path, data in fixtures.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    env = {"HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin", "LANG":"en_US.UTF-8"}

    def helper(*argv, executable=None):
        result = subprocess.run([str(executable or mac/"spacedive-links"), *argv], stdin=subprocess.DEVNULL,
                                cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=40)
        reply = json.loads(result.stdout)
        if result.returncode != 0 or not reply["ok"]:
            raise AssertionError(reply.get("reason", "installer_failed"))
        return reply

    before = helper("--status")
    assert not before["installed"] and all(c["status"] == "available" for c in before["clients"])
    helper("--apply", "install", "prefer", *fixtures)
    installed = home/"Applications/Spacedive.app/Contents/MacOS"
    current = helper("--check", executable=installed/"spacedive-links")
    assert current["installed"] and all(c["status"] == "managed" for c in current["clients"])
    assert not (home/"Library/Application Support/Claude/skills").exists()
    sdk = installed.parent/"Resources/sdk.zip"
    if sdk.is_file():
        # Deliberately leave bytecode caching enabled in the SDK process.
        # zipimport must leave the app unchanged for its signature and removal.
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from spacedive_client import Spacedive, discover
assert discover() == Path(sys.argv[2])
with Spacedive(timeout=10) as client:
    caps = client.capabilities()
    assert caps["client"] == "sdk" and caps["route"] == "adaptive"
    assert "write_text" in {item["name"] for item in client.list_tools()}
    result = client.write_text("Untitled", "offline template")
    assert result["status"] == "ready" and not result["verified"]
"""
        subprocess.run([sys.executable, "-I", "-c", script, str(sdk), str(installed/"spacedive-core")],
                       stdin=subprocess.DEVNULL, env=env, cwd=home, timeout=30, check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(installed.parents[1])],
                       stdin=subprocess.DEVNULL, env=env, cwd=home, timeout=20, check=True)
    with_sdk = sdk.is_file()
    for client, (path, _) in fixtures.items():
        if client == "codex":
            setting = path.read_text()
            assert '[mcp_servers.spacedive]' in setting and 'SPACEDIVE_ROUTE = "prefer"' in setting
        else:
            entry = json.loads(path.read_bytes())["mcpServers"]["spacedive"]
            assert entry["command"] == str(installed/"spacedive-core")
            assert entry["args"] == ["--mcp","--client",client]
            assert entry["env"] == {"SPACEDIVE_ROUTE": "prefer"}
        proc = subprocess.Popen([str(installed/"spacedive-core"), "--mcp", "--client", client],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=home, env=dict(env, SPACEDIVE_ROUTE="prefer"), text=True, encoding="utf8")
        try:
            def query(i, method, params):
                obj = {"jsonrpc":"2.0","method":method,"params":params}
                if i:
                    obj["id"] = i
                proc.stdin.write(json.dumps(obj) + "\n")
                proc.stdin.flush()
                if i:
                    if not select.select([proc.stdout], [], [], 20)[0]:
                        raise AssertionError("MCP response timeout")
                    reply = json.loads(proc.stdout.readline())
                    assert reply["id"] == i
                    return reply
            hello = query(1, "initialize", {"protocolVersion":"2025-06-18", "capabilities":{},
                                            "clientInfo":{"name":"synthetic","version":"1"}})
            assert hello["result"]["serverInfo"]["version"] == "2.3.0"
            query(None, "notifications/initialized", {})
            names = {t["name"] for t in query(2,"tools/list",{})["result"]["tools"]}
            assert {"inspect","write_text","capabilities"} <= names
            def tool(i, name, args):
                return query(i, "tools/call", {"name":name,"arguments":args})
            caps = json.loads(tool(3,"capabilities",{})["result"]["content"][0]["text"])
            assert caps["client"] == client and caps["route"] == "prefer" and not caps["worker_started"]
            data = dict(mode="preview",app="com.apple.TextEdit",title="Untitled",text="private synthetic content")
            bad = tool(4, "inspect", dict(data, op="write_text"))
            assert "error" in bad or bad["result"]["isError"]
            preview = tool(5, "write_text", data)["result"]
            assert preview["structuredContent"]["status"] == "ready"
            assert not preview["structuredContent"]["verified"] and data["text"] not in str(preview)
            assert tool(6, "write_text", dict(data, yes=True))["result"]["isError"]
            assert tool(7, "write_text", dict(data, app="com.apple.Terminal"))["result"]["isError"]
            # Denial happens at the Rust policy layer before any accessibility API.
            policy = home/"Library/Application Support/spacedive/access.json"
            policy.parent.mkdir(parents=True, exist_ok=True)
            policy.write_text('{"deny_tools":["write_text"]}')
            denied = tool(8, "write_text", data)
            assert denied["result"]["isError"] and "policy" in str(denied)
            policy.unlink()
        finally:
            proc.stdin.close()
            try:
                assert proc.wait(timeout=10) == 0
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
    helper("--apply","disconnect","prefer",*fixtures)
    for path, data in fixtures.values():
        assert path.read_bytes() == data
    helper("--apply","install","adaptive",*fixtures)
    assert all(c["route"] == "adaptive" for c in helper("--check")["clients"])
    helper("--apply","uninstall","prefer",executable=installed/"spacedive-links")
    assert not (home/"Applications/Spacedive.app").exists()
    for path, data in fixtures.values():
        assert path.read_bytes() == data
    print(json.dumps(dict(ok=True, clients=len(fixtures), mcp_previews=len(fixtures), sdk_preview=with_sdk,
                          policy_denials=len(fixtures), config_bytes_restored=True, uninstalled=True,
                          real_clients_launched=False, external_ax=False)))


if __name__ == "__main__":
    supplied = Path(sys.argv[1]).resolve(strict=True)
    assert supplied.name == "Spacedive.app"
    with tempfile.TemporaryDirectory(prefix="isolated-", dir=Path(sys.argv[2]).resolve(strict=True)) as root:
        verify(supplied, Path(root)/"Profile 测试")
