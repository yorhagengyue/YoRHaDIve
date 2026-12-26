# “现在这个表” 的只读定位

Windows 桌面 Excel 已经打开且只有一个可见、未最小化的窗口时，调用 excel_info 并传入空对象即可。无需点击、切换窗口或截图。只需要核对某份工作簿时，可传入 workbook，拼写和大小写必须与返回值完全相同。指定名称不能绕过多窗口限制。

~~~json
{}
~~~

一种可能的结果如下。

~~~json
{"status":"verified","verified":true,"workbook":"工作簿1","sheet":"销售","used_range":"B4:F8","selection":"A1"}
~~~

未保存的工作簿返回 Excel 提供的名称，已保存的本机 .xlsx 返回完整绝对路径。路径和表名会提供给发起该次请求的 Agent。本机读取日志只写 Excel，不记录文件路径、表名或区域。拒绝时只返回 status 为 not_run、verified 为 false 和固定原因码。

- used_range 来自 [Worksheet.UsedRange](https://learn.microsoft.com/en-us/office/vba/api/excel.worksheet.usedrange) 的 A1 地址，含有格式的空白区域也可能被计入。它不能证明数据连续、有无表头、可否写入或某个单元格是否为空。
- selection 只在 [Window.Selection](https://learn.microsoft.com/en-us/office/vba/api/excel.window.selection) 确认为同一张表上的单个连续 Range 且地址有效时返回。图形、非连续选区、整列等情况可能省略。选中过图形后 [RangeSelection](https://learn.microsoft.com/en-us/office/vba/api/excel.window.rangeselection) 可能仍指向之前选中的单元格，故不采用它推测当前选区。
- 模块不读取正文、单元格值、公式或文件内容。通过已打开工作簿的窗口对象两次读取结构和 COM 身份，校验窗口与进程、当前表和选区，检查中途取消与撤权。只有两次一致才交付结果。这是当次观察，之后的变化无法保证。执行写入仍需要单独指定区域、审批及重新核验。
- 只支持本机普通可见工作表。多个可用窗口、分组表、工作簿不匹配、提示框、受保护视图、VBA 或 Excel 4 宏、共享编辑、远程位置、已开启自动保存、本机脱敏规则命中或身份变化时安全拒绝。不会自动尝试其他窗口或读取屏幕内容。

只读宿主权限允许本查询。可在 access.json 中禁用 excel_info、禁用 Excel 或关闭某个宿主，也可在 agents.json 中将 Excel.exe 加入 closed。

## 实测

~~~powershell
python -B tests/test_excel_info.py
python -B benchmarks/excel_info_live.py --run-isolated
~~~

第二项需要 Windows 桌面 Excel，发现现有 Excel 进程时退出。在本次创建的隐藏空白工作簿里建立合成测试数据，再以实际 Reader、MTA 和 COM 检查未保存、指定路径、选区、主机撤权、日志和文件状态。窗口枚举和可见性校验使用专有测试对象替代，脚本最终检查进程退出，无需用户窗口或配置。
