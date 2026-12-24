# Codex 设置

[回到 spacedive](../README.md)

## Codex 快速模式

从 1.0.2 起，安装版和源码版默认优先使用 **Fast**。新安装和旧配置没有 `codex_fast` 字段时，都按开启处理。关掉后会记住选择。可以在首次设置或右键桌面组件、系统托盘时切换。切换会停止当前任务，清空本轮画面上下文，下一问使用新速度。

Fast 控制 Codex 的服务速度，`low` 是模型推理强度。两者独立。Fast 会增加额度消耗，具体取决于模型和账号方案。详见 [Codex 官方速度说明](https://learn.chatgpt.com/docs/agent-configuration/speed) 和 [用量倍率](https://learn.chatgpt.com/docs/pricing?codex-pricing-speed=fast#speed-multipliers)。它不改变本地语音转录、鼠标和键盘速度，也不修改 Codex 全局设置或其他对话。

spacedive 根据 `model/list` 返回的 `serviceTiers` 或旧版 `additionalSpeedTiers` 判断支持情况。看屏问答、对话与操作规划在 `thread/start` 时指定 `serviceTier`。Fast 请求可由客户端确认为 `priority` 或 `fast`。同一模型没有 Fast 时指定 `default`，在首次设置和托盘显示标准速度。若客户端确认的速度与请求不符，本次会话停止，不会重新发送问题或截图。

## 模型选择

新安装默认使用 **GPT-6.3 Astra**，推理强度固定为 `low`。主程序启动时向本机 Codex 请求 `model/list`，按账号实际返回的结果显示支持文字、图片和 `low` 的可见模型。账号权限可能不同。

- 右键桌面组件或托盘，打开 **Codex 模型**。勾选项代表当前选择，标有“默认”的是初始值。
- 助手运行时，托盘菜单可以刷新模型列表。关闭时，组件使用上次成功获取的模型 ID 列表。首次刷新之前提供 Astra 和 Terra 两个候选项，实际请求前会再次检查账号是否支持。
- 直接说“切到 Astra”可选 `gpt-6.3-astra`，“切到 Terra”可选 `gpt-6.1-terra`。也可输入菜单里的完整名称。“你现在用的是什么模型”只读本机配置。
- 切换模型会停止当前任务、取消未完成的回答并清除短期问答上下文。若有未完成的操作，请确认屏幕状态后再下达新指令。
- 若无法登录、模型不可用、推理设置不匹配或服务端要求改用其他模型，本次请求会停止。重新选择前不会自动改用别的模型。

## 安装版

[下载 Windows 安装包](https://github.com/yorhagengyue/YoRHaDIve/releases/latest/download/spacedive-Setup-x64.exe)。程序内置官方 Codex CLI 0.179.0，只使用本机 Codex 的 ChatGPT 登录。首次启动时选择 **使用 ChatGPT 登录** 并在浏览器授权。登录流程由 [Codex app-server](https://developers.openai.com/codex/app-server/) 管理。spacedive 不接收你的密码，也不要求粘贴 API Key。

- 如果浏览器没有打开，请检查默认浏览器，点击 **重新打开浏览器**。关闭登录窗口可取消本次连接。网络错误可用 **重新检查**。切换账号或会话失效后可退出助手再启动。
- 安装路径为 `%LOCALAPPDATA%\Programs\spacedive`，设置和本机诊断数据保存在 `%LOCALAPPDATA%\spacedive`。安装版固定使用随附的 Codex、解释器和 CPU 转录模型，不读取源码版的配置。重复安装保留选择。卸载不会删除个人设置、录屏或 Codex 登录。若要清除助手设置，卸载后可手动删除上述设置目录。从 YoRHaDIve 升级来的电脑还要删除 `%LOCALAPPDATA%\YoRHaDIve`：旧设置留在那里，新目录里没有设置时会再次沿用它。
- 没有麦克风或未授予权限时可用 **仅用键盘**。要启用语音，允许 Windows 桌面应用使用麦克风，再勾选托盘里的 **启用麦克风**。录屏使用 Windows Media Foundation，缺少系统媒体功能时无法录制。屏幕文字识别使用可用的 Windows OCR 语言。
- 源码版和安装版会使用相同的默认全局快捷键。请只运行一个助手实例，避免热键或麦克风争用。

## 源码版启动与配置

已验证的 Windows 客户端为 `codex.exe 0.179.0`。运行 `codex --version` 和 `codex login status` 可以检查终端中的版本与登录方式。应用只接受 ChatGPT 登录的本机 Codex。它通过标准输入输出启动 `codex app-server`，无需设置服务器地址或监听端口。

程序会从可执行文件搜索路径和 Windows 的常见 npm 安装位置查找 `codex.exe`。如果双击启动时找不到，可以在 PowerShell 中运行 `(Get-Command codex.exe).Source`，把得到的完整路径填到项目根目录 `config.json` 的 `codex_exe` 字段。Windows 路径可使用正斜杠。

以下是可选的最小配置。已经有配置时，只修改需要的字段，保留原来的麦克风、语音环境和快捷键。

```json
{
  "codex_model": "gpt-6.3-astra",
  "codex_fast": true,
  "vision": "auto",
  "scene_seconds": 12,
  "review": "ask",
  "review_all": false,
  "ignore_chatter": false
}
```

`review_all` 为 `false` 时，只有填密码等凭证、付款、无法恢复的删除、覆盖已有文件，以及没有吩咐过的删除和卸载才会先问。改为 `true` 后，每次删除、发送前都问。删除、覆盖、卸载、不保存就关这几样，你的话一听就懂时直接做；说得绕时，先请模型对照你说的话判断一次，约两秒，它认为不是你要的才来问。模型没有回应时也来问。付款、凭证和无法恢复的删除不经过这一步，一律先问。

`review` 为 `timed` 时，提问会倒数，到时间就当作同意。凭证、付款和无法恢复的删除不倒数，一直等到你回答。

配置只在本机保存。旧版已明确选择的 Codex 模型会随配置迁移。原先限制请求只在本机运行，或按情况决定是否联网的配置，会先暂停 Codex，需手动恢复。

## 数据范围

| 场景 | 处理方式 |
| --- | --- |
| 只有桌面组件运行 | 查询本机助手状态，读取模型 ID 缓存和当前选择 |
| 语音与快捷指令 | 本机转录。匹配到的快捷指令可直接执行 |
| 麦克风听到的其他话 | 默认都当作对它说的，按下面“普通问答”或“桌面操作”发送。打开“闲聊模式”（`ignore_chatter`）后，明显不是对它说的话在本机忽略，拿不准的只发送这句话的文字和必要的近期文字上下文，由模型判断是忽略、回答还是动手 |
| 普通问答 | 发送问题、现在的日期时间和必要的近期文字上下文。不看窗口就答不了时，再按下一行发一次画面 |
| 看屏或回看 | 可发送当前屏幕、指针附近的局部画面或抽取的历史帧 |
| 桌面操作 | 发送任务、窗口和控件信息，按设置附图。计划一边生成一边执行，只执行已经写完整的行 |
| 删除、覆盖或卸载前的判断 | 你的话不是一听就懂时，发送你为这件事说过的话、将要动的文件名，以及同一文件夹里其他文件的名字，不附图，也不发送文件内容 |
| 暂停 Codex | 停止模型请求和画面回看，仍可使用本地语音和快捷指令。要释放麦克风请退出助手 |

`vision` 可选 `off`、`auto`、`always`。关闭截图后，依然可能通过系统辅助功能或本机文字识别读取屏幕文字。将 `scene_seconds` 设为 `0` 只关闭历史画面缓存。静音、收起面板或退出时清除缓存。

应用使用临时 Codex 会话，按用途隔离问答与操作。若启用 `--timings`，`data/timings.log` 只保存事件和耗时等指标。调试参数 `--log` 会记录文字事件，`--record` 会录制屏幕，分享文件前需自行检查。`data/`、`config.json` 和本机环境不纳入版本控制。
