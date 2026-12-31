# 开发指南

本文面向 MaaSVWB 的贡献者。MaaFramework Pipeline、识别算法和 Agent 接口以
[MaaFramework 官方文档](https://maafw.com/docs/1.1-QuickStarted)及项目当前 Schema 为准。

| 要做的改动 | 从这里开始 |
| --- | --- |
| 启动开发版，定位代码 | [准备仓库](#准备仓库) · [代码与资源边界](#代码与资源边界) · [直接运行 Runner](#直接运行-runner) |
| 通过 MCP 排查问题 | [安装与自检](./maasvwb-mcp.md#安装与自检) · [查询助手和任务](./maasvwb-mcp.md#查询助手和任务) · [单步调试](./maasvwb-mcp.md#从离线校验到单步调试) · [调试提示词](./ai-development.md#mcp-调试提示词) |
| 补充解密或教程 | [添加解法](#添加解法) · [解法格式](../solution-format.md) · [从视频制作单关](./video-solution-start.md) |
| 调整日常任务 | [日常架构](./daily-architecture.md) · [常规任务对照](../daily-missions.md) · [离线回放与回归测试](./daily-architecture.md#离线回放与回归测试) |
| 调整地城或记牌器 | [对战策略](../battle-profile.md) · [记牌器开发与验证](./tracker.md) |
| 维护牌组广场 | [投稿与修订](./deck-hub.md#收稿) · [牌组库校验与发布](./deck-hub.md#校验与发布) · [针对性回归](./deck-hub.md#针对性回归) |
| 维护文档或提交代码 | [文档分工](#文档分工) · [测试与发布验证](./testing.md) · [贡献指南](../../../CONTRIBUTING.md) · [PR 规范](./pull_request_guidelines.md) |
| 准备发版 | [版本号与发版规则](#版本号与发版规则) · [本地发布](#本地发布) · [发布包验证](./testing.md#发布包验证) |

## 准备仓库

在 Windows 上准备 Git 和 Python 3.12。项目使用的 Python 与 MaaFramework 版本见 [project_versions.json](../../../tools/project_versions.json)。以下命令在 PowerShell 中执行。

```powershell
git clone git@github.com:allenx555/MaaSVWB.git
Set-Location MaaSVWB
powershell -ExecutionPolicy Bypass -File .\tools\setup_dev.ps1 -SkipTests
powershell -ExecutionPolicy Bypass -File .\tools\setup_gui.ps1
```

[setup_dev.ps1](../../../tools/setup_dev.ps1) 创建 `.venv/`、安装 `requirements-dev.txt` 并下载 OCR 模型。`-SkipTests` 跳过初始化后的全套测试。[setup_gui.ps1](../../../tools/setup_gui.ps1) 将 .NET 10 SDK 安装到 `.dotnet/`。

做 Pyright 类型检查或 Maa 配置检查时，按 [package.json](../../../package.json) 使用 Node.js 20.19.0 或更高版本。首次运行 `npm ci` 安装锁定的开发依赖，再按改动范围选择 `npm run typecheck` 或 `npx @nekosu/maa-tools check`。

启动开发版桌面端用下面的命令。需要独立高清版配置时在末尾加 `-WindowsHd`。

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\run_gui.ps1
```

## 代码与资源边界

| 要查的行为 | 代码与资源入口 |
| --- | --- |
| 从桌面发起、停止和接收事件 | [Avalonia 前端](../../../gui/MaaSVWB.Desktop/)、[AutomationRequest](../../../gui/MaaSVWB.Desktop/Services/AutomationRequest.cs)、[AutomationService](../../../gui/MaaSVWB.Desktop/Services/AutomationService.cs) → [Runner](../../../tools/run_android.py) → [命令行校验](../../../agent/runtime/runner_cli.py)和[事件输出](../../../agent/runtime/events.py) |
| MaaSVWB MCP | [工具注册与权限](../../../tools/maasvwb_mcp/__main__.py) · [离线校验](../../../tools/maasvwb_mcp/content.py) · [桌面控制](../../../tools/maasvwb_mcp/desktop.py) · [Runner 进程管理](../../../tools/maasvwb_mcp/runs.py) · [断点](../../../tools/maasvwb_mcp/session.py)与[盘面检查](../../../tools/maasvwb_mcp/observation.py) |
| 关卡选择与执行 | [关卡目录](../../../assets/catalog/)、[正式解法](../../../assets/resource/solutions/)、[解法模型和执行器](../../../agent/solution_engine/)、[列表导航与执行](../../../agent/runtime/runner.py) |
| 识别与位置 | [Pipeline](../../../assets/resource/pipeline/)、[布局](../../../assets/resource/layouts/)、[项目 Schema](../../../assets/schemas/)。统一按 1280×720 识别，Windows 日常还需 `daily_pc.json`。 |
| 日常队列 | [任务目录](../../../assets/catalog/automation_tasks.json)、[队列、记录和定时](../../../agent/routine/)、[任务处理器](../../../agent/daily/tasks.py)、[导航](../../../agent/runtime/navigation.py)和[单局入口](../../../agent/runtime/solo.py)。完整调用链见[日常架构](./daily-architecture.md)。 |
| 地城对战 | [策略与卡牌注册表](../../../assets/battle/)、[决策引擎](../../../agent/battle_engine/)、[地城入口](../../../agent/runtime/dungeon_runner.py)、[连战计数](../../../agent/runtime/dungeon_session.py)和[单局战斗](../../../agent/runtime/battle_runner.py) |
| 独立记牌 | [公共索引](../../../assets/cards/index.json)、[索引加载](../../../agent/card_data/)、[监听](../../../agent/runtime/tracker_runner.py)、[余量与历史](../../../agent/tracker/)。资源更新见[记牌器开发说明](./tracker.md)。 |
| 牌组广场 | [内置牌组库](../../../assets/decks/library.json)、[牌表校验](../../../gui/MaaSVWB.Desktop/Services/DeckCatalog.cs)、[更新与缓存](../../../gui/MaaSVWB.Desktop/Services/DeckFeed.cs)、[浏览与收藏](../../../gui/MaaSVWB.Desktop/ViewModels/DeckHubViewModel.cs)和[投稿预览](../../../gui/MaaSVWB.Desktop/ViewModels/DeckSubmissionViewModel.cs)。 |

对战引擎的 `turn_board.py` 记录随从身份和攻击状态，`simulation.py` 负责单步推演，`policy.py` 选择动作，`strategies.py` 定义不同打法的偏好。自定义规则见[对战策略](../battle-profile.md)。可用 [import_battle_deck.py](../../../tools/import_battle_deck.py) 从外部 SVWBData 生成限定牌组的注册表和策略草稿。

## 开发流程

1. 从 `main` 创建范围明确的分支。目录、解法和接口配置有变动时，先更新相应源文件。[interface.base.json](../../../assets/interface.base.json) 是通用 Maa 客户端的基础配置，`assets/interface.json` 是生成文件。
2. 按[本地验证范围](./testing.md#本地运行)选择最小回归用例及必要检查。只改文档时检查差异、受影响的命令和链接。大版本更新要跑全套，发标签前一律执行[完整本地 CI](./testing.md#发标签前的本地-ci)。
3. 涉及实机行为时，仅在明确授权的设备上验证，分别记录运行环境和观察到的结果。提交前阅读 [PR 规范](./pull_request_guidelines.md)及 [AI 辅助开发说明](./ai-development.md)。

不要提交 `.venv/`、`.dotnet/`、`.ai-tools/`、`.codex/config.toml`、OCR 模型、完整解包数据、原始视频、调试截图或构建产物。

### 添加解法

1. 在 `assets/catalog/*_catalog.json` 匹配关卡并复用 ID。参考同类正式解法，在 `assets/resource/solutions/<id>.json` 编写列表导航和[语义动作](../solution-format.md)，按每一步的实际手牌与场上位置重新编号。教程用[操作指引](../solution-format.md#对战教程)同步，旧录制仍可用[回放动作](../solution-format.md#回放-mumu-操作录制)加载。
2. 从视频制作时，先读[单关工作流程](./video-solution-start.md)，按[视频工具说明](./video-to-solution.md)准备环境、抽帧并整理候选稿。证据、进度和草稿留在本地 `artifacts/puzzle-video/`。只做候选稿时不接入正式目录、不连接设备。
3. 正式接入时检查 JSON、从列表进入、通关和返回列表。把静态检查与实机结果分开写入[关卡进度](../solution-status.md)。目录、正式解法或基础接口变更后，重新生成并核对通用接口。

```powershell
.\.venv\Scripts\python.exe tools\generate_interface.py
.\.venv\Scripts\python.exe tools\validate_content.py
.\.venv\Scripts\python.exe tools\generate_interface.py --check
```

使用 MaaSVWB MCP 时，可以先[按 ID 校验单关](./maasvwb-mcp.md#离线校验单关)，再在已授权的目标上[逐步核对动作](./maasvwb-mcp.md#核对第-3-步攻击)。单关校验只覆盖该解法，正式接入仍按上面的命令检查全项目内容和接口。

## 直接运行 Runner

[run_android.py](../../../tools/run_android.py) 同时服务四个客户端，默认平台为安卓。自动发现失败时追加 `--adb "adb.exe 的完整路径"`，发现多台设备时用 `--serial` 指定目标。以下命令按需单独运行。

只测试连接、保存 `debug/smoke.png`，不点击游戏。

```powershell
.\.venv\Scripts\python.exe tools\run_android.py
```

可从已登录的游戏主页或盘面解密列表运行指定解法。日常、解密、教程和地城启动时，若停在其他关卡列表或可识别的普通菜单，助手会核对标题和底栏，连续两帧确认“主界面”按钮后点击一次，确认已回主页再继续。

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task puzzle --solution puzzle_001 --execute
```

批量运行盘面解密或对战教程时，指定 `--task puzzle` 或 `--task tutorial`，再传 `--batch ID1,ID2 --execute`。用[关卡清单](../solution-status.md)中的实际 ID 替换占位符，游戏停在主页或对应列表，单轮只连接一次。只有首项允许从主页导航，后续各项都要确认已回到对应列表。调试重置或中途续跑时不会从主页选关。

默认按传入的 ID 顺序运行。盘面解密批量任务加上 `--puzzle-list-order` 后，会在指定的关卡中按游戏列表从上到下选关，每次返回列表后重新读取顺序。桌面端“自动完成所有未完成的解密”使用此选项。整组显示“全部完成”时可以先检查其他页签，最终仍会逐行核对完成和领取状态。

停在游戏主页或地城关卡列表。第一条命令按桌面端的默认设置自动选牌，优先找无限制「快梦」，找不到时按[选牌规则](../daily.md#地城出牌)改选并使用通用中速。后两条命令沿用游戏内已选牌组，分别使用通用中速和快攻梦魇。三条命令的目标均为 3 胜。中断后请返回主页或关卡列表。

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task dungeon --deck-format unlimited --deck-name=快梦 --battle-count 3 --execute
.\.venv\Scripts\python.exe tools\run_android.py --task dungeon --battle-count 3 --execute
.\.venv\Scripts\python.exe tools\run_android.py --task dungeon --profile aggro_nightmare --battle-count 3 --execute
```

独立记牌只读取画面。把示例中的占位文本换成含 40 张牌的完整长码，按 Ctrl+C 停止监听。使用固定策略的独立地城也可传入 `--deck-code` 覆盖记牌所用的牌表，出牌策略仍由 `--profile` 指定。

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task tracker --deck-code "完整牌组长码" --execute
```

调试日常任务可先[离线回放日常扫描](./daily-architecture.md#离线回放与回归测试)，再按需查看[日常命令行](../daily.md#命令行)和 [Windows 客户端启动参数](../windows-hd.md#命令行运行日常)。

### 普卡分解

国服安卓和高清版可用 Runner 从已登录的主页进入“卡牌 → 卡牌一览 → 一键分解卡牌 → 分解所选卡牌”。也可从沿途页面或空选区开始。首次引导出现时才会关闭。任务会打开下方筛选，确认只勾选“普通”，从第一页开始扫描。其他筛选条件会保留。

将示例中的设备地址换成目标模拟器的地址。第一条命令仅导航、筛选和翻页，按页输出可选位置和未识别格数。第二条命令额外选卡，最多选 8 种，停在游戏确认框。

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task liquefy --serial 127.0.0.1:16384 --execute
.\.venv\Scripts\python.exe tools\run_android.py --task liquefy --serial 127.0.0.1:16384 --execute --select-for-preview --max-kinds 8 --keep-three-normal
```

命令行扫描和预览默认按游戏上限合计保留 3 张（`--keep-three-total`）。加上 `--keep-three-normal` 后，每种普卡只选超过 3 张的部分，闪卡不计入保留量。两种规则均只选普卡。例如 4 普 2 闪时，合计保留选 3 张普卡，保留 3 普选 1 张。桌面“小工具”默认保留 3 普并预览。

**自动分解无法撤销。** `--auto-liquefy` 和 `--select-for-preview` 互斥。自动模式必须显式指定一种保留策略。`--max-batches` 仅用于自动模式，范围为 1–99，默认 1 批。预览和自动模式均可限制每批的 `--max-kinds`（1–40 种，默认 40）和 `--max-copies`（1–999 张，命令行省略时不另设张数限制）。小批实测应同时限制种类、张数和批次。

高清版先运行 `.\.venv\Scripts\python.exe tools\run_android.py --platform windows --list-windows`，再把命令中的 `--serial 127.0.0.1:16384` 替换为 `--platform windows --hwnd 窗口句柄 --window-pid 进程号`。请使用与游戏权限相同的终端，并按[高清版准备说明](../windows-hd.md)检查显示设置。

启动时遇到已有选卡、确认框或完成提示会停止。每次上滑核对选中数量和乙太，保留 3 普时还会核对剩余张数。自动模式只提交本次选出的卡牌，核对确认框中所有页的卡图、数量和乙太明细，每批只发一次提交。收到完成提示并确认余额后才累计到账，再检查返回后的选区和余额。若收到 `liquefy` 事件 `state=uncertain`，请人工核实，勿重新提交。

已用管理员权限打开支持该功能的桌面助手时，可直接从“小工具”启动同权限的 Runner。通过下面的本机控制接口执行 `start liquefy` 只支持预览，调用进程仍需与助手同用户、同登录会话、同权限。

## 本机控制接口

在 Windows 上启动开发版 GUI 后，可从项目根目录用 [control.ps1](../../../tools/control.ps1) 连接同一用户、登录会话和权限级别的窗口。接口默认开启，在“设置 → 通用”中可查看进程号或关闭接口。找不到实例时，先检查这项设置和 PowerShell 的管理员权限是否与 GUI 一致。

```powershell
.\tools\control.ps1 instances
# 将 1234 换成目标窗口的进程号
.\tools\control.ps1 status -InstanceId 1234 | ConvertFrom-Json
.\tools\control.ps1 logs -InstanceId 1234 -Tail 50 -Follow
```

用 `status` 核对平台、设备、`busy` 和 `selection`。顶层 `profile` 区分 `standard` 与 `windows` 配置。`selection.dungeonBattleCount` 提供目标胜场，策略 ID 和记牌器牌组码需在界面核对。保持日志订阅，在另一个终端执行 `.\tools\control.ps1 start daily -InstanceId 1234` 可按当前勾选启动日常。要停止任务可执行 `.\tools\control.ps1 stop -InstanceId 1234`，也能停止从界面启动的任务。按 Ctrl+C 只结束订阅。

`accepted` 和 `stopping` 分别表示已受理启动和停止请求。等 `status` 返回 `busy=false` 后，结合日志和 `history` 中的日常结果判断是否成功。请求超时先查状态，避免重复启动。解谜、教程、地城和记牌器的命令见[完整命令表](../../release/README.md#本机控制)。

通过 [MaaSVWB MCP 控制助手](./maasvwb-mcp.md#查询助手和任务)时，`desktop.py` 调用同一份 `control.ps1`，并根据 `get_status` 返回的 `snapshot` 复核目标、忙闲和选择。按关卡 ID 调试时，[worker.py](../../../tools/maasvwb_mcp/worker.py) 独立启动 Runner，沿用设备锁和 PC 前台鼠标锁。两条路径分别用 `control_desktop` 和 `stop_run` 停止。

### 接入其他客户端

[LocalControlServer](../../../gui/MaaSVWB.Desktop/Services/LocalControlServer.cs) 使用 Windows 命名管道。[LocalControl](../../../gui/MaaSVWB.Desktop/ViewModels/LocalControl.cs) 在 GUI 线程上读取状态，调用与界面按钮相同的命令。`instances` 由脚本在本机枚举，管道命名和进程号校验见脚本。

每个连接发送一条以换行结束的 UTF-8 JSON 请求，含换行最多 1024 字节。以下各行分别使用独立连接。

```jsonl
{"command":"status"}
{"command":"logs","tail":50,"follow":true}
{"command":"start","task":"daily"}
{"command":"stop"}
```

服务端每行返回一个 JSON 对象，命令失败时包含 `ok=false` 和 `error`。订阅日志时首行是快照，后续响应的 `lines` 包含新增日志。`reset=true` 表示窗口已清空日志或切换平台，客户端应清空旧记录。每个窗口最多允许 8 个并发订阅。

仅回归本机控制时，在仓库根目录运行以下命令。测试使用临时配置和测试子进程，无需连接游戏。

```powershell
.\.dotnet\dotnet.exe run --project gui\MaaSVWB.Desktop.IntegrationTests -- . .\.venv\Scripts\python.exe --control
```

## 文档分工

- [仓库首页](../../../README.md)介绍功能、平台要求和第一次运行的步骤。界面截图放在 [docs/images/readme](../../images/readme/)，使用独立配置并检查日志、账号和本地路径。
- [发行包手册](../../release/README.md)提供完整操作步骤、默认值和故障排查。[install.py](../../../tools/install.py) 将它单独复制到 `install/README.md`。手册内的操作说明应能离线阅读，避免依赖源码目录下的图片和文档。
- [日常任务](../daily.md)、[Windows 连接](../windows-hd.md)和[对战策略](../battle-profile.md)分别维护高级选项、平台差异和 JSON 配置。实现细节与测试步骤放在对应的开发文档中。
- [MCP 指南](./maasvwb-mcp.md)维护安装、工具参数、授权和取证流程。[AI 辅助开发](./ai-development.md)提供任务提示词，[MCP 离线验证](./testing.md#mcp-离线验证)列出各模块的回归方法。
- 修改关卡目录或正式解法时，同步更新[关卡进度](../solution-status.md)和两份 README 中的收录数。按平台记录实际通关情况。登录、前台操作与整轮日常的验证范围单独记在 [Windows 客户端实测](../windows-hd.md#实机验证范围)。

## 版本号与发版规则

主程序正式版使用 `vX.Y.Z`，打包时从 Git 标签读取版本号。沿提交历史找到最近一次已在 GitHub 发布的正式版，
按此后影响最大的改动决定升哪一位，右侧各位归零。
提交类型用于整理更新说明。例如，补一关教程和完成整个系列都用 `feat:`，前者可发修订版，后者升次版本。

| 级别 | 适用改动 | 示例 |
| --- | --- | --- |
| 主版本 X | 自 `v1.0.0` 起，架构换代或不再兼容旧配置、解法格式、公开接口 | `v1.4.2` → `v2.0.0` |
| 次版本 Y | 新增功能、模块或平台，完成整套解谜或教程 | `v0.20.0` → `v0.21.0` |
| 修订版本 Z | 修复缺陷、适配游戏界面变动、优化性能，或补充少量关卡 | `v0.21.0` → `v0.21.1` |

`0.x` 阶段的不兼容改动至少升次版本。所有不兼容改动都要按 [PR 规范](./pull_request_guidelines.md#正文与发布说明)标记，并在发布说明中写清迁移步骤。

发布 `v1.0.0` 前，各客户端的核心流程都应通过[实机验收](./testing.md#授权实机验收)，日常任务应能稳定连续运行。
维护者还需明确配置、解法格式和本机控制接口的兼容范围，验证升级、数据迁移和异常恢复。

### 发布节奏

- **公测版**按需发布。在目标版本号后加 `-beta.N`，每个目标版本从 1 开始递增，例如 `v0.21.0-beta.1` → `v0.21.0-beta.2`。
- **候选版**用于需要集中验证的架构、战斗引擎或跨平台输入改动。功能冻结后使用 `-rc.N`，从 1 重新编号，只接受修复。普通更新可跳过此阶段。
- **正式版**通常每周集中发布一次功能更新。无需公开测试时，验证通过即可直接发正式版。经过预发布的版本使用同一组数字另打正式标签，例如 `v0.21.0-rc.1` → `v0.21.0`。严重问题可随时发修订版修复。

只改文档、测试或 CI 时，通常随下次程序更新发布。牌组广场首次随主程序提供，内置牌组库编译进桌面程序。后续单独更新卡图或牌组库时，无需更改主程序版本。

| 发布内容 | 分支 | 正式标签 | 操作说明 |
| --- | --- | --- | --- |
| 主程序 | `main` | `vX.Y.Z` | [发布包验证](./testing.md#发布包验证) |
| 卡图与卡牌索引 | `card-resources` | `cards-版本号` | [生成和更新卡图资源](./tracker.md#生成和更新卡图资源) |
| 牌组库 | `deck-resources` | `decks-版本号` | [牌组库校验与发布](./deck-hub.md#校验与发布) |

每次发标签前，先核对目标提交和远端已有标签，再按[发标签前的本地 CI](./testing.md#发标签前的本地-ci)运行 `.\tools\test.ps1 -TagCI`。
全部通过后才能创建和推送标签，修订版、预发布版和资源标签也适用。保留已推送的标签，即使没有生成 Release 也不移动或复用。
标签格式、分支构建和更新说明的起算规则见[发布包验证](./testing.md#发布包验证)。

### 主程序标签说明

正式版和预发布版都用附注标签，标签名只写版本号。按上面的起算规则整理本次改动，用简体中文写一行标题，
空一行后列出用户能感受到的变化。有升级步骤、使用限制或尚未验证的关键功能时，补充“注意事项”。
例如，按 `v0.25.0` 的改动可以这样写附注。

```markdown
新增 Epic 国际服支持

- 支持连接 Epic 简体中文客户端，设置和日常记录与 Steam 分开保存。
- 日常和独立地城试炼共用优先牌组，找不到指定牌组时会尝试其他可用牌组。
- PC 端识别进化按钮超时时，会提示检查鼠标悬停设置。

### 注意事项

Epic 已验证启动到标题页和只读连接，尚未实测关卡自动执行。
```

在 PowerShell 中将附注保存到字符串 `$notes`，用 `git tag -a --cleanup=whitespace -m $notes $tag $commit`
为目标提交创建标签。`--cleanup=whitespace` 会保留以 `#` 开头的小标题。
[发布模板](../../../.github/cliff.toml)自动加上版本号、日期和“本次更新”标题，在中文摘要下方列出分组提交和贡献者。
桌面端更新日志读取同一份 Release 正文。发布工作流按提交 SHA 检出并保留完整标签历史。
正式版和预发布版都会核对标签附注与生成的正文。标签缺少中文更新条目，或正文在“详细变更”前未保留这些条目时，工作流会在发布前停止。
本地查看没有中文附注的旧标签时，仍可按原格式生成提交列表。

## 本地发布

> [!WARNING]
> [package.ps1](../../../tools/package.ps1) 在构建前会删除并重建整个 `install/`。请先备份放在其中的自定义策略和其他需要保留的文件。

先完成环境准备，再给同一个 Python 环境安装 [requirements-build.txt](../../../requirements-build.txt) 中的 PyInstaller。以下命令用于本地 Windows x64 构建。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
$version = git describe --tags --always --dirty
.\tools\package.ps1 -Version $version -RuntimeIdentifier win-x64
```

- `-RuntimeIdentifier` 可选 `win-x64` 或 `win-arm64`，只传给 `dotnet publish`。[build_runner.py](../../../tools/build_runner.py) 使用当前 Python 环境打包 Runner 与 Agent。构建完整 ARM64 包时也要使用对应架构的 Python 和依赖。
- 本地默认复制 `cards/index.json`。如需内置卡图，打包前将 `MAASVWB_CARD_PACK` 设为有效 `cards.zip` 的绝对路径。包内索引必须与 `assets/cards/index.json` 逐字节一致。详见[记牌器资源](./tracker.md#生成和更新卡图资源)。
- [资源和归档检查](../../../tools/archive_release.py)会拒绝额外文件。自定义解法与策略建议使用 `[a-z][a-z0-9_]{0,63}` 命名。运行时允许的连字符或数字开头 ID 会导致打包失败。
- 成品包含 `MaaSVWB.exe`、`resource/`、`catalog/`、`battle/`、`cards/`、`runtime/` 和许可文件等。Runner 与 Agent 共用 `runtime/_runner/`，应整包使用。构建后按[发布包验证](./testing.md#发布包验证)生成 ZIP、体积清单并做离线验收。

推送 `v*` 标签后，[发布工作流](../../../.github/workflows/install.yml) 在 Windows x64 和 Windows ARM64 环境分别构建，按 [pack.json](../../../assets/cards/pack.json) 获取固定版本的卡图并验证 SHA-256。

## 更新 MaaFramework

版本号需要同时更新：

- `tools/project_versions.json`；
- `requirements.txt`；
- `maatools.config.mts`；
- `.github/workflows/sync_schema_files.yml`。

完成后运行 `.\.venv\Scripts\python.exe tools/validate_versions.py`，并按
[本地验证范围](./testing.md#本地运行)检查受影响的功能。Schema 同步工作流会从 MaaFramework 获取固定版本的
Schema。仅在内容变化时向 `main` 提交 PR，同一版本有进行中的同步 PR 时会跳过。
在 PR 页面批准工作流运行，确认校验通过并审阅差异后再压缩合并。不要手工修改
`deps/tools/*.schema.json`。
