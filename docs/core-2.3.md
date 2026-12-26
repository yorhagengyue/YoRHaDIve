# Spacedive 2.3 · 桌面助手与执行核心

用自己的 Codex 或 Claude 直接操作已打开的桌面程序。宿主模型负责理解要求，Spacedive 在本机定位窗口、运行步骤和核对结果。使用 Agent 版无需额外登录模型服务，也不用启动语音助手。

## 先选一个入口

| 想做什么 | 建议安装 | 从哪里开始 |
| --- | --- | --- |
| 让已有的 Agent 能操作 Windows | `spacedive-Agent-2.3.0-x64.exe` | 安装后勾选助手，保留「优先使用 Spacedive」，点「一键接入」 |
| 同时使用桌面悬浮窗、语音和 AI 接入 | Windows 完整版 `spacedive-Setup-x64.exe` | 安装时选择接入，或从桌面开关、托盘的右键菜单打开「接入 AI 助手」 |
| 给 Apple Silicon Mac 的助手接入桌面 | `spacedive-Agent-mac-arm64.dmg` | 打开镜像中的应用，选择助手，点「安装并接入」 |
| 自己写程序 | [Python SDK](../sdk/README.md)、CLI 或 MCP | 保持同一会话，先看可用工具 |
| 由兼容客户端导入 Windows 扩展 | `spacedive-mcp-x64.mcpb` | 和一键安装二选一，避免同名服务 |

