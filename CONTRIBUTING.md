# 参与 MaaSVWB

欢迎反馈问题、补充关卡或提交代码。使用中英文均可。提交前请先搜索[已有议题](https://github.com/allenx555/MaaSVWB/issues?q=is%3Aissue)和 [PR](https://github.com/allenx555/MaaSVWB/pulls?q=is%3Apr)。

## 反馈问题

先看[使用说明](./docs/release/README.md)并搜索已有讨论。向社区提问请用[使用提问](https://github.com/allenx555/MaaSVWB/discussions/categories/使用提问-q-a)，解决后可以标记答案。新想法先到[功能建议](https://github.com/allenx555/MaaSVWB/discussions/categories/功能建议-ideas)说明场景，也可以在原帖投票或补充细节。

需要跟踪具体改动时，使用[新建议题](https://github.com/allenx555/MaaSVWB/issues/new/choose)。每条议题只跟踪一个问题。

| 表单 | 类型 | 请提供的信息 |
| --- | --- | --- |
| Bug 反馈 | Bug | 版本、客户端、功能、复现步骤、预期与实际结果。回归问题请尽量补充最后正常的版本。 |
| 解谜与教程 | Bug | 关卡名称或 ID、出错步骤、盘面状态，以及是否能返回关卡列表。 |
| 功能需求 | Feature | 指向原讨论，说明已明确的需求、使用场景和预期结果。 |
| 开发任务 | Task | 维护、重构或测试的目标、范围和验收条件。 |

维护者确认范围后将工作加入[开发看板](https://github.com/users/allenx555/projects/1)。计划纳入某个版本时，再关联[里程碑](https://github.com/allenx555/MaaSVWB/milestones)。提交建议或获得投票不会自动安排发版。

标题尽量写清客户端、场景和现象，例如「Steam 完成善恶的抉择后停在结算页」。出现相同问题时，在原议题补充版本和复现条件即可。标记为 `status: needs-info` 后可编辑原文补齐信息。

**公开前请检查附件。** 可按用户手册[导出可分享诊断报告](./docs/release/README.md#问题反馈)。无法启动时请直接描述报错。不要公开原始日志、截图压缩包、配置文件、账号、令牌或个人路径。必要截图请先遮挡敏感信息。安全问题按[私下报告流程](./SECURITY.md)处理。

## 补充关卡

先查[关卡进度](./docs/zh_cn/solution-status.md)，确认关卡名称、系列和 ID。已有解法运行失败时，可在[议题表单](https://github.com/allenx555/MaaSVWB/issues/new/choose)中选“解谜与教程反馈（中文）”。补充或修正解法时，请按[添加解法](./docs/zh_cn/develop/how_to_develop.md#添加解法)操作，并在 PR 中说明做过的检查和实测客户端。

## 提交改动

1. 可从[开发与验收清单](./TODO.md)中选择任务。外部贡献请 Fork 后从最新 `main` 创建分支，例如 `fix/stop-tracker`。较大的新功能建议先开议题确认方向。
2. 一个 PR 解决一个问题。按[开发指南](./docs/zh_cn/develop/how_to_develop.md)准备环境，按[本地验证范围](./docs/zh_cn/develop/testing.md#本地运行)执行相关检查。
3. 向 `main` 提交 PR。按 [PR 规范](./docs/zh_cn/develop/pull_request_guidelines.md)填写英文标题，说明影响、验证结果和未覆盖范围。涉及关卡时请给出关卡 ID。尚待实机验证的改动可以先开草稿。
4. 对照检查结果更新同一个分支，在讨论中说明修复或保留现状的理由。维护者审阅后通过 Squash 合并。版本标签与 `card-resources` 分支由维护者发布。

欢迎使用 AI 辅助。提交者需要理解并能解释改动、核实复现和测试结论，并对提交的代码和文字负责。

## English

Ask a [usage question](https://github.com/allenx555/MaaSVWB/discussions/categories/使用提问-q-a) or [discuss an idea](https://github.com/allenx555/MaaSVWB/discussions/categories/功能建议-ideas) first. Use the [issue forms](https://github.com/allenx555/MaaSVWB/issues/new/choose) for one problem at a time. Include the client, version and steps to reproduce. Share only a reviewed diagnostic report or redacted screenshots. [Report security issues privately](./SECURITY.md).

Fork from `main`, use a focused branch such as `fix/stop-tracker` and open a PR against `main`. Use an English title such as `fix: stop tracking when the game closes`. Include your test commands, results and anything you could not verify on a device. Review all AI-assisted work yourself. Maintainers squash approved changes.
