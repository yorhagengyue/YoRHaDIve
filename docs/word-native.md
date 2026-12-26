# Windows Word 单次纯文本插入

在已打开的 Microsoft Word 里，手工新建一个空白文档，保持唯一可见窗口且不最小化。先提交预览，再用相同内容请求执行。名称取 Word 的 Document.Name，例如中文环境的「文档1」。不要追加 Word 标题栏后缀或文件路径。

~~~json
{"mode":"preview","app":"winword","title":"文档1","text":"会议纪要\n下次例会讨论预算。"}
~~~

将 mode 改成 apply 后，本机弹出带全文的确认框，默认拒绝，60 秒超时。仅本次批准有效。预览只校验参数，不发现窗口、不代表已获授权。正文支持 1 至 2048 个 Unicode 码点，不能全为空白。换行使用 LF，写入 Word 时转为段落符。拒绝其他控制字符、双向格式控制和非 Unicode 标量。

| 状态 | 使用方法 |
|---|---|
| ready | 预览参数有效。 |
| verified | Word 已精确读回，未调用保存。用户可在 Word 中撤销。 |
| not_run | 未尝试插入。可按固定原因码检查权限、窗口、文档状态或用户拒绝。 |
| uncertain | 已尝试插入，但无法确认结果。先人工检查，禁止自动重试或改用键盘。 |

characters 为原文的 Unicode 码点数。saved 固定为 false，表示本工具没有执行保存。确认对话框显示全文，结果与工具日志只保留状态和长度等元数据。

## 可执行边界

- 限标准 Program Files 下 Office16 的 WINWORD.EXE。要求单一可见、未遮蔽、未最小化、无弹窗的 Word 主窗口和文档窗格，且进程内只有一个普通未保存文档。自定义安装位置、分屏、多文档和其他宿主均不支持。
- 仅接受默认普通模板、没有 VBA 项目、没有跟踪修订、没有保护且未被编辑的空文档。拒绝图形、域、表格、批注等附加结构。现有非空文档先检查正文长度，不读取其正文。工具不加载模板、不调用宏、不改安全设置。Word 自身已加载的全局模板与第三方插件仍由本机管理。
- 同时服从 agents.json、access.json 的 write_text 和 winword.exe 权限、会话取消和本机操作锁。批准后重新绑定 COM 文档身份，写入前再次检查空白状态。仅向正文起点的零长度 Range 调用一次 InsertBefore。不覆盖当前选区，不启动 Word，不发键鼠事件，不用剪贴板，不保存、不发送、不关闭文档。
- 写入后再核对文档、权限、全文和编辑状态。COM 不提供检查与写入的原子事务，操作期间请勿同时编辑。程序不会自动撤销，以免撤销用户操作。

## 验证

~~~powershell
python -B tests/test_word_native.py
python -B benchmarks/word_live.py --run-isolated
python -B benchmarks/word_live.py --run-private --worker ((Resolve-Path ../.venv/Scripts/python.exe).Path)
~~~

第二项仅在没有 Word 进程的专用 Windows 测试会话运行。它创建自有隐藏实例和未保存的空文档，模拟窗口发现、审批与前台安全判断，验证实际 COM 插入、拒绝、中途撤权、重复调用拦截、读回、单次原生撤销以及无保存退出。隐藏场景无法覆盖真实可见窗口与用户点击。

第三项在从未切换到前台的独立 Win32 桌面上，以 [Word 的 /w 开关](https://support.microsoft.com/en-us/office/lifecycle/command-line-switches-for-microsoft-office-products) 启动单独进程和空白文档。运行脚本的 Python 需有 pywin32 与 psutil，worker 指定包含项目依赖与 comtypes 的 Python 绝对路径。它校验桌面、进程、窗口和 COM 身份，使用实际 Reader 与 Objects 执行。先显示并通过取消回调关闭真实确认框，再模拟一次明确批准。不会模拟按键或点击，也不操作主桌面。测试验证正文读回、重复拒绝、一次撤销、无保存关闭和进程退出。真实用户的「允许一次」按钮仍须人工验收。

实现依据包括微软的 [OBJID_NATIVEOM 与 Word 窗格绑定](https://learn.microsoft.com/en-us/windows/win32/api/oleacc/nf-oleacc-accessibleobjectfromwindow)、[Word.Window.Document](https://learn.microsoft.com/en-us/office/vba/api/word.window.document) 和 [Word.Range.InsertBefore](https://learn.microsoft.com/en-us/office/vba/api/word.range.insertbefore)。
