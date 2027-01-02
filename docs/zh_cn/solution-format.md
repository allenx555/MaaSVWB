# 人工解法格式

源码中的解法保存在 `assets/resource/solutions/`，发行包中为 `resource/solutions/`。每个文件的名称为 `<id>.json`，坐标以横屏 `1280 × 720` 为基准。字段约束见 [Schema](../../assets/schemas/solution.schema.json) 和[解法模型](../../agent/solution_engine/models.py)。

## 游戏文字

`navigation` 下的 `display_name`、`name_pattern`、`pattern`，以及步骤中的 `tutorial_prompt`、`material_prompt` 和 `card_name` 可以引用 `$game.<键>`。例如 [puzzle_001](../../assets/resource/solutions/puzzle_001.json) 的 `$game.title_pattern` 从[简中解法文字](../../assets/i18n/game/zh-Hans/solutions.json) 的 `puzzle_001` 对象中取值。键名与步骤序号独立，移动步骤时保留原引用。解法加载器在校验和执行前解析文字，缺键会报错。旧解法和草稿仍可直接填写原文。

对战教程的 `scope` 为 `tab` 时，使用 `tab_id` 指定页签。`rotation`、`unlimited`、`basic` 分别对应指定系列、无限制、基础系列。`display_name` 和 `pattern` 填写 `$game.tab.display_name` 和 `$game.tab.pattern`，从当前游戏包的 [recognition.json](../../assets/i18n/game/zh-Hans/recognition.json) 中按 `tutorial_tabs[tab_id]` 读取。见[莱奥巫师](../../assets/resource/solutions/tutorial_unlimited_03_leo_witch.json)。旧解法没有 `tab_id` 时，只有显示名在当前游戏包内唯一对应某个页签才会继续。

关卡 ID、动作、坐标、等待时间和 Pipeline 节点名留在解法中。客户端的游戏语言决定识别文字，助手界面语言不影响选关。

## 基础字段

`steps` 必须是非空数组。下面只摘录 [puzzle_001](../../assets/resource/solutions/puzzle_001.json) 的首步，用来说明必填字段。完整通关还需要后续动作，从列表进入时还需要 `navigation`。

```json
{
    "id": "puzzle_001",
    "name": "同时学习【守护】【突进】【疾驰】吧！",
    "category": "puzzle",
    "reference_resolution": [1280, 720],
    "steps": [
        {
            "action": "play_card",
            "hand_index": 2,
            "hand_count": 2,
            "label": "使用第二张手牌部署",
            "change_roi": "battle_board",
            "post_timeout_ms": 5000,
            "after_ms": 500
        }
    ]
}
```

`category` 可取 `tutorial` 或 `puzzle`。盘面解密应优先使用下列语义动作，
不在解法文件中填写坐标。所有序号均从左到右、从 `1` 开始。
序号和数量都以每一步执行时的当前盘面为准；随从离场并重新排列后，后续步骤
应使用重新排列后的 `attacker_index`。数量确定时可填写 `ally_count`；随机效果会
改变数量时可省略，由执行器在动作前识别。
`points` 仅在底层动作需要引用解法私有坐标时填写；没有私有坐标时应直接省略，
不需要保留空的 `"points": {}`。

### 实时数量与重新排位

每一步的 `count` 都按动作执行前的实时状态填写。

- `hand_count`：当前实际手牌数。卡牌效果抽牌或增加手牌后，下一步应填写变化后的数量。
- `ally_count`：我方场上当前占用卡位的对象总数。随从、护符等都会影响卡位重新排列。
- 随从目标的 `target.count`：目标一方场上当前占用卡位的对象总数。
- `choice_count`：弹窗当前实际显示的选项数。

`attack.ally_count` 和出牌、攻击、指定目标等动作中的随从 `target.count` 可以省略。填写时使用对应数量的固定布局。省略时，执行器会在每次动作开始前重新截图，根据该侧实时随从数量计算当前卡位。带结算校验的攻击在同一帧中配对蓝色攻击力和红色防御力徽章，其余动作沿用攻击力数字识别。识别结果不会跨动作复用。随机效果可能改变随从数量时可省略这些计数。

教程动作 `inspect_card` 是例外。查看场上随从必须同时提供 `target.index` 和 `target.count`，满足 `1 ≤ index ≤ count ≤ 5`。

自动模式只统计随从，不能识别占用场上卡位的护符。若所计算的一侧仍有护符，
必须显式填写包含随从、护符等所有占位对象的总数。`activate_amulet.ally_count`
始终必填，因为启动护符本身就说明我方场上存在非随从对象。

