# MaaSVWB 每日任务架构与验收

下表按阶段保留实现与当时的验收记录，V1～V5 分别对应第 6 节的 A～E。部分早期限制已在后续阶段解除。当前行为见[列表与入口](#列表与入口)、[运行边界](#运行边界)和[调度规则](#调度规则)。
命令和当前限制见[每日任务使用说明](../daily.md)，功能取舍和待验证场景见[日常功能设计](daily-features.md)。

| 阶段 | 阶段内容 | 验收边界 |
| --- | --- | --- |
| V1 | [单轮队列](../../../agent/routine/runner.py)、设备锁、用户列表、停止和 SQLite 记录 | CLI、Avalonia 和 Agent 共用动作注册表。Agent 已做无设备自检，通用 UI 尚未联机验证 |
| V2 | [页面观测](../../../agent/daily/observation.py)、[导航与回放](../../../agent/runtime/navigation.py)、MuMu 多屏定位 | 中文 1280×720 的主页、任务、商店和卡包页已实测。已知弹窗处理只在离线回放启用 |
| V3 | [五项日常](../../../agent/daily/tasks.py)、[桌面日常页](../../../gui/MaaSVWB.Desktop/Views/DailyView.axaml)、单项执行和高级选项 | 实机已核对一次免费登录卡包的弹窗、开包结果和后续付费入口。常规任务只看目标进度 |
| V4 | [任务规划](../../../agent/daily/planner.py)、[单局地城](../../../agent/runtime/solo.py)、变更与逐局对账 | MuMu 实战一局，调试中断后续打。随从和进化计数上升。变更分支仅回放，练习和 Quest 不开放实机 |
| V5 | [定时触发](../../../agent/routine/schedule.py)、[Windows 计划](../../../gui/MaaSVWB.Desktop/Services/DailyScheduler.cs)、独立结果、[批量解法](../../../agent/routine/batch.py) | 已测试计划文件、去重、XML 和子进程协议。未注册真实计划或实机批跑解法 |
| V6 | 刷新证据、结果弹窗恢复、加载等待、局间时间判断、逐局报告 | MuMu 五项队列自动完成一局地城并回到主页，重跑地城和乐园未重复操作。登录、免费包未确认，三项目标未增长，整轮为部分完成。断线恢复、变更和计划触发仅离线验证 |
| V7 | [剩余目标](../../../agent/battle_engine/objectives.py)、[整手规划](../../../agent/battle_engine/policy.py)、额外梦魇牌、随从及守护定位 | 首次实测发现所选梦魇与内置快攻牌组不同。后续补充卡与守护修正用已有画面和单元测试验证，仍需实测任务增长 |
| V8 | [乐园全页识别](../../../agent/daily/park_board.py)与[视觉标记](../../../agent/daily/visual.py) | MuMu 实测广场内外。满分和未满分的留存画面均用 Maa OCR 核对。读数仅留在当前画面，不做跨周记录 |
| V9 | [公会问候和公开观战](../../../agent/daily/park_activities.py) | 实机核对公会频道、问候表情位置及手动观战、退出路径。实际发送和任务从 0/1 变成 1/1 仅回放。欧丝仅识别卡片，桌面置灰，不生成执行入口 |
| V10 | [礼物箱和通行证奖励](../../../agent/daily/rewards.py) | 实机自动识别空礼物箱、通行证暂无可领。领取和回执恢复仅离线回放 |
| V11 | 入园钥匙、礼物箱和通行证奖励实机验收 | 国服安卓已核对入园钥匙领取及重启后的回执。礼物箱和通行证免费档仍待可领取画面 |
| V12 | [安卓游戏启动](../../../agent/runtime/game_display.py)、[会话识别](../../../agent/daily/session.py)、日常断线恢复 | MuMu 只读确认已运行的客户端和横屏截图。冷启动、登录、公告、重连、账号变化及停止用模拟数据验证 |
| V13 | 乐园每周阶段奖励及宾果奖励 | 暂未开放自动领取，等待可领状态 |
| V14 | [定时补跑](../../../agent/routine/scheduled.py)、[本机通知和计划摘要](../../../agent/routine/notifications.py) | 已测试配置、时段去重、补跑限制、通知失败和桌面端摘要。未注册真实计划，未验证通知可见性 |
| V15 | 欧丝单人对战与快攻梦魇适配 | 保持禁用，等待任务未完成时验证 |

2026-12-29，国服安卓 11.11.0 已实测「进入乐园」从 0/1 变为 1/1、领取一次、重启任务核对「宝箱钥匙」回执及原格完成状态。同日重跑未重复领取。断网场景仍需单独验证。详见[领奖验收记录](./daily-features.md#已验收的领奖流程)。

可执行的任务 ID 直接对应处理器白名单，列表使用有序的 ID 数组。目录中的 `available: false` 只保留桌面占位，计划解析和 Project Interface 生成均排除该项。
乐园的两项可选操作要求先从当前任务格读到唯一、明确的未完成目标，再从该格取入口。确认前后的任务卡属于同一账号。发送表情和准备观战前写入当日操作记录，成功依据是原任务卡已完成。聊天内容和公会名不会写入日常结果。
导航通过 Maa OCR 读取同一帧的文字，再结合布局区域和底栏亮度判断是否有遮罩。
实机动作由代码白名单和当前画面共同限制，配置文件不能加入新动作。任务条件和来源见[常规任务对照](../daily-missions.md)。

## 1. 一次运行是什么

用户在「日常」页右上方的「连接设置」中选择运行平台和目标，其他页面通过顶部「设备连接」访问同一面板。左侧复选框控制是否执行，任务名称和箭头控制行内展开，行首手柄支持拖动及右键上移、下移。点击「开始日常」后，程序连接一次设备，按顺序读取游戏进度并执行需要的项目，最后显示本轮结果和游戏内仍未完成的目标。
「完成每日任务」内部完成扫描和单局后的进度核对。高级选项配置刷新策略、地城局数和整轮时限。
「地城试炼」要求每个游戏日取得 1 场胜利，与「完成每日任务」共享地城胜场、本轮局数和时限。常规任务没有单独的奖励复查步骤。

### 列表与入口

| 入口 | 提交内容 |
| --- | --- |
| 桌面端开始日常 | 按顺序提交已勾选任务及组内子项的 ID 和选项。只执行一项时仅勾选该项，统一从「开始日常」提交 |
| 安卓定时 | 在左下角「定时计划」弹层管理计划。按保存的任务快照和目标设备运行，手动调整不覆盖计划 |
| 命令行 | 可用 `--daily-tasks` 指定一个或多个任务 ID。未指定任务或预设时按平台采用命令行默认值 |
| 通用 Maa 前端 | 生成的 Project Interface 按单项提交，由宿主提供控制器和排序。Agent 走安卓配置，按账号和游戏日共享记录 |

桌面端的盘面解密和对战教程共用「解密与教程」标签页，各自保留执行方式和关卡选择。
「地城试炼」和「记牌器」各有独立的标签页。记牌监听是长时间占用设备的会话，
不能插进有明确结束条件的日常队列。自动战斗内部的记牌继续复用同一设备。

**两类进度要分开展示。** 例如今天已领免费包、已完成单人目标、还剩一个阶位目标。
界面可以显示「本轮所选项目已完成」和「游戏每日目标 2/3，剩余 1 项需手动」。
绝不因为程序退出码为 0 就显示「游戏日常已清空」。

### 运行边界

- 支持国服安卓 ADB、国服高清客户端和国际服 Steam、Epic 简中版。输入画面须为无黑边的 16:9 横屏，识别统一使用 1280×720。允许保留的分辨率和自动调整规则见[日常设置](../daily.md#自动调整分辨率与自动关闭)。
- 安卓手动队列和计划快照分别保存自动启动选项。可按 ADB 地址匹配并启动 MuMu，优先复用已有实例。仅在授权关闭、整轮成功、游戏已关闭且实例身份复核通过时，才关闭本轮新启动的模拟器。高清版可通过 MuMu 打开官方启动器，结束时保留模拟器。Steam 和 Epic 按所选商店启动。
- 「完成每日任务」可自动刷新明确要求阶位或随机对战的目标，也可选 70 金币策略或禁用刷新。对战只进入地城。真人匹配、房间对战、付费购买、消耗卡包券、消耗钥匙、切换账号均不在自动动作集合内。未识别弹窗和登录验证需人工处理。
- [官方卡包说明](https://shadowverse-wb.com/cht/system/cardbattle/card/)区分商店每日免费开包与消耗道具的购买。
  [官方对战介绍](https://shadowverse-wb.com/chs/system/cardbattle/battle/)将练习和限时地城列为单人内容。
  不预设每种单人模式都能推进任意每日目标，登录奖励也可能已经包含免费包。不同入口指向同一份奖励时只执行一次。

## 2. 谁决定下一步

桌面端将勾选的任务和选项交给 Runner。每轮启动一个进程，队列内复用连接，结束后退出。队列顺序由请求决定，单项处理器根据每次观测决定下一步。

```mermaid
flowchart TD
    GUI["Avalonia · DailyViewModel"] --> Req["AutomationRequest"]
    Req --> Host["tools/run_android.py · runner_cli"]
    CLI["命令行 / Windows 计划任务"] --> Host
    Host --> Plan["Catalog → Plan"]
    Plan --> Live["设备锁 · TaskSession · 执行计划"]
    Live --> Callback["ExecuteRoutine.run → run_callback"]
    PI["通用 Maa 前端 · Agent"] --> Callback
    Callback --> Nav["Reader · LiveScreen → Navigator"]
    Plan --> Replay["离线回放 · Reader + Replay → Navigator"]
    Nav --> Daily["execute_daily · HANDLERS"]
    Replay --> Daily
    Daily --> Loop["RoutineRunner.execute"]
    Loop --> Item["DailyTasks / 奖励 / 乐园活动"]
    Item --> Decision["choose_refresh / choose_match"]
    Decision --> Battle["solo.play_one → DungeonRunner → BattleRunner"]
    Loop --> Result["Journal · 逐项结果与整轮事件"]
    Result --> GUI
```

### 代码边界

| 入口 | 实际职责 |
| --- | --- |
| [DailyViewModel](../../../gui/MaaSVWB.Desktop/ViewModels/DailyViewModel.cs)、[AutomationRequest](../../../gui/MaaSVWB.Desktop/Services/AutomationRequest.cs) | 保存选择、生成命令行参数。由 [AutomationService](../../../gui/MaaSVWB.Desktop/Services/AutomationService.cs) 管理进程、停止和输出。 |
| [run_android.py](../../../tools/run_android.py)、[runner_cli.py](../../../agent/runtime/runner_cli.py) | 三个平台共用入口。检查参数组合，解析手动请求或计划，分流到实机、定时或回放。 |
| [设备锁](../../../agent/routine/device.py)、[前台鼠标锁](../../../agent/runtime/windows_foreground.py)、[日常会话](../../../agent/runtime/daily_session.py) | 约束并发，核对显示尺寸和恢复记录，处理结束时的恢复与关闭。 |
| [session.py](../../../agent/runtime/session.py)、[动作注册表](../../../agent/actions/registry.py) | 绑定 Controller、Resource 和 Tasker，注册动作。Windows 启动检查与后续队列可以复用同一 `TaskSession`。 |
| [ExecuteRoutine](../../../agent/actions/execute_routine.py)、[RoutineRunner](../../../agent/routine/runner.py) | 回调构造观测和导航对象。`execute` 串行调用处理器，记录结果。宿主在本轮结束时调用 `finish` 汇总。 |
| [Reader](../../../agent/daily/observation.py)、[Navigator](../../../agent/runtime/navigation.py) | 从实机或回放取得页面，核对帧、身份、时限和按钮，沿已知路径移动，处理弹窗、重连及输入前复核。 |
| [daily/tasks.py](../../../agent/daily/tasks.py)、[daily/planner.py](../../../agent/daily/planner.py) | `HANDLERS` 按任务 ID 分派。`choose_refresh` 选可变更的任务，`choose_match` 合并可由同一局推进的目标。 |
| [solo.py](../../../agent/runtime/solo.py)、[DungeonRunner](../../../agent/runtime/dungeon_runner.py)、[BattleRunner](../../../agent/runtime/battle_runner.py) | 进入地城、执行单局、辨认结算。日常在离开结算前写入对局结果，回到任务页后再核对进度。 |
| [Journal](../../../agent/routine/journal.py)、[accounts.py](../../../agent/routine/accounts.py) | 分别管理平台运行记录和按账号共享的限次操作、对局记录。 |

### 接入 MaaFramework

1. 运行实机任务时传入 `--task daily --daily-tasks advance_solo_missions,park_key --execute`。仅测试连接时省略业务选项和 `--execute`。打开游戏任务页扫描也会产生输入。
2. Windows 自动操作先获取同一登录会话的前台鼠标锁，再取得所需的启动锁和设备锁。高清版、Steam 和 Epic 不能同时操作鼠标。安卓按目标设备独占。设备锁和绑定身份后取得的账号锁分别生效。
3. Windows 自动启动完成就绪检查后，复用已绑定的 `TaskSession` 注册业务动作。若更新导致游戏重启，则重新定位窗口并绑定。日常队列时限从创建 `Navigator` 开始，启动检查和队列重连各自计数，见[登录与恢复](../daily.md#登录与恢复)。
4. Runner 提交顶层任务 `执行计划`。`ExecuteRoutine.run` 在回调的 Context 中调用 `run_callback`，禁止向同一 Tasker 再次排队并等待。[批量解谜和教程](../../../agent/routine/batch.py)走 `execute_batch`，复用顺序执行和结果协议，只有解谜批量跳过符合条件的已完成项。
5. 通用 Maa 客户端通过生成的单项入口传入任务 ID。Agent 自行校验队列、创建安卓运行记录并收尾，控制器由宿主管理。通用客户端联机行为仍待验收。
6. 调试任务队列时，按[命令行默认值](../daily.md#命令行)选择任务，用下面的离线回放检查导航和决策。

### 离线回放与回归测试

从仓库根目录运行第一条命令，使用[脱敏的 OCR 样例](../../../tests/fixtures/daily_scan.json)回放日常扫描。`replay_daily` 使用临时数据库和 `Replay`，不发现设备、不连接 ADB，也不写入正式运行记录。后面三条回归测试按改动范围选用。

```powershell
.\.venv\Scripts\python.exe tools/run_android.py --task daily --daily-tasks scan_missions --plan-only tests/fixtures/daily_scan.json
.\.venv\Scripts\python.exe -m unittest tests.test_daily
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_park_activities.py"
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_daily_rewards.py"
```

`--plan-only` 要和 `--task daily` 一起使用。回放与正式执行共用默认队列、动作白名单和玩法限制。只回放扫描可传 `--daily-tasks scan_missions`。安卓和高清版也接受 `--preset scan`，Steam 和 Epic 省略任务列表时默认只扫描。

回放文件的 `steps` 按页面排列。每项包含 `ocr`（矩形、置信度、文字）、`nav_lit`（底栏高亮）、`expect`（下一次预期动作）以及可选的 `point`。最后一页不配置动作。

地城回放需提供单人模式、电脑对战、地城、关卡、牌组和决定按钮的连续观测。`play_dungeon` 后接带结算及返回按钮 OCR 的画面，预期动作是 `return_dungeon`，再提供返回后的页面。回放只核对进入和结算流程，不模拟局内出牌。仅提供 `mode` 和 `outcome` 的旧捷径只供 Python 测试中的 `Simulation` 使用。

回放结果只反映流程逻辑。实机验收范围见本页开头的分阶段记录。

## 3. 一份任务定义，三类运行数据

[任务目录](../../../assets/catalog/automation_tasks.json) 定义 ID、名称、描述、可用性、安卓命令行默认项和刷新策略。[项目定位](../../../gui/MaaSVWB.Desktop/Services/ProjectLocator.cs)与桌面日常页共用目录解析逻辑。保存的项目目录缺失或日常配置不兼容时，重新选择项目及配套运行程序。通用 UI 由 [generate_interface.py](../../../tools/generate_interface.py) 生成独立的 PI 入口。
[Catalog](../../../agent/routine/config.py) 校验任务注册表和参数，拒绝重复、未知任务以及越界选项。通用 UI 的请求未明确指定任务时拒绝执行。
旧命令和旧计划保留常规任务的只读扫描。独立乐园识别、宾果和限时活动提醒已移除，读取旧列表时仅保留其余任务，若无剩余任务则不执行。

[桌面任务分组](../../../gui/MaaSVWB.Desktop/ViewModels/DailyItem.cs)将奖励归入「领取奖励」，将表情、观战和暂不可用的欧丝对战归入「乐园周常」。Runner 接收可用子项的原始 ID，在执行周常时自动读取任务卡。国服两个客户端首次默认勾选通行证奖励、表情和观战，Steam 和 Epic 首次不勾选。已有列表和计划不会自动新增任务。命令行的[默认队列与时限](../daily.md#命令行)由 `Catalog.manual_defaults` 和 `Catalog.parse` 决定。

桌面端在各平台的 `daily-queue.json` 记录所有子项的顺序、已勾选的队列和未启用组的子项选择。旧列表中交错的执行顺序保留到用户首次移动任务，此后按组连续执行。计划只保存执行所需的队列，示例如下。

```json
{
    "tasks": ["login_rewards", "daily_free_pack", "park_key", "free_pass", "advance_solo_missions", "dungeon_once"],
    "refresh_strategy": "random_only",
    "max_matches": 3,
    "run_minutes": 10
}
```

- **当日目标**从常规任务页读出，包含条件、当前进度、目标数、模式和识别置信度。条件和分母组成稳定标识，同条件重复时保留歧义。
- **运行记录**保留队列、账号作用域、游戏日、每项证据和每局结果。操作键与对局记录按游戏日和账号共享。
- **战斗策略**由代码指定单人入口和已校准的策略，日常参数不能添加新玩法或放宽消费限制。

## 4. 扫描、执行一项、复查

### 调度规则

1. 按请求顺序执行任务。首次分派前，如有待核对的回执，先尝试匹配当前队列和账号记录。仅在执行扫描或「完成每日任务」时读取常规任务卡，单独领奖无需先做全量扫描。
2. 「完成每日任务」按 `refresh_strategy` 决定是否变更。默认 `random_only` 只处理明确要求阶位／随机对战的目标。`low_coins` 只选 70 金币且能由地城推进或明确要求阶位／随机对战的未完成目标。`never` 保留次数。存在未知任务卡时不变更。变更前保存三个目标及选中项，按账号每游戏日最多尝试一次。
3. **一次只安排一局**。`MatchChoice.battle_goals()` 生成 `BattleGoals`，把目标剩余数量交给战斗引擎。[选牌识别](../../../agent/daily/dungeon_deck.py)按居中标题核对当前赛制。[地城入口](../../../agent/runtime/solo.py)优先匹配 `deck_format` 与 `deck_name`，然后按[自动选牌规则](../daily.md#地城出牌)选择。只有无限制「快梦」使用 `aggro_nightmare`，其余使用 `default_midrange`。牌名及编号参与连续帧与开局前的复核，记牌只跟踪总数。结算后先记账，再退出并按目标标识复查进度。再次读取仍无增长时停止该路线。结果中的 `matches` 保留 `focus`、`outcome`、`duration_seconds` 及可核对的 `progress`。
4. 「地城试炼」只认胜场。明确落败后可在局数与时限内继续。只确认结算、无法判断胜负时不为该项补打。中断后若只能用目标增长核销上一局，「完成每日任务」可按剩余目标继续规划，这条记录不能抵扣胜场。
5. [乐园钥匙](../../../agent/daily/park.py)从大厅或广场的「乐园任务」进入，仅匹配右侧第一格「进入乐园」及「宝箱钥匙1把」。0/1 先进入广场，1/1 检查完成标记、唯一领取按钮或清晰的亮色卡片。看到完成时跳过。点击后仍未确认则保留待核实记录，禁止重复点击。
6. 正常收尾按 `finish` 选择回主页（`home`，默认）或停留原页（`stay`）。用户停止时取消后续输入，跳过返回。

每日 Quest、任务面板条件、地城目标胜场分别建模。首版只展示未验证的 Quest 类型。
正式执行和用户回放只允许地城。历史配置仍可读取练习和 Quest，未开放的目标提示手动完成。
[DungeonRunner](../../../agent/runtime/dungeon_runner.py) 的 `play_one(enter=...)` 负责进入、战斗并返回结算结果。
日常和独立地城共用[优先牌组控件](../../../gui/MaaSVWB.Desktop/Views/DungeonDeckView.axaml)及[选牌与策略匹配](../../../agent/runtime/dungeon_selection.py)。两处都要先确认关卡和挑战入口，再核对选牌页赛制及确认页牌名。独立地城由 DungeonSession 决定再战，沿用首局确认的牌组和策略。[日常入口](../../../agent/runtime/solo.py)则先记账再退出，每局回到计划器。
「打满一局」和「取得一胜」分别计数。

### 单项执行与恢复

`execute_daily` 将 `HANDLERS` 里的方法绑定到本轮 `DailyTasks`。每个处理器返回 `Outcome`，由 `RoutineRunner.execute` 记录并决定是否继续。

- `Navigator.observe` 读取页面。`Navigator.input` 检查当前帧、操作白名单和按钮。限次操作和开局在发送前先登记，再读取新帧复核。是否完成由业务证据决定。
- 首次分派可通过 `DailyTasks.recover_receipt` 核对乐园钥匙、登录免费包、礼物箱或通行证免费档回执。项目须在本轮队列中，回执来源和待核对记录须匹配。[直接领取](../../../agent/daily/rewards.py)还需返回来源页，仍有剩余奖励时保留手动核对提示。
- `succeeded` 和 `partial` 均可继续下一项。单项 `ItemBlocked` 转为 `blocked`，`SolutionError` 复查停止和时限后转为 `failed`。若还有未执行项，`recover_item` 在已绑定账号、没有待确认操作或未决对局的前提下尝试返回主页。成功后继续，否则停止。
- 整轮的 `Blocked`、`Cancelled` 或其他未处理异常直接中止。账号变化、超过时限或失去输入权限时不会为完成后续项目而重放输入。

例如设置最多三局并关闭刷新，初次扫描发现两个可用同一单人模式推进的目标和一个阶位目标。
第一局后两个目标同时满足，计划器结束每日任务。阶位任务留给用户，余下两局额度不消耗。
如果第一局只完成一个目标，则只按另一个目标的最新进度决定下一步。
若任务页读数失败，先恢复并重新识别，绝不根据手牌、记牌器或预期伤害推算每日任务的完成度。

### 页面和证据

导航只维护有限的已知路径，例如「主页 ↔ 任务页」「主页 ↔ 商店 ↔ 免费开包页」和「主页 ↔ 单人入口 ↔ 已验证玩法」。未知页面可等待并重新截图，不能自动接管来源不明的对局。

Pipeline 提供整帧 OCR。`Reader` 先载入 [daily.json](../../../assets/resource/layouts/daily.json)。高清版、Steam 和 Epic 还必须载入 [daily_pc.json](../../../assets/resource/layouts/daily_pc.json)，覆盖 `account_badge`、`floor`、`shifted_stage_1`、`shifted_stage_clear`、`shifted_stage_3` 五个区域。缺少必需区域时不能回退到安卓坐标。

同一决策尽量复用同一帧，记录帧号、采集时间、来源和置信度。每次输入后作废旧帧。
同一观察接口提供实机和离线回放两种实现，回放按帧和预期动作推进，不能触碰真实设备。

| 项目 | 可以确认完成的证据 | 必须保留为未确认的情况 |
| --- | --- | --- |
| 登录奖励 | 奖励结果或明确的今日已领取状态 | 仅进入主页、没有弹窗 |
| 每日免费包 | 确认目标为当日免费包，出现开包结果并复查免费资格已用，或明确显示今日已开 | 只有红点消失、动画、重连或界面变化 |
| 单人对局 | 已确认单人入口，识别该模式的结算 | 仅看到战斗结束动画或通用返回键 |
| 每日条件 | 同一目标进度增长或状态已完成 | 仅有对局胜利、模型预测的出牌次数 |
| 地城试炼 | 当前账号本游戏日有地城 `victory` 记录 | `defeat`、`settled`、未决对局、仅由任务进度推断、其他玩法 |
| 乐园钥匙 | 第一格进度 1/1 且已显示完成，或当日已有确认记录 | 仅有进度、其他格奖励、识别失败或点击后无完成标记 |

## 5. 断线、重复启动和停止

### 避免重复操作

运行数据位于 `%APPDATA%\MaaSVWB\`。[Journal](../../../agent/routine/journal.py) 保存运行、分项、计划时段和分辨率恢复记录。[账号库](../../../agent/routine/accounts.py)保存限次操作与对局证据。

| 平台 | 运行库 | 账号库 | 区服键 |
| --- | --- | --- | --- |
| 国服安卓 | `daily.sqlite3` | `accounts.sqlite3` | `cn` |
| 国服高清 | `windows\daily.sqlite3` | `accounts.sqlite3` | `cn` |
| 国际服 Steam | `steam\daily.sqlite3` | `steam\accounts.sqlite3` | `global` |
| 国际服 Epic | `epic\daily.sqlite3` | `epic\accounts.sqlite3` | `global` |

`recover_interrupted` 在取得设备锁后将同设备旧轮次的 `running` 记录和未结束项目标为 `interrupted`，保留账号库里的待核对操作。若 `display_changes` 中仍有恢复记录，[日常会话](../../../agent/runtime/daily_session.py)会先检查本次恢复选项、目标身份和尺寸。不满足恢复条件时清除该条记录并提示手动核对。

游戏输入和本地事务无法一起提交，因此按「先记录意图、再输入、最后验证」处理。

- 操作键为「区服、账号摘要、游戏日、动作名」。同一免费包从不同入口访问也共用同一个键。
  场次使用独立尝试 ID 和累计预算。使用进程级设备锁，避免手动与定时并发。
- 同一账号在整轮任务中独占运行。写入 `pending` 并提交后才截图和复核按钮，其他账号不必等待本轮 OCR。
  派发前复核失败会撤销本次登记。控制器接收输入后，收到明确结果才改为 `confirmed`。断线或崩溃可能留下 `pending`，
  下次先检查游戏。若已领则补记完成，若无法确认则停在该项。定时补跑不会重复发出已有记录的操作。
- 各客户端都由 [game_day](../../../agent/routine/__init__.py) 按北京时间 04:00 划分本地记录，计划的 UTC 时差只影响触发时间。这个实现不能证明国际服的实际重置时刻。跨日或账号变化时停止，重新运行后再核对。
- 明确未开放的可选活动可以跳过。已识别的真人任务只列入手动清单。
  启用项遇到未知目标或结果时保留未确认。只有已回到安全页且没有悬而未决的副作用时，才可继续独立项目。
- 保留停止文件、Ctrl+C、Tasker 停止请求和 GUI 超时退出兜底。停止标记在本轮持续有效，
  在提交、每次设备输入、重试和等待期间检查。命令被强制终止且没有终态时，下次按中断处理。

### 结果与定时触发

[RoutineRunner.event](../../../agent/routine/runner.py) 通过 [emit_event](../../../agent/runtime/events.py) 在标准输出写入 `@maasvwb-event ` 前缀和一行 JSON。队列事件包含 `event`、`message`、`protocol=1`、`run_id`、`seq`、UTC `timestamp`、`task_id`、`platform`、`region` 和 `replay`。Maa 任务尚未绑定时 `task_id` 可为空。[DailyProgress](../../../gui/MaaSVWB.Desktop/Models/Daily.cs)按运行 ID 和递增序号接收事件。

- 常规扫描的典型顺序为 `run_started → item_started → missions_observed → item_finished → run_finished`。任务项事件带 `item_id`。观测发生在处理器内部，一轮可能没有 `missions_observed`，也可能出现多次。
- 核对回执、刷新和对战还可产生 `receipt_recovered`、`missions_rechecked`、`match_started` 和 `match_finished`。在「完成每日任务」中取得胜利时，可以提前为 `dungeon_once` 写入 `item_finished`。未执行项也会在收尾时写入 `skipped` 结果，不能要求每条结束事件都对应一条开始事件。
- Runner 等待顶层任务结束后调用 `finish`。结果包含 `state`、`reason`、`items`、`mission_summary` 和 `matches`。多项队列未全部成功时，结束消息还会列出各状态数量。以 `run_finished.items` 为准，部分项目可能在后续被补记成功。通用 Maa 前端可通过宿主任务结果和本地运行记录核对。

| 整轮状态 | 判定 | 日常命令退出码 |
| --- | --- | --- |
| `succeeded` | 启用且适用的项目全部有完成或已满足证据，收尾成功 | 0 |
| `partial` | 至少一项未完成、超出预算或无法验证，整轮无失败或阻塞 | 2 |
| `blocked` | 设备、身份、页面或待确认操作等条件不满足，或有单项受阻后恢复并完成其余任务 | 3 |
| `failed` | 执行故障、缺少业务结果或单项失败后恢复并完成其余任务 | 1 |
| `cancelled` | 用户停止 | 130 |

若单项失败或受阻后恢复并正常跑完队列，保留首个此类结果。后续若遇到必须终止的情况，按实际终止原因收尾。`finish` 保留已有的 `blocked`，即使此时收到停止请求。其他情况下先处理取消，再检查宿主错误、业务结果缺失或业务成功但框架失败。仅框架返回失败不会改写已有的 `partial`。

空队列在启动前拒绝。每个已选项目都有最终状态，未执行项标为 `skipped` 并保留原因。
游戏内目标在单独的 `mission_summary` 中标识已完成、剩余手动和未知。
任务页无法读全时不得报告清空。进程异常消失且没有 `run_finished` 由调用方标为未确认。

Windows 任务计划程序按需触发与手动执行相同的 Runner。每条安卓计划对应一个系统任务，每个时刻单独生成一个周历触发器。首个时刻保留 `hour` 和 `minute`，其余时刻用 `extra_times` 保存从午夜起的分钟数，共计最多 12 个时刻。多个补跑窗口重叠时，按最近已到的时刻归属本次触发。
计划同时记录队列快照、设备、名称、固定 UTC 时差、星期、补跑窗口和可选的 `retry_count`、`retry_delay_minutes`、`notify_result`。旧计划默认零次失败补跑，通知关闭。编辑时默认保留任务和设备，显式勾选「改用当前勾选、选项和设备」才替换。
同一计划时段的首次触发先占用唯一键。临时故障可在窗口内发出 `schedule_wait` 和 `schedule_retry`，重新获取设备并复用同一运行 ID。停止、换日、配置变化、未知弹窗、已有操作或结论不明时不再重试。
实际触发结束只产生一个 `run_finished`。先写每轮结果，再请求可选的本机通知并更新 `schedule-results/<计划 ID>.json`。通知和摘要不影响业务状态。
GUI 可编辑计划，避免同时再运行一套计时器。每轮原子写出独立的结果 JSON，
外部巡检可按计划 ID、触发时间、运行 ID 和逐项结果判断。可分享诊断 TXT 排除账号、设备地址和截图。原始日志和截图 ZIP 需另行检查并脱敏。

## 6. 实施和验收顺序

下表记录首版各阶段的交付范围。当前桌面端补跑某一项时，只勾选需要的任务及子项，再点「开始日常」。

| 阶段 | 最小交付 | 验收要点 |
| --- | --- | --- |
| A · 执行骨架 | 队列、单轮会话、任务注册、停止和结果协议 | 两个模拟任务只连接一次，第二项开始前停止无新输入，异常退出可追溯 |
| B · 识别与导航 | 主页、已知弹窗、任务面板、商店、离线回放 | 未知弹窗不点击，重复扫描去重，识别失败不会记为已领取 |
| C · 基础日常 | 登录奖励、免费包、乐园钥匙、日常页、单项补跑 | 当日跑两次不重复领，付费及券入口零点击，断线重跑先对账，回主页后才成功 |
| D · 单人日常 | 单局模式适配、任务条件与模式映射、增量规划 | 一局推进多项目标，零进度停刷，限时模式关闭可处理，真人入口零点击 |
| E · 定时与复用 | 定时触发、结果导出、已有批量任务迁移 | 无 GUI 可执行，重叠触发不争用，发布包从任意工作目录可启动 |

BattleRunner 统一回合预算和结算检查，各模式分别提供胜负识别。地城通用结算单独记录为 `settled`，不增加胜场。
各 Windows 客户端的接入范围见 [Windows 客户端连接与启动](../windows-hd.md)。

每项开放前准备可领取、已领取、识别失败和中断恢复样本。验收时区分离线回放、
真实 Maa 资源加载、授权设备端到端操作。尤其记录目标区服的重置点、每日 Quest 入口、
进度计数规则、奖励是否自动到账、免费与付费按钮差异。未见过实机领取画面的分支需单独标注验收范围。
