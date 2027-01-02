from __future__ import annotations

import logging
import time
from collections.abc import Callable

from maa.context import Context

from pipeline_nodes import (
    PUZZLE_DIALOG,
    PUZZLE_DIALOG_NEXT,
    PUZZLE_GOAL,
    PUZZLE_LEAVE,
    PUZZLE_LEAVE_CONFIRM,
    PUZZLE_LIST,
    PUZZLE_MENU_BUTTON,
    PUZZLE_OPENING,
    PUZZLE_OPERABLE,
    PUZZLE_REWARD,
    PUZZLE_TIPS,
    TUTORIAL_ADVANCE,
    TUTORIAL_CONFIRM,
    TUTORIAL_CONFIRM_ENABLED,
    TUTORIAL_LEADER_OPERABLE,
    TUTORIAL_LIST,
    TUTORIAL_NAME,
    TUTORIAL_TAB,
)
from routine.config import PUZZLE_RETRY_COUNTS
from routine.device import Blocked, uses_pc_mouse
from solution_engine.executor import SolutionExecutor
from solution_engine.layout import BoardLayout
from solution_engine.models import Solution, SolutionError
from solution_engine.repository import validate_solution

from .backend import MaaBackend
from .control_settings import prepare_controls
from .events import emit_event
from .i18n import tr
from .paths import load_layout, resolve_project_root
from .puzzle_identity import PuzzleIdentity
from .puzzle_navigator import ListNavigationNodes, PuzzleNavigator
from .solo_menu import open_solo_list
from .tutorial import tutorial_edition, wait_prompt


LOGGER = logging.getLogger("maasvwb.solution")


class SkippedPuzzle(SolutionError):
    """The attempt failed, but the puzzle list is ready for the next item."""


def _recover_puzzle_list(backend: MaaBackend, identity: PuzzleIdentity | None) -> None:
    """Only leave a board whose opening was verified in this attempt."""
    # An overlay can leave both the title and the reset label readable. Require
    # the bright menu icon as well, on two fresh frames, before clicking it.
    previous = ""
    for _ in range(12):
        if backend.is_stopping():
            raise SolutionError("已停止解密")
        frame = backend.capture_frame()
        listed = backend.probe(PUZZLE_LIST, frame)
        if listed:
            if previous == "list":
                return
            previous = "list"
        elif (listed is False and identity and backend.verify(PUZZLE_MENU_BUTTON, frame)
              and backend.verify(PUZZLE_OPERABLE, frame)):
            identity.require_title(backend, frame)
            if previous == "board":
                break
            previous = "board"
        else:
            previous = ""
        time.sleep(0.3)
    else:
        raise SolutionError("未确认盘面解密列表或本次执行的关卡")

    if not backend.tap(*backend.layout.fixed_point("puzzle_menu")):
        raise SolutionError("未能打开对战菜单")
    if not backend.tap_recognition(PUZZLE_LEAVE, 5_000):
        raise SolutionError("未确认对战菜单中的「返回选择解谜」")
    if not backend.tap_recognition(PUZZLE_LEAVE_CONFIRM, 5_000):
        raise SolutionError("未确认返回选择解谜的提示")
    if not backend.wait_recognition(PUZZLE_LIST, 20_000, 300):
        raise SolutionError("退出关卡后未确认盘面解密列表")


def wait_for_puzzle_list(
    backend: MaaBackend,
    reward_continue: tuple[int, int] | None,
    timeout_ms: int = 60_000,
    interval_ms: int = 500,
) -> bool:
    """等待返回盘面解密列表，并处理首次通关的奖励领取页。"""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if backend.is_stopping():
            return False
        frame = backend.capture_frame()
        listed = backend.probe(PUZZLE_LIST, frame)
        if listed:
            return True
        if reward_continue is not None and listed is False and backend.verify(PUZZLE_REWARD, frame):
            LOGGER.info("[完成] 检测到首次通关奖励，点击继续")
            if not backend.tap(*reward_continue):
                return False
        time.sleep(interval_ms / 1000)
    return False


