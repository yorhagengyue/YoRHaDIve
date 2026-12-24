# 在 Mac 上装 spacedive

macOS 14 以上，Apple 芯片。给别人的安装包见[下面](#发给别人的安装包)。`build.py` 做出来的程序只在这台电脑上用：它很小，只负责启动，代码、Python 和模型都留在这个文件夹里，**文件夹不能移走**。

## 第一次

在仓库根目录：

```sh
uv venv --python 3.12 .venv && uv pip install -p .venv -r requirements-mac.txt
uv venv --python 3.12 .venv-stt && uv pip install -p .venv-stt -r requirements-stt-mac.txt
```

语音要两样东西，来源和校验值都在 [资源清单](../assets.json) 里。没有它们也能打字用。

- `models/silero_vad_v6.onnx`：清单里的 `vad.bin`，1.2 MB。
- `models/x-asr/`：清单里的 `x-asr.tar.bz2`，下载 136 MB。解开后把三个 `.onnx` 和 `tokens.txt` 放进来，175 MB。

然后：

```sh
.venv/bin/python installer/mac/build.py            # 放进 ~/Applications
```

第一次打开时登录 Codex、选模型，再按窗口里的提示给四个权限：辅助功能、录屏、访达、麦克风。只用键盘的不问麦克风。

## 更新

更新代码，再跑一次 `build.py`。启动器没变就什么都不动，权限留着。启动器变了它会说，权限要重新给一次。

设置和日志在 `~/Library/Application Support/spacedive`。卸载：先在菜单栏图标里去掉「登录时显示桌面开关」的勾，退出，再把程序和这个文件夹删掉。

## 发给别人的安装包

给用户看的说明在 [docs/mac.md](../../docs/mac.md)。

`package.py` 做独立的 `spacedive.app` 和 dmg：Python、依赖、语音模型、Codex 都在程序里，挪到哪个文件夹都能跑。约 740 MB，dmg 约 290 MB。要 2 GB 空盘、uv 和 Xcode 命令行工具。

```sh
.venv/bin/python -B installer/mac/package.py --cache 缓存 --out 输出            # 临时签名，约两分半；试装加 --quick
.venv/bin/python -B installer/mac/check.py 输出/spacedive.app                    # 不碰屏幕、麦克风、网络和账号，十来秒
```

- 来源和 SHA-256 固定在 [assets.json](assets.json)、[../assets.json](../assets.json) 和 [macos-arm64.lock](macos-arm64.lock)。只打包受 git 管理的 `spacedive/*.py`、`*.vocab`。发现配置、账号、日志、录音，或者这台电脑的用户名和路径，就停下。
- 版本号只在 `../build.py` 里改，Windows 和 Mac 用同一个。它写在程序里和 dmg 的卷名里。文件名不带版本号，固定是 `spacedive-mac-arm64.dmg` 和 `spacedive-mac-arm64.dmg.sha256`，README 里的下载链接靠它。许可在 [NOTICES.md](NOTICES.md)。Qt 源码包和 Windows 的是同一份。
- dmg 做好后会挂上，逐个文件和程序比一遍，再验签名；不一样就重做，三次都不行就停。只重做 dmg：`package.py --cache … --out … --image-only`，用 `输出/spacedive.app`。
- Codex 保留 OpenAI 自己的签名，不重签。

### 签名

没有证书就是临时签名。它每个版本都算新程序：别人第一次打开要去系统设置放行，每次升级后权限要重新给。

有「Developer ID Application」证书以后（`notarytool` 的配置由证书的主人存一次：`xcrun notarytool store-credentials 名字`）：

```sh
.venv/bin/python -B installer/mac/package.py --cache 缓存 --out 输出 --sign "Developer ID Application: …" --notary 名字
```

别的证书会被拒绝，Apple Development 也不行：在别人的电脑上打不开，还会带出签名人的信息。

[spacedive.entitlements](spacedive.entitlements) 里的每一条：

| 条目 | 为什么要 |
| --- | --- |
| `automation.apple-events` | 问访达现在打开的是哪个文件夹。没有它，系统连问都不问就拒绝 |
| `device.audio-input` | 听你说话。识别是单独的进程，所以随附的 Python 也带着这一条 |
| `cs.disable-library-validation` | 只在临时签名时加。临时签名没有团队，主程序不认自己带的库。正式签名不加 |

辅助功能和录屏没有对应的条目，由用户在系统设置里打开。

### 装、升级、卸载

- 装：打开 dmg，把 spacedive 拖进「应用程序」。
- 升级：先从菜单栏图标退出，再拖一次，选「替换」。
- 登录时显示桌面开关：菜单栏图标里的一个勾，默认不勾，用系统的登录项（`SMAppService`）。带着勾删掉程序，开关几秒内自己退出；系统的登录项清单里会留一条没有用的记录，要干净就先去掉勾。
- 卸载：去掉那个勾，退出，把程序拖进废纸篓。设置和日志在 `~/Library/Application Support/spacedive`，不要了就一起删。Codex 的登录在 `~/.codex`，别的 Codex 程序也用它。
