"""Windows registration dialog. No Qt, Tk, browser, or desktop-control tool is needed."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
from queue import SimpleQueue
import struct
import sys
import threading

from . import connect

NAMES = {"codex": "Codex", "claude": "Claude Code", "cursor": "Cursor", "claude-desktop": "Claude Desktop"}
MODES = {"prefer": "优先", "adaptive": "自适应"}
LABELS = {
    "not_detected": "未检测到",
    "available": "可接入",
    "managed": "已接入",
    "external": "已有其他接入方式",
    "update": "可更新或修复",
    "conflict": "有冲突，已保留原设置",
    "error": "无法读写设置",
}
HELP = {
    "Another copy": "请先在原来的 spacedive 安装目录里断开。",
    "An existing": "已有同名 MCP 服务，请先核对原接入方式。",
    "The server was edited": "服务器配置已被手动修改，请核对后手动处理。",
    "The managed Codex": "Codex 配置里这段内容有变，请手动核对。",
    "The desktop skill": "已有同名技能，或技能曾被改动，请手动核对。",
    "A local Claude": "有 Claude 项目单独接入过 spacedive，请先核对项目设置。",
    "The Claude Code plugin": "Claude Code 插件已经提供 spacedive，无需重复接入。",
    "A Claude Desktop extension": "Claude Desktop 扩展已提供 spacedive，请先检查扩展列表。",
    "The user disabled": "你在 Codex 中停用了这项技能，设置已保留。",
    "A spacedive server": "已有另一个名字的 spacedive 服务，请先核对。",
    "There is already": "个人技能目录已包含 spacedive，请先核对。",
    "The bundled MCP": "本机的桌面服务未通过检查。请确认安装完整后重试。",
    "Settings unavailable": "请关闭正在使用配置的程序，检查读写权限后重试。",
    "Invalid client": "配置或接入记录格式有误，请检查文件。",
}
CHECK, CLOSE, ADD, REMOVE, SUMMARY, DETAILS = 1, 2, 3, 4, 5, 6
PREFER, ADAPTIVE, LOCATIONS = 7, 8, 9
ICON, BRAND, SUBTITLE, VERSION, CLIENT_TITLE, CLIENT_BOX, MODE_TITLE, MODE_HELP, CONSENT = range(10, 19)
MODE_LABEL = {
    "prefer": "优先模式接入 MCP，并安装本地技能。Claude Desktop 使用 MCP 提示。",
    "adaptive": "仅接入 MCP，由助手自行选择工具。已有的个人技能会保留。",
}
CHOICE, STATUS = 100, 200
FINISHED = 0x8001  # WM_APP + 1


def eligible(rows, selected, action, mode="prefer"):
    allowed = {"available", "update"} if action == "connect" else {"managed", "update"}
    return [r["client"] for r in rows if r["client"] in selected and (
        r["state"] in allowed or action == "connect" and r["state"] == "managed" and r["mode"] != mode)]


def helper(detail):
    return next((text for prefix, text in HELP.items() if detail.startswith(prefix)), detail)


def inspect(action="status", clients=(), *, profile=None, mode="prefer", show_paths=False):
    """Only an explicit connect/disconnect action may write host settings."""
    changed, messages = [], []
    if action in {"connect", "disconnect"}:
        results = connect.manage(action, clients, apply=True, profile=profile,
                                 mode=mode if action == "connect" else None)
        changed = [NAMES[r["client"]] for r in results if r["changed"]]
        for result in results:
            if result["state"] in ("conflict", "error"):
                messages.append(NAMES[result["client"]] + "　" + helper(result["detail"]))
    rows = connect.manage(profile=profile)
    if action == "check":
        managed = [row for row in rows if row["state"] == "managed"]
        try:
            if not managed:
                connect.verify(connect._entry(None))
            for row in managed:
                connect.verify(connect._route(connect._entry(None), row["client"], row["mode"]))
        except connect.Conflict as e:
            messages.append(helper(str(e)))
    if changed:
        prefix = "已接入 " if action == "connect" else "已断开 "
        summary = prefix + "、".join(changed) + "。请重载客户端或新开会话。"
        if messages:
            summary += "部分操作未完成，见下方说明。"
    elif messages:
        summary = "未完成，请查看下方说明。"
    elif action == "check":
        summary = "本机服务检查通过。请在客户端中确认工具可用。"
    elif all(r["state"] == "not_detected" for r in rows):
        summary = "没有检测到客户端。请先安装或打开一次，随后点「复查」。"
    elif any(r["state"] in ("conflict", "error") for r in rows):
        summary = "部分助手暂时无法接入，点「查看详情」核对原有设置。"
    elif any(r["state"] == "managed" for r in rows):
        summary = "勾选已接入的助手，即可切换模式或断开并还原配置。"
    else:
        summary = "只勾选你信任的助手。接入后请重载客户端或新开会话。"
    for row in rows:
        if row["state"] in {"conflict", "error"}:
            messages.append(NAMES[row["client"]] + "　" + helper(row["detail"]))
    for row in rows:
        if show_paths and row["detected"]:
            detail = NAMES[row["client"]] + "\r\n" + row["config"]
            if row["skill"] and (mode == "prefer" or row["skill_managed"]):
                detail += "\r\n" + row["skill"]
            messages.append(detail)
    if not messages and not show_paths:
        messages.append("只修改所选助手的个人配置。重载客户端或新开会话后生效。\r\n"
                        "助手会自行选择工具。你可以随时断开并还原设置。")
    return rows, summary, "\r\n\r\n".join(dict.fromkeys(messages)) or "还没有检测到本机配置。"


def _version():
    from .config import VERSION as app_version
    try:
        version = (connect.ROOT / "core-version.txt").read_text("ascii").strip()
        if len(version) <= 20 and version.replace(".", "").isdigit():
            return version
    except (OSError, UnicodeError):
        pass
    return app_version


def template():
    """Standard Win32 dialog and controls in font-relative dialog units."""
    def wide(s):
        return (s + "\0").encode("utf-16le")

    button, edit, label = 0x80, 0x81, 0x82
    tab, no_prefix = 0x10000, 0x80  # WS_TABSTOP and SS_NOPREFIX
    brand_x = 44 if (connect.ROOT / "Agent.ico").is_file() else 14
    controls = [
        (label, ICON, 0x203, 11, 7, 29, 28, ""),  # SS_ICON | SS_CENTERIMAGE
        (label, BRAND, no_prefix, brand_x, 7, 122, 17, "Spacedive"),
        (label, SUBTITLE, no_prefix, brand_x + 1, 25, 122, 11, "本地桌面工具"),
        (label, VERSION, no_prefix | 2, 168, 16, 122, 12, _version() + "   /   Windows x64"),
        (label, CLIENT_TITLE, no_prefix, 14, 43, 166, 12, "选择接入的助手"),
        (button, LOCATIONS, tab, 227, 39, 63, 16, "查看详情"),
        (label, CLIENT_BOX, 0x12, 14, 58, 276, 66, ""),  # SS_ETCHEDFRAME
    ]
    for i, name in enumerate(connect.CLIENTS):
        controls += [
            (button, CHOICE + i, tab | 0x20003, 22, 61 + 15 * i, 110, 14, NAMES[name]),  # BS_AUTOCHECKBOX
            (label, STATUS + i, no_prefix | 2, 137, 63 + 15 * i, 145, 12, "正在检测…"),
        ]
    controls += [
        (edit, DETAILS, tab | 0xA00844, 14, 58, 276, 66, ""),
        (label, MODE_TITLE, no_prefix, 14, 133, 51, 13, "工具选择"),
        (button, PREFER, tab | 0x20009, 74, 131, 120, 14, "优先使用 Spacedive"),
        (button, ADAPTIVE, tab | 9, 203, 131, 87, 14, "自适应"),
        (label, MODE_HELP, no_prefix, 14, 149, 276, 14, MODE_LABEL["prefer"]),
        (label, CONSENT, no_prefix, 14, 168, 276, 22,
         "确认后，所选助手就能通过 Spacedive 操作这台电脑。\r\n窗口内容可能发送给对应模型。保留客户端的工具选择和权限审批。"),
        (label, SUMMARY, no_prefix, 14, 191, 276, 20, "正在检测本机上的 AI 助手…"),
        (button, CLOSE, tab | 0x20000, 14, 216, 45, 20, "关闭"),
        (button, CHECK, tab, 92, 216, 46, 20, "复查(&R)"),
        (button, REMOVE, tab, 143, 216, 67, 20, "断开并还原(&D)"),
        (button, ADD, tab | 1, 215, 216, 75, 20, "一键接入(&A)"),
    ]
    # WS_POPUP | WS_CAPTION | WS_SYSMENU | DS_CENTER | DS_SETFONT | DS_MODALFRAME
    buf = bytearray(struct.pack("<IIHhhhhHH", 0x80C808C0, 0, len(controls), 0, 0, 304, 248, 0, 0))
    buf += wide("Spacedive    ·    接入 AI 助手") + struct.pack("<H", 9) + wide("Microsoft YaHei UI")
    for kind, ident, style, x, y, width, height, text in controls:
        buf += b"\0" * (-len(buf) % 4)
        base = 0x40000000 if ident == DETAILS else 0x50000000
        buf += struct.pack("<IIhhhhHHH", base | style, 0, x, y, width, height, ident, 0xffff, kind)
        buf += wide(text) + b"\0\0"
    return bytes(buf)


def _dark_theme():
    import winreg
    try:
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


class _Contrast(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("scheme", w.LPWSTR)]


class _Header(ctypes.Structure):
    _fields_ = [("sender", w.HWND), ("ident", w.WPARAM), ("code", w.UINT)]


class _Draw(ctypes.Structure):
    _fields_ = [("header", _Header), ("stage", w.DWORD), ("dc", w.HDC), ("rect", w.RECT),
                ("item", w.WPARAM), ("state", w.UINT), ("param", w.LPARAM)]


class _Appearance:
    """Use native controls and their original accessibility tree, including in high contrast."""
    def __init__(self, user):
        self.user = user
        self.gdi = gdi = ctypes.WinDLL("gdi32")
        self.objects = []
        self.icon = None
        user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user.GetDpiForWindow.argtypes = [w.HWND]
        user.GetDlgCtrlID.argtypes = [w.HWND]
        user.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        user.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
        user.LoadImageW.restype = w.HANDLE
        user.DestroyIcon.argtypes = [w.HANDLE]
        user.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
        user.DrawTextW.argtypes = [w.HDC, w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.RECT), w.UINT]
        user.DrawFocusRect.argtypes = [w.HDC, ctypes.POINTER(w.RECT)]
        user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        gdi.CreateFontW.argtypes = [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]
        gdi.CreateFontW.restype = w.HANDLE
        gdi.CreateSolidBrush.argtypes = [w.DWORD]
        gdi.CreateSolidBrush.restype = w.HANDLE
        gdi.SelectObject.argtypes = [w.HDC, w.HANDLE]
        gdi.SelectObject.restype = w.HANDLE
        gdi.GetStockObject.restype = w.HANDLE
        gdi.DeleteObject.argtypes = [w.HANDLE]
        gdi.SetTextColor.argtypes = gdi.SetBkColor.argtypes = [w.HDC, w.DWORD]
        gdi.SetBkMode.argtypes = [w.HDC, ctypes.c_int]
        gdi.RoundRect.argtypes = [w.HDC] + [ctypes.c_int] * 6
        gdi.SaveDC.argtypes = [w.HDC]
        gdi.RestoreDC.argtypes = [w.HDC, ctypes.c_int]
        high = _Contrast(ctypes.sizeof(_Contrast), 0, None)
        self.system = (not user.SystemParametersInfoW(0x42, high.size, ctypes.byref(high), 0)
                       or bool(high.flags & 1))
        self.dark = not self.system and _dark_theme()
        # Win32 COLORREF values are stored as 0x00BBGGRR.
        self.bg, self.fg, self.muted = ((0x202020, 0xFAFAFA, 0xD1CCCC) if self.dark
                                        else (0xFFFFFF, 0x201B18, 0x655951))
        self.background = self.brush(self.bg)
        self.primary = self.brush(0xBF6500 if not self.dark else 0xD87500)
        self.pressed = self.brush(0x944D00)

    def brush(self, color):
        handle = self.gdi.CreateSolidBrush(color)
        self.objects.append(handle)
        return handle

    def attach(self, hwnd):
        user = self.user
        dpi = user.GetDpiForWindow(hwnd) or 96
        for points, face, targets in [(17, "Segoe UI", (BRAND,)),
                                      (9, "Microsoft YaHei UI", (CLIENT_TITLE, MODE_TITLE, ADD))]:
            font = self.gdi.CreateFontW(-round(dpi * points / 72), 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, face)
            if font:
                self.objects.append(font)
                for target in targets:
                    user.SendMessageW(user.GetDlgItem(hwnd, target), 0x30, font, 1)  # WM_SETFONT
        size = round(dpi * 50 / 96)
        self.icon = user.LoadImageW(None, str(connect.ROOT / "Agent.ico"), 1, size, size, 0x10)
        if self.icon:
            user.SendMessageW(user.GetDlgItem(hwnd, ICON), 0x170, self.icon, 0)  # STM_SETICON
        if self.dark:
            dark = w.BOOL(1)
            dwm = ctypes.WinDLL("dwmapi")
            dwm.DwmSetWindowAttribute(w.HWND(hwnd), 20, ctypes.byref(dark), ctypes.sizeof(dark))
            theme = ctypes.WinDLL("uxtheme").SetWindowTheme
            theme.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR]
            for ident in (ADD, REMOVE, CHECK, CLOSE, LOCATIONS, DETAILS, PREFER, ADAPTIVE,
                          *(CHOICE + i for i in range(len(connect.CLIENTS)))):
                if ident in (PREFER, ADAPTIVE):
                    # Explorer themes can paint a black radio caption on a dark
                    # background. Classic radio controls respect WM_CTLCOLORBTN.
                    theme(user.GetDlgItem(hwnd, ident), "", "")
                else:
                    theme(user.GetDlgItem(hwnd, ident), "DarkMode_Explorer", None)

    def colors(self, dc, control):
        ident = self.user.GetDlgCtrlID(control) if control else 0
        secondary = ident in (SUBTITLE, VERSION, MODE_HELP, SUMMARY) or STATUS <= ident < STATUS + len(connect.CLIENTS)
        self.gdi.SetTextColor(dc, self.muted if secondary else self.fg)
        self.gdi.SetBkColor(dc, self.bg)
        return self.background

    def primary_button(self, hwnd, param):
        # NM_CUSTOMDRAW leaves keyboard, focus, enabled and Invoke behavior with
        # the ordinary default push button. Disabled/high-contrast use Windows.
        header = _Header.from_address(param)
        if header.code != 0xfffffff4 or header.ident != ADD:
            return False
        draw = _Draw.from_address(param)
        if draw.stage != 1 or draw.state & 4:
            return False
        dc, r, gdi = draw.dc, draw.rect, self.gdi
        text = ctypes.create_unicode_buffer(64)
        self.user.GetWindowTextW(header.sender, text, len(text))
        saved = gdi.SaveDC(dc)
        gdi.SelectObject(dc, gdi.GetStockObject(8))  # NULL_PEN
        gdi.SelectObject(dc, self.pressed if draw.state & 1 else self.primary)
        gdi.RoundRect(dc, r.left, r.top, r.right, r.bottom, 10, 10)
        gdi.SetBkMode(dc, 1)
        gdi.SetTextColor(dc, 0xFFFFFF)
        self.user.DrawTextW(dc, text.value, -1, ctypes.byref(r), 0x25)
        if draw.state & 0x10:
            focus = w.RECT(r.left + 4, r.top + 4, r.right - 4, r.bottom - 4)
            self.user.DrawFocusRect(dc, ctypes.byref(focus))
        gdi.RestoreDC(dc, saved)
        self.user.SetWindowLongPtrW(hwnd, 0, 4)  # DWLP_MSGRESULT = CDRF_SKIPDEFAULT
        return True

    def close(self):
        if self.icon:
            self.user.DestroyIcon(self.icon)
        for obj in self.objects:
            if obj:
                self.gdi.DeleteObject(obj)


def main():
    if sys.platform != "win32":
        return 2
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handler = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    kernel.GetModuleHandleW.restype = w.HMODULE
    user.DialogBoxIndirectParamW.argtypes = [w.HINSTANCE, ctypes.c_void_p, w.HWND, handler, w.LPARAM]
    user.DialogBoxIndirectParamW.restype = ctypes.c_ssize_t
    user.GetDlgItem.argtypes = [w.HWND, ctypes.c_int]
    user.GetDlgItem.restype = w.HWND
    user.EndDialog.argtypes = [w.HWND, ctypes.c_ssize_t]
    user.EnableWindow.argtypes = [w.HWND, w.BOOL]
    user.CheckDlgButton.argtypes = [w.HWND, ctypes.c_int, w.UINT]
    user.IsDlgButtonChecked.argtypes = [w.HWND, ctypes.c_int]
    user.SetDlgItemTextW.argtypes = [w.HWND, ctypes.c_int, w.LPCWSTR]
    user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user.MessageBoxW.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT]
    user.SetProcessDPIAware()
    style = _Appearance(user)
    results = SimpleQueue()
    rows, busy, show_paths = [], False, False

    def checked(hwnd):
        return [key for i, key in enumerate(connect.CLIENTS) if user.IsDlgButtonChecked(hwnd, CHOICE + i)]

    def mode(hwnd):
        return "adaptive" if user.IsDlgButtonChecked(hwnd, ADAPTIVE) else "prefer"

    def buttons(hwnd):
        selected = checked(hwnd)
        user.SetDlgItemTextW(hwnd, MODE_HELP, MODE_LABEL[mode(hwnd)])
        user.SetDlgItemTextW(hwnd, CLIENT_TITLE, "个人配置位置" if show_paths else "选择接入的助手")
        user.ShowWindow(user.GetDlgItem(hwnd, DETAILS), 5 if show_paths else 0)
        user.ShowWindow(user.GetDlgItem(hwnd, CLIENT_BOX), 0 if show_paths else 5)
        for ident in (PREFER, ADAPTIVE, LOCATIONS):
            user.EnableWindow(user.GetDlgItem(hwnd, ident), not busy)
        for i in range(len(connect.CLIENTS)):
            for ident in (CHOICE + i, STATUS + i):
                user.ShowWindow(user.GetDlgItem(hwnd, ident), 0 if show_paths else 5)
            ok = rows and rows[i]["state"] in ("available", "managed", "update")
            user.EnableWindow(user.GetDlgItem(hwnd, CHOICE + i), bool(ok) and not busy)
        for ident, action in [(CHECK, None), (CLOSE, None), (ADD, "connect"), (REMOVE, "disconnect")]:
            ok = not busy and (not action or not show_paths and bool(eligible(rows, selected, action, mode(hwnd))))
            user.EnableWindow(user.GetDlgItem(hwnd, ident), ok)

    def start(hwnd, action, clients=()):
        nonlocal busy
        requested_mode = mode(hwnd)
        busy = True
        buttons(hwnd)
        user.SetDlgItemTextW(hwnd, SUMMARY, "正在检查…" if action in ("check", "status") else "正在更新所选助手的接入设置…")

        def work():
            try:
                result = inspect(action, clients, mode=requested_mode, show_paths=show_paths)
            except Exception as exc:
                # Never show an exception containing private host configuration.
                result = ([], "接入设置无法完成。请关闭客户端后点「复查」。", type(exc).__name__)
            results.put(result)
            user.PostMessageW(hwnd, FINISHED, 0, 0)

        threading.Thread(target=work, daemon=False).start()

    @handler
    def dialog(hwnd, message, wp, lp):
        nonlocal rows, busy, show_paths
        if message == 0x110:  # WM_INITDIALOG
            style.attach(hwnd)
            user.CheckDlgButton(hwnd, PREFER, 1)
            start(hwnd, "status")
            return 1
        if not style.system and message in (0x133, 0x135, 0x136, 0x138):  # WM_CTLCOLOR*
            return style.colors(wp, lp)
        if not style.system and message == 0x4e and lp and style.primary_button(hwnd, lp):
            return 1
        if message == FINISHED:
            previous, selected = rows, checked(hwnd)
            rows, summary, info = results.get()
            busy = False
            user.SetDlgItemTextW(hwnd, SUMMARY, summary)
            user.SetDlgItemTextW(hwnd, DETAILS, info)
            for i in range(len(connect.CLIENTS)):
                state = rows[i]["state"] if rows else "error"
                label = LABELS[state]
                if state in ("managed", "update"):
                    label += "  ·  " + MODES[rows[i]["mode"]]
                user.SetDlgItemTextW(hwnd, STATUS + i, label)
                # A refresh must not reselect a host the person unchecked, or turn an
                # installation choice into a pending disconnect.
                keep = (connect.CLIENTS[i] in selected and previous[i]["state"] == state
                        if previous else state == "available")
                user.CheckDlgButton(hwnd, CHOICE + i, int(keep))
            buttons(hwnd)
            return 1
        if message == 0x10 or (message == 0x111 and wp & 0xffff == CLOSE):
            if not busy:
                user.EndDialog(hwnd, 0)
            return 1
        if message == 0x111 and not busy and wp >> 16 == 0:  # WM_COMMAND, BN_CLICKED
            ident = wp & 0xffff
            if ident == CHECK:
                start(hwnd, "check")
            elif ident in (ADD, REMOVE) and not show_paths:
                action = "connect" if ident == ADD else "disconnect"
                names = eligible(rows, checked(hwnd), action, mode(hwnd))
                if names:
                    start(hwnd, action, names)
            elif ident in (PREFER, ADAPTIVE):
                start(hwnd, "status")
            elif ident == LOCATIONS:
                show_paths = not show_paths
                user.SetDlgItemTextW(hwnd, LOCATIONS, "返回列表" if show_paths else "查看详情")
                start(hwnd, "status")
            else:
                buttons(hwnd)
            return 1
        return 0

    try:
        result = user.DialogBoxIndirectParamW(kernel.GetModuleHandleW(None), template(), None, dialog, 0)
    finally:
        style.close()
    if result == -1:
        user.MessageBoxW(None, "无法打开接入窗口。请运行 python -m spacedive.connect --help。", "spacedive", 0x10)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
