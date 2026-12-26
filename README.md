# spacedive 2.3.0

让 Codex、Claude 或 Cursor 操作已经打开的桌面应用。也可以使用独立语音助手，直接说出要做的事。两种安装包可以按需选择。

| 需要什么 | Windows 11 x64 | Apple 芯片 Mac |
| --- | --- | --- |
| 给现有 AI 助手接入桌面工具 | [Agent 安装包](https://github.com/yorhagengyue/spacedive/releases/download/v2.3.0/spacedive-Agent-2.3.0-x64.exe) | [Agent 安装包](https://github.com/yorhagengyue/spacedive/releases/download/v2.3.0/spacedive-Agent-mac-arm64.dmg) · macOS 13+ |
| 语音、桌面组件与看屏问答 | [Windows 完整版](https://github.com/yorhagengyue/spacedive/releases/download/v2.3.0/spacedive-Setup-x64.exe) | [Mac 语音版](https://github.com/yorhagengyue/spacedive/releases/download/v2.3.0/spacedive-mac-arm64.dmg) · macOS 14+ |

[版本说明与校验值](https://github.com/yorhagengyue/spacedive/releases/tag/v2.3.0) · [安装和使用](docs/core-2.3.md) · [Windows 一键接入](docs/agent-connect.md) · [Mac 接入](core/mac/README.md) · [Claude Code 插件](docs/mcp.zh.md) · [Python SDK](sdk/README.md)

## 把桌面工具交给已有助手

安装 Agent，勾选信任的助手，确认接入，重启对应客户端或新开会话。可以先试“帮我看一下打开的窗口里有没有保存按钮，不要点击”。Windows 还可以读取当前工作表、预览操作范围，并在确认后执行受支持的 Excel 或 Word 任务。Mac Agent 支持窗口读取和受限的文本写入，详见[平台能力](docs/core-2.3.md)。

优先模式会向助手推荐 Spacedive。自适应模式只注册工具，保留原生 Computer Use。实际选择和审批由客户端控制。每个客户端只选一种接入方式，避免重复注册。Windows 安装包未签名，Mac 版使用临时签名，尚未公证。安装前请核对来源和校验值。

[双工具实测](docs/default-route-2.3.md) · [工程验证](docs/results-2.3.md) · [复现方法](benchmarks/README.md)

## 桌面语音助手

Windows 11 和 Mac 上的桌面语音助手。可以问它“右边哪个项目进度最快？”，也可以说“把保存按钮指给我看，先别点”。本机负责转录、识别窗口和执行操作，看屏问答与操作规划统一使用 **Codex**。

**[下载 Windows 11 x64 安装包](https://github.com/yorhagengyue/spacedive/releases/latest/download/spacedive-Setup-x64.exe)**　·　**[下载 Mac 安装包](https://github.com/yorhagengyue/spacedive/releases/latest/download/spacedive-mac-arm64.dmg)**（Apple 芯片，macOS 14 起）　·　[版本说明与 SHA-256](https://github.com/yorhagengyue/spacedive/releases/latest)

**用 Mac 的请看 [在 Mac 上用 spacedive](docs/mac.md)**，安装、权限和快捷键都在那里。下面说的是 Windows。

双击 `spacedive-Setup-x64.exe`，点 **安装**。程序自带 Codex、Python、CPU 语音识别和模型。无需管理员权限、API Key、Node.js 或独立显卡。使用模型需要网络和有 Codex 权限的 ChatGPT 账号。

默认使用 **GPT-6.3 Astra · low · Fast**。Fast 会增加 Codex 用量，可以在首次设置、桌面组件或托盘里取消勾选。账号未提供 Fast 时，使用同一模型的标准速度。

右键桌面组件或系统托盘图标，打开 **Codex 模型**，即可切换到 GPT-6.1 Terra 或当前账号下其他兼容模型。助手关闭时也可以先选好，下一次启动会记住选择。

![spacedive 的聆听、看屏问答、操作提示、确认和暂停界面，背景为模拟数据](docs/panel_states.png)

## 第一次打开

1. 点 **使用 ChatGPT 登录**，在系统浏览器完成 Codex 授权。如果这台电脑的 Codex 已登录，会直接显示模型选择。
2. 确认模型和 Fast 开关，点 **开启语音** 或 **仅用键盘**。账号没有 Astra 时，先选择列表中的可用模型。
3. 试着问“你现在用的是什么模型”。再切到适合分享的窗口，问“这个窗口里有什么”。

<p>
  <img src="docs/sign-in.png" width="45%" alt="使用 ChatGPT 登录 Codex">
  <img src="docs/first-run.png" width="45%" alt="选择模型，开启语音或仅用键盘">
</p>

默认随 Windows 登录显示桌面组件。**助手保持关闭**，点组件才启动，再点一次退出并释放麦克风和快捷键。右键组件可切换模型或退出组件，在开始菜单可以重新打开。要取消自启，安装时取消勾选，或在 Windows「设置 → 应用 → 启动」中关闭 spacedive Widget。

安装包暂未签名，Windows 可能提示“未知发布者”。请从本仓库的 [Releases](https://github.com/yorhagengyue/spacedive/releases) 获取并核对校验值。安装程序只写当前用户目录。重新安装保留设置。1.0.2 及以前的版本叫 YoRHaDIve，安装 spacedive 时会沿用它的设置并把它卸载，旧的设置文件夹会留下。卸载请用 Windows「已安装的应用」。

## 怎么用

| 想做什么 | 操作 |
| --- | --- |
| 切换或查看模型 | 右键桌面组件或托盘 → Codex 模型，也可以说“切到 Astra”“切到 Terra” |
| 切换 Codex 速度 | 右键桌面组件或托盘 → 优先使用 Codex Fast。关闭后使用标准速度 |
| 暂停模型请求 | 托盘勾选“暂停 Codex 请求”，或说“暂停 Codex”。说“恢复 Codex”可恢复 |
| 展开或收起面板 | `Ctrl+Alt+Shift+L` |
| 切换打字，或继续暂停的任务 | `Ctrl+Alt+Shift+D` |
| 静音或恢复聆听 | 语音模式下点悬浮球。键盘模式下点击可打开或收起输入框 |
| 让它操作自己 | 直接说：“别挡着我”“你挪到右下角”“把你自己藏起来”“别消失”“刚才说的再显示一遍” |
| 改文字怎么显示 | 直接说：“你的回答以后显示在右上角”“你的字留久一点”，或随一次提问说“用很大的字显示在左上角” |
| 停止当前操作 | 连按两次 `Esc`，或说“停” |
| 它干活时你也动鼠标 | 可以，动鼠标不打断它。你点击别的地方或按键盘，它就停下来让你，说“继续”接着做 |
| 指着说“这个” | 把鼠标放在东西上，说“把这个改名叫合同”“这是什么”。也可以一句话指两处：“把这个移到那个文件夹”。它分不清你指哪个时会问 |
| 旁边有人说话 | 说“打开闲聊模式”，或在托盘勾选“闲聊模式”。打开后，不像对它说的话就不理。默认关闭，听到的都当作对它说的 |
| 删除、发送前每次都问 | 说“以后先问我再动手”，或在托盘勾选。默认只问要紧的，见下面 |
| 直接打开助手 | 安装版：开始菜单 → spacedive。源码版：`run.cmd`，独立开关是 `control.cmd` |

## 画面和操作权限

语音在本机转录。问答和操作规划会通过 Codex 发送必要的文本、窗口信息或截图，可能包含其他窗口的内容。麦克风会听到屋里所有人说的话，默认都当作对它说的，会照做或回答，文字也会随之发给 Codex。旁边有人聊天时可以打开“闲聊模式”，或点悬浮球静音。闲聊模式打开后，明显不是对它说的话在本机忽略，拿不准的只把文字发给 Codex 判断，不为此附上截图。默认聆听时在内存中保留最近 12 秒画面，便于回答“刚才发生了什么”。可以在托盘关闭回看。**关闭看图只停用截图**，窗口标题和控件文字仍可能用于操作规划。需要暂停所有模型请求时请选择“暂停 Codex 请求”或关闭助手。

问答文字不会进入鼠标和键盘执行器。操作模式会在本机执行步骤，你吩咐过的发送、删除、卸载会直接做。只有这几类先问一次：填密码等凭证，付款，永久删除、清空回收站、格式化、注销账号，覆盖已有的文件（你说了“覆盖”就不问），关掉没保存的文件（你说了“不用保存”就不问），以及你没提到过的删除和卸载。问的时候会写出是哪个文件，答应一次只管那一个。识别靠按钮和提示上的文字，可能漏掉，请留意目标窗口，必要时随时停止。

[模型选择、数据范围和排错](docs/codex.md) · [默认模型配置示例](profiles/codex-astra.json)

## 从源码运行

<details>
<summary>开发环境与命令行启动方式</summary>

只在开发或修改源码时需要下面的步骤。需要 Windows 11、64 位 Python 3.12 和已用 ChatGPT 登录的 Codex。请在 PowerShell 中运行。

```powershell
git.exe clone https://github.com/yorhagengyue/YoRHaDIve.git spacedive
Set-Location .\spacedive
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
codex login status
.\.venv\Scripts\python.exe -m spacedive --no-stt --typing
```

没有登录时运行 `codex login`，选择 ChatGPT。无需在项目中填入密钥。如果从资源管理器启动时找不到 Codex，请参考 [Codex 设置](docs/codex.md)。

可以先输入“你现在用的是什么模型”，再试“这个窗口里有什么”。第一句直接读取本机设置。第二句会把画面发给选中的 Codex 模型，请先切到适合分享的窗口。

### 源码版开启语音

先退出正在运行的打字版。在项目根目录创建独立的语音环境。

```powershell
py -3.12 -m venv .venv-stt
.\.venv-stt\Scripts\python.exe -m pip install -r requirements-stt.txt
New-Item -ItemType Directory -Force -Path .\data\x-asr
```

下载 [X-ASR 模型压缩包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03.tar.bz2)（136 MB），把里面的三个 `.onnx` 文件和 `tokens.txt` 放在 `data\x-asr\`。默认用 CPU 转录中文，夹着英文也行。以前放在 `data\sensevoice\` 的旧模型还能用，两个都在时用新的。已有语音环境时，可以在本机 `config.json` 里指定 `stt_python` 和 `stt_model` 的完整路径。

双击 **`widget.cmd`** 打开桌面组件。单击组件启动助手，再点一次彻底退出并释放麦克风和快捷键。只想让组件随登录出现，可以把 `widget.cmd` 的快捷方式放进 `shell:startup`。组件本身不会开启麦克风或发起 Codex 请求。

</details>

## 开发验证

[打包、测试和发布 Windows 安装程序](installer/README.md) · [随附组件和许可证](installer/NOTICES.md)

以下检查使用模拟数据，不需要开启麦克风或调用 Codex。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
.\.venv\Scripts\python.exe tests\check_interaction.py
.\.venv\Scripts\python.exe tests\check_overlay.py
```

`tests\check_switch.py` 需要先关闭助手并准备好本地语音环境。它用静音音频检查启停、重复启动与快捷键释放。`bench_*.py` 中的模型测试会消耗 Codex 用量。`run_*.py` 和 `e2e_*.py` 中的桌面场景会实际操作应用，请先查看各脚本说明。
