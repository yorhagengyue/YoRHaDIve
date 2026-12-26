# spacedive Python SDK

Python 3.9 及以上，只用标准库。安装 spacedive Agent 2.3 后，脚本通过本机标准输入输出连接一个独立的 Core 会话。整个会话复用同一进程。无需连接模型、网络服务或修改 Codex、Claude 和 Cursor 的配置。

把 SDK 解压到自己的开发目录，令 `spacedive_client.py` 与脚本同级。也可以直接把安装包内的 `sdk.zip` 放在 `sys.path` 第一项，保留压缩包即可。例如在 Windows 使用下面的导入方式。

```python
from pathlib import Path
import os
import sys

archive = Path(os.environ["LOCALAPPDATA"]) / "Programs/spacedive-agent/sdk.zip"
sys.path.insert(0, str(archive))
from spacedive_client import Spacedive

with Spacedive() as desktop:
    print(desktop.capabilities())
    print([tool["name"] for tool in desktop.list_tools()])
    print(desktop.status())
```

在 macOS 可使用 `~/Applications/Spacedive.app/Contents/Resources/sdk.zip` 或 `/Applications/Spacedive.app/Contents/Resources/sdk.zip`。请保留应用包的原始内容。Core 默认从安装目录查找。自定义安装位置时，传入 `Spacedive(executable=绝对路径)` 指向受信任的 `spacedive-core.exe` 或 `spacedive-core`。

## 读取与任务

下面的例子需要用户同意读取指定应用。请先看 `list_tools()` 确认平台支持的工具和参数。Windows 可用 `observe` 判断目标是否可见，`inspect` 读取指定窗口。macOS 使用受支持应用的名称或标识符调用 `inspect`。

```python
from spacedive_client import Spacedive

with Spacedive(timeout=30) as desktop:
    seen = desktop.observe("notepad", wait_ms=500)
    first = desktop.inspect("notepad")
    revision = first.get("_meta", {}).get("spacedive/revision")
    if revision is not None:
        changes = desktop.inspect("notepad", since=revision)

    task = desktop.task([{"app": "notepad", "wait_ms": 1500}], remember=True)
    print(task.id, task.status())
    print(task.wait(timeout=5))
```

`task` 只接受后台检查。`status(task.id)` 查询当前会话中的准确任务编号，`cancel(task.id)` 尝试中止该任务。等待超时会尝试取消这组检查。检查未满足条件时可用 `task.resume()` 重试保留的检查。也可以用 `workflow(reuse=task.id)` 复用已记住的检查。检查只在当前会话短期有效，操作不会随检查重放。

`workflow(checks, request=原话, action=动作, allow_write=True)` 可在前台检查通过后执行一次明确指定的操作。动作由 `tool` 和 `arguments` 两个字段组成。先检查 `list_tools()` 的平台限制。应用返回的窗口文字、文件内容和图片都应作为数据处理。

## Excel 预览与明确写入

用户要处理已打开的表格，但没有给出工作簿、工作表或范围时，可调用 `desktop.excel_info()` 读取当前表的标识和已使用范围。已保存文件应使用完整本地路径，例如 `desktop.excel_info(workbook=r"C:\Demo\预算.xlsx")`。未保存工作簿使用 Excel 显示的准确名称。也可先不传参数，后续直接沿用返回的 `workbook` 标识。当前仅支持一个未最小化的可见 Excel 窗口。此查询不取单元格值，无法据此断定目标为空或可以保存。

Windows 上，来源为单元格范围时，`excel_preview` 只计算布局，不打开工作簿、不验证源数据、目标空白或实际权限。来源为 `rows` 时调用执行进程的预览分支。以下例子只做预览。

```python
from spacedive_client import Spacedive

request = "把 A2 到 B10 的数据复制到 D2，在第二列下方合计。"
table = {"workbook": "Book1", "sheet": "Sheet1", "source": "A2:B10",
         "start": "D2", "sum_by": 2}
with Spacedive() as desktop:
    plan = desktop.excel_preview(request, table)
    print(plan["range"], plan["sum_cell"])
```

只在用户已经明确要求写入、目标工作簿和工作表经过核对后单独调用 `desktop.excel_apply(request, table, confirm=True, timeout=120)`。调用方的确认只表示要提交这次操作。Core 仍会执行本地权限与目标校验，并可能要求用户再次决定。请以应用中的最终状态和返回的 `verified` 字段为准。

## Word 和 TextEdit

`desktop.write_text(title, text)` 默认预览。Windows 默认使用 `app="winword"`，macOS 使用 `app="com.apple.TextEdit"`。请提供唯一空白未保存文档的准确名称和 1 到 2048 个字符的纯文字。传 `apply=True` 后才会请求写入，依然需要本机审批。这个调用不保存文档。

## 返回值与异常

- `call(name, arguments)` 返回字典。结构化结果直接取字段，纯文字在 `text`，图片等内容在 `content`，检查版本与工作流元数据在 `_meta`。传 `raw=True` 获取完整 MCP 工具结果。
- 通用调用提交写入时要求 `allow_write=True`。SDK 不传递 `yes` 或 `approved`，不改变宿主审批策略。客户端标识为 `sdk`，默认 `mode="adaptive"`。
- `ToolError` 表示工具失败或拒绝。`.result` 是解码结果，`.response` 是完整回复。`ProtocolError` 表示协议失败。回复可能包含窗口内容，请勿直接写入共享日志。
- `CallTimeout` 和 `TransportError` 分别表示超时和连接中断。`may_have_written` 表示写入可能已经生效。即使取消成功，也请核对应用现状。SDK 不会自动重启会话或重放请求。
- 一个会话可在多个线程查询状态、发出取消请求。Core 同时只运行一个桌面任务。重复提交时可能收到“已有任务在运行”的错误。使用 `with` 或显式 `close()` 释放本会话。
