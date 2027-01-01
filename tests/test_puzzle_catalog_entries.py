"""Offline checks for the first puzzle visit, independent puzzles and material selection."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from maa.define import OCRResult, Rect  # noqa: E402

from pipeline_nodes import (  # noqa: E402
    BATTLE_END_CONFIRM,
    FUSE_BUTTON,
    HAND_MULTI_PROMPT,
    HAND_SELECTION_CONFIRM,
    HAND_SELECTION_ENABLED,
    PUZZLE_COMPLETED,
    PUZZLE_DIALOG,
    PUZZLE_DIALOG_NEXT,
    PUZZLE_NAME,
    PUZZLE_OPERABLE,
    PUZZLE_REWARD_CLAIMED,
    PUZZLE_TIPS,
    TUTORIAL_FUSE,
)
from routine.device import DeviceLease  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from runtime.puzzle_identity import PuzzleIdentity, puzzle_catalog  # noqa: E402
from runtime.puzzle_navigator import PuzzleNavigator, _ListMatch  # noqa: E402
from runtime.runner import dismiss_puzzle_tutorial, wait_for_puzzle_list  # noqa: E402
from solution_engine.executor import SolutionExecutor  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import Solution, SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


def solution(step, **kwargs):
    return Solution.from_dict(dict(
        id="puzzle_047", category="puzzle", name="善恶的抉择",
        reference_resolution=[1280, 720], steps=[step], **kwargs,
    ))


class PuzzleCatalogTests(unittest.TestCase):
    def setUp(self):
        self.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.backend = MagicMock(layout=self.layout)
        self.backend.is_stopping.return_value = False

    def test_installed_puzzles_identify_one_row_and_have_choice_layouts(self):
        catalog = puzzle_catalog()
        repository = SolutionRepository.for_project(ROOT)
        for item in catalog:
            if not (repository.root / f"{item['id']}.json").is_file():
                continue
            with self.subTest(puzzle=item["id"]):
                puzzle = repository.load(item["id"])
                identity = PuzzleIdentity.for_solution(puzzle)
                matches = [
                    row["id"] for row in catalog
                    if row["series"] == item["series"] and row.get("group") == item.get("group")
                    and re.search(identity.title_pattern, row["name"])
                ]
                self.assertEqual(matches, [puzzle.id])
                for step in puzzle.steps:
                    if step["action"] == "select_choice":
                        self.layout.indexed_point("choices", step["choice_count"], step["choice_index"])
                    if step["action"] in ("fuse_card", "select_hand_cards"):
                        for index in step["choice_indices"]:
                            self.layout.indexed_point("hand_choices", step["choice_count"], index)

    @patch("runtime.runner.time.sleep")
    def test_teaching_can_cover_an_apparently_playable_board(self, _sleep):
        self.backend.capture_frame.side_effect = [
            {PUZZLE_OPERABLE, PUZZLE_DIALOG},
            {PUZZLE_OPERABLE, PUZZLE_DIALOG, PUZZLE_DIALOG_NEXT},
            {PUZZLE_OPERABLE},
            {PUZZLE_TIPS},
            {PUZZLE_OPERABLE}, {PUZZLE_OPERABLE},
        ]
        self.backend.verify.side_effect = lambda node, frame: node in frame
        self.backend.probe.side_effect = self.backend.verify
        dismiss_puzzle_tutorial(self.backend, self.layout)
        self.assertEqual(self.backend.tap.call_args_list, [
            call(*self.layout.fixed_point("dialog_advance")),
            call(*self.layout.fixed_point("puzzle_tips_close")),
        ])
        self.assertEqual(self.backend.capture_frame.call_count, 6)

    @patch("runtime.runner.time.sleep")
    def test_foreground_dialog_avoids_leader_and_follower_tooltips(self, _sleep):
        self.backend.capture_frame.side_effect = [{PUZZLE_DIALOG, PUZZLE_DIALOG_NEXT},
                                                  {PUZZLE_OPERABLE}, {PUZZLE_OPERABLE}]
        self.backend.verify.side_effect = lambda node, frame: node in frame
        self.backend.probe.side_effect = self.backend.verify
        lease = DeviceLease("win32:42:43")
        lease.pointer_guard = MagicMock()
        with lease.borrow():
            dismiss_puzzle_tutorial(self.backend, self.layout)
        self.backend.tap.assert_called_once_with(*self.layout.fixed_point("puzzle_prompt_blank"))
        self.assertLess(self.layout.fixed_point("puzzle_prompt_blank")[0], self.layout.region("battle_board")[0])

    @patch("runtime.runner.time.sleep")
    def test_standalone_return_cannot_click_a_reward(self, _sleep):
        self.backend.probe.side_effect = [False, True]
        self.backend.verify.return_value = True
        self.assertTrue(wait_for_puzzle_list(self.backend, None))
        self.backend.verify.assert_not_called()
        self.backend.tap.assert_not_called()

    def test_stop_during_teaching_never_taps_or_starts_play(self):
        self.backend.is_stopping.return_value = True
        with self.assertRaises(SolutionError):
            dismiss_puzzle_tutorial(self.backend, self.layout)
        self.backend.tap.assert_not_called()

    def test_puzzle_end_turn_checks_for_unused_attack_confirmation(self):
        executor = SolutionExecutor(self.backend, layout=self.layout)
        end = solution(dict(action="end_turn"))
        self.backend.wait_recognition.return_value = False
        executor.execute(end)
        self.backend.tap.assert_called_once_with(*self.layout.fixed_point("end_turn"))
        self.backend.tap_recognition.assert_not_called()
        self.backend.wait_recognition.return_value = True
        executor.execute(end)
        self.backend.tap_recognition.assert_called_once_with(BATTLE_END_CONFIRM, 1500)
        self.backend.wait_recognition_gone.assert_called_once_with(BATTLE_END_CONFIRM, 3000)
        self.backend.wait_recognition_gone.return_value = False
        with self.assertRaises(SolutionError):
            executor.execute(end)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_numbered_header_can_include_the_suffix_in_one_ocr_box(self, _sleep):
        nav = PuzzleNavigator(self.backend)
        category = dict(display_name="护符主教2", pattern="^护符主教$", suffix_pattern=".*(2|②)$")
        self.backend.category_expanded.return_value = True
        for title in ("护符主教②", "护符主教2", "护符主教①", "护符主教1"):
            with self.subTest(title=title):
                def recognize(node, override, *, frame):
                    return SimpleNamespace(
                        hit=bool(re.fullmatch(override[node]["expected"], title)),
                        box=Rect(80, 220, 101, 20),
                        best_result=SimpleNamespace(text=title),
                    )

                self.backend.recognize.side_effect = recognize
                expected = title.endswith(("2", "②"))
                self.assertEqual(nav.activate_category(category, (430, 260), (430, 570), 0), expected)
                self.assertEqual(nav._category_bounds(category, None) is not None, expected)
                self.backend.tap.assert_not_called()

    def test_separate_suffix_ocr_picks_only_one_matching_group(self):
        nav = PuzzleNavigator(self.backend)
        category = dict(display_name="协作①", pattern="^协作$", suffix_pattern=".*(1|①)$")
        rows = [SimpleNamespace(text="协作", box=(78, y, 54, 25)) for y in (239, 494)]
        detail = SimpleNamespace(filtered_results=rows)
        self.backend.recognize.side_effect = [
            SimpleNamespace(hit=False), SimpleNamespace(hit=True),
            SimpleNamespace(hit=True), SimpleNamespace(hit=True),
        ]
        matched = nav._category_box(detail, category, None)
        assert matched is not None
        self.assertEqual(matched.y, 494)
        self.assertIsNone(nav._category_box(detail, category, None))
        self.backend.tap.assert_not_called()

    def test_health_badge_distinguishes_background_and_non_green_cards(self):
        backend = MaaBackend(MagicMock(), self.layout)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        # A character's turquoise outfit by itself looks like a playable card.
        frame[580:618, 475:540] = [240, 223, 15]
        frame[552:559, 762:787] = [60, 60, 182]
        with patch.object(backend, "capture_frame", return_value=frame):
            self.assertFalse(backend.hand_is_expanded((530, 665)))
            frame.fill(0)
            frame[506:513, 768:793] = [60, 60, 182]
            self.assertTrue(backend.hand_is_expanded((530, 665)))

    def test_locked_prerequisite_is_not_a_second_selectable_row(self):
        nav = PuzzleNavigator(self.backend)
        unlocked = SimpleNamespace(box=[85, 241, 264, 19], text="学习【毁灭】吧！")
        locked = SimpleNamespace(box=[85, 361, 264, 19], text=unlocked.text)
        lock = SimpleNamespace(box=[100, 389, 157, 19], text="完成后解锁。")
        result = SimpleNamespace(hit=True, box=Rect(*locked.box), filtered_results=[locked, unlocked],
                                 all_results=[locked, unlocked, lock])
        self.backend.recognize.return_value = result
        detail = nav._find_visible(PUZZLE_NAME, ".*毁灭.*", None)
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail.box.y, 241)
        result.filtered_results = [locked]
        self.assertIsNone(nav._find_visible(PUZZLE_NAME, ".*毁灭.*", None))
        result.filtered_results = [locked, unlocked]
        result.all_results = [locked, unlocked]
        self.assertIsNone(nav._find_visible(PUZZLE_NAME, ".*毁灭.*", None))

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_local_reread_cannot_hide_the_lock_below_the_title(self, _sleep):
        nav = PuzzleNavigator(self.backend, identity=PuzzleIdentity("善恶的抉择", "解谜", False, {}))
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[125:131, 320:538] = [250, 218, 123]
        frame[160:204, 45:48] = frame[160:204, 531:534] = [247, 235, 90]
        self.backend.capture_frame.return_value = frame
        word = OCRResult(Rect(80, 171, 105, 22), .99, "善恶的抉择")
        row = SimpleNamespace(hit=True, box=word.box, filtered_results=[word], all_results=[word])
        lock = OCRResult(Rect(100, 203, 157, 19), .99, "完成后解锁")
        for locked in (False, True):
            with self.subTest(locked=locked):
                self.backend.reset_mock()
                miss = SimpleNamespace(hit=False, box=None, filtered_results=[], all_results=[lock] if locked else [])
                self.backend.recognize.side_effect = [row, row, miss, row]
                args = ("善恶的抉择", 1135, 500, (430, 260), (430, 570), 0)
                if locked:
                    with self.assertRaisesRegex(SolutionError, "未确认目标关卡已选中"):
                        nav.select_puzzle(*args)
                    self.backend.tap.assert_called_once_with(132, 182)
                else:
                    self.assertEqual(nav.select_puzzle(*args), "selected")
                    self.assertEqual(self.backend.tap.call_args_list, [call(132, 182), call(1135, 500)])

    def test_standalone_badge_is_local_to_the_title_and_has_no_reward(self):
        nav = PuzzleNavigator(self.backend, identity=PuzzleIdentity("善恶的抉择", "解谜", False, {}))
        row = _ListMatch(Rect(78, 560, 105, 21), np.zeros((720, 1280, 3), dtype=np.uint8), top=145)
        self.backend.recognize.side_effect = [SimpleNamespace(hit=True), SimpleNamespace(hit=False), None]
        self.assertTrue(nav.is_puzzle_completed(row))
        self.assertFalse(nav.is_puzzle_completed(row))
        self.assertFalse(nav.is_puzzle_completed(row))
        self.assertEqual(self.backend.recognize.call_args_list, [
            call(PUZZLE_COMPLETED, {PUZZLE_COMPLETED: {"roi": [45, 515, 85, 66], "expected": "^完成$"}},
                 frame=row.frame)
        ] * 3)
        self.backend.tap.assert_not_called()

    def test_reward_badge_requires_all_three_characters_on_the_same_row(self):
        nav = PuzzleNavigator(self.backend, identity=PuzzleIdentity("中速梦魇", "无限制", True, {}))
        row = _ListMatch(Rect(88, 457, 189, 20), np.zeros((720, 1280, 3), dtype=np.uint8))
        for text, claimed in (("领取", False), ("已领取", True), ("已領取", True)):
            with self.subTest(text=text):
                def recognize(node, override, *, frame):
                    self.assertIs(frame, row.frame)
                    params = override[node]
                    if not params.get("only_rec"):
                        return SimpleNamespace(hit=node == PUZZLE_COMPLETED)
                    self.assertEqual(node, PUZZLE_REWARD_CLAIMED)
                    self.assertEqual(params["roi"], [430, 454, 54, 26])
                    return SimpleNamespace(hit=bool(re.search(params["expected"], text)))

                self.backend.recognize.side_effect = recognize
                self.assertEqual(nav.is_puzzle_completed(row), claimed)
        self.backend.tap.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_standalone_requires_the_active_tab_and_full_width_row(self, _sleep):
        categories = [dict(display_name="解谜", pattern="^解谜$", scope="tab")]
        data = dict(display_name="善恶的抉择", name_pattern="善恶的抉择", categories=categories)
        identity = PuzzleIdentity.for_solution(solution({"action": "end_turn"}, navigation=data))
        nav = PuzzleNavigator(self.backend, identity=identity)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.return_value = frame
        self.backend.recognize.return_value = SimpleNamespace(hit=True, box=Rect(80, 171, 140, 22))
        args = (identity.title_pattern, 1135, 500, (430, 260), (430, 570), 0)
        with self.assertRaises(SolutionError):
            nav.select_puzzle(*args)
        self.backend.tap.assert_not_called()
        frame[125:131, 320:538] = [250, 218, 123]
        with self.assertRaises(SolutionError):
            nav.select_puzzle(*args)
        self.backend.tap.assert_called_once_with(150, 182)
        frame[160:204, 45:48] = frame[160:204, 531:534] = [247, 235, 90]
        self.backend.tap.reset_mock()
        self.assertEqual(nav.select_puzzle(*args), "selected")
        self.assertEqual(self.backend.tap.call_args_list, [call(150, 182), call(1135, 500)])
        categories.append(dict(display_name="基本能力①", pattern="基本能力", scope="list"))
        with self.assertRaises(SolutionError):
            PuzzleIdentity.for_solution(solution({"action": "end_turn"}, navigation=data))


class PuzzleFusionTests(unittest.TestCase):
    def setUp(self):
        self.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.backend = MagicMock()
        self.backend.read_hand_count.return_value = 3
        self.executor = SolutionExecutor(self.backend, layout=self.layout)
        self.fusion = dict(action="fuse_card", hand_count=3, hand_index=1, choice_count=2,
                           choice_indices=[1, 2], expand_hand=True)

    @patch("solution_engine.executor.time.sleep")
    def test_fusion_selects_filtered_materials_and_confirms_once(self, _sleep):
        self.executor.execute(solution(self.fusion))
        self.assertEqual(self.backend.tap.call_args_list, [
            call(*self.layout.fixed_point("hand_expand")),
            call(*self.layout.indexed_point("hand", 3, 1)),
            call(*self.layout.indexed_point("hand_choices", 2, 1)),
            call(*self.layout.indexed_point("hand_choices", 2, 2)),
        ])
        self.assertEqual(self.backend.tap_recognition.call_args_list, [
            call(FUSE_BUTTON, 5_000), call(HAND_SELECTION_ENABLED, 3_000, 200)
        ])
        self.backend.wait_recognition.assert_called_once_with(HAND_SELECTION_CONFIRM, 5_000)
        self.backend.wait_recognition_gone.assert_called_once_with(HAND_SELECTION_CONFIRM, 5_000)

    @patch("solution_engine.executor.time.sleep")
    def test_pc_fusion_leaves_expansion_card_before_hovering_source(self, _sleep):
        self.backend.read_hand_count.return_value = 7
        self.backend.tap.return_value = True
        self.backend.clear_card_hover.return_value = True
        self.backend.wait_recognition_gone.return_value = True
        self.backend.inspect_card.return_value = True
        executor = SolutionExecutor(self.backend, layout=self.layout, pc_mouse=True)
        executor.execute(solution(dict(self.fusion, hand_count=7)))
        self.backend.assert_has_calls([
            call.tap(*self.layout.fixed_point("hand_expand")),
            call.clear_card_hover(),
            call.wait_recognition_gone(TUTORIAL_FUSE, 1_500, 200),
            call.inspect_card(*self.layout.indexed_point("hand", 7, 1)),
            call.tap_recognition(TUTORIAL_FUSE, 5_000),
        ])

    @patch("solution_engine.executor.time.sleep")
    def test_pc_fusion_does_not_click_a_stale_fusion_button(self, _sleep):
        puzzle = SolutionRepository.for_project(ROOT).load("unlimited_artifact_02")
        self.backend.read_hand_count.return_value = 6
        self.backend.hand_is_expanded.return_value = False
        self.backend.wait_recognition_gone.return_value = False
        executor = SolutionExecutor(self.backend, layout=self.layout, pc_mouse=True)
        with self.assertRaisesRegex(SolutionError, "第 2 步.*融合"):
            executor.execute(puzzle, start_step=2)
        self.backend.tap.assert_called_once_with(*self.layout.fixed_point("hand_expand"))
        self.backend.inspect_card.assert_not_called()
        self.backend.tap_recognition.assert_not_called()

    @patch("solution_engine.executor.time.sleep")
    def test_auto_confirm_selection_checks_prompt_without_a_confirm_tap(self, _sleep):
        step = dict(action="select_hand_cards", hand_count=3, choice_count=2,
                    choice_indices=[2, 1], auto_confirm=True)
        self.executor.execute(solution(step))
        self.backend.wait_recognition.assert_called_once_with(HAND_MULTI_PROMPT, 5_000)
        self.assertEqual(self.backend.tap.call_args_list, [
            call(*self.layout.indexed_point("hand_choices", 2, 2)),
            call(*self.layout.indexed_point("hand_choices", 2, 1)),
        ])
        self.backend.tap_recognition.assert_not_called()
        self.backend.wait_recognition_gone.assert_called_once_with(HAND_MULTI_PROMPT, 5_000)
        with self.assertRaises(SolutionError):
            solution({**step, "auto_confirm": "true"})

    @patch("solution_engine.executor.time.sleep")
    def test_disabled_confirmation_is_never_submitted(self, _sleep):
        self.backend.tap_recognition.side_effect = [True, False]
        with self.assertRaisesRegex(SolutionError, "确认选牌"):
            self.executor.execute(solution(self.fusion))
        self.assertEqual(self.backend.tap_recognition.call_args_list, [
            call(FUSE_BUTTON, 5_000), call(HAND_SELECTION_ENABLED, 3_000, 200)
        ])
        self.backend.wait_recognition_gone.assert_not_called()

    @patch("solution_engine.executor.time.sleep")
    def test_no_selection_without_fusion_button_or_dialog(self, _sleep):
        self.backend.tap_recognition.return_value = False
        with self.assertRaises(SolutionError):
            self.executor.execute(solution(self.fusion))
        self.assertEqual(self.backend.tap.call_count, 2)
        self.backend.reset_mock()
        self.backend.wait_recognition.return_value = False
        with self.assertRaises(SolutionError):
            self.executor.execute(solution(dict(action="select_hand_cards", hand_count=3,
                                                choice_count=2, choice_indices=[1, 2])))
        self.backend.tap.assert_not_called()
        self.backend.tap_recognition.assert_not_called()

    def test_invalid_material_indices_are_rejected_before_input(self):
        for override in (
            dict(hand_index=0), dict(hand_index=4), dict(choice_count=3),
            dict(choice_indices=[]), dict(choice_indices=[1, 1]), dict(choice_indices=[3]),
            dict(choice_indices=[True]), dict(choice_count=0), dict(hand_count=True), dict(auto_confirm=True),
            dict(card_name="  "), dict(card_name=3),
        ):
            with self.subTest(override=override), self.assertRaises(SolutionError):
                solution({**self.fusion, **override})
        self.backend.read_hand_count.return_value = 2
        with self.assertRaises(SolutionError):
            self.executor.execute(solution(self.fusion))
        self.backend.tap.assert_not_called()
