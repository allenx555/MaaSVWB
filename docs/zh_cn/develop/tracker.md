# 记牌器开发与验证

## 更新公共卡牌目录

独立记牌器和 Avalonia 预览读取同一份 `assets/cards/index.json`，安装版路径为 `cards/index.json`。本次来源为 [SVWBData](https://github.com/allenx555/SVWBData) 的 `2026-12-27-wizard2-11.11.0` 快照。2,178 个短码对应 2,177 个基础 ID，68 条缺中文名，按短码占位。异画共用基础 ID 计数，短码区分大小写。

SVWBData 提供短码、卡牌 ID 和名称。基础费用、类型及卡图 ID 取同版本的本地 Wizard2 普通卡变体表。更新前核对来源版本，更新时校验清单摘要、名称键、短码和基础 ID。索引中保留两个来源的 SHA-256，缺少本地 CSV 时仍可使用已提交的索引。

```powershell
.\.venv\Scripts\python.exe tools/sync_cards.py --svwb-data ..\SVWBData --variants ..\SVWBData-dev\snapshots\2026-12-27_11.11.0\decoded\card_variants.csv --check
```

移除 `--check` 可重建索引，更新时仅提交生成的索引。不要提交本地卡图、原始变体表或对局数据。独立识别通过 `agent/card_data` 合并已审核的别名。地城仍使用原来的 `battle/card_catalog.json` 和策略，不因收录某个名称就新增可执行的卡牌动作。

## 对局状态

- `agent/tracker/ledger.py` 保存具名数量和待确认的增减，按单卡计算上下界。总数由具名基数加待确认增长、减待确认损失得到。不可相加单卡下限求总数。自动战斗的旧导入路径保留兼容。
- `agent/tracker/history.py` 将观测牌面和手动操作分开记录。撤销时跳过最后一项手动操作并重放后续观测。手牌消失不足以确认出牌或洗回，除非有执行反馈或玩家登记。
- `runtime/tracker_runner.py` 负责独立对局的阶段、手牌、起手及公开卡名候选。换牌阶段连续两次读到相同的四张牌才采用。对手回合只接受可见区域中连续两次匹配的唯一完整名称，玩家确认后入账。动画、悬停说明和短暂过场仍可能导致漏识别或误报。
- `deck_update` 事件中的 `total` 是唯一总数，`ranges` 按基础 ID 保存上下界，`pending_loss` 与 `pending_gain` 分别描述未归因的变化。保留旧的 `entries` 字段供兼容。每次更新携带当前对局 ID、递增序号、起手、时间线和可撤销状态。
- 只有桌面独立监听子进程启用标准输入通道。每条 JSON 指令带对局 ID，读入队列后由监听线程依次处理。旧局指令丢弃。界面只展示子进程回传的快照，两个窗口共享同一个 `TrackerViewModel`。穿透仅修改悬浮窗自身的 Windows 扩展样式。
- 保存的牌组、显示偏好和最近 30 局的事件保存在当前用户 `%APPDATA%\MaaSVWB\tracker` 下，独立高清版配置使用 `tracker.windows`。不会保存屏幕图像。关闭程序后重开默认恢复鼠标交互。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*tracker*.py'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_card_data.py
.\.dotnet\dotnet.exe run --project gui/MaaSVWB.Desktop.IntegrationTests -- $PWD.Path "$PWD\.venv\Scripts\python.exe" --tracker
```

集成测试使用独立临时目录与真实 Python 子进程，注入模拟手牌。实机验收时需另行核对中文 1280×720 和高清版的换牌、连续对局、对手出牌显示位置、手牌展开时间，以及前后手回合划分。
