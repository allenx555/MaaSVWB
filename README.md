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

《影之诗：超凡世界》自动化与记牌工具，支持国服安卓模拟器、国服高清客户端和国际服 Steam 简体中文版。桌面端使用 Avalonia，游戏画面识别与操作基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)。

**[下载 Windows 发行包](https://github.com/allenx555/MaaSVWB/releases) · [首次使用](#下载与快速开始) · [完整用户手册](./docs/release/README.md) · [关卡清单](./docs/zh_cn/solution-status.md)**

## 功能与关卡进度

| 功能 | 当前支持范围 |
| --- | --- |
| 盘面解密 | **78/78** 关。指定系列 36 关、无限制 35 关、独立“解谜”页 7 关。可指定单关或[批量执行](./docs/release/README.md#盘面解密)。 |
| 对战教程 | **9/62** 关。“对战的基础”七关、巴巴洛丝皇家护卫、赛菲巫师。批量执行会重玩已完成的教程。 |
| [日常任务](./docs/zh_cn/daily.md) | 按勾选顺序领取奖励、核对和刷新任务、进行单人对战及乐园活动。安卓支持定时计划和失败补跑。 |
| [地城试炼](./docs/zh_cn/battle-profile.md) | 按目标胜场再战。内置通用中速和无限制快攻梦魇，支持自定义策略。 |
| [记牌器](#记牌器) | 独立监听、起手匹配、悬浮窗、余量纠错和对局记录。地城自动战斗时同步记牌。 |

关卡数字按仓库中已有正式解法的条目统计。助手根据列表文字定位关卡，按解法指定的手牌和随从序号执行出牌、攻击、进化、护符启动等动作。灰色条目尚无解法。各关的脚本和验收记录见[关卡解法进度列表](./docs/zh_cn/solution-status.md)。

## 下载与快速开始

1. 在 [Releases](https://github.com/allenx555/MaaSVWB/releases) 选择适合系统的 Windows x64 或 ARM64 压缩包，完整解压到可写的新目录。包内已含运行时，无需安装 Python、Node.js 或 .NET SDK。
2. 按下表准备游戏。运行 `MaaSVWB.exe`，打开“日常 → 连接设置”或其他页面顶部的“设备连接”，选择客户端，刷新并选中目标，点击“测试连接”。
3. 第一次可从游戏的盘面解密列表开始。在助手中选“选择盘面解密”，展开“关卡选择”，指定一关后点击“开始执行”。运行中请勿手动操作游戏。

| 连接选项 | 使用前准备 |
| --- | --- |
| 国服-安卓（后台） | 在 MuMu 等模拟器中开启 ADB。自动发现失败时，在“设置 → 连接与启动”填写 ADB 路径和设备序列号。 |
| 国服-高清客户端（前台） | 打开高清版或网易官方启动器，也可[通过 MuMu 启动高清版](./docs/zh_cn/windows-hd.md#通过-mumu-启动高清版)。启动器或游戏权限更高时，可在设置中打开管理员版助手。 |
| 国际服-Steam（前台） | 登录 Steam，安装游戏并设为**简体中文**。首次登录和安全验证请手动处理。 |

> [!IMPORTANT]
> 保持游戏画面为 **16:9 横屏、无黑边**。识别时画面统一缩放到 1280×720。手动连接、测试连接和只启动到标题页均保留原尺寸。日常自动启动时可[自动调整并恢复分辨率](./docs/zh_cn/daily.md#自动调整分辨率与自动关闭)。

> [!WARNING]
> **Windows 客户端请关闭游戏所在屏幕的 HDR，或单独关闭游戏的自动 HDR 并重启游戏。** 两者同时开启时，截图可能过曝，助手检测到后会停止任务。Steam 版请选择 `ShadowverseWB.exe`。[查看 HDR 设置步骤](./docs/zh_cn/windows-hd.md#请勿开启-hdr)

安卓通过点按查看卡牌。两个 Windows 客户端使用鼠标悬停查看、拖动选择。若可配置，请在游戏“设置 → 操作 → 键盘按键设置 → 对战”中核对这两项。保持游戏窗口可见、无遮挡。同一 Windows 登录会话内一次只能运行一个高清版或 Steam 自动操作任务，包含“启动到标题页”。[测试连接和独立记牌](./docs/zh_cn/windows-hd.md#前台鼠标)不占用前台鼠标。

默认按 **F10** 开始当前页任务，按 **F11** 停止。全局快捷键默认关闭。托盘、通知、启动时检查更新等选项见[桌面设置](./docs/release/README.md#桌面设置)。

## 任务使用提示

### 日常任务

**国服桌面端首次默认勾选“发送公会表情”和“乐园观战”，发送的表情对公会成员可见。** Steam 首次不预选日常任务。切换客户端后请先核对列表，展开任务可修改子项，拖动手柄可调整顺序。手动连接时请先进入游戏主页。

“完成每日任务”和日常中的“地城试炼”默认共享 3 局、10 分钟，已确认的地城胜利计入当天 1 胜目标。单项失败后，只有能核对账号、安全返回主页且没有待核实操作时才会继续。本轮有失败项时不会自动关闭游戏。[查看任务选项、停止条件与定时计划](./docs/zh_cn/daily.md)

### 地城试炼

先在游戏内选好无限制牌组，停在地城关卡列表。独立地城默认使用“通用中速”，无需牌组码。助手会记住上次选择的策略，不会核对牌组名称或自动换牌组。“战斗次数”指目标胜场，连续输 3 局或无法确认结算时停止。中断后请手动回到列表。日常地城另用梦魇策略。[查看换牌规则与自定义策略](./docs/zh_cn/battle-profile.md)

### 记牌器

独立监听需要完整的 40 张牌组长码。开局前点击“开始监听”，己方回合手牌变化后请展开手牌约 1～2 秒。监听只读取画面，启动时会保存连接截图。独立地城使用所选策略的牌组记牌，通用中速默认只跟踪总数。日常地城也只跟踪总数。两者都不读取独立监听页的输入。[查看起手匹配、余量纠错与卡图设置](./docs/release/README.md#记牌器)

### 本机控制与问题反馈

本机控制默认开启，限同一用户、登录会话和权限级别的程序访问。可在“设置 → 通用”关闭。在解压目录用 PowerShell 执行 `.\control.ps1 instances` 查看助手，`.\control.ps1 logs -Tail 30 -Follow` 订阅日志。源码环境使用 `.\tools\control.ps1`。[查看命令与权限](./docs/release/README.md#本机控制)

反馈问题时，建议先在“设置 → 调试”运行环境自检，导出可分享诊断报告。原始日志和截图可能含账号信息，分享前请检查并脱敏。[提交问题](https://github.com/allenx555/MaaSVWB/issues) · [私下报告安全问题](./SECURITY.md)

## 实机验证范围

以下为[关卡验收记录](./docs/zh_cn/solution-status.md)和 [Windows 客户端实测](./docs/zh_cn/windows-hd.md#实机验证范围)覆盖的范围。不同平台的进度分别记录。

| 平台 | 已记录的实机结果 |
| --- | --- |
| 国服安卓（MuMu） | 2026-12-28 在国服 11.11.0、1280×720 下从列表逐关进入，完成 71 关常规盘面和 7 关独立解谜并返回列表。 |
| 国服安卓与 Steam 简中版 | 2026-12-29 两端均从教程列表进入并通关“使用卡牌”“巴巴洛丝皇家护卫”“赛菲巫师”，随后返回列表。其余六关基础教程未逐关独立复验。 |
| 国际服 Steam 简中版 | 已从“解谜”列表进入并完成“善恶的抉择”（`puzzle_047`），随后返回列表。 |
| 国服高清客户端 | 已通过网易登录、选择官网安卓区、进入主页和单人模式，到达地城试炼列表。官网 iOS 区尚待验证。 |

两个 Windows 客户端的整轮日常仍待验收。更多待办见 [TODO](./TODO.md)。

## 开发与贡献

- [开发指南](./docs/zh_cn/develop/how_to_develop.md)涵盖环境安装、代码入口、命令行调试和本地打包。[测试与发布验证](./docs/zh_cn/develop/testing.md)列出按改动范围选择的检查。
- 录入关卡请看[人工解法格式](./docs/zh_cn/solution-format.md)、[视频转解法](./docs/zh_cn/develop/video-to-solution.md)和[单关工作流程](./docs/zh_cn/develop/video-solution-start.md)。
- 维护功能请看[日常架构](./docs/zh_cn/develop/daily-architecture.md)、[每日任务识别与决策](./docs/zh_cn/daily-missions.md)、[对战策略](./docs/zh_cn/battle-profile.md)和[记牌器开发说明](./docs/zh_cn/develop/tracker.md)。
- 提交前请阅读[贡献指南](./CONTRIBUTING.md)和 [PR 规范](./docs/zh_cn/develop/pull_request_guidelines.md)。[AI 辅助开发说明](./docs/zh_cn/develop/ai-development.md)包含 MaaFramework Skill 和可选的 MaaMCP 配置。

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
