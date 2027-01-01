from __future__ import annotations

import json
import re
from pathlib import Path

from runtime.game_text import solution_text, tutorial_tabs

from .models import Solution, SolutionError


VALID_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class SolutionRepository:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    @classmethod
    def for_project(cls, project_root: Path) -> "SolutionRepository":
        """同时兼容源码目录和 tools/install.py 生成的发布目录。"""
        root = project_root.resolve()
        candidates = (
            root / "assets" / "resource" / "solutions",
            root / "resource" / "solutions",
        )
        for candidate in candidates:
            if candidate.is_dir():
                return cls(candidate)
        raise SolutionError("找不到解法目录（assets/resource/solutions 或 resource/solutions）")

    def document(self, solution_id: str) -> dict:
        if not isinstance(solution_id, str) or not VALID_ID.fullmatch(solution_id):
            raise SolutionError(f"非法解法 ID: {solution_id!r}")

        path = (self.root / f"{solution_id}.json").resolve()
        if path.parent != self.root:
            raise SolutionError("解法路径越界")
        if not path.is_file():
            raise SolutionError(f"找不到解法文件: {path.name}")

        try:
            source = path.read_text(encoding="utf-8")
            strings = None

            def translate(fields: dict) -> dict:
                nonlocal strings
                for key, value in fields.items():
                    if isinstance(value, str) and value.startswith("$game."):
                        if key not in {"display_name", "name_pattern", "pattern", "tutorial_prompt",
                                       "material_prompt", "card_name"}:
                            raise ValueError(f"Unexpected game text field: {key}")
                        if value.startswith("$game.tab."):
                            tab_id = fields.get("tab_id")
                            if (fields.get("scope") != "tab" or not isinstance(tab_id, str)
                                    or key not in ("display_name", "pattern") or value != f"$game.tab.{key}"):
                                raise ValueError(f"Invalid tutorial tab reference: {value}")
                            text = tutorial_tabs(self.root.parent.parent).get(tab_id, {}).get(key)
                        else:
                            if strings is None:
                                strings = solution_text(self.root.parent.parent, solution_id)
                            text = strings.get(value.removeprefix("$game."))
                        if not isinstance(text, str) or not text.strip():
                            raise ValueError(f"Missing game text: {value}")
                        fields[key] = text
                return fields

            return json.loads(source, object_hook=translate)
        except (OSError, ValueError) as exc:
            raise SolutionError(f"无法读取解法 {solution_id}: {exc}") from exc

    def load(self, solution_id: str) -> Solution:
        solution = Solution.from_dict(self.document(solution_id))
        if solution.id != solution_id:
            raise SolutionError(
                f"文件名对应 ID {solution_id!r}，但文件内 ID 为 {solution.id!r}"
            )
        return solution


def validate_solution(
    project_root: Path,
    solution_id: str,
    *,
    category: str | None = None,
    skip_completed: bool = False,
    reset_before_execute: bool = False,
    start_step: int = 1,
    require_list: bool = False,
) -> Solution:
    """Check the complete request before connecting, navigating or resetting."""
    solution = SolutionRepository.for_project(project_root).load(solution_id)
    if category is not None and category != solution.category:
        raise SolutionError(f"解法 {solution_id} 的类别为 {solution.category}，与请求的 {category} 不符")
    if type(start_step) is not int or not 1 <= start_step <= len(solution.steps):
        raise SolutionError(f"起始步骤必须是 1 到 {len(solution.steps)} 之间的整数")
    if not all(type(value) is bool for value in (skip_completed, reset_before_execute, require_list)):
        raise SolutionError("跳过、重置和列表选项必须为布尔值")
    if solution.category != "puzzle" and (reset_before_execute or skip_completed):
        raise SolutionError("只有盘面解密支持重置或跳过已完成关卡")
    if (require_list or skip_completed) and solution.navigation is None:
        raise SolutionError(f"解法 {solution_id} 缺少列表导航")
    if require_list and (reset_before_execute or start_step != 1):
        raise SolutionError("批量执行不能重置或从中途开始")
    if sum((skip_completed, reset_before_execute, start_step != 1)) > 1:
        raise SolutionError("跳过已完成、调试重置和中途续跑不能组合使用")
    return solution
