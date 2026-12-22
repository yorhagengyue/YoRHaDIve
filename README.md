# YoRHaDIve

Windows 11 桌面语音助手。可以问它“右边哪个项目进度最快？”，也可以说“把保存按钮指给我看，先别点”。本机负责转录、识别窗口和执行操作，看屏问答与操作规划统一使用 **Codex**。

默认模型是 **GPT-6.3 Astra · low**。右键桌面组件或系统托盘图标，打开 **Codex 模型**，即可切换到 GPT-6.1 Terra 或当前账号下其他兼容模型。助手关闭时也可以先选好，下一次启动会记住选择。

![YoRHaDIve 的聆听、看屏问答、操作提示、确认和暂停界面，背景为模拟数据](docs/panel_states.png)

## 先用打字试一试

需要 Windows 11、64 位 Python 3.12 和已用 ChatGPT 登录的 Codex。请在 PowerShell 中运行。项目保留了 `localdive` 这个 Python 模块名。

```powershell
git.exe clone https://github.com/yorhagengyue/YoRHaDIve.git
Set-Location .\YoRHaDIve
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
codex login status
.\.venv\Scripts\python.exe -m localdive --no-stt --typing
```

没有登录时运行 `codex login`，选择 ChatGPT。无需在项目中填入密钥。如果从资源管理器启动时找不到 Codex，请参考 [Codex 设置](docs/codex.md)。

可以先输入“你现在用的是什么模型”，再试“这个窗口里有什么”。第一句直接读取本机设置。第二句会把画面发给选中的 Codex 模型，请先切到适合分享的窗口。

## 开启语音

先退出正在运行的打字版。在项目根目录创建独立的语音环境。

```powershell
py -3.12 -m venv .venv-stt
.\.venv-stt\Scripts\python.exe -m pip install -r requirements-stt.txt
New-Item -ItemType Directory -Force -Path .\data\sensevoice
```

从 [SenseVoice 模型文件](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/main) 下载 `model.int8.onnx` 和 `tokens.txt`，都放在 `data\sensevoice\`。默认用 CPU 转录中文。已有语音环境时，可以在本机 `config.json` 里指定 `stt_python` 和 `stt_model` 的完整路径。

双击 **`widget.cmd`** 打开桌面组件。单击组件启动助手，再点一次彻底退出并释放麦克风和快捷键。只想让组件随登录出现，可以把 `widget.cmd` 的快捷方式放进 `shell:startup`。组件本身不会开启麦克风或发起 Codex 请求。

## 怎么用

| 想做什么 | 操作 |
| --- | --- |
| 切换或查看模型 | 右键桌面组件或托盘 → Codex 模型，也可以说“切到 Astra”“切到 Terra” |
| 暂停模型请求 | 托盘勾选“暂停 Codex 请求”，或说“暂停 Codex”。说“恢复 Codex”可恢复 |
| 展开或收起面板 | `Ctrl+Alt+Shift+L` |
| 切换打字，或继续暂停的任务 | `Ctrl+Alt+Shift+D` |
| 静音或恢复聆听 | 点悬浮球 |
| 停止当前操作 | 连按两次 `Esc`，或说“停止操作” |
| 直接打开助手 / 独立开关 | `run.cmd` / `control.cmd` |

## 画面和操作权限

语音在本机转录。问答和操作规划会通过 Codex 发送必要的文本、窗口信息或截图，可能包含其他窗口的内容。默认聆听时在内存中保留最近 12 秒画面，便于回答“刚才发生了什么”。可以在托盘关闭回看。**关闭看图只停用截图**，窗口标题和控件文字仍可能用于操作规划。需要暂停所有模型请求时请选择“暂停 Codex 请求”或关闭助手。

问答文字不会进入鼠标和键盘执行器。操作模式会在本机执行步骤，默认对识别到的发送、删除等敏感操作先请求确认。请核对提示和目标窗口，必要时随时停止。

[模型选择、数据范围和排错](docs/codex.md) · [默认模型配置示例](profiles/codex-astra.json)

## 开发验证

以下检查使用模拟数据，不需要开启麦克风或调用 Codex。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
.\.venv\Scripts\python.exe tests\check_interaction.py
.\.venv\Scripts\python.exe tests\check_overlay.py
```

`tests\check_switch.py` 需要先关闭助手并准备好本地语音环境。它用静音音频检查启停、重复启动与快捷键释放。`bench_*.py` 中的模型测试会消耗 Codex 用量。`run_*.py` 和 `e2e_*.py` 中的桌面场景会实际操作应用，请先查看各脚本说明。
