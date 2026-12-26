"""Local authorization and a single-use Excel batch. This layer accepts no client 'yes'."""
from __future__ import annotations

import ctypes
import time
import unicodedata

from . import excel_native, limits, logbook, rules
from .turns import Turn

# A separate byte in the existing process-scoped Windows lock file.
EXCEL = 2
PROMPT_TITLE = "spacedive  ·  Excel"


def refused(reason):
    return {"status": "not_run", "verified": False, "saved": False, "reason": reason}


def validate(args):
    """Pure, including on a headless machine. No COM, focus change, or user prompts."""
    if type(args) is not dict or args.keys() != {"mode", "request", "table"}:
        return refused("invalid_arguments")
    request, table = args["request"], args["table"]
    if (type(request) is not str or not request.strip() or len(request) > 16384 or
            args["mode"] not in ("preview", "apply") or type(table) is not dict or "start" not in table):
        return refused("invalid_arguments")
    if limits.show_only(request):
        return refused("read_only_request")
    for field in ("workbook", "sheet"):
        text = table.get(field)
        if not isinstance(text, str) or any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in text):
            return refused("invalid_target")
    return excel_native.describe(table)


def _prompt(table, plan):
    """A local, default-deny decision for this exact request, never text from an agent."""
    from ctypes import wintypes

    zh = logbook.chinese()
    def tr(c, e):
        return c if zh else e

    target = tr("工作簿", "Workbook") + "\n" + table["workbook"]
    target += "\n\n" + tr("仅写入空单元格", "Empty cells only") + f'  {table["sheet"]}   {plan["range"]}'
    if source := table.get("source"):
        target += "\n" + tr("读取本表执行时的值", "Read from this sheet at execution") + f"  {source}"
    else:
        target += "\n" + tr("由助手提供的数据行数", "Data rows supplied by the agent") + f'  {plan["rows"]}'
    if order := table.get("sort_by"):
        target += "\n" + tr("排序列", "Sort column") + f"  {order} " + ("↓" if table.get("descending") else "↑")
    if add := table.get("sum_by"):
        target += "\n" + tr("求和列", "Sum column") + f"  {add}"
        target += "\n" + tr("合计值将返回给助手。", "The total will be returned to the agent.")
    target += "\n\n" + (tr("写入后将保存整本工作簿。", "Save the entire workbook after writing.") if table.get("save")
                          else tr("仅修改打开的工作簿，不保存。", "Change the open workbook without saving."))
    target += "\n" + tr("可能清空 Excel 撤销历史。允许本次写入吗？60 秒后自动拒绝。", "May clear Excel undo history. Allow this write once? Declines in 60 seconds.")
    try:
        dialog = ctypes.WinDLL("user32").MessageBoxTimeoutW
        dialog.restype = ctypes.c_int
        dialog.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                           wintypes.UINT, wintypes.WORD, wintypes.DWORD)
        return dialog(None, target, PROMPT_TITLE, 0x104 | 0x30 | 0x40000, 0, 60000) == 6
    except (OSError, AttributeError):
        return False


def execute(hands, args):
    """Only called inside the MCP worker thread. Readers never inherit a write permit."""
    plan = validate(args)
    if plan["status"] != "ready" or args["mode"] == "preview":
        return plan
    table = args["table"]
    if hands.busy or hands.halted or hands.unwanted() or hands.request or hands.open or hands.hand.file is not None:
        return refused("finish_previous_task")
    if hands._shut_off() or hands._shut("excel.exe") or not rules.host_allowed("execute", "excel.exe", writing=True):
        return refused("permission_denied")
    if hands._consent(hands.P.user32.GetForegroundWindow() or 0):
        return refused("system_prompt")
    # Bind the exact visible window before prompting. Never use ActiveWorkbook.
    window = excel_native.resolve(table)
    if not window:
        return refused("no_unique_open_workbook")
    pid = hands.P.window_pid(window)
    lock = Turn(EXCEL)
    if not lock.take() or lock.file is None:
        return refused("busy")
    control = hands.ex.control
    began = time.monotonic()
    hands.busy = True
    hands.request = args["request"]
    control.stop.clear()
    approved = False

    def current():
        if (hands.unwanted() or control.stop.is_set() or hands.halted or
                not pid or hands.P.window_pid(window) != pid or
                not hands.P.user32.IsWindowVisible(window) or hands.P.user32.IsIconic(window) or hands.P._cloaked(window) or
                hands.P.process_name(pid).lower() != "excel.exe" or
                hands._consent(hands.P.user32.GetForegroundWindow() or 0)):
            return False
        policy = rules.load(hands.rules)
        hands.book.on = policy.logbook
        return not policy.wrong and "excel.exe" not in policy.closed and rules.host_allowed("execute", "excel.exe", writing=True)

    def permitted():
        return approved is True and lock.file is not None and hands.hand.file is not None and current()

    try:
        # Do not let a concurrent spacedive UI batch press the approval button.
        if not current() or not hands.hand.take() or hands.hand.file is None:
            return refused("busy_or_stopped")
        approved = _prompt(table, plan)
        if not approved or not permitted():
            return refused("declined_or_stopped")
        if excel_native.resolve(table) != window:
            return refused("target_changed")
        # Record scope only, never raw cell data, paths or a copy of the user's text.
        hands.book.begin(f'Excel {plan["range"]} ({plan["rows"]})', True)
        result = excel_native.run(window, table, guard=permitted)
        outcome = result.get("status", "uncertain")
        hands.book.end("done" if outcome == "verified" else "open", int(outcome == "verified"), 1, time.monotonic() - began)
        if hands.book.trouble:
            result["warning"] = "local_log_unavailable"
        return result
    except Exception:
        return {"status": "uncertain", "verified": False, "reason": "inspect_before_retry"}
    finally:
        hands.at = time.monotonic()
        hands.busy, hands.request, hands.seen = False, "", None
        if hands.hand.file is not None:
            hands.hand.leave()
        lock.leave()
