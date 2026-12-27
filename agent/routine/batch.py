"""Run a validated solution list in one Maa callback and one device session."""
from __future__ import annotations

from functools import partial
from pathlib import Path

from maa.context import Context

from routine.config import Plan
from routine.journal import Cancelled
from routine.runner import Outcome, RoutineRunner
from runtime.runner import run_solution
from solution_engine.repository import SolutionRepository


def batch_plan(root: Path, category: str, selection: str) -> Plan:
    ids = tuple(selection.split(","))
    if category not in ("puzzle", "tutorial") or len(ids) != len(set(ids)) or not all(ids):
        raise ValueError("批量任务需要同类、非空且不重复的解法")
    repo = SolutionRepository.for_project(root)
    for name in ids:
        solution = repo.load(name)
        if solution.category != category or solution.navigation is None:
            raise ValueError(f"解法 {name} 不支持当前列表批量执行")
    return Plan(f"batch_{category}", ids, finish="stay", category=category)


def execute_batch(context: Context, run: RoutineRunner) -> bool:
    def check() -> None:
        if run.stopped() or context.tasker.stopping:
            raise Cancelled()

    def solve(name: str) -> Outcome:
        played = run_solution(context, name, skip_completed=run.plan.category == "puzzle",
                              require_list=True, checkpoint=check)
        if not played:
            return Outcome("succeeded", f"{name} 已完成并领取，跳过", "already_claimed")
        return Outcome("succeeded", f"{name} 已执行并返回列表", "solved")

    return run.execute({name: partial(solve, name) for name in run.plan.tasks}, check, lambda: None)
