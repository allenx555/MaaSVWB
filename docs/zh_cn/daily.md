# 日常检查

打开已登录的中文客户端，设置横屏 1280 × 720，停在游戏主页。
在 MaaSVWB 桌面端选择对应的 ADB 设备，打开「日常」，选择预设，点击「开始检查」。

- **只查任务**进入常规任务页，读取三个任务格，最后回到主页。
- **快速日常**检查登录奖励提示、扫描任务、查看商店的卡包区，再复查奖励状态并回主页。
- 点击行末「单项」可单独检查该项。检查任务奖励时会自动先扫描任务。
- 勾选和调整顺序后，输入名称并「另存预设」。登录奖励只能放在首项，任务领奖必须排在扫描之后。
- 点击「停止运行」后取消后续操作，保留当前页面。遇到未知页面、遮罩、账号变化或验证提示时，先人工检查再重新启动。

目前实机只执行上述页面导航。不会代领、开包、消耗卡包券或货币、重置目标或进入对战。
登录弹窗、免费开包和领奖结果仍缺少当前客户端的完整实机样本，自动动作只做离线验证。
MuMu 多屏环境下，桌面端的日常 Runner 根据影之诗所在显示屏截图和输入。
检测到多屏但无法唯一定位时停止。通用 Maa UI 由宿主选择控制器。

## 如何看结果

「运行结果」列出本轮各项是否有充分证据。「游戏内常规任务」单独显示目标完成数和需手动处理的项目。
例如三格都显示「完成」时，只查任务可以成功，快速日常仍可能显示「部分项目未确认」。
没有登录弹窗无法证明已领。「1 天 1 次」可能需要钻石，不能据此判断免费资格。

桌面端显示最近一次有结束记录的结果和时间。切换预设不会改变上次结果。
本地数据位于 `%APPDATA%\MaaSVWB\`，包括自定义预设 `routines\user_*.json`、
运行记录 `daily.sqlite3` 和桌面摘要 `daily-last.json`。
不要在运行中删除数据库。日常日志按客户端 ID 的摘要和游戏日区分账号，当前以北京时间 04:00 为日界。
调试截图和框架日志可能包含游戏 ID，请先脱敏再分享。

## 命令行

在源码根目录用 PowerShell 执行。多台设备时追加 `--serial` 指定目标，必要时用 `--adb` 指定程序路径。
省略 `--execute` 时只连接并保存截图。

```powershell
.\.venv\Scripts\python.exe tools/run_android.py --task daily --preset scan --execute
.\.venv\Scripts\python.exe tools/run_android.py --task daily --preset quick --execute
.\.venv\Scripts\python.exe tools/run_android.py --task daily --daily-tasks daily_free_pack --execute
.\.venv\Scripts\python.exe tools/run_android.py --task daily --daily-tasks scan_missions,claim_missions --execute
```

`--preset` 也接受用户预设文件名去掉 `.json` 后的 ID。任务清单见
[automation_tasks.json](../../assets/catalog/automation_tasks.json)。
预设默认运行上限 5 分钟、页面补读 2 次、结束时回主页。自定义预设可设置
`run_minutes`（1～30）、`recovery_attempts`（0～5）和 `finish`（`home` 或 `stay`）。

退出码 0 代表所选项目已核实，2 代表部分未确认，3 代表需要人工检查，1 代表执行故障，130 代表用户停止。
外部调用方应同时检查本轮 `run_finished` 及其 `items`。缺失终态时保留为未确认。

## 开发验证

下面的命令只读取脱敏 OCR 样例，不发现设备、不连接 ADB，也不写入正式运行记录。

```powershell
.\.venv\Scripts\python.exe tools/run_android.py --task daily --preset scan --plan-only tests/fixtures/daily_scan.json
.\.venv\Scripts\python.exe -m unittest tests.test_daily
```

回放文件的 `steps` 按页面排列。每项包含 `ocr`（矩形、置信度、文字）、`nav_lit`（底栏高亮）、
`expect`（下一次预期动作）以及可选的 `point`。最后一页不配置动作。
自动领奖、断线和免费包样例是模拟输入。回放通过只能证明流程逻辑，实机验收范围见
[架构与验收记录](develop/daily-architecture.md)。
