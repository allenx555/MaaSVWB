"""Offline regression checks for missed puzzle swipes. No device is involved."""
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

from pipeline_nodes import (  # noqa: E402
    BATTLE_LEADER_HEALTH, BATTLE_PLAYER_TURN, LEFT_CARD_INFO, PUZZLE_OPERABLE, RIGHT_CARD_INFO,
)
from runtime.backend import MaaBackend  # noqa: E402
from runtime.puzzle_attack import defence_badges  # noqa: E402
from solution_engine.attack import AttackCheck  # noqa: E402
from solution_engine.executor import SolutionExecutor  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import Solution, SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


def board(enemies: int, allies: int = 5, hp: int = 14, *, glow: bool = True) -> np.ndarray:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[0, 0, 0] = hp
    for n, y, gap, offset in ((enemies, 282, 150, 48), (allies, 451, 178, 58)):
        for i in range(n):
            x = 640 + (2 * i + 1 - n) * gap // 2
            frame[y-17:y+17, x-offset-17:x-offset+17] = [180, 50, 15]
            frame[y-17:y+17, x+offset-17:x+offset+17] = [30, 40, 170]
            if glow and y == 451:
                frame[310:322, x-35:x+35] = [20, 200, 255]
    return frame


class PuzzleAttackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SolutionRepository.for_project(ROOT)
        self.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        context = MagicMock()
        context.tasker.stopping = False
        self.backend: Any = MaaBackend(context, self.layout)
        self.backend.probe = MagicMock(return_value=True)
        self.backend.verify = MagicMock(return_value=True)
        self.backend.wait_changed = MagicMock(return_value=True)
        self.backend.clear_card_hover = MagicMock(return_value=True)
        self.backend.swipe = MagicMock(return_value=True)
        self.executor = SolutionExecutor(self.backend, layout=self.layout, pc_mouse=True)
        self.now = 0.0

        def delay(ms):
            self.now += ms / 1000
            return True

        def recognize(node, image, _override):
            self.assertEqual(node, BATTLE_LEADER_HEALTH)
            hp = int(image[0, 0, 0])
            return SimpleNamespace(hit=hp > 0, all_results=[SimpleNamespace(text=str(hp))])

        context.run_recognition.side_effect = recognize
        self.backend._sleep_interruptible = delay
        self.enterContext(patch("runtime.puzzle_attack.time.monotonic", side_effect=lambda: self.now))
        self.enterContext(patch("solution_engine.executor.time.sleep"))

    def run_step(self, sid, number, *frames):
        solution = self.repo.load(sid)
        sequence = iter(frames)
        self.backend.capture_frame = MagicMock(side_effect=lambda: next(sequence, frames[-1]))
        self.executor.execute_checked_step(solution, solution.steps[number - 1], number)

    def test_ougi_waits_for_the_attacker_and_both_results(self):
        idle = board(4, glow=False)
        ready, resolved = board(4), board(3, hp=13)
        self.run_step("spec_ougi_03", 4, idle, ready, None, ready, ready,
                      board(4, hp=13), resolved, None, resolved, resolved)
        self.assertEqual(self.backend.capture_frame.call_count, 10)
        self.backend.swipe.assert_called_once_with(960, 405, 880, 265, 500)
        self.backend.clear_card_hover.assert_called_once()
        self.assertIs(self.backend.wait_changed.call_args.args[0], ready)

    def test_stale_or_unready_board_never_swipes(self):
        for bad in (board(3), board(4, allies=4), board(4, hp=13), board(4, glow=False), None):
            with self.assertRaisesRegex(SolutionError, "第 4 步攻击前"):
                self.run_step("spec_ougi_03", 4, bad)
        for blocked in (board(2, hp=12), board(1, hp=10), board(0, hp=12)):
            with self.assertRaisesRegex(SolutionError, "第 8 步攻击前"):
                self.run_step("spec_ougi_03", 8, blocked)
        self.backend.swipe.assert_not_called()

    def test_pulsing_highlight_requires_a_stable_board_and_a_lit_current_frame(self):
        dim, lit = board(2, hp=12, glow=False), board(2, hp=12)
        self.run_step("spec_ougi_03", 6, lit, dim, lit, board(1, hp=11))
        self.assertIs(self.backend.wait_changed.call_args.args[0], lit)
        self.assertEqual(self.backend.capture_frame.call_count, 5)
        self.backend.swipe.assert_called_once()

    @patch("runtime.puzzle_attack.uses_pc_mouse", return_value=True)
    def test_pc_attack_discards_obscured_frames_until_the_panel_is_gone(self, _mouse):
        ready, hidden, settled = board(2), board(1), board(1)
        for panel, blank in ((LEFT_CARD_INFO, "battle_blank_right"), (RIGHT_CARD_INFO, "battle_blank_left")):
            with self.subTest(panel=panel):
                self.backend.tap = MagicMock(return_value=True)
                self.backend.probe = lambda node, f: f is hidden and node == panel
                self.run_step("tutorial_spec_08_evolve_bishop", 25, ready, ready, hidden, hidden, hidden,
                              settled, settled)
                self.backend.tap.assert_called_once_with(*self.layout.fixed_point(blank))
                self.assertEqual(self.backend.capture_frame.call_count, 7)
                self.backend.tap.reset_mock()
                self.run_step("tutorial_spec_08_evolve_bishop", 25, ready, ready, hidden, settled, settled)
                self.backend.tap.assert_not_called()

    @patch("runtime.puzzle_attack.uses_pc_mouse", return_value=True)
    def test_persistent_or_ambiguous_info_never_confirms_a_kill_or_repeats_input(self, _mouse):
        ready, hidden = board(2), board(1)
        for matches, count in (({LEFT_CARD_INFO}, 1), ({LEFT_CARD_INFO, RIGHT_CARD_INFO}, 0)):
            with self.subTest(matches=matches):
                self.backend.tap = MagicMock(return_value=True)
                self.backend.probe = lambda node, f: f is hidden and node in matches
                with self.assertRaisesRegex(SolutionError, "未确认生效"):
                    self.run_step("tutorial_spec_08_evolve_bishop", 25, ready, ready, hidden)
                self.assertEqual(self.backend.tap.call_count, count)

    def test_ougi_only_retries_an_unchanged_ready_board_once(self):
        ready = board(4)
        changed = ready.copy()
        changed[510:] = 30  # Other animations easily pass hand_and_board.
        captured = [ready, changed, board(3, hp=13)]
        self.backend.capture_frame = lambda: captured[self.backend.swipe.call_count]
        solution = self.repo.load("spec_ougi_03")
        self.executor.execute_checked_step(solution, solution.steps[3], 4)
        self.assertEqual(self.backend.swipe.call_args_list, [call(960, 405, 880, 265, 500)] * 2)
        self.backend.swipe.reset_mock()
        self.backend.wait_changed.return_value = False
        self.backend.capture_frame = lambda: ready
        with self.assertRaisesRegex(SolutionError, "第 4 步攻击未生效"):
            self.executor.execute(solution, start_step=4)
        self.assertEqual(self.backend.swipe.call_count, 2)

    def test_partial_damage_unknown_or_lost_highlight_never_retries(self):
        ready = board(4)
        wounded = ready.copy()
        wounded[268:296, 901:925] = [80, 90, 245]
        for partial in (board(3), board(4, hp=13), board(3, hp=12), board(4, glow=False), wounded, None):
            self.backend.swipe.reset_mock()
            with self.assertRaisesRegex(SolutionError, "第 4 步攻击未确认生效"):
                self.run_step("spec_ougi_03", 4, ready, ready, partial, ready)
            self.assertEqual(self.backend.swipe.call_count, 1)

    def test_late_change_before_retry_or_debug_step_prevents_a_second_swipe(self):
        ready = board(4)
        for debug in (False, True):
            self.executor.step_boundary = MagicMock() if debug else None
            self.backend.swipe.reset_mock()
            self.backend.capture_frame = MagicMock(return_value=ready)
            self.backend.wait_attack_result = MagicMock(return_value=False)
            solution = self.repo.load("spec_ougi_03")
            if not debug:
                self.backend.capture_frame.side_effect = [ready, ready, board(3, hp=13)]
            with self.assertRaises(SolutionError):
                self.executor.execute_checked_step(solution, solution.steps[3], 4)
            self.assertEqual(self.backend.swipe.call_count, 1)

    def test_successful_swipe_and_background_animation_do_not_prove_a_kill(self):
        old = board(4, allies=4, hp=2)
        animated = old.copy()
        animated[500:] = 40
        with self.assertRaisesRegex(SolutionError, "第 5 步攻击未确认生效.*敌方随从 4"):
            self.run_step("spec_collaboration_2_01", 5, old, old, animated)
        self.assertEqual(self.backend.swipe.call_count, 1)

    def test_mars_waits_for_the_fifth_follower_and_damage_to_the_intended_guard(self):
        sid = "spec_collaboration_2_02"
        with self.assertRaisesRegex(SolutionError, "第 3 步攻击前"):
            self.run_step(sid, 3, board(3, allies=4))
        self.backend.swipe.assert_not_called()
        for step, enemies, allies, target in ((3, 3, 5, 3), (6, 3, 5, 1), (11, 1, 3, 1)):
            with self.subTest(step=step):
                before = board(enemies, allies)
                wrong = board(enemies, allies - 1)
                if enemies > 1:
                    wrong[268:296, 676:700] = [60, 100, 255]  # Middle guard, neither intended target.
                with self.assertRaisesRegex(SolutionError, f"第 {step} 步攻击未确认生效"):
                    self.run_step(sid, step, before, before, wrong)
                hit = board(enemies, allies - 1)
                badges = defence_badges(before, self.layout.region("puzzle_enemy_badges"))
                if not badges:
                    self.fail("missing test board defence badges")
                x = badges[target - 1]
                hit[268:296, x-12:x+12] = [60, 100, 255]
                self.run_step(sid, step, before, before, hit)

    def test_mars_must_remove_the_right_guard_before_extra_energy(self):
        before = board(2, allies=3)
        partial = board(2, allies=2)
        partial[268:296, 751:775] = [60, 100, 255]
        self.run_step("spec_collaboration_2_02", 8, before, before, partial, partial, board(1, allies=2))
        self.assertEqual(self.backend.capture_frame.call_count, 6)

    def test_consecutive_attacks_check_both_sides_and_allow_remaining_enemies(self):
        first, partial, good = board(3, allies=4), board(2, allies=4), board(2, allies=3)
        self.run_step("unlimited_necromancy_02", 5, first, first, partial, partial, good, good)
        self.assertEqual(self.backend.capture_frame.call_count, 6)
        first = board(2, allies=3)
        self.run_step("unlimited_reanimate_02", 7, first, first, board(1, allies=2))
        same = board(2, allies=5)
        self.run_step("unlimited_reanimate_02", 5, same, same, board(2, allies=4))

    def test_nonlethal_defence_damage_and_barrier_loss_are_valid(self):
        first = board(3)
        after = first.copy()
        after[268:296, 676:700] = [60, 100, 255]
        self.run_step("spec_basic_2_04", 5, first, first, after)
        barrier = board(1)
        barrier[180:205, 600:680] = [240, 100, 40]
        self.run_step("unlimited_mode_01", 9, barrier, barrier, board(1))

    def test_moving_a_badge_does_not_damage_the_target(self):
        first = board(3)
        # A high-contrast numeral moves with the card, then settles in the new position.
        first[269:295, 678:699:4] = 255
        first[269:295, 679:700:4] = 255
        moved = np.roll(first, 6, axis=1)
        with self.assertRaisesRegex(SolutionError, "第 5 步攻击未确认生效"):
            self.run_step("spec_basic_2_04", 5, first, first, moved)
        self.backend.swipe.assert_called_once()
        wounded = moved.copy()
        wounded[268:296, 682:706] = [60, 100, 255]
        self.run_step("spec_basic_2_04", 5, first, first, moved, moved, wounded, wounded)
        self.assertEqual(self.backend.capture_frame.call_count, 6)

    def test_fixed_target_uses_occupied_slot_not_follower_ordinal(self):
        first = board(3)
        # The first position is occupied by an amulet. Only slots 2 and 3 have badges.
        first[265:299, :570] = 0
        other = first.copy()
        other[268:296, 826:850] = [60, 100, 255]
        with self.assertRaisesRegex(SolutionError, "第 5 步攻击未确认生效"):
            self.run_step("spec_basic_2_04", 5, first, first, other)
        wounded = first.copy()
        wounded[268:296, 676:700] = [60, 100, 255]
        self.run_step("spec_basic_2_04", 5, first, first, wounded)
        self.backend.swipe.reset_mock()
        # If the missing follower is in slot 2, never drag to that slot.
        missing = board(3)
        missing[265:299, 570:711] = 0
        with self.assertRaisesRegex(SolutionError, "第 5 步攻击前"):
            self.run_step("spec_basic_2_04", 5, missing)
        self.backend.swipe.assert_not_called()

    def test_leader_needs_two_consecutive_lower_readings_or_a_final_transition(self):
        old, lower = board(0, hp=7), board(0, hp=6)
        self.run_step("spec_midrange_nightmare_01", 1, old, old, lower, old, lower, lower)
        self.assertEqual(self.backend.capture_frame.call_count, 6)
        with self.assertRaisesRegex(SolutionError, "敌方生命值 7"):
            self.run_step("spec_midrange_nightmare_01", 1, old, old, lower, old)
        old = board(0, hp=10)
        with self.assertRaisesRegex(SolutionError, "第 8 步攻击未确认生效"):
            self.run_step("spec_ougi_03", 8, old)
        for unknown in (None, board(0, hp=0)):
            with self.assertRaisesRegex(SolutionError, "第 8 步攻击未确认生效"):
                self.run_step("spec_ougi_03", 8, old, old, unknown)
        self.backend.probe = lambda node, fr: fr is old or node != BATTLE_PLAYER_TURN
        self.backend.verify.side_effect = self.backend.probe
        self.run_step("spec_ougi_03", 8, old, old, board(0, hp=0))

    def test_unknown_mid_step_and_cancellation_never_advance(self):
        old = board(0, hp=7)
        with self.assertRaises(SolutionError):
            self.run_step("spec_midrange_nightmare_01", 1, old, old, board(0, hp=0))
        self.backend.is_stopping = lambda: True
        with self.assertRaises(SolutionError):
            self.run_step("spec_ougi_03", 4, board(4))
        self.assertEqual(self.backend.swipe.call_count, 1)

    def test_dynamic_slots_use_confirmed_frames_and_not_another_count(self):
        self.backend.read_follower_count = MagicMock(side_effect=AssertionError("second count"))
        first = board(3, allies=2)
        self.run_step("spec_amulet_bishop_2_02", 6, first, first, board(1, allies=4))
        self.backend.swipe.assert_called_once_with(550, 405, 460, 265, 300)

    def test_only_free_tutorial_attacks_opt_in_and_manual_actions_do_not_retry(self):
        solution = self.repo.load("tutorial_spec_08_evolve_bishop")
        self.assertIsNone(AttackCheck.for_step(solution, solution.steps[3], 4))
        first = board(2)
        self.run_step(solution.id, 25, first, first, board(1))
        self.assertTrue(all(args.args[0] != PUZZLE_OPERABLE for args in self.backend.verify.call_args_list))
        puzzle = self.repo.load("spec_ougi_03")
        self.assertIsNone(AttackCheck.for_step(puzzle, dict(puzzle.steps[3]), 4))

    def test_unsupported_attack_result_and_retry_conditions_fail_on_load(self):
        step = dict(action="attack", attacker_index=1, ally_count=1,
                    target=dict(type="enemy_follower", index=1, count=1))
        for invalid in (dict(attack_result={}), dict(attack_result={"bogus": 1}),
                        dict(attack_result={"enemy_followers": True}), dict(attack_result={"ally_followers": 6}),
                        dict(attack_result={"enemy_health": 0}), dict(attack_result={"enemy_health": 4}, action="tap"),
                        dict(attack_result={"enemy_followers": 0, "retry_if_ready": True})):
            with self.subTest(invalid=invalid), self.assertRaises(SolutionError):
                Solution.from_dict(dict(id="test", name="test", reference_resolution=[1280, 720],
                                        category="puzzle", steps=[step | invalid]))

    def test_follower_detection_requires_paired_badges_and_a_valid_crop(self):
        region = self.layout.region("puzzle_enemy_badges")
        image = board(2)
        image[265:299, 260:299] = [210, 50, 10]
        self.assertEqual(defence_badges(image, region), (613, 763))
        self.assertIsNone(defence_badges(image[:285], region))
