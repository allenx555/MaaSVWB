from __future__ import annotations

import sys
import json
import tempfile
import unittest
import numpy as np
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import ANY, MagicMock, call, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from pipeline_nodes import (  # noqa: E402
    ACTIVATION_CONFIRM, ACTIVATION_DIALOG, BATTLE_END_CONFIRM, BATTLE_HAND_COST, BATTLE_INTERRUPTION, BATTLE_PLAYER_TURN,
    CURRENT_ENERGY, CURRENT_HAND_COUNT,
    DISCARD_PROMPT, END_TURN_CARD_INFO, FUSION_CARD_NAME, NAMED_FUSE_BUTTON,
    PUZZLE_DIALOG, PUZZLE_DIALOG_NEXT, PUZZLE_LIST, PUZZLE_OPENING, PUZZLE_OPERABLE, PUZZLE_TAB, PUZZLE_TIPS,
    TUTORIAL_ADVANCE, TUTORIAL_OK,
)
from routine import Platform  # noqa: E402
from routine.device import DeviceLease, uses_pc_mouse  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from runtime.puzzle_navigator import PuzzleNavigator  # noqa: E402
from runtime.runner import (  # noqa: E402
    dismiss_puzzle_goal,
    dismiss_puzzle_tutorial,
    reset_puzzle_for_debug,
    run_solution,
    wait_for_puzzle_list,
    wait_for_tutorial_list,
)
from solution_engine.executor import SolutionExecutor  # noqa: E402
from solution_engine.models import Solution, SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402
from actions.execute_solution import ExecuteSolution  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402


class _SuccessfulJob:
    succeeded = True

    def wait(self):
        return self


def _selected_frame(center: int) -> np.ndarray:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for x in (63, 514):
        frame[center-20:center+20, x:x+3] = [254, 241, 170]
    return frame


