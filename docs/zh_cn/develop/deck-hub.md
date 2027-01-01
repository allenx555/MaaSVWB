# 维护牌组广场

[内置牌组库](../../../assets/decks/library.json)编译进桌面程序，源代码版和发行包都能离线使用。后续可独立发布单个库文件，无需重发主程序。浏览与操作见[使用说明](../../release/README.md#牌组广场)。

## 收稿

用户按[投稿说明](../../../CONTRIBUTING.md#投稿牌组)准备稿件。「我要投稿」在本地从分享文本提取长码，生成可供预览的 JSON。用户可复制给维护者，也可在浏览器中确认提交。[GitHub 投稿模板](../../../.github/ISSUE_TEMPLATE/cn-deck.yaml)合入默认分支后，网页表单才可用。客户端不保存 GitHub 凭据。

1. 核对公开授权、署名、出处和已验证区服，检查牌组在当前版本的赛制中是否可用。署名为空时使用“匿名”，不要用 GitHub 账号代填。清除个人信息、无关内容和未经核实的战绩。攻略是纯文本。
2. 先搜索同类牌表。客户端按基础卡牌 ID 和张数合并异画。重复牌表可以补充攻略。国服复制原始长码，国际服将包含原始长码的官网牌组详情链接[离线编码为二维码](../../../gui/MaaSVWB.Desktop/ViewModels/DeckQrCode.cs)，两者都保留异画编号和牌序。
3. 将审核过的稿件 JSON 保存为本地文件，不含 Markdown 代码围栏。只将审核后的牌组库纳入版本管理。勿提交原始投稿、截图、对局记录或本地配置。
4. 投稿中不能指定自动化策略、卡图路径、脚本或执行命令。“专属策略”由客户端核对本地地城策略的推荐长码和初始牌表得出。它不代表实机战斗验收。

## 准备新版

在仓库根目录使用 PowerShell。需要 .NET 10 SDK，默认优先使用仓库的 `.dotnet`，也可以传入 `-DotNet` 指定 SDK 可执行文件。**以最近发布的完整库为基线**，尚未独立发布时使用默认的内置库。一次准备多份稿件时，将上一步输出传给下一步的 `-Catalog`。

```powershell
# 首次收录，自动分配编号
./tools/prepare_deck.ps1 -Draft artifacts/submission.json -Output artifacts/review-1.json

# 读取上一步追加的编号，下一次修订保留旧版
$id = (Get-Content -Raw -Encoding UTF8 artifacts/review-1.json | ConvertFrom-Json).decks[-1].id
./tools/prepare_deck.ps1 -Catalog artifacts/review-1.json -Draft artifacts/revised.json -Id $id -Changes '换两张低费随从' -Output artifacts/review-2.json
```

[准备脚本](../../../tools/prepare_deck.ps1)只生成新文件，已有输出不会被覆盖。默认按社区稿收录。维护者自建牌组可直接在投稿窗口点“复制投稿内容”，保存为 JSON 后在上面的命令中加 `-AsMaintainer`，无需发 Issue。精选加 `-Featured`。下架过最大编号时，用 `-Id` 显式选择未使用过的编号。

也可直接编辑 JSON。库内有 `schema`、递增的 `version` 和 `decks`。每个公开版本有独立的 `id`、`revision`、`updated`（YYYY-MM-DD）和投稿字段。同一牌组保留固定 `SV-` 编号，每次换牌新增一项并递增修订号。最新修订的 `updated` 决定默认顺序，同一天按编号数值从大到小排列。完全下架时删除全部修订，不要复用已分配的编号。修正错误时递增库版本，不能用旧文件回退用户缓存。

赛制（指定、无限制）和职业由长码的前两段确定，也是仅有的两个下拉筛选条件。可选的 `style` 只允许快攻、中速、变速、组合技、控制。`region` 记录已验证的区服，可填“国服”“国际服”“双服”或“未核实”。只有实际在两个区服导入并核对过牌表时才填“双服”。

维护者可在每次收录或修订时加 `-SourceTag '超凡'` 或 `-SourceTag 'AI 竞技场'`。该参数写入可选的 `source_tag`，省略时不显示来源标签。来源与风格可以同时显示，支持搜索和分享。竞技场牌表请在 `credit` 中记录赛季、采集时间、参赛 AI 和出处。同一牌表有多位使用者时合并署名。

## 每日更新 AI 竞技场牌组

[Update AI arena decks](../../../.github/workflows/arena-decks.yml) 在 `allenx555/MaaSVWB` 的 `main` 分支上按北京时间每天 09:00 触发，GitHub 排队时可能延后。维护者也可在 Actions 里选择这个工作流，点 **Run workflow** 并选 `main`。手动触发同样会更新线上库。两种触发共用一个队列。

1. [更新脚本](../../../tools/arena_deck_feed.py)从 Git 读取 `deck-resources` 当前提交中的完整库，按内置库和资源分支全部历史快照中的最大编号继续分配，避免复用已下架的编号。首次运行还没有资源分支和牌组标签时，从内置库开始。分支历史不完整或快照读取失败时停止。
2. [采集脚本](../../../tools/prepare_arena_decks.py)只请求一次 [SV AiRENA 参赛 AI 榜](https://sv-ai-arena.dev/leaderboard)的当季前 20 名。同牌表合并署名，按赛制、职业、基础卡 ID 和张数与所有历史修订去重。保留已收录的内容和来源，只追加新牌组，区服标为“未核实”。
3. 脚本核对赛季、排名、两份卡牌明细、40 张牌、同卡上限、职业和指定卡池，再调用桌面校验器核对完整库。榜单受限、缺名次、卡池过期或任何校验失败时均不推送。
4. 首次成功时建立资源分支，之后仅在有新增时递增库版本并提交。每次只推送 `deck-resources` 上的 `library.json`。若期间有其他人更新了分支，Git 会拒绝这次推送，重新运行即可按新基线生成。每日任务不修改 `main` 的内置库，不创建标签。需要正式标签时走下方手动发布流程。

打开牌组广场会检查线上库，也可点“检查更新”。可直接下载[最新完整库](https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/deck-resources/library.json)。有推送的运行还会在 Actions 页面提供 `arena-decks-版本号` 附件，保留 14 天。附件只包含 `library.json`。原始响应和本地审核清单不上传。

榜单来自非官方模拟器，不能据此确认游戏内导入或实战效果。[站点说明](https://sv-ai-arena.dev/about)请使用者避免再分发公开数据、销售和过量自动抓取。公开库包含整理后的牌表、署名和出处。维护者应确认使用许可，必要时可在 Actions 中停用该工作流。

### 本地准备与回放

在仓库根目录使用项目 Python 和 .NET 10 SDK。默认读取[指定卡池](../../../tools/arena_card_pool.json)和[卡牌索引](../../../assets/cards/index.json)，无需外部 CSV。本地命令只生成候选文件，不修改正式库、客户端缓存或 Git。

```powershell
# 首次使用或项目依赖变化时还原校验器依赖
./.dotnet/dotnet.exe restore gui/MaaSVWB.Desktop.IntegrationTests

# 手动运行一次
./.venv/Scripts/python.exe -X utf8 tools/prepare_arena_decks.py
```

按北京时间在 `artifacts/arena-decks/YYYY-MM-DD/` 保存两个文件。同一天成功生成后，再次运行默认命令会直接跳过联网。

- `review.txt` 列出赛季、采集时间、基线版本、每一名的 AI、作者、链接、牌组编号和修订号。先核对标为“新增”的行。候选名称按职业和代表卡生成，区服填“未核实”。署名过长时以清单为准。
- `library.json` 是通过桌面校验的完整候选库。本地采集默认从 `deck-resources` 下载基线，返回 404 时使用内置库。可用 `--catalog` 指定本地完整基线。无新增时逐字节保留基线。本地命令只读取单份基线，若历史最大编号已下架，请用 `--highest-used 49` 指定已分配到 `SV-0049`，下一副新牌组将从 `SV-0050` 或更高编号开始。

已有本地榜单 JSON 时可离线回放。默认使用内置库，以文件修改时间记录回放样本时间，必须指定独立的新目录。

```powershell
./.venv/Scripts/python.exe -X utf8 tools/prepare_arena_decks.py --snapshot artifacts/leaderboard.json --output artifacts/arena-decks/replay
```

### 换季或更新卡牌索引

当前支持 S11。先核对[采集脚本](../../../tools/prepare_arena_decks.py)中的 `SEASON` 和 `ROTATION`，再用生成当前卡牌索引时使用的 `decoded/card_variants.csv` 重建指定卡池。命令核对 CSV 的 SHA-256，只保存赛季、快照信息及合法基础卡的短码和职业。将更新后的卡池与索引和脚本一起提交。换季前后的榜单不能混用。

```powershell
./.venv/Scripts/python.exe -X utf8 tools/prepare_arena_decks.py --write-pool --variants ../SVWBData-dev/snapshots/2026-12-27_11.11.0/decoded/card_variants.csv
```

### Windows 每日运行（可选，仅本地审核）

手动验证成功后，如需启用，再执行以下命令。示例按这台电脑的本地时间每天 09:00 运行，使用当前登录用户。电脑错过触发时间后会在可用时补跑。仅运行 Python 脚本不会注册任务。

```powershell
$root = (Get-Location).Path
$python = (Resolve-Path -LiteralPath './.venv/Scripts/python.exe').Path
$action = New-ScheduledTaskAction -Execute $python -Argument '-X utf8 tools/prepare_arena_decks.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At '09:00'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName 'MaaSVWB-ArenaDeckReview' -Action $action -Trigger $trigger -Settings $settings -RunLevel Limited
```

可用 `Get-ScheduledTaskInfo -TaskName 'MaaSVWB-ArenaDeckReview'` 查看上次退出码，或用 `Disable-ScheduledTask -TaskName 'MaaSVWB-ArenaDeckReview'` 停用。

## 校验与发布

```powershell
# 默认只校验内置牌组库
./tools/publish_decks.ps1

# 将候选版本与上一个版本比较，不对外发布
./tools/publish_decks.ps1 -Catalog artifacts/review-2.json -Previous artifacts/review-1.json
```

[校验器](../../../gui/MaaSVWB.Desktop/Services/DeckCatalog.cs)与桌面端共用，检查文件大小、字段、重复编号、重复牌表、40 张长码、卡牌索引和同卡三张上限。赛制合法性、实际导入和战斗表现由维护者另行核实。可用“导入牌组库”在测试配置下检查更高版本的候选库。导入成功会写入该用户的公共牌组缓存。

首次独立发布可以直接使用内置库。发布其他内容时，候选库的版本号必须高于内置库，已收录的修订号须保留原长码。即使没有传入 `-Previous`，校验器也会核对内置库。首次发布前若直接编辑了内置库，发布脚本还会与当前 Git 提交中的版本比较。后续发布会额外核对上一次线上版本。

手动发布会创建 `decks-版本号` 标签。请使用高于线上库的版本，按[发标签前的本地 CI](./testing.md#发标签前的本地-ci)在干净的源码工作区运行 `./tools/test.ps1 -TagCI`，再用上述命令单独校验待发布快照。全部通过并决定对外发布后，才使用以下命令。

```powershell
./tools/publish_decks.ps1 -Catalog artifacts/review-2.json -Publish
```

[发布脚本](../../../tools/publish_decks.ps1)核对 origin 和远端版本，使用独立临时 Git 索引原子推送 `deck-resources` 分支与新标签 `decks-版本号`。分支只含 `library.json`，无需合并到 main。要让下次主程序打包也包含新库，将审核后的同一文件同步到 `assets/decks/library.json`。线上更新入口固定在该资源分支，下载上限 2 MiB，不跟随重定向。校验后原子替换缓存，缓存损坏或新版与当前卡牌索引不兼容时保留可用版本。

公开缓存位于 `%LOCALAPPDATA%\MaaSVWB\card-resources\deck-hub\library.json`。不同配置共享这一份缓存。若当前配置的卡牌索引较旧，客户端会暂时显示内置库，并保留磁盘上的新版及其修订记录。[收藏和本地副本](./tracker.md#配置与对局记录)按记牌器配置保存，两者都不会上传。

客户端会下载并校验完整牌组库，只有更高版本才会替换当前库。验证首次在线更新时，使用内置库版本较低、没有新版缓存的独立测试环境。点“检查更新”，核对新版本和牌表后断网重启，确认仍可浏览和复制。

## 针对性回归

```powershell
./.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -p test_prepare_arena_decks.py -v
./.dotnet/dotnet.exe build gui/MaaSVWB.Desktop/MaaSVWB.Desktop.csproj
./.dotnet/dotnet.exe run --project gui/MaaSVWB.Desktop.IntegrationTests -- $PWD.Path "$PWD/.venv/Scripts/python.exe" --tracker
./.dotnet/dotnet.exe run --project gui/MaaSVWB.Desktop.IntegrationTests -- $PWD.Path "$PWD/.venv/Scripts/python.exe" --dungeon
```

[广场用例](../../../gui/MaaSVWB.Desktop.IntegrationTests/DeckHubTests.cs)使用独立临时目录和模拟 HTTP 响应。不会打开网页、提交 Issue 或连接游戏。