def wait_for_tutorial_list(
    backend: MaaBackend,
    advance_point: tuple[int, int],
    timeout_ms: int = 60_000,
    interval_ms: int = 700,
) -> bool:
    """推进教程结束对白，直到返回对战教程列表。"""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if backend.is_stopping():
            return False
        frame = backend.capture_frame()
        listed = backend.probe(TUTORIAL_LIST, frame)
        if listed:
            return True
        if listed is False and backend.verify(TUTORIAL_ADVANCE, frame) and not backend.tap(*advance_point):
            return False
        time.sleep(interval_ms / 1000)
    return False


def reset_puzzle_for_debug(backend: MaaBackend, layout: BoardLayout, identity: PuzzleIdentity) -> None:
    """从关卡内点击左侧重置按钮；只供显式调试流程调用。"""
    frame = backend.capture_frame()
    if identity.repeated or frame is None or not backend.verify(PUZZLE_OPERABLE, frame):
        raise SolutionError("未确认盘面可操作，停止调试重置")
    identity.require_title(backend, frame)
    LOGGER.info("[调试] 点击左侧重置按钮")
    if not backend.tap(*layout.fixed_point("puzzle_reset")):
        raise SolutionError("调试重置盘面失败")
    time.sleep(1_200 / 1000)


def _prompt(default: str) -> str:
    # On desktop the target beneath a dismissed overlay can open its details
    # and hide the board title. Keep the pointer away from leaders and followers.
    return "puzzle_prompt_blank" if uses_pc_mouse() else default


def dismiss_puzzle_goal(backend: MaaBackend, layout: BoardLayout, identity: PuzzleIdentity) -> None:
    """关闭新入场的中央目标提示，避免首个战斗手势被提示吞掉。"""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not backend.is_stopping():
        frame = backend.capture_frame()
        visible = backend.probe(PUZZLE_GOAL, frame)
        if visible is False:
            return
        if visible:
            break
        time.sleep(0.25)
    else:
        raise SolutionError("未能确认盘面解谜目标提示状态")
    identity.require_title(backend, frame, goal=True)
    LOGGER.info("[开场] 关闭盘面解谜目标提示")
    if not backend.tap(*layout.fixed_point(_prompt("puzzle_goal_dismiss"))):
        raise SolutionError("关闭盘面解谜目标提示失败")
    if not backend.wait_recognition_gone(PUZZLE_GOAL, 5_000, 250):
        raise SolutionError("未能确认盘面解谜目标提示消失")
    # OCR 文字先消失，淡出遮罩仍会吞掉紧接着的拖动。
    time.sleep(1.0)


def dismiss_puzzle_tutorial(backend: MaaBackend, layout: BoardLayout) -> None:
    """首次学习基本能力时，教学对话和能力说明会遮挡已显示重置按钮的盘面。"""
    clear_frames = 0
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline and not backend.is_stopping():
        frame = backend.capture_frame()
        point = None
        tips = backend.probe(PUZZLE_TIPS, frame)
        dialog = backend.probe(PUZZLE_DIALOG, frame) if tips is False else None
        if tips:
            point = "puzzle_tips_close"
        elif dialog:
            if backend.verify(PUZZLE_DIALOG_NEXT, frame):
                point = _prompt("dialog_advance")
        elif dialog is False and backend.verify(PUZZLE_OPERABLE, frame):
            clear_frames += 1
            if clear_frames >= 2:
                return
            time.sleep(0.6)
            continue
        clear_frames = 0
        if point:
            LOGGER.info("[开场] 推进基本能力教学 %s", point)
            if not backend.tap(*layout.fixed_point(point)):
                raise SolutionError("推进基本能力教学失败")
        time.sleep(1.2 if point else 0.3)
    raise SolutionError("未确认基本能力教学已结束")


def _select_puzzle(
    navigator: PuzzleNavigator,
    navigation: dict,
    list_categories: list[dict],
    layout: BoardLayout,
    search_swipes: int,
    skip_completed: bool,
) -> str | None:
    list_top = layout.fixed_point("puzzle_list_top")
    list_bottom = layout.fixed_point("puzzle_list_bottom")
    for category in list_categories:
        LOGGER.info("确认类别展开状态：%s", category["display_name"])
        if not navigator.activate_category(
            category,
            list_top,
            list_bottom,
            search_swipes,
            navigation["name_pattern"],
        ):
            return None
    return navigator.select_puzzle(
        navigation["name_pattern"],
        *layout.fixed_point("puzzle_confirm"),
        list_top,
        list_bottom,
        search_swipes if navigator.nodes.name == TUTORIAL_NAME else min(search_swipes, 6),
        skip_completed=skip_completed,
    )


