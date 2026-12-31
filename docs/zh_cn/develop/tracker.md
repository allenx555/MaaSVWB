# 记牌器开发与验证

## 更新公共卡牌目录

源码默认使用 `assets/cards/index.json`，安装版路径为 `cards/index.json`。当前索引来自 [SVWBData](https://github.com/allenx555/SVWBData) 的 `2026-12-27-wizard2-11.11.0` 快照。2,178 个单卡编码对应 2,177 个基础 ID，68 条缺中文名，按单卡编码占位。单卡编码区分大小写，异画共用基础 ID 计数。

SVWBData 提供单卡编码、卡牌 ID 和名称。基础费用、类型及卡图 ID 取同版本的本地 Wizard2 普通卡变体表。更新前核对来源版本，更新时校验清单摘要、名称键、单卡编码和基础 ID。索引中保留两个来源的 SHA-256，缺少本地 CSV 时仍可使用已提交的索引。

[牌组广场](./deck-hub.md)使用完整牌组长码，前两段表示赛制和职业，后面 40 段分别是单卡编码。记牌器按基础 ID 汇总张数，复制长码时保留原有的卡牌顺序和异画编码。

```powershell
.\.venv\Scripts\python.exe tools/sync_cards.py --svwb-data ..\SVWBData --variants ..\SVWBData-dev\snapshots\2026-12-27_11.11.0\decoded\card_variants.csv --check
```

移除 `--check` 可重建索引，更新时仅提交生成的索引。不要提交本地卡图、原始变体表或对局数据。独立识别通过 `agent/card_data` 合并已审核的别名。地城仍使用原来的 `battle/card_catalog.json` 和策略，不因收录某个名称就新增可执行的卡牌动作。

## 生成和更新卡图资源

在项目根目录执行以下命令，从同一快照的 SVWBData、变体表和本地 PNG 生成资源包。每次发布都要递增 `--version`。导出在临时目录中构建索引，工作区文件保持原样。

```powershell
$snap = '..\SVWBData-dev\snapshots\2026-12-27_11.11.0'
.\.venv\Scripts\python.exe tools/build_card_resources.py --svwb-data ..\SVWBData --variants "$snap\decoded\card_variants.csv" --art-dir "$snap\cards\png" --art-version 11.11.0 --version 2026122803 --output-dir artifacts\card-resources
.\tools\publish_card_resources.ps1
```

- 省略 `--svwb-data` 和 `--variants` 可直接用项目索引。卡图按图片 ID 精确匹配，支持 PNG 所在目录或其含 `wizard2` 的父目录。输出为 120×65 WebP 缩略图。
- 使用变体表时会查找相邻的 `tables/CardResourceMaster.json`。使用项目索引时可用 `--resource-master` 指定同版表。11.11.0 的表没有列名，依据普通卡、纹章、结晶和加护的对应关系推断第 1 列为原 ID、第 3 列为共用卡图 ID。换版时应复核列含义。仅在原图缺失且引用指向现有 PNG 时写入 `art-map.json`。多条记录可以共用一份图，未匹配的 ID 保持缺图。
- `cards.zip` 含索引、清单、缩略图和可选的共用卡图映射。`version.json` 含包版本、索引快照、图版本、实际图数、大小、SHA-256 和固定版本下载地址。发布脚本默认只在本机校验两个文件。源码运行时可直接预览 `artifacts/card-resources/cards.zip`。
- 确认有权分发后，在指向 `allenx555/MaaSVWB` 的工作区运行 `.\tools\publish_card_resources.ps1 -Publish`。脚本使用独立的临时 Git 索引，将两个文件原子推送到 `card-resources` 分支和全新的 `cards-版本号` 标签。客户端读取[更新清单](https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/card-resources/version.json)，按标签下载并校验。单独发布卡图无需更新主程序。
- 如需随新版程序内置，发布资源后将 `version.json` 复制为 `assets/cards/pack.json`，与同版 `index.json` 一起提交。CI 按固定版本和 SHA-256 获取资源，并对比最终发行包里的文件。本地打包前可将环境变量 `MAASVWB_CARD_PACK` 设为 `cards.zip` 的绝对路径。安装脚本要求内置索引与包内索引逐字节相同。
- 在“设置 → 更新 → 记牌器资源”导入或更新。启动检查和自动下载可单独开启。已验证的包存放在 `%LOCALAPPDATA%\MaaSVWB\card-resources`。启动时选择缓存和内置包中版本最高的有效包，损坏时回退。独立监听启动时固定资源包路径和摘要，监听结束后才切换。手选卡图目录仍优先。

桌面端选中有效资源包时，[AutomationService](../../../gui/MaaSVWB.Desktop/Services/AutomationService.cs) 通过 `MAASVWB_TRACKER_PACK` 和 `MAASVWB_TRACKER_PACK_SHA256` 向独立监听进程同时传递路径与摘要。[load_tracker_catalog](../../../agent/card_data/__init__.py) 校验后使用包内索引，与预览保持一致。直接运行命令行且未设置这两个变量时，读取默认索引。

## 对局状态

- `agent/tracker/ledger.py` 保存具名数量和待确认的增减，按单卡计算上下界。总数由具名基数加待确认增长、减待确认损失得到。不可相加单卡下限求总数。自动战斗的旧导入路径保留兼容。
- `agent/tracker/history.py` 将观测牌面和手动操作分开记录。撤销时跳过最后一项手动操作并重放后续观测。手牌消失不足以确认出牌或洗回，除非有执行反馈或玩家登记。
- 独立监听按基础 ID 取相邻两帧可见份数的较小值。两次名称匹配分数都须达到 0.75，OCR 置信度都须达到 0.80，至少一次名称完全匹配或 OCR 置信度达到 0.95。阶段变化、截图失败、手牌收起或识别张数超过手牌数会打断连续确认。
- 单张确认只扣牌库里有的新增份数，保留未识别的旧手牌。读到的牌库数只用来排除扣牌后余量过低的估计。整手连续两次一致后才推断离手并核对总数，避免把后续识别到的牌提前算作未知减少。地城自动战斗仍要求完整手牌。
- `runtime/tracker_runner.py` 负责独立对局的阶段、手牌、起手及公开卡名候选。对手回合只接受可见区域中连续两次匹配的唯一完整名称，玩家确认后入账。动画、悬停说明和短暂过场仍可能导致漏识别或误报。
- 换牌阶段只在连续两次读到相同的四张牌后记录起手，不扣减牌库。卡名在目录中找不到时，`runtime/tracker_sight.py` 在同一帧内扩大文字框复读，要求置信度至少为 0.90 且完整匹配。多个基础 ID 共用卡名时，所选初始牌组必须能唯一确定 ID，且包含这四张牌的足够份数。
- `deck_update` 事件中的 `total` 是唯一总数，`ranges` 按基础 ID 保存上下界，`pending_loss` 与 `pending_gain` 分别描述未归因的变化。保留旧的 `entries` 字段供兼容。每次更新携带当前对局 ID、递增序号、起手、时间线和可撤销状态。
- 只有桌面独立监听子进程启用标准输入通道。每条 JSON 指令带对局 ID，读入队列后由监听线程依次处理。旧局指令丢弃。界面只展示子进程回传的快照，两个窗口共享同一个 `TrackerViewModel`。穿透仅修改悬浮窗自身的 Windows 扩展样式。
- “本局切换”只在独立监听的当前对局、第 1 回合、允许切换且候选码与当前码不同的情况下可用。确认单张新牌、首次完整观测后手牌构成或牌库数变化、手动登记、进入后续回合都会锁定本局牌组。见 [TrackerRunner](../../../agent/runtime/tracker_runner.py) 和[候选牌组视图](../../../gui/MaaSVWB.Desktop/ViewModels/TrackerViewModel.Decks.cs)。
- [BattleRunner](../../../agent/runtime/battle_runner.py) 在日常和地城试炼页签自动选牌时只跟踪总数。两处只能确认赛制和牌组名，均不读取独立记牌页的输入。命令行使用固定策略时，优先用显式传入的 `--deck-code` 记牌，未传码时按策略的 `deck` 记牌，空牌表只跟踪总数。

## 配置与对局记录

[TrackerStore](../../../gui/MaaSVWB.Desktop/Services/TrackerStore.cs) 在 `%APPDATA%\MaaSVWB\` 下分别保存牌组、显示偏好和最近 30 局有事件的记录。重启后悬浮窗默认恢复鼠标交互。

| 客户端 | 配置文件 | 记牌器子目录 | 连接截图（相对项目或解压目录） |
| --- | --- | --- | --- |
| 国服安卓 | `settings.json` | `tracker` | `debug/smoke.png` |
| 主窗口的国服高清版（普通或管理员权限） | `settings.json` | `tracker` | `debug/windows/smoke.png` |
| 独立高清版助手（`--windows`、`--windows-admin`） | `settings.windows.json` | `tracker.windows` | `debug/windows/smoke.png` |
| 国际服 Steam | `settings.json` | `tracker.steam` | `debug/steam/smoke.png` |
| 国际服 Epic | `settings.json` | `tracker.epic` | `debug/epic/smoke.png` |

牌组广场和记牌器共用上表中的配置目录。`decks.json` 保存本地牌组的名称和完整长码，`deck-favorites.json` 记录收藏的公开牌组编号和已读修订号。[桌面启动](../../../gui/MaaSVWB.Desktop/Services/DesktopInstance.cs)按 Windows 用户限制单实例，避免多个窗口各自保存过期的牌组列表。国服、Steam 和 Epic 在同一助手内仍可异步更新[公开牌组库缓存](./deck-hub.md#校验与发布)，写入时需保留互斥和版本检查。更新公开库不会覆盖本地副本。

对局历史只记录事件。即使未开启 `--save-draw`，[Runner](../../../tools/run_android.py) 在测试连接或启动独立监听时仍会把连接画面保存到上表路径。同平台再次保存会覆盖原文件。[调试文件清理](../../../gui/MaaSVWB.Desktop/Services/DiagnosticRetention.cs)保留 `smoke.png`，[导出日志 ZIP](../../../gui/MaaSVWB.Desktop/Services/DiagnosticExport.cs) 时若日志和时间范围匹配，可能包含该截图。反馈问题优先导出可分享诊断 TXT，分享原始日志和图片前请脱敏。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*tracker*.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_card_*.py'
.\.dotnet\dotnet.exe run --project gui/MaaSVWB.Desktop.IntegrationTests -- $PWD.Path "$PWD\.venv\Scripts\python.exe" --tracker
```

集成测试使用独立临时目录与真实 Python 子进程，注入模拟手牌。实机验收时需另行核对中文 1280×720 和高清版的换牌、连续对局、对手出牌显示位置、手牌展开时间，以及前后手回合划分。

多设备断线已在 MuMu 和独立 Android SDK 模拟器同时在线时验证。用专用 ADB 服务启动只读记牌，取得 3 帧后断开该服务到 MuMu 的连接。另一台设备仍在线，随后 4 次读取均在原设备上失败，未切换目标或发送输入。此测试覆盖模拟器的 ADB 断线，未插拔 USB 硬件。
