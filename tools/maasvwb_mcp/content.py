"""Offline catalog and solution validation shared by the server and the worker."""
from __future__ import annotations

import json
from typing import Any

from tools.validate_content import load_catalog, validate_document
from runtime.paths import load_layout
from solution_engine.layout import BoardLayout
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


_REQUIRED = {
    "tap": ("point",), "swipe": ("from", "to"), "wait": ("duration_ms",),
    "key": ("keycode",), "verify": ("pipeline_node",), "replay_mumu_script": ("script_name",),
    "play_card": ("hand_count", "hand_index"), "select_hand_card": ("hand_count", "hand_index"),
    "attack": ("attacker_index", "target"), "select_target": ("target",), "evolve": ("target",),
    "activate_amulet": ("ally_count", "amulet_index"), "select_choice": ("choice_count", "choice_index"),
}


def _check_step(solution: Solution, step: dict, layout: BoardLayout) -> None:
    """Check statically knowable executor arguments before navigation or any input."""
    action = step["action"]
    for key in _REQUIRED.get(action, ()):
        if key not in step:
            raise ValueError(f"{action} 缺少 {key}")
    if "change_roi" in step:
        layout.region(step["change_roi"])
    for key, value in step.items():
        # JSON Schema also accepts integral floats, but the executor needs integer indexes and delays.
        if (key.endswith(("_index", "_count", "_ms")) or key == "keycode") and type(value) is not int:
            raise ValueError(f"{key} 必须是整数")
    for key in ("point", "from", "to"):
        if key in step:
            point = step[key]
            if isinstance(point, str):
                point = solution.points.get(point)
            if not point or not all(type(v) is int and 0 <= v < bound
                                    for v, bound in zip(point, solution.reference_resolution)):
                raise ValueError(f"无效的坐标 {key}")
    if action in ("play_card", "fuse_card") or (action == "inspect_card" and "hand_index" in step):
        layout.indexed_point("hand", step["hand_count"], step["hand_index"])
    elif action == "select_hand_card":
        layout.indexed_point("hand_choices", step["hand_count"], step["hand_index"])
        if not step["hand_index"] <= step.get("source_hand_count", step["hand_count"]) <= 9:
            raise ValueError("无效的 source_hand_count")
    elif action == "select_choice":
        layout.indexed_point("choices", step["choice_count"], step["choice_index"])
    elif action == "activate_amulet":
        layout.indexed_point("ally_followers", step["ally_count"], step["amulet_index"])
    elif action == "attack":
        if not 1 <= step["attacker_index"] <= step.get("ally_count", 5) <= 5:
            raise ValueError("无效的攻击者序号")
        if "ally_count" in step:
            layout.indexed_point("ally_followers", step["ally_count"], step["attacker_index"])
    if action in ("fuse_card", "select_hand_cards"):
        for choice in step["choice_indices"]:
            layout.indexed_point("hand_choices", step["choice_count"], choice)

    target = step.get("target")
    if target is None:
        return
    kind = target["type"]
    if action == "attack" and not kind.startswith("enemy_"):
        raise ValueError("请选择敌方目标")
    if action == "evolve" and kind != "ally_follower":
        raise ValueError("请选择己方随从")
    if kind.endswith("_follower"):
        index, count = target.get("index"), target.get("count", 5)
        if type(index) is not int or type(count) is not int or not 1 <= index <= count <= 5:
            raise ValueError("无效的随从目标，请核对 target.index 和 target.count")
        if "count" in target:
            layout.indexed_point(kind + "s", count, index)
    else:
        layout.fixed_point(kind)


def _check_steps(solution: Solution, layout: BoardLayout) -> None:
    for index, step in enumerate(solution.steps, 1):
        try:
            _check_step(solution, step, layout)
        except ValueError as error:
            raise ValueError(f"第 {index} 步 {step['action']} 参数无效，{error}") from error


def validated(solution_id: str, start_step: int = 1, reset: bool = False) -> Solution:
    solution = validate_solution(ROOT, solution_id, start_step=start_step, reset_before_execute=reset)
    validate_document(get_solution(solution_id), "solution.schema.json", SOLUTIONS.root / f"{solution_id}.json")
    _check_steps(solution, load_layout(ROOT))
    if solution.id not in catalog(solution.category):
        raise ValueError("关卡 ID 与目录不符")
    if solution.category == "puzzle":
        from runtime.puzzle_identity import PuzzleIdentity
        PuzzleIdentity.for_solution(solution)
    return solution


def validate_manual(step: dict, category: str, layout: BoardLayout | None = None) -> None:
    if not isinstance(step.get("action"), str) or step["action"] not in MANUAL:
        raise ValueError("交互调试只允许 play_card、attack、select_target 和 evolve")
    allowed = {"action", "target", "hand_count", "hand_index", "ally_count", "attacker_index",
               "evolution_type", "expand_hand", "change_roi", "post_timeout_ms", "after_ms", "label"}
    if step.keys() - allowed:
        raise ValueError("交互动作包含未开放的字段")
    data = dict(id="debug", name="debug", category=category, reference_resolution=[1280, 720], steps=[step])
    validate_document(data, "solution.schema.json", SOLUTIONS.root / "debug.json")
    _check_steps(Solution.from_dict(data), layout or load_layout(ROOT))
    for field, limit in (("post_timeout_ms", 15000), ("after_ms", 3000), ("hand_count", 9),
                         ("hand_index", 9), ("ally_count", 5), ("attacker_index", 5)):
        if field in step and step[field] > limit:
            raise ValueError(f"无效的 {field}")
