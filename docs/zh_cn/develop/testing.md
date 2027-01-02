# 跨模块验证

测试按实际调用链组织；策略、事件解析等单元测试继续保留。集成测试使用真实的配置加载、
策略和执行器，只替换设备、时间等外部边界。新增场景优先断言可观察的操作顺序、状态与
退出结果，避免把相邻模块的返回值全部 Mock 掉。

## 本地运行

Bug 修复和小改动只跑能覆盖改动的最小回归用例，以及受影响模块必需的检查。
普通提交和分支推送沿用这个范围。大版本更新要跑全套。
每次发标签前都要通过[完整本地 CI](#发标签前的本地-ci)，包括修订版和预发布版。

- 只改文档或项目指引时，运行 `git diff --check`，核对修改涉及的链接和命令。
- 修改 Python 时，优先运行对应的测试方法或测试文件。涉及跨模块行为时，补跑相关集成测试。
- 修改目录或正式解法时，用项目的 Python 运行 `tools/validate_content.py` 和 `tools/generate_interface.py --check`。
- 修改 Pipeline 或接口配置时，运行 `npx @nekosu/maa-tools check`。
- 修改 GUI 时，构建桌面项目。涉及进程通信或生命周期时，补跑 `tools/test_gui.ps1`。
- 只改内置牌组库时，运行 `.\tools\publish_decks.ps1` 做本地校验，不加 `-Publish`。修改广场与记牌器的交互时，运行[牌组广场回归](./deck-hub.md#针对性回归)中的 `--tracker` 用例。涉及地城策略匹配时再跑 `--dungeon`。

```powershell
# 按改动选择对应的 Python 集成测试
.\.venv\Scripts\python -m unittest discover -s tests -p test_battle_integration.py -v
.\.venv\Scripts\python -m unittest discover -s tests -p test_stop_integration.py -v

# 构建桌面项目
.\.dotnet\dotnet.exe build gui\MaaSVWB.Desktop\MaaSVWB.Desktop.csproj

# 仅检查 GUI 服务与 Python 子进程
.\tools\test_gui.ps1
```

### 助手语言与离线回放

桌面端和 Runner 启动时分别扫描 [助手语言](../../../assets/i18n/ui/) 和 [游戏语言](../../../assets/i18n/game/)。源码从 `assets/i18n/` 加载，发行包从程序目录的 `i18n/` 加载。`languages.json` 只保存用户选择。`--ui-locale ja` 不会改变简中游戏的识别规则。平台及区服继续决定连接方式和账号范围。

**添加助手语言**

1. 在 `ui/` 新建 `<语言标签>.json`。文件名使用 `en`、`ja`、`zh-Hans` 这样的语言标签。`locale.name` 是语言自身的名称，`locale.maa` 是通用 Maa 客户端的语言代码，例如 `en_us`。只有这两个字段的文件是占位文件，不会出现在语言列表中。
2. 按 `zh-Hans.json` 的键翻译完整文案，保留 `{0}`、`{1}` 等参数。桌面端使用 `{loc:Tr key}` 或 `Tr("key", ...)`，Python 使用 `tr("key", ...)`，任务目录和通用接口使用 `$key`。任务名称和说明只在语言文件中维护，自定义目录中的原文会保留。单条助手文案缺失时回退到简体中文。
3. 新增或移除语言后运行 `.venv/Scripts/python.exe tools/generate_interface.py`，提交生成的接口文件。桌面端和 Runner 重启后直接读取语言文件。简中、英文和日文已启用，繁中和韩文预留。

**维护游戏语言**

- [简中语言包](../../../assets/i18n/game/zh-Hans/) 的 `pack.json` 列出识别文件。只有 `enabled` 为 `true`、Pipeline 文件与清单相符且存在 `recognition.json` 和 `solutions.json` 的目录才可选。安卓、高清、Steam 和 Epic 目前仅启用 `zh-Hans`。其他语言保留禁用清单，切换助手语言不会启用它们。
- 先加载 `assets/resource` 的共用模型、布局和节点，再加载所选语言的 `pipeline/`。组合识别节点和它引用的文字节点放在同一语言包内。`recognition.json` 存放 Python 的识别表达式和按钮词组，`solutions.json` 按解法 ID 存放导航文字、卡名条件和教程提示。缺少识别资源或引用时停止，不能换另一种游戏语言继续点击。
- 教程页签的显示名和表达式统一放在 `recognition.json` 的 `tutorial_tabs`，解法按 `tab_id` 引用。翻译时保留 `rotation`、`unlimited`、`basic` 这三个 ID。
- 可选的 [ocr_aliases.json](../../../assets/i18n/game/zh-Hans/ocr_aliases.json) 为每个游戏包单独记录 OCR 误读与预期文字的对应关系。简中示例为 `奧 → 奥`，繁中预留包方向相反。无此文件时别名表为空。禁止重复键、空值和链式替换。当前仅加载和校验配置，原始 OCR 文本、匹配条件和复读流程均保持不变。
- 桌面端将 `MAASVWB_UI_LOCALE` 和 `MAASVWB_GAME_LOCALE` 传给子进程，定时任务读取保存的设置。判定结果使用 `item_id`、`state` 和退出码。变更识别前后使用相同的离线画面和回放验证，实机结果按客户端另行记录。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_i18n.py -v
.\.venv\Scripts\python.exe tools\run_android.py --ui-locale ja --game-locale zh-Hans --task daily --preset scan --plan-only tests\fixtures\daily_scan.json
```

离线回放会检查预期操作。三种助手语言应得到相同的任务、识别目标、状态和退出码。运行 `tools/test_gui.ps1` 还会覆盖同名任务、旧版历史和四种客户端的跨进程语言传递。

### MCP 离线验证

在项目 `.venv` 中可直接运行以下测试，无需安装 MCP 服务或连接设备。按改动选择文件或用 `-k` 指定单个用例。

| 改动范围 | 测试文件 | 覆盖内容 |
| --- | --- | --- |
| 解法与资源同步 | [test_mcp_content.py](../../../tests/test_mcp_content.py) | 正式步骤与试做动作的静态检查、目录和布局重载、上游资源副本更新及失败回滚 |
| 暂停时的输入检查 | [test_mcp_pause.py](../../../tests/test_mcp_pause.py) | 画面与随从位置变化、对方回合、教程指引和换牌确认 |
| 服务权限与 Runner | [test_maasvwb_mcp.py](../../../tests/test_maasvwb_mcp.py) | 保留已有配置、拒绝未授权操作、桌面状态快照、断点续跑、失败截图、停止和断开 |

例如，检查断点续跑和返回列表时运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_maasvwb_mcp.py -k test_pause_resume_and_finish -v
```

`RunnerTests` 在 Windows 上用[离线子进程](../../../tests/mcp_offline_worker.py)替代实际设备，需要项目 OCR 模型。缺少模型或平台不符时会跳过，检查输出中的 `skipped`。

改动服务启动、工具注册或上游集成时，按[安装与自检](./maasvwb-mcp.md#安装与自检)选择对应的检查。`tools.maasvwb_mcp.smoke` 验证两套服务的 stdio 调用，`tests/mcp_upstream.py` 验证上游 OCR 和项目 Agent 连接。两者均不验证现有助手、真实输入或游戏内通关。桌面命名管道另有[独立回归命令](./how_to_develop.md#接入其他客户端)。

### 大版本更新

以下命令用于开发阶段。准备发标签时直接执行下一节的[完整本地 CI](#发标签前的本地-ci)，避免重复跑两遍。
Windows 临时 Git 配置有空值或缺项时，按下一节的方法在子进程中运行 `test.ps1`，省略 `-TagCI`。

```powershell
npm ci
.\tools\test.ps1
npx @nekosu/maa-tools check
.\.dotnet\dotnet.exe build gui\MaaSVWB.Desktop\MaaSVWB.Desktop.csproj
```

`test_gui.ps1` 使用项目内 .NET；未安装时使用系统 `dotnet`。它运行无界面的控制台测试
程序，任何失败都返回非零退出码。测试子进程使用真实 `run_android.parse_args` 与
`runtime.events`，不连接设备，也不加载用户设置。

### 发标签前的本地 CI

每个标签都要在本地跑一次[发布工作流](../../../.github/workflows/install.yml)调用的
[完整 CI](../../../.github/workflows/check.yml)。在目标提交的干净工作区中，按[开发指南](./how_to_develop.md#准备仓库)
准备 Python 3.12 的 `.venv`、Node.js 22 和 .NET 10 SDK。`test.ps1` 优先使用 `.venv\Scripts` 中的
Node.js 和 npm，未安装时使用当前终端的版本。工作区有未提交改动时，可用独立的 Git 工作树验证。
在待验证的工作树根目录运行 `.\tools\test.ps1 -TagCI`。

在 Windows 上，若 `GIT_CONFIG_COUNT` 大于零，且对应的 `GIT_CONFIG_VALUE_<n>` 有空值或缺项
（编号从 0 开始），**首次检查就改用以下命令**。它只在测试子进程中忽略这组配置，保留当前终端和全局 Git 设置。

```powershell
pwsh -NoProfile -Command '$env:GIT_CONFIG_COUNT = 0; .\tools\test.ps1 -TagCI; exit $LASTEXITCODE'
```

Python 测试用 `patch.dict(os.environ)` 恢复环境时，Windows 可能丢失空值，保留计数。
这会导致 `test_prepare_arena_decks` 和 `test_release_notes` 在创建临时仓库时失败。
典型报错是 `missing config value GIT_CONFIG_VALUE_0`，`git init` 的退出码为 128。

两条命令执行相同的检查。

- 运行贡献脚本测试，按发布模式启用全部检查，不按变更路径裁剪。
- 安装锁定的 Node 依赖，运行 Maa 检查，准备 Python 依赖并校验 OCR 模型。
- 设置 `MAASVWB_REQUIRE_OCR=1` 运行全部 Python 单测。校验内容、工具和版本、生成的接口，再执行编译、Pyright 和 JSON Schema 检查。
- 单独构建桌面项目并运行 GUI 与 Python 子进程集成测试。
- 安装 `requirements-build.txt`，用本机架构打包并执行[跨版本更新检查](#跨版本更新检查)。需要 PowerShell 7、完整 Git 历史和正式版标签。缺少基线、构建失败或升级失败都会终止检查。

全部通过后才能创建和推送该标签。检查失败或未跑完时停止，修复或更换目标提交后重跑完整 CI。
创建和推送同一标签时，目标未变只需跑一次。即使两个标签指向同一提交，也要分别验证。
卡图和牌组库的独立分支只含资源。发布 `cards-*` 或 `decks-*` 前，在发布工具所在的源码工作区运行上述命令，
再用对应的[资源发布脚本](./how_to_develop.md#发布节奏)校验本次资源，通过后才能使用 `-Publish`。

## 拉取请求检查

每个 PR 都检查标题、变更文件的空白问题及已修改 Markdown 中的相对文件链接。链接检查
不请求外站，不校验标题锚点。仅修改说明和表单时跳过 Windows 测试。仅修改 GUI 时运行
桌面构建与集成测试。仅修改识别资源或上游 Schema 时运行资源与 Python 检查。
跨模块变更按涉及的范围组合执行。手动触发和发版仍运行完整检查。

修改贡献流程时，可在仓库根目录运行以下离线用例。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .github/scripts -p 'test_*.py' -v
```

## 验证范围

| 链路                                                  | 验证内容                                                                                                              | 文件                                                          |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| Profile → Policy → BattleRunner → 有状态设备替身      | 固定组合不被单卡插入、实时手牌序号、重复卡牌、目标覆盖、条件失效与安全限制                                            | `tests/test_battle_integration.py`                            |
| 停止文件 → Monitor → Tasker → MaaBackend → Controller | 提前停止不提交任务；运行中接受停止后不继续排入点击、拖动或按键                                                        | `tests/test_run_android.py`、`tests/test_stop_integration.py` |
| 教程脚本 → 操作指引 → 语义解法 | 排除开局布场、双端文案、融合、自由操作、错误指引阻止出牌、失败与返回列表 | `tests/test_tutorial.py`、`tests/test_solution_engine.py` |
| 旧教程录制 → 手势解析 → 回放 | 源码目录与解压目录的录制定位、缺失或损坏的录制、模拟点击与拖拽 | `tests/test_solution_runtime.py`、`tests/test_self_check.py` |
| GUI 升级 → 项目与 Runner 定位 | 旧目录失效、新旧发布包并存、保留自定义项目和开发解释器 | `gui/MaaSVWB.Desktop.IntegrationTests/` |
| [牌组广场](../../release/README.md#牌组广场) → 记牌器 | 长码解析、筛选与排序、收藏和本地副本、载入预览、投稿、版本校验与离线回退 | [DeckHubTests.cs](../../../gui/MaaSVWB.Desktop.IntegrationTests/DeckHubTests.cs) |
| [本机控制](../../release/README.md#本机控制) → 桌面命令 → Runner | 临时配置、PowerShell 客户端、管道并发与断开、日志订阅、启停任务和日常历史 | [LocalControlTests.cs](../../../gui/MaaSVWB.Desktop.IntegrationTests/LocalControlTests.cs) |
| AutomationService → 真实 Python 子进程 → 事件解析     | 含空格及中文的参数、UTF-8 事件、末行输出、错误事件、非零退出、优雅停止、强制终止、取消、Dispose、并发运行、失败后重试 | `gui/MaaSVWB.Desktop.IntegrationTests/`                       |
| 最终 ZIP → 解压 → Runner/Agent/桌面程序 | 中文及空格路径、独立工作目录、原生库与资源加载、桌面程序定位目录和 Runner | `tools/smoke_release.py` |

桌面进程测试会启动受控子进程及其后代，检查停止后是否退出。Windows 虚拟环境有额外
Python 启动进程，因此需要覆盖至少两层后代。未响应停止请求时等待 8 秒，收到停止或清理事件后，
从请求时起最多分别等待 15 秒和 60 秒。停止文件写入失败时使用本轮专属 Windows 事件。

## 发布包验证

在已安装 `requirements-build.txt` 的环境中，先按[开发指南](./how_to_develop.md)构建 `install/`，再运行以下命令。

```powershell
python tools/archive_release.py --source install --output build/release/local.zip
python tools/smoke_release.py --archive build/release/local.zip
```

发布流水线先复用完整检查工作流，通过后才构建。Python 单测、内容校验、工具和版本校验、
接口检查及编译分别作为独立步骤运行，任一步骤失败都会阻止构建。构建完成后先上传 ZIP，再下载同一
Artifact，解压到独立临时目录。正式版和预发布版只有在两个架构的冒烟和跨版本更新检查都通过后才能发布。不会修改 GitHub 上已有的发布包。

资源复制、ZIP 创建和下载后的解压都会检查文件范围。出现日志、备份或额外截图时，错误会指出路径。
`local.manifest.json` 和 ZIP 同目录，记录各文件及组件占用，包含 ZIP 头部开销。
CI 单独上传各架构的清单，在作业摘要中对比上个已发布祖先版本的同架构 ZIP。缺少基准时只报当前大小。

发布包保留 `runtime/MaaSVWB.Runner.exe` 和 `runtime/MaaSVWB.Agent.exe`。
两个入口共用 `runtime/_runner/`，不能单独复制 EXE。升级时请将整个 ZIP 解压到新目录。
桌面程序的 `--check-runtime` 在读取设置和启动界面前检查本包的目录与 Runner。
Runner 与 Agent 均支持 `--self-check`，运行过程中不发现设备、不连接模拟器、不发出输入。
两个程序都会从解法中的 `replay_mumu_script` 找到引用的录制，使用回放时的解析器检查
`resource/recordings/` 中的文件。缺失、无法解析或没有可回放手势时，自检失败。
Runner 检查模型文件、布局、卡牌、策略、解法、目录及 Interface，并由真实 MaaFramework
加载资源、注册动作。Agent 检查相同静态资源，并加载自己的原生服务库。两者都在内存中检查 PNG 读写。

`tools/smoke_release.py` 还会启动独立的 Agent 进程，通过本机 TCP 连接检查四个动作并断开，
再确认进程正常退出。离线画面测试用源码仓库中的[样本](../../../tests/fixtures/screens/README.md)
和解压目录中的 MaaFramework 原生库、模型、Pipeline 及游戏资源。样本不会进入 ZIP。
设置 `MAASVWB_CARD_PACK` 后，冒烟测试还会逐字节比对卡包。

`tools/setup_ocr.py` 按 SHA-256 校验模型、字典和说明文件，缓存命中后也会核验。
CI 设置 `MAASVWB_REQUIRE_OCR=1`，缺模型时测试失败。本地可先运行 `python tools/setup_ocr.py`
再执行 `python -m unittest discover -s tests -p test_game_screens.py -v`。

CI 在 Windows 上运行桌面进程测试；发布流水线在 Windows x64/ARM64 上运行最终归档冒烟。

发版前按[版本号与发版规则](./how_to_develop.md#版本号与发版规则)选择标签。发布工作流按事件的标签原名打包，并核对它指向检出的提交。`vX.Y.Z` 为正式版。
预发布后缀支持 `alpha`、`beta`、`rc`、`preview`、`dev`、`ci`，可带编号和点分隔的字母数字段。
其他格式在生成元数据时拒绝。手动选择分支时构建 `vX.Y.Z-ci.提交数.g短哈希`，不会创建 Release。

发布更新说明从当前提交最近的、已在 GitHub 发布的祖先版本起算。同一提交上的其他标签不作为起点。正式版只采用已发布的
正式 Release，预发布版也可采用已发布的预发布 Release；草稿、当前版本自身和其他分支
上的 Release 不作为起点。中间仅有 tag、没有成功发布 Release 的修改会合并到当前版本
说明中。首次发布包含全部历史；获取 Release 列表失败时终止生成，避免误用比较范围。

标签构建复用同一份 Release 列表，将符合上述条件的祖先版本正文与已校验的本版正文写入
`catalog/release_history.json`，两个架构共用。重启公告从安装包中读取版本号高于升级前版本、
不超过已安装版本的说明，按版本号从新到旧显示。下载前的更新页仍预览目标版本。

### 跨版本更新检查

从 v0.28.0 起，发行包的顶层文件、目录和必需文件遵守[更新目录清单](../../../tools/update_layout.json)。
桌面端在编译时嵌入这份清单，打包脚本也读取它。顶层目录固定为 `runtime`、`resource`、`catalog`、
`battle`、`cards`、`licenses` 和 `i18n`。新资源放入相应的现有目录，在
[归档脚本](../../../tools/archive_release.py)中明确允许其路径，并由新版自检验证。旧更新器要求的文件必须保留且非空。
当前安装目录由 `InstalledRequired` 单独识别。下载的 ZIP 不能改变更新器允许替换的范围。

准备好构建依赖和 OCR 模型后，可在仓库根目录单独运行本地检查。

```powershell
.\.venv\Scripts\python.exe tools/check_update_compatibility.py --local
```

[检查脚本](../../../tools/check_update_compatibility.py)从 Git 标签导出并编译 v0.28.0 和上一正式版的桌面项目。
本地使用当前提交可达的最高正式版标签，临时包的版本号用下一修订号加 `-ci.0`，只在 `build/` 下创建临时安装目录，
不清理已有的 `install/`，也不创建标签。发布工作流使用上一条已发布的正式版祖先，即使当前准备发布预览版也一样。
Windows x64 和 ARM64 分别检查从 Artifact 下载的最终 ZIP，包含该次发布的卡图和更新记录。

[测试程序](../../../tools/UpdateCompatibility/Program.cs)用独立的旧版目录样本和历史更新器检查选包、校验和解压，
实际运行候选包的桌面、Runner 和 Agent 离线自检。随后模拟重启失败，核对回滚，再完成替换并逐文件比对内容，
检查备份、配置、历史记录和自定义策略。测试不会启动交互窗口或连接游戏。

### 发布后更新桌面版本清单

主仓库的正式版和预发布版上传成功后，`install.yml` 的 `release_feed` 任务运行[清单生成脚本](../../../tools/update_release_feed.py)。它从已发布的 Release 中选出最高正式版。如果有版本号更高的预发布版，清单还会列出最高主、次、修订版本号下的候选版本，由桌面端比较后缀。每个候选版本都要有 x64 和 ARM64 两个 ZIP 的大小和 SHA-256。

任务首次运行时创建独立分支 `update-resources`，此后只快进更新 `version.json`，内容相同则跳过。桌面端优先通过 GitHub Raw 读取这份清单，超时或清单无效时再查询 Releases API。清单发布失败时，旧清单可能仍然有效。检查 Release 附件和分支写入权限后单独重跑 `release_feed`，无需重新打包。

本地回归使用临时 Git 仓库和模拟 HTTP 响应。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_update_release_feed.py -v
.\.dotnet\dotnet.exe run --project gui/MaaSVWB.Desktop.IntegrationTests -- . .\.venv\Scripts\python.exe --updates
```

### 发布后同步社区公告

安装包发布成功后，主仓库的 `install.yml` 还会独立同步社区公告。

- `release_discussion` 只为正式版在[更新公告](https://github.com/allenx555/MaaSVWB/discussions/categories/更新公告-announcements)创建关联讨论。已有讨论时重跑不会再发一篇。修改分类名称时请同步更新工作流的 `discussion_category_name`。
- `release_index` 在正式版、Beta 或 RC 发布后刷新[置顶公告 #5](https://github.com/allenx555/MaaSVWB/issues/5)。只显示版本号高于正式版的公开测试版。卡图资源、其他预发布版和分支构建都跳过。

维护者可随时编辑兼容提示和已知问题，请将人工内容放在 `<!-- maasvwb:releases:start -->` 与 `<!-- maasvwb:releases:end -->` 标记围成的区域之外。保留 `announcement` 标签。同步失败时，检查分类名、标签和标记，再单独重跑失败的任务，无需重新打包。

## 平台和性能检查

Windows 高清版、Steam 和 Epic 在 `resource/layouts/daily.json` 的基础上加载 `daily_pc.json` 的楼层和关卡区域。
必需区域缺失时停止。启动识别和任务执行复用同一窗口的 Tasker，重启游戏会重新绑定。
记牌器只在同一帧、识别区域和 OCR 配置兼容时复用回合候选，胜负和异常提示仍单独检查。

设置环境变量 `MAASVWB_CAPTURE_TIMING=1` 后，安卓独立显示屏路径每次成功截图都会发出
`capture_timing` 事件。三个数值依次记录活动与显示屏核验、ADB 截图传输、PNG 解码与输入区域检查的毫秒数。
默认关闭。计时不会省略输入前的显示屏和尺寸复查。

## 授权实机验收

无设备测试不能证明 OCR、坐标、动画等待或游戏内结算正确。涉及这些变化时，在用户
指定并授权的设备上执行对应流程；不将未执行项标记为通过。

1. 记录 commit、包版本、设备、游戏语言和 1280×720 分辨率。
2. 从列表执行一项相关盘面解法或教程，确认定位、操作和返回列表。
3. 若改动涉及地城，使用确认的牌组，覆盖换牌、目标选择、攻击和至少一次结算。
4. 在连接中及运行中分别停止一次，确认日志、界面状态和设备均停止操作；关闭 GUI
   后确认没有该次运行的 Runner 残留。
5. 若改动涉及记牌，展开手牌并等待确认，核对估计值、状态，以及停止后保留的结果。
6. 保存相关日志和必要截图，记录每项的预期、实际结果及未覆盖边界。

通过 MCP 调试单关时，按[失败定位与验收](./maasvwb-mcp.md#失败定位与验收)记录关卡 ID、起始步骤和第一个偏差。`completed_step` 只记录已完成检查的步骤，`returned_to_list` 只记录返回列表的结果。试做或从中途启动后，要验收整关仍需从列表完整复跑并核对通关状态。

每次只运行与改动相关的流程；发布前按发布范围补齐验收。构建成功、退出码 0 或
`--self-check` 成功都不替代这些实机结果。