def run_solution(
    context: Context,
    solution_id: str,
    *,
    category: str | None = None,
    skip_completed: bool = False,
    reset_before_execute: bool = False,
    start_step: int = 1,
    require_list: bool = False,
    allow_menu: bool = True,
    visible_only: bool = False,
    puzzle_retries: int = 0,
    skip_failed_puzzles: bool = False,
    checkpoint: Callable[[], None] | None = None,
    before_first_input: Callable[[], None] | None = None,
    on_ready: Callable[[MaaBackend, Solution, SolutionExecutor], None] | None = None,
) -> bool:
    project_root = resolve_project_root()
    solution = validate_solution(
        project_root, solution_id, category=category,
        skip_completed=skip_completed, reset_before_execute=reset_before_execute,
        start_step=start_step, require_list=require_list,
    )
    if type(puzzle_retries) is not int or puzzle_retries not in PUZZLE_RETRY_COUNTS:
        raise SolutionError("失败重试次数必须是 0 到 3 之间的整数")
    if type(skip_failed_puzzles) is not bool or (skip_failed_puzzles and not require_list):
        raise SolutionError("只有批量盘面解密可以跳过失败关卡")
    if (puzzle_retries or skip_failed_puzzles) and (
        solution.category != "puzzle" or not solution.navigation or reset_before_execute or start_step != 1 or on_ready
    ):
        raise SolutionError("失败重试和跳过仅支持从头运行的盘面解密")
    layout = load_layout(project_root)
    backend = MaaBackend(context, layout, checkpoint=checkpoint, before_first_input=before_first_input)
    identity = PuzzleIdentity.for_solution(solution) if solution.category == "puzzle" else None
    attempt = 0
    while True:
        ready = False
        try:
            # A return can reorder the list or collapse the original group.
            # Search for the same ID afresh, even in automatic list order.
            ready = _enter_solution(
                backend, layout, solution, identity, skip_completed=skip_completed,
                reset_before_execute=reset_before_execute, start_step=start_step, interactive=on_ready is not None,
                require_list=require_list or attempt > 0, allow_menu=allow_menu and attempt == 0,
                visible_only=visible_only and attempt == 0,
            )
            if not ready:
                return False
            _play_solution(backend, layout, solution, identity, start_step, on_ready)
            return True
        except SolutionError as error:
            if not identity or (attempt >= puzzle_retries and not skip_failed_puzzles) or backend.is_stopping():
                raise
            emit_event("solution", f"{solution.name} 执行失败，正在确认能否返回列表：{error}",
                       state="recovering", name=solution.id)
            try:
                _recover_puzzle_list(backend, identity if ready else None)
            except SolutionError as recovery:
                raise Blocked(f"{solution.name} 执行失败：{error}。{recovery}，停止执行") from recovery
            if backend.is_stopping():
                raise
            if attempt >= puzzle_retries:
                raise SkippedPuzzle(f"{solution.name}，{error}") from error
            attempt += 1
            emit_event("solution", f"{solution.name} 第 {attempt}/{puzzle_retries} 次重试，从头执行",
                       state="retrying", name=solution.id, attempt=attempt)


