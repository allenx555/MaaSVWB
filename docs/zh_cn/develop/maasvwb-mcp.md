# 用 MCP 开发和调试 MaaSVWB

两套服务都由 MCP 客户端通过本机标准输入输出（stdio）启动，互不依赖。MaaSVWB MCP 使用当前源码中的解法、Runner 和桌面控制脚本。上游 MaaMCP 提供通用 MaaFramework 工具。发行包不含这两套服务。

| 想做什么 | 从哪里开始 | 是否需要连接游戏 |
| --- | --- | --- |
| 按名称找 ID、查看解法、检查动作参数 | [离线校验单关](#离线校验单关) | 不需要，也不用打开桌面助手 |
| 查某次日常的结果、按界面选择启停任务 | [查询助手和任务](#查询助手和任务) | 查已有记录无需连接游戏。启动的任务由助手连接目标 |
| 看当前画面、在某一步暂停或试做动作 | [只读观测](#只读观测) · [单步调试](#核对第-3-步攻击) | 需要绑定目标。执行解法还要授权输入 |
| 查看失败步骤、对比前后截图 | [失败定位与验收](#失败定位与验收) | 使用已有记录，无需重新连接 |
| 查通用协议、加载 Pipeline、核对 OCR 区域 | [使用上游 MaaMCP](#使用上游-maamcp) | 查协议和加载文件可离线完成 |

## 安装与自检

在 Windows 上用 Python 3.11 或更高版本，从源码根目录运行。首次安装需要下载 MaaFramework Skill、依赖和 OCR 模型。两个服务各用 `.ai-tools/` 下的独立 Python 环境。

### 为当前项目配置 Codex

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -ConfigureCodex
.\.ai-tools\maasvwb-mcp\Scripts\python.exe -X utf8 -m tools.maasvwb_mcp.smoke
.\.ai-tools\maa-mcp\Scripts\python.exe -X utf8 tests\mcp_upstream.py
```

1. [安装脚本](../../../tools/setup_ai_dev.ps1)的 `-ConfigureCodex` 会安装两个服务，在当前工作树生成 Git 忽略的 `.codex/config.toml`。若已有不同的配置，脚本保留原文件，打印待合并条目并报错退出。按需合并 `[mcp_servers.MaaSVWB]` 和 `[mcp_servers.MaaMCP]`，保留其他配置。
2. `tools.maasvwb_mcp.smoke` 用默认参数启动两个服务，检查工具、协议、Pipeline、解法校验和拒绝未授权操作。它需要**两个环境**，不会读取本地配置中的授权参数。
3. `tests\mcp_upstream.py` 用仓库样本测试上游 OCR，并启动和关闭项目 Agent。两项自检均不扫描设备或连接桌面助手。分项回归见 [MCP 离线验证](./testing.md#mcp-离线验证)。

重新打开项目会话，用下面的[离线示例](#离线校验单关)核对客户端实际加载的服务和权限。

### 单独安装与手动配置

只需要 MaaSVWB MCP 时，运行下面的命令。只需要上游 MaaMCP 时，将开关改为 `-WithMaaMcp`。两者都不会写入客户端配置。不加任何开关只安装 Skill。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\setup_ai_dev.ps1 -WithMaaSvwbMcp
```

配置 MaaSVWB MCP 时，下面两种格式任选一种。把 `D:/git/MaaSVWB` 替换为当前仓库的绝对路径。`command` 指向该服务的 Python，`cwd` 指向仓库根目录。单独启动上游服务见[使用上游 MaaMCP](#使用上游-maamcp)。

在项目的 `.codex/config.toml` 中只配置 MaaSVWB MCP 时，可使用以下内容。

```toml
[mcp_servers.MaaSVWB]
command = "D:/git/MaaSVWB/.ai-tools/maasvwb-mcp/Scripts/python.exe"
cwd = "D:/git/MaaSVWB"
args = ["-X", "utf8", "-m", "tools.maasvwb_mcp"]
startup_timeout_sec = 45
```

支持 `mcpServers` 和 `cwd` 的客户端可用以下 JSON。

```json
{
  "mcpServers": {
    "MaaSVWB": {
      "command": "D:/git/MaaSVWB/.ai-tools/maasvwb-mcp/Scripts/python.exe",
      "cwd": "D:/git/MaaSVWB",
      "args": ["-X", "utf8", "-m", "tools.maasvwb_mcp"]
    }
  }
}
```

## 离线校验单关

可以直接把这段话发给已接入 MaaSVWB MCP 的 AI 客户端。

> 先调用 MaaSVWB 的 capabilities，再查找并校验 puzzle_001。列出题名、步骤数和动作顺序，解释第 3 步选了谁作为目标。不要连接游戏或访问桌面助手。

下表按调用顺序列出 MCP 工具和参数。后文的 `pid`、`snapshot`、`run_id` 和 `pause_id` 都要从实际返回值中取得。

| 调用 | 核对结果 |
| --- | --- |
| `capabilities()` | 默认 `gui_control=false`、`game_input=false`、`battle_input=false`，没有绑定序列号或游戏窗口。`runs` 列出当前服务持有的运行记录 |
| `list_solutions(category="puzzle", has_solution=true, search="puzzle_001")` | 按 ID 或部分题名搜索。`has_solution` 表示对应文件存在。查对战教程时用 `category="tutorial"` |
| `validate_solution(solution_id="puzzle_001")` | 检查目录、Schema、动作参数和执行选项。当前示例返回 `valid=true`、`steps=4`，依次为 `play_card`、`play_card`、`attack`、`attack` |
| `get_solution(solution_id="puzzle_001")` | 查看[完整解法](../../../assets/resource/solutions/puzzle_001.json)的导航和动作。第 3 步由己方第 1 个随从攻击敌方第 1 个随从 |

`get_solution` 和 `validate_solution` 按关卡 ID 读取 `assets/resource/solutions/<id>.json`。校验同名的[视频候选稿](./video-to-solution.md#工具准备与日常命令)要用 `tools/puzzle_video.py validate` 并传入草稿路径。离线检查通过后，按客户端单独记录[实机结果](../solution-status.md#实机验证范围)。

## 权限与目标

只把需要的启动参数追加到 MaaSVWB 的 `args`，改完后重新启动该服务。先调 `capabilities()` 核对授权、目标和已有会话。
工具调用不能自行开启权限或改选 Runner 目标。

| 需要的能力 | 追加参数 |
| --- | --- |
| 离线检查、本机助手状态和日志 | 无 |
| 对已打开的助手发出开始、停止、刷新或连接测试请求 | `--allow-control` |
| 读取已授权安卓模拟器 | `--serial <完整的 ADB 序列号>` |
| 读取国服高清客户端或国际服 Steam、Epic | `--platform windows`、`--platform steam` 或 `--platform epic`，另加 `--hwnd <游戏窗口句柄> --window-pid <游戏进程号>` |
| 在上述目标上执行解法、导航、重置和单步输入 | 在绑定目标的基础上加 `--allow-input` |
| 让 AI 接管已进入的单场对战 | 在绑定目标的基础上加 `--allow-input --allow-battle` |
| 改变暂停时的空闲超时 | `--idle <秒>`，范围 10～600，默认 120 |

例如，授权在指定模拟器上执行解法时，把下面的占位符替换为完整序列号，只改 MaaSVWB 配置段。

```toml
args = ["-X", "utf8", "-m", "tools.maasvwb_mcp", "--serial", "<已授权的序列号>", "--allow-input"]
```

**桌面助手和 Runner 分别授权。** 只开 `--allow-control` 也能让助手实际操作游戏，目标由助手当前设置决定，MCP 启动参数中的序列号或窗口不会限制助手。只开 `--allow-input` 可以在绑定目标上运行解法，不能控制桌面助手或接管普通对战。

只绑定用户已授权的游戏实例。PC 上用 [`--list-windows` 查询游戏窗口](../windows-hd.md#只读测试连接)，取同一行的句柄和游戏进程号。桌面助手的进程号只用于查询或控制助手。输入时请保持游戏窗口无遮挡，高清版、Steam 和 Epic 共用[前台鼠标](../windows-hd.md#前台鼠标)。调试结束后移除不再需要的授权参数并重启服务。

## 查询助手和任务

1. 用 `list_instances()` 找到助手，按进程号选择窗口。列表为空时，检查“设置 → 通用”中的[本机控制](../../release/README.md#本机控制)是否开启，以及服务和助手的 Windows 用户、登录会话与管理员权限是否一致。
2. 用 `get_status(pid)` 核对平台、设备、`selection` 和 `busy`。`get_devices(pid)` 只查窗口已有的设备或游戏窗口，`get_history(pid)` 只查当前平台的日常历史。
3. `get_logs(pid, tail=30, follow_seconds=5)` 返回最近 30 行并继续收集 5 秒，最多 250 行、20 秒。日志重置后仅保留新内容。结束订阅不会停止任务。

获得 `--allow-control` 授权后，`control_desktop(pid, snapshot, operation="start", task="puzzle")` 会按窗口当前选择启动。它不接收关卡 ID。启动前按任务核对以下内容。

| `task` | 窗口中将要执行的内容 |
| --- | --- |
| `daily` | `selection.daily` 中的任务和当前启动、退出选项。留意公会可见的表情和自动关闭游戏 |
| `puzzle`、`tutorial` | 分别读取 `selection.puzzle`、`selection.tutorial`。单关显示 ID。批量都显示 `all_incomplete`，盘面解密跳过已完成关卡，对战教程会重玩全部关卡 |
| `dungeon`、`tracker` | `selection.dungeonBattleCount` 是目标胜场，`selection.trackerReady` 表示能否开始监听。策略和牌组码需在界面核对 |
| `liquefy` | 只允许预览。检查 `selection.liquefy.previewAvailable`、`keepThreeNormal`、`maxKinds` 和 `maxCopies`。窗口选中自动分解时拒绝启动，已有确认框也不会提交 |

每次操作都用刚从 `get_status` 取得的 `snapshot`。启动、刷新（`refresh`）和测试连接（`probe`）要求助手空闲且本服务没有正在调试的 Runner。测试连接可能保存截图。要停止助手当前任务，先核对 `busy=true` 和 `task`，再调用 `control_desktop(pid, snapshot, operation="stop")`。只有 `start` 需要传 `task`。

服务通过[本机控制接口](./how_to_develop.md#本机控制接口)复查状态后再发送指令，两次请求之间请勿切换选项。收到 `accepted` 或 `stopping` 只说明助手已受理。等 `busy=false` 后查日志或日常历史确认结果。请求超时先查状态，避免重复启动。

## 从离线校验到单步调试

先用 `capabilities()` 核对本次授权和目标。同一服务一次只能运行一个 Runner，只读观测也会占用目标。不要同时让助手或上游 MaaMCP 操作同一游戏。

### 只读观测

1. 只绑定目标即可调用 `observe_game()`。保存返回的 `run_id`，用 `get_run(run_id)` 等待 `state="paused"`。观测会话不能转成输入会话。
2. 用 `get_game_state(run_id)` 查看场景和回合。需要检查识别时，用 `test_recognition(run_id, node="识别_当前手牌数量")` 测试已加载的识别节点。用 `inspect_layout()` 查区域名，必要时再用 `inspect_region(run_id, region="battle_board")` 取局部截图。显式传 `full` 才会返回整帧。
3. 观测结束时用 `stop_run(run_id)` 请求停止，等 `get_run` 返回 `succeeded`、`failed` 或 `stopped` 后再开新会话。

### 按关卡 ID 启动

[离线校验](#离线校验单关)通过后，确认已绑定目标并授权 `--allow-input`，再选择一个入口。每次启动都会返回新的 `run_id`。暂停后也可以使用上面的只读工具。

| 选择一个入口 | 何时暂停 |
| --- | --- |
| `open_puzzle(solution_id="puzzle_001")` | 在第一个解法动作前暂停，相当于 `run_until_step` 的 `step=0`。从列表启动时会先操作游戏进入关卡。也支持教程 ID |
| `run_until_step(solution_id="puzzle_001", step=2)` | 第 2 步及其后置检查和等待完成后暂停 |
| `run_solution(solution_id="puzzle_001")` | 自动执行到结束。另传 `start_step=3` 时须已在匹配的关卡内，无法还原之前的执行器状态 |
| `reset_puzzle(solution_id="puzzle_001")` | 从核实过题名的解密盘面重置，在第 1 步前暂停。教程、列表和仅靠题名无法区分的同名关卡不支持重置 |

### 核对第 3 步攻击

以 `puzzle_001` 为例。要检查第 3 步的目标，先让前两步出牌完成。

1. 从盘面解密列表调用 `run_until_step(solution_id="puzzle_001", step=2)`。保存返回的 `run_id`，用 `get_run(run_id, tail=10)` 查询进度。等 `state="paused"` 且 `completed_step=2` 再读盘。如果已经失败，直接[查看失败证据](#失败定位与验收)。
2. 用 `get_game_state(run_id)` 看场景和回合，`get_board_state(run_id)` 核对己方 2 个随从和敌方 1 个随从。血量单独取两次相同读数。`get_hand(run_id)` 不会展开手牌，识别不完整时不推算序号。未知值保留 `null`。
3. 确认盘面与解法一致且 `can_resume=true` 后，用当前 `pause_id` 调用 `resume_solution(run_id, pause_id, until_step=3)`。再次查询 `get_run`，核对 `completed_step=3` 和攻击结果。每次暂停都会产生新的 `pause_id`。
4. 要跑完剩余步骤和返回列表流程，用最新的 `pause_id` 调用 `resume_solution(run_id, pause_id)`。若只需检查到这里，用 `stop_run(run_id)` 请求停止。两种情况都要等 `get_run` 返回终态后再启动下一次调试。

断点保留执行器和设备锁，游戏动画仍会继续。续跑和试做会重新核对手牌数、能量、回合、双方随从数及局部画面。混有护符时按解法中的总卡位核对随从位置。画面变化或证据不足时可能拒绝输入，请先读盘确认，必要时停止并重新进入。

暂停时读盘或单步会重置空闲计时，只查 `get_run` 不会延长期限。服务断开会请求停止自己的 Runner，助手任务仍需通过助手停止。

### 尝试一条新动作

在可输入的解法断点上，可以用 `play_card`、`attack`、`select_target`、`evolve` 试做动作，也可以把这四种[语义动作](../solution-format.md#动作)传给 `execute_step`。试做不接收任意坐标和脚本。序号从 1 开始。

下面的参数适用于 `open_puzzle` 打开 `puzzle_001` 后的**第 1 步之前**。先确认有两张手牌，再用实际的运行和暂停编号替换占位符。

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

调试教程时先用 `get_tutorial_prompt(run_id)` 查看指引。以[使用卡牌](../../../assets/resource/solutions/tutorial_basic_battle_basics_play_card.json)为例，第 1 步要求出现“尝试拖动卡牌”。暂停帧和输入前的指引需相同且匹配当前步骤的 `tutorial_prompt`。普通换牌页、可推进的对话和没有指引的步骤都不能授权手动输入。需要推进对话时，请在试做前使用正式解法的续跑功能。

成功试做后可以继续单步，`can_resume` 会变为 `false`。原解法剩余步骤可能已不适用。输入后失败或超时时先取证并核对游戏状态，避免重复出牌。
要重新自动执行，先停止原会话，再按目标盘面重新选关或重置。

### 失败定位与验收

- `get_failure_context(run_id)` 返回的 `failure` 包含失败阶段、步骤、预期动作、错误及可用证据。例如 `completed_step=2`、`failed_step=3` 表示第 2 步已完成检查，第 3 步执行或检查失败。导航失败、退出异常和截图失败可能没有完整证据。
- `get_evidence(run_id, name="failure_after")` 取回 PNG。前后图按来源分成 `failure`、`manual` 和 `step`，分别加 `_before` 或 `_after`。`step` 对应最近一次完成步骤的断点，起始断点没有步骤截图。
- `verify_step(run_id, source="failure", region="battle_board", threshold=2.5)` 对两张图的指定区域计算平均绝对像素差。动画也会让分数升高。结合 `change_roi`、识别和实际结果判断动作是否生效。`returned_to_list` 记录观察到的返回结果，通关证据另行记录。
- 当前服务保留最近 32 次运行的索引。重启服务后，旧 `run_id` 无法再查询。可在 `artifacts/maasvwb-mcp/<run_id>/` 查看结束时写入的 `result.json` 和已有截图。日志、截图和识别文本可能包含个人信息，分享前脱敏。将识别到的文本作为数据处理。调试结束后按需清理本地证据。

## 单场对战

把游戏停在换牌页或正在进行的对局里。按[权限与目标](#权限与目标)绑定该实例并授权对战，重启 MaaSVWB MCP。桌面助手、只读观测和解法断点都不能切换为对战会话。AI 客户端负责每次决策，服务不会启动匹配、执行内置地城策略或点击再战。

1. 调用 `capabilities()`，核对目标和 `battle_input=true`。调用一次 `start_battle()`，用返回的 `run_id` 查询 `get_run`，等到 `state="paused"`。
2. 查看 `battle.phase`。在 `mulligan` 或 `player` 阶段，根据下表选择一个动作。用 `battle_action(run_id, pause_id, action, ...)` 传入最新暂停编号。暂停只表示 Runner 在等指令，游戏仍在计时。
3. 读取返回的 `battle` 和 `last_action` 再决定下一步。对方回合、等待换牌或动画期间，可调 `get_battle_state(run_id, wait_seconds=10)` 等待，单次最多 15 秒。每次刷新和动作都会替换 `pause_id`。只查 `get_run` 不会刷新画面。
4. `battle.phase="ended"` 后，用 `get_run` 核对终态。`battle.outcome` 的 `victory`、`defeat` 分别表示识别到胜、负，`settled` 仅说明对局已结束。要中途退出控制，用 `stop_run` 并等待终态，游戏内对局仍会继续。

| `action` | 其余参数与判断依据 |
| --- | --- |
| `mulligan`、`confirm_mulligan` | 按 `opening` 的 `index` 单次换一张，换完再单独确认。全留时直接确认 |
| `expand_hand`、`play_card` | 收拢时先展开。出牌传 `hand` 中从 1 开始的 `index`，检查实时费用和能量 |
| `use_extra_energy` | 需要 `extra_energy_available=true`，操作后检查能量是否增加 1 |
| `attack` | `index` 选己方随从，`target="enemy_leader"` 或 `target="enemy_follower"`。随从目标另传 `target_index`，有守护时核对 `board.enemy_ward_indexes` |
| `evolve` | `index` 选己方随从，`evolution_type` 可选 `normal`（默认）或 `super` |
| `select_target` | 出牌或进化后需要指定效果目标时使用。除敌方外也支持 `ally_leader` 和 `ally_follower`。随从序号按识别到的随从从左到右计数，跳过护符 |
| `end_turn` | 服务处理本次结束回合产生的确认框，等待切换。不会重复点击结束回合 |

`hand[].cost` 是实时识别的费用。`known_rules` 只列出本地卡库已登记的规则，可能不完整。只有卡名或未匹配时该字段为 `null`，不要推断卡牌没有效果。即使费用足够，场位和目标也可能限制出牌。

如果输入前已经结算，服务直接返回结算信息，`completed_step` 和 `last_action` 保持不变。`last_action.evidence="dispatched"` 只表示操作已派发，需结合新盘面和 `inspect_region` 核对实际效果。遇到盘面变化、异常弹窗或识别不明时先刷新。输入后报错或超时先查终态和[失败证据](#失败定位与验收)，不要重发。最近一次对战操作的前后图沿用 `manual_before` 和 `manual_after`。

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
