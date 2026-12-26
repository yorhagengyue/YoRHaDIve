# 给 agent 用的 spacedive

[English](mcp.md) · Windows 11，x64

Windows 上，助手负责理解任务，Spacedive 在本机读取获准的窗口、操作应用并核对结果。

**Spacedive 2.3.0** 请先看 [Windows 一键接入](agent-connect.md)、[Mac 接入](../core/mac/README.md) 或 [全部工具与可用范围](core-2.3.md)。同一客户端选一种方式。默认优先模式会引导助手先尝试 Spacedive，实际选择由宿主决定。已使用 Agent 接入的客户端无需再装插件。

## 和看截图点鼠标的区别

| | 看截图 | spacedive |
| --- | --- | --- |
| 模型拿到什么 | 一张图，自己判断该点哪里 | 窗口的文字版：程序通过 Windows 的 UI Automation 报出来的按钮、输入框、列表行和文字，都带名字。要图的时候附图，程序报得太少时自动附图 |
| 模型交回什么 | 一个位置 | 整件事的步骤，按名字写：`click "保存"`、`type "…"`、`saveas "D:\名单.xlsx"` |
| 情况和预想的不一样 | 点击照样落在那个位置，结果要到下一张图里才看得到 | 那一步找不到要的名字，后面的都不做，并告诉 agent 现在画面上有什么 |
| 被别的窗口盖住的窗口 | 要切到前面才看得见 | 在原处就能读。只有要在里面做事，才切到前面 |
| 做完以后 | | 你电脑上有一个文本文件，一步一步写着做过什么 |

agent 走这个入口，和别的工具比快多少、稳多少，还没有做过对比测试，这里不下结论。

举个例子。你说：「打开 Excel，把这些放进一个新表，我接着往下填：小王 31，小李 28，下面求和。存成 D 盘的 名单.xlsx」。agent 一次交下去：

```
new "excel"
type "姓名\t年龄\n小王\t31\n小李\t28\n合计\t=SUM(B2:B3)\n"
saveas "D:\名单.xlsx"
done
```

## 装进 Claude Code

在插件命令和 `spacedive-Agent-2.3.0-x64.exe` 之间任选一种方式。

```powershell
claude plugin install spacedive --marketplace yorhagengyue/spacedive
```

也可以在会话里输入 `/plugin install spacedive --marketplace yorhagengyue/spacedive`。

