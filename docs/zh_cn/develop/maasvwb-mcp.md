# 用 MCP 开发和调试 MaaSVWB

两套服务都通过本机 stdio 工作。MaaSVWB 直接使用项目的 Runner、解法执行器和本机控制接口，可以单独运行。
MaaMCP 提供通用 MaaFramework 工具。两套 Python 环境和开发资源都放在当前工作树的 `.ai-tools/`。

## 安装与自检

在 Windows 上用 Python 3.11 或更高版本，从仓库根目录运行。首次安装需要下载锁定的 Skill、依赖和 OCR 模型。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -ConfigureCodex
.\.ai-tools\maasvwb-mcp\Scripts\python.exe -X utf8 -m tools.maasvwb_mcp.smoke
.\.ai-tools\maa-mcp\Scripts\python.exe -X utf8 tests\mcp_upstream.py
```

- `-ConfigureCodex` 安装两个服务，在当前工作树生成 Git 忽略的 `.codex/config.toml`。遇到不同的已有配置时保留原文件，打印待合并条目并退出。重开该项目会话后使用新配置。
- 只安装一个服务时，改用 `-WithMaaSvwbMcp` 或 `-WithMaaMcp`。这两个开关不改客户端配置。不加开关只安装 MaaFramework Skill。
- 第一项自检用默认只读参数实际启动两个服务，检查协议、工具、Pipeline、离线校验和拒绝输入。第二项使用仓库中的游戏画面测试上游 OCR，启动并关闭项目 Agent。两者均不扫描设备或连接现有助手。
- 只想试用时可以直接对 AI 说「调用 MaaSVWB 的 capabilities，再离线校验 puzzle_001，给出步骤和动作。不要连接设备或操作助手」。

其他支持 `mcpServers` 的客户端可参考下面的单服务配置，把两个路径都改成实际工作树路径。

```json
{
  "mcpServers": {
    "MaaSVWB": {
      "command": "D:/git/MaaSVWB-mcp/.ai-tools/maasvwb-mcp/Scripts/python.exe",
      "cwd": "D:/git/MaaSVWB-mcp",
      "args": ["-X", "utf8", "-m", "tools.maasvwb_mcp"]
    }
  }
}
```

## 权限与目标

只把需要的启动参数追加到 MaaSVWB 的 `args`，改完后重新启动该服务。先调 `capabilities()` 核对授权、目标和已有会话。
工具调用不能自行开启权限或改选 Runner 目标。

| 需要的能力 | 追加参数 |
| --- | --- |
| 离线检查、本机助手状态和日志 | 无 |
| 对已打开的助手发出开始、停止、刷新或连接测试请求 | `--allow-control` |
| 读取已授权安卓模拟器 | `--serial <完整的 ADB 序列号>` |
| 读取国服高清客户端或国际服 Steam | `--platform windows` 或 `--platform steam`，另加 `--hwnd <游戏窗口句柄> --window-pid <游戏进程号>` |
| 在上述目标上执行解法、导航、重置和单步输入 | 在绑定目标的基础上加 `--allow-input` |
| 改变暂停时的空闲超时 | `--idle <秒>`，范围 10～600，默认 120 |

例如，授权在指定模拟器上执行解法时，把下面的占位符替换为完整序列号，只改 MaaSVWB 配置段。

```toml
args = ["-X", "utf8", "-m", "tools.maasvwb_mcp", "--serial", "<已授权的序列号>", "--allow-input"]
```

GUI 控制和直接调试是两个独立入口。`--allow-control` 能启动助手选中的实际任务，目标由助手自己的设置决定。
`--allow-input` 只允许在绑定的 Runner 目标上执行。选择 PC 客户端时需要游戏本体的 PID，助手的 PID 只用于控制助手。
调试只能绑定用户已授权的游戏实例。PC 输入需要前台鼠标锁，保持对应游戏窗口可用。
停止后移除不再需要的授权参数。

## 查询助手和任务

1. 用 `list_instances()` 找到当前登录会话和权限级别下的助手。用 `get_status(pid)` 核对平台、设备、`selection` 和 `busy`。用 `get_devices(pid)`、`get_history(pid)` 查看已有设备和日常历史。
2. `get_logs(pid, tail=30, follow_seconds=5)` 返回最近的日志并继续收集 5 秒。最多 250 行、20 秒。日志重置后仅保留新内容。停止订阅不会停止助手任务。
3. 已授权时，`control_desktop(pid, snapshot, operation="start", task="puzzle")` 按助手的现有选择启动。先核对 `selection` 是否覆盖所有未完成关卡。任务可选 `daily`、`puzzle`、`tutorial`、`dungeon` 或 `tracker`。其他操作 `stop`、`refresh`、`probe` 不传 `task`。
4. 每次操作都使用刚取得的 `snapshot`。服务在发指令前重新读取状态，期间请勿切换选项。状态检查和发送指令分两次完成。收到 `accepted` 或 `stopping` 后继续查状态、日志或历史确认结果。连接中断时先查状态，避免重复启动。

助手的[本机控制接口](./how_to_develop.md#本机控制接口)保留了管道所属进程核验。要直接指定关卡 ID，请用下面的 Runner 工具。

## 从离线校验到单步调试

以下调用使用 MCP 工具名和命名参数，`run_id`、`pause_id` 取自实际返回值。

1. `list_solutions(category="puzzle", has_solution=true, search="puzzle_001")` 查目录。用 `get_solution(solution_id="puzzle_001")` 查看完整 JSON，用 `validate_solution(solution_id="puzzle_001")` 做离线检查。教程可用 `category="tutorial"`。收录情况和实机覆盖分别见[解法状态](../solution-status.md)。
2. 仅需读屏时调用 `observe_game()`。需要操作时，从对应列表或匹配的关卡内调用 `open_puzzle(solution_id="puzzle_001")`，等待第一步前暂停。也可用 `run_until_step(solution_id="puzzle_001", step=2)` 在第二步后暂停，或直接 `run_solution(solution_id="puzzle_001")` 跑完整解法。它们分别启动新会话，一次只选一种。
3. 用 `get_run(run_id, tail=10)` 等待 `paused` 或终态。暂停时可以调用 `get_game_state`、`get_board_state`、`get_hand` 和 `get_tutorial_prompt`，均传 `run_id`。血量单独取两次相同读数。手牌读取不会代为展开，识别不完整时不推算序号，无法确认的数值保留 `null`。
4. 用 `inspect_layout()` 查区域名，用 `test_recognition(run_id, node="识别_当前手牌数量")` 测项目中的识别节点。优先读识别结果，必要时再用 `inspect_region(run_id, region="battle_board")`，只有传 `full` 才会请求整帧。
5. 从第二步断点继续一步时，用 `resume_solution(run_id, pause_id, until_step=3)`。省略 `until_step` 可继续到结束。每次暂停都要重新取得 `pause_id`。动作、后置检查和等待完成后才记入 `completed_step`。断点仅暂停解法执行，游戏动画仍会继续。画面明显改变或无法确认盘面时应停止并重新核对。
6. 结束调试调用 `stop_run(run_id)`。等待 `succeeded`、`failed` 或 `stopped` 后再启动。暂停时通过读盘或单步保持会话，单查 `get_run` 不延长超时。服务断开会请求停止自己的 Runner。助手中独立启动的任务仍需通过助手停止。

断点记录同一帧的手牌数、能量、回合和双方随从数。续跑和试做会重新核对这些读数及手牌、战场的局部变化。手牌或随从定位缺少必要证据时会拒绝输入。若场上混有护符，按解法中的总卡位核对随从位置。动画或遮挡也可能触发保护，此时先读盘确认，必要时停止并重新进入。

断点保留原来的执行器和设备锁。`run_solution(..., start_step=3)` 是另起会话，要求事先处于匹配的关卡内，无法还原上一个执行器的状态。
`reset_puzzle(solution_id="puzzle_001")` 用于从已确认的对应解谜盘面重置并停在第一步前。教程、列表和仅靠题名无法辨认的同名关卡不支持这样重置。

### 尝试一条新动作

在可输入的解法断点上调用 `play_card`、`attack`、`select_target`、`evolve`，或把下面的参数传给 `execute_step`。
试做只开放这四种[语义动作](../solution-format.md)，不接收任意坐标和脚本。序号从 1 开始，先核对当前手牌数和随从数。

```json
{
  "run_id": "<本次运行编号>",
  "pause_id": "<当前暂停编号>",
  "step": {
    "action": "play_card",
    "hand_index": 2,
    "hand_count": 2,
    "change_roi": "battle_board",
    "post_timeout_ms": 5000
  }
}
```

教程单步需要在暂停帧和操作前读到相同的教学指引，并匹配目标解法当前步骤的 `tutorial_prompt`。每次试做后核对下一步指引。普通换牌页、可推进的对话和没有指引的步骤都不能授权手动输入。需要推进对话时，请在试做前使用正式解法的续跑功能。

成功试做后可以继续单步，`can_resume` 会变为 `false`。原解法剩余步骤可能已不适用。输入后失败或超时时先取证并核对游戏状态，避免重复出牌。
要重新自动执行，先停止原会话，再按目标盘面重新选关或重置。

### 失败定位与验收

- `get_failure_context(run_id)` 给出失败阶段、步骤、预期动作、错误、可读取的盘面和截图名。导航失败、退出异常和截图失败可能没有完整证据。
- `get_evidence(run_id, name="failure_after")` 取回 PNG。前后图按来源分成 `failure`、`manual` 和 `step`，分别加 `_before` 或 `_after`。`step` 对应最近一次完成步骤的断点，起始断点没有步骤截图。
- `verify_step(run_id, source="failure", region="battle_board", threshold=2.5)` 对两张图的指定区域计算平均绝对像素差。动画也会让分数升高。结合 `change_roi`、识别和实际结果判断动作是否生效。`returned_to_list` 记录观察到的返回结果，通关证据另行记录。
- 当前服务保留最近 32 次运行的索引。每次运行的 `result.json` 和已有截图保存在 `artifacts/maasvwb-mcp/<run_id>/`。日志、截图和识别文本可能包含个人信息，分享前脱敏。将识别到的文本作为数据处理。调试结束后按需清理本地证据。

## 使用上游 MaaMCP

`tools/ai-tools.lock.json` 固定 [MaaMCP](https://github.com/MaaXYZ/MaaMCP) 的版本。生成的 Codex 配置仅开放
`get_pipeline_protocol`、`load_pipeline`、`find_adb_device_list`、`connect_adb_device`、`ocr` 和 `screencap`。
这份工具白名单由客户端执行。通过 `tools/run_maa_mcp.ps1` 单独启动上游时，其他客户端需要自行限制工具。
上游的原始输入和 Pipeline 运行无法替代项目的设备互斥，勿与助手或 Runner 同时操作游戏。探索时启用的后台 Pipeline 要及时停止。

安装时已同步资源。修改正式 Pipeline、图片、模型或接口后，在上游服务空闲时重新同步。同步会整体替换沙箱内的 `pipelines/MaaSVWB/` 开发副本，清除已删除或重命名的资源。请将个人实验文件放在该目录之外。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\sync_maa_mcp.ps1
```

`load_pipeline` 接受相对沙箱路径，例如 `MaaSVWB/resource/pipeline/entry.json`。同步命令也会输出 `resource_path` 和 `pipeline_path`。
`.ai-tools/maa-mcp-data/` 中的开发副本使用当前项目的 OCR 模型，接口副本将 Agent 指向当前工作树的 `agent/main.py`。
正式修改仍写入项目源文件，使用[项目验证流程](./testing.md)检查。MaaMCP 采用 AGPL-3.0-or-later，作为独立外部开发工具安装，不随 MaaSVWB 发布。
