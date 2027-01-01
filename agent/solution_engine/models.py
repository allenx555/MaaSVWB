from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from runtime.languages import TUTORIAL_TAB_IDS

from .actions import SUPPORTED_ACTIONS


class SolutionError(ValueError):
    """解法文件无效，或某一步执行失败。"""


@dataclass(frozen=True)
class Solution:
    id: str
    name: str
    category: str
    reference_resolution: tuple[int, int]
    points: dict[str, tuple[int, int]]
    steps: tuple[dict[str, Any], ...]
    navigation: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Solution":
        required = ("id", "name", "category", "reference_resolution", "steps")
        missing = [key for key in required if key not in data]
        if missing:
            raise SolutionError(f"解法缺少字段: {', '.join(missing)}")

        resolution = data["reference_resolution"]
        if (
            not isinstance(resolution, list)
            or len(resolution) != 2
            or not all(isinstance(value, int) and value > 0 for value in resolution)
        ):
            raise SolutionError("reference_resolution 必须是两个正整数")

        raw_points = data.get("points", {})
        if not isinstance(raw_points, dict):
            raise SolutionError("points 必须是对象")
        points: dict[str, tuple[int, int]] = {}
        for name, point in raw_points.items():
            if (
                not isinstance(point, list)
                or len(point) != 2
                or not all(isinstance(value, int) for value in point)
            ):
                raise SolutionError(f"坐标点 {name!r} 必须是两个整数")
            points[name] = (point[0], point[1])

        raw_steps = data["steps"]
        if not isinstance(raw_steps, list) or not raw_steps:
            raise SolutionError("steps 必须是非空数组")
        if not all(isinstance(step, dict) for step in raw_steps):
            raise SolutionError("steps 中的每一步都必须是对象")
        for index, step in enumerate(raw_steps, start=1):
            action = step.get("action")
            if not isinstance(action, str) or not action:
                raise SolutionError(f"第 {index} 步 action 必须是非空字符串")
            if action == "mulligan":
                choices = step.get("choice_indices")
                if (not isinstance(choices, list) or not choices
                        or any(type(i) is not int or not 1 <= i <= 4 for i in choices)
                        or len(choices) != len(set(choices))):
                    raise SolutionError(f"第 {index} 步 mulligan 需要不重复的起手序号 1 到 4")
            if action not in SUPPORTED_ACTIONS:
                raise SolutionError(f"第 {index} 步包含未知动作: {action!r}")
            if "attack_result" in step:
                result = step["attack_result"]
                target = step.get("target")
                limits = {"enemy_followers": (0, 5), "ally_followers": (0, 5), "enemy_health": (1, 99)}
                if (action != "attack" or not isinstance(target, dict) or target.get("type") != "enemy_follower"
                        or not isinstance(result, dict) or not result.keys() & limits.keys()
                        or "tutorial_prompt" in step or result.keys() - limits.keys() - {"retry_if_ready"}
                        or any(type(result[k]) is not int or not lo <= result[k] <= hi
                               for k, (lo, hi) in limits.items() if k in result)):
                    raise SolutionError(f"第 {index} 步 attack_result 需要有效的随从攻击结算条件")
                if "retry_if_ready" in result and (
                    data["category"] != "puzzle" or result["retry_if_ready"] is not True
                    or type(step.get("ally_count")) is not int or type(target.get("count")) is not int
                    or result.get("ally_followers") != step["ally_count"] or "enemy_health" not in result
                    or not 1 <= step["ally_count"] <= 5
                    or not result.get("enemy_followers", 5) < target["count"] <= 5
                ):
                    raise SolutionError(f"第 {index} 步补攻需要明确的敌方减员、主战者血量和不变的己方随从数")
            if "hand_cost" in step:
                cost = step["hand_cost"]
                if (action != "play_card" or type(cost) is not int or not 0 <= cost <= 20
                        or type(step.get("hand_count")) is not int or type(step.get("hand_index")) is not int
                        or not 1 <= step["hand_index"] <= step["hand_count"] <= 9):
                    raise SolutionError(f"第 {index} 步 hand_cost 需要有效的出牌位置和 0 到 20 的费用")
            if action in {
                "wait_free_play", "inspect_card", "inspect_crest", "confirm_activation", "show_spellboost",
                "open_battle_record", "show_battle_info", "inspect_invocation",
            } and data["category"] != "tutorial":
                raise SolutionError(f"第 {index} 步 {action} 只支持教程")
            if action == "inspect_invocation":
                name = step.get("card_name")
                if not isinstance(name, str) or not name.strip():
                    raise SolutionError("查看瞬念召唤卡牌需要卡名")
            if action == "inspect_crest":
                crest = step.get("crest_index")
                if type(crest) is not int or not 1 <= crest <= 5:
                    raise SolutionError("查看己方纹章需要序号 1 到 5")
            if action == "confirm_activation":
                previous = raw_steps[index - 2] if index > 1 else {}
                if (previous.get("action") != "inspect_card"
                        or previous.get("target", {}).get("type") != "ally_follower"):
                    raise SolutionError("确认启动前必须先查看己方场上的卡牌")
            if action == "inspect_card":
                if "target" in step:
                    if "hand_index" in step or "hand_count" in step:
                        raise SolutionError("不能同时查看手牌与战场卡牌")
                    target = step["target"]
                    if (not isinstance(target, dict)
                            or target.get("type") not in ("ally_follower", "enemy_follower")
                            or type(target.get("index")) is not int
                            or type(target.get("count")) is not int
                            or not 1 <= target["index"] <= target["count"] <= 5):
                        raise SolutionError("查看场上卡牌需要有效的随从数和位置")
                else:
                    hand, card = step.get("hand_count"), step.get("hand_index")
                    if type(hand) is not int or type(card) is not int or not 1 <= card <= hand <= 9:
                        raise SolutionError("查看手牌需要有效的手牌数和位置")
            if "advance_prompt" in step and (
                "tutorial_prompt" not in step or not isinstance(step["advance_prompt"], bool)
            ):
                raise SolutionError("advance_prompt 必须为布尔值且需指定 tutorial_prompt")
            if "material_prompt" in step and action != "fuse_card":
                raise SolutionError("material_prompt 仅用于融合素材选择")
            for field in ("tutorial_prompt", "material_prompt"):
                if field not in step:
                    continue
                prompt = step[field]
                if data["category"] != "tutorial" or not isinstance(prompt, str) or not prompt.strip():
                    raise SolutionError(f"第 {index} 步需要有效的教程提示")
                try:
                    if re.search(prompt, ""):
                        raise SolutionError("教程指引不能匹配空文本")
                except re.error as exc:
                    raise SolutionError(f"第 {index} 步教程提示格式无效") from exc
            if "discard" in step and (
                action != "select_hand_card" or not isinstance(step["discard"], bool)
            ):
                raise SolutionError(f"第 {index} 步 discard 仅用于单张选牌，且必须为布尔值")
            if "auto_confirm" in step and (
                action != "select_hand_cards" or not isinstance(step["auto_confirm"], bool)
            ):
                raise SolutionError(f"第 {index} 步 auto_confirm 仅用于多张选牌，且必须为布尔值")
            if action in {"fuse_card", "select_hand_cards"}:
                hand = step.get("hand_count")
                count = step.get("choice_count")
                choices = step.get("choice_indices")
                if type(hand) is not int or not 1 <= hand <= 9:
                    raise SolutionError(f"第 {index} 步需要有效的 hand_count")
                if action == "fuse_card":
                    card = step.get("hand_index")
                    if type(card) is not int or not 1 <= card <= hand:
                        raise SolutionError(f"第 {index} 步需要有效的融合主体 hand_index")
                    name = step.get("card_name")
                    if "card_name" in step and (not isinstance(name, str) or not name.strip()):
                        raise SolutionError(f"第 {index} 步需要有效的融合主体 card_name")
                if (type(count) is not int or not 1 <= count <= hand - int(action == "fuse_card")
                        or not isinstance(choices, list) or not choices
                        or any(type(i) is not int or not 1 <= i <= count for i in choices)
                        or len(set(choices)) != len(choices)):
                    raise SolutionError(f"第 {index} 步的 choice_count 或 choice_indices 无效")

        category = data["category"]
        if category not in {"tutorial", "puzzle"}:
            raise SolutionError("category 只能是 tutorial 或 puzzle")

        navigation = data.get("navigation")
        if navigation is not None:
            if not isinstance(navigation, dict):
                raise SolutionError("navigation 必须是对象")
            if "opening" in navigation:
                opening = navigation["opening"]
                limits = {"hand_count": 9, "energy": 10, "enemy_followers": 5}
                if (not isinstance(opening, dict) or not opening or category != "puzzle"
                        or any(k not in limits or type(v) is not int or not 0 <= v <= limits[k]
                               for k, v in opening.items())):
                    raise SolutionError("navigation.opening 必须提供有效的盘面解密开场特征")
                if ("hand_count" in opening and "hand_count" in raw_steps[0]
                        and opening["hand_count"] != raw_steps[0]["hand_count"]):
                    raise SolutionError("开场手牌数与解法第一步不符")
            for field in ("display_name", "name_pattern"):
                if not isinstance(navigation.get(field), str) or not navigation[field]:
                    raise SolutionError(f"navigation.{field} 必须是非空字符串")
            search_swipes = navigation.get("search_swipes", 20)
            if not isinstance(search_swipes, int) or not 1 <= search_swipes <= 50:
                raise SolutionError("navigation.search_swipes 必须在 1 到 50 之间")
            entry_wait_ms = navigation.get("entry_wait_ms", 3500)
            if (
                not isinstance(entry_wait_ms, int)
                or not 0 <= entry_wait_ms <= 15_000
            ):
                raise SolutionError("navigation.entry_wait_ms 必须在 0 到 15000 之间")
            categories = navigation.get("categories", [])
            if not isinstance(categories, list):
                raise SolutionError("navigation.categories 必须是数组")
            for category_item in categories:
                if not isinstance(category_item, dict):
                    raise SolutionError("navigation.categories 中的类别必须是对象")
                for field in ("display_name", "pattern"):
                    if (
                        not isinstance(category_item.get(field), str)
                        or not category_item[field]
                    ):
                        raise SolutionError(
                            f"navigation.categories[].{field} 必须是非空字符串"
                        )
                if category_item.get("scope") not in {"tab", "list"}:
                    raise SolutionError(
                        "navigation.categories[].scope 只能是 tab 或 list"
                    )
                if "tab_id" in category_item and (
                    category != "tutorial" or category_item["scope"] != "tab"
                    or category_item["tab_id"] not in TUTORIAL_TAB_IDS
                ):
                    raise SolutionError("教程 tab_id 只能是 rotation、unlimited 或 basic")
                suffix_pattern = category_item.get("suffix_pattern")
                if suffix_pattern is not None and (
                    category_item["scope"] != "list"
                    or not isinstance(suffix_pattern, str)
                    or not suffix_pattern
                ):
                    raise SolutionError(
                        "navigation.categories[].suffix_pattern "
                        "只能用于 list，且必须是非空字符串"
                    )

        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            category=category,
            reference_resolution=(resolution[0], resolution[1]),
            points=points,
            steps=tuple(raw_steps),
            navigation=dict(navigation) if navigation is not None else None,
        )
