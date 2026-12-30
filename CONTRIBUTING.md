# 参与 MaaSVWB

欢迎反馈问题、[投稿牌组](#投稿牌组)、补充关卡或提交代码。使用中英文均可。提交前请先搜索[已有议题](https://github.com/allenx555/MaaSVWB/issues?q=is%3Aissue)和 [PR](https://github.com/allenx555/MaaSVWB/pulls?q=is%3Apr)。

## 反馈问题

先看[提问指南](https://github.com/allenx555/MaaSVWB/issues/3)、[使用说明](./docs/release/README.md)和[已知问题](https://github.com/allenx555/MaaSVWB/issues/5)。向社区提问请用[使用提问](https://github.com/allenx555/MaaSVWB/discussions/categories/使用提问-q-a)，解决后可以标记答案。新想法先到[功能建议](https://github.com/allenx555/MaaSVWB/discussions/categories/功能建议-ideas)说明场景，也可以在原帖投票或补充细节。

需要跟踪具体改动时，使用[新建议题](https://github.com/allenx555/MaaSVWB/issues/new/choose)。每条议题只跟踪一个问题。

| 表单 | 类型 | 请提供的信息 |
| --- | --- | --- |
| Bug 反馈 | Bug | 版本、客户端、功能、复现步骤、预期与实际结果。回归问题请尽量补充最后正常的版本。 |
| 解谜与教程 | Bug | 关卡名称或 ID、出错步骤、盘面状态，以及是否能返回关卡列表。 |
| 功能需求 | Feature | 指向原讨论，说明已明确的需求、使用场景和预期结果。 |
| 开发任务 | Task | 维护、重构或测试的目标、范围和验收条件。 |

维护者确认范围后，为开放的议题添加 `status: confirmed` 标签，GitHub 会将它自动加入[开发看板](https://github.com/users/allenx555/projects/1)。可从[路线图](https://github.com/allenx555/MaaSVWB/issues/4)查看待排期、审查中和已发布的工作。计划纳入某个版本时，再关联[里程碑](https://github.com/allenx555/MaaSVWB/milestones)。提交建议或获得投票不会自动安排发版。

标题尽量写清客户端、场景和现象，例如「Steam 完成善恶的抉择后停在结算页」。出现相同问题时，在原议题补充版本和复现条件即可。标记为 `status: needs-info` 后可编辑原文补齐信息。

**公开前请检查附件。** 可按用户手册[导出可分享诊断报告](./docs/release/README.md#问题反馈)。无法启动时请直接描述报错。不要公开原始日志、截图压缩包、配置文件、账号、令牌或个人路径。必要截图请先遮挡敏感信息。安全问题按[私下报告流程](./SECURITY.md)处理。

## 投稿牌组

在[牌组广场](./docs/release/README.md#牌组广场)点「我要投稿」，或在「记牌器 → 牌组管理」选中已保存的牌组，点「投稿」。投稿无需提交代码或创建 PR。

1. 填写牌组名称、完整的 40 张牌组长码和简介。赛制和职业由长码识别。风格可留空，或从快攻、中速、变速、组合技、控制中选一项。
2. 只标记实际验证过的区服。可补充起手留牌、对局思路和替换建议。整理他人构筑时请注明原作者和出处，确认有权公开分享。修订牌表或补充攻略时，请在出处中写明原编号（如 `SV-0001`）和改动。
3. 核对预览并勾选发布确认，点「复制投稿内容」交给维护者，或点「打开 GitHub 投稿」并在网页确认提交。也可直接填写[牌组投稿表单](https://github.com/allenx555/MaaSVWB/issues/new?template=cn-deck.yaml)。

牌组署名可留空。通过 GitHub 投稿时，Issue 和提交账号会公开。维护者核对授权、查重并审核牌表和攻略，收录后随[牌组库更新](./docs/zh_cn/develop/deck-hub.md#校验与发布)提供给用户。

## 补充关卡

先查[关卡进度](./docs/zh_cn/solution-status.md)，确认关卡名称、系列和 ID。已有解法运行失败时，可在[议题表单](https://github.com/allenx555/MaaSVWB/issues/new/choose)中选“解谜与教程反馈（中文）”。补充或修正解法时，请按[添加解法](./docs/zh_cn/develop/how_to_develop.md#添加解法)操作，并在 PR 中说明做过的检查和实测客户端。

可选用 [MaaSVWB MCP](./docs/zh_cn/develop/maasvwb-mcp.md) 离线校验单关，或在授权设备上定位失败步骤。反馈时请写明从列表开始还是从中途调试、最后完成的步骤和首个偏差。请勿直接上传 `artifacts/maasvwb-mcp/` 下的原始截图或运行记录。

## 提交改动

1. 可从[开发与验收清单](./TODO.md)中选择任务。外部贡献请 Fork 后从最新 `main` 创建分支，例如 `fix/stop-tracker`。较大的新功能建议先开议题确认方向。
2. 一个 PR 解决一个问题。按[开发指南](./docs/zh_cn/develop/how_to_develop.md)准备环境，按[本地验证范围](./docs/zh_cn/develop/testing.md#本地运行)执行相关检查。
3. 向 `main` 提交 PR。按 [PR 规范](./docs/zh_cn/develop/pull_request_guidelines.md)填写英文标题，说明影响、验证结果和未覆盖范围。涉及关卡时请给出关卡 ID。尚待实机验证的改动可以先开草稿。
4. 对照检查结果更新同一个分支，在讨论中说明修复或保留现状的理由。维护者审阅后通过 Squash 合并。[版本标签和资源分支](./docs/zh_cn/develop/how_to_develop.md#发布节奏)（`card-resources`、`deck-resources`）由维护者发布。

欢迎使用 AI 辅助。提交者需要理解并能解释改动、核实复现和测试结论，并对提交的代码和文字负责。

## English

To [submit a deck](https://github.com/allenx555/MaaSVWB/issues/new?template=cn-deck.yaml), include its name, full 40-card deck code, a short description and any source credits. For revisions, include the original `SV-` number. GitHub issues show your account even if you leave the deck author blank.

Ask a [usage question](https://github.com/allenx555/MaaSVWB/discussions/categories/使用提问-q-a) or [discuss an idea](https://github.com/allenx555/MaaSVWB/discussions/categories/功能建议-ideas) first. Use the [issue forms](https://github.com/allenx555/MaaSVWB/issues/new/choose) for one problem at a time. Include the client, version and steps to reproduce. Share only a reviewed diagnostic report or redacted screenshots. [Report security issues privately](./SECURITY.md).

Fork from `main`, use a focused branch such as `fix/stop-tracker` and open a PR against `main`. Use an English title such as `fix: stop tracking when the game closes`. Include your test commands, results and anything you could not verify on a device. Review all AI-assisted work yourself. Maintainers squash approved changes.