def _enter_solution(
    backend: MaaBackend, layout: BoardLayout, solution: Solution, identity: PuzzleIdentity | None, *,
    skip_completed: bool, reset_before_execute: bool, start_step: int, interactive: bool,
    require_list: bool, allow_menu: bool, visible_only: bool,
) -> bool:
    list_node = PUZZLE_LIST
    list_label = tr("desktopOptions.puzzles")
    navigator = PuzzleNavigator(backend, identity=identity)
    if solution.category == "tutorial":
        list_node = TUTORIAL_LIST
        list_label = tr("desktopOptions.battleTutorials")
        navigator = PuzzleNavigator(
            backend,
            ListNavigationNodes(
                name=TUTORIAL_NAME,
                tab=TUTORIAL_TAB,
                category=TUTORIAL_NAME,
                confirm=TUTORIAL_CONFIRM,
                confirm_enabled=TUTORIAL_CONFIRM_ENABLED,
            ),
            tutorial_edition=tutorial_edition(solution.id),
        )

    frame = backend.capture_frame()
    entered_from_list = solution.navigation is not None and backend.verify(list_node, frame)
    if (not entered_from_list and solution.navigation is not None and allow_menu and not visible_only
            and start_step == 1 and not reset_before_execute):
        entered_from_list = open_solo_list(backend, frame, list_node)
    if entered_from_list and reset_before_execute and interactive:
        raise SolutionError("交互调试重置必须从目标关卡内开始")
    if entered_from_list and start_step != 1:
        raise SolutionError("中途续跑必须从对应关卡内开始")
    if not entered_from_list:
        if require_list or visible_only:
            raise SolutionError(tr("navigation.startFromHome", list_label))
        if identity and identity.repeated:
            raise SolutionError("同名关卡无法仅凭盘面确认系列和分类，请从盘面解密列表启动")
        # A guided step (including a debug resume) must see its instruction
        # before acting. Legacy recordings can only synchronize at step 1.
        first = solution.steps[start_step - 1]
        waits_for_tutorial = solution.category == "tutorial" and (
            first.get("tutorial_prompt") or (
                start_step == 1 and first.get("action") == "wait" and first.get("wait_for")
            )
        )
        if not waits_for_tutorial:
            ready_node = PUZZLE_OPERABLE if identity else TUTORIAL_LEADER_OPERABLE
            if not backend.verify(ready_node, frame):
                if not identity or start_step > 1 or not backend.verify(PUZZLE_GOAL, frame):
                    raise SolutionError(tr("navigation.listOrStage", list_label))
                dismiss_puzzle_goal(backend, layout, identity)
            elif identity:
                identity.require_title(backend, frame)
            if reset_before_execute and identity:
                reset_puzzle_for_debug(backend, layout, identity)

    if solution.navigation is not None:
        display_name = solution.navigation["display_name"]
        if entered_from_list:
            categories = solution.navigation.get("categories", [])
            tab_categories = [item for item in categories if item["scope"] == "tab"]
            list_categories = [item for item in categories if item["scope"] == "list"]
            list_top = layout.fixed_point("puzzle_list_top")
            list_bottom = layout.fixed_point("puzzle_list_bottom")
            search_swipes = solution.navigation.get("search_swipes", 20)

            if visible_only:
                LOGGER.info("[批量选关] 复核当前列表中的题目：%s", display_name)
            else:
                if not navigator.confirm_categories(tab_categories, list_top, list_bottom, search_swipes):
                    raise SolutionError(tr("navigation.categories", list_label))
                LOGGER.info("[导航 1/3] 已确认%s固定标签", list_label)
                LOGGER.info("[导航 2/3] 确认列表类别")
                LOGGER.info("[导航 3/3] 查找题目：%s", display_name)
            for attempt in range(2):
                if backend.is_stopping():
                    raise SolutionError(tr("puzzleBatch.stopped"))
                if attempt:
                    LOGGER.info("[导航重试] 重新确认类别并查找题目")
                if visible_only:
                    # Recheck the current row without opening a tab or searching beyond this page.
                    group = list_categories[0] if identity and identity.repeated and list_categories else None
                    selection = navigator.select_puzzle(
                        solution.navigation["name_pattern"], *layout.fixed_point("puzzle_confirm"),
                        list_top, list_bottom, 0, skip_completed=skip_completed, visible_category=group,
                    )
                else:
                    selection = _select_puzzle(
                        navigator, solution.navigation, list_categories, layout, search_swipes,
                        skip_completed and solution.category == "puzzle",
                    )
                if selection == "completed":
                    LOGGER.info("[跳过] 已完成：%s", display_name)
                    return False
                if selection == "selected":
                    break
            else:
                raise SolutionError(tr("navigation.stageNotFound", list_label, display_name))
            time.sleep(solution.navigation.get("entry_wait_ms", 3500) / 1000)

        should_sync_opening = (
            solution.category != "tutorial"
            and (entered_from_list or start_step == 1)
        )
        if should_sync_opening:
            LOGGER.info("[开场] 正在跳过教程提示并等待可操作盘面")
        if should_sync_opening and not backend.skip_dialogue(
            PUZZLE_OPENING,
            *layout.fixed_point("dialog_advance"),
            60,
            350,
            2,
            ready_grace_ms=3000 if entered_from_list else 0,
        ):
            raise SolutionError("进入关卡后未能识别到可操作盘面")
        if should_sync_opening and identity:
            dismiss_puzzle_goal(backend, layout, identity)
            if solution.id == "puzzle_001" or solution.id.startswith("spec_basic_"):
                dismiss_puzzle_tutorial(backend, layout)
            if not backend.wait_recognition(PUZZLE_OPERABLE, 5_000, 250):
                raise SolutionError("进入关卡后未能确认重置按钮和左上角题名")
            LOGGER.info("[开场] 已进入可操作状态")
        elif solution.category != "tutorial":
            LOGGER.info("[调试] 从第 %d 步继续，跳过开场状态同步", start_step)
        else:
            LOGGER.info("[教程] 等待教学指引")

    if identity:
        board = backend.capture_frame()
        if board is None or not backend.verify(PUZZLE_OPERABLE, board):
            raise SolutionError("未确认可操作的盘面解密关卡，停止执行")
        identity.require_title(backend, board)
        if start_step == 1:
            identity.require_opening(backend, board)
    return True


