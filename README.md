<!-- markdownlint-disable -->
<div align="center">

<img alt="MaaSVWB" src="./assets/icon.png" width="160" height="160" />

# MaaSVWB

**《影之诗：超凡世界》自动化与记牌助手**

在 Windows 上连接国服安卓模拟器、国服高清客户端或国际服 Steam、Epic 简体中文版。

<a href="https://github.com/allenx555/MaaSVWB/releases"><img alt="最新发行版" src="https://img.shields.io/github/v/release/allenx555/MaaSVWB" /></a>
<img alt="Windows" src="https://img.shields.io/badge/platform-Windows-blueviolet" />
<img alt="发行文件总下载量" src="https://img.shields.io/github/downloads/allenx555/MaaSVWB/total" />
<a href="./LICENSE"><img alt="AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue" /></a>

**[下载 Windows 版](https://github.com/allenx555/MaaSVWB/releases) · [快速开始](#下载与快速开始) · [用户手册](./docs/release/README.md) · [关卡进度](./docs/zh_cn/solution-status.md) · [问题反馈](#问题反馈)**

[公告与已知问题](https://github.com/allenx555/MaaSVWB/issues/5) · [开发路线图](https://github.com/allenx555/MaaSVWB/issues/4) · [开发看板](https://github.com/users/allenx555/projects/1) · [提问指南](https://github.com/allenx555/MaaSVWB/issues/3) · [社区讨论](https://github.com/allenx555/MaaSVWB/discussions)

**用户交流 QQ 群：1136051853**

</div>
<!-- markdownlint-restore -->

> [!WARNING]
> **MaaSVWB 仍在开发中，部分功能可能不稳定。**
>
> 首次运行自动任务时，请留意游戏画面。如遇异常，请及时停止任务并[反馈问题](#问题反馈)。

**English UI** · Open **设置 → 通用 → 助手语言 / Language**, choose **English**, click **保存设置** and restart MaaSVWB. Keep the game in Simplified Chinese on all clients.

**日本語表示** · 「设置 → 通用 → 助手语言 / Language」で「日本語」を選び、「保存设置」を押して MaaSVWB を再起動してください。ゲームの表示言語はどのクライアントでも簡体字中国語に設定してください。

助手支持简体中文、英语、日语，也可跟随系统。启动时自动发现[助手语言与游戏识别资源](./docs/zh_cn/develop/testing.md#助手语言与离线回放)。切换助手语言后，安卓、高清、Steam 和 Epic 仍需使用简体中文游戏。详见[桌面设置](./docs/release/README.md#桌面设置)。

## 功能一览

<table>
  <thead>
    <tr><th>功能</th><th>可以做什么</th></tr>
  </thead>
  <tbody>
    <tr>
      <td nowrap>🎁 <a href="./docs/release/README.md#日常任务">日常任务</a></td>
      <td>自由编排领取奖励、刷新任务、单人对战和乐园活动。日常地城可指定赛制和牌组名，自动选牌时优先使用无限制「快梦」。安卓支持定时运行和失败补跑。</td>
    </tr>
    <tr>
      <td nowrap>🧩 <a href="./docs/release/README.md#解密与教程">解密与教程</a></td>
      <td>
        <a href="./docs/release/README.md#盘面解密">盘面解密</a>已收录 <strong>78/78</strong> 关，可指定单关、跨分类多选，或按游戏列表顺序自动完成剩余关卡。<br />
        <a href="./docs/release/README.md#对战教程">对战教程</a>已收录 <strong>62/62</strong> 关，可指定单关、跨分类多选，或按顺序重玩全部教程。
      </td>
    </tr>
    <tr>
      <td nowrap>⚔️ <a href="./docs/release/README.md#地城试炼">地城试炼</a></td>
      <td>与日常共用优先牌组，可按目标胜场连续挑战。指定牌组不可用时自动尝试其他牌组。无限制「快梦」优先使用快攻梦魇策略，其余牌组使用通用中速。两种策略在卡名不全时都能按实时费用和攻防图标下随从。</td>
    </tr>
    <tr>
      <td nowrap>🃏 <a href="./docs/release/README.md#记牌器">记牌器</a></td>
      <td>独立监听时仅读取游戏画面，支持起手匹配、悬浮窗、余量纠错和对局记录。地城自动对战时也会记牌。</td>
    </tr>
    <tr>
      <td nowrap>📚 <a href="./docs/release/README.md#牌组广场">牌组广场</a></td>
      <td>按赛制和职业筛选，搜索「超凡」或「AI 竞技场」查看对应来源的牌组。每天采集 AI 竞技场当季前 20 名的牌表，有新牌表通过校验时更新公开库。可离线复制国服长码、生成国际服二维码，也可收藏、载入记牌器或投稿。</td>
    </tr>
  </tbody>
</table>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/readme/daily-dark.png" />
  <img src="./docs/images/readme/daily.png" alt="日常任务页，左侧展开领取奖励的五个子项，右侧选择客户端并查看运行日志" />
</picture>

<details>
<summary>查看解密与教程截图</summary>

在左上角切换「盘面解密」和「对战教程」。下图选中了「解谜」分类下的「善恶的抉择」。

只想跑其中几关时，在「执行方式」中选「多选盘面解密」或「多选对战教程」。勾选后点「已选 N 关」可核对清单。助手按目录顺序执行，解密会跳过已完成且已领奖的关卡，教程会重玩。

盘面解密可设置每关失败后重试 0～3 次，默认不重试。自动完成和多选还可开启「跳过失败关卡」。重试用尽后，助手确认已返回列表才继续下一关，跳过的关卡不计为通关。

解密、教程和地城试炼共用右侧的「运行日志」。点击「导出」可保存「纯文本 TXT」或「日志和截图 ZIP」。ZIP 优先附上异常截图，截图最多 50 张，合计不超过 20 MiB。

![盘面解密的执行方式、关卡分类和单关列表](./docs/images/readme/puzzles.png)

</details>

<details>
<summary>查看记牌器和悬浮窗截图（含卡图）</summary>

载入「无限制快攻梦魇」牌组并勾选「卡图」，即可在主窗口和悬浮窗查看卡图与余量。图中为开局前的 40 张牌。

<p align="center">
  <a href="./docs/images/readme/tracker.png"><img width="67%" src="./docs/images/readme/tracker.png" alt="记牌器按费用排列 15 种卡牌，右侧展开牌组管理，可载入或投稿已保存的牌组" /></a>
  <a href="./docs/images/readme/tracker-overlay.png"><img width="30%" src="./docs/images/readme/tracker-overlay.png" alt="深色悬浮窗显示卡牌的费用、缩略图、名称和预计剩余张数" /></a>
</p>

</details>

<details>
<summary>查看牌组广场截图</summary>

搜索「超凡」或「AI 竞技场」可按来源查找牌组。图中选中了「护符天书教 · 羽翼石像」。国服点「复制国服码」，国际服点「国际服二维码」保存图片，在游戏内选择「扫描二维码（图片）」导入。

![牌组广场左侧展示超凡和 AI 竞技场牌组，右侧显示护符天书教的费用分布、40 张牌表、复制国服码和国际服二维码按钮](./docs/images/readme/deck-hub.png)

</details>

## 支持平台

| 游戏客户端 | 操作方式 | 连接前准备 |
| --- | --- | --- |
| [国服安卓模拟器](./docs/release/README.md#安卓模拟器) | 后台 | 开启 ADB 调试后刷新设备。助手会自动查找 MuMu 自带的 ADB，也可手动指定路径。 |
| [国服高清客户端](./docs/zh_cn/windows-hd.md) | 前台 | 打开游戏或网易官方启动器，也可[通过 MuMu 启动高清版](./docs/zh_cn/windows-hd.md#通过-mumu-启动高清版)。 |
| [国际服 Steam](./docs/zh_cn/windows-hd.md#国际服-steam前台) | 前台 | 登录 Steam，将游戏设为**简体中文**，手动完成首次登录和安全验证。 |
| [国际服 Epic](./docs/zh_cn/windows-hd.md#国际服-epic前台) | 前台 | 登录 Epic 游戏启动器，将游戏设为**简体中文**，手动完成首次登录、账号关联和安全验证。之后可让助手通过 Epic 自动启动到标题页。 |

Steam 和 Epic 分开保存设置和日常记录。如果两个客户端关联了同一份游戏数据，请避免重复安排限次任务。

国服安卓 MuMu 和 Steam 简中版均已逐关通过全部 **62 关对战教程**。盘面解密在 MuMu 上已通过 **78/78** 关，在 Steam 上已抽测通过 **10/78** 关。详见[各平台关卡实测](./docs/zh_cn/solution-status.md#实机验证范围)。Epic 已实测启动到标题页和只读连接，关卡尚未实测。各 Windows 客户端的[整轮日常](./docs/zh_cn/windows-hd.md#实机验证范围)仍待验收。

## 下载与快速开始

**只想找牌组或复制长码？** 完成第 1 步后运行 `MaaSVWB.exe`，直接打开[牌组广场](./docs/release/README.md#牌组广场)，无需启动游戏或连接设备。

1. 从 [Releases](https://github.com/allenx555/MaaSVWB/releases) 下载 ZIP，完整解压到可写的新目录。Windows x64 选 `win-x86_64`，ARM64 选 `win-aarch64`。包内已含运行时。
2. 按上表准备游戏。游戏画面推荐 **1920×1080**，支持 **16:9 横屏（无黑边）**。高清版、Steam 和 Epic 请关闭游戏所在屏幕的 HDR，或单独[关闭游戏的自动 HDR](./docs/zh_cn/windows-hd.md#请勿开启-hdr) 后重启游戏。
3. 运行 `MaaSVWB.exe`，在「日常 → 连接设置」选择客户端，刷新并选中设备或游戏窗口，点击「测试连接」。其他页面可从顶部「设备连接」打开同一面板。Windows 客户端会先检查输入权限。若权限不足，请以管理员身份重启助手后再试。
4. 盘面解密、对战教程和地城试炼都可从游戏主页或对应关卡列表开始。若停在其他关卡列表或「编辑牌组」的牌组列表，助手会先点底栏「主界面」再进入新任务，日常也支持从这些列表启动。初次使用可在助手中打开「解密与教程 → 盘面解密」，将「执行方式」设为「选择盘面解密」，在「关卡选择」中选一关后点击「开始执行」。

如果发现盘面解密或对战教程执行失败，推荐改为以下游戏设置后重试。

- **国服高清版、Steam 和 Epic** 在「设置 → 操作 → 键盘按键设置 → 对战」中，将「显示卡牌信息窗口」设为「鼠标悬停」，将「选择」设为「拖动」。
- **所有客户端** 在「设置 → 对战」中取消勾选「启动前确认」，跳过启动护符时的确认弹窗。

**更新已解压的助手。** 在「设置 → 更新」检查版本。助手优先读取 GitHub Raw 上的版本清单，清单不可用时自动改查 GitHub API。点击「下载更新」，校验通过后点击「安装并重启」。新版桌面程序、Runner 和 Agent 都通过离线自检后，助手才会退出并在原目录更新，同时[保留旧版备份](./docs/release/README.md#更新助手)。重启后会弹出一次更新公告，从新到旧列出本次升级的全部变化，包括中间跳过的版本。只有「打开发布页」的旧版需要先手动下载并解压一次带更新功能的版本。

**同一 Windows 用户只能运行一个 MaaSVWB 桌面助手。** 普通、管理员和独立高清版共用这个限制。重复启动只会唤起已有窗口，不会再次执行日常。

**国服高清版默认请求管理员权限。** 主窗口按上次保存的客户端启动，安卓、Steam 和 Epic 跳过 UAC。首次切到国服高清版时，可点击「保存设置」并重启助手，或[以管理员身份重启到高清版独立配置](./docs/zh_cn/windows-hd.md#打开高清版管理员窗口)。可在「设置 → 连接与启动 → 管理员权限」关闭默认提权。

> [!IMPORTANT]
> Windows 客户端自动操作期间，**在游戏中按 F11 即可请求停止**。若按键被占用，助手会尝试 **Ctrl+Shift+F11**。以助手右上角「停止」按钮显示的按键为准。
>
> 请保持游戏窗口无遮挡，避免同时点击或拖动。游戏失焦时，助手会尝试切回前台。同一 Windows 登录会话一次只能运行一个[前台自动操作任务](./docs/zh_cn/windows-hd.md#前台鼠标)。

> [!WARNING]
> 国服首次默认勾选「乐园周常」中的「发送公会表情」和「乐园观战」。**公会成员能看到发送的表情。** 如不希望发送，请在运行日常或新建计划前取消勾选。Steam 和 Epic 首次不预选日常任务。
>
> 请先手动完成乐园新手引导并创建虚拟形象。助手遇到首次创建页面会结束本次乐园任务，不会替你保存外观。

## 使用文档

| 想了解什么 | 从这里开始 |
| --- | --- |
| 安装、连接与任务操作 | [完整用户手册](./docs/release/README.md)（随发行包提供） · [桌面设置与快捷键](./docs/release/README.md#桌面设置) |
| 高清版、Steam 和 Epic 连接问题 | [Windows 客户端指南](./docs/zh_cn/windows-hd.md) |
| 日常任务怎么安排 | [任务选项与预设](./docs/zh_cn/daily.md) · [定时计划与补跑](./docs/zh_cn/daily.md#定时运行) |
| 关卡是否已有解法 | [解密与教程清单](./docs/zh_cn/solution-status.md) |
| 地城策略怎么改 | [自定义策略与换牌规则](./docs/zh_cn/battle-profile.md) |
| 找牌组、复制长码或投稿 | [使用牌组广场](./docs/release/README.md#牌组广场) · [投稿牌组](./CONTRIBUTING.md#投稿牌组) |
| 用 PowerShell 启停任务或订阅日志 | [本机控制与访问权限](./docs/release/README.md#本机控制)（默认开启，可在「设置 → 通用」关闭） |
| 让 AI 查日志、校验解法或调试单关 | [MCP 调试](#mcp-调试) · [调试提示词](./docs/zh_cn/develop/ai-development.md#mcp-调试提示词) |

## 问题反馈

安装、连接和配置问题可到[使用提问](https://github.com/allenx555/MaaSVWB/discussions/categories/使用提问-q-a)查找答案。想讨论新功能请到[功能建议](https://github.com/allenx555/MaaSVWB/discussions/categories/功能建议-ideas)。已明确的需求和可复现的故障请用[对应表单](https://github.com/allenx555/MaaSVWB/issues/new/choose)。

反馈故障前，先在「设置 → 调试」运行「环境自检」，再[导出可分享诊断报告](./docs/release/README.md#问题反馈)。提交时请注明版本、客户端和复现步骤。安全问题请[私下报告](./SECURITY.md)。

桌面端默认在本机保存识别调试图，并在启动时和运行期间每分钟自动清理。调试文件默认保留 3 天。四个客户端的识别调试图和异常截图合计超过 1 GiB 时，会提前删除最旧的截图。可以在「设置 → 调试」中分别调整保存与清理选项。关闭自动清理会立即暂停本次运行的清理，重新开启或更改保留天数需点击「保存设置」并保存成功。已有配置读取失败时会暂停自动清理。原始日志和截图可能包含账号信息，分享前请脱敏。

## 开发与贡献

- [开发指南](./docs/zh_cn/develop/how_to_develop.md)涵盖环境搭建、代码入口、调试、测试与打包。
- [贡献关卡](./docs/zh_cn/develop/how_to_develop.md#添加解法)介绍如何编写解法、从视频制作草稿和验收单关。
- [维护牌组广场](./docs/zh_cn/develop/deck-hub.md)介绍投稿审核、牌组修订与独立发布。
- [贡献指南](./CONTRIBUTING.md)介绍如何反馈问题、创建分支和提交 PR。
- [AI 辅助开发](./docs/zh_cn/develop/ai-development.md)介绍 MaaFramework Skill 和可直接使用的调试提示词。

### MCP 调试

AI 客户端可以通过 MCP（模型上下文协议）调用本机的开发工具。以下两套服务都可选，发行包不含这些工具，日常使用无需安装。

| 服务 | 可以让 AI 做什么 |
| --- | --- |
| [MaaSVWB MCP](./docs/zh_cn/develop/maasvwb-mcp.md) | 离线查询关卡、校验解法，读取助手状态、日志和日常历史。授权后可按界面选择启停任务，或在指定设备上[按关卡 ID 设置断点、查看盘面和定位失败步骤](./docs/zh_cn/develop/maasvwb-mcp.md#从离线校验到单步调试)。 |
| [MaaMCP](./docs/zh_cn/develop/maasvwb-mcp.md#使用上游-maamcp) | 查 MaaFramework 协议、加载 Pipeline，在授权模拟器上用 OCR 和截图核对识别区域。 |

在 Windows 上准备 Python 3.11 或更高版本。从源码根目录运行以下命令，为当前项目安装两套服务并生成 Codex 配置。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -ConfigureCodex
```

重开项目会话后可直接试用「先调用 MaaSVWB 的 `capabilities`，再离线校验 `puzzle_001`，按顺序列出动作。不要连接设备或访问桌面助手」。
MaaSVWB MCP 默认只读，控制助手和向游戏输入需要[分别授权](./docs/zh_cn/develop/maasvwb-mcp.md#权限与目标)。只安装其中一个服务或使用其他客户端时，见[安装与自检](./docs/zh_cn/develop/maasvwb-mcp.md#安装与自检)。

## 致谢

感谢 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)、[MaaAgentBinary](https://github.com/MaaXYZ/MaaAgentBinary) 和 [Avalonia](https://github.com/AvaloniaUI/Avalonia) 项目，也感谢每一位提交代码、补充关卡、分享牌组、参与测试和反馈问题的贡献者。

## 许可与声明

Copyright © 2026 allenx555

MaaSVWB 的原创部分采用 [GNU Affero 通用公共许可证第 3 版（AGPL-3.0-only）](./LICENSE)。
你可以按许可证条款使用、修改和再分发本软件。本软件不提供任何担保。
如果你修改了本软件，并允许用户通过网络与修改版远程交互，须按第 13 条的要求，
在显著位置向这些用户提供免费获取该修改版对应源码的途径。

MaaXYZ 的 MIT 声明及 MaaFramework、MaaAgentBinary、Avalonia 等组件的许可信息见
[第三方许可声明](./docs/release/THIRD_PARTY_NOTICES.md)。

使用自动化工具前，请确认符合游戏服务条款并自行承担风险。

MaaSVWB 是非官方项目，与《影之诗：超凡世界》的开发商、发行商及运营方无关。
游戏名称、角色形象及美术素材的权利归原权利人所有，本项目的许可证不涵盖这些内容。
