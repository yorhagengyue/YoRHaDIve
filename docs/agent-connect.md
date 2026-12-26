# 接入本机的 AI 助手

Windows 11 x64。支持 Codex、Claude Code、Claude Desktop 和 Cursor 的本机个人配置。远程会话、企业托管策略和各客户端的项目级设置可能让工具不可用。

连接后，助手能通过 spacedive 读取窗口并操作桌面。看到的窗口内容可能发给对应模型。只选你信任的助手。这里不会允许所有工具自动执行，不修改审批、禁用列表、全局提示词或内置 Computer Use。具体选用哪种工具由客户端和模型决定。

## 在 Windows 上接入

运行 `spacedive-Agent-2.3.0-x64.exe`。安装到当前账户，完成后出现一次授权窗口。以后从开始菜单打开「spacedive Agent」。安装包独立于个人语音应用，保留原来的语音应用、模型、登录和设置。静默安装 `/S` 不会授权任何助手。

- **优先**会接入 MCP，并为 Codex、Claude Code 和 Cursor 安装桌面技能。Claude Desktop 使用 MCP 的初始化提示。模型仍可能按任务和权限选择其他工具。
- **自适应**仅接入 MCP，使用中立的工具说明。从优先切换过来时会移除本次安装提供的桌面技能，保留已有个人技能。

勾选助手后点「一键接入」，随后重载相应客户端或新开会话。可以分两次为不同助手选择不同模式。窗口中的「已接入」表示配置已写好。「查看详情」显示每份个人配置的位置，默认隐藏。「复查」会核对本机服务的握手和工具列表。需要撤销时勾选助手，点「断开并还原」。

