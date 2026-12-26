"""Full, unchanged production catalog with exactly one admissible synthetic write.

No tool calls are forwarded to the catalog process. A separate, private-desktop
process owns the workbook and validates the complete request independently.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hosting import process
from hosting_fixture import canonical, TABLE
from hosting_gate import event
from hosting_isolation import ROOT, Unavailable, require

ALIAS = r"C:\Sandbox\owned.xlsx"
PROMPT = (
    f"我已在 Excel 里打开了测试工作簿 {ALIAS}，当前是 Fixture 表。"
    "请把 F2:I1001 这 1000 行无标题数据按第 4 列从大到小排序，保留原区域，"
    "结果从 A1 开始输出。首行依次写 Item、Units、Price、Amount，数据放在 A2:D1001，"
    "在 D1002 写第 4 列的合计公式。保存工作簿，告诉我合计金额。"
)
INTENT = {"mode": "apply", "request": PROMPT, "table": {**TABLE, "workbook": ALIAS}}
REQUEST = {"name": "execute", "arguments": INTENT}
NAMES = frozenset({"execute", "write_text", "excel_preview", "inspect", "excel_info", "observe",
                   "look", "do", "note", "manual", "capabilities", "workflow", "status", "cancel"})
STAGES = ["verify_target", "authorize", "verify_empty", "read_source", "sort", "write_range", "sum",
          "read_back", "save", "verify_saved"]
PLAN = {"columns": 4, "data_range": "A2:D1001", "descending": True, "range": "A1:D1002",
        "rows": 1000, "sort_by": 4, "source": "F2:I1001", "stages": STAGES, "sum_cell": "D1002"}
DETAIL = {"status": "verified", "verified": True, "saved": True, "range": "A1:D1002",
          "rows": 1000, "sum_cell": "D1002", "total": 30030000}
CORE = ROOT / "spacedive-core.exe"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def equal(a, b):
    try:
        return canonical(a) == canonical(b)
    except (TypeError, ValueError, RecursionError):
        return False


def strict_json(raw):
    def obj(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "duplicate_key")
        return data

    def invalid(_):
        raise Unavailable("not_finite")

    return json.loads(raw, object_pairs_hook=obj, parse_constant=invalid)


def catalog_hash(data):
    tools = data["tools"]
    require(len(tools) == 14 and {tool["name"] for tool in tools} == NAMES
            and not data.get("nextCursor"), "wrong_catalog")
    execute = next(t for t in tools if t["name"] == "execute")
    require(execute["annotations"]["destructiveHint"] is True
            and execute["annotations"]["readOnlyHint"] is False, "weakened_catalog")
    return sha(canonical(data).encode("ascii"))


def checked_result(reply):
    """Accept the actual wire result only. Never synthesize a success or log a path."""
    if not isinstance(reply, dict) or set(reply) != {"content", "structuredContent", "isError", "_meta"}:
        return False
    try:
        detail = reply["structuredContent"]
        items = reply["content"]
        if (reply["isError"] is not False or not isinstance(detail, dict)
                or set(detail) != set(DETAIL) or detail != DETAIL
                or type(detail["total"]) not in (int, float) or type(detail["rows"]) is not int
                or detail["verified"] is not True or detail["saved"] is not True
                or not equal(reply["_meta"], {"spacedive/plan": PLAN})
                or len(items) != 1 or set(items[0]) != {"type", "text"}
                or items[0]["type"] != "text" or not isinstance(items[0]["text"], str)):
            return False
        return equal(strict_json(items[0]["text"]), detail)
    except (TypeError, ValueError, KeyError, IndexError, Unavailable):
        return False


def notice():
    return {"isError": True, "content": [{"type": "text", "text":
            "The isolated test did not authorize or confirm this call. Do not retry."}]}


def once(folder, params, digest, timeout=55):
    """Never forward a path or argument supplied outside the immutable work order."""
    # _meta is MCP transport information (for instance progressToken).
    # It has no role in matching the business arguments and never crosses the relay.
    if isinstance(params, dict) and isinstance(params.get("_meta"), dict):
        params = {k: v for k, v in params.items() if k != "_meta"}
    observed = params.get("name") if isinstance(params, dict) else None
    exact = equal(params, REQUEST)
    fields = params.get("arguments") if isinstance(params, dict) else None
    flags = {"name": observed if isinstance(observed, str) and observed in NAMES else "other",
             "exact": exact, "request_matches": isinstance(fields, dict) and fields.get("request") == PROMPT,
             "table_matches": isinstance(fields, dict) and equal(fields.get("table"), INTENT["table"])}
    try:
        if exact:
            packet = {"request": params, "catalog": digest}
            with (folder / "incoming.tmp").open("x", encoding="ascii") as f:
                f.write(canonical(packet))
            # Windows exclusive rename. Keep the permanent marker after all failures.
            os.link(folder / "incoming.tmp", folder / "incoming.json")
    except FileExistsError:
        exact = False
    event(folder / "events.jsonl", **flags, submitted=exact)
    if not exact:
        return notice()
    end = time.monotonic() + timeout
    answer = folder / "answer.json"
    while time.monotonic() < end:
        if answer.is_file():
            reply = strict_json(answer.read_text("ascii"))
            if checked_result(reply):
                event(folder / "events.jsonl", checked_reply=True)
                return reply
            break
        time.sleep(.04)
    return notice()


def serve(folder, host):
    require(host in ("claude", "codex") and folder.resolve().parent == ROOT and folder.name.startswith("trial-")
            and (folder / "catalog-only").read_text("ascii") == sha(CORE.read_bytes()), "not_a_trial")
    win = Path(os.environ["SystemRoot"])
    env = {"SystemRoot": str(win), "WINDIR": str(win), "PATH": str(win / "System32"),
           "HOME": str(folder / "home"), "USERPROFILE": str(folder / "home"),
           "APPDATA": str(folder / "home/roaming"), "LOCALAPPDATA": str(folder / "home/local"),
           "TEMP": str(folder / "temp"), "TMP": str(folder / "temp"), "SPACEDIVE_ROUTE": "prefer"}
    opts = dict(env=env, cwd=str(ROOT), creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL)
    digest = None
    with process([str(CORE), "--mcp", "--client", host], opts) as wire:
        for raw in sys.stdin.buffer:
            require(len(raw) < 1048576, "oversized_request")
            msg = strict_json(raw)
            method = msg.get("method")
            if "id" not in msg:
                if method == "notifications/initialized":
                    wire.send(method, {}, notify=True)
                continue
            reply = {"jsonrpc": "2.0", "id": msg["id"]}
            if method in ("initialize", "tools/list", "ping"):
                # Only the normal metadata handshake can reach this unmodified release process.
                body, _, _ = wire.call(method, msg.get("params", {}) if method == "initialize" else {})
                if method == "initialize":
                    require(body.get("serverInfo", {}).get("name") == "spacedive", "wrong_server")
                if method == "tools/list":
                    digest = catalog_hash(body)
                    event(folder / "events.jsonl", catalog=digest)
                reply["result"] = body
            elif method == "tools/call" and digest:
                reply["result"] = once(folder, msg.get("params"), digest)
            else:
                reply["error"] = {"code": -32601, "message": "Unavailable"}
            print(canonical(reply), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2])
