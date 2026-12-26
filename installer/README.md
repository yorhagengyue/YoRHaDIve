# 构建 Windows 安装包

[回到 spacedive](../README.md) · [第三方组件与许可](NOTICES.md) · [2.3 安装及使用](../docs/core-2.3.md)

这里只给维护者使用。普通用户下载 [Windows x64 安装程序](https://github.com/yorhagengyue/spacedive/releases/latest/download/spacedive-Setup-x64.exe) 即可。

## 构建

在 Windows x64 上准备 Rust stable MSVC、Python 3.12、Git for Windows、uv、Visual Studio Build Tools 2022 的 C++ 桌面工作负载和 Windows SDK。在仓库根目录执行下列命令。构建输出与缓存放在仓库外，预留约 5 GB 磁盘空间。

```powershell
$work = Join-Path $env:LOCALAPPDATA "spacedive-Build"
$cache = Join-Path $work "cache"
$out = Join-Path $work "out"
py -3.12 .\core\export_catalog.py --check
cargo build --release --locked --manifest-path .\core\Cargo.toml
$core = (Resolve-Path .\core\target\release\spacedive-core.exe).Path
py -3.12 .\installer\agent.py --cache $cache --out $out --core $core
py -3.12 .\installer\build.py --cache $cache --out $out --core $core
py -3.12 .\installer\qt_sources.py --cache $cache --out $out
py -3.12 .\installer\mcpb.py --cache $cache --out $out --core $core
```

- `build.py` 通过 Windows `git.exe` 获取 `spacedive/` 里受版本控制的 `.py` 和 `.vocab` 文件。新增模块加入 Git 后同步更新 [应用源文件清单](app-files.txt)，让离线源码包也可构建。程序只使用独立目录中的嵌入式 Python 3.13，导入路径由 `python313._pth` 限定。
- [资源清单](assets.json) 固定 Codex、CPython、X-ASR、Silero VAD、NSIS 和许可证的来源及 SHA-256。缓存里的文件哈希不对就不会用。不会打包配置、账号、日志、视频或用户的虚拟环境。
- [依赖清单](windows-x64.lock) 固定 x64 轮子的版本和 SHA-256。源码环境可与安装包环境使用不同版本，发布时应直接验证安装版。
- 生成的 `build-*/payload` 是待安装的文件。构建程序在新的临时子目录中工作，不会清空输出目录。`--stage-only` 仅生成运行目录。`--quick` 跳过压缩，适合本机安装测试。
- `launcher.cpp` 启动随附的解释器，2.3 完整包的 `--mcp` 入口转发给同目录中的 Rust Core。`encoder.cpp` 通过 [Windows Media Foundation](https://learn.microsoft.com/en-us/windows/win32/medfound/tutorial--using-the-sink-writer-to-encode-video) 写入 H.264 MP4。Qt 库是可替换的动态库，配套源码通过 `qt_sources.py` 单独打包。

- `mcpb.py` 打出给 agent 用的包 `spacedive-mcp-x64.mcpb`：传入 `--core` 时包含编译的 Rust 核心、嵌入式 Python 及所需模块和库。不传时只构建兼容 Python 服务。它会用包里的解释器载入每一个用得到的库，启动打好的服务，核对工具和版本，再写出清单，缺一样就停下来报错。Claude Code 插件、Claude 桌面版和手动接入用的都是这个文件。

- `agent.py` 使用同版工具目录打包独立的 Agent 安装程序，包含接入窗口和开发者 SDK。

## 验证

先运行 [仓库检查](../README.md#开发验证)。再用新构建的运行目录做隔离测试。在独立测试环境中验证无人安装或主动点击安装，检查开始菜单、桌面快捷方式、仅组件自启、重复启动、覆盖升级和 Windows 卸载。`/S` 为静默模式，安装后不自动运行主程序或组件。旧版 YoRHaDIve 没能移除时退出码是 5，新旧两个程序都不会被启动。

发布前从 YoRHaDIve 1.0.2 升级一次：旧版被卸载，模型、Fast 开关和快捷键沿用。升级前在 Windows「设置 → 应用 → 启动」里关掉的组件，升级后仍然关着，静默安装也一样。再把 `payload` 复制到一个中文名的文件夹里，用那里的 `runtime\python.exe` 带 `--wav` 跑一次 `check.py`。

```powershell
$build = Get-ChildItem -LiteralPath $out -Directory -Filter 'build-*' |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$runtime = Join-Path $build.FullName 'payload\runtime\python.exe'
& $runtime -B -X utf8 .\installer\check.py
Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $out 'spacedive-Setup-x64.exe')
```

`check.py` 也会启动 `spacedive.exe --mcp`，核对 agent 的入口能用，并且更新前会退出。真实操作见 [docs/mcp.md](../docs/mcp.md)。

`check.py` 使用独立的配置和空白 Codex 目录，让 Qt 在屏幕外运行，核对组件、登录前的状态与退出流程。它不会打开浏览器或开启麦克风。附加 `--wav <文件路径>` 可用 16 kHz、单声道、16 位 PCM 的语音样本检查转录。验证实际安装目录时，先退出这份安装版的助手和组件，再将 `$runtime` 换成其 `runtime\python.exe`。

## 发布

安装向导用 `System.dll` 判断系统架构，并读取旧版组件的自启开关。维持插件在前、各文件单独压缩的布局，避免在显示安装按钮前解压整个运行环境。发布前同时计时验证普通安装与覆盖升级，静默安装不能反映首屏等待。

`build.py` 中的 `VERSION` 是安装版本，`spacedive/config.py` 和 `plugin/.claude-plugin/plugin.json` 里各有一份，由 `tests/test_mcp.py` 核对。

公开的只有发布提交：在 `origin/main` 上做一个提交，内容是要发布的源码。开发分支不推。推之前读一遍 `git diff --stat origin/main`，搜一遍本机路径、密钥和人名。

每个 Release 都要带齐下面这些文件。README 和说明里的下载链接指向最新的一个，少一个就断一个：

- `spacedive-Setup-x64.exe` 和 `spacedive-Setup-x64.exe.sha256`
- `spacedive-Agent-2.3.0-x64.exe` 和 `spacedive-Agent-mac-arm64.dmg` 及对应的 `.sha256`，独立 Agent 分开发布
- `spacedive-mcp-x64.mcpb` 和 `spacedive-mcp-x64.mcpb.sha256`，给 agent 用
- `spacedive-mac-arm64.dmg` 和 `spacedive-mac-arm64.dmg.sha256`。这一版没有重新打 Mac 包时，放上一版的，并在说明里写清楚它是哪一版
- `spacedive-ThirdParty-QtSource-6.12.1.zip`，Qt、PySide6、Shiboken6 的对应源码

不要上传整个构建目录。次序不能换：

1. 做好发布提交，在它的一份干净检出里打安装程序和给 agent 用的包。两个构建程序打包的是工作目录，不是提交。
2. 只推这个提交的标签，`main` 先不动。不先推标签的话，GitHub 会把新标签放在旧的 `main` 上。
3. 在这个标签上建 Release 草稿，传齐文件，核对以后发布。
4. 不登录，把 `releases/download/v<版本>/` 和 `releases/latest/download/` 两处的 `.mcpb` 各下载一次，核对 SHA-256。
5. 推 `main`。插件的清单从这时起才被人看到。次序反了的话，`claude plugin install` 照样显示成功，却没有任何工具，也没有提示。
6. 用一个空的 `CLAUDE_CONFIG_DIR` 执行说明里的安装命令，`claude mcp list` 里要有 `plugin:spacedive:spacedive`。

保留安装程序文件名，确保 README 中的最新版本链接可用。公开后通过匿名下载核对 SHA-256 和版本。若对安装程序进行代码签名，须在签名后重新生成对应的校验文件。