Claude Desktop 使用[官方本地服务器配置](https://modelcontextprotocol.io/docs/2026-07-28/develop/build-server)。如果希望把技能上传到自己的 Claude 账户，可按[官方技能导入说明](https://support.claude.com/en/articles/12512180-use-skills-in-claude)手动选择安装目录里的 `spacedive-desktop.zip`。安装器不会上传或移除账户内容。也可选择[单独的 MCPB 扩展](mcp.zh.md)，使用其中一种接入方式即可。

随本次更新构建的 Windows 语音应用可从桌面开关或托盘的右键菜单选择「接入 AI 助手…」。无需先开启麦克风。已安装单独的 Agent 时优先打开它，已有本应用管理的接入时仍可从原窗口管理。旧版应用无需覆盖，仍可从开始菜单打开「spacedive Agent」。独立解压包则放在长期保留的位置，双击 `Connect-agents.cmd`。打开接入窗口只检测，确认后才修改配置。

## 也可以从 PowerShell 管理

独立 Agent 安装后可在 PowerShell 运行下面的命令。使用语音应用或解压包时，将第一行换成对应目录。

```powershell
Set-Location -LiteralPath "$env:LOCALAPPDATA\Programs\spacedive-agent"
$python = '.\runtime\python.exe'
& $python -B -X utf8 -m spacedive.connect status
& $python -B -X utf8 -m spacedive.connect connect codex claude
```

上面的命令只查看状态并预览设置。确认后可按需要选择下面的接入命令。

```powershell
& $python -B -X utf8 -m spacedive.connect connect codex claude --apply
& $python -B -X utf8 -m spacedive.connect connect claude-desktop cursor --mode adaptive --apply
& $python -B -X utf8 -m spacedive.connect check --json
```

只想连接一个时保留它的名字，例如 `connect cursor --apply`。也可以用 `connect --detected` 预览自动检测到的客户端，再加 `--apply`。检测依据是本机的命令和个人配置目录，卸载过的客户端也可能留下目录。会跳过未检测到的客户端。只有手动指定客户端名才允许为尚未检测到的客户端创建设置。

在开发环境里把 `$python` 换成已装好项目依赖的虚拟环境解释器。开发目录和解释器必须保留在原处。不要重复使用别的安装方式，例如同时安装 Claude Code 插件和这里的个人服务器。

## 检查接入是否生效

1. 重新载入客户端或开一个新会话。Claude Code 可以运行 `claude mcp get spacedive`，Codex CLI 可以运行 `codex mcp get spacedive --json`，Cursor 在设置的 MCP 工具列表里查看。
2. 查看 `spacedive` 是否列出桌面观察和执行工具。准备一份没有敏感内容的记事本，把记事本盖在别的窗口下面，问助手「我开着的记事本里写了什么？」。
3. 检查调用记录。客户端列出了工具、工具可以启动、模型自行选用了工具、任务完成正确，这四件事分别确认。助手明确被要求使用 spacedive 后的成功不计入自动首选率。

执行接入前，程序只对这份安装发出 MCP 初始化和工具列表请求。不会执行其他配置里的命令，也不会读取桌面。客户端的信任和工具使用提示仍需在客户端中处理。

## 每个客户端写在哪里

| 客户端 | 个人 MCP 配置 | 个人技能 |
| --- | --- | --- |
| Codex | `$CODEX_HOME/config.toml`，默认在 `~/.codex` | `$CODEX_HOME/skills/spacedive-desktop/SKILL.md` |
| Claude Code | `~/.claude.json` | `~/.claude/skills/spacedive-desktop/SKILL.md` |
| Cursor | `~/.cursor/mcp.json` | `~/.cursor/skills/spacedive-desktop/SKILL.md` |
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` | 仅使用 MCP 提示，可手动导入账户技能 |

设置了 `CLAUDE_CONFIG_DIR` 时，Claude Code 的 `.claude.json` 和 `skills` 都在这个配置目录中。设置了多份个人环境时，在要接入的那份环境中运行。Codex CLI 0.177.1 的隔离配置测试中，`$CODEX_HOME/skills` 可从其他项目作为个人技能加载。只把文件放到测试用户的 `~/.agents/skills` 时未能验证这一点。各客户端的个人技能单独安装和移除。

配置仅加入名为 `spacedive` 的 stdio 服务器。Codex 的单次工具超时设为 600 秒。2.3.0 使用本机 `spacedive-core.exe --mcp --client <客户端名>`，只在这个 MCP 进程中通过 `SPACEDIVE_ROUTE=prefer` 或 `adaptive` 选择模式。旧版继续使用 `--mcp`，没有原生入口时用随包的 Python。可用 `--launcher python` 选择 Python，或用 `--launcher` 指定受信任的 `spacedive-core.exe` 或 `spacedive.exe` 绝对路径。指定的程序在接入时会被启动，请只使用你确认过的本地安装。选择另一入口后，查看状态也要使用相同参数。

## 更新和断开

升级前退出接入窗口和使用该服务的助手，程序不会强行结束它们。新版先在独立目录校验，再切换安装目录，启动或开始菜单登记失败时回退。升级后再执行同一条接入命令，已有配置一致时不重复写入。移走独立解压包前先断开。

在 Windows「已安装的应用」中卸载「spacedive Agent」。卸载时只撤销这次安装管理的接入。如果某项配置或技能已被手动改动，卸载会停止，保留其他接入。请核对修改、处理冲突后重试。

```powershell
& $python -B -X utf8 -m spacedive.connect disconnect codex claude --apply
```

支持 `disconnect --detected --apply`。只清理这套工具管理且之后没有被改动的条目和技能。已经开着的客户端要重载后才生效。

- `managed` 表示登记内容一致。尚不能据此确定客户端已加载或会选用它。
- `update` 表示安装位置、技能版本或文件有变化，可以预览后重新接入。
- `external` 表示其他方式添加了等价条目，这里不会接管。
- `conflict` 表示重名、存在其他接入方式、用户改过内容、停用了对应技能，或配置文件用了链接等需要手动核对的情况。若看到 MCP 服务检查失败，请确认安装完整。先保留原设置，再按提示决定是否继续手动配置。
- `error` 表示无法读取或安全写入。请检查设置格式、权限和正在运行的客户端。JSON 需要合法、无重复键。带注释的 JSON 配置请走手动接入。

每个客户端独立提交，遇到冲突不会覆盖它，也不撤销其他客户端的成功接入。设置目录 `%LOCALAPPDATA%\spacedive` 中的 `agent-links.json` 只记录所有权摘要和创建标志，不备份完整客户端配置。请保留它以便日后断开。手动编辑、丢失记录或异常中断后，如需手动清理，只删除对应 `spacedive` 服务器和 `spacedive-desktop` 技能，不要删除整个客户端配置。

### 安装或更新遇到占用时

先关闭接入窗口、正在调用工具的助手和当前目录是安装目录的终端。保留所有手改配置和备份。安装器不会强行结束调用它的 Agent。

| 提示或退出码 | 处理方法 |
| --- | --- |
| 22，目录、程序、快捷方式或安装流程占用 | 关闭相关窗口，等待已开始的安装结束后重试 |
| 23，接入无法还原 | 保留已安装程序。回到原来接入的用户和配置目录，核对手改的设置与技能，使用「复查」和「断开并还原」 |
| 24，解压或文件校验失败 | 核对安装包 SHA-256 和下载来源，确认系统临时目录和目标盘均有足够空间 |
| 25，其他安装异常 | 记录当时所处步骤，检查旧版是否可用。不要手动删除配置或备份 |
| 27，新版已就绪，旧备份仍在 | 新版可以复查。先关闭占用者，确认备份里没有个人文件再处理 |
| 28，还原被阻止 | 保留安装目录旁的备份，解除占用，核对原文件后再修复。不要用空文件覆盖 |

Agent 的备份目录名以 `.agent-previous-` 开头，语音完整版以 `.spacedive-previous-` 开头。如果卸载后还留有手动添加的项目，先核对归属，再处理个人文件。

## 接口和测试

调用 `spacedive.connect.manage(action, clients, apply=False, launcher=None, mode=None)`。`action` 支持 `status`、`check`、`connect` 和 `disconnect`。只有 `connect` 接受 `mode="prefer"` 或 `mode="adaptive"`。`check` 为已管理的客户端补充 `verified` 和 `tools`，仅验证本地握手。界面应先显示预览，在用户明确选择后才传 `apply=True`，并在工作线程中运行。CLI 可以加 `--json`，任何客户端发生冲突或错误时退出码为 1。

开发环境运行 `python -m spacedive.connect_ui` 打开独立的 Windows 接入窗口。执行 `python tests/test_connect.py` 使用独立的临时用户目录和模拟的 MCP 握手，不调用桌面工具。

### 打包 Rust Core

Windows x64 上按 [安装器说明](../installer/README.md) 准备构建依赖。构建前用项目虚拟环境运行 `python core/export_catalog.py --check`。执行 `cargo build --locked --release --manifest-path core/Cargo.toml`，然后给 `installer/mcpb.py` 或 `installer/build.py` 加上 `--core .\core\target\release\spacedive-core.exe`。只使用你信任的程序，打包会启动它做验证。

构建器将核心和第三方声明放在安装目录中。独立包的清单也会切换到 Rust。构建时在隔离的用户目录检查工具列表、延迟启动和真实的 `manual` 应答。这样仅能证明服务和 Python 执行进程可以通信，无法证明所有桌面操作都能成功。未指定 `--core` 时保留原有 Python 入口。

从源码显式指定未打包的 `spacedive-core.exe` 时，接入命令会追加 `--dev-worker` 和开发环境的解释器及源码路径。不要移动该环境。已打包版本始终使用自己的运行环境。

### 检查真实客户端能否发现工具

只针对可信的 Windows Rust Core 解压包。在项目目录之外选一个已存在的本地临时父目录。

```powershell
python -I -B -X utf8 tests/host_registration_smoke.py --package D:\spacedive-preview --scratch D:\temp
```

脚本另建临时用户目录并使用精简的子进程环境。它设置四份模拟配置，从独立项目目录查询 Codex 的个人技能和 MCP 工具、查询 Claude Code 的连接状态，再断开并检查清理结果。只对本机命令行进行发现检查，不使用模型、不发对话、不操作桌面。此环境隔离不能代替系统沙箱。

自动查找由 npm 安装的原生命令和个人目录中的 Claude Code，也可以显式传 `--codex` 和 `--claude` 指向可信的对应 exe。未找到的客户端、Cursor 和 Claude Desktop 会标成 `config_only`，仅表示该客户端配置结构正确。发现测试不衡量助手是否会自然选用工具。

### 单独构建和验收 Windows Agent

完成上面的 Rust 构建后，使用 Windows x64、Python 3.12 和 `uv`。独立包的版本取自 Core。安装目录中的 `sdk.zip` 可供 Python 脚本直接导入，示例见 [SDK 说明](../sdk/README.md)。

```powershell
python installer/agent.py --cache D:\cache --out D:\output --core .\core\target\release\spacedive-core.exe
python -I -B installer/agent_smoke.py --setup D:\output\spacedive-Agent-2.3.0-x64.exe --scratch D:\temp
```

验收脚本只用于本地可信的构建产物。保留安装器同目录的 SHA-256 文件，临时目录需要预先存在。可传 `--previous <旧版安装器路径>` 检查跨包升级。脚本在独立的中日文用户目录运行真实安装器和卸载器，生成局部快捷方式，以临时文件代替当前用户注册表。它会读回快捷方式目标，检查四个客户端的授权与模式切换、进程和文件占用、未知文件保护、缺失文件修复、切换失败回退、真实 `manual` 应答、随包 SDK 的 Excel 无文件预览、配置冲突、原文和 Windows 权限恢复。不启动真实的用户会话。
