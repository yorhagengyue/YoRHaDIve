# 验证 Agent 版

把四种问题分开看。能否发现工具、第一次用要等多久、复用连接能省多少时间，以及在没有点名工具时 Agent 会选谁，都需要不同的证据。前四节不请求模型。第五、六节带 `--run`、`--run-isolated` 或 `--remote` 的客户端试验产生真实用量。

## 一、从启动到第一条回复

在仓库根目录运行。Python 需要 3.11 以上。协议客户端只用标准库，被测服务另需自己的运行环境。下例使用已装好 Windows 依赖的 Python 和本机编译的 Rust Release。

```powershell
$python = (Get-Command python.exe).Source
$core = (Resolve-Path .\core\target\release\spacedive-core.exe).Path
$root = (Get-Location).Path
python benchmarks/agent.py probe --runs 20 --warm 5 --tool manual --require look --require do --out python.json -- $python -X utf8 -m spacedive.mcp
python benchmarks/agent.py probe --runs 20 --warm 5 --tool manual --require look --require do --out core.json -- $core --mcp --dev-worker $python $root
```

如果测已解压的便携版，把最后一条命令里的 `$core` 指到对应的 exe，保留 `--mcp`，去掉 `--dev-worker` 及其后的参数。只执行受信任的本地测试包。在 `--` 前加 `--artifact 文件路径` 可记录该文件的字节数。比较体积时，单个 exe 和完整发行包要分开标注。

- `--tool none` 测初始化、目录与 ping。`capabilities` 测能力查询，`manual` 可以测包含 Python 工作进程启动的完整首调。只比较同样的调用。
- 每次新开一个服务进程。系统文件缓存可能已经预热。握手用 MCP 2025-06-18，先发送 initialize 和初始化通知，再请求工具目录。
- `ready_ms` 从创建进程前算到收到工具目录。`first_result_ms` 从同一起点算到收到第一条工具结果。`first_call_ms` 只计第一次工具请求往返。`warm_call_ms` 是同进程随后多次重复调用。每个请求和正常退出默认限时 10 秒，可通过 `--timeout` 调整。
- 报告中的字节数统计 UTF-8 JSON-RPC 回复整行，包含换行符。Token 消耗需要从模型客户端另记。输出保留每次状态、失败阶段、工具名、版本和时间，不保留回复内容。
- 只汇总完全通过的进程，另列失败数。任一失败，命令就返回非零退出码。p50 用中位数，p95 用排序后第 `ceil(0.95 × n)` 个样本。小样本的 p95 会接近最大值。

## 二、复用连接和局部画面

对照不同发行包可用 [backends.py](backends.py)，检查多客户端共享主进程及任务隔离可用 [shared.py](shared.py)。[native_windows.py](native_windows.py) 验证 Windows 原生观察路径，[window_budget.py](window_budget.py) 验证慢响应时的时间上限。这几项均不调用模型。

`repeated.py` 使用单独的 Windows 桌面，不切换用户所在的桌面。它创建一个无焦点的合成窗口，确认底层进程所在的桌面和目标身份后才读控件。无法确认时跳过并返回非零退出码。测试端另需 pywin32 和 psutil，图片验证另需 Pillow。测试端的 Python 和上文的 `$python` 可以不同。

```powershell
python benchmarks/repeated.py --runs 10 -- $core --mcp --dev-worker $python $root
python benchmarks/repeated.py --runs 10 --reverse -- $core --mcp --dev-worker $python $root
python benchmarks/repeated.py --runs 11 --images --large -- $core --mcp --dev-worker $python $root
```

前两条在同一构建上比较 10 次独立启动与一个会话中的 10 次 inspect，交换先后顺序。每次改变按钮文字并核对读到的标签。每个新连接先请求 manual 唤起工作进程，以便在读取前核对它所在的桌面。`wall_ms` 包含启动、校验、读取和关闭。`setup_plus_inspect_ms` 只计算启动至 manual 与各次 inspect 的往返之和。`warm_inspect_ms` 排除复用会话中的第一次。该实验只能说明复用收益。

第三条用 2048 × 1280 合成窗口。先记录整窗和指定区域，再交替设置两种标签。等窗口重绘 150 ms 后请求该区域，传入上一帧和最多 1000 ms 的本地等候时间。接着重复读取未变化的同一区域。检查区域尺寸、变化后像素、同一标签的 RGB 一致性，以及未变化时只回传帧标识。只计请求往返和响应字节，画面不落盘。重绘、缩放和窗口样式会影响结果。报告核对 Rust 可执行文件与开发模式下四个 Python 模块的 SHA-256，构建变化会中止。

合成的慢 UIA 提供程序另有一项独立测试。对无响应窗口，两种方式都应返回不完整状态。这里计量的是放弃等待的时间。