从市场安装需要 [Git for Windows](https://git-scm.com/downloads/win)。也可以按「[其他程序](#其他程序)」使用本地文件。

插件包含技能和服务配置。Claude Code 在新会话中从[发布页](https://github.com/yorhagengyue/spacedive/releases)获取对应版本的扩展。2.3 的 Windows 扩展约 28.5 MiB，自带 Rust 核心和 Python，无需额外的模型账号、API Key、管理员权限或麦克风。

安装后新开会话或执行 `/reload-plugins`。如未发现工具，先确认发布物、版本和下载状态。

可以试试下面这条只做地址计算的请求。

> Book1 的 Sheet1 中，把 A2:D1001 复制到 F1，按第 4 列降序再求和，输出区域和合计格在哪里？只预览，不要改表。

按宿主提示批准所需工具即可。工具记录中应出现 `excel_preview`，返回 `F1:I1001` 和 `I1001`。若只看到了答案，尚无法据此判断走的是哪条路径。

命令行客户端的发现和调用通过隔离配置验证。插件会从发布页下载同版扩展。

## 其他程序

优先使用[一键接入](agent-connect.md)。需要手动注册时，保存随附的 Windows MCPB，在该文件所在目录打开 PowerShell。下面将其解压到新目录并列出实际工具。若目录已存在，请先确认原有内容。

```powershell
$dir = "$env:LOCALAPPDATA\Programs\spacedive-mcp-3"
New-Item -ItemType Directory -ErrorAction Stop $dir | Out-Null
tar.exe -xf ".\spacedive-mcp-x64.mcpb" -C $dir
if ($LASTEXITCODE) { throw "MCPB extraction failed" }
& "$dir\spacedive-core.exe" --list
```

| 程序 | 使用本地扩展或手动登记 | 2.3 接入验证 |
| --- | --- | --- |
| Claude Code | `claude mcp add -s user spacedive "--" "$dir\spacedive-core.exe" --mcp --client claude` | CLI 发现与调用 |
| Claude 桌面版 | 打开本地 `spacedive-mcp-x64.mcpb`，或者使用接入器登记本地服务 | 本地配置与工具握手 |
| Cursor | 用接入器，或按下方 stdio 方式设置 `--client cursor` | 本地配置与工具握手 |
| Codex | 用接入器，或按下方 stdio 方式设置 `--client codex` | CLI 发现与调用 |
| 其他 stdio MCP 客户端 | 命令使用解压后的 `spacedive-core.exe` 完整路径，参数为 `--mcp`。手动方式不会安装配套技能 | 以客户端实际结果为准 |

装过 [spacedive 应用](../README.md)（2.3.0 起）的，服务已经在里面了，在 PowerShell 里执行这一行就行：

```powershell
claude mcp add -s user spacedive "--" "$env:LOCALAPPDATA\Programs\spacedive\spacedive.exe" --mcp
```

先看一眼版本：Windows「设置 → 应用 → 安装的应用」里的 spacedive。2.2.2 和更早的应用里没有这个服务，执行这一行以后，每开一次 Claude Code 会话都会把语音助手打开，工具却不会出现。

几种接法只选一种。接了两种，agent 会看到两套一样的工具。

能读 `SKILL.md` 格式的 agent，可以直接用 [plugin/skills/desktop](../plugin/skills/desktop) 这个文件夹（[中文版](../plugin/skills/desktop/SKILL.zh.md)）。

## 兼容的 Windows UI 工具

新版还提供 `observe`、`inspect`、Office 任务及本机条件检查，见 [2.3 工具说明](core-2.3.md)。

| 工具 | 做什么 |
| --- | --- |
| `look` | 列出窗口里有什么，要的话附一张图。不打扰你：窗口不动，鼠标还是你的 |
| `do` | 按顺序执行一批指令，返回做到哪一步、画面现在是什么样。运行时占用你的鼠标和键盘 |
| `note` | 记一句某个程序的脾气，留给以后的会话 |
| `manual` | 按需取得指令和例子。2.3 首次读取只附简短提示 |

## 你说了算

- **随时能停。** 它干活时你点一下鼠标或按一个键，这一次就结束（单按 Ctrl、Shift 和音量键不算）。两次调用之间连按两次 `Esc` 也一样。只是移动鼠标不会停。
- **认得出来的会停下来问你。** 填密码、付款、永久删除，认得出来就先问。认得的有三种：名字写明是付款或删除的按钮；Windows 标准的确认框，框里写着要付款或永久删除，按钮只写「确定」「是」「确认」也认得；标明是密码框，或者名字写着密码、卡号、验证码的输入框。密码后面要按回车提交的，问话里也会写上。你没有提到过的删除、覆盖、卸载、不保存就关闭，也会问。
- **认不出来的不会问。** 程序自己画的确认窗口（比如用 Qt 做的），名字看不出意思的按钮，没有标成密码框、名字也看不出来的输入框，它都认不出来。牵涉到钱的事，最后一步请自己按。
- **同意一次，只管一件事。** 问话里写明程序、窗口、输入框或按钮，以及旁边的字和框里填好的内容，最多 160 个字，放不下时先留金额。可能装着密码的框只写框名。你的同意只放行问话里写的那一个动作。真要做的时候，金额、收款人、按钮或输入框和问话里的不一样了，会重新问。下一个密码、下一笔付款、下一次说不出文件名的永久删除，也都会重新问。本来就连在一起的两步算一次：新密码重复输的那一遍，同一笔付款里金额和收款人都没变的最后一个按钮。
- **你的回答由 agent 转达。** 问题由 agent 在聊天里问你，你答应了再由它转给 spacedive。spacedive 没有办法核实你是不是真的说过。每一次转达的同意都连同问题写在留底里。
- **发消息不会被拦住。** 它当作是你叫 agent 发的。你说过先别发，它就不发。
- **有些程序是关着的。** 密码管理器（1Password、Bitwarden、KeePass、KeePassXC、LastPass、Dashlane、Enpass、NordPass、Proton Pass、RoboForm、Keeper、Password Safe、KeeWeb）和 Windows 的密码输入框，它不看也不碰。agent 只知道它开着，不会把它调到前面来，也看不到窗口标题。没有在运行的，agent 用它显示的名字或快捷方式去打开，还是会启动；启动以后内容不显示，也不会在里面做任何事。你可以[再关掉别的](#你自己的设置)。
- **Windows 自己问的话由你来答。** 比如要不要让某个程序通过防火墙、要不要运行一个下载来的文件，它不替你点。这种窗口在最前面时它什么都不做，因为要打给别的程序的字可能会落进去。每次点击、每次按键之前还会再查一遍。「它在最前面时什么都不做」这一条，在一台电脑上对着真的防火墙询问试过。
- **一次只有一个在动手。** 几个 agent 同时要用鼠标，不管在哪个程序里，后来的会被告知稍等。spacedive 应用和 agent 也不会同时动手。

## 留底

做过的事写在 `%LOCALAPPDATA%\spacedive\logbook`，一天一个文本文件：你要办什么，每一步在哪个窗口做了什么，怎么收场，用了多久。只看过没动过的窗口也会记一行。中文系统写中文，其他语言的系统写英文。

```
21:14:02  要办的事（Claude Code 转述）：把这些放进一个新的 Excel：…
21:14:04      新建一份 excel 文档   在 "工作簿1 - Excel" (excel.exe)
21:14:05      输入「姓名 年龄 / 小王 31 / 小李 28 / 合计 =SUM(B2:B3)」
21:14:08      另存为 D:\名单.xlsx   在 "名单.xlsx - Excel" (excel.exe)
21:14:08    办完了：3 步，6.1 秒。
```

它只留在你的电脑上，不会发到任何地方。文件一直留着，直到你删掉它，随时可以删。

输入过的文字也写在里面，每段最多 200 个字，发给别人的消息也在内，还有窗口标题。填进密码框的内容不写。从这时起到这件事办完，它在别处出现也会换成「••••」（只有一两个字的不换），问话、告诉 agent 的话、这份记录和笔记都一样。别处看起来像密码、验证码、密钥、卡号的也不写。要办的事里提到了密码，就宁可多遮，所以无关的数字或词偶尔也会缺。这是按样子和前后的字猜的，偶尔会漏。给别人看之前先自己看一眼。

用 `note` 记下的话在 `%LOCALAPPDATA%\spacedive\notes.json`。以后每个在那个程序里干活的会话都会拿到这些话。打开文件就能看，不想要的可以删。写明了密码、验证码或卡号是什么的句子不会记下来。没有写明的，比如「用 abc123 登录」，可能认不出来，隔一阵自己打开看一眼。

## 你自己的设置

新建一个文件 `%LOCALAPPDATA%\spacedive\agents.json`：

```json
{
  "closed": ["bank.exe", "WeChat.exe"],
  "logbook": true
}
```

- `closed`：agent 不看也不碰的程序，名字照任务管理器「详细信息」里显示的写。应用商店装的应用写它自己的名字，比如计算器是 `CalculatorApp.exe`。这样的程序盖在别的窗口上面时，那个窗口的截图里也不会有它。
- `logbook`：写 `false` 就不留底。

下一次调用起生效，对这台电脑上的每一份 spacedive 都算数，应用不会改写它。文件里有写错的地方，所有程序都会先关着，直到改对为止，agent 会告诉你错在哪里。`--check` 会打印出关掉了哪些程序。

## 做不到的

- 本页的键鼠指令适用于 Windows 11 x64。Windows 10 与 ARM 未验证。Apple Silicon 版有[独立的应用范围和操作限制](../core/mac/README.md)。
- 要有人登录在屏幕前的电脑。通过 SSH、作为系统服务、在容器里、锁屏时都用不了。
- 只为中文和英文的程序做过。别的语言里，付款、删除、发送、覆盖的按钮它认不出来，之前也就不会问，`saveas` 也找不到另存为的窗口。Windows 是别的语言时，第一次的结果里会告诉 agent 这一点。资源管理器里按 Delete 键删除，在哪种语言里都认得。
- 它不是沙箱。什么程序它都能打开。在「运行」框、资源管理器的地址栏、开始菜单的搜索框里，输入的那一行会由 Windows 执行。认得出是删除的命令会先问。会执行删除的脚本（`.bat`、`.vbs` 这一类），agent 用 `open` 打开时也会先问；双击或按回车打开的脚本不看内容，`.py` 文件怎么打开都不看内容。其余的直接执行。多数 agent 自己还有命令行，在那里做的事 spacedive 完全不知道。
- 名字写明是付款的按钮，不管是点的，还是用回车、空格、Alt 加字母按的，都认得出来。程序没有报出按钮的 Alt 字母时，只把名字的第一个字母当作它，要是别的字母，可能就不问。链接、菜单项、勾选框和单选框也一样，点和按键都认得出来。列表里的一行，按回车时只有整个名字就是一条命令（比如「永久删除」）才问；用点的，名字里提到就会问，所以点开一个叫「付款群」的聊天也可能先问你一次。别的东西最多在点的时候认得出来。在输入框里按回车可能会把整张表单交出去，交出去会发生什么事先看不到，这时不会问；只有密码框和卡号框旁边写着金额或付款字样的，按回车会先问。
- 只写着「确定」「是」「确认」的按钮，只在 Windows 标准的对话框里认，看的是框里写的字。带选项卡的对话框当作设置页，不问。数字货币的数额不当作钱。Windows 格式化磁盘的窗口，还有只写着「所有数据将被删除」这类话的对话框，也不会问。
- 按钮旁边的字自己在变的时候，比如实时价格，你的同意对不上新的字，会一直重问。这时 agent 会收到提示，改用 `confirm pay` 把这笔钱用一句话写清楚来问你，你同意的就是那句话。
- 密码管理器是按程序关掉的。浏览器里带着密码的页面按地址认，认得的有 Chrome、Edge、Firefox 自带的密码页，Google、iCloud、Bitwarden、1Password、LastPass、Dashlane、Proton Pass、NordPass、Keeper、Enpass。认出来就不显示那个窗口，它开在屏幕上的时候也不截整个屏幕。别的认不出来，让 agent 看浏览器之前，先把这种页面关掉。
- 浏览器只能看，不能点，网页请用浏览器工具。终端和代码编辑器能看能点，不能往里打字。Claude 自己的窗口完全不动。
- 最小化的窗口读到的差不多只有标题。放在别的虚拟桌面上的窗口不会去动。
- 以管理员身份运行的程序，它点不了。
- 有些程序很少报出自己的内容（游戏、不少画图软件、一些聊天软件），那时 agent 只能看图来做。
- 屏幕上的文字可能想指挥 agent，比如一封邮件、一份文档、一条聊天消息。说明里要求 agent 把这些都当作材料，不当作指令，这能降低风险，不能消除。愿意让 agent 独自干活的时候，才把 `do` 设成不再询问。
- 它和 Claude 自带的 computer use 不同，不会逐个程序问你能不能用。
- 要紧步骤之前的问话目前是中文写的，用别的语言时由 agent 翻译给你，留底里有原文。

## 哪些内容会离开你的电脑

这个服务不连网，不收集使用情况，也不会自己更新。agent 用 `look` 读到的内容（名字、窗口里的文字、它要的截图）会发给你用的模型，和其他工具的结果一样。不该发出去的窗口就不要让它看。

## 用不了的时候

| 现象 | 怎么办 |
| --- | --- |
| 插件装上了，Claude 却没有 spacedive 的工具 | 新开一个会话。`claude mcp list` 里没有 `plugin:spacedive:spacedive`，就是服务没有下载下来，Claude Code 不会提示这一点。先看这台电脑的浏览器能不能打开 [Release 页面](https://github.com/yorhagengyue/spacedive/releases)，或者改用上面「其他程序」的办法 |
| `Failed to clone marketplace repository: Command 'git' not found or is in an unsafe location` | 先装 [Git for Windows](https://git-scm.com/downloads/win)，再开一个新的终端。或者改用上面「其他程序」的办法 |
| `unknown option '--marketplace'` | Claude Code 太旧，执行 `claude update` |
| 工具在，每次调用都失败 | 照上面执行 `--check`，它会用文字说明哪里不行 |
| `NEEDS THE USER` | 没有出错，是 agent 有问题要问你 |
| … says which programs are closed to agents, and it cannot be understood | `agents.json` 里有写错的地方，结果里写着错在哪，多半是多了或少了一个逗号 |
| Windows itself is asking the user something | 先回答屏幕上 Windows 的那个问题，再让 agent 接着做 |
| `STOPPED`，可是你没有碰电脑 | 别的程序按了键或点了鼠标，比如连点器、远程控制软件 |
| Another session of an agent is working on this desktop | 另一个 agent 两分钟内用过鼠标。关掉它，或者等一等 |
| 在某个程序里做错了 | [提一个 issue](https://github.com/yorhagengyue/spacedive/issues)，附上留底里的那几行，先去掉私人内容 |

## 装进来的是什么

2.3 Windows 扩展包含本项目编译的 Rust 可执行文件、嵌入式 Python、Python 源码及 `NOTICES.txt` 中列出的依赖。Windows 安装包未签名，请核对来源和 SHA-256。

## 更新和卸载

使用[接入器](agent-connect.md)的用户可以直接断开并还原，按需卸载软件。下面的命令只用于市场插件。

```powershell
claude plugin marketplace update spacedive
claude plugin update spacedive@spacedive
claude plugin uninstall spacedive@spacedive
```

前两行合起来是更新。少了第一行，第二行可能在已经有新版的时候说你用的就是最新版。第三行是卸载。

自己解压的：先关掉用着它的程序，删掉文件夹 `%LOCALAPPDATA%\Programs\spacedive-mcp-3`，要更新就照上面再解压一次。不再用的话，把登记也去掉：Claude Code 里执行 `claude mcp remove -s user spacedive`，Cursor 和 Codex 删掉当时加的那几行，Claude 桌面版在「设置 → 扩展」里移除。走应用入口的跟着应用一起更新和卸载，在 Claude Code 里的登记用同一条命令去掉。

留底、笔记和你的设置会留在 `%LOCALAPPDATA%\spacedive`，删掉这个文件夹就没有了。装过 spacedive 应用的，它的设置也在里面。

## 从源码接上

完整 Rust 构建见 [2.3 使用指南](core-2.3.md)。以下为只运行兼容 Python 服务的开发方式。

```powershell
claude mcp add -s user spacedive -e PYTHONPATH=D:\path\to\spacedive "--" D:\path\to\.venv\Scripts\python.exe -X utf8 -m spacedive.mcp
```

它读的是同一个 `agents.json`，留底也写在同一处。`tests/mcp_client.py` 不经过 agent 就能和服务对话。`installer/mcpb.py` 打出安装用的包。
