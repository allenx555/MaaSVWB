# 关卡解法进度列表

更新于 2027-01-01。仓库目录共 **140** 关，已有正式解法 **140** 关，待制作 **0** 关。

[实机验证范围](#实机验证范围) · [常规盘面](#盘面解谜) · [独立解谜](#独立解谜) · [对战教程](#对战教程) · [如何贡献解法](./develop/how_to_develop.md#添加解法)

| 入口 | 总数 | 已完成 | 未完成 |
| --- | ---: | ---: | ---: |
| 盘面解谜 · 指定系列 | 36 | 36 | 0 |
| 盘面解谜 · 无限制 | 35 | 35 | 0 |
| 独立的“解谜”页 | 7 | 7 | 0 |
| 对战教程 | 62 | 62 | 0 |

“已完成”表示 [正式解法目录](../../assets/resource/solutions/) 中已有对应的 JSON。草稿、游戏账号的通关记录和各平台实测结果单独记录。

[解密目录](../../assets/catalog/puzzle_catalog.json)按国服 11.11.0 的两个页签整理，共 78 关。[对战教程目录](../../assets/catalog/tutorial_catalog.json)按同版本菜单分为基础系列 16 关、指定系列 32 关和无限制 14 关。地城试炼使用[对战策略](./battle-profile.md)，单独维护。

## 实机验证范围

下表按客户端累计记录从列表进入、通关并返回列表的关卡。单关实测不代表整批连续运行，也不代表每次修改后都已重跑全部关卡。

| 平台 | 内容 | 已验证的范围 |
| --- | --- | --- |
| 国服安卓（MuMu） | 盘面解密 | 2026-12-28 在国服 11.11.0（206）、简体中文 1280×720 下完成 **78/78** 关。常规盘面 71 关均出现首通奖励。独立解谜 7 关按返回列表后的完成数核对，未出现奖励弹窗。 |
| 国际服 Steam 简体中文版 | 盘面解密 | 已验证 **10/78** 关：指定系列 4 关、无限制 3 关、独立解谜 3 关。2026-12-30 抽测 9 关，此前已通过“善恶的抉择”。详见下方“实测”列。 |
| 国服安卓（MuMu） | 对战教程 | 已独立完成 **62/62** 关，具体关卡见[对战教程](#对战教程)的“实测”列。 |
| 国际服 Steam 简体中文版 | 对战教程 | 已独立完成 **62/62** 关，具体关卡见[对战教程](#对战教程)的“实测”列。 |

2026-12-30，安卓复验「守护主教」「人偶超越者」「中速梦魇」时，进入自由操作后手牌仍收在右下角。程序识别到手牌收拢，先展开再出牌，三关均已通关并返回列表。另用安卓和 Steam 的成功日志离线核对了 38 关的 54 个出牌步骤，未在调整后逐关重跑。

2027-01-01，国际服 Steam 简体中文版在以下三组对战设置下复验通关并返回列表。三关均已计入上表。罗德欧主教和「有钱能使噩梦醒」从初始盘面开始，护符主教②从关卡列表开始。

| 关卡 | 显示卡牌信息窗口 | 选择 | 启动前确认 | 实测操作 |
| --- | --- | --- | --- | --- |
| 熟练运用罗德欧主教吧！ | 单击右键 | 拖动 | 开 | 启动护符时确认一次，弹窗消失后选目标 |
| 熟练运用护符主教吧！ | 单击滚轮 | 拖动·单击 | 关 | 无弹窗时直接选目标，进化并攻击 |
| 有钱能使噩梦醒 | 单击滚轮 | 单击 | 关 | 展开手牌后重新选牌、融合、超进化和攻击。此关没有启动护符的步骤 |

国际服 Epic 简体中文版于 2026-12-31 实测了启动至标题页、窗口匹配和只读 OCR，尚未实测解密或教程关卡。Steam 的通关数据单独统计。

国服高清版的登录、菜单导航和各 Windows 客户端的日常验收进度见 [Windows 客户端实测](./windows-hd.md#实机验证范围)。执行步骤见用户手册中的[盘面解密](../release/README.md#盘面解密)和[对战教程](../release/README.md#对战教程)。

## 盘面解谜

常规盘面共 71 关。中速梦魇和奥义已移至无限制，保留原有的 `spec_` ID。
指定系列的中速梦魇②与无限制的中速梦魇共用两道题名，选择时请核对系列和分组。

### 已完成（71）

| 系列 | 分组 | 关卡 | ID | 解法 | 实测 |
| --- | --- | --- | --- | --- | --- |
| 指定系列 | 基本能力① | 同时学习【守护】【突进】【疾驰】吧！ | `puzzle_001` | [JSON](../../assets/resource/solutions/puzzle_001.json) | 安卓 |
| 指定系列 | 基本能力① | 同时学习【入场曲】【进化时】吧！ | `spec_basic_1_01` | [JSON](../../assets/resource/solutions/spec_basic_1_01.json) | 安卓 |
| 指定系列 | 基本能力① | 学习【超进化时】吧！ | `spec_basic_1_02` | [JSON](../../assets/resource/solutions/spec_basic_1_02.json) | 安卓 |
| 指定系列 | 基本能力① | 学习【谢幕曲】吧！ | `spec_basic_1_03` | [JSON](../../assets/resource/solutions/spec_basic_1_03.json) | 安卓 |
| 指定系列 | 基本能力① | 同时学习【爆能强化】【模式】吧！ | `spec_basic_1_04` | [JSON](../../assets/resource/solutions/spec_basic_1_04.json) | 安卓 |
| 指定系列 | 基本能力② | 学习【毁灭】吧！ | `spec_basic_2_01` | [JSON](../../assets/resource/solutions/spec_basic_2_01.json) | 安卓 |
| 指定系列 | 基本能力② | 学习应对【潜行】的方法吧！ | `spec_basic_2_02` | [JSON](../../assets/resource/solutions/spec_basic_2_02.json) | 安卓 |
| 指定系列 | 基本能力② | 学习应对【威慑】的方法吧！ | `spec_basic_2_03` | [JSON](../../assets/resource/solutions/spec_basic_2_03.json) | 安卓 |
| 指定系列 | 基本能力② | 学习应对【灵气】的方法吧！ | `spec_basic_2_04` | [JSON](../../assets/resource/solutions/spec_basic_2_04.json) | 安卓 |
| 指定系列 | 基本能力② | 学习应对【屏障】的方法吧！ | `spec_basic_2_05` | [JSON](../../assets/resource/solutions/spec_basic_2_05.json) | 安卓 |
| 指定系列 | 中速梦魇② | 学习中速梦魇吧！ | `spec_midrange_nightmare_2_01` | [JSON](../../assets/resource/solutions/spec_midrange_nightmare_2_01.json) | 安卓 |
| 指定系列 | 中速梦魇② | 熟练运用中速梦魇吧！ | `spec_midrange_nightmare_2_02` | [JSON](../../assets/resource/solutions/spec_midrange_nightmare_2_02.json) | 安卓 |
| 指定系列 | 证据皇家护卫 | 学习证据皇家护卫吧！ | `spec_evidence_royal_01` | [JSON](../../assets/resource/solutions/spec_evidence_royal_01.json) | 安卓 |
| 指定系列 | 证据皇家护卫 | 熟练运用证据皇家护卫吧！ | `spec_evidence_royal_02` | [JSON](../../assets/resource/solutions/spec_evidence_royal_02.json) | 安卓 |
| 指定系列 | 巴巴洛丝皇家护卫 | 学习巴巴洛丝皇家护卫吧！ | `spec_barbaros_01` | [JSON](../../assets/resource/solutions/spec_barbaros_01.json) | 安卓 |
| 指定系列 | 巴巴洛丝皇家护卫 | 熟练运用巴巴洛丝皇家护卫吧！ | `spec_barbaros_02` | [JSON](../../assets/resource/solutions/spec_barbaros_02.json) | 安卓 |
| 指定系列 | 护符主教② | 学习护符主教吧！ | `spec_amulet_bishop_2_01` | [JSON](../../assets/resource/solutions/spec_amulet_bishop_2_01.json) | 安卓 |
| 指定系列 | 护符主教② | 熟练运用护符主教吧！ | `spec_amulet_bishop_2_02` | [JSON](../../assets/resource/solutions/spec_amulet_bishop_2_02.json) | 安卓、Steam |
| 指定系列 | 卡特斯罗特超越者 | 学习卡特斯罗特超越者吧！ | `spec_castorotte_01` | [JSON](../../assets/resource/solutions/spec_castorotte_01.json) | 安卓 |
| 指定系列 | 卡特斯罗特超越者 | 熟练运用卡特斯罗特超越者吧！ | `spec_castorotte_02` | [JSON](../../assets/resource/solutions/spec_castorotte_02.json) | 安卓 |
| 指定系列 | 增益精灵 | 学习增益精灵吧！ | `spec_buff_elf_01` | [JSON](../../assets/resource/solutions/spec_buff_elf_01.json) | 安卓 |
| 指定系列 | 增益精灵 | 熟练运用增益精灵吧！ | `spec_buff_elf_02` | [JSON](../../assets/resource/solutions/spec_buff_elf_02.json) | 安卓 |
| 指定系列 | 协作② | 学习【协作】吧！ | `spec_collaboration_2_01` | [JSON](../../assets/resource/solutions/spec_collaboration_2_01.json) | 安卓 |
| 指定系列 | 协作② | 熟练运用【协作】吧！ | `spec_collaboration_2_02` | [JSON](../../assets/resource/solutions/spec_collaboration_2_02.json) | 安卓 |
| 指定系列 | 进化主教 | 学习进化主教吧！ | `spec_evolve_bishop_01` | [JSON](../../assets/resource/solutions/spec_evolve_bishop_01.json) | 安卓 |
| 指定系列 | 进化主教 | 熟练运用进化主教吧！ | `spec_evolve_bishop_02` | [JSON](../../assets/resource/solutions/spec_evolve_bishop_02.json) | 安卓 |
| 指定系列 | 协作① | 学习【协作】吧！ | `spec_collaboration_1_01` | [JSON](../../assets/resource/solutions/spec_collaboration_1_01.json) | 安卓 |
| 指定系列 | 协作① | 熟练运用【协作】吧！ | `spec_collaboration_1_02` | [JSON](../../assets/resource/solutions/spec_collaboration_1_02.json) | 安卓 |
| 指定系列 | 罗德欧主教 | 学习罗德欧主教吧！ | `spec_rodeo_bishop_01` | [JSON](../../assets/resource/solutions/spec_rodeo_bishop_01.json) | 安卓 |
| 指定系列 | 罗德欧主教 | 熟练运用罗德欧主教吧！ | `spec_rodeo_bishop_02` | [JSON](../../assets/resource/solutions/spec_rodeo_bishop_02.json) | 安卓、Steam |
| 指定系列 | 爆能强化皇家护卫 | 学习爆能强化皇家护卫吧！ | `spec_enhance_royal_01` | [JSON](../../assets/resource/solutions/spec_enhance_royal_01.json) | 安卓 |
| 指定系列 | 爆能强化皇家护卫 | 熟练运用爆能强化皇家护卫吧！ | `spec_enhance_royal_02` | [JSON](../../assets/resource/solutions/spec_enhance_royal_02.json) | 安卓、Steam |
| 指定系列 | 弃牌龙族 | 学习弃牌龙族吧！ | `spec_discard_dragon_01` | [JSON](../../assets/resource/solutions/spec_discard_dragon_01.json) | 安卓、Steam |
| 指定系列 | 弃牌龙族 | 熟练运用弃牌龙族吧！ | `spec_discard_dragon_02` | [JSON](../../assets/resource/solutions/spec_discard_dragon_02.json) | 安卓 |
| 指定系列 | 护符主教① | 学习护符主教吧！ | `spec_amulet_bishop_1_01` | [JSON](../../assets/resource/solutions/spec_amulet_bishop_1_01.json) | 安卓 |
| 指定系列 | 护符主教① | 熟练运用护符主教吧！ | `spec_amulet_bishop_1_02` | [JSON](../../assets/resource/solutions/spec_amulet_bishop_1_02.json) | 安卓 |
| 无限制 | 奥义 | 学习【奥义】吧！ | `spec_ougi_01` | [JSON](../../assets/resource/solutions/spec_ougi_01.json) | 安卓、Steam |
| 无限制 | 奥义 | 熟练运用【奥义】吧！ | `spec_ougi_02` | [JSON](../../assets/resource/solutions/spec_ougi_02.json) | 安卓 |
| 无限制 | 奥义 | 享受【奥义】吧！ | `spec_ougi_03` | [JSON](../../assets/resource/solutions/spec_ougi_03.json) | 安卓 |
| 无限制 | 财宝 | 学习财宝吧！ | `unlimited_loot_01` | [JSON](../../assets/resource/solutions/unlimited_loot_01.json) | 安卓 |
| 无限制 | 财宝 | 熟练运用财宝吧！ | `unlimited_loot_02` | [JSON](../../assets/resource/solutions/unlimited_loot_02.json) | 安卓 |
| 无限制 | 嘉尔缪龙族 | 学习嘉尔缪龙族吧！ | `unlimited_galmieux_01` | [JSON](../../assets/resource/solutions/unlimited_galmieux_01.json) | 安卓 |
| 无限制 | 嘉尔缪龙族 | 熟练运用嘉尔缪龙族吧！ | `unlimited_galmieux_02` | [JSON](../../assets/resource/solutions/unlimited_galmieux_02.json) | 安卓 |
| 无限制 | 模式 | 学习【模式】吧！ | `unlimited_mode_01` | [JSON](../../assets/resource/solutions/unlimited_mode_01.json) | 安卓、Steam |
| 无限制 | 模式 | 熟练运用【模式】吧！ | `unlimited_mode_02` | [JSON](../../assets/resource/solutions/unlimited_mode_02.json) | 安卓 |
| 无限制 | 玛温主教 | 学习玛温主教吧！ | `unlimited_marwynn_01` | [JSON](../../assets/resource/solutions/unlimited_marwynn_01.json) | 安卓 |
| 无限制 | 玛温主教 | 熟练运用玛温主教吧！ | `unlimited_marwynn_02` | [JSON](../../assets/resource/solutions/unlimited_marwynn_02.json) | 安卓 |
| 无限制 | 莉洁纳超越者 | 学习莉洁纳超越者吧！ | `unlimited_lishenna_01` | [JSON](../../assets/resource/solutions/unlimited_lishenna_01.json) | 安卓 |
| 无限制 | 莉洁纳超越者 | 熟练运用莉洁纳超越者吧！ | `unlimited_lishenna_02` | [JSON](../../assets/resource/solutions/unlimited_lishenna_02.json) | 安卓 |
| 无限制 | 连击 | 学习【连击】吧！ | `unlimited_combo_01` | [JSON](../../assets/resource/solutions/unlimited_combo_01.json) | 安卓 |
| 无限制 | 连击 | 熟练运用【连击】吧！ | `unlimited_combo_02` | [JSON](../../assets/resource/solutions/unlimited_combo_02.json) | 安卓 |
| 无限制 | 士兵 | 学习士兵吧！ | `unlimited_officer_01` | [JSON](../../assets/resource/solutions/unlimited_officer_01.json) | 安卓 |
| 无限制 | 士兵 | 熟练运用士兵吧！ | `unlimited_officer_02` | [JSON](../../assets/resource/solutions/unlimited_officer_02.json) | 安卓 |
| 无限制 | 魔力增幅 | 学习魔力增幅吧！ | `unlimited_spellboost_01` | [JSON](../../assets/resource/solutions/unlimited_spellboost_01.json) | 安卓 |
| 无限制 | 魔力增幅 | 熟练运用魔力增幅吧！ | `unlimited_spellboost_02` | [JSON](../../assets/resource/solutions/unlimited_spellboost_02.json) | 安卓 |
| 无限制 | 土之秘术 | 学习【土之秘术】吧！ | `unlimited_earth_rite_01` | [JSON](../../assets/resource/solutions/unlimited_earth_rite_01.json) | 安卓 |
| 无限制 | 土之秘术 | 熟练运用【土之秘术】吧！ | `unlimited_earth_rite_02` | [JSON](../../assets/resource/solutions/unlimited_earth_rite_02.json) | 安卓 |
| 无限制 | 觉醒 | 学习【觉醒】吧！ | `unlimited_overflow_01` | [JSON](../../assets/resource/solutions/unlimited_overflow_01.json) | 安卓 |
| 无限制 | 觉醒 | 熟练运用【觉醒】吧！ | `unlimited_overflow_02` | [JSON](../../assets/resource/solutions/unlimited_overflow_02.json) | 安卓 |
| 无限制 | 唤灵 | 学习【唤灵】吧！ | `unlimited_necromancy_01` | [JSON](../../assets/resource/solutions/unlimited_necromancy_01.json) | 安卓 |
| 无限制 | 唤灵 | 熟练运用【唤灵】吧！ | `unlimited_necromancy_02` | [JSON](../../assets/resource/solutions/unlimited_necromancy_02.json) | 安卓 |
| 无限制 | 亡者召还 | 学习【亡者召还】吧！ | `unlimited_reanimate_01` | [JSON](../../assets/resource/solutions/unlimited_reanimate_01.json) | 安卓 |
| 无限制 | 亡者召还 | 熟练运用【亡者召还】吧！ | `unlimited_reanimate_02` | [JSON](../../assets/resource/solutions/unlimited_reanimate_02.json) | 安卓 |
| 无限制 | 启动 | 学习【启动】吧！ | `unlimited_engage_01` | [JSON](../../assets/resource/solutions/unlimited_engage_01.json) | 安卓 |
| 无限制 | 启动 | 熟练运用【启动】吧！ | `unlimited_engage_02` | [JSON](../../assets/resource/solutions/unlimited_engage_02.json) | 安卓 |
| 无限制 | 人偶 | 学习人偶吧！ | `unlimited_puppetry_01` | [JSON](../../assets/resource/solutions/unlimited_puppetry_01.json) | 安卓 |
| 无限制 | 人偶 | 熟练运用人偶吧！ | `unlimited_puppetry_02` | [JSON](../../assets/resource/solutions/unlimited_puppetry_02.json) | 安卓 |
| 无限制 | 创造物 | 学习创造物吧！ | `unlimited_artifact_01` | [JSON](../../assets/resource/solutions/unlimited_artifact_01.json) | 安卓 |
| 无限制 | 创造物 | 熟练运用创造物吧！ | `unlimited_artifact_02` | [JSON](../../assets/resource/solutions/unlimited_artifact_02.json) | 安卓、Steam |
| 无限制 | 中速梦魇 | 学习中速梦魇吧！ | `spec_midrange_nightmare_01` | [JSON](../../assets/resource/solutions/spec_midrange_nightmare_01.json) | 安卓 |
| 无限制 | 中速梦魇 | 熟练运用中速梦魇吧！ | `spec_midrange_nightmare_02` | [JSON](../../assets/resource/solutions/spec_midrange_nightmare_02.json) | 安卓 |

## 独立解谜

以下七题按当前“解谜”页的名称列出。花醉游戏视频中的芙莉莲联动旧题名只保留来源记录，避免重复计数。

### 已完成（7）

| 系列 | 分组 | 关卡 | ID | 解法 | 实测 |
| --- | --- | --- | --- | --- | --- |
| 解谜 | — | 善恶的抉择 | `puzzle_047` | [JSON](../../assets/resource/solutions/puzzle_047.json) | 安卓、Steam |
| 解谜 | — | 超越圣域 | `puzzle_049` | [JSON](../../assets/resource/solutions/puzzle_049.json) | 安卓 |
| 解谜 | — | 铁壁与转变 | `puzzle_046` | [JSON](../../assets/resource/solutions/puzzle_046.json) | 安卓、Steam |
| 解谜 | — | 炸裂的恶意 | `puzzle_048` | [JSON](../../assets/resource/solutions/puzzle_048.json) | 安卓 |
| 解谜 | — | 无法停下的破坏 | `puzzle_050` | [JSON](../../assets/resource/solutions/puzzle_050.json) | 安卓 |
| 解谜 | — | 数量还是次数 | `puzzle_044` | [JSON](../../assets/resource/solutions/puzzle_044.json) | 安卓 |
| 解谜 | — | 有钱能使噩梦醒 | `puzzle_045` | [JSON](../../assets/resource/solutions/puzzle_045.json) | 安卓、Steam |

## 对战教程

新账号先按顺序完成“对战的基础”七关，再挑战牌组教程。第 9 弹的四关保留原有脚本 ID，名称和系列以当前菜单为准。

### 已完成（62）

| 系列 | 分组 | 关卡 | ID | 解法 | 实测 |
| --- | --- | --- | --- | --- | --- |
| 基础系列 | 对战的基础 | 使用卡牌 | `tutorial_basic_battle_basics_play_card` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_play_card.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 随从攻击 | `tutorial_basic_battle_basics_follower_attack` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_follower_attack.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 使用法术 | `tutorial_basic_battle_basics_play_spell` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_play_spell.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 开局重新抽取 | `tutorial_basic_battle_basics_mulligan` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_mulligan.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 额外能量点 | `tutorial_basic_battle_basics_extra_energy` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_extra_energy.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 进化 | `tutorial_basic_battle_basics_evolve` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_evolve.json) | 安卓、Steam |
| 基础系列 | 对战的基础 | 超进化 | `tutorial_basic_battle_basics_super_evolve` | [JSON](../../assets/resource/solutions/tutorial_basic_battle_basics_super_evolve.json) | 安卓、Steam |
| 基础系列 | — | 妖精精灵 · 传说揭幕（第1弹） | `tutorial_basic_01_fairy_elf` | [JSON](../../assets/resource/solutions/tutorial_basic_01_fairy_elf.json) | 安卓、Steam |
| 基础系列 | — | 士兵皇家护卫 · 传说揭幕（第1弹） | `tutorial_basic_01_officer_royal` | [JSON](../../assets/resource/solutions/tutorial_basic_01_officer_royal.json) | 安卓、Steam |
| 基础系列 | — | 法术巫师 · 传说揭幕（第1弹） | `tutorial_basic_01_spell_witch` | [JSON](../../assets/resource/solutions/tutorial_basic_01_spell_witch.json) | 安卓、Steam |
| 基础系列 | — | 秘术巫师 · 传说揭幕（第1弹） | `tutorial_basic_01_earth_rite_witch` | [JSON](../../assets/resource/solutions/tutorial_basic_01_earth_rite_witch.json) | 安卓、Steam |
| 基础系列 | — | 跳费龙族 · 传说揭幕（第1弹） | `tutorial_basic_01_ramp_dragon` | [JSON](../../assets/resource/solutions/tutorial_basic_01_ramp_dragon.json) | 安卓、Steam |
| 基础系列 | — | 亡者梦魇 · 传说揭幕（第1弹） | `tutorial_basic_01_necromancy_nightmare` | [JSON](../../assets/resource/solutions/tutorial_basic_01_necromancy_nightmare.json) | 安卓、Steam |
| 基础系列 | — | 护符主教 · 传说揭幕（第1弹） | `tutorial_basic_01_amulet_bishop` | [JSON](../../assets/resource/solutions/tutorial_basic_01_amulet_bishop.json) | 安卓、Steam |
| 基础系列 | — | 人偶超越者 · 传说揭幕（第1弹） | `tutorial_basic_01_puppet_nemesis` | [JSON](../../assets/resource/solutions/tutorial_basic_01_puppet_nemesis.json) | 安卓、Steam |
| 基础系列 | — | 创造物超越者 · 传说揭幕（第1弹） | `tutorial_basic_01_artifact_nemesis` | [JSON](../../assets/resource/solutions/tutorial_basic_01_artifact_nemesis.json) | 安卓、Steam |
| 指定系列 | — | 爆能强化皇家护卫 · 最新弹 | `tutorial_spec_11_enhance_royal` | [JSON](../../assets/resource/solutions/tutorial_spec_11_enhance_royal.json) | 安卓、Steam |
| 指定系列 | — | 中速梦魇 · 最新弹 | `tutorial_spec_11_midrange_nightmare` | [JSON](../../assets/resource/solutions/tutorial_spec_11_midrange_nightmare.json) | 安卓、Steam |
| 指定系列 | — | 耶拉主教 · 最新弹 | `tutorial_spec_11_elana_bishop` | [JSON](../../assets/resource/solutions/tutorial_spec_11_elana_bishop.json) | 安卓、Steam |
| 指定系列 | 证据的精髓 | 证据的基础 | `tutorial_spec_10_evidence_basics` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_basics.json) | 安卓、Steam |
| 指定系列 | 证据的精髓 | 证据的应用 | `tutorial_spec_10_evidence_application` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_application.json) | 安卓、Steam |
| 指定系列 | — | 证据精灵 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_elf` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_elf.json) | 安卓、Steam |
| 指定系列 | — | 证据皇家护卫 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_royal` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_royal.json) | 安卓、Steam |
| 指定系列 | — | 证据秘术巫师 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_earth_rite_witch` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_earth_rite_witch.json) | 安卓、Steam |
| 指定系列 | — | 跳费龙族 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_ramp_dragon` | [JSON](../../assets/resource/solutions/tutorial_spec_10_ramp_dragon.json) | 安卓、Steam |
| 指定系列 | — | 证据梦魇 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_nightmare` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_nightmare.json) | 安卓、Steam |
| 指定系列 | — | 证据主教 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_bishop` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_bishop.json) | 安卓、Steam |
| 指定系列 | — | 证据超越者 · 涅格尔赫亚弑神事件（第10弹） | `tutorial_spec_10_evidence_nemesis` | [JSON](../../assets/resource/solutions/tutorial_spec_10_evidence_nemesis.json) | 安卓、Steam |
| 指定系列 | — | 巴巴洛丝皇家护卫 · 复苏的阿兹弗特（第9弹） | `tutorial_spec_latest_barbaros` | [JSON](../../assets/resource/solutions/tutorial_spec_latest_barbaros.json) | 安卓、Steam |
| 指定系列 | — | 赛菲巫师 · 复苏的阿兹弗特（第9弹） | `tutorial_spec_latest_sephie` | [JSON](../../assets/resource/solutions/tutorial_spec_latest_sephie.json) | 安卓、Steam |
| 指定系列 | — | 安缇马丽亚龙族 · 复苏的阿兹弗特（第9弹） | `tutorial_spec_latest_antemaria` | [JSON](../../assets/resource/solutions/tutorial_spec_latest_antemaria.json) | 安卓、Steam |
| 指定系列 | — | 卡特斯罗特超越者 · 复苏的阿兹弗特（第9弹） | `tutorial_spec_latest_castorotte` | [JSON](../../assets/resource/solutions/tutorial_spec_latest_castorotte.json) | 安卓、Steam |
| 指定系列 | — | 增益精灵 · 命运编年史（第8弹） | `tutorial_spec_08_buff_elf` | [JSON](../../assets/resource/solutions/tutorial_spec_08_buff_elf.json) | 安卓、Steam |
| 指定系列 | — | 法术巫师 · 命运编年史（第8弹） | `tutorial_spec_08_spell_witch` | [JSON](../../assets/resource/solutions/tutorial_spec_08_spell_witch.json) | 安卓、Steam |
| 指定系列 | — | 进化主教 · 命运编年史（第8弹） | `tutorial_spec_08_evolve_bishop` | [JSON](../../assets/resource/solutions/tutorial_spec_08_evolve_bishop.json) | 安卓、Steam |
| 指定系列 | — | 达斯特迪兹精灵 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_dusty_elf` | [JSON](../../assets/resource/solutions/tutorial_spec_07_dusty_elf.json) | 安卓、Steam |
| 指定系列 | — | 协作皇家护卫 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_collaboration_royal` | [JSON](../../assets/resource/solutions/tutorial_spec_07_collaboration_royal.json) | 安卓、Steam |
| 指定系列 | — | 秘术巫师 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_earth_rite_witch` | [JSON](../../assets/resource/solutions/tutorial_spec_07_earth_rite_witch.json) | 安卓、Steam |
| 指定系列 | — | 跳费龙族 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_ramp_dragon` | [JSON](../../assets/resource/solutions/tutorial_spec_07_ramp_dragon.json) | 安卓、Steam |
| 指定系列 | — | 中速梦魇 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_midrange_nightmare` | [JSON](../../assets/resource/solutions/tutorial_spec_07_midrange_nightmare.json) | 安卓、Steam |
| 指定系列 | — | 罗德欧主教 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_rodeo_bishop` | [JSON](../../assets/resource/solutions/tutorial_spec_07_rodeo_bishop.json) | 安卓、Steam |
| 指定系列 | — | 创造物超越者 · 弑神之安纳提玛（第7弹） | `tutorial_spec_07_artifact_nemesis` | [JSON](../../assets/resource/solutions/tutorial_spec_07_artifact_nemesis.json) | 安卓、Steam |
| 指定系列 | — | 进化精灵 · 天启契约（第6弹） | `tutorial_spec_06_evolve_elf` | [JSON](../../assets/resource/solutions/tutorial_spec_06_evolve_elf.json) | 安卓、Steam |
| 指定系列 | — | 爆能强化皇家护卫 · 天启契约（第6弹） | `tutorial_spec_06_enhance_royal` | [JSON](../../assets/resource/solutions/tutorial_spec_06_enhance_royal.json) | 安卓、Steam |
| 指定系列 | — | 卡卢基典瑟拉巫师 · 天启契约（第6弹） | `tutorial_spec_06_calugi_witch` | [JSON](../../assets/resource/solutions/tutorial_spec_06_calugi_witch.json) | 安卓、Steam |
| 指定系列 | — | 弃牌龙族 · 天启契约（第6弹） | `tutorial_spec_06_discard_dragon` | [JSON](../../assets/resource/solutions/tutorial_spec_06_discard_dragon.json) | 安卓、Steam |
| 指定系列 | — | 护符主教 · 天启契约（第6弹） | `tutorial_spec_06_amulet_bishop` | [JSON](../../assets/resource/solutions/tutorial_spec_06_amulet_bishop.json) | 安卓、Steam |
| 指定系列 | — | 进化超越者 · 天启契约（第6弹） | `tutorial_spec_06_evolve_nemesis` | [JSON](../../assets/resource/solutions/tutorial_spec_06_evolve_nemesis.json) | 安卓、Steam |
| 无限制 | — | 妖精精灵 · 花醉游戏（第5弹） | `tutorial_spec_05_fairy_elf` | [JSON](../../assets/resource/solutions/tutorial_spec_05_fairy_elf.json) | 安卓、Steam |
| 无限制 | — | 法术巫师 · 花醉游戏（第5弹） | `tutorial_spec_05_spell_witch` | [JSON](../../assets/resource/solutions/tutorial_spec_05_spell_witch.json) | 安卓、Steam |
| 无限制 | — | 跳费龙族 · 花醉游戏（第5弹） | `tutorial_spec_05_ramp_dragon` | [JSON](../../assets/resource/solutions/tutorial_spec_05_ramp_dragon.json) | 安卓、Steam |
| 无限制 | — | 中速梦魇 · 花醉游戏（第5弹） | `tutorial_spec_05_midrange_nightmare` | [JSON](../../assets/resource/solutions/tutorial_spec_05_midrange_nightmare.json) | 安卓、Steam |
| 无限制 | 进化的精髓 | 奥义 | `tutorial_spec_evolution_essence_ougi` | [JSON](../../assets/resource/solutions/tutorial_spec_evolution_essence_ougi.json) | 安卓、Steam |
| 无限制 | 进化的精髓 | 解放奥义 | `tutorial_spec_evolution_essence_liberated_ougi` | [JSON](../../assets/resource/solutions/tutorial_spec_evolution_essence_liberated_ougi.json) | 安卓、Steam |
| 无限制 | 进化的精髓 | 圣德芬的能力 | `tutorial_spec_evolution_essence_sandalphon` | [JSON](../../assets/resource/solutions/tutorial_spec_evolution_essence_sandalphon.json) | 安卓、Steam |
| 无限制 | — | 财宝皇家护卫 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_loot_royal` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_loot_royal.json) | 安卓、Steam |
| 无限制 | — | 莱奥巫师 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_leo_witch` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_leo_witch.json) | 安卓、Steam |
| 无限制 | — | 嘉尔缪龙族 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_galmieux_dragon` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_galmieux_dragon.json) | 安卓、Steam |
| 无限制 | — | 模式梦魇 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_mode_nightmare` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_mode_nightmare.json) | 安卓、Steam |
| 无限制 | — | 玛温主教 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_marwynn_bishop` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_marwynn_bishop.json) | 安卓、Steam |
| 无限制 | — | 莉洁纳超越者 · 灾杰的继承者（第3弹） | `tutorial_unlimited_03_lishenna_nemesis` | [JSON](../../assets/resource/solutions/tutorial_unlimited_03_lishenna_nemesis.json) | 安卓、Steam |
| 无限制 | — | 守护主教 · 无限进化（第2弹） | `tutorial_unlimited_02_ward_bishop` | [JSON](../../assets/resource/solutions/tutorial_unlimited_02_ward_bishop.json) | 安卓、Steam |