```powershell
python benchmarks/window_budget.py --runs 5 --budget-ms 120
```

### 同一按钮的跨版本对照

准备可用的 Windows Python、pywin32、psutil 和 Pillow。`$old` 与 `$new` 需指向两个本地可信的、已经解压的 Windows MCPB 根目录，均可见 `runtime\python.exe`。基线包是发布前的纯 Python 原型，新包为 2.3.0。两者均报告 2.3.0，使用同一版嵌入式 Python。脚本根据工具目录区分三种后端。早期 Python 没有 `inspect` 和 `observe`，新版 Python 提供 `inspect`，Rust 入口同时提供二者。新包另有 Rust 可执行文件。下例请将两个本地目录替换为实际路径。

```powershell
cargo build --release --locked --example spacedive-fixture --manifest-path core/Cargo.toml
$old = (Resolve-Path .\mcpb-baseline).Path
$new = (Resolve-Path .\mcpb-2.3.0).Path
$core = Join-Path $new 'spacedive-core.exe'
python benchmarks/backends.py --old $old --new $new --runs 8 --samples 8
python benchmarks/native_windows.py --core $core --workflows --runs 20
python benchmarks/shared.py --core $core --check-idle
```

`backends.py` 在单独的 Windows 桌面创建测试程序，正反顺序交替，对比六条路径。每轮每条路径启动新会话，再做八次连续查询。每次测试都更换按钮名称并核对当前读数，共 432 次。`to_answer_ms` 包括进程创建、握手、工具目录和首次回答。`warm_ms` 只计后续请求往返。`look` 返回更完整的界面上下文，`inspect` 读取控件，`observe` 只核对指定目标。比较语言本身时请先对齐后端和返回内容。

`native_windows.py` 在子进程中指定 `standalone`，独立核对原生路径没有启动共享服务或 Python 工作进程。`shared.py` 使用安装版核心和两个客户端，检查并发预览、任务边界、撤权、断开及工作进程回收。`--check-idle` 实际等待 45 秒。空闲工作集之和可能重复计算 Windows 的共享内存页。

这些测试不用模型，无法衡量真实 Agent 是否选择了 Spacedive。计时口径、客户端权限、被测程序和后端均需单列，不把协议字节数转换为模型 Token。

## 三、检查 Excel 文件

[excel_case.py](excel_case.py) 按种子生成默认 1000 行的四列表格。输入顺序打乱，金额互不相同。检查器只读保存后的 XLSX，逐行核对第 4 列降序、行内容、汇总公式和缓存结果。它不启动 Excel，也不计算文件里的任意公式。

[excel_live.py](excel_live.py) 需要 Windows 和已安装的 Excel，须显式指定 `--run-isolated`。详见脚本开头。只在专用测试环境运行。执行时间与新建实例、最后读取文件的时间分别考虑。它验证的是 Excel 后端，不能证明 Agent 自发选用了该后端。

## 四、用真实客户端记录任务

每组预先固定机器、软件和模型版本、权限、时间上限、提示语、初始文件和判分脚本。相同任务、种子和重复序号用同一个 `id`，交替运行不同组，任务之间恢复初始状态。每次都核对最终文件或系统状态。失败、超时和未选用工具的试次同样保留。不要提交私有题面、聊天记录、窗口内容、本机路径或凭据。

一行一条 JSON。下面仅演示字段，未提供真实成绩。

```json
{"suite":"win-office-v1","client":"host-version","model":"model-effort","id":"case-01-seed1-run1","source":"host","fresh":true,"neutral":true,"arm":"both","build":"candidate","available":["spacedive","native"],"route":["spacedive"],"outcome":"pass","ms":6200,"calls":2}
```

| 字段 | 记录规则 |
|---|---|
| `source` | `host` 要有真实客户端记录。脚本直接调用用 `script`。模拟截图工具用 `simulation` 和 `arm=simulator`。 |
| `arm` | `native` 只用客户端原生 Computer Use，`spacedive` 只用项目工具。`both` 表示计划让两者并存。`exclusive` 表示用户关闭原生工具。`added` 表示此客户端本没有原生工具。 |
| `fresh`、`neutral` | 全新会话和无点名需求才分别填 true。个人全局规则强制指定工具时，neutral 填 false。测试发行包自身的路由说明可保留。 |
| `available`、`route` | 前者是实际可用工具，后者按顺序记录真正读取或操作桌面的路径。可用 `native`、`spacedive`、`other` 或专用模拟组的 `simulator`。不计握手、发现、查手册或能力查询。没有实际调用时 route 留空数组。 |
| `outcome` | `pass` 要有独立判定。其他值为 `wrong`、`timeout`、`failed`、`blocked`、`denied`、`interrupted`、`setup_error`。 |
| `ms`、`calls`、`tokens` | 从客户端收到需求到最终回复或失败的总毫秒数，包含等待和审批。调用数和 Token 可选，缺失时省略。 |

