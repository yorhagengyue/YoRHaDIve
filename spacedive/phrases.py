"""The words shown on screen: what it is doing right now, in the user's language.

Text only appears when the person needs it:
- what it is doing, once a task has been running long enough to wonder (in the state pill);
- an answer to a question;
- a question back, before anything that cannot be undone;
- why it has stopped (the person took over, or said "wait") and how to go on;
- that something it heard was not taken as a request, with a way to say "yes it was".
Everything else stays silent.
"""
from __future__ import annotations

import re

from . import system
from .commands import Command
from .logbook import GONE

_KEY = {"ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "win": "Win", "enter": "回车", "esc": "Esc", "tab": "Tab",
        "space": "空格", "backspace": "退格", "delete": "Delete", "up": "↑", "down": "↓", "left": "←", "right": "→",
        "pagedown": "PageDown", "pageup": "PageUp", "home": "Home", "end": "End", "plus": "+", "minus": "-",
        "volumeup": "音量+", "volumedown": "音量-", "mute": "静音", "playpause": "播放/暂停", **system.KEYS}
_SHORTCUT = {"ctrl+c": "复制", "ctrl+v": "粘贴", "ctrl+x": "剪切", "ctrl+z": "撤销", "ctrl+y": "重做", "ctrl+a": "全选",
             "ctrl+s": "保存", "ctrl+t": "新标签页", "ctrl+w": "关标签页", "ctrl+l": "到地址栏", "ctrl+f": "查找",
             "alt+f4": "关窗口", "alt+left": "后退", "alt+right": "前进", "alt+up": "上一级", "alt+tab": "切换窗口",
             "f5": "刷新", "f2": "重命名", "ctrl+shift+n": "新建文件夹", "win+left": "靠左", "win+right": "靠右",
             "win+up": "最大化", "win+down": "还原", "win+d": "显示桌面", "ctrl+end": "到底部", "ctrl+home": "到顶部",
             "ctrl+tab": "下一个标签页", "ctrl+shift+tab": "上一个标签页", "win": "开始菜单", "win+shift+s": "截图",
             "enter": "回车", "esc": "Esc", "delete": "删除", **system.SHORTCUTS}


# programs by the name people call them, for the line that says what is being opened
_APP = {"calculator": "计算器", "calc": "计算器", "notepad": "记事本", "paint": "画图", "file explorer": "资源管理器",
        "settings": "设置", "this pc": "此电脑", "downloads": "下载", "documents": "文档", "recycle bin": "回收站",
        "terminal": "终端", "task manager": "任务管理器", "chrome": "Chrome", "edge": "Edge", **system.APPS}


def clip(s: str, n: int = 14) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 1] + "…"


def key_name(combo: str) -> str:
    return _SHORTCUT.get(combo) or "+".join(_KEY.get(k, k.upper() if len(k) == 1 else k.capitalize()) for k in combo.split("+"))


def describe(c: Command, name: str = "") -> str:
    """One short line for what a command does, or "" for steps nobody needs to read about."""
    op = c.op
    if GONE in c.text and op in ("type", "key", "keys"):      # (it goes into a box for a secret)
        return f"输入 {GONE}"
    target = clip(name or c.name)
    if op == "saveas":
        return "另存为 " + clip(c.text.replace("/", chr(92)).rsplit(chr(92), 1)[-1])
    if op == "click":
        return f"点「{target}」" if target else "点击"
    if op == "turn":
        return ("打开" if c.mode == "on" else "关闭") + (f"「{target}」" if target else "开关")
    if op == "expect" and c.mode and c.amount >= 5000:
        return f"等「{clip(c.text)}」" + ("消失" if c.mode == "gone" else "")
    if op == "cclick":
        return f"加选「{target}」" if target else "加选"
    if op == "sclick":
        return f"连选到「{target}」" if target else "连选"
    if op == "dclick":
        return f"双击「{target}」" if target else "双击"
    if op == "rclick":
        return f"右键「{target}」" if target else "右键"
    if op == "drag":
        return f"拖动「{target}」" if target else "拖动"
    if op in ("tap", "dtap", "rtap"):
        return "点画面上的位置"
    if op == "swipe":
        return "在画面上拖动"
    if op == "type":
        return f"输入「{clip(c.text, 12)}」"
    if op == "replace":
        return f"改成「{clip(c.text, 12)}」" if c.text.strip() else f"删掉「{clip(c.name, 12)}」"
    if op == "key":
        return key_name(c.text) if c.text in _SHORTCUT else f"按 {key_name(c.text)}"
    if op == "keys":
        # a sum typed on the number pad reads as the sum
        sym = {"multiply": "×", "divide": "÷", "add": "+", "subtract": "−", "decimal": ".", "enter": "="}
        out = "".join(k[3:] if k.startswith("num") else f" {sym[k]} " if k in sym and k != "decimal" else sym.get(k, "")
                      for k in c.text.split() if k != "esc")
        return f"按 {' '.join(out.split())}" if out.strip() else "按键"
    if op == "open":
        t = c.text
        if t.lower().startswith(system.SETTINGS_PAGE):
            return "打开设置页"
        if re.match(r"^[A-Za-z]:\\", t):
            return f"打开 {clip(t.rstrip(chr(92)).rsplit(chr(92), 1)[-1] or t, 16)}"
        return f"打开 {clip(_APP.get(t.lower(), t), 16)}"
    if op == "uninstall":
        return f"卸载 {clip(c.text, 16)}"
    if op == "switch":
        return f"切到 {clip(_APP.get(c.text.lower(), c.text), 16)}"
    if op == "scroll":
        return {"up": "向上滚动", "down": "向下滚动", "left": "向左滚动", "right": "向右滚动"}.get(c.direction, "滚动")
    if op == "folders":
        names = c.text.split("\n")
        return f"新建文件夹「{clip(names[0], 12)}」" if len(names) == 1 else f"新建 {len(names)} 个文件夹"
    if op == "maximize":
        return "最大化"
    if op == "minimize":
        return "最小化"
    return ""
