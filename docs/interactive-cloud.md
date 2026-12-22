# 云端交互配置

这套可选配置适合一边看桌面一边连续提问，也支持操作、纠正、暂停和恢复。它使用本机语音识别、Windows 无障碍控件和按需截图。它没有持续向模型传输整段视频或麦克风音频。

## 开启和关闭

先在项目根目录的 `.env` 填好 `LD_CLOUD_BASE` 和 `LD_CLOUD_KEY`，确认服务商支持下表中的模型 ID。安装见 [README](../README.md)。如果使用本机 SenseVoice，另设 `stt_model` 为该模型的 ONNX 文件完整路径，`stt_python` 指向语音环境。不要把密钥放进配置文件或命令行。

退出 LocalDive 后，将 [cloud-interactive.json](../profiles/cloud-interactive.json) 中的字段合并进个人的 `config.json`。保留你自己的语音解释器、识别模型和设备设置。可以在项目根目录用下列 PowerShell 命令合并，并将原配置备份到已忽略的 data 目录。

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
$cfg = @{}
if (Test-Path -LiteralPath config.json) {
    $backup = "data\config-before-interactive-$(Get-Date -Format yyyyMMdd-HHmmss).json"
    Copy-Item -LiteralPath config.json -Destination $backup
    $old = Get-Content -Raw -Encoding UTF8 -LiteralPath config.json | ConvertFrom-Json
    foreach ($field in $old.PSObject.Properties) { $cfg[$field.Name] = $field.Value }
}
$profile = Get-Content -Raw -Encoding UTF8 -LiteralPath profiles\cloud-interactive.json | ConvertFrom-Json
foreach ($field in $profile.PSObject.Properties) { $cfg[$field.Name] = $field.Value }
$utf8 = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText((Join-Path $PWD.Path 'config.json'), ($cfg | ConvertTo-Json -Depth 30), $utf8)
.\run.cmd --timings
```

要恢复原配置，退出程序后用备份替换 `config.json`。如果之前没有本机配置，移除新增的字段即可。只想关掉回看时，取消托盘中的“聆听时保留最近 12 秒画面”即可。切换到 Local 可以关闭云端问答和采样，本机模式需要可用的本地模型。

## 桌面组件和退出

运行项目根目录的 `widget.cmd`，回到 Windows 桌面。开关默认居中，位于主显示器高度约 32% 的位置。单击打开或退出，拖动后记住位置。运行时提灯为暖黄，收起面板或静音时仍亮着。右键可查看状态、展开已收起的面板、还原位置或只关闭组件。重新运行 `widget.cmd` 可恢复组件。组件和主程序各自防止重复运行。

悬浮球上的「−」只收起，停止任务并静音，后台仍保留语音进程、托盘和展开快捷键。点「×」、选择托盘中的“彻底退出 LocalDive”或点亮着的桌面开关，会取消问答和任务，结束语音进程，注销全局快捷键。已完成的桌面操作不会自动撤销。组件关闭和主程序退出互相独立。

`control.cmd` 可单独打开状态窗口。控制通道使用仅限本机当前用户的命名管道，只接受状态查询、展开、退出。不会扫描或批量关闭其他应用。命令行可用 `.venv\Scripts\python.exe -m localdive.control status` 查询，`off` 表示主程序已退出。

要复测完整启停，请先退出主程序，确保当前配置的两个快捷键空闲，再运行 `.venv\Scripts\python.exe tests\check_switch.py`。测试在离屏窗口中回放静音文件，暂时注册配置的快捷键，检查重复启动、组件拖动、正常关闭和释放。不会打开麦克风或向云端发请求。

## Gemini 直连问答

已有云端配置时，将 Google AI Studio 的密钥填入本机项目根目录被 Git 忽略的 `.env`，字段为 `GEMINI_API_KEY`。保留 `LD_CLOUD_BASE` 和 `LD_CLOUD_KEY` 供操作和备用问答使用。重启后在托盘勾选“Gemini 直连问答”，或设置个人配置 `gemini_answers=true`。关闭该开关即可切回中转站问答。切换会清空这段问答的历史。通用配置默认关闭此选项。

开启后，问答直连 Google 的 `gemini-3.1-flash-lite`。麦克风仍由本机转录。Google 收到本轮问题、最近的文字问答和按需发送的画面。模型输出只用来显示。操作和图标定位使用原有中转站。Google 连接失败、限流、服务暂时不可用或没有返回内容时，如尚未展示答案且有剩余时间，问答会尝试一次原中转站的 `cloud_answer_model`。收到限流后约一分钟优先使用该备用路线。Google 和备用请求共用约 4.5 秒的问答时间，另计本地断句和转录。鉴权错误或安全拒答不会换服务重发。

请核对 [Google 数据使用说明](https://aistudio.google.com/docs/models/gemini-3.1-flash-lite#pricing)。免费层输入输出可能被用于改进产品。避免上传含隐私或凭据的画面。取消只能阻止迟到的回答显示，已发出的数据无法撤回。测试 Gemini Live 用的脚本只读取合成语音和合成屏幕，主程序不会为此开启实时音视频上传。

## 试用

- `Ctrl+Alt+Shift+L` 打开或收起。收起时停止当前工作、静音、清空画面和问答历史。托盘菜单可退出。应用会阻止同一项目重复启动。
- `Ctrl+Alt+Shift+D` 切换打字。操作已暂停时，这个组合键会继续任务。也可以直接说“继续”。
- “整个屏幕上有哪些窗口？”会取前台应用所在显示器的完整画面。鼠标指向一个表格单元格后，问“我指着的这个是什么？”会附加指针附近带十字的放大图。
- “刚刚我做了什么？”会按需选取历史画面。还可以问“与 5 秒前相比，哪里变了？”画面不足时会提示。没有对每次鼠标点击作连续录像，持续时间很短的变化可能漏掉。
- “只圈出保存按钮，不要点”只允许标注和回答。先按唯一可见控件名查找，找不到时交给视觉模型。
- 新问题会取消旧问答的显示。操作进行中提问，会先暂停执行。说“停”或连按两次 `Esc` 停止。用户说话时，程序会在下一步操作前等待转录，已经发出的系统输入无法撤回。
- “再说一遍”“我刚才问了什么”和“你现在用的是什么模型”可在本机直接回答。托盘也列出当前的模型配置。

## 画面和数据

`ignore_chatter=false` 关闭闲聊过滤，麦克风收到的其他人的话也可能触发操作。没有声纹验证。保留 `review=ask`。已识别出的高风险按钮和有证据的坐标操作会请求确认。没有可访问控件或清晰名称时无法识别所有风险。处理付款、发送、删除时请核对目标。

`direct_answers=true` 将问题交给单独的只读通道，回复不会作为键鼠指令解析。普通聊天不附新截图。视觉问题按需发送当前显示器画面。模型可能看到别的窗口和敏感内容。云端操作请求也可能包含当前窗口控件、文字、应用名称或截图。请在处理隐私信息前暂停使用或退出。

`scene_seconds=12` 仅在云端问答、面板可见、正在聆听、允许截图且浮层不出现在截图的条件下生效。约每 0.85 秒取一帧，保留在内存。隐藏、静音、切到打字、切出云端、禁用回看或退出都会清空画面。界面没有打开时不会为回看采样。输入文字问题时仍可按需获取当前画面。最近 3 组问答在 90 秒内可作为上下文发送。取消可以阻止迟到的结果显示，已经送到中转站的数据不能撤回。

## 实测和取舍

2026-12-22 的本次测量使用同一中转站的模型 ID，不能据此核实底层模型版本。目录中有 100 个 ID，取 74 个聊天候选各跑 3 题，66 个至少有一次返回文字。专项测试按任务分组，网络状态、并发和缓存都会影响时间。

| 场景 | 配置 | 通过 | 中位数 | P90 |
|---|---|---|---|---|
| 双窗口问答 | gpt-4.1-mini | 8/8 | 2.37 秒 | 3.83 秒 |
| 同组备用 | kimi-k3.1-pro | 8/8 | 2.49 秒 | 2.78 秒 |
| 常规指令 | gpt-5.4-mini | 21/21 | 1.92 秒 | 2.33 秒 |
| 多步与确认 | gpt-6.1-terra | 10/10 | 3.07 秒 | 3.33 秒 |
| 图标坐标 | claude-sonnet-4-6 | 15/15 | 2.26 秒 | 2.55 秒 |

问答计到完整回复，操作计到首条可解析的指令。纯本地快捷操作不需要云端请求。涉及截图的操作优先走图标定位模型，其他多步骤和风险操作按任务重新选择模型。主问答还没输出内容时，空回复、暂时性网络或服务器错误可触发一次备用模型请求，两次共享约 8 秒等待时间。失败时不会把问答转成桌面指令。

密集表格上选 6 个鼠标位置、3 个模型，只给全屏与指针坐标命中 5/18，附加指针放大图后命中 18/18。7 句合成语音从停声到应用收到完整回答，中位数为 3.16 秒，命中 7/7。该测试使用预制虚拟桌面，没有真实截屏或绘制耗时。结果只刻画测试用例，不能推算真实任务完成率。

本机 SenseVoice 中文模式测试 3 种合成声音的 60 句录音，忽略标点和统一数字形式后逐句匹配 55/60。方向词仍可能听错。`adaptive_endpoint=true` 缩短明确停止词和完整问句的停顿等待，保留普通断句设置，对未完成的引导语适当延长等待。同一条合成“停”的停声至最终转录从 454 毫秒降至 209 毫秒。


### Google 对照测试

同一组 7 条中文合成语音，经过实际本地转录和问答逻辑。合成图绕过真实截图，时间从最后一帧人声算到收到面板事件，不含绘制。中位数只统计完整轮次。

| 路线 | 命中 | 首段文字 | 完整回答 | 最慢完整回答 |
|---|---:|---:|---:|---:|
| 中转站 gpt-4.1-mini 复测 | 7/7 | 2.97 秒 | 3.10 秒 | 3.90 秒 |
| Google 直连 gemini-3.1-flash-lite，首轮 | 7/7 | 1.39 秒 | 1.52 秒 | 2.34 秒 |
| Google 直连 gemini-3.1-flash-lite，调整后 | 7/7 | 1.60 秒 | 1.65 秒 | 3.79 秒 |

两次完整 Google 测试均未走备用路线。中间另一次测试第 5 题等到下一句开始仍未答完，旧脚本中断，该轮不计入表中。已改为检测到人声就取消未完成的回答，脚本单独记录打断和失败。原先过早切换服务可能放大延迟。调整后，慢请求可以用完同一个等待时间。独立的三窗口密集表格测试，原图命中 8/8，降低模型看图分辨率后命中 6/8。

另用 WebSocket 实时回放 7 句合成语音和模拟画面，`gemini-4-live` 复测首段字幕中位数 0.94 秒，末段 1.86 秒。`gemini-live-1` 和 `gemini-4-live` 在这套测试里都曾漏读数量变化和读错终端警告码。实时测试手动标记发言结束，不含会话建立和本地断句等待。它与主程序的计时口径不同。各路线使用的模型、网络及接口不同，无法单独推算中转站耗时。

## 验证和排查

`--timings` 在 `data/timings.log` 写入事件、时间和数值指标，每次启动会重写。不要和含原文的 `--log` 混用。比较相同任务时，按以下字段拆分耗时。

| 事件 | 字段和含义 |
|---|---|
| final | `endpoint_ms` 从最后一帧人声到最终文字，`ms` 为解码。两者可能重叠 |
| answer_end | `first_ms` 从发起问答到首段，`ms` 到完整回复，`capture_ms` 获取画面用时，`pictures` 发图张数，`fallback` 是否尝试备用模型 |
| thinking | `picture` 是否附图，`picture_model` 和 `long_model` 标出模型选择 |
| task_done | `first_action_ms` 首个动作或整项耗时，`ms_model` 累计等模型，`ms_settle` 等界面稳定，`ms_snap` 获取控件列表 |

以下验证使用模拟输入和离屏窗口，不录音、不请求云端、不执行桌面指令。

```powershell
.venv\Scripts\python.exe tests\test_units.py
.venv\Scripts\python.exe tests\check_interaction.py
.venv\Scripts\python.exe tests\test_realtime.py
.venv\Scripts\python.exe tests\test_gemini.py
.venv\Scripts\python.exe tests\check_overlay.py
.\tests\make_speech.ps1 -OutDir data\test_interactive -LinesPath tests\speech_interactive.txt
.venv\Scripts\python.exe tests\bench_stt.py --interactive
```

下面是可选的云端复测，会产生 API 用量。程序只生成测试输入，执行器被替换为记录器。语音端到端测试需要 Windows 中文合成声音，传给模型的是转录文字和合成图。为每次测量指定独立名称。全量初筛可改用 `bench_routes.py --name fresh --all-chat --refresh`，会尝试模型目录中的聊天候选。

```powershell
.venv\Scripts\python.exe tests\bench_routes.py --name plans --suite plan gpt-5.4-mini
.venv\Scripts\python.exe tests\bench_routes.py --name workflows --suite workflow gpt-6.1-terra
.venv\Scripts\python.exe tests\bench_routes.py --name icons --suite vision claude-sonnet-4-6
.venv\Scripts\python.exe tests\bench_answers.py --name readtest --dense gpt-4.1-mini
.venv\Scripts\python.exe tests\bench_answers.py --name pointertest --pointers gpt-4.1-mini
.venv\Scripts\python.exe tests\bench_interaction.py --name routes
.\tests\make_speech.ps1 -OutDir data\test_e2e -LinesPath tests\speech_e2e.txt -Voice "Microsoft Yaoyao"
.venv\Scripts\python.exe tests\bench_spoken_answers.py --name spoken
.venv\Scripts\python.exe tests\bench_spoken_answers.py --name google --google
```

Google 直连测试中的 `google=1` 表示最后一次尝试走 Google，`fallback=1` 表示使用了备用问答。仅复测下列 Live 音视频路线需要额外安装 websockets，主程序不依赖它。每次运行都会把测试录音和模拟图发给 Google 并消耗额度。

```powershell
uv pip install --python .venv\Scripts\python.exe websockets==17.4
.venv\Scripts\python.exe tests\bench_gemini_live.py gemini-live-1
.venv\Scripts\python.exe tests\bench_gemini_live.py gemini-4-live
```