```powershell
python benchmarks/agent.py report runs.jsonl --out summary.json
python tests/test_agent_benchmark.py
python tests/test_snapshot_budget.py
```

按相同 suite、client、model、source、fresh 和 neutral 分开统计。各组列出全部试次、成功与失败分类、总耗时和成功耗时。两边都通过、条件相同且 ID 一致才纳入配对时间，单边缺失和失败数分别报告。在 both 组中先看两种工具实际可见的比例。自然首选率分母限定为两种工具均可见、全新会话、无工具提示的真实客户端试次。无调用和失败留在分母中。再看首次选中、全程只用 spacedive 且成功、以及中途退回原生的次数。

工具只对输入格式做校验，无法替操作者核实记录真伪。保留脱敏的独立验收证据，发布结论时注明样本量与局限。

## 五、真实模型的隔离预览

先用 [hosting_visibility.py](hosting_visibility.py) 在未登录的临时目录检查本机 CLI。它只检查服务目录、新线程工具清单和本地插件，不发模型请求，不读桌面。即使功能开关为真，仍要核对两个工具能否在同一会话中真正使用。Windows 原厂 Computer Use 需要前台桌面。可参阅 [OpenAI 的 Windows 说明](https://learn.chatgpt.com/docs/computer-use)。Claude 命令行版的 Computer Use 要求 macOS 上的交互会话。可参阅 [Claude Code 官方说明](https://code.claude.com/docs/en/computer-use)。

[hosting.py](hosting.py) 每次只发一条不点名工具的合成请求。book1 场景与旧版技能示例相近，holdout 更换了工作簿、工作表、范围和排序列，quarter 另用一个自定义工作表名和 123 行六列数据。用相同构建、客户端、账户类型和题面，交替测试 connect 的 prefer 和 adaptive。该测试只开放产品 MCP 和有限的发现能力，没有建立与原厂 Computer Use 同时可选的环境，不能用于发布替换率。

使用已登录的 Windows 客户端和可信源码，指定一个已存在的临时父目录。测试会新建用户目录和空项目，使用 `spacedive.connect` 生成临时配置。在该目录内插入 [只读门控](hosting_gate.py)，保留真实工具目录。只转发发现请求、手册和与合成表格逐字段匹配的纯预览。拒绝所有桌面读取与写入。

```powershell
$scratch = (Get-Item -LiteralPath $env:TEMP).FullName
python benchmarks/hosting_visibility.py --core $core --scratch $scratch --out discovery.json
python benchmarks/hosting.py --host codex --arm prefer --case holdout --core $core --scratch $scratch --out run1.json --run
python benchmarks/hosting.py --host claude --arm prefer --case holdout --core $core --scratch $scratch --out run2.json --run
python benchmarks/hosting_report.py run1.json run2.json --out grouped.json
python tests/test_hosting.py
```

Codex 禁用 shell、外部连接和浏览器。使用短期登录文件链接并持有禁止写入原件的系统句柄，结束后移除。无法创建链接或需要登录刷新时会失败。Claude 默认使用本机登录和独立的 CLAUDE_CONFIG_DIR。它只提供 Skill 和 ToolSearch 两个内置工具。支持已有的第一方命令行登录环境时可另选 `--claude-login ambient`。

默认不授予额外权限。Claude 非交互运行会拒绝需要人工确认的调用。单独指定 `--allow-preview` 可仅对此次 Claude CLI 授权 `mcp__spacedive__excel_preview`，门控也会收紧为仅此工具。Codex 和 Claude 均可使用 `--strict-preview` 单独收紧门控，保持客户端原有权限。报告分列第一个工具、排除发现后的第一次工具选择、实际到达服务端的调用和验证成功的预览。Codex 回合是一次用户请求，另列用量更新次数。Claude 的 num_turns 包含工具循环。两者不可直接比轮次。

汇总器对不同构建、权限、门控、客户端、模型和接入模式分别统计。原始 `outcome=denied` 可能来自两处。客户端权限拒绝计入 `cli_denials`，测试门控未转发的调用计入 `gate_rejections`。其中 `request_mismatches` 表示模型提交的 request 字段与题面未逐字匹配。即使字段的含义相同，严格模式也会拒绝。

客户端的 `request_checks` 仅记录若干布尔值，分别检查首句和末句是否出现、标点顺序是否一致，以及去掉标点与空白后的字符是否一致。这些辅助诊断不参与放行，也不用于推断语义等价。

## 六、一次真实模型到 Excel 文件的受限闭环

[hosting_relay.py](hosting_relay.py) 使用已有可信 SSH 连接。远端 Windows 只运行 Claude Code，模型只能选中一次性工具 `execute_fixture`。它须提交与 [固定测试表格](hosting_fixture.py) 完全一致的参数。原请求和操作类型已绑定。远端没有通用执行工具、工作簿路径或桌面访问权。SSH 标准流只传递固定测试标识、核验后的合成结果和计量数据。

需要已登录的远端 Claude Code、两端 Python 3.11 以上，以及在本地交互会话中运行的 Windows 测试机和 Excel。把同一版本的 `benchmarks/hosting*.py`、`agent.py`、`agent_report.py` 放入远端专用绝对目录。该路径用正斜线，目录名限英文字母、数字、下划线和连字符。下例的 `$peer` 和 `$remoteDirectory` 分别由测试者指定为已有的 SSH 用户与主机、远端目录。

```powershell
python benchmarks/hosting_relay.py --run-isolated --peer $peer --directory $remoteDirectory --core $core --scratch $scratch --out fixture.json
```

只有本地夹具可以启动一个新的隐藏 Excel 实例。一次 Rust 到 Python 的 `execute` 检查进程创建时间、进程所有者、交互会话、唯一工作簿、原数据和目标空白，再执行排序、求和和保存。关闭工作簿后独立读取 XLSX，逐行核对原数据、排序、公式和合计，再把合成结果返回给模型。临时文件随即清理。报告里的 `wall_ms` 计到客户端完成与 SSH 连接关闭，`process_wait_ms` 单列随后确认 Excel 进程退出所需时间。该实验有专用工具授权和合成窗口绑定、审批，验证的是受限执行路径。日常应用选择和真实人工审批要另测。

## 七、独立桌面中的 Excel 窗口

[excel_desktop.py](excel_desktop.py) 在从不切换到前台的 Windows 桌面里，用 Excel `/x` 打开专用合成模板。需要已安装的 Excel、带 pywin32、psutil、openpyxl 的测试端 Python 和项目虚拟环境。下面的 `$python` 指向虚拟环境里的 python.exe，`$root` 和 `$core` 要与源码版本匹配。三个路径都要用绝对路径。

```powershell
python benchmarks/excel_desktop.py --run-isolated --info --python $python --source $root --core $core
```

每条命令只跑一轮。脚本核对独立桌面、进程归属、工作簿身份及合成数据。遇到启动文件、弹窗或身份不符时停止，不操作对话框。窗口枚举、COM 绑定、`excel_info`、`execute`、保存和文件复核走真实路径，只有固定测试目标的单次批准由夹具提供。没有模型调用或输入事件。使用 `--bind-only` 代替 `--info` 可只检查窗口和 COM。

`sheet_ms` 统计启动至工作表出现，`resolve_ms` 统计由工作簿定位窗口。脚本随后预热工作进程，分别记录 `info_ms` 和 `execution_ms` 的请求往返时间。最后独立校验保存文件。写入耗时不能代表完整用户等待时间。

## 八、从完整工具列表执行 Excel

[hosting_production.py](hosting_production.py) 使用原版 MCP 目录和优先模式的技能。先在专用 Windows 桌面里创建并打开合成工作簿，再测试一条指定范围的排序、求和、保存请求。模型收到的工作簿名是测试别名。实际写入前只把这个别名映射到唯一验证过的临时文件。

下例需要独立测试机和第七节的依赖。将 Windows MCPB 解压到没有其他内容的临时目录，把本仓的 `benchmarks` 子目录放到解包目录下，使其与 `spacedive-core.exe` 同级。测试只用本机合成文件。`--offline` 做真实试写，但不登录客户端或发起模型请求。请勿将试验目录注册成日常服务。

```powershell
$venv = (Resolve-Path .\.venv\Scripts\python.exe).Path
$root = (Resolve-Path .\mcpb-2.3.0).Path
$report = Join-Path $root "isolated-excel.json"
python "$root\benchmarks\hosting_production.py" --host codex --offline --python $venv --out $report
```

`--run` 会使用实际 CLI 和模型额度，不能用来代替离线测试。只在受信任的独立环境中运行。原始目录中 14 个工具都可见。测试程序只放行与既定题目逐项完全一致的一次 `execute`。手工决定由测试程序仅对合成目标模拟。Claude 测试进程只允许调用受此检查限制的执行入口。仓库中提供的 Codex 测试脚本遇到宿主审批即停止。另一次独立验收使用临时测试客户端，限定同一线程、轮次、工具和完整参数，只为固定任务提供一次决定，结果见[本次记录](../docs/results-2.3.md)。如果没有实际写入，必须复核文件摘要未变。写入成功时返回前、关闭后分别核对磁盘文件。

解释结果时区分 `first_tool`、`first_non_discovery`、`rust_business_calls`、`file_verified_after_close` 和用户等待时间。只有在同一会话中验证了原生 Computer Use 同时可选，才能计算二者之间的选择率。一次任务的成功或失败只能说明当次表现。