class SolutionRuntimeTests(unittest.TestCase):
    @patch("runtime.backend.time.sleep")
    def test_legacy_recording_requires_confirmed_prompt_disappearance(self, _sleep):
        node = "识别_学习巴巴洛丝皇家护卫提示"
        tutorial = Solution.from_dict(dict(
            id="legacy", category="tutorial", name="旧版回放", reference_resolution=[1280, 720],
            steps=[dict(action="wait", duration_ms=0, wait_for=node),
                   dict(action="wait", duration_ms=0, wait_until_gone=node, post_timeout_ms=15000),
                   dict(action="replay_mumu_script", script_name="tutorial_spec_latest_barbaros.mmor")],
        ))
        for hit in (None, True, False):
            backend, _, _ = self.make_backend([])
            detail = None if hit is None else SimpleNamespace(hit=hit)
            backend.context.run_recognition.side_effect = [SimpleNamespace(hit=True)] + [detail] * 20
            executor = SolutionExecutor(backend, layout=backend.layout)
            with (
                self.subTest(hit=hit),
                patch("runtime.backend.time.monotonic", side_effect=range(100)),
                patch.object(backend, "replay_mumu_script", return_value=True) as replay,
            ):
                if hit is False:
                    executor.execute(tutorial)
                    replay.assert_called_once_with("tutorial_spec_latest_barbaros.mmor")
                else:
                    with self.assertRaisesRegex(SolutionError, "消失"):
                        executor.execute(tutorial)
                    replay.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_artifact_fusion_requires_the_intended_card_before_selecting_materials(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("unlimited_artifact_02")
        for index, name in enumerate(("未来核心", "攻击创造物"), 1):
            backend, _, controller = self.make_backend([])
            controller.post_touch_move = MagicMock(return_value=_SuccessfulJob())
            backend.context.run_recognition.side_effect = None
            backend.context.run_recognition.return_value = SimpleNamespace(hit=False)
            with (
                self.subTest(index=index),
                patch.object(backend, "read_hand_count", return_value=8 - index),
                patch.object(backend, "hand_is_expanded", return_value=True),
                patch("runtime.backend.uses_pc_mouse", return_value=True),
                patch("runtime.backend.time.monotonic", side_effect=(i / 5 for i in range(100))),
                self.assertRaisesRegex(SolutionError, f"第 {index} 步.*{name}"),
            ):
                SolutionExecutor(backend, layout=backend.layout, pc_mouse=True).execute(puzzle, start_step=index)
            backend.context.run_recognition.assert_called_with(
                NAMED_FUSE_BUTTON, ANY, {FUSION_CARD_NAME: {"expected": name}},
            )
            controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_discard_validates_the_hand_on_the_prompt_frame(self, _sleep):
        solution = Solution.from_dict(dict(
            id="discard", name="弃牌", category="puzzle", reference_resolution=[1280, 720],
            steps=[dict(action="select_hand_card", hand_count=2, hand_index=2, discard=True)],
        ))
        for old, current in ((1, 2), (2, 1)):
            with self.subTest(old=old, current=current):
                backend, _, controller = self.make_backend([])
                transition, prompt = object(), object()
                backend.capture_frame = MagicMock(side_effect=[transition, prompt])

                def recognize(node, frame, _override):
                    if node == DISCARD_PROMPT:
                        return SimpleNamespace(hit=frame is prompt)
                    self.assertEqual(node, CURRENT_HAND_COUNT)
                    count = current if frame is prompt else old
                    return SimpleNamespace(hit=True, best_result=SimpleNamespace(text=str(count)))

                backend.context.run_recognition.side_effect = recognize
                executor = SolutionExecutor(backend, layout=backend.layout)
                if current == 2:
                    executor.execute(solution)
                    controller.post_click.assert_called_once_with(*backend.layout.indexed_point("hand_choices", 2, 2))
                else:
                    with self.assertRaisesRegex(SolutionError, "只有 1 张"):
                        executor.execute(solution)
                    controller.post_click.assert_not_called()
                backend.context.run_recognition.assert_called_with(CURRENT_HAND_COUNT, prompt, {})

    @patch("runtime.backend.time.sleep")
    def test_failed_selection_confirmation_blocks_the_next_step(self, _sleep):
        backend, _, controller = self.make_backend([])
        solution = Solution.from_dict(dict(
            id="selection", category="puzzle", name="选牌", reference_resolution=[1280, 720],
            steps=[dict(action="select_hand_cards", hand_count=3, choice_count=2, choice_indices=[1]),
                   dict(action="tap", point=[1, 1])],
        ))
        button = SimpleNamespace(hit=True, box=SimpleNamespace(x=200, y=300, w=100, h=50))
        # 已识别选牌窗口和亮起的提交按钮，随后无法确认窗口消失。
        backend.context.run_recognition.side_effect = [button, button] + [None] * 10
        with (
            patch.object(backend, "read_hand_count", return_value=3),
            patch("runtime.backend.time.monotonic", side_effect=range(100)),
            self.assertRaisesRegex(SolutionError, "等待选牌结算"),
        ):
            SolutionExecutor(backend, layout=backend.layout).execute(solution)
        self.assertEqual(controller.post_click.call_args_list, [
            call(*backend.layout.indexed_point("hand_choices", 2, 1)), call(250, 325),
        ])

    @patch("runtime.runner.time.sleep")
    def test_unknown_goal_cannot_be_skipped_before_or_after_dismissal(self, _sleep):
        for visible in (False, True):
            backend, _, controller = self.make_backend([])
            details = [SimpleNamespace(hit=True)] if visible else []
            backend.context.run_recognition.side_effect = details + [None] * 10
            with (
                self.subTest(visible=visible),
                patch("runtime.runner.time.monotonic", side_effect=range(100)),
                self.assertRaisesRegex(SolutionError, "目标提示"),
            ):
                dismiss_puzzle_goal(backend, backend.layout, MagicMock())
            self.assertEqual(controller.post_click.call_count, int(visible))

    @patch("runtime.runner.time.sleep")
    def test_unknown_teaching_overlay_cannot_expose_operable_board(self, _sleep):
        for unknown in (PUZZLE_TIPS, PUZZLE_DIALOG):
            backend, _, controller = self.make_backend([])
            backend.context.run_recognition.side_effect = lambda node, *_: (
                None if node == unknown else SimpleNamespace(hit=node == PUZZLE_OPERABLE)
            )
            with (
                self.subTest(unknown=unknown),
                patch("runtime.runner.time.monotonic", side_effect=range(0, 100, 10)),
                self.assertRaisesRegex(SolutionError, "教学"),
            ):
                dismiss_puzzle_tutorial(backend, backend.layout)
            controller.post_click.assert_not_called()

    @patch("runtime.runner.time.sleep")
    def test_failed_ready_check_cannot_authorize_a_fallback_tap(self, _sleep):
        for wait in (wait_for_puzzle_list, wait_for_tutorial_list):
            backend, _, controller = self.make_backend([])
            backend.context.run_recognition.side_effect = [None, SimpleNamespace(hit=True), SimpleNamespace(hit=True)]
            with self.subTest(wait=wait.__name__):
                self.assertTrue(wait(backend, (640, 635)))
                controller.post_click.assert_not_called()

        backend, _, controller = self.make_backend([])
        backend.context.run_recognition.side_effect = [None] + [SimpleNamespace(hit=True)] * 3
        self.assertTrue(backend.skip_dialogue("ready", 640, 635, 30, 350, 2))
        controller.post_click.assert_not_called()

    @patch("runtime.runner.time.sleep")
    def test_puzzle_goal_is_closed_only_when_visible(self, sleep: MagicMock) -> None:
        backend = MagicMock()
        backend.is_stopping.return_value = False
        layout = BoardLayout.load(
            PROJECT_ROOT / "assets/resource/layouts/default.json"
        )
        identity = MagicMock()
        backend.probe.return_value = False
        dismiss_puzzle_goal(backend, layout, identity)
        backend.tap.assert_not_called()
        sleep.assert_not_called()

        backend.probe.return_value = True
        backend.tap.return_value = True
        backend.wait_recognition_gone.return_value = True
        dismiss_puzzle_goal(backend, layout, identity)
        identity.require_title.assert_called_once_with(backend, backend.capture_frame.return_value, goal=True)
        backend.tap.assert_called_once_with(640, 370)
        backend.wait_recognition_gone.assert_called_once_with(
            "识别_盘面解密目标提示", 5_000, 250
        )
        sleep.assert_called_once_with(1.0)

    def test_puzzle_goal_must_disappear_before_solution(self) -> None:
        backend = MagicMock()
        backend.is_stopping.return_value = False
        layout = MagicMock()
        layout.fixed_point.return_value = (640, 370)
        backend.probe.return_value = True
        backend.tap.return_value = True
        backend.wait_recognition_gone.return_value = False
        with self.assertRaisesRegex(SolutionError, "未能确认盘面解谜目标提示消失"):
            dismiss_puzzle_goal(backend, layout, MagicMock())

    @patch("runtime.runner.time.sleep")
    def test_puzzle_waits_for_playable_board_after_dismissing_goal(self, _sleep):
        with (
            patch("runtime.runner.MaaBackend") as make_backend,
            patch("runtime.runner.PuzzleNavigator"),
            patch("runtime.runner._select_puzzle", return_value="selected"),
            patch("runtime.runner.SolutionExecutor") as executor,
        ):
            backend = make_backend.return_value
            backend.is_stopping.return_value = False
            backend.verify.side_effect = lambda node, *args: node in (
                "识别_盘面解密列表", "识别_盘面解密目标提示"
            )
            backend.probe.side_effect = backend.verify
            backend.wait_recognition.return_value = False
            backend.recognize.return_value.best_result.text = "学习中速梦魇吧！"
            with self.assertRaisesRegex(SolutionError, "未能确认重置按钮"):
                run_solution(MagicMock(), "spec_midrange_nightmare_01", require_list=True)
            self.assertEqual(backend.skip_dialogue.call_args.args[0], "识别_盘面解密开场")
            backend.tap.assert_called_once_with(640, 370)
            backend.wait_recognition.assert_called_once_with("识别_盘面解密可操作", 5_000, 250)
            executor.assert_not_called()

    def make_backend(self, hits: list[bool]) -> tuple[Any, PuzzleNavigator, Any]:
        controller = SimpleNamespace(
            cached_image=object(),
            post_screencap=MagicMock(side_effect=lambda: _SuccessfulJob()),
            post_click=MagicMock(side_effect=lambda _x, _y: _SuccessfulJob()),
            post_swipe=MagicMock(
                side_effect=lambda _x1, _y1, _x2, _y2, _duration: _SuccessfulJob()
            ),
        )
        context = SimpleNamespace(
            tasker=SimpleNamespace(controller=controller),
            run_recognition=MagicMock(
                side_effect=[SimpleNamespace(hit=hit) for hit in hits]
            ),
        )
        layout = BoardLayout.load(
            PROJECT_ROOT / "assets" / "resource" / "layouts" / "default.json"
        )
        backend = cast(Any, MaaBackend(cast(Any, context), layout))
        return backend, PuzzleNavigator(backend), controller

    def test_generated_card_requires_full_fan_and_two_consecutive_cost_matches(self):
        backend, _, controller = self.make_backend([])
        partial = np.zeros((720, 1280, 3), dtype=np.uint8)
        partial[588:613, 540:565] = [25, 185, 80]
        full = partial.copy()
        full[586:611, 676:701] = [25, 185, 80]
        backend.capture_frame = MagicMock(side_effect=[full, partial, full, full, None, full, full])
        backend._sleep_interruptible = MagicMock(return_value=True)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=True, best_result=SimpleNamespace(text=text))
            for text in ("1", "4", "1", "1", "1")
        ]
        self.assertTrue(backend.wait_hand_card_cost(2, 2, 1))
        self.assertEqual(backend.capture_frame.call_count, 7)
        for item in backend.context.run_recognition.call_args_list:
            self.assertEqual(item.args[0], BATTLE_HAND_COST)
            self.assertEqual(item.args[2][BATTLE_HAND_COST]["roi"], [676, 586, 24, 24])
        controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_missing_generated_card_or_stop_never_drags_or_selects_target(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("spec_barbaros_01")
        for stop in (False, True):
            with self.subTest(stop=stop):
                backend, _, controller = self.make_backend([])
                backend.read_hand_count = MagicMock(return_value=2)
                backend.hand_is_expanded = MagicMock(return_value=True)
                backend._sleep_interruptible = MagicMock(return_value=not stop)
                controller.cached_image = np.zeros((720, 1280, 3), dtype=np.uint8)
                with (patch("runtime.backend.time.monotonic", side_effect=[0, 0.1, 3.1]),
                      self.assertRaisesRegex(SolutionError, "第 2 步.*费用为 1")):
                    SolutionExecutor(backend, layout=backend.layout).execute(puzzle, start_step=2)
                controller.post_swipe.assert_not_called()
                controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_final_play_distinguishes_animation_from_spending_and_leaving_the_board(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("spec_barbaros_01")
        for case in ("unchanged", "spent", "fewer_cards", "transition", "unknown", "delayed"):
            with self.subTest(case=case):
                backend, _, controller = self.make_backend([])
                before = np.full((720, 1280, 3), 70, dtype=np.uint8)
                before[506:513, 768:793] = [60, 60, 182]
                before[588:613, 540:565] = before[586:611, 676:701] = [25, 185, 80]
                after = before + 4  # Pixel verification passes even if the card never moved.
                backend.capture_frame = lambda: after if controller.post_swipe.called else before
                backend.context.wait_freezes = MagicMock(return_value=True)
                backend._sleep_interruptible = MagicMock(return_value=True)

                def recognize(node, image, _override):
                    played = image is after
                    if node == CURRENT_ENERGY and played and case == "unknown":
                        return None
                    if node == BATTLE_PLAYER_TURN and played and case == "transition":
                        return SimpleNamespace(hit=False)
                    spent = case == "spent" or (case == "delayed" and backend._sleep_interruptible.call_count > 1)
                    text = {
                        CURRENT_HAND_COUNT: "1" if played and case == "fewer_cards" else "2",
                        CURRENT_ENERGY: "2/6" if played and spent else "3/6",
                        BATTLE_HAND_COST: "1",
                    }.get(node, "")
                    return SimpleNamespace(hit=True, best_result=SimpleNamespace(text=text))

                backend.context.run_recognition.side_effect = recognize
                executor = SolutionExecutor(backend, layout=backend.layout)
                if case == "unchanged":
                    with self.assertRaisesRegex(SolutionError, "第 2 步出牌未生效.*手牌数和能量点"):
                        executor.execute(puzzle, start_step=2)
                else:
                    executor.execute(puzzle, start_step=2)
                backend.context.wait_freezes.assert_called_once()
                controller.post_swipe.assert_called_once_with(750, 665, 640, 430, 350)
                controller.post_click.assert_called_once_with(640, 265)

    @patch("runtime.runner.time.sleep")
    def test_reward_screen_is_dismissed_before_waiting_for_puzzle_list(
        self, _sleep: MagicMock
    ) -> None:
        backend = MagicMock()
        backend.is_stopping.return_value = False
        backend.verify.side_effect = [False, True, False, False, True]
        backend.probe.side_effect = backend.verify
        backend.tap.return_value = True

        result = wait_for_puzzle_list(
            backend, (640, 650), timeout_ms=5_000, interval_ms=100
        )

        self.assertTrue(result)
        backend.tap.assert_called_once_with(640, 650)
        self.assertEqual(
            [item.args[0] for item in backend.verify.call_args_list],
            [
                "识别_盘面解密列表",
                "识别_盘面解密奖励领取",
                "识别_盘面解密列表",
                "识别_盘面解密奖励领取",
                "识别_盘面解密列表",
            ],
        )

    @patch("runtime.runner.time.sleep")
    def test_reward_screen_is_retried_until_it_disappears(
        self, _sleep: MagicMock
    ) -> None:
        backend = MagicMock()
        backend.is_stopping.return_value = False
        backend.verify.side_effect = [False, True, False, True, True]
        backend.probe.side_effect = backend.verify
        backend.tap.return_value = True

        result = wait_for_puzzle_list(
            backend, (640, 650), timeout_ms=5_000, interval_ms=100
        )

        self.assertTrue(result)
        self.assertEqual(backend.tap.call_count, 2)
        backend.tap.assert_called_with(640, 650)

    @patch("actions.execute_solution.run_solution")
    def test_shared_custom_action_forwards_batch_option(
        self, run_solution: MagicMock
    ) -> None:
        argv = SimpleNamespace(
            custom_action_param=json.dumps(
                {
                    "solution": "puzzle_001",
                    "skip_completed": True,
                    "category": "puzzle",
                }
            ),
            node_name="执行解法",
        )

        action = ExecuteSolution()
        with patch.object(action, "device"):
            self.assertTrue(action.run(cast(Any, SimpleNamespace()), cast(Any, argv)))
        run_solution.assert_called_once_with(
            ANY,
            "puzzle_001",
            category="puzzle",
            skip_completed=True,
            reset_before_execute=False,
            start_step=1,
            puzzle_retries=0,
            checkpoint=None,
            before_first_input=ANY,
        )

    @patch("runtime.runner.time.sleep")
    def test_debug_reset_uses_layout_point(self, sleep: MagicMock) -> None:
        backend = MagicMock()
        backend.tap.return_value = True
        layout = MagicMock()
        layout.fixed_point.return_value = (105, 220)

        identity = MagicMock(repeated=False)
        reset_puzzle_for_debug(backend, layout, identity)
        identity.require_title.assert_called_once_with(backend, backend.capture_frame.return_value)

        layout.fixed_point.assert_called_once_with("puzzle_reset")
        backend.tap.assert_called_once_with(105, 220)
        sleep.assert_called_once_with(1.2)

    def test_reset_stops_if_operable_board_is_lost(self):
        backend, _, controller = self.make_backend([False])
        with self.assertRaisesRegex(SolutionError, "停止调试重置"):
            reset_puzzle_for_debug(backend, backend.layout, MagicMock(repeated=False))
        controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_puzzle_opening_cannot_advance_on_a_list_or_failed_list_probe(self, _sleep):
        backend, _, controller = self.make_backend([])
        # A white marker on the list passes the dialogue arrow recognizer.
        frames = iter(("list", "unknown", "dialogue", "board", "board"))
        backend.capture_frame = lambda: next(frames)

        def recognize(node, frame, _override):
            if node == PUZZLE_LIST and frame == "unknown":
                return None
            return SimpleNamespace(hit=node == TUTORIAL_ADVANCE or
                                   (node == PUZZLE_OPENING and frame == "board") or
                                   (node == PUZZLE_LIST and frame == "list"))

        backend.context.run_recognition.side_effect = recognize
        self.assertTrue(backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 5, 350, 2))
        controller.post_click.assert_called_once_with(640, 635)

    def _pc_opening_backend(self, frames):
        backend, _, controller = self.make_backend([])
        controller.post_touch_move = MagicMock(return_value=_SuccessfulJob())
        lease = DeviceLease("offline")
        lease.platform = Platform.STEAM
        lease.pointer_guard = MagicMock()
        backend.capture_frame = MagicMock(side_effect=frames)
        backend.context.run_recognition.side_effect = lambda node, frame, _: SimpleNamespace(
            hit=node in frame, box=SimpleNamespace(x=609, y=620, w=56, h=30),
        )
        return backend, controller, lease

    @patch("runtime.backend.time.sleep")
    def test_pc_puzzle_opening_distinguishes_tutorial_arrow_and_explanation_button(self, _sleep):
        arrow = {TUTORIAL_ADVANCE, PUZZLE_DIALOG_NEXT}
        tips = {TUTORIAL_ADVANCE, TUTORIAL_OK}
        board = {PUZZLE_OPENING}
        backend, controller, lease = self._pc_opening_backend([
            tips | {PUZZLE_LIST}, {TUTORIAL_ADVANCE}, tips, board,  # no input, including a transient OK
            arrow, tips, tips, tips, None, board, board, board, board,
        ])
        with lease.borrow():
            self.assertTrue(backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 2, 350, 2))
        blank = backend.layout.fixed_point("puzzle_prompt_blank")
        self.assertEqual(controller.post_click.call_args_list, [call(*blank), call(637, 635)])
        controller.post_touch_move.assert_called_once_with(*blank)
        self.assertEqual(backend.capture_frame.call_count, 13)

    @patch("runtime.backend.time.sleep")
    def test_pc_puzzle_explanation_rechecks_before_click_and_never_repeats(self, _sleep):
        tips = {TUTORIAL_ADVANCE, TUTORIAL_OK}
        for changed in (PUZZLE_LIST, PUZZLE_OPENING, BATTLE_INTERRUPTION, None):
            second = tips | {changed} if changed else tips
            backend, controller, lease = self._pc_opening_backend([tips, second] + [tips] * 14)
            with self.subTest(changed=changed), lease.borrow():
                if changed:
                    self.assertFalse(backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 5, 350, 2))
                    controller.post_click.assert_not_called()
                    controller.post_touch_move.assert_not_called()
                else:
                    with self.assertRaisesRegex(SolutionError, "说明页未关闭"):
                        backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 5, 350, 2)
                    controller.post_click.assert_called_once_with(637, 635)

    @patch("runtime.backend.time.sleep")
    def test_pc_puzzle_explanation_waits_through_two_missed_ok_reads_without_a_second_click(self, _sleep):
        tips = {TUTORIAL_ADVANCE, PUZZLE_TIPS, TUTORIAL_OK}
        board = {PUZZLE_OPENING}
        # The same button can drop below the OK threshold while the broader
        # explanation OCR or just the button colour remains visible.
        for weak in (tips - {TUTORIAL_OK}, {TUTORIAL_ADVANCE}, {PUZZLE_TIPS}, {PUZZLE_TIPS, PUZZLE_OPENING}, set()):
            backend, controller, lease = self._pc_opening_backend([tips, tips, weak, weak, tips, tips] + [board] * 4)
            with self.subTest(weak=weak), lease.borrow():
                self.assertTrue(backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 5, 350, 2))
                controller.post_click.assert_called_once_with(637, 635)
                controller.post_touch_move.assert_called_once_with(*backend.layout.fixed_point("puzzle_prompt_blank"))

    @patch("runtime.backend.time.sleep")
    def test_pc_puzzle_explanation_can_close_into_a_dialogue_before_the_board(self, _sleep):
        tips = {TUTORIAL_ADVANCE, PUZZLE_TIPS, TUTORIAL_OK}
        arrow = {TUTORIAL_ADVANCE, PUZZLE_DIALOG_NEXT}
        backend, controller, lease = self._pc_opening_backend([tips, tips, arrow, arrow, arrow] + [{PUZZLE_OPENING}] * 2)
        with lease.borrow():
            self.assertTrue(backend.skip_dialogue(PUZZLE_OPENING, 640, 635, 2, 350, 2))
        self.assertEqual(controller.post_click.call_args_list,
                         [call(637, 635), call(*backend.layout.fixed_point("puzzle_prompt_blank"))])

    @patch("runtime.backend.time.sleep")
    def test_already_operable_does_not_click(self, _sleep: MagicMock) -> None:
        backend, _navigator, controller = self.make_backend([True, True])

        result = backend.skip_dialogue(
            "识别_教程主战者框可操作", 640, 635, 30, 350, 2
        )

        self.assertTrue(result)
        controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_stops_clicking_as_soon_as_operable(self, _sleep: MagicMock) -> None:
        backend, _navigator, controller = self.make_backend([False, True, True, True])

        result = backend.skip_dialogue(
            "识别_教程主战者框可操作", 640, 635, 30, 350, 2
        )

        self.assertTrue(result)
        controller.post_click.assert_called_once_with(640, 635)

    def test_unknown_entry_never_resets_or_executes_a_solution(self) -> None:
        cases: list[dict[str, Any]] = [
            {}, {"reset_before_execute": True}, {"start_step": 2},
            {"require_list": True},
        ]
        for options in cases:
            with self.subTest(options=options):
                backend, _, controller = self.make_backend([False] * 3)
                with self.assertRaisesRegex(SolutionError, "未确认"):
                    run_solution(backend.context, "puzzle_001", **options)
                controller.post_click.assert_not_called()
                controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_pc_missing_evolve_button_refers_to_detected_binding_without_clicking(self, _sleep):
        repository = SolutionRepository.for_project(PROJECT_ROOT)
        for platform, name, step, x, button in (
            (Platform.WINDOWS, "spec_midrange_nightmare_2_02", 2, 550, "超进化"),
            (Platform.STEAM, "spec_basic_1_01", 3, 730, "进化"),
        ):
            with self.subTest(platform=platform, button=button):
                backend, _, controller = self.make_backend([False] * 5)
                controller.post_touch_move = MagicMock(return_value=_SuccessfulJob())
                lease = DeviceLease("win32:42:43")
                lease.platform = platform
                lease.pointer_guard = MagicMock()
                message = f"第 {step} 步 evolve.*「{button}」按钮.*日志.*显示卡牌信息窗口"
                with (
                    lease.borrow(),
                    patch("runtime.backend.time.monotonic", side_effect=range(100)),
                    self.assertRaisesRegex(SolutionError, message) as error,
                ):
                    SolutionExecutor(backend, layout=backend.layout, pc_mouse=uses_pc_mouse()).execute(
                        repository.load(name), start_step=step
                    )
                self.assertNotIn("鼠标悬停", str(error.exception))
                controller.post_touch_move.assert_called_once_with(x, 405)
                self.assertEqual(backend.context.run_recognition.call_args.args[0], f"识别_教程{button}按钮")
                controller.post_click.assert_not_called()
                controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_evolve_binding_hint_excludes_touch_stop_and_backend_failures(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("puzzle_047")
        for case in ("android", "stop", "no_frame", "click_failed"):
            with self.subTest(case=case):
                backend, _, controller = self.make_backend([False] * 5)
                lease = DeviceLease("offline")
                if case != "android":
                    lease.platform = Platform.WINDOWS
                    lease.pointer_guard = MagicMock()
                    controller.post_touch_move = MagicMock(return_value=_SuccessfulJob())
                if case == "stop":
                    def stop_after_miss(*_):
                        backend.context.tasker.stopping = True
                        return SimpleNamespace(hit=False)

                    backend.context.run_recognition.side_effect = stop_after_miss
                elif case == "no_frame":
                    # 动作前截图成功，悬停后的按钮识别没有可用画面。
                    backend.capture_frame = MagicMock(side_effect=[object()] + [None] * 5)
                elif case == "click_failed":
                    box = SimpleNamespace(x=240, y=330, w=180, h=56)
                    backend.context.run_recognition.side_effect = [SimpleNamespace(hit=True, box=box)]
                    controller.post_click.side_effect = [SimpleNamespace(wait=MagicMock(), succeeded=False)]
                with (
                    lease.borrow(),
                    patch("runtime.backend.time.monotonic", side_effect=range(100)),
                    self.assertRaisesRegex(SolutionError, "^第 2 步 evolve 执行失败$"),
                ):
                    executor = SolutionExecutor(backend, layout=backend.layout, pc_mouse=uses_pc_mouse())
                    executor.execute(puzzle, start_step=2)

    @patch("runtime.backend.time.sleep")
    def test_partial_activation_dialog_stops_before_confirming_or_selecting_a_target(self, _sleep):
        repository = SolutionRepository.for_project(PROJECT_ROOT)
        for platform, name, step in (
            (Platform.WINDOWS, "spec_evidence_royal_01", 1),
            (Platform.STEAM, "spec_rodeo_bishop_02", 2),
            (Platform.ANDROID, "tutorial_spec_10_evidence_basics", 3),
        ):
            with self.subTest(platform=platform, name=name):
                backend, _, controller = self.make_backend([])
                controller.post_touch_move = MagicMock(return_value=_SuccessfulJob())
                backend.wait_tutorial_prompt = MagicMock(return_value=True)
                hit, miss = SimpleNamespace(hit=True), SimpleNamespace(hit=False)
                backend.context.run_recognition.side_effect = [
                    SimpleNamespace(hit=True, box=SimpleNamespace(x=207, y=252, w=40, h=20)),
                    miss, hit, miss, *([miss] * 14),
                ]
                lease = DeviceLease("offline")
                lease.platform = platform
                if platform.pc:
                    lease.pointer_guard = MagicMock()
                with lease.borrow(), self.assertRaisesRegex(
                    SolutionError, f"第 {step} 步.*是否启动.*已停止操作"
                ) as error:
                    SolutionExecutor(backend, layout=backend.layout, pc_mouse=uses_pc_mouse()).execute(
                        repository.load(name), start_step=step
                    )
                self.assertNotIn("启动前确认", str(error.exception))
                self.assertIn(ACTIVATION_DIALOG, [c.args[0] for c in backend.context.run_recognition.call_args_list])
                controller.post_click.assert_called_once_with(227, 262)
                controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_activation_confirmation_requires_two_full_frames_and_clearance(self, _sleep):
        hit, miss = SimpleNamespace(hit=True), SimpleNamespace(hit=False)
        button = SimpleNamespace(hit=True, box=SimpleNamespace(x=714, y=505, w=108, h=55))
        for name, observations, expected, clicks in (
            ("disabled", [miss] * 6, True, 0),
            ("capture failed", [None] * 16, False, 0),
            ("partial", [hit, button, hit, miss] + [miss] * 14, False, 0),
            ("enabled", [miss] * 5 + [hit, button, hit, button, hit, miss, miss], True, 1),
            ("stuck", [hit, button, hit, button] + [hit] * 14, False, 1),
            ("lost after click", [hit, button, hit, button] + [None] * 14, False, 1),
        ):
            with self.subTest(case=name):
                backend, _, controller = self.make_backend([])
                backend.context.run_recognition.side_effect = observations
                self.assertEqual(backend.confirm_activation_if_shown(), expected)
                self.assertEqual(controller.post_click.call_args_list, [call(768, 532)] * clicks)
                self.assertEqual(backend.context.run_recognition.call_args.args[0], ACTIVATION_CONFIRM)

    @patch("runtime.backend.time.sleep")
    def test_pc_end_turn_reports_persistent_card_info_before_input(self, _sleep):
        repository = SolutionRepository.for_project(PROJECT_ROOT)
        for name in ("unlimited_marwynn_01", "tutorial_unlimited_03_marwynn_bishop"):
            with self.subTest(name=name):
                solution = repository.load(name)
                step = len(solution.steps)
                backend, _, controller = self.make_backend([])
                backend.context.run_recognition.side_effect = lambda node, *_: SimpleNamespace(
                    hit=node == END_TURN_CARD_INFO
                )
                backend._sleep_interruptible = MagicMock(return_value=True)
                with (
                    patch("runtime.backend.time.monotonic", side_effect=(i / 4 for i in range(100))),
                    self.assertRaisesRegex(
                        SolutionError, f"第 {step} 步.*卡牌信息窗口.*结束回合.*收起卡牌信息窗口"
                    ) as error,
                ):
                    SolutionExecutor(backend, layout=backend.layout, pc_mouse=True).execute(solution, start_step=step)
                self.assertNotIn("鼠标悬停", str(error.exception))
                self.assertGreaterEqual(backend.context.run_recognition.call_count, 2)
                controller.post_click.assert_not_called()
                controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_end_turn_waits_out_card_info_and_preserves_unused_attack_confirmation(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("unlimited_marwynn_01")
        for pc_mouse in (True, False):
            with self.subTest(pc_mouse=pc_mouse):
                backend, _, controller = self.make_backend([])
                backend._sleep_interruptible = MagicMock(return_value=True)
                hit, miss = SimpleNamespace(hit=True), SimpleNamespace(hit=False)
                confirm = SimpleNamespace(hit=True, box=SimpleNamespace(x=700, y=520, w=120, h=50))
                backend.context.run_recognition.side_effect = ([hit, miss] if pc_mouse else []) + [hit, confirm, miss]
                SolutionExecutor(backend, layout=backend.layout, pc_mouse=pc_mouse).execute(puzzle, start_step=5)
                self.assertEqual([c.args[0] for c in backend.context.run_recognition.call_args_list],
                                 [END_TURN_CARD_INFO] * (2 if pc_mouse else 0) + [BATTLE_END_CONFIRM] * 3)
                self.assertEqual(controller.post_click.call_args_list, [
                    call(*backend.layout.fixed_point("end_turn")), call(760, 545),
                ])

    @patch("runtime.backend.time.sleep")
    def test_pc_end_turn_does_not_blame_card_settings_on_stop_or_failed_capture(self, _sleep):
        puzzle = SolutionRepository.for_project(PROJECT_ROOT).load("unlimited_marwynn_01")
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                backend, _, controller = self.make_backend([])
                backend.context.tasker.stopping = stopped
                backend.capture_frame = MagicMock(return_value=None)
                backend._sleep_interruptible = MagicMock(return_value=True)
                with (
                    patch("runtime.backend.time.monotonic", side_effect=range(100)),
                    self.assertRaisesRegex(SolutionError, "第 5 步") as error,
                ):
                    SolutionExecutor(backend, layout=backend.layout, pc_mouse=True).execute(puzzle, start_step=5)
                self.assertNotIn("卡牌信息窗口", str(error.exception))
                if stopped:
                    backend.capture_frame.assert_not_called()
                controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_dialogue_uses_blank_area_for_mouse_and_default_for_touch(self, _sleep):
        backend, _, controller = self.make_backend([False, True, True] * 2)
        lease = DeviceLease("win32:42:43")
        lease.pointer_guard = MagicMock()
        point = backend.layout.fixed_point("dialog_advance")
        with lease.borrow():
            self.assertTrue(backend.skip_dialogue("ready", *point, 30, 350, 1))
        self.assertTrue(backend.skip_dialogue("ready", *point, 30, 350, 1))
        self.assertEqual(controller.post_click.call_args_list, [
            call(*backend.layout.fixed_point("puzzle_prompt_blank")), call(*point)
        ])

    @patch("runtime.backend.time.sleep")
    def test_dialogue_wait_skips_unknown_frames_and_bounds_capture_failures(self, _sleep):
        backend, _, controller = self.make_backend([False, False, True, True])
        self.assertTrue(backend.skip_dialogue("ready", 640, 635, 30, 350, 2))
        with patch.object(backend, "capture_frame", return_value=None) as capture:
            self.assertFalse(backend.skip_dialogue("ready", 640, 635, 30, 350, 2))
            self.assertLessEqual(capture.call_count, 15)
        controller.post_click.assert_not_called()

    @patch("runtime.runner.time.sleep")
    def test_tutorial_return_only_advances_visible_prompt(self, _sleep):
        backend, _, controller = self.make_backend([False, False, False, True, True])
        self.assertTrue(wait_for_tutorial_list(backend, (640, 635)))
        controller.post_click.assert_called_once_with(640, 635)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_select_puzzle_clicks_ocr_box_then_confirm(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        controller.cached_image = _selected_frame(475)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(
                hit=True,
                box=SimpleNamespace(x=97, y=464, w=250, h=21),
            ),
            SimpleNamespace(
                hit=True,
                box=SimpleNamespace(x=98, y=465, w=250, h=21),
            ),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=98, y=465, w=250, h=21)),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=1060, y=425, w=150, h=150)),
        ]

        result = navigator.select_puzzle(
            ".*守护.*疾驰.*", 1135, 500, (430, 260), (430, 570), 20
        )

        self.assertTrue(result)
        self.assertEqual(result, "selected")
        self.assertEqual(
            controller.post_click.call_args_list,
            [
                call(223, 475),
                call(1135, 500),
            ],
        )
        controller.post_swipe.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_select_puzzle_searches_by_swiping(self, _sleep: MagicMock) -> None:
        backend, navigator, controller = self.make_backend([])
        controller.cached_image = _selected_frame(316)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=False, box=None),
            SimpleNamespace(
                hit=True,
                box=SimpleNamespace(x=100, y=300, w=200, h=30),
            ),
            SimpleNamespace(
                hit=True,
                box=SimpleNamespace(x=101, y=301, w=200, h=30),
            ),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=101, y=301, w=200, h=30)),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=1060, y=425, w=150, h=150)),
        ]

        result = navigator.select_puzzle(
            ".*守护.*疾驰.*", 1135, 500, (430, 260), (430, 570), 20
        )

        self.assertTrue(result)
        self.assertEqual(result, "selected")
        controller.post_swipe.assert_called_once_with(430, 480, 430, 260, 900)
        self.assertEqual(
            controller.post_click.call_args_list,
            [
                call(201, 316),
                call(1135, 500),
            ],
        )

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_select_puzzle_does_not_click_when_ocr_misses(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        backend.context.run_recognition.side_effect = None
        backend.context.run_recognition.return_value = SimpleNamespace(
            hit=False, box=None
        )

        result = navigator.select_puzzle(
            ".*守护.*疾驰.*", 1135, 500, (430, 260), (430, 570), 2
        )

        self.assertFalse(result)
        controller.post_click.assert_not_called()
        self.assertEqual(controller.post_swipe.call_count, 4)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_select_puzzle_skips_completed_and_claimed_row(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        name_box = SimpleNamespace(x=91, y=447, w=270, h=25)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=True, box=name_box),
            SimpleNamespace(hit=True, box=name_box),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=68, y=420, w=42, h=24)),
            SimpleNamespace(hit=True, box=SimpleNamespace(x=422, y=443, w=63, h=28)),
        ]

        result = navigator.select_puzzle(
            ".*守护.*疾驰.*",
            1135,
            500,
            (430, 260),
            (430, 570),
            20,
            skip_completed=True,
        )

        self.assertEqual(result, "completed")
        controller.post_click.assert_not_called()
        completion_override = backend.context.run_recognition.call_args_list[2].args[2]
        claimed_override = backend.context.run_recognition.call_args_list[3].args[2]
        self.assertEqual(
            completion_override["识别_盘面解密完成标记"]["roi"],
            [55, 402, 105, 90],
        )
        self.assertEqual(
            claimed_override["识别_盘面解密已领取"]["roi"],
            [390, 402, 130, 90],
        )

    def test_completed_status_requires_both_markers(self) -> None:
        _backend, navigator, _controller = self.make_backend([True, False])
        name_detail = MagicMock(
            hit=True,
            box=SimpleNamespace(x=91, y=447, w=270, h=25),
            frame=np.zeros((720, 1280, 3)), top=190, bottom=600,
        )

        self.assertFalse(navigator.is_puzzle_completed(name_detail))

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_confirms_tabs_then_expands_list_category(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        backend.context.run_recognition.side_effect = [
            # The list title appears before the tabs during the entry animation.
            SimpleNamespace(hit=True),
            SimpleNamespace(hit=False, box=None),
            SimpleNamespace(hit=True),
            SimpleNamespace(
                hit=True, box=SimpleNamespace(x=90, y=95, w=140, h=30)
            ),
            SimpleNamespace(hit=True),
            SimpleNamespace(
                hit=True, box=SimpleNamespace(x=95, y=150, w=130, h=30)
            ),
            SimpleNamespace(
                hit=True, box=SimpleNamespace(x=70, y=220, w=180, h=35)
            ),
            SimpleNamespace(
                hit=True, box=SimpleNamespace(x=70, y=220, w=180, h=35)
            ),
        ]
        categories = [
            {"display_name": "盘面解谜", "pattern": "盘面解谜", "scope": "tab"},
            {"display_name": "指定系列", "pattern": "指定系列", "scope": "tab"},
            {"display_name": "基本能力①", "pattern": "基本能力①", "scope": "list"},
        ]

        result = navigator.confirm_categories(
            categories, (430, 260), (430, 570), 20
        )

        self.assertTrue(result)
        reads = backend.context.run_recognition.call_args_list
        self.assertEqual([r.args[0] for r in reads[:6]], [PUZZLE_LIST, PUZZLE_TAB] * 3)
        for title, tab in zip(reads[:6:2], reads[1:6:2]):
            self.assertIs(title.args[1], tab.args[1])
        self.assertEqual(
            controller.post_click.call_args_list,
            [
                call(160, 110),
                call(160, 165),
                call(160, 237),
            ],
        )
        controller.post_swipe.assert_not_called()

    def test_wait_for_tabs_stops_on_page_change_timeout_or_cancellation(self):
        categories = [{"display_name": "盘面解谜", "pattern": "盘面解谜", "scope": "tab"}]
        for reason in ("left", "timeout", "stop"):
            backend, navigator, controller = self.make_backend([True, False, False])
            clock = [0.]

            def advance(_):
                clock[0] += 10 if reason == "timeout" else 0.3
                backend.context.tasker.stopping = reason == "stop"

            with (self.subTest(reason=reason), patch("runtime.puzzle_navigator.time.sleep", side_effect=advance),
                  patch("runtime.puzzle_navigator.time.monotonic", side_effect=lambda: clock[0]),
                  self.assertLogs("maasvwb.solution", level="ERROR")):
                self.assertFalse(navigator.confirm_categories(categories, (430, 260), (430, 570), 20))
            self.assertEqual(controller.post_screencap.call_count, 2 if reason == "left" else 1)
            controller.post_click.assert_not_called()
            controller.post_swipe.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_activates_category_until_decide_appears(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=79, y=240, w=105, h=23)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
        ]
        backend.wait_recognition = MagicMock(side_effect=[False, True])

        result = navigator.activate_category(
            {
                "display_name": "基本能力①",
                "pattern": "基本能力(①|1)",
                "scope": "list",
            },
            (430, 260),
            (430, 570),
            2,
        )

        self.assertTrue(result)
        self.assertEqual(
            controller.post_click.call_args_list,
            [call(131, 251), call(131, 251)],
        )

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_clipped_category_is_scrolled_before_reading_arrow(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        clipped = SimpleNamespace(x=79, y=574, w=60, h=25)
        visible = SimpleNamespace(x=79, y=300, w=60, h=25)
        navigator.find_in_scroll_list = MagicMock(
            side_effect=[
                SimpleNamespace(hit=True, box=clipped, frame=object()),
                SimpleNamespace(hit=True, box=visible, frame=object()),
            ]
        )
        backend.category_expanded = MagicMock(return_value=True)

        self.assertTrue(navigator.activate_category(
            {"display_name": "协作②", "pattern": "^协作②$", "scope": "list"},
            (430, 260), (430, 570), 2, ".*熟练运用.*协作.*",
        ))
        backend.category_expanded.assert_called_once_with(visible, frame=ANY)
        controller.post_swipe.assert_called_once_with(430, 570, 430, 350, 900)
        controller.post_click.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_expanded_category_is_not_clicked(self, _sleep: MagicMock) -> None:
        backend, navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=79, y=240, w=105, h=23)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
        ]
        backend.category_expanded = MagicMock(return_value=True)

        result = navigator.activate_category(
            {
                "display_name": "基本能力①",
                "pattern": "基本能力(①|1)",
                "scope": "list",
            },
            (430, 260),
            (430, 570),
            0,
            ".*守护.*疾驰.*",
        )

        self.assertTrue(result)
        controller.post_click.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_same_name_outside_selected_group_is_never_clicked_or_skipped(self, _sleep):
        group = {"display_name": "协作②", "pattern": "^协作(②|2)$", "scope": "list"}
        pattern = ".*学习.*协作.*"
        for arrow, y in ((None, 215), (True, 215), (True, 505)):
            with self.subTest(arrow=arrow, y=y):
                backend, navigator, controller = self.make_backend([])
                backend.category_expanded = MagicMock(return_value=arrow)
                next_group = SimpleNamespace(text="协作1", box=[79, 445, 105, 23])
                header = SimpleNamespace(hit=True, box=SimpleNamespace(x=79, y=300, w=105, h=23),
                                         all_results=[next_group])
                row = SimpleNamespace(hit=True, box=SimpleNamespace(x=90, y=y, w=240, h=26))

                def recognize(node, frame, override):
                    if node == navigator.nodes.category:
                        return header
                    self.assertEqual(node, navigator.nodes.name)
                    self.assertEqual(override[node]["roi"], [55, 323, 490, 122])
                    return row

                backend.context.run_recognition.side_effect = recognize
                active = navigator.activate_category(group, (430, 260), (430, 570), 6, pattern)
                self.assertEqual(active, arrow is True)
                if active:
                    self.assertIsNone(navigator.select_puzzle(
                        pattern, 1135, 500, (430, 260), (430, 570), 6, skip_completed=True))
                controller.post_click.assert_not_called()
                controller.post_swipe.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_group_suffix_title_and_both_completion_markers_use_same_frame(self, _sleep):
        backend, navigator, controller = self.make_backend([])
        backend.category_expanded = MagicMock(return_value=None)
        header = SimpleNamespace(hit=True, box=SimpleNamespace(x=79, y=225, w=105, h=23))
        row = SimpleNamespace(hit=True, box=SimpleNamespace(x=90, y=303, w=260, h=26))
        group = {"display_name": "护符主教②", "pattern": "^护符主教$", "suffix_pattern": ".*(②|2)$"}
        pattern = ".*学习.*护符主教.*"

        def recognize(node, frame, override):
            return row if node == navigator.nodes.name else header

        backend.context.run_recognition.side_effect = recognize
        self.assertTrue(navigator.activate_category(group, (430, 260), (430, 570), 6, pattern))
        self.assertEqual(navigator.select_puzzle(
            pattern, 1135, 500, (430, 260), (430, 570), 6, skip_completed=True), "completed")
        reads = backend.context.run_recognition.call_args_list[-5:]
        self.assertEqual([read.args[0] for read in reads], [
            navigator.nodes.category, navigator.nodes.category, navigator.nodes.name,
            navigator.nodes.completed, navigator.nodes.reward_claimed])
        self.assertTrue(all(read.args[1] is reads[0].args[1] for read in reads))
        controller.post_click.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_unique_title_can_scroll_beyond_a_verified_expanded_group(self, _sleep):
        backend, navigator, controller = self.make_backend([])
        controller.cached_image = _selected_frame(316)
        backend.category_expanded = MagicMock(return_value=True)
        header = SimpleNamespace(hit=True, box=SimpleNamespace(x=79, y=225, w=105, h=23))
        row = SimpleNamespace(hit=True, box=SimpleNamespace(x=90, y=303, w=260, h=26))
        group = {"display_name": "基本能力①", "pattern": "基本能力(①|1)"}
        pattern = ".*守护.*疾驰.*"
        backend.context.run_recognition.side_effect = [
            header, header, SimpleNamespace(hit=False), row, row, row, SimpleNamespace(hit=True)]
        self.assertTrue(navigator.activate_category(group, (430, 260), (430, 570), 6, pattern))
        self.assertEqual(navigator.select_puzzle(
            pattern, 1135, 500, (430, 260), (430, 570), 6), "selected")
        controller.post_swipe.assert_called_once()
        self.assertEqual(controller.post_click.call_args_list, [call(220, 316), call(1135, 500)])

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_category_suffix_is_verified_with_precise_ocr_roi(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=78, y=513, w=97, h=23)
        base_detail = SimpleNamespace(hit=True, box=category_box)
        suffix_detail = SimpleNamespace(hit=True, box=category_box)
        backend.context.run_recognition.side_effect = [
            base_detail,
            base_detail,
            suffix_detail,
        ]
        backend.category_expanded = MagicMock(return_value=True)

        result = navigator.activate_category(
            {
                "display_name": "护符主教2",
                "pattern": "^护符主教$",
                "suffix_pattern": ".*(2|②)$",
                "scope": "list",
            },
            (430, 260),
            (430, 570),
            0,
        )

        self.assertTrue(result)
        suffix_override = backend.context.run_recognition.call_args_list[2].args[2]
        self.assertEqual(
            suffix_override["识别_盘面解密类别"],
            {
                "roi": [170, 505, 35, 39],
                "only_rec": True,
                "expected": ".*(2|②)$",
                "threshold": 0.1,
            },
        )
        controller.post_click.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_category_suffix_mismatch_rejects_wrong_group(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=78, y=513, w=97, h=23)
        base_detail = SimpleNamespace(hit=True, box=category_box)
        suffix_miss = SimpleNamespace(hit=False, box=None)
        backend.context.run_recognition.side_effect = [
            base_detail,
            base_detail,
            suffix_miss,
        ]

        result = navigator.activate_category(
            {
                "display_name": "护符主教2",
                "pattern": "^护符主教$",
                "suffix_pattern": ".*(2|②)$",
                "scope": "list",
            },
            (430, 260),
            (430, 570),
            0,
            max_clicks=1,
        )

        self.assertFalse(result)
        controller.post_click.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_collapsed_category_is_clicked_until_target_appears(
        self, _sleep: MagicMock
    ) -> None:
        backend, navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=79, y=240, w=105, h=23)
        puzzle_box = SimpleNamespace(x=85, y=350, w=260, h=28)
        backend.context.run_recognition.side_effect = [
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=puzzle_box),
            SimpleNamespace(hit=True, box=category_box),
            SimpleNamespace(hit=True, box=puzzle_box),
        ]
        backend.category_expanded = MagicMock(return_value=False)

        result = navigator.activate_category(
            {
                "display_name": "基本能力①",
                "pattern": "基本能力(①|1)",
                "scope": "list",
            },
            (430, 260),
            (430, 570),
            0,
            ".*守护.*疾驰.*",
        )

        self.assertTrue(result)
        controller.post_click.assert_called_once_with(131, 251)

    def test_category_arrow_direction_is_detected(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        category_box = SimpleNamespace(x=79, y=240, w=105, h=23)
        center_y = category_box.y + category_box.h // 2 + 14

        def arrow_image(expanded: bool):
            image = np.zeros((720, 1280, 3), dtype=np.uint8)
            for offset in range(11):
                y = center_y - 8 + offset
                spread = offset if expanded else 10 - offset
                for x in (500 - spread, 500 + spread):
                    image[y - 1 : y + 2, x - 1 : x + 2] = 255
            return image

        controller.cached_image = arrow_image(True)
        self.assertTrue(backend.category_expanded(category_box))
        controller.cached_image = arrow_image(False)
        self.assertFalse(backend.category_expanded(category_box))

    def test_reads_current_hand_count_from_ocr(self) -> None:
        backend, _navigator, _controller = self.make_backend([])
        backend.context.run_recognition.side_effect = None
        backend.context.run_recognition.return_value = SimpleNamespace(
            hit=True,
            best_result=SimpleNamespace(text="5"),
        )

        self.assertEqual(backend.read_hand_count(), 5)

    def test_reads_current_energy_points_from_ocr(self) -> None:
        backend, _navigator, _controller = self.make_backend([])
        backend.context.run_recognition.side_effect = None
        backend.context.run_recognition.return_value = SimpleNamespace(
            hit=True,
            best_result=SimpleNamespace(text="1 / 1"),
        )

        self.assertEqual(backend.read_energy_points(), (1, 1))

    def test_reads_follower_counts_from_blue_attack_stats(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        # Maa 截图为 BGR；用蓝色块模拟攻击力数字。相邻杂色峰会被抑制。
        for x in (280, 440, 600, 760, 920):
            frame[425:470, x - 8 : x + 8] = [200, 40, 30]
        controller.cached_image = frame
        self.assertEqual(backend.read_follower_count("ally"), 5)

        frame = np.zeros_like(frame)
        frame[250:295, 580:596] = [200, 40, 30]
        controller.cached_image = frame
        self.assertEqual(backend.read_follower_count("enemy"), 1)

        controller.cached_image = np.zeros_like(frame)
        self.assertEqual(backend.read_follower_count("enemy"), 0)

        # Blue stage background, one opposing follower, empty allied board.
        frame[:] = [190, 80, 45]
        frame[256:300, 678:695] = [25, 45, 180]
        controller.cached_image = frame
        self.assertEqual(backend.read_follower_count("ally"), 0)
        self.assertEqual(backend.read_follower_count("enemy"), 1)
        self.assertAlmostEqual(backend._follower_stat_peaks("enemy")[0], 594, delta=2)

    def test_explicit_failed_frame_does_not_trigger_second_capture(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        controller.post_screencap.reset_mock()

        self.assertIsNone(backend.recognize("任意识别节点", frame=None))

        controller.post_screencap.assert_not_called()

    def test_hand_expansion_uses_highlight_pixels_at_probe_point(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        # Maa 截图是 BGR；在探测区放入足量青绿色高亮像素。
        frame[570:590, 410:430] = [200, 200, 50]
        controller.cached_image = frame

        self.assertTrue(backend.hand_is_expanded((420, 665)))

        controller.cached_image = np.zeros_like(frame)
        self.assertFalse(backend.hand_is_expanded((420, 665)))

    def test_frozen_runner_replays_mumu_click_from_installed_resources(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        payload = {
            "actions": [
                {
                    "type": "touch",
                    "timing": 0,
                    "data": "press_rel:(0.3125,1.625)",
                    "extra1": "1",
                },
                {
                    "type": "touch",
                    "timing": 100,
                    "data": "release",
                    "extra1": "1",
                },
            ],
            "info": {
                "resolution_x": 1280,
                "resolution_y": 720,
                "total_running_time": 100,
            },
        }
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch("os.environ", {}),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(Path(temporary) / "runtime/MaaSVWB.Runner.exe")),
            patch.object(backend, "_sleep_interruptible", return_value=True),
        ):
            folder = Path(temporary) / "resource/recordings"
            folder.mkdir(parents=True)
            (folder / "test.mmor").write_text(json.dumps(payload), encoding="utf-8")
            self.assertTrue(backend.replay_mumu_script("test.mmor"))

        controller.post_click.assert_called_once_with(1170, 320)
        controller.post_swipe.assert_not_called()

    def test_configured_project_replays_mumu_swipe_from_source_resources(self) -> None:
        backend, _navigator, controller = self.make_backend([])
        payload = {
            "actions": [
                {
                    "type": "touch",
                    "timing": 10,
                    "data": "press_rel:(0.5,1.0)",
                    "extra1": "1",
                },
                {
                    "type": "touch",
                    "timing": 50,
                    "data": "press_rel:(0.4,0.8)",
                    "extra1": "1",
                },
                {
                    "type": "touch",
                    "timing": 100,
                    "data": "release",
                    "extra1": "1",
                },
            ],
            "info": {
                "resolution_x": 1280,
                "resolution_y": 720,
                "total_running_time": 160,
            },
        }
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch("os.environ", {"MAASVWB_ROOT": temporary}),
            patch.object(backend, "_sleep_interruptible", return_value=True),
        ):
            folder = Path(temporary) / "assets/resource/recordings"
            folder.mkdir(parents=True)
            (folder / "test.mmor").write_text(json.dumps(payload), encoding="utf-8")
            self.assertTrue(backend.replay_mumu_script("test.mmor"))

        controller.post_click.assert_not_called()
        controller.post_swipe.assert_called_once_with(720, 80, 576, 208, 150)

    def test_invalid_recording_name_is_rejected_before_read_or_input(self) -> None:
        backend, _, controller = self.make_backend([])
        with patch.object(Path, "read_text") as read:
            for name in ("../other.mmor", r"..\other.mmor", "other.json"):
                self.assertFalse(backend.replay_mumu_script(name))
            read.assert_not_called()
        controller.post_click.assert_not_called()
        controller.post_swipe.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_tap_recognition_clicks_detected_box_center(
        self, _sleep: MagicMock
    ) -> None:
        backend, _navigator, controller = self.make_backend([])
        backend.context.run_recognition.side_effect = None
        backend.context.run_recognition.return_value = SimpleNamespace(
            hit=True,
            box=SimpleNamespace(x=240, y=330, w=180, h=55),
        )

        self.assertTrue(backend.tap_recognition("识别_超进化按钮", 5000))
        controller.post_click.assert_called_once_with(330, 357)

    @patch("runtime.backend.time.sleep")
    def test_newly_entered_puzzle_accepts_stable_ready_without_overlay(
        self, _sleep: MagicMock
    ) -> None:
        backend, _navigator, controller = self.make_backend([True, True, True])

        with patch(
            "runtime.backend.time.monotonic",
            side_effect=[0.0, 0.0, 3.1, 3.2],
        ):
            result = backend.skip_dialogue(
                "识别_教程主战者框可操作",
                640,
                635,
                30,
                350,
                2,
                ready_grace_ms=3000,
            )

        self.assertTrue(result)
        controller.post_click.assert_not_called()

    @patch("runtime.backend.time.sleep")
    def test_overlay_resets_ready_grace_and_is_clicked(
        self, _sleep: MagicMock
    ) -> None:
        backend, _navigator, controller = self.make_backend([True, False, True, True, True, True])

        with patch(
            "runtime.backend.time.monotonic",
            side_effect=[0.0, 0.0, 0.5, 1.0, 4.1, 4.2],
        ):
            result = backend.skip_dialogue(
                "识别_教程主战者框可操作",
                640,
                635,
                30,
                350,
                2,
                ready_grace_ms=3000,
            )

        self.assertTrue(result)
        controller.post_click.assert_called_once_with(640, 635)


if __name__ == "__main__":
    unittest.main()