例如，初始有 2 个我方场上对象，某随从入场时又额外召唤一个对象，则出牌后
不是 3 个而是 4 个对象；后续选择第三个对象时应填写 `index: 3, count: 4`。
对象离场后也必须重新计数。例如最终只剩一个随从时，应使用
`attacker_index: 1, ally_count: 1`，不能沿用较早步骤的数量。

盘面解密可增加自动选关信息：

```json
{
    "navigation": {
        "display_name": "同时学习【守护】【突进】【疾驰】吧！",
        "name_pattern": ".*守护.*突(进|击).*疾驰.*",
        "categories": [
            {"display_name": "盘面解密", "pattern": "盘面解(密|谜)|盤面解(密|謎)", "scope": "tab"},
            {"display_name": "指定系列", "pattern": "指定系列", "scope": "tab"},
            {"display_name": "基本能力①", "pattern": "基本能力(①|1)", "scope": "list"}
        ],
        "entry_wait_ms": 3500,
        "search_swipes": 20
    }
}
```

`display_name` 应与目录中的题名一致，`name_pattern` 是列表和关内共用的 OCR 正则。配置后，任务会从盘面解密
列表识别并点击该关卡、点击“决定”、跳过入场提示、执行解法，最后等待重新返回列表。
基本能力关首次进入时，目标提示后仍可能出现教学对话或能力说明。运行器会等这些提示消失，
再次确认关内题名后才出牌。独立的“解谜”页只有一个 `scope: "tab"` 路径项，使用
`^解(谜|密|謎)$` 区分名称相近的两个入口，省略列表分组。
首次通关出现“领取结果”奖励页时会自动点击底部继续区域，再等待返回列表。
如果奖励页仍然存在，会按间隔重新识别并再次点击，不会因为第一次点击发生在动画中
而一直等待到超时。
`categories` 是从外到内的类别路径。`scope: "tab"` 在顶部固定区域识别，
`scope: "list"` 在可滚动列表识别，并按“列表内容先向下、再向上”的顺序寻找：
在本游戏列表中，列表向下时手指从下往上拖，列表向上时手指从上往下拖。
确认固定标签后，先定位 `list` 类别。箭头显示折叠时才点击展开。箭头无法判断时，
只有在该类别下方、下一个类别之前识别到目标题名才继续。题名正则能匹配多个目录项时，
类别、编号和题名必须在同一帧中对应。已确认展开且题名唯一的长列表允许继续滚动。
带圈编号可能和类别名一起被识别，也可能单独出现。配置 `suffix_pattern` 后，先检查完整标题里的
编号，标题缺少编号时再识别右侧的小区域。若同一帧里有多个匹配的分类，任务会暂停选关。
锁定行里用于说明“完成后解锁”的前置题名不作为可选关卡。
点击题名后，在新截图内复核选中系列、题名所在行两侧的高亮和“决定”按钮，同名题同时复核分组。
盘面解密和对战教程都会先识别整列。点选后若未匹配到题名，且原位置两侧均已高亮，
助手会在同一张新截图中按原规则局部重读一次。重读必须唯一命中且位置稳定，
仍须通过锁定状态或同名教程卡包标记等检查，期间不会重复点击。
点击“决定”后会先等待 `entry_wait_ms` 再开始处理入场提示，默认 3500 毫秒。
批量执行会在定位题名的同一帧检查该行左上角的“完成”。常规盘面还需要同时看到奖励区域的
“已领取”才会跳过。独立“解谜”页没有奖励栏，识别到本行的“完成”后直接跳过。
入场后若出现中央“目标”提示，先核对提示中的题名，再关闭提示并等待淡出。执行前在同一帧确认“重置”按钮和左上角目标题名。
同名判断覆盖整个目录，包含暂未提供解法的题目。遇到同名题时必须从列表进入，且需核对初始盘面。
首步的 `hand_count` 会自动用于同名题的开场检查。首步没有手牌数或手牌数无法区分同名题时，
可以在 `navigation.opening` 填写已核实的 `hand_count`（手牌数）、`energy`（当前能量）
或 `enemy_followers`（敌方随从数，不含护符），例如 `"opening": { "energy": 8 }`。
任一指定特征缺失或不符都会停止。
当前画面未命中时，会先让列表内容向下移动，再让列表内容向上移动；
`search_swipes` 是每个方向的最大拖动次数，默认 20，允许范围为 1 到 50。

## 动作

### 使用手牌

每次 `play_card` 都会先从左下角状态栏 OCR 当前手牌数，并校验它是否等于
该步的 `hand_count`，然后再按 `hand_index` 定位。数量不一致时会立即停止，
因为这通常表示上一动作没有成功结算。随后会检查己方生命徽章的位置。
若手牌已收回右下角则自动重新展开。因此，即使卡牌效果增加了手牌，或某张牌
结算后意外收拢手牌，下一步也会按脚本为当前状态填写的数量进行校验和定位。
识别失败时才回退到脚本填写的 `hand_count` 和内部展开状态。特殊情况下可设置
`"expand_hand": true` 强制重新展开、设置 `false` 明确跳过，或用
`expand_delay_ms` 调整展开等待时间。

