<!-- markdownlint-disable -->

<div align="center">

<img alt="MaaSVWB Logo" src="./assets/icon.png" width="256" height="256" />

# MaaSVWB

<div>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&amp;logoColor=white" />
  <img alt=".NET" src="https://img.shields.io/badge/.NET-10.0-512BD4?logo=dotnet&amp;logoColor=white" />
  <a href="./LICENSE"><img alt="License: AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue" /></a>
</div>
<div>
  <a href="https://github.com/allenx555/MaaSVWB/releases"><img alt="GitHub Releases" src="https://img.shields.io/github/v/release/allenx555/MaaSVWB.svg" /></a>
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows-blueviolet" />
</div>

</div>

<!-- markdownlint-restore -->

《影之诗：超凡世界》自动化与记牌工具，支持国服安卓、国服高清客户端和国际服 Steam（仅简体中文），基于
[MaaFramework](https://github.com/MaaXYZ/MaaFramework) 和 Avalonia 开发。

MaaSVWB 通过 OCR 定位游戏内的教程、盘面解密条目和卡牌名称，再用人工录入的语义
解法或 Battle Profile 完成出牌、指定目标、随从攻击、进化和护符启动等操作。解法
使用“第几张手牌”“第几个随从”等序号表达，避免把逐关坐标暴露给解法作者。

> [!IMPORTANT]
> 请保持游戏画面为 **16:9 横屏**，避免黑边。Maa 将截图缩放到 1280×720 进行识别，游戏可以使用更高的分辨率。手动连接、测试连接和只启动到标题页都保留当前尺寸。

> [!WARNING]
> **国服高清客户端和国际服 Steam 请勿开启 HDR 或自动 HDR。** 截图过曝会导致文字和按钮识别失败。若要保留桌面 HDR，请在 Windows「设置 → 系统 → 屏幕 → 显卡」中选中游戏程序，单独关闭自动 HDR，然后重启游戏。Steam 版请选择 `ShadowverseWB.exe`。助手检测到游戏所在屏幕已开启 HDR 且游戏启用自动 HDR 时，会在日志中提示并停止任务，不会改动系统设置。

在“日常 → 自动启动”中开启[自动调整分辨率](./docs/zh_cn/daily.md#自动调整分辨率与自动关闭)后，只有表中三档以外的尺寸才会调整到所选目标。关闭此项会保留当前尺寸。

| 平台 | 自动调整时保持不变的尺寸 | 新建列表默认开关 | 默认调整目标 |
| --- | --- | --- | --- |
| 国服高清客户端、国际服 Steam | 1280×720、1920×1080、**2560×1440** | 开启 | 1920×1080 |
| 安卓模拟器 | 1280×720、1600×900、1920×1080 | 关闭 | 1280×720 |

Windows 客户端只调整普通窗口的游戏客户区，安卓端只调整游戏所在的显示屏。“自动关闭游戏”下的“恢复分辨率”默认勾选，日常结束、失败或手动停止后会尝试恢复本轮改过的尺寸，无需开启自动关闭。

## 当前状态

- 国际服 Steam 简体中文版已实测从“解谜”列表进入并完成“善恶的抉择”（`puzzle_047`），结束后返回列表。其他关卡和整轮日常尚未逐项实机验证，详见 [Steam 连接与解谜](./docs/zh_cn/windows-hd.md#国际服-steam前台)。
- 已完成安卓模拟器连接、列表 OCR 导航、教程遮罩跳过和语义动作框架；
- 已录入盘面解密与对战教程的完整目录，尚无脚本的条目会在 GUI 中显示为灰色；
- 已提供盘面解密和对战教程的可执行解法，完整的[已完成／未完成关卡列表](./docs/zh_cn/solution-status.md)单独维护；
- 语义执行器支持出牌与指定目标、随从攻击、模式选择、普通进化、超进化、护符启动、
  回合结束、能量点识别及额外能量点操作；
- [日常任务](./docs/zh_cn/daily.md)支持分组选择、拖动排序和安卓定时计划。
- [地城试炼](./docs/zh_cn/battle-profile.md)默认使用通用中速策略，无需牌组码。可切换到快攻梦魇，按目标胜场自动再战。
- [记牌器](#记牌器)支持多牌组、起手匹配、悬浮窗、余量纠错与回合记录。独立监听只读取画面。

后续功能计划和待验收项目见 [TODO](./TODO.md)。

## 用户使用

首次使用请先配置[安卓模拟器](#安卓模拟器)或 [Windows 客户端](./docs/zh_cn/windows-hd.md)，再选择要运行的任务。

### 桌面设置

进入“设置”首先显示“连接与启动”，可切换国服安卓、国服高清客户端和国际服 Steam。其他分类包括通用、外观、快捷键、通知、更新、调试和关于。默认使用 F10 开始当前页任务、F11 停止，全局快捷键默认关闭。启动时会查询 GitHub 正式版更新，可在“更新”中关闭。详见[桌面设置](./docs/release/README.md#桌面设置)。

### 控制已打开的桌面助手

在项目根目录执行 `./tools/control.ps1 instances` 查找窗口，执行 `./tools/control.ps1 logs -Tail 30 -Follow` 订阅实时日志。发行包中的脚本与 `MaaSVWB.exe` 同级。支持查看状态、日常历史、设备和启停任务，见[本机控制说明](./docs/release/README.md#本机控制)。

### 日常任务

在“日常”页右上方的“连接设置”中选择平台和设备。其他页面可点顶部的“设备连接”打开同一面板。
左侧用复选框选择任务，点任务名或箭头展开选项。“领取奖励”中的“通行证奖励”首次默认勾选，只领取明确属于免费档的奖励。拖动行首手柄调整顺序，或右键点击手柄选择上移、下移。核对勾选后点“开始日常”。

**国服桌面端首次默认勾选“发送公会表情”和“乐园观战”，表情对公会成员可见。** “乐园周常”会自动识别所选任务，展开即可取消相应子项。升级保留已有列表和计划中仍可用的选择。国际服 Steam 首次不预选日常任务，列表和记录与国服分开保存。

日常中的“地城试炼”要求当天赢 1 局。“完成每日任务”时取得的地城胜利也计入。两项共享整轮局数和时限，默认最多 3 局、10 分钟。

单项日常失败后，助手会保留失败记录。能核对账号、安全返回主页且没有待核实的操作时，会继续下一项。本轮有失败项时不会自动关闭游戏。[查看继续与停止条件](./docs/zh_cn/daily.md#结果与停止)。

展开“自动启动”选择客户端。两个国服客户端都能按需启动 MuMu，已运行的实例会直接复用。安卓端按已保存的 [ADB 地址匹配实例](./docs/zh_cn/daily.md#自动启动安卓模拟器)。高清版优先复用已有游戏或官方启动器，两者都未打开时可[通过 MuMu 启动高清版](./docs/zh_cn/windows-hd.md#通过-mumu-启动高清版)，自动点击“开始游戏”。国际服通过 Steam 启动。

安卓端左下角的“定时计划”支持按星期设置多个执行时刻。需要自动启动模拟器时，请在计划中单独勾选。还可开启 Windows 本机通知和失败补跑。等待补跑时可手动接管设备，原计划会取消本次补跑。

乐园每周阶段奖励和宾果奖励暂不自动领取，欧丝对战入口暂时置灰。各项任务的执行范围见[每日任务使用说明](./docs/zh_cn/daily.md)。

### 客户端与启动方式

| 连接选项 | 使用前准备 |
| --- | --- |
| 国服-安卓（后台） | 在 MuMu 等安卓模拟器中开启 ADB，选择对应的设备。 |
| 国服-高清客户端（前台） | 在 MuMu 内添加高清版并启用自动启动，或提前打开高清版游戏或网易官方启动器。 |
| 国际服-Steam（前台） | 登录 Steam，安装国际服并将游戏语言设为**简体中文**。首次登录和安全验证请手动处理；完整识别到「推荐进行账号关联」提示时助手只选择「稍后设置」。 |

国服安卓使用触屏点按查看卡牌。两个 Windows 客户端都按鼠标悬停查看卡牌、拖动选择。若游戏提供按键设置，请在“设置 → 操作 → 键盘按键设置 → 对战”中将“显示卡牌信息窗口”设为“鼠标悬停”，“选择”设为“拖动”。助手不会修改游戏内按键、对战或画质设置。

两个 Windows 客户端的游戏内点击和拖动都会占用前台鼠标，请保持游戏窗口无遮挡。国服高清版失焦或最小化时，助手会尝试将游戏切回前台。Steam 版失焦后会停止鼠标操作。测试连接和独立记牌监听只读取画面。选择“启动到标题页”只会启动所选客户端，不会点击游戏内按钮或执行日常。

国服高清客户端可运行 `MaaSVWB.exe --windows` 使用独立配置，开发环境使用 `.\tools\run_gui.ps1 -WindowsHd`。若网易启动器或游戏权限更高，可在设置中选择“以管理员身份打开高清版助手”。“启动器使用前台鼠标”和网易登录平台选择仅适用于国服高清客户端。详见 [Windows 客户端连接与启动](./docs/zh_cn/windows-hd.md)。

### 地城试炼

先在游戏中选好无限制牌组，停在地城关卡列表，再选择策略、设置“战斗次数”并点击“开始地城试炼”。
默认“通用中速”保留起手，优先斩杀，否则按实时费用先下随从。使用推荐快梦牌组时可选择“无限制快攻梦魇”。
桌面端启动时读取 `battle/profiles/` 中的策略，支持[添加自定义 JSON](./docs/zh_cn/battle-profile.md#文件位置)。
程序不会核对牌组名称或自动切换牌组。中断后请手动返回列表再启动。

“战斗次数”表示目标胜场。失败不计数，胜利会清零连续失败次数。连续第 3 次失败或无法确认结算时停止。
出牌前会复核手牌位置和费用，无法确认出牌结果时停止，避免重复拖动。换牌、出牌和回合判断详见[对战策略](./docs/zh_cn/battle-profile.md)。

### 记牌器

1. 粘贴一份完整的 40 张牌组码，确认预览中的名称和费用。填写名称后可保存多副牌组，同名保存会更新原记录。
2. 在开局前点击“开始监听”。独立监听只截图，不会操作游戏。换牌阶段不扣牌。己方回合手牌变化后，请展开手牌约 1–2 秒。
3. 换牌画面连续读全 4 张牌时，按每张牌的数量筛选已存牌组。未捕获换牌时用首次完整手牌作参考。点击“本局切换”可按候选牌组重新计算。首次按单张记牌、完整手牌变化或手动登记后会锁定本局牌组。
4. 打开悬浮窗后，可在主窗调整透明度、按费用、名称或余量排序。打开鼠标穿透后，在主窗取消勾选即可恢复拖动。
5. 勾选“卡图”即可使用随程序附带或另行安装的卡图。在“设置 → 更新 → 记牌器资源”查看版本、导入 `cards.zip`，或在资源发布后检查更新。启动时检查和自动下载默认关闭，监听中的更新会在监听结束后生效。

手选目录中的 PNG 或 WebP 优先，支持 `图片ID_图片ID.png`、`图片ID.png` 及相应的 WebP 文件名。缺图时会尝试资源包，仍无匹配时保留名称和费用。

**如何看余量**　独立监听连续两次认出同一张新牌后，即使其他手牌被遮挡，也能先按卡名扣牌。同名牌只扣新增的份数。短暂漏读不会判作离手，整手恢复识别时也不会重复扣牌。

连续两次读到相同的完整手牌及牌库数后，程序会核对总数并记录离手。读不到牌库数时按手牌变化估计。比如牌库从 35 减到 34，少的一张无法辨认时，可能受影响的三张同名牌显示 2–3。各行范围共用这一次变化，请以总数为准。上限为零的行置灰。

**纠错与登记**　在独立监听的当前对局中，用 − 确认少了哪张，用 + 确认多了哪张。没有对应待确认项时会直接调整总数。“手动登记”支持按卡名搜索，记录已使用、爆牌、生成、洗回和对手公开出牌。撤销会回退最近一次手动操作，并保留后续识别结果。地城自动记牌和历史对局只读。

**回合与记录**　程序根据连续识别的攻守交替估计回合，漏记可点“下一回合”。对手回合读到的公开卡名只作候选，核实后点击确认才写入时间线。手牌消失只记为估计离手，不自动当作出牌。程序不会推断对手隐藏手牌。结算、切换对局或停止后，本地保留最近 30 局有事件的记录。选择“当前对局”可恢复登记。

同名替换、生成、回手、洗回及漏帧仍可能影响估算。中途接入无法恢复此前历史。切换游戏内牌组或连局时如果漏掉了结算和换牌画面，请停止后重新开始监听。

地城自动战斗会同步记牌，无需另开监听。桌面端“地城试炼”使用内置策略的牌组，不读取独立记牌页的输入。未指定牌组的日常地城只校验总数。

开发环境也可运行 `tools/run_android.py --task tracker --execute --deck-code "牌组码"`，使用 `--adb` / `--serial` 指定设备，Ctrl+C 停止。

卡牌快照更新与验证见[记牌器开发说明](./docs/zh_cn/develop/tracker.md)。

### 安卓模拟器

1. 从 [Releases](https://github.com/allenx555/MaaSVWB/releases) 下载与系统和架构匹配的 ZIP；
2. 完整解压，不要只复制 `MaaSVWB.exe`；
3. 首次设置时启动安卓模拟器、开启 ADB，确认游戏画面为 16:9 横屏。使用 MuMu 录制回放时请保持与录制时相同的分辨率。
4. 运行 `MaaSVWB.exe`，在“日常”页右上方的“连接设置”中刷新设备、选择目标并测试连接。
5. 进入游戏的盘面解密、对战教程或地城试炼页面，再在对应页签选择任务并开始执行。盘面解密和对战教程可指定关卡，也可批量执行。对战教程可展开“批量执行范围”核对清单。

发布包已经包含 MaaFramework、Python Runner 和 .NET 运行时，普通用户不需要安装
Python、Node.js 或 .NET SDK。发布包内的 `README.md` 是独立维护的[用户手册](./docs/release/README.md)。

## 开发环境

Windows PowerShell 下执行：

```powershell
git clone git@github.com:allenx555/MaaSVWB.git
cd MaaSVWB
powershell -ExecutionPolicy Bypass -File .\tools\setup_dev.ps1 -SkipTests
powershell -ExecutionPolicy Bypass -File .\tools\setup_gui.ps1
```

- Python 基准版本：3.12；
- MaaFramework 版本：见 `tools/project_versions.json`；
- .NET SDK：10.0，由 `setup_gui.ps1` 安装到项目内的 `.dotnet/`；
- Node.js：仅用于 Maa 配置检查，要求 20.19 或更高版本。

启动开发版 GUI：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\run_gui.ps1
```

### 调试已打开的 GUI

保持 GUI 运行，在项目根目录另开一个 PowerShell。通过[本机控制脚本](./tools/control.ps1)可以直接查看窗口状态和实时日志，无需操作屏幕或另起一个 Runner。

```powershell
.\tools\control.ps1 instances
.\tools\control.ps1 status
.\tools\control.ps1 logs -Tail 30 -Follow
```

如果同时打开了多个窗口，给后续命令加上 `-InstanceId <进程号>`。按 Ctrl+C 结束日志订阅，任务会继续运行。
核对 `status` 中的设备和 `selection` 后，可用 `.\tools\control.ps1 start daily` 按界面勾选启动日常，用 `.\tools\control.ps1 stop` 请求停止当前任务。
详见[本机控制接口与测试](./docs/zh_cn/develop/how_to_develop.md#本机控制接口)和[完整命令表](./docs/release/README.md#本机控制)。

### 直接运行 Android Runner

只连接模拟器并截图，不执行点击：

```powershell
.\.venv\Scripts\python tools\run_android.py
```

在盘面解密列表中执行已录入解法：

```powershell
.\.venv\Scripts\python tools\run_android.py `
    --task puzzle `
    --solution puzzle_001 `
    --execute
```

选好牌组后从地城关卡列表启动自动对战，目标完成 3 场胜利。省略 `--profile` 使用通用中速，快梦可加 `--profile aggro_nightmare`。中断后请先手动返回列表。

```powershell
.\.venv\Scripts\python tools\run_android.py `
    --task dungeon `
    --battle-count 3 `
    --execute
```

如果自动发现设备失败，可增加 `--adb "模拟器 adb.exe 的完整路径"`。发现多台设备时必须用 `--serial` 指定目标。设备离线时请重新连接，或手动选择其他设备。
连接与识别日志默认写入 `debug/`。

## 项目结构

```text
agent/                         Python Custom Action 与语义解法执行器
assets/
  battle/                      卡牌注册表与内置对战策略
  catalog/                     GUI 展示的关卡目录、分组和前置关系
  resource/
    layouts/                   1280×720 统一语义布局
    pipeline/                  MaaFramework Pipeline 与 OCR 节点
    recordings/                MuMu 操作录制文件
    solutions/                 人工录入的关卡解法
  schemas/                     目录、布局和解法的项目内 Schema
gui/MaaSVWB.Desktop/           Avalonia 官方桌面前端
tests/                         解法模型、执行器和运行时测试
tools/                         环境、检查、调试和发布脚本
```

基础对战状态机位于 `agent/runtime/battle_runner.py`，负责换牌确认、能量与新回合判断、
出牌、攻击、结束回合和胜负识别。`agent/runtime/dungeon_runner.py` 只处理地城入口、
当前牌组确认和结算后的连战，并通过组合 `BattleRunner` 复用上述能力；地城连战计数与
连续失败保护单独位于 `agent/runtime/dungeon_session.py`。对战引擎在 `agent/battle_engine/`：
`turn_board.py` 记录随从身份和攻击状态，`simulation.py` 负责单步推演，`policy.py` 选择动作，
`strategies.py` 定义各套打法的不同偏好。

`assets/interface.base.json` 是通用 MaaFramework Project Interface 的基础配置；
`assets/interface.json` 由目录与已有解法自动生成。正式桌面前端以
`gui/MaaSVWB.Desktop` 为准，同时保留 Project Interface 供通用 Maa 客户端兼容使用。

## 添加解法

盘面解密优先使用语义动作，也支持 MuMu 录制回放：

- 语义动作：使用 `play_card`、`attack`、`select_choice`、`evolve`、
  `activate_amulet` 和 `end_turn` 等动作描述解法。它便于阅读和调整，也能在每步操作前
  重新识别实时手牌与随从位置。
- 录制回放：把 MuMu 录制的 `.mmor` 文件放入
  `assets/resource/recordings/`，建议文件名与解法 ID 一致，再通过
  `replay_mumu_script` 执行。运行时只读取每个手势的起点、终点和时序，并由
  MaaFramework 生成点击或直线拖动，不会原样重放录制中的抖动轨迹。

已有 B 站等来源的完整通关视频时，可以先用 `tools/setup_video_tools.ps1` 准备独立环境，
再用 `tools/puzzle_video.py` 下载指定分 P、抽帧去重、生成带时间戳的概览及校验候选 JSON。
根据关键帧整理每步前后的手牌、场上占位和目标，再生成语义解法；需要核对当前游戏版本、
手动与自动进化，以及随从离场后的序号。视频不能直接作为 `.mmor` 录制回放。
具体步骤见[视频转解法流程与工具](./docs/zh_cn/develop/video-to-solution.md)；
使用 AI 时，从[单关提示词](./docs/zh_cn/develop/video-solution-start.md)选择只做候选稿、
授权实机验收并接入或恢复已有工作。每关用本地 `evidence.md` 保存进度。

对战教程按[教学指引](./docs/zh_cn/solution-format.md#对战教程)同步，复用出牌、进化、
攻击等语义动作。查看卡牌时，安卓点击，鼠标模式悬停。新账号先按顺序完成
“对战的基础”七关，再进入牌组教程。旧的 MuMu 录制仍可加载。

添加流程：

1. 在 `assets/catalog/*_catalog.json` 中匹配关卡，复用已有目录 ID；尚无目录项时再新增；
2. 参考相近的正式解法，在 `assets/resource/solutions/` 新建与 ID 同名的 JSON；
3. 手工编写或根据视频生成语义动作；使用录制回放时，添加 `.mmor` 并引用 `replay_mumu_script`；
4. 校验 JSON，在获授权的横屏 `1280 × 720` 模拟器中验证；盘面解密需确认从列表启动、通关并返回列表；
5. 运行 `python tools/generate_interface.py` 更新通用 Project Interface，按[本地验证范围](./docs/zh_cn/develop/testing.md#本地运行)检查解法和接口。

原视频、完整下载元数据和调试截图保存在被 Git 忽略的 `artifacts/` 等本地目录，
只将正式解法及必要说明纳入版本管理。候选 JSON 通过静态检查后，仍需实机验收。

完整字段、导航配置和动作说明见[人工解法格式](./docs/zh_cn/solution-format.md)。

地城试炼的卡牌优先级和决策偏好使用独立 Battle Profile，格式见
[用户对战策略 JSON](./docs/zh_cn/battle-profile.md)。该配置不接受坐标、Pipeline 节点或
任意可执行内容。运行时使用 OCR 读取展开手牌的名称，并将其映射到项目维护的卡牌
注册表；不需要为牌组中的每张卡牌制作图像模板。开发者还可以使用
`tools/import_battle_deck.py` 从外部 `SVWBData` 生成卡组限定注册表和策略草稿；完整
解包数据不会进入仓库或发布包。

## 检查与发布

Bug 修复和小改动只跑最小回归用例和必要检查，大版本更新才在本地跑全套测试。
具体命令见[本地验证范围](./docs/zh_cn/develop/testing.md#本地运行)。

完整本地打包 Windows x64 版本（GUI、Agent、Runner 和资源）：

```powershell
$version = git describe --tags --always --dirty
.\tools\package.ps1 -Version $version -RuntimeIdentifier win-x64
```

成品位于 `install/`。桌面前端以单文件 `MaaSVWB.exe` 发布，
资源、目录和内置运行器分别位于 `resource/`、`catalog/` 与 `runtime/`。
Runner 和 Agent 共用 `runtime/_runner/`，升级时请将整包解压到新目录。
本地归档、体积清单和离线验收见[发布包验证](./docs/zh_cn/develop/testing.md#发布包验证)。
推送 `v*` 标签后，GitHub Actions 会为 Windows x64/ARM64 架构生成 ZIP。

反馈问题或参与开发请先阅读[贡献指南](./CONTRIBUTING.md)。安全问题请[私下报告](./SECURITY.md)。
开发流程见[开发指南](./docs/zh_cn/develop/how_to_develop.md)和
[PR 规范](./docs/zh_cn/develop/pull_request_guidelines.md)。
[AI 辅助开发说明](./docs/zh_cn/develop/ai-development.md)包含 Codex 任务示例、
MaaFramework Skill 和可选的 MaaMCP 配置。

## 许可

Copyright © 2026 allenx555

MaaSVWB 的原创部分采用 [GNU Affero 通用公共许可证第 3 版（AGPL-3.0-only）](./LICENSE)。
你可以按许可证条款使用、修改和再分发本软件。本软件不提供任何担保。
如果你修改了本软件，并允许用户通过网络与修改版远程交互，须按第 13 条的要求，
在显著位置向这些用户提供免费获取该修改版对应源码的途径。

此前按 MIT 或 MITNC-1.0 发布的版本保留各自的原有授权。
MaaXYZ 的 MIT 声明及 MaaFramework、MaaAgentBinary、Avalonia 等组件的许可信息见
[第三方许可声明](./docs/release/THIRD_PARTY_NOTICES.md)。

使用自动化工具前，请确认符合游戏服务条款并自行承担风险。

MaaSVWB 是非官方项目，与《影之诗：超凡世界》的开发商、发行商及运营方无关。
游戏名称、角色形象及美术素材的权利归原权利人所有，本项目的许可证不涵盖这些内容。
