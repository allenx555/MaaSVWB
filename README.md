<!-- markdownlint-disable -->

<div align="center">

<img alt="MaaSVWB Logo" src="./assets/icon.png" width="256" height="256" />

# MaaSVWB

<div>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&amp;logoColor=white" />
  <img alt=".NET" src="https://img.shields.io/badge/.NET-10.0-512BD4?logo=dotnet&amp;logoColor=white" />
  <a href="./LICENSE"><img alt="License: MITNC-1.0" src="https://img.shields.io/badge/License-MITNC--1.0-blue" /></a>
</div>
<div>
  <a href="https://github.com/allenx555/MaaSVWB/releases"><img alt="GitHub Releases" src="https://img.shields.io/github/v/release/allenx555/MaaSVWB.svg" /></a>
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows-blueviolet" />
</div>

</div>

<!-- markdownlint-restore -->

《影之诗：超凡世界》自动化与记牌工具，支持安卓模拟器及实验性的 Windows 高清版连接，基于
[MaaFramework](https://github.com/MaaXYZ/MaaFramework) 和 Avalonia 开发。

MaaSVWB 通过 OCR 定位游戏内的教程、盘面解密条目和卡牌名称，再用人工录入的语义
解法或 Battle Profile 完成出牌、指定目标、随从攻击、进化和护符启动等操作。解法
使用“第几张手牌”“第几个随从”等序号表达，避免把逐关坐标暴露给解法作者。

> [!IMPORTANT]
> 当前识别和操作均以横屏 `1280 × 720` 为基准。安卓模拟器请使用此分辨率。
> Windows 高清版请保持 16:9 游戏客户区，程序会将截图短边缩放到 720 像素。

## 当前状态

- 已完成安卓模拟器连接、列表 OCR 导航、教程遮罩跳过和语义动作框架；
- 已录入盘面解密与对战教程的完整目录，尚无脚本的条目会在 GUI 中显示为灰色；
- 已提供盘面解密和对战教程的可执行解法，完整的[已完成／未完成关卡列表](./docs/zh_cn/solution-status.md)单独维护；
- 语义执行器支持出牌与指定目标、随从攻击、模式选择、普通进化、超进化、护符启动、
  回合结束、能量点识别及额外能量点操作；
- [日常任务](./docs/zh_cn/daily.md)支持按顺序执行、单项运行和定时计划。
- [地城试炼](./docs/zh_cn/battle-profile.md)使用内置快攻梦魇策略换牌、出牌、进化和攻击，优先处理敌方守护，按目标胜场自动再战。
- [记牌器](#记牌器)支持牌组预览、地城自动记牌和独立只读监听，显示估计剩余张数。

后续功能计划和待验收项目见 [TODO](./TODO.md)。

## 用户使用

首次使用请先按平台配置[安卓模拟器](#安卓模拟器)或 [Windows 高清版](./docs/zh_cn/windows-hd.md)，再选择要运行的任务。

### 日常任务

在“日常”页勾选任务并调整顺序，或点击“单项”只运行一项。安卓端可在已启动的模拟器上打开游戏，沿用当前登录。
定时计划可开启 Windows 本机通知和失败补跑。等待补跑时可手动接管设备，原计划会取消本次补跑。

乐园每周阶段奖励和宾果奖励暂不自动领取，欧丝对战入口暂时置灰。各项任务的执行范围见[每日任务使用说明](./docs/zh_cn/daily.md)。

### Windows 高清版的三种启动方式

运行 `MaaSVWB.exe --windows` 打开高清版独立配置，开发环境使用 `.\tools\run_gui.ps1 -WindowsHd`。
在“设置 → 高清版启动方式”第一排选择入口，填好后点“保存设置”。默认只连接当前画面。启动和执行日常时优先复用已打开的游戏窗口。

| 启动方式 | 使用前准备 | 没有游戏窗口时的行为 |
| --- | --- | --- |
| 官方启动器 | 先通过官方入口打开网易高清版启动器，停在“开始游戏” | 助手识别并点击“开始游戏”。后台点击无效时，可勾选“启动器使用前台鼠标”并保持按钮无遮挡。 |
| MuMu | 填写 `mumu-cli.exe` 完整路径和已添加高清版入口的实例编号 | 若官方启动器也未打开，先通过指定实例拉起官方启动器。**可能切换该实例的安卓前台，其他会话正在使用时请勿启动。** |
| SEVO | 自行安装 [SEVO](https://github.com/Ezer015/sevo/releases)，在其中完成游戏安装和更新，退出 SEVO 后填写 `sevo.exe` 完整路径 | 助手调用 `sevo.exe --skip` 并等待游戏窗口，无需 MuMu。失败时不会改用官方启动器或模拟器。 |

**只想打开游戏时**，在设置右侧的“只启动到标题页”区域点击启动按钮。选择 MuMu 或 SEVO 后，按钮会标明对应入口。启动到标题页不会点击游戏内按钮或执行日常。切换选项、保存设置和测试连接都不会启动游戏。

SEVO 是可选的第三方程序，MaaSVWB 不附带它。建议单独安装游戏，避免与官方启动器共用目录。SEVO 1.3.1 的启动参数已离线核对，尚未实机验证。
第二排保留“只连接当前画面”“已打开的游戏”和“本机入口”三种日常选项。若官方启动器或游戏权限更高，可选择“以管理员身份打开高清版助手”或运行 `MaaSVWB.exe --windows-admin`。详见[高清版连接与日常启动](./docs/zh_cn/windows-hd.md)。

### 地城试炼

先在游戏中选好无限制快攻梦魇牌组，停在地城关卡列表，再设置“战斗次数”并点击“开始地城试炼”。
程序不会核对牌组名称或自动切换牌组。中断后请手动返回列表再启动。

“战斗次数”表示目标胜场。失败不计数，胜利会清零连续失败次数。连续第 3 次失败或无法确认结算时停止。
出牌前会复核卡名、位置和费用，无法确认出牌结果时停止，避免重复拖动。换牌、出牌和回合判断详见[对战策略](./docs/zh_cn/battle-profile.md)。

### 记牌器

**独立监听**时，在“记牌器”页粘贴一份完整的 40 张牌组码，点击“开始监听”，从开局开始正常游戏。
程序只读取画面，不会点击或拖动。请在己方回合手牌变化后展开手牌，保持约 1–2 秒。
换牌阶段不扣牌。切换牌组后请重新开始监听。连续对局时，如果程序既没识别到上一局结算，也没识别到新一局的换牌页，同样需要重启监听。

**地城自动战斗**会同步记牌，无需另开监听。桌面端“地城试炼”使用内置策略的牌组估算剩余张数，不读取“记牌器”页的牌组码。日常地城未指定牌组时只记录牌库总数。

独立监听连续两次读到相同的完整手牌和牌库数字后，会用游戏显示的剩余总数校验估计值。无法确定卡名的部分显示为“构成未知”。
读不到牌库数字时，暂按手牌变化估计。手牌识别不完整或停止监听时，保留上次结果。
生成、洗回、同名牌替换和漏帧都可能影响估算，即使总数一致，单卡数量也可能有偏差。中途接入无法恢复之前的抽牌历史。

开发环境也可运行 `tools/run_android.py --task tracker --execute --deck-code "牌组码"`，使用 `--adb` / `--serial` 指定设备，Ctrl+C 停止。

### 安卓模拟器

1. 从 [Releases](https://github.com/allenx555/MaaSVWB/releases) 下载与系统和架构匹配的 ZIP；
2. 完整解压，不要只复制 `MaaSVWB.exe`；
3. 启动安卓模拟器、开启 ADB，并将游戏切换到横屏 `1280 × 720`；
4. 运行 `MaaSVWB.exe`，在“设置”中刷新设备并测试连接；
5. 进入游戏的盘面解密、对战教程或地城试炼页面，再在对应页签选择任务并开始执行。

发布包已经包含 MaaFramework、Python Runner 和 .NET 运行时，普通用户不需要安装
Python、Node.js 或 .NET SDK。发布包内的 `README.md` 是独立维护的[用户手册](./docs/release/README.md)。

## 开发环境

Windows PowerShell 下执行：

```powershell
git clone git@github.com:allenx555/MaaSVWB.git
cd MaaSVWB
powershell -ExecutionPolicy Bypass -File .\tools\setup_dev.ps1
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

选好牌组后从地城关卡列表启动自动对战，目标完成 3 场胜利。中断后请先手动返回列表，程序不会接管来源不明的战斗。

```powershell
.\.venv\Scripts\python tools\run_android.py `
    --task dungeon `
    --profile aggro_nightmare `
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
连续失败保护单独位于 `agent/runtime/dungeon_session.py`。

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

对战教程包含多回合等待和大量固定教学对话，推荐使用录制回放；可先用 `wait_for` 和
`wait_until_gone` 将回放起点同步到稳定提示消失后的画面。录制依赖固定分辨率和一致的
起始状态，当前项目以横屏 `1280 × 720` 为基准。

添加流程：

1. 在 `assets/catalog/*_catalog.json` 中匹配关卡，复用已有目录 ID；尚无目录项时再新增；
2. 参考相近的正式解法，在 `assets/resource/solutions/` 新建与 ID 同名的 JSON；
3. 手工编写或根据视频生成语义动作；使用录制回放时，添加 `.mmor` 并引用 `replay_mumu_script`；
4. 校验 JSON，在获授权的横屏 `1280 × 720` 模拟器中验证；盘面解密需确认从列表启动、通关并返回列表；
5. 运行 `python tools/generate_interface.py` 更新通用 Project Interface，并执行 `tools/test.ps1`。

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

完整项目检查：

```powershell
.\tools\test.ps1
npm ci
npm run typecheck
npx @nekosu/maa-tools check
.\.dotnet\dotnet.exe build gui\MaaSVWB.Desktop\MaaSVWB.Desktop.csproj
```

完整本地打包 Windows x64 版本（GUI、Agent、Runner 和资源）：

```powershell
$version = git describe --tags --always --dirty
.\tools\package.ps1 -Version $version -RuntimeIdentifier win-x64
```

成品位于 `install/`：桌面前端以单文件 `MaaSVWB.exe` 发布，
资源、目录和内置运行器分别位于 `resource/`、`catalog/`与 `runtime/`。
推送 `v*` 标签后，GitHub Actions 会为 Windows x64/ARM64 架构生成 ZIP。

贡献流程见[开发指南](./docs/zh_cn/develop/how_to_develop.md)和
[PR 规范](./docs/zh_cn/develop/pull_request_guidelines.md)。
[AI 辅助开发说明](./docs/zh_cn/develop/ai-development.md)包含 Codex 任务示例、
MaaFramework Skill 和可选的 MaaMCP 配置。

## 许可

MaaSVWB 的原创部分采用 [MIT + NO CLAUDE（MITNC-1.0）](./LICENSE) 源码可用许可证。
该协议不向 Anthropic、其关联方及第 2 条列明的其他主体授权。独立开发者为自身目的
仍可选择 Claude Code 等工具，但 Anthropic 不因此获得保留代码、训练模型或评测的权利。

此前按 MIT 发布的内容保留原有授权。MaaXYZ 的 MIT 声明及 MaaFramework、MaaAgentBinary、
Avalonia 等组件的许可信息见[第三方许可声明](./docs/release/THIRD_PARTY_NOTICES.md)。

使用自动化工具前，请确认符合游戏服务条款并自行承担风险。

MaaSVWB 是非官方项目，与《影之诗：超凡世界》的开发商、发行商及运营方无关。
游戏名称、角色形象及美术素材的权利归原权利人所有，本项目的许可证不涵盖这些内容。
