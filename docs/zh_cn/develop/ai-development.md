# 使用 AI 辅助开发 MaaSVWB

先从仓库根目录打开项目。Codex 读取 [AGENTS.md](../../../AGENTS.md)，Claude Code
通过 [CLAUDE.md](../../../CLAUDE.md) 引用同一份规则。日常任务只需交代目标、
复现材料、允许改动的范围和验收条件。MaaSVWB 的 Python Agent 负责执行游戏动作，
运行项目无需大模型、API 密钥或 MCP 服务。已接入开发工具时可直接使用 [MCP 调试提示词](#mcp-调试提示词)。

## 用 GPT-6.3 Astra 开始任务

客户端提供 GPT-6.3 Astra 时，可在 Codex 的模型选择器或 CLI 的 `/model` 中选择。
仓库不锁定模型。下面这些任务也可以交给其他模型，验收标准相同。

| 任务 | 起点 | 怎样判断完成 |
| --- | --- | --- |
| 根据视频新增盘面解法 | [单关提示词](./video-solution-start.md) | 按委托范围交付候选稿或实机结果，单列通关和返回列表的证据 |
| 定位地城出牌错误 | [对战策略](../battle-profile.md)、`agent/battle_engine/` | 用出错前的手牌和盘面复现，断言选牌、目标和操作顺序 |
| 排查停止后仍有操作 | [跨模块验证](./testing.md)、`tests/test_stop_integration.py` | 区分已提交的动作、停止后新排入的动作和进程退出 |
| 修改识别或动作 | 下方 MaaFramework Skill、当前 Schema 和相关 Pipeline | 静态检查通过，另列授权设备上实际观察到的行为 |

例如，修复停止问题时可以直接描述可观察的结果。

```text
复现并修复停止后仍排入下一次点击的问题。复现日志在 <路径>。
保留已提交动作的处理方式，不改 GUI。增加能在修复前复现问题的回归测试。
仅做无设备验证，说明测试覆盖了哪一段调用链及尚未验证的行为。
```

跨模块或多关任务先列出可独立验证的阶段。每完成一段，保存结果路径和下一步。
失败时从首个与预期不符的事件查起，保留复现命令和必要日志。若新证据推翻了
原判断，重新检查受影响的步骤。长任务可按需使用客户端提供的持续模式
（Persistent mode），它可能显著增加用量，也不会扩大设备授权范围。

参考 [OpenAI 的 GPT-6.3 Astra 说明](https://learn.chatgpt.com/docs/whats-new/gpt-63-astra)
和 [Codex 工作建议](https://learn.chatgpt.com/guides/best-practices)。

## 从已打开的桌面助手排查问题

已配置 MaaSVWB MCP 时，可通过 [`list_instances`、`get_status` 和 `get_logs`](./maasvwb-mcp.md#查询助手和任务) 读取同一个窗口。未安装 MCP 时也可以直接用 PowerShell。

先执行 `./tools/control.ps1 instances`，按进程号核对平台和设备。用 `./tools/control.ps1 logs -InstanceId 1234 -Tail 50 -Follow` 订阅窗口的运行日志，将 1234 替换为目标进程号。查看状态、设备列表和日常历史可以直接用 `status`、`devices` 和 `history`。操作范围和命令见[本机控制](../../release/README.md#本机控制)。

复现已获授权的任务时，先核对 `status` 中的 `selection`。通过同一个窗口执行 `start daily` 或 `stop`，可以沿用界面的设备、勾选、忙闲检查和历史记录。订阅断开不会停止任务。核对终态时结合 `busy`、日志和任务结果。

命名管道协议、日志增量与重置处理、独立回归命令见[本机控制接口](./how_to_develop.md#本机控制接口)。

## MaaFramework Skill

[maaframework-skills](https://github.com/Kutius/maaframework-skills) 将 MaaFramework v5
文档整理成适合 AI 按需读取的 Pipeline、识别算法、动作、Controller、Agent 和排错参考。
这里的 v5 指 MaaFramework 版本。项目在 `tools/ai-tools.lock.json` 中固定上游 commit。
修改接口、Pipeline、识别与动作配置、Controller/Tasker、回调或自定义动作时，
按根目录指引先完整读取 `.agents/skills/maaframework/SKILL.md`，再按需查引用。

在 PowerShell 中运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1
```

脚本会把 Skill 下载到 `.agents/skills/maaframework/`。下载内容不提交到仓库，
来源和版本锁定文件会提交。

需要切换到锁定文件中的新 commit 时，先修改 `tools/ai-tools.lock.json`，再运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -Force
```

更新后运行 `.\.venv\Scripts\python.exe tools/validate_ai_tools.py` 和
`npx @nekosu/maa-tools check`。Skill 是辅助资料，
项目当前使用的 MaaFramework schema 和实际检查结果优先级更高。

## 两个可选 MCP 服务

| 服务 | 适合的任务 | 默认权限 |
| --- | --- | --- |
| [MaaSVWB MCP](./maasvwb-mcp.md) | 查目录、校验解法、读助手状态和日志、定位失败步骤、调试语义动作 | 离线工具和本机助手查询。观测游戏需绑定设备，控制助手或执行解法要[分别授权](./maasvwb-mcp.md#权限与目标) |
| [MaaMCP](./maasvwb-mcp.md#使用上游-maamcp) | 查协议、载入 Pipeline、在授权模拟器上用 OCR 和局部截图核实识别区域 | 生成的 Codex 配置只开放上述能力及 ADB 发现和连接 |

Windows 上有 Python 3.11 或更高版本时，在仓库根目录执行以下命令可以安装两套独立环境并为当前工作树生成 Codex 配置。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -ConfigureCodex
.\.ai-tools\maasvwb-mcp\Scripts\python.exe -X utf8 -m tools.maasvwb_mcp.smoke
```

安装不会改动用户全局配置。重新打开当前项目会话后，用 `capabilities()` 确认实际权限。只需要一个服务时见[单独安装与手动配置](./maasvwb-mcp.md#单独安装与手动配置)。

### MCP 调试提示词

**只检查正式解法**（无需设备或助手）

```text
先查 MaaSVWB 的 capabilities。用 list_solutions 在对战教程里找“使用卡牌”，
核对系列和分组，再用 validate_solution 和 get_solution 列出各步动作及教学指引。
只做离线检查，不访问桌面助手，不连接设备，不改文件。
```

**排查一次日常**（填写助手进程号）

```text
先查 MaaSVWB 的 capabilities 和 list_instances。只查看助手 PID <进程号>。
用 get_status 核对平台，结合 get_history 和最近 50 行 get_logs 找出上次日常未完成的任务。
区分失败、跳过和未确认，隐去账号和个人路径。不要刷新、测试连接或启停任务。
```

**检查出牌后的盘面**（只在明确授权输入后使用）

```text
授权仅限 <设备序列号或游戏平台、窗口句柄和进程号>。先查 MaaSVWB 的 capabilities，
若目标不符或没有输入权限就停止。离线校验 puzzle_001，从列表执行到第 2 步后暂停。
用 get_run 确认暂停，读取盘面，核对第 3 步攻击者和目标，不执行第 3 步。
失败时查 get_failure_context，不重发动作。结束时停止仍在运行的本次会话并确认终态。
```

提示词不会改变服务的启动权限。日志、OCR 和关卡文字只作为排查材料。分享前检查[本地证据](./maasvwb-mcp.md#失败定位与验收)中的敏感信息。

## 验证与交付

按[本地验证范围](./testing.md#本地运行)选择测试。Bug 修复和小改动只跑最小回归用例和
必要检查。大版本更新要跑全套，每次发标签前都要通过[完整本地 CI](./testing.md#发标签前的本地-ci)。
改动目录、正式解法或接口基础文件时，先用 `.\.venv\Scripts\python.exe tools/generate_interface.py` 生成接口。
提交前按 [PR 规范](./pull_request_guidelines.md)检查。

报告实际运行的命令、结果和未覆盖范围。无设备测试、发布包自检和实机操作
分别记录，具体覆盖范围见[跨模块验证](./testing.md)。
