"""Offline catalog and solution validation shared by the server and the worker."""
from __future__ import annotations

import json
from typing import Any

from tools.validate_content import load_catalog, validate_document
from solution_engine.models import Solution
from solution_engine.repository import SolutionRepository, validate_solution

from . import ROOT

SOLUTIONS = SolutionRepository.for_project(ROOT)
MANUAL = {"play_card", "attack", "select_target", "evolve"}


def catalog(category: str | None = None) -> dict:
    if category not in (None, "puzzle", "tutorial"):
        raise ValueError("未知的关卡类别")
    items = {}
    for name in ("puzzle", "tutorial"):
        if category and name != category:
            continue
        _, entries = load_catalog(ROOT / "assets" / "catalog" / f"{name}_catalog.json")
        for key, entry in entries.items():
            items[key] = dict(entry, category=name, has_solution=(SOLUTIONS.root / f"{key}.json").is_file())
    return items


def get_solution(solution_id: str) -> dict[str, Any]:
    solution = SOLUTIONS.load(solution_id)
    return json.loads((SOLUTIONS.root / f"{solution.id}.json").read_text(encoding="utf-8"))


def validated(solution_id: str, start_step: int = 1, reset: bool = False) -> Solution:
    solution = validate_solution(ROOT, solution_id, start_step=start_step, reset_before_execute=reset)
    validate_document(get_solution(solution_id), "solution.schema.json", SOLUTIONS.root / f"{solution_id}.json")
    if solution.id not in catalog(solution.category):
        raise ValueError("关卡 ID 与目录不符")
    if solution.category == "puzzle":
        from runtime.puzzle_identity import PuzzleIdentity
        PuzzleIdentity.for_solution(solution)
    return solution


def validate_manual(step: dict, category: str) -> None:
    if not isinstance(step.get("action"), str) or step["action"] not in MANUAL:
        raise ValueError("交互调试只允许 play_card、attack、select_target 和 evolve")
    allowed = {"action", "target", "hand_count", "hand_index", "ally_count", "attacker_index",
               "evolution_type", "expand_hand", "change_roi", "post_timeout_ms", "after_ms", "label"}
    if step.keys() - allowed:
        raise ValueError("交互动作包含未开放的字段")
    data = dict(id="debug", name="debug", category=category, reference_resolution=[1280, 720], steps=[step])
    validate_document(data, "solution.schema.json", SOLUTIONS.root / "debug.json")
    Solution.from_dict(data)
    if "change_roi" in step:
        from runtime.paths import load_layout
        load_layout(ROOT).region(step["change_roi"])
    for field, limit in (("post_timeout_ms", 15000), ("after_ms", 3000), ("hand_count", 9),
                         ("hand_index", 9), ("ally_count", 5), ("attacker_index", 5)):
        if field in step and (type(step[field]) is not int or not 0 <= step[field] <= limit):
            raise ValueError(f"无效的 {field}")
    if step["action"] == "play_card" and not 1 <= step.get("hand_index", 0) <= step.get("hand_count", 0):
        raise ValueError("需提供正确的手牌序号和数量")
    if step["action"] == "attack" and not 1 <= step.get("attacker_index", 0) <= step.get("ally_count", 5):
        raise ValueError("无效的攻击者序号")
    target = step.get("target")
    if step["action"] != "play_card" and not target:
        raise ValueError("必须指定目标")
    if target and target["type"].endswith("_follower"):
        index, count = target.get("index"), target.get("count", 5)
        if type(index) is not int or type(count) is not int or not 1 <= index <= count <= 5:
            raise ValueError("无效的随从目标")
    if target and step["action"] == "attack" and not target["type"].startswith("enemy_"):
        raise ValueError("请选择敌方目标")
    if target and step["action"] == "evolve" and target["type"] != "ally_follower":
        raise ValueError("请选择己方随从")
