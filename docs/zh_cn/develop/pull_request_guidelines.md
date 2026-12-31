# PR 规范

## 基本要求

- 一个 PR 只处理一个明确主题；
- 说明改动原因、影响范围和验证结果；
- 不提交本地配置、日志、调试截图、OCR 模型和构建产物；
- 使用 AI 辅助时，提交者仍需理解并负责最终改动。

## 分支

分支沿用下方提交类型，格式为 `type/short-description`。例如 `feat/puzzle-replay`、
`fix/turn-detection`、`doc/video-authoring`。文档分支和提交都用单数 `doc`。

## Commit 规范

PR 标题、提交标题和压缩合并（Squash）后的标题使用 `type: summary`。沿用仓库的英文标题习惯，
采用 [Conventional Commits](https://www.conventionalcommits.org/zh-hans/v1.0.0/)
的结构，文档类统一用单数 `doc:`。

- 类型小写，冒号后一个空格。摘要用英文动词原形开头，首词小写，末尾不加句号。
- 默认省略作用域。模块名有助于定位时可写成 `fix(tracker): ...`。依赖更新用 `chore(deps):`。
- 写明对象和结果，让读者只看标题就能理解变化。例如用
  `fix: resume dungeon battles after reconnecting` 代替 `fix: fix cannot continue game`。
- 一个提交解决一个问题。配套测试、说明和生成文件随主改动一起提交，能独立回退的改动分开提交。

### 如何选类型

| 类型 | 适用范围 | 标题示例 |
| --- | --- | --- |
| `feat` | 新增可运行的解法、教程、动作或功能 | `feat: add two midrange Nightmare puzzle solutions` |
| `fix` | 修复已有行为、识别、解法或打包错误 | `fix: verify turn transitions before playing cards` |
| `doc` | 文档、进度清单、AI 指引及其配套示例 | `doc: update puzzle authoring guidance for GPT-6.3` |
| `refactor` | 保持外部行为不变的结构调整 | `refactor: extract the dungeon battle runner` |
| `perf` | 性能优化，正文说明测量条件和结果 | `perf: reuse OCR results within a frame` |
| `test` | 单独补充测试或测试数据 | `test: cover cancellation during runner shutdown` |
| `style` | 仅格式、排版等无行为变化的修改 | `style: normalize Python import order` |
| `ci` | 持续集成和发布工作流 | `ci: avoid duplicate checks on pull requests` |
| `chore` | 日常维护、依赖或上游文件同步 | `chore(deps): update MaaFramework schemas` |
| `revert` | 撤销已有提交，正文注明原提交号和原因 | `revert: restore the previous hand layout` |

按主要交付结果选类型。新增关卡并同步进度表用 `feat:`，修正已有解法漏掉的进化步骤用
`fix:`，只更新进度表用 `doc:`。不要把所有 JSON 修改都归为维护类。

### 正文与发布说明

标题足够说明改动时可省略正文。需要交代原因、兼容性或验证边界时，空一行写正文。
不兼容改动在冒号前加 `!`，并在末尾用 `BREAKING CHANGE:` 说明如何迁移。
以下为格式示例。

```text
feat(solution)!: require explicit targets for selection actions

Implicit targets can select the wrong follower after a board change.

BREAKING CHANGE: Add a target to every select_target step before loading old solutions.
```

主程序的[中文更新摘要](./how_to_develop.md#主程序标签说明)写在版本标签的附注中。
摘要下方的详细变更按 [git-cliff 配置](../../../.github/cliff.toml) 分组展示英文提交标题。
文档提交统一写 `doc:`。发布脚本兼容历史写法。
仅对无需进入发布说明的自动同步等维护提交，在正文单独一行写 `[skip changelog]`。

## 合并与检查

外部贡献从 Fork 向 `main` 提交 PR。一个 PR 只保留一个主题，合并时使用 PR 标题进行
Squash。可以在同一分支追加修复提交，自动标题检查只检查 PR 标题，不要求重写中间提交。

- **PR Title** 校验上表的类型、可选小写作用域、可选 `!`、冒号空格和英文摘要格式。
  请用小写英文动词开头并写清改动对象，末尾不加句号。修改标题后会重新检查。
- **CI Required** 汇总文件检查及本次改动需要的 Windows 测试。失败、取消或意外跳过时
  请查看对应任务。首次外部贡献可能需要维护者批准运行 Actions。
- 合并前请解决讨论并取得代码所有者批准。追加代码后需要重新审阅。
  维护者可直接推送常规改动到 `main`。不要强制推送、删除受保护分支或移动已有版本标签。

## PR 描述

至少包含：

- 关联 Issue 或需求来源；
- 2～5 条变更摘要；
- 实际执行过的验证命令及结果；
- 涉及 GUI 或识别行为时的截图、日志或复现步骤。

## 提交前检查

- [ ] 已按[本地验证范围](./testing.md#本地运行)完成最小回归测试和必要检查；
- [ ] 修改 Pipeline 或接口配置时，`npx @nekosu/maa-tools check` 通过；
- [ ] 修改 GUI 时，Avalonia 构建通过；
- [ ] 修改目录或解法后，`assets/interface.json` 已重新生成；
- [ ] 修改真实操作流程后，已说明授权设备、客户端和实测结果，或在草稿中标明待验项；
- [ ] 没有混入 `debug/`、`install/`、模型或本机配置。

截图和诊断材料请按[贡献指南](../../../CONTRIBUTING.md)脱敏。

坐标和 ROI 统一以横屏 1280×720 为基准。关卡解法优先使用 `play_card`、`attack`、
`select_target` 等语义动作；原始坐标应保留在布局或必要的底层后备步骤中。
