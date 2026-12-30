"""Run a validated solution list in one Maa callback and one device session."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from maa.context import Context

from routine.config import Plan
from routine.device import Cancelled
from routine.runner import Outcome, RoutineRunner
from runtime.puzzle_identity import puzzle_catalog
from runtime.runner import run_solution
from solution_engine.models import SolutionError
from solution_engine.repository import validate_solution


def batch_plan(root: Path, category: str, selection: str) -> Plan:
    ids = tuple(selection.split(","))
    if category not in ("puzzle", "tutorial") or len(ids) != len(set(ids)) or not all(ids):
        raise ValueError("批量任务需要同类、非空且不重复的解法")
    for name in ids:
        validate_solution(root, name, category=category, require_list=True)
    return Plan(f"batch_{category}", ids, finish="stay", category=category)


def execute_batch(context: Context, run: RoutineRunner, stopped: Callable[[], bool]) -> bool:
    def check() -> None:
        if stopped() or context.tasker.stopping:
            raise Cancelled()

    def solve(name: str) -> Outcome:
        try:
            played = run_solution(
                context, name, category=run.plan.category, skip_completed=run.plan.category == "puzzle",
                require_list=True, allow_menu=name == run.plan.tasks[0], checkpoint=check,
            )
        except SolutionError as error:
            check()
            return Outcome("failed", str(error), "solution_failed")
        if not played:
            if any(item["id"] == name and item["series"] == "解谜" for item in puzzle_catalog()):
                return Outcome("succeeded", f"{name} 已完成，跳过", "already_completed")
            return Outcome("succeeded", f"{name} 已完成并领取，跳过", "already_claimed")
        return Outcome("succeeded", f"{name} 已执行并返回列表", "solved")

    return run.execute({name: partial(solve, name) for name in run.plan.tasks}, check, lambda: None)