手牌展开时，己方生命徽章会上移。若动画遮挡徽章，执行器会检查最左侧展开卡位的
青绿色高亮，避免右下角的收拢牌扇干扰判断。保留 `expand_hand` 时以显式配置为准。

```json
{
    "action": "play_card",
    "hand_index": 2,
    "hand_count": 5,
    "after_ms": 1000
}
```

表示当前有 5 张手牌，使用从左到右第 2 张。

出牌后立即补回一张牌时，左下角的数量可能先于新牌更新。可在下一步 `play_card` 中填写
`hand_cost`（0 到 20 的整数），指定目标手牌在减费等效果生效后的费用。例如
[巴巴洛丝第一关](../../assets/resource/solutions/spec_barbaros_01.json)第二步要打出右侧的一费「燃尽之缘」。

```json
{ "action": "play_card", "hand_count": 2, "hand_index": 2, "hand_cost": 1,
  "target": { "type": "enemy_follower", "index": 1, "count": 1 } }
```

填入 `hand_cost` 后，执行器会在展开手牌后最多等待 3 秒。连续两帧都能看到与 `hand_count`
数量相符的费用图标，且指定位置的费用匹配，才会拖牌。超时会停止。费用相同的牌仍靠
`hand_index` 区分。若前一步还有入场、护符等动画，应给那一步留出相应的 `after_ms`。

指定目标的法术或能力可以直接携带目标：

```json
{
    "action": "play_card",
    "hand_index": 2,
    "hand_count": 5,
    "target": {
        "type": "enemy_follower",
        "index": 1,
        "count": 2
    }
}
```

目标类型支持 `enemy_leader`、`ally_leader`、`enemy_follower` 和
`ally_follower`。随从目标必须填写目标序号 `index`；`count` 可显式填写当前场上
对象总数，也可在只有随从占位时省略并实时识别。显式总数包含会占用并改变卡位
布局的护符等对象，而不只是可攻击的随从。

随从的入场曲若在自身实际入场前要求选择目标，`target.count` 应按选择界面当时
已有的占位填写，不包含尚未入场的随从。例如场上仅有露莉亚，使用吉尔内莉莎
并选择露莉亚时，目标是 `index: 1, count: 1`；选择完成后才结算吉尔入场及目标离场。

### 随从攻击

数量确定，或场上混有护符时，可以显式填写计数：

```json
{
    "action": "attack",
    "attacker_index": 1,
    "ally_count": 3,
    "target": {
        "type": "enemy_leader"
    }
}
```

随机效果可能改变双方随从数量时，可以同时省略 `ally_count` 和
`target.count`。下面的动作会在执行前分别识别双方随从数量，再由当前我方
第一个随从攻击当前敌方第一个随从：

```json
{
    "action": "attack",
    "attacker_index": 1,
    "target": {
        "type": "enemy_follower",
        "index": 1
    }
}
```

#### 攻击结算

带列表导航的盘面解密自动校验每次攻击。执行器最多等 6 秒，连续两帧确认己方回合、
盘面可操作及本步需要的读数后才攻击。等过 `after_ms` 后，在 `post_timeout_ms`
内（默认 5 秒）连续两帧核对结算结果。

- 攻击主战者时，敌方生命值必须降低。末步若已离开对战，仍由运行器确认返回列表后才算通关。
- 攻击随从时，检查敌方随从数变化、目标防御数字变化或屏障消失。若紧接着的攻击要求
  敌方或己方场位减少，还会核对对应一侧的剩余随从数。交换导致己方减员也可以证明攻击生效。
- 如果攻击后还有其他结算要求，在本步填写 `attack_result`。例如奥义第三关的希耶提击飞
  埃忒耳后，敌方必须剩 3 名随从和 13 点生命值，己方仍有 5 名随从。

```json
{
    "action": "attack",
    "attacker_index": 5,
    "ally_count": 5,
    "target": { "type": "enemy_follower", "index": 4, "count": 4 },
    "attack_result": { "enemy_followers": 3, "ally_followers": 5, "enemy_health": 13, "retry_if_ready": true },
    "duration_ms": 500,
    "after_ms": 4200,
    "post_timeout_ms": 8000
}
```

