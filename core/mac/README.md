# Spacedive 2.3.0 · Apple Silicon

本地应用支持 macOS 13 及以上版本的 Apple Silicon Mac。窗口读取和文本插入由 Swift 执行，MCP 会话、客户端策略和本地配置管理由 Rust 处理。正常使用无需安装 Python、Rust 或 Xcode。可选 Python SDK 供开发者使用。

## 安装和移除

打开 [Agent DMG](https://github.com/yorhagengyue/spacedive/releases/download/v2.3.0/spacedive-Agent-mac-arm64.dmg)，双击 **Spacedive.app**，勾选信任的助手，点「安装并接入」。也可解压应用 ZIP，直接启动里面的应用。程序会复制到 `~/Applications/Spacedive.app`。请先让安装器完成复制。手工往同一路径放入未登记的应用会触发冲突保护。

**本版使用 ad hoc 签名，尚无 Developer ID 签名或 Apple 公证。** 从网络下载后，Gatekeeper 可能阻止启动。请遵循所在组织和 macOS 的安全策略。签名一致性检查通过只代表构建内部完整。

安装或更改配置后，重启对应客户端或新开会话。优先模式通过 MCP 指引和适用的个人技能向模型推荐 Spacedive。自选模式只配置服务。两种模式都保留助手的内置工具和原有审批机制。窗口信息可能发送给相应模型。模型实际选择什么工具，需要在真实会话中核实。

打开已安装的应用，可重新选择客户端，点「复查」检查本机配置与 MCP 握手。先结束正在进行的任务，再「断开」已选客户端或用「卸载」清理全部托管的连接与应用。若客户端、技能或应用已被别的程序改过，安装器会停止并保留现状。换用其他构建前，先用原来的应用断开和卸载。已打开的助手可能仍缓存旧的连接，需重启。

| 助手 | 默认个人配置 | 优先模式个人技能 |
|---|---|---|
| Codex | `~/.codex/config.toml` | `~/.codex/skills/spacedive-desktop/SKILL.md` |
| Claude Code | `~/.claude.json` | `~/.claude/skills/spacedive-desktop/SKILL.md` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` | 仅 MCP 指引 |
| Cursor | `~/.cursor/mcp.json` | `~/.cursor/skills/spacedive-desktop/SKILL.md` |

检测依据是已知应用或命令路径、设置文件及个人配置目录。应用卸载后也可能留有目录。安装进程收到了 `CODEX_HOME` 或 `CLAUDE_CONFIG_DIR` 时，支持当前用户主目录内的绝对路径。Claude Code 的自定义目录同时容纳 `.claude.json` 与 `skills`。Finder 启动的应用不一定继承终端设置。

只登记 `spacedive` 这一项。MCP 命令是应用包内的 `Contents/MacOS/spacedive-core --mcp --client <客户端>`，客户端名为 `codex`、`claude`、`claude-desktop` 或 `cursor`，环境变量 `SPACEDIVE_ROUTE` 取 `prefer` 或 `adaptive`。服务登记记录存放在 `~/Library/Application Support/Spacedive/mac-links-v3.json`，仅保存本地路径、应用摘要和托管标记，未复制客户端账号、令牌或配置正文。

编辑前校验 JSON、TOML、重复键、链接、管理标记和原内容。断开仅移除本安装托管且内容匹配的条目。使用同目录临时文件和写入前的再次比较保护用户改动。跨文件操作出现普通错误时尝试逆序恢复。强制关机和其他客户端同时写入不具备整体原子性。遇到冲突时先检查对应客户端和技能目录，保留原有配置。

## 原生工具

**inspect** 从用户明确命名的程序当前窗口读取有限的控件角色和白名单按钮名称。避免使用有歧义的本地化名称，优先给出完整 bundle ID。隐藏、最小化、存在敏感区域、角色不受支持或多个应用同名时会停止。不返回标题、文件名、输入值、正文、截图或表格内容。

支持计算器、文本编辑、预览、Pages、Numbers、Keynote、Word、Excel、PowerPoint。读取前会校验运行进程的签名与允许的 bundle ID。浏览器、密码管理器、终端、AI 宿主和其他应用不可用。观察响应中，随机窗口令牌仅在当前工作进程内有效，最多保留八个。每次最多取 100 个控件、384 个候选元素。被截断的结果不会作为本次完整视图使用。

**write_text** 目前只接受系统自带「文本编辑」的一个全新、未保存、空白文档。应用必须已打开，只有一个窗口，标题精确匹配。每次执行都展示完整的拟写文字，确认后复核同一个程序、窗口、可编辑正文、空文档、空选区和本地策略。只向该选区插入纯文本并读回核对。不会打字、点击、发送、保存文件、执行脚本、调用剪贴板或自动重试。系统自身的恢复机制仍可能自动保留文档。

```json
{"mode":"preview","app":"com.apple.TextEdit","title":"未命名","text":"第一行\n第二行"}
```

预览只校验参数和长度。标题按实际界面填写，最多 128 个 Unicode 标量。正文最多 2048 个 Unicode 标量、8192 字节，支持换行，拒绝格式控制字符。只有用户明确要求写入时才可选 `apply`。弹窗默认拒绝，60 秒超时。收到 `uncertain` 时先让人核对，不要重复执行或改用键盘。AX 的检查、插入和读回无法组成原子事务，操作时请勿编辑或切换目标。此版本没有 Mac 版 Excel 写入、全桌面鼠标或键盘控制。

**辅助功能权限** 由 macOS 管理，与 Agent 的接入选择相互独立。程序用 [AXIsProcessTrusted](https://developer.apple.com/documentation/applicationservices/1460720-axisprocesstrusted) 静默检查，缺少权限就返回 `accessibility_required`。不同客户端的启动环境可能不同。此项系统权限很广，请只在可信环境中按需管理。

## 复建与验收

在 Apple Silicon Mac 上准备 Xcode Command Line Tools、Rust 1.90 及以上、Python 3.9 及以上。从仓库根目录执行。

```sh
bash core/mac/build.sh
```

包含 SDK 的发布候选构建运行 `SPACEDIVE_REQUIRE_SDK=1 bash core/mac/build.sh`。如果只有开发源码而没有 SDK，普通构建会明确提示并跳过。输出位于 `core/target/mac/`，包括 DMG、应用 ZIP 和 SHA256SUMS。SDK 源文件放在 DMG 的 `sdk/`，包内另有可直接导入的 `Contents/Resources/sdk.zip`，避免在应用里生成 Python 缓存。

签名、包内工具、单元测试、虚拟 HOME 配置、MCP 握手、预览与拒绝、卸载、DMG 校验和只读挂载检查都由构建脚本完成。构建和测试不启动客户的 Agent，不修改真实配置，也不会弹出辅助功能请求。需要单独检查时可运行以下命令。

```sh
BIN="$HOME/Applications/Spacedive.app/Contents/MacOS"
"$BIN/spacedive-links" --probe
"$BIN/spacedive-observe" --check
"$BIN/spacedive-observe" --self-test
"$BIN/spacedive-observe" --self-test-window
```

`--self-test` 仅跑合成输入。另一个测试在进程自有、永不显示的 NSWindow 里验证 NSTextView 的本地辅助功能插入、拒绝和防止重复写入。Mac mini 验证时未授予辅助功能权限，跨进程读取真实应用、TextEdit 对外是否提供可写选区、真实用户批准以及模型自主选工具均待对应环境验证。

实现依据包括 [Apple 代码签名要求](https://developer.apple.com/documentation/technotes/tn3127-inside-code-signing-requirements)、[Microsoft 团队标识说明](https://learn.microsoft.com/en-us/defender-endpoint/mac-preferences)、[Claude Code MCP 文档](https://code.claude.com/docs/en/mcp)和 [Claude Desktop 本地服务接入说明](https://modelcontextprotocol.io/docs/develop/connect-local-servers)。
