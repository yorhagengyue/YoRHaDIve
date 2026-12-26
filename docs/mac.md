# 在 Mac 上用 spacedive

[In English](#in-english)

这份说明对应原来的语音应用。要给 Codex、Claude 或 Cursor 接入本地桌面工具，请使用 [Spacedive 2.3 Apple Silicon 版与辅助功能说明](../core/mac/README.md)。两者支持的任务与最低系统版本不同。

需要 **macOS 14 或更新的系统**和 **Apple 芯片**（M1 以后的机器）。Intel 的 Mac 用不了。

程序自带 Codex、Python、语音识别和模型，装好约 730 MB。不需要 API Key。使用模型需要网络和有 Codex 权限的 ChatGPT 账号。

## 安装

1. 打开 `spacedive-mac-arm64.dmg`。
2. 把 **spacedive** 拖进旁边的 **应用程序**。
3. 在「应用程序」里双击 **spacedive**。

### 第一次打开会被拦下

安装包暂未签名，系统会说「未打开“spacedive”」。请先确认安装包来自本仓库的 [Releases](https://github.com/yorhagengyue/spacedive/releases)，并核对了校验值，再这样放行：

1. 点 **完成**，不要点「移到废纸篓」。
2. 打开「系统设置 → 隐私与安全性」，往下翻到「安全性」，在 spacedive 那一行点 **仍要打开**。
3. 再点一次 **仍要打开**，输入这台电脑的密码。

以后就能直接打开。每次装新版本都要再放行一次，下面的权限也要重新给。

## 第一次使用

1. 点 **使用 ChatGPT 登录**，在浏览器里完成授权。这台电脑的 Codex 已经登录过的，会直接到下一步。
2. 选好模型，点 **开启语音** 或 **仅用键盘**。
3. 按窗口里的提示给权限。一次一项，给完会自己翻到下一页。不想给的点「稍后再说」。

| 权限 | 为什么要 | 不给会怎样 |
| --- | --- | --- |
| 辅助功能 | 看得到窗口里的按钮，替你点击和打字 | 不能操作电脑 |
| 录屏与系统录音 | 看图回答问题，面板透出后面的画面。不录声音 | 不能看图 |
| 自动化（访达） | 问访达现在打开的是哪个文件夹、选中了哪些文件，好把事情做在对的地方 | 整理文件可能做不了 |
| 麦克风 | 听你说话。声音只在这台电脑上识别，不上传 | 只能打字。选「仅用键盘」时不会问 |

以后要改，去「系统设置 → 隐私与安全性」。

## 怎么用

| 想做什么 | 操作 |
| --- | --- |
| 展开或收起面板 | `⌘⌥⇧L` |
| 打字，或继续暂停的任务 | `⌘⌥⇧D` |
| 停止当前操作 | 连按两次 `Esc`，或说“停” |
| 它干活时你也动鼠标 | 可以，动鼠标、转滚轮都不打断它。你点击别的地方或按键盘，它就停下来让你，说“继续”接着做 |
| 指着说“这个” | 把鼠标放在东西上，说“把这个改名叫合同”“这是什么”。也可以一句话指两处：“把这个移到那个文件夹”。说完鼠标可以移开。它分不清你指哪个时会问 |
| 撤销刚做完的事 | 说“撤销”。发出去的、永久删除的撤不了，它会告诉你 |
| 静音或恢复聆听 | 点悬浮球，或说“静音”，它就不再听。仅用键盘时，点它会打开或收起输入框。要关电脑的声音，说“电脑静音” |
| 改正在写的文字 | 直接说：“把第二句改得客气一点”“把仓库改成前台”。只动你说的那几个字 |
| 让它操作自己 | 直接说：“别挡着我”“你挪到右下角”“把你自己藏起来”“别消失”“刚才说的再显示一遍” |
| 改文字怎么显示 | 直接说：“你的回答以后显示在右上角”“你的字留久一点”，或随一次提问说“用很大的字显示在左上角” |
| 换模型、改速度、暂停 Codex | 点菜单栏右边的 spacedive 图标 |
| 登录后就能看到开关 | 点菜单栏图标，勾上「登录时显示桌面开关」。勾上后桌面上马上会出现开关，助手要点它才启动 |
| 退出 | 点菜单栏图标，选「彻底退出 spacedive」 |

## 什么会发给 Codex

- 你的问题和吩咐，转成文字以后。
- 做这件事需要的窗口信息：窗口标题、按钮和文字。
- 需要看图时，最前面那个窗口的截图。里面有什么就会发出什么，请先切到适合分享的窗口。别的窗口不发内容，只会提到程序的名字。
- 问窗口里的内容时，除了截图，窗口里看得见的文字也会一起发。不用说“这里”：比如只问“租金是多少”，不看答不了，它就会去看最前面那个窗口。
- 开着麦克风时，屋里所有人说的话默认都当作对它说的，文字会发过去。旁边有人聊天时，在菜单里勾上「闲聊模式」，或者点悬浮球静音。

声音不会发出去。聆听时，内存里会保留最近 12 秒画面，方便回答“刚才发生了什么”，可以在菜单里关掉。想全部停下，勾上「暂停 Codex 请求」或者退出。

## 它什么时候先问你

你吩咐过的发送、提交、移到废纸篓和卸载，它会直接做。只有这几类，认得出来时先问一次：

- 付款，看按钮的名字。答应的是一个人、一个数目；按钮上写的是别人或别的数目，会再问一次。
- 填密码、银行卡号、验证码、API key。
- 找不回来的事，就算是你吩咐的也问：清倒废纸篓、立即删除、抹掉磁盘或删掉宗卷、清除已删除的邮件、注销账号，还有写着「无法撤销」「永久」的提示框和网页。
- 覆盖已有的文件。你说了“覆盖”就不问。
- 关掉没保存的文件。你说了“不用保存”就不问。
- 你没提到过的删除和卸载。
- 在终端里打会删东西的命令，除非是你一字一句念的。

问的时候会写出是哪个文件，答应一次只管那一个。

想让它每次都问，在菜单里勾上「删除、发送前每次都问」。

识别靠按钮和提示上的文字，可能漏掉。付款窗口的按钮只写着「好」或「确定」时，它认不出来，点下去不会先问；程序自己画的确认窗口、没有标成密码框名字也看不出来的输入框，也认不出来。牵涉到钱的事，最后一步请自己按。请留意它在哪个窗口里动手，随时可以连按两次 `Esc` 停下。

## 已知不足

- 安装包没有签名。第一次打开要手动放行，每次升级后权限要重新给。
- 看不到程序坞里的图标，不能把文件拖进程序坞的废纸篓。删文件时它用菜单或快捷键。
- 撤销靠各个程序自己的撤销功能。文本编辑这类程序一次退多少字由它自己定，退完请看一眼。
- 按钮没有名字的程序，它只能看图点，慢一些，也更容易点错。
- 开着麦克风时，它分不清是谁在说话。
- 只在 Apple 芯片的 Mac 上能用。

## 升级

先从菜单栏图标退出，再把新版本拖进「应用程序」，选 **替换**。设置会保留。

## 卸载

1. 点菜单栏图标，去掉「登录时显示桌面开关」的勾，再选「彻底退出 spacedive」。
2. 把「应用程序」里的 spacedive 拖进废纸篓。
3. 不想留设置和日志，就在访达里按 `⌘⇧G`，输入 `~/Library/Application Support/spacedive`，删掉这个文件夹。

Codex 的登录信息在 `~/.codex`，别的 Codex 程序也在用。只有 spacedive 用它时才删。

## In English

spacedive for Mac needs macOS 14 or later and Apple silicon. Codex, Python and speech recognition are included. You need a ChatGPT account with access to Codex, and a network connection.

**Opening it the first time.** The app is not signed, so macOS stops it. Drag spacedive to Applications and open it. Click **Done**, not “Move to Trash”. Open System Settings → Privacy & Security, scroll down to Security, click **Open Anyway** beside spacedive, and enter the password of this Mac. This has to be done again for each new version.

**Permissions.** The app asks for them one at a time.

- **Accessibility** lets it see buttons, click and type for you. Without it the app cannot work your Mac.
- **Screen & System Audio Recording** lets it look at the front window to answer a question. It does not record sound.
- **Automation (Finder)** tells it which folder is open and which files are selected.
- **Microphone** lets you talk to it. Speech is recognized on this Mac and is not uploaded. It is not needed if you only type.

**A few things to ask for.** Say or type them in your own words.

- “Make the second sentence more polite” rewrites those words where they stand and leaves the rest alone.
- “Move to the bottom right”, “hide yourself” and “show your last answer again” are about the assistant itself.
- “Show it in large letters at the top left” says how an answer is shown.
- “How much is the rent?” is answered from the window in front when it cannot be answered without. A picture of that window and the text in it are sent to Codex then.
- “Mute” makes it stop listening. To turn off the sound of the Mac, say “mute the Mac”.

**What is sent.** What you say or type goes to Codex as text, with what it needs to know of the window in front. When you ask about what is in that window, the text you can see in it is sent along with a screenshot.

**What it asks about first.** Where it recognises them, it asks before it presses a button whose name says that it pays, fills in a password, card number or code, or does something that cannot be undone. A payment window whose button says only "OK" is not recognised, and neither is a confirmation window that a program draws by itself or a password box that is neither marked nor named as one. When money is involved, press the last button yourself. Press `Esc` twice to stop it at any time.

**Known limits.**

- Permissions have to be given again after each update, because the app is not signed.
- It cannot see the Dock, so it moves files to the Trash by menu or shortcut and not by dragging.
- Undo depends on the app you are in. Check the result.
- With the microphone on, it cannot tell who is speaking.

[随附组件和许可证 / Licences](../installer/mac/NOTICES.md)