`enemy_followers`、`ally_followers` 为结算后的随从数（0 到 5），仅用于该侧没有护符等其他
占位的情况。`enemy_health` 为击飞造成伤害后的敌方主战者生命值（1 到 99）。至少填写一项，
所有指定值都必须满足。转攻主战者前，如需清场，请明确填入 `"enemy_followers": 0`。
若明确填写的 `enemy_followers` 与攻击前的敌方随从数相同，还需确认目标防御数字变化或屏障消失。
例如[协作②第二关](../../assets/resource/solutions/spec_collaboration_2_02.json)第 3 步，骑士退场后，右侧守护必须受伤。
紧接着攻击主战者时会再确认上一步声明的敌方随从数和主战者生命值，从中途恢复也会检查。
教程仅在没有 `tutorial_prompt` 且显式填写了 `attack_result` 的自由攻击步骤启用校验。

默认不会补攻。仅当一次攻击应造成敌方减员和主战者伤害、己方随从数不变且攻击者有黄色
高亮时，盘面解密可像上例一样填写双方固定数量、全部三项结果和 `retry_if_ready: true`。
仅当整个复核期内盘面读数保持不变、攻击者仍有高亮，且再次确认原盘面后，才会补攻
一次。读数缺失、部分结算或处于调试单步时均不补攻。未确认结算时停止，并报告出错的步骤。

### 单独选择目标

PC 端的 `play_card` 和 `attack` 根据游戏内“选择”设置执行拖动或单击。
单击时先选中手牌或攻击者，连续两帧确认选中标记后才点目标。列表滚动、换牌、原始 `swipe` 和录像回放保持原手势。
出牌后指针会先移到空白处，避免悬停详情遮住下一个目标。
`play_card`、`activate_amulet` 和 `select_target` 选择己方随从时，按场位序号
点击卡面中部。安卓仍按触控布局操作，两端使用相同的解法和序号。

```json
{
    "action": "select_target",
    "target": {
        "type": "ally_follower",
        "index": 1,
        "count": 3
    }
}
```

### 选择模式或选项

卡牌或护符效果要求选择手牌时，使用 `select_hand_card`。舍弃一张手牌时加上 `"discard": true`。

```json
{"action": "select_hand_card", "discard": true, "hand_index": 1, "hand_count": 3}
```

弃牌时会等待左侧效果说明同时出现“选择自己的1张”和“舍弃该”，5 秒内未确认就停止。
返回牌组、魔力增幅等其他效果省略 `discard`。

此动作只点击效果弹出的中央手牌选择卡片，使用布局 `hand_choices`，
不拖动出牌，也不点击底部手牌区。未校准的候选数量会明确停止。
必须先通过出牌或启动护符进入选择手牌提示；`hand_count` 是中央候选牌数量。
出牌效果尚未结算时，状态栏可能仍包含正在使用的牌，此时填写
`source_hand_count` 为状态栏预期总数（例如三张候选牌、状态栏四张）；
省略时默认等于 `hand_count`。状态栏读数与预期不一致时停止；若卡牌详情完全遮挡读数，则按脚本数量定位。
5–7 张候选分两排，第一排 4 张，从上到下、每排从左到右连续编号。若选择后还需指定场上
目标，紧接一个 `select_target`。结算生成或抽取手牌后，后续动作须重新计数。

卡牌弹出多个纵向排列的模式或选项时，按从上到下的实时序号选择：

```json
{
    "action": "select_choice",
    "choice_index": 2,
    "choice_count": 2
}
```

一次选择多个模式时，按触发顺序连续填写 `select_choice`。例如「俯瞰的目光」选四项中的第三、第四项，两步的 `choice_count` 都是 4。选择完成后，下一次 `play_card` 会重新判断手牌是否已展开。

### 融合与多张选牌

`fuse_card` 的 `hand_index` 指向手牌里的融合主体。`hand_count` 填写操作前状态栏的手牌总数。
在 PC 盘面解密中，展开手牌后先把鼠标移出手牌区，确认旧的“融合”按钮消失，再按游戏设置查看融合主体的详情。
多张手牌都能融合时，可填写 `card_name`，例如 `"card_name": "攻击创造物"`。运行器在同一帧
核对详情栏的卡名和“融合”按钮，匹配后才点击按钮并选择素材。
`choice_count` 只统计中央弹窗中的可选素材，`choice_indices` 按弹窗排列从 1 开始计数。
例如手牌里依次是毁灭创造物 α、β、γ 时，选择 α 作为主体，将另外两张一起融合。

```json
{
    "action": "fuse_card",
    "hand_index": 1,
    "hand_count": 3,
    "choice_count": 2,
    "choice_indices": [1, 2]
}
```

需要确认多张手牌的效果使用 `select_hand_cards`，省略融合主体。此时 `hand_count` 填写选牌时
状态栏的手牌数。候选序号不可重复。运行器会先确认选牌窗口，等候选牌入场。选完后只在同一帧
识别到“决定”文字和按钮亮色时点击，并等待弹窗消失。