def _play_solution(
    backend: MaaBackend, layout: BoardLayout, solution: Solution, identity: PuzzleIdentity | None, start_step: int,
    on_ready: Callable[[MaaBackend, Solution, SolutionExecutor], None] | None,
) -> None:
    if identity:
        try:
            prepare_controls(backend, "puzzle", check_identity=lambda frame: identity.require_title(backend, frame))
        except SolutionError as error:
            # A failed panel or title check cannot authorize reopening the menu for a retry.
            raise Blocked(str(error)) from error
    # The redraw screen has no battle menu. Its swipes and confirmation
    # are independent of the PC bindings, so leave the batch cache untouched.
    elif any(step["action"] not in {"mulligan", "confirm_mulligan"} for step in solution.steps[start_step - 1:]):
        prepare_controls(backend, "tutorial")
    LOGGER.info("开始执行解法: %s (%s)", solution.id, solution.name)
    emit_event("solution", tr("solution.start", solution.name), state="starting", name=solution.id)
    LOGGER.info("[解法] 开始执行：%s", solution.name)
    executor = SolutionExecutor(backend, LOGGER, layout, pc_mouse=uses_pc_mouse())
    if on_ready:
        on_ready(backend, solution, executor)
    executor.execute(solution, start_step=start_step)
    LOGGER.info("解法执行完成: %s", solution.id)

    if solution.navigation is not None and solution.category == "puzzle":
        LOGGER.info("[完成] 解法动作已执行，等待返回盘面解密列表")
        # The standalone 解谜 tab has no reward step. Only observe its return.
        reward = None if identity and identity.series == "解谜" else layout.fixed_point("puzzle_reward_continue")
        if not wait_for_puzzle_list(backend, reward):
            raise SolutionError(f"执行第 {len(solution.steps)} 步后 60 秒内未返回盘面解密列表，未确认通关")
    elif solution.navigation is not None and solution.category == "tutorial":
        LOGGER.info("[完成] 教程动作已执行，推进结束对白并等待返回教程列表")
        if any("tutorial_prompt" in step for step in solution.steps):
            if not wait_prompt(backend, "", finish=True):
                raise SolutionError("未能确认教程结束")
        elif not wait_for_tutorial_list(
            backend, layout.fixed_point(_prompt("dialog_advance"))
        ):
            raise SolutionError("教程完成后 60 秒内未返回对战教程列表")
    emit_event("solution", tr("runner.solutionStepsCompleted", solution.name), state="succeeded", name=solution.id)
