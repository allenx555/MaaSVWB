"""Evidence required to associate a selected list entry with the playable board."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from pipeline_nodes import PUZZLE_TITLE
from solution_engine.models import Solution, SolutionError

from .paths import find_resource_root

if TYPE_CHECKING:
    from .backend import MaaBackend


@lru_cache(maxsize=4)
def _catalog_items(text: str) -> tuple[dict[str, str], ...]:
    # Cache parsing by content so edits and file replacements are immediately visible.
    return tuple(json.loads(text)["items"])


def catalog_items(path: Path) -> tuple[dict[str, str], ...]:
    return _catalog_items(path.read_text(encoding="utf-8"))


def puzzle_catalog() -> tuple[dict[str, str], ...]:
    return catalog_items(find_resource_root().parent / "catalog" / "puzzle_catalog.json")


@dataclass(frozen=True)
class PuzzleIdentity:
    title_pattern: str
    series: str
    repeated: bool
    opening: dict[str, int]

    @classmethod
    def for_solution(cls, solution: Solution) -> "PuzzleIdentity":
        items = puzzle_catalog()
        target = next((item for item in items if item["id"] == solution.id), None)
        if target is None:
            raise SolutionError(f"未在盘面解密目录中确认关卡 {solution.id}")
        nav = solution.navigation
        pattern = re.escape(target["name"])
        if nav:
            pattern = nav["name_pattern"]
            categories = nav.get("categories", [])
            tabs = [c["display_name"] for c in categories if c["scope"] == "tab"]
            groups = [unicodedata.normalize("NFKC", c["display_name"]) for c in categories if c["scope"] == "list"]
            expected_groups = [unicodedata.normalize("NFKC", target["group"])] if target.get("group") else []
            if (nav["display_name"] != target["name"] or not re.search(pattern, target["name"])
                    or target["series"] not in tabs
                    or groups != expected_groups):
                raise SolutionError(f"关卡 {solution.id} 的导航题名、系列或分类与目录不符")
        # Count catalog entries, including those that do not have a solution yet.
        repeated = sum(bool(re.search(pattern, item["name"])) for item in items) > 1
        opening = dict(nav.get("opening", {})) if nav else {}
        if repeated and "hand_count" in solution.steps[0]:
            opening["hand_count"] = solution.steps[0]["hand_count"]
        if repeated and not opening:
            raise SolutionError("同名关卡缺少开场盘面特征")
        return cls(pattern, target["series"], repeated, opening)

    def require_title(self, backend: MaaBackend, frame, *, goal: bool = False) -> None:
        params: dict = {"expected": self.title_pattern}
        if goal:
            # During the goal overlay the title moves from the top left to the center.
            params["roi"] = list(backend.layout.region("puzzle_goal_title"))
        detail = backend.recognize(PUZZLE_TITLE, {PUZZLE_TITLE: params}, frame=frame)
        # OCR can split 【爆能强化】【模式】 across boxes. Reread the same line
        # only when no box matched and the pattern identifies one catalog entry.
        if (not self.repeated and detail is not None and not detail.hit
                and not getattr(detail, "filtered_results", ()) and len(getattr(detail, "all_results", ())) > 1):
            detail = backend.recognize(
                PUZZLE_TITLE, {PUZZLE_TITLE: {**params, "only_rec": True}}, frame=frame
            )
        text = getattr(getattr(detail, "best_result", None), "text", "")
        if (not detail or not detail.hit or not isinstance(text, str) or not re.search(self.title_pattern, text)
                or len(getattr(detail, "filtered_results", ())) > 1):
            raise SolutionError("未确认目标题名，停止操作，请从盘面解密列表重新进入")

    def require_opening(self, backend: MaaBackend, frame) -> None:
        if "hand_count" in self.opening and backend.read_hand_count(frame=frame) != self.opening["hand_count"]:
            raise SolutionError("未确认目标关卡的开场手牌数")
        if "energy" in self.opening:
            energy = backend.read_energy_points(frame=frame)
            if energy is None or energy[0] != self.opening["energy"]:
                raise SolutionError("未确认目标关卡的开场能量")
        if ("enemy_followers" in self.opening
                and backend.read_follower_count("enemy", frame=frame) != self.opening["enemy_followers"]):
            raise SolutionError("未确认目标关卡的开场敌方随从数")