“改境的重启”这类选满后自动结算的效果使用 `select_hand_cards` 并设置 `"auto_confirm": true`。
运行器会先确认左侧的手牌选择提示，按顺序选中卡牌，再等待提示消失。融合始终需要点击“决定”。

### 进化或超进化

`evolve` 根据场上对象数量定位随从。安卓点击随从，PC 端按“显示卡牌信息窗口”的设置查看详情。
PC 端的卡牌详情可能出现在画面任一侧，执行器会在两侧查找进化、超进化、
启动和融合按钮。普通进化示例：

```json
{
    "action": "evolve",
    "evolution_type": "normal",
    "target": {
        "type": "ally_follower",
        "index": 2,
        "count": 4
    },
    "after_ms": 5000
}
```

超进化使用右侧紫色的“超进化”按钮：

```json
{
    "action": "evolve",
    "evolution_type": "super",
    "target": {
        "type": "ally_follower",
        "index": 1,
        "count": 1
    }
}
```

`evolution_type` 可取 `normal`（进化）或 `super`（超进化），默认是 `normal`。
`target.count` 遵循随从目标的通用规则：只有随从时可以省略并实时识别，混有护符
时必须填写该动作执行前我方场上所有占用卡位的对象总数。进化动画较长时可增加
`after_ms`，避免下一步在场面重新排列完成前执行。
可用 `detail_delay_ms` 调整等待随从详情框出现的时间，使用
`evolution_timeout_ms` 调整等待进化按钮识别成功的最长时间。

### 启动护符

`activate_amulet` 会根据动作执行时我方场上所有占用卡位的对象数量，打开指定
护符的详情框，再用 OCR 查找“启动”按钮。它和教程的 `confirm_activation`
都会检查“是否启动？”弹窗，核对问句和两个按钮后确认一次，等弹窗消失再继续。若护符效果需要指定
对象，可同时填写 `target`：

```json
{
    "action": "activate_amulet",
    "amulet_index": 2,
    "ally_count": 3,
    "target": {
        "type": "enemy_follower",
        "index": 4,
        "count": 4
    }
}
```

`amulet_index` 是护符在当前全部我方场上对象中的从左起序号；`ally_count` 是
动作执行前我方场上对象总数，两者均必填。若 `target` 指向随从，其
`target.count` 遵循通用可选规则：目标侧只有随从时可省略，目标侧混有护符时
必须显式填写全部占位对象数。`detail_delay_ms`、`target_delay_ms` 和
`activation_timeout_ms` 分别控制详情框等待、指定对象等待和启动按钮识别超时。

### 开局换牌与能量点

固定解法用 `mulligan` 将要换掉的起手牌拖到上方框中。按原来的四个位置从左到右
编号 1 到 4，不能重复。`confirm_mulligan` 和自动对战都会在点击前确认同一帧里
“决定”文字可见且按钮亮起。自动对战的选牌策略见[用户对战策略 JSON](./battle-profile.md)。

下面的数组可用作 `steps` 的一段，两个动作按顺序执行。

```json
[
    {
        "action": "mulligan",
        "choice_indices": [1, 2, 4]
    },
    {
        "action": "confirm_mulligan"
    }
]
```

`read_energy` 从结束回合按钮下方的玩家能量区域 OCR 读取“当前值/上限”。可以只
记录识别结果，也可以填写预期值；识别失败或与预期不一致时会停止解法：

```json
{
    "action": "read_energy",
    "current_energy": 1,
    "max_energy": 1
}
```

后手需要使用额外能量点时使用：

```json
{
    "action": "use_extra_energy"
}
```

### 结束回合

PC 端会先等右侧卡牌信息窗口收起。若窗口持续遮挡“结束回合”按钮，执行器会在点击前停止并提示收起窗口。

盘面解谜和对战教程中，若仍有可用手牌或可攻击的随从，客户端可能要求再次确认。执行器只在识别到弹窗中的“结束”按钮时
点击它，并等待弹窗消失。像玛温主教这样需要保留攻击机会的题目，同样只写一次 `end_turn`。

```json
{
    "action": "end_turn"
}
```

### 对战教程

教程按 [目录](../../assets/catalog/tutorial_catalog.json) 的 `series` 和可选 `group` 定位。
同一页签内有重名时，`name` 要在“ · ”后保留卡包标记，如“最新弹”或“第7弹”。
例如“中速梦魇 · 弑神之安纳提玛（第7弹）”的 `name_pattern` 只匹配关卡名，
导航另行核对同一行的卡包标记。标记不可见或有多个匹配时不会直接点击。

