"""Offline guards for selecting and entering a specific puzzle."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from pipeline_nodes import (
    BATTLE_INTERRUPTION, PUZZLE_GOAL, PUZZLE_LEAVE, PUZZLE_LEAVE_CONFIRM, PUZZLE_LIST, PUZZLE_MENU_BUTTON,
    PUZZLE_OPERABLE, PUZZLE_TITLE, RIGHT_CARD_INFO,
)
from routine.device import Blocked, Cancelled, DeviceLease
from runtime.puzzle_identity import PuzzleIdentity  # noqa: E402
from runtime.puzzle_navigator import PuzzleNavigator  # noqa: E402
from runtime.runner import run_solution  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


class PuzzleEntryTests(unittest.TestCase):
    def setUp(self):
        def start(target, **kwargs):
            manager = patch(target, **kwargs)
            self.addCleanup(manager.stop)
            return manager.start()

        start("runtime.runner.time.sleep")
        self.events = start("runtime.runner.emit_event")
        self.return_to_list = start("runtime.runner.wait_for_puzzle_list", return_value=True)
        start("runtime.runner.wait_for_tutorial_list", return_value=True)
        self.create_backend = start("runtime.runner.MaaBackend")
        self.backend = self.create_backend.return_value
        self.backend.is_stopping.return_value = False
        self.backend.verify.side_effect = lambda node, *args: node == PUZZLE_OPERABLE
        self.backend.probe.side_effect = self.backend.verify
        self.backend.recognize.return_value = self.title("同时学习【守护】【突进】【疾驰】吧！")
        self.split_title = self.missed_title("同时学习【爆能强化】", "【模式】吧！")
        self.navigator = start("runtime.runner.PuzzleNavigator")
        self.select = start("runtime.runner._select_puzzle", return_value="selected")
        self.executor = start("runtime.runner.SolutionExecutor")

    @staticmethod
    def title(name, *, matches=1):
        best = SimpleNamespace(text=name)
        return SimpleNamespace(hit=True, best_result=best, filtered_results=[best] * matches)

    @staticmethod
    def missed_title(*parts):
        return SimpleNamespace(
            hit=False, filtered_results=[], best_result=None,
            all_results=[SimpleNamespace(text=part) for part in parts],
        )

    def from_list(self):
        self.backend.verify.side_effect = lambda node, *args: node in (PUZZLE_LIST, PUZZLE_OPERABLE)

    def test_invalid_request_rejected_before_backend_creation(self):
        self.from_list()
        cases: list[dict[str, Any]] = [
            {"start_step": 0}, {"start_step": 999, "reset_before_execute": True},
            {"start_step": True}, {"start_step": 1.5}, {"start_step": "1"},
            {"reset_before_execute": "false"}, {"skip_completed": 1},
            {"reset_before_execute": True, "start_step": 2},
            {"skip_completed": True, "start_step": 2},
            {"skip_completed": True, "reset_before_execute": True},
            {"require_list": True, "start_step": 2},
            {"category": "tutorial"}, {"category": "dungeon"},
            {"require_list": True, "reset_before_execute": True},
            {"puzzle_retries": 4}, {"puzzle_retries": True}, {"puzzle_retries": -1},
            {"puzzle_retries": 1, "start_step": 2}, {"puzzle_retries": 1, "reset_before_execute": True},
            {"skip_failed_puzzles": True}, {"skip_failed_puzzles": 1, "require_list": True},
            {"puzzle_retries": 1, "on_ready": MagicMock()},
        ]
        for options in cases:
            with self.subTest(options=options), self.assertRaises(SolutionError):
                run_solution(MagicMock(), "puzzle_001", **options)
        for option in ("reset_before_execute", "skip_completed", "puzzle_retries"):
            with self.subTest(option=option), self.assertRaises(SolutionError):
                tutorial_options: dict[str, Any] = {option: 1 if option == "puzzle_retries" else True}
                run_solution(MagicMock(), "tutorial_spec_latest_barbaros", **tutorial_options)
        self.create_backend.assert_not_called()

    def test_cannot_resume_from_list(self):
        self.from_list()
        with self.assertRaises(SolutionError):
            run_solution(MagicMock(), "puzzle_001", start_step=2)
        self.navigator.return_value.confirm_categories.assert_not_called()
        self.select.assert_not_called()
        self.executor.assert_not_called()

    def test_list_selection_stops_at_first_result_or_second_miss(self):
        self.from_list()
        for selections in (["selected"], [None, "selected"], ["completed"], [None, "completed"], [None, None]):
            with self.subTest(selections=selections):
                self.select.reset_mock()
                self.executor.reset_mock()
                self.select.side_effect = selections
                if selections[-1] is None:
                    with self.assertRaisesRegex(SolutionError, "未能在列表中识别"):
                        run_solution(MagicMock(), "puzzle_001", skip_completed=True)
                else:
                    self.assertIs(run_solution(MagicMock(), "puzzle_001", skip_completed=True),
                                  selections[-1] == "selected")
                self.assertEqual(self.select.call_count, len(selections))
                self.assertTrue(all(item.args[-1] for item in self.select.call_args_list))
                self.assertEqual(self.executor.return_value.execute.call_count, int(selections[-1] == "selected"))

    def test_stop_after_list_miss_prevents_second_attempt(self):
        self.from_list()

        def miss(*args):
            self.backend.is_stopping.return_value = True

        self.select.side_effect = miss
        with self.assertRaisesRegex(SolutionError, "停止"):
            run_solution(MagicMock(), "puzzle_001")
        self.select.assert_called_once()
        self.backend.tap.assert_not_called()
        self.executor.assert_not_called()

    def test_unrelated_title_never_resets_or_executes(self):
        self.backend.recognize.return_value = self.title("学习护符主教吧！")
        cases: list[dict[str, Any]] = [{}, {"reset_before_execute": True}, {"start_step": 2}]
        for options in cases:
            with self.subTest(options=options), self.assertRaises(SolutionError):
                run_solution(MagicMock(), "puzzle_001", **options)
        self.backend.tap.assert_not_called()
        self.backend.skip_dialogue.assert_not_called()
        self.executor.assert_not_called()

    def test_goal_overlay_requires_target_title_before_dismissal(self):
        self.backend.verify.side_effect = lambda node, *args: node == PUZZLE_GOAL
        self.backend.recognize.return_value = self.title("学习护符主教吧！")
        with self.assertRaises(SolutionError):
            run_solution(MagicMock(), "puzzle_001", reset_before_execute=True)
        self.backend.tap.assert_not_called()
        self.executor.assert_not_called()

    def test_title_lost_immediately_before_reset(self):
        self.backend.recognize.side_effect = [self.backend.recognize.return_value, None]
        with self.assertRaises(SolutionError):
            run_solution(MagicMock(), "puzzle_001", reset_before_execute=True)
        self.backend.tap.assert_not_called()
        self.executor.assert_not_called()

    def test_manual_resumption_confirms_unique_title(self):
        self.assertTrue(run_solution(MagicMock(), "puzzle_001", start_step=2))
        self.assertTrue(self.backend.recognize.called)
        self.backend.tap.assert_not_called()
        self.executor.return_value.execute.assert_called_once()
        self.assertEqual(self.executor.return_value.execute.call_args.kwargs["start_step"], 2)

    def test_missing_return_to_list_does_not_emit_solution_success(self):
        self.return_to_list.return_value = False
        with self.assertRaisesRegex(SolutionError, "未返回"):
            run_solution(MagicMock(), "puzzle_001", start_step=2)
        self.executor.return_value.execute.assert_called_once()
        self.assertEqual([item.kwargs["state"] for item in self.events.call_args_list], ["starting"])
        self.events.reset_mock()
        self.return_to_list.return_value = True
        self.assertTrue(run_solution(MagicMock(), "puzzle_001", start_step=2))
        self.assertEqual([item.kwargs["state"] for item in self.events.call_args_list],
                         ["starting", "succeeded"])

    def fail_on_board(self):
        self.backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.backend.verify.side_effect = lambda node, *_: node in (PUZZLE_LIST, PUZZLE_OPERABLE, PUZZLE_MENU_BUTTON)
        self.backend.probe.side_effect = lambda node, *_: False
        self.executor.return_value.execute.side_effect = [SolutionError("攻击未生效"), None]

    def test_retry_reenters_verified_board_from_list_and_starts_over(self):
        self.fail_on_board()
        self.assertTrue(run_solution(MagicMock(), "puzzle_001", puzzle_retries=1))
        self.backend.tap.assert_called_once_with(60, 57)
        self.assertEqual(self.backend.tap_recognition.call_args_list,
                         [call(PUZZLE_LEAVE, 5000), call(PUZZLE_LEAVE_CONFIRM, 5000)])
        self.backend.wait_recognition.assert_any_call(PUZZLE_LIST, 20000, 300)
        self.assertEqual(self.select.call_count, 2)
        self.assertTrue(all(not c.args[-1] for c in self.select.call_args_list))
        self.assertEqual([c.kwargs["start_step"] for c in self.executor.return_value.execute.call_args_list], [1, 1])
        self.assertEqual([c.kwargs["state"] for c in self.events.call_args_list],
                         ["starting", "recovering", "retrying", "starting", "succeeded"])

    def test_settings_interruption_never_reopens_the_menu_for_a_puzzle_retry(self):
        self.fail_on_board()
        # A right-side panel leaves the menu, reset button and puzzle title visible.
        self.backend.probe.side_effect = lambda node, *_: node in (RIGHT_CARD_INFO, BATTLE_INTERRUPTION)
        lease = DeviceLease("offline")
        lease.pointer_guard = MagicMock()
        with lease.borrow(), self.assertRaisesRegex(Blocked, "异常提示"):
            run_solution(MagicMock(), "puzzle_001", require_list=True, puzzle_retries=3, skip_failed_puzzles=True)
        self.select.assert_called_once()
        self.backend.tap.assert_not_called()
        self.backend.tap_recognition.assert_not_called()
        self.executor.assert_not_called()

    def test_recovery_never_opens_menu_on_overlay_unrelated_title_or_unverified_board(self):
        for case in ("overlay", "changed", "entry", "unknown"):
            with self.subTest(case=case):
                self.fail_on_board()
                if case == "overlay":
                    self.backend.verify.side_effect = lambda node, *_: node in (PUZZLE_LIST, PUZZLE_OPERABLE)
                if case == "unknown":
                    self.backend.probe.side_effect = lambda node, *_: None if node == PUZZLE_LIST else False
                if case in ("changed", "entry"):
                    wrong = self.title("学习护符主教吧！")
                    self.backend.recognize.side_effect = [self.backend.recognize.return_value, wrong] if case == "changed" else [wrong]
                with self.assertRaises(Blocked):
                    run_solution(MagicMock(), "puzzle_001", require_list=True, puzzle_retries=1, skip_failed_puzzles=True)
                self.backend.recognize.side_effect = None
                self.backend.tap.assert_not_called()
                self.backend.tap_recognition.assert_not_called()

    def test_recovery_failure_or_stop_never_repeats_an_exit_or_starts_another_attempt(self):
        for stage in ("menu", "confirm", "list", "stop"):
            with self.subTest(stage=stage):
                self.backend.reset_mock()
                self.executor.reset_mock()
                self.fail_on_board()
                self.backend.tap_recognition.side_effect = [stage != "menu", Cancelled() if stage == "stop" else stage != "confirm"]
                self.backend.wait_recognition.side_effect = lambda node, *_: node != PUZZLE_LIST
                with self.assertRaises(Cancelled if stage == "stop" else Blocked):
                    run_solution(MagicMock(), "puzzle_001", require_list=True, puzzle_retries=3, skip_failed_puzzles=True)
                self.backend.tap.assert_called_once()
                self.assertEqual(self.backend.tap_recognition.call_count, 1 if stage == "menu" else 2)
                self.executor.return_value.execute.assert_called_once()

    def test_recheck_identity_after_reset(self):
        right = self.backend.recognize.return_value
        wrong = self.title("学习护符主教吧！")
        self.backend.recognize.side_effect = lambda *args, **kwargs: (
            wrong if self.backend.tap.called else right
        )
        with self.assertRaisesRegex(SolutionError, "未确认目标题名"):
            run_solution(MagicMock(), "puzzle_001", reset_before_execute=True)
        self.assertEqual(self.backend.recognize.call_args.args[0], PUZZLE_TITLE)
        self.backend.tap.assert_called_once_with(105, 220)
        self.backend.swipe.assert_not_called()
        self.executor.assert_not_called()

    def test_recheck_identity_after_list_navigation(self):
        self.from_list()
        self.backend.recognize.return_value = self.title("学习护符主教吧！")
        with self.assertRaisesRegex(SolutionError, "未确认目标题名"):
            run_solution(MagicMock(), "puzzle_001")
        self.select.assert_called_once()
        self.assertEqual(self.backend.recognize.call_args.args[0], PUZZLE_TITLE)
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()
        self.executor.assert_not_called()

    def test_split_title_rechecks_same_frame_and_title_region(self):
        solution = SolutionRepository.for_project(ROOT).load("spec_basic_1_04")
        identity = PuzzleIdentity.for_solution(solution)
        self.backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        frame = object()
        for goal in (False, True):
            with self.subTest(goal=goal):
                self.backend.recognize.reset_mock()
                self.backend.recognize.side_effect = [self.split_title, self.title(solution.name)]
                identity.require_title(self.backend, frame, goal=goal)
                params: dict = {"expected": identity.title_pattern}
                if goal:
                    params["roi"] = list(self.backend.layout.region("puzzle_goal_title"))
                self.assertEqual(self.backend.recognize.call_args_list, [
                    call(PUZZLE_TITLE, {PUZZLE_TITLE: params}, frame=frame),
                    call(PUZZLE_TITLE, {PUZZLE_TITLE: {**params, "only_rec": True}}, frame=frame),
                ])

    def test_split_title_still_requires_one_matching_read_before_play(self):
        self.from_list()
        self.backend.read_hand_count.return_value = 2
        ambiguous = self.title("同时学习【爆能强化】【模式】吧！", matches=2)
        for retry in (None, self.split_title, self.title("学习【模式】吧！"), ambiguous):
            with self.subTest(retry=retry), self.assertRaisesRegex(SolutionError, "未确认目标题名"):
                self.backend.recognize.side_effect = [self.split_title, retry]
                run_solution(MagicMock(), "spec_basic_1_04")
        self.backend.tap.assert_not_called()
        self.executor.assert_not_called()

    def test_line_retry_requires_a_split_miss_and_unique_catalog_title(self):
        repo = SolutionRepository.for_project(ROOT)
        for name, detail in (
            ("spec_basic_1_04", self.title("同时学习【爆能强化】【模式】吧！", matches=2)),
            ("spec_basic_1_04", self.missed_title()),
            ("spec_basic_1_04", self.missed_title("学习【模式】吧！")),
            ("unlimited_mode_01", self.split_title),
        ):
            with self.subTest(name=name, detail=detail):
                self.backend.recognize.reset_mock()
                self.backend.recognize.return_value = detail
                with self.assertRaisesRegex(SolutionError, "未确认目标题名"):
                    PuzzleIdentity.for_solution(repo.load(name)).require_title(self.backend, object())
                self.backend.recognize.assert_called_once()

    def test_manual_duplicate_title_requires_list_even_if_only_one_solution_exists(self):
        for name, title in (
            ("spec_amulet_bishop_1_01", "学习护符主教吧！"),
            ("spec_collaboration_2_02", "熟练运用【协作】吧！"),
            ("spec_midrange_nightmare_01", "学习中速梦魇吧！"),
        ):
            self.backend.recognize.return_value = self.title(title)
            with self.subTest(name=name), self.assertRaisesRegex(SolutionError, "同名"):
                run_solution(MagicMock(), name, reset_before_execute=True)
        self.backend.tap.assert_not_called()
        self.executor.assert_not_called()

    def test_same_title_also_requires_matching_opening_after_list_selection(self):
        self.from_list()
        self.backend.recognize.return_value = self.title("学习护符主教吧！")
        for hand in (None, 1):
            self.backend.read_hand_count.return_value = hand
            with self.subTest(hand=hand), self.assertRaises(SolutionError):
                run_solution(MagicMock(), "spec_amulet_bishop_1_01")
        self.backend.read_hand_count.return_value = 4
        self.assertTrue(run_solution(MagicMock(), "spec_amulet_bishop_1_01"))
        self.executor.return_value.execute.assert_called_once()

    def test_identical_hand_counts_still_require_distinct_energy_or_followers(self):
        self.from_list()
        self.backend.recognize.return_value = self.title("学习【协作】吧！")
        self.backend.read_hand_count.return_value = 3
        self.backend.read_energy_points.return_value = (8, 8)
        with self.assertRaises(SolutionError):
            run_solution(MagicMock(), "spec_collaboration_1_01")
        self.assertTrue(run_solution(MagicMock(), "spec_collaboration_2_01"))
        self.backend.recognize.return_value = self.title("熟练运用【协作】吧！")
        self.backend.read_hand_count.return_value = 4
        self.backend.read_follower_count.return_value = 3
        with self.assertRaises(SolutionError):
            run_solution(MagicMock(), "spec_collaboration_1_02")
        self.assertTrue(run_solution(MagicMock(), "spec_collaboration_2_02"))
        self.assertEqual(self.executor.return_value.execute.call_count, 2)


class PuzzleSelectionTests(unittest.TestCase):
    def test_every_shipped_puzzle_has_a_resolvable_identity(self):
        repo = SolutionRepository.for_project(ROOT)
        for path in repo.root.glob("*.json"):
            solution = repo.load(path.stem)
            if solution.category == "puzzle":
                with self.subTest(name=path.stem):
                    identity = PuzzleIdentity.for_solution(solution)
                    if identity.repeated:
                        self.assertTrue(identity.opening)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_series_must_be_selected_before_and_after_row_click(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("spec_midrange_nightmare_01")
        identity = PuzzleIdentity.for_solution(solution)
        layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        unlimited = np.zeros((720, 1280, 3), dtype=np.uint8)
        unlimited[184:186, 310:548] = [181, 217, 231]
        for x in (63, 514):
            unlimited[380:420, x:x+3] = [254, 241, 170]
        rotation = unlimited.copy()
        rotation[184:186, 310:548] = 0
        rotation[184:186, 45:283] = [190, 224, 240]
        for frames, clicks in (([rotation], 0), ([unlimited, unlimited, rotation], 1),
                               ([unlimited] * 3, 2)):
            with self.subTest(clicks=clicks):
                backend = MagicMock(layout=layout)
                backend.capture_frame.side_effect = frames
                navigator = PuzzleNavigator(backend, identity=identity)
                header = SimpleNamespace(hit=True, box=SimpleNamespace(x=77, y=280, w=100, h=20))
                row = SimpleNamespace(hit=True, box=SimpleNamespace(x=90, y=390, w=250, h=20))
                backend.recognize.side_effect = lambda node, *args, **kwargs: (
                    header if node == navigator.nodes.category else row
                )
                navigator._category = {"pattern": "^中速梦(魇|魔)$"}
                args = (identity.title_pattern, 1135, 500, (430, 260), (430, 570), 1)
                if clicks == 2:
                    self.assertEqual(navigator.select_puzzle(*args), "selected")
                    self.assertIs(backend.verify.call_args.args[1], unlimited)
                else:
                    with self.assertRaises(SolutionError):
                        navigator.select_puzzle(*args)
                self.assertEqual(backend.tap.call_count, clicks)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_bright_confirm_does_not_prove_requested_row_was_selected(self, _sleep):
        for center in (400, 495):
            backend = MagicMock()
            backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            frame[center-25:center+25, 63:66] = [254, 241, 170]
            frame[center-25:center+25, 514:517] = [254, 241, 170]
            backend.capture_frame.return_value = frame
            backend.recognize.return_value = SimpleNamespace(
                hit=True, box=SimpleNamespace(x=90, y=390, w=250, h=20)
            )
            navigator = PuzzleNavigator(backend)
            args = (".*疾驰.*", 1135, 500, (430, 260), (430, 570), 1)
            if center == 400:
                self.assertEqual(navigator.select_puzzle(*args), "selected")
                self.assertEqual(backend.tap.call_args_list, [call(215, 400), call(1135, 500)])
            else:
                with self.assertRaises(SolutionError):
                    navigator.select_puzzle(*args)
                backend.tap.assert_called_once_with(215, 400)
