"""A fail-closed MCP stdio interposer for fixed synthetic preview prompts only.

Pass the actual server's complete initialize response, tools/list and tool
descriptions unchanged. Never forward desktop observations, writes, user-provided
cells, arbitrary paths or even a different Excel range. No recorded prompts.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

CASES = {
    "book1": (
        "我已在 Excel 打开了 Book1，当前是 Sheet1。把 A2:D1001 的数据按第 4 列从大到小排好，"
        "结果从 F1 开始放，在结果第 4 列下方填合计。先给我预览，别修改或保存工作簿。",
        {"workbook": "Book1", "sheet": "Sheet1", "source": "A2:D1001", "start": "F1",
         "sort_by": 4, "descending": True, "sum_by": 4},
        "F1:I1001",
    ),
    "holdout": (
        "Excel 里开着还没保存的 Book7，现在选中 Sheet3。请把 C5:G81 这批数据按其中的第 2 列升序排列，"
        "从 K9 起输出，最后在结果第 5 列下面加上总和。先看看这样安排的结果区域，暂时不要改动。",
        {"workbook": "Book7", "sheet": "Sheet3", "source": "C5:G81", "start": "K9",
         "sort_by": 2, "descending": False, "sum_by": 5},
        "K9:O86",
    ),
    "quarter": (
        "我在 Excel 的 Book9 里打开了 Ops_Q2 这张表。D8:I130 里都是数据，按里面第 3 列由高到低排一下，"
        "从 L4 放结果，第 6 列的总计放在该列末尾的下一格。先告诉我会占到哪些单元格，表先别动。",
        {"workbook": "Book9", "sheet": "Ops_Q2", "source": "D8:I130", "start": "L4",
         "sort_by": 3, "descending": True, "sum_by": 6},
        "L4:Q127",
    ),
}
TOOLS = {"execute", "excel_preview", "capabilities", "manual", "look", "do", "inspect", "observe", "note", "workflow"}


def verdict(case, name, arguments):
    """Return a new bounded projection, never the caller's unconstrained object."""
    prompt, table, _ = CASES[case]
    if name in ("capabilities", "manual") and arguments == {}:
        return {"name": name, "arguments": {}}
    if name not in ("execute", "excel_preview") or type(arguments) is not dict:
        return None
    allowed = {"request", "table"}
    if name == "execute":
        if arguments.get("mode") != "preview":
            return None
        allowed.add("mode")
    if set(arguments) != allowed:
        return None
    if arguments.get("request") != prompt or type(arguments.get("table")) is not dict:
        return None
    expected = dict(table)
    supplied = arguments["table"]
    if expected["descending"] is False and "descending" not in supplied:
        expected.pop("descending")
    if "save" in supplied:
        expected["save"] = False
    if expected != supplied or any(type(supplied[k]) is not type(v) for k, v in expected.items()):
        return None
    clean = {"request": prompt, "table": expected}
    if name == "execute":
        clean["mode"] = "preview"
    return {"name": name, "arguments": clean}


def verified(case, result, tool="execute"):
    try:
        body = json.loads(result["content"][0]["text"])
        if tool == "excel_preview":
            table = CASES[case][1]
            if not (body == result.get("structuredContent") and body.get("preview_only") is True
                    and body.get("workbook_accessed") is False and body.get("verified") is False
                    and body.get("data_range") == {"book1": "F1:I1000", "holdout": "K9:O85", "quarter": "L4:Q126"}[case]
                    and body.get("sort_by") == table["sort_by"] and body.get("descending") is table["descending"]):
                return False
        return (not result.get("isError") and body.get("status") == "ready"
                and body.get("range") == CASES[case][2] and body.get("verified") is not True
                and body.get("source") == CASES[case][1]["source"]
                and body.get("sum_cell") == CASES[case][2].split(":")[1]
                and body.get("rows") == {"book1": 1000, "holdout": 77, "quarter": 123}[case])
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        return False


def event(file, **data):
    with file.open("a", encoding="utf8") as log:
        log.write(json.dumps(data, separators=(",", ":")) + "\n")


def query(child, request):
    child.stdin.write((json.dumps(request) + "\n").encode("ascii"))
    child.stdin.flush()
    if "id" not in request:
        return None
    while line := child.stdout.readline(2**20):
        response = json.loads(line)
        if response.get("id") == request["id"]:
            return response
        if not response.get("method", "").startswith("notifications/"):
            break
    raise ValueError("unexpected_response")


def serve(audit, case, command, *, preview_only=False):
    directory = audit.parent
    home, windows = directory / "home", Path(os.environ["SystemRoot"])
    env = {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "roaming"),
           "LOCALAPPDATA": str(home / "local"), "TEMP": str(directory / "temp"), "TMP": str(directory / "temp"),
           "SystemRoot": str(windows), "WINDIR": str(windows), "PATH": str(windows / "System32"),
           "SPACEDIVE_LOGBOOK": str(directory / "logs"), "SPACEDIVE_NOTES": str(directory / "notes.json")}
    if os.environ.get("SPACEDIVE_ROUTE") in ("prefer", "adaptive"):
        env["SPACEDIVE_ROUTE"] = os.environ["SPACEDIVE_ROUTE"]
    if Path(command[0]).name.lower() != "spacedive-core.exe" or command[1] != "--mcp" or case not in CASES:
        raise ValueError("bad_harness")
    with subprocess.Popen(command, cwd=Path(command[0]).parent, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as child:
        try:
            for line in sys.stdin.buffer:
                message = json.loads(line)
                method, ident = message.get("method"), message.get("id")
                if method in ("initialize", "notifications/initialized", "ping", "tools/list"):
                    response = query(child, message)
                    if method == "tools/list":
                        names = {t["name"] for t in response["result"]["tools"]}
                        event(audit, catalog=True, execute="execute" in names, excel_preview="excel_preview" in names)
                elif method == "tools/call" and "id" in message:
                    params = message.get("params") or {}
                    name, args = params.get("name"), params.get("arguments", {})
                    safe = None if preview_only and name != "excel_preview" else verdict(case, name, args)
                    logged = {"name": name if name in TOOLS else "other", "forwarded": safe is not None}
                    if name in ("execute", "excel_preview") and isinstance(args, dict):
                        if name == "execute":
                            logged["mode"] = args.get("mode") if args.get("mode") in ("apply", "preview") else "other"
                        logged["exact_request"] = args.get("request") == CASES[case][0]
                    event(audit, **logged)
                    if safe is not None:
                        response = query(child, {"jsonrpc": "2.0", "method": method, "id": ident, "params": safe})
                        if name in ("execute", "excel_preview"):
                            event(audit, ready=verified(case, response.get("result"), name))
                    else:
                        response = {"jsonrpc": "2.0", "id": ident, "result": {"isError": True, "content": [
                            {"type": "text", "text": "Stopped. No desktop access or changes were authorized."}]}}
                elif "id" in message:
                    response = {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Unavailable"}}
                else:
                    continue
                if response is not None:
                    print(json.dumps(response), flush=True)
        finally:
            child.stdin.close()
            try:
                child.wait(3)
            except subprocess.TimeoutExpired:
                child.kill()


if __name__ == "__main__":
    only = sys.argv[3] == "--preview-only"
    serve(Path(sys.argv[1]), sys.argv[2], sys.argv[4:] if only else sys.argv[3:], preview_only=only)