本节的教学动作与 `tutorial_prompt` 仅用于 `category: "tutorial"`。在有操作指引的步骤上填写 `tutorial_prompt`，它必须是有效且非空的正则表达式，也不能匹配空文本。

普通讲解和结束对白逐字显示时，程序以 180 毫秒为目标间隔重新截图，包含截图和识别耗时。
如果连续两帧中同一对话框的文字在末尾增加，画面中的笔画也增多，程序会点击空白处加速，每次翻页前最多点 3 次。
两帧都没有命中当前指引、也没有手牌高亮时才会加速。收起的手牌出现较暗的高亮边框时也会暂停加速，这个边框不能作为出牌或重试的依据。

出现继续箭头后，程序点击翻页。等待 `advance_prompt` 或 `wait_free_play` 指定的对白时，只在出现箭头后点击，以免跳过关键提示。说明页的“好的”仍只点击一次。

指令从匹配的短语起到句末需连续两次识别一致，以免在逐字显示时提前操作。尝试出牌后若连续两帧仍提示同一条指令、原手牌仍有引导框，会重试一次。自由操作和仅有箭头的步骤不重试。
识别文本会去掉标点和空白，优先选择触屏与鼠标文案共有的短语。等待对手回合时，
将下一条指引写在下一步上。多次攻击可以共用同一条指引，后续攻击须按离场后的场位编号。

```json
[
    {"action": "inspect_card", "tutorial_prompt": "手牌中的沉溺", "hand_count": 6, "hand_index": 3, "expand_hand": false},
    {"action": "play_card", "tutorial_prompt": "立马使用", "hand_count": 6, "hand_index": 3, "expand_hand": false}
]
```

`inspect_card` 查看手牌时同时填写 `hand_index` 和 `hand_count`，查看场上随从时改用带 `type`、`index`、`count` 的 `target`，两种写法互斥。安卓点击，PC 端按“显示卡牌信息窗口”的设置操作。
查看己方纹章用 `{"action": "inspect_crest", "crest_index": 2}`。左下角的槽位按下排从左到右 1–3、上排 4–5 编号。出现“显示增幅数”按钮时，两排纹章一起上移，编号不变。操作方式与查看卡牌相同。

教学固定展开手牌时用 `expand_hand: false`。进入自由操作后，两端的手牌展开状态可能不同，省略 `expand_hand` 可让执行器按画面判断。融合用 `fuse_card` 一步描述主体、素材和确认。
部分步骤在对白关闭后只显示箭头。例如「人偶超越者」提示用普通攻击打倒随从时，在出牌步骤填写 `"tutorial_prompt": "用普通攻击"` 和 `"advance_prompt": true`。引擎会确认带继续箭头的这句对白，推进并等对白消失后再操作。常驻的操作指引不用此选项。

如果融合窗口出现后还有一条指定素材的操作指引，在 `fuse_card` 上额外填写 `material_prompt`，例如 `"material_prompt": "就能制作创造物"`。打开窗口前匹配 `tutorial_prompt`，选素材前匹配 `material_prompt`。

教程要求先查看己方场上的卡牌、再按「启动」时，紧接在 `inspect_card` 后使用 `confirm_activation`。如果其间有教学指引，将对应文字写在确认步骤上。需要选择目标时，再接 `select_target`。
法术巫师要求查看魔力增幅次数时，使用 `show_spellboost` 识别并点击「显示增幅数」。

需要查看对战记录时，按提示依次使用 `open_battle_record` 打开记录、`show_battle_info` 切换至「详细信息」，
再用 `{"action": "inspect_invocation", "card_name": "圣德芬"}` 点击己方瞬念召唤列表里对应的卡牌。
`card_name` 是能唯一确定卡牌的名称片段，按普通文字匹配。
游戏明确提示“自由操作”的教程要加入 `{"action": "wait_free_play"}`，等对白结束且恢复
己方回合再执行人工核对的收尾动作。单纯回到可操作画面并不足以判定教学已结束。

可从已解码的同版本数据表生成候选稿。将下例的 `.\decoded\tables` 换成本地表目录。去掉两个 `--id` 参数可导出全部教程。

```powershell
.\.venv\Scripts\python.exe tools/tutorial_commands.py ".\decoded\tables" --id 921 --id 931
```

工具核对 [教程目录](../../assets/catalog/tutorial_catalog.json) 中的 `tutorial_id` 与菜单叶节点、
名称，保留开场标题之后的命令、双端提示和待核对项，写入 `artifacts/tutorial-drafts/`。
选牌指引与目标卡牌一致时，候选稿会区分手牌、己方场上卡牌和对手场上卡牌；
融合素材归入 `fuse_card`。连续点选是否共用同一弹窗仍需实机核对。
脚本对象 ID 不代表卡牌当前在手牌或场上的序号。根据实际画面补齐位置、目标和自由操作，
再从列表进入，确认通关并返回列表。示例：[使用卡牌](../../assets/resource/solutions/tutorial_basic_battle_basics_play_card.json)、
[巴巴洛丝](../../assets/resource/solutions/tutorial_spec_latest_barbaros.json)、
[赛菲](../../assets/resource/solutions/tutorial_spec_latest_sephie.json)。

