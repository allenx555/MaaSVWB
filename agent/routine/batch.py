"""Run a validated solution list in one Maa callback and one device session."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from maa.context import Context

from routine.config import PUZZLE_RETRY_COUNTS, Plan
from routine.device import Blocked, Cancelled
from routine.runner import Outcome, RoutineRunner
from runtime.backend import MaaBackend
from runtime.i18n import tr
from runtime.paths import load_layout, resolve_project_root
from runtime.puzzle_batch import PuzzleListScanner
from runtime.puzzle_identity import puzzle_catalog
from runtime.runner import SkippedPuzzle, run_solution
from solution_engine.models import SolutionError
from solution_engine.repository import validate_solution


def batch_plan(root: Path, category: str, selection: str, *, scan_puzzle_list: bool = False,
               puzzle_retries: int = 0, skip_failed_puzzles: bool = False) -> Plan:
    ids = tuple(selection.split(","))
    if category not in ("puzzle", "tutorial") or len(ids) != len(set(ids)) or not all(ids):
        raise ValueError(tr("runner.batchEntries"))
    if scan_puzzle_list and category != "puzzle":
        raise ValueError(tr("runner.puzzleListOrderOnly"))
    if (type(puzzle_retries) is not int or puzzle_retries not in PUZZLE_RETRY_COUNTS or type(skip_failed_puzzles) is not bool
            or category != "puzzle" and (puzzle_retries or skip_failed_puzzles)):
        raise ValueError(tr("runner.puzzleOptions"))
    for name in ids:
        validate_solution(root, name, category=category, require_list=True)
    return Plan(f"batch_{category}", ids, finish="stay", category=category, scan_puzzle_list=scan_puzzle_list,
                puzzle_retries=puzzle_retries, skip_failed_puzzles=skip_failed_puzzles)


def execute_batch(context: Context, run: RoutineRunner, stopped: Callable[[], bool]) -> bool:
    scanner: PuzzleListScanner | None = None
    completed = False

    def check() -> None:
        if stopped() or context.tasker.stopping:
            raise Cancelled()

    def select_next(pending: tuple[str, ...]) -> str:
        nonlocal scanner, completed
        try:
            if scanner is None:
                root = resolve_project_root()
                scanner = PuzzleListScanner(MaaBackend(context, load_layout(root), checkpoint=check), root, pending)
            selection = scanner.select_first(pending)
            completed = selection.completed
            return selection.solution_id
        except SolutionError as error:
            check()
            raise Blocked(str(error)) from error

    def solve(name: str) -> Outcome:
        try:
            played = not completed and run_solution(
                context, name, category=run.plan.category, skip_completed=run.plan.category == "puzzle",
                require_list=True, allow_menu=scanner is None and name == run.plan.tasks[0],
                visible_only=scanner is not None, checkpoint=check,
                puzzle_retries=run.plan.puzzle_retries, skip_failed_puzzles=run.plan.skip_failed_puzzles,
            )
        except SkippedPuzzle as error:
            check()
            return Outcome("partial", tr("runner.skippedPuzzle", name, error), "solution_failed")
        except SolutionError as error:
            check()
            return Outcome("failed", str(error), "solution_failed")
        if not played:
            if any(item["id"] == name and item["series"] == "解谜" for item in puzzle_catalog()):
                return Outcome("succeeded", tr("runner.completeSkipped", name), "already_completed")
            return Outcome("succeeded", tr("runner.alreadyCompleteClaimedSkipped", name), "already_claimed")
        return Outcome("succeeded", tr("runner.completedReturnedList", name), "solved")

    return run.execute({name: partial(solve, name) for name in run.plan.tasks}, check, lambda: None,
                       select_next=select_next if run.plan.scan_puzzle_list else None)