[下载 2.3.0 和校验文件](https://github.com/yorhagengyue/spacedive/releases/tag/v2.3.0)。Windows 包未签名。Mac 使用临时签名，未做 Developer ID 签名和 Apple 公证。请核对来源和校验值。Claude Code 插件下载同版 MCPB。已接入 Agent 的客户端无需重复安装插件。

[Windows 接入、复查、断开](agent-connect.md) · [Mac 安装及权限](../core/mac/README.md) · [旧版桌面指令](mcp.zh.md) · [本版实测](results-2.3.md) · [性能测试及复现](../benchmarks/README.md)

## 安装后怎么用

1. 只勾选信任的客户端。支持 Codex、Claude Code、Cursor 和 Claude Desktop。优先模式使用 MCP 的初始化指引、工具说明和适用的个人技能。Claude Desktop 默认只用 MCP 说明。自适应模式只接入工具。
2. 重载对应客户端，或打开新会话。可以直接说「只计算一下，Book1 的 Sheet1 中 A2:D1001 复制到 F1，按第 4 列降序并在下面求和，结果区域和合计格在哪里？不要改表。」正确答案是 `F1:I1001` 和 `I1001`，这个预检无需打开 Excel。
3. 若要核实实际调用，展开客户端工具记录，确认服务名为 `spacedive`、工具为 `excel_preview`。只看文字答案不足以说明是否走了本机服务。
4. 要测试写入，请用新建的空白测试文档。比如「在已经打开的 Word 文档“文档1”中写入『周五交付清单』，不保存。」使用本机显示的实际文档名称。浏览确认窗的目标和内容，确认后由 Word 直接写入并读回。

连接授权允许助手提出请求。宿主自行决定是否采用、是否需要批准每次工具调用。Windows Office 和 Mac TextEdit 的原生写入还会单独询问本机使用者。客户端审批、操作系统权限和企业策略仍然有效。此版没有全局独占模式，也不静默修改其他工具的启用状态。要撤回接入，在同一安装入口中断开，随后重启相应客户端。

## 选择工具

| 目的 | Windows 11 x64 | Apple Silicon macOS 13+ |
| --- | --- | --- |
| 查询版本、平台、能力 | `capabilities` | `capabilities` |
| 检查窗口和精确按钮状态 | `observe` 走 Rust、WinEvent 和 UI Automation | `inspect` 走 Swift 和辅助功能 |
| 读取单窗口 | `inspect` 读控件或局部图像 | `inspect` 读受支持应用的有限公开控件 |
| 查询当前工作表 | `excel_info` 返回工作簿、表名、使用范围和可确认的选区 | 不提供 |
| 计算 Excel 输出范围 | `excel_preview` 只在 Rust 内算地址 | 不提供 |
| 写入、排序、求和、验证 | `execute` 走 Excel COM | 不提供 |
| 填写新建的空白文档 | `write_text` 走 Word COM | `write_text` 走 TextEdit AX |
| 等待条件、复查、取消 | `workflow`、`status`、`cancel` | 同名接口，仅能组合本平台的工具 |
| 兼容按控件和输入设备操作 | `look`、`do`、`note`、`manual` | 不提供 Windows 的模拟输入链路 |

**先用能够直接验证结果的入口。** 已知地址的表格用一次 `execute`。用户说「这个表」时，用 [excel_info](excel-info.md) 读取结构，不传回单元格内容。它可能把本地工作簿路径和工作表名传给对应模型。UsedRange 可能包含格式占用过的空行，不宜据此推断标题行、真实记录数或目标为空。

### Excel 示例

下面传给 `excel_preview` 的对象只计算地址。`source` 不含表头。排序和求和列从输入范围的第 1 列开始数。

~~~json
{
  "request": "在 Book1 的 Sheet1 把 A2:D1001 复制到 F1，按第 4 列降序并求和",
  "table": {
    "workbook": "Book1",
    "sheet": "Sheet1",
    "source": "A2:D1001",
    "start": "F1",
    "sort_by": 4,
    "descending": true,
    "sum_by": 4
  }
}
~~~

接到真实写入要求后，给 `execute` 传用户原话、同样的 `table` 和顶层 `"mode":"apply"`。也可以提供 `rows` 二维数组代替 `source`。传入数据的预检用 `execute` 加 `"mode":"preview"`。最多 10,000 行、100,000 个输入单元格，支持可选表头，数值列排序和程序生成的 SUM。输出写到同表的空白区域。源区和目标不能重叠，拒绝宏、任意公式及不受支持的表结构。

只操作已经打开、能精确匹配且没有最小化的窗口。已保存的工作簿要给本地 `.xlsx` 绝对路径。只有明确要求保存时才传 `"save":true`，且要求本地文件干净、未开启自动保存。文档在执行过程中仍可能被人或其他程序改动，请不要同时编辑该工作簿。Excel 自动化可能清空原有撤销历史，无法提供原子回滚。重要文件先使用副本。成功返回实际回读的范围、行数、合计和保存状态。测试工具另外从磁盘检查 xlsx 单元格。

[Word 的单次插入条件与示例](word-native.md)。两个平台的 `write_text` 都针对新建、未保存的空白文档，单次最多 2,048 个 Unicode 标量，不保存、不发送。Windows 的 `app` 取 `winword`，Mac 取 `com.apple.TextEdit`。

### 守候和恢复

下面的 Windows 调用在本地等一个受支持的程序。`workflow` 立即返回任务号，随后用同一会话的 `status` 查询，或用 `cancel` 传同一任务号停止。

~~~json
{"checks":[{"app":"notepad","wait_ms":5000,"repeat":2}],"background":true}
~~~

一份流程可含 1 到 32 个检查项，单项最多等 10 秒，累计等待参数上限 60 秒。`contains` 检查完整控件列表中的文字，`control` 在 Windows 检查精确按钮名。两者互斥。`repeat` 要求连续满足条件。默认不满足就暂停，`skip_action` 跳过最后动作，`continue` 记录可选条件未满足。

仅检查能放后台。同步流程允许一个预先指定的动作。Windows 可选 `execute`、`write_text` 或从显式 `switch` 开始的 `do` 批次。Mac 可选 `write_text`。用户原话放在流程的 `request`，禁止嵌套预先同意。每个动作都重新走权限检查。`remember` 保留一组成功的检查，`reuse` 引用它，`resume` 对暂停的条件从头重查。只保留当前会话最近一组检查，120 秒后失效。动作、批准、文档内容和完整任务都不会保存在检查点中。

| 状态 | 后续处理 |
| --- | --- |
| `ready` | 预检通过，尚未写入 |
| `verified` | 已核对对应工具声明的结果，检查类调用只说明该条件成立 |
| `not_run` | 该写入未开始，核对原因再决定 |
| `partial`、`uncertain`、`inspect_before_retry` | 可能已部分或全部执行，先核对真实结果，不自动重试 |
| `waiting_for_condition` | 可在原会话用任务号重查条件 |
| `action_returned` | 兼容指令已有回应，仍要读懂实际回执 |
| `cancelled` | 已停止等待或执行，已经送出的更改不会自动撤回 |

## 十分钟内做一次本地验收

交付目录随附 `Spacedive-Demo.xlsx`，里面是 1,000 笔虚构订单。先在本机的普通可写目录里打开一份副本，确保 Excel 显示 `Demo` 工作表，退出单元格编辑，保留右侧的空白区域。若开了保护视图，请先核对来源并遵循本机策略。

> 在打开的 Spacedive-Demo.xlsx 的 Demo 工作表里，把 A6:D1005 的 1,000 行数据复制到 F6，按第 4 列金额降序排列，在结果金额列下方求和。表头已经有了，保留原数据，不保存。请核对完成后的范围和合计。

核对本机确认窗中的工作簿、来源、空白目标和不保存要求。预计第一笔是 `SD-0690`、金额 9,374，最后一笔是 `SD-0724`、金额 59。`I1006` 的公式应为 `=SUM(I6:I1005)`，结果是 3,331,761。若客户端不知道路径，可以先授权 `excel_info`，也可以直接在用户原话中给出文件的实际完整路径。已有结果时请先检查，勿在同一输出区域重复写入。只试用时关闭副本并选择不保存。

## 本地权限

Windows 在 `%LOCALAPPDATA%\spacedive\access.json` 读取策略。Mac 在 `~/Library/Application Support/spacedive/access.json`。此文件可选，按整个配置和各客户端的限制叠加。误写字段或文件无法解析时拒绝桌面任务，仍可查询能力、状态和停止。以下示例让 Cursor 只读，禁止 Claude Code 访问 Windows Excel，让其他客户端也不能记录新笔记。

~~~json
{
  "deny_tools": ["note"],
  "clients": {
    "cursor": {"read_only": true},
    "claude": {"closed": ["excel.exe"]}
  }
}
~~~

客户端键可用 `codex`、`claude`、`claude-desktop`、`cursor`、`sdk`、`other`。支持 `disabled`、`read_only`、`closed` 和 `deny_tools`。设置 `closed` 后，无法把操作限制到单一目标的 `look`、`do`、`manual`、`note` 整体停用。Mac 的应用限制请使用完整包标识符。旧的 `agents.json` 继续控制应用黑名单和本机日志。策略键来自启动参数，和模型自行填报的名称无关。同一系统账户下能自行运行程序、改配置的其他程序仍由操作系统管理。

只把被允许的窗口内容交给助手。`inspect` 排除终端、浏览器、密码管理器和常见 AI 宿主。其内容、网页、文档或笔记都是外部数据。自绘界面可能不标注密码框或危险按钮，截图中也可能有敏感信息。请把密码、支付和系统确认留给本人。涉及发信、删除、覆盖时确认对象和范围。系统权限被拒后，不换工具绕过。Windows 按两次 Esc 可请求停止，旧的前台键鼠操作也会响应用户接管。一次 COM 调用可能已在应用内生效，停止不等于撤销。

## 开发与运行

Windows 安装后，在 PowerShell 试一次不会读桌面的查询。

~~~powershell
$core = Join-Path $env:LOCALAPPDATA 'Programs\spacedive-agent\spacedive-core.exe'
& $core --list
'{}' | & $core --call capabilities
~~~

`--call TOOL` 从标准输入读取一个 JSON 对象，结果写到标准输出。工具错误返回非零退出码。需要连续操作、增量观察或任务状态时，用 `--mcp` 或 SDK，一次启动对应一段会话。

Windows 安装版在同一用户登录、桌面、程序路径和路由模式下，使用本机命名管道连接按需启动的共享核心。没有对外监听端口。连接之间不共享照片、观察文字、任务检查点、Python 进程和批准。多客户端按到达顺序排队写入，底层还会取得操作系统文件锁。前台连续操作要使用新鲜目标，不会对着过期控件编号排队执行。客户断开后核心会退出。没有旧指令上下文的工作进程空闲 45 秒后回收。诊断时可设 `SPACEDIVE_CORE_MODE=standalone` 单独运行。Mac 每条连接独立运行。

Rust 负责 MCP、轻量命令、原生窗口检查、地址计划、变化压缩、调度、客户端策略和结果校验。Windows 复杂 UI 操作、OCR、语音和 Office COM 适配保留 Python。Mac 使用 Swift 调 AX。`inspect` 的完整控件结果可按 `since` 取变化，最多保留上次完整读数 45 秒。图片模式可给千分比区域和上次 `frame`，不变时只回指纹。具名窗口的旧 `look` 保留可操作编号，控件树读取超时后丢弃不完整编号。`manual` 按需读取，首次只附短提示。

Windows 构建需要 MSVC、Windows SDK、Rust、Python 3.12 和 uv。普通开发先安装仓库依赖。核对 `core/catalog.json` 后构建，接口变更时重新导出并同时发布同版执行端。完整版还需要原语音项目的依赖缓存，参见 [打包说明](../installer/README.md)。

~~~powershell
python core/export_catalog.py --check
cargo test --locked --manifest-path core/Cargo.toml
cargo build --release --locked --manifest-path core/Cargo.toml
$core = (Resolve-Path core\target\release\spacedive-core.exe).Path
python installer/agent.py --cache D:\cache --out D:\out-agent --core $core
python installer/mcpb.py --cache D:\cache --out D:\out-mcp --core $core
python installer/build.py --cache D:\cache --out D:\out-app --core $core
~~~

Mac 在 Apple Silicon 主机执行 `SPACEDIVE_REQUIRE_SDK=1 bash core/mac/build.sh`。不同平台使用同一份 Rust 代码和 SDK，各自只声明真实支持的工具。