### 跳过教程对话（内部动作）

```json
{
    "action": "skip_dialogue",
    "pipeline_node": "识别_教程主战者框可操作",
    "max_clicks": 30,
    "interval_ms": 350,
    "stable_hits": 2
}
```

`skip_dialogue` 只在识别到可推进的提示时点击。安卓使用布局中的 `dialog_advance`，Windows 鼠标模式改用 `puzzle_prompt_blank`。
盘面解谜的“目标”说明由入场流程单独关闭。
`stable_hits` 表示需要连续命中多少帧后退出，默认 2，最大为 5。
循环还受 `max_clicks`（默认 30，最多 100）、连续未识别次数（15 次）和 60 秒超时限制。达到限制仍未确认可操作状态时失败。
主战者框识别使用各职业共用的顶部金色外框，不依赖框内底色、职业文字或头像。

### 回放 MuMu 操作录制

`replay_mumu_script` 用于兼容旧录制，当前正式解法均未引用录制。下例使用仓库保留的[旧教程录制](../../assets/resource/recordings/tutorial_spec_latest_barbaros.mmor)。录制存放在 `assets/resource/recordings/`，`script_name` 只填写文件名，不含目录。

```json
{
    "action": "replay_mumu_script",
    "script_name": "tutorial_spec_latest_barbaros.mmor"
}
```

回放器会把录制中的连续触控点聚合为一次 MaaFramework 点击或直线拖动，只保留手势
起点、终点、持续时间和动作间隔，不会重放中间的手部抖动轨迹。录制画面必须使用与
解法一致的横屏分辨率和起始状态。此动作保留给旧脚本，新教程采用上面的指引同步方式。

下面两个步骤依次等待同一个提示出现、消失，可放在回放动作之前同步起点。

```json
[
    {
        "action": "wait",
        "duration_ms": 0,
        "wait_for": "识别_学习巴巴洛丝皇家护卫提示",
        "post_timeout_ms": 15000
    },
    {
        "action": "wait",
        "duration_ms": 0,
        "wait_until_gone": "识别_学习巴巴洛丝皇家护卫提示",
        "post_timeout_ms": 15000
    }
]
```

语义动作的触控位置由 [default.json](../../assets/resource/layouts/default.json) 统一维护。需要调整通用位置时优先校准布局。

## 底层动作

以下动作仅用于暂时无法用语义动作表达的特殊界面。`tap.point`、`swipe.from` 和 `swipe.to` 可直接写 `[x, y]`。若使用字符串，[执行器](../../agent/solution_engine/executor.py)只在当前解法的 `points` 中查找，不会自动读取布局里的同名点。

### 点击

```json
{
    "action": "tap",
    "point": [1170, 320],
    "after_ms": 1000
}
```

上例展示坐标格式。正常结束回合请用 `end_turn`，由执行器处理可能出现的确认弹窗。

### 拖动

若已在解法顶层声明 `"points": {"hand_1": [390, 650], "play_area": [640, 430]}`，可在拖动步骤中引用这两个名称。

```json
{
    "action": "swipe",
    "from": "hand_1",
    "to": "play_area",
    "duration_ms": 350,
    "after_ms": 1200
}
```

### 等待

```json
{
    "action": "wait",
    "duration_ms": 1500
}
```

### 安卓按键

```json
{
    "action": "key",
    "keycode": 4
}
```

例如，Android 返回键的 keycode 是 `4`。

### 图像校验

```json
{
    "action": "verify",
    "pipeline_node": "识别_基础战斗胜利结算",
    "retries": 5,
    "interval_ms": 1000
}
```

校验节点须存在于[共享 Pipeline](../../assets/resource/pipeline/) 或[游戏语言包](../../assets/i18n/game/zh-Hans/pipeline/) 中。这里的[基础战斗胜利结算节点](../../assets/i18n/game/zh-Hans/pipeline/battle.json)只检查指定区域的 OCR 文本。解谜验收仍需核对目标关卡、完成状态及返回列表。任何动作失败或校验超过重试次数，当前解法都会立即停止。

### 动作后置条件

出牌、攻击等关键动作不应只依赖固定等待。可以要求指定布局区域发生变化：

