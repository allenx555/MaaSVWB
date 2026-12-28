# 使用 AI 辅助开发 MaaSVWB

先从仓库根目录打开项目。Codex 读取 [AGENTS.md](../../../AGENTS.md)，Claude Code
通过 [CLAUDE.md](../../../CLAUDE.md) 引用同一份规则。日常任务只需交代目标、
复现材料、允许改动的范围和验收条件。MaaSVWB 的 Python Agent 负责执行游戏动作，
运行项目无需大模型、API 密钥或 MaaMCP。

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

## MaaMCP 的作用

[MaaMCP](https://github.com/MAA-AI/MaaMCP) 把 MaaFramework 的设备发现、ADB 连接、
OCR、截图、点击、滑动以及 Pipeline 加载和运行能力暴露为 MCP 工具。它适合以下开发场景：

- 让 AI 直接观察模拟器并定位教程遮罩、按钮和列表条目；
- 重现滚动惯性、动画等待和分辨率映射问题；
- 用 OCR 或截图辅助确定识别区域和模板；
- 在写入正式 Pipeline 前探索交互流程，并运行 Pipeline 做现场验证。

它不替代 MaaSVWB 的语义解法引擎。探索时可以使用坐标点击，但正式解法仍应使用
`play_card`、`attack`、`select_target` 等序号化动作。MaaMCP 也不应参与 GUI 正常运行、
CI 或发布构建。

MaaMCP 会给 AI 实际控制设备或窗口的能力。只连接明确授权的模拟器，不要连接包含隐私
内容的桌面窗口；启用后台流水线后，任务结束必须停止。项目固定 MaaMCP 版本，但默认不安装。

需要它时运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -WithMaaMcp
```

MaaMCP 安装到独立的 `.ai-tools/maa-mcp/` 虚拟环境，避免覆盖项目的 `maafw`。
如需在 Codex 中使用，可参考 [MCP 配置](https://learn.chatgpt.com/docs/extend/mcp)，
将以下 stdio 示例中的 `cwd` 换成本机仓库根目录，在本机的 Codex 配置中添加。
只在需要调试设备时启用，勿提交个人配置。

```toml
[mcp_servers.MaaMCP]
command = "powershell"
cwd = 'D:\git\MaaSVWB'
args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "tools/run_maa_mcp.ps1"]
```

使用 `mcpServers` JSON 格式的客户端可用以下配置。若工作目录不同，请改用脚本绝对路径。

```json
{
    "mcpServers": {
        "MaaMCP": {
            "command": "powershell",
            "args": [
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                "tools/run_maa_mcp.ps1"
            ]
        }
    }
}
```

MaaMCP 的 `load_pipeline` 有路径沙箱，只允许读取它自己的用户数据目录下的
`pipelines/`。不能直接把 `assets/resource/pipeline/*.json` 的项目路径传给它。安装后先运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\sync_maa_mcp.ps1
```

脚本会输出同步后的绝对目录；将该目录内的 JSON 路径交给 `load_pipeline`。同步内容只是
开发副本，正式修改仍必须写回 `assets/resource/pipeline/` 并通过项目测试。

MaaMCP 使用 AGPL-3.0-or-later；本项目只把它作为隔离安装的外部开发工具，不复制其代码，
也不链接到 MaaSVWB 发布产物。

## 验证与交付

按[本地验证范围](./testing.md#本地运行)选择测试。Bug 修复和小改动只跑最小回归用例和
必要检查，大版本更新才跑全套。改动目录、正式解法或接口基础文件时，
先用 `.\.venv\Scripts\python.exe tools/generate_interface.py` 生成接口。
提交前按 [PR 规范](./pull_request_guidelines.md)检查。

报告实际运行的命令、结果和未覆盖范围。无设备测试、发布包自检和实机操作
分别记录，具体覆盖范围见[跨模块验证](./testing.md)。