```json
{
    "action": "play_card",
    "hand_index": 2,
    "hand_count": 2,
    "change_roi": "battle_board",
    "change_threshold": 2.5,
    "change_settle_ms": 350,
    "post_timeout_ms": 5000
}
```

`change_roi` 引用 `assets/resource/layouts/default.json` 的 `regions`。执行器会先保存动作前
截图，等待画面稳定后比较该区域。前一步的残余动画也可能超过阈值。启用[攻击结算](#攻击结算)
校验的步骤以实际结算结果为准，其他动作没有达到变化阈值时终止。

配置了列表导航的解密关卡中，如果最后一步是带 `change_roi` 的 `play_card`，执行器还会在
`after_ms` 后复查。若连续三帧都显示仍在可操作的己方回合，且手牌数和能量点均与出牌前
相同，执行器会报告最后一步出牌未生效并停止。读数不全或正在转场时仍按原流程等待返回列表。

也可以等待 Pipeline 状态出现或消失：

```json
{
    "action": "end_turn",
    "wait_for": "识别_基础战斗对方回合",
    "wait_until_gone": "识别_基础战斗玩家回合",
    "post_timeout_ms": 8000,
    "post_interval_ms": 300
}
```

## 接入桌面前端

先在[解谜目录](../../assets/catalog/puzzle_catalog.json)或[教程目录](../../assets/catalog/tutorial_catalog.json)匹配关卡，优先复用已有 ID。只有目录中缺少该关时才新增条目。以下为解谜目录中的一项。

```json
{
    "id": "puzzle_001",
    "name": "同时学习【守护】【突进】【疾驰】吧！",
    "series": "指定系列",
    "group": "基本能力①"
}
```

桌面端根据对应解法文件是否存在决定能否选择。批量执行前还会[校验列表导航](../../agent/solution_engine/repository.py)，同一批的 ID 必须同类且不重复。新增 ID 建议使用 `[a-z][a-z0-9_]{0,63}`，如 `puzzle_001`。文件主名含连字符或以数字开头时，[发行包检查](../../tools/archive_release.py)会报错并中止打包。

正式接入后同步[关卡进度](./solution-status.md)，分别记录已有 JSON 和授权实机验收结果。运行以下命令重新生成通用 Project Interface 并检查一致性，勿手工修改 `assets/interface.json`。

```powershell
.\.venv\Scripts\python.exe tools\generate_interface.py
.\.venv\Scripts\python.exe tools\validate_content.py
.\.venv\Scripts\python.exe tools\generate_interface.py --check
```

## 本地运行与调试

### 用 MCP 逐步检查解法

已配置 [MaaSVWB MCP](./develop/maasvwb-mcp.md#安装与自检) 时，先调用 `capabilities()`，再用 `validate_solution(solution_id="puzzle_001")` 离线检查正式解法。`get_solution` 返回完整的 `steps`，可对照动作前的手牌数、场上占位和目标检查序号。

在授权设备上调试第 N 步时，用 `run_until_step` 停在第 N−1 步完成后。检查第 1 步时传 `step=0`。等 `get_run` 返回 `paused` 再核对盘面，使用最新的 `pause_id` 选择下一步。

- **按原解法执行**时，调用 `resume_solution` 并将 `until_step` 设为 N。它会执行原步骤的动作、后置检查和等待。完整示例见[核对第 3 步攻击](./develop/maasvwb-mcp.md#核对第-3-步攻击)。
- **试做新动作**时，`execute_step` 只接受 `play_card`、`attack`、`select_target` 和 `evolve`，可用 `change_roi` 和 `post_timeout_ms` 检查画面变化。试做不接受 `wait_for`、`change_threshold` 等字段，也不会写回 JSON。成功后仍可读盘和试做，不能在本次会话里续跑原解法。参数见[尝试一条新动作](./develop/maasvwb-mcp.md#尝试一条新动作)。

### 用命令行运行单关

只运行一个盘面解密解法：

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task puzzle --solution spec_barbaros_02 --execute
```

如果当前已经在关卡内，需要先点击左侧“重置”再从初始盘面执行，可增加调试参数：

```powershell
.\.venv\Scripts\python.exe tools\run_android.py --task puzzle --solution spec_barbaros_02 --execute --reset-before-execute
```

`--reset-before-execute` 只用于开发调试；从盘面解密列表正常启动时不会点击重置。
关内重置前会重新确认目标题名。从第 2 步及以后续跑时必须已经在关卡内。
同名解密题无法仅凭关内画面确认系列和分类，不支持从关内启动、重置或续跑。
中途续跑、调试重置、跳过已完成三项互斥。教程不支持重置或跳过已完成。
运行过程中按 `Ctrl+C` 会向 Maa 任务发送停止请求并返回退出码 `130`，不需要等待
解法完成或强制关闭终端。
